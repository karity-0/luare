"""Summarize only witnessed Luau edges from karity-logger trace --json --flow."""
from collections import Counter, defaultdict
import json
import sys


def summarize(events):
    edges = defaultdict(Counter)
    functions = defaultdict(set)
    destinations = defaultdict(dict)
    pending = {}
    tests = {}
    comparisons = []
    comparisons_limited = False
    status = "incomplete"
    stopped = {}
    background_errors = 0
    first_failure = {}
    def location(row):
        return row["proto"], row["pc"], row["line"], row["target"], row.get("fallthrough")
    lines = Counter()
    calls = Counter()
    for row in events:
        event = row["event"]
        if event in ("task_error", "callback_error"):
            background_errors += 1
            if not first_failure:
                first_failure["first_background_error"] = {
                    key:row[key] for key in ("event","seq","line","thread","task_thread","callback_thread")
                    if key in row
                }
        if event in {"return", "error", "limit", "suspended"}:
            status = event
            if event=="limit":
                stopped={"stop": {k:row[k] for k in ("reason","line","thread","proto","pc",
                    "before_instruction","observed_steps","step_limit","summary_partial","recent_steps") if k in row}}
        if event == "condition_limit":
            comparisons_limited = True
            continue
        if event == "condition":
            if len(comparisons) < 768:
                comparisons.append({k: row[k] for k in ("seq","thread","line","proto","pc","predicate",
                    "values","result","destination","destination_line") if k in row})
            else:
                comparisons_limited = True
            if isinstance(row.get("jump_when_true"), bool):
                tests[row["proto"], row["pc"]] = row["jump_when_true"]
            continue
        if event == "call_summary":
            calls[row["caller"],row["pc"],row["line"],row["callee"],row["definition"]] += row["count"]
            continue
        if event == "line_summary":
            lines[row["proto"], row["line"]] += row["steps"]
            continue
        if event == "branch_summary":
            site = (row["proto"], row["pc"], row["line"], row["target"], row.get("fallthrough"))
            for field in ("jump_line","pass_line"):
                if row.get(field,0)>0:
                    destinations[site][field]=row[field]
            edges[site]["jump"] += row["jumps"]
            edges[site]["fallthrough"] += row["passes"]
            edges[site]["unknown"] += row["unknown"]
            continue
        if event != "step":
            continue
        thread, depth = row["thread"], row["depth"]
        proto, pc = row["proto"], row["pc"]
        if "caller" in row:
            calls[row["caller"],row["call_pc"],row["call_line"],proto,row["definition"]] += 1
        functions[proto].add(pc)
        if row["line"] > 0:
            lines[proto, row["line"]] += 1
        last = pending.pop(thread, None)
        if last:
            target = last["target"]
            fall = last.get("fallthrough")
            counts=edges[location(last)]
            if ((last["proto"],last["depth"]) != (proto,depth) or
                    pc not in (target,fall) or target==fall):
                counts["unknown"] += 1
            else:
                counts["jump" if pc==target else "fallthrough"] += 1
                if row["line"]>0:
                    destinations[location(last)]["jump_line" if pc==target else "pass_line"]=row["line"]
        if "target" in row:
            pending[thread] = row
    for last in pending.values():
        edges[location(last)]["unknown"] += 1
    for site, counts in edges.items():
        direction = tests.get(site[:2])
        if direction is not None:
            destinations[site]["true_count"] = counts["jump" if direction else "fallthrough"]
            destinations[site]["false_count"] = counts["fallthrough" if direction else "jump"]
    return {
        "status": status,
        "background_errors": background_errors,
        **first_failure,
        "comparisons": comparisons,
        "comparisons_limited": comparisons_limited,
        **stopped,
        "lines": [{"proto": proto, "line": line, "steps": n}
                  for (proto, line), n in sorted(lines.items())],
        "visited_pcs_per_proto": {str(k): len(v) for k, v in functions.items()},
        "unconfirmed_transitions": sum(c["unknown"] for c in edges.values()),
        "calls": [dict(caller=a,pc=b,line=c,callee=d,definition=e,count=n)
                  for (a,b,c,d,e),n in sorted(calls.items())],
        "sites": [
            dict(proto=proto, pc=pc, line=line, target=target, fallthrough=fall,
                 jumps=c["jump"], passes=c["fallthrough"], unknown=c["unknown"],
                 backward_jumps=c["jump"] if target <= pc else 0,
                 **destinations[proto,pc,line,target,fall])
            for (proto, pc, line, target, fall), c in edges.items()
        ],
    }


if __name__ == "__main__":
    source = open(sys.argv[1], encoding="utf-8-sig") if len(sys.argv) > 1 else sys.stdin
    report = summarize(json.loads(line) for line in source if line.strip())
    if not report["visited_pcs_per_proto"] and not report["sites"] and not report["lines"]:
        sys.exit("Expected trace --json with --flow or --summary")
    print(json.dumps(report, indent=2))
