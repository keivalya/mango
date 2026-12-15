"""Tessellate Doodle's CAD for the website.

Builds every part with the example's own model.py and plan.json parameters, then writes each
part's triangles with normals taken from the CAD surfaces, so curved faces shade smoothly and
edges stay crisp. Small edge rounds are added for rendering only where the solid allows it; the
overall dimensions are unchanged.

    ../.venv/bin/python -I scripts/export_doodle.py ../examples/doodle build/doodle.json
"""

import importlib.util
import json
import sys
from pathlib import Path

from build123d import fillet

TOLERANCE = 0.05  # mm of chord error
ANGULAR = 0.3  # radians

# Rendering-only edge rounds, in mm, applied to all edges of a part when the kernel accepts them.
ROUNDS = {"deck": 0.6, "battery": 1.2, "controller": 0.6, "left_motor": 0.6, "right_motor": 0.6, "left_wheel": 0.9, "right_wheel": 0.9, "marker": 0.4}


def load(project: Path):
    spec = importlib.util.spec_from_file_location("doodle_model", project / "model.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    plan = json.loads((project / "plan.json").read_text(encoding="utf-8"))
    return module.build(plan["parameters"]), plan


def soften(key, solid):
    radius = ROUNDS.get(key, 0)
    if not radius:
        return solid
    try:
        return fillet(solid.edges(), radius)
    except Exception:  # The kernel refuses rounds it cannot place; keep the exact solid.
        print(f"  {key}: kept sharp edges", file=sys.stderr)
        return solid


def mesh(solid):
    positions, normals, indices = [], [], []
    for face in solid.faces():
        verts, tris = face.tessellate(TOLERANCE, ANGULAR)
        if not tris:
            continue
        base = len(positions) // 3
        local = []
        for v in verts:
            n = face.normal_at(v)
            local.append(n)
            positions += [round(v.X, 4), round(v.Y, 4), round(v.Z, 4)]
        # Make the winding agree with the surface normal.
        a, b, c = tris[0]
        e1, e2 = verts[b] - verts[a], verts[c] - verts[a]
        flip = e1.cross(e2).dot(local[a]) < 0
        for n in local:
            normals += [round(n.X, 5), round(n.Y, 5), round(n.Z, 5)]
        for a, b, c in tris:
            indices += [base + a, base + c, base + b] if flip else [base + a, base + b, base + c]
    return {"positions": positions, "normals": normals, "indices": indices}


def edge_lines(solid, step=1.5):
    """The CAD's own feature edges as line segments, sampled about every `step` mm."""
    out = []
    for edge in solid.edges():
        n = max(1, min(64, int(edge.length / step)))
        pts = [edge.position_at(i / n) for i in range(n + 1)]
        for a, b in zip(pts, pts[1:]):
            out += [round(a.X, 2), round(a.Y, 2), round(a.Z, 2), round(b.X, 2), round(b.Y, 2), round(b.Z, 2)]
    return out


def main():
    project, out = Path(sys.argv[1]), Path(sys.argv[2])
    parts, plan = load(project)
    result = {"parameters": plan["parameters"], "motion": plan["motion"], "parts": {}}
    for key, solid in parts.items():
        lines = edge_lines(solid)
        solid = soften(key, solid)
        bb = solid.bounding_box()
        data = mesh(solid)
        data["edges"] = lines
        data["bounds"] = [[bb.min.X, bb.min.Y, bb.min.Z], [bb.max.X, bb.max.Y, bb.max.Z]]
        result["parts"][key] = data
        print(f"  {key}: {len(data['indices']) // 3} triangles, {bb.size.X:.2f} × {bb.size.Y:.2f} × {bb.size.Z:.2f} mm", file=sys.stderr)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
