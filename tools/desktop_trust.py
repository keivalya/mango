"""Native signature checks and the public publisher policy used for desktop releases."""

import base64
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

APP_ID = "com.keivalya.mango"
NAMESPACE = "mango-desktop-release"
METHODS = {"Darwin": "developer-id", "Windows": "authenticode", "Linux": "ssh-ed25519"}


def _public_key(pin):
    if not isinstance(pin, str) or not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{68}", pin):
        raise ValueError("Expected an OpenSSH Ed25519 public key without a comment")
    blob = base64.b64decode(pin.split()[1], validate=True)
    if not blob.startswith(b"\0\0\0\x0bssh-ed25519\0\0\0\x20"):
        raise ValueError("Invalid Ed25519 public key")
    return blob


def publisher(system, policy):
    """Take pins from the operator, never from the build or a lifecycle report."""
    pin = policy.get(system) if isinstance(policy, dict) else None
    if system == "Linux":
        return hashlib.sha256(_public_key(pin)).hexdigest()
    pattern = {"Darwin": r"[A-Z0-9]{10}", "Windows": r"[A-F0-9]{40}"}[system]
    if not isinstance(pin, str) or not re.fullmatch(pattern, pin):
        raise ValueError(f"Missing or invalid {system} publisher pin")
    return pin


def load_policy(path):
    if path is None:
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data or set(data) - METHODS.keys():
        raise ValueError("Expected a public desktop publisher policy")
    for system in data:
        publisher(system, data)
    return data


def tool(name):
    path = shutil.which(name)
    if not path:
        raise ValueError(f"Missing local signing tool {name}")
    return path


