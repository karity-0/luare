"""Score isolated recovery replays without executing generated code here."""
import json
import math
from pathlib import Path
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from luau_syntax import parse_luau
sys.path.insert(0,str(ROOT/'plugins/lua-deobfuscator/engine'))
from ts_utils import parse


def read(file):
    return json.loads(file.read_text(encoding='utf-8'))


def shape(text):
    if not text:
        return set()
    root=parse_luau(text.encode())
    if root is None:
        root=parse(text).root
    if root.has_error:
        return set()
    stack=[root]
    kinds=set()
    while stack:
        node=stack.pop()
        kinds.add(node.type)
        stack.extend(node.children)
    flags=set()
    if 'vararg_expression' in kinds:
        flags.add('input')
    if kinds & {'binary_expression','unary_expression'} or ('function_call' in kinds and 'dot_index_expression' in kinds):
        flags.add('expression')
    if kinds & {'function_definition','function_declaration'}:
        flags.add('function')
    if kinds & {'for_statement','repeat_statement','while_statement'}:
        flags.add('loop')
    if kinds & {'if_statement','if_expression','and','or'}:
        flags.add('branch')
    if 'table_constructor' in kinds:
        flags.add('table')
    return flags


def evaluate(entry,replay,key='J'):
    src=entry['views'].get(key) or ''
    result=replay['views'].get(key,{})
    valid=bool(result.get('result',{}).get('complete'))
    tree=parse_luau(src.encode()) if src else None
    syntax=not tree.has_error if tree is not None else None
    features=set(entry['features'].split())
    if 'vm' in features:
        features.discard('loop')  # guest is straight-line
    observed=shape(src)
    holes=('-- not observed' in src or '-- Partial ·' in src or '-- Return not recovered' in src or
           (key=='J' and (entry.get('stages') or {}).get('render')=='conflicting'))
    matched=bool(result.get('match')) and valid and len(replay['inputs'])>1
    qualified=matched and syntax is not False and 'input' in observed and not holes
    if 'vm' in features and 'loop' in observed:
        qualified=False
    checks={}
    for f in features & {'function','branch','loop','expression','table','identity','dependency','effect','multiple'}:
        checks[f]=qualified and (f in observed or f in {'identity','dependency','effect','multiple'})
    level=0
    if entry['effects']:level=1
    if observed & {'expression','table'} or entry.get('fragment'):level=2
    if observed & {'branch','loop','function'}:level=3
    if valid and not holes:level=4
    if qualified:level=5
    return dict(level=level,checks=checks,produced=bool(src),syntax=syntax,completed=valid,holes=holes,matched=matched,
                incorrect=bool(src) and not matched,verified=qualified)


def rate(values):
    return f'{sum(values)}/{len(values)}' if values else '—'


def stats(items):
    values=list(items.values())
    r=dict(analysis=rate([i['level']>=2 for i in values]))
    for k in ('expression','dependency','identity','function','branch','loop','table','multiple','effect'):
        r[k]=rate([i['checks'][k] for i in values if k in i['checks']])
    r['syntax']=rate([i['syntax'] for i in values if i['syntax'] is not None])
    r['completed']=rate([i['completed'] for i in values if i['produced']])
    r['executable']=rate([i['level']>=4 for i in values])
    r['verified']=rate([i['verified'] for i in values])
    r['partial']=rate([0<i['level']<4 for i in values])
    r['incorrect']=rate([i['incorrect'] for i in values if i['produced']])
    r['unavailable']=rate([not i['produced'] for i in values])
    return r


def summarize(folder):
    data=read(folder/'projection.txt')
    timing=read(folder/'timing.txt')
    replay=read(folder/'replay.txt')
    main={k:v for k,v in data['out'].items() if v['group']!='negative'}
    results={k:evaluate(v,replay[k]) for k,v in main.items()}
    report=stats(results)
    report['false positive']=rate([v['vm'] for v in data['out'].values() if v['group']=='negative'])
    report['VM detection']=rate([v['vm'] for v in main.values() if 'vm' in v['features']])
    report['VM fragment']=rate([bool(v.get('fragment')) for v in main.values() if 'vm' in v['features']])
    report['VM replay']=rate([results[k]['verified'] for k,v in main.items() if 'vm' in v['features']])
    for group in ('development','holdout','validation'):
        report[group]=rate([results[k]['verified'] for k,v in main.items() if v['group']==group])
    report['unobserved instructions']=f"{sum(v['gaps'] for v in main.values())}/{sum(v['nodes'] for v in main.values())}"
    unsupported=sum(x[4] in ('UNKNOWN','?','UNSUPPORTED') for k in main
                    for f in read(folder/(k+'.json'))['rows'][-1].get('trace_ir',{}).get('functions',[])
                    for x in f['ops'] if len(x)==12)
    report['unknown opcode']=f"{unsupported}/{sum(v['nodes'] for v in main.values())}"
    report['source ranges']=f"{sum(v.get('mapped',0) for v in main.values())}/{sum(v.get('statements',0) for v in main.values())}" if any('mapped' in v for v in main.values()) else '—'
    costs=[]
    stage={}
    for k,v in main.items():
        t=timing['times'][k]
        for item in ('normalize','static','collect','events','bytes'):
            stage.setdefault(item,[]).append(t[item])
        for s in ('lift','render','join','optimize','J'):
            if s in v['times']:stage.setdefault(s,[]).append(v['times'][s])
        for item in ('irBytes','projectionBytes','nodes','values'):
            if item in v:stage.setdefault(item,[]).append(v[item])
        costs.append(sum(t[s] for s in ('normalize','static','collect'))+
                     sum(v['times'].get(s,0) for s in ('J','F','projection')))
    report.update(median=round(median(costs),3),p95=round(sorted(costs)[math.ceil(.95*len(costs))-1],3),
                  peak=data['rss'],worker=timing['peak'])
    report.update({'L'+str(i):sum(v['level']==i for v in results.values()) for i in range(6)})
    return dict(report=report,items=results,medians={k:round(median(v),4) for k,v in stage.items()})


