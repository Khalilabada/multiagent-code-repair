
import contextlib
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from core.config import settings

# Jamais téléchargés ; pyvenv.cfg est gardé pour que le pré-diagnostic signale l'environnement commité
SPARSE_PATTERNS = ["/*", "!venv/", "!.venv/", "!node_modules/", "venv/pyvenv.cfg", ".venv/pyvenv.cfg"]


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
        self.should_stop = lambda: False   # branché par l'orchestrateur : annulation pendant le clonage
        if self.base_workspace_dir:
            os.makedirs(self.base_workspace_dir, exist_ok=True)

    def _purge_leftovers(self, days: int = 2) -> None:
        """Copies temporaires laissées par un arrêt brutal (serveur tué) : elles s'accumulaient sans fin.
        st_ctime et non st_mtime : une copie hérite de la date de modification du dépôt d'origine."""
        limit = time.time() - days * 86400
        for prefix in ("sandbox_", "patch_iso_", "deps_"):
            for d in Path(self.base_workspace_dir or tempfile.gettempdir()).glob(f"{prefix}*"):
                with contextlib.suppress(OSError):
                    if d.is_dir() and d.stat().st_ctime < limit:
                        self.cleanup(str(d))

    def _run_git(self, cmd: list[str], env: dict, deadline: float) -> tuple[int, str]:
        """Lance Git ; interrompt aussi ses sous-processus (git-remote-https), sur délai dépassé ou annulation.
        stderr va dans un fichier : avec un tube, un sous-processus restant bloquait l'attente sous Windows."""
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, env=env,
                                    start_new_session=os.name != "nt")
            while True:
                try:
                    proc.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    expired = time.monotonic() > deadline
                    if not expired and not self.should_stop():
                        continue
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
                    else:
                        os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                    if expired:
                        raise
                    raise RepoLoaderError("Clonage annulé.") from None
            err.seek(0)
            return proc.returncode, err.read().decode("utf-8", errors="replace")

    def clone_repository(self, repo_url_or_path: str, branch: str | None = None) -> tuple[str, str]:
        """
        Clone un dépôt GitHub distant ou copie un dépôt local dans un dossier isolé éphémère.
        """
        self._purge_leftovers()
        # Création d'un dossier temporaire unique et isolé
        temp_dir = tempfile.mkdtemp(prefix="sandbox_", dir=self.base_workspace_dir)

        try:
            # Cas 1 : URL Git distante
            if repo_url_or_path.startswith(("http://", "https://", "git@")):
                # core.symlinks=false : un lien du dépôt vers un fichier de l'hôte devient un simple texte
                cmd = ["git", "clone", "-c", "core.symlinks=false", "--depth", "1", "--filter=blob:none",
                       "--no-checkout"]
                if branch:
                    cmd.extend(["--branch", branch])
                cmd.extend(["--single-branch", "--no-tags"])   # clone minimal, sans sous-modules
                cmd.extend([repo_url_or_path, temp_dir])

                # Aucune invite d'identifiants : sur un dépôt privé ou inexistant, Git échoue tout de suite
                # au lieu d'attendre une saisie (ou une fenêtre du gestionnaire d'identifiants) jusqu'au timeout.
                env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
                cmd = [cmd[0], "-c", "credential.helper=", *cmd[1:]]
                token = token_for(repo_url_or_path, settings)
                if token:
                    env.update(token_env(token))
                # Les fichiers ne sont téléchargés qu'au checkout, sans les dépendances commitées par erreur.
                # Cas réel : 11 660 fichiers dont 11 632 de venv/ : plus de 5 min avant, 7 s ainsi.
                in_repo = ["git", "-c", "credential.helper=", "-C", temp_dir]
                deadline = time.monotonic() + settings.CLONE_TIMEOUT
                for step in (cmd,
                             [*in_repo, "sparse-checkout", "set", "--no-cone", *SPARSE_PATTERNS],
                             [*in_repo, "checkout"]):
                    code, stderr = self._run_git(step, env, deadline)
                    if code != 0:
                        raise RepoLoaderError(explain_clone_error(stderr.replace(token, "***") if token else stderr))
                self._remove_link_stubs(temp_dir)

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
            raise RepoLoaderError(
                f"Clonage trop long (plus de {settings.CLONE_TIMEOUT} s) : connexion lente ou dépôt volumineux. "
                "Relancez l'analyse ou augmentez CLONE_TIMEOUT dans backend/.env.") from exc
        except Exception as e:
            self.cleanup(temp_dir)
            if not isinstance(e, RepoLoaderError):
                raise RepoLoaderError(f"Erreur inattendue : {str(e)}") from e
            raise

    def line_dates(self, repo_dir: str, files: list[str], timeout: int = 15) -> dict[str, list[int]]:
        """Date de dernière modification de chaque ligne (git blame). {} si l'historique manque ou tarde : simple aide au tri.
        L'historique vit dans un clone à part, supprimé ensuite : il alourdirait chaque copie isolée du dépôt."""
        if not (Path(repo_dir) / ".git").exists():   # sinon Git remonterait jusqu'au dépôt de CE projet
            return {}
        def ask(*args: str) -> str:
            return subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, text=True, timeout=20).stdout.strip()

        deadline = time.monotonic() + timeout
        bare = tempfile.mkdtemp(prefix="sandbox_", dir=self.base_workspace_dir)
        try:
            commit, source = ask("rev-parse", "HEAD"), ask("config", "--get", "remote.origin.url") or str(Path(repo_dir).resolve())
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_NO_LAZY_FETCH="1")
            if token := token_for(source, settings):
                env.update(token_env(token))
            code, _ = self._run_git(["git", "-c", "credential.helper=", "clone", "--bare", "--depth", "300", "--no-tags",
                                     "--filter=blob:limit=1m", source, bare], env, deadline)
            if code != 0:
                return {}

            def blame(rel: str) -> list[int]:
                out = subprocess.run(["git", "-C", bare, "blame", "--no-textconv", "--line-porcelain", commit, "--", rel],
                                     capture_output=True, env=env, timeout=max(0.1, deadline - time.monotonic())).stdout
                return [int(t) for t in re.findall(rb"^committer-time (\d+)$", out, re.MULTILINE)]

            with ThreadPoolExecutor(max_workers=8) as pool:
                return dict(zip(files, pool.map(blame, files)))
        except (OSError, subprocess.SubprocessError, RepoLoaderError):
            return {}
        finally:
            self.cleanup(bare)

    @staticmethod
    def _remove_link_stubs(repo_dir: str) -> None:
        """Retire les liens devenus des fichiers texte : « ../x.py » dans un .py serait pris pour une erreur de syntaxe."""
        listing = subprocess.run(["git", "-C", repo_dir, "ls-files", "-s", "-z"], capture_output=True, check=True).stdout
        for entry in listing.decode("utf-8", errors="surrogateescape").split("\0"):
            if entry.startswith("120000 "):
                (Path(repo_dir) / entry.split("\t", 1)[1]).unlink(missing_ok=True)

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
