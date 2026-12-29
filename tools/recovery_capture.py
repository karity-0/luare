"""Capture only authored fixtures, or replay the local projections of those fixtures."""
import argparse
import hashlib
import json
from pathlib import Path
import resource
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests/fixtures'))
from recovery import corpus,machines,negatives


def capture(root,directory,include_holdout):
    sys.path.insert(0,str(ROOT))
    sys.path.insert(0,str(root.resolve()))
    from logger import isolated
    import analysis_context as context  # current adapter for snapshots of older runtimes
    import lua_flow
    if hasattr(isolated,'verify'):isolated.verify('logger-linux')
    directory.mkdir(parents=True,exist_ok=True)
    timings={}
    for case in corpus()+machines()+negatives():
        if 'lua53' in case.features or case.group in ('holdout','validation') and not include_holdout:
            continue
        src=case.source.encode()
        start=time.perf_counter_ns()
        stmts=lua_flow.normalize_source(case.source)
        norm=time.perf_counter_ns()
        meta=lua_flow.annotate(stmts)
        ctx=context.snapshot(src,stmts,lua_flow.build_cfg(stmts),meta) if (root/'analysis_context.py').exists() else None
        prepared=time.perf_counter_ns()
        rc,raw=isolated.capture(src,static_plan=True,replay_seed=7,probe_arg=str(case.inputs[0]))
        stopped=time.perf_counter_ns()
        rows=list(map(json.loads,raw.splitlines()))
        if not rows or rows[0].get('isolation')!='linux-seccomp-v1':
            raise ValueError('unverified worker')
        if rc and 'partial' not in case.features:raise ValueError((case.name,rows[-1]['code']))
        rows[0].update(source_sha256=hashlib.sha256(src).hexdigest(),runtime='luau')
        record=dict(name=case.name,features=case.features,group=case.group,rows=rows,context=ctx)
        (directory/(case.name+'.json')).write_text(json.dumps(record,separators=(',',':')))
        timings[case.name]=dict(normalize=(norm-start)/1e6,static=(prepared-norm)/1e6,
                                collect=(stopped-prepared)/1e6,events=len(rows),bytes=len(raw))
    (directory/'timing.txt').write_text(json.dumps(dict(times=timings,peak=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        worker=hashlib.sha256((root/'logger/.build/logger-linux').read_bytes()).hexdigest())))
    print(len(timings),'verified cases')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('out',type=Path)
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--holdout',action='store_true')
    args=parser.parse_args()
    capture(args.root,args.out,args.holdout)
