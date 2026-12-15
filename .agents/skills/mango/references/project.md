# Project contract

Each project contains four editable files and, once real parts are chosen, `components.json`. Put any additional inputs, simulations, drawings or firmware in `extras/`. The runner snapshots these files at each build. Keep secrets, caches, symlinks and unrelated material out of the project. Mango keeps its lock and any retained legacy files in `.mango/`, which is never a design input.

| File | Contents |
| --- | --- |
| `intent.txt` | Original prompt and subsequent design changes |
| `plan.json` | Requirements, parts, interfaces, feature dependencies and checks |
| `model.py` | Trusted Python defining `build(params)`, returning a dictionary of placed solids |
| `guide.md` | Build instructions, calculations, test evidence, open decisions and limitations |
| `components.json` | Optional. What each part is, the evidence behind its numbers and who verified it |

## Plan format

Here is a one-part example for a robot base. Expand it for the robot at hand. Use UTF-8, millimetres, grams and a consistent right-handed XYZ frame. Document the origin and any other units.

```json
{
  "format_version": 3,
  "name": "Rover base",
  "build_volume_mm": [140, 140, 100],
  "assumptions": ["The printer has a 140 mm square bed."],
  "requirements": [
    {"id": "R1", "text": "The base must be at most 90 mm wide."},
    {"id": "R2", "text": "The base must sit flat on its mounting surface."}
  ],
  "parameters": {"width": 86, "depth": 72, "thickness": 3},
  "parts": [
    {"id": "base", "name": "Base plate", "material": "PLA", "process": "FDM, flat", "print_rotation_deg": [0, 0, 0]}
  ],
  "interfaces": ["The underside is the mounting datum at Z = 0."],
  "features": [
    {"id": "plate", "depends_on": [], "operation": "Extrude the base outline upward."}
  ],
  "checks": [
    {"id": "width", "requirement": "R1", "kind": "size", "part": "assembly", "axis": "x", "max": 90},
    {"id": "flat", "requirement": "R2", "kind": "review", "method": "Check the finished plate for rocking on the actual mount."}
  ]
}
```

- Set `format_version` to 3. Mango reads a plan without it as legacy 0.1.0 data and refuses a newer format instead of guessing. The part IDs `assembly` and `format_version` are reserved.
- Use unique IDs with ASCII letters, numbers, underscores or hyphens. Use a separate part ID for every placed instance. List features in build order, with dependencies on earlier feature IDs only. Parameters are finite numbers.
- For every printed part, add `print_rotation_deg` with rotations about fixed X, Y and Z axes applied in that order. Use `[0, 0, 0]` for a part already oriented for printing. Omit the field on purchased and reference parts. Optional `build_volume_mm` checks that each oriented print fits the available XYZ dimensions. Account for brims and margins yourself. The checks `interference`, `topology` and `bed_*` are reserved.
- Give every requirement at least one check, including at least one `size` check overall. A numeric check takes inclusive `min`, `max` or both. Use tolerances appropriate to the requirement. The kernel allows 0.000001 units of numerical noise.
- `size` measures the bounding box of a part ID or `assembly` along `x`, `y` or `z`. Use two checks for a footprint. `gap` takes `a` and `b` as distinct part IDs and measures closest surface distance in the current pose. Touching is allowed. Solid interference over 0.000001 mm³ fails automatically.
- `mass` estimates total grams. For this check give **each** part either a known or estimated `mass_g` or a positive effective `density_g_cm3` multiplied by STEP volume. Document the assumptions, especially infill. Include unmodeled items separately when discussing total weight.
- `review` requires a concrete `method` for a human check. It remains open. Give actual evidence for any simulations or calculations in the guide. For example, compare required wheel torque to available torque at the target speed, or a minimum wall to the fabrication process limit. State what is still unknown.

## Motion

Add `motion` to the plan when the robot moves. This two-wheel example assumes parameters `track`, `wheel_diameter` = 40 and `counts_per_rev` = 360, and parts `base`, `left_wheel`, `right_wheel`, `left_motor`, `right_motor`, `caster` and `pen`.

