import isolated


class SchedulingCases:
    def test_clean_pending_timer(self):
        import json, time
        from unittest.mock import patch
        with self.assertRaises(ValueError):
            isolated.capture(b"",pooled_retry=True,deadline_cap=time.monotonic()+2)
        src=b"""local f=assert(loadstring([[
local folder=Instance.new("Folder",workspace)
print("waiting")
while folder.Parent do task.wait(0.1) end
]])); f()"""
        with patch.object(isolated,"CLEAN_INITIAL_STEPS",4):
            rc,raw=isolated.collect(src,"logger-linux",clean=True)
        rows=list(map(json.loads,raw.splitlines()))
        self.assertTrue(rows[0]["pooled_retry"])
        self.assertEqual(rows[-1]["event"],"suspended")
        self.assertFalse(rows[-1]["main_returned"])
        self.assertEqual(rows[-1]["reason"],"event budget")
        self.assertGreater(rows[-1]["consecutive_waits"],6000)
        self.assertEqual(rows[-2]["event"],"task_wait")
        self.assertLessEqual(len(rows),20000)
        self.assertEqual([r["code"]for r in rows if r["event"]=="output"],['print("waiting")'])
        # Finite loops must run each wake, including a delayed writer.
        src=b"""local done=false
task.delay(2,function() done=true end)
repeat task.wait(0.01) until done
print(21)"""
        with patch.object(isolated,"CLEAN_INITIAL_STEPS",4):
            rc,raw=isolated.collect(src,"logger-linux",clean=True)
        self.assertEqual(rc,0,raw[-500:])
        self.assertIn(b'print(21)',raw)
        self.assertEqual(json.loads(raw.splitlines()[-1])["event"],"return")

    def test_copied_properties_queries_and_signals(self):
        src=b"""local p=Instance.new("Part")
p.Archivable=false
p.Name=42
p:SetAttribute("ok",true)
p:AddTag("visible")
local r=Instance.new("ObjectValue",p)
r.Value=r
local x=Instance.fromExisting(p)
assert(x.Name=="42" and not x.Archivable and x:GetAttribute("ok") and x:HasTag("visible"))
assert(#x:GetChildren()==0 and x.Parent==nil and p:Clone()==nil)
local y=Instance.fromExisting(r)
assert(y.Value==y and not y.Parent)
local red=BrickColor.Red()
p.BrickColor=red
assert(p.BrickColor==red and not rawequal(red,p.BrickColor))
assert(p.CFrame==p.CFrame and not rawequal(p.CFrame,p.CFrame))
local f=Instance.new("Folder",p)
local child=Instance.new("Part",f)
child.Name="item"
child:AddTag("visible")
assert(p:QueryDescendants("Folder > BasePart.visible")[1]==child)
assert(#p:QueryDescendants(">Part")==0 and #p:QueryDescendants("ValueBase, Part")==2)
assert(p:QueryDescendants("#item")[1]==child)
assert(p:QueryDescendants("[Name=item]")[1]==child)
assert(game:QueryDescendants(">ReplicatedFirst")[1]==game:GetService("ReplicatedFirst"))
assert(game:service("RunService").Name=="Run Service")
local b=Instance.new("BindableEvent")
local sig=b.Event
assert(sig==b.Event and not rawequal(sig,b.Event))
assert(sig.Connect~=sig.Connect and not pcall(function()return sig.once end))
local n=0
local sub=sig.connect(b.Event,function(x)n+=x end)
sig.Once(sig,function()n+=1 end)
b:Fire(4) b:Fire(2)
assert(n==7 and sub.connected)
sub.disconnect(sub)
assert(not sub.Connected)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_signal_batch_and_event_payloads(self):
        src=b"""local b=Instance.new("BindableEvent")
