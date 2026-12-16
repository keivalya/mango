"""Exercise the adapters without provider credentials, network access or billable calls."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mango import providers


@unittest.skipUnless(os.name == "posix", "The mock command uses a POSIX shebang")
class ProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, PATH=str(self.root)))

    def command(self, provider, body):
        path = self.root / provider
        path.write_text(f"#!{sys.executable}\nimport os, sys\n" + body)
        path.chmod(0o700)

    async def test_prompt_delivery(self):
        prompt = 'Build a 50 × 60 mm robot.\n$HOME "quote" --option'
        for provider in providers.PROVIDERS:
            self.command(
                provider,
                """
import json, pathlib
options = sys.argv[1:]
policy = ""
if "--policy" in options:
    policy = pathlib.Path(options[options.index("--policy") + 1]).read_text()
print(json.dumps([options, os.getcwd(), os.listdir(), sys.stdin.read(), policy]))
print("ignore diagnostic output", file=sys.stderr)
""",
            )
            with self.subTest(provider=provider):
                text = await providers.generate(provider, prompt, model="test-model")
                args, directory, contents, received, policy = json.loads(text)
                self.assertEqual(received, prompt)
                self.assertEqual(contents, [])
                self.assertFalse(Path(directory).exists())
                self.assertNotIn(prompt, args)
                self.assertEqual(args[args.index("--model") + 1], "test-model")
                if provider == "codex":
                    self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
                    self.assertEqual(args[-1], "-")
                elif provider == "claude":
                    self.assertEqual(args[args.index("--tools") + 1], "")
                    self.assertIn("--strict-mcp-config", args)
                else:
                    self.assertIn('decision = "deny"', policy)
                    self.assertIn('toolName = "*"', policy)
        self.assertEqual(providers.installed(), list(providers.PROVIDERS))

    async def test_login_and_discovery(self):
        self.assertEqual(providers.installed(), [])
        self.assertEqual(providers.login_command("codex"), ["codex", "login"])
        self.assertEqual(providers.login_command("claude"), ["claude", "auth", "login"])
        self.assertEqual(providers.login_command("gemini"), ["gemini"])
        with self.assertRaisesRegex(RuntimeError, "Install"):
            await providers.generate("gemini", "test")
        with self.assertRaisesRegex(RuntimeError, "Choose"):
            await providers.generate("unknown", "test")
        self.command("codex", "print('not run')")
        with self.assertRaisesRegex(RuntimeError, "model"):
            await providers.generate("codex", "test", model="--bad-flag")

    async def test_diagnostics_stay_private(self):
        self.command("claude", "print('secret1')\nprint('secret2',file=sys.stderr)\nsys.exit(1)")
        with self.assertRaisesRegex(RuntimeError, "claude auth login") as error:
            await providers.generate("claude", "secret prompt")
        self.assertNotIn("secret", str(error.exception))
        self.command("codex", "print(' ')")
        with self.assertRaisesRegex(RuntimeError, "codex login"):
            await providers.generate("codex", "test")
        self.command("gemini", "sys.exit('quota exceeded')")
        with self.assertRaisesRegex(RuntimeError, "usage limit"):
            await providers.generate("gemini", "test")

    def test_sign_in_checks_use_only_fixed_commands_and_exit_codes(self):
        self.assertEqual(providers.sign_in_status("codex"), "missing")
        for name, arguments in (("codex", ["login", "status"]), ("claude", ["auth", "status"])):
            for code, expected in ((0, "signed_in"), (1, "signed_out"), (2, "unknown")):
                with self.subTest(name=name, code=code):
                    self.command(name, f"""
