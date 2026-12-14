"""Generate controller evidence inside a private, unpublished run.

The outer manifest hashes this entire folder. The controller identifies the input
snapshot, never the outer manifest that will include the controller itself.
"""
import hashlib
import json

from . import control, control_replay, firmware, firmware_build, interfaces, plant, skill_module

PLAN = "source/plan.json"
PARTS = "source/components.json"
NETS = "source/extras/netlist.json"
SLOTS = "source/extras/interfaces.json"
LOAD = "source/extras/motion-load.json"
INPUTS = (PLAN, PARTS, NETS, SLOTS, LOAD, "balance.json")


def _result(controller, model, compiled):
    if "fail" in (controller, compiled):
        return "fail"
    if controller == compiled == "pass" and model == "resolved":
        return "pass"
    return "partial"


def summary(index):
    """Only portable outcomes belong in the browser and approval record."""
    fields = {"input_id": index["input_id"], "result": index["result"]}
    if index["result"] != "unavailable":
        fields.update(controller=index["controller"], plant=index["plant"], firmware=index["firmware"]["result"])
    return fields


def check_receipt(receipt, index):
    # Version 1 approvals predate the verification field.
    if index is None:
        valid = "verification" not in receipt
    elif index["format_version"] == 1 and "verification" not in receipt:
        return
    else:
        valid = receipt.get("verification") == summary(index)
    if not valid:
        raise ValueError("Approval does not match the recorded controller checks.")


def review(run, hashes):
    index = check_binding(run, hashes)
    if index["result"] == "fail":
        raise ValueError("Controller checks failed. Review this version before approval.")
    return summary(index)


def check_binding(run, hashes):
    try:
        return check_records(run.name, hashes, lambda name: json.loads((run / name).read_bytes()))
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("Incomplete controller evidence. Rebuild this version.") from exc


def _cases_result(cases):
    if not cases or any(case["result"] not in ("pass", "fail") for case in cases):
        raise ValueError("Incomplete controller scenarios.")
    return "pass" if all(case["result"] == "pass" for case in cases) else "fail"


def _check_results(index, report, model, compiled):
    loop = report["closed_loop"]
    controller = _cases_result(report["scenarios"])
    if model == "resolved":
        if loop["status"] != "run" or loop["result"] != _cases_result(loop["cases"]):
            raise ValueError("Motor results disagree with the recorded cases.")
        if loop["result"] == "fail":
            controller = "fail"
    elif model != "unresolved" or loop["status"] != "skipped" or loop["cases"]:
        raise ValueError("Motor study does not match the model.")
    if (controller != report["result"] or controller != index["controller"]
            or model != index["plant"] or compiled not in ("pass", "fail", "unavailable")
            or index["result"] != _result(controller, model, compiled)):
        raise ValueError("Controller results disagree with the recorded checks.")