local seen={}
task.defer(function()table.insert(seen,"defer")end)
task.spawn(function()local n=b.Event:Wait() table.insert(seen,n)end)
b:Fire("wake")
task.wait()
assert(table.concat(seen,",")=="wake,defer")
local e=Instance.new("RemoteEvent")
assert(select("#",e:FireServer({data={3,5}}))==0)
assert(select("#",e:FireAllClients({ok=true}))==0)
local cyclic={} cyclic.self=cyclic
assert(not pcall(e.FireServer,e,cyclic))
local d={}
for i=1,298 do d={d} end
assert(pcall(e.FireServer,e,d))
assert(not pcall(e.FireServer,e,0,d))
assert(not pcall(e.FireServer,e,{[true]=4}))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_deferred_signal_arguments(self):
        src=b"""local b=Instance.new("BindableEvent")
local seen=0
b.Event:Once(function(x,y,z)assert(y==nil) seen=x+z end)
b:Fire(2,nil,5)
b:Fire(5,nil,6)
assert(seen==0)
task.wait()
assert(seen==7)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized,deferred_signals=True)
            self.assertEqual(rc,0,out[-600:])

    def test_property_signal_and_enum_keys(self):
        src=b"""local obj=Instance.new("ObjectValue")
for _,key in {"Changed","GetChildren","name","value","Absent"} do
 local ok,msg=pcall(obj.GetPropertyChangedSignal,obj,key)
 assert(not ok and msg==key.." is not a valid property name.",tostring(msg))
end
local suffix=string.char(0).."tail"
assert(obj:GetPropertyChangedSignal("Name"..suffix)==obj:GetPropertyChangedSignal("Name"))
assert(obj:GetPropertyChangedSignal("Value")~=obj:GetAttributeChangedSignal("Value"))
assert(rawequal(Enum["Axis"..suffix]["X"..suffix],Enum.Axis.X))
assert(Enum.Axis:FromName("X"..suffix)==Enum.Axis.X and Enum.Axis.X:IsA("Axis"..suffix))
assert(not pcall(Enum.Axis.FromValue,Enum.Axis,"1"))
assert(not pcall(Enum.Axis.X.IsA,Enum.Axis.X,nil))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_service_lifetime_and_missing_arguments(self):
        src=b"""local p=game:GetService("Players")
for _,fn in {p.IsA,p.findFirstChild,p.isDescendantOf,p.WaitForChild,p.GetPropertyChangedSignal} do
 local ok,why=pcall(fn,p)
 assert(not ok and why=="Argument 1 missing or nil",tostring(why))
end
assert(p:IsDescendantOf(nil) and not p:IsAncestorOf(nil))
assert(not pcall(p.Clone,p) and not pcall(p.Destroy,p) and not pcall(p.remove,p))
assert(p.Parent==game and not pcall(function()p.Parent=nil end))
local s=game:GetService("SerializationService")
assert(not pcall(function()s:Absent()end))
local ok,msg=pcall(s.SerializeInstancesAsync,s)
assert(not ok and string.find(msg,"PluginOrOpenCloud",1,true))
local f=Instance.new("Folder")
local branch=Instance.new("Folder",f)
local leaf=Instance.new("Folder",branch)
assert(#f:children()==1)
branch:remove()
assert(leaf.Parent==nil and branch.Parent==nil and #branch:GetChildren()==0)
branch.Parent=f
leaf.Parent=branch
assert(#f:GetDescendants()==2)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_cancel_and_close(self):
        src=b"""local co=task.spawn(function() coroutine.yield(42) end)
task.cancel(co)
assert(coroutine.status(co)=="dead")
assert(select("#",task.cancel(co))==0)
local finished=task.spawn(function() end)
assert(select("#",task.cancel(finished))==0)
local failed=coroutine.create(function() error("expected",0) end)
assert(not coroutine.resume(failed))
assert(select("#",task.cancel(failed))==0)
assert(coroutine.close(failed))
assert(not pcall(task.cancel,coroutine.running()))
local parent=coroutine.running()
task.defer(parent,17)
task.spawn(function()
    assert(not pcall(task.cancel,parent))
    assert(not pcall(coroutine.close,parent))
end)
assert(coroutine.yield()==17)
for i=1,2100 do
    local t=task.delay(1,function() error("stale") end)
    assert(coroutine.close(t))
