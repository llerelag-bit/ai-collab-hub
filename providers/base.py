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
import threading
import time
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

    #: si cet événement est levé pendant un appel, le CLI est arrêté (bouton « Arrêter » du Hub)
    cancel_event = None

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


class OutputTooLargeError(ProviderError):
    """Le CLI a produit plus de données que la limite : processus arrêté."""


class ProviderCancelledError(ProviderError):
    """Arrêt demandé par l'utilisateur pendant l'appel : processus arrêté."""


# ---------------------------------------------------------------------------
# Windows : « Job Object » = conteneur de processus.
#
# Tous les descendants du CLI (cmd.exe -> node.exe -> ...) sont dans le même
# job, même si le processus principal s'est déjà terminé. TerminateJobObject
# les arrête tous d'un coup, ce que `taskkill /T` ne sait pas faire une fois
# le parent disparu (l'arbre est alors « orphelin »). Le processus est créé
# suspendu, placé dans le job, puis seulement relancé : aucun enfant ne peut
# naître hors du job.
# ---------------------------------------------------------------------------

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _JobObjectExtendedLimitInformation = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _CREATE_SUSPENDED = 0x00000004

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BASIC_LIMIT),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)

    def _create_job():
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _kernel32.SetInformationJobObject(
                job, _JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)):
            _kernel32.CloseHandle(job)
            return None
        return job


@dataclass
class ProcessTree:
    """Un processus lancé et, sous Windows, le job qui contient tous ses descendants."""

    proc: subprocess.Popen
    job: object = None


def kill_process_tree(tree: ProcessTree | subprocess.Popen) -> None:
    """Arrête le processus ET tous ses descendants, même si le parent est déjà terminé.

    - Windows : TerminateJobObject sur le job (voir plus haut) ; à défaut de
      job, `taskkill /PID <pid> /T /F`.
    - POSIX : le processus a été lancé dans son propre groupe
      (start_new_session=True) ; le groupe survit au chef de groupe, donc
      `killpg` atteint aussi les enfants restés actifs.
    """
    if isinstance(tree, subprocess.Popen):
        tree = ProcessTree(tree)
    proc = tree.proc
    try:
        if IS_WINDOWS:
            if tree.job:
                _kernel32.TerminateJobObject(tree.job, 1)
            elif proc.poll() is None:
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
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass


def _close_tree(tree: ProcessTree) -> None:
    if IS_WINDOWS and tree.job:
        _kernel32.CloseHandle(tree.job)  # KILL_ON_JOB_CLOSE : filet de sécurité final
        tree.job = None


def _start(cmd: list[str], cwd: str | None, env: Mapping[str, str] | None) -> ProcessTree:
    kwargs: dict = {}
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | _CREATE_SUSPENDED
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
    tree = ProcessTree(proc)
    if IS_WINDOWS:
        try:
            job = _create_job()
            if job and _kernel32.AssignProcessToJobObject(job, int(proc._handle)):
                tree.job = job
            elif job:
                _kernel32.CloseHandle(job)
        finally:
            _ntdll.NtResumeProcess(int(proc._handle))  # toujours relancer le processus
    return tree


def run_process(
    cmd: list[str],
    *,
    stdin_text: str | None = None,
    timeout: float = 300,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    max_output_bytes: int = MAX_OUTPUT_BYTES,
    cancel=None,
) -> ProcessResult:
    """Lance une commande, envoie `stdin_text`, attend au plus `timeout` secondes.

    Choix de sécurité :
    - le prompt passe TOUJOURS par l'entrée standard et jamais en argument.
      Sous Windows, un .cmd est interprété par cmd.exe, qui réinterprète
      certains caractères (&, |, ^, %, ") des arguments : un texte produit par
      une IA ne doit donc jamais se retrouver dans la ligne de commande
      (cf. vulnérabilité « BatBadBut », 2024) ;
    - stdout + stderr sont lus PENDANT l'exécution et plafonnés à
      `max_output_bytes` au total : au-delà, l'arbre est arrêté ;
    - à la fin (normale ou non), les descendants encore actifs sont arrêtés.
    """
    tree = _start(cmd, cwd, env)
    proc = tree.proc
    chunks: dict[str, list[bytes]] = {"out": [], "err": []}
    lock = threading.Lock()
    total = [0]
    overflow = threading.Event()

    def reader(stream, key):
        try:
            while True:
                data = stream.read1(65536)
                if not data:
                    break
                with lock:
                    if overflow.is_set():
                        continue  # on vide le tube sans rien garder
                    total[0] += len(data)
                    if total[0] > max_output_bytes:
                        overflow.set()
                        continue
                    chunks[key].append(data)
        except (OSError, ValueError):
            pass

    def writer():
        try:
            proc.stdin.write((stdin_text or "").encode("utf-8"))
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    threads = [
        threading.Thread(target=reader, args=(proc.stdout, "out"), daemon=True),
        threading.Thread(target=reader, args=(proc.stderr, "err"), daemon=True),
        threading.Thread(target=writer, daemon=True),
    ]
    for t in threads:
        t.start()

    deadline = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            if overflow.is_set():
                kill_process_tree(tree)
                raise OutputTooLargeError(
                    f"Sortie du CLI supérieure à {max_output_bytes} octets : processus arrêté, réponse refusée."
                )
            if cancel is not None and cancel.is_set():
                kill_process_tree(tree)
                raise ProviderCancelledError("Arrêt demandé : processus et enfants arrêtés.")
            if time.monotonic() >= deadline:
                kill_process_tree(tree)
                raise ProviderTimeoutError(
                    f"Délai de {timeout:.0f} s dépassé : processus {cmd[0]} et enfants arrêtés."
                )
            time.sleep(0.05)
        # Le processus principal est terminé : on arrête aussi les descendants
        # restés actifs (ils pourraient sinon garder les tubes ouverts).
        kill_process_tree(tree)
    except BaseException:
        # Ctrl+C ou autre : on ne laisse pas de processus orphelin.
        kill_process_tree(tree)
        raise
    finally:
        for t in threads:
            t.join(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except OSError:
                pass
        _close_tree(tree)

    if overflow.is_set():
        raise OutputTooLargeError(
            f"Sortie du CLI supérieure à {max_output_bytes} octets : réponse refusée."
        )
    return ProcessResult(
        proc.returncode,
        b"".join(chunks["out"]).decode("utf-8", errors="replace"),
        b"".join(chunks["err"]).decode("utf-8", errors="replace"),
    )


def python_executable() -> str:
    """Interpréteur Python courant (utile aux tests)."""
    return sys.executable
