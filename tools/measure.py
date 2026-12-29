"""Reproducible A/B/C comparison. Only execute repository fixtures in isolated workers."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import resource
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
SEED = 7


def fingerprint(items):
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()[:20]


def facts(rows):
    # Exclude debug line numbers and register addresses from semantic comparisons.
    # Compare the worker's Lua literals, including explicit nil positions.
    end = rows[-1]
    calls = [x[8] for x in end.get("detail_trace", {}).get("ops", []) if x[7] == "call"]
    return {
        "terminal": end["event"], "return": end.get("code"),
        "outputs": [r["code"] for r in rows if r["event"] == "output"],
        "changes": [r["code"] for r in rows if r["event"] in
                    ("write", "external", "newindex", "call", "create", "destroy", "set")],
        "calls": calls if "detail_trace" in end else None,
        "predicates": [r.get("result") for r in rows if r["event"] == "condition"],
    }


def returned_shape(isolated, src, kw):
    # A separate typed oracle avoids guessing the arity of printed literals.
    # Only checked-in returning fixtures (and their own recovered text) enter here.
    wrapper = b"""local function subject(...)
""" + src + b"""
end
local function describe(...)
    local n=select('#',...)
    local kinds={}
    for i=1,n do
        local x=select(i,...)
        kinds[i]=(math.type and math.type(x)) or type(x)
    end
    print('__arity__',n,table.concat(kinds,','))
