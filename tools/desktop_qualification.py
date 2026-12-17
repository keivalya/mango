"""Offline qualification of paired desktop lifecycle and native export evidence."""

import re

if __package__:
    from . import desktop_installers as installers
else:
    import desktop_installers as installers

REPORT_FORMAT = 1
SYSTEMS = ("Darwin", "Linux", "Windows")
REQUIRED_STEPS = (
    "clean_install",
    "create_and_approve",
    "upgrade",
    "failed_update_tampered",
    "failed_update_health_rollback",
    "rollback",
    "uninstall",
    "cli_reopen_parity",
    "browser_fallback",
)
EXPORTS = {"assembly.step": "step_sha256", "v001.html": "offline_sha256", "v001.zip": "archive_sha256"}


def _obj(value):
    return value if isinstance(value, dict) else {}


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _positive(value):
    return type(value) is int and value > 0


def _index(reports, label, blockers):
    result = {}
    for row in reports:
        report = _obj(row)
        host = _obj(report.get("host")) if label == "lifecycle" else report
        system = host.get("system")
        if system not in SYSTEMS:
            blockers.append(f"Invalid {label} report or unknown platform")
        elif system in result:
            blockers.append(f"Duplicate {label} report for {system}")
        else:
            result[system] = report
    return result


def _lifecycle(system, report):
    version = report.get("version")
    if (type(report.get("format_version")) is not int or report.get("format_version") != REPORT_FORMAT
            or report.get("outcome") != "pass" or report.get("error") is not None):
        yield "release verification failed or unsupported report"
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        yield "invalid release version"
    wheel = _obj(report.get("wheel"))
    if not _digest(wheel.get("sha256")) or wheel.get("name") != f"mango_robotics-{version}-py3-none-any.whl":
        yield "invalid release wheel"
    steps = report.get("steps")
    if (not isinstance(steps, list) or tuple(_obj(s).get("step") for s in steps) != REQUIRED_STEPS
            or any(s.get("ok") is not True for s in steps)):
        yield "expected every passing lifecycle step exactly once in order"
    bundle = _obj(report.get("bundle"))
    spec = installers.platform_spec(system)
    if (bundle.get("kind") != spec["kind"] or not _digest(bundle.get("manifest_sha256"))
            or bundle.get("name") != ("Mango.app" if system == "Darwin" else "Mango")
            or not _positive(bundle.get("payload_bytes")) or not _positive(bundle.get("files"))):
        yield "invalid installed payload identity"
    try:
        arch = installers.architecture(report["host"].get("machine"))
    except ValueError:
        yield "unsupported host architecture"
        return
    if system == "Darwin":
        if report.get("installer") is not None:
            yield "unexpected installer for macOS"
    else:
        installer = _obj(report.get("installer"))
        if (installer.get("name") != installers.installer_name(system, version, arch)
                or not _positive(installer.get("bytes")) or not _digest(installer.get("sha256"))):
            yield "missing or invalid installer identity"
    parity = _obj(report.get("project_parity"))
    run = parity.get("manifest_sha256")
    if (parity.get("matched") is not True or not _digest(run) or parity.get("candidate") != "001-" + run[:12]
            or not _digest(parity.get("archive_sha256"))):
        yield "invalid CLI and desktop archive parity"


def _exports(system, report, native):
    if native is None:
        yield "native export report missing"
        return
    parity = _obj(report.get("project_parity"))
    expected = {
        "format_version": REPORT_FORMAT, "source": "approved release fixture",
        "system": system, "machine": report["host"].get("machine"), "version": report.get("version"),
        "candidate": parity.get("candidate"), "bundle_sha256": _obj(report.get("bundle")).get("manifest_sha256"),
        "installer_sha256": _obj(report.get("installer")).get("sha256"),
        "wheel_sha256": _obj(report.get("wheel")).get("sha256"),
    }
    for field, value in expected.items():
        if type(native.get(field)) is not type(value) or native.get(field) != value:
            yield f"native report mismatch on {field}"
    files = _obj(native.get("verified_exports"))
    if files.keys() != EXPORTS.keys():
        yield "expected exactly STEP, offline HTML and ZIP exports"
    for filename, field in EXPORTS.items():
        if not _digest(files.get(filename)) or (field in parity and files[filename] != parity[field]):
            yield f"invalid or mismatched digest for {filename}"


def qualify_desktop(reports, *, native_reports=(), wheel_sha256=None, require_signed=False):
    """Keep missing platforms distinct from failed checks and release policy blockers."""
    blockers = []
    seen = _index(reports, "lifecycle", blockers)
    native = _index(native_reports, "native", blockers)
    matrix = dict.fromkeys(SYSTEMS, "untested")
    exports = dict.fromkeys(SYSTEMS, "untested")
    version = None
    for system in SYSTEMS:
        if system not in seen:
            blockers.append(f"{system} desktop release verification missing")
            continue
        report = seen[system]
        errors = list(_lifecycle(system, report))
        wheel = _obj(report.get("wheel")).get("sha256")
        if wheel_sha256 is None:
            wheel_sha256 = wheel
        if wheel != wheel_sha256:
            errors.append("used a different wheel")
        if version is None:
            version = report.get("version")
        if report.get("version") != version:
            errors.append("used a different release version")
        matrix[system] = "failed" if errors else "passed"
        # Older app-only reports still describe lifecycle results, but cannot qualify a release.
        installation = _obj(report.get("installation"))
        if (installation.get("cad_verified") is not True
                or installation != installers.installation_record(system, report.get("version"))):
            errors.append("missing or inconsistent native installation evidence")
        mismatches = list(_exports(system, report, native.get(system)))
        if system in native:
            missing = [name for name, field in EXPORTS.items() if field not in _obj(report.get("project_parity"))]
            exports[system] = "failed" if mismatches else "incomplete" if missing else "passed"
            if missing:
                errors.append("lifecycle lacks export checksums for " + ", ".join(missing))
        if require_signed:
            signing = _obj(report.get("signing"))
            authority = signing.get("authority")
            if signing.get("status") != "signed" or not isinstance(authority, str) or not authority.strip():
                errors.append(f"signature unverified ({signing.get('status', 'unknown')})")
            if system == "Darwin" and (signing.get("notarized") is not True or signing.get("gatekeeper") != "accepted"):
                errors.append("bundle must be notarized and accepted by Gatekeeper")
        blockers.extend(f"{system} {issue}" for issue in errors + mismatches)
    return {
        "status": "blocked" if blockers else "ready",
        "platform_matrix": matrix,
        "native_exports": exports,
        "untested_platforms": [name for name in SYSTEMS if name not in seen],
        "blockers": blockers,
    }
