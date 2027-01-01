"""Reproducible Luau differential tests. Run from the repository root.
Use --baseline to compare to b7f79d2. Only the isolated Linux worker executes
authored fixtures and their projections. Native check only compiles them.
"""
import hashlib
from collections import Counter
from html import escape
import json
import os
import re
from statistics import median
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / '.build' / 'quality'
sys.path.insert(0, str(ROOT))
from tests.fixtures.recovery import corpus, machines
from luau_syntax import parse_luau


def source_shape(code):
    """Count syntax nodes, never keywords inside strings or comments."""
    if not code:
        return None
    root = parse_luau(code.encode())
    if root is None or root.has_error or root.descendant_count > 650000:
        return None
    counts = Counter()
    kinds = {'function_declaration': 'functions', 'function_definition': 'functions',
             'if_statement': 'branches', 'if_expression': 'branches',
             'elseif_statement': 'branches', 'elseif_clause': 'branches',
             'for_statement': 'loops', 'while_statement': 'loops', 'repeat_statement': 'loops',
             'function_call': 'calls', 'assignment_statement': 'assignments',
             'update_statement': 'assignments'}
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in kinds:
            counts[kinds[node.type]] += 1
        elif node.type == 'identifier':
            counts['identifiers'] += 1
            if re.fullmatch(rb'r[0-9]+', node.text):
                counts['register_tokens'] += 1
        if node.type in ('binary_expression', 'update_statement'):
            for child in node.children:
                op = child.type.removesuffix('=') if node.type == 'update_statement' else child.type
                if op in ('+', '-', '*', '/', '//', '^', '%'):
                    counts['operator ' + op] += 1
        stack.extend(node.named_children)
    return dict(counts)


def structure_report(data):
    """Paired counts and absolute errors. Equal counts do not prove equivalence."""
    cases, totals, cache = {}, {}, {}

    def shape(code):
        if code not in cache:
            cache[code] = source_shape(code)
        return cache[code]

    for key, source, inputs in fixtures():
        expected = shape(source)
        item = data[key]
        row = cases[key] = dict(source=expected, inputs=list(inputs), median_ms=item['ms'])
        for layout, view in [('readable', item), ('program', item.get('program', {}))]:
            actual = shape(view.get('code'))
            ok = bool(view and passes(view))
            row[layout] = dict(shape=actual, behavior=ok)
            summary = totals.setdefault(layout, Counter())
            summary['samples'] += 1
            summary['verified'] += int(ok)
            if expected is None or actual is None:
                summary['unscored'] += 1
                continue
            summary['paired'] += 1
            for metric in ('functions', 'branches', 'loops', 'calls', 'assignments'):
                left, right = expected.get(metric, 0), actual.get(metric, 0)
                summary[metric + '_source'] += left
                summary[metric + '_candidate'] += right
                summary[metric + '_absolute_error'] += abs(left - right)
            summary['operator_absolute_error'] += sum(
                abs(expected.get(k, 0) - actual.get(k, 0))
                for k in expected.keys() | actual.keys() if k.startswith('operator '))
            summary['register_tokens'] += actual.get('register_tokens', 0)
    return dict(totals=totals, cases=cases)


def fixtures():
    inputs = [5, 0, 13, -2, 1, 2, 10]
    groups = json.loads((ROOT / 'tests/fixtures/quality.json').read_text(encoding='utf-8'))
    for n in (3000, 4100, 5000):
        groups.setdefault('large', {})['flat'+str(n)] = (
            'local x=...\nlocal s=x\n' + 's+=1\n'*n + 'print(s)\nreturn s')
    for n in (120, 128):
        groups['large']['closures'+str(n)] = (
            'local x=...\nlocal t={}\n' +
            ''.join('t[%d]=function(n) return n+%d end\n' % (i,i) for i in range(1,n+1)) +
            'print(t[1](x))\nreturn t[1](x)')
    for group, items in groups.items():
        for name, src in items.items():
            yield group+'/'+name, src, inputs
    for case in corpus()+machines():
        if 'lua53' not in case.features:
            yield 'legacy/'+case.name, case.source, case.inputs


def read(name):
    return json.loads((DIR / (name+'.json')).read_text(encoding='utf-8'))


def write(name, data):
    (DIR / (name+'.json')).write_text(json.dumps(data), encoding='utf-8')


def projections(item):
    yield item
    for mode in ('observed', 'static', 'program', 'replay'):
        if mode in item:
            yield item[mode]