import pathlib
assert sys.argv[1:] == {arguments!r}
assert not os.listdir() and not sys.stdin.read()
pathlib.Path({str(self.root / "cwd")!r}).write_text(os.getcwd())
print("PRIVATE_ACCOUNT")
print("PRIVATE_TOKEN", file=sys.stderr)
sys.exit({code})
""")
                    self.assertEqual(providers.sign_in_status(name), expected)
                    self.assertFalse(Path((self.root / "cwd").read_text()).exists())
        self.command("gemini", "sys.exit(0)")
        with patch.object(providers.subprocess, "run") as run:
            for provider in ("gemini", "unrecognized"):
                self.assertEqual(providers.sign_in_status(provider), "unknown")
            run.assert_not_called()
        self.command("codex", "import time; time.sleep(10)")
        with patch.object(providers, "_STATUS_TIMEOUT", 0.05):
            self.assertEqual(providers.sign_in_status("codex"), "unknown")

    async def test_signed_out_and_expired_states_stay_sanitized(self):
        sentinel = "SENTINEL_SECRET_TOKEN_98765"
        self.command("codex", f"sys.exit('Not logged in: Bearer {sentinel}')")
        with self.assertRaises(providers.ProviderError) as signed_out:
            await providers.generate("codex", "test")
        self.assertEqual(signed_out.exception.code, "signed_out")
        self.assertEqual(signed_out.exception.provider, "codex")
        self.assertIn("codex login", str(signed_out.exception))
        self.assertNotIn(sentinel, str(signed_out.exception))

        self.command("claude", f"print('token expired {sentinel}')\nsys.exit(1)")
        with self.assertRaises(providers.ProviderError) as expired:
            await providers.generate("claude", "test")
        self.assertEqual(expired.exception.code, "expired")
        self.assertEqual(expired.exception.provider, "claude")
        self.assertIn("claude auth login", str(expired.exception))
        self.assertNotIn(sentinel, str(expired.exception))

        with self.assertRaises(providers.ProviderError) as missing:
            await providers.generate("gemini", "test")
        self.assertEqual(missing.exception.code, "missing")
        self.assertEqual(missing.exception.provider, "gemini")

        self.command("gemini", f"sys.exit('Please set an Auth method in {sentinel}/settings.json')")
        with self.assertRaises(providers.ProviderError) as interactive:
            await providers.generate("gemini", "test")
        self.assertEqual(interactive.exception.code, "signed_out")
        self.assertNotIn(sentinel, str(interactive.exception))

    def test_status_separates_availability_from_sign_in_and_never_switches_providers(self):
        self.assertEqual(providers.status()["state"], "missing")
        self.assertFalse(providers.status()["available"])
        self.command("claude", "print('ok')")
        # Availability is live on PATH, and a configured missing provider stays missing.
        pinned = providers.status("codex", model="o3-mini")
        self.assertEqual(pinned["provider"], "codex")
        self.assertEqual(pinned["model"], "o3-mini")
        self.assertFalse(pinned["available"])
        self.assertEqual(pinned["state"], "missing")
        self.assertEqual(pinned["installed"], ["claude"])
        available = providers.status("claude", model="sonnet")
        self.assertTrue(available["available"])
        self.assertEqual(available["state"], "installed")
        self.assertEqual(available["login"], "claude auth login")
        self.assertEqual(available["model"], "sonnet")

    def test_launch_login_uses_only_installed_supported_command(self):
        with self.assertRaises(providers.ProviderError) as missing:
            providers.launch_login("codex")
        self.assertEqual(missing.exception.code, "missing")
        with self.assertRaisesRegex(RuntimeError, "Choose"):
            providers.launch_login("unknown")
        self.command("codex", "print('ok')")
        with patch.object(providers, "_open_terminal", return_value=True) as launcher:
            result = providers.launch_login("codex")
        self.assertEqual(
            result,
            {"provider": "codex", "label": "Codex", "login": "codex login", "launched": True},
        )
        launcher.assert_called_once_with([os.path.abspath(self.root / "codex"), "login"])

    def test_open_terminal_cleans_up_on_failed_launch_and_quotes_script(self):
        if sys.platform != "darwin":
            self.skipTest("macOS .command launcher test")
        captured = self.root / "captured.txt"
        self.command(
            "open",
            f"""
import pathlib, stat
script = pathlib.Path(sys.argv[-1])
mode = stat.S_IMODE(script.stat().st_mode)
pathlib.Path({str(captured)!r}).write_text(f"{{mode:o}}\\n" + script.read_text())
script.unlink()
script.parent.rmdir()
""",
        )
        self.assertTrue(providers._open_terminal(["/opt/bin/codex", "login"]))
        text = captured.read_text()
        self.assertTrue(text.startswith("700\n#!/bin/sh\n"))
        self.assertIn("exec /opt/bin/codex login", text)
        self.assertIn('rm -f -- "$0"', text)
        self.command("open", "sys.exit(1)")
        self.assertFalse(providers._open_terminal(["/opt/bin/codex", "login"]))

    async def test_gemini_at_reference_stays_text(self):
        self.command("gemini", "print(sys.stdin.read())")
        self.assertEqual(await providers.generate("gemini", "Look @part"), r"Look \@part")

    async def test_timeout(self):
        self.command("claude", "import time\ntime.sleep(10)")
        with (
            patch.object(providers, "_TIMEOUT_SECONDS", 0.10),
            self.assertRaisesRegex(RuntimeError, "timed out"),
        ):
            await providers.generate("claude", "test")

    async def test_cancel_reaps_cli_child(self):
        import fcntl

        ready = self.root / "ready"
        self.command(
            "codex",
            f"""
import fcntl, signal, time
if not os.fork():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    out = open({str(ready)!r}, 'w')
    fcntl.flock(out, fcntl.LOCK_EX)
    print("running", file=out, flush=True)
time.sleep(10)
""",
        )
        task = asyncio.create_task(providers.generate("codex", "test"))
        async with asyncio.timeout(3):
            while not ready.exists() or not ready.read_text():
                await asyncio.sleep(0.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            # Releasing the file lock proves the child exited even in containers
            # where the init process does not reap orphan zombies promptly.
            with ready.open() as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
