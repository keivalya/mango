"""Bundle the engineering meshes into a portable, offline review page."""

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from build123d import Shape


def card(summary: dict | None) -> dict | None:
    """What the page shows first: the run, its outcome and the finding to look at."""
    if not summary:
        return None
    finding = summary["finding"]
    return {
        "revision": summary["revision"],
        "state": summary["state"],
        "headline": summary["headline"],
        "finding": finding and {key: finding[key] for key in ("title", "detail", "status")},
        "more": summary["more"],
    }


def write_preview(
    path: Path, name: str, parts: dict[str, "Shape"], labels: dict[str, str], summary: dict | None = None
) -> None:
    """Write an orthographic viewer with all parts in assembly coordinates (mm).

    summary is the shared decision for this run as the build recorded it. Without one the page
    opens on the model alone.
    """
    palette = ("#ffab30", "#415454", "#659e91", "#c45a39", "#a8b7bf", "#e5d5b7")
    bounds = [part.bounding_box() for part in parts.values()]
    low = [min(axis) for axis in zip(*(box.min for box in bounds))]
    high = [max(axis) for axis in zip(*(box.max for box in bounds))]
    center = [(a + b) / 2 for a, b in zip(low, high)]
    size = [round(b - a, 3) for a, b in zip(low, high)]
    # Bounds come from the solids read back from STEP, before tessellation.
    # Use the preview frame so isolated parts can be centered without mesh estimates.
    bounds_mm = {
        key: [[round(v - c, 6) for v, c in zip(end, center)] for end in (box.min, box.max)]
        for key, box in zip(parts, bounds)
    }
    meshes = []
    for i, (key, part) in enumerate(parts.items()):
        points, faces = part.tessellate(0.1)
        color = palette[i % len(palette)]
        if part.color is not None:
            color = "#" + "".join(f"{round(c * 255):02x}" for c in tuple(part.color)[:3])
        meshes.append(
            {
                "id": key,
                "name": labels.get(key, key),
                "color": color,
                "faces": faces,
                "points": [[round(v - c, 5) for v, c in zip(point, center)] for point in points],
            }
        )

    # origin_mm records the assembly point at the preview's (0, 0, 0), so a viewer can map plan
    # coordinates such as joint axes and the trace into the mesh frame. Older previews lack it.
    origin = [round(c, 6) + 0.0 for c in center]
    data = json.dumps(
        {"name": name, "size": size, "origin_mm": origin, "part_bounds_mm": bounds_mm, "meshes": meshes},
        separators=(",", ":"),
        allow_nan=False,
    )
    result = json.dumps(card(summary), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    values = {
        "RASTER": Path(__file__).with_name("raster.js").read_text(encoding="utf-8"),
        # Prevent names, labels and details from closing the script element.
        "MODEL": data.replace("<", r"\u003c"),
        "SUMMARY": result.replace("<", r"\u003c"),
    }
    # One pass, so text inside one value is never taken for another placeholder
    page = re.sub(r"__(RASTER|MODEL|SUMMARY)__", lambda match: values[match[1]], template)
    path.write_text(page, encoding="utf-8")
