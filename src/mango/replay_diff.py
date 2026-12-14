"""Bounded diagnostics for byte-exact replay of Mango's single-line CSV records."""
import csv
import io
import platform
from importlib.metadata import version
from itertools import zip_longest

from . import control_replay, skill_module


def runtime():
    return {"mango": version("mango-robotics"), "python": platform.python_version(),
            "system": platform.system(), "machine": platform.machine(),
            "motion_version": skill_module("simulate").VERSION,
            "controller_report_format": control_replay.FORMAT}


def _short(value):
    return value if not isinstance(value, str) or len(value) <= 100 else value[:97] + "..."


class Mismatch(ValueError):
    def __init__(self, message, path, field, expected, actual, **location):
        self.details = dict(file=path, field=_short(field), expected=_short(expected),
                            actual=_short(actual), **location)
        where = ", ".join(f"{k} {v}" for k, v in location.items())
        super().__init__(f"{message} ({where + ', ' if where else ''}{_short(field)!r}, "
                         f"approved {_short(expected)!r}, replayed {_short(actual)!r})")


def trace(path, approved, generated, *, motion=False):
    """Called after a hash mismatch. Keep only one row per side in memory."""
    message = "Motion replay differs from trace.csv" if motion else f"Controller replay differs from {path}"
    header = []
    for i, (left, right) in enumerate(zip_longest(io.BytesIO(approved), io.BytesIO(generated))):
        if left == right and i:
            continue
        location = {"line": i + 1}
        if i:
            location["sample" if motion else "tick"] = i - 1
        if left is None or right is None:
            raise Mismatch(message, path, "row present", left is not None, right is not None, **location)
        try:
            a, b = (next(csv.reader([line.decode()], strict=True)) for line in (left, right))
        except (UnicodeError, csv.Error):
            raise Mismatch(message, path, "CSV encoding", "invalid", "valid", **location) from None
        if not i:
            header = b
        elif motion and b:
            location["time_s"] = _short(b[0])
        for j, (old, new) in enumerate(zip_longest(a, b)):
            if old != new:
                field = header[j] if i and j < len(header) else f"column {j + 1}"
                raise Mismatch(message, path, field, old, new, **location)
        if left != right:
            def ending(row):
                return "CRLF" if row.endswith(b"\r\n") else "LF" if row.endswith(b"\n") else "none"

            if ending(left) != ending(right):
                raise Mismatch(message, path, "line ending", ending(left), ending(right), **location)
            raise Mismatch(message, path, "CSV formatting", left[:100].decode(errors="replace"),
                           right[:100].decode(errors="replace"), **location)


def record(path, approved, generated, field="$"):
    """Locate the first changed value in a derived contract, model or report."""
    if approved == generated:
        return
    if isinstance(approved, dict) and isinstance(generated, dict):
        for key in sorted(approved.keys() | generated.keys()):
            if key not in approved or key not in generated:
                raise Mismatch(f"Rebuilt {path} differs", path, field + "." + key + " present",
                               key in approved, key in generated)
            record(path, approved[key], generated[key], field + "." + key)
    elif isinstance(approved, list) and isinstance(generated, list):
        for i, (old, new) in enumerate(zip(approved, generated)):
            record(path, old, new, f"{field}[{i}]")
        record(path, len(approved), len(generated), field + ".length")
    else:
        def value(item):
            return type(item).__name__ if isinstance(item, (dict, list)) else item

        raise Mismatch(f"Rebuilt {path} differs", path, field, value(approved), value(generated))