end
return 17"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-600:])
            self.assertIn(b"return 17",out.splitlines()[-1])

    def test_coroutine_boundaries(self):
        import json
        src=b"""local co=coroutine.create(function()
    task.defer(coroutine.running(), "deferred")
    local a=coroutine.yield("first")
    assert(a=="manual")
    task.defer(coroutine.running(), "second")
    assert(coroutine.yield()=="second")
    print("finished")
end)
assert(coroutine.resume(co))
local ok,err=coroutine.resume(co,"manual")
assert(ok,err)
task.wait()
assert(coroutine.status(co)=="dead")
local wrap=coroutine.wrap(function()
    coroutine.yield(nil,42)
    return 9,nil,7
end)
local a,b=wrap()
assert(a==nil and b==42)
local c,d,e=wrap()
assert(c==9 and d==nil and e==7)
local obj=setmetatable({}, {__tostring=function() error("must not convert") end})
local ok,err=coroutine.resume(coroutine.create(function() error(obj) end))
assert(not ok and err==obj)
local event=Instance.new("BindableEvent")
task.defer(function() print("later") end)
task.delay(1,function() print("timer") end)
task.spawn(function() event.Event:Wait() end)
while true do end"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,limit=50000,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,3,out[-600:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(rows[-1]['scheduler'],dict(ready=1,delayed=1,waiting=1,returned=1,yielded=3,errors=1))
            self.assertEqual(sum(r['event']=='task_manual' for r in rows),1)
            self.assertEqual([r['outcome'] for r in rows if r.get('wrapped')],['yielded','returned'])
            self.assertIn('<table>',next(r['code'] for r in rows if r['event']=='coroutine_error'))
            self.assertIn(b'finished',out)
            self.assertNotIn(b'must not convert',out)

    def test_background_summary(self):
        import json
        src=b"""assert(not pcall(error,"caught"))
local b=Instance.new("BindableEvent")
b.Event:Connect(function()
    error("listener failed")
end)
b:Fire()
task.defer(function() error("scheduled failure") end)
return 42"""
        for light in (False,True):
            rc,raw=isolated.capture(src,optimize=light,effects_only=light)
            self.assertEqual(rc,0,raw[-400:])
            stats=isolated.summarize(rc,raw)
            self.assertEqual(stats['status'],'return')
            self.assertEqual(stats['outcome'],'background_error')
            self.assertEqual(stats['background_errors'],2)
            self.assertEqual(stats['events']['callback_error'],1)
            self.assertEqual(stats['events']['task_error'],1)
            first=stats['first_background_error']
            self.assertEqual(first['event'],'callback_error')
            self.assertEqual(first['line'],4)
            self.assertGreater(first['callback_thread'],1)
            self.assertIn('listener failed',stats['reason'])
            meta={}
            isolated.include_background_errors(meta,stats)
            self.assertNotIn('listener failed',json.dumps(meta))
        rc,raw=isolated.capture(b'assert(not pcall(error, "caught"))')
        stats=isolated.summarize(rc,raw)
        self.assertEqual(stats['outcome'],'returned')
        self.assertEqual(stats['background_errors'],0)
        self.assertNotIn('first_background_error',stats)
        for tail,outcome in ((b'error("main failed")','unresolved'),
                             (b'pcall(loadstring,"return 1")','dynamic_load')):
            rc,raw=isolated.capture(b'task.spawn(function() error("child failed") end) '+tail)
            stats=isolated.summarize(rc,raw)
            self.assertEqual(stats['outcome'],outcome)
            self.assertEqual(stats['background_errors'],1)
            if outcome=='unresolved':
                self.assertIn('main failed',stats['reason'])

    def test_retry_preserves_background_failure(self):
        import time,json
        src=b"""local n=0 for i=1,5000 do n+=i end
task.spawn(function() error("child failed") end)
return n"""
        rc,out=isolated.capture(src,limit=40)
        self.assertEqual(rc,3)
        rc,out=isolated.retry_effects(src,rc,out,time.monotonic()+5)
        stats=isolated.summarize(rc,out)
        self.assertEqual(stats["outcome"],"background_error")
        self.assertEqual(stats["first_background_error"]["line"],2)
        header=json.loads(out.splitlines()[0])
        self.assertEqual(header["effects_retry"]["background_errors"],1)
        self.assertNotIn("child failed",json.dumps(header))

    def test_53_preview_and_thread(self):
        import json
        src=b"""local function run()
    print(11)
    local fn=load('return 99'..string.char(0,255))
    assert(fn==nil)
    coroutine.yield()
    loadstring(string.rep('x',9000))
