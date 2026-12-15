"""Localize a failed stack measurement to one editable field of the previous proposal."""
import math
from copy import deepcopy


def correction(proposal, checks, failed, rotation):
    """Prefer measured part dimensions over downstream assembly-level symptoms."""
    failures = {row["id"]: row for row in failed if row["status"] == "fail"}
    bodies = {body["id"]: body for body in proposal["bodies"]}
    for spec in checks:
        key = spec["id"]
        if key not in failures or spec["kind"] != "size" or spec["part"] not in bodies:
            continue
        field = {"x": "width", "y": "depth", "z": "height"}[spec["axis"]]
        return dict(check=key, part=spec["part"], field=field, unit="mm", measured=failures[key]["value"],
                    minimum=spec.get("min"), maximum=spec.get("max"))
    if "motion_rotation" in failures:
        for field, target in (("degrees", rotation["degrees"]), ("seconds", rotation["duration_s"])):
            if proposal[field] != target:
                return dict(check="motion_rotation", part=proposal["rotor"], field=field, unit=field,
                            measured=proposal[field], minimum=target, maximum=target)
    return None


def apply(proposal, edit, value):
    """Only apply the returned number. The next build must still prove it works."""
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Expected a finite numeric correction")
    result = deepcopy(proposal)
    field = edit["field"]
    if field == "degrees":
        if int(value) != value:
            raise ValueError("This virtual encoder requires a whole number of degrees")
        result[field] = int(value)
    elif field == "seconds":
        result[field] = value
    else:
        body = next(b for b in result["bodies"] if b["id"] == edit["part"])
        body[field] = value
        if body["profile"] == "cylinder" and field in ("width", "depth"):
            body["width"] = body["depth"] = value
    return result