def worker(action, versions):
    from logger import isolated
    from tools.recovery_replay import run
    isolated.verify('logger-linux')
    if action == 'capture':
        events = {}
        for key, source, args in fixtures():
            data = source.encode()
            rc, raw = isolated.capture(data, static_plan=True, probe_arg=str(args[0]), replay_seed=7)
            rows = [json.loads(line) for line in raw.splitlines()]
            assert rows[0]['isolation'] == 'linux-seccomp-v1'
            assert not rc or key in ('legacy/opaque', 'display/error'), (key, rows[-1]['code'])
            rows[0].update(runtime='luau', source_sha256=hashlib.sha256(data).hexdigest())
            events[key] = rows
        write('rows', events)
        return
    cache = {}
    outputs = {v:read(v) for v in versions}
    for key, source, args in fixtures():
        def once(text):
            lookup = text, tuple(args)
            if lookup not in cache:
                cache[lookup] = run(text, args)
            return cache[lookup]
        ref = once(source)
        assert ref['complete'] and sum(s.startswith('print("end",') for _,s in ref['events']) == len(args), key
        for data in outputs.values():
            for entry in projections(data[key]):
                if not entry['code']:
                    continue
                result = once(entry['code'])
                entry['match'] = ref == result
                if result != ref:
                    entry.update(expected=ref, actual=result)
    for version, data in outputs.items():
        write(version, data)


def context(version):
    if version == 'before':
        sys.path.insert(0, str(DIR / 'before'))
    import analysis_context
    write(version+'-context', {k:analysis_context.snapshot(s.encode()) for k,s,_ in fixtures()
                              if not k.startswith('large/')})


def passes(v):
    return v.get('syntax') and v.get('match') and not v['partial']


def comparison_page(old, new):
    """Offline side-by-side inspection. Only escaped text from the fixtures is embedded."""
    def status(v):
        if passes(v):
            return '일치'
        if v['partial'] or (not v['code'] and v['parts']):
            return '부분 복원'
        return '불일치' if v['code'] else '미생성'

    def block(label, code):
        if len(code) > 6000:
            code = code[:3000] + '\n… 중간 생략 …\n' + code[-1500:]
        return f'<div><h4>{label}</h4><pre>{escape(code or "후보 없음")}</pre></div>'

    def pair(a, b, title1='2.2.0', title2='변경 후'):
        return '<section>' + block(title1, a) + block(title2, b) + '</section>'

    groups = {'불일치 수정': [], '새로 복원': [], '부분 복원 및 확인 필요': [], '기존 일치 유지': []}
    for key, source, args in fixtures():
        a, b = old[key], new[key]
        group = ('부분 복원 및 확인 필요' if not passes(b) else '기존 일치 유지' if passes(a)
                 else '불일치 수정' if a['code'] else '새로 복원')
        row = (f'<details><summary>{escape(key)} <b>{status(a)} → {status(b)}</b></summary>'
               f'<p>검사 입력　{escape(str(list(args)))}</p>' + block('원문', source) + pair(a['code'], b['code']))
        if 'expected' in a:
            def events(which):
                return '\n'.join(text for _, text in a[which]['events'])
            row += ('<details><summary>기존 불일치 확인 · 입력과 출력, 종료 시 반환 기록</summary>' +
                    pair(events('expected'), events('actual'), '원문 실행', '2.2.0 후보 실행') + '</details>')
        if 'detail' in a:
            for field in ('clean', 'detail'):
                row += f'<h3>{field.title()}</h3>' + pair(a[field], b[field])
        if b.get('recovered'):
            row += block('오류 이전 부분 복원', '\n'.join(x['text'] for x in b['recovered']))
        groups[group].append(row + '</details>')
    page = """<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>luaRE · Luau 복원 비교</title><style>
body{font:16px/1.55 system-ui,sans-serif;color:#dfeaf4;background:#10161e;margin:4vw auto;padding:0 4vw;max-width:1200px}
section{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
@media(max-width:760px){section{display:block}b{display:block}}
h2{margin-top:2em}h4,p{color:#acbdcf;margin:12px 0 4px}body{overflow-wrap:anywhere}a{display:inline-block}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#0a1017;padding:14px;border-radius:6px;font:14px/1.6 Consolas,monospace;margin:0 0 12px}
details{border-top:1px solid #31404f;padding:10px 0}details[open]{padding:12px;background:#192533}
summary{cursor:pointer;font-weight:600}b,a{color:#76e3bd;margin-left:1em}summary:hover{color:#76e3bd}
</style><h1>luaRE　Luau 복원 비교</h1>"""
    page += (f'<h2>지정 입력에서 동작 일치　{sum(bool(passes(v)) for v in old.values())} → '
             f'{sum(bool(passes(v)) for v in new.values())} / {len(new)}</h2>'
             '<p>예제를 펼치면 원문과 두 후보를 비교할 수 있습니다. 교육용 VM은 게스트 계산을 비교했습니다. '
             '기존 불일치의 end 기록에는 성공 여부를 포함한 값 개수, 성공 여부, 반환값이 차례로 나옵니다.</p>')
    for i, (label, rows) in enumerate(groups.items()):
        page += f'<a href="#g{i}">{label} {len(rows)}</a>'
    for i, (label, rows) in enumerate(groups.items()):
        page += f'<h2 id="g{i}">{label} · {len(rows)}</h2>' + ''.join(rows)
    (DIR / 'cases.html').write_text(page + '</html>', encoding='utf-8')


