"""
backend/api/github_pr.py
Création d'une Pull Request à partir des corrections ACCEPTÉES par un humain (CdC §8 : l'approbation
humaine reste requise avant toute intégration). Le dépôt d'origine n'est modifié que sur une NOUVELLE
branche ; la fusion reste une décision humaine.

Aucun appel réseau sans GITHUB_TOKEN ; le jeton n'est jamais journalisé ni renvoyé.
"""

import base64
import re
import time
from typing import Any, Optional

from repair.patch_guards import insert_imports

API = "https://api.github.com"
_REPO = re.compile(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", re.IGNORECASE)


class GitHubError(Exception):
    pass


def parse_repo(url: str) -> tuple[str, str]:
    m = _REPO.search(url.strip())
    if not m:
        raise GitHubError(f"URL GitHub non reconnue : {url}")
    return m.group(1), m.group(2)


def apply_patch_to_text(text: str, patch: Any) -> str:
    """Applique un RepairPatch à un texte (mêmes règles que l'application en sandbox)."""
    eol = "\r\n" if "\r\n" in text else "\n"
    content = text.replace("\r\n", "\n")
    search = patch.search_block.replace("\r\n", "\n")
    if content.count(search) != 1:
        raise GitHubError(f"Bloc à remplacer introuvable ou ambigu dans {patch.file_path}")
    out = content.replace(search, patch.replace_block.replace("\r\n", "\n"), 1)
    if patch.add_imports:
        out = insert_imports(out, patch.add_imports)
    return out.replace("\n", eol) if eol != "\n" else out


def build_body(job_id: str, items: list[dict]) -> str:
    rows = "\n".join(f"| {i['defect_id']} | `{i['file']}` | {i['level'] or '-'} | {i['explanation'][:120]} |"
                     for i in items)
    return ("Corrections proposées par le système multi-agent (analyse `" + job_id + "`) et "
            "**approuvées par un humain**.\n\n| Défaut | Fichier | Niveau de preuve | Explication |\n|---|---|---|---|\n"
            f"{rows}\n\nNiveaux : L3 = test rouge→vert sans régression ; L2 = rouge→vert, régressions "
            "partiellement vérifiées ; L1/L0 = non prouvé. **Relisez le diff avant de fusionner.**")


class GitHubPR:
    def __init__(self, token: str, session: Optional[Any] = None):
        if not token:
            raise GitHubError("GITHUB_TOKEN non configuré.")
        if session is None:
            import requests
            session = requests.Session()
        self.s = session
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28"}

    def _call(self, method: str, path: str, **kw) -> dict:
        r = self.s.request(method, f"{API}{path}", headers=self.headers, timeout=30, **kw)
        if r.status_code >= 400:
            try:
                msg = r.json().get("message", "")
            except Exception:  # noqa: BLE001
                msg = ""
            raise GitHubError(f"GitHub {method} {path.split('?')[0]} -> {r.status_code} {msg}".strip())
        return r.json()

    def create_pull_request(self, repo_url: str, patches: list, title: str, body: str,
                            base: Optional[str] = None, branch: Optional[str] = None) -> dict:
        owner, repo = parse_repo(repo_url)
        root = f"/repos/{owner}/{repo}"
        base = base or self._call("GET", root)["default_branch"]
        sha = self._call("GET", f"{root}/git/ref/heads/{base}")["object"]["sha"]
        branch = branch or f"multiagent-fix-{int(time.time())}"
        self._call("POST", f"{root}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": sha})

        by_file: dict[str, list] = {}
        for p in patches:
            by_file.setdefault(p.file_path.replace("\\", "/"), []).append(p)
        for path, file_patches in by_file.items():
            meta = self._call("GET", f"{root}/contents/{path}?ref={branch}")
            text = base64.b64decode(meta["content"]).decode("utf-8")
            for p in file_patches:
                text = apply_patch_to_text(text, p)
            ids = ", ".join(p.defect_id for p in file_patches)
            self._call("PUT", f"{root}/contents/{path}", json={
                "message": f"fix({path}): {ids}", "branch": branch, "sha": meta["sha"],
                "content": base64.b64encode(text.encode("utf-8")).decode("ascii")})
        pr = self._call("POST", f"{root}/pulls", json={"title": title, "head": branch, "base": base, "body": body})
        return {"url": pr["html_url"], "number": pr["number"], "branch": branch, "base": base}