end
local co=coroutine.create(run)
assert(coroutine.resume(co))
print(22)
assert(coroutine.resume(co))
assert(not pcall(load,nil))
load(function() print(333) end)
coroutine.wrap(function() print(44) end)()"""
        rc,out=isolated.capture(src,binary="logger53-linux")
        self.assertEqual(rc,0,out[-400:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual([(r['thread'],r['code']) for r in rows if r['event']=='output'],
                         [(2,'print(11)'),(1,'print(22)'),(3,'print(44)')])
        a,b,c=[r for r in rows if r['event']=='blocked']
        self.assertEqual((a['operation'],a['line'],a['thread'],a['preview']),('load',3,2,r'return 99\000\255'))
        self.assertEqual((b['operation'],b['source_bytes'],b['preview_bytes'],b['thread']),('loadstring',9000,8192,2))
        self.assertTrue(c['reader'])
        self.assertNotIn('preview',c)
        self.assertEqual(rows[-1]['thread'],1)

    def test_virtual_time(self):
        rc,out=isolated.capture(b"""local t=os.time()
local dt=DateTime.now().UnixTimestampMillis
local clock=os.clock()
assert(os.date("!%Y",0)=="1970" and os.time({year=1970,month=1,day=1,hour=0})==0)
assert(not pcall(os.time, "bad"))
task.wait(86402)
local current=os.time()
assert(current>=t+86402 and current<=t+86404 and os.clock()-clock>=86402)
assert(DateTime.now().UnixTimestampMillis>=dt+86402000)
local fmt="!%Y-%m-%d %H:%M:%S"
local date=os.date(fmt)
assert(date==os.date(fmt,current) or date==os.date(fmt,current+1))
local localdate=os.date()
assert(localdate==os.date(nil,current) or localdate==os.date(nil,current+1))
local wall=math.floor(tick())
assert(wall<=os.time(nil) and os.time(nil)<=wall+1)""")
        self.assertEqual(rc,0,out[-600:])

    def test_wall_time_between_frames(self):
        import json
        # Start the measured interval after both baselines. A scheduling
        # pause before DateTime.now() must not count toward that interval.
        src=b"""local dt=DateTime.now().UnixTimestampMillis
local frame=time()
local start=tick()
repeat until tick()-start>=0.003
assert(DateTime.now().UnixTimestampMillis>=dt+2 and time()==frame)
local clock=os.clock()
while true do end"""
        for light in (True,False):
            rc,out=isolated.capture(src,limit=1000000,effects_only=light)
            self.assertEqual(rc,3,out[-500:])
            last=json.loads(out.splitlines()[-1])
            self.assertEqual(last["reason"],"instruction budget")
            self.assertGreater(last["wall_reads"],2)
            self.assertEqual(last["clock_reads"],1)
            self.assertEqual(last["frame_reads"],2)
            self.assertLess(last["last_wall_step"],last["last_clock_step"])

    def test_curve_length_wait_and_nested_write(self):
        src=b"""local c=Instance.new("FloatCurve")
local signal=c:GetPropertyChangedSignal("Length")
local hit=false
task.spawn(function()
    signal:Wait()
    hit=true
end)
signal:Once(function() assert(c:SetKeys({})==0) end)
local result=c:InsertKey(FloatCurveKey.new(1,2))
assert(result[1] and result[2]==0 and c.Length==0)
task.wait()
assert(hit)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-600:])
            self.assertNotIn(b'"event":"callback_error"',out)

    def test_nested_unwind_and_annotated_error(self):
        import json
        src=b"""local r=Random.new(11)
local function raise(v) error(v,0) end
local function forward(v) raise(v+1) end
local function guarded(v)
 local keep=r:NextInteger(13,13)
 local ok, e=pcall(forward,v)
 if ok then print("wrong") end
 if keep==13 then print("keep") end
 if e==8 then print("error") end
 return e+keep
end
local x=r:NextInteger(7,7)
local ok,q=pcall(guarded,x)
if q==21 then print("sum") end
local function format(v) error(v) end
local t=r:NextInteger(65,65)
local ok2,msg=pcall(format,string.char(t))
if msg=="A" then print("different") end
if t==65 then print("kept") end
local w=coroutine.wrap(function()error(42,0)end)
local z=r:NextInteger(1,1)
local good,err=pcall(w)
if good then print("wrong2") end
if z==1 then print("live") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-420:])
            rows=list(map(json.loads,out.splitlines()))
            x,keep,t,z=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r.get("inputs") for r in rows if r["event"]=="condition"]
            self.assertEqual(checks,[None,[keep],[x],[x,keep],None,[t],None,[z]])

    def test_protected_coroutine_slots_and_unwind(self):
        import json
        src=b"""local r=Random.new(12)
