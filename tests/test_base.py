import os
import sys
import tempfile
import time
import unittest

from providers.base import (
    BillingSafetyError,
    OutputTooLargeError,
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

    def test_children_killed_when_parent_already_exited(self):
        """Le parent se termine normalement mais laisse un enfant actif (qui garde les tubes)."""
        with tempfile.TemporaryDirectory() as tmp:
            pidfile = os.path.join(tmp, "child.pid")
            code = (
                "import subprocess, sys\n"
                "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                f"open({pidfile!r}, 'w').write(str(c.pid))\n"
                "print('parent fini')\n"
            )
            t0 = time.monotonic()
            res = run_process([sys.executable, "-c", code], timeout=60)
            self.assertLess(time.monotonic() - t0, 30)
            self.assertEqual(res.returncode, 0)
            self.assertIn("parent fini", res.stdout)
            with open(pidfile) as f:
                child = int(f.read())
            for _ in range(50):
                if not pid_alive(child):
                    break
                time.sleep(0.1)
            self.assertFalse(pid_alive(child), "l'enfant resté seul aurait dû être arrêté")

    def test_output_limit_enforced_while_reading(self):
        for stream in ("stdout", "stderr"):
            with self.subTest(stream=stream):
                code = (
                    "import sys, time\n"
                    f"s = sys.{stream}.buffer\n"
                    "for _ in range(10000):\n"
                    "    s.write(b'x' * 65536); s.flush(); time.sleep(0.01)\n"
                )
                t0 = time.monotonic()
                with self.assertRaises(OutputTooLargeError):
                    run_process([sys.executable, "-c", code], timeout=60, max_output_bytes=200_000)
                # arrêté tôt, sans attendre la fin (~100 s) ni le timeout
                self.assertLess(time.monotonic() - t0, 30)

    def test_output_limit_counts_stdout_and_stderr_together(self):
        code = (
            "import sys\n"
            "sys.stdout.buffer.write(b'a' * 150_000); sys.stdout.flush()\n"
            "sys.stderr.buffer.write(b'b' * 150_000); sys.stderr.flush()\n"
        )
        with self.assertRaises(OutputTooLargeError):
            run_process([sys.executable, "-c", code], timeout=60, max_output_bytes=200_000)

    def test_cancel_event_kills_running_process(self):
        import threading
        from providers.base import ProviderCancelledError
        cancel = threading.Event()
        threading.Timer(0.5, cancel.set).start()
        t0 = time.monotonic()
        with self.assertRaises(ProviderCancelledError):
            run_process([sys.executable, "-c", "import time; time.sleep(60)"], timeout=60, cancel=cancel)
        self.assertLess(time.monotonic() - t0, 10)

    def test_small_output_unchanged(self):
        res = run_process([sys.executable, "-c", "import sys; print('ok'); print('err', file=sys.stderr); sys.exit(3)"],
                          timeout=30)
        self.assertEqual(res.returncode, 3)
        self.assertEqual(res.stdout.strip(), "ok")
        self.assertEqual(res.stderr.strip(), "err")


if __name__ == "__main__":
    unittest.main()
