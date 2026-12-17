"""Rehearse a desktop upgrade and both rollback paths using two verified native builds."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import build_desktop as build, desktop_native as native, desktop_qualification as audit
from tools import desktop_release as release, desktop_trust as trust

INITIAL = audit.INITIAL_DRAFT
EDITED = audit.EDITED_DRAFT
FAILURE = "Simulated startup failure after the new desktop passed its version check"


@dataclass(frozen=True)
class _Build:
    manifest: dict
    root: Path
    signing: dict

    @property
    def identity(self):
        return audit.build_identity({**self.manifest, "signing": self.signing})

    def check(self, path):
        release.check_installed_copy(path, self.manifest["platform"]["system"], self.manifest["version"], self.signing)


def _project_digest(project):
    hashes = build.bundle_inventory(project)["file_hashes"]
    # Opening a project refreshes the process id. Keep the lock's presence in the inventory.
    if ".mango/lock" in hashes:
        hashes[".mango/lock"] = "pid"
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def _probe(app, project, env, system, parity, expected, replacement=None):
    """Exercise the same draft transport as Studio, without submitting a design job."""
    with native.edit_service(app, project, env, system) as request:
        session = request("jobs/session")
        if session.get("draft") != expected:
            raise release.ReleaseError("Reopened desktop did not recover the expected draft")
        candidate, files = native.read_approved_files(request, project, session["token"])
        if (candidate != parity["candidate"] or files["v001.zip"] != parity["archive_sha256"]
                or files["assembly.step"] != parity["step_sha256"]):
            raise release.ReleaseError("Approved candidate, STEP or archive changed across versions")
        if replacement is not None:
            request("jobs/draft", expected=202, body={"previous": expected, "text": replacement},
                    token=session["token"])
            session = request("jobs/session")
            if session.get("draft") != replacement:
                raise release.ReleaseError("Desktop did not retain the edited draft")
        return hashlib.sha256(session["draft"].encode()).hexdigest()


def _exercise(work, lifecycle, previous, target, parity):
    system = previous.manifest["platform"]["system"]
    apps, home, bin_dir = (work / name for name in ("Applications", "home", "bin"))
    for path in (apps, home, bin_dir):
        path.mkdir()
    source, project = map(release.fixture_project, (lifecycle, work))
    original = _project_digest(source)
    native.copy_fixture(lifecycle, previous.manifest, project)
    if _project_digest(project) != original:
        raise release.ReleaseError("Project copy differs from the original")
    installed = apps / previous.manifest["bundle"]["name"]
    python = build.runtime_python(installed / build.platform_spec(system)["runtime_rel"], system=system)
    env = release.fixture_environment(home, bin_dir, python, interactive=True)
    steps = []

    def fail_after_swap(path):
        target.check(path)
        raise release.ReleaseError(FAILURE)

    def record(name, result, status, active, expected, replacement=None):
        if result["status"] != status or result["active"] != release._summary(active.manifest):
            reason = result.get("reason", "wrong active version")
            raise release.ReleaseError(f"{name} did not activate the expected desktop version ({reason})")
        if os.path.samestat(first, installed.stat()) != (active is previous):
            raise release.ReleaseError(f"{name} restored the wrong application directory")
        draft = _probe(installed, project, env, system, parity, expected, replacement)
        digest = _project_digest(project)
        if digest != original:
            raise release.ReleaseError(f"Project files changed during {name}")
        steps.append({"step": name, "version": result["active"]["version"],
                      "project_sha256": digest, "draft_sha256": draft})
        print(f"  pass  {name}  ·  {result['active']['version']}", flush=True)

    result = release.install_bundle(previous.root, previous.manifest, apps, check_installed=previous.check)
    first = installed.stat()
    record("baseline", result, "installed", previous, "", INITIAL)

    result = release.upgrade_bundle(apps, target.root, target.manifest, check_installed=fail_after_swap)
    if result.get("reason") != FAILURE:
        reason = result.get("reason", result["status"])
        raise release.ReleaseError(f"Expected rollback only after the deliberate startup failure ({reason})")
    previous.check(installed)
    record("automatic_rollback", result, "rolled_back", previous, INITIAL)

    result = release.upgrade_bundle(apps, target.root, target.manifest, check_installed=target.check)
    record("upgrade", result, "upgraded", target, INITIAL, EDITED)
    result = release.rollback_bundle(apps, check_installed=previous.check)
    record("manual_rollback", result, "rolled_back", previous, EDITED)
    result = release.upgrade_bundle(apps, target.root, target.manifest, check_installed=target.check)
    record("reupgrade", result, "upgraded", target, EDITED)

    drafts = home / ".mango/desktop/drafts"
    saved = build.bundle_inventory(drafts)["file_hashes"]
    if steps[-1]["draft_sha256"] not in saved.values():
        raise release.ReleaseError("Edited draft was not persisted before uninstall")
    release.uninstall_bundle(apps)
    if any(apps.iterdir()) or build.bundle_inventory(drafts)["file_hashes"] != saved:
        raise release.ReleaseError("Uninstall left application files or changed saved drafts")
    if _project_digest(project) != original or _project_digest(source) != original:
        raise release.ReleaseError("Project files changed during the upgrade rehearsal")
    return steps


def _manifest(artifact):
    data = json.loads(artifact.with_name(artifact.name + ".release.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("platform"), dict):
        raise release.ReleaseError("Expected a desktop release manifest")
    return data


def verify(previous_app, target_app, lifecycle, *, policy=None, offline=True):
    system, machine = platform.system(), platform.machine()
    previous, target = map(_manifest, (previous_app, target_app))
    for item in (previous, target):
        if item["platform"].get("system") != system or item["platform"].get("machine") != machine:
            raise release.ReleaseError("Both builds must match this operating system and architecture")
    problems = list(audit.upgrade_pair_problems(system, machine, previous, target))
    if problems:
        raise release.ReleaseError(", ".join(problems))
    baseline = json.loads((lifecycle / "desktop-release-report.json").read_text(encoding="utf-8"))
    if (not isinstance(baseline, dict) or not isinstance(baseline.get("host"), dict)
            or list(audit.lifecycle_problems(system, baseline))
            or baseline.get("installation") != build.installers.installation_record(system, previous["version"])
            or not baseline["project_parity"].get("step_sha256")):
        raise release.ReleaseError("Expected a complete passing lifecycle report for the previous build")
    parity = baseline["project_parity"]
    with (release.verified_installation(previous_app, previous, policy=policy, offline=offline) as old,
          release.verified_installation(target_app, target, policy=policy, offline=offline) as new,
          tempfile.TemporaryDirectory(prefix="mango-upgrade-") as folder):
        before, after = _Build(previous, *old), _Build(target, *new)
        if before.identity != audit.build_identity(baseline):
            raise release.ReleaseError("Previous lifecycle report does not match the verified build")
        steps = _exercise(Path(folder).resolve(), lifecycle, before, after, parity)
    return {
        "format_version": audit.REPORT_FORMAT, "outcome": "pass", "system": system, "machine": machine,
        "previous": {**before.identity, "update_probe": baseline.get("update_probe")}, "target": after.identity,
        "project_parity": {key: parity[key] for key in ("candidate", "manifest_sha256", "archive_sha256",
                                                      "step_sha256", "matched")},
        "steps": steps, "uninstall_preserved_data": True,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous_app", type=Path)
    parser.add_argument("target_app", type=Path)
    parser.add_argument("previous_workspace", type=Path, help="previous verify workspace with the approved project")
    parser.add_argument("--report", type=Path, required=True, help="new JSON file outside both builds")
    parser.add_argument("--trust", type=Path, help="verify both builds against a public publisher policy")
    parser.add_argument("--offline", action="store_true", help="disable online trust assessment")
    args = parser.parse_args(argv)
    try:
        if args.report.exists() or args.report.is_symlink():
            parser.error("Choose a new report file")
        for source in (args.previous_app, args.target_app, args.previous_workspace):
            if args.report.resolve().is_relative_to(source.resolve()):
                parser.error("Store the report outside the builds and original workspace")
        report = verify(args.previous_app, args.target_app, args.previous_workspace,
                        policy=trust.load_policy(args.trust), offline=args.offline or not args.trust)
        with args.report.open("x", encoding="utf-8") as output:
            json.dump(report, output, indent=2)
            output.write("\n")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, release.ReleaseError) as exc:
        parser.exit(1, f"Upgrade verification failed. {exc}\n")
    print(f"PASS  ·  uninstall preserved project and draft  ·  {args.report}")


if __name__ == "__main__":
    main()
