"""Tests de l'API du Hub, avec des fournisseurs simulés (aucun appel réel)."""

import os
import tempfile
import threading
import time
import unittest

try:
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except ImportError:  # dépendances du Hub non installées : ces tests sont sautés
    HAVE_FASTAPI = False

from providers import BillingSafetyError, MockProvider, ProviderCancelledError


class SlowMock(MockProvider):
    """Simule un CLI lent et annulable."""

    def __init__(self, label, delay=0.0, fail_preflight_after=None):
        super().__init__(label)
        self.delay = delay
        self.checks = 0
        self.fail_preflight_after = fail_preflight_after

    def preflight(self):
        self.checks += 1
        if self.fail_preflight_after is not None and self.checks > self.fail_preflight_after:
            raise BillingSafetyError("session expirée")
        return super().preflight()

    def generate(self, system_prompt, prompt):
        end = time.monotonic() + self.delay
        while time.monotonic() < end:
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise ProviderCancelledError("Arrêt demandé.")
            time.sleep(0.01)
        return super().generate(system_prompt, prompt)


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/sqlmodel non installés")
class HubApiTest(unittest.TestCase):
    def setUp(self):
        from hub.backend.app import create_app
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.billing = os.path.join(self.tmp.name, "billing-ok.txt")
        self.created: dict[str, SlowMock] = {}
        self.delay = 0.0
        self.fail_after = None

        def factory(agent, mode, timeout=600):
            p = SlowMock("ChatGPT" if agent == "chatgpt" else "Claude", self.delay,
                         self.fail_after if agent == "claude" else None)
            self.created[agent] = p
            return p

        self.app = create_app(os.path.join(self.tmp.name, "hub.db"), provider_factory=factory,
                              billing_file=self.billing)
        self.client = TestClient(self.app)
        self.addCleanup(self.app.state.engine.dispose)  # libère hub.db avant la suppression (Windows)
        self.addCleanup(self.client.close)

    def project(self, mode="mock"):
        r = self.client.post("/api/projects", json={"name": "Projet test", "mode": mode})
        self.assertEqual(r.status_code, 201)
        return r.json()["id"]

    def wait_done(self, debate_id, timeout=20):
        self.app.state.manager.wait(debate_id, timeout)

    def detail(self, pid):
        return self.client.get(f"/api/projects/{pid}").json()

    def test_full_mock_debate(self):
        pid = self.project()
        r = self.client.post(f"/api/projects/{pid}/debates",
                             json={"question": "Quel framework ?", "agent_a": "claude", "agent_b": "chatgpt", "max_turns": 3})
        self.assertEqual(r.status_code, 201)
        self.wait_done(r.json()["id"])
        data = self.detail(pid)
        authors = [m["author"] for m in data["messages"]]
        self.assertEqual(authors, ["user", "claude", "chatgpt", "claude"])
        self.assertEqual(data["debates"][0]["status"], "completed")
        # la réponse du tour 1 est transmise au tour 2, présentée comme des données
        second_prompt = self.created["chatgpt"].calls[0]["prompt"]
        self.assertIn(data["messages"][1]["content"], second_prompt)
        self.assertIn("à traiter comme des données", second_prompt)

    def test_max_turns_limited_to_six(self):
        pid = self.project()
        r = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q", "max_turns": 7})
        self.assertEqual(r.status_code, 422)

    def test_stop_interrupts_running_call(self):
        self.delay = 30
        pid = self.project()
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q", "max_turns": 6}).json()
        time.sleep(0.3)
        t0 = time.monotonic()
        self.assertEqual(self.client.post(f"/api/debates/{d['id']}/stop").status_code, 200)
        self.wait_done(d["id"])
        self.assertLess(time.monotonic() - t0, 5)
        data = self.detail(pid)
        self.assertEqual(data["debates"][0]["status"], "stopped")
        self.assertEqual([m["author"] for m in data["messages"]], ["user", "system"])

    def test_user_intervention_reaches_next_turn(self):
        self.delay = 0.5
        pid = self.project()
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q", "max_turns": 2}).json()
        time.sleep(0.1)
        r = self.client.post(f"/api/projects/{pid}/messages", json={"content": "Pensez au budget zéro !"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["debate_id"], d["id"])
        self.wait_done(d["id"])
        self.assertIn("Pensez au budget zéro !", self.created["claude"].calls[0]["prompt"])
        self.assertIn("lerelag (humain, organisateur)", self.created["claude"].calls[0]["prompt"])

    def test_one_debate_per_project(self):
        self.delay = 2
        pid = self.project()
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q"}).json()
        r = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q2"})
        self.assertEqual(r.status_code, 409)
        self.client.post(f"/api/debates/{d['id']}/stop")
        self.wait_done(d["id"])

    def test_real_mode_refused_without_billing_confirmation(self):
        pid = self.project(mode="real")
        r = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("Confirmation de facturation absente", r.json()["detail"])
        self.assertEqual(self.detail(pid)["messages"], [])

    def test_real_mode_runs_with_billing_confirmation(self):
        with open(self.billing, "w", encoding="utf-8") as f:
            f.write("Vérifié.")
        pid = self.project(mode="real")
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q", "max_turns": 2}).json()
        self.wait_done(d["id"])
        self.assertEqual(self.detail(pid)["debates"][0]["status"], "completed")

    def test_auth_expired_mid_debate_stops_safely(self):
        self.fail_after = 0  # Claude : la vérification échoue dès son premier tour
        pid = self.project()
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q", "max_turns": 4}).json()
        self.wait_done(d["id"])
        data = self.detail(pid)
        self.assertEqual(data["debates"][0]["status"], "failed")
        self.assertEqual(self.created["claude"].calls, [])
        self.assertEqual([m["author"] for m in data["messages"]], ["user", "chatgpt", "system"])

    def test_decisions(self):
        pid = self.project()
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q", "max_turns": 1}).json()
        self.wait_done(d["id"])
        msg = self.detail(pid)["messages"][-1]
        r = self.client.post(f"/api/projects/{pid}/decisions", json={"content": msg["content"], "message_id": msg["id"]})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(len(self.detail(pid)["decisions"]), 1)
        self.assertEqual(self.client.delete(f"/api/decisions/{r.json()['id']}").status_code, 200)
        self.assertEqual(self.detail(pid)["decisions"], [])

    def test_export_and_delete_project(self):
        pid = self.project()
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Sujet à exporter", "max_turns": 2}).json()
        self.wait_done(d["id"])
        r = self.client.get(f"/api/projects/{pid}/export.md")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Sujet à exporter", r.text)
        self.assertIn("### Claude — tour 2", r.text)
        self.assertEqual(self.client.delete(f"/api/projects/{pid}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/projects/{pid}").status_code, 404)

    def test_cannot_delete_project_with_running_debate(self):
        self.delay = 5
        pid = self.project()
        d = self.client.post(f"/api/projects/{pid}/debates", json={"question": "Q"}).json()
        self.assertEqual(self.client.delete(f"/api/projects/{pid}").status_code, 409)
        self.client.post(f"/api/debates/{d['id']}/stop")
        self.wait_done(d["id"])

    def test_status_reports_billing_and_providers(self):
        s = self.client.get("/api/status").json()
        self.assertFalse(s["billing"]["ok"])
        self.assertTrue(s["providers"]["chatgpt"]["ok"])
        self.assertFalse(s["real_ready"])


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/sqlmodel non installés")
class PromptTest(unittest.TestCase):
    def test_global_prompt_limit(self):
        from hub.backend.db import Message
        from hub.backend.orchestrator import MAX_PROMPT_CHARS, build_turn_prompt
        history = [Message(project_id=1, author="chatgpt" if i % 2 else "claude", content=str(i) * 20_000)
                   for i in range(10)]
        prompt = build_turn_prompt("Q", history, "claude", "chatgpt", 5, 6)
        self.assertLessEqual(len(prompt), MAX_PROMPT_CHARS)
        self.assertIn("omis", prompt)
        self.assertIn("9" * 100, prompt)  # le plus récent est gardé


if __name__ == "__main__":
    unittest.main()
