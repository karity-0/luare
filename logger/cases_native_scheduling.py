from flow import summarize


class SchedulingCases:
    def test_copied_properties_queries_and_signals(self):
        self.trace("""local p=Instance.new("Part")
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
assert(not sub.Connected)""")

    def test_signal_batch_and_event_payloads(self):
        self.trace("""local b=Instance.new("BindableEvent")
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
assert(not pcall(e.FireServer,e,{[true]=4}))""")

    def test_deferred_signal_arguments(self):
        self.trace("""local b=Instance.new("BindableEvent")
local seen=0
b.Event:Once(function(x,y,z)assert(y==nil) seen=x+z end)
b:Fire(2,nil,5)
b:Fire(5,nil,6)
assert(seen==0)
task.wait()
assert(seen==7)""","--deferred-signals")

    def test_property_signal_and_enum_keys(self):
        self.trace("""local obj=Instance.new("ObjectValue")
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
assert(not pcall(Enum.Axis.X.IsA,Enum.Axis.X,nil))""")

    def test_service_lifetime_and_missing_arguments(self):
        self.trace("""local p=game:GetService("Players")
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
assert(#f:GetDescendants()==2)""")

    def test_flow_background_failure(self):
        self.trace("""pcall(error,"caught")
task.spawn(function() error("first") end)
task.defer(function() error("second") end)
return 42""","--summary")
        report=summarize(self.rows)
        self.assertEqual(report["status"],"return")
        self.assertEqual(report["background_errors"],2)
        self.assertEqual(report["first_background_error"]["line"],2)
        self.assertNotIn("code",report["first_background_error"])

    def test_task_finished_thread_arguments(self):
        self.trace("""
            local hits=0
            for i,method in ipairs({task.spawn,task.defer,task.delay}) do
                local function start(thread,...)
                    if i==3 then return method(0,thread,...) end
                    return method(thread,...)
                end
                local t=coroutine.create(function() hits+=1 end)
                assert(coroutine.resume(t))
                assert(start(t)==t and coroutine.status(t)=="dead")
                assert(not pcall(start,t,42))
                local u=coroutine.create(function() hits+=100 end)
                task.cancel(u)
                assert(start(u)==u and coroutine.status(u)=="dead")
                local failed=coroutine.create(function() error("fixture",0) end)
                assert(not coroutine.resume(failed))
                assert(pcall(start,failed)==(i~=1))
                task.wait()
                assert(not coroutine.close(failed))
            end
            assert(hits==3)
        """)
        self.assertEqual(sum(r["event"]=="task_inactive" for r in self.rows),8)

    def test_frame_order_and_vertical(self):
        self.trace("""local x,y,z=math.rad(30),math.rad(45),math.rad(60)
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
assert(CFrame.lookAlong(p,Vector3.new(.01,1,0)).UpVector.X<0)""")

    def test_linked_transform_signals(self):
        self.trace("""local p=Instance.new("Part")
local events={}
p.Changed:Connect(function(k) table.insert(events,k) end)
local seen=0
p:GetPropertyChangedSignal("Position"):Connect(function()
    assert(p.Position==p.CFrame.Position)
    seen+=1
end)
p.CFrame=CFrame.new(5,0,0)
assert(seen==1 and #events==2)
p.CFrame=CFrame.new(5,0,0)
assert(seen==1 and #events==2)
p.Orientation=Vector3.new(0,90,0)
assert((p.CFrame.LookVector+Vector3.xAxis).Magnitude<.0001)
assert(seen==1)
p.Position=Vector3.one
assert(seen==2)
print(p.Position,p.CFrame)""")
        self.assertFalse(any(r["event"]=="callback_error" for r in self.rows))
        self.assertFalse(any(r["event"]=="write" and ".Rotation =" in r["code"] for r in self.rows))

    def test_linked_color_signal_wait(self):
        self.trace("""local p=Instance.new("Part")
local hits=0
p:GetPropertyChangedSignal("Color"):Connect(function() hits+=1 end)
p.BrickColor=BrickColor.Red()
assert(p.Color==Color3.fromRGB(196,40,28))
p.Color=Color3.fromRGB(196,40,28)
assert(hits==1)
task.defer(function() p.Color=Color3.fromRGB(0,255,0) end)
p:GetPropertyChangedSignal("BrickColor"):Wait()
assert(p.BrickColor.Number==1020)
print(p.BrickColor)""")
        self.assertTrue(any(" = part.BrickColor" in r.get("code","") for r in self.rows))

    def test_curve_length_signals(self):
        self.trace("""local c=Instance.new("FloatCurve")
local sizes,changed={},0
c:GetPropertyChangedSignal("Length"):Connect(function(...)
    assert(select("#",...)==0)
    table.insert(sizes,c.Length)
end)
c.Changed:Connect(function(name)
    assert(name=="Length")
    changed+=1
end)
local a=FloatCurveKey.new(0,1)
local b=FloatCurveKey.new(2,3)
assert(c:SetKeys({a,a})==1)
assert(c:SetKeys({b})==1)
local r=c:InsertKey(a)
assert(r[1] and r[2]==0)
assert(not c:InsertKey(b)[1])
assert(c:RemoveKeyAtIndex(1,0)==0)
assert(c:RemoveKeyAtIndex(1,2)==2)
assert(changed==3 and table.concat(sizes,",")=="1,2,0")
return c.Length""")
        self.assertEqual(self.rows[-1]["code"],"return 0")
        self.assertFalse(any(r["event"]=="callback_error" for r in self.rows))
        self.assertEqual(sum(r.get("action")=="Change" for r in self.rows),3)

    def test_calendar_virtual_time(self):
        self.trace("""local a=DateTime.now()
task.wait(2)
assert(DateTime.now().UnixTimestampMillis-a.UnixTimestampMillis==2000)""")

    def test_child_nested_wait(self):
        self.trace("""local a=Instance.new("Folder")
a.ChildAdded:Once(function(x)
    x.Name="Ready"
    local other=a.ChildAdded:Wait()
    print(other.Name)
end)
task.defer(function()
    Instance.new("Part",a)
    Instance.new("Frame",a)
end)
return a:WaitForChild("Ready").Name""")
        self.assertEqual(self.rows[-1]["code"],'return "Ready"')
        self.assertIn('print("Frame")',[r["code"] for r in self.rows])
        self.assertFalse(any(r["event"]=="task_pending" for r in self.rows))

    def test_wait_for_direct_child(self):
        self.trace("""local p=Instance.new("Folder")
local nest=Instance.new("Folder",p)
local deep=Instance.new("Part",nest)
local wait=p.WaitForChild
assert(wait(p,"Part",0)==nil)
local x=Instance.new("Part",p)
return p:WaitForChild("Part")==x,wait(p,"Part",0)==x""")
        self.assertEqual(self.rows[-1]["code"],"return true, true")
        self.assertFalse(any(r["event"]=="task_wait" for r in self.rows))

    def test_wait_for_named_child_and_timeout(self):
        for mode in ("--summary","--flow"):
            self.trace("""local p=Instance.new("Folder")
local other=Instance.new("Folder")
local x=Instance.new("Part",other)
task.delay(0.5,function() x.Name="Target" end)
task.delay(1,function() x.Parent=p end)
local first=p:WaitForChild("Target",0.75)
local second=p:WaitForChild("Target",1)
return first,second==x""",mode)
            self.assertEqual(self.rows[-1]["code"],"return nil, true")
            a,b=[r for r in self.rows if r["event"]=="task_resume"]
            self.assertTrue(a["timed_out"])
            self.assertEqual((a["virtual_time"],b["virtual_time"]),(.75,1))
            self.assertEqual(a["parent_id"],b["parent_id"])
            self.assertEqual(b["child_name"],"Target")
            self.assertGreater(b["child_id"],0)

    def test_wait_for_child_order_and_identity(self):
        self.trace("""local p=Instance.new("Folder")
local found
local function read(i,t)
    local c=p:WaitForChild("foo",t)
    if not found then found=c end
    print(i,c==found)
end
task.spawn(read,1)
task.spawn(read,2,8)
task.spawn(read,3,1)
local h=task.spawn(read,4)
local x=Instance.new("Part",p)
x.Name="foo"
x.Parent=nil
task.cancel(h)
Instance.new("Part",p).Name="foo"
task.wait()
return found==x""")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],
                         ["print(1, true)","print(2, true)","print(3, true)"])
        self.assertEqual(self.rows[-1]["code"],"return true")

    def test_wait_for_child_no_arrival(self):
        self.trace("""local p=Instance.new("Folder")
local h=task.spawn(function() p:WaitForChild("Box",2) print("cancelled") end)
task.cancel(h)
task.defer(function() p:Destroy() end)
return p:WaitForChild("Box")""",status=1)
        pending,=[r for r in self.rows if r["event"]=="task_pending"]
        self.assertEqual(pending["child_name"],"Box")
        self.assertEqual(self.rows[-1]["event"],"suspended")
        self.assertFalse(any(r["event"]=="output" for r in self.rows))

    def test_wait_for_child_constructor(self):
        self.trace("""local p=Instance.new("Folder")
task.defer(function() Instance.new("Part",p) end)
local x=p:WaitForChild("Part")
return x==p:FindFirstChild("Part")""")
        self.assertEqual(self.rows[-1]["code"],"return true")

    def test_signal_wait_root(self):
        for mode in ("--flow","--summary"):
            self.trace("""local b=Instance.new("BindableEvent")
b:Fire("old")
task.delay(1,function() b:Fire("ok",nil,3,nil) end)
return b.Event:Wait()""",mode)
            self.assertEqual(self.rows[-1]["code"],'return "ok", nil, 3, nil')
            wake,=[r for r in self.rows if r["event"]=="task_resume"]
            self.assertEqual((wake["task_thread"],wake["fire"],wake["virtual_time"]),(1,2,1))

    def test_signal_wait_many(self):
        self.trace("""local b=Instance.new("BindableEvent")
local other=Instance.new("BindableEvent")
local function reader(i)
    local first=b.Event:Wait()
    print(i,first)
    print(i,select("#",b.Event:Wait()))
end
task.spawn(reader,1)
task.spawn(reader,2)
local h=task.spawn(reader,3)
task.cancel(h)
other:Fire(0)
b.Event:Once(function() b:Fire("nested") end)
b:Fire(42)
task.wait()
b:Fire()""")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],
            ["print(1, 42)","print(2, 42)","print(1, 0)","print(2, 0)"])
        self.assertFalse(any(r["event"]=="task_pending" for r in self.rows))

    def test_signal_no_delivery(self):
        self.trace("""local b=Instance.new("BindableEvent")
task.spawn(function() b.Event:Wait() print("unexpected") end)
b:Destroy()
b:Fire()
return 7""")
        self.assertEqual(self.rows[-1]["code"],"return 7")
        self.assertEqual(sum(r["event"]=="task_pending" for r in self.rows),1)
        self.assertFalse(any(r["event"]=="output" for r in self.rows))
        self.trace('local b=Instance.new("BindableEvent") return b.Event:Wait()',status=1)
        self.assertEqual(self.rows[-2]["event"],"task_pending")
        self.assertEqual(self.rows[-1]["event"],"suspended")

    def test_signal_explicit_resume(self):
        self.trace("""local b=Instance.new("BindableEvent")
local co=task.spawn(function() print(b.Event:Wait()) coroutine.yield() print("unexpected") end)
assert(coroutine.resume(co,9))
b:Fire(1)
return 7""")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],["print(9)"])
        self.assertFalse(any(r["event"]=="task_pending" for r in self.rows))

    def test_script_entry_thread(self):
        rows=self.trace("""local me=coroutine.running()
assert(type(me)=="thread" and coroutine.status(me)=="running")
task.defer(me,7)
local result=coroutine.yield()
assert(coroutine.running()==me)
return result""")
        self.assertEqual(rows[-1],"return 7")

    def test_task_clock(self):
        src="""task.spawn(function(x,y,z) print(x,y,z) task.wait(1) print("later") end,"start",nil,3)
task.defer(function() print("first") end)
task.defer(function() print("second") end)
print("parent")
local dt=task.wait(0.25)
print(dt)
return 42"""
        for mode in ("--flow","--summary"):
            self.trace(src,mode)
            self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],
                ['print("start", nil, 3)','print("parent")','print("first")','print("second")','print(0.25)','print("later")'])
            self.assertEqual([r["virtual_time"] for r in self.rows if r["event"]=="task_resume"],[.25,1])
            self.assertEqual(self.rows[-1]["code"],"return 42")

    def test_task_cancel_error_and_yield(self):
        self.trace("""local h=task.delay(1,print,"never")
task.cancel(h)
assert(coroutine.status(h)=="dead")
task.defer(function() error("broken") end)
task.spawn(function() coroutine.yield() print("never") end)
local co=coroutine.create(function(a) task.wait() print(a) end)
assert(task.spawn(co,123)==co)
task.defer(print,"next")""")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],['print("next")','print(123)'])
        for kind in ("task_error","task_cancel","task_yield"):
            self.assertEqual(sum(r["event"]==kind for r in self.rows),1)

    def test_manual_resume_replaces_pending_wake(self):
        self.trace("""local co=task.spawn(function()
            task.wait(2)
            coroutine.yield()
            print("stale")
        end)
        assert(coroutine.resume(co))
        task.wait(3)
        return coroutine.status(co)""")
        self.assertEqual(self.rows[-1]["code"],'return "suspended"')
        self.assertFalse(any(r["event"]=="output" for r in self.rows))
        self.assertEqual(sum(r["event"]=="task_manual" for r in self.rows),1)

    def test_cancel_unscheduled_and_closed_waiters(self):
        self.trace("""local fresh=coroutine.create(function() error("never") end)
local h=task.spawn(function() coroutine.yield(4,nil,7) end)
for _,co in ipairs({fresh,h}) do
    task.cancel(co)
    assert(coroutine.status(co)=="dead" and not coroutine.resume(co))
end
local parked=task.spawn(function() coroutine.yield() end)
assert(coroutine.close(parked))
assert(coroutine.close(parked))
local event=Instance.new("BindableEvent")
local waiting=task.spawn(function() event.Event:Wait() error("stale") end)
assert(coroutine.close(waiting))
event:Fire()
local err={}
local failed=coroutine.create(function() error(err) end)
assert(not coroutine.resume(failed))
local ok,msg=coroutine.close(failed)
assert(not ok and msg==err)
assert(not pcall(coroutine.close) and not pcall(task.cancel,nil))
return "ok" """)
        self.assertEqual(self.rows[-1]["code"],'return "ok"')
        codes=[r["code"] for r in self.rows if r["event"]=="task_cancel"]
        self.assertEqual(len(codes),4)
        self.assertTrue(codes[0].startswith("task.cancel(coroutine.create(callback"))
        self.assertTrue(codes[2].startswith("coroutine.close(worker"))
        self.assertFalse(any(r["event"]=="task_error" for r in self.rows))

    def test_task_resume_and_cancel_waiting(self):
        self.trace("""local h=task.spawn(function() task.wait() print("cancelled") end)
task.cancel(h)
local co=task.spawn(function() print(coroutine.yield()) end)
task.defer(co,7,nil,9)
task.defer(function() task.wait(2) error("later") end)
return "root" """)
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],['print(7, nil, 9)'])
        self.assertEqual(self.rows[-1]["code"],'return "root"')
        self.assertEqual(sum(r["event"]=="task_error" for r in self.rows),1)

    def test_native_task_names(self):
        lines=self.trace('local log=print; print=warn; task.defer(log,"value"); task.delay(1,warn)')
        self.assertIn('local worker = task.defer(print, "value")',lines)
        self.assertIn('local worker2 = task.delay(1, warn)',lines)
        self.assertIn('print("value")',lines)

    def test_external_history_and_cross_thread(self):
        self.trace("""local opts={}
opts.self=opts
opts.key="old"
local first=game:Read(opts)
opts.key="new"
opts.ref=first
task.defer(function() game:Read(opts) end)""")
        a,b=[r for r in self.rows if r.get("external")]
        self.assertIn(a["seq"],b["inputs"])
        self.assertNotEqual(a["thread"],b["thread"])
        self.assertTrue(all(i<r["seq"] for r in self.rows for i in r.get("inputs",())))
        self.assertFalse(any("new" in self.rows[i-1]["code"] for i in a["inputs"]))

    def test_bindable_callback_error_and_yield(self):
        text=self.trace("""
local bus=Instance.new("BindableEvent")
bus.Event:Connect(function() error("listener failure") end)
bus.Event:Connect(function() coroutine.yield() error("not resumed") end)
bus.Event:Connect(function(arg) print(arg) end)
bus:Fire("continued")
return "done"
""","--summary")
        self.assertEqual(text[-1],'return "done"')
        self.assertIn('print("continued")',text)
        self.assertTrue(any("listener failure" in s for s in text))
        self.assertFalse(any("not resumed" in s for s in text))
        self.assertEqual(sum(r["event"]=="callback_yield" for r in self.rows),1)
        self.assertEqual(sum(r["event"]=="callback_error" for r in self.rows),1)

    def test_reentrant_once_and_lifetime(self):
        text=self.trace("""
local bus=Instance.new("BindableEvent")
local hits=0
local once,peer
once=bus.Event:Once(function()
    assert(not once.Connected)
    peer:Disconnect()
    hits+=1
    bus:Fire()
    bus.Event:Connect(function() hits+=5 end)
end)
peer=bus.Event:Connect(function() hits+=100 end)
bus:Fire()
assert(hits==1)
bus:Fire()
bus:Destroy()
bus:Fire()
return hits
""")
        self.assertEqual(text[-1],"return 6")
        self.assertFalse(any(r["event"]=="callback_error" for r in self.rows))

    def test_value_wait_and_reentry(self):
        self.trace("""local v=Instance.new("NumberValue")
v.Changed:Connect(function(n) print(n) end)
v:GetPropertyChangedSignal("Value"):Once(function() v.Value=11 end)
v.Name="weight"
task.defer(function() v.Value=10 end)
return v.Changed:Wait()""")
        self.assertEqual(self.rows[-1]["code"],"return 10")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],["print(11)","print(10)"])
        self.assertFalse(any(r["event"]=="callback_error" for r in self.rows))

    def test_change_wait_no_arguments(self):
        self.trace("""local x=Instance.new("Folder")
task.defer(function() x:SetAttribute("flag",true) end)
return select("#",x:GetAttributeChangedSignal("flag"):Wait())""")
        self.assertEqual(self.rows[-1]["code"],"return 0")

    def test_signal_change_and_lifetime(self):
        text=self.trace("""
        local holder=Instance.new("Folder")
        local child=Instance.new("Part",holder)
        local counter=0
        local function handle() counter+=1 end
        local sig=child:GetAttributeChangedSignal("a")
        local conn=sig:Connect(handle)
        local once=child.Changed:Once(handle)
        child:SetAttribute("a",true)
        child:SetAttribute("a",true)
        print(sig==child:GetAttributeChangedSignal("a"),typeof(sig),typeof(conn),conn.Connected)
        local ok=pcall(function() conn.Connected=false end)
        conn:Disconnect() conn:Disconnect()
        child:SetAttribute("a",false)
        print(ok,conn.Connected,once.Connected)
        holder:ClearAllChildren()
        return once.Connected,counter""")
        self.assertIn('print(true, "RBXScriptSignal", "RBXScriptConnection", true)',text)
        self.assertIn("print(false, false, true)",text)
        self.assertEqual(text[-1],"return false, 1")
        self.assertEqual(sum(r["event"]=="callback_begin" for r in self.rows),1)
        auto=[r["connection"] for r in self.rows if r.get("action")=="Destroy"]
        self.assertEqual(auto,[next(r["connection"] for r in self.rows if r.get("action")=="Once")])
        callback=next(r["callback_id"] for r in self.rows if r["event"]=="callback")
        self.assertEqual([r["callback_id"] for r in self.rows if r.get("action") in ("Connect","Once")],[callback,callback])

    def test_frame_calls_resume_and_protected_unwind(self):
        self.trace("""local function run(...)
    print("before")
    task.wait()
    pcall(function() error("caught") end)
    print("after")
end
run()
print("outside")""","--summary")
        a,b,c=[r for r in self.rows if r["event"]=="output"]
        self.assertEqual(a["frame_calls"],b["frame_calls"])
        self.assertNotIn("frame_calls",c)
        caught=next(r for r in self.rows if r["event"]=="protected_error")
        self.assertEqual(caught["frame_calls"][-1],a["frame_calls"][1])
        self.assertEqual(len(summarize(self.rows)["calls"]),1)
