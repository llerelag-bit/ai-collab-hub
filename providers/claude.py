"""Fournisseur Claude via le CLI Claude Code (`claude -p`), avec l'abonnement Claude Pro.

Principe : Claude est utilisé comme simple générateur de texte.
- tous les outils intégrés sont retirés (`--tools ""`) ;
- aucun serveur MCP (`--strict-mcp-config` + config vide) ;
- aucun réglage utilisateur/projet chargé (`--setting-sources ""`), mode
  `--safe-mode` (pas de CLAUDE.md, hooks, skills, plugins installés) ;
- pas de commandes slash, pas de session sauvegardée ;
- exécution dans un dossier temporaire vide.

Ces options RÉDUISENT la surface d'attaque mais ne forment pas une isolation
complète (pas de bac à sable OS). C'est pourquoi la sortie est en plus
AUDITÉE : si la liste d'outils annoncée n'est pas vide, si un appel d'outil
apparaît ou si la source d'authentification n'est pas l'abonnement, la
réponse est rejetée.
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

# Variables qui feraient passer Claude Code en facturation API / autre fournisseur,
# ou qui rendent l'origine de l'authentification ambiguë.
CLAUDE_FORBIDDEN_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "AWS_BEARER_TOKEN_BEDROCK",
)

# Valeur de `authMethod` attendue pour une connexion via l'abonnement claude.ai.
ALLOWED_AUTH_METHODS = ("claude.ai",)

EMPTY_MCP_CONFIG = '{"mcpServers": {}}'


def parse_auth_status(raw: str) -> dict:
    """Analyse `claude auth status --json` et refuse tout ce qui n'est pas l'abonnement."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BillingSafetyError(
            "Impossible de lire le statut d'authentification de Claude Code : refus par précaution."
        ) from exc
    if not isinstance(data, dict) or data.get("loggedIn") is not True:
        raise BillingSafetyError("Claude Code n'est pas connecté. Lancez `claude` puis `/login`.")
    method = data.get("authMethod")
    if method not in ALLOWED_AUTH_METHODS:
        raise BillingSafetyError(
            f"Méthode d'authentification Claude « {method} » non reconnue comme abonnement "
            f"(attendu : {', '.join(ALLOWED_AUTH_METHODS)}). Refus par précaution."
        )
    if data.get("apiProvider", "firstParty") != "firstParty":
        raise BillingSafetyError(
            f"Fournisseur d'API Claude inattendu : {data.get('apiProvider')}. Refus par précaution."
        )
    return {
        "authMethod": method,
        "apiProvider": data.get("apiProvider"),
        "subscriptionType": data.get("subscriptionType"),
    }


