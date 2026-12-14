"""Offline release checks. Read original evidence, never a precomputed success count."""
import argparse
import json
import math
from importlib.metadata import version
from pathlib import Path
from zipfile import BadZipFile

from mango import archive, interfaces, runner

if __package__:
    from . import benchmark, rotary_check, smoke, trials
else:
    import benchmark
    import rotary_check
    import smoke
    import trials

SYSTEMS = {"Darwin", "Linux", "Windows"}
PROFILES = {"motion", "power", "none"}
INVALID = (BadZipFile, OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError, ArithmeticError)


def decode(data):
    return json.loads(data, object_pairs_hook=interfaces.unique_pairs)


def check_dimensions(case, snapshot, measurements):
    """Use the frozen limits directly, independently of generated checks and pass labels."""
    run = snapshot.run
    plan = decode((run / "source/plan.json").read_bytes())
    assembly, parts = benchmark.geometry.load_step(run / "assembly.step", plan)
    rows = benchmark.indexed(snapshot.checks)
    issues = []
    for spec in case["checks"]:
        key = spec["id"]
        if spec["kind"] == "size":
            shape = assembly if spec["part"] == "assembly" else parts[spec["part"]]
            value = tuple(shape.bounding_box().size)["xyz".index(spec["axis"])]
        elif spec["kind"] == "gap":
            value = parts[spec["a"]].distance_to(parts[spec["b"]])
        else:
            issues.append(f"{key} has no independent measurement")
            continue
        bounds = [spec[k] for k in ("min", "max") if k in spec]
        if not bounds or not all(type(v) in (int, float) and math.isfinite(v) for v in bounds):
            issues.append(f"{key} needs frozen numeric limits")
            continue
        if not spec.get("min", 0) - 1e-6 <= value <= spec.get("max", math.inf) + 1e-6:
            issues.append(f"{key} measured {value:.6f} mm outside frozen limits")
        recorded = rows.get(key, {}).get("value")
        if type(recorded) not in (int, float) or not math.isclose(value, recorded, abs_tol=0.001, rel_tol=0):
            issues.append(f"{key} differs from STEP")
        measurements.setdefault("values_mm", {})[key] = value
    if "oracle" in case:
        try:
            measurements["motion"] = rotary_check.inspect(case["oracle"], parts, plan, run)
        except ValueError as exc:
            issues.append(str(exc))
    return issues


def review_issues(case, folder, row, measurements):
    project = folder / f"trial-{row['trial']:03}"
    snapshot = runner.snapshot(project)
    if (not snapshot.candidate or snapshot.candidate != row.get("candidate")
            or snapshot.run.name != row.get("run") or snapshot.pending):
        raise ValueError("missing or changed candidate")
    issues = []
    if (snapshot.run / "source/intent.txt").read_text(encoding="utf-8").strip() != case["brief"].strip():
        issues.append("brief changed")
    actual = trials.evidence(case, snapshot)
    if any(row.get(k) != v for k, v in actual.items()) or row.get("incomplete_evidence"):
        issues.append("ledger disagrees with saved evidence")
    if actual["unresolved"] or actual["unsupported"]:
        issues.append("unresolved or unsupported requirements")
    if actual["missing_bom"] != 0 or actual.get("incomplete_evidence"):
        issues.append("incomplete parts evidence")
    if actual["controller"] == "fail" or (case.get("require_controller") and actual["controller"] != "pass"):
        issues.append("controller evidence failed or missing")
    return issues + check_dimensions(case, snapshot, measurements)


def holdout(case, ledger):
    return audit_trials(case, ledger, holdout_required=True)


def audit_trials(case, ledger, *, holdout_required):
    rows = [decode(line) for line in ledger.read_bytes().splitlines()]
    summary = trials.summarize(rows)
    header = rows[0]
    expected = trials.protocol(case, header["provider"], header["trials"], header["timeout_s"])
    if any(header[k] != v for k, v in expected.items() if k not in ("system", "machine", "python")):
        raise ValueError("Ledger does not match the frozen case or trial protocol")
    blockers, false_passes, unverified = [], [], []
    if holdout_required and case.get("role") != "holdout":
        blockers.append("case was not reserved as a holdout before generation")
    known = (benchmark.BRIEF, benchmark.geometry.BRIEF, "Make a robot base no more than 80 mm wide.",
             "Design a two-wheel inspection cart under 100 mm wide. Keep the boards 6 mm apart.")
    if case["brief"].strip() in known:
        blockers.append("development fixture cannot serve as the holdout")
    if summary["remaining"] or summary["incomplete_attempts"]:
        blockers.append("unaccounted trials")
    if summary["outcomes"].get("review", 0) != summary["planned"]:
        blockers.append("one or more trials did not reach review")
    if summary["controller_failures"]:
        blockers.append("controller failure recorded")
    measurements = {}
    for row in rows[1:]:
        if row["type"] != "attempt":
            continue
        if row["status"] == "review":
            if row["attempt"] == 0:
                blockers.append("review without generation")
            try:
                issues = review_issues(case, ledger.parent, row, measurements.setdefault(str(row["trial"]), {}))
            except INVALID as exc:
                unverified.append({"trial": row["trial"], "reason": str(exc)})
                continue
            if issues:
                false_passes.append({"trial": row["trial"], "issues": issues})
    if unverified:
        blockers.append("review outcomes lack verifiable evidence")
    if false_passes:
        blockers.append("review outcomes failed independent checks")
    return {"summary": summary, "measurements": measurements, "case_sha256": header["case_sha256"],
            "false_passes": false_passes, "unverified": unverified, "blockers": blockers}


