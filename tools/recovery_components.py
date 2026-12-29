"""Measure the source, plugin and patched 5.3 paths on the fixed authored corpus."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tracemalloc

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests/fixtures'),str(ROOT/'plugins/lua-deobfuscator')]
import lua_flow
import plugin
from recovery import corpus, machines, negatives


def measure(fn,*args):
    tracemalloc.start()
    start=time.perf_counter_ns()
    try:
        value=fn(*args)
        return dict(ms=(time.perf_counter_ns()-start)/1e6,peak=tracemalloc.get_traced_memory()[1],**value)
    finally:
        tracemalloc.stop()


def source_only(src):
    stmts=lua_flow.normalize_source(src)
    meta=lua_flow.annotate(stmts)
    cfg=lua_flow.build_cfg(stmts)
    return dict(statements=len(stmts),kinds=[s.kind for s in stmts],cfg=bool(cfg),identified=bool(meta))


def static(src):
    result,detail=plugin.transform(src,{})
    return dict(changed=result!=src,kind=detail['kind'],passes=detail['passes'],
                edits=sum(1 for m in detail['metrics'] if m.get('changed')))


def symbolic(events,observations):
    runtime=lua_flow.SymbolicRuntime()
    for row in events:
        event=dict(row)
        if not observations:
            regs=event['registers']
            ops=event['operands']
            event['registers']={k:regs[k] for k in ('B_value','C_value') if ops.get(k[0]+'_constant')}
        runtime.enrich(event)
    deps=sum(bool(x['deps']) for x in runtime.nodes)
    verified=sum(bool(x['deps']) and 'observed' in x and x['kind'] not in ('partial','conflicting') for x in runtime.nodes)
    return dict(nodes=len(runtime.nodes),deps=deps,observed=verified,
                partial=sum(x['kind'] in ('partial','unknown','conflicting') for x in runtime.nodes),
                calculations=sum(x['op'] in {'SUB','ADD','MUL','DIV','MOD','POW','IDIV','BXOR','SHL','SHR','BAND','BOR'}
                                 and bool(x['deps']) for x in runtime.nodes))


def main(out):
    exe=ROOT/'vendor/lua-5.3.6/src'/('lua.exe' if os.name=='nt' else 'lua')
    data={}
    plugin.transform('return 0',{})
    for case in corpus()+machines()+negatives():
        data[case.name]=info=dict(A=measure(source_only,case.source),B=measure(static,case.source))
        if 'luau' in case.features or not exe.exists():
            continue
        # This subprocess receives only fixed local fixtures, never imported files.
        src='local function sample(...)\n'+case.source+'end\nreturn sample(5)'
        t=time.perf_counter_ns()
        p=subprocess.run([str(exe),'-e',src],env=dict(os.environ,LUARE_VM_TRACE='1'),
                         capture_output=True,timeout=3)
        info['capture_ms']=(time.perf_counter_ns()-t)/1e6
        if p.returncode:
            info['unsupported']=p.stderr.splitlines()[-1].decode(errors='replace')
            continue
        events=[json.loads(line[12:]) for line in p.stderr.splitlines() if line.startswith(b'@@LUARE_VM@@')]
        assert events
        info['D']=measure(symbolic,events,False)
        info['H']=measure(symbolic,events,True)
    out.write_text(json.dumps(data))
    print(len(data),'source + plugin,',sum('D' in x for x in data.values()),'symbolic + observed')


if __name__=='__main__':
    main(Path(sys.argv[1]))