end
describe(subject())"""
    rc,raw=isolated.capture(wrapper,**kw)
    if rc:
        raise RuntimeError('arity oracle failed')
    rows=list(map(json.loads,raw.splitlines()))
    return [r['code'] for r in rows if r['event']=='output'][-1]


def run(args):
    root = args.root.resolve()
    sys.path[:0] = [str(root), str(root / "logger")]
    import isolated
    import lua_flow
    if args.mode == 'C':
        import analysis_context
    fixtures = json.loads((HERE.parent / 'tests/fixtures/language.json').read_text())
    node = shutil.which('node') or shutil.which('node.exe')
    renderer = str(HERE / 'measure.cjs')
    if node.endswith('.exe'):
        renderer = subprocess.check_output(['wslpath', '-w', renderer], text=True).strip()
    platform_info = dict(cpu=next(s.split(':')[1].strip() for s in Path('/proc/cpuinfo').read_text().splitlines()
                                  if s.startswith('model name')),
                         memory=Path('/proc/meminfo').read_text().splitlines()[0].split()[1],
                         python=platform.python_version(), node=subprocess.check_output([node, '-v'], text=True).strip(),
                         linux=platform.release(), compiler=subprocess.check_output(['g++', '--version'], text=True).splitlines()[0])
    binaries = {"luau": "logger-linux", "lua53": "logger53-linux"}
    for name in binaries.values():
        isolated.verify(name)
    data = dict(mode=args.mode, seed=SEED, platform=platform_info,
                fixtures=fingerprint(fixtures), workers={k:hashlib.sha256((root/'logger/.build'/v).read_bytes()).hexdigest()
                                                        for k,v in binaries.items()}, cases={})
    import workbench
    data["version"] = workbench.VERSION
    worker = subprocess.Popen([node, '--expose-gc', renderer]+(['--combined'] if args.mode == 'C' else []),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=root, text=True)
    try:
        for turn in range(args.count+1):
            for runtime, binary in binaries.items():
                kw = dict(binary=binary)
                if runtime == 'luau':
                    kw.update(replay_seed=SEED, static_plan=True)
                for name, text in fixtures.items():
                    if name == 'instance' and runtime == 'lua53':
                        continue
                    src = text.encode()
                    key = runtime + '/' + name
                    start = time.perf_counter()
                    stmts = lua_flow.normalize_source(text)
                    meta = lua_flow.annotate(stmts)
                    cfg = lua_flow.build_cfg(stmts)
                    context = None
                    if args.mode == 'C':
                        context = analysis_context.snapshot(src, stmts, cfg, meta)
                    rc, raw = isolated.capture(src, **kw)
                    rows = [json.loads(s) for s in raw.splitlines()]
                    assert rows[0].get('isolation') == 'linux-seccomp-v1', key
                    rows[0].update(source_sha256=hashlib.sha256(src).hexdigest(), runtime=runtime)
                    elapsed = (time.perf_counter()-start)*1000
                    worker.stdin.write(json.dumps(dict(rows=rows, context=context)) + '\n')
                    worker.stdin.flush()
                    response = json.loads(worker.stdout.readline())
                    render = response.pop('ms')
                    rss = response.pop('rss')
                    code = response.pop('code')
                    if turn:
                        item = data['cases'][key]
                        if item['facts'] != {k:fingerprint(v) for k,v in facts(rows).items()} or item["code"] != fingerprint(code):
                            raise RuntimeError('nondeterministic result '+key)
                        item['ms'].append([round(elapsed,4),round(render,4)])
                        data['renderer_peak'] = max(data.get('renderer_peak',0),rss//1024)
                        continue
                    end = rows[-1]
                    cond = [r for r in rows if r['event']=='condition']
                    summary = [r for r in rows if r['event']=='branch_summary']
                    obs = sum(r['jumps']+r['passes']+r['unknown'] for r in summary)
                    ops = {f['id']:f['ops'] for f in end.get('trace_ir',{}).get('functions',[])}
                    signature = facts(rows)
                    item = data['cases'][key] = dict(
                        rc=rc, status=end['event'], facts={k:fingerprint(v) for k,v in signature.items()},
                        events=len(rows), bytes=len(raw), functions=len(meta['functions']), blocks=len(cfg['nodes']),
                        statements=len(stmts), decisions=len(cond), branches=obs if summary else len(cond),
                        sites=len({(r['proto'],r['pc']) for r in (summary or cond)}),
                        unknown=sum(r['unknown'] for r in summary), trace=bool(ops), vm='vm_ir' in end,
                        sampled=any(r['event']=='condition_limit' for r in rows),
                        outputs=len(signature['outputs']), code=fingerprint(code), syntax=None, match=None,
                        warmup=[round(elapsed,4),round(render,4)], ms=[], **response)
                    if rc==0:
                        item['shape']=returned_shape(isolated,src,kw)
                    item['aggregated']=end.get('comparison_total',obs if summary else None)
                    item['partial_available']=bool(rows[1:-1]) and (rc!=0 or not code)
                    if code:
                        _, recovered = isolated.capture(code.encode(), **kw)
                        other = [json.loads(s) for s in recovered.splitlines()]
                        result = facts(other)
                        if rc==0:
                            signature['shape']=item['shape']
                            result['shape']=returned_shape(isolated,code.encode(),kw) if other[-1]['event']=='return' else None
                        item.update(syntax=other[-1]['event']=='return' or any(r['event']=='line_summary' for r in other),
                                    match=result == signature, differences=[k for k in signature if signature[k]!=result[k]])
                    if args.dump:
                        args.dump.mkdir(parents=True,exist_ok=True)
                        (args.dump / (runtime+'-'+name+'.jsonl')).write_bytes(raw)
            # Collect once between full batches. GC and IPC are not timed.
            worker.stdin.write('{"collect":true}\n')
            worker.stdin.flush()
            memory=json.loads(worker.stdout.readline())
            data.setdefault('post_gc_heap_kib',[]).append(memory['heapUsed']//1024)
            print(args.mode, 'warmup' if not turn else turn, flush=True)
        data.update(host_peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    child_peak=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(data, sort_keys=True, separators=(',',':'))+'\n')
    finally:
        worker.stdin.close()
        worker.wait(timeout=10)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['A','B','C'])
    parser.add_argument('output', type=Path, nargs='?', help='Defaults to .build/validation-2.1/benchmarks')
    parser.add_argument('--dump', type=Path)
    parser.add_argument('--root', type=Path, default=HERE.parent)
    parser.add_argument('--count', type=int, default=5)
    options = parser.parse_args()
    if options.output is None:
        name = {'A':'baseline/runs.json','B':'improved/legacy.json','C':'improved/combined.json'}[options.mode]
        options.output = HERE.parent / '.build/validation-2.1/benchmarks' / name
    run(options)