def interventions(original, folder):
    case = decode((folder / "case.json").read_bytes())
    expected = dict(original, role="fault_injection", faults=list(rotary_check.FAULTS),
                    source_sha256=trials.case_digest(original))
    if case != expected:
        raise ValueError("Fault study differs from the original case or intervention protocol")
    ledger = folder / "trials.jsonl"
    result = audit_trials(case, ledger, holdout_required=False)
    runs = [decode(line) for line in ledger.read_bytes().splitlines()]
    outcomes = [r for r in runs if r["type"] == "trial"]
    failed = {entry["trial"] for field in ("false_passes", "unverified") for entry in result[field]}
    if len(outcomes) != len(rotary_check.FAULTS) or any(t["repairs"] == 0 for t in outcomes):
        result["blockers"].append("not every injected fault triggered repair")
    result["verified_recovery"] = {
        "success": sum(t["repairs"] > 0 and t["status"] == "review" and t["trial"] not in failed
                       for t in outcomes),
        "total": len(rotary_check.FAULTS),
    }
    return result


def platform_results(reports, wheel_hash, references):
    seen, blockers = set(), []
    for report in reports:
        system = report["host"]["system"]
        if system in seen or system not in SYSTEMS:
            blockers.append("duplicate or unexpected native platform")
            continue
        seen.add(system)
        if (report["outcome"] != "pass" or report["mode"] != "archives"
                or report["wheel"]["sha256"] != wheel_hash):
            blockers.append(f"{system} failed or used a different wheel")
        studies = {row["profile"]: row for row in report["detached"]}
        if set(studies) != PROFILES or len(report["detached"]) != len(PROFILES):
            blockers.append(f"{system} incomplete or duplicate replay profiles")
            continue
        for profile, row in studies.items():
            expected = references.get(profile)
            if (not expected or row["runtime"]["system"] != system
                    or row["runtime"]["machine"] != report["host"]["machine"]
                    or row["runtime"]["mango"] != version("mango-robotics")
                    or any(row[k] != expected[k] for k in ("candidate", "sha256", "motion", "controller", "status"))):
                blockers.append(f"{system} {profile} replay differs from reference")
    return blockers + [f"{name} native replay missing" for name in sorted(SYSTEMS - seen)]


def reference(profile, path, candidate):
    if profile == "none":
        result = archive.inspect(path, candidate, replay=True)
    else:
        case = benchmark.geometry.FLAG if profile == "flag" else benchmark.CASE
        result = benchmark.evaluate(path, candidate, case)
        if result["status"] != "matched":
            raise ValueError("Reference rejected: " + ", ".join(result["issues"]))
    replay = result["replay"]
    if replay["motion"]["status"] != ("unavailable" if profile == "none" else "matched"):
        raise ValueError("Wrong motion profile")
    if profile == "power":
        if replay["controller"] != {"status": "matched", "scenarios": 6, "motor_cases": 6, "traces": 18}:
            raise ValueError("Missing Power traces")
    elif replay["controller"]["status"] != "unavailable":
        raise ValueError("Unexpected controller study")
    return dict(candidate=candidate, sha256=smoke.sha256(path), manual_checks=result["manual_checks"], **replay)


def qualify(args):
    results = {"references": {}, "blockers": []}
    blockers = results["blockers"]
    for profile in sorted(PROFILES | {"flag"}):
        source = getattr(args, profile)
        if not source:
            blockers.append(f"{profile} reference missing")
            continue
        try:
            results["references"][profile] = reference(profile, Path(source[0]), source[1])
        except INVALID as exc:
            blockers.append(f"{profile} reference rejected: {exc}")
    if args.holdout:
        try:
            case, ledger = args.holdout
            original = decode(case.read_bytes())
            results["holdout"] = holdout(original, ledger)
            blockers.extend(results["holdout"]["blockers"])
            if original.get("oracle", {}).get("kind") == "vertical_rotary_stack":
                if args.interventions:
                    study = interventions(original, args.interventions)
                    results["interventions"] = study
                    blockers.extend(f"Fault study: {reason}" for reason in study["blockers"])
                else:
                    blockers.append("rotary fault study missing")
        except INVALID as exc:
            blockers.append(f"Invalid holdout: {exc}")
    else:
        blockers.append("holdout missing")
    if not args.wheel:
        blockers.append("release wheel missing")
    try:
        if args.wheel and smoke.inspect_wheel(args.wheel):
            blockers.append("release wheel failed package inspection")
        results["wheel_sha256"] = smoke.sha256(args.wheel) if args.wheel else None
        reports = [decode(p.read_bytes()) for p in args.smoke]
        blockers.extend(platform_results(reports, results["wheel_sha256"], results["references"]))
    except INVALID as exc:
        blockers.append(f"Invalid platform evidence: {exc}")
    results["status"] = "blocked" if blockers else "ready"
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("motion", "power", "none", "flag"):
        parser.add_argument("--" + name, nargs=2, metavar=("ZIP", "ID"))
    parser.add_argument("--holdout", type=Path, nargs=2, metavar=("CASE", "LEDGER"))
    parser.add_argument("--interventions", type=Path, metavar="FOLDER")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--smoke", type=Path, action="append", default=[])
    result = qualify(parser.parse_args())
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] == "ready" else 1)