local x=r:NextInteger(3,3)
local y=r:NextInteger(8,8)
local z=r:NextInteger(4,4)
local function fail(n)
 y=n+2
 z=4
 error(n,0)
end
local ok,err=pcall(fail,x)
if ok then print("bad") end
if err==3 then print("error") end
if x==3 then print("live") end
if y==5 then print("write") end
if z==4 then print("new") end
local run=coroutine.wrap(function(a)
 local v=coroutine.yield(a+3)
 return v+1
end)
local t=r:NextInteger(2,2)
local good,a=pcall(run,t)
if good then print("ok") end
if a==5 then print("a") end
if t==2 then print("live2") end
local v=r:NextInteger(5,5)
local good2,b=pcall(run,v)
if good2 then print("ok2") end
if b==6 then print("b") end
if v==5 then print("live3") end
local co=coroutine.create(function(val) return val+7 end)
local good3,active,c=pcall(coroutine.resume,co,v)
if good3 then print("outer") end
if active then print("inner") end
if c==12 then print("sum") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-420:])
            rows=list(map(json.loads,out.splitlines()))
            x,y,z,t,v=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r.get("inputs") for r in rows if r["event"]=="condition"]
            self.assertEqual(checks,[None,[x],[x],[x],None,None,[t],[t],None,[v],[v],None,None,[v]])

    def test_late_yield_tail(self):
        import json
        src=b"""local worker=coroutine.wrap(function()
    for i=1,112 do coroutine.yield(false,nil,i) end
end)
for i=1,112 do local a,b=worker() end
worker()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-400:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual(sum(r.get("outcome")=="yielded" for r in rows),32)
        late=rows[-1]["late_yields"]
        self.assertEqual([r["index"] for r in late],list(range(49,113)))
        self.assertTrue(all(r["result_count"]==3 and r["requested_results"]==2 and
                            r["wrapped"] and len(r["type_ids"])==3 for r in late))

    def test_wrap_varargs_after_yield(self):
        import json
        src=b"""local r=Random.new(3)
local wrapped=coroutine.wrap(function(fixed,...)
    coroutine.yield(nil,42)
    local a,b=...
    return fixed+b,a,nil
end)
local first,second=wrapped(2,5,r:NextInteger(3,3))
local value,constant=wrapped()
if value==5 then print("sum") end
if constant==5 then print("literal") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-400:])
            rows=list(map(json.loads,out.splitlines()))
            calls=[r for r in rows if r.get("wrapped")]
            self.assertEqual([r["result_count"] for r in calls],[2,3])
            self.assertEqual([r["requested_results"] for r in calls],[2,2])
            self.assertEqual(calls[0]["result_types"],["nil","number"])
            self.assertEqual(calls[1]["result_types"],["number","number","nil"])
            linked=[r for r in rows if r.get("input_expression")]
            self.assertEqual(len(linked),1)
            self.assertIn("NextInteger",linked[0]["input_expression"])

    def test_task_arguments_preserve_slots(self):
        import json
        src=b"""local caller=coroutine.running()
local function values() return "a",nil,3,false,"",5,true,nil end
local function worker(sender,packed,...)
 assert(sender==caller and packed.n==8 and select("#",...)==8)
 for i=1,packed.n do assert(packed[i]==select(i,...)) end
end
task.spawn(worker,caller,table.pack(values()),values())
task.defer(worker,caller,table.pack(values()),values())
task.delay(0,worker,caller,table.pack(values()),values())
task.spawn(function() error("child example") end)
print("parent returned")"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            scheduled=[r for r in rows if r["event"]=="task_schedule"]
            self.assertIn("coroutine.running()",scheduled[0]["code"])
            self.assertEqual([r["argument_count"] for r in scheduled],[10,10,10,0])
            actual=[r for r in rows if r["event"]=="task_begin"]
            for r in actual:
                self.assertEqual(r["argument_count"],next(t["argument_count"] for t in scheduled if t["task_thread"]==r["task_thread"]))
            self.assertEqual(len(actual),4)
            errors=[r for r in rows if r["event"]=="task_error"]
            self.assertEqual(len(errors),1)
            self.assertIn("child example",errors[0]["code"])
            self.assertEqual(rows[-1]["event"],"return")

    def test_comparison_as_yielded_boolean(self):
        import json
        src=b"""local r=Random.new(4)
