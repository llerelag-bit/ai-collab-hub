"""Socle commun des fournisseurs (providers) d'IA.

Contient :
- les exceptions métier (sécurité facturation, outil interdit, erreur fournisseur) ;
- la classe abstraite Provider ;
- les utilitaires système : résolution d'exécutable Windows, contrôle des
  variables d'environnement, lancement d'un processus avec timeout qui tue
  tout l'arbre de processus.

Bibliothèque standard uniquement.
"""

from __future__ import annotations

import abc
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Iterable, Mapping

IS_WINDOWS = os.name == "nt"

# Taille maximale acceptée pour la sortie d'un CLI (protection mémoire).
MAX_OUTPUT_BYTES = 5 * 1024 * 1024


class ProviderError(RuntimeError):
    """Erreur générique d'un fournisseur (CLI absent, réponse illisible...)."""


class BillingSafetyError(ProviderError):
    """Refus de lancer : risque de facturation supplémentaire ou incertitude."""


class ToolViolationError(ProviderError):
    """Le modèle a utilisé (ou avait accès à) un outil non autorisé."""


class ProviderTimeoutError(ProviderError):
    """Le CLI a dépassé le délai : l'arbre de processus a été arrêté."""


@dataclass
class Reply:
    """Réponse d'un fournisseur pour un tour de débat."""

    text: str
    meta: dict = field(default_factory=dict)


class Provider(abc.ABC):
    """Interface commune : un fournisseur sait se vérifier puis répondre."""

    #: identifiant technique (mock, codex-cli, claude-code)
    name: str = "base"

    @abc.abstractmethod
    def preflight(self) -> dict:
        """Vérifie que l'appel est sûr (auth, facturation...).

        Ne doit appeler AUCUN modèle. Lève BillingSafetyError ou ProviderError
        en cas de doute. Retourne des informations à journaliser.
        """

    @abc.abstractmethod
    def generate(self, system_prompt: str, prompt: str) -> Reply:
        """Envoie un prompt et retourne la réponse texte."""


# ---------------------------------------------------------------------------
# Environnement et facturation
# ---------------------------------------------------------------------------

def check_forbidden_env(names: Iterable[str], env: Mapping[str, str] | None = None) -> None:
    """Refuse si une variable susceptible d'activer la facturation API est définie.

    On ne se contente pas de les retirer silencieusement : leur présence
    signale une configuration ambiguë, et la règle est « en cas de doute, on
    refuse ».
    """
    env = os.environ if env is None else env
    found = sorted(n for n in names if env.get(n, "").strip())
    if found:
        raise BillingSafetyError(
            "Variables d'environnement interdites détectées : "
            + ", ".join(found)
            + ". Elles peuvent basculer vers une facturation à l'usage (API). "
            "Supprimez-les (voir README, section « Vérifier les variables ») puis relancez."
        )


def resolve_executable(name: str) -> str:
    """Trouve le chemin complet d'un CLI (gère les shims .cmd de npm sous Windows)."""
    path = shutil.which(name)
    if not path:
        raise ProviderError(
            f"Commande « {name} » introuvable dans le PATH. "
            "Installez-la (voir README) puis ouvrez un NOUVEAU terminal."
        )
    return path


# ---------------------------------------------------------------------------
# Lancement de processus avec arrêt de l'arbre complet
# ---------------------------------------------------------------------------

@dataclass
class ProcessResult:
    returncode: int
    stdout: str
    stderr: str


def kill_process_tree(proc: subprocess.Popen) -> None:
    """Arrête le processus ET ses enfants.

    - Windows : `taskkill /PID <pid> /T /F` (T = arbre, F = forcé). Nécessaire
      car un CLI npm passe par cmd.exe -> node.exe : tuer cmd.exe seul
      laisserait node.exe tourner.
    - POSIX : le processus a été lancé dans son propre groupe
      (start_new_session=True), on tue tout le groupe.
    """
    if proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_process(
    cmd: list[str],
    *,
    stdin_text: str | None = None,
    timeout: float = 300,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ProcessResult:
    """Lance une commande, envoie `stdin_text`, attend au plus `timeout` secondes.

    Choix de sécurité : le prompt passe TOUJOURS par l'entrée standard et
    jamais en argument. Sous Windows, un .cmd est interprété par cmd.exe, qui
    réinterprète certains caractères (&, |, ^, %, ") des arguments : un texte
    produit par une IA ne doit donc jamais se retrouver dans la ligne de
    commande (cf. vulnérabilité « BatBadBut », 2024).
    """
    kwargs: dict = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            **kwargs,
        )
    except OSError as exc:
        raise ProviderError(f"Impossible de lancer {cmd[0]} : {exc}") from exc

    try:
        out, err = proc.communicate(
            input=(stdin_text or "").encode("utf-8"), timeout=timeout
        )
    except subprocess.TimeoutExpired as exc:
        kill_process_tree(proc)
        try:
            proc.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise ProviderTimeoutError(
            f"Délai de {timeout:.0f} s dépassé : processus {cmd[0]} et enfants arrêtés."
        ) from exc
    except BaseException:
        # Ctrl+C ou autre : on ne laisse pas de processus orphelin.
        kill_process_tree(proc)
        raise

    if len(out) > MAX_OUTPUT_BYTES:
        raise ProviderError("Sortie du CLI trop volumineuse, réponse refusée.")
    return ProcessResult(
        proc.returncode,
        out.decode("utf-8", errors="replace"),
        err.decode("utf-8", errors="replace"),
    )


def python_executable() -> str:
    """Interpréteur Python courant (utile aux tests)."""
    return sys.executable
