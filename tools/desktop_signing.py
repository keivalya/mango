"""Sign staged desktop builds using operator-selected keys and system signing tools."""

import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from . import desktop_trust as trust
else:
    import desktop_trust as trust


@dataclass(frozen=True)
class Signer:
    policy: dict
    identity: str
    profile: str = ""
    timestamp: str = ""
    key: Path | None = None


def add_options(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ad-hoc", action="store_true", help="local macOS signature without a certificate or timestamp")
    group.add_argument("--sign-with", type=Path, metavar="POLICY", help="sign for distribution using public publisher pins")
    parser.add_argument("--apple-identity", help="Developer ID Application certificate fingerprint in Keychain")
    parser.add_argument("--notary-profile", help="stored notarytool Keychain profile name")
    parser.add_argument("--windows-timestamp", help="HTTPS RFC 3161 timestamp server")
    parser.add_argument("--linux-key", type=Path, help="release key file for ssh-keygen")
    parser.add_argument("--allow-online", action="store_true", help="explicitly authorize release timestamps and notarization")


def options(args, system):
    apple = args.apple_identity is not None or args.notary_profile is not None
    windows = args.windows_timestamp is not None
    linux = args.linux_key is not None
    if not args.sign_with:
        if apple or windows or linux or args.allow_online:
            raise ValueError("Supply --sign-with for distribution signing")
        if args.ad_hoc and system != "Darwin":
            raise ValueError("Ad-hoc signing requires macOS")
        return Signer({}, "-") if args.ad_hoc else None

    policy = trust.load_policy(args.sign_with)
    pin = trust.publisher(system, policy)
    if system == "Linux":
        if not linux or apple or windows or args.allow_online:
            raise ValueError("Linux signing requires only --sign-with and --linux-key")
        return Signer(policy, pin, key=args.linux_key.resolve(strict=True))
    if args.offline or not args.allow_online:
        raise ValueError("Distribution certificates require online checks. Offline builds cannot use them.")
    if system == "Darwin":
        if (windows or linux or not re.fullmatch("[a-fA-F0-9]{40}", args.apple_identity or "")
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", args.notary_profile or "")):
            raise ValueError("Supply --apple-identity and --notary-profile for a Mac distribution")
        return Signer(policy, args.apple_identity, profile=args.notary_profile)
    if apple or linux or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._/-]*)?", args.windows_timestamp or ""):
        raise ValueError("Supply an HTTPS --windows-timestamp URL")
    return Signer(policy, pin, timestamp=args.windows_timestamp)


# The private interpreter, extension modules and CAD libraries all contain native code.
_MACH_O = {bytes.fromhex(magic) for magic in (
    "feedface", "feedfacf", "cefaedfe", "cffaedfe", "cafebabe", "cafebabf", "bebafeca", "bfbafeca",
)}


def _runtime_code(runtime):
    for path in sorted(runtime.rglob("*")):
        if path.is_symlink():
            raise ValueError("Unexpected link inside the private runtime")
        if path.is_file():
            with path.open("rb") as stream:
                if stream.read(4) in _MACH_O:
                    yield path


def sign_mac(app, signer):
    """Sign nested code first. Never rely on recursive signing to infer the runtime layout."""
    local = signer.identity == "-"
    flags = ["--force", "--sign", signer.identity, "--timestamp=none" if local else "--timestamp"]
    if not local:
        flags += ["--options", "runtime"]
    binaries = list(_runtime_code(app / "Contents/Resources/runtime"))
    if not binaries:
        raise ValueError("No native runtime code to sign")
    for start in range(0, len(binaries), 32):
        trust.run_tool("codesign", *flags, *binaries[start:start + 32], timeout=600)
        trust.run_tool("codesign", "--verify", "--strict", *binaries[start:start + 32])
    trust.run_tool("codesign", *flags, app)
    evidence = trust.mac_signature(app)
    if local:
        if evidence["status"] != "ad-hoc" or evidence.get("bundle_id") != trust.APP_ID:
            raise ValueError("Ad-hoc signature verification failed")
    else:
        trust.check_developer_id(evidence, trust.publisher("Darwin", signer.policy))
    return evidence


def notarize(app, profile):
    """Only run after the developer signature and packaged app have passed local checks."""
    with tempfile.TemporaryDirectory(prefix="mango-notary-") as folder:
        archive = Path(folder) / "Mango.zip"
        trust.run_tool("ditto", "-c", "-k", "--keepParent", app, archive, timeout=600)
        response = trust.run_tool(
            "xcrun", "notarytool", "submit", archive, "--keychain-profile", profile, "--wait",
            "--timeout", "60m", "--output-format", "json", timeout=4200,
        )
        try:
            submission = json.loads(response.stdout)
        except ValueError:
            raise ValueError("Invalid notary service response") from None
        if not isinstance(submission, dict) or submission.get("status") != "Accepted" or not submission.get("id"):
            raise ValueError("Apple did not accept this submission")
    trust.run_tool("xcrun", "stapler", "staple", app)


def sign_windows(path, signer):
    trust.run_tool("signtool", "sign", "/sha1", signer.identity, "/fd", "SHA256",
                     "/tr", signer.timestamp, "/td", "SHA256", path)


def sign_linux(package, signer):
    signature = trust.signature_path(package)
    if signature.exists() or signature.is_symlink():
        raise ValueError("Refusing to replace an existing detached signature")
    trust.run_tool("ssh-keygen", "-Y", "sign", "-f", signer.key, "-n", trust.NAMESPACE, package)
