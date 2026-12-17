"""Offline qualification of desktop lifecycle, native export and upgrade evidence."""

import hashlib
import json
import math
import re

if __package__:
    from . import desktop_installers as installers, desktop_trust as trust
else:
    import desktop_installers as installers
    import desktop_trust as trust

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
INITIAL_DRAFT = "Keep the base under 80 mm.\nAdd a slot for the café sign."
EDITED_DRAFT = "Keep the base under 80 mm.\nMove the café sign 5 mm left."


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


def lifecycle_problems(system, report):
    if (type(report.get("format_version")) is not int or report.get("format_version") != REPORT_FORMAT
            or report.get("outcome") != "pass" or report.get("error") is not None):
        yield "release verification failed or unsupported report"
    yield from _payload(system, report, report["host"].get("machine"))
    steps = report.get("steps")
    if (not isinstance(steps, list) or tuple(_obj(s).get("step") for s in steps) != REQUIRED_STEPS
            or any(s.get("ok") is not True for s in steps)):
        yield "expected every passing lifecycle step exactly once in order"
    yield from _parity(_obj(report.get("project_parity")))


def _version(value):
    parts = value.split(".") if isinstance(value, str) else []
    if len(parts) == 3 and all(re.fullmatch("0|[1-9][0-9]{0,9}", p) for p in parts):
        return tuple(map(int, parts))


def _payload(system, report, machine):
    version = report.get("version")
    if not _version(version):
        yield "invalid release version"
    wheel = _obj(report.get("wheel"))
    if not _digest(wheel.get("sha256")) or wheel.get("name") != f"mango_robotics-{version}-py3-none-any.whl":
        yield "invalid release wheel"
    bundle = _obj(report.get("bundle"))
    spec = installers.platform_spec(system)
    if (bundle.get("kind") != spec["kind"] or not _digest(bundle.get("manifest_sha256"))
            or bundle.get("name") != ("Mango.app" if system == "Darwin" else "Mango")
            or not _positive(bundle.get("payload_bytes")) or not _positive(bundle.get("files"))):
        yield "invalid installed payload identity"
    try:
        arch = installers.architecture(machine)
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


def _parity(parity):
    run = parity.get("manifest_sha256")
    if (parity.get("matched") is not True or not _digest(run) or parity.get("candidate") != "001-" + run[:12]
            or not _digest(parity.get("archive_sha256"))):
        yield "invalid CLI and desktop archive parity"


def build_identity(report):
    """Project the same fields from a manifest or a completed lifecycle report."""
    result = {key: report.get(key) for key in ("version", "wheel", "installer", "signing", "source_revision")}
    bundle = _obj(report.get("bundle"))
    result["bundle"] = {key: bundle.get(key) for key in ("name", "kind", "manifest_sha256", "files", "payload_bytes")}
    return result


def upgrade_pair_problems(system, machine, previous, target):
    for item in (previous, target):
        yield from _payload(system, item, machine)
    old, new = _version(previous.get("version")), _version(target.get("version"))
    if not old or not new or old >= new:
        yield "expected a strictly newer desktop version"
    for key in ("wheel", "bundle", "installer"):
        if key == "installer" and system == "Darwin":
            continue
        field = "manifest_sha256" if key == "bundle" else "sha256"
        if _obj(previous.get(key)).get(field) == _obj(target.get(key)).get(field):
            yield f"upgrade reused the same {key}"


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


