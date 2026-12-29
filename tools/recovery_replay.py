"""Differential checks for locally generated fixtures, in the isolated worker."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests/fixtures')]
from logger import isolated
from recovery import corpus, machines, negatives


def run(source, inputs):
    # Capture arity explicitly. A trailing nil and no return must differ.
    wrapper = """local function sample(...)
%s
end
local function finish(...)
    print("end",select("#",...),...)
end
for _,arg in ipairs({%s}) do
    print("input",arg)
    finish(pcall(sample,arg))
end
""" % (source, ','.join(map(str, inputs)))
    rc, raw = isolated.capture(wrapper.encode(), replay_seed=7)
    rows = [json.loads(r) for r in raw.splitlines()]
    if not rows or rows[0].get("isolation") != "linux-seccomp-v1":
        raise RuntimeError('unverified worker')
    events = [(r['event'], r.get('code')) for r in rows if r['event'] in
              ('output','write','call','blocked','read','error','limit')]
    return dict(complete=rc==0 and rows[-1]['event']=='return',
                events=events, terminal=rows[-1]['event'])


def replay(folders):
    isolated.verify('logger-linux')
    programs = {x.name:x for x in corpus()+machines()+negatives()}
    cache = {}
    def run_once(source, inputs):
        key = source,inputs
        if key not in cache:
            cache[key] = run(source, inputs)
        return cache[key]
    for directory in folders:
        results = {}
        for name, entry in json.loads((directory/'projection.txt').read_text())['out'].items():
            case = programs[name]
            ref = run_once(case.source, case.inputs)
            assert ref['complete'] and sum(s.startswith('print("end",') for k,s in ref['events']) == len(case.inputs), (name,ref)
            item = results[name] = dict(reference=ref, inputs=case.inputs, views={})
            for key, src in entry['views'].items():
                if not src:
                    continue
                actual = run_once(src, case.inputs)
                item['views'][key] = dict(result=actual, match=actual==ref)
        (directory/'replay.txt').write_text(json.dumps(results))
        print(directory,len(cache),'unique executions', flush=True)
        print('mismatch',[(k,x['views']['J']['result']['terminal']) for k,x in results.items()
                          if 'J' in x['views'] and not x['views']['J']['match']],flush=True)


if __name__ == '__main__':
    replay(list(map(Path,sys.argv[1:])))