```json
{
  "motion": {
    "frame": {"forward": "+y", "origin": "Midpoint of the wheel contacts on the ground"},
    "joints": [
      {"id": "left_axle", "type": "revolute", "parent": "base", "child": "left_wheel", "origin": ["-$track / 2", 0, "$wheel_diameter / 2"], "axis": [1, 0, 0]},
      {"id": "right_axle", "type": "revolute", "parent": "base", "child": "right_wheel", "origin": ["$track / 2", 0, "$wheel_diameter / 2"], "axis": [1, 0, 0]}
    ],
    "actuators": [
      {"id": "left_drive", "part": "left_motor", "joint": "left_axle", "counts_per_rev": "$counts_per_rev", "direction": -1},
      {"id": "right_drive", "part": "right_motor", "joint": "right_axle", "counts_per_rev": "$counts_per_rev", "direction": -1}
    ],
    "drive": {"kind": "differential", "left": "left_axle", "right": "right_axle", "wheel_diameter": "$wheel_diameter", "track": "$track"},
    "contacts": [{"id": "rear", "part": "caster", "at": [0, -40, 0]}],
    "tool": {"part": "pen", "at": [0, 30, 0]},
    "commands": [
      {"start_s": 0, "duration_s": 2, "note": "forward 100 mm", "counts": {"left_drive": 286, "right_drive": 286}}
    ],
    "target": {"requirement": "R3", "tolerance": 2, "path": [[0, 30], [0, 130]]},
    "obstacles": [
      {"id": "wall", "requirement": "R3", "clearance": 5, "box": {"min": [-100, 220, 0], "max": [100, 230, 40]}},
      {"id": "cup", "requirement": "R3", "cylinder": {"at": [150, 80], "radius": 40, "height": 95}}
    ]
  }
}
```

- Units are millimetres, degrees and seconds. +Z is up and the ground is Z = 0. The modeled assembly is the zero pose, and joint angles count from it.
- Except for fixed rotation targets, each number in `motion` can be a literal or arithmetic over plan parameters with `+ - * /` and parentheses, such as `"-$track / 2"`. Put spaces around a minus sign that follows a parameter name. Use the parameters the model uses, so geometry and motion stay consistent.
- `frame.forward` is `+x`, `-x`, `+y` or `-y`. `frame.origin` says where the origin is.
- `joints` connect part IDs. A part that no joint moves belongs to the base. A `revolute` joint takes `origin`, a point on its axis, and `axis`, a direction. Positive angles follow the right-hand rule. Add `limits_deg` as [low, high] spanning 0, or omit it for continuous rotation. A `fixed` joint attaches a part to a moving part and takes only `parent` and `child`. Each part has at most one parent joint.
- `actuators` map a motor part to a revolute joint. `direction` is 1 if a positive count turns the joint positively about its axis, otherwise -1. In the example, positive counts drive forward. A wheel turning positively about +X rolls toward -Y.
- `drive` describes a differential drive. Its two wheel joints need actuators, horizontal axes on one axle line across the forward direction and origins at the wheel centres. The origins are `track` apart and `wheel_diameter` / 2 above the ground, with `left` on the left. Mango compares each wheel solid with its joint, including diameter, centre and ground contact, and measures the track. These checks allow 0.01 mm.
- `contacts` are other points touching the ground, such as a caster, at Z = 0. `tool` is the point whose path matters, such as a pen tip. Mango checks that each point lies on its part and that the zero pose rests on the ground. Check IDs starting with `motion_` are reserved.
- `commands` run in order. Each one turns the listed actuators by whole encoder `counts`, relative to their current position, at constant speed over `duration_s`. It starts at `start_s`, no earlier than the previous command ends. Driving a distance takes distance × counts_per_rev / (π × wheel_diameter) counts. In a pivot, each wheel rolls the angle in radians × track / 2, in opposite directions.
- `target` is the tool's path in the ground plane, starting from the zero pose. Take it from the requirement, never from the commands. `path` lists [x, y] points and `tolerance` is in millimetres. A repair cannot change it.
- When a brief calls for a constant-speed joint rotation over the entire replay, declare an independent goal in `motion.rotation`. For example, `{"requirement":"R2","joint":"hinge","degrees":90,"duration_s":1,"tolerance_deg":0.01}` asks for a positive quarter turn in one second. Use signed degrees about the declared axis, starting at zero. Preserve full revolutions. The target joint must be actuated. Use literal numbers from the requirement, with positive duration and a positive angular tolerance smaller than the requested displacement. Never derive the target from command counts. A repair can change the commands but must preserve the goal, axis and connected parts.
- `obstacles` are things in the robot's way, from the request or its surroundings. Each one has an `id`, a `requirement` and either a `box` with `min` and `max` corners or an upright `cylinder` with `at` [x, y], `radius` and `height`. Both stand on or above Z = 0. `clearance` is the gap in millimetres every part must keep, 0 by default, which still forbids contact. A repair cannot move or remove an obstacle.
- Mango replays the commands in every build, in an ideal kinematic model with wheels that never slip. It fails the build when the tool leaves the target's tolerance, misses a point of the path in order or ends away from the last one, when a joint passes its limits, or when a part comes within an obstacle's clearance. It checks the exact solids and refines between samples, so a fast move cannot skip a collision. The `motion_*` results name the first failing time, parts and margin. The replay cannot show slip, motor load, friction or balance, so keep a `review` check for the physical test of each motion requirement.

