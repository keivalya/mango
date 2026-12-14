"""Build a self-contained review from the exact ZIP checked by Studio."""
import csv
import io
import json
import re
from importlib.metadata import version
from zipfile import ZipFile

from . import PACKAGE, SKILL, dimensions, measurements, motor_playback, playback
from .studio import MODEL_TAG

WEB = PACKAGE / "web"


def _controller(bundle, hashes):
    if "verification/index.json" not in hashes:
        return None
    index = json.loads(bundle.read("verification/index.json"))
    result = {"result": index["result"], "cases": [], "firmware": index.get("firmware", {}).get("result")}
    if index["result"] == "unavailable":
        return result
    root = "verification/control/"
    report = json.loads(bundle.read(root + "controller-report.json"))
    for case in report["scenarios"] + report["closed_loop"]["cases"]:
        path = root + case["trace"]
        if hashes.get(path) != case["trace_sha256"] or not re.fullmatch(r"traces/[\w.-]+\.csv", case["trace"]):
            raise ValueError("Controller trace is unavailable")
        result["cases"].append({"title": case["title"], "result": case["result"],
                                "path": path, "trace": bundle.read(path).decode("utf-8")})
    build = "verification/firmware/build/build.json"
    if build in hashes:
        result["compiler"] = json.loads(bundle.read(build))["host"]["compiler"]["version"]
    return result


def _review(bundle):
    receipt = json.loads(bundle.read("approval.json"))
    hashes = json.loads(bundle.read("manifest.json"))
    plan = json.loads(bundle.read("source/plan.json"))
    report = json.loads(bundle.read("report.json"))
    if report["status"] != "review" or any(row["status"] == "fail" for row in report["checks"]):
        raise ValueError("This version did not pass review")
    # Only read JSON from the archived preview. Scripts come from this installation.
    preview = bundle.read("preview.html").partition(MODEL_TAG)[2].partition(b"</script>")[0]
    model = json.loads(preview)
    if not model.get("meshes") or "assembly.step" not in hashes:
        raise ValueError("Missing assembly or preview")
    drawing = dimensions.drawing(model, receipt["candidate"]) if "origin_mm" in model else None
    motion = None
    if "simulation.json" in hashes:
        simulation = json.loads(bundle.read("simulation.json"))
        motion = playback.recorded(simulation, bundle.read("trace.csv"), plan, hashes)
        motor = motor_playback.nominal(plan, hashes, bundle.read)
        if motor:
            motion.update({key: value for key, value in motor.items() if key != "tests"})
            motion["motor_model"] = True
    costs = json.loads(bundle.read("costs.json")) if "costs.json" in hashes else None
    components = json.loads(bundle.read("source/components.json")) if "source/components.json" in hashes else {}
    rights = sorted({s["rights"] for s in components.get("sources", []) if s.get("rights")})
    references = [row for path in hashes if measurements.PATH.fullmatch(path)
                  for row in measurements.rows(path, bundle.read(path))]
    bom = list(csv.DictReader(io.StringIO(bundle.read("BOM.csv").decode("utf-8"))))
    return {
        "candidate": receipt["candidate"], "approved": receipt["approved_at"], "viewer": version("mango-robotics"),
        "model": model, "drawing": drawing, "motion": motion, "controller": _controller(bundle, hashes),
        "requirements": plan["requirements"], "checks": report["checks"], "bom": bom,
        "costs": costs, "rights": rights, "files": hashes,
        "references": sorted(references, key=lambda row: row["turn"]),
    }


def render(verified_zip):
    """Only for bytes returned by studio_release.verified_bundle. Never extract them."""
    try:
        with ZipFile(io.BytesIO(verified_zip)) as bundle:
            data = json.dumps(_review(bundle), separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    except (AttributeError, KeyError, TypeError, csv.Error) as exc:
        raise ValueError("Missing or unsupported review evidence. Rebuild the design.") from exc
    scripts = ("dimensions.js", "motion.js", "viewport.js", "offline.js")
    blocks = {
        "DATA": data,
        "RASTER": (SKILL / "scripts/raster.js").read_text(encoding="utf-8"),
        "VIEWER": "\n".join((WEB / name).read_text(encoding="utf-8") for name in scripts),
    }
    template = (WEB / "offline.html").read_text(encoding="utf-8")
    return re.sub(r"__(DATA|RASTER|VIEWER)__", lambda m: blocks[m[1]], template).encode()


def export(project, destination):
    from . import runner, studio_release, workflow

    if destination.suffix.lower() != ".html":
        raise ValueError("Choose a new .html file with --out.")
    target = destination.resolve()
    if any(target.is_relative_to(project.resolve() / folder) for folder in ("runs", "extras", "releases")):
        raise ValueError("Save the review outside the project’s source and release folders.")
    with workflow.locks.hold(project):
        result = runner.snapshot(project)
        if not result.archive or result.pending or result.status != "approved":
            raise ValueError("Approve the current design before saving an offline review.")
        page = render(studio_release.verified_bundle(result))
    with destination.open("xb") as output:
        output.write(page)
