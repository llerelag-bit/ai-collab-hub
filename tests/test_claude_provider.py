import json
import os
import tempfile
import unittest
from unittest import mock

from providers.base import BillingSafetyError, ProviderError, ToolViolationError
from providers.claude import ClaudeCodeProvider, parse_auth_status, parse_stream_json
from tests.helpers import make_fake_cli

CLEAN_ENV = {k: v for k, v in os.environ.items()
             if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                          "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK",
                          "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
                          "AWS_BEARER_TOKEN_BEDROCK")}


def stream(init=None, assistant_blocks=None, result=None, overage=False):
    init = {"type": "system", "subtype": "init", "tools": [], "mcp_servers": [],
            "apiKeySource": "none", "model": "claude-test", **(init or {})}
    lines = [init]
    lines.append({"type": "assistant", "message": {"content": assistant_blocks or [{"type": "text", "text": "Bonjour"}]}})
    lines.append({"type": "rate_limit_event", "rate_limit_info": {"isUsingOverage": overage}})
    lines.append({"type": "result", "subtype": "success", "is_error": False, "result": "Bonjour",
                  "num_turns": 1, "permission_denials": [], "usage": {}, **(result or {})})
    return "\n".join(json.dumps(x) for x in lines)


class AuthStatusTest(unittest.TestCase):
    def test_subscription_ok(self):
        info = parse_auth_status(json.dumps({"loggedIn": True, "authMethod": "claude.ai",
                                             "apiProvider": "firstParty", "subscriptionType": "pro"}))
        self.assertEqual(info["subscriptionType"], "pro")

    def test_refusals(self):
        for payload in (
            "pas du json",
            json.dumps({"loggedIn": False}),
            json.dumps({"loggedIn": True, "authMethod": "api_key"}),
            json.dumps({"loggedIn": True, "authMethod": "oauth_token"}),
            json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "bedrock"}),
        ):
            with self.subTest(payload=payload), self.assertRaises(BillingSafetyError):
                parse_auth_status(payload)


class StreamAuditTest(unittest.TestCase):
    def test_ok(self):
        reply = parse_stream_json(stream())
        self.assertEqual(reply.text, "Bonjour")
        self.assertEqual(reply.meta["model"], "claude-test")

    def test_tools_present_rejected(self):
        with self.assertRaises(ToolViolationError):
            parse_stream_json(stream(init={"tools": ["Bash"]}))

    def test_mcp_present_rejected(self):
        with self.assertRaises(ToolViolationError):
            parse_stream_json(stream(init={"mcp_servers": [{"name": "x"}]}))

    def test_tool_use_rejected(self):
        with self.assertRaises(ToolViolationError):
            parse_stream_json(stream(assistant_blocks=[{"type": "tool_use", "name": "Bash"}]))

    def test_api_key_source_rejected(self):
        with self.assertRaises(BillingSafetyError):
            parse_stream_json(stream(init={"apiKeySource": "ANTHROPIC_API_KEY"}))

    def test_overage_rejected(self):
        with self.assertRaises(BillingSafetyError):
            parse_stream_json(stream(overage=True))

    def test_error_result(self):
        with self.assertRaises(ProviderError):
            parse_stream_json(stream(result={"is_error": True, "subtype": "error_during_execution"}))

    def test_incomplete(self):
        with self.assertRaises(ProviderError):
            parse_stream_json('{"type":"system","subtype":"init","tools":[]}')


FAKE_CLAUDE = r'''
import json, os, sys
log = os.environ["FAKE_LOG"]
if sys.argv[1:4] == ["auth", "status", "--json"]:
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "pro"}))
    sys.exit(0)
prompt = sys.stdin.buffer.read().decode("utf-8")
sp = sys.argv[sys.argv.index("--system-prompt-file") + 1]
json.dump({"argv": sys.argv[1:], "stdin": prompt, "system": open(sp, encoding="utf-8").read(),
           "cwd_files": os.listdir(os.getcwd())}, open(log, "w", encoding="utf-8"))
print(json.dumps({"type": "system", "subtype": "init", "tools": [], "mcp_servers": [], "apiKeySource": "none", "model": "fake"}))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Critique simulée", "num_turns": 1, "permission_denials": [], "usage": {}}))
'''


class ClaudeProviderEndToEndTest(unittest.TestCase):
    def test_generate_with_fake_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = make_fake_cli(tmp, "claude", FAKE_CLAUDE)
            log = os.path.join(tmp, "log.json")
            with mock.patch.dict(os.environ, {**CLEAN_ENV, "FAKE_LOG": log}, clear=True):
                provider = ClaudeCodeProvider(timeout=60, executable=exe)
                self.assertEqual(provider.preflight()["authMethod"], "claude.ai")
                prompt = 'Texte IA dangereux : & calc.exe | del "x" %PATH%'
                reply = provider.generate("Consignes", prompt)
            self.assertEqual(reply.text, "Critique simulée")
            with open(log, encoding="utf-8") as f:
                seen = json.load(f)
            self.assertEqual(seen["stdin"], prompt)              # le prompt passe par stdin
            self.assertNotIn(prompt, " ".join(seen["argv"]))     # ... et jamais en argument
            self.assertEqual(seen["system"], "Consignes")
            self.assertEqual(seen["cwd_files"], [])              # dossier de travail vide
            for flag in ("--tools", "--strict-mcp-config", "--safe-mode", "--setting-sources",
                         "--disable-slash-commands", "--no-session-persistence"):
                self.assertIn(flag, seen["argv"])
            self.assertEqual(seen["argv"][seen["argv"].index("--tools") + 1], "")
            self.assertNotIn("--bare", seen["argv"])

    def test_refuses_with_api_key_env(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-test"}):
            with self.assertRaises(BillingSafetyError):
                ClaudeCodeProvider().preflight()
            with self.assertRaises(BillingSafetyError):
                ClaudeCodeProvider().generate("s", "p")


if __name__ == "__main__":
    unittest.main()
