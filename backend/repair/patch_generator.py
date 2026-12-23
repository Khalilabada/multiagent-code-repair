"""
backend/repair/patch_generator.py
Tâche K2.2 (US05) : Génération de patchs minimaux (Search/Replace + Diff unifié)
et de tests unitaires de reproduction (TDD) via LLMRouter + RAG.
US07 (A4.3) : le prompt est enrichi par les corrections déjà validées (RAG dynamique).
Responsable : Khalil Ben Abada
"""

import difflib
import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import (
    DefectAnalysis,
    DefectCandidate,
    DefectType,
    RepairPatch,
    RepairStrategy,
)
from core.config import settings
from llm.json_reply import parse_json_object
from llm.llm_router import LLMRouter
from repair import intent_context, patch_guards
from rag.dynamic_memory import DynamicRepairMemory
from rag.retriever import StaticRAGRetriever


DEFAULT_STRATEGY_BY_TYPE: dict[DefectType, RepairStrategy] = {
    DefectType.SECURITY:        RepairStrategy.SECURITY_HARDENING,
    DefectType.RESOURCE_LEAK:   RepairStrategy.RESOURCE_CONTEXT,
    DefectType.RUNTIME_ERROR:   RepairStrategy.GUARD_CONDITION,
    DefectType.LOGIC_ERROR:     RepairStrategy.MINIMAL_REPLACE,
    DefectType.TYPE_ERROR:      RepairStrategy.GUARD_CONDITION,
    DefectType.STYLE_VIOLATION: RepairStrategy.MINIMAL_REPLACE,
}