def compare():
    from luau_backend import executable
    versions = ['after']
    if '--baseline' in sys.argv:
        versions.insert(0, 'before')
        for filename in ['lua_flow.py','analysis_context.py']+['ui/'+f+'.js' for f in
                ('trace_ir','execution','vm_flow','analysis','control')]:
            target = DIR / 'before' / filename
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(subprocess.check_output(['git','show','b7f79d2:'+filename]))
    prefix = ['wsl.exe','--exec','python3'] if os.name=='nt' else [sys.executable]
    def isolate(action):
        subprocess.run([*prefix,'-B','tools/recovery_quality.py',action,*versions],cwd=ROOT,check=True)
    if '--reuse' not in sys.argv:
        isolate('capture')
    else:
        recordings = read('rows')
        for key, source, _ in fixtures():
            if recordings[key][0]['source_sha256'] != hashlib.sha256(source.encode()).hexdigest():
                raise ValueError('Capture changed for '+key+'. Run without --reuse.')
    for version in versions:
        subprocess.run([sys.executable,'-B',__file__,'context',version],cwd=ROOT,check=True)
        subprocess.run(['node','tools/recovery_quality.cjs',DIR/'before' if version=='before' else ROOT,
                        DIR,version],cwd=ROOT,check=True)
    isolate('replay')
    failures = []
    for version in versions:
        data = read(version)
        compiled = {}
        for item in (v for row in data.values() for v in projections(row)):
            if not item['code']:
                continue
            code = item['code']
            if code not in compiled:
                path = DIR / 'candidate.luau'
                path.write_text(code,encoding='utf-8')
                compiled[code] = subprocess.run([executable(),'check',path],capture_output=True,timeout=10).returncode == 0
            item['syntax'] = compiled[code]
        write(version,data)
        report = structure_report(data)
        write(version+'-structure',report)
        for layout, summary in report['totals'].items():
            print(version, layout, 'structure pairs', summary['paired'], '/', summary['samples'],
                  'unscored', summary['unscored'], 'register tokens', summary['register_tokens'])
        for group in sorted({k.split('/')[0] for k in data}):
            items = {k:v for k,v in data.items() if k.startswith(group+'/')}
            missing = [k for k,v in items.items() if not v['code']]
            wrong = [k for k,v in items.items() if v['code'] and not passes(v)]
            print(version, group, len(items)-len(wrong)-len(missing), '/', len(items),
                  'absent',missing,'mismatch/partial',wrong,flush=True)
            if version=='after':
                failures.extend(wrong)
                failures.extend(k for k in missing if k not in ('legacy/opaque','display/error'))
        if version=='after':
            for layout in ('program','replay'):
                programs = {k:v[layout] for k,v in data.items() if 'program' in v}
                passed = sum(bool(passes(v)) for v in programs.values())
                print(version, 'whole-program', layout, passed, '/', len(programs))
                failures.extend(layout+'/'+k for k,v in programs.items() if not passes(v))
        general = [v for k,v in data.items() if k.startswith('general/')]
        for mode in ('observed','static'):
            print(version, mode, 'replayed', sum(bool(v[mode].get('match') and v[mode].get('syntax')) for v in general),
                  'generated', sum(bool(v[mode]['code']) for v in general))
        for field in ('mapped','sites'):
            print(version,field,[sum(v[field][i] for v in general) for i in (0,1)])
        print('Median JS ms',round(median(v['ms'] for v in general),3))
    assert all(data[k]['parts'] for k in ('display/error','legacy/opaque'))
    assert data['display/short']['expanded'] > 3 * data['display/short']['detailLines']
    assert 'unknown_table' not in data['display/objects']['detail']
    assert '6 recorded writes' in data['display/objects2']['clean']
    assert 'unknown_object' not in data['display/objects2']['detail']
    assert data['general/scope-branch']['merges'] and data['general/scope-branch']['returnPaths']
    assert all(v['vm'] for k,v in data.items() if k.startswith(('machine/', 'other-vm/')))
    if len(versions)>1:
        old = read('before')
        comparison_page(old, data)
        assert all(passes(data[k]) for k,v in old.items() if passes(v))
        assert all(old[k].get('trace')==v.get('trace') for k,v in data.items())
    if failures:
        raise SystemExit('Review '+', '.join(failures))


if __name__=='__main__':
    DIR.mkdir(parents=True,exist_ok=True)
    action = sys.argv[1] if len(sys.argv)>1 else ''
    if action in ('capture','replay'):
        worker(action, sys.argv[2:])
    elif action=='context':
        context(sys.argv[2])
    else:
        compare()
