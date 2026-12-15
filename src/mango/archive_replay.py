"""Recompute simulation evidence with the installed engines and archived data."""
import hashlib
import math

from . import control, control_replay, plant, playback, replay_diff, skill_module, verification

ROOT = "verification/control/"


def _motion(archive, plan):
    if "simulation.json" not in archive.hashes:
        return {"status": "unavailable"}
    record = archive.json("simulation.json")
    trace = archive.read("trace.csv")
    saved = playback.recorded(record, trace, plan, archive.hashes)
    spec = skill_module("plan").motion(plan)
    simulator = skill_module("simulate")
    step = saved["timestep_s"]
    end = max(c["start"] + c["duration"] for c in spec["commands"])
    if (type(step) not in (float, int) or not 0 < step < math.inf
            or end / step > playback.MAX_SAMPLES or len(spec["commands"]) > playback.MAX_SAMPLES):
        raise ValueError("Motion replay exceeds sample limits")
    model = simulator.Replay(spec, step)
    if spec["rotation"]:
        passed, _, detail, metrics = simulator.check_rotation(model)
        if not passed:
            raise ValueError(f"Replayed motion misses the requested rotation: {detail}")
        if record["checks"].get("motion_rotation") != "pass":
            raise ValueError("Missing passing rotation evidence")
        replay_diff.record("simulation.json", record["metrics"].get("motion_rotation"),
                           simulator.rounded(metrics), "$.metrics.motion_rotation")
    generated = simulator.trace(model).encode()
    if generated != trace:
        replay_diff.trace("trace.csv", trace, generated, motion=True)
    return {"status": "matched", "samples": saved["samples"], "duration_s": saved["duration_s"]}


def _controller(archive):
    index = archive.index
    if not index or index["result"] == "unavailable":
        return {"status": "unavailable"}
    data = {key: archive.json(key) for key in verification.INPUTS if key in archive.hashes}
    slots = verification.controller_slots(data)
    if slots is None:
        raise ValueError("Missing controller interfaces")
    source = {"candidate": index["input_id"], "manifest_sha256": archive.hashes["verification/inputs.json"],
              "files": archive.json("verification/inputs.json")}
    contract, model = verification.derive(data, slots, source)
    for name, derived in (("controller.json", contract), ("plant.json", model)):
        replay_diff.record(ROOT + name, archive.json(ROOT + name), derived)
    config = control.load(contract)
    cases = list(control_replay.scenarios(config))
    if model["status"] == "resolved":
        cases.extend(plant.cases(config, model))
    if sum(case.ticks for case in cases) > playback.MAX_SAMPLES:
        raise ValueError("Controller replay exceeds tick limits")
    report, traces = control_replay.replay(contract, model)
    expected = {name for name in archive.hashes if name.startswith(ROOT + "traces/")}
    generated = {ROOT + name for name in traces}
    if expected != generated:
        path = min(expected ^ generated)
        raise replay_diff.Mismatch("Controller trace inventory differs from replay", path,
                                   "file present", path in expected, path in generated)
    for name, text in traces.items():
        if hashlib.sha256(text.encode()).hexdigest() != archive.hashes[ROOT + name]:
            replay_diff.trace(ROOT + name, archive.read(ROOT + name), text.encode())
    path = ROOT + "controller-report.json"
    replay_diff.record(path, archive.json(path), report)
    return {"status": "matched", "scenarios": len(report["scenarios"]),
            "motor_cases": len(report["closed_loop"]["cases"]), "traces": len(traces)}


def reproduce(archive):
    motion = _motion(archive, archive.json(verification.PLAN))
    controller = _controller(archive)
    return {"runtime": replay_diff.runtime(), "motion": motion, "controller": controller, "not_rerun": ["cad", "compiled_firmware"],
            "status": "matched" if "matched" in (motion["status"], controller["status"]) else "unavailable"}
