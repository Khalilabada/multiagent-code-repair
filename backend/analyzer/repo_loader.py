
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from base64 import b64encode
from urllib.parse import urlparse


class RepoLoaderError(Exception):
    """Exception personnalisée pour les erreurs de RepoLoader."""
    pass


def explain_clone_error(stderr: str) -> str:
    """Message compréhensible pour les échecs de clonage les plus fréquents (le détail Git reste joint)."""
    err = (stderr or "").strip()
    low = err.lower()
    if any(k in low for k in ("repository not found", "authentication failed", "could not read username",
                              "terminal prompts disabled", "403", "permission denied")):
        reason = ("Dépôt introuvable ou privé : vérifiez l'URL, rendez le dépôt public, "
                  "ou activez CLONE_WITH_TOKEN avec un GITHUB_TOKEN qui a accès au dépôt.")
    elif any(k in low for k in ("could not resolve host", "failed to connect", "unable to access", "timed out")):
        reason = "GitHub est injoignable : vérifiez la connexion réseau."
    elif "remote branch" in low and "not found" in low:
        reason = "La branche demandée n'existe pas dans ce dépôt."
    else:
        reason = "Échec du clone Git."
    return f"{reason} (git : {err[:300]})" if err else reason


def token_for(url: str, settings) -> str:
    """Jeton à utiliser : seulement si activé, et seulement vers github.com en HTTPS (jamais envoyé ailleurs)."""
    if not (getattr(settings, "CLONE_WITH_TOKEN", False) and getattr(settings, "GITHUB_TOKEN", "")):
        return ""
    parsed = urlparse(url)
    return settings.GITHUB_TOKEN if parsed.scheme == "https" and parsed.hostname == "github.com" else ""


def token_env(token: str) -> dict[str, str]:
    """Le jeton passe par l'environnement de Git (en-tête HTTP), pas par la ligne de commande ni l'URL :
    il n'apparaît ni dans la liste des processus, ni dans .git/config du clone, ni dans les journaux."""
    basic = b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
    }


class RepoLoader:
    
    def __init__(self, base_workspace_dir: str | None = "workspace_temp"):
        self.base_workspace_dir = base_workspace_dir
        if self.base_workspace_dir:
            os.makedirs(self.base_workspace_dir, exist_ok=True)

    def clone_repository(self, repo_url_or_path: str, branch: str | None = None) -> tuple[str, str]:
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
                cmd.extend(["--single-branch", "--no-tags"])   # clone minimal, sans sous-modules
                cmd.extend([repo_url_or_path, temp_dir])

                # Aucune invite d'identifiants : sur un dépôt privé ou inexistant, Git échoue tout de suite
                # au lieu d'attendre une saisie (ou une fenêtre du gestionnaire d'identifiants) jusqu'au timeout.
                env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
                cmd = [cmd[0], "-c", "credential.helper=", *cmd[1:]]
                from core.config import settings
                token = token_for(repo_url_or_path, settings)
                if token:
                    env.update(token_env(token))
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=settings.CLONE_TIMEOUT,
                    env=env,
                )

                if result.returncode != 0:
                    stderr = result.stderr.replace(token, "***") if token else result.stderr
                    raise RepoLoaderError(explain_clone_error(stderr))

            # Cas 2 : Dossier local (très pratique pour tester rapidement)
            elif os.path.isdir(repo_url_or_path):
                shutil.rmtree(temp_dir)
                from repair.isolated_patcher import copy_ignore
                shutil.copytree(repo_url_or_path, temp_dir, ignore=copy_ignore)

            else:
                raise RepoLoaderError(f"Cible invalide : '{repo_url_or_path}' n'est ni une URL ni un dossier.")

            # Récupération du hash du commit
            commit_hash = self.get_head_commit_hash(temp_dir)
            return temp_dir, commit_hash

        except subprocess.TimeoutExpired as exc:
            self.cleanup(temp_dir)
            raise RepoLoaderError(f"Timeout (délai dépassé) lors du clonage de {repo_url_or_path}.") from exc
        except Exception as e:
            self.cleanup(temp_dir)
            if not isinstance(e, RepoLoaderError):
                raise RepoLoaderError(f"Erreur inattendue : {str(e)}") from e
            raise

    def get_head_commit_hash(self, repo_dir: str) -> str:
        """Extrait le commit hash HEAD."""
        try:
            cmd = ["git", "-C", repo_dir, "rev-parse", "HEAD"]
            res = subprocess.run(cmd, capture_output=True, text=True, check=True)
            return res.stdout.strip()
        except Exception:
            return "unknown_commit"

    def cleanup(self, target_dir: str) -> None:
        """Supprime le dossier temporaire pour libérer l'espace disque."""
        if target_dir and os.path.exists(target_dir):
            def _force_writable(func, path, _exc):
                # Windows : les objets .git sont en lecture seule et bloquent rmtree
                os.chmod(path, stat.S_IWRITE)
                func(path)

            try:
                if sys.version_info >= (3, 12):
                    shutil.rmtree(target_dir, onexc=_force_writable)
                else:
                    shutil.rmtree(target_dir, onerror=_force_writable)
            except OSError:
                pass   # nettoyage au mieux : un fichier verrouillé ne doit pas faire échouer l'analyse