local a={value=r:NextInteger(12,12)}
local b={value=r:NextInteger(19,19)}
local run=coroutine.wrap(function(t,u,...)
 assert(select("#",...)==2)
 coroutine.yield()
 coroutine.yield(t.value==12,t.value+u.value,u.value)
end)
run(a,b,nil,nil)
local ok,result=run()
if ok then print("flag") end
if result==31 then print("number") end
if a.value==12 then print("a") end
if b.value==19 then print("b") end
local cmp=a.value>=b.value
if cmp then print("wrong") end
local eq=a.value~=12
if eq then print("wrong2") end
local constant=false
if constant then print("wrong3") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-450:])
            rows=list(map(json.loads,out.splitlines()))
            a,b=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            self.assertEqual([r.get("inputs") for r in checks[:6]],[None,[a],[a],[a,b],[a],[b]])
            self.assertIn("== 12",checks[2]["input_expression"])
            self.assertEqual([r.get("inputs") for r in checks[6:10]],[[a,b],[a,b],[a],[a]])
            self.assertTrue(all(not r.get("inputs") for r in checks[10:]))

    def test_failed_resume_caller_and_argument_slots(self):
        import json
        src=b"""local r=Random.new(4)
local function inner(v)
 local co=coroutine.create(function() error("expected",0) end)
 local ok,message=coroutine.resume(co)
 if v==33 then print("prior") end
 local again=coroutine.resume(co)
 if v==33 then print("dead") end
 return v+1
end
local z=inner(r:NextInteger(33,33))
if z==34 then print("upper") end
local function roundtrip(v)
 local fn=coroutine.wrap(function()coroutine.yield() end)
 local a,b=fn()
 if v==45 then print("prior2") end
 local c,d=fn()
 if v==45 then print("after") end
 return v+1
end
local z2=roundtrip(r:NextInteger(45,45))
if z2==46 then print("upper2") end
local function work(...)
    coroutine.yield(nil)
end
local fn=coroutine.wrap(work)
fn(nil,false,1,nil,"x",{},work,5,nil)
fn()
local co=coroutine.create(work)
coroutine.resume(co,1,nil,false)
coroutine.resume(co,nil)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-450:])
            rows=list(map(json.loads,out.splitlines()))
            x,y=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            self.assertEqual([r.get("inputs") for r in rows if r["event"]=="condition"],[[x]]*3+[[y]]*3)
            calls=[r for r in rows if r["event"]=="coroutine_resume"][-4:]
            self.assertEqual([c["argument_count"] for c in calls],[9,0,3,1])
            self.assertEqual([c["argument_types"] for c in calls],
                [["nil","boolean","number","nil","string","table","function","number"],[],
                 ["number","nil","boolean"],["nil"]])
            self.assertEqual([c["result_count"] for c in calls],[1,0,1,0])

    def test_yield_in_nested_frame(self):
        import json
        src=b"""local rng=Random.new(4)
local function helper(x)
    local value=coroutine.yield(x+2)
    return value+1
end
local wrapped=coroutine.wrap(function(x)
    local y=helper(x)
    return x+y
end)
local first=wrapped(rng:NextInteger(3,3))
if first==5 then print("yield") end
local final=wrapped(rng:NextInteger(7,7))
if final==11 then print("return") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            links=[r for r in rows if r.get('input_expression')]
            self.assertEqual([len(r['inputs']) for r in links],[1,2],rows[-1].get('input_history'))
            self.assertEqual(rows[-1]['coroutine_outputs'],2)

    def test_wrap_yield_sources(self):
        import json
        src=b"""local r=Random.new(11)
local wrapped=coroutine.wrap(function(x)
    local y=coroutine.yield(false,x+1)
    return x+y
end)
local a=r:NextInteger(3,3)
local flag,b=wrapped(a)
if b==4 then print("yield") end
local c=wrapped(r:NextInteger(6,6))
if c==9 then print("return") end
if a==3 then print("caller") end
assert(flag==false)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            links=[r for r in rows if r.get('input_expression')]
            self.assertEqual([len(r['inputs']) for r in links],[1,2,1],rows[-1].get('input_history'))
            self.assertEqual(rows[-1]['coroutine_outputs'],2)
            self.assertEqual(rows[-1]['coroutine_inputs'],2)

    def test_resume_yield_sources(self):
        import json
        src=b"""local r=Random.new(11)
