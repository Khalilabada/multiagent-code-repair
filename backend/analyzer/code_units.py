"""
Découpage du code par FONCTION pour la détection LLM (A3.3).

Constat mesuré sur 4 vrais bugs historiques (boltons, more-itertools) :
  - lus par morceaux de 6 000 caractères, en se limitant aux 5 premiers, les bugs situés plus loin dans
    les gros fichiers (lignes 1476, 3487, 4282) n'étaient jamais montrés au LLM ;
  - montrés fonction par fonction, le meilleur modèle gratuit les trouve tous les 4.
D'où : des morceaux alignés sur les fonctions (jamais une fonction coupée en deux), et un choix des
morceaux par RISQUE plutôt que par position dans le fichier.
"""
from __future__ import annotations

import ast
import re

# Motifs où se cachent les erreurs de logique : bornes, comparaisons, valeurs « fausses », None, divisions, exceptions
_RISK = re.compile(
    r"<=|>=|(?<![<>=!-])[<>](?![<>=])|\blen\(|\brange\(|[-+]\s*1\b|//|(?<![/*])/(?![/=*])"
    r"|\bis (?:not )?None\b|\bif not\b|\bif \w+ else\b|\bor\b|\bexcept\b|\[-?\d*:-?\d*\]"
)


def _code_only(code: str) -> str:
    """Le code sans chaînes ni commentaires : les exemples `>>>` des docstrings ne sont pas des comparaisons."""
    import io
    import tokenize
    try:
        kept = [tok.string for tok in tokenize.generate_tokens(io.StringIO(code).readline)
                if tok.type not in (tokenize.STRING, tokenize.COMMENT)
                and tok.type != getattr(tokenize, "FSTRING_MIDDLE", -1)]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return code
    return " ".join(kept)


def risk_score(code: str) -> float:
    """Densité de motifs risqués dans le VRAI code (chaînes et commentaires exclus), pour 100 jetons.
    Sert à choisir quoi montrer au LLM quand le budget d'appels est limité."""
    body = _code_only(code)
    tokens = max(1, len(body.split()))
    return 100.0 * len(_RISK.findall(body)) / max(tokens, 50)


def reading_order(risks: list[float], dates: list[int]) -> list[int]:
    """Indices des morceaux, à lire d'abord en tête : somme des rangs « risque » et « modifié récemment ».
    Mesuré sur 55 vrais bugs de 6 dépôts : bug parmi les 40 premiers morceaux 38 fois, contre 26 quand les morceaux
    signalés par Ruff passaient en tête (surtout du style) et 36 avec le risque seul."""
    def ranks(values: list) -> list[int]:
        first: dict = {}
        for position, value in enumerate(sorted(values, reverse=True)):
            first.setdefault(value, position)   # valeurs égales : même rang
        return [first[v] for v in values]
    total = [a + b for a, b in zip(ranks(risks), ranks(dates))]
    return sorted(range(len(risks)), key=lambda i: (total[i], -risks[i]))


def _split_lines(code: str, max_chars: int, base: int = 0) -> list[tuple[int, str]]:
    """Repli : morceaux de <= max_chars sur des frontières de lignes. Retourne [(décalage de lignes, morceau)]."""
    chunks, current, size, start = [], [], 0, 0
    for i, line in enumerate(code.splitlines(keepends=True)):
        if current and size + len(line) > max_chars:
            chunks.append((base + start, "".join(current)))
            current, size, start = [], 0, i
        current.append(line)
        size += len(line)
    if current:
        chunks.append((base + start, "".join(current)))
    return chunks


def _boundaries(tree: ast.Module, max_chars: int, lines: list[str]) -> list[int]:
    """Débuts (0-indexés) des unités : instructions de module, et méthodes des classes trop longues."""
    def start(node) -> int:
        decorators = getattr(node, "decorator_list", None) or []
        return min([node.lineno] + [d.lineno for d in decorators]) - 1

    def size(node) -> int:
        return sum(len(line) for line in lines[start(node):node.end_lineno])

    cuts: list[int] = []
    for node in tree.body:
        cuts.append(start(node))
        if isinstance(node, ast.ClassDef) and size(node) > max_chars:
            cuts += [start(m) for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
    return sorted(set(cuts))


def split_units(code: str, max_chars: int) -> list[tuple[int, str]]:
    """
    Découpe un fichier Python en morceaux de <= max_chars alignés sur les fonctions et méthodes.
    Les petites unités voisines sont regroupées ; une unité trop longue reste seule (ou est coupée par lignes
    si elle dépasse 3 fois la limite). Code non analysable : repli sur un découpage par lignes.
    Retourne [(décalage de lignes, morceau)] dans l'ordre du fichier.
    """
    if len(code) <= max_chars:
        return [(0, code)]
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return _split_lines(code, max_chars)
    lines = code.splitlines(keepends=True)
    cuts = _boundaries(tree, max_chars, lines)
    if not cuts:
        return _split_lines(code, max_chars)
    cuts[0] = 0                                    # en-tête du fichier (docstring, commentaires) avec la 1re unité
    segments = [(a, b) for a, b in zip(cuts, cuts[1:] + [len(lines)]) if b > a]

    chunks: list[tuple[int, str]] = []
    cur_start, cur_text = None, ""
    for a, b in segments:
        text = "".join(lines[a:b])
        if cur_start is not None and len(cur_text) + len(text) > max_chars:
            chunks.append((cur_start, cur_text))
            cur_start, cur_text = None, ""
        if len(text) > 3 * max_chars:              # fonction géante : découpage par lignes
            chunks += _split_lines(text, max_chars, base=a)
            continue
        if cur_start is None:
            cur_start = a
        cur_text += text
    if cur_start is not None:
        chunks.append((cur_start, cur_text))
    return chunks
