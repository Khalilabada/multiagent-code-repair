"""
backend/rag/dynamic_memory.py
US07 — RAG dynamique : mémoire des corrections validées.

  A4.2 : stocker dans ChromaDB UNIQUEMENT les corrections certifiées par US06
         (ACCEPTED, test de repro rouge -> vert, aucune régression) — Anti-Piège 3 :
         un patch non prouvé ne doit jamais devenir un exemple pour le LLM.
  A4.3 : retrouver les expériences validées similaires à un nouveau défaut pour
         guider le Repair Agent (PatchGenerator).

Responsable : Azza Jaziri
"""

import hashlib
import json
import sys
from pathlib import Path
from typing import Optional

import chromadb
from chromadb.config import Settings as ChromaSettings

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings
from core.schemas import (
    DefectAnalysis,
    DefectCandidate,
    RepairExperience,
    RepairPatch,
    ValidationResult,
    ValidationVerdict,
)


def certification_issue(patch: RepairPatch, validation: ValidationResult) -> Optional[str]:
    """
    Retourne None si la correction est certifiée (mémorisable), sinon la raison du refus.
    Critères (Anti-Piège 3) : verdict ACCEPTED, repro ROUGE avant et VERT après,
    aucune régression, et validation portant bien sur CE patch.
    """
    if validation.patch_id != patch.patch_id or validation.defect_id != patch.defect_id:
        return (f"validation {validation.patch_id}/{validation.defect_id} ne correspond pas "
                f"au patch {patch.patch_id}/{patch.defect_id}")
    if validation.verdict != ValidationVerdict.ACCEPTED:
        return f"verdict {validation.verdict.value} (seul ACCEPTED est mémorisé)"
    if validation.regression_found or validation.regressed_tests:
        return "régression détectée"
    if validation.repro_test_before or not validation.repro_test_after:
        return "le test de reproduction n'a pas prouvé la correction (rouge -> vert)"
    if not patch.repro_test_code.strip() or not patch.search_block.strip():
        return "patch sans test de reproduction ou sans bloc à remplacer"
    return None


def defect_query_text(candidate: DefectCandidate, analysis: Optional[DefectAnalysis]) -> str:
    """Requête de recherche construite comme RepairExperience.to_rag_text (même forme -> meilleure similarité)."""
    parts = [
        f"Langage: {candidate.language}",
        f"Type: {candidate.defect_type.value}"
        + (f" | Règle: {candidate.linter_rule}" if candidate.linter_rule else "")
        + (f" | {analysis.cwe_id}" if analysis and analysis.cwe_id else ""),
        f"Défaut: {candidate.description}",
    ]
    if analysis:
        parts.append(f"Cause racine: {analysis.root_cause}")
    parts.append(f"Code erroné:\n{candidate.code_snippet}")
    return "\n".join(parts)


