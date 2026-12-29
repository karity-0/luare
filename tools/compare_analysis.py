"""Offline comparison of measure.py runs. Never execute a saved report."""
from pathlib import Path
import json
import math
import statistics
import sys


def metrics(run):
    cases = run['cases']
    values = list(cases.values())
    n = len(values)
    luau = [c for k,c in cases.items() if k.startswith('luau/')]
    rendered = [c for c in values if c['syntax'] is not None]
    negative = [c for k,c in cases.items() if k.startswith('luau/') and not k.endswith('/vm')]
    branches = sum(v["sites"] for v in values)
    elapsed = [a+b for v in values for a,b in v['ms']]
    render = [b for v in values for a,b in v['ms']]
    missed = [c for c in values if c['syntax'] is None]
    def total(key):
        return sum(c.get(key,0) for c in values)
    return {
        "Existing Python tests": (run['tests']['passed'],run['tests']['total']),
        "Capture with expected terminal": (sum(c['status']==('error' if k.endswith('/interrupted') else 'return')
                                                for k,c in cases.items()),n),
        "Normal return": (sum(c['status']=='return' for c in values),n),
        "Trace source emitted": (len(rendered),len(luau)),
        "Syntax valid": (sum(c['syntax'] for c in rendered),len(rendered)),
        "Observed behavior match": (sum(c['match'] for c in rendered),len(rendered)),
        "Partial evidence without source": (sum(c['partial_available'] for c in missed),len(missed)),
        "Incorrect candidates":sum(not c['match'] for c in rendered),
        "VM Flow false positives":(sum(c['candidate'] for c in negative),len(negative)),
        "VM Flow positives":(int(cases['luau/vm']['candidate']),1),
        "Unresolved Luau projections":len(luau)-len(rendered),
        "Sampled decisions":total('decisions'),
        "Reported visits including aggregates":sum(c['decisions'] if c['aggregated'] is None else c['aggregated'] for c in values),
        "Sites":branches,
        "Unknown aggregate outcomes":total('unknown'),
        "Sample limit markers (cases)":total('sampled'),
        "Trace IR available":(total('trace'),len(luau)),
        "VM tape available":(total('vm'),len(luau)),
        "Integrated statement candidates":(total('mapped'),branches),
        "Static named functions":total('functions'),
        "Basic blocks":total('blocks'),
        "Statements":total('statements'),
        "Median runtime (ms)":statistics.median(elapsed),
        "P95 runtime (ms)":sorted(elapsed)[math.ceil(len(elapsed)*.95)-1],
        "Python peak (KiB)":run['host_peak'],
        "Child peak (KiB)":run['child_peak'],
        "Renderer RSS high sample (KiB)":run['renderer_peak'],
        "Events":total('events'),
        "Worker JSONL (bytes)":total('bytes'),
        "Median rendering (ms)":statistics.median(render),
    }


def compare(root):
    paths=['baseline/runs.json','improved/legacy.json','improved/combined.json']
    runs=[json.loads((root/p).read_bytes()) for p in paths]
    a,b,c=runs
    for r,mode in zip(runs,'ABC'):
        if (r['mode']!=mode or r['seed']!=a['seed'] or r['cases'].keys()!=a['cases'].keys()
                or r['fixtures']!=a['fixtures'] or r['platform']!=a['platform']):
            raise ValueError('incomparable runs')
        recorded=root/('baseline' if mode=='A' else 'improved')/'tests.json'
        r['tests']=json.loads(recorded.read_bytes()) if recorded.exists() else dict(passed=0,total=0)
        if any(len(t['ms'])<5 for t in r['cases'].values()):
            raise ValueError("need at least five measured repetitions")
    totals=[metrics(x) for x in runs]
    link='[Definitions and reproduction](../README.md)' if (root/'README.md').exists() else ''
    output=['# Measured results','',link,'','|Metric|A · 2.0|B · 2.1|C · integrated|C minus A|',
            '|---|---:|---:|---:|---:|']
    def show(n):
        if isinstance(n,tuple):return f'{n[0]}/{n[1]}'
        return str(round(n,4))
    for key,x in totals[0].items():
        if key=='Existing Python tests' and any(not t[key][1] for t in totals):
            continue
        y,z=totals[1][key],totals[2][key]
        if isinstance(x,tuple):
            delta=f'{(z[0]/z[1]-x[0]/x[1])*100:+.1f} pp' if x[1]*z[1] else '—'
        else:
            delta=f'{z-x:+.4f}' if type(x)==float else f'{z-x:+}'
            if x and key.endswith(')') and 'cases' not in key:
                delta+=f' ({100*(z/x-1):+.1f}%)'
        output.append(f'|{key}|{show(x)}|{show(y)}|{show(z)}|{delta}|')
    output+=['','## Per fixture','','Numbers in the result columns refer to the round trip. A dash means no candidate. The last column compares the original executions across versions.','','|Fixture|A|B|C|Capture differences|','|---|---|---|---|---|']
    problems=[]
    for key,original in a['cases'].items():
        trio=[r['cases'][key] for r in runs]
        changed=[]
        for field in ['status','rc','shape','blocks','functions','statements','decisions','candidate','trace','vm']:
            if any(row.get(field)!=original.get(field) for row in trio[1:]):changed.append(field)
        for field,value in original['facts'].items():
            if any(t['facts'].get(field)!=value for t in trio[1:]):changed.append(field)
        def status(row):
            if row['match'] is None:return '—'
            return 'matched' if row['match'] else ', '.join(row['differences'])
        if (changed or any(t['match'] is False for t in trio[1:]) or
                original['match'] is True and any(t['match'] is not True for t in trio[1:])):
            problems.append(key)
        output.append('|'+key+'|'+'|'.join(map(status,trio))+'|'+(', '.join(changed) or 'none')+'|')
    (root/'comparison').mkdir(exist_ok=True)
    (root/'comparison/results.md').write_text('\n'.join(output)+'\n',encoding='utf-8')
    print('\n'.join(output[5:34]))
    if problems:raise SystemExit('Review differences in '+', '.join(problems))


if __name__ == '__main__':
    compare(Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/'.build/validation-2.1/benchmarks')
