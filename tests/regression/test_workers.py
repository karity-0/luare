"""Linux only. These checks call verified isolated workers on authored snippets."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from logger import isolated
from unittest.mock import patch


class RetryEvidenceTests(unittest.TestCase):
    def test_clean_is_only_an_output_projection(self):
        rows=[dict(event='start',replay_seed=7),dict(event='call',code='observed'),
              dict(event='return',code='return 1',static_ir={'root':0},trace_ir={'root':0})]
        raw=b''.join(json.dumps(r,separators=(',',':')).encode()+b'\n' for r in rows)
        with patch.object(isolated,'capture',return_value=(0,raw)) as capture:
            full,clean=[isolated.collect(b'return 1','logger-linux',clean=mode,replay_seed=7)[1]
                        for mode in (False,True)]
            self.assertEqual(capture.call_count,2)
            self.assertEqual(*capture.call_args_list)
        self.assertEqual(full,raw)
        del rows[-1]['static_ir']
        self.assertEqual(list(map(json.loads,clean.splitlines())),rows)

    def test_summary_separates_terminal_and_load_evidence(self):
        rows=[dict(event='start'),dict(event='source_load',compiled=True),
              dict(event='source_load',compiled=False),dict(event='blocked',operation='load'),
              dict(event='task_error',thread=2,code='child failed'),
              dict(event='limit',code='CPU budget')]
        result=isolated.summarize(3,b'\n'.join(json.dumps(x).encode() for x in rows))
        self.assertEqual((result['status'],result['reason'],result['background_errors']),('limit','CPU budget',1))
        self.assertEqual((result['terminal'],result['outcome']),('limit','dynamic_load'))
        self.assertEqual([result[k] for k in ('compiled_loads','failed_loads','blocked_loads','loads')],[1]*4)

    def test_wait_summary_matches_thread_and_keeps_timer_reason(self):
        rows=[dict(event='task_pending',task_thread=n,code='wait '+str(n)) for n in (1,2)]
        for reason in ('','event budget'):
            tail=dict(event='suspended',thread=1,reason=reason,code='waiting')
            result=isolated.summarize(1,b'\n'.join(json.dumps(x).encode() for x in rows+[tail]))
            self.assertEqual(result['waiting_for'],'wait 1')
            self.assertEqual(result['reason'],reason or 'wait 1')

    def test_index_without_windows_survives_retry(self):
        def encode(*rows):
            return b''.join(json.dumps(row).encode()+b'\n' for row in rows)
        header=dict(event='start',isolation='linux-seccomp-v1',optimization=0)
        original=encode(header,dict(event='limit',reason='CPU budget',ir_index={'root':4},
                                    dynamic_trace={'visited':100}))
        fast=encode(dict(header,optimization=1,effects_only=True),
                    dict(event='return',code='-- finished',dynamic_trace={'visited':75}))
        with patch.object(isolated,'capture',return_value=(0,fast)):
            rc,raw=isolated.retry_effects(b'',3,original,0)
        self.assertEqual(rc,0)
        result=json.loads(raw.splitlines()[-1])
        self.assertEqual(result['prior_index'],{'root':4})
        self.assertEqual(result['prior_optimization'],0)
        self.assertNotIn('ir_index',result)
        self.assertEqual(result['dynamic_trace'],{'visited':75})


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

    def test_shared_presentation_and_retry_failure(self):
        src=b'local n=0 for i=1,5000 do n+=i end local t={} t.absent()'
        for limit in (100,50000):
            results=[]
            with patch.object(isolated,'INITIAL_STEPS',limit):
                for clean in (False,True):
                    rc,raw=isolated.collect(src,'logger-linux',clean=clean,replay_seed=7,replay_epoch_ms=1000)
                    d=isolated.summarize(rc,raw)
                    self.assertEqual(d['status'],'error')
                    self.assertIn('nil',d['reason'])
                    if limit==100:
                        self.assertIn('nil',d['retries']['compact_retry']['reason'])
                        self.assertEqual(json.loads(raw.splitlines()[0])['optimization'],0)
                        self.assertEqual(json.loads(raw.splitlines()[-1])['failure_diagnosis']['category'],'nil callee')
                    results.append(d)
            self.assertEqual(*results)

    def test_retry_failure_cannot_replace_a_different_prefix(self):
        import time
        rc,first=isolated.capture(b'print(1) while true do end',limit=100,local_source=True)
        code,raw=isolated.clean_retry(b'print(2) local t={} t.missing()',rc,first,time.monotonic()+5)
        result=isolated.summarize(code,raw)
        self.assertEqual(result['status'],'limit')
        self.assertIn('instruction budget',result['reason'])
        for key in ('compact_retry','detail_retry'):
            self.assertIn('nil',result['retries'][key]['reason'])
        self.assertEqual([x['code'] for x in map(json.loads,raw.splitlines()) if x['event']=='output'],['print(1)'])

    def test_load_summary_and_missing_operand(self):
        src=b'assert(not loadstring("local =")) loadstring("print(1)")()'
        rc,raw=isolated.collect(src,'logger-linux')
        result=isolated.summarize(rc,raw)
        self.assertEqual((result['terminal'],result['compiled_loads'],result['failed_loads'],
                          result['blocked_loads']),('returned',1,1,0))
        for expr,category in ((b'v*2','nil arithmetic'),(b'v<=1','nil comparison')):
            rc,raw=isolated.collect(b'local t={} local v=t.key return '+expr,'logger-linux')
            self.assertEqual(rc,1)
            diagnosis=json.loads(raw.splitlines()[-1])['failure_diagnosis']
            self.assertEqual(diagnosis['category'],category)
            if category=='nil arithmetic':
                self.assertEqual(diagnosis['operand'],1)
                self.assertIn('producer',diagnosis)

    def test_late_detail_windows(self):
        src='local a=0 for i=1,100000 do a+=i end return a'
        for opts in ({},dict(optimize=True,effects_only=True,compact=True)):
            trace=self.capture(src,**opts)[-1]['detail_trace']
            self.assertTrue(trace['sampled'])
            self.assertLess(trace['covered'],trace['steps'])
            self.assertLessEqual(len(trace['ops']),5500)
            self.assertTrue(any(x[0]>=131072 for x in trace['ops']))

    def test_offline_profile_and_notification(self):
        self.capture('assert(identifyexecutor==nil)')
        self.capture('local name,kind=identifyexecutor() assert(name=="luaRE" and kind=="simulated")',
                     profile={'executor':'executor'})
        rows=self.capture('''
local s=game:GetService("StarterGui")
s:SetCore("SendNotification",{Title="Title",Text="Body"})
assert(not pcall(s.SetCore,s,"SendNotification",{}))
assert(not pcall(s.SetCore,s,"Unknown",{}))
assert(not pcall(s.GetCore,s,"SendNotification"))
local folder=Instance.new("Folder")
task.defer(function() local c=Instance.new("Folder") c.Name="child" c.Parent=folder end)
assert(folder:WaitForChild("child",math.huge).Name=="child")
''')
        self.assertTrue(any('simulated notification' in x.get('code','') for x in rows))

    def test_failure_operand_path(self):
        def failure(src):
            rc,raw=isolated.collect(src,'logger-linux',replay_seed=7,replay_epoch_ms=1700000000123)
            self.assertEqual(rc,1)
            result=json.loads(raw.splitlines()[-1])['failure_diagnosis']
            self.assertEqual(result.get('evidence'),'matched replay',result)
            return result
        r=failure(b'local obj={}\nlocal absent=obj.m\nreturn absent.K')
        self.assertEqual(r['category'],'nil receiver')
        root,read=r['chain'][:2]
        self.assertEqual((root['line'],read['line'],read['value'],read['args'][1]),(3,2,'nil','"m"'))
        self.assertEqual(r['producer'],read['id'])
        r=failure(b'local a=tonumber("3")\nlocal z=a-7\nlocal list={};list[4]=z\nreturn table.create(list[4])')
        self.assertTrue(r['indirect'])
        self.assertEqual(r['chain'][0]['op'],'table.create')
        producer=next(x for x in r['chain'] if x['id']==r['producer'])
        self.assertEqual((producer['op'],producer['args'],producer['value']),('-',['3','7'],'-4'))
        self.assertIn('tonumber',[x['op'] for x in r['chain']])

    def test_profile_difference_requires_linked_global(self):
        for code,expected in ((b'local f=getgenv return f().key','returned'),
                              (b'local f=identifyexecutor return f()','returned'),
                              (b'getgenv() error("later")','different failure'),
                              (b'local unused=getgenv local t={} return t.unknown()',None)):
            rc,raw=isolated.collect(code,'logger-linux',replay_seed=7,replay_epoch_ms=1000)
            rows=list(map(json.loads,raw.splitlines()))
            self.assertEqual((rc,rows[0]['profile']['executor'],rows[-1]['event']),(1,'plain','error'))
            env=rows[-1]['failure_diagnosis'].get('environment')
            self.assertEqual(env and env['outcome'],expected)

    def test_packed_copy_is_only_a_candidate(self):
        src=b"""
