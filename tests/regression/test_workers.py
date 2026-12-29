"""Linux only. These checks call verified isolated workers on authored snippets."""
import json
import sys
import unittest
from pathlib import Path
from logger import isolated


@unittest.skipUnless(sys.platform=='linux' and (isolated.ROOT/'.build/logger-linux').exists(),'requires Linux worker build')
class WorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for worker in ('logger-linux','logger53-linux'):
            isolated.verify(worker)

    def capture(self,code,**opts):
        rc,raw = isolated.capture(code.encode(),**opts)
        self.assertEqual(rc,0,raw[-300:])
        return list(map(json.loads,raw.splitlines()))

    def test_summary_and_clean_coverage_are_separate(self):
        src=b'local x=... if x then return 1 else return 2 end'
        for clean in (False,True):
            rc,raw=isolated.collect(src,'logger-linux',clean=clean,replay_seed=7)
            self.assertEqual(rc,0)
            end=json.loads(raw.splitlines()[-1])
            self.assertEqual('static_ir' in end,not clean)
            self.assertEqual(end['code'],'return 2')

    def test_comparison_sample(self):
        source='local n=0 for i=1,100 do if i%2==0 then n=n+1 end end return n,nil,3.5'
        rows=self.capture(source,binary='logger53-linux')
        self.assertEqual(sum(r['event']=='condition' for r in rows),8)
        tail=rows[-1]
        self.assertEqual(tail['comparison_total'],100)
        self.assertEqual(tail['comparison_sites'][0][-3:],[50,50,0])
        self.assertEqual(tail['return_types'],['integer','nil','float'])
        rows=self.capture(source)
        self.assertTrue(any(r['event']=='condition_limit' for r in rows))
        self.assertTrue(any(r['event']=='branch_summary' and r['jumps']==50 and r['passes']==50 for r in rows))

    def test_global_limit(self):
        src='local a=... local b=0\n'+('if a then b=b+1 end\n'*1100)+'return b'
        for binary,cap in [('logger-linux',768),('logger53-linux',1024)]:
            rows=self.capture(src,binary=binary)
            self.assertEqual(sum(r['event']=='condition' for r in rows),cap)
            self.assertTrue(any(r['event']=='condition_limit' for r in rows))
            if binary=='logger53-linux':
                self.assertEqual(rows[-1]['comparison_total'],1100)
                self.assertEqual(rows[-1]['comparison_unindexed']+sum(sum(s[-3:]) for s in rows[-1]['comparison_sites']),1100)

    def test_profile_exploration(self):
        source=b'if game.PlaceId == 920587237 then print("inside") else print("outside") end'
        rc,raw=isolated.explore(source)
        self.assertEqual(rc,0)
        rows=list(map(json.loads,raw.splitlines()))
        self.assertEqual([r["code"] for r in rows if r["event"]=="output"],['print("outside")'])
        result=rows[-1]["exploration"]
        self.assertTrue(result["added"])
        self.assertLessEqual(len(result["attempts"]),7)
        primary=result["primary"]
        self.assertEqual(primary["profile"]["PlaceId"],0)
        self.assertEqual(primary["conditions"][0]["result"],False)
        trial=result["attempts"][0]
        self.assertEqual(trial["profile"]["PlaceId"],920587237)
        self.assertEqual(trial["seed"],rows[0]["replay_seed"])
        self.assertEqual(trial["conditions"][0]["result"],True)
        self.assertEqual(trial["conditions"][0]["predicate"],"game.PlaceId == 920587237")
        self.assertEqual(result["added"][0]["observations"]["outputs"],['print("inside")'])

    def test_profile_preserves_other_inputs(self):
        source=b'if 1234==game.GameId and game.Players.LocalPlayer.Name=="Alice" then print(game.JobId) end'
        rc,raw=isolated.explore(source,profile={"JobId":"original","PlaceId":987})
        self.assertEqual(rc,0)
        result=json.loads(raw.splitlines()[-1])["exploration"]
        for t in result["attempts"]:
            self.assertEqual(t["profile"]["PlaceId"],987)
            self.assertEqual(t["profile"]["JobId"],"original")
        self.assertTrue(any(r["observations"]["outputs"]==['print("original")'] for r in result["added"]))

    def test_nested_profile_exploration(self):
        rc,raw=isolated.explore(b'local p=game.Players.LocalPlayer; local id=p.UserId; if id>123 then if game.JobId=="blue" then print(p.Name) end end')
        result=json.loads(raw.splitlines()[-1])["exploration"]
        self.assertEqual(rc,0)
        self.assertTrue(any(t["profile"]["UserId"]>123 and t["profile"]["JobId"]=="blue"
                            for t in result["attempts"]))
        self.assertTrue(any(r["observations"]["outputs"]==['print("Player")'] for r in result["added"]))

    def test_unrelated_inputs_do_not_change_profile(self):
        rc,raw=isolated.explore(b'local x=game.PlaceId+2 if x==22 then print("bad") end')
        rows=list(map(json.loads,raw.splitlines()))
        self.assertEqual(rc,0)
        self.assertFalse(any(t.get("profile",{}).get("PlaceId") for t in rows[-1]["exploration"]["attempts"]))

    def test_reruns(self):
        _,data=isolated.explore(b'local a=... if a then print(1) else print(1) end')
        result=json.loads(data.splitlines()[-1])['exploration']
        self.assertTrue(any('destination' in t['changes'] for t in result['attempts']))
        self.assertEqual(len(result['added']),sum(t['reason']=='retained' for t in result['attempts']))
        self.assertLessEqual(len(result['attempts']),7)

    def test_syntax_failure_keeps_terminal(self):
        for binary in ('logger-linux','logger53-linux'):
            rc,raw=isolated.capture(b'local = syntax',binary=binary)
            self.assertNotEqual(rc,0)
            self.assertIn(json.loads(raw.splitlines()[-1])['event'],('error','compile_error','syntax'))

    def test_arity_and_unknown(self):
        for text,types in [('return',[]),('return nil',['nil']),('return 3,nil,4.5',['integer','nil','float'])]:
            tail=self.capture(text,binary='logger53-linux')[-1]
            self.assertEqual(tail['return_count'],len(types))
            self.assertEqual(tail['return_types'],types)
        src="""local a=setmetatable({},{__lt=function() error('stop') end})
        pcall(function() return a<a end)"""
        row=self.capture(src,binary='logger53-linux')[-1]
        self.assertEqual(row['comparison_sites'][0][-1],1)

    def test_trace_ir_word_limit(self):
        rows=self.capture('local a=...\n'+('a=a+1\n'*8500)+'print(a)',probe_arg='0',static_plan=True)
        self.assertNotIn('trace_ir',rows[-1])
        self.assertTrue(any(r['event']=='output' and r['code']=='print(8500)' for r in rows))

        window=rows[-1]['ir_windows']
        self.assertTrue(window['partial'])
        self.assertLessEqual(len(window['pages']),48)
        self.assertGreater(window['evictions'],0)
        archive=rows[-1]['ir_index']
        self.assertEqual(archive['words'],window['pages'][0]['words'])
        self.assertGreater(archive['sites'],17000)
        self.assertLess(len(archive['code']),archive['sites'])
        self.assertTrue(archive['visits'])
        visited=isolated.indexed_visits(archive)
        self.assertGreater(visited.bit_count(),17000)
        summary,_=isolated.observations(rows)
        self.assertEqual(summary['sites'],visited.bit_count())
        self.assertNotIn('partial instruction coverage',summary['missing'])
        self.assertIn('CALL',[x[4] for p in window['pages'] for x in p['ops'] if x[2]])

    def test_window_retention(self):
        src=('local a=0\n'+'a=a+1\n'*2200+'print("marker")\n'+'a=a+1\n'*1000+
             'for i=1,150 do a+=i end\n'+'a=a+1\n'*4400+'print(a)')
        rows=self.capture(src,static_plan=True)
        self.assertEqual([r['code'] for r in rows if r['event']=='output'],['print("marker")','print(18925)'])
        pages=rows[-1]['ir_windows']['pages']
        ops=[x for p in pages for x in p['ops']]
        self.assertGreaterEqual(sum(x[4]=='CALL' and x[2]>0 for x in ops),2)
        self.assertTrue(any(x[2]==150 and x[4]=='ADD' for x in ops))

    def test_ir_program_size_independent_of_source(self):
        rc,raw=isolated.collect(b'--'+b'x'*40000+b'\nreturn 123','logger-linux',replay_seed=7)
        self.assertEqual(rc,0)
        tail=json.loads(raw.splitlines()[-1])
        self.assertIn('static_ir',tail)
        src='local t={}\n'+''.join(f't[{i}]=function(x) return x*3+2 end\n' for i in range(1,165))
        rows=self.capture(src+'print(t[164](5))',static_plan=True)
        w=rows[-1]['ir_windows']
        self.assertGreaterEqual(w['root'],128)
        self.assertEqual(rows[-1]['ir_index']['functions'],165)
        self.assertTrue(any(p['proto']!=w['root'] and p['params']==1 for p in w['pages']))
        self.assertTrue(any(r['event']=='output' and r['code']=='print(17)' for r in rows))

    def test_summary_saturation_keeps_terminal_ir(self):
        src='local a=0\n'+'a=a+1\n'*17000+'if a>1 then print(a) end'
        rows=self.capture(src,static_plan=True)
        tail=rows[-1]
        self.assertEqual(tail['event'],'return')
        self.assertTrue(tail['summary_partial'])
        self.assertGreater(tail['summary_skipped'],0)
        self.assertLessEqual(sum(r['event'].endswith('_summary') for r in rows),16000)
        self.assertTrue(any(r['event']=='output' and r['code']=='print(17000)' for r in rows))
        ops=[x for p in tail['ir_windows']['pages'] for x in p['ops']]
        self.assertTrue(any(x[4]=='CALL' and x[2] for x in ops))

    def test_nested_window_keeps_parent(self):
        src=('local f=assert(loadstring("local x=0\\n"..string.rep("x+=1\\n",4500)..'
             '"return x")) print(f())')
        rows=self.capture(src,static_plan=True,local_source=True)
        w=rows[-1]['ir_windows']
        self.assertTrue(any(r['event']=='output' and r['code']=='print(4500)' for r in rows))
        self.assertEqual(rows[-1]['ir_index']['functions'],2)
        self.assertTrue(any(p['proto']>w['root'] for p in w['pages']))
        self.assertTrue(any(p['proto']==w['root'] for p in w['pages']))

    def test_large_operand_fallback(self):
        src='local t={}\n'+''.join(f't[{i}]="{"q"*1150}{i}"\n' for i in range(1,350))+'print(#t)'
        rows=self.capture(src,static_plan=True)
        w=rows[-1]['ir_windows']
        self.assertGreater(w['omitted'],0)
        self.assertTrue(any(x[4]=='LOADK' and x[10] is None for p in w['pages'] for x in p['ops']))
        self.assertTrue(any(r['event']=='output' and r['code']=='print(349)' for r in rows))

    def test_windowed_exploration(self):
        src=b'local n=... if n then print(1) else print(2) end\n'+b'local a=0\n'+b'a=a+1\n'*4200
        rc,raw=isolated.explore(src)
        self.assertEqual(rc,0)
        tail=json.loads(raw.splitlines()[-1])
        self.assertIn('ir_windows',tail)
        extra=tail['exploration']
        self.assertFalse(extra['static_sites_covered'])
        self.assertTrue(any(t.get('sites',0)>0 for t in extra['attempts']))
        self.assertTrue(any('ir_windows' in t for t in extra['added']))
        self.assertTrue(any('index_coverage' in t for t in extra['added']))
        self.assertTrue(all('ir_index' not in t for t in extra['added']))
        primary=isolated.indexed_visits(tail['ir_index'])
        for trial in extra['added']:
            capture={**tail['ir_index'],**trial['index_coverage']}
            self.assertTrue(isolated.same_index(capture,tail['ir_index']))
            diff=isolated.indexed_visits(capture)&~primary
            self.assertEqual(diff.bit_count(),extra['attempts'][trial['trial']-1]['sites'])
            primary|=diff
        self.assertFalse(list(isolated.visited_ir({'prior_windows':tail['ir_windows']})))

    def test_ir_interrupted(self):
        src=b'local a=0\n'+b'a=a+1\n'*8500+b'error("end",0)'
        for limit,expected in [(1000,'limit'),(500000,'error')]:
            rc,raw=isolated.capture(src,static_plan=True,limit=limit)
            tail=json.loads(raw.splitlines()[-1])
            self.assertEqual(tail['event'],expected)
            self.assertGreater(tail['ir_index']['sites'],17000)
            earlier=isolated.attach_vm_evidence(b'{"event":"start"}\n{"event":"return"}\n',raw)
            retry=json.loads(earlier.splitlines()[-1])
            self.assertEqual(retry['prior_index'],tail['ir_index'])
            self.assertNotIn('ir_index',retry)
            self.assertGreater(sum(x[2] for p in tail['ir_windows']['pages'] for x in p['ops']),0)

    def test_effects_and_compact(self):
        for kw in (dict(effects_only=True),dict(compact=True,effects_only=True,optimize=True)):
            rows=self.capture('local a=... if a then print(1) else print(2) end',**kw)
            self.assertTrue(rows[0]['effects_only'])
            self.assertFalse(any(r['event']=='condition' for r in rows))
            self.assertTrue(any(r['event']=='output' for r in rows))