def run_tool(name, *args, timeout=120, stdin=None, env=None, check=True):
    """Keep command arguments, paths and raw account diagnostics out of release reports."""
    try:
        result = subprocess.run(
            [tool(name), *args], capture_output=True, text=True, errors="replace", timeout=timeout,
            stdin=stdin if stdin is not None else subprocess.DEVNULL, env=env, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError(f"{name} could not complete") from None
    if check and result.returncode:
        raise ValueError(f"{name} failed (exit {result.returncode})")
    return result


def _details(result):
    return result.stdout + "\n" + result.stderr


def mac_signature(app):
    """Verify the sealed app before reading its identifier, authority or hardened runtime."""
    result = run_tool("codesign", "--verify", "--deep", "--strict", app, check=False)
    if result.returncode:
        return {"status": "unsigned", "authority": None, "notarized": False, "gatekeeper": "rejected"}
    text = _details(run_tool("codesign", "--display", "--verbose=4", app))
    fields = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        fields.setdefault(key, value.strip())
    authority = fields.get("Authority")
    adhoc = "Signature=adhoc" in text or not authority
    return {
        "status": "ad-hoc" if adhoc else "signed", "method": "ad-hoc" if adhoc else METHODS["Darwin"],
        "authority": authority, "identity": fields.get("TeamIdentifier"), "bundle_id": fields.get("Identifier"),
        "timestamped": bool(fields.get("Timestamp")) and fields["Timestamp"] != "none",
        "hardened_runtime": bool(re.search(r"flags=0x[0-9a-f]+\([^)]*\bruntime\b", text)),
        "gatekeeper": "unchecked", "notarized": False, "stapled": False,
    }


def check_developer_id(signature, team):
    authority = signature.get("authority")
    if (signature.get("status") != "signed" or signature.get("identity") != team
            or not isinstance(authority, str) or not authority.startswith("Developer ID Application: ")
            or not authority.endswith(f"({team})") or signature.get("bundle_id") != APP_ID
            or signature.get("hardened_runtime") is not True or signature.get("timestamped") is not True):
        raise ValueError("Expected a timestamped, hardened Mango app signed by the pinned Developer ID team")


def inspect_signing(bundle, *, system=None, offline=False):
    """Informational only. Distribution requires an independent publisher pin and fresh verification."""
    if (system or platform.system()) != "Darwin":
        return {"status": "unsigned", "authority": None, "notarized": False, "gatekeeper": "unavailable"}
    if offline or not shutil.which("codesign"):
        return {"status": "unchecked", "authority": None, "notarized": False, "gatekeeper": "skipped"}
    result = mac_signature(bundle)
    if result["status"] != "signed" or not shutil.which("spctl"):
        return result
    assessment = run_tool("spctl", "--assess", "--type", "execute", "--verbose=4", bundle, check=False)
    result["gatekeeper"] = "accepted" if not assessment.returncode else "rejected"
    result["notarized"] = (assessment.returncode == 0 and
                           "source=Notarized Developer ID" in _details(assessment).splitlines())
    return result


def signature_path(package):
    return package.with_name(package.name + ".sig")


def _linux_signature(package, public_key):
    signature = signature_path(package)
    if signature.is_symlink() or not signature.is_file() or not 0 < signature.stat().st_size <= 16384:
        raise ValueError("Missing or invalid Debian package signature")
    digest = hashlib.sha256(signature.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="mango-verify-") as directory:
        allowed = Path(directory) / "publishers"
        allowed.write_text(f"mango {public_key}\n", encoding="ascii")
        with package.open("rb") as stream:
            run_tool("ssh-keygen", "-Y", "verify", "-f", allowed, "-I", "mango", "-n", NAMESPACE,
                     "-s", signature, stdin=stream)
    return {"authority": "Mango release key", "detached_sha256": digest}


def verify_authenticode(path, thumbprint):
    # /tw makes a missing timestamp a warning. Reject warnings as well as errors.
    run_tool("signtool", "verify", "/pa", "/tw", path)
    script = (
        "$ErrorActionPreference='Stop'; "
        "$s=Get-AuthenticodeSignature -LiteralPath $env:MANGO_SIGNED_FILE; "
        "if ($s.Status -ne 'Valid' -or $s.SignatureType -ne 'Authenticode' "
        "-or !$s.TimeStamperCertificate) {exit 1}; $s.SignerCertificate.Thumbprint"
    )
    actual = run_tool("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script,
                      env={**os.environ, "MANGO_SIGNED_FILE": str(path)}).stdout.strip()
    if actual != thumbprint:
        raise ValueError("Unexpected Windows signing certificate")


def verify_artifact(artifact, system, digest, policy, *, offline):
    """Run before any installer, app or interpreter from a distribution candidate."""
    pin = publisher(system, policy)
    if offline and system != "Linux":
        raise ValueError(f"Offline mode skips {system} trust assessment. Distribution remains blocked.")
    if system == "Darwin":
        evidence = inspect_signing(artifact, system=system)
        check_developer_id(evidence, pin)
        if not evidence["notarized"]:
            raise ValueError("Gatekeeper did not accept a notarized Developer ID app")
        run_tool("xcrun", "stapler", "validate", artifact)
        evidence["stapled"] = True
    elif system == "Windows":
        verify_authenticode(artifact, pin)
        evidence = {"authority": "Windows certificate store", "timestamped": True}
    else:
        evidence = _linux_signature(artifact, policy["Linux"])
    return {**evidence, "method": METHODS[system], "identity": pin, "status": "signed", "artifact_sha256": digest}


def verify_installed_windows(root, evidence):
    """Both executable files are checked before launching the app or its uninstaller."""
    for name in ("mango-desktop.exe", "Uninstall.exe"):
        verify_authenticode(root / name, evidence["identity"])
    evidence["host_verified"] = True
    evidence["uninstaller_verified"] = True


def signing_blockers(system, report, policy):
    """Audit recorded checks against the release identity and the operator's public policy."""
    evidence = report.get("signing")
    evidence = evidence if isinstance(evidence, dict) else {}
    authority = evidence.get("authority")
    if (evidence.get("status") != "signed" or evidence.get("method") != METHODS[system]
            or not isinstance(authority, str) or not authority.strip()):
        yield f"signature unverified ({evidence.get('status', 'unknown')})"
    if report.get("update_probe") != "sealed-copy":
        yield "missing rollback test with sealed application copies"
    subject = report.get("bundle" if system == "Darwin" else "installer")
    digest = subject.get("manifest_sha256" if system == "Darwin" else "sha256") if isinstance(subject, dict) else None
    if not digest or evidence.get("artifact_sha256") != digest:
        yield "signature evidence does not cover this artifact"
    try:
        pin = publisher(system, policy)
    except ValueError:
        yield "trusted publisher policy missing or invalid"
        pin = None
    if pin and evidence.get("identity") != pin:
        yield "signing identity differs from the pinned publisher"
    if system == "Darwin":
        if pin:
            try:
                check_developer_id(evidence, pin)
            except ValueError as exc:
                yield str(exc)
        if (evidence.get("notarized") is not True or evidence.get("stapled") is not True
                or evidence.get("gatekeeper") != "accepted"):
            yield "bundle must be notarized, stapled and accepted by Gatekeeper"
    elif system == "Windows":
        if any(evidence.get(key) is not True for key in ("timestamped", "host_verified", "uninstaller_verified")):
            yield "missing timestamped Authenticode checks for the installer, host or uninstaller"
    else:
        detached = evidence.get("detached_sha256")
        if not isinstance(detached, str) or not re.fullmatch("[a-f0-9]{64}", detached):
            yield "missing detached package signature digest"