class PatchGenerator:
    """
    Génère un RepairPatch minimal et ciblé à partir d'un DefectCandidate
    et de son DefectAnalysis (US04), enrichi par le RAG statique (US02).
    """

    def __init__(
        self,
        retriever: StaticRAGRetriever | None = None,
        router: LLMRouter | None = None,
        memory: DynamicRepairMemory | None = None,
        use_dynamic_rag: bool | None = None,
    ):
        self.retriever = retriever or StaticRAGRetriever()
        self.router = router or LLMRouter(task="patch")
        self._last_model: dict = {}   # dernier modèle essayé par défaut
        self.repo_root: str | None = None   # fixé par l'orchestrateur : sert à trouver appels et tests existants
        # RAG dynamique (US07) : désactivable pour l'étude d'ablation (F1.4)
        enabled = settings.DYNAMIC_RAG_ENABLED if use_dynamic_rag is None else use_dynamic_rag
        self.memory: DynamicRepairMemory | None = None
        if enabled:
            try:
                self.memory = memory or DynamicRepairMemory(
                    persist_dir=str(getattr(self.retriever, "persist_dir", "")) or None
                )
            except Exception as exc:  # mémoire indisponible : on répare sans elle
                print(f"⚠️ RAG dynamique indisponible : {exc}")

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------

    def generate(
        self,
        candidate: DefectCandidate,
        analysis: DefectAnalysis,
        source_code: str,
        patch_index: int = 1,
        feedback: str = "",
        fixed_test: str | None = None,
    ) -> RepairPatch | None:
        """
        Génère un RepairPatch complet pour un défaut donné.
        Retourne None si aucun LLM ne répond ou si le bloc search est introuvable.

        fixed_test (TDD d'abord) : None = le LLM écrit aussi le test ; "" = pas de test possible ;
        sinon = test DÉJÀ vérifié rouge sur le code d'origine, imposé tel quel au patch.
        """
        # BOM : invisible, mais ast et compile le refusent. On travaille sans, le diff le garde.
        bom = "\ufeff" if source_code.startswith("\ufeff") else ""
        source_code = source_code.removeprefix("\ufeff")

        # 1. Contexte RAG ciblé
        rag_docs = self.retriever.retrieve(
            query=f"{candidate.linter_rule or ''} {candidate.defect_type.value} {analysis.root_cause} {analysis.suggested_fix}",
            language=candidate.language,
            n_results=2,
        )
        rag_context = self.retriever.format_context_for_prompt(rag_docs)

        # 1b. Expériences validées similaires (RAG dynamique US07)
        experiences = []
        if self.memory is not None:
            try:
                experiences = self.memory.retrieve_for_defect(candidate, analysis)
            except Exception as exc:
                print(f"⚠️ Recherche d'expériences impossible : {exc}")
        experience_context = DynamicRepairMemory.format_context_for_prompt(experiences)
        if self.memory is not None and hasattr(self.memory, "retrieve_rejections"):
            try:   # mémoire négative : approches déjà refusées pour un défaut similaire
                experience_context += DynamicRepairMemory.format_rejections_for_prompt(
                    self.memory.retrieve_rejections(candidate, analysis))
            except Exception as exc:
                print(f"⚠️ Recherche des corrections rejetées impossible : {exc}")

        # 2. Fenêtre de code autour du défaut (+/- 20 lignes)
        excerpt, win_start, win_end = self._extract_window(
            source_code, candidate.line_start, candidate.line_end, radius=20
        )

        # 3. Appel LLM via routeur centralisé (Cloud -> Ollama)
        intent = self._intent(candidate, source_code, (win_start, win_end))
        prompt = self._build_repair_prompt(
            candidate=candidate,
            analysis=analysis,
            excerpt=excerpt,
            win_start=win_start,
            win_end=win_end,
            rag_context=rag_context,
            experience_context=experience_context,
            feedback=feedback,
            fixed_test=fixed_test,
            intent=intent,
        )
        parsed = self._deterministic_fix(candidate, source_code)
        if parsed is not None:
            actual_model = parsed.get("engine", "Déterministe [import manquant]")
        elif patch_guards.is_tool_only(candidate):
            return None   # mise en forme que Ruff ne sait pas corriger : aucun appel IA
        else:
            # 2e essai : un autre modèle d'abord, le même refait souvent la même erreur (mesuré : 0 réussite au 2e essai)
            key = (candidate.file_path, candidate.line_start, candidate.id)
            last = self._last_model.get(key) if feedback else None
            raw, actual_model = self.router.chat(prompt=prompt, temperature=0.1, **({"avoid": last} if last else {}))
            self._last_model[key] = actual_model
            if not raw:
                print(f"⚠️ {candidate.id} : aucun LLM n'a répondu (fournisseurs indisponibles ou trop lents).")
                return None

            parsed = self._parse_llm_json(raw)
            if not parsed:
                print(f"⚠️ {candidate.id} : réponse LLM illisible (JSON invalide).")
                return None

        source_code = source_code.replace("\r\n", "\n")
        search_block = str(parsed.get("search_block") or "").replace("\r\n", "\n")
        replace_block = str(parsed.get("replace_block") or "").replace("\r\n", "\n")
        if not search_block.strip():
            return None

        # Localiser le bloc (tolérance aux espaces en fin de ligne), puis le rendre
        # unique dans le fichier en l'élargissant autour de la ligne du défaut.
        # Pas de repli sur candidate.code_snippet : le replace_block du LLM a été
        # écrit pour SON search_block, l'associer à un autre bloc casserait le code.
        located = self._locate_block(source_code, search_block, replace_block, candidate.line_start)
        if located is None:
            return None
        search_block, replace_block = located

        # 4. Vérifier la syntaxe après simulation d'application
        patched_code = source_code.replace(search_block, replace_block, 1)
        add_imports: list[str] = []
        static_issues: list[str] = []
        repro_code = str(parsed.get("repro_test_code") or "") if fixed_test is None else fixed_test
        if candidate.language.lower() == "python":
            # Garde-fous déterministes : import manquant, mauvaise ligne, test tautologique
            add_imports, unresolved = patch_guards.resolve_missing_imports(source_code, patched_code)
            if add_imports:
                patched_code = patch_guards.insert_imports(patched_code, add_imports)
            if unresolved:
                static_issues.append(
                    f"Le patch utilise des noms non définis : {', '.join(unresolved)} (importe-les ou définis-les)."
                )
            changed = patch_guards.changed_signature(source_code, patched_code)
            if changed:
                static_issues.append(changed)
            static_issues += patch_guards.broken_by_patch(source_code, patched_code)
            if candidate.linter_rule:
                unresolved_defect = patch_guards.unresolved_linter_defect(
                    source_code, patched_code, candidate.linter_rule, candidate.line_start)
                if unresolved_defect:
                    static_issues.append(unresolved_defect)
            if fixed_test is None and patch_guards.is_tautological_test(repro_code):
                static_issues.append(
                    "Le test de reproduction lit le TEXTE du code source (inspect.getsource, read_text...) : "
                    "il ne vérifie aucun comportement. Écris un test qui exécute la fonction, ou renvoie \"\"."
                )
        is_valid = self._check_syntax(patched_code, candidate.language)

        # 5. Générer le diff unifié lisible
        unified_diff = self._compute_unified_diff(
            original=bom + source_code,
            patched=bom + patched_code,
            file_path=candidate.file_path,
        )

        # 6. Stratégie et test de reproduction
        raw_strategy = parsed.get("strategy", "")
        try:
            strategy = RepairStrategy(raw_strategy)
        except ValueError:
            strategy = DEFAULT_STRATEGY_BY_TYPE.get(
                candidate.defect_type, RepairStrategy.MINIMAL_REPLACE
            )

        repro_file = self._default_repro_test_path(candidate.file_path, candidate.language)

        return RepairPatch(
            patch_id        = f"PATCH-{patch_index:03d}",
            defect_id       = candidate.id,
            file_path       = candidate.file_path,
            line_start      = candidate.line_start,
            line_end        = candidate.line_end,
            search_block    = search_block,
            replace_block   = replace_block,
            unified_diff    = unified_diff,
            explanation     = str(parsed.get("explanation") or analysis.suggested_fix),
            strategy        = strategy,
            confidence      = self._safe_confidence(parsed.get("confidence"), analysis.confidence),
            repro_test_code = repro_code,
            repro_test_file = repro_file,   # jamais le chemin du LLM : il pourrait écraser un vrai fichier de test
            model_used      = actual_model,
            is_syntax_valid = is_valid,
            add_imports     = add_imports,
            static_issues   = static_issues,
            experiences_used = [exp.experience_id for exp, _ in experiences],
        )

    def generate_repro_test(
        self,
        candidate: DefectCandidate,
        analysis: DefectAnalysis,
        source_code: str,
        feedback: str = "",
    ) -> tuple[str, str] | None:
        """
        TDD d'abord : écrit SEULEMENT le test de reproduction (avant tout patch), pour qu'il soit
        vérifié ROUGE sur le code d'origine. Retourne (code, chemin) ou None (défaut non testable).
        """
        source_code = source_code.removeprefix("\ufeff").replace("\r\n", "\n")
        excerpt, win_start, win_end = self._extract_window(
            source_code, candidate.line_start, candidate.line_end, radius=20)
        feedback_section = (f"\nTENTATIVE PRÉCÉDENTE REFUSÉE — corrige ton test :\n{feedback}\n" if feedback else "")
        symbols = patch_guards.real_symbols(source_code, candidate.line_start)
        symbols_section = (f"\nNOMS RÉELS DU MODULE (utilise exactement ceux-ci, n'en invente aucun) :\n{symbols}\n"
                           if symbols else "")
        symbols_section += self._intent(candidate, source_code, (win_start, win_end))
        prompt = f"""Tu es un expert en tests pytest. Écris UN test qui met en évidence le défaut ci-dessous.
Le test doit ÉCHOUER sur le code actuel (le défaut est réel) et passerait une fois le défaut corrigé.

DÉFAUT :
  Fichier     : {candidate.file_path} (lignes {candidate.line_start}-{candidate.line_end})
  Type        : {candidate.defect_type.value}
  Cause racine: {analysis.root_cause}
  Fix attendu : {analysis.suggested_fix}
{feedback_section}{symbols_section}
EXTRAIT DU FICHIER (lignes {win_start} à {win_end}) :
```
{excerpt}
```

RÈGLES :
- {self._repro_test_rule(candidate, source_code)}
- N'utilise JAMAIS pytest.skip, xfail ni importorskip : un test sauté ne prouve rien. N'invente aucun nom de méthode
  ni d'argument : si tu ne peux pas appeler le code réel avec les noms ci-dessus, renvoie "repro_test_code": "".
- N'attends JAMAIS l'erreur du défaut (pas de pytest.raises(NameError) pour un nom absent) : ton test passerait sur le code
  bogué. Appelle le code et vérifie le comportement CORRECT ; pytest.raises sert seulement à une erreur que le correctif ajoute.
- Ne simule JAMAIS le module testé ; ne lis pas le texte du code source.
- Si le défaut n'a aucun comportement observable (style, hygiène), renvoie "repro_test_code": "".

Réponds UNIQUEMENT avec ce JSON valide :
{{"repro_test_code": "<code du test pytest>"}}"""
        raw, _ = self.router.chat(prompt=prompt, temperature=0.1)
        if not raw:
            return None
        code = str(self._parse_llm_json(raw).get("repro_test_code") or "")
        if not code.strip() or patch_guards.is_tautological_test(code):
            return None
        return code, self._default_repro_test_path(candidate.file_path, candidate.language)

    def generate_batch(
        self,
        items: list[tuple[DefectCandidate, DefectAnalysis]],
        repo_path: str,
    ) -> list[RepairPatch]:
        """Génère les patchs pour une liste de (DefectCandidate, DefectAnalysis)."""
        root = Path(repo_path).resolve()
        patches: list[RepairPatch] = []
        for idx, (candidate, analysis) in enumerate(items, start=1):
            target_file = root / candidate.file_path
            if not target_file.is_file():
                continue
            code = target_file.read_text(encoding="utf-8", errors="ignore")
            patch = self.generate(
                candidate=candidate,
                analysis=analysis,
                source_code=code,
                patch_index=idx,
            )
            if patch:
                patches.append(patch)
        return patches

    # ------------------------------------------------------------------
    # Utilitaires internes
    # ------------------------------------------------------------------

    def _build_repair_prompt(
        self,
        candidate: DefectCandidate,
        analysis: DefectAnalysis,
        excerpt: str,
        win_start: int,
        win_end: int,
        rag_context: str,
        experience_context: str = "",
        feedback: str = "",
        fixed_test: str | None = None,
        intent: str = "",
    ) -> str:
        if fixed_test is None:
            test_rule = f'3. "repro_test_code" : {self._repro_test_rule(candidate)}'
            test_key = ',\n  "repro_test_code": "<code du test unitaire vérifiant le fix>"'
        else:
            test_rule = ("3. Un test de reproduction EXISTE DÉJÀ et échoue sur le code actuel : ton correctif "
                         "doit le faire PASSER. Ne l'écris pas, ne le modifie pas."
                         + (f"\n```python\n{fixed_test}\n```" if fixed_test else ""))
            test_key = ""
        feedback_section = (
            "\nTENTATIVE PRÉCÉDENTE ÉCHOUÉE — tiens-en compte, propose une approche corrigée :\n"
            f"{feedback}\n"
            if feedback else ""
        )
        experience_section = (
            "\nCORRECTIONS DÉJÀ VALIDÉES SUR DES DÉFAUTS SIMILAIRES (RAG dynamique) :\n"
            "Inspire-toi de leur approche si elle s'applique, mais le search_block doit venir "
            "de l'extrait ci-dessous, jamais de ces exemples.\n"
            f"{experience_context}\n"
            if experience_context else ""
        )
        return f"""Tu es un expert en réparation automatique de code (APR).
Génère une correction MINIMALE et chirurgicale pour le défaut ci-dessous.

DÉFAUT :
  ID          : {candidate.id}
  Fichier     : {candidate.file_path} (lignes {candidate.line_start}-{candidate.line_end})
  Langage     : {candidate.language}
  Type        : {candidate.defect_type.value} ({analysis.cwe_id or 'N/A'})
  Cause racine: {analysis.root_cause}
  Fix suggéré : {analysis.suggested_fix}

CONNAISSANCES RAG :
{rag_context}
{experience_section}{feedback_section}{intent}
EXTRAIT DU FICHIER (lignes {win_start} à {win_end}) :
```
{excerpt}
```

RÈGLES STRICTES :
1. "search_block" doit correspondre EXACTEMENT (caractère pour caractère, indentation incluse) à un bloc présent dans
   l'EXTRAIT DU FICHIER (jamais dans le contexte d'intention, dont les lignes sont numérotées).
2. "replace_block" doit corriger uniquement le bug sans modifier le reste du fichier, et rendre le code conforme
   au contrat et aux usages du CONTEXTE D'INTENTION s'il est fourni (ne pas changer la signature ni le sens attendu).
{test_rule}

Réponds UNIQUEMENT avec ce JSON valide :
{{
  "search_block": "<bloc exact du code original>",
  "replace_block": "<bloc corrigé>",
  "explanation": "<explication courte du correctif>",
  "strategy": "minimal_replace" | "guard_condition" | "resource_context" | "security_hardening" | "refactor_local",
  "confidence": <float entre 0.5 et 1.0>{test_key}
}}"""

    @staticmethod
    def _deterministic_fix(candidate: DefectCandidate, source_code: str) -> dict | None:
        """Nom courant de la stdlib non importé (F821) : correctif connu, sans LLM (rapide, reproductible)."""
        if patch_guards.is_dependency(candidate):
            from analyzer.dependency_audit import upgrade
            line = upgrade(candidate)
            return line and {"search_block": line[0], "replace_block": line[1], "strategy": "", "confidence": 0.95,
                             "explanation": f"Version sans vulnérabilité connue ({candidate.fixed_version}), sans IA.",
                             "engine": "Déterministe [OSV]"}
        if candidate.language.lower() != "python":
            return None
        if patch_guards.is_tool_only(candidate):
            style = patch_guards.ruff_style_fix(
                source_code.replace("\r\n", "\n"), candidate.linter_rule or "", candidate.line_start)
            return style and {"search_block": style[0], "replace_block": style[1], "strategy": "", "confidence": 0.95,
                              "explanation": f"Mise en forme corrigée par Ruff ({candidate.linter_rule}), sans IA.",
                              "engine": "Déterministe [Ruff]"}
        text = f"{candidate.linter_rule or ''} {candidate.description or ''}".lower()
        if not (re.match(r"\s*f82[123]", (candidate.linter_rule or "").lower())
                or re.search(r"non défini|non importé|undefined|not defined|nameerror|sans avoir été importé", text)):
            return None
        fix = patch_guards.stdlib_import_fix(source_code.replace("\r\n", "\n"), candidate.code_snippet or "")
        if fix is None:
            return None
        search, replace, names = fix
        return {"search_block": search, "replace_block": replace, "strategy": "",
                "explanation": f"Import manquant ajouté : {', '.join(names)} (correctif déterministe).",
                "confidence": 0.95}

    def _locate_block(
        self, source: str, search: str, replace: str, line_hint: int
    ) -> tuple[str, str] | None:
        """
        Retourne (search, replace) où `search` apparaît EXACTEMENT une fois dans
        `source`, au plus près de `line_hint`. None si le bloc est introuvable.
        """
        src_lines = source.split("\n")
        search_lines = search.strip("\n").split("\n")
        replace_lines = replace.strip("\n").split("\n") if replace.strip() else []
        # Retirer les lignes identiques en tête et en fin (search == replace) :
        # le patch reste minimal, et une ligne de contexte inventée par le LLM
        # (ex: '}' alors que le fichier contient '} catch (...) {') ne bloque plus.
        while (
            len(search_lines) > 1 and len(replace_lines) > 1
            and search_lines[-1].strip() == replace_lines[-1].strip()
        ):
            search_lines, replace_lines = search_lines[:-1], replace_lines[:-1]
        while (
            len(search_lines) > 1 and len(replace_lines) > 1
            and search_lines[0].strip() == replace_lines[0].strip()
        ):
            search_lines, replace_lines = search_lines[1:], replace_lines[1:]

        n = len(search_lines)
        wanted = [l.rstrip() for l in search_lines]

        # Positions (0-indexées) où le bloc correspond, espaces de fin ignorés
        matches = [
            i for i in range(len(src_lines) - n + 1)
            if [l.rstrip() for l in src_lines[i:i + n]] == wanted
        ]
        if not matches:
            # 2e passe : les LLM (surtout les petits modèles) perdent souvent
            # l'indentation d'origine (tabulations, espaces mélangés). On compare
            # sans indentation, puis on réindente le replace_block.
            wanted_stripped = [l.strip() for l in search_lines]
            matches = [
                i for i in range(len(src_lines) - n + 1)
                if [l.strip() for l in src_lines[i:i + n]] == wanted_stripped
            ]
            if not matches:
                return None
            first = min(matches, key=lambda i: abs((i + 1) - line_hint))
            replace_lines = self._reindent(
                replace_lines, search_lines, src_lines[first:first + n]
            )

        # Occurrence la plus proche de la ligne du défaut (1-indexée)
        orig_start = min(matches, key=lambda i: abs((i + 1) - line_hint))
        start, end = orig_start, orig_start + n  # end exclusif

        # Élargir avec le contexte voisin jusqu'à unicité dans le fichier.
        # On compte les sous-chaînes (et pas seulement les lignes entières) car
        # IsolatedPatcher applique le patch par str.replace(..., 1).
        while True:
            block = "\n".join(src_lines[start:end])
            if source.count(block) == 1:
                break
            if start == 0 and end == len(src_lines):
                return None  # impossible à rendre unique
            if start > 0:
                start -= 1
            if end < len(src_lines):
                end += 1

        before = src_lines[start:orig_start]
        after = src_lines[orig_start + n:end]
        new_search = "\n".join(src_lines[start:end])
        new_replace = "\n".join(before + replace_lines + after)
        return new_search, new_replace

    @staticmethod
    def _reindent(
        replace_lines: list[str], llm_search: list[str], original: list[str]
    ) -> list[str]:
        """
        Réapplique l'indentation réelle du fichier au replace_block du LLM.
        - Ligne inchangée par rapport au search_block -> ligne d'origine exacte.
        - Ligne nouvelle/modifiée -> indentation de base du fichier + indentation
          relative proposée par le LLM.
        """
        def indent(s: str) -> str:
            return s[: len(s) - len(s.lstrip())]

        non_empty = [l for l in llm_search if l.strip()]
        llm_base = min((indent(l) for l in non_empty), key=len, default="")
        orig_non_empty = [l for l in original if l.strip()]
        orig_base = indent(orig_non_empty[0]) if orig_non_empty else ""

        by_content: dict[str, str] = {}
        for llm_line, orig_line in zip(llm_search, original):
            by_content.setdefault(llm_line.strip(), orig_line)

        result = []
        for idx, line in enumerate(replace_lines):
            key = line.strip()
            if not key:
                # Ligne vide : conserver l'originale (avec ses espaces) si elle l'était
                keep = idx < len(original) and not original[idx].strip()
                result.append(original[idx] if keep else "")
            elif idx < len(llm_search) and llm_search[idx].strip() == key:
                result.append(original[idx])          # même position, inchangée
            elif key in by_content:
                result.append(by_content[key])        # ligne déplacée, inchangée
            else:
                rel = line[len(llm_base):] if line.startswith(llm_base) else line.lstrip()
                result.append(orig_base + rel)
        return result

    @staticmethod
    def _safe_confidence(value, default: float) -> float:
        """Convertit la confiance du LLM en float borné ; valeur par défaut si invalide."""
        try:
            conf = float(value)
        except (TypeError, ValueError):
            conf = float(default)
        return min(1.0, max(0.0, conf))

    def _intent(self, candidate: DefectCandidate, source_code: str, window: tuple[int, int]) -> str:
        """Contexte d'intention (docstring, fonction entière, appels, tests) ; vide si non Python ou indisponible."""
        if not getattr(settings, "REPAIR_INTENT_CONTEXT", True) or (candidate.language or "").lower() != "python":
            return ""
        try:
            return intent_context.build(source_code, candidate.line_start, getattr(self, "repo_root", None),
                                        candidate.file_path, window)
        except Exception as exc:  # noqa: BLE001 - jamais bloquant
            print(f"⚠️ Contexte d'intention indisponible : {exc}")
            return ""

    def _extract_window(
        self, code: str, line_start: int, line_end: int, radius: int = 20
    ) -> tuple[str, int, int]:
        lines = code.splitlines()
        start = max(1, line_start - radius)
        end = min(len(lines), line_end + radius)
        return "\n".join(lines[start - 1 : end]), start, end

    def _compute_unified_diff(self, original: str, patched: str, file_path: str) -> str:
        # StringIO coupe seulement sur \n, comme git ; splitlines coupe aussi sur un saut de page
        diff = difflib.unified_diff(
            list(io.StringIO(original)),
            list(io.StringIO(patched)),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
        )
        return "".join(l if l.endswith("\n") else f"{l}\n\\ No newline at end of file\n" for l in diff)

    def _check_syntax(self, code: str, language: str) -> bool:
        if language.lower() == "python":
            try:
                compile(code, "patch", "exec", dont_inherit=True)   # ast.parse accepte `continue` ou `return` mal placés
                return True
            except (SyntaxError, ValueError):
                return False
        # Pour JS/Java/Go : non vide et accolades équilibrées en pré-vérification
        return bool(code.strip()) and code.count("{") == code.count("}")

    @staticmethod
    def _python_module_path(file_path: str) -> str:
        """'src/shop/pricing.py' -> 'shop.pricing' (le sandbox met /sandbox et /sandbox/src dans PYTHONPATH)."""
        parts = list(Path(file_path.replace("\\", "/")).with_suffix("").parts)
        if parts and parts[0] == "src" and len(parts) > 1:
            parts = parts[1:]
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)

    def _repro_test_rule(self, candidate: DefectCandidate, source_code: str = "") -> str:
        """Consigne du test de reproduction : il doit ÉCHOUER avant le patch et PASSER après (US06)."""
        if candidate.language.lower() != "python":
            return ("test unitaire qui ÉCHOUE sur le code actuel et PASSE avec ton correctif.")
        externals = patch_guards.script_modules(source_code, candidate.file_path) if source_code else None
        if externals is not None:
            folder = Path(self.repo_root or ".") / Path(candidate.file_path).parent
            # un module voisin du dépôt n'est pas « externe » : le vrai doit être chargé
            externals = [m for m in externals if not (folder / f"{m.split('.')[0]}.py").is_file()
                         and not (folder / m.split(".")[0]).is_dir()]
            return self._script_test_rule(candidate.file_path, patch_guards.stub_code(source_code, externals))
        module = self._python_module_path(candidate.file_path)
        return (
            "test pytest autonome qui ÉCHOUE sur le code actuel et PASSE avec ton correctif "
            "(il sera exécuté AVANT puis APRÈS le patch, depuis la racine du dépôt).\n"
            f"   - Importe le code testé ainsi : from {module} import <nom>\n"
            "   - Appelle le vrai code (aucun mock de la fonction corrigée) et vérifie le comportement "
            "attendu par une assertion précise (valeur, exception levée, état après plusieurs appels...).\n"
            f"   - INTERDIT de remplacer le module testé dans sys.modules (pas de sys.modules['{module}'] = ...) "
            "ni de simuler tout un framework : le test doit importer le vrai module.\n"
            "   - Si une dépendance tierce n'est pas installable ou rend l'import impossible, renvoie \"\" "
            "(le défaut passera en revue humaine) plutôt qu'un test fragile.\n"
            "   - Si le défaut n'a aucun effet observable à l'exécution (pur style/qualité), renvoie \"\"."
        )

    @staticmethod
    def _script_test_rule(file_path: str, stubs: str) -> str:
        """Script qu'un `import` ne peut pas charger : on exécute le VRAI fichier, seuls les modules externes sont simulés."""
        path = file_path.replace("\\", "/")
        folder = path.rpartition("/")[0] or "."
        return f"""test pytest autonome qui ÉCHOUE sur le code actuel et PASSE avec le correctif (exécuté depuis la racine du dépôt).
   - Ce fichier est un SCRIPT : `from ... import` est impossible. Commence ton test par CE CODE, recopié tel quel :
import importlib.util, sys, types
import pytest
from unittest.mock import MagicMock
{stubs}
def charger(monkeypatch):
    monkeypatch.syspath_prepend({folder!r})
    spec = importlib.util.spec_from_file_location("cible", {path!r})
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
   - Puis écris `def test_...(monkeypatch):` : appelle simuler(monkeypatch), configure les retours que lit le script
     (ex. sys.modules["requests"].get.return_value.status_code = 200, ....json.return_value = {{...}}), puis charger(monkeypatch).
     Ces modules simulés remplacent le réseau, l'écran et les paquets absents de la sandbox.
   - input() : monkeypatch.setattr("builtins.input", lambda *a: next(reponses)). Boucle infinie : fais lever une exception
     par un appel simulé. time.sleep : à neutraliser.
   - `if __name__ == "__main__"` ne s'exécute pas : appelle les fonctions du module chargé.
   - Termine par un assert précis sur l'EFFET du vrai code. Exemples : l'appel réseau simulé a reçu un `timeout` non nul ;
     la clé d'API envoyée est celle de la variable d'environnement posée par monkeypatch.setenv ; une URL file:// est refusée
     (pytest.raises) ; la valeur reste inchangée si l'utilisateur annule. N'exige pas un détail que le correctif attendu ne garantit pas.
   - Si le comportement signalé est en fait correct, ou si rien n'est observable, renvoie \"\"."""

    def _default_repro_test_path(self, file_path: str, language: str) -> str:
        stem = re.sub(r"\W", "_", Path(file_path).stem)
        ext_map = {
            "python":     f"tests/test_repro_{stem}.py",
            "javascript": f"tests/repro_{stem}.test.js",
            "java":       f"src/test/java/Repro{stem.capitalize()}Test.java",
            "go":         f"{stem}_repro_test.go",
        }
        return ext_map.get(language.lower(), f"tests/test_repro_{stem}.py")

    def _parse_llm_json(self, raw: str) -> dict:
        return parse_json_object(raw)