def parse_stream_json(raw: str) -> Reply:
    """Analyse la sortie `--output-format stream-json --verbose` et l'audite."""
    init = None
    result = None
    texts: list[str] = []
    overage = False
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = ev.get("type")
        if etype == "system" and ev.get("subtype") == "init":
            init = ev
        elif etype == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                btype = block.get("type")
                if btype == "text":
                    texts.append(block.get("text", ""))
                elif btype in ("tool_use", "server_tool_use", "mcp_tool_use"):
                    raise ToolViolationError(
                        f"Claude a tenté d'utiliser un outil ({block.get('name', btype)}) : réponse rejetée."
                    )
        elif etype == "rate_limit_event":
            info = ev.get("rate_limit_info") or {}
            if info.get("isUsingOverage"):
                overage = True
        elif etype == "result":
            result = ev

    if init is None or result is None:
        raise ProviderError("Sortie de Claude Code incomplète (événements init/result absents).")

    # --- Audit des outils réellement disponibles pendant l'appel ---
    if init.get("tools"):
        raise ToolViolationError(f"Des outils étaient actifs côté Claude : {init.get('tools')}")
    if init.get("mcp_servers"):
        raise ToolViolationError(f"Des serveurs MCP étaient actifs : {init.get('mcp_servers')}")
    # --- Audit de la source d'authentification ---
    if init.get("apiKeySource", "none") != "none":
        raise BillingSafetyError(
            f"Claude Code a utilisé une clé API ({init.get('apiKeySource')}) : facturation possible."
        )
    if overage:
        raise BillingSafetyError(
            "Claude Code signale une consommation en « usage supplémentaire » (facturable). "
            "Désactivez l'usage supplémentaire dans les réglages claude.ai."
        )
    if result.get("permission_denials"):
        raise ToolViolationError("Claude a demandé des permissions (refusées) : réponse rejetée.")
    if result.get("is_error") or result.get("subtype") != "success":
        raise ProviderError(f"Claude Code a renvoyé une erreur : {result.get('result') or result.get('subtype')}")

    text = result.get("result")
    if not isinstance(text, str) or not text.strip():
        text = "\n".join(texts)
    if not text.strip():
        raise ProviderError("Réponse vide de Claude Code.")

    usage = result.get("usage") or {}
    return Reply(
        text=text.strip(),
        meta={
            "provider": "claude-code",
            "model": init.get("model"),
            "claude_code_version": init.get("claude_code_version"),
            "session_id": result.get("session_id"),
            "num_turns": result.get("num_turns"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            # Coût théorique calculé par le CLI : NON facturé avec un abonnement.
            "notional_cost_usd": result.get("total_cost_usd"),
        },
    )


class ClaudeCodeProvider(Provider):
    name = "claude-code"

    def __init__(self, timeout: float = 300, model: str | None = None, executable: str = "claude"):
        self.timeout = timeout
        self.model = model
        self.executable = executable

    def build_command(self, exe: str, mcp_path: str, system_path: str) -> list[str]:
        """Ligne de commande : uniquement des constantes et des chemins, jamais le prompt."""
        cmd = [
            exe,
            "-p",
            "--output-format", "stream-json",
            "--verbose",
            "--tools", "",
            "--strict-mcp-config",
            "--mcp-config", mcp_path,
            "--setting-sources", "",
            "--safe-mode",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--permission-mode", "dontAsk",
            "--system-prompt-file", system_path,
        ]
        if self.model:
            cmd += ["--model", self.model]
        return cmd

    def preflight(self) -> dict:
        check_forbidden_env(CLAUDE_FORBIDDEN_ENV)
        exe = resolve_executable(self.executable)
        with tempfile.TemporaryDirectory(prefix="aich_claude_") as tmp:
            res = run_process([exe, "auth", "status", "--json"], timeout=60, cwd=tmp)
        if res.returncode != 0 and not res.stdout.strip():
            raise BillingSafetyError(
                "`claude auth status` a échoué : statut d'authentification inconnu, refus par précaution."
            )
        info = parse_auth_status(res.stdout)
        info["executable"] = exe
        return info

    def generate(self, system_prompt: str, prompt: str) -> Reply:
        check_forbidden_env(CLAUDE_FORBIDDEN_ENV)  # re-vérifié à chaque appel
        exe = resolve_executable(self.executable)
        with tempfile.TemporaryDirectory(prefix="aich_claude_") as tmp:
            # Fichiers de config dans un sous-dossier : le dossier de travail reste vide.
            cfg = os.path.join(tmp, "cfg")
            work = os.path.join(tmp, "work")
            os.makedirs(cfg)
            os.makedirs(work)
            mcp_path = os.path.join(cfg, "mcp.json")
            system_path = os.path.join(cfg, "system.txt")
            with open(mcp_path, "w", encoding="utf-8") as f:
                f.write(EMPTY_MCP_CONFIG)
            with open(system_path, "w", encoding="utf-8") as f:
                f.write(system_prompt)
            res = run_process(
                self.build_command(exe, mcp_path, system_path),
                stdin_text=prompt,
                timeout=self.timeout,
                cwd=work,
                cancel=self.cancel_event,
            )
        if res.returncode != 0 and '"type":"result"' not in res.stdout.replace(" ", ""):
            raise ProviderError(
                f"Claude Code a échoué (code {res.returncode}) : {res.stderr.strip()[:500]}"
            )
        return parse_stream_json(res.stdout)
