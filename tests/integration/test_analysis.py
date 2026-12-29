"""No user script is executed by the session reader."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import analysis_context as ac


class ContextTests(unittest.TestCase):
    def test_dense_source_and_bounded_parser(self):
        from luau_syntax import parse_luau
        source = ('\ufeff-- 주석\r\nreturn(function(x) local s=[=[if x then end]=] '
                  + ' '.join(f'if x<{i} then x+=1 end' for i in range(250))
                  + ' return x end)(4)').encode()
        ctx = ac.snapshot(source)
        tests = [s for s in ctx['statements'] if s['kind']=='if']
        self.assertEqual(len(tests), 250)
        self.assertEqual(len(ctx['functions']), 1)
        for i, s in enumerate(tests):
            self.assertEqual(s['line'], 2)
            self.assertEqual(s['function'], ctx['functions'][0]['id'])
            self.assertEqual(source[slice(*s['conditions'][0]['bytes'])], f'x<{i}'.encode())
        self.assertIsNone(parse_luau(source, timeout=0))

    def test_luau_expression_edges(self):
        data = 'local tag="한"; local y=if x>0 then x*3 else nil\r\nreturn y'.encode()
        context = ac.snapshot(data)
        _, test, yes, no, ret = context['statements']
        edges = {(e['from'], e['to'], e['label']) for e in context['edges']}
        self.assertIn((test['id'], yes['id'], 'true'), edges)
        self.assertIn((test['id'], no['id'], 'false'), edges)
        for arm in (yes, no):
            self.assertIn((arm['id'], ret['id'], 'next'), edges)
        lo, hi = test['conditions'][0]['bytes']
        self.assertEqual(data[lo:hi], b'x>0')
        self.assertEqual(test['column'], len('local tag="한"; '.encode()))

    def test_compact_function_owner(self):
        data = b'local function f(n) return n+1 end return f(4)'
        ctx = ac.snapshot(data)
        returns = [m for s in ctx['statements'] for m in s.get('members', [])
                   if m['kind']=='return_statement']
        self.assertEqual([m['owner'] for m in returns], [ctx['statements'][0]['id'], None])
        self.assertEqual([data[slice(*m['bytes'])] for m in returns], [b'return n+1', b'return f(4)'])

    def test_versions_and_byte_ranges(self):
        data = 'local s="한"; print(s); print(s)\r\nlocal function f(a)\r\n if a then\r\n  print(a)\r\n end\r\nend'.encode()
        c = ac.snapshot(data)
        self.assertEqual(c['source']['raw'], hashlib.sha256(data).hexdigest())
        self.assertNotEqual(c['source']['hash'],c['source']['raw'])
        parts = c['statements']
        self.assertEqual(len({s['id'] for s in parts}),len(parts))
        for part in parts[:3]:
            start,end = part['bytes']
            self.assertEqual(data[start:end].decode(),part['text'])
        self.assertNotEqual(parts[1]['bytes'],parts[2]['bytes'])
        self.assertIn('f', {f['name'] for f in c['functions']})
        self.assertTrue(any(e['label']=='true' for e in c['edges']))

    def test_versions_do_not_guess(self):
        context = ac.snapshot(b'print(1)\nprint(1)\nreturn 2')
        mapping = ac.transformation(context,'  print(1)\nreturn 2','formatted')
        self.assertIsNone(mapping['locations'][0])
        self.assertEqual(mapping['locations'][1],context['statements'][-1]['id'])
        self.assertNotEqual(mapping['hash'],context['source']['hash'])
        self.assertEqual(ac.transformation(context,'return 3','plugin')['locations'],[None])

    def test_reader_recovers_prefix_and_reports_corruption(self):
        rows = ac.read_stream(b'{"event":"start","line":-1,"code":""}\n{"event":')
        self.assertEqual(rows[0]['event'],'start')
        self.assertEqual(rows[-1]['event'],'limit')
        self.assertIn('truncated',rows[-1]['reason'])
        with self.assertRaises(ValueError):
            ac.read_stream(b'xx',limit=1)
        with self.assertRaises(ValueError):
            ac.read_stream(b'{}\n')
        with self.assertRaises(ValueError):
            ac.read_stream(b'{"event":"output","line":1,"code":"hi"}\ninvalid\n{}\n')

    def test_cli_saved_report(self):
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("Node is required for the saved report reader")
        src=ac.snapshot(b"return 2")
        start=dict(event="start",code="",line=-1,source_sha256=src['source']['hash'])
        end=dict(event="return",line=-1,code="return 2")
        result=subprocess.run(["node","tools/analyze.cjs"],input=json.dumps(dict(context=src,reports=[[start,end]])),
                              text=True,capture_output=True,check=True,timeout=15,cwd=Path(__file__).resolve().parents[2])
        run=json.loads(result.stdout)['runs'][0]
        self.assertEqual(run['status'],'return')
        self.assertEqual(run['stages']['behavior'],'not tested')
        self.assertTrue(run['linked'])

    def test_snapshot_no_execution(self):
        with tempfile.TemporaryDirectory() as path:
            path = Path(path)
            src = path/'input.lua'
            src.write_text("error('must not run')")
            report = path/'a.jsonl'
            report.write_text('{"event":"start","line":-1,"code":"","source_sha256":"'+'0'*64+'"}\n')
            bundle = ac.bundle(src,[report])
            self.assertEqual(bundle['reports'][0][0]['source_sha256'],'0'*64)
            self.assertNotEqual(bundle['context']['source']['hash'],'0'*64)
            self.assertEqual(set(path.iterdir()),{src,report})
