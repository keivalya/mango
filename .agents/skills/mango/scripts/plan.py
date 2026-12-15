"""Validate the engineering plan before running any CAD code."""

import math
import re

# Formats this version reads and writes. Files without format_version are legacy 0.1.0 data.
# Plan format 2 adds the optional motion section and format 3 its obstacles. Each format reads
# the plans of the formats before it.
PLAN_FORMAT = 3
REPORT_FORMAT = 1
RESERVED_PARTS = {"assembly", "format_version"}
MOTION_FORMAT = 2
OBSTACLE_FORMAT = 3
MOTION_FIELDS = {
    "frame", "joints", "actuators", "drive", "contacts", "tool", "commands", "target", "rotation", "obstacles"
}  # fmt: skip
FORWARD = {"+x": (1.0, 0.0, 0.0), "-x": (-1.0, 0.0, 0.0), "+y": (0.0, 1.0, 0.0), "-y": (0.0, -1.0, 0.0)}
UP = (0.0, 0.0, 1.0)
EXACT = 1e-6  # Declared dimensions must agree to within kernel noise
TOKEN = re.compile(
    r"\s*(?:(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|\$(?P<name>[A-Za-z0-9_-]+)|(?P<op>[-+*/()]))"
)


def portable_path(name):
    """A relative, unambiguous file name on both Windows and POSIX."""
    return (isinstance(name, str) and not re.search(r'[\\:<>|"\x00-\x1f?*]', name)
            and all(part and not part.endswith((" ", ".")) and not re.fullmatch(
                r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", part)
                    for part in name.split("/")))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def format_version(data, name, supported):
    """Return a file's format, 0 for legacy. Refuse newer formats before reading anything else."""
    if not isinstance(data, dict) or "format_version" not in data:
        return 0
    version = data["format_version"]
    require(type(version) is int and version >= 1, f"{name} needs an integer format_version")
    if version > supported:
        raise ValueError(
            f"{name} uses format {version}, newer than this Mango reads ({supported}). "
            "Upgrade Mango to open this project. Nothing was changed."
        )
    return version


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def identifier(value):
    return text(value) and re.fullmatch(r"[A-Za-z0-9_-]+", value)


def records(plan, key, *fields):
    items = plan.get(key)
    require(isinstance(items, list) and items, f"Expected a nonempty list of {key}")
    seen = set()
    for i, item in enumerate(items):
        require(isinstance(item, dict), f"Expected an object at {key}[{i}]")
        name = item.get("id")
        require(identifier(name), f"Use letters, digits, _ or - for {key}[{i}].id")
        require(name.casefold() not in seen, f"Duplicate {key} id: {name}")
        seen.add(name.casefold())
        for field in fields:
            require(text(item.get(field)), f"{name} needs {field}")
        yield item


def quantity(value, params, where):
    """A finite number, or arithmetic over $parameters such as "-$track / 2"."""
    if number(value):
        return float(value)
    require(text(value), f"{where} needs a number or an expression such as \"$track / 2\"")
    tokens, position = [], 0
    while position < len(value):
        match = TOKEN.match(value, position)
        if not match or match.end() == position:
            require(not value[position:].strip(), f"{where} cannot read {value[position:].strip()!r}")
            break
        tokens.append(match)
        position = match.end()

    def peek():
        return tokens[0].group("op") if tokens and tokens[0].group("op") else None

    def factor():
        require(tokens, f"{where} ends too early: {value!r}")
        token = tokens.pop(0)
        if token.group("op") in ("+", "-"):
            sign = -1.0 if token.group("op") == "-" else 1.0
            return sign * factor()
        if token.group("op") == "(":
            result = expression()
            require(peek() == ")", f"{where} has an unclosed parenthesis: {value!r}")
            tokens.pop(0)
            return result
        if token.group("num"):
            return float(token.group("num"))
        name = token.group("name")
        require(name is not None, f"{where} has an unexpected {token.group('op')!r}: {value!r}")
        require(name in params, f"{where} refers to unknown parameter {name}")
        return float(params[name])

    def term():
        result = factor()
        while peek() in ("*", "/"):
            op = tokens.pop(0).group("op")
            right = factor()
            require(op == "*" or right != 0, f"{where} divides by zero: {value!r}")
            result = result * right if op == "*" else result / right
        return result

    def expression():
        result = term()
        while peek() in ("+", "-"):
            op = tokens.pop(0).group("op")
            result = result + term() if op == "+" else result - term()
        return result

    result = expression()
    require(not tokens, f"{where} has extra text: {value!r}")
    require(math.isfinite(result), f"{where} is not finite: {value!r}")
    return result


def vector(values, params, where, size=3):
    require(isinstance(values, list) and len(values) == size, f"{where} needs {size} numbers")
    return tuple(quantity(v, params, f"{where}[{i}]") for i, v in enumerate(values))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def unit(values, where):
    length = math.sqrt(dot(values, values))
    require(length > EXACT, f"{where} needs a nonzero direction")
    return tuple(v / length for v in values)


def motion(plan):
    """Validate the optional motion section. Return it with every number resolved, or None.

    Units are millimetres, degrees and seconds. +Z is up and the ground is Z = 0. The exported
    assembly is the zero pose, so every joint angle is measured from the modeled geometry.
    """
    spec = plan.get("motion")
    if spec is None:
        return None
    require(isinstance(spec, dict), "motion must be an object")
    # Misspelt fields would otherwise be ignored, and the checks they ask for silently skipped.
    unknown = sorted(set(spec) - MOTION_FIELDS)
    require(not unknown, f"motion has unknown fields {', '.join(unknown)}")
    params = plan["parameters"]
    parts = {p["id"] for p in plan["parts"]}
    requirements = {r["id"] for r in plan["requirements"]}

    frame = spec.get("frame")
    require(
        isinstance(frame, dict) and frame.get("forward") in FORWARD and text(frame.get("origin")),
        "motion.frame needs forward (+x, -x, +y or -y) and a description of the origin",
    )
    forward = FORWARD[frame["forward"]]

    joints, children = {}, {}
    for joint in records(spec, "joints"):
        key, kind = joint["id"], joint.get("type")
        parent, child = joint.get("parent"), joint.get("child")
        require(kind in ("revolute", "fixed"), f"Joint {key} needs type revolute or fixed")
        require(
            parent in parts and child in parts and parent != child,
            f"Joint {key} needs two different part IDs as parent and child",
        )
        require(child not in children, f"{child} is the child of both {children.get(child)} and {key}")
        children[child] = key
        resolved = {"type": kind, "parent": parent, "child": child}
        if kind == "fixed":
            require(
                not {"origin", "axis", "limits_deg"} & set(joint),
                f"Fixed joint {key} takes no origin, axis or limits",
            )
        else:
            resolved["origin"] = vector(joint.get("origin"), params, f"Joint {key} origin")
            axis = vector(joint.get("axis"), params, f"Joint {key} axis")
            resolved["axis"] = unit(axis, f"Joint {key} axis")
            resolved["limits"] = None
            if "limits_deg" in joint:
                low, high = vector(joint["limits_deg"], params, f"Joint {key} limits_deg", 2)
                require(
                    low <= 0 <= high and low < high,
                    f"Joint {key} limits_deg must span the zero pose, low to high",
                )
                resolved["limits"] = (low, high)
        joints[key] = resolved
    for child in children:
        seen, part = set(), child
        while part in children:  # Walk up to the base, which no joint moves
            require(part not in seen, f"Joints form a loop through {part}")
            seen.add(part)
            part = joints[children[part]]["parent"]

    actuators, driven = {}, set()
    for actuator in records(spec, "actuators") if "actuators" in spec else []:
        key, joint = actuator["id"], actuator.get("joint")
        require(actuator.get("part") in parts, f"Actuator {key} needs a part ID")
        require(joints.get(joint, {}).get("type") == "revolute", f"Actuator {key} needs a revolute joint")
        require(joint not in driven, f"Joint {joint} has more than one actuator")
        driven.add(joint)
        per_rev = quantity(actuator.get("counts_per_rev"), params, f"Actuator {key} counts_per_rev")
        require(per_rev > 0, f"Actuator {key} needs positive counts_per_rev")
        require(actuator.get("direction") in (1, -1), f"Actuator {key} needs direction 1 or -1")
        actuators[key] = {
            "part": actuator["part"],
            "joint": joint,
            "counts_per_rev": per_rev,
            "direction": actuator["direction"],
        }

    drive = spec.get("drive")
    if drive is not None:
        require(
            isinstance(drive, dict) and drive.get("kind") == "differential",
            "drive.kind must be differential",
        )
        left, right = drive.get("left"), drive.get("right")
        for side, joint in (("left", left), ("right", right)):
            require(joints.get(joint, {}).get("type") == "revolute", f"drive.{side} needs a revolute joint")
            require(joints[joint]["limits"] is None, f"Drive joint {joint} must turn without limits")
            require(joint in driven, f"Drive joint {joint} needs an actuator")
        require(left != right, "drive.left and drive.right must be different joints")
        diameter = quantity(drive.get("wheel_diameter"), params, "drive.wheel_diameter")
        track = quantity(drive.get("track"), params, "drive.track")
        require(diameter > 0 and track > 0, "drive needs positive wheel_diameter and track")
        a, b = joints[left], joints[right]
        require(
            all(abs(v) <= EXACT for v in cross(a["axis"], b["axis"])),
            f"{left} and {right} need parallel axes",
        )
        require(
            abs(a["axis"][2]) <= EXACT and abs(dot(a["axis"], forward)) <= EXACT,
            "Drive axles must be horizontal and across the forward direction",
        )
        span = tuple(q - p for p, q in zip(a["origin"], b["origin"]))
        require(
            all(abs(v) <= EXACT for v in cross(span, a["axis"])),
            f"{left} and {right} must share one axle line",
        )
        require(
            abs(math.sqrt(dot(span, span)) - track) <= EXACT,
            f"{left} and {right} origins must be drive.track apart",
        )
        require(
            all(abs(j["origin"][2] - diameter / 2) <= EXACT for j in (a, b)),
            "Drive joint origins must sit at wheel_diameter / 2, with the wheels on the ground",
        )
        require(
            dot(span, cross(UP, forward)) < 0,
            f"{left} must be on the left of the forward direction",
        )
        drive = {"left": left, "right": right, "wheel_diameter": diameter, "track": track}

    contacts = {}
    for contact in records(spec, "contacts") if "contacts" in spec else []:
        key = contact["id"]
        require(contact.get("part") in parts, f"Contact {key} needs a part ID")
        at = vector(contact.get("at"), params, f"Contact {key} at")
        require(abs(at[2]) <= EXACT, f"Contact {key} must be on the ground at Z = 0")
        contacts[key] = {"part": contact["part"], "at": at}

    tool = spec.get("tool")
    if tool is not None:
        require(isinstance(tool, dict) and tool.get("part") in parts, "motion.tool needs a part ID")
        tool = {"part": tool["part"], "at": vector(tool.get("at"), params, "motion.tool at")}

    commands, end = [], 0.0
    for i, command in enumerate(spec.get("commands") or []):
        where = f"motion.commands[{i}]"
        require(isinstance(command, dict), f"Expected an object at {where}")
        start = quantity(command.get("start_s"), params, f"{where}.start_s")
        duration = quantity(command.get("duration_s"), params, f"{where}.duration_s")
        require(start >= end - EXACT, f"{where} starts before the previous command ends")
        require(duration > 0, f"{where} needs a positive duration_s")
        counts = command.get("counts")
        require(isinstance(counts, dict) and counts, f"{where} needs counts for at least one actuator")
        moves = {}
        for key, value in counts.items():
            require(key in actuators, f"{where} refers to unknown actuator {key}")
            count = quantity(value, params, f"{where}.counts.{key}")
            require(count == round(count), f"{where}.counts.{key} must be a whole number of counts")
            moves[key] = int(round(count))
        require("note" not in command or text(command["note"]), f"{where}.note must be text")
        note = command.get("note", "")
        commands.append({"start": start, "duration": duration, "counts": moves, "note": note})
        end = start + duration
    require("commands" not in spec or commands, "motion.commands needs at least one command")

    target = spec.get("target")
    if target is not None:
        require(isinstance(target, dict), "motion.target must be an object")
        require(target.get("requirement") in requirements, "motion.target needs a requirement ID")
        require(tool and commands, "motion.target needs a tool to trace and commands to follow")
        tolerance = quantity(target.get("tolerance"), params, "motion.target.tolerance")
        require(tolerance > 0, "motion.target needs a positive tolerance")
        path = target.get("path")
        require(isinstance(path, list) and len(path) >= 2, "motion.target.path needs at least two points")
        points = [vector(p, params, f"motion.target.path[{i}]", 2) for i, p in enumerate(path)]
        target = {"requirement": target["requirement"], "tolerance": tolerance, "path": points}

    rotation = spec.get("rotation")
    if "rotation" in spec:
        fields = {"requirement", "joint", "degrees", "duration_s", "tolerance_deg"}
        require(isinstance(rotation, dict) and set(rotation) == fields,
                "motion.rotation needs requirement, joint, degrees, duration_s and tolerance_deg")
        require(text(rotation["requirement"]) and rotation["requirement"] in requirements,
                "motion.rotation needs a requirement ID")
        require(commands and text(rotation["joint"]) and rotation["joint"] in driven,
                "motion.rotation needs commands and an actuated revolute joint")
        # A repair may resize parts or change gearing. Targets must not follow those parameters.
        require(all(number(rotation[k]) for k in ("degrees", "duration_s", "tolerance_deg"))
                and rotation["duration_s"] > 0 and 0 < rotation["tolerance_deg"] < abs(rotation["degrees"]),
                "motion.rotation needs a signed angle, positive duration and smaller positive tolerance")

    obstacles = {}
    for obstacle in records(spec, "obstacles") if "obstacles" in spec else []:
        obstacles[obstacle["id"]] = resolve_obstacle(obstacle, params, requirements)
    require(not obstacles or commands, "motion.obstacles needs commands to replay")

    return {
        "forward": forward,
        "joints": joints,
        "actuators": actuators,
        "drive": drive,
        "contacts": contacts,
        "tool": tool,
        "commands": commands,
        "target": target,
        "rotation": rotation,
        "obstacles": obstacles,
    }


def resolve_obstacle(obstacle, params, requirements):
    """A box or upright cylinder that stands on or above the ground, linked to a requirement."""
    key = obstacle["id"]
    where = f"Obstacle {key}"
    unknown = sorted(set(obstacle) - {"id", "requirement", "clearance", "box", "cylinder"})
    require(not unknown, f"{where} has unknown fields {', '.join(unknown)}")
    require(obstacle.get("requirement") in requirements, f"{where} needs a requirement ID")
    clearance = quantity(obstacle.get("clearance", 0), params, f"{where} clearance")
    require(clearance >= 0, f"{where} needs a clearance of 0 mm or more")
    shapes = [name for name in ("box", "cylinder") if name in obstacle]
    require(len(shapes) == 1, f"{where} needs either a box or a cylinder")
    resolved = {"requirement": obstacle["requirement"], "clearance": clearance}
    if shapes == ["box"]:
        box = obstacle["box"]
        require(isinstance(box, dict) and set(box) == {"min", "max"}, f"{where} box needs min and max")
        low = vector(box["min"], params, f"{where} box min")
        high = vector(box["max"], params, f"{where} box max")
        require(all(a < b for a, b in zip(low, high)), f"{where} box needs min below max on every axis")
        require(low[2] >= -EXACT, f"{where} must stand on or above the ground, at Z = 0 or higher")
        resolved["box"] = (low, high)
    else:
        cylinder = obstacle["cylinder"]
        require(
            isinstance(cylinder, dict) and set(cylinder) == {"at", "radius", "height"},
            f"{where} cylinder needs at, radius and height",
        )
        at = vector(cylinder["at"], params, f"{where} cylinder at", 2)
        radius = quantity(cylinder["radius"], params, f"{where} cylinder radius")
        height = quantity(cylinder["height"], params, f"{where} cylinder height")
        require(radius > 0 and height > 0, f"{where} cylinder needs a positive radius and height")
        resolved["cylinder"] = (at, radius, height)
    return resolved


def validate(plan):
    version = format_version(plan, "plan.json", PLAN_FORMAT)
    require(isinstance(plan, dict) and text(plan.get("name")), "Give the project a name")
    require(
        "motion" not in plan or version >= MOTION_FORMAT,
        f"A plan with motion needs format_version {MOTION_FORMAT}, so older Mango refuses it",
    )
    require(
        not (isinstance(plan.get("motion"), dict) and "obstacles" in plan["motion"])
        or version >= OBSTACLE_FORMAT,
        f"A plan with motion.obstacles needs format_version {OBSTACLE_FORMAT}, so older Mango refuses it",
    )
    for key in ("assumptions", "interfaces"):
        values = plan.get(key)
        require(isinstance(values, list) and all(map(text, values)), f"Expected strings in {key}")
    params = plan.get("parameters")
    require(
        isinstance(params, dict) and all(identifier(k) and number(v) for k, v in params.items()),
        "parameters must map names to finite numbers",
    )
    requirements = {r["id"] for r in records(plan, "requirements", "text")}
    parts = {p["id"] for p in records(plan, "parts", "name", "material", "process")}
    reserved = RESERVED_PARTS & {p.lower() for p in parts}
    require(not reserved, f"{', '.join(sorted(reserved))} is a reserved part ID")
    for part in plan["parts"]:
        if "print_rotation_deg" in part:
            angles = part["print_rotation_deg"]
            require(
                isinstance(angles, list) and len(angles) == 3 and all(map(number, angles)),
                f"{part['id']} needs three print_rotation_deg angles in XYZ order",
            )
    if "build_volume_mm" in plan:
        bed = plan["build_volume_mm"]
        require(
            isinstance(bed, list) and len(bed) == 3 and all(number(n) and n > 0 for n in bed),
            "build_volume_mm needs three positive dimensions in XYZ order",
        )
        require(any("print_rotation_deg" in p for p in plan["parts"]), "Specify the printed parts")
    done = set()
    for feature in records(plan, "features", "operation"):
        deps = feature.get("depends_on")
        require(
            isinstance(deps, list) and all(text(dep) and dep in done for dep in deps),
            f"{feature['id']} must only depend on earlier features",
        )
        done.add(feature["id"])

    covered = set()
    size_checked = False
    for check in records(plan, "checks", "requirement", "kind"):
        name, kind, req = check["id"], check["kind"], check["requirement"]
        require(
            name.lower() not in ("interference", "topology")
            and not name.lower().startswith("bed_")
            and not ("motion" in plan and name.lower().startswith("motion_")),
            f"Reserved check ID {name}",
        )
        require(req in requirements, f"{name} refers to unknown requirement {req}")
        covered.add(req)
        if kind == "review":
            require(text(check.get("method")), f"Give {name} a manual review method")
            continue
        if kind == "size":
            require(
                check.get("part") in parts | {"assembly"} and check.get("axis") in ("x", "y", "z"),
                f"{name} needs a part or assembly and axis x, y or z",
            )
            size_checked = True
        elif kind == "gap":
            a, b = check.get("a"), check.get("b")
            require(a in parts and b in parts and a != b, f"{name} needs two different parts a and b")
        elif kind == "mass":
            for part in plan["parts"]:
                weights = [part[k] for k in ("mass_g", "density_g_cm3") if k in part]
                require(
                    len(weights) == 1 and number(weights[0]) and weights[0] > 0,
                    f"{part['id']} needs either positive mass_g or density_g_cm3",
                )
        else:
            raise ValueError(f"{name} has unknown check kind {kind}")
        bounds = [check[key] for key in ("min", "max") if key in check]
        require(
            bounds and all(number(x) and x >= 0 for x in bounds) and bounds == sorted(bounds),
            f"{name} needs nonnegative min and/or max in order",
        )

    require(size_checked, "Define at least one size check on the exported geometry")
    require(covered == requirements, f"Missing checks for {sorted(requirements - covered)}")
    motion(plan)
