
import os
import shutil
import subprocess
import tempfile
from typing import Optional


class RepoLoaderError(Exception):
    """Exception personnalisée pour les erreurs de RepoLoader."""
    pass


class RepoLoader:
    
    def __init__(self, base_workspace_dir: Optional[str] = "workspace_temp"):
        self.base_workspace_dir = base_workspace_dir
        if self.base_workspace_dir:
            os.makedirs(self.base_workspace_dir, exist_ok=True)

    def clone_repository(self, repo_url_or_path: str, branch: Optional[str] = None) -> tuple[str, str]:
        """
        Clone un dépôt GitHub distant ou copie un dépôt local dans un dossier isolé éphémère.
        """
        # Création d'un dossier temporaire unique et isolé
        temp_dir = tempfile.mkdtemp(prefix="sandbox_", dir=self.base_workspace_dir)

        try:
            # Cas 1 : URL Git distante
            if repo_url_or_path.startswith(("http://", "https://", "git@")):
                cmd = ["git", "clone", "--depth", "1"]
                if branch:
                    cmd.extend(["--branch", branch])
                cmd.extend([repo_url_or_path, temp_dir])

                result = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=120
                )

                if result.returncode != 0:
                    raise RepoLoaderError(f"Échec du clone Git : {result.stderr.strip()}")

            # Cas 2 : Dossier local (très pratique pour tester rapidement)
            elif os.path.isdir(repo_url_or_path):
                shutil.rmtree(temp_dir)
                shutil.copytree(repo_url_or_path, temp_dir)

            else:
                raise RepoLoaderError(f"Cible invalide : '{repo_url_or_path}' n'est ni une URL ni un dossier.")

            # Récupération du hash du commit
            commit_hash = self.get_head_commit_hash(temp_dir)
            return temp_dir, commit_hash

        except subprocess.TimeoutExpired:
            self.cleanup(temp_dir)
            raise RepoLoaderError(f"Timeout (délai dépassé) lors du clonage de {repo_url_or_path}.")
        except Exception as e:
            self.cleanup(temp_dir)
            if not isinstance(e, RepoLoaderError):
                raise RepoLoaderError(f"Erreur inattendue : {str(e)}") from e
            raise

    def get_head_commit_hash(self, repo_dir: str) -> str:
        """Extrait le commit hash HEAD."""
        try:
            cmd = ["git", "-C", repo_dir, "rev-parse", "HEAD"]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
            return res.stdout.strip()
        except Exception:
            return "unknown_commit"

    def cleanup(self, target_dir: str) -> None:
        """Supprime le dossier temporaire pour libérer l'espace disque."""
        if target_dir and os.path.exists(target_dir):
            try:
                shutil.rmtree(target_dir)
            except Exception:
                subprocess.run(["rmdir", "/S", "/Q", target_dir], shell=True, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    # Petit test de validation immédiat
    loader = RepoLoader()
    test_repo = "https://github.com/Khalilabada/miniprojet-cloud.git"
    print(f"Test du RepoLoader sur : {test_repo}")
    try:
        path, commit = loader.clone_repository(test_repo)
        print(f" Cloné avec succès dans : {path}")
        print(f" Commit HEAD : {commit}")
        loader.cleanup(path)
        print(" Dossier temporaire nettoyé avec succès.")
    except Exception as err:
        print(f" Erreur : {err}")