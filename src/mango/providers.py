"""One-shot design requests. Sign-in and credential storage stay with the host CLI."""

import asyncio
import os
import shutil
import signal
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

PROVIDERS = {"codex": "Codex", "claude": "Claude Code", "gemini": "Gemini CLI"}
_TIMEOUT_SECONDS = 300


class ProviderTimeout(RuntimeError):
    """The local provider exceeded its own deadline."""


def installed() -> list[str]:
    """Detect executable availability without inspecting credentials or starting sessions."""
    return [name for name in PROVIDERS if shutil.which(name)]


def login_command(provider: str) -> list[str]:
    if provider not in PROVIDERS:
        raise RuntimeError("Choose codex, claude or gemini.")
    # Gemini starts its own interactive sign-in flow on first launch.
    return {
        "codex": ["codex", "login"],
        "claude": ["claude", "auth", "login"],
        "gemini": ["gemini"],
    }[provider]


def _arguments(provider: str, root: Path, model: str | None) -> list[str]:
    if model is not None and (not model.strip() or model.startswith("-") or "\0" in model):
        raise RuntimeError("Provide a valid model name.")
    selected = ["--model", model] if model else []
    if provider == "codex":
        return [
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--disable",
            "shell_tool",
            "--sandbox",
            "read-only",
            "--color",
            "never",
            *selected,
            "-",
        ]
    if provider == "claude":
        return [
            "--print",
            "--output-format",
            "text",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--tools",
            "",
            *selected,
        ]
    # Piped stdin selects headless mode. Plan mode alone depends on Gemini's experimental settings.
    policy = root / "tools.toml"
    policy.write_text('[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 999\n', encoding="utf-8")
    return ["--output-format", "text", "--approval-mode", "default", "--policy", str(policy), *selected]


async def stop_process(process: asyncio.subprocess.Process) -> None:
    """Signal the process group. Callers finish draining their own pipes via communicate()."""
    # A CLI may itself just be a launcher. Stop its workers even if it exited before them.
    if os.name == "posix":
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
            await asyncio.sleep(0.2)
            os.killpg(process.pid, signal.SIGKILL)
    else:
        with suppress(OSError):
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/T",
                "/F",
                "/PID",
                str(process.pid),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        if process.returncode is None:
            process.kill()


async def generate(provider: str, prompt: str, *, model: str | None = None) -> str:
    """Request text over stdin in an empty working directory. Never echo CLI diagnostics."""
    login = " ".join(login_command(provider))
    name = PROVIDERS[provider]
    executable = shutil.which(provider)
    if not executable:
        raise RuntimeError(f"Install {name} and make sure {provider} is on PATH.")
    with TemporaryDirectory(prefix="mango-provider-") as directory:
        root = Path(directory)
        cwd = root / "work"
        cwd.mkdir()
        args = _arguments(provider, root, model)
        if provider == "gemini":
            # Prevent Gemini from expanding @file references in user-supplied descriptions.
            prompt = prompt.replace("@", r"\@")
        try:
            process = await asyncio.create_subprocess_exec(
                os.path.abspath(executable),
                *args,
                cwd=cwd,
                start_new_session=os.name == "posix",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError:
            raise RuntimeError(f"Could not launch {name}. Check its installation.") from None

        io = asyncio.create_task(process.communicate(prompt.encode("utf-8")))
        try:
            out, err = await asyncio.wait_for(asyncio.shield(io), _TIMEOUT_SECONDS)
        except (TimeoutError, asyncio.CancelledError) as exc:
            await stop_process(process)
            await asyncio.gather(io, return_exceptions=True)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise ProviderTimeout(f"{name} timed out. Check your connection and retry.") from None

    if process.returncode or not out.strip():
        # Both streams can include prompt contents, filenames or account details.
        diagnostic = (err + out).lower()
        if any(word in diagnostic for word in (b"rate limit", b"quota exceeded", b"too many requests")):
            raise RuntimeError(f"{name} reached a usage limit. Try later or choose another provider.")
        if any(
            word in diagnostic
            for word in (b"unknown option", b"unexpected argument", b"unknown argument")
        ):
            raise RuntimeError(f"Update {name} to use Mango's headless options.")
        raise RuntimeError(f"{name} returned no design. Check your model and sign in with `{login}`.")
    return out.decode("utf-8", errors="replace").strip()
