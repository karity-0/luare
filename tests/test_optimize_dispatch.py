import json
import sys
import unittest

from logger import isolated
from tools.optimize_dispatch import optimize


class DispatchTests(unittest.TestCase):
    loop = (b'while true do local op=ops[p]; if op<2 then sum+=1 '
            b'elseif op==2 then sum+=2 else break end p=p+1 end')
    counts = [0, 100] + [0] * 254

    def branch(self, data, profile):
        return optimize(data, {str(data.index(b'if ')): profile})

    def test_promotion_and_fallback(self):
        data = b'local op=read() if op<(0x11-14) then a() else b() end'
        out, plan = self.branch(data, self.counts)
        self.assertEqual(plan[0]['cases'], 1)
        self.assertIn(b'if op==1 then a() else if op<', out)
        self.assertIn(data[data.index(b'if '):], out)

    def test_reject_unsafe_tests(self):
        for data in (b'if global<4 then f() end', b'local x=1 if x<side() then f() end',
                     b'local x=1 if x<4 then local function f() end f() end'):
            self.assertEqual(self.branch(data, self.counts), (data, []))

    def test_period_checks_each_selector(self):
        out, plan = self.branch(self.loop, {'period': [1, 2, 1]})
        self.assertEqual(plan[0]['period'], 3)
        self.assertIn(b'if op~=2 then break end do sum+=2', out)
        self.assertEqual(out.count(b'ops[p]'), 3)
        self.assertIn(b'until true; if op<2', out)

    def test_no_transfer_or_dynamic_step(self):
        for data in (self.loop, self.loop.replace(b'p=p+1', b'p=next()')):
            profile = {'period': [3, 1, 2] if data == self.loop else [1, 1, 2]}
            self.assertEqual(self.branch(data, profile), (data, []))

    def test_guarded_capture(self):
        data = b'local n=read() local function f() repeat print(n) until done end'
        out, _ = optimize(data, {str(data.index(b'repeat')): {'n': 4}})
        self.assertIn(b'if n==4 then local n=4 repeat', out)
        self.assertIn(b'else repeat print(n) until done', out)

    def test_closure_update_and_shadowing(self):
        for extra in (b'local function bump() n+=1 end ', b'local n=7 ', b'n=9 '):
            data = b'local n=read() ' + extra + b'while ok do print(n) end'
            self.assertEqual(optimize(data, {str(data.index(b'while')): {'n': 4}}), (data, []))

    def test_invalid_profile(self):
        for profile in ([2], {'period': [0, True, 3]}, {'period': [4] * 129}):
            with self.assertRaises(ValueError):
                self.branch(self.loop, profile)
        with self.assertRaises(ValueError):
            optimize(self.loop, {'0': {'n': 0}})

    @unittest.skipUnless(sys.platform == 'linux' and (isolated.ROOT/'.build/logger-linux').is_file(),
                         'requires the isolated Luau worker')
    def test_miss_preserves_side_effects(self):
        isolated.verify('logger-linux')
        data = (b'local p,sum,reads=1,0,0 local a={1,1,2,1,2,1,1,3} '
                b'local ops=setmetatable({}, {__index=function(t,k) reads+=1 return a[k] end}) '
                + self.loop + b' assert(reads==8 and sum==9) print(reads,sum)')
        out, plan = self.branch(data, {'period': [1, 2, 1]})
        self.assertTrue(plan)
        results = []
        for source in (data, out):
            rc, raw = isolated.capture(source, local_source=True, optimize=True)
            self.assertEqual(rc, 0)
            results.append([r['code'] for r in map(json.loads, raw.splitlines()) if r['event']=='output'])
        self.assertEqual(results[0], results[1])