def _clean_commit(report):
    source = _obj(report.get("source_revision"))
    commit = source.get("commit")
    if (source.get("dirty") is False and isinstance(commit, str)
            and re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", commit)):
        return commit


def lifecycle_digest(report):
    return hashlib.sha256(json.dumps(report, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def check_display_samples(samples, candidate, mode):
    """Require a round trip with a preserved model, drawing, selection and focus."""
    if mode not in ("mixed", "resize", "emulated") or not isinstance(samples, list) or len(samples) != 3:
        raise ValueError("Expected three display measurements")
    inset = None
    for index, sample in enumerate(samples):
        row = _obj(sample)
        scale = row.get("scale")
        if type(scale) not in (int, float) or not 0.5 <= scale <= 4:
            raise ValueError("Invalid web view scale")
        if mode != "emulated" and (type(row.get("native_scale")) not in (int, float)
                                   or row["native_scale"] != scale):
            raise ValueError("Native and web view scales differ")
        width, height = (800, 560) if mode == "resize" and index == 1 else (1024, 640)
        viewport = row.get("viewport")
        # The native window can include a title bar above the WKWebView content.
        if (not isinstance(viewport, list) or len(viewport) != 2 or viewport[0] != width
                or type(viewport[1]) is not int or not height - 64 <= viewport[1] <= height):
            raise ValueError("Incorrect web view dimensions")
        if inset is None:
            inset = height - viewport[1]
        if inset != height - viewport[1] or (mode == "emulated" and inset):
            raise ValueError("Window chrome changed during the display check")
        if mode != "emulated" and row.get("physical") != [width * scale, height * scale]:
            raise ValueError("Native window pixels differ from the requested size")
        if (row.get("candidate") != candidate
                or row.get("focused") is not True or row.get("hidden", False) is not False
                or not _digest(row.get("drawing")) or not _digest(row.get("model"))
                or not isinstance(row.get("label"), str) or not row["label"].startswith("Front view,")):
            raise ValueError("Invalid project, window, drawing or focus measurement")
        css = row.get("css")
        if (not isinstance(css, list) or len(css) != 2
                or not all(type(n) is int and 96 < n <= limit for n, limit in zip(css, viewport))):
            raise ValueError("Invalid drawing size")
        ratio = min(scale, 2, math.sqrt(1600000 / (css[0] * css[1])))
        if row.get("backing") != [math.floor(n * ratio + 0.5) for n in css]:
            raise ValueError("Drawing resolution does not match the display")
    first, middle, last = samples
    if (last.get("restored") is not True or first["label"] != middle["label"]
            or any(first[key] != last[key] for key in ("label", "scale", "css", "backing", "drawing", "model"))):
        raise ValueError("Drawing, camera or focus did not return to its original state")
    if mode == "resize":
        if first["scale"] != middle["scale"] or first["css"] == middle["css"]:
            raise ValueError("Expected a window resize on one display")
    elif (first["scale"] == middle["scale"] or first["backing"] == middle["backing"]
          or first["css"] != middle["css"] or first["model"] != middle["model"]):
        raise ValueError("Expected two backing scales with the camera and layout unchanged")
    if mode == "emulated" and [s["scale"] for s in samples] != [2, 1, 2]:
        raise ValueError("Expected a 2x, 1x, 2x rehearsal")


def _mac_displays(report, evidence):
    expected = {
        "format_version": REPORT_FORMAT, "outcome": "pass", "system": "Darwin",
        "scope": "mixed-displays", "host": "tauri-smoke", "version": report.get("version"),
        "machine": report["host"].get("machine"), "lifecycle_sha256": lifecycle_digest(report),
        "candidate": _obj(report.get("project_parity")).get("candidate"),
        "bundle_sha256": _obj(report.get("bundle")).get("manifest_sha256"),
    }
    row = _obj(evidence)
    if (row.get("error") is not None or "emulated" in row or not _digest(row.get("probe_sha256"))
            or any(k not in row or type(row[k]) is not type(v) or row[k] != v for k, v in expected.items())):
        raise ValueError("Expected a matching macOS mixed-display report from the native host")
    check_display_samples(row.get("native"), expected["candidate"], "mixed")


def _account(system, report, account):
    if account is None:
        yield "clean-account installation report missing"
        return
    parity = _obj(report.get("project_parity"))
    expected = {
        "format_version": REPORT_FORMAT, "outcome": "pass", "scope": "os-account",
        "machine": report["host"].get("machine"), "version": report.get("version"),
        "registration": installers.ACCOUNT_METHODS[system], "lifecycle_sha256": lifecycle_digest(report),
        "bundle_sha256": _obj(report.get("bundle")).get("manifest_sha256"),
        "candidate": parity.get("candidate"),
        "steps": ["absent", "installed", "launcher_exports", "removed"],
    }
    for key, value in expected.items():
        if key not in account or type(account[key]) is not type(value) or account[key] != value:
            yield f"clean-account report mismatch on {key}"
    if (account.get("error") is not None or not _digest(account.get("project_sha256"))
            or account.get("after_removal_sha256") != account.get("project_sha256")):
        yield "clean-account project did not survive removal"
    if account.get("verified_exports") != {name: parity.get(field) for name, field in EXPORTS.items()}:
        yield "clean-account exports differ from the approved files"


def _upgrade(system, report, evidence, wheel):
    previous = _obj(evidence.get("previous"))
    target = _obj(evidence.get("target"))
    machine = report["host"].get("machine")
    if (type(evidence.get("format_version")) is not int or evidence.get("format_version") != REPORT_FORMAT
            or evidence.get("outcome") != "pass" or evidence.get("error") is not None
            or evidence.get("uninstall_preserved_data") is not True):
        yield "incomplete upgrade or uninstall check"
    if evidence.get("machine") != machine or target != build_identity(report):
        yield "upgrade target differs from the release being qualified"
    yield from upgrade_pair_problems(system, machine, previous, target)
    if _obj(previous.get("wheel")).get("sha256") != wheel:
        yield "upgrade used a different previous wheel"
    parity = _obj(evidence.get("project_parity"))
    yield from _parity(parity)
    if not _digest(parity.get("step_sha256")):
        yield "missing previous STEP digest"
    checkpoints = (
        ("baseline", previous, INITIAL_DRAFT),
        ("automatic_rollback", previous, INITIAL_DRAFT),
        ("upgrade", target, EDITED_DRAFT),
        ("manual_rollback", previous, EDITED_DRAFT),
        ("reupgrade", target, EDITED_DRAFT),
    )
    steps = evidence.get("steps")
    if not isinstance(steps, list) or len(steps) != len(checkpoints):
        yield "missing or extra upgrade steps"
        return
    project = _obj(steps[0]).get("project_sha256")
    for row, (name, active, draft) in zip(steps, checkpoints):
        step = _obj(row)
        if (step.get("step") != name or step.get("version") != active.get("version")
                or not _digest(project) or step.get("project_sha256") != project
                or step.get("draft_sha256") != hashlib.sha256(draft.encode()).hexdigest()):
            yield f"invalid version, project or draft evidence at {name}"


def _upgrade_matrix(seen, upgrades, wheel, signed, policy, first_release, blockers):
    results = dict.fromkeys(SYSTEMS, "untested")
    if first_release:
        if upgrades or wheel is not None:
            blockers.append("First release cannot be combined with previous release evidence")
        return dict.fromkeys(SYSTEMS, "first-release")
    if not signed and not upgrades and wheel is None:
        return results
    if not _digest(wheel):
        blockers.append("Supply the previous wheel and upgrade reports, or explicitly declare the first release")
    previous_version = previous_commit = None
    for system, report in seen.items():
        if system not in upgrades:
            blockers.append(f"{system} upgrade report missing")
            continue
        evidence = upgrades[system]
        previous = _obj(evidence.get("previous"))
        issues = list(_upgrade(system, report, evidence, wheel))
        if previous_version is None:
            previous_version = previous.get("version")
        if previous_version != previous.get("version"):
            issues.append("different previous version")
        if signed:
            issues.extend(trust.signing_blockers(system, previous, policy))
            commit = _clean_commit(previous)
            if not commit:
                issues.append("previous release needs a clean recorded source revision")
            elif previous_commit is None:
                previous_commit = commit
            elif previous_commit != commit:
                issues.append("different previous source revision")
        results[system] = "failed" if issues else "passed"
        blockers.extend(f"{system} upgrade {issue}" for issue in issues)
    return results


def qualify_desktop(reports, *, native_reports=(), account_reports=(), wheel_sha256=None, require_signed=False,
                    policy=None, upgrade_reports=(), previous_wheel_sha256=None, first_release=False,
                    mac_displays=None):
    """Keep missing platforms distinct from failed checks and release policy blockers."""
    blockers = []
    seen = _index(reports, "lifecycle", blockers)
    native = _index(native_reports, "native", blockers)
    accounts = _index(account_reports, "clean-account", blockers)
    installations = dict.fromkeys(SYSTEMS, "untested")
    matrix = dict.fromkeys(SYSTEMS, "untested")
    exports = dict.fromkeys(SYSTEMS, "untested")
    require_signed = require_signed or policy is not None
    displays = "untested"
    if mac_displays is None:
        if require_signed:
            blockers.append("macOS mixed-display verification missing")
    elif "Darwin" in seen:
        try:
            _mac_displays(seen["Darwin"], mac_displays)
            displays = "passed"
        except ValueError as error:
            displays = "failed"
            blockers.append(f"macOS mixed-display verification failed. {error}")
    upgrades = _index(upgrade_reports, "upgrade", blockers)
    continuity = _upgrade_matrix(seen, upgrades, previous_wheel_sha256, require_signed, policy, first_release, blockers)
    signatures = dict.fromkeys(SYSTEMS, "untested" if require_signed else "unchecked")
    if require_signed and not _digest(wheel_sha256):
        blockers.append("Signed qualification requires the reference wheel")
    revision = None
    version = None
    for system in SYSTEMS:
        if system not in seen:
            blockers.append(f"{system} desktop release verification missing")
            continue
        report = seen[system]
        errors = list(lifecycle_problems(system, report))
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
        if require_signed or accounts:
            findings = list(_account(system, report, accounts.get(system)))
            if system in accounts:
                installations[system] = "failed" if findings else "passed"
            errors.extend(findings)
        mismatches = list(_exports(system, report, native.get(system)))
        if system in native:
            missing = [name for name, field in EXPORTS.items() if field not in _obj(report.get("project_parity"))]
            exports[system] = "failed" if mismatches else "incomplete" if missing else "passed"
            if missing:
                errors.append("lifecycle lacks export checksums for " + ", ".join(missing))
        if require_signed:
            commit = _clean_commit(report)
            if not commit:
                errors.append("release needs a clean recorded source revision")
            elif revision is None:
                revision = commit
            elif revision != commit:
                errors.append("used a different source revision")
            problems = list(trust.signing_blockers(system, report, policy))
            if system in native and native[system].get("signing") != report.get("signing"):
                problems.append("native and lifecycle signature checks disagree")
            signatures[system] = "failed" if problems else "passed"
            errors.extend(problems)
        blockers.extend(f"{system} {issue}" for issue in errors + mismatches)
    return {
        "status": "blocked" if blockers else "ready",
        "distribution_ready": require_signed and not blockers,
        "signatures": signatures,
        "platform_matrix": matrix,
        "native_exports": exports,
        "clean_accounts": installations,
        "mac_displays": displays,
        "upgrades": continuity,
        "untested_platforms": [name for name in SYSTEMS if name not in seen],
        "blockers": blockers,
    }
