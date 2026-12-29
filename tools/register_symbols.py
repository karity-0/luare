"""Export and apply string symbols from an author's matching Vmify build."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/lua-deobfuscator"


def export(build, source):
    sys.path.insert(0, str(PLUGIN / "engine"))
    from register_opcodes import decode_handlers, layout
    from register_program import literal_graph, unpack, inspect_embedded
    from ts_utils import TSContext

    fields = layout(build)
    program = inspect_embedded(source)
    if not fields or not program:
        raise ValueError("Missing literal build or embedded program")
    tables, top = literal_graph(TSContext(build))
    code, pool = unpack(tables, top, fields, decode_handlers(build))
    slots = set(program["unresolved"])
    known = {k: v for k, v in pool.items() if k not in slots}
    if (
        not slots
        or code != program["instructions"]
        or known != program["constants"]
        or any(not isinstance(pool.get(k), str) for k in slots)
    ):
        raise ValueError("Incompatible instruction stream or constant layout")
    return {
        "sha256": hashlib.sha256(source.encode()).hexdigest(),
        "strings": {str(k): pool[k] for k in sorted(slots)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--export-from", type=Path, help="Trusted, matching standalone Vmify output"
    )
    group.add_argument(
        "--symbols", type=Path, help="Symbol JSON previously exported for this target"
    )
    parser.add_argument(
        "--output", required=True, type=Path, help="New file, never overwrites"
    )
    args = parser.parse_args()
    source = args.target.read_text(encoding="utf-8-sig")
    if args.export_from:
        data = export(args.export_from.read_text(encoding="utf-8-sig"), source)
        result = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    else:
        sys.path.insert(0, str(PLUGIN))
        from plugin import transform

        symbols = json.loads(args.symbols.read_text(encoding="utf8"))
        result, info = transform(
            source, {"decompile": True, "register_symbols": symbols}
        )
        if "build-symbols" not in info["passes"]:
            parser.error(
                "Missing or incompatible build symbols, or unsupported program"
            )
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        out.write(result)


if __name__ == "__main__":
    main()
