import json
import sys
import unittest

from logger import isolated
from tools.compact_locals import compact


class CompactLocalsTests(unittest.TestCase):
    padding = b'local _=0;\n' * 201

    def test_scope_recovery_bridges_rhs_and_shadowed_names(self):
        src = b'local x=7;\n' + b'local _=x;\n' * 79 + b'local x=x+1;\n' + b'local _=x;\n' * 130 + b'return x'
        notes = {}
        out, counts = compact(src, diagnostics=notes, preserve=True)
        self.assertEqual(counts, [(211, 2)])
        self.assertEqual(notes['scopeGroups'], 3)
        self.assertEqual(out.count(b'\n'), src.count(b'\n'))
        self.assertEqual(out.count(b'local _=x;'), 209)
        self.assertIn(b'__slot1=x end do local x=__slot1; local x=x+1;', out)
        self.assertTrue(out.rstrip().endswith(b'return x end'))
        with self.assertRaises(ValueError):
            compact(src.replace(b'return x', b'return function() return x end'), preserve=True)

    def test_comment_only_arms(self):
        notes={}
        compact(b'do '+self.padding+b'end\nif a then --one\nelseif b then --two\nelse --three\nend\n'
                b'if a then --body\n print(42) end\nif a --condition\n then end',diagnostics=notes)
        self.assertEqual(notes,{'commentOnlyBranches':3})

    def test_bindings_and_non_variable_names(self):
        source = (self.padding + b'local x = 3; local x,y = x, x+1; '
                  b'local t = {x=x,[y]=y}; t:x(t.x); print("x",x,y) -- x')
        result, counts = compact(source)
        self.assertEqual(counts, [(205, 3)])
        self.assertEqual(source.count(b'\n'), result.count(b'\n'))
        self.assertIn(b'__slot2,__slot3 = __slot1, __slot1+1', result)
        self.assertIn(b'{x=__slot2,[__slot3]=__slot3}', result)
        self.assertIn(b'__slot1:x(__slot1.x)', result)
        self.assertTrue(result.endswith(b'print("x",__slot2,__slot3) -- x'))

    def test_independent_blocks_and_outer_reads(self):
        body = b'do ' + b'local x,y=pair(); ' * 101 + b'print(x,y,__slot1) end;'
        result, counts = compact(body * 2)
        self.assertEqual(counts, [(202, 2), (202, 2)])
        self.assertEqual(result.count(b'local '), 2)
        self.assertEqual(result.count(b',__slot1) end;'), 2)

    def test_existing_separators_do_not_create_empty_statements(self):
        source = (b'local x=0; -- keep\n' + b'local x=x+1;\n' * 200 +
                  b'local y=math.floor(x)local z=y+1 return z')
        copy, counts = compact(source)
        self.assertEqual(counts, [(203, 2)])
        self.assertEqual(source.count(b'\n'), copy.count(b'\n'))
        self.assertIn(b'-- keep\n', copy)
        self.assertEqual(copy.count(b';'), source.count(b';') + 1)
        self.assertNotRegex(copy, rb';\s*;')

    def test_reports_only_line_of_direct_trailing_error(self):
        for tail in (b'error"private"; -- end', b'error("private",2)', b'error[[private]];'):
            notes = {}
            compact(b'do\n' + self.padding + tail + b'\nend', diagnostics=notes)
            self.assertEqual(notes, {'trailingErrorLine': 203})
        for tail in (b'-- error"private"', b'error(message)', b't.error("private")',
                     b'error("private"); print(1)', b'print("error")'):
            notes = {}
            compact(self.padding + tail, diagnostics=notes)
            self.assertEqual(notes, {})

    @unittest.skipUnless(sys.platform == 'linux' and (isolated.ROOT/'.build/logger-linux').is_file(),
                         'requires the isolated Luau worker')
    def test_semicolon_terminated_replay_compiles_in_luau(self):
        isolated.verify('logger-linux')
        source = b'local x=0;\n' + b'local x=x+1; -- next\n' * 220 + b'return x'
        copy, _ = compact(source)
        for optimize in (False, True):
            rc, raw = isolated.capture(copy, optimize=optimize)
            rows = list(map(json.loads, raw.splitlines()))
            self.assertEqual(rc, 0)
            self.assertEqual(rows[0]['isolation'], 'linux-seccomp-v1')
            self.assertEqual(rows[-1]['event'], 'return')
            self.assertEqual(rows[-1]['code'], 'return 220')

    def test_refuses_unsupported_scopes_and_excess_pressure(self):
        for source in (b'local x=1', b'local x=(;', self.padding+b'local x',
                       self.padding+b'local _ENV={}', self.padding+b'local f=function() return _ end',
                       self.padding+b'::loop:: goto loop', b'repeat '+self.padding+b'until _',
                       b'local '+b','.join([b'x']*201)+b'= f()'):
            with self.assertRaises(ValueError):
                compact(source)

    @unittest.skipUnless(sys.platform == 'linux' and (isolated.ROOT/'.build/logger53-linux').is_file(),
                         'requires the isolated Lua 5.3 worker')
    def test_diagnostic_copy_never_executes(self):
        isolated.verify('logger53-linux')
        code,stats=compact(self.padding+b'print("must not run"); error("unexpected execution")')
        self.assertEqual(stats,[(201,1)])
        rc,buf=isolated.capture(code,binary='logger53-linux',compile_only=True)
        rows=list(map(json.loads,buf.splitlines()))
        self.assertEqual(rc,0)
        self.assertEqual([x['event'] for x in rows],['start','check'])
        self.assertTrue(rows[0]['compile_only'])
        self.assertIn('lua53_ir',rows[-1])
        rc,buf=isolated.capture(b'local =',binary='logger53-linux',compile_only=True)
        self.assertEqual(rc,1)
        self.assertEqual(json.loads(buf.splitlines()[-1])['event'],'error')
        with self.assertRaises(ValueError):
            isolated.capture(code,compile_only=True)

    @unittest.skipUnless(sys.platform == 'linux' and (isolated.ROOT/'.build/logger53-linux').is_file(),
                         'requires the isolated Lua 5.3 worker')
    def test_replay_recycled_slots(self):
        isolated.verify('logger53-linux')

        def run(data):
            rc, buf = isolated.capture(data, binary='logger53-linux')
            rows = list(map(json.loads, buf.splitlines()))
            self.assertEqual(rows[0]['isolation'], 'linux-seccomp-v1')
            return rc, [r['code'] for r in rows if r['event'] in ('output', 'return', 'error')]

        head = b'local function pair(x) return x+1,x end; for i=1,3 do local x=i;'
        body = b'local x,y=pair(x); assert(y+1==x); '
        tail = b'print(x,y) end'
        source = head + body * 150 + tail
        self.assertIn('too many local variables', run(source)[1][-1])
        copy, stats = compact(source)
        self.assertEqual(stats, [(301, 3)])
        expected = run(b'for i=1,3 do print(i+150,i+149) end')
        self.assertEqual(expected[0], 0)
        self.assertEqual(len(expected[1]), 4)
        self.assertEqual(run(copy), expected)
