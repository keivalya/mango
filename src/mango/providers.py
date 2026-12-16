"""One-shot design requests. Sign-in and credential storage stay with the host CLI."""

import asyncio
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

PROVIDERS = {"codex": "Codex", "claude": "Claude Code", "gemini": "Gemini CLI"}
LOGIN_COMMANDS = {
    "codex": ["codex", "login"],
    "claude": ["claude", "auth", "login"],
    "gemini": ["gemini"],
}
# Only run a documented, non-interactive status command. Gemini handles
# authentication inside its interactive CLI.
STATUS_COMMANDS = {"codex": ("login", "status"), "claude": ("auth", "status")}
_STATUS_TIMEOUT = 5
PROVIDER_MESSAGES = {
    "missing": "Provider missing",
    "signed_out": "Provider signed out",
    "expired": "Provider session expired",
    "quota": "Provider usage limit",
    "timeout": "Provider timed out",
    "update": "Provider CLI needs an update",
    "unavailable": "Provider unavailable. Resume to retry.",
}
_MESSAGE_CODES = {message: code for code, message in PROVIDER_MESSAGES.items()}
_EXPIRED_MARKERS = (
    b"session expired",
    b"token expired",
    b"token has expired",
    b"expired token",
    b"expired session",
    b"credentials expired",
    b"login expired",
    b"auth expired",
    b"authentication expired",
    b"refresh token",
    b"re-authenticate",
    b"reauthenticate",
    b"log in again",
    b"sign in again",
)
_SIGNED_OUT_MARKERS = (
    b"not logged in",
    b"not signed in",
    b"please log in",
    b"please sign in",
    b"please set an auth method",
    b"please set an authentication method",
    b"please run /login",
    b"please run /auth",
    b"login required",
    b"sign in required",
    b"authentication required",
    b"unauthenticated",
    b"unauthorized",
    b"not authenticated",
    b"no credentials",
    b"missing credentials",
    b"invalid api key",
    b"api key not found",
    b"logged out",
)
_TIMEOUT_SECONDS = 300


class ProviderError(RuntimeError):
    """Sanitized provider failure with a fixed recovery code. Never includes CLI output."""

    def __init__(self, message: str, *, code: str = "unavailable", provider: str = ""):
        super().__init__(message)
        self.code = code if code in PROVIDER_MESSAGES else "unavailable"
        self.provider = provider


class ProviderTimeout(ProviderError):
    """The local provider exceeded its own deadline."""

    def __init__(self, message: str = "Provider timed out.", *, provider: str = ""):
        super().__init__(message, code="timeout", provider=provider)


def error_code(message: str | None) -> str | None:
    """Map a sanitized paused-job message back to its fixed recovery code."""
    if not isinstance(message, str):
        return None
    if message in _MESSAGE_CODES:
        return _MESSAGE_CODES[message]
    if message.startswith("Provider"):
        return "unavailable"
    return None


def installed() -> list[str]:
    """Detect executable availability without inspecting credentials or starting sessions."""
    return [name for name in PROVIDERS if shutil.which(name)]


def login_command(provider: str) -> list[str]:
    if provider not in PROVIDERS or provider not in LOGIN_COMMANDS:
        raise RuntimeError("Choose codex, claude or gemini.")
    # Gemini starts its own interactive sign-in flow on first launch.
    return list(LOGIN_COMMANDS[provider])


def status(provider: str | None = None, model: str | None = None) -> dict:
    """Report CLI availability on PATH, separately from sign-in."""
    found = installed()
    selected = provider or os.getenv("MANGO_PROVIDER") or next(iter(found), None)
    if selected not in PROVIDERS:
        return {
            "provider": None,
            "label": "",
            "model": model or None,
            "available": False,
            "state": "missing",
            "login": "",
            "installed": found,
        }
    available = selected in found
    command = LOGIN_COMMANDS.get(selected)
    return {
        "provider": selected,
        "label": PROVIDERS[selected],
        "model": model or None,
        "available": available,
        "state": "installed" if available else "missing",
        "login": " ".join(command) if command else "",
        "installed": found,
    }


