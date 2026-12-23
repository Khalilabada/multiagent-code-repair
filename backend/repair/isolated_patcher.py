"""
backend/repair/isolated_patcher.py
Tâche K2.3 (US05) : Application sécurisée des correctifs dans un environnement isolé
(copie sandbox / branche Git isolée) sans jamais modifier le dépôt original.
Responsable : Khalil Ben Abada
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.schemas import RepairPatch


class PatchApplicationResult(BaseModel):
    """Résultat de l'application d'un RepairPatch en environnement isolé."""
    success            : bool
    patch_id           : str
    defect_id          : str
    isolated_repo_path : str
    modified_file      : str | None = None
    repro_test_path    : str | None = None
    message            : str


_NEVER_COPY = {"venv", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
               ".tox", ".cache", "htmlcov", "workspace_temp"}


def copy_ignore(directory: str, names: list) -> set:
    """
    Ce qu'on ne copie JAMAIS dans un espace isolé : environnements virtuels et dossiers de dépendances commités par
    erreur dans le dépôt (cas réel : 11 660 fichiers de venv/ recopiés à chaque validation, plusieurs minutes perdues),
    caches. Un dossier contenant pyvenv.cfg est un environnement virtuel, quel que soit son nom.
    Ni aucun lien symbolique : il ferait copier un fichier de l'hôte (backend/.env) dans l'espace analysé.
    """
    skipped = {n for n in names if n in _NEVER_COPY or (Path(directory) / n).is_symlink()}
    for n in names:
        if n not in skipped and (Path(directory) / n / "pyvenv.cfg").is_file():
            skipped.add(n)
    return skipped


class IsolatedPatcher:
    """
    Applique un ou plusieurs RepairPatch dans un workspace isolé
    (worktree/copie dédiée) afin de préserver intact le dépôt original.
    """

    def __init__(self, base_workspace_dir: str = "workspace_temp"):
        self.base_workspace_dir = Path(base_workspace_dir)
        self.base_workspace_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Création & nettoyage d'environnement isolé
    # ------------------------------------------------------------------

    def create_isolated_workspace(
        self, source_repo_path: str, branch_name: str | None = None
    ) -> str:
        """
        Crée une copie isolée du dépôt source dans workspace_temp.
        Si le dépôt source est un repo Git avec HEAD valide, crée aussi
        une branche de réparation dédiée dans la copie isolée.
        """
        src = Path(source_repo_path).resolve()
        if not src.is_dir():
            raise FileNotFoundError(f"Dépôt source introuvable : {source_repo_path}")

        isolated_dir = Path(
            tempfile.mkdtemp(prefix="patch_iso_", dir=str(self.base_workspace_dir))
        )
        # copytree exige que la destination n'existe pas encore
        isolated_dir.rmdir()
        shutil.copytree(src, isolated_dir, ignore=copy_ignore)

        # Si dépôt Git valide, créer une branche isolée dans la copie
        if (isolated_dir / ".git").exists():
            target_branch = branch_name or f"repair/{isolated_dir.name}"
            subprocess.run(
                ["git", "-C", str(isolated_dir), "checkout", "-b", target_branch],
                capture_output=True,
                text=True,
            )

        return str(isolated_dir)

    def cleanup(self, isolated_repo_path: str) -> None:
        """Supprime l'environnement isolé après validation."""
        target = Path(isolated_repo_path)
        if not target.exists():
            return

        def _force_writable(func, path, _exc):
            # Windows : les objets .git sont en lecture seule et bloquent rmtree
            os.chmod(path, stat.S_IWRITE)
            func(path)

        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(target, onexc=_force_writable)
            else:
                shutil.rmtree(target, onerror=_force_writable)
        except OSError as e:
            print(f"⚠️ Nettoyage incomplet de {target} : {e}")

    # ------------------------------------------------------------------
    # Application du patch
    # ------------------------------------------------------------------

    def apply_patch(
        self,
        isolated_repo_path: str,
        patch: RepairPatch,
        write_repro_test: bool = True,
    ) -> PatchApplicationResult:
        """
        Applique le RepairPatch uniquement dans `isolated_repo_path`.
        Ne touche jamais au dépôt original.
        """
        root = Path(isolated_repo_path).resolve()
        target_file = (root / patch.file_path).resolve()

        # Sécurité anti Path Traversal
        try:
            target_file.relative_to(root)
        except ValueError:
            return PatchApplicationResult(
                success=False,
                patch_id=patch.patch_id,
                defect_id=patch.defect_id,
                isolated_repo_path=str(root),
                message=f"Chemin interdit hors sandbox : {patch.file_path}",
            )

        if not target_file.is_file():
            return PatchApplicationResult(
                success=False,
                patch_id=patch.patch_id,
                defect_id=patch.defect_id,
                isolated_repo_path=str(root),
                message=f"Fichier cible introuvable : {patch.file_path}",
            )

        # Lecture binaire : on refuse un fichier non UTF-8 plutôt que de le corrompre
        raw = target_file.read_bytes()
        try:
            original_text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return PatchApplicationResult(
                success=False,
                patch_id=patch.patch_id,
                defect_id=patch.defect_id,
                isolated_repo_path=str(root),
                message=f"Fichier non UTF-8, patch non appliqué : {patch.file_path}",
            )

        # On travaille en '\n' puis on restaure la fin de ligne d'origine (LF ou CRLF)
        eol = "\r\n" if "\r\n" in original_text else "\n"
        content = original_text.replace("\r\n", "\n")
        search_block = patch.search_block.replace("\r\n", "\n")
        replace_block = patch.replace_block.replace("\r\n", "\n")

        if search_block not in content:
            return PatchApplicationResult(
                success=False,
                patch_id=patch.patch_id,
                defect_id=patch.defect_id,
                isolated_repo_path=str(root),
                message="search_block introuvable dans le fichier cible.",
            )

        # Un bloc ambigu pourrait être appliqué au mauvais endroit : on refuse
        if content.count(search_block) > 1:
            return PatchApplicationResult(
                success=False,
                patch_id=patch.patch_id,
                defect_id=patch.defect_id,
                isolated_repo_path=str(root),
                message="search_block ambigu : plusieurs occurrences dans le fichier cible.",
            )

        # Remplacement minimal (1 seule occurrence)
        new_content = content.replace(search_block, replace_block, 1)
        if patch.add_imports and target_file.suffix == ".py":
            from repair.patch_guards import insert_imports
            new_content = insert_imports(new_content, patch.add_imports)
        if eol != "\n":
            new_content = new_content.replace("\n", eol)
        target_file.write_bytes(new_content.encode("utf-8"))

        repro_created: str | None = None
        if write_repro_test and patch.repro_test_code.strip() and patch.repro_test_file:
            repro_path = (root / patch.repro_test_file).resolve()
            try:
                repro_path.relative_to(root)
                repro_path.parent.mkdir(parents=True, exist_ok=True)
                repro_path.write_text(patch.repro_test_code, encoding="utf-8", newline="\n")
                repro_created = patch.repro_test_file
            except ValueError:
                pass

        return PatchApplicationResult(
            success=True,
            patch_id=patch.patch_id,
            defect_id=patch.defect_id,
            isolated_repo_path=str(root),
            modified_file=patch.file_path,
            repro_test_path=repro_created,
            message="Patch appliqué avec succès en environnement isolé.",
        )