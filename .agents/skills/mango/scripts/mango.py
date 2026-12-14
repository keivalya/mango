# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["build123d==0.11.1"]
# ///
"""Build, inspect and approve local robot design candidates for the Mango skill."""

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from collections import Counter
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import decision
import lock
from plan import PLAN_FORMAT, REPORT_FORMAT, format_version, portable_path, require, validate

SCRIPTS = Path(__file__).resolve().parent
SOURCES = ("intent.txt", "plan.json", "model.py", "guide.md")
OPTIONAL = ("components.json",)  # Kept by people. Every build snapshots it when present.
ATTEMPT = "attempt.json"  # A failed run's record, in place of manifest.json
ATTEMPT_FORMAT = 1
STAGING = ".staging"  # Under runs/. A run is built here and appears under runs/ only when recorded.


def say(label, detail):
    field = f"{label:<10}"
    if sys.stdout.isatty():
        if "NO_COLOR" not in os.environ:
            colors = {"pass": 35, "fail": 203, "Stopped": 203, "manual": 109}
            field = f"\033[1;38;5;{colors.get(label, 214)}m{field}\033[0m"
        if label in ("pass", "fail", "manual"):
            width = max(32, shutil.get_terminal_size().columns - 14)
            detail = ("\n" + " " * 13).join(textwrap.wrap(detail, width, break_long_words=False))
    print(f"  {field} {detail}", flush=True)


def dump(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def files(folder):
    for path in sorted(folder.iterdir()):
        if path.name in (".DS_Store", "__pycache__"):
            continue
        require(not path.is_symlink(), f"Use a local copy instead of symlink {path}")
        if path.is_dir():
            yield from files(path)
        else:
            require(path.is_file(), f"Expected a regular file at {path}")
            yield path


def inputs(project):
    for name in SOURCES:
        path = project / name
        require(
            path.is_file() and not path.is_symlink() and path.stat().st_size,
            f"Missing or empty design file: {path}",
        )
        yield path
    for name in OPTIONAL:
        path = project / name
        if path.exists() or path.is_symlink():
            require(path.is_file() and not path.is_symlink(), f"Expected a regular file at {path}")
            yield path
    extras = project / "extras"
    require(not extras.is_symlink(), "extras must be a local directory")
    if extras.exists():
        yield from files(extras)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(root, paths):
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in paths}


def record_attempt(run):
    """List a failed run's files by hash so its evidence can be reviewed as recorded.

    Candidate discovery, approval and release read only manifest.json, so this record can never
    make a failed run reviewable or approvable. It pins whatever the run kept: the report, the
    source snapshot and, when the build got that far, geometry, preview and motion trace.
    """
    listing = manifest(run, (p for p in files(run) if p != run / ATTEMPT))
    dump(run / ATTEMPT, {"format_version": ATTEMPT_FORMAT, "run": run.name, "status": "failed", "files": listing})


def latest(project):
    runs = project / "runs"
    require(not runs.is_symlink(), "Use a local runs folder")
    if not runs.exists():
        return 0
    return max((int(p.name) for p in runs.iterdir() if p.name.isdecimal()), default=0)


def publish(run, final):
    """Move a staged run into place with one rename, after checking every file against its record.

    A run without a record (one holding links) is still published, so its report stays readable.
    """
    record = next((run / name for name in ("manifest.json", ATTEMPT) if (run / name).is_file()), None)
    if record is not None:
        listing = load(record)
        expected = listing if record.name == "manifest.json" else listing["files"]
        require(
            expected == manifest(run, (p for p in files(run) if p != record)),
            f"Run {final.name} changed before it was published",
        )
    require(not final.exists() and not final.is_symlink(), f"Run {final.name} already exists")
    run.rename(final)
    with suppress(OSError):
        run.parent.rmdir()


