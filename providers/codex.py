"""Fournisseur ChatGPT via le CLI Codex (`codex exec`), avec l'abonnement ChatGPT Plus.

Options utilisées :
- `--sandbox read-only` : Codex ne peut rien modifier ;
- `--ignore-user-config` : ignore ~/.codex/config.toml (donc les serveurs MCP
  et profils que l'utilisateur aurait configurés) ;
- `-c approval_policy=never` : jamais de demande d'approbation interactive ;
- `-c web_search=disabled` : pas de recherche web ;
- `--ephemeral` : aucune session enregistrée ;
- `--skip-git-repo-check` + `-C <dossier vide>` : exécution dans un dossier temporaire vide ;
- `--ignore-rules` : aucune règle execpolicy utilisateur ou projet ;
- `-c project_doc_max_bytes=0` : aucun AGENTS.md lu ;
- `-c skills.bundled.enabled=false` : pas de skills système ;
- `--disable <fonctionnalité>` (option officielle) : shell, navigateur,
  ordinateur, images, plugins, applications, sous-agents... (DISABLED_FEATURES).

Prévention AVANT l'appel : refus si un AGENTS.md global (CODEX_HOME) ou au-dessus
du dossier de travail existe. Les identifiants ne sont jamais copiés : Codex
garde son CODEX_HOME normal, seule sa configuration est ignorée.

Audit APRÈS l'appel (en plus) : tout élément autre qu'un message ou un
raisonnement, tout événement inconnu, toute ligne illisible ou tout code de
retour non nul fait rejeter la réponse.
"""

from __future__ import annotations

import json
import os
import tempfile

from .base import (
    BillingSafetyError,
    Provider,
    ProviderError,
    Reply,
    ToolViolationError,
    check_forbidden_env,
    resolve_executable,
    run_process,
)

CODEX_FORBIDDEN_ENV = (
    "CODEX_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "CODEX_ACCESS_TOKEN",
    "AZURE_OPENAI_API_KEY",
)

# Types d'éléments autorisés dans le flux `codex exec --json`.
ALLOWED_ITEM_TYPES = {"agent_message", "reasoning"}

# Événements connus du flux JSONL. Tout autre type fait REFUSER la réponse
# (politique : sortie inattendue = refus, jamais d'ignorance silencieuse).
KNOWN_EVENT_TYPES = {
    "thread.started",
    "turn.started",
    "turn.completed",
    "turn.failed",
    "item.started",
    "item.updated",
    "item.completed",
    "error",
}

# Fonctionnalités Codex désactivées par l'option officielle `--disable` :
# tout ce qui donne au modèle un outil (shell, navigateur, ordinateur,
# images, plugins, applications, sous-agents...). Une fonctionnalité inconnue
# fait échouer Codex, donc le débat est refusé plutôt que lancé sans garde-fou.
DISABLED_FEATURES = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "remote_plugin",
    "browser_use",
    "browser_use_external",
    "in_app_browser",
    "computer_use",
    "image_generation",
    "view_image",
    "multi_agent",
    "hooks",
    "tool_suggest",
    "sleep_tool",
    "goals",
)

# Fichiers d'instructions que Codex charge depuis CODEX_HOME même avec
# --ignore-user-config : leur présence fait refuser le débat.
GLOBAL_INSTRUCTION_FILES = ("AGENTS.md", "AGENTS.override.md")


def codex_home(env=None) -> str:
    env = os.environ if env is None else env
    return env.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")


def check_no_inherited_instructions(workdir: str | None = None, env=None) -> None:
    """Refuse si des instructions AGENTS.md pourraient être héritées.

    - globales : CODEX_HOME/AGENTS.md ou AGENTS.override.md ;
    - projet : un AGENTS.md dans le dossier de travail ou l'un de ses parents.
    (En plus, `project_doc_max_bytes=0` demande à Codex de n'en lire aucun.)
    """
    home = codex_home(env)
    for name in GLOBAL_INSTRUCTION_FILES:
        path = os.path.join(home, name)
        if os.path.exists(path):
            raise ToolViolationError(
                f"Instructions Codex globales détectées ({path}) : elles seraient ajoutées au débat. "
                "Renommez ce fichier puis relancez."
            )
    if workdir:
        current = os.path.abspath(workdir)
        while True:
            for name in GLOBAL_INSTRUCTION_FILES:
                path = os.path.join(current, name)
                if os.path.exists(path):
                    raise ToolViolationError(
                        f"Fichier d'instructions {path} trouvé au-dessus du dossier de travail : refus."
                    )
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent


def parse_login_status(output: str, returncode: int) -> dict:
    """Analyse `codex login status`. Seule une connexion ChatGPT est acceptée."""
    text = output.strip()
    low = text.lower()
    if returncode != 0 or not text:
        raise BillingSafetyError("Codex n'est pas connecté. Lancez `codex login` (connexion ChatGPT).")
    if "api key" in low or "api_key" in low:
        raise BillingSafetyError(
            "Codex est connecté avec une clé API (facturation à l'usage). "
            "Lancez `codex logout` puis `codex login` avec votre compte ChatGPT."
        )
    if "chatgpt" not in low:
        raise BillingSafetyError(
            f"Mode de connexion Codex non reconnu (« {text[:120]} ») : refus par précaution."
        )
    return {"login_status": text[:200]}


def parse_jsonl(raw: str) -> Reply:
    """Analyse la sortie JSONL de `codex exec --json` et l'audite."""
    messages: list[str] = []
    usage: dict = {}
    thread_id = None
    completed = False
    for number, line in enumerate(raw.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Sortie de Codex illisible (ligne {number} : JSON invalide) : réponse refusée.") from exc
        if not isinstance(ev, dict):
            raise ProviderError(f"Sortie de Codex inattendue (ligne {number}) : réponse refusée.")
        etype = ev.get("type", "")
        if etype not in KNOWN_EVENT_TYPES:
            raise ProviderError(f"Événement Codex inconnu « {str(etype)[:60]} » : réponse refusée par précaution.")
        if etype == "thread.started":
            thread_id = ev.get("thread_id")
        elif etype.startswith("item."):
            item = ev.get("item") or {}
            itype = item.get("type")
            if itype and itype not in ALLOWED_ITEM_TYPES:
                raise ToolViolationError(
                    f"Codex a tenté une action non autorisée ({itype}) : réponse rejetée."
                )
            if etype == "item.completed" and itype == "agent_message":
                messages.append(item.get("text", ""))
        elif etype == "turn.completed":
            completed = True
            usage = ev.get("usage") or {}
        elif etype in ("turn.failed", "error"):
            detail = ev.get("message") or (ev.get("error") or {}).get("message") or etype
            raise ProviderError(f"Codex a renvoyé une erreur : {detail}")

    if not completed:
        raise ProviderError("Sortie de Codex incomplète (pas d'événement turn.completed).")
    text = (messages[-1] if messages else "").strip()
    if not text:
        raise ProviderError("Réponse vide de Codex.")
    return Reply(
        text=text,
        meta={
            "provider": "codex-cli",
            "thread_id": thread_id,
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
        },
    )


class CodexCLIProvider(Provider):
    name = "codex-cli"

    def __init__(self, timeout: float = 300, model: str | None = None, executable: str = "codex"):
        self.timeout = timeout
        self.model = model
        self.executable = executable

    def build_command(self, exe: str, workdir: str) -> list[str]:
        """Ligne de commande : uniquement des constantes et un chemin. Le prompt passe par stdin (`-`)."""
        cmd = [
            exe,
            "exec",
            "--json",
            "--sandbox", "read-only",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "-c", "approval_policy=never",
            "-c", "web_search=disabled",
            "-c", "project_doc_max_bytes=0",
            "-c", "skills.bundled.enabled=false",
            "-C", workdir,
        ]
        for feature in DISABLED_FEATURES:
            cmd += ["--disable", feature]
        if self.model:
            cmd += ["--model", self.model]
        cmd.append("-")
        return cmd

    def preflight(self) -> dict:
        check_forbidden_env(CODEX_FORBIDDEN_ENV)
        check_no_inherited_instructions(tempfile.gettempdir())
        exe = resolve_executable(self.executable)
        with tempfile.TemporaryDirectory(prefix="aich_codex_") as tmp:
            res = run_process([exe, "login", "status"], timeout=60, cwd=tmp)
        # Selon les versions, le statut sort sur stdout ou stderr.
        info = parse_login_status(res.stdout + "\n" + res.stderr, res.returncode)
        info["executable"] = exe
        return info

    def generate(self, system_prompt: str, prompt: str) -> Reply:
        check_forbidden_env(CODEX_FORBIDDEN_ENV)
        exe = resolve_executable(self.executable)
        # Codex n'a pas d'option « prompt système » en mode exec : on préfixe les consignes.
        full_prompt = f"{system_prompt}\n\n---\n\n{prompt}"
        with tempfile.TemporaryDirectory(prefix="aich_codex_") as tmp:
            work = os.path.join(tmp, "work")
            os.makedirs(work)
            check_no_inherited_instructions(work)
            res = run_process(
                self.build_command(exe, work),
                stdin_text=full_prompt,
                timeout=self.timeout,
                cwd=work,
                cancel=self.cancel_event,
            )
        # Un code de retour non nul est TOUJOURS un échec, même si la sortie
        # contient turn.completed.
        if res.returncode != 0:
            raise ProviderError(f"Codex a échoué (code {res.returncode}) : {res.stderr.strip()[:500]}")
        return parse_jsonl(res.stdout)