local co=coroutine.create(function(x)
    local y=coroutine.yield(x+1)
    return x+y
end)
local a=r:NextInteger(3,3)
local ok,b=coroutine.resume(co,a)
if b==4 then print("yield") end
local ok2,c=coroutine.resume(co,r:NextInteger(6,6))
if c==9 then print("return") end
if a==3 then print("caller") end
local failed=coroutine.create(function(x) error(x) end)
local good,err=coroutine.resume(failed,a)
if err==3 then print("failed") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            links=[r for r in rows if r.get('input_expression')]
            self.assertEqual([len(r['inputs']) for r in links],[1,2,1],(links,rows[-1].get('input_history')))
            self.assertEqual(rows[-1]['coroutine_outputs'],2)
            self.assertGreaterEqual(rows[-1]['coroutine_inputs'],2)

    def test_completed_timer_does_not_stop_delayed_job(self):
        import json
        src=b"""task.spawn(function()
            for i=1,16384 do task.wait() end
        end)
        task.delay(300,function() print("after timer") end)
        return 7"""
        rc,out=isolated.capture(src,limit=2000000)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual(rows[-1]['event'],'return')
        self.assertIn('print("after timer")',[r['code'] for r in rows if r['event']=='output'])

    def test_background_timer_window(self):
        import json
        for count in (300,20000):
            src=f"""task.spawn(function()
                for i=1,{count} do task.wait() end
                print("complete")
            end)
            task.delay(2,function() print("late") end)
            return 42""".encode()
            rc,out=isolated.capture(src,limit=2000000)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            end=rows[-1]
            self.assertGreater(end['omitted_waits'],0)
            self.assertLess(len(rows),120)
            self.assertIn(b'late',out)
            if count==300:
                self.assertEqual(end['event'],'return')
                self.assertIn(b'complete',out)
            else:
                self.assertEqual(end['event'],'suspended')
                self.assertTrue(end['main_returned'])
                self.assertEqual(end['main_result'],'42')
                self.assertEqual(end['pending_jobs'],1)
                self.assertEqual(end['timer_thread'],next(r['task_thread'] for r in rows if r['event']=='task_wait'))
                self.assertEqual(end['consecutive_waits'],16384)
                self.assertAlmostEqual(end['timer_interval'],1/60)
                self.assertGreater(end['timer_due'],end['virtual_time'])

    def test_vector_runtime_text(self):
        import json
        src=b"""local v=Vector3.new(100000, 1/0, 0/0)
local w=Vector2.new(-0,-1/0)
assert(tostring(v)=="100000, inf, nan")
assert(tostring(w)=="-0, -INF")
assert(tostring(Vector2.new(1/0,0/0))=="INF, NAN")
local a=Vector3.new(3,4,0)
local b=Vector3.new(0,0,1)
assert(a.Magnitude==5 and a.Unit==vector.normalize(a))
assert(a:Cross(b)==vector.cross(a,b))
assert(a:Lerp(b,.25)==vector.lerp(a,b,.25))
for i=1,32 do assert(tostring(a)=="3, 4, 0") end
print(v,w)"""
        for light in (False,True):
            rc,out=isolated.capture(src,optimize=light,effects_only=light)
            self.assertEqual(rc,0,out[-700:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertTrue(any('Vector3.new(1e+05, (1/0), (0/0))' in r.get('code','') for r in rows))
            calc=[r for r in rows if r["event"]=="calculation"]
            self.assertEqual(sum(bool(r.get("sample_limit")) for r in calc),1)
            self.assertTrue(any(r.get("scalar_result")=='"100000, inf, nan"' for r in calc))
            self.assertTrue(any(r['code'].endswith('.Magnitude') and r['scalar_result']=='5' for r in calc))
            cross=next(r for r in calc if ':Cross(' in r['code'])
            self.assertEqual(cross['scalar_result'],'Vector3.new(4, -3, 0)')
            self.assertEqual(len(cross['inputs']),2)
            self.assertTrue(any('.Unit' in r['code'] for r in calc))

    def test_path_signal_and_extrema(self):
        src=b"""local p=Instance.new("Path2D")
local ok,err=pcall(function() return p:GetBoundingRect() end)
assert(not ok and string.find(err,"invalid parent",1,true))
p.Parent=Instance.new("Frame")
local event=p.ControlPointChanged
assert(event==p.ControlPointChanged)
local woke=false
task.spawn(function() event:Wait() woke=true end)
local a=Path2DControlPoint.new(UDim2.new(),UDim2.new(),UDim2.fromOffset(0,120))
local b=Path2DControlPoint.new(UDim2.fromOffset(100,0),UDim2.fromOffset(0,240),UDim2.new())
local once=0
event:Once(function(...) assert(select("#",...)==0) once+=1 end)
p.Thickness=4
p:SetControlPoints({a,b})
local rect=p:GetBoundingRect()
assert(rect.Min==Vector2.new(-2.5,-2.5))
assert(rect.Max==Vector2.new(102.5,141.06405639648438))
p.Thickness=0
assert(p:GetBoundingRect().Max==Vector2.new(100,138.56405639648438))
for _,t in ipairs({0.1,0.5,1,1.5,2,3,4,5,10,50,100}) do
    p.Thickness=t
    local pad=(p.Thickness+1)*0.5
    assert(p:GetBoundingRect().Min==Vector2.new(-pad,-pad))
end
p.Thickness=0
task.wait()
assert(woke and once==1)
assert(not pcall(function() p.ControlPointChanged=3 end))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-700:])
            self.assertNotIn(b'"event":"callback_error"',out)

    def test_frame_order_and_vertical(self):
        src=b"""local x,y,z=math.rad(30),math.rad(45),math.rad(60)
local a,b,c=CFrame.Angles(x,0,0),CFrame.Angles(0,y,0),CFrame.Angles(0,0,z)
local order=Enum.RotationOrder
assert(CFrame.Angles(x,y,z)==a*b*c)
assert(CFrame.fromOrientation(x,y,z)==b*a*c)
assert(CFrame.fromEulerAngles(x,y,z,order.XZY)==a*c*b)
assert(CFrame.fromEulerAngles(x,y,z,order.YZX)==b*c*a)
assert(CFrame.fromEulerAngles(x,y,z,order.ZXY)==c*a*b)
assert(CFrame.fromEulerAngles(x,y,z,order.ZYX)==c*b*a)
local p=Vector3.new(1,2,3)
local f=CFrame.new(p,p+Vector3.yAxis)
assert(f.UpVector==Vector3.xAxis and f.LookVector==Vector3.yAxis)
assert(f==CFrame.lookAt(p,p+Vector3.yAxis))
assert(f==CFrame.lookAlong(p,Vector3.yAxis))
assert(CFrame.lookAlong(p,Vector3.yAxis,Vector3.zAxis).UpVector==Vector3.zAxis)
assert(CFrame.lookAlong(p,Vector3.new(.01,1,0)).UpVector.X<0)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-600:])

    def test_scheduled_thread_expressions(self):
        import json
        src=b"""local co=coroutine.create(function(a)
    assert(a==1)
    local x=coroutine.yield()
    assert(x==2)
end)
assert(task.spawn(co,1)==co)
assert(task.spawn(co,2)==co)
task.delay(0.1,coroutine.running(),3)
assert(coroutine.yield()==3)
task.defer(coroutine.running(),4)
assert(coroutine.yield()==4)
print("done")"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-500:])
        events=list(map(json.loads,out.splitlines()))
        calls=[r["code"] for r in events if r["event"]=="task_schedule"]
        self.assertEqual(calls,["local worker = task.spawn(coroutine.create(callback1), 1)",
            "task.spawn(worker, 2)","local worker2 = task.delay(0.1, coroutine.running(), 3)",
            "task.defer(coroutine.running(), 4)"])
        self.assertEqual([r["code"] for r in events if r["event"]=="output"],['print("done")'])

    def test_self_defer(self):
        src=b"""local me=coroutine.running()
assert(type(me)=="thread")
task.defer(me, "ready", 123)
local a,b=coroutine.yield()
assert(a=="ready" and b==123 and coroutine.running()==me)
local seen=false
task.spawn(function()
    task.defer(coroutine.running(),true)
    seen=coroutine.yield()
end)
task.wait()
assert(seen)
print("done")"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-500:])
        self.assertIn(b'done',out)
        self.assertNotIn(b'task_error',out)
        self.assertNotIn(b'task_manual',out)
