"""Compare output from engine_probe.luau. Input files are data only."""
import argparse
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1] / "logger"
LIMIT = 1024 * 1024
# Field counts are part of the format. Do not silently compare partial runs.
SCHEMA = {
    "buffer.boundaries": 5,
    "coroutine.entry": 6,
    "task.cancel": 5,
    "gui.anchor": 4, "gui.compose": 2, "frame.direction": 5, "path.derivative": 4, "path.join": 4, "path.rounding": 3, "path.displacement": 5, "path.accumulation": 6, "vector.rounding": 4, "vector.exponents": 7,
    "random.seedConversion": 3, "random.clone": 3, "random.reference": 3, "random.fraction": 2, "random.integer": 4,
    "random.shuffle": 7, "random.direction": 4, "vector.native": 6, "vector.angle": 5, "vector.library": 2,
    "methods.keys": 5, "path.defaults": 6, "vector.text": 4, "vector.equality": 3, "vector.plane": 4, "frame.cardinal": 5, "frame.quarterturn": 6, "frame.compose": 12, "frame.order": 5,
    "frame.interpolate": 12, "frame.vertical": 3, "frame.halfturn": 3, "gui.nested": 4, "dimensions.offset": 6, "dimensions.arithmetic": 6,
    "part.box": 3, "part.ball": 8,
    "gui.padding": 6, "instance.enums": 4,
    "gui.layout": 5, "gui.list": 5, "curve.sample": 4, "path.line": 3, "path.stroke": 8, "gui.scaleChain": 6, "instance.rounding": 2, "instance.health": 6, "instance.constraints": 8, "curve.tangents": 4,
}
NUMBER = re.compile(r"-?[0-9]{1,20}(?:\.[0-9]{1,20})?(?:[eE][+-]?[0-9]{1,3})?")


def parse(data):
    if len(data) > LIMIT:
        raise ValueError("Output exceeds 1 MiB")
    rows = {}
    for line in data.decode("utf-8-sig").splitlines():
        if "LRE1|" not in line:
            continue
        parts = line.split("LRE1|")
        if len(parts) != 2:
            raise ValueError("Ambiguous probe line")
        fields = parts[1].split("|", 2)
        if len(fields) != 3 or fields[0] not in SCHEMA:
            raise ValueError("Unknown or truncated probe line")
        name, raw, _ = fields
        if name in rows:
            raise ValueError("Duplicate row: " + name)
        if raw == "error":
            rows[name] = None
            continue
        values = raw.split(",")
        if len(values) != SCHEMA[name]:
            raise ValueError("Incorrect result count: " + name)
        for v in values:
            if v not in ("true", "false", "nil") and not (NUMBER.fullmatch(v) and math.isfinite(float(v))):
                raise ValueError("Invalid result: " + name)
        rows[name] = values
    missing = SCHEMA.keys() - rows.keys()
    if missing:
        raise ValueError("Missing rows: " + ", ".join(sorted(missing)))
    return rows


def read(path):
    with path.open("rb") as f:
        return parse(f.read(LIMIT + 1))


def compare(left, right):
    issues = []
    for key in SCHEMA:
        if left[key] is None or right[key] is None:
            issues.append(key + " failed in " + ("both" if left[key] is right[key] else
                          "reference" if left[key] is None else "candidate"))
            continue
        for i, (a, b) in enumerate(zip(left[key], right[key]), 1):
            if a == b:
                continue
            detail = ""
            if NUMBER.fullmatch(a) and NUMBER.fullmatch(b):
                x, y = float(a), float(b)
                if x.hex() == y.hex():
                    continue
                detail = " (signed zero)" if x == y else f" (abs diff {abs(x-y):.9g})"
            issues.append(f"{key}[{i}] {a} -> {b}{detail}")
    return issues


def observe():
    # Only the shipped fixture is executed. External output is never parsed as Luau.
    if sys.platform != "linux":
        raise ValueError("Use Linux/WSL to capture, or supply two saved outputs")
    sys.path.insert(0, str(ROOT))
    import isolated
    isolated.verify("logger-linux")
    source = (Path(__file__).resolve().parent / "studio" / "engine_probe.luau").read_bytes()
    baseline = None
    for label, opts in (("summary", {}), ("optimized", dict(optimize=True, effects_only=True)),
                        ("compact", dict(optimize=True, effects_only=True, compact=True))):
        rc, raw = isolated.capture(source, limit=1000000, **opts)
        events = list(map(json.loads, raw.splitlines()))
        if (rc or not events or events[0].get("isolation") != "linux-seccomp-v1"
                or events[-1].get("event") != "return" or any(r["event"] == "blocked" for r in events)):
            raise ValueError("Isolated probe failed: " + label)
        rows = parse("\n".join(r["code"] for r in events if r["event"] == "output").encode())
        if baseline is None:
            baseline = rows
        errors = compare(baseline, rows)
        if errors:
            raise ValueError(label + " mismatch:\n" + "\n".join(errors))
    for key, values in baseline.items():
        print(f"LRE1|{key}|{','.join(values)}|")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outputs", type=Path, nargs="*", help="reference and candidate console logs")
    parser.add_argument("--capture", action="store_true", help="verify isolated modes and print local results")
    args = parser.parse_args()
    if args.capture and not args.outputs:
        observe()
        return 0
    if args.capture or len(args.outputs) != 2:
        parser.error("supply --capture or two saved logs")
    issues = compare(*(read(path) for path in args.outputs))
    print(f"{len(SCHEMA)} cases, {sum(SCHEMA.values())} fields, {len(issues)} differences or failed cases")
    for issue in issues:
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        sys.exit(str(exc))
