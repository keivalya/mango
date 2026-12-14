"""Independent STEP and hinge checks for the fixed reference designs."""
import csv
import io
import math
import tempfile
from pathlib import Path

FLAG = "hinged-flag-v1"
BRIEF = ("On a 60 × 40 × 10 mm base, swing a 40 mm flag from upright toward +X through 90 degrees "
         "in one second. Pivot at (20, 0, 12) mm about +Y. Keep the angle between -5 and 95 degrees.")
PIVOT = (20, 0, 12)
TIP = (20, 0, 52)
CAD_MM = 0.001
ANGLE_DEG = 0.001
ARC_MM = 0.01


def read_step(bundle):
    """Copy only the verified STEP, including assemblies larger than the JSON read limit."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "assembly.step"
        with path.open("wb") as target:
            bundle.copy_verified("assembly.step", target)
        return load_step(path, bundle.json("source/plan.json"))


def load_step(path, plan):
    import build123d as cad

    assembly = cad.import_step(path)
    parts = {child.label: child for child in assembly.children}
    expected = [part["id"] for part in plan["parts"]]
    if len(parts) != len(assembly.children) or sorted(parts) != sorted(expected):
        raise ValueError("STEP labels differ from plan")
    if not all(isinstance(part, cad.Solid) and part.is_valid and part.volume > 0 for part in parts.values()):
        raise ValueError("Invalid STEP solid")
    return assembly, parts


def compare_report(bundle, dimensions):
    checks = {row["id"]: row for row in bundle.json("report.json")["checks"]}
    issues = []
    for name, measured in dimensions.items():
        row = checks.get(name, {})
        value = row.get("value")
        if (row.get("status") != "pass" or type(value) not in (int, float)
                or not math.isclose(measured, value, abs_tol=CAD_MM, rel_tol=0)):
            issues.append(f"{name} report disagrees with STEP ({measured:.6f} mm)")
    return issues


def doodle(bundle):
    assembly, parts = read_step(bundle)
    size = assembly.bounding_box().size
    marker = parts["marker"].bounding_box().size
    dimensions = {"width": size.X, "depth": size.Y, "barrel": marker.X}
    issues = compare_report(bundle, dimensions)
    if max(size.X, size.Y) >= 120:
        issues.append("STEP footprint exceeds brief")
    if not all(9.99 <= d <= 10.01 for d in (marker.X, marker.Y)):
        issues.append("STEP marker diameter outside limits")
    return {"dimensions_mm": dimensions}, issues


def arc(joint, tip, rows):
    """Rotate the measured tip with the CAD kernel and compare to a quarter circle."""
    import build123d as cad

    # A vector rotation ignores translation. Rotate the offset and restore the pivot.
    origin = cad.Vector(*joint["origin"])
    axis = cad.Axis(origin, joint["axis"])
    offset = cad.Vector(*tip) - origin
    worst = 0.0
    count = 0
    for i, row in enumerate(rows):
        t, angle, x, y = (float(row[k]) for k in ("time_s", "hinge_deg", "tool_x_mm", "tool_y_mm"))
        where = f"sample {i} at {t:g} s"
        if not all(map(math.isfinite, (t, angle, x, y))) or abs(t - i / 100) > 1e-6 or i > 100:
            raise ValueError(f"{where}: invalid timing or sample")
        if not -5 <= angle <= 95:
            raise ValueError(f"{where}: hinge outside limits")
        if abs(angle - 90 * t) > ANGLE_DEG:
            raise ValueError(f"{where}: expected {90*t:g} degrees, got {angle:g}")
        phase = math.pi * t / 2
        expected = (20 + 40 * math.sin(phase), 0, 12 + 40 * math.cos(phase))
        actual = tuple(origin + offset.rotate(axis, angle))
        error = max(math.dist(actual, expected), math.dist((x, y), expected[:2]))
        if not math.isfinite(error) or error > ARC_MM:
            raise ValueError(f"{where}: tip differs by {error:.6f} mm")
        worst = max(worst, error)
        count += 1
    if count != 101:
        raise ValueError(f"sample {count}: incomplete one-second sweep")
    return {"samples": count, "max_tip_error_mm": worst, "endpoint_mm": actual}


def flag(bundle):
    assembly, parts = read_step(bundle)
    if set(parts) != {"base", "flag"}:
        raise ValueError("Expected base and flag solids")
    base, blade = (parts[key].bounding_box() for key in ("base", "flag"))
    dimensions = {"width": assembly.bounding_box().size.X, "height": blade.size.Z}
    issues = compare_report(bundle, dimensions)
    for name, box, low, high in (("base", base, (-30, -20, 0), (30, 20, 10)),
                                 ("flag", blade, (19, -15, 12), (21, 15, 52))):
        if math.dist(tuple(box.min), low) > CAD_MM or math.dist(tuple(box.max), high) > CAD_MM:
            issues.append(f"{name} STEP bounds differ from reference")
    if bundle.read("source/intent.txt").decode().strip() != BRIEF:
        issues.append("brief changed")
    motion = bundle.json("source/plan.json")["motion"]
    joint, = motion["joints"]
    if (joint["id"], joint["type"], joint["parent"], joint["child"]) != ("hinge", "revolute", "base", "flag"):
        issues.append("expected one base-to-flag hinge")
    if tuple(joint["origin"]) != PIVOT or joint["axis"] != [0, 1, 0] or joint["limits_deg"] != [-5, 95]:
        issues.append("hinge pivot, axis or limits changed")
    if motion.get("tool") != {"part": "flag", "at": list(TIP)}:
        issues.append("flag tip changed")
    tip = ((blade.min.X + blade.max.X) / 2, (blade.min.Y + blade.max.Y) / 2, blade.max.Z)
    evidence = {"dimensions_mm": dimensions}
    try:
        evidence["arc"] = arc(joint, tip, csv.DictReader(io.StringIO(bundle.read("trace.csv").decode())))
    except ValueError as exc:
        issues.append(str(exc))
    return evidence, issues
