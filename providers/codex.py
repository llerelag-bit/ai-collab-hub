"""Fournisseur ChatGPT via le CLI Codex (`codex exec`), avec l'abonnement ChatGPT Plus.

Options utilisées :
- `--sandbox read-only` : Codex ne peut rien modifier ;
- `--ignore-user-config` : ignore ~/.codex/config.toml (donc les serveurs MCP
  et profils que l'utilisateur aurait configurés) ;
- `-c approval_policy=never` : jamais de demande d'approbation interactive ;
- `-c web_search=disabled` : pas de recherche web ;
- `--ephemeral` : aucune session enregistrée ;
- `--skip-git-repo-check` + `-C <dossier vide>` : exécution dans un dossier temporaire vide.

Codex ne propose pas (à notre connaissance) d'option « aucun outil » : il
pourrait tenter une commande en lecture seule. On l'interdit dans les
consignes ET on audite le flux JSONL : tout élément autre qu'un message ou un
raisonnement (commande, modification de fichier, appel MCP, recherche web)
fait rejeter la réponse.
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
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type", "")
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
            "-c", "approval_policy=never",
            "-c", "web_search=disabled",
            "-C", workdir,
        ]
        if self.model:
            cmd += ["--model", self.model]
        cmd.append("-")
        return cmd

    def preflight(self) -> dict:
        check_forbidden_env(CODEX_FORBIDDEN_ENV)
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
            res = run_process(
                self.build_command(exe, work),
                stdin_text=full_prompt,
                timeout=self.timeout,
                cwd=work,
            )
        if res.returncode != 0 and "turn.completed" not in res.stdout:
            raise ProviderError(f"Codex a échoué (code {res.returncode}) : {res.stderr.strip()[:500]}")
        return parse_jsonl(res.stdout)