class DynamicRepairMemory:
    """Mémoire d'expériences de réparation persistée dans ChromaDB."""

    def __init__(self, persist_dir: Optional[str] = None, collection_name: Optional[str] = None):
        if persist_dir:
            self.persist_dir = Path(persist_dir).resolve()
        else:
            self.persist_dir = Path(__file__).resolve().parent.parent / settings.CHROMA_PERSIST_DIR
        self.persist_dir.mkdir(parents=True, exist_ok=True)

        self.client = chromadb.PersistentClient(
            path=str(self.persist_dir),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        self.collection_name = collection_name or settings.CHROMA_DYNAMIC_COLLECTION
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={"description": "Mémoire dynamique : corrections validées par les tests (US07)"},
        )
        # Mémoire NÉGATIVE (CdC §7.2) : corrections rejetées, identifiées comme telles et jamais mélangées
        # aux corrections certifiées. Elle sert à ne pas reproposer une approche déjà refusée.
        self.rejected = self.client.get_or_create_collection(
            name=f"{self.collection_name}_rejected",
            metadata={"description": "Corrections REJETÉES (revue ou tests) : approches à ne pas reproposer"},
        )

    # ------------------------------------------------------------------
    # A4.2 — Stockage
    # ------------------------------------------------------------------

    @staticmethod
    def make_experience_id(language: str, file_path: str, search_block: str, replace_block: str) -> str:
        """ID déterministe : rejouer la même correction met à jour l'expérience au lieu de la dupliquer."""
        norm = lambda s: "\n".join(line.rstrip() for line in s.strip().splitlines())
        key = "\x00".join([language.lower(), file_path.replace("\\", "/"), norm(search_block), norm(replace_block)])
        return "EXP-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]

    def build_experience(
        self,
        candidate: DefectCandidate,
        analysis: DefectAnalysis,
        patch: RepairPatch,
        validation: ValidationResult,
        repo_url: str = "",
    ) -> RepairExperience:
        return RepairExperience(
            experience_id      = self.make_experience_id(candidate.language, patch.file_path,
                                                         patch.search_block, patch.replace_block),
            language           = candidate.language.lower(),
            defect_type        = candidate.defect_type,
            linter_rule        = candidate.linter_rule,
            cwe_id             = analysis.cwe_id,
            defect_description = candidate.description,
            root_cause         = analysis.root_cause,
            file_path          = patch.file_path,
            search_block       = patch.search_block,
            replace_block      = patch.replace_block,
            unified_diff       = patch.unified_diff,
            explanation        = patch.explanation,
            strategy           = patch.strategy.value,
            repro_test_code    = patch.repro_test_code,
            verdict            = validation.verdict,
            tests_passed_after = validation.tests_passed_after,
            repo_url           = repo_url,
            model_used         = patch.model_used,
        )

    def record(
        self,
        candidate: DefectCandidate,
        analysis: DefectAnalysis,
        patch: RepairPatch,
        validation: ValidationResult,
        repo_url: str = "",
    ) -> tuple[Optional[RepairExperience], str]:
        """
        Mémorise la correction si elle est certifiée par US06.
        Retourne (expérience, message) — expérience = None si refusée.
        """
        issue = certification_issue(patch, validation)
        if issue:
            return None, f"Non mémorisé : {issue}."
        experience = self.store(self.build_experience(candidate, analysis, patch, validation, repo_url))
        suffix = f" (revalidée {experience.validation_count} fois)" if experience.validation_count > 1 else ""
        return experience, f"Mémorisé : {experience.experience_id}{suffix}."

    def store(self, experience: RepairExperience) -> RepairExperience:
        """Upsert d'une expérience déjà certifiée (seul point d'écriture de la collection). Retourne la version stockée."""
        if experience.verdict != ValidationVerdict.ACCEPTED:
            raise ValueError("Anti-Piège 3 : seules les expériences ACCEPTED sont stockées.")
        previous = self.get(experience.experience_id)
        if previous is not None:
            # Même correction revalidée : on garde la provenance d'origine et on compte la revalidation
            experience = experience.model_copy(update={
                "created_at"      : previous.created_at,
                "repo_url"        : previous.repo_url or experience.repo_url,
                "validation_count": previous.validation_count + 1,
            })
        self.collection.upsert(
            ids=[experience.experience_id],
            documents=[experience.to_rag_text()],
            metadatas=[{
                "language"        : experience.language,
                "defect_type"     : experience.defect_type.value,
                "linter_rule"     : experience.linter_rule or "NONE",
                "cwe_id"          : experience.cwe_id or "NONE",
                "verdict"         : experience.verdict.value,
                "file_path"       : experience.file_path,
                "repo_url"        : experience.repo_url,
                "model_used"      : experience.model_used,
                "validation_count": experience.validation_count,
                "created_at"      : experience.created_at.isoformat(),
                # Payload complet pour reconstruire l'expérience à la lecture
                "experience_json" : experience.model_dump_json(),
            }],
        )
        return experience

    def count(self) -> int:
        return self.collection.count()

    # ------------------------------------------------------------------
    # Mémoire négative : corrections rejetées
    # ------------------------------------------------------------------

    def record_rejection(self, candidate: DefectCandidate, analysis: Optional[DefectAnalysis],
                         patch: RepairPatch, reason: str, repo_url: str = "") -> str:
        """Mémorise une correction REJETÉE avec la raison du refus. Retourne l'identifiant (REJ-...)."""
        rid = self.make_experience_id(candidate.language, patch.file_path,
                                      patch.search_block, patch.replace_block).replace("EXP-", "REJ-", 1)
        payload = {
            "rejection_id": rid, "status": "REJECTED", "language": candidate.language.lower(),
            "defect_type": candidate.defect_type.value, "linter_rule": candidate.linter_rule or "",
            "defect_description": candidate.description, "file_path": patch.file_path,
            "search_block": patch.search_block, "replace_block": patch.replace_block,
            "reason": (reason or "")[:600], "repo_url": repo_url,
        }
        self.rejected.upsert(
            ids=[rid], documents=[defect_query_text(candidate, analysis)],
            metadatas=[{"language": payload["language"], "status": "REJECTED",
                        "linter_rule": payload["linter_rule"] or "NONE", "payload": json.dumps(payload, ensure_ascii=False)}],
        )
        return rid

    def count_rejected(self) -> int:
        return self.rejected.count()

    def retrieve_rejections(self, candidate: DefectCandidate, analysis: Optional[DefectAnalysis] = None,
                            n_results: int = 2, max_distance: Optional[float] = None) -> list[dict]:
        """Corrections rejetées les plus proches du défaut (même langage, sous le seuil de distance)."""
        total = self.rejected.count()
        if total == 0:
            return []
        max_distance = settings.DYNAMIC_RAG_MAX_DISTANCE if max_distance is None else max_distance
        res = self.rejected.query(query_texts=[defect_query_text(candidate, analysis)],
                                  n_results=min(n_results, total),
                                  where={"language": candidate.language.lower().strip()},
                                  include=["metadatas", "distances"])
        out: list[dict] = []
        for meta, dist in zip((res.get("metadatas") or [[]])[0], (res.get("distances") or [[]])[0]):
            if dist is None or dist > max_distance:
                continue
            try:
                out.append(json.loads(meta["payload"]))
            except (KeyError, ValueError):
                continue
        return out

    @staticmethod
    def format_rejections_for_prompt(rejections: list[dict]) -> str:
        """Bloc « approches déjà REFUSÉES » injecté dans le prompt de réparation (vide si aucune)."""
        if not rejections:
            return ""
        blocks = []
        for i, r in enumerate(rejections, 1):
            blocks.append(
                f"--- [CORRECTION DÉJÀ REFUSÉE {i}] {r['rejection_id']} | {r['defect_type']} ---\n"
                f"Défaut  : {r['defect_description']}\n"
                f"Remplacement refusé :\n{r['replace_block']}\n"
                f"Raison du refus : {r['reason']}\n"
                "Ne reproposer PAS cette approche : en choisir une différente.\n")
        return "\n".join(blocks)

    def get(self, experience_id: str) -> Optional[RepairExperience]:
        res = self.collection.get(ids=[experience_id], include=["metadatas"])
        if not res["ids"]:
            return None
        return RepairExperience.model_validate_json(res["metadatas"][0]["experience_json"])

    # ------------------------------------------------------------------
    # A4.3 — Recherche d'expériences similaires
    # ------------------------------------------------------------------

    def retrieve(
        self,
        query: str,
        language: Optional[str] = None,
        n_results: Optional[int] = None,
        max_distance: Optional[float] = None,
    ) -> list[tuple[RepairExperience, float]]:
        """
        Expériences ACCEPTED les plus proches de `query`, du même langage,
        sous le seuil de distance (une expérience peu similaire induirait le LLM en erreur).
        Retourne [(expérience, distance)] triée par distance croissante.
        """
        total = self.collection.count()
        if total == 0:
            return []
        n_results = n_results or settings.DYNAMIC_RAG_TOP_K
        max_distance = settings.DYNAMIC_RAG_MAX_DISTANCE if max_distance is None else max_distance

        conditions = [{"verdict": ValidationVerdict.ACCEPTED.value}]
        if language:
            conditions.append({"language": language.lower().strip()})
        where = conditions[0] if len(conditions) == 1 else {"$and": conditions}

        res = self.collection.query(
            query_texts=[query],
            n_results=min(n_results, total),
            where=where,
            include=["metadatas", "distances"],
        )
        found: list[tuple[RepairExperience, float]] = []
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        for meta, dist in zip(metas, dists):
            if dist is None or dist > max_distance:
                continue
            try:
                found.append((RepairExperience.model_validate_json(meta["experience_json"]), float(dist)))
            except (KeyError, ValueError):
                continue
        return found

    def retrieve_for_defect(
        self,
        candidate: DefectCandidate,
        analysis: Optional[DefectAnalysis] = None,
        n_results: Optional[int] = None,
        max_distance: Optional[float] = None,
    ) -> list[tuple[RepairExperience, float]]:
        return self.retrieve(
            query=defect_query_text(candidate, analysis),
            language=candidate.language,
            n_results=n_results,
            max_distance=max_distance,
        )

    @staticmethod
    def format_context_for_prompt(experiences: list[tuple[RepairExperience, float]]) -> str:
        """Bloc few-shot injecté dans le prompt de réparation (vide si aucune expérience)."""
        if not experiences:
            return ""
        blocks = []
        for idx, (exp, dist) in enumerate(experiences, 1):
            blocks.append(
                f"--- [EXPÉRIENCE VALIDÉE {idx}] {exp.experience_id} | {exp.defect_type.value}"
                + (f" | {exp.linter_rule}" if exp.linter_rule else "")
                + f" | similarité {1.0 / (1.0 + dist):.2f} ---\n"
                f"Défaut      : {exp.defect_description}\n"
                f"Cause racine: {exp.root_cause}\n"
                f"Code erroné :\n{exp.search_block}\n"
                f"Code corrigé (validé par les tests, sans régression) :\n{exp.replace_block}\n"
                f"Test de reproduction validé :\n{exp.repro_test_code}\n"
            )
        return "\n".join(blocks)
