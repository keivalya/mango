"""Orthographic measurements in the preview's centered STEP coordinate frame."""
import math


def vector(values):
    return isinstance(values, list) and len(values) == 3 and all(
        type(x) in (int, float) and math.isfinite(x) for x in values
    )


def drawing(model, candidate):
    size = model.get("size")
    if not vector(size) or min(size) <= 0 or not vector(model.get("origin_mm")):
        raise ValueError("No recorded assembly dimensions")
    parts = {}
    if "part_bounds_mm" in model:
        bounds = model["part_bounds_mm"]
        if not isinstance(bounds, dict) or not bounds or set(bounds) != {m["id"] for m in model["meshes"]}:
            raise ValueError("Parts differ from the recorded bounds")
        for key, (low, high) in bounds.items():
            if not vector(low) or not vector(high) or any(a >= b for a, b in zip(low, high)):
                raise ValueError("Invalid part bounds")
            parts[key] = {"size": [b - a for a, b in zip(low, high)],
                          "center": [(a + b) / 2 for a, b in zip(low, high)]}
        # The preview stores the whole assembly span rounded to 0.001 mm.
        for axis, span in enumerate(size):
            lo = min(box[0][axis] for box in bounds.values())
            hi = max(box[1][axis] for box in bounds.values())
            if abs(lo + span / 2) > 0.000501 or abs(hi - span / 2) > 0.000501:
                raise ValueError("Assembly and part bounds disagree")
    return {"candidate": candidate, "size": size, "parts": parts}
