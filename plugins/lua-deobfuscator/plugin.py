"""luaRE adapter for the bundled, reduced deobfuscation engine."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def locate_engine() -> Path:
    engine = Path(__file__).resolve().with_name("engine")
    if not (engine / "core.py").is_file() or not (engine / "passes").is_dir():
        raise RuntimeError("bundled lua-deobfuscator engine is incomplete")
    return engine


def transform(source: str, options: dict) -> tuple[str, dict]:
    engine = locate_engine()
    if str(engine) not in sys.path:
        sys.path.insert(0, str(engine))
    from ts_utils import analysis_scope
    with analysis_scope():
        return analyze_source(source,options)


def source_outline(ctx, details):
    # Work on the original syntax tree. Limit both traversal and copied text
    # even when a single line or a nested function spans the whole file.
    counts = {}
    functions, excerpts = [], []
    cursor = ctx.root.walk()
    budget, remaining = 750_000, 32_768
    while budget:
        node = cursor.node
        budget -= 1
        kind = node.type
        if kind in ('function_definition', 'function_declaration', 'if_statement',
                    'for_statement', 'while_statement', 'repeat_statement',
                    'function_call', 'return_statement') and not node.has_error:
            counts[kind] = counts.get(kind, 0) + 1
            if kind in ('function_definition', 'function_declaration'):
                label = f'L{node.start_point.row + 1}  bytes [{node.start_byte}, {node.end_byte})'
                if len(functions) < 512:
                    functions.append(label)
                size = node.end_byte - node.start_byte
                if size <= min(1024, remaining) and len(excerpts) < 128:
                    excerpts.append(label + '\n' + ctx.text(node))
                    remaining -= size
        if kind not in ('comment', 'string') and cursor.goto_first_child():
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                break
        else:
            continue
        break
    summary = [f'{name}  {n}' for name, n in sorted(counts.items())]
    if not budget:
        summary.append('Traversal limit reached. Counts are partial.')
    if summary:
        details["views"]["Source outline"] = '\n'.join(summary + functions)
    if excerpts:
        details["views"]["Function excerpts"] = '\n\n'.join(excerpts)
        details["notes"].append("Original syntax excerpts only. Outer bindings may be required.")


def analyze_source(source: str, options: dict, *, bounded=False) -> tuple[str,dict]:
    from static_structure import inspect_structure
    from integer_guards import attach as attach_guards
    from time import perf_counter

    started = perf_counter()
    details = {"engine":"bundled", "passes":[], "decompiled":False, "kind":"formatted only",
               "notes":[], "views":{}, "metrics":[]}

    def finish(text):
        from dispatch_graph import attach
        attach(details)
        details["elapsed_ms"] = round((perf_counter()-started)*1000)
        return text, details

    if options.get("structures", True):
        info = inspect_structure(source)
        if info:
            details.update(info)
            return finish(source)

    from beautify import beautify
    from core import Pipeline
    from passes import (NumberFoldPass, RenameAliasPass, RenameVarsPass, UnflattenCFFPass,
                        StringUnescapePass, StringCharPass, ConcatFoldPass)
    from ts_utils import parse
    from static_pool import recover

    # A multi-pass pipeline can allocate several full trees. In the isolated
    # process reserve room for serialization and return an exact source map
    # before the 256 MiB or CPU limit terminates the whole analysis.
    if bounded:
        original = parse(source)
        if original.root.descendant_count > 200_000:
            source_outline(original, details)
            details["kind"] = "structure only"
            details["notes"].append("Large syntax tree. Full rewriting skipped. Original retained.")
            return finish(source)
        del original

    result = source
    if options.get("constant_arrays", True):
        result, pool = recover(source)
        if pool:
            values = pool.pop("values")
            examples = pool.pop("examples")
            details["pool"] = pool
            details["passes"].append("constant-array")
            details["views"]["Constants"] = "\n".join(f"[{i}]  {v}" for i,v in enumerate(values,1))
            details["views"]["Lookups"] = "\n".join(examples)
            details["kind"] = "pool candidate"
            details["notes"].append(f'{len(values)} entries · {pool["lookups"]} lookups · {pool["unresolved"]} dynamic')
            if pool["encoding"]=="base64":
                details["notes"].append("Inferred array encoding. Verify the candidate before use.")

    selected = []
    if options.get("cff_unflatten") or options.get("decompile"):
        selected.append(UnflattenCFFPass())
    if options.get("number_folding", True):
        selected.append(NumberFoldPass())
    if options.get("strings", True):
        selected.extend([StringUnescapePass(), StringCharPass(), ConcatFoldPass()])
    if options.get("rename"):
        selected.extend([RenameAliasPass(), RenameVarsPass()])

    parsed=parse(result)
    if parsed.root.has_error:
        # Parse recovery is useful for locating issues, never rewrite its guessed structure.
        problems=[]
        literals=[]
        for n in parsed.walk():
            if n.type=="ERROR" or n.is_missing:
                row,col=n.start_point
                problems.append(f"L{row+1}  byte {col+1}  {n.type}  {parsed.text(n)[:120]}")
            elif n.type=="string" and not n.has_error and len(literals)<1000:
                literals.append(f"L{n.start_point[0]+1}  {parsed.text(n)[:160]}")
            if len(problems)>=100:
                break
        details["views"]["Parser issues"]="\n".join(problems)
        if literals:
            details["views"]["Literal excerpts"]="\n".join(literals)
        details["notes"].append("Lua syntax unsupported. Original source retained.")
        details["kind"]="unparsed"
        source_outline(parse(source), details)
        if options.get("structures",True):
            from static_fragments import fragments
            parts=fragments(source)
            if parts:
                details["passes"].append("fragment-index")
                details["kind"]="fragments only"
                details["fragments"]={key:info["text"] for key,info in parts.items()}
                if options.get("dispatch",True):
                    attach_guards(details,details["fragments"])
                details["spans"]={key:[info["start"],info["end"]] for key,info in parts.items()}
                details["views"]["Fragments"]="\n".join(
                    f'{key}   [{v["start"]}, {v["end"]})   {v["text"][:72].splitlines()[0]}'
                    for key,v in parts.items())
                details["notes"].append(f"{len(parts)} isolated excerpts · may be embedded text")
        return finish(source)
    if selected:
        pipeline=Pipeline(selected, max_iters=10)
        candidate=pipeline.run(result)
        details["metrics"]=pipeline.metrics
        if not parse(candidate).root.has_error:
            result=candidate
            applied=list(dict.fromkeys(item["pass"] for item in pipeline.metrics))
            details["passes"].extend(applied)
            if applied and details["kind"]=="formatted only":
                details["kind"]="transformed"
        else:
            details["notes"].append("Discarded invalid transformation.")
    result = beautify(result)
    if options.get("dispatch",True):
        from static_dispatch import analyze
        atlas=analyze(result)
        if not atlas:
            attach_guards(details,{"Result":result})
        if atlas:
            details["passes"].append("dispatch-index")
            details["blocks"]=atlas["blocks"]
            details["links"]=atlas["links"]
            if atlas["join_calls"]:
                sites={tuple(r["span"]) for r in atlas["field_calls"]+atlas["join_calls"]}
                details["notes"].append(f'{len(sites)} distinct call sites')
                details["join_calls"]=atlas["join_calls"]
                details["notes"].append(f'{len(atlas["join_calls"])} incoming path variants')
            if atlas["deep_skipped"]:
                details["deep_skipped"]=atlas["deep_skipped"]
                details["notes"].append(f'{atlas["deep_skipped"]} upstream searches limited')
            if atlas["skipped"]:
                details["join_skipped"]=atlas["skipped"]
                details["notes"].append(f'{atlas["skipped"]} incoming edges skipped (loops or limits)')
            if atlas["field_calls"]:
                details["field_calls"]=atlas["field_calls"]
                if not atlas["join_calls"]:
                    details["notes"].append(f'{len(atlas["field_calls"])} field call sites')
            if atlas["may_exit"]:
                details["may_exit"]=atlas["may_exit"]
            details["views"]["Dispatch index"]=atlas["index"]
            details["notes"].append(f'{atlas["count"]} blocks · {atlas["unknown"]} unresolved exits')
            details["unresolved"]=atlas["unknown"]
            details["domains"]=atlas["domains"]
            details["block_spans"]=atlas["block_spans"]
            details["reasons"]=atlas["reasons"]
            if atlas["closures"]:
                details["closures"]=atlas["closures"]
                details["possible"]=atlas["possible"]
                details["views"]["Closure references"]="\n".join(
                    f'{r["from"]}   L{r["line"]}   {r["callee"]}({r["value"]})   → {r["key"]}'
                    for r in atlas["closures"])
            if atlas["inputs"]:
                details["inputs"]=atlas["inputs"]
                details["reached"]=atlas["reached"]
                details["views"]["Entry candidates"]="\n".join(
                    f'L{r["line"]}   {r["callee"]} → {r["dispatcher"]}({r["value"]})   → {r["key"]}'
                    for r in atlas["inputs"])+"\n\nKnown edges only · "+str(len(atlas["reached"]))+" blocks\n"+"  ".join(atlas["reached"])
            if atlas["reasons"]:
                details["views"]["Unresolved"]="\n".join(
                    f"{key}   L{r['line']}   {r['reason']}   {r['expression']}"
                    for key,r in atlas["reasons"].items())
    if options.get("decompile"):
        import vm_frontends
        from vm_decompile import decompile
        ir = vm_frontends.to_ir_any(source, result)
        if ir is None:
            from register_program import inspect_embedded
            program = inspect_embedded(source)
            if program:
                details["views"]["VM dispatcher"] = json.dumps(program.pop("dispatcher"), indent=2)
                details["views"]["VM program"] = json.dumps(program, ensure_ascii=False)
                from register_lift import template
                view = template(program)
                if view:
                    details["views"]["VM function"] = view
                from register_program import with_symbols
                candidate = with_symbols(source, program, options.get("register_symbols"))
                if candidate:
                    details["views"]["Static source"] = result
                    details["passes"].extend(["build-symbols", "register-lift"])
                    details["kind"] = "VM candidate"
                    details["decompiled"] = True
                    details["notes"].append("Embedded program with supplied build symbols. Wrapper effects excluded.")
                    result = candidate
                else:
                    details["notes"].append("Embedded program only. Wrapper effects and dynamic fields unresolved.")
            else:
                details["notes"].append("No supported VM detected.")
        elif "dispatcher" in ir and "functions" not in ir:
            details["views"]["VM dispatcher"] = json.dumps(ir["dispatcher"], indent=2)
            from register_program import recover as recover_program
            candidate = recover_program(source)
            if candidate:
                details["views"]["Static source"] = result
                details["passes"].append("register-lift")
                details["kind"] = "VM candidate"
                details["decompiled"] = True
                result = candidate
            else:
                details["notes"].append("Instruction dispatcher detected. Opcode semantics unresolved.")
        elif "functions" not in ir:
            details["views"]["Raw IR"]=json.dumps(ir, ensure_ascii=False, indent=2)
        elif ir.get("observed_only"):
            details["views"]["Modeled calls"]=decompile(ir)
            details["notes"].append("Modeled calls are partial. Static source retained.")
        else:
            candidate=decompile(ir)
            if candidate.strip():
                details["views"]["Static source"]=result
                details["kind"]="VM candidate"
                result=candidate
                details["decompiled"]=True
        if not details["decompiled"] and "unflatten-cff" not in details["passes"]:
            # Keep auxiliary views tied to the text they were computed from.
            if result!=source:
                details["views"]["Static source"]=result
            details["kind"]="unsupported"
            details["notes"].append("No complete recovery. Original source retained.")
            result=source
    if details["kind"] == "transformed" and "unflatten-cff" not in details["passes"]:
        from vm_frontend_prometheus import has_state_tree
        if has_state_tree(parse(result)):
            details["kind"] = "unsupported"
            details["notes"].append("State dispatcher unresolved. Original source retained.")
            details["views"]["Static source"] = result
            result = source
    return finish(result)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        raise SystemExit("usage: plugin.py REQUEST_JSON RESULT_JSON")
    request_path, result_path = map(Path, argv[1:])
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        source = Path(request["source_path"]).read_text(encoding="utf-8-sig")
        result, details = transform(source, request.get("options", {}))
        payload = {"result": result, "details": details}
    except Exception as exc:
        payload = {"error": f"{type(exc).__name__}: {exc}"}
    result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
