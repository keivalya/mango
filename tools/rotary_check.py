"""Independent geometric and analytical checks for a vertical rotary stack."""
import csv
import math


FAULTS = ("base_width_plus_5_mm", "motor_height_plus_3_mm", "reverse_rotation")


def trace_metrics(rows, oracle):
    worst_angle = worst_radius = 0.0
    count = 0
    for i, row in enumerate(rows):
        t, angle, x, y = (float(row[k]) for k in ("time_s", "spin_deg", "tool_x_mm", "tool_y_mm"))
        fraction = i / (oracle["samples"] - 1)
        if (not all(map(math.isfinite, (t, angle, x, y))) or i >= oracle["samples"]
                or abs(t - fraction * oracle["duration_s"]) > 1e-6):
            raise ValueError(f"sample {i}: unexpected timing or invalid sample")
        expected = fraction * oracle["degrees"]
        phase = math.radians(expected)
        radius = oracle["radius_mm"]
        error = math.dist((x, y), (radius * math.cos(phase), radius * math.sin(phase)))
        if abs(angle - expected) > oracle["angle_tolerance_deg"] or error > oracle["position_tolerance_mm"]:
            raise ValueError(f"sample {i}: expected {expected:g} degrees, got {angle:g}, rim error {error:g} mm")
        worst_angle = max(worst_angle, abs(angle - expected))
        worst_radius = max(worst_radius, error)
        count += 1
    if count != oracle["samples"]:
        raise ValueError(f"expected {oracle['samples']} samples, got {count}")
    return dict(samples=count, max_angle_error_deg=worst_angle, max_rim_error_mm=worst_radius)


def inspect(oracle, parts, plan, run):
    if oracle["kind"] != "vertical_rotary_stack" or set(parts) != set(oracle["order"]):
        raise ValueError("Unexpected mechanism or parts")
    tolerance = oracle["position_tolerance_mm"]
    top = 0
    for key, shape in zip(oracle["order"], oracle["shapes"], strict=True):
        solid = parts[key]
        bounds = solid.bounding_box()
        x, y, z = bounds.size
        if math.dist((bounds.min.X + x/2, bounds.min.Y + y/2, bounds.min.Z), (0, 0, top)) > tolerance:
            raise ValueError(f"{key} is out of order or offset from the stack")
        volume = x * y * z
        if shape == "cylinder":
            if abs(x - y) > tolerance:
                raise ValueError(f"{key} has unequal diameters")
            volume *= math.pi / 4
        elif shape != "box":
            raise ValueError("Unsupported profile")
        if not math.isclose(volume, solid.volume, rel_tol=1e-5):
            raise ValueError(f"{key} does not match the expected solid")
        top = bounds.max.Z
    rotor = oracle["order"][-1]
    motion = plan["motion"]
    joint, = motion["joints"]
    actuator, = motion["actuators"]
    if (joint["type"] != "revolute" or joint["axis"] != [0, 0, 1] or joint["child"] != rotor
            or joint["parent"] != oracle["order"][-2] or actuator["part"] != joint["parent"]
            or math.dist(joint["origin"], (0, 0, parts[rotor].bounding_box().min.Z)) > tolerance):
        raise ValueError("Incorrect motor or pivot")
    if (motion["tool"]["part"] != rotor or abs(top - oracle["top_mm"]) > tolerance
            or math.dist(motion["tool"]["at"], (oracle["radius_mm"], 0, top)) > tolerance):
        raise ValueError("Incorrect rim point")
    with (run / "trace.csv").open(encoding="utf-8", newline="") as stream:
        return trace_metrics(csv.DictReader(stream), oracle)