local buf = buffer.fromstring('B')
local dest = {}
local values = table.pack(buffer.readu8(buf,0))
table.move(values,1,1,5,dest)
return table.create(dest[5]-100)
"""
        rc,raw=isolated.collect(src,'logger-linux',replay_seed=1,replay_epoch_ms=1000)
        self.assertEqual(rc,1)
        diag=json.loads(raw.splitlines()[-1])['failure_diagnosis']
        by_id={x['id']:x for x in diag['chain']}
        self.assertEqual(by_id[diag['producer']]['value'],'-34')
        copied=next(x for x in diag['chain'] if x.get('possible_move'))
        self.assertEqual(by_id[copied['possible_move']]['op'],'table.move')
        self.assertTrue(any(x['op']=='buffer.readu8' and x['value']=='66' for x in diag['chain']))

    def test_failure_window_after_long_loop(self):
        import time
        src=b'local t={} for i=1,90000 do t[i%8]=i end local a=t.absent return a.K'
        rc,raw=isolated.capture(src,compact=True,optimize=True,effects_only=True,replay_seed=9)
        self.assertEqual(rc,1)
        result=isolated.diagnose_failure(src,'logger-linux',raw,time.monotonic()+8)
        tail=json.loads(result.splitlines()[-1])
        self.assertEqual(tail['failure_diagnosis']['chain'][1]['args'][1],'"absent"')
        self.assertEqual(tail['detail_trace'],json.loads(raw.splitlines()[-1])['detail_trace'])
        # A different input must never contribute a diagnostic to this trace.
        result=isolated.diagnose_failure(b'error("different")','logger-linux',raw,time.monotonic()+8)
        diag=json.loads(result.splitlines()[-1])['failure_diagnosis']
        self.assertEqual(diag['replay'],'replay diverged')
        self.assertEqual(diag['chain'],[])

    def test_studio_restricted_globals(self):
        rows=self.capture("""
            for name,fn in {getfenv=getfenv,setfenv=setfenv} do
                local ok,msg=pcall(fn,1,{})
                assert(not ok and msg=="The current thread cannot call '"..name.."' - the target uses APIs not available in the current sandbox")
            end
            local ok,msg=pcall(loadstring,"return 1")
            assert(not ok and msg=="loadstring() is not available")
            local thread=coroutine.create(function() return getfenv and getfenv(1) end)
            local success,err=coroutine.resume(thread)
            assert(not success and string.find(err,"cannot call 'getfenv'",1,true))
        """,studio_restricted_globals=True)
        self.assertTrue(rows[0]['studio_restricted_globals'])
        self.assertFalse(any(r['event']=='source_load' for r in rows))
        rows=self.capture('assert(type(getfenv())=="table")')
        self.assertNotIn('studio_restricted_globals',rows[0])
        for kwargs in ({'local_source':True},{'binary':'logger53-linux'}):
            with self.assertRaises(ValueError):
                isolated.capture(b'',studio_restricted_globals=True,**kwargs)

    def test_luau_reuses_only_dead_locals_after_exhaustion(self):
        body = ('local count=0 local function step() count+=1 return count end\n'
                'local first=step() local function saved() return first end\n'
                + 'local _=step()\n'*360 + 'return saved(),count')
        for optimize in (False,True):
            rows=self.capture(body,optimize=optimize)
            self.assertTrue(rows[0]['local_register_reuse'])
            self.assertEqual(rows[0]['optimization'],1)
            self.assertEqual(rows[-1]['code'],'return 1, 361')
        rows=self.capture('return assert(loadstring([=['+body+']=]))()',local_source=True)
        self.assertNotIn('local_register_reuse',rows[0])
        self.assertTrue(next(r for r in rows if r['event']=='source_load')['local_register_reuse'])
        self.assertEqual(rows[-1]['code'],'return 1, 361')
        names=','.join('x'+str(i) for i in range(205))
        rc,raw=isolated.capture(('local '+names+' = ... return '+names).encode())
        self.assertEqual(rc,1)
        self.assertEqual(json.loads(raw.splitlines()[-1])['event'],'error')

    def test_extracted_method_debug_names(self):
        self.capture("""
            local signal = game.Destroying
            local connect, wait = signal.Connect, signal.Wait
            local get = game.GetService
            assert(debug.info(connect,"n") == "Connect")
            assert(debug.info(wait,"n") == "Wait")
            assert(debug.info(get,"n") == "GetService")
            assert(get(game,"Workspace") == workspace)
        """)

    def test_coroutine_close_native_frame(self):
        rows=self.capture("""
            local ok,valid = xpcall(coroutine.close, function(err)
                return type(err) == "string" and debug.info(2,"f") == coroutine.close
                    and debug.info(3,"f") == xpcall
            end)
            assert(not ok and valid == true)
            local marker = {}
            local failed = coroutine.create(function() error(marker) end)
            assert(not coroutine.resume(failed))
            local closed,why = coroutine.close(failed)
            assert(not closed and why == marker)
            local pending = task.defer(function() error("cancelled task ran") end)
            assert(coroutine.close(pending))
        """)
        self.assertEqual(sum(row['event']=='task_cancel' for row in rows),1)

    def test_summary_and_clean_coverage_are_separate(self):
        src=b'local x=... if x then return 1 else return 2 end'
        for clean in (False,True):
            rc,raw=isolated.collect(src,'logger-linux',clean=clean,replay_seed=7)
            self.assertEqual(rc,0)
            end=json.loads(raw.splitlines()[-1])
            self.assertEqual('static_ir' in end,not clean)
            self.assertEqual(end['code'],'return 2')

    def test_legacy53_desktop_entrypoint(self):
        import subprocess
        cmd=[sys.executable,'-I',str(isolated.ROOT/'isolated.py'),'--legacy53-stdin']
        code=b'return assert(loadstring("return 42"))()'
        result=subprocess.run(cmd,input=code,capture_output=True,check=True,timeout=35)
        rows=list(map(json.loads,result.stdout.splitlines()))
        self.assertIs(rows[0]['legacy53'],True)
        self.assertIs(rows[0]['retain_chunks'],True)
        self.assertEqual(next(r for r in rows if r['event']=='source_load')['chunk_source'],'return 42')
        self.assertEqual(rows[0]['isolation'],'linux-seccomp-v1')
        self.assertIn(rows[0]['table_seed'],range(2**32))
        self.assertEqual(rows[-1]['event'],'return')
        for extra in ('--stdin','--lua53','--clean','--explore','--compile53-stdin'):
            result=subprocess.run([*cmd,extra],input=code,capture_output=True,timeout=5)
            self.assertNotEqual(result.returncode,0)
            self.assertFalse(result.stdout)

    def test_legacy53_chunk_retention(self):
        opts=dict(binary='logger53-linux',legacy53=True)
        code=r"""assert(loadstring('--'..string.rep('한',3000)..'\r\nreturn 1'))
            assert(loadstring(''))
            assert(loadstring('--'..string.rep('x',262143)))
            assert(not loadstring('return ('))"""
        def loads(**kw):
            return [r for r in self.capture(code,**opts,**kw) if r['event']=='source_load']
        self.assertTrue(all('chunk_source' not in r for r in loads()))
        first,empty,big,bad=loads(retain_legacy_chunks=True)
        self.assertEqual(first['chunk_source'],'--'+'한'*3000+'\r\nreturn 1')
        self.assertEqual(empty['chunk_source'],'')
        self.assertNotIn('chunk_source',big)
        self.assertNotIn('chunk_source',bad)
        self.assertFalse(bad['compiled'])
        with self.assertRaises(ValueError):
            isolated.capture(b'',binary='logger53-linux',retain_legacy_chunks=True)

    def test_lua53_legacy_guest_environments(self):
        opts=dict(binary='logger53-linux',legacy53=True)
        rows=self.capture("""
            assert(getfenv(0)==_G and getfenv()==_G and getfenv(print)==_G)
            assert(not pcall(setfenv,print,{}) and not pcall(setfenv,0,{}))
            local function left() return answer end
            local function right() return answer end
            local function constant() return 42 end
            local env={answer=9}
            assert(setfenv(left,env)==left and left()==9 and right()==nil)
            assert(getfenv(left)==env and getfenv(right)==_G)
            assert(setfenv(constant,env)==constant and getfenv(constant)==env)
            local meta=debug.getmetatable("")
            debug.setmetatable("", {__index={key=17}})
            assert(("").key==17)
            debug.setmetatable("",meta)
            assert(not pcall(debug.setmetatable,print,{}))
            local f=assert(loadstring("return _G,unpack({2,3})"))
            local g,a,b=f()
            assert(g==_G and a==2 and b==3)
            assert(setfenv(f,env)==f and not pcall(f))
            assert(loadstring("return _G")()==_G)
        """,**opts)
        self.assertTrue(rows[0]['legacy53'])
        self.assertEqual(sum(e['event']=='source_load' for e in rows),2)
        base=self.capture('assert(not getfenv and not setfenv and not debug.setmetatable and not loadstring("return 1"))',
                          binary='logger53-linux')
        self.assertNotIn('legacy53',base[0])
        self.assertTrue(any(e['event']=='blocked' for e in base))
        for invalid in ({},{'binary':'logger53-linux','compile_only':True},
                        {'binary':'logger53-linux','dump32':True}):
            with self.assertRaises(ValueError):
                isolated.capture(b'',legacy53=True,**invalid)

    def test_lua53_legacy_text_only_and_limits(self):
        opts=dict(binary='logger53-linux',legacy53=True)
        rows=self.capture("""
            local f=assert(loadstring("assert(not io and not package and not require and not os.execute and not debug.getregistry)"))
            f()
            assert(not loadstring(string.dump(f)))
            assert(not loadstring("return )"))
            assert(not load("return 1"))
        """,**opts)
        self.assertEqual([r['compiled'] for r in rows if r['event']=='source_load'],[True,False,False])
        for src in [b'coroutine.wrap(assert(loadstring("while true do end")))()',
                    b'for i=1,129 do loadstring("") end',
                    b'loadstring(string.rep(" ",524289))']:
            rc,data=isolated.capture(src,limit=20000,**opts)
            self.assertEqual(rc,3)
            self.assertEqual(json.loads(data.splitlines()[-1])['event'],'limit')

    def test_lua53_legacy_compare_complete_source(self):
        from tools.compare_legacy import compare
        import hashlib
        tail=b' '*9000+b'return 9'
        a=b'return assert(loadstring("'+tail+b'"))()'
        rows=self.capture(a.decode(),binary='logger53-linux',legacy53=True)
        chunk=next(r for r in rows if r['event']=='source_load')
        self.assertEqual(chunk['source_sha256'],hashlib.sha256(tail).hexdigest())
        self.assertLess(chunk['preview_bytes'],len(tail))
        self.assertTrue(compare(a,b'local x=0\n'+a)['match'])
        result=compare(a,a.replace(b'return 9',b'return 8'))
        self.assertFalse(result['sources_equal'])
        self.assertFalse(result['match'])
        self.assertFalse(compare(a,a.replace(b'return 9',b'return 9 '))['match'])
        for code in (b'error("x")',b'load("return 1")',b'return function() end',
                     b'return string.rep("x",600)'):
            self.assertFalse(compare(code,code)['match'])

    @unittest.skipUnless(shutil.which('node'),'requires Node.js for compiler plan recovery')
    def test_lua53_legacy_recover(self):
        from tools.compare_legacy import recover,compare
        src=b'local f=assert(loadstring("return unpack({40,2})")) local a,b=f() print(a+b) return a,b'
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/'result.lua'
            for bad in (b'local =',b'error("stop")',b'return function() end'):
                self.assertFalse(recover(bad,out)['saved'])
                self.assertFalse(out.exists())
            result=recover(src,out)
            self.assertTrue(result['saved'] and result['match'] and result['sources_equal'])
            generated=out.read_bytes()
            self.assertTrue(compare(src,generated)['match'])
            with self.assertRaises(FileExistsError):
                recover(b'return 10',out)
            self.assertEqual(out.read_bytes(),generated)

    def test_lua53_table_order_replay(self):
        from tools.compare_legacy import compare
        src='local t={} for k in pairs(math) do t[#t+1]=k end return table.concat(t,",")'
        builtin=dict(binary='logger53-linux')
        self.assertNotIn('table_seed',self.capture(src,**builtin)[0])
        orders=set()
        for seed in (0,7,31,2**32-1):
            first,again=[self.capture(src,table_seed=seed,**builtin) for _ in range(2)]
            self.assertEqual(first[0]['table_seed'],seed)
            self.assertEqual(first[-1]['code'],again[-1]['code'])
            orders.add(first[-1]['code'])
        self.assertGreater(len(orders),1)
        result=compare(src.encode(),src.encode())
        self.assertTrue(result['match'])
        self.assertEqual(compare(src.encode(),src.encode(),table_seed=result['table_seed']),result)
        self.assertFalse(compare(src.encode(),b'return "different"',table_seed=7)['match'])
        for bad in (False,-1,2**32,'7'):
            with self.assertRaises(ValueError):isolated.capture(b'',table_seed=bad,**builtin)
        with self.assertRaises(ValueError):isolated.capture(b'',table_seed=7)

    def test_lua53_large_compile_only_replay(self):
        literal='x'*4096
        code=('print("'+literal+'")\n')*800
        rows=self.capture(code,binary='logger53-linux',compile_only=True)
        self.assertEqual([r['event'] for r in rows],['start','check'])
        ir=rows[-1]['lua53_ir']
        self.assertIn('syntax',ir)
        self.assertLess(len(json.dumps(ir)),len(code)//10)
        self.assertEqual(len(ir['functions'][0][6]),2)
        omitted=self.capture('::unbound:: return 1',binary='logger53-linux',compile_only=True)
        self.assertNotIn('syntax',omitted[-1]['lua53_ir'])

    def test_lua53_compiler_plan(self):
        rows=self.capture('local v="a\\000b" local function f() return v end return f(),1.5,9223372036854775807',
                          binary='logger53-linux')
        plan=rows[-1]['lua53_ir']
        self.assertEqual(plan['version'],1)
        self.assertNotIn('syntax',plan)
        root,child=plan['functions']
        self.assertEqual(root[4],1)
        self.assertEqual([s[0] for s in plan['locals'][0]],['v','f'])
        self.assertEqual(plan['locals'][0][0][1:],[1,len(root[7])//2])
        self.assertEqual(child[5],[256])
        self.assertIn('s610062',root[6])
        self.assertIn('f1.5',root[6])
        self.assertIn('i9223372036854775807',root[6])
        for f in (root,child):
            self.assertEqual(len(f[7])%2,0)
            self.assertEqual(f[7][-2]&63,38)
        rc,data=isolated.capture(b'error("stop")',binary='logger53-linux')
        self.assertEqual(rc,1)
        self.assertIn('lua53_ir',json.loads(data.splitlines()[-1]))
        _,data=isolated.capture(b'return )',binary='logger53-linux')
        self.assertNotIn('lua53_ir',json.loads(data.splitlines()[-1]))

    def test_lua53_compiler_replay(self):
        src=('local function f(x)\n  return x+(2*3), "a\\000b"\nend\n'
             'local bytes=string.dump(f) return #bytes,f(1)')
        for small in (False,True):
            rows=self.capture(src,binary='logger53-linux',dump32=small)
            self.assertEqual(sum(r['event']=='dump' for r in rows),1)
            ir=rows[-1]['lua53_ir']
            hints=ir['syntax']
            self.assertGreater(hints['folded'],0)
            self.assertIn('i6',ir['functions'][1][6])
            self.assertTrue(all(type(t) is int for t in hints['layout']))
            self.assertIn(-1,hints['layout'])
            self.assertEqual(rows[-1]['return_types'],['integer','integer','string'])
        # Labels do not have a symbol or constant slot. No guessed names.
        tail=self.capture('::unbound:: return #string.dump(function() end)',binary='logger53-linux')[-1]
        self.assertNotIn('syntax',tail['lua53_ir'])
        self.assertEqual(tail['lua53_replay_omitted'],'unbound name')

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

    def test_replay_epoch_is_scoped_and_tracks_waits(self):
        script=b'local a=DateTime.now().UnixTimestampMillis task.wait(2) return a,DateTime.now().UnixTimestampMillis,os.time()'
        for epoch in (0,1700000000123):
            rc,raw=isolated.collect(script,'logger-linux',replay_epoch_ms=epoch,buttons=False)
            rows=list(map(json.loads,raw.splitlines()))
            self.assertEqual(rc,0)
            self.assertEqual(rows[0]['replay_epoch_ms'],epoch)
            self.assertEqual(rows[-1]['code'],f'return {epoch}, {epoch+2000}, {epoch//1000+2}')
        for invalid in (True, -1, 2**53, '123'):
            with self.assertRaises(ValueError):
                isolated.collect(script,'logger-linux',replay_epoch_ms=invalid)
        self.assertNotIn('replay_epoch_ms',self.capture('return 1')[0])

    def test_replay_polling_clock(self):
        script=b"""local a=os.clock()
        local n=0
        repeat n+=1 until os.clock()-a>=0.5
        local t=DateTime.now().UnixTimestampMillis
        task.wait(2)
        return n,t,os.clock(),DateTime.now().UnixTimestampMillis"""
        for _ in range(2):
            rc,raw=isolated.collect(script,'logger-linux',replay_epoch_ms=1000,replay_tick_us=125000,buttons=False)
            rows=list(map(json.loads,raw.splitlines()))
            self.assertEqual(rc,0)
            self.assertEqual(rows[0]['replay_tick_us'],125000)
            self.assertEqual(rows[-1]['code'],'return 4, 1625, 2.75, 3875')
        self.assertNotIn('replay_tick_us',self.capture('return 1')[0])
        for tick in (True,0,-1,1000001,'1'):
            with self.assertRaises(ValueError):
                isolated.capture(script,replay_epoch_ms=0,replay_tick_us=tick)
        with self.assertRaises(ValueError):
            isolated.capture(script,replay_tick_us=1)

    def test_replay_event_summary_preserves_order_and_tail(self):
        import hashlib
        import struct
        opts=dict(replay_epoch_ms=0,local_source=True,compact=True,
                  effects_only=True,optimize=True,replay_events=True)
        for text in ('a','b'):
            rows=self.capture('for i=1,21000 do print(i==20500 and "'+text+'" or "x") end return 5,nil',**opts)
            self.assertEqual([r['event'] for r in rows],['start','return'])
            self.assertTrue(rows[0]['replay_summary'])
            self.assertEqual(rows[1]['code'],'return 5, nil')
            evidence=rows[1]['replay_events']
            expected=hashlib.sha256()
            snapshots={}
            for i in range(1,21001):
                for field in (b'output',b'print("'+(text.encode() if i==20500 else b'x')+b'")'):
                    expected.update(struct.pack('<I',len(field)))
                    expected.update(field)
                if i<=16 or i in (32,64,128,256,512,1024,2048,4096,8192,16384):
                    snapshots[str(i)]=expected.hexdigest()
            self.assertEqual(rows[1]['replay_checkpoints'],snapshots)
            self.assertEqual(evidence['count'],21000)
            self.assertEqual(evidence['effects'],21000)
            self.assertEqual(evidence['sha256'],expected.hexdigest())
        rc,raw=isolated.capture(b'while true do print(1) end',limit=120000,**opts)
        self.assertEqual(rc,3)
        rows=list(map(json.loads,raw.splitlines()))
        self.assertEqual([r['seq'] for r in rows],[1,2])
        self.assertEqual(rows[-1]['event'],'limit')
        self.assertGreater(rows[-1]['replay_events']['count'],0)
        with self.assertRaises(ValueError):
            isolated.capture(b'return 1',replay_events=True)

    def test_buffer_write_evidence_uses_work_not_instruction_count(self):
        import hashlib
        import struct
        from tools.compare_replay import compare_integer_writes, observe

        def run(count,value='i',padding='',write='writeu8'):
            source=f'''local b=buffer.create(2)
                local w=({{buffer.{write}}})[1]
                for i=1,{count} do {padding} w(b, i%2, {value}) end'''
            rc,tail=observe(source.encode(),seed=7,epoch_ms=0,limit=2000000)
            self.assertEqual(rc,0)
            return tail

        n=32771
        a=run(n)
        records=[struct.pack('<IIII',2,i%2,1,i%256) for i in range(1,n+1)]
        hashes=[hashlib.sha256(b''.join(records[i:i+16384])).hexdigest() for i in range(0,n,16384)]
        self.assertEqual(a['integer_writes']['blocks'],hashes[:2])
        self.assertEqual(a['integer_writes']['tail'],hashes[-1])
        # The optimized fast path, dynamic dispatch and numeric conversion
        # must agree. A failed store emits no evidence, including on fallback.
        script=b'''local b=buffer.create(2)
            pcall(buffer.writeu8,b,2,0)
            for i=1,32771 do buffer.writeu8(b,i%2,i) end'''
        rc,fast=observe(script,seed=7,epoch_ms=0,limit=2000000)
        self.assertEqual(rc,0)
        self.assertEqual(fast['integer_writes'],a['integer_writes'])
        rc,fallback=observe(b'local b=buffer.create(8) buffer.writei16(b,0,-1) buffer.writeu32(b,2,65537) buffer.writeu8(b,7,"9")',
                            seed=7,epoch_ms=0,limit=2000000)
        self.assertEqual(rc,0)
        values=[(8,0,2,65535),(8,2,4,65537),(8,7,1,9)]
        self.assertEqual(fallback['integer_writes']['count'],3)
        self.assertEqual(fallback['integer_writes']['tail'],
                         hashlib.sha256(b''.join(struct.pack('<IIII',*v) for v in values)).hexdigest())
        same=compare_integer_writes(a,run(n,'i%256-256','local t=math.abs(i)','writei8'))
        self.assertEqual(same['verified_prefix'],n)
        self.assertTrue(same['observed_equal'])
        shorter=compare_integer_writes(a,run(29000))
        self.assertEqual(shorter['verified_prefix'],16384)
        self.assertIsNone(shorter['first_different_range'])
        self.assertFalse(shorter['observed_equal'])
        for i,bounds in ((20000,[16385,32768]),(32770,[32769,32771])):
            other=run(n,f'if i=={i} then i+1 else i')
            self.assertEqual(a['replay_events'],other['replay_events'])
            change=compare_integer_writes(a,other)
            self.assertEqual(change['first_different_range'],bounds)
            self.assertEqual(change['verified_prefix'],bounds[0]-1)
            self.assertFalse(change['observed_equal'])
        self.assertIsNone(compare_integer_writes({},{}))
        self.assertFalse(compare_integer_writes(a,{})['observed_equal'])
        partial={'integer_writes':dict(a['integer_writes'],clipped=True)}
        self.assertFalse(compare_integer_writes(a,partial)['observed_equal'])
        with self.assertRaises(ValueError):
            compare_integer_writes(a,{'integer_writes':dict(a['integer_writes'],tail='')})

    def test_case_matrix_distinguishes_paths(self):
        from tools.compare_replay import compare_cases
        src=b'local k=... return function(x,...) print(select("#",...),...) if x then return k+1 end return k end'
        cases=[dict(name='baseline',args=[3],call=[False,None]),
               dict(name='alternate',args=[7],call=[True,'" ) error() --',None],seed=9),
               dict(name='error',args=[None],call=[True])]
        opts=dict(seed=7,epoch_ms=0)
        result=compare_cases(src,src.replace(b'k+1',b'k+2'),cases,**opts)
        self.assertFalse(result['match'])
        self.assertEqual(result['failed'],['alternate','error'])
        self.assertEqual(result['passed'],1)
        self.assertTrue(result['cases']['error']['error_equal'])
        self.assertTrue(compare_cases(src,src,cases[:2],**opts)['match'])
        for bad in ([],[{'args':[{}]}],[dict(name='A'),dict(name='A')],[{'stubs':{}}]):
            with self.assertRaises(ValueError):compare_cases(src,src,bad,**opts)

    def test_replay_checkpoint_invalidation(self):
        from tools.compare_replay import compare_cases,ReplayState
        src=b'return "private-fixture-value"'
        with tempfile.TemporaryDirectory() as tmp:
            def run(candidate=src,seed=2):
                return compare_cases(src,candidate,[{}],seed=seed,epoch_ms=1,state=ReplayState(tmp))
            first=run()
            self.assertEqual((first['match'],first['executed'],first['reused']),(True,2,0))
            second=run()
            self.assertEqual((second['cases'],second['reused']),(first['cases'],2))
            changed=run(b'return "other"')
            self.assertEqual((changed['match'],changed['executed'],changed['reused']),(False,1,1))
            self.assertEqual(run(seed=3)['executed'],2)
            for p in Path(tmp).glob('*.json'):
                self.assertNotIn(b'private-fixture-value',p.read_bytes())
                p.write_bytes(b'{')
            self.assertEqual(run()['executed'],2)
            for _ in range(2):
                failure=run(b'error("fixture")')
                self.assertFalse(failure['match'])
                self.assertEqual(failure['executed'],1)

    def test_pooled_replay_grants_compute_time_without_nested_source(self):
        import time
        from tools.compare_replay import compare
        opts=dict(replay_epoch_ms=0,local_source=True,compact=True,
                  effects_only=True,optimize=True,replay_events=True)
        start,_=self.capture('return 1',**opts)
        self.assertEqual(start['replay_cpu_seconds'],10)
        opts.update(pooled_retry=True,deadline_cap=time.monotonic()+5)
        start,tail=self.capture('return 1',**opts)
        self.assertEqual(start['replay_cpu_seconds'],20)
        self.assertEqual(tail['replay_events']['loads'],0)
        opts['replay_events']=False
        self.assertNotIn('replay_cpu_seconds',self.capture('return 1',**opts)[0])
        code=b'local b=buffer.create(1) local w=({buffer.writeu8})[1] local x=0 while true do x=1-x w(b,0,x) end'
        result=compare(code,code,seed=7,epoch_ms=0,limit=200000)
        self.assertFalse(result['match'])
        self.assertEqual(result['original']['reason'],'instruction budget')
        self.assertEqual(result['scenario']['instruction_limit'],200000)
        changes=result['original']['recent_buffer_writes']['buffer.writeu8']
        self.assertGreater(changes['changed_writes'],100)
        self.assertEqual(changes['distinct_offsets'],1)

    def test_extended_steps_only_for_pooled_replay(self):
        import time
        from tools.compare_replay import observe
        opts=dict(replay_epoch_ms=0,local_source=True,compact=True,
                  effects_only=True,optimize=True,replay_events=True,
                  pooled_retry=True,deadline_cap=time.monotonic()+10)
        start,tail=self.capture('return 1',limit=8_000_000_000,**opts)
        self.assertEqual(start['step_limit'],8_000_000_000)
        self.assertEqual(start['replay_cpu_seconds'],20)
        self.assertEqual(tail['event'],'return')
        for changes in (dict(limit=8_000_000_001),
                        dict(limit=4_000_000_001,replay_events=False),
                        dict(limit=4_000_000_001,pooled_retry=False)):
            self.assertEqual(isolated.capture(b'return 1',**{**opts,**changes}),(2,b''))
        for limit in (0,-1,True,8_000_000_001):
            with self.assertRaises(ValueError):
                observe(b'return 1',seed=7,epoch_ms=0,limit=limit)

    def test_long_compute_requires_explicit_paired_replay(self):
        import time
        from tools.compare_replay import compare, compare_integer_writes, observe
        code=b'local f=loadstring("return 7") return f()'
        opts=dict(seed=7,epoch_ms=0)
        normal=compare(code,code,**opts)
        extra=compare(code,code,long_compute=True,**opts)
        self.assertTrue(normal['match'] and extra['match'])
        self.assertEqual(normal['scenario']['cpu_seconds'],20)
        self.assertEqual(normal['scenario']['instruction_limit'],4_000_000_000)
        self.assertEqual(extra['scenario']['cpu_seconds'],90)
        self.assertEqual(extra['scenario']['instruction_limit'],24_000_000_000)
        self.assertEqual(extra['original']['sha256'],normal['original']['sha256'])
        short=compare(b'while true do end',b'while true do end',limit=65001,long_compute=True,**opts)
        self.assertFalse(short['match'])
        self.assertEqual(short['original']['steps'],65001)
        self.assertEqual(short['original']['reason'],'instruction budget')
        for args in (dict(long_compute=True,limit=24_000_000_001),dict(long_compute=1)):
            with self.assertRaises(ValueError):
                observe(code,**opts,**args)
        with self.assertRaises(ValueError):
            isolated.capture(code,long_compute=True)
        with self.assertRaises(ValueError):
            isolated.capture(code,compact=True,local_source=True,optimize=True,effects_only=True,
                             replay_events=True,replay_epoch_ms=0,long_compute=True)
        self.assertEqual(isolated.capture(code,compact=True,local_source=True,optimize=True,effects_only=True,
                         pooled_retry=True,deadline_cap=time.monotonic()+5,limit=24_000_000_001,
                         replay_events=True,replay_epoch_ms=0,long_compute=True),(2,b''))
        writes={'integer_writes':dict(block_size=16384,count=513*16384,blocks=['a'*64]*513,clipped=False)}
        with self.assertRaises(ValueError):
            compare_integer_writes(writes,writes)
        self.assertTrue(compare_integer_writes(writes,writes,long_compute=True)['observed_equal'])

    def test_local_chunk_retention_is_bounded_and_scoped(self):
        def load(body,retain):
            src=b'local body=' + json.dumps(body,ensure_ascii=False).encode()+b' local f=loadstring(body)'
            rc,raw=isolated.collect(src,'logger-linux',buttons=False,retain_chunks=retain)
            self.assertEqual(rc,0)
            rows=list(map(json.loads,raw.splitlines()))
            self.assertEqual(rows[0].get('retain_chunks',False),retain)
            return next(r for r in rows if r['event']=='source_load')
        text='--'+'한'*4000+'\r\nreturn "ok"'
        row=load(text,True)
        self.assertEqual(row['chunk_source'],text)
        self.assertEqual(row['source_bytes'],len(text.encode()))
        self.assertEqual(row['preview_bytes'],8192)
        self.assertNotIn('chunk_source',load(text,False))
        self.assertNotIn('chunk_source',load('--'+'x'*262144,True))
        self.assertNotIn('chunk_source',load(text+' +',True))
        self.assertNotIn('chunk_source',load('--\u202e'+text,True))
        self.assertEqual(load('--a\r\nreturn 1',True)['chunk_source'],'--a\r\nreturn 1')

    def test_failure_site_uses_live_prototype_and_skips_aux(self):
        def fail(source,compact):
            opts=dict(local_source=True,compact=compact,optimize=compact,effects_only=compact)
            rc,raw=isolated.capture(source,**opts)
            self.assertEqual(rc,1)
            tail=json.loads(raw.splitlines()[-1])
            self.assertEqual(tail['event'],'error')
            return tail
        for compact in (False,True):
            read=fail(b'local x=... return x.private_field',compact)
            site=read['failure_site']
            self.assertEqual(site['operation'],'index')
            self.assertEqual(site['operand'],'nil')
            self.assertNotIn('private_field',json.dumps(site))
            if not compact:
                self.assertEqual(site['pc'],read['recent_ops'][-1]['pc'])
            assign=fail(b'local x=... x.key=true',compact)['failure_site']
            self.assertEqual(assign['operation'],'assign')
            call=fail(b'local function f() return {} end return f()(... )',compact)['failure_site']
            self.assertEqual(call['operation'],'call')
            self.assertEqual(call['operand'],'plain_table')
            self.assertEqual(call['definition'],'call_result')
            self.assertEqual(call['returned_by']['count'],1)
            self.assertNotEqual(call['returned_by']['proto'],call['proto'])
            self.assertGreaterEqual(call['returned_by']['pc'],0)
            self.assertEqual((call['table_entries'],call['function_entries']),(0,0))
            table=fail(b'local t={1,2,test=print} return t()',compact)['failure_site']
            self.assertEqual((table['table_entries'],table['function_entries']),(3,1))
            self.assertEqual((table['number_keys'],table['string_keys']),(2,1))
            self.assertNotIn('returned_by',table)
            missing=fail(b'local t={} return t.unset.key',compact)['failure_site']
            self.assertEqual(missing['lookup_receiver'],'plain_table')
            self.assertEqual((missing['lookup_key'],missing['table_entries']),('string',0))
            self.assertNotIn('unset',json.dumps(missing))
            self.assertLess(call['definition_pc'],call['pc'])
            self.assertNotIn('failure_site',fail(b'error("attempt to call a table value")',compact))
            self.assertNotIn('failure_site',fail(b'local =',compact))
            joined=fail(b'local x=... if x then x=nil end return x.key',compact)['failure_site']
            self.assertNotIn('definition',joined)

    def test_failure_evidence_is_bounded_and_local(self):
        from tools.compare_replay import observe
        def fail(source):
            rc,tail=observe(source,seed=7,epoch_ms=0)
            self.assertEqual(rc,1)
            site=tail['failure_site']
            self.assertNotIn('private',json.dumps(site))
            return site
        lookup=fail(b'local t={private=print,[1]=1,[false]=2} return t[2].private')
        self.assertEqual((lookup['lookup_key'],lookup['table_entries']),('number',3))
        self.assertEqual((lookup['string_keys'],lookup['number_keys'],lookup['function_entries']),(1,1,1))
        large=fail(b'local t=table.create(8192) return t.private.key')
        self.assertNotIn('table_entries',large)
        self.assertEqual(large['lookup_key'],'string')
        meta=fail(b'local t=setmetatable({private=true},{}) return t.absent.key')
        self.assertEqual(meta['lookup_receiver'],'metatable')
        self.assertNotIn('table_entries',meta)
        self.assertNotIn('lookup_key',meta)
        many=fail(b'local function f() return {private=0},1,2 end return f()()')
        self.assertEqual(many['returned_by']['count'],3)
        self.assertEqual(many['returned_by']['copies'],0)
        moved=fail(b'local r0,r1,r2,r3 r0=function() return {} end r0=r0(r1,r2,r3) return r0(...)')
        self.assertEqual(moved['definition'],'move')
        self.assertGreater(moved['returned_by']['copies'],0)
        unrelated=fail(b'local function f() return {} end local a={} local b=f() return a(...)')
        self.assertNotIn('returned_by',unrelated)
        stale=fail(b'local function f() return {} end f() return table.create(1)()')
        self.assertNotIn('returned_by',stale)

    def test_replay_event_summary_includes_nested_bytes(self):
        opts=dict(replay_epoch_ms=0,local_source=True,compact=True,
                  effects_only=True,optimize=True,replay_events=True)
        digests=set()
        for value in (1,2):
            script=f'local f=loadstring("return {value}") return 1'
            rows=self.capture(script,**opts)
            self.assertEqual(rows[-1]['replay_events']['loads'],1)
            digests.add(rows[-1]['replay_events']['sha256'])
        self.assertEqual(len(digests),2)

    def test_main_return_is_distinct_from_background_outcome(self):
        options=dict(replay_epoch_ms=0,local_source=True,compact=True,
                     effects_only=True,optimize=True,replay_events=True)
        for wait in ('','task.wait()'):
            code=wait+' task.defer(function() while true do end end) return 3,nil'
            rc,raw=isolated.capture(code.encode(),limit=150000,**options)
            self.assertEqual(rc,3)
            tail=json.loads(raw.splitlines()[-1])
            self.assertEqual(tail['event'],'limit')
            self.assertEqual(tail['main_exit']['arity'],2)
            self.assertEqual(tail['main_exit']['values'],'3, nil')
            self.assertEqual(tail['main_exit']['pending'],1)
            self.assertFalse(tail['main_exit']['partial'])
        rows=self.capture('return {}',**options)
        self.assertTrue(rows[-1]['main_exit']['partial'])

    def test_replay_comparison_requires_success_and_delivery(self):
        from tools.compare_replay import compare
        def check(a,b,**kwargs):
            return compare(a,b,seed=7,epoch_ms=1700000000123,limit=160000,**kwargs)
        self.assertTrue(check(b'return 1,nil',b'local a=1 return a,nil')['match'])
        self.assertFalse(check(b'return 1,nil',b'return 1')['match'])
        self.assertFalse(check(b'print(1)',b'print(2)')['match'])
        self.assertFalse(check(b'error("end")',b'error("end")')['match'])
        self.assertFalse(check(b'while true do end',b'while true do end')['match'])
        self.assertFalse(check(b'return 1',b'return 1',signal=17)['match'])

    def test_loader_probe_requires_execution_in_the_loaded_frame(self):
        from tools.compare_replay import compare_loaders
        def probe(a, b=None):
            result=compare_loaders(a, a if b is None else b, seed=7, epoch_ms=0, limit=160000)
            self.assertNotIn('private-path',json.dumps(result))
            return result
        get=b'game:HttpGet("https://example.invalid/private-path")'
        load=b'loadstring('+get+b')'
        run=load+b'()'
        self.assertFalse(probe(b'return 1')['loader_match'])
        self.assertFalse(probe(get)['loader_match'])
        mimic=b'local body='+get+b' loadstring(body) print(body:sub(8,-3))'
        self.assertFalse(probe(mimic)['loader_match'])
        fixed=get+b''' loadstring('print("loader_probe_0")')()'''
        self.assertFalse(probe(fixed)['loader_match'])
        self.assertFalse(probe(run,load)['loader_match'])
        self.assertFalse(probe(run,run.replace(b'private-path',b'other'))['loader_match'])
        tail=probe(run,run+b' print(1)')
        self.assertFalse(tail['loader_match'])
        self.assertTrue(tail['observed_loads_equal'])
        self.assertNotIn('output',tail['original']['after_last_load'])
        self.assertEqual(tail['candidate']['after_last_load']['output'],1)
        self.assertFalse(probe(run,run+b' '+get)['observed_loads_equal'])
        self.assertFalse(probe(load)['observed_loads_equal'])
        self.assertFalse(probe(b'print(1) '+run,run)['observed_loads_equal'])
        pair=run+b' '+run.replace(b'private-path',b'second')+b' error("missing UI")'
        result=probe(pair)
        self.assertTrue(result['loader_match'])
        self.assertEqual(result['original']['executed'],2)
        self.assertEqual(result['candidate']['status'],'error')
        self.assertNotIn('match',result)

    def test_loader_probe_with_active_local_continuation(self):
        from tools.compare_replay import compare_loaders
        script=b'''loadstring(game:HttpGet("https://example.invalid/response"))()
            local players=game:GetService("Players")
            assert(players.NumPlayers==2 and players.LocalPlayer.Character)
            while true do task.wait() end'''
        result=compare_loaders(script,script,seed=7,epoch_ms=0,peers=1,spawned=True,
                               frame_hz=30,limit=300000)
        self.assertTrue(result['observed_loads_equal'])
        self.assertTrue(result['events_equal'])
        self.assertFalse(result['loader_match'])
        self.assertEqual(result['original']['status'],'suspended')
        self.assertEqual(result['original']['reason'],'event budget')
        self.assertGreater(result['original']['after_last_load']['task_wait'],100)
        self.assertEqual(result['frame_hz'],30)
        self.assertNotIn('example.invalid',json.dumps(result))

    def test_loader_only_cli_scores_execution_independently(self):
        import contextlib,io,runpy
        from unittest.mock import patch
        cli=Path(__file__).resolve().parents[2]/'tools/compare_replay.py'
        get=b'game:HttpGet("https://example.invalid/loader")'
        run=b'loadstring('+get+b')()'
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'input.luau'
            def check(data,flag,expected):
                path.write_bytes(data)
                args=[str(cli),str(path),str(path),'--seed','7','--epoch-ms','0',flag]
                output=io.StringIO()
                with patch.object(sys,'argv',args),contextlib.redirect_stdout(output),self.assertRaises(SystemExit) as end:
                    runpy.run_path(str(cli),run_name='__main__')
                self.assertEqual(end.exception.code,expected)
                return json.loads(output.getvalue())
            active=run+b' while true do task.wait() end'
            result=check(active,'--loader-only',0)
            self.assertEqual(result['loader_recovery_percent'],100)
            self.assertFalse(result['loader_match'])
            self.assertEqual(result['original']['status'],'suspended')
            self.assertNotIn('loader_recovery_percent',check(active,'--probe-loaders',1))
            for code in (get,b'loadstring('+get+b')',run+b' '+get):
                self.assertIsNone(check(code,'--loader-only',1)['loader_recovery_percent'])

    def test_replay_profiles_keep_offline_outcomes_separate(self):
        from tools.compare_replay import compare
        opts=dict(seed=7,epoch_ms=0,limit=100000)
        script=b'local env=getgenv() return env==getgenv()'
        result=compare(script,script,profile='both',**opts)
        self.assertFalse(result['match'])
        plain=result['profiles']['plain']
        self.assertTrue(plain['error_equal'])
        self.assertEqual(plain['original']['error_kind'],'nil_call')
        self.assertTrue(result['profiles']['executor']['match'])
        self.assertFalse(compare(script,script,**opts)['match'])
        url=b'game:HttpGet("https://example.invalid/private-path")'
        blocked=compare(url,url,**opts)
        self.assertTrue(blocked['error_equal'])
        self.assertFalse(blocked['match'])
        self.assertEqual(blocked['original']['error_kind'],'offline_request')
        self.assertNotIn('private-path',json.dumps(blocked))
        local={'https://example.invalid/private-path':b'known response'}
        loaded=compare(b'return '+url,b'local data='+url+b' return data',stubs=local,**opts)
        self.assertTrue(loaded['match'])
        self.assertEqual(loaded['scenario']['http_snapshots'],1)
        self.assertNotIn('private-path',json.dumps(loaded))
        self.assertNotIn('known response',json.dumps(loaded))
        unmapped=url.replace(b'private-path',b'unmapped')
        self.assertFalse(compare(unmapped,unmapped,stubs=local,**opts)['match'])
        clock=b'local start=os.clock() task.wait(1) return os.clock()-start'
        self.assertTrue(compare(clock,clock,tick_us=1000,**opts)['match'])
        self.assertFalse(compare(url,b'error("unrelated")',**opts)['error_equal'])
        self.assertFalse(compare(b'print(1) error("x")',b'print(2) error("x")',**opts)['error_equal'])

    def test_destroy_locks_existing_nodes_only(self):
        rows=self.capture("""
            local f=Instance.new("Folder")
            local old=Instance.new("Folder",f)
            f:Destroy()
            assert(not old.Parent and not f.Parent)
            local child=Instance.new("Folder",f)
            local other=Instance.new("Folder")
            other.Parent=f
            assert(#f:GetChildren()==2 and child.Parent==f and other.Parent==f)
            assert(not pcall(function() old.Parent=other end))
            assert(not pcall(function() f.Parent=other end))
            other.Parent=child
            assert(not pcall(function() child.Parent=other end))
            other.Parent=nil
            f:ClearAllChildren()
            assert(not child.Parent and #f:GetChildren()==0)
            assert(not pcall(function() child.Parent=other end))
            return true
        """)
        self.assertEqual(rows[-1]['code'],'return true')

    def test_replay_frame_cycle_is_local_evidence_only(self):
        from tools.compare_replay import compare, observe
        options=dict(seed=7,epoch_ms=0,limit=10000)
        loop=b'local f=pcall local n=0 while n==n do f(print) n+=1 end'
        result=compare(loop,loop,**options)
        self.assertFalse(result['match'])
        for side in ('original','candidate'):
            self.assertEqual(result[side]['thread'],1)
            self.assertIn('numeric_self_test',result[side]['frame_cycle'])
            self.assertFalse(result[side]['main_returned'])
        _,tail=observe(b'while true do end',**options)
        self.assertIn('frame_cycle',tail)
        for code in (
            b'local n=0 while n<20000 do n+=1 end',
            b'local n=0 local function f() n+=1 end while n==n do f() end',
            b'local n=1 while n==n do n*=2 end',
            b'local n=0 while true do n+=1 if n==20000 then break end end',
            b'local n=0/0 while n==n do n+=1 end',
        ):
            _,tail=observe(code,**options)
            self.assertNotIn('frame_cycle',tail)

    def test_replay_prefix_never_substitutes_for_a_complete_match(self):
        from tools.compare_replay import compare
        prefix=b'for i=1,16384 do print(i) end '
        options=dict(seed=7,epoch_ms=0,limit=1000000)
        for suffix in (b'print(0)',b'while true do end'):
            result=compare(prefix,prefix+suffix,**options)
            self.assertEqual(result['verified_prefix'],16384)
            self.assertFalse(result['match'])
        result=compare(prefix,b'print(0) '+prefix,**options)
        self.assertEqual(result['verified_prefix'],0)
        self.assertFalse(result['match'])
        short=b'for i=1,14 do print(i) end '
        result=compare(short+b'while true do end',prefix,**options)
        self.assertEqual(result['verified_prefix'],14)
        self.assertFalse(result['match'])

    def test_compact_numeric_dispatch_preserves_fallbacks_and_budget(self):
        script="""local c=3
            local a={4,7,9}
            local function calc(x)
                if x<5 then return (x*2+c)%7 end
                if x<=9 then return a[2]+c end
                return -1
            end
            local sum=0
            for i=1,20000 do sum+=calc(i%10) end
            local v=setmetatable({}, {__add=function() return 8 end})
            local function add(x) return (x+c)%5 end
            local ok=pcall(calc,{})
            return sum,calc(0/0),calc(5),calc(9),calc(10),add(v),ok"""
        opts=dict(local_source=True,effects_only=True,optimize=True)
        reference=self.capture(script,**opts)[-1]
        actual=self.capture(script,compact=True,**opts)[-1]
        self.assertEqual(reference['code'],actual['code'])
        self.assertEqual(actual['code'],'return 128000, -1, 10, 10, -1, 3, false')
        for limit in (65535,65536,65537):
            ends=[]
            for compact in (False,True):
                rc,raw=isolated.capture(script.encode(),limit=limit,compact=compact,**opts)
                self.assertEqual(rc,3)
                end=json.loads(raw.splitlines()[-1])
                self.assertEqual(end['observed_steps'],limit)
                ends.append((end['proto'],end['pc']))
            self.assertEqual(*ends)

    def test_compact_unary_calls_respect_replaced_functions(self):
        script="""local floor,kind=math.floor,type
            local env=getfenv()
            env.type=function() return 'changed' end
            env.math={floor=function(x) return x+1 end}
            local a,b,c=kind({}),floor(-2.25),floor('3.7')
            local d,e=type(3),math.floor(4)
            local f,g=pcall(floor,{}),pcall(kind)
            return a,b,c,d,e,f,g"""
        opts=dict(local_source=True,effects_only=True,optimize=True)
        original=self.capture(script,**opts)[-1]
        result=self.capture(script,compact=True,**opts)[-1]
        self.assertEqual(original['code'],result['code'])
        self.assertEqual(result['code'],'return "table", -3, 3, "changed", 5, false, false')

    def test_replay_ui_compares_choice_independently_of_heap_size(self):
        from tools.compare_replay import compare
        script=b"""
        local button=Instance.new("TextButton",game:GetService("Players").LocalPlayer.PlayerGui)
        button.Text="Done"
        local done=false
        button.Activated:Connect(function() done=true end)
        for i=1,20 do if done then break end task.wait() end
        return done"""
        ref=self.capture(script.decode(),local_source=True,compact=True,effects_only=True,
                         optimize=True,replay_epoch_ms=0)
        menu=next(row for row in ref if row['event']=='ui_choices')
        options=dict(seed=7,epoch_ms=0,signal=menu['choices'][0]['signal'])
        other=b'local retained=string.rep("a",4096) '+script.replace(b'return done',b'return done and #retained==4096')
        self.assertTrue(compare(script,other,**options)['match'])
        self.assertFalse(compare(script,other.replace(b'"Done"',b'"Cancel"'),**options)['match'])

    def test_offline_roster_is_distinct_and_does_not_grant_creation(self):
        script="""local players=game:GetService("Players")
        local all=players:GetPlayers()
        assert(all[1]==players.LocalPlayer and #all==players.NumPlayers)
        for i,p in ipairs(all) do
            assert(p.Parent==players and players:GetPlayerByUserId(p.UserId)==p)
            assert(players:FindFirstChild(p.Name)==p)
            if i>1 then
                assert(p.UserId<0 and p.Character==nil)
                local character=Instance.new("Model",workspace)
                p.Character=character
                assert(players:GetPlayerFromCharacter(character)==p)
                assert(not pcall(p.GetMouse,p))
            end
        end
        return #all,pcall(function() return Instance.new("Player") end)==false"""
        opts=dict(replay_epoch_ms=0,local_source=True,profile={'PlayerName':'Peer1'})
        self.assertEqual(self.capture(script,**opts)[-1]['code'],'return 1, true')
        for peers in (1,5,11):
            rows=self.capture(script,replay_peers=peers,**opts)
            self.assertEqual(rows[0]['replay_peers'],peers)
            self.assertEqual(rows[-1]['code'],f'return {peers+1}, true')
        for invalid in (True,0,12,'1'):
            with self.assertRaises(ValueError):
                isolated.capture(b'return 1',replay_peers=invalid,**opts)

    def test_comparison_keeps_spawned_scenario_explicit(self):
        from tools.compare_replay import compare
        src=b'local p=game:GetService("Players"):GetPlayers() return #p,p[2].Character~=nil'
        opts=dict(seed=7,epoch_ms=0,peers=1)
        expected=src+b' or true'
        self.assertFalse(compare(src,expected,**opts)['match'])
        result=compare(src,expected,spawned=True,**opts)
        self.assertTrue(result['match'])
        self.assertTrue(result['scenario']['spawned'])
        self.assertFalse(compare(src,src.replace(b'~=nil',b'==nil'),spawned=True,**opts)['match'])

    def test_replay_frame_cadence_preserves_timer_and_limits(self):
        opts=dict(replay_epoch_ms=0,local_source=True,compact=True,
                  effects_only=True,optimize=True,replay_events=True)
        script="""local count=0
        local stats=game:GetService("Stats")
        local done=false
        game:GetService("RunService").Heartbeat:Connect(function(dt)
            if math.abs(dt-stats.FrameTime)<0.000001 then count+=1 end
        end)
        task.delay(180,function() done=true end)
        while not done do task.wait() end
        return count>=5400 and count<=5401"""
        rc,raw=isolated.capture(script.encode(),**opts)
        tail=json.loads(raw.splitlines()[-1])
        self.assertEqual(rc,3)
        self.assertEqual(tail['reason'],'virtual frame budget')
        self.assertEqual(tail['replay_state']['frames'],8192)
        self.assertEqual(tail['replay_state']['latest_due'],180)
        self.assertNotIn('main_exit',tail)
        # A late callback can release a waiting coroutine. The long replay
        # must run the callback at the requested cadence, not skip ahead.
        start,tail=self.capture(script.replace('5400','10800').replace('5401','10801'),
                                long_timers=True,**opts)
        self.assertTrue(start['long_timers'])
        self.assertEqual(tail['code'],'return true')
        self.assertGreaterEqual(tail['replay_state']['frames'],10800)
        self.assertEqual(tail['replay_state']['jobs'],0)
        with self.assertRaises(ValueError):
            isolated.capture(b'return 1',long_timers=True)
        start,tail=self.capture(script,replay_frame_hz=30,**opts)
        self.assertEqual(start['replay_frame_hz'],30)
        self.assertEqual(tail['code'],'return true')
        self.assertGreaterEqual(tail['replay_state']['virtual_time'],180)
        self.assertEqual(tail['replay_state']['jobs'],0)
        for hz in (True,30.,0,15,120,'60'):
            with self.assertRaises(ValueError):
                isolated.capture(b'return 1',replay_frame_hz=hz,**opts)
        with self.assertRaises(ValueError):
            isolated.capture(b'return 1',replay_frame_hz=30)

    def test_replay_compares_unsampled_background_waits(self):
        from tools.compare_replay import compare
        opts=dict(seed=7, epoch_ms=0)
        job=b'task.spawn(function() for i=1,17 do task.wait() end end)'
        result=compare(job,job.replace(b'17',b'18'),**opts)
        self.assertFalse(result['match'])
        self.assertEqual(result['original']['waits'],17)
        self.assertEqual(result['candidate']['waits'],18)
        later=job.replace(b'17',b'17000')
        self.assertFalse(compare(later,later,**opts)['match'])
        result=compare(later,later,long_timers=True,**opts)
        self.assertTrue(result['match'])
        self.assertEqual(result['original']['waits'],17000)
        self.assertEqual(result['original']['state']['jobs'],0)

    def test_replay_delayed_input_uses_visible_menu_at_boundary(self):
        from tools.compare_replay import compare
        opts=dict(seed=7,epoch_ms=0)
        script=b"""
        local gui=game:GetService("Players").LocalPlayer.PlayerGui
        local early=Instance.new("TextButton",gui)
        early.Activated:Connect(function() print("early") end)
        local late=Instance.new("TextButton",gui)
        late.Visible=false
        late.Activated:Connect(function() print("late") end)
        task.delay(1,function() early.Visible=false late.Visible=true end)
        for i=1,90 do task.wait() end
        """
        def run(**kw):return compare(script,script,**opts,**kw)
        first=run()['original']['menus'][0][0]
        later=run(input_after_ms=1050)
        second=later['original']['menus'][0][0]
        self.assertNotEqual(first,second)
        self.assertAlmostEqual(later['original']['state']['first_menu_time'],1.05)
        self.assertFalse(run(signal=first,input_after_ms=1050)['match'])
        clicked=run(signal=second,input_after_ms=1050)
        self.assertTrue(clicked['match'])
        self.assertEqual(clicked['original']['inputs'],1)
        self.assertEqual(clicked['scenario']['input_after_ms'],1050)
        # Waiting for a later click must not extend the program's lifetime.
        expired=run(signal=second,input_after_ms=2000)
        self.assertFalse(expired['input_delivered'])
        self.assertEqual(expired['original']['menus'],[])
        self.assertAlmostEqual(expired['original']['state']['virtual_time'],1.5)
        for bad in (True,0,-1,3600001,1.5):
            with self.assertRaises(ValueError):run(input_after_ms=bad)
        with self.assertRaises(ValueError):isolated.capture(script,input_after_ms=1000)

    def test_strict_services_resolve_registered_members_and_named_children(self):
        from tools.compare_replay import compare
        script=b"""
            local store=game:GetService("ReplicatedStorage")
            assert(store.ClassName=="ReplicatedStorage" and store:IsA("Instance"))
            local child=Instance.new("Folder",store)
            child.Name="Nested"
            assert(store.Nested==child)
            child:Destroy()
            assert(not pcall(function() return store.Nested end))
            assert(not pcall(function() store.UnknownField=123 end))
            return true
        """
        opts=dict(seed=7,epoch_ms=0,strict_services=True)
        result=compare(script,script,**opts)
        self.assertTrue(result['completed_match'])
        self.assertTrue(result['scenario']['strict_services'])
        with self.assertRaises(ValueError):
            isolated.capture(script,strict_services=True,infer_members=True,local_source=True)
        with self.assertRaises(ValueError):
            isolated.capture(script,strict_services=True)

    def test_replay_matching_live_service_is_opt_in(self):
        from tools.compare_replay import compare
        job=b'task.spawn(function() while true do task.wait() end end) return 1'
        opts=dict(seed=7,epoch_ms=0)
        strict=compare(job,job,**opts)
        self.assertTrue(strict['background_match'])
        self.assertFalse(strict['match'])
        live=compare(job,job,allow_background=True,**opts)
        self.assertTrue(live['match'])
        self.assertFalse(live['completed_match'])
        for other in (job.replace(b'return 1',b'return 2'),job.replace(b'wait()',b'wait(1)')):
            self.assertFalse(compare(job,other,allow_background=True,**opts)['match'])

    def test_replay_timer_suffix_is_not_completion(self):
        from tools.compare_replay import compare
        opts=dict(seed=7,epoch_ms=0)
        job=b'task.spawn(function() local n=0 while true do task.wait() n+=1 if n==16380 then print(n) end end end)'
        result=compare(job,job,**opts)
        state=result['original']['state']
        self.assertTrue(result['events_equal'])
        self.assertFalse(result['match'])
        self.assertEqual(result['original']['status'],'suspended')
        self.assertEqual(state['timer_only_thread'],result['original']['timer_thread'])
        self.assertEqual(state['timer_only_pairs'],4)
        self.assertFalse(result['background_match'])
        self.assertAlmostEqual(state['timer_only_since'],16381/60,places=5)
        noisy=job.replace(b'n==16380',b'n>16380')
        changed=compare(job,noisy,**opts)
        self.assertFalse(changed['events_equal'])
        self.assertNotIn('timer_only_pairs',changed['candidate']['state'])

    def test_replay_sequence_requires_live_buttons_and_full_delivery(self):
        from tools.compare_replay import compare
        script=b"""
        local gui=game:GetService("Players").LocalPlayer.PlayerGui
        local first=Instance.new("TextButton",gui)
        local step=0
        first.Activated:Connect(function()
            first.Visible=false
            step=1
        end)
        for i=1,20 do if step==1 then break end task.wait() end
        if step==1 then
            local second=Instance.new("TextButton",gui)
            second.Activated:Connect(function() step=2 print(step) end)
            task.defer(function() print(step) end)
        end
        return step"""
        def check(**options):
            return compare(script,script,seed=7,epoch_ms=0,**options)
        a=check()['original']['menus'][0][0]
        menus=check(signal=a,inspect_next_menu=True)['original']['menus']
        self.assertEqual(menus[0],[a])
        self.assertNotIn(a,menus[1])
        b=menus[1][0]
        result=check(signal=[a,b])
        self.assertTrue(result['match'])
        self.assertEqual(result['original']['inputs'],2)
        self.assertFalse(check(signal=[a,a])['match'])
        self.assertFalse(check(signal=[b,a])['input_delivered'])
        for invalid in ([],[a]*5,[True],(a,0)):
            with self.assertRaises(ValueError):
                check(signal=invalid)

    def test_compact_scheduler_collects_before_heap_exhaustion(self):
        # Keep a live buffer across a yield, then allocate transient buffers.
        # The original GC goal can place the next cycle above the heap cap.
        opts=dict(replay_epoch_ms=0,local_source=True,compact=True,
                  effects_only=True,optimize=True,replay_events=True)
        script="""local live=buffer.create(49*1024*1024)
        task.wait()
        local total=0
        for i=1,96 do
            local scratch=buffer.create(512*1024)
            buffer.writeu8(scratch,0,i)
            total+=buffer.readu8(scratch,0)
        end
        return buffer.len(live),total"""
        for before_yield in (False,True):
            source=script.replace('task.wait()','') if before_yield else script
            tail=self.capture(source,**opts)[-1]
            self.assertEqual(tail['code'],'return 51380224, 4656')
            self.assertEqual(tail['replay_state']['tight_heap'],not before_yield)
            self.assertLessEqual(tail['replay_state']['heap_bytes'],64*1024*1024)
        # Cross multiple compact polling boundaries before the first yield.
        busy=script.replace('task.wait()', 'local n=0 for i=1,100000 do n+=i end')
        busy=busy.replace('return buffer.len(live),total','return buffer.len(live),total,n')
        self.assertEqual(self.capture(busy,**opts)[-1]['code'],'return 51380224, 4656, 5000050000')
        # A live allocation larger than the entire budget still fails.
        rc,out=isolated.capture(b'return buffer.create(65*1024*1024)',**opts)
        self.assertNotEqual(rc,0)
        self.assertIn('not enough memory',json.loads(out.splitlines()[-1])['code'])
        light=self.capture('task.wait() return 1',**opts)[-1]
        self.assertFalse(light['replay_state']['tight_heap'])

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

    def test_long_literal_keeps_dense_trace_and_pool(self):
        rows=self.capture('local x="'+'x'*3000+'" return #x',static_plan=True)
        tail=rows[-1]
        self.assertEqual(tail['code'],'return 3000')
        self.assertIn('trace_ir',tail)
        self.assertIn('static_ir',tail)
        self.assertNotIn('ir_windows',tail)
        self.assertGreater(isolated.indexed_visits(tail['ir_index']).bit_count(),0)
        chosen=b'{"event":"start","optimization":1}\n{"event":"return"}\n'
        earlier=b''.join(json.dumps(row).encode()+b'\n' for row in rows)
        for _ in range(2):
            earlier=isolated.attach_vm_evidence(chosen,earlier)
            end=json.loads(earlier.splitlines()[-1])
            self.assertEqual(end['prior_optimization'],0)
            self.assertEqual(end['prior_index'],tail['ir_index'])
            self.assertNotIn('ir_index',end)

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
