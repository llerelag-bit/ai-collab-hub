import os
import sys
import tempfile
import time
import unittest

from providers.base import (
    BillingSafetyError,
    ProviderError,
    ProviderTimeoutError,
    check_forbidden_env,
    resolve_executable,
    run_process,
)


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import subprocess
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # Un processus zombie (terminé, pas encore récupéré) compte comme arrêté.
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


class ForbiddenEnvTest(unittest.TestCase):
    def test_refuses_when_set(self):
        with self.assertRaises(BillingSafetyError) as ctx:
            check_forbidden_env(["ANTHROPIC_API_KEY"], {"ANTHROPIC_API_KEY": "sk-xxx"})
        self.assertIn("ANTHROPIC_API_KEY", str(ctx.exception))

    def test_ignores_empty_or_absent(self):
        check_forbidden_env(["ANTHROPIC_API_KEY", "OPENAI_API_KEY"], {"ANTHROPIC_API_KEY": "  "})


class ResolveExecutableTest(unittest.TestCase):
    def test_missing_cli(self):
        with self.assertRaises(ProviderError):
            resolve_executable("cli-qui-nexiste-pas-123")

    def test_python_found(self):
        self.assertTrue(resolve_executable(sys.executable))


class RunProcessTest(unittest.TestCase):
    def test_stdin_roundtrip_utf8(self):
        res = run_process(
            [sys.executable, "-c", "import sys; d=sys.stdin.buffer.read().decode('utf-8'); sys.stdout.buffer.write(d.upper().encode('utf-8'))"],
            stdin_text="débat & | ^ % \"guillemets\"",
            timeout=30,
        )
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout, "DÉBAT & | ^ % \"GUILLEMETS\"")

    def test_timeout_kills_whole_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = os.path.join(tmp, "child.pid")
            # Le parent lance un enfant qui dort longtemps, écrit son PID, puis attend.
            code = (
                "import subprocess, sys, time\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                f"open({pidfile!r}, 'w').write(str(c.pid))\n"
                "time.sleep(120)\n"
            )
            t0 = time.monotonic()
            with self.assertRaises(ProviderTimeoutError):
                run_process([sys.executable, "-c", code], timeout=3)
            self.assertLess(time.monotonic() - t0, 30)
            with open(pidfile) as f:
                child = int(f.read())
            for _ in range(50):
                if not pid_alive(child):
                    break
                time.sleep(0.1)
            self.assertFalse(pid_alive(child), "le processus enfant aurait dû être arrêté")


if __name__ == "__main__":
    unittest.main()