def write_csv(path, rows):
    """Keep externally supplied cells as literal text in spreadsheet applications."""
    def literal(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    with path.open("w", encoding="utf-8", newline="") as out:
        csv.writer(out).writerows([literal(cell) for cell in row] for row in rows)


def cell(text):
    """One Markdown table cell on one line."""
    return " ".join(str(text).split()).replace("|", "\\|")


def lead(summary, error=None):
    """The opening of review.md: the outcome, the leading finding and up to three results."""
    state = "**Ready for design review.**" if summary["state"] == "ready" else "**Repair needed.**"
    lines = [f"{state} {summary['headline']}", ""]
    finding = summary["finding"]
    if finding and not finding.get("tier") and error:
        finding = {**finding, "detail": error}  # The whole message, not only its first sentence
    if finding:
        others = summary["more"]
        more = f" {others} more open item{'s' if others != 1 else ''} below." if others else ""
        lines.extend([f"**{finding['title']}.** {finding['detail']}{more}", ""])
    if summary["facts"]:
        lines.extend(["| Requirement | Result | Evidence |", "| --- | --- | --- |"])
        for fact in summary["facts"]:
            requirement, source = fact["requirement"], fact["sources"][0]
            if fact["requirement_text"]:
                requirement += " · " + fact["requirement_text"]
            evidence = f"{fact['evidence']} · [{source}]({source})"
            lines.append(f"| {cell(requirement)} | {cell(fact['shown'])} | {evidence} |")
        lines.append("")
    return lines


def review(
    run, plan, report, summary, simulation=None, records=None, electrical=None, motion_energy=None
):
    fields = ("id", "name", "material", "process")
    rows = [fields, *([part[k] for k in fields] for part in plan["parts"])]
    write_csv(run / "BOM.csv", rows)
    if records:
        import costing
        from components import quantity_rows

        write_csv(run / "quantities.csv", quantity_rows(records))
        estimate = costing.from_source(run / "source")
        dump(run / "costs.json", estimate)
        write_csv(run / "costs.csv", costing.rows(estimate))

    has_electrical = electrical is not None
    lines = [
        f"# {plan['name']} · Run {run.name}",
        "",
        *lead(summary, report.get("error")),
        (
            "[Explore in 3D](preview.html) · "
            + ("[Trajectory](trajectory.svg) · " if simulation else "")
            + "[STEP](assembly.step) · [Parts](BOM.csv) · "
            + ("[Quantities](quantities.csv) · [Costs](costs.csv) · " if records else "")
            + (
                "[Wiring](wiring.svg) · [Connections](connections.csv) · "
                "[Electrical analysis](electrical.json) · "
                if has_electrical else ""
            )
            + "[Build guide](source/guide.md) · [Original prompt](source/intent.txt)"
        ),
        "",
        (
            "Automatic checks cover the modeled pose"
            + (", an ideal replay of the motion commands" if simulation else "")
            + (", the component records" if records else "")
            + (", and the proposed electrical connections" if has_electrical else "")
            + ". Manual checks remain open, even after design approval."
        ),
        "",
        "## Verification",
        "",
    ]
    # Failures first, then open checks, each with the kind of evidence behind it
    order = {"fail": 0, "manual": 1}
    for row in sorted(summary["checks"], key=lambda r: order.get(r["status"], 2)):
        key = row["requirement"] or "CAD"
        lines.append(
            f"- **{row['status'].upper()}** · {key} / {row['id']} — {row['detail']} *({row['evidence']})*"
        )
    if simulation:
        lines.extend(["", "## Motion simulation", "", *simulation.summary()])
    if electrical and "power_study" in electrical:
        from power import summary as power_summary

        lines.extend(["", *power_summary(electrical["power_study"])])
    if (run / "balance.json").exists():
        from balance import summary as balance_summary

        lines.extend(["", *balance_summary(load(run / "balance.json"))])
    if motion_energy:
        from energy import summary as energy_summary

        lines.extend(["", *energy_summary(motion_energy)])
    if records:
        from components import summary

        lines.extend(["", *costing.summary(estimate)])
        lines.extend(["", "## Components", "", *summary(records)])
    meshes = sorted((run / "print").glob("*.stl"))
    if meshes:
        lines.extend(
            [
                "",
                "## Parts to slice",
                "",
                "Each file sits at Z = 0 in its planned orientation. Inspect the layers before printing.",
                "",
            ]
        )
        lines.extend(f"- [{p.name}](print/{p.name})" for p in meshes)
    for title, items in [
        ("Requirements", [f"{r['id']} · {r['text']}" for r in plan["requirements"]]),
        ("Assumptions", plan["assumptions"]),
        ("Interfaces", plan["interfaces"]),
    ]:
        if items:
            lines.extend(["", f"## {title}", "", *(f"- {item}" for item in items)])
    (run / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_model(source, step):
    """Execute trusted model.py separately. Keep its traceback local and report its last line."""
    try:
        child = subprocess.run(
            [sys.executable, "-B", *(["-I"] if os.getenv("MANGO_RECIPE_COMPILER") else []),
             SCRIPTS / "synthesize.py", step],
            cwd=source,
            stderr=subprocess.PIPE,
            timeout=180,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("model.py did not finish within 180 s") from None
    if child.returncode:
        log = child.stderr.decode("utf-8", errors="replace")
        sys.stderr.write(log)
        sys.stderr.flush()
        lines = [line.strip() for line in log.splitlines() if line.strip()]
        raise ValueError(
            "model.py stopped with " + (lines[-1] if lines else f"exit status {child.returncode}")
        )


def refuse_newer(project):
    """Stop before creating a run if a newer Mango wrote this plan."""
    try:
        plan = load(project / "plan.json")
    except (OSError, ValueError):
        return  # The build reports a missing or malformed plan in its own run
    format_version(plan, "plan.json", PLAN_FORMAT)


def verification_module():
    """Use the adjacent package in a checkout or wheel. Standalone skills remain usable."""
    if SCRIPTS.parent.name == "skill" and SCRIPTS.parent.parent.name == "mango":
        root = SCRIPTS.parents[2]
    elif SCRIPTS.parent.parent.name == "skills" and SCRIPTS.parents[2].name == ".agents":
        root = SCRIPTS.parents[3] / "src"
    else:
        return None
    if not (root / "mango" / "verification.py").is_file():
        return None
    # The standalone script is itself named mango.py. Resolve the package first.
    sys.path.insert(0, str(root))
    try:
        from mango import verification
    finally:
        sys.path.pop(0)
    return verification


def build(project):
    project = project.resolve()
    refuse_newer(project)
    final = project / "runs" / f"{latest(project) + 1:03d}"
    staging = final.parent / STAGING
    require(not staging.is_symlink(), "Use a local runs folder")
    if staging.exists():
        shutil.rmtree(staging)  # Left by a build that was killed before it recorded anything
    run = staging / final.name
    source = run / "source"
    run.mkdir(parents=True)
    say("MANGO", f"{project.name}  /  run {final.name}")
    try:
        for path in inputs(project):
            target = source / path.relative_to(project)
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(path, target)
        plan = load(source / "plan.json")
        validate(plan)
        say(
            "Plan",
            f"{plan['name']}  ·  {len(plan['requirements'])} requirements  ·  "
            f"{len(plan['parts'])} parts",
        )
        records = None
        if (source / "components.json").exists():
            import components

            records = components.validate(load(source / "components.json"), plan)
            kinds = [record["kind"] for record in records["components"]]
            verified = sum(record["status"] == "verified" for record in records["components"])
            say(
                "Components",
                f"{len(kinds)} records  ·  {verified} of {kinds.count('purchased')} purchased verified",
            )
        netlist = source / "extras" / "netlist.json"
        electrical = None
        if netlist.exists():
            import electronics

            electrical = electronics.analyze(load(netlist), records, plan)
            dump(run / "electrical.json", electrical)
            (run / "wiring.svg").write_text(electronics.schematic(electrical["nets"]), encoding="utf-8")
            write_csv(run / "connections.csv", electronics.connections(electrical["nets"]))
        before = manifest(source, files(source))
        step = run / "assembly.step"
        say("Build", "Generating assembly.step")
        run_model(source, step)
        require(before == manifest(source, files(source)), "Model modified its inputs")
        say("Verify", "Reading back STEP and checking the assembly")
        from preview import write_preview
        from simulate import simulate
        from verify import export_meshes, verify

        parts, checks = verify(step, plan)
        simulation = simulate(plan, parts)
        if simulation:
            say("Simulate", simulation.replay.describe())
            # After the motion rows measured on the solids, before the plan's own checks
            after = 1 + max(i for i, row in enumerate(checks) if row["id"].startswith("motion_"))
            checks[after:after] = simulation.rows
        if records:
            rows = components.checks(records, plan, parts)
            taken = {row["id"] for row in checks} & {row["id"] for row in rows}
            require(not taken, f"Rename check {', '.join(sorted(taken))}. Component rows use that ID")
            # Before the plan's own checks, which verify lists last
            at = len(checks) - len(plan["checks"])
            checks[at:at] = rows
        if electrical:
            rows = electrical["checks"]
            taken = {row["id"] for row in checks} & {row["id"] for row in rows}
            require(not taken, f"Rename check {', '.join(sorted(taken))}. Electrical rows use that ID")
            checks.extend(rows)
        balance_path = source / "extras" / "balance.json"
        balance_report = None
        if balance_path.exists():
            import balance

            require(simulation and records, "Balance requires motion and component records")
            require(all(r["id"] != "static_balance" for r in checks), "Rename the static_balance check")
            result = balance.analyze(load(balance_path), parts, records, simulation.replay)
            balance_report = result
            dump(run / "balance.json", result)
            detail = "Missing masses for " + ", ".join(result["missing"])
            if not result["missing"]:
                detail = (f"Estimated support margin {result['margin_mm']:.2f} mm. "
                          f"Lower bound {result['margin_lower_mm']:.2f} mm. Review mass assumptions.")
            checks.append({"id":"static_balance", "status":"manual", "detail":detail})
        motion_energy = None
        load_path = source / "extras" / "motion-load.json"
        if load_path.exists():
            import energy

            require(simulation and records, "motion-load.json needs a motion replay and component records")
            require(all(r["id"] != "motion_energy" for r in checks), "Rename the motion_energy check")
            motion_energy, phases = energy.analyze(load(load_path), simulation.replay, records, electrical, balance=balance_report)
            dump(run / "energy.json", motion_energy)
            if phases:
                columns = tuple(phases[0])
                write_csv(run / "energy.csv", [columns, *([row[c] for c in columns] for row in phases)])
            if motion_energy["status"] == "estimate":
                (run / "energy.svg").write_text(energy.chart(motion_energy, phases), encoding="utf-8")
            checks.append({
                "id": "motion_energy",
                "status": "manual",
                "detail": motion_energy.get("reason", "Review assumed motion loads and usable capacity in energy.json."),
            })
        if electrical and simulation and not any(row["status"] == "fail" for row in checks):
            verification = verification_module()
            evidence = verification.stage(run) if verification else None
            if evidence and evidence["result"] != "pass":
                require(all(row["id"] != "controller_verification" for row in checks),
                        "Rename the controller_verification check")
                failed_control = evidence["result"] == "fail"
                checks.append({
                    "id": "controller_verification",
                    "status": "fail" if failed_control else "manual",
                    "detail": ("Controller verification failed." if failed_control else
                               "Some controller checks could not run.") + " See verification/index.json.",
                })
        for row in sorted(checks, key=lambda row: row["status"] == "manual"):
            say(row["status"], f"{row['id']}  ·  {row['detail']}")
        counts = Counter(row["status"] for row in checks)
        failed = counts["fail"] > 0
        say(
            "Checks",
            f"{counts['pass']} passed  ·  {counts['fail']} failed  ·  {counts['manual']} manual",
        )
        report = {
            "format_version": REPORT_FORMAT,
            "status": "failed" if failed else "review",
            "checks": checks,
        }
        attempt = os.environ.get("MANGO_BUILD_ATTEMPT")
        if attempt and len(attempt) == 32 and all(c in "0123456789abcdef" for c in attempt):
            report["attempt"] = attempt
        if simulation:
            names = ("source/plan.json", "assembly.step")
            simulation.write(run, {name: digest((run / name).read_bytes()) for name in names})
        if not failed:
            export_meshes(parts, plan, run / "print")
        if not failed and manifest(project, inputs(project)) != manifest(source, files(source)):
            # A candidate must describe the files the reviewer will approve. Never issue a stale one.
            failed = True
            report.update(status="failed", error="Design files changed during the build. Rebuild them.")
        # The same summary the terminal and Studio show, as it stands when the build finishes
        studies = {"energy": motion_energy}
        optional = (("balance", run / "balance.json"), ("components", source / "components.json"),
                    ("simulation", run / "simulation.json"))
        for name, path in optional:
            if path.exists():
                studies[name] = load(path)
        summary = decision.decide(
            {"run": run.name, "building": True, "status": report["status"], "checks": checks,
             "error": report.get("error")},
            plan, studies, frozenset(),
        )
        labels = {p["id"]: p["name"] for p in plan["parts"]}
        write_preview(run / "preview.html", plan["name"], parts, labels, summary)
        review(run, plan, report, summary, simulation, records, electrical, motion_energy)
        dump(run / "report.json", report)
        if failed:
            record_attempt(run)
        else:
            dump(run / "manifest.json", manifest(run, files(run)))
    except Exception as exc:
        failure = {"format_version": REPORT_FORMAT, "status": "failed", "error": str(exc)}
        dump(run / "report.json", failure)
        with suppress(OSError, ValueError):  # A run holding links stays unrecorded. Keep the error.
            record_attempt(run)
        with suppress(OSError, ValueError):  # Otherwise the next build clears it. Keep the error.
            publish(run, final)
        raise
    publish(run, final)
    say("Review", final / "review.md")
    say("3D view", final / "preview.html")
    if report.get("error"):
        say("Stopped", report["error"])
        return 1
    if failed:
        say("Repair", "Fix the failed checks in the project and build again.")
        return 1
    say("Candidate", token(final))
    return 0


def token(run):
    return run.name + "-" + digest((run / "manifest.json").read_bytes())[:12]


def inspect_candidate(project, receipt=None):
    number = latest(project)
    require(number, "Build a candidate first")
    run = project / "runs" / f"{number:03d}"
    require(not run.is_symlink(), "Expected a local run directory")
    require((run / "report.json").exists(), f"Run {run.name} incomplete. Rebuild.")
    report = load(run / "report.json")
    format_version(report, f"Run {run.name} report.json", REPORT_FORMAT)
    require(report.get("status") == "review", f"Run {run.name} failed. See {run / 'report.json'}")
    listing = run / "manifest.json"
    expected = load(listing)
    require(all(portable_path(name) for name in expected), "Unsafe archive path")
    require(
        expected == manifest(run, (p for p in files(run) if p != listing)),
        "Candidate contents changed. Rebuild before approval.",
    )
    if any(key.startswith("verification/") for key in expected):
        verification = verification_module()
        require(verification is not None, "Open this design with Mango to verify its controller.")
        outcome = verification.review(run, expected)
        if receipt is not None:
            receipt["verification"] = outcome
    require(
        manifest(project, inputs(project)) == manifest(run / "source", files(run / "source")),
        "Design changed. Rebuild before approval.",
    )
    return run


def approve(project, candidate):
    receipt = {}
    run = inspect_candidate(project, receipt)
    listing = (run / "manifest.json").read_bytes()
    require(
        candidate == run.name + "-" + digest(listing)[:12],
        "Use the exact candidate ID from the latest review",
    )
    releases = project / "releases"
    require(not releases.is_symlink(), "Use a local releases folder")
    releases.mkdir(exist_ok=True)
    archive = releases / f"v{run.name}.zip"
    already = f"Run {run.name} is already approved at {archive}. Approval happens once per run."
    if archive.exists() or archive.is_symlink():
        raise FileExistsError(already)
    receipt.update({
        "candidate": candidate,
        "approved_at": datetime.now(UTC).isoformat(),
        "scope": "Design review only. Manual checks remain open.",
    })
    with TemporaryDirectory(dir=releases) as staging:
        staged = Path(staging) / archive.name
        with ZipFile(staged, "x", compression=ZIP_DEFLATED) as out:
            for name, expected in json.loads(listing).items():
                data = (run / name).read_bytes()
                require(digest(data) == expected, f"{name} changed during approval")
                out.writestr(name, data)
            out.writestr("manifest.json", listing)
            out.writestr("approval.json", json.dumps(receipt, indent=2))
        require(candidate == token(inspect_candidate(project)), "Candidate changed during approval")
        try:
            os.link(staged, archive)  # Publish the complete ZIP without replacing an earlier approval.
        except FileExistsError:
            raise FileExistsError(already) from None
    say("Approved", archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name, help_text in [
        ("build", "run trusted model.py and check a new design candidate"),
        ("status", "check whether the latest candidate still matches the project"),
        ("approve", "archive a specific design after explicit human approval"),
    ]:
        action = actions.add_parser(name, help=help_text)
        action.add_argument("project", type=Path)
        if name == "approve":
            action.add_argument("candidate", help="ID printed at review, including its hash")
    args = parser.parse_args()
    project = args.project.resolve()
    try:
        require(project.is_dir(), f"No such project: {project}")
        if args.action == "build":
            with lock.hold(project):
                return build(project)
        if args.action == "approve":
            with lock.hold(project):
                approve(project, args.candidate)
        else:
            run = inspect_candidate(project)
            say("Candidate", token(run))
            say("Review", run / "review.md")
            say("3D view", run / "preview.html")
            archive = project / "releases" / f"v{run.name}.zip"
            if archive.exists():
                say("Approved", archive)
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        ImportError,
        subprocess.SubprocessError,
    ) as exc:
        say("Stopped", str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