def check_records(number, hashes, read_json):
    """Tie recorded outputs to the run and its inputs, including pre-M4D.4 IDs.

    The caller already checked the manifest against the files. Only fixed paths
    are read here. A restored design can reproduce its bytes under a new run ID.
    """
    def read(name):
        return read_json("verification/" + name)

    inputs = {name: hashes[name] for name in INPUTS if name in hashes}
    if "verification/index.json" not in hashes:
        raise ValueError("Missing controller checks.")
    index = read("index.json")
    if index["format_version"] not in (1, 2):
        raise ValueError("Unsupported controller evidence version.")
    digest = hashes["verification/inputs.json"]
    identity = index.get("input_id")
    if (index.get("run") != number or read("inputs.json") != inputs
            or identity not in (f"inputs-{digest[:12]}", f"{number}-{digest[:12]}")):
        raise ValueError("Controller evidence belongs to a different design version.")
    if index.get("result") == "unavailable":
        if any(k.startswith(("verification/control/", "verification/firmware/")) for k in hashes):
            raise ValueError("Unexpected controller files for an unavailable study.")
        return index
    expected = {"candidate": identity, "manifest_sha256": digest, "files": inputs}
    for name in ("controller.json", "plant.json"):
        path = "control/" + name
        if read(path).get("source") != expected:
            raise ValueError(f"{name} belongs to a different design version.")
        copy = hashes.get("verification/firmware/" + name)
        if copy and copy != hashes["verification/" + path]:
            raise ValueError(f"Firmware uses a different {name}.")
    report = read("control/controller-report.json")
    if (report.get("candidate") != identity
            or report.get("contract_sha256") != hashes["verification/control/controller.json"]):
        raise ValueError("Replay report belongs to a different controller.")
    loop = report["closed_loop"]
    if loop["status"] == "run" and loop["plant_sha256"] != hashes["verification/control/plant.json"]:
        raise ValueError("Motor study belongs to a different model.")
    for case in report["scenarios"] + loop["cases"]:
        for key in ("trace", "world"):
            if key in case and hashes.get("verification/control/" + case[key]) != case[key + "_sha256"]:
                raise ValueError("Trace differs from its recorded study.")
    prefix = "verification/firmware/"
    compiled = index["firmware"]["result"]
    model = read("control/plant.json")["status"]
    _check_results(index, report, model, compiled)
    built = prefix + "build/build.json" in hashes
    if built != (compiled != "unavailable"):
        raise ValueError("Firmware build report does not match the recorded checks.")
    if any(key.startswith(prefix) for key in hashes) and prefix + "firmware.json" not in hashes:
        raise ValueError("Missing firmware metadata.")
    for record, field, source in (
        ("firmware.json", "contract_sha256", "verification/control/controller.json"),
        ("build/build.json", "firmware_sha256", prefix + "firmware.json"),
    ):
        if prefix + record not in hashes:
            continue
        metadata = read("firmware/" + record)
        if record == "build/build.json":
            host = metadata["host"]
            if metadata["result"] != compiled or (compiled == "pass" and (
                    host["result"] != "pass" or _cases_result(host["scenarios"]) != "pass")):
                raise ValueError("Firmware result differs from its build.")
        if metadata[field] != hashes[source]:
            raise ValueError("Firmware build belongs to a different design version.")
        for path, sha in metadata["files"].items():
            if hashes.get(prefix + path) != sha:
                raise ValueError("Firmware differs from its recorded build.")
    return index


def _firmware(out, contract, records, model):
    try:
        binding = firmware.bind(contract, records)
        files = firmware.generate(contract, binding, model)
    except firmware.FirmwareError as exc:
        return {"result": "unavailable", "reason": str(exc)}
    try:
        record, outputs = firmware_build.build(files)
    except firmware_build.BuildError as exc:
        firmware.save(out, files)
        return {"result": "unavailable", "reason": str(exc)}
    firmware.save(out, files, outputs)
    return {"result": record["result"], "report": "firmware/build/build.json"}


def controller_slots(data):
    """Resolve the same declared interfaces for a build and a standalone replay."""
    if SLOTS in data:
        slots = interfaces.slots(data[SLOTS])
        if not any(slot.accepts == "motor_driver" for slot in slots.values()):
            return None
    else:
        electronics = skill_module("electronics")
        if data[NETS].get("profile") not in (electronics.PROFILE, electronics.POWER):
            return None
        slots = interfaces.doodle()
    return slots


def derive(data, slots, source):
    plan = data[PLAN]
    contract = control.derive(plan, data.get(PARTS), data[NETS], interfaces.bind(slots, plan), source=source)
    model = plant.derive(contract, plan, data[PARTS], data.get("balance.json"), data.get(LOAD))
    model["source"] = source
    return contract, model


def stage(run):
    """Called once before publication. Never append evidence to a saved candidate."""
    if (run / "manifest.json").exists() or (run / "attempt.json").exists():
        raise ValueError("Verification requires a new build.")
    raw = {name: (run / name).read_bytes() for name in INPUTS if (run / name).is_file()}
    if NETS not in raw:
        return None
    data = {name: json.loads(value, object_pairs_hook=interfaces.unique_pairs) for name, value in raw.items()}
    slots = controller_slots(data)
    if slots is None:
        return None

    hashes = {name: hashlib.sha256(value).hexdigest() for name, value in raw.items()}
    listing = (json.dumps(hashes, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(listing).hexdigest()
    source = {"candidate": f"inputs-{digest[:12]}", "manifest_sha256": digest, "files": hashes}
    out = run / "verification"
    out.mkdir()
    (out / "inputs.json").write_bytes(listing)
    index = {"format_version": 2, "run": run.name, "input_id": source["candidate"]}
    try:
        contract, model = derive(data, slots, source)
    except control.ContractError as exc:
        index.update(result="unavailable", reason=str(exc))
    else:
        report, traces = control_replay.replay(contract, model)
        control_replay.save(out / "control", contract, report, traces, model)
        compiled = _firmware(out / "firmware", contract, data[PARTS], model)
        result = _result(report["result"], model["status"], compiled["result"])
        index.update(result=result, controller=report["result"], plant=model["status"], firmware=compiled)
    (out / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    return index