## Component records

`components.json` says what each part actually is. People keep it, never a provider reply. Mango sends it to a provider as read-only data, without reviewers' names. Every build snapshots it, so editing it invalidates the candidate.

```json
{
  "format_version": 1,
  "sources": [
    {"id": "maker", "kind": "datasheet", "date": "2026-12-13", "url": "https://example.com/gearmotor.pdf", "rights": "Link only"},
    {"id": "bench", "kind": "measurement", "date": "2026-12-13", "method": "Calipers on the delivered motor, three readings"},
    {"id": "class", "kind": "estimate", "date": "2026-12-13", "note": "Typical of this motor size"}
  ],
  "components": [
    {
      "id": "drive_motor", "name": "Encoded gearmotor", "kind": "purchased", "parts": ["left_motor", "right_motor"],
      "part_number": "GM-12-100", "revision": "B", "status": "verified", "verified": {"by": "A. Reviewer", "date": "2026-12-13"},
      "properties": {
        "size": {"value": [34, 12, 10], "unit": "mm", "tolerance": 0.2, "source": "bench"},
        "voltage": {"min": 3, "max": 6, "unit": "V", "source": "maker"},
        "stall_current": {"value": 1.6, "unit": "A", "source": "maker"},
        "counts_per_rev": {"value": 360, "unit": "count", "source": "maker"},
        "mass": {"value": 10, "unit": "g", "source": "class"}
      },
      "mounting": "Two M2 screws into the gearbox face",
      "pins": [{"id": "M1", "function": "motor terminal"}, {"id": "M2", "function": "motor terminal"}, {"id": "A", "function": "encoder channel A"}]
    },
    {"id": "base", "name": "Base plate", "kind": "printed", "parts": ["base"]},
    {"id": "m2_screw", "name": "M2 × 6 mm screw", "kind": "purchased", "quantity": 4},
    {"id": "wire", "name": "Hookup wire", "kind": "consumable", "quantity": {"value": 400, "unit": "mm"}},
    {"id": "hex_driver", "name": "1.5 mm hex driver", "kind": "tool"}
  ]
}
```

- `kind` is `purchased`, `printed`, `consumable` or `tool`. Record what the CAD leaves out too: fasteners, wire, adhesive, shims and tools.
- `parts` links a record to plan part IDs, and its quantity is the number of parts. Each plan part belongs to at most one record. A printed record links parts with `print_rotation_deg` and the other kinds link parts without. A record outside the CAD gives a whole `quantity`. A consumable may give a length or mass instead, or nothing for "as needed". A tool counts as one.
- `properties` use these names: `size`, `diameter`, `width`, `length`, `shaft_diameter`, `mass`, `voltage`, `logic_voltage`, `no_load_current`, `rated_current`, `stall_current`, `continuous_current`, `peak_current`, `capacity`, `no_load_speed`, `rated_speed`, `rated_torque`, `stall_torque`, `power`, `counts_per_rev` and `gear_ratio`. Write `null` when nobody has evidence. Otherwise cite a `source` and give a `value`, or a `min`, a `max` or both, with a `unit` and an optional `tolerance`. `size` gives the envelope's three sides in any order. Mango refuses a unit of the wrong kind, such as `mA` for a voltage, and a `min` above its `max`.
- `sources` are a `datasheet` with its `url` and redistribution `rights`, a `measurement` with its `method`, or an `estimate` with a `note`. Each gives the date it was read, measured or estimated.
- A purchased record is `proposed` until a person checks the part. Only that person sets `status` to `verified`, with `verified.by`, `verified.date` and a `part_number`. Give the `revision` when the maker has one. `pins` list each connection's `id` and `function`, and `mounting` says how the part is held.
- Each build compares the records with the plan and the exported solids. Each linked part's solid must be at least as large as the record's envelope, comparing sides in size order. A drive wheel's `diameter` must match `motion.drive.wheel_diameter`, and a motor's `counts_per_rev` its actuators'. A contradiction fails the build. Row `component_<id>` passes only for a settled record: verified if purchased, with every value from a datasheet or a measurement. Otherwise it stays open and lists what is estimated or unknown. Row `components` lists plan parts without a record. Plan checks cannot reuse these IDs.

## Cost evidence

Builds with component records export `costs.csv` and `costs.json`. The bundled `scripts/prices.json` contains dated single-unit US listings. A project may replace it with `extras/prices.json` in the same format. Match purchased items by ID, name, part number and revision. Keep unmatched items, tooling and consumables visible. Report the known subtotal separately from missing prices and missing component records. Never infer availability from a quote.

## Optional Doodle Drive electrical profile