def difference(a,b):
    if isinstance(a,(int,float)):return f'{b-a:+.3f}'
    if '/' in a and '/' in b:
        x,y=map(int,a.split('/'))
        u,v=map(int,b.split('/'))
        if v*y:return f'{100*(u/v-x/y):+.1f} pp'
    return '—'


def compare(folder):
    scores=[summarize(folder/k) for k in 'ABC']
    a,b,c=[x['report'] for x in scores]
    lines=['| Metric | 2.0 | 2.1 | 2.2 | Δ 2.1 |','|---|---:|---:|---:|---:|']
    for name in a:
        lines.append(f'| {name} | {a[name]} | {b[name]} | {c[name]} | {difference(b[name],c[name])} |')
    data=read(folder/'C/projection.txt')['out']
    replay=read(folder/'C/replay.txt')
    components=read(folder/'components.json')
    combos={}
    for engine in ('A','B','D','H'):
        items=[x[engine] for x in components.values() if engine in x]
        combos[engine]=dict(cases=len(items),ms=median([x['ms'] for x in items]),peak=max(x['peak'] for x in items),
                            facts={k:sum(int(x.get(k,0)) for x in items) for k in
                                  ('identified','changed','edits','nodes','deps','observed','partial','calculations')})
    for engine in ('C','E','F','G','I','J','noBranches'):
        items={k:v for k,v in data.items() if v['group']!='negative' and (
               engine in ('C','J','noBranches') or ('vm' in v['features'])==(engine=='F'))}
        costs=[v['times'][engine]+(v['times'].get('projection',0) if engine=='F' else 0)
               for v in items.values() if engine in v['times']]
        fields=['join','lift','render'] if engine=='G' else [engine]
        if engine=='F':fields.append('projection')
        if engine=='G':
            costs=[sum(v['times'].get(s,0) for s in fields) for v in items.values() if 'lift' in v['times']]
        combos[engine]=dict(cases=len(items),ms=median(costs),
                            peak=max(sum(v['heap'].get(s,0) for s in fields) for v in items.values()))
        if engine!='C':
            combos[engine].update(stats({k:evaluate(v,replay[k],engine) for k,v in items.items()}))
        else:combos[engine]['effects']=sum(bool(v['effects']) for v in items.values())
    optimization={}
    for mode in ('fold','propagate','copy','unused'):
        checks=[x['views'][mode]['match'] for x in replay.values() if mode in x['views']]
        assert checks and all(checks),mode
        optimization[mode]=dict(checks=len(checks),modified=sum(
            bool(x.get('views',{}).get(mode)) and x['views'][mode]!=x['views']['G'] for x in data.values()))
    previous=[read(folder/f'reg{i}.json')['cases'] for i in range(3)]
    assert all(x[n]['facts']==previous[0][n]['facts'] for n in previous[0] for x in previous)
    assert all(previous[2][n]['match'] for n,v in previous[1].items() if v['match'])
    delta={k:[score['items'][k]['level'] for score in scores] for k in scores[0]['items']}
    assert not [k for k,v in delta.items() if v[1]==5 and v[2]!=5]
    lines+=['','| View | Cases | Verified | Median ms |','|---|---:|---:|---:|']
    for key,title in [('A','Source'),('B','Static plugin'),('C','Observed effects'),('D','Lua 5.3 symbolic'),
                      ('E','Trace IR'),('F','VM projection'),('G','Joined instructions'),
                      ('H','Lua 5.3 symbolic and observed'),('I','Static IR'),('J','Combined'),
                      ('noBranches','Without branch events')]:
        info=combos[key]
        lines.append(f"| {key} {title} | {info['cases']} | {info.get('verified','N/A')} | {info['ms']:.3f} |")
    (folder/'scores.json').write_text(json.dumps(dict(scores=scores,combinations=combos,levels=delta,optimization=optimization),indent=2))
    (folder/'comparison.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print('\n'.join(lines[:20]))
    print([(k,v.get('verified')) for k,v in combos.items()])


if __name__=='__main__':
    compare(Path(sys.argv[1]))