def sign_in_status(provider: str) -> str:
    """Check the CLI's exit code on explicit request. Discard all account output."""
    args = STATUS_COMMANDS.get(provider)
    if not args:
        return "unknown"
    executable = shutil.which(provider)
    if not executable:
        return "missing"
    try:
        with TemporaryDirectory(prefix="mango-status-") as directory:
            result = subprocess.run(
                [os.path.abspath(executable), *args],
                cwd=directory,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_STATUS_TIMEOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return {0: "signed_in", 1: "signed_out"}.get(result.returncode, "unknown")


def _open_terminal(command: list[str]) -> bool:
    """Launch a verified provider login command in the user's own terminal."""
    if sys.platform == "darwin":
        opener = shutil.which("open") or "/usr/bin/open"
        if not Path(opener).is_file():
            return False
        folder = Path(tempfile.mkdtemp(prefix="mango-login-"))
        os.chmod(folder, 0o700)
        script = folder / "login.command"
        quoted = " ".join(shlex.quote(part) for part in command)
        body = (
            "#!/bin/sh\n"
            'rm -f -- "$0"\n'
            f"rmdir {shlex.quote(str(folder))} 2>/dev/null || true\n"
            f"exec {quoted}\n"
        )
        try:
            fd = os.open(script, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(body)
            done = subprocess.run(
                [opener, "-a", "Terminal", str(script)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            if done.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
        script.unlink(missing_ok=True)
        with suppress(OSError):
            folder.rmdir()
        return False
    if os.name == "nt":
        try:
            # Let the new console supply interactive input and output.
            subprocess.Popen(
                command,
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            return True
        except OSError:
            return False
    for terminal, flag in (
        ("x-terminal-emulator", "-e"),
        ("gnome-terminal", "--"),
        ("konsole", "-e"),
        ("xfce4-terminal", "-x"),
        ("xterm", "-e"),
    ):
        found = shutil.which(terminal)
        if found:
            try:
                subprocess.Popen(
                    [found, flag, *command],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                continue
    return False


def launch_login(provider: str) -> dict:
    """Start the provider CLI's own login flow without touching credentials or project files."""
    command = login_command(provider)
    name = PROVIDERS[provider]
    executable = shutil.which(provider)
    if not executable:
        raise ProviderError(
            f"Install {name} and make sure {provider} is on PATH.",
            code="missing",
            provider=provider,
        )
    resolved = [os.path.abspath(executable), *command[1:]]
    return {
        "provider": provider,
        "label": name,
        "login": " ".join(command),
        "launched": _open_terminal(resolved),
    }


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
        raise ProviderError(
            f"Install {name} and make sure {provider} is on PATH.",
            code="missing",
            provider=provider,
        )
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
            raise ProviderError(
                f"Could not launch {name}. Check its installation.",
                code="missing",
                provider=provider,
            ) from None

        io = asyncio.create_task(process.communicate(prompt.encode("utf-8")))
        try:
            out, err = await asyncio.wait_for(asyncio.shield(io), _TIMEOUT_SECONDS)
        except (TimeoutError, asyncio.CancelledError) as exc:
            await stop_process(process)
            await asyncio.gather(io, return_exceptions=True)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise ProviderTimeout(
                f"{name} timed out. Check your connection and retry.",
                provider=provider,
            ) from None

    if process.returncode or not out.strip():
        # Both streams can include prompt contents, filenames or account details.
        diagnostic = (err + out).lower()
        if any(word in diagnostic for word in (b"rate limit", b"quota exceeded", b"too many requests")):
            raise ProviderError(
                f"{name} reached a usage limit. Try later or choose another provider.",
                code="quota",
                provider=provider,
            )
        if any(
            word in diagnostic
            for word in (b"unknown option", b"unexpected argument", b"unknown argument")
        ):
            raise ProviderError(
                f"Update {name} to use Mango's headless options.",
                code="update",
                provider=provider,
            )
        if any(word in diagnostic for word in _EXPIRED_MARKERS):
            raise ProviderError(
                f"{name} session expired. Sign in again with `{login}`.",
                code="expired",
                provider=provider,
            )
        if any(word in diagnostic for word in _SIGNED_OUT_MARKERS):
            raise ProviderError(
                f"{name} is not signed in. Sign in with `{login}`.",
                code="signed_out",
                provider=provider,
            )
        raise ProviderError(
            f"{name} returned no design. Check your model and sign in with `{login}`.",
            code="unavailable",
            provider=provider,
        )
    return out.decode("utf-8", errors="replace").strip()
