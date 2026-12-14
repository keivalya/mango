"""Score an approved reference build against a frozen software baseline."""
import argparse
import csv
import io
import json
import math
import time
from collections import Counter

from mango import archive

if __package__:
    from . import benchmark_geometry as geometry
else:
    import benchmark_geometry as geometry

# Version these expectations independently of the editable example and candidate.
CASE = "doodle-v1"
BRIEF = ("Design a palm-sized two-wheel drawing robot that holds a 10 mm marker and traces "
         "a 50 mm square. Keep the footprint under 120 by 120 mm.")
REQUIREMENTS = {
    "R1": "Keep both footprint dimensions below 120 mm.",
    "R2": "Place two driven wheels on one axle line with room to spin.",
    "R3": "Hold a 10 mm marker at the midpoint of that axle.",
    "R4": "Trace a square with 50 mm sides on level paper.",
}
CORNERS = [[0, 0], [0, 50], [-50, 50], [-50, 0], [0, 0]]
TOLERANCE_MM = 1.0
PARTS = {"deck", "left_motor", "right_motor", "left_wheel", "right_wheel",
         "skid", "battery", "controller", "marker"}


def square_error(rows):
    """Check ordered sides, including the return to the start, using actual tool positions."""
    side = 0
    last = None
    for sample, row in enumerate(rows):
        point = float(row["tool_x_mm"]), float(row["tool_y_mm"])
        start, end = CORNERS[side:side + 2]
        nearest = [min(max(x, min(a, b)), max(a, b)) for x, a, b in zip(point, start, end)]
        if (not all(map(math.isfinite, point)) or math.dist(point, nearest) > TOLERANCE_MM
                or (sample == 0 and math.dist(point, start) > TOLERANCE_MM)):
            return f"sample {sample} outside side {side + 1}"
        if last is not None and math.dist(point, last) > 2 * TOLERANCE_MM:
            return f"sample {sample} leaves a gap in the path"
        if side < 3 and math.dist(point, end) <= TOLERANCE_MM:
            side += 1
        last = point
    if side != 3 or math.dist(last, CORNERS[-1]) > TOLERANCE_MM:
        return "incomplete square"


def indexed(rows):
    result = {row["id"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("Duplicate evidence ID")
    return result


def score(bundle, replay):
    plan = bundle.json("source/plan.json")
    requirements = indexed(plan["requirements"])
    checks = indexed(bundle.json("report.json")["checks"])
    issues = []
    if bundle.read("source/intent.txt").decode().strip() != BRIEF:
        issues.append("brief changed")
    for key, text in REQUIREMENTS.items():
        if requirements.get(key, {}).get("text") != text:
            issues.append(f"{key} missing or changed")
    dimensions = {
        "width": ("assembly", "x", "R1"),
        "depth": ("assembly", "y", "R1"),
        "barrel": ("marker", "x", "R3"),
    }
    definitions = indexed(plan["checks"])
    for name, expected in dimensions.items():
        spec = definitions.get(name, {})
        if spec.get("kind") != "size" or (spec.get("part"), spec.get("axis"), spec.get("requirement")) != expected:
            issues.append(f"{name} measures a different feature")
        check = checks.get(name, {})
        value = check.get("value")
        if (check.get("status") != "pass" or type(value) not in (float, int)
                or not (9.99 <= value <= 10.01 if name == "barrel" else 0 < value < 120)):
            issues.append(f"{name} missing or outside limits")
    for name in ("motion_drive_left", "motion_drive_right", "motion_track", "motion_tool",
                 "left_clearance", "right_clearance", "motion_path", "motion_corners"):
        if checks.get(name, {}).get("status") != "pass":
            issues.append(f"{name} missing or unresolved")
    for name in ("running_fit", "retention", "trace"):
        if checks.get(name, {}).get("status") != "manual":
            issues.append(f"missing manual review: {name}")
    target = plan.get("motion", {}).get("target", {})
    if target.get("path") != CORNERS or target.get("requirement") != "R4" or target.get("tolerance") != TOLERANCE_MM:
        issues.append("square target changed")
    if replay["motion"]["status"] != "matched":
        issues.append("motion unavailable")
    else:
        error = square_error(csv.DictReader(io.StringIO(bundle.read("trace.csv").decode())))
        if error:
            issues.append(error)
    parts = set(indexed(plan["parts"]))
    bom = list(csv.DictReader(io.StringIO(bundle.read("BOM.csv").decode())))
    ids = Counter(row["id"] for row in bom)
    for name in sorted(PARTS | parts | ids.keys()):
        if name not in parts or ids[name] != 1:
            issues.append(f"part or BOM entry missing or duplicated: {name}")
    for row in bom:
        if any(not (row.get(field) or "").strip() for field in ("name", "material", "process")):
            issues.append(f"incomplete BOM entry: {row['id']}")
    return issues


def evaluate(path, candidate, case=CASE):
    started = time.monotonic()
    result = {"case": case, "candidate": candidate}
    try:
        with archive.checked(path, candidate, replay=True) as (bundle, evidence):
            if case == CASE:
                measured, issues = geometry.doodle(bundle)
                issues.extend(score(bundle, evidence["replay"]))
            elif case == geometry.FLAG:
                measured, issues = geometry.flag(bundle)
            else:
                raise ValueError("Unknown benchmark case")
            result["measured"] = measured
            result.update(status="blocked" if issues else "matched", issues=issues,
                          manual_checks=evidence["manual_checks"], replay=evidence["replay"])
    except (ValueError, OSError, RuntimeError, csv.Error) as exc:
        result.update(status="invalid", issues=[str(exc)])
    result["evaluation_ms"] = round((time.monotonic() - started) * 1000)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive")
    parser.add_argument("candidate")
    parser.add_argument("--case", choices=(CASE, geometry.FLAG), default=CASE)
    args = parser.parse_args()
    result = evaluate(args.archive, args.candidate, args.case)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] == "matched" else 1)