The reference demo with local vendor CAD includes `extras/netlist.json`. Preserve the file during edits. Format 1 uses profile `doodle-drive-v1` and a `nets` object keyed by the 16 logical nets in `scripts/electronics.py`. Endpoints use CAD instance ID, a dot and component pin ID. List the source first and sinks after it. The common return is unordered. GP2 through GP9 are assignable once each. A single VSYS endpoint records a missing source. Treat the profile as specific to this controller, driver and motor pair.

Builds include `wiring.svg`, `connections.csv` and `electrical.json` in the reviewed artifacts. Inspect R2 failures before accepting any pin changes. Leave missing supply evidence and loaded behavior open. Preserve unknown quantities as null.

The optional `doodle-power-v1` profile adds a Spektrum SPMX8001S30 pack, Pololu 4013 boost stage and a `scenario` object. The pack serves VSYS and regulator VIN, while regulator VOUT serves the driver. Keep the pack voltage interval (`low_v`, `high_v`), interpolated motor current fraction (`load_fraction`, 0–1) and assumed direct input load (`auxiliary_a`) separate from manufacturer ratings. Review the `power_study` cases as estimates only.

## Optional static balance

Use `extras/balance.json` format 1 for a differential drive with two wheel contacts and one additional ground support. Provide `estimated_g` keyed by part ID and a positive `extras_g` allowance for non-CAD items. Exact sourced masses take precedence. Missing masses leave the study unresolved. Report both the nominal margin and lower bound from the run’s `balance.json`. These are level-ground estimates conditional on the assigned masses. Keep the energy assumptions independent.

## Optional motion energy estimate

For a regulated Doodle Power design, `extras/motion-load.json` format 1 requires `mass_kg`, `yaw_radius_m`, `rolling_coefficient`, `ramp_s`, `driver_efficiency` and `usable_fraction`. The radius is the yaw radius of gyration. Keep each assumption visible in the guide. The study uses rest-to-rest ramps independent of the constant-speed path verifier. Inspect `energy.json`, the phase table in `energy.csv` and the chart in `energy.svg` when available. Missing inputs or infeasible motion can suppress estimates. Never present repeated-cycle hours as a verified runtime.

## Geometry

```python
from build123d import Box, Pos

def build(params):
    h = params["thickness"]
    plate = Pos(0, 0, h / 2) * Box(params["width"], params["depth"], h)
    return {"base": plate}
```

Return one valid solid per part ID, in assembly coordinates. Set shape colors for the preview if useful. The runner assigns labels, exports a named STEP assembly and independently reloads it. Use `Path(__file__).parent / "extras"` for local supporting data. Resolve all geometry in memory, without writing files or accessing devices. Check any existing code before running it. The subprocess executes ordinary Python with the user's permissions.

## Local workflow

Use `SKILL` for the absolute directory containing this SKILL.md and `PROJECT` for the editable project. With `uv`, the inline dependency pin installs build123d into a cached environment. Alternatively run the script with Python 3.11–3.13 and build123d 0.11.1 in an isolated environment.

```sh
uv run "$SKILL/scripts/mango.py" build "$PROJECT"
uv run "$SKILL/scripts/mango.py" status "$PROJECT"
```

The helper holds `.mango/lock` while it builds or approves. A second writer stops at once with a conflict, and the operating system releases the lock if a process dies. A plan or report from a newer Mango is refused before anything is written.

A build creates a new `runs/NNN/` containing `source/` (every project file, including `components.json`), `assembly.step`, `preview.html`, `BOM.csv`, `review.md` and `report.json`. A plan with motion commands adds `simulation.json`, `trace.csv` and `trajectory.svg` from the replay. For each failing motion check, `simulation.json` records when it first failed, the parts involved, the value against its limit and the exact pose then. Successful builds also export designated print parts as separate `print/*.stl` files centered on the bed at Z = 0. On failure, inspect the report, terminal diagnostics and any partial artifacts. A failed build writes `attempt.json` in place of `manifest.json`. It lists the SHA-256 of every file the run kept, so Studio can show that evidence as recorded. A failed run never becomes a candidate and cannot be approved. The build works in `runs/.staging/` and moves the run into place only when its files match that record. An interrupted build leaves `.staging`, which the next build replaces. A build issues a candidate only if the project files still match its snapshot when verification ends. Edit project files only. Changes under `runs/` invalidate the candidate.

Only after explicit user approval of the reviewed candidate, substitute its ID in this command.

```sh
uv run "$SKILL/scripts/mango.py" approve "$PROJECT" "$REVIEWED_ID"
```

The runner checks the latest source and artifact hashes and writes `releases/vNNN.zip` once. A newer run, changed files or a failed build require a fresh review.
