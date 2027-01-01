import isolated


class ExecutionCases:
    def test_failed_vm_operations(self):
        import json
        src=b'''
pcall(function(...) (...)[...]=nil end)
pcall(function(...) return (...)() end)
pcall(setfenv, print, {})
local u=game:GetService("UserInputService")
local get=u.GetPlatform
pcall(function() get(u) end)
'''
        for compact in (False,True):
            rc,raw=isolated.capture(src,local_source=True,optimize=compact,effects_only=compact,compact=compact)
            self.assertEqual(rc,0)
            errors=[r for r in map(json.loads,raw.splitlines()) if r['event']=='protected_error']
            self.assertEqual([e.get('failed_operation') for e in errors],['write','vararg','environment','method'],errors)
            self.assertEqual(errors[-1]['failed_call'],'userInputService:GetPlatform()')

    def test_mutations_across_modes(self):
        import json
        for change,expected in [
            ('local alias=t; alias[0]=NextValue','NextValue'),
            ('rawset(t,0,NextValue)','NextValue'),
            ('table.clear(t)',None),
            ('local function get() return NextValue end; t[0]=get()','NextValue'),
            ('t.key=NextValue; t[0]=t.key','NextValue')]:
            for opt in (False,True):
                with self.subTest(change=change,opt=opt):
                    src='pcall(function() local t={};t[0]=OldValue;'+change+';t[0](1) end)'
                    rc,raw=isolated.capture(src.encode(),optimize=opt,effects_only=opt,compact=opt)
                    self.assertEqual(rc,0)
                    row,=[r for r in map(json.loads,raw.splitlines()) if r['event']=='protected_error']
                    self.assertEqual(row.get('nil_origins',[{}])[-1].get('key'),expected)

    def test_late_origin_replay(self):
        import json
        src=b'''local n=0;for i=1,60000 do n+=i end
pcall(function() local t={};t[0]=LateName;t[0](n) end)'''
        rc,raw=isolated.collect(src,'logger-linux',replay_seed=7,replay_epoch_ms=1000,replay_tick_us=1000)
        self.assertEqual(rc,0)
        row,=[r for r in map(json.loads,raw.splitlines()) if r['event']=='protected_error']
        self.assertTrue(row.get('origin_replayed'))
        self.assertEqual(row['nil_origins'][-1]['key'],'LateName')

    def test_slot_origin(self):
        import json
        src=b'''pcall(function()
    local slots={}
    slots[0]=MissingFirst
    local v=MissingLast
    slots[0]=v
    local f=slots[0]
    f("abc")
end)'''
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt,compact=opt)
            self.assertEqual(rc,0)
            row,=[r for r in map(json.loads,out.splitlines()) if r['event']=='protected_error']
            self.assertEqual([x['key'] for x in row['nil_origins']],['MissingFirst','MissingLast'])

    def test_compact_caught_call(self):
        import json
        src=b'''pcall(function() MissingHandler("example", 7, false) end)
pcall(error, "attempt to call a nil value")
pcall(nil,"direct",42)
pcall(function(...) MissingHandler(...) end, "dynamic", 2)'''
        rc,out=isolated.capture(src,optimize=True,effects_only=True,compact=True)
        self.assertEqual(rc,0)
        first,fake,direct,last=[r for r in map(json.loads,out.splitlines()) if r["event"]=="protected_error"]
        self.assertEqual(first['failed_call'],'MissingHandler("example", 7, false)')
        self.assertEqual(first['protected_by'],'pcall')
        self.assertNotIn('failed_call',fake)
        self.assertEqual(fake['error_host'],'error')
        self.assertEqual(direct['failed_call'],'pcall(nil, "direct", 42)')
        self.assertIn('("dynamic", 2)',last['failed_call'])

    def test_caught_call(self):
        import json
        src=b'''pcall(function() MissingHandler("example", 7, false) end)
pcall(error, "attempt to call a nil value")
pcall(function(...) MissingHandler(...) end, "dynamic", 2)'''
        for opt in (False, True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0)
            first,fake,last=[r for r in map(json.loads,out.splitlines()) if r["event"]=="protected_error"]
            self.assertEqual(first.get("failed_call"),'MissingHandler("example", 7, false)')
            self.assertNotIn("failed_call",fake)
            self.assertEqual(last.get("argument_count"),2)
            self.assertIn('("dynamic", 2)',last['failed_call'])

    def test_action_events(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("action_events_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_value_codec(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("value_codec_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'value codec ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_endpoints(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_endpoints_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local endpoints ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_systems(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_systems_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local systems ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_callbacks(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_callbacks_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local callbacks ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_checks(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_checks_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local checks ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_remote(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_remote_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'remote callbacks ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_services(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_services_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local services ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_objects(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_objects_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local objects ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_option_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("option_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'options ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_property_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("property_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_studio_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("studio_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_environment_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("environment_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_local_service_values(self):
        from pathlib import Path
        src=Path(__file__).with_name("service_values_test.luau").read_bytes()+b"""
local ps=game:GetService("Players")
assert(ps:GetPlayerByUserId(ps.LocalPlayer.UserId)==ps.LocalPlayer)
assert(ps:GetPlayerByUserId(1234)==nil)
assert(ps:GetPlayerFromCharacter(Instance.new("Model"))==nil)
"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-450:])

    def test_shared_tables(self):
        src=b"""local S=SharedTable
local t={1,2}
local x=S.new({a=t,b=t,k=3})
assert(type(x)=="userdata" and typeof(x)=="SharedTable" and getmetatable(x)=="The metatable is locked")
t[1]=7
assert(x.a[1]==1 and x.a~=x.b and not rawequal(x.a,x.a))
local child=x.a
x.b=child
child[1]=8
assert(x.b[1]==8 and child==x.a)
x.self=x
local c=S.cloneAndFreeze(x,true)
assert(S.isFrozen(c) and S.isFrozen(c.a) and c.a==c.b and c.a~=x.a and c.self==c)
assert(not pcall(S.clear,c) and not pcall(function() c.a[1]=5 end))
local y=S.clone(c,true)
assert(not S.isFrozen(y.a) and y.self==y and S.clone(x).self==x)
local n=0
for k,v in y do S.clear(y) n+=1 end
assert(n==4 and S.size(y)==0 and S.size(x)==4)
assert(S.increment(x,"k",2)==3 and x.k==5)
local calls=0
assert(select("#",S.update(x,"k",function(v)
    calls+=1
    if calls==1 then x.k=10 end
    return v+2
end))==0)
assert(calls==2 and x.k==12)
assert(not pcall(S.update,x,"k",function() error("fail") end) and x.k==12)
S.update(x,"k",function() end)
assert(x.k==nil and not pcall(S.increment,x,"k",1))
x[4294967295]=1 x[0]=false
assert(x[4294967295]==1 and x[0]==false)
local b=buffer.create(2)
x.buf=b buffer.writeu8(b,0,3) buffer.writeu8(x.buf,0,6)
assert(buffer.readu8(x.buf,0)==0)
local cycle={} cycle.self=cycle
assert(not pcall(S.new,cycle) and not pcall(S.new,nil) and not pcall(S.new,x))
assert(not pcall(function() x.new=workspace end))
assert(not pcall(function() return x[4294967296] end))
assert(not pcall(function() x[1.5]=true end))
assert(not pcall(function() return #x end))
assert(not pcall(S.clone,x,1))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_local_members_and_capability_sets(self):
        src=b"""local o=Instance.new("ObjectValue")
assert(o.Value==nil and o:IsA("ValueBase") and o:FindFirstChild("Absent")==nil)
assert(not pcall(function()return o.Absent end))
assert(not pcall(function()o:Absent()end))
assert(not pcall(function()o.Absent=1 end))
local child=Instance.new("Folder",o)
child.Name="Absent"
assert(o.Absent==child)
local C=SecurityCapabilities
local a,b=Enum.SecurityCapability.RunClientScript,Enum.SecurityCapability.RunServerScript
local c=C.new(a)
local d=c:Add(b)
assert(typeof(C.fromCurrent())=="SecurityCapabilities")
assert(not c:Contains(b) and d:Contains(a,b) and d:Contains(c))
assert(d:Remove(c)==C.new(b) and d:Remove(b)==c and d==C.new(b,a,a))
assert(d.Add(c,C.new(b))==d and d:Contains() and c:Add()==c)
assert(tostring(d)=="RunClientScript | RunServerScript")
assert(not pcall(C.new,1) and not pcall(C.new,Enum.Axis.X))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_part_defaults_and_alias_access(self):
        src=b"""local p=Instance.new("Part")
assert(p.Size==Vector3.new(4,1.2,2) and p.AssemblyMass==p.Mass and p.Mass==6.720000267028809)
assert(p.FormFactor==Enum.FormFactor.Brick and p.TopSurface==Enum.SurfaceType.Studs)
assert(p.BottomSurface==Enum.SurfaceType.Inlet and p.frontParamA==-0.5)
assert(p:IsA("FormFactorPart") and not p:IsA("CornerWedgePart"))
assert(p.position==p.Position and not pcall(function()p.position=Vector3.zero end))
p.Position=Vector3.new(2,4,5)
assert(p.ExtentsCFrame.Position==p.Position and p.AssemblyCenterOfMass==p.Position)
p.brickColor=BrickColor.Red()
assert(p.BrickColor==BrickColor.Red())
local f=Font.fromEnum(Enum.Font.Arial)
local s=SharedTable.new({font=f})
f.Weight=Enum.FontWeight.Bold
assert(s.font.Weight~=f.Weight)
s.font.Weight=f.Weight
assert(s.font.Weight~=f.Weight)
local o=Instance.new("ObjectValue")
assert(o.Changed~=o.changed and o.changed==o.changed)
assert(o.ChildAdded~=o.childAdded and o.childAdded==o.childAdded)
local caught=0
o.childAdded:Connect(function() caught+=1 end)
Instance.new("Folder",o)
assert(caught==1)
local r=Random.new(3)
assert(not pcall(r.NextNumber,p))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_engine_error_boundaries(self):
        src=b"""local r=Random.new(11)
local o=Instance.new("Folder")
local s=SharedTable.new()
local ok,e=pcall(function()r:UnknownMethod()end)
assert(not ok and e=="UnknownMethod is not a valid member of Random")
ok,e=pcall(function()return r.UnknownMember end)
assert(not ok and e=="UnknownMember is not a valid member of Random")
ok,e=pcall(function()s.a=o end)
assert(not ok and e=="Instances can not be stored in a SharedTable")
ok,e=pcall(function()SharedTable.new(nil) end)
assert(not ok and string.find(e,"invalid argument",1,true))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_event_catalog_and_color_conversion(self):
        src=b"""assert(typeof(game.Loaded)=="RBXScriptSignal")
assert(game.Loaded==game.Loaded and not rawequal(game.Loaded,game.Loaded))
assert(not pcall(function()game.Loaded:Absent()end))
local a=Color3.new(0/0,0,0)
local h,s,v=a:ToHSV()
assert(h~=h and s~=s and v~=v)
local h2,s2,v2=Color3.new(0,0/0,0/0):ToHSV()
assert(h2==0 and s2==0 and v2==0)
assert(Color3.fromHex("abc"..string.char(0).."bytes"):ToHex()=="aabbcc")
assert(not pcall(a.ToHex,a))
local co=task.spawn(function()task.wait(-math.huge)end)
assert(coroutine.status(co)=="suspended")
local ok,e=pcall(task.spawn,co)
assert(not ok and string.find(e,"already 'waiting'",1,true))
task.cancel(co)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_bindable_function_values(self):
        src=b"""local b=Instance.new("BindableFunction")
local origin=coroutine.running()
b.OnInvoke=function(...) assert(coroutine.running()~=origin) return ... end
assert(not pcall(function()return b.OnInvoke end))
assert(select("#",b:Invoke(1,nil,2,nil))==4)
local t={a={x=1}}
local x,y=b:Invoke(t,t)
assert(x~=t and x~=y and x.a~=y.a and y.a.x==1)
local z=buffer.create(2)
buffer.writeu16(z,0,123)
local q=b:Invoke(z)
assert(q~=z and buffer.readu16(q,0)==123)
t.t=t
assert(not pcall(b.Invoke,b,t))
assert(select("#",b:Invoke(table.unpack(table.create(3998,1))))==3998)
assert(not pcall(b.Invoke,b,table.unpack(table.create(3999,1))))
b.OnInvoke=function()error("callback",0)end
local ok,err=pcall(b.Invoke,b)
assert(not ok and err=="callback")"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_player_mouse_values(self):
        src=b"""local p=game:GetService("Players").LocalPlayer
local m=p:GetMouse()
assert(m==p:getMouse() and m:IsA("Mouse") and m.ClassName=="PlayerMouse")
assert(m.Parent==nil and m.Name=="Instance" and m.Target==nil)
assert(m.x==-1 and m.y==-1 and m.viewSizeX==800 and m.viewSizeY==600)
assert(typeof(m.unitRay)=="Ray" and math.abs(m.UnitRay.Direction.Magnitude-1)<1e-6)
assert(typeof(m.Hit)=="CFrame" and m.Icon=="")
local child=Instance.new("Part",m)
assert(child:GetFullName()=="Instance.Part")
local ok,msg=pcall(function()m.Parent=child end)
assert(not ok and msg=="The Parent property of Instance is locked, current parent: NULL, new parent Part")
m.Name="Synthetic"..string.char(0).."Mouse"
assert(child:GetFullName()=="Synthetic.Part")
assert(not pcall(function()m.hit=1 end))
assert(not pcall(function()m.target=1 end))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_view_events(self):
        src=b"""local c=workspace.CurrentCamera
local m=game.Players.LocalPlayer:GetMouse()
c.CFrame=CFrame.identity
assert(c.ViewportSize==Vector2.one and c.NearPlaneZ==-.5)
task.wait()
assert(c.ViewportSize==Vector2.new(960,540) and math.abs(c.NearPlaneZ+.1)<1e-6)
assert(m.X==480 and m.Y==234 and m.ViewSizeY==494 and m.ViewSizeX==960)
local r=c:ScreenPointToRay(m.X,m.Y)
assert(r.Origin==m.UnitRay.Origin and r.Direction==-Vector3.zAxis)
assert(c:WorldToScreenPoint(Vector3.new(0,0,-3))==Vector3.new(480,234,3))
local a,b=game.GuiService:GetGuiInset()
assert(a.Y==36 and b.Y==10)
assert(Instance.new("Camera").ViewportSize==Vector2.one)
task.wait()
assert(m.UnitRay.Direction.X>0 and m.Y==270)
"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,client_startup=True,
                view_events=[(1,960,540,480,270,36,10,100),(2,960,540,600,270,0,0,100)])
            self.assertEqual(rc,0,out[-600:])
        for invalid in [(0,0,100,0,0,0,0,100),(0,800,100,0,0,50,50,100)]:
            rc,_=isolated.capture(b"return",view_events=[invalid])
            self.assertEqual(rc,2)

    def test_value_conversions(self):
        src=b"""local params=CatalogSearchParams.new()
params.CreatorId=-7
assert(params.CreatorId==-7 and not string.find(tostring(params),"CreatorId",1,true))
params.CreatorId=4294967297
assert(string.find(tostring(params),"CreatorId=4294967297",1,true))
local k=RotationCurveKey.new(1,CFrame.identity)
k.LeftTangent=Vector3.one
assert(string.format("%.17g",k.LeftTangent)=="nan")
local p=RaycastParams.new()
local add=p.AddToFilter
add(p,workspace)
assert(p.FilterDescendantsInstances[1]==workspace)
assert(not pcall(function() p:Missing(workspace) end))
assert(#p.FilterDescendantsInstances==1)"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-600:])

    def test_native_value_methods(self):
        src=b"""local red=Color3.new(1,0,0)
local blue=Color3.new(0,0,1)
assert(red:ToHex()==red.ToHex(red))
assert(red:Lerp(blue,.25)==red.Lerp(red,blue,.25))
local size=UDim2.fromOffset(8,4)
assert(size:Lerp(UDim2.new(),.5)==UDim2.fromOffset(4,2))
assert(not pcall(red.Lerp,size,size,.5))
assert(Enum.Axis:FromName("X")==Enum.Axis.X)
assert(Enum.Axis.GetEnumItems(Enum.Axis)[1]==Enum.Axis.X)
assert(Enum.Axis.X:IsA("Axis"))
local function handler(operation)
    local fn
    assert(not xpcall(operation,function() fn=debug.info(2,"f") end))
    assert(type(fn)=="function" and debug.info(fn,"n")=="")
    return fn
end
for _,v in ipairs({TweenInfo.new(),Font.fromEnum(Enum.Font.Arial),Enum.Axis,NumberRange.new(0)}) do
    assert(handler(function() return v.Unknown end)==handler(function() return v:Unknown() end))
end
for _,v in ipairs({size,red,Vector2.zero,Vector3.zero,Random.new(7),OverlapParams.new()}) do
    assert(handler(function() return v.Unknown end)~=handler(function() return v:Unknown() end))
end"""
        for opt in (False,True):
            rc,raw=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,raw[-600:])

    def test_custom_script_path(self):
        rc,out=isolated.capture(b'''assert(debug.info(1,"s")=="Workspace.Tests.Main")
assert(debug.traceback():find("Workspace.Tests.Main:2",1,true))
assert(script:GetFullName()=="Workspace.Tests.Main")''',script_path="Workspace.Tests.Main")
        self.assertEqual(rc,0,out[-600:])

    def test_script_identity(self):
        src=b"""local function origin() return debug.info(1,"s") end
assert(typeof(script)=="Instance" and script.ClassName=="Script")
assert(script:IsA("BaseScript") and script:isA("LuaSourceContainer"))
assert(script:GetFullName()==origin() and origin()=="Workspace.Script" and script.Name=="Script")
local initial=origin()
local folder=Instance.new("Folder")
assert(not pcall(function()folder.name="Group" end))
assert(not pcall(function()script.parent=folder end))
folder.Name="Group"
script.Parent=folder
script.Name="Nested"
assert(script:GetFullName()=="Group.Nested")
assert(game.getFullName(script)==script:getFullName())
assert(script.name=="Nested" and script.className=="Script" and script.Parent==folder)
assert(folder:findFirstChild("Nested")==script and folder:findFirstChild("nested")==nil)
assert(folder:getChildren()[1]==script and folder:getDescendants()[1]==script)
assert(script.Enabled and not script.Disabled)
local copy=script:clone()
copy.Disabled=true
assert(not copy.Enabled and script.Enabled)
copy.Enabled=true
assert(not copy.Disabled)
copy:setAttribute("Attr",123)
assert(copy:getAttribute("Attr")==123 and copy:getAttribute("attr")==nil)
copy:destroy()
assert(origin()==initial and debug.info(origin,"s")==initial)
script.Parent=nil
folder:Destroy()"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_guest_comparisons(self):
        import json
        src=b"""local n=0
local a=setmetatable({}, {__lt=function() n=n+1 return true end,
    __tostring=function() error("unexpected tostring") end})
if a<a then print(n) end
local i=0
while i<30 do i=i+1 end
local s=... or "done"
if s=="done" then print(i) end"""
        rc,raw=isolated.capture(src,binary="logger53-linux")
        self.assertEqual(rc,0,raw[-300:])
        rows=list(map(json.loads,raw.splitlines()))
        self.assertEqual([r['code'] for r in rows if r['event']=='output'],['print(1)','print(30)'])
        tests=[r for r in rows if r['event']=='condition']
        self.assertTrue(tests[0]['result'])
        self.assertEqual(len([r for r in tests if r['line']==6]),8)
        self.assertEqual(tests[-1]['predicate'],'"done" == "done"')
        self.assertEqual(sum(r['event']=='condition_limit' for r in rows),1)
        for r in tests:
            self.assertGreater(r['proto'],0)
            self.assertEqual(r['outcome']=='jump',r['result']==r['jump_when_true'])

    def test_value_method_references(self):
        import json
        src=b"""local c=CFrame.new(1,2,3)
local v=Vector3.new(1,2,3)
local m={[c.Inverse]=1,[v.Dot]=2,[Enum.Axis.GetEnumItems]=3}
assert(m[CFrame.identity.Inverse]==nil and m[Vector3.zero.Dot]==nil and m[v.Dot]==nil)
assert(m[Enum.NormalId.GetEnumItems]==nil)
local inverse,dot=c.Inverse,v.Dot
assert(inverse(CFrame.identity)==CFrame.identity and dot(Vector3.one,v)==6)
assert(not pcall(inverse,v) and not pcall(dot,Vector2.zero,v))
assert(Vector2.one.Dot~=v.Dot)
print(inverse,dot,Enum.Axis.GetEnumItems)
local p=Instance.new("Path2D")
assert(p.Visible and p.Thickness==1 and p.ZIndex==1 and p.Color3==Color3.new())
p.Thickness=135
assert(p.Thickness==100)
p.Thickness=-2
assert(p.Thickness==0)
local a=Path2DControlPoint.new(UDim2.fromOffset(3,5))
local set=p.SetControlPoints
set(p,{a})
p.Visible=false
local ok,reason=pcall(function() return p.SelectedControlPointData end)
assert(not ok and reason:find("lacking capability RobloxScript",1,true))
assert(not pcall(function() p.SelectedControlPointData=Path2DControlPoint.new() end))
assert(p:GetControlPoint(1)==a)
local q=p:Clone()
assert(q.Thickness==0 and not q.Visible and q:GetControlPoint(1)==a)
assert(not pcall(function() return q.SelectedControlPointData end))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([r['code'] for r in rows if r['event']=='output'],
                             ['print(CFrame.identity.Inverse, Vector3.zero.Dot, Enum.Axis.GetEnumItems)'])
            self.assertFalse(any(r['event']=='callback' for r in rows))

    def test_compact_equivalence(self):
        import json
        src=b"""local function work(...)
    local total=0
    for _,v in ipairs({...}) do total+=v end
    return total
end
local thread=coroutine.create(function()
    task.wait(0.5)
    print(work(1,2,3))
end)
assert(coroutine.resume(thread))
assert(coroutine.resume(thread))
task.spawn(function() print(work(3,4)) end)
local f=setmetatable({}, {__index=function(_,i) return i*2 end})
local x=0
while true do
    x+=work(1,f[x],2)
    if x>50000 then x=0 end
end"""
        for budget in (1,23,90,512,65535,65536,65537,131073,287021):
            def run(compact):
                rc,out=isolated.capture(src,limit=budget,optimize=True,effects_only=True,compact=compact)
                rows=list(map(json.loads,out.splitlines()))
                self.assertEqual(rc,3,out[-500:])
                last=rows[-1]
                if compact:self.assertEqual(last['recent_steps'],[])
                return [(e['event'],e.get('code'),e.get('observed_steps'),e.get('thread')) for e in rows[1:]],last.get('pc'),last.get('proto')
            self.assertEqual(run(False),run(True))
        self.assertEqual(isolated.capture(src,limit=4000000001,optimize=True,effects_only=True,compact=True),(2,b''))

    def test_numeric_store_suffix(self):
        import json
        for expr,period in [(b'i%3',3),(b'i',0),(b'1',1),(b'i%2048',2048),(b'i%2049',0)]:
            src=b'local t={0};local i=0;while true do i+=1;t[1]='+expr+b' end'
            rc,out=isolated.capture(src,limit=150000,effects_only=True,optimize=True)
            self.assertEqual(rc,3,out[-500:])
            tail=json.loads(out.splitlines()[-1])
            self.assertGreater(tail['numeric_store_pairs'],16384)
            self.assertEqual(tail['numeric_store_period'],period)

    def test_numeric_table_progress(self):
        import json
        src=b"""local t=table.create(4,0)
t[1]=0
t[2]=2
local function assign(i,v) t[i]=v end
assign(2,2)
assign(3,1)
assign(1048575,1)
assign(1048576,2)
assign(-1,7)
assign(1.5,1)
while true do end"""
        for light in (False,True):
            rc,out=isolated.capture(src,limit=5000,optimize=light,effects_only=light)
            self.assertEqual(rc,3,out[-500:])
            end=json.loads(out.splitlines()[-1])
            self.assertEqual(end['distinct_table_indices'],4)
            self.assertEqual(end['numeric_store_pairs'],4)
            self.assertEqual(end['numeric_store_changes'],2)
            self.assertTrue(0<end['last_numeric_store_change']<end['last_new_index']<5000)

    def test_shared_handoff(self):
        import json
        from unittest.mock import patch
        src=b'local n=0 for i=1,10000 do n+=i end print(n)'
        with patch.object(isolated,"INITIAL_STEPS",1000):
            rc,out=isolated.collect(src,"logger-linux",clean=True,replay_seed=135)
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(rc,0,out[-300:])
            self.assertTrue(rows[0]["compact"])
            self.assertEqual(rows[0]["initial_steps"],1000)
            self.assertEqual(rows[0]["replay_seed"],135)
            self.assertEqual([x["code"] for x in rows if x["event"]=="output"],["print(50005000)"])
            rc,full=isolated.collect(src,"logger-linux",clean=False,replay_seed=135)
            self.assertEqual(rc,0)
            self.assertTrue(json.loads(full.splitlines()[0])["compact"])
            self.assertEqual(isolated.summarize(rc,full),isolated.summarize(rc,out))
            for text,clean in [(b"print(1)",False),(b"print(1)",True)]:
                rc,out=isolated.collect(text,"logger-linux",clean=clean,replay_seed=135)
                self.assertEqual(rc,0)
                self.assertNotIn("compact_retry",json.loads(out.splitlines()[0]))

    def test_clean_retry_order(self):
        import json,time
        from unittest.mock import patch
        seed=134
        rc,raw=isolated.capture(b'while true do end',limit=1000,replay_seed=seed)
        with patch.object(isolated,'retry_effects',side_effect=AssertionError):
            for src,reason in [(b'print(42)','return'), (b'loadstring("print(2)")()','error')]:
                code,out=isolated.clean_retry(src,rc,raw,time.monotonic()+6)
                rows=list(map(json.loads,out.splitlines()))
                self.assertTrue(rows[0]['compact'])
                self.assertEqual(rows[0]['replay_seed'],seed)
                self.assertEqual(rows[0]['initial_steps'],1000)
                self.assertEqual(rows[0]['compact_retry']['status'],reason)
                self.assertEqual(rows[-1]['event'],reason)
                self.assertNotIn('effects_retry',rows[0])
            with patch.object(isolated,'capture',side_effect=AssertionError):
                self.assertEqual(isolated.clean_retry(src,rc,raw,time.monotonic()),(rc,raw))
                self.assertEqual(isolated.clean_retry(src,code,out,time.monotonic()+5),(code,out))

    def test_clean_partial_retry(self):
        import json,time
        from unittest.mock import patch
        rc,raw=isolated.capture(b'print(1) while true do end',limit=1000)
        for text,selected in [(b'print(1) print(2)',True),(b'print(3) print(2)',False),(b'print(1)',False)]:
            alt=isolated.capture(text+b' while true do end',limit=2000,compact=True,effects_only=True,optimize=True)
            with patch.object(isolated,'capture',return_value=alt), patch.object(isolated,'retry_effects',side_effect=lambda d,c,b,t,**kw:(c,b)):
                code,out=isolated.clean_retry(text,rc,raw,time.monotonic()+5)
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(code,3)
            self.assertEqual(bool(rows[0].get('compact')),selected)
            self.assertEqual(rows[-1]['event'],'limit')
            self.assertEqual([r['code'] for r in rows if r['event']=='output'],['print(1)','print(2)'] if selected else ['print(1)'])

        # A timed out compact pass need not discard subsequent output.
        effects=isolated.capture(b'print(1) print(9) while true do end',limit=2000,effects_only=True,optimize=True)
        with patch.object(isolated,'capture',side_effect=[TimeoutError(),effects]):
            code,out=isolated.clean_retry(b'',rc,raw,time.monotonic()+5)
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual(code,3)
        self.assertEqual(rows[0]['compact_retry']['status'],'interrupted')
        self.assertTrue(rows[0]['effects_only'])
        self.assertEqual([r['code'] for r in rows if r['event']=='output'],['print(1)','print(9)'])

    def test_compact_selection(self):
        import time,json
        rc,raw=isolated.capture(b'while true do end',limit=1000)
        retry=dict(status='limit',reason='instruction budget',steps=500000000,last_new_site=11)
        def run(src,seconds=5):
            first=isolated.with_header(raw,initial_steps=1000,effects_retry=retry)
            code,trace=isolated.retry_compact(src,rc,first,time.monotonic()+seconds)
            return code,list(map(json.loads,trace.splitlines()))
        self.assertNotIn('compact_retry',run(b'print(1)')[1][0])
        retry.update(steps=400000000,last_new_site=300000001)
        self.assertNotIn('compact_retry',run(b'print(1)')[1][0])
        retry.update(reason='CPU budget',last_new_site=300000000)
        self.assertNotIn('compact_retry',run(b'print(1)')[1][0])
        retry.update(last_new_site=300000001)
        self.assertNotIn('compact_retry',run(b'print(1)',0)[1][0])
        self.assertIn('compact_retry',run(b'print(1)')[1][0])
        for steps in (None,50000000,500000001):
            retry.update(steps=steps)
            self.assertNotIn('compact_retry',run(b'print(1)')[1][0])
        retry.update(steps=500000000,reason='instruction budget',last_new_site=11)
        retry.update(numeric_store_pairs=8192,last_numeric_store_change=499999998,numeric_store_period=2)
        self.assertNotIn('compact_retry',run(b'print(1)')[1][0])
        retry.update(numeric_store_period=0)
        self.assertIn('compact_retry',run(b'print(1)')[1][0])
        retry.update(numeric_store_pairs=8191)
        retry.update(last_new_index=375000000)
        self.assertNotIn('compact_retry',run(b'print(1)')[1][0])
        retry.update(last_new_index=375000001)
        self.assertIn('compact_retry',run(b'print(1)')[1][0])
        retry.pop('last_new_index')
        retry['recent_builtins']=[dict(last_new_offset=480000000)]
        self.assertNotIn('compact_retry',run(b'print(1)',0)[1][0])
        for src,exitcode in [(b'print(42)',0),(b'loadstring("print(123)")()',1)]:
            code,rows=run(src)
            self.assertEqual(code,exitcode)
            self.assertTrue(rows[0]['compact'])
            self.assertGreater(rows[0]['compact_retry']['steps'],0)
            self.assertFalse(any(r['event']=='branch_summary' or r.get('code')=='print(123)' for r in rows))
        retry.update(last_new_site=499999999,recent_builtins=[])
        code,rows=run(b'task.spawn(function() while true do task.wait() end end) return 42')
        self.assertEqual(code,0)
        self.assertTrue(rows[0]['compact'])
        self.assertEqual(rows[0]['compact_retry']['status'],'suspended')
        self.assertTrue(rows[-1]['main_returned'])
        self.assertEqual(rows[-1]['pending_jobs'],1)
        code,rows=run(b'error("late")')
        self.assertEqual(code,3)
        self.assertEqual(rows[0]["compact_retry"]["status"],"error")
        self.assertEqual(rows[1:],list(map(json.loads,raw.splitlines()))[1:])

    def test_site_coverage(self):
        import json
        src=b"""local t={}
local function inc(i) t[1]=i end
for i=1,30000 do inc(i) end
while true do t[2]=1 end"""
        for opt in (False,True):
            def measure(budget,light):
                rc,out=isolated.capture(src,limit=budget,effects_only=light,optimize=opt)
                self.assertEqual(rc,3,out[-500:])
                end=json.loads(out.splitlines()[-1])
                return tuple(end[key] for key in ("visited_sites","last_new_site","table_store_ops","table_create_ops"))
            early=measure(5000,True)
            self.assertGreater(early[2],100)
            self.assertEqual(early[3],1)
            self.assertEqual(early[:2],measure(80000,True)[:2])
            late=measure(500000,True)
            self.assertGreater(late[0],early[0])
            self.assertGreater(late[1],80000)
            self.assertGreater(late[2],30000)
            if not opt:self.assertEqual(late,measure(500000,False))

    def test_sequence_value_snapshots(self):
        src=b"""local a,b=NumberSequenceKeypoint.new(0,1,0.5),NumberSequenceKeypoint.new(1,2)
local q=NumberSequence.new({a,a,b})
local points=q.Keypoints
assert(#points==3 and points[1]==a and not rawequal(points[1],a))
points[1]=nil
assert(q.Keypoints[1].Envelope==0.5 and q.Keypoints[3].Value==2)
assert(typeof(q)=="NumberSequence" and typeof(a)=="NumberSequenceKeypoint")
assert(not pcall(NumberSequence.new,{b,a}))
assert(not pcall(NumberSequence.new,{NumberSequenceKeypoint.new(0,1,-1),b}))
assert(not pcall(function() a.Time=1 end))
local c=ColorSequence.new(Color3.new(-2,1,3))
assert(c.Keypoints[2].Value==Color3.new(0,1,1))
assert(typeof(c.Keypoints[1])=="ColorSequenceKeypoint")
assert(not pcall(function() return c.Keypoints[1].Envelope end))
assert(ColorSequence.new(c.Keypoints)==c)
assert(not pcall(NumberSequence.new,c.Keypoints))
assert(tostring(c)=="0 0 1 1 0 1 0 1 1 0 ")"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])

    def test_sequence_property_values(self):
        src=b"""local t=Instance.new("Trail")
local a=NumberSequence.new(0.5)
assert(a==t.Transparency and not rawequal(t.Transparency,t.Transparency))
assert(t.WidthScale==NumberSequence.new(1))
t.Transparency=NumberSequence.new(0.125)
assert(not pcall(function() t.Transparency=t.Color end))
assert(t.Transparency.Keypoints[2].Value==0.125)
t:SetAttribute("curve",a)
assert(not pcall(function()t:SetAttribute("curve",a.Keypoints[1])end))
assert(a==t:GetAttributes().curve and not rawequal(a,t:GetAttributes().curve))
assert(a==t:GetAttribute("curve") and not rawequal(a,t:GetAttribute("curve")))
local copy=t:Clone()
t:Destroy()
assert(copy.Transparency.Keypoints[1].Value==0.125)"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])

    def test_arithmetic_operand_types(self):
        import json
        for optimized in (False,True):
            for f,kind in ((b"math.abs","native function"),(b"function() end","Luau function")):
                src=b"local t={"+f+b",3}; return t[1] % t[2]"
                rc,raw=isolated.capture(src,optimize=optimized,effects_only=optimized)
                self.assertEqual(rc,1)
                last=json.loads(raw.splitlines()[-1])["recent_ops"][-1]
                self.assertEqual((last["lhs"],last["rhs"]),(kind,"number"))
                if f==b"math.abs":self.assertEqual(last["lhs_builtin"],"math.abs")
                else:self.assertNotIn("lhs_builtin",last)
        import time
        src=b"local i=0 while i<10000 do i+=1 end local t={math.abs,3};return t[1]%t[2]"
        rc,raw=isolated.capture(src,limit=5000)
        rc,raw=isolated.retry_effects(src,rc,raw,time.monotonic()+5)
        retry=json.loads(raw.splitlines()[0])["effects_retry"]
        self.assertEqual(retry["status"],"error")
        self.assertEqual(retry["operands"]["lhs_builtin"],"math.abs")

    def test_retry_activity(self):
        import json
        def activity(*events):
            return isolated.retry_activity(b"\n".join(json.dumps(e).encode() for e in events))
        error=dict(event="protected_error")
        call=dict(event="call",code='local result = obj:Example("private") -- approximate')
        self.assertEqual(activity(call),{})
        self.assertEqual(activity(error,call,error),{})
        self.assertEqual(activity(error,call,error,call,call),
            dict(calls_after_error=2,last_call=dict(method="Example",approximate=True)))

        resume=dict(event="coroutine_resume")
        final=dict(call,observed_steps=120)
        self.assertEqual(activity(error,call,resume,final,resume,resume)["last_call"],
                         dict(method="Example",approximate=True,step=120,later_resumes=2))
        self.assertNotIn("step",activity(error,dict(call,observed_steps=True))["last_call"])

    def test_retry_preserves_more_observations_on_error(self):
        import json,time
        src=b'print("a") for i=1,10000 do local j=i+1 end print("b") error("failed")'
        rc,first=isolated.capture(src,limit=500)
        self.assertEqual(rc,3)
        rc,out=isolated.retry_effects(src,rc,first,time.monotonic()+5)
        self.assertEqual(rc,1)
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual([r['code'] for r in rows if r['event']=='output'],['print("a")','print("b")'])
        self.assertEqual(rows[-1]['event'],'error')
        self.assertFalse(isolated.extends_observations(out,first))
        self.assertFalse(isolated.extends_observations(first,first))
        self.assertFalse(isolated.extends_observations(first.replace(b'print(',b'other('),out))

    def test_global_stores_53(self):
        import json
        src=b"""assert(getmetatable(_G)==nil and _G==_ENV)
local g=_G
count=1
g.count=2
count=nil
rawset(g,"count",4)
local other={}
setmetatable(g,{__newindex=other})
skip=5
assert(other.skip==5 and rawget(g,"skip")==nil)
setmetatable(g,nil)
local redirected=setmetatable({},{__newindex=g})
redirected.count=6
redirected.another=true
local t=setmetatable({},{__tostring=function() error("unexpected coercion") end})
g.item=t
assert(not pcall(function() g[nil]=22 end))
coroutine.wrap(function() count=8 end)()
assert(count==8 and item==t)"""
        rc,out=isolated.capture(src,binary='logger53-linux')
        self.assertEqual(rc,0,out[-450:])
        writes=[r for r in map(json.loads,out.splitlines()) if r.get('global_write')]
        self.assertEqual([r['line'] for r in writes if not r.get('raw')],[3,4,5,13,14,16,18])
        self.assertTrue(writes[3]['raw'])
        self.assertEqual(writes[2]['code'],'_ENV["count"] = nil')
        self.assertTrue(writes[-2]['code'].startswith('-- partial'))
        self.assertEqual(writes[-1]['thread'],2)
        self.assertEqual(len(writes),8)

    def test_returned_function_is_not_invoked(self):
        for src,detail in [(b"return function(a,...) error(42) end",b"line 1, parameters 1 + varargs"),
                           (b"return print",b"returned function")]:
            rc,out=isolated.capture(src,binary="logger53-linux")
            self.assertEqual(rc,0,out[-512:])
            self.assertIn(detail,out)
            self.assertIn(b"not invoked",out)
            self.assertNotIn(b"return nil",out)

    def test_integer_constant_cache_width(self):
        src=b"""
local function values() return 7, 4294967303, 7 end
local a,b,c=values()
assert(a==7 and b==4294967303 and c==7)
local dump=string.dump(values,true)
local instructions,pos=string.unpack("<I4",dump,47)
local constants=string.unpack("<I4",dump,pos+4*instructions)
assert(constants==(dump:byte(14)==4 and 3 or 2))
print(42)
"""
        for narrow in (False,True):
            rc,out=isolated.capture(src,binary="logger53-linux",dump32=narrow)
            self.assertEqual(rc,0,out[-512:])
            self.assertIn(b'print(42)',out)

    def test_loop_frame_boundaries(self):
        import json
        rc,out=isolated.capture(b"""local function run(n)
            while n>0 do n-=1 end
        end
        run(2048)
        run(2048)""")
        self.assertEqual(rc,0,out[-400:])
        loop=next(r for r in map(json.loads,out.splitlines()) if 'loop_samples' in r)
        self.assertEqual((loop['loop_samples'],loop['loop_resets'],loop['loop_comparisons']),(4,1,2))
        self.assertEqual(loop['last_sample_step'],loop['last_change_step'])

    def test_sample_revisits(self):
        import json
        for stmt,distance in [(b"n=(n+1)%3",3),(b"n+=1",0),(b"n=(n+1)%2",1)]:
            rc,out=isolated.capture(b"local n=0 while true do "+stmt+b" end",limit=150000)
            self.assertEqual(rc,3,out[-400:])
            loop=next(r for r in map(json.loads,out.splitlines()) if 'loop_samples' in r)
            self.assertEqual(loop['tail_match_distance'],distance)
            expected=loop['loop_samples']-distance if distance else 0
            self.assertEqual(loop['numeric_revisits'],expected)
            self.assertEqual(loop['tail_match_count'],expected)
            self.assertEqual(loop['numeric_windows'],loop['loop_samples']-1)

    def test_loop_samples(self):
        import json
        rc,out=isolated.capture(b'local n=0 while n<5000 do n+=1 end print(n)')
        self.assertEqual(rc,0,out[-256:])
        loops=[r for r in map(json.loads,out.splitlines()) if 'loop_comparisons' in r]
        self.assertEqual(len(loops),1)
        self.assertEqual((loops[0]['numeric_changes'],loops[0]['loop_comparisons']),(3,3))

    def test_instance_function_values(self):
        rc,out=isolated.capture(b"""local a=Instance.new("Folder")
local b=Instance.new("Part",a)
local get=a.GetChildren
assert(type(get)=="function" and get==b.GetChildren and get(a)[1]==b)
assert(type(game.GetService)=="function" and game.GetService(game,"Workspace")==workspace)
local rng=Random.new(99)
assert(type(rng.NextInteger)=="function" and rng.NextInteger(rng,3,3)==3)
assert(not pcall(rng.NextInteger,b,1,3))
assert(not pcall(get,rng) and not pcall(get))
assert(not pcall(b.GetMass,a))
local done=false
local set=b.SetAttribute
task.defer(set,a,"done",true)
task.wait()
assert(a:GetAttribute("done")==true)
local c=a:Clone()
assert(c.GetChildren==get and #get(c)==1)""")
        self.assertEqual(rc,0,out[-500:])

    def test_optimized_type_parity(self):
        import json
        src=b"""local t=typeof
local p=Instance.new("Part")
print(typeof(p),t(p.Position),typeof(CFrame.identity),t(UDim2.new()),
      typeof(Enum.Axis.X),t(Random.new(5)),typeof(1),t(nil))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-500:])
            output=[x["code"] for x in map(json.loads,out.splitlines()) if x["event"]=="output"]
            self.assertEqual(output,['print("Instance", "Vector3", "CFrame", "UDim2", "EnumItem", "Random", "number", "nil")'])

    def test_protected_error_values(self):
        import json
        src=b"""local changed=false
local t=setmetatable({},{__tostring=function() changed=true return "bad" end})
for _,x in ipairs({false,42,t,"oops"}) do
    local ok,v=pcall(error,x,0)
    assert(not ok and v==x)
end
local ok,v=pcall(error,nil,0)
assert(not changed and not ok and v==nil)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-550:])
            caught=[r for r in map(json.loads,out.splitlines()) if r["event"]=="protected_error"]
            self.assertEqual([r["error_type"] for r in caught],["boolean","number","table","string","nil"])
            self.assertEqual([r["code"].split(": ",1)[1] for r in caught],["false","42","<table>",'"oops"',"nil"])

    def test_move_clone_and_protected_return(self):
        import json
        src=b"""local r=Random.new(3)
local function add(v) return v+2 end
local t={r:NextInteger(5,5)}
local other=table.clone(t)
table.move(other,1,1,2,other)
local value=other[2]
local ok,y=pcall(add,value)
if y==7 then print("moved") end
table.move({5},1,1,2,other)
if other[2]==5 then print("replaced") end
local function fail(x) error(x,0) end
local _,err=pcall(fail,t[1])
if err==5 then print("error") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('NextInteger(5, 5) + 2',linked[0]['input_expression'])
            self.assertEqual(linked[0]["inputs"],linked[1]["inputs"])
            self.assertEqual(rows[-1]["protected_transfers"]["errors"],1)

    def test_inner_calls_and_loops(self):
        import json
        src=b"""local r=Random.new(11)
local function inc(v) return v+1 end
local function deep(n)
    if n>0 then return deep(n-1) end
    local x=inc(r:NextInteger(5,5))
    local v=0
    for i=1,10 do v+=i end
    for _,k in ipairs({1,2,3}) do v+=k end
    if x==6 then print(v) end
end
deep(100)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertGreater(rows[-1].get('evicted_frames',0),0)
            self.assertTrue(any('NextInteger(5, 5)' in r.get('input_expression','') for r in rows),rows[-1])

    def test_later_call_preserves_extended_window(self):
        import json
        src=b"""local r=Random.new(7)
local t={r:NextInteger(4,4)}
local a=t[1]
local b=r:NextInteger(9,9)
local n=0
for i=1,30000 do n+=i end
if t[1]==4 then print(a,b,n) end"""
        rc,out=isolated.capture(src,optimize=True,effects_only=True)
        self.assertEqual(rc,0,out[-360:])
        rows=list(map(json.loads,out.splitlines()))
        tests=[r for r in rows if r.get('input_expression')]
        self.assertEqual(len(tests),1,rows[-1].get('input_history'))
        self.assertIn('NextInteger(4, 4)',tests[0]['input_expression'])
        self.assertGreater(tests[0]['observed_steps'],32768)

    def test_calculation_samples(self):
        import json
        src=b"""local v=Vector3.new(1,2,3)
local w=Vector3.new(2,3,4)
local c=CFrame.new(v)
local a,b,d=c:ToOrientation()
assert(a==0 and b==0 and d==0)
assert(select("#",c:GetComponents())==12)
assert(v:FuzzyEq(v))
for i=1,100 do assert(v:Dot(w)==20) end
assert(vector.dot(v,w)==20)
assert(Random.new(1):NextInteger(7,7)==7)
print(20)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            captured=[r for r in rows if "scalar_result" in r]
            self.assertEqual(len(captured),21)
            self.assertEqual(len(captured[1]["scalar_result"].split(",")),12)
            self.assertEqual(captured[2]["scalar_result"],"true")
            self.assertEqual(captured[-1]["scalar_result"],"7")
            self.assertEqual(captured[-2]["code"],"vector.dot(vec, vec2)")
            self.assertEqual(captured[-2]["scalar_result"],"20")
            self.assertEqual(len(captured[-2]["inputs"]),2)
            self.assertEqual(sum(bool(r.get("sample_limit")) for r in rows),1)
            self.assertNotIn("inputs",next(r for r in rows if r["event"]=="output"))

    def test_numeric_contracts(self):
        # This fixture also runs unmodified in Studio without any services.
        from pathlib import Path
        src=Path(__file__).with_name("numeric_contracts.luau").read_bytes()
        for optimized in (False,True):
            rc,out=isolated.capture(src,effects_only=optimized,optimize=optimized)
            self.assertEqual(rc,0,out[-550:])
            self.assertIn(b"numeric contracts passed",out)

    def test_table_find_mutating_comparison(self):
        import json
        src=b"""local r=Random.new(11)
local x=r:NextInteger(5,5)
local t={x}
local mt={__eq=function()
 t[1]=5
 return true
end}
local item=setmetatable({},mt)
t[2]=item
local needle=setmetatable({},mt)
local i=table.find(t,needle)
if i==2 then print("matched") end
if t[1]==5 then print("rewritten") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-350:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([r.get("inputs") for r in rows if r["event"]=="condition"],[None,None])
            self.assertEqual([r["code"] for r in rows if r["event"]=="output"],
                             ['print("matched")','print("rewritten")'])

    def test_shuffle_readonly_draws(self):
        import json
        src=b"""local rng=Random.new(3)
local c=rng:Clone()
for n=0,5 do
 local t=table.freeze(table.create(n,42))
 local ok=pcall(rng.Shuffle,rng,t)
 assert(ok==(n<2))
 if n>1 then c:NextInteger(1,n) end
 assert(rng:NextNumber()==c:NextNumber())
end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-400:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(sum(r.get("shuffle_failed",False) for r in rows),4)

    def test_shuffle_snapshot(self):
        import json
        src=b"""local rng=Random.new(123)
local t={1,2,3,4,5}
rng:Shuffle(t)
print(t)
t[3]=100
print(t)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-400:])
            rows=list(map(json.loads,out.splitlines()))
            shuffle=next(r for r in rows if ':Shuffle(' in r['code'])
            outputs=[r for r in rows if r['event']=='output']
            self.assertIn(shuffle['seq'],outputs[0]['inputs'])
            writes=[r for r in rows if r['seq']>shuffle['seq'] and r['event']=='table_write']
            self.assertEqual([r['code'] for r in writes],['data[3] = 100'])
            self.assertIn(shuffle['seq'],writes[0]['inputs'])

    def test_random_stream(self):
        rc,out=isolated.capture(b"""local a=Random.new(42)
local b=Random.new(42.3)
assert(typeof(a)=="Random" and a.NextNumber(a)==b:NextNumber())
local c=a:Clone()
local v=a:NextUnitVector()
assert(math.abs(v.Magnitude-1)<0.00001 and v==c:NextUnitVector())
local t={1,2,3}
a:Shuffle(t)
c:NextInteger(1,3)
c:NextInteger(1,2)
assert(a:NextInteger(-100,100)==c:NextInteger(-100,100))
assert(t[1]+t[2]+t[3]==6)
local n=a:NextInteger(10,1)
assert(n>=1 and n<=10)
assert(a:NextInteger(4294967295,4294967295)==4294967295)
local big=a:NextInteger(-2^45,2^45)
assert(big%1==0 and math.abs(big)<=2^45)
assert(a:NextInteger(0,math.huge)<=0)""")
        self.assertEqual(rc,0,out[-500:])

    def test_numeric_objects(self):
        rc,out=isolated.capture(b"""local a=Vector3.new(-3,5,6)//2
assert(a.X==-2 and a.Y==2 and a.Z==3)
local b=Vector2.new(3,-3)//Vector2.new(2,2)
assert(b.X==1 and b.Y==-2)
local v=Instance.new("DoubleConstrainedValue")
v.MinValue=-4.5
v.MaxValue=100
v.Value=-100
assert(v.Value==-4.5)
v.Value=10
v.MaxValue=3
assert(v.Value==10)
v.Value=10
assert(v.Value==3)
local i=Instance.new("IntValue")
i.Value=1.7
assert(i.Value==2)""")
        self.assertEqual(rc,0,out[-500:])

    def test_builtin_counts(self):
        import json
        rc,out=isolated.capture(b'local f=string.byte for i=1,9 do f("ok") end while true do end',limit=3000)
        self.assertEqual(rc,3)
        last=json.loads(out.splitlines()[-1])
        item=next(x for x in last["recent_builtins"] if x["name"]=="string.byte")
        self.assertEqual(item["calls"],9)
        self.assertTrue(0<item["last_step"]<3000)
        rc,out=isolated.capture(b'local f=string.byte for i=1,9 do f("ok") end while true do end',limit=3000,effects_only=True)
        self.assertEqual(rc,3)
        self.assertEqual(last["recent_builtins"],json.loads(out.splitlines()[-1])["recent_builtins"])

    def test_constraint_events(self):
        import json
        src=b"""local d=Instance.new("DoubleConstrainedValue")
local i=Instance.new("IntConstrainedValue")
assert(d.MaxValue==1 and i.MaxValue==10 and d.MinValue==0)
local changes,limits,named={},0,0
d.Changed:Connect(function(v)
    assert(v==d.Value)
    table.insert(changes,v)
end)
d:GetPropertyChangedSignal("MaxValue"):Connect(function()
    assert(d.Value==0.75 or d.Value==0.5)
    limits+=1
end)
d:GetPropertyChangedSignal("Value"):Connect(function() named+=1 end)
d.Value=0.75
d.MaxValue=0.5
d.MaxValue=0.5
d.Value=10
d.MaxValue=1
d.MinValue=0.625
assert(d.Value==0.5 and named==2)
d.Value=0
assert(changes[1]==0.75 and changes[2]==0.5 and changes[3]==0.625)
assert(#changes==3 and limits==2 and named==3)
local copy=d:Clone()
copy.Value=1
assert(copy.Value==1 and d.Value==0.625 and named==3)
local seen
i.Value=8
task.spawn(function() seen=i.Changed:Wait() end)
i.MaxValue=4
assert(i.Value==8)
i.Value=9
task.wait()
assert(seen==4 and i.Value==4)
assert(not pcall(function() d.Value=0/0 end))
assert(d.Value==0.625)"""
        for light in (False,True):
            rc,out=isolated.capture(src,effects_only=light,optimize=light)
            self.assertEqual(rc,0,out[-600:])
            self.assertTrue(any(r.get("scalar_result")=="0.625" for r in map(json.loads,out.splitlines())))

    def test_numeric_loop_successors(self):
        import json
        for args in ("1,1000000,1", "1000000,1,-1"):
            src=("local n=0 for i="+args+" do n+=i end return n").encode()
            rc,out=isolated.capture(src,limit=10000,effects_only=True,optimize=True)
            self.assertEqual(rc,3,out[-300:])
            item=json.loads(out.splitlines()[-1])["numeric_window"]["comparisons"][0]
            self.assertEqual(item["hits"],item["yes"])
            first=tuple(map(float,item["from"].split(" <= ")))
            self.assertEqual(first,(2,1000000) if args.startswith("1,") else (1,999999))
            self.assertEqual(item["left_up"]+item["right_down"],item["hits"]-1)

    def test_control_flow_repeat_with_changing_counter(self):
        import json
        src=b"local t={0} while true do t[1]+=1 if t[1]<10 then t[1]+=1 end end"
        for limit in (4000,30000):
            rc,out=isolated.capture(src,limit=limit,effects_only=True,optimize=True,branch_window=True)
            self.assertEqual(rc,3,out[-300:])
            tail=json.loads(out.splitlines()[-1])
            rep=tail["control_flow_repeat"]
            start=rep["first_observed"]-tail["access_start"]
            rows=[x[:5] for x in tail["access_window"]]
            p=rep["period"]
            self.assertGreater(p,0)
            self.assertEqual(rep["last_observed"],limit)
            self.assertEqual(rep["whole_cycles"],(len(rows)-start)//p)
            self.assertGreaterEqual(rep["whole_cycles"],3)
            self.assertEqual(rep["reaches_window_start"],limit==30000)
            self.assertEqual(rows[start:-p],rows[start+p:])
            if start:self.assertNotEqual(rows[start-1],rows[start-1+p])
            self.assertGreater(tail["last_numeric_store_change"],limit-100)

    def test_branch_window_records_successors(self):
        import json
        src=b"local i=0 while true do i+=1 if i%2==1 then i+=2 end end"
        rc,out=isolated.capture(src,limit=150000,effects_only=True,optimize=True,branch_window=True)
        self.assertEqual(rc,3,out[-300:])
        t=json.loads(out.splitlines()[-1])
        rows=t["branch_window"]
        self.assertEqual(len(t["access_window"]),16384)
        self.assertEqual(t["access_start"],150000-16384+1)
        for row in rows[-20:]:
            step=row["step"]-t["access_start"]
            self.assertEqual(t["access_window"][step][3],row["pc"])
            self.assertEqual(t["access_window"][step+1][3],row["successor"])
        self.assertEqual(len(rows),8192)
        self.assertEqual([{k:v for k,v in r.items() if k!="successor"} for r in rows[-16:]],t["recent_conditions"])
        self.assertTrue(all(x["step"]<y["step"] for x,y in zip(rows,rows[1:])))
        self.assertTrue(any(len({x["successor"] for x in rows if x["pc"]==pc})==2 for pc in {r["pc"] for r in rows}))
        with self.assertRaises(ValueError):
            isolated.capture(src,branch_window=True,compact=True,effects_only=True,optimize=True)

    def test_numeric_comparison_window(self):
        import json
        src=b"local i=0 while true do i+=1 if i<100 then i+=2 end end"
        rc,out=isolated.capture(src,limit=200000,effects_only=True,optimize=True)
        self.assertEqual(rc,3,out[-300:])
        window=json.loads(out.splitlines()[-1])["numeric_window"]
        self.assertEqual(window["samples"],8192)
        item=next(x for x in window["comparisons"] if x["to"].endswith(" < 100"))
        self.assertEqual(item["left_up"],item["hits"]-1)
        self.assertEqual(item["left_down"]+item["right_up"]+item["right_down"]+item["yes"],0)
        self.assertLess(item["first"],item["last"])

    def test_late_conditions(self):
        import json
        src=b"""local i=0
while true do
    i+=1
    if i<100 then i+=2 end
end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,limit=10000,effects_only=opt,optimize=opt)
            self.assertEqual(rc,3,out[-500:])
            rows=json.loads(out.splitlines()[-1])["recent_conditions"]
            self.assertEqual(len(rows),16)
            steps=[r["step"] for r in rows]
            self.assertEqual(steps,sorted(set(steps)))
            self.assertTrue(7952<steps[0]<steps[-1]<10000)
            self.assertTrue(all(r["thread"]==1 and r["depth"]>0 and r["pc"]>=0 for r in rows))
            comparisons=[r for r in rows if r["predicate"].endswith(" < 100")]
            self.assertGreaterEqual(len(comparisons),8)
            self.assertTrue(all(not r["result"] for r in comparisons))
            self.assertTrue(all((r["predicate"]=="truthy(true)") == r["result"] for r in rows))
