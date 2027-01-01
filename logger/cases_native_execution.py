from pathlib import Path
import json
import os
import subprocess
import tempfile
from flow import summarize

ROOT = Path(__file__).resolve().parent
EXE = ROOT / ".build/native" / ("karity-logger.exe" if os.name == "nt" else "karity-logger")


class ExecutionCases:
    def test_mutations_and_origin_returns(self):
        for change,expected in [
            ('local other=t;other[0]=NewValue','NewValue'),
            ('rawset(t,0,NewValue)','NewValue'),
            ('table.clear(t)',None),
            ('local function get() return NewValue end;t[0]=get()','NewValue'),
            ('local function put(v) t[0]=v end;put(NewValue)','NewValue'),
            ('coroutine.wrap(function() local x=1 end)()','OldValue'),
            ('local n=0;for i=1,60000 do n+=i end;t[0]=NewValue','NewValue')]:
            with self.subTest(change=change):
                self.trace('pcall(function() local t={};t[0]=OldValue;'+change+';t[0]({a=1,b={4}}) end)')
                row,=[r for r in self.rows if r['event']=='protected_error']
                self.assertEqual(row.get('nil_origins',[{}])[-1].get('key'),expected)
                self.assertIn('{["a"] = 1, ["b"] = {[1] = 4}}',row['failed_call'])

    def test_nil_slot_history(self):
        self.trace('''local function fail()
    local t={}
    t[0]=MissingFirst
    t[0]=MissingLast
    t[0]("text")
end
pcall(fail)
pcall(function()
    local t={}
    t[0]=MissingFirst
    t[0]=nil
    t[0]("another")
end)''')
        first,cleared=[r for r in self.rows if r['event']=='protected_error']
        self.assertEqual([x['key'] for x in first['nil_origins']],['MissingFirst','MissingLast'])
        self.assertNotIn('nil_origins',cleared)

    def test_caught_call(self):
        self.trace('''local changed=false
local t=setmetatable({},{__tostring=function() changed=true end})
pcall(function() MissingHandler("example", 7, false, nil, t) end)
pcall(error,"attempt to call a nil value")
assert(not changed)''')
        real,fake=[r for r in self.rows if r['event']=='protected_error']
        self.assertEqual(real.get('failed_call'),'MissingHandler("example", 7, false, nil, <table>)')
        self.assertNotIn('failed_call',fake)

    def test_action_events(self):
        self.trace((ROOT / "action_events_test.luau").read_text(encoding="utf8"))

    def test_value_codec(self):
        rows=self.trace((ROOT / "value_codec_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "value codec ok")',rows)

    def test_local_endpoints(self):
        rows=self.trace((ROOT / "local_endpoints_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local endpoints ok")',rows)

    def test_local_systems(self):
        rows=self.trace((ROOT / "local_systems_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local systems ok")',rows)

    def test_local_callbacks(self):
        rows=self.trace((ROOT / "local_callbacks_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local callbacks ok")',rows)

    def test_local_checks(self):
        rows=self.trace((ROOT / "local_checks_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local checks ok")',rows)

    def test_local_remote(self):
        rows=self.trace((ROOT / "local_remote_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "remote callbacks ok")',rows)

    def test_local_services(self):
        rows=self.trace((ROOT / "local_services_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local services ok")',rows)

    def test_local_objects(self):
        rows=self.trace((ROOT / "local_objects_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local objects ok")',rows)

    def test_option_values(self):
        rows=self.trace((ROOT / "option_values_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "options ok")',rows)

    def test_property_values(self):
        self.trace((ROOT / "property_values_test.luau").read_text(encoding="utf8"))

    def test_studio_values(self):
        self.trace((ROOT / "studio_values_test.luau").read_text(encoding="utf8"))

    def test_environment_values(self):
        self.trace((ROOT / "environment_test.luau").read_text(encoding="utf8"))

    def test_local_service_values(self):
        self.trace((ROOT / "service_values_test.luau").read_text(encoding="utf8"))

    def test_shared_tables(self):
        self.trace("""local S=SharedTable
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
assert(not pcall(S.clone,x,1))""")

    def test_local_members_and_capability_sets(self):
        self.trace("""local o=Instance.new("ObjectValue")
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
assert(not pcall(C.new,1) and not pcall(C.new,Enum.Axis.X))""")

    def test_part_defaults_and_alias_access(self):
        self.trace("""local p=Instance.new("Part")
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
assert(not pcall(r.NextNumber,p))""")

    def test_engine_error_boundaries(self):
        self.trace("""local r=Random.new(11)
local o=Instance.new("Folder")
local s=SharedTable.new()
local ok,e=pcall(function()r:UnknownMethod()end)
assert(not ok and e=="UnknownMethod is not a valid member of Random")
ok,e=pcall(function()return r.UnknownMember end)
assert(not ok and e=="UnknownMember is not a valid member of Random")
ok,e=pcall(function()s.a=o end)
assert(not ok and e=="Instances can not be stored in a SharedTable")
ok,e=pcall(function()SharedTable.new(nil) end)
assert(not ok and string.find(e,"invalid argument",1,true))""")

    def test_event_catalog_and_color_conversion(self):
        self.trace("""assert(typeof(game.Loaded)=="RBXScriptSignal")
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
task.cancel(co)""")

    def test_bindable_function_values(self):
        self.trace("""local b=Instance.new("BindableFunction")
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
assert(not ok and err=="callback")""")

    def test_player_mouse_values(self):
        self.trace("""local p=game:GetService("Players").LocalPlayer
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
assert(not pcall(function()m.target=1 end))""")

    def test_value_conversions(self):
        self.trace("""local params=CatalogSearchParams.new()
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
assert(#p.FilterDescendantsInstances==1)""")

    def test_custom_script_path(self):
        self.trace("""
assert(script:GetFullName()=="Workspace.My Folder.Test" and script.Name=="Test")
local ok,err=pcall(function() error("bad") end)
assert(not ok and err=="Workspace.My Folder.Test:3: bad",err)
""","--script-path","Workspace.My Folder.Test")
        self.assertEqual(self.rows[0]["script_path"],"Workspace.My Folder.Test")

    def test_script_identity(self):
        self.trace("""assert(debug==nil)
assert(typeof(script)=="Instance" and script.ClassName=="Script")
assert(script:IsA("BaseScript") and script:isA("LuaSourceContainer"))
assert(script:GetFullName()=="Workspace.Script" and script.Name=="Script" and script.Parent==workspace)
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
assert(script:GetFullName()=="Group.Nested")
script.Parent=nil
folder:Destroy()""")

    def test_local_json_decode(self):
        self.trace(r"""
            local h = game:GetService("HttpService")
            local decode = h.JSONDecode
            local data = decode(h,'{"items":[1,null,3],"x":1,"x":2,"y":false}')
            assert(data.items[1] == 1 and data.items[2] == nil and data.items[3] == 3)
            assert(data.x == 2 and data.y == false and getmetatable(data) == nil)
            assert(h:JSONDecode('"\\ud83d\\ude00\\u0000"') == utf8.char(0x1f600).."\0")
            assert(select("#",decode(h,"null")) == 1 and decode(h,"null") == nil)
            assert(decode(h,"-2.51e+2") == -251)
            local bytes = buffer.fromstring("a\0b\255")
            assert(buffer.tostring(decode(h,h:JSONEncode(bytes))) == buffer.tostring(bytes))
            assert(decode(h,h:JSONEncode(math.huge)) == math.huge)
            for _,bad in ipairs({"","[1,]","01","true false","1e999",'"\\ud800"',
                '{"m":null,"t":"buffer","base64":"===="}',string.rep("[",66)..string.rep("]",66)}) do
                assert(not pcall(decode,h,bad))
            end
            assert(decode(h,"true") == true)
        """)

    def test_service_values_and_offline_encoding(self):
        self.trace(r"""
            local w = game:GetService("Workspace")
            local now = w.GetServerTimeNow
            assert(w == workspace and w:GetServerTimeNow() <= now(w))
            local c = w.CurrentCamera
            assert(c.Parent == w and c:IsA("Camera") and typeof(c.ViewportSize) == "Vector2")
            assert(c.ViewportSize.X > 0 and not pcall(function() c.ViewportSize = Vector2.zero end))
            local h = game:GetService("HttpService")
            local enc = h.JSONEncode
            assert(enc(h, nil) == "null" and enc(h,{}) == "[]")
            assert(h:JSONEncode({1,nil,3}) == "[1,null,3]")
            assert(enc(h,{[3]=5}) == '{"3":5}')
            assert(enc(h,{1,b=2}) == "[1]")
            assert(enc(h,{1e-6,1e21}) == "[0.000001,1e21]")
            assert(enc(h,"a\0b") == '"a\\u0000b"')
            assert(enc(h,buffer.fromstring("hello")) == '{"m":null,"t":"buffer","base64":"aGVsbG8="}')
            local x = {} x.x=x
            assert(not pcall(enc,h,x) and not pcall(enc,h,"\255"))
            assert(enc(h,{{},{}}) == "[[],[]]")
        """)

    def test_tail_does_not_format_or_infer_guest_comparisons(self):
        self.trace("""local mt={__lt=function() return false end,
    __tostring=function() error("unexpected coercion") end}
local a,b=setmetatable({},mt),setmetatable({},mt)
while true do
    if a then
        if a<b then error("unexpected result") end
    end
end""","--limit","10000",status=3)
        rows=self.rows[-1]["recent_conditions"]
        self.assertTrue(any(r["predicate"].startswith("truthy(r") for r in rows))
        self.assertFalse(any(" < " in r["predicate"] for r in rows))

    def test_control_point_changed(self):
        self.trace("""local p=Instance.new("Path2D",Instance.new("Frame"))
local sizes={}
local a=Path2DControlPoint.new(UDim2.new())
local b=Path2DControlPoint.new(UDim2.fromOffset(10,0))
local signal=p.ControlPointChanged
local listener=signal:Connect(function(...)
    assert(select("#",...)==0)
    table.insert(sizes,#p:GetControlPoints())
end)
p:SetControlPoints({a,b})
assert(#sizes==0)
task.wait()
p.Thickness=5
p.Color3=Color3.new(1,0,0)
p:InsertControlPoint(2,a)
task.wait()
p:UpdateControlPoint(2,b)
task.wait()
p:RemoveControlPoint(2)
task.wait()
assert(not pcall(p.RemoveControlPoint,p,12))
assert(not pcall(p.SetControlPoints,p,{a,5}))
local copy=p:Clone()
assert(copy.ControlPointChanged~=signal)
copy:SetControlPoints({})
listener:Disconnect()
p:SetControlPoints({})
return table.concat(sizes,",")""")
        self.assertEqual(self.rows[-1]["code"],'return "2,3,3,2"')
        self.assertFalse(any(r["event"]=="callback_error" for r in self.rows))

    def test_local_part_pivot(self):
        self.trace("""local p=Instance.new("Part")
p.PivotOffset=CFrame.new(0,1,0)
local hits=0
p:GetPropertyChangedSignal("Position"):Connect(function() hits+=1 end)
local target=CFrame.new(3,4,5)
p:PivotTo(target)
assert(p:GetPivot():FuzzyEq(target))
assert(p.Position==Vector3.new(3,3,5) and hits==0)
print(p.Position)""")
        self.assertEqual(sum(":PivotTo(" in r.get("code","") for r in self.rows),1)

    def test_frame_operations(self):
        code=self.trace("""local t=CFrame.new(2,3,4)
local a=t*CFrame.Angles(0,math.pi/2,0)
local v=Vector3.new(1,0,0)
assert((a*v-Vector3.new(2,3,3)).Magnitude<1e-5)
assert((a*a:Inverse()):FuzzyEq(CFrame.identity))
assert(CFrame.new(a:GetComponents()):FuzzyEq(a))
local v1,v2=a:PointToWorldSpace(v,Vector3.zero)
assert(v2==t.Position)
assert((a:PointToObjectSpace(v1)-v).Magnitude<1e-5)
assert((a:VectorToObjectSpace(a:VectorToWorldSpace(v))-v).Magnitude<1e-5)
assert(a:ToWorldSpace(a:ToObjectSpace(t)):FuzzyEq(t))
assert((a.LookVector+Vector3.xAxis).Magnitude<1e-6)
local p=Instance.new("Part")
p.CFrame=a
print(p.CFrame)""")
        self.assertIn("local frame3 = frame * frame2",code)
        self.assertIn("part.CFrame = frame3",code)
        self.assertIn("print(frame3)",code)
        self.assertTrue(next(r for r in self.rows if r['event']=='output')['inputs'])

    def test_engine_table_outputs(self):
        codes=self.trace("""local f=Instance.new("Folder")
f:AddTag("Box")
local a=f:GetTags()
print(a)
a[1]="New"
print(a)
a[1]=nil
print(a)
print(f:GetAttributes(), f:GetChildren(), f:GetDescendants())""")
        self.assertIn("local tags = folder:GetTags()",codes)
        self.assertEqual(codes.count("print(tags)"),3)
        self.assertIn('tags[1] = "New"',codes)
        self.assertIn('tags[1] = nil',codes)
        self.assertIn('print(attributes, children, descendants)',codes)
        self.assertFalse(any(r['event']=='table_new' for r in self.rows))

    def test_clone_unknown_and_unsupported_values(self):
        self.trace("""local f=Instance.new("Folder")
f.Metadata=setmetatable({}, {__index=function() error("unwanted") end})
f.Handler=function() error("unwanted") end
local a=f:Clone()
local b=workspace:Clone()
return a~=f""","--infer-members")
        self.assertEqual(self.rows[-1]["code"],"return true")
        self.assertTrue(next(r for r in self.rows if r.get("action")=="Clone")["clone_partial"])
        self.assertTrue(any(r.get("external") and r.get("operation")=="Clone" for r in self.rows))

    def test_static_aliases_and_writes(self):
        def inspect(code):
            with tempfile.TemporaryDirectory() as folder:
                path=Path(folder)/"methods.luau"
                path.write_text(code)
                return json.loads(subprocess.check_output([EXE,"inspect",path],timeout=5))
        src="""local t={init=function(self)
        local f=self.act local g=f g(self)
        self.counter+=1 self.act=nil
        do local f=print f(2) end
        end,act=function(self) return self.counter end}
        return t:init()"""
        report=inspect(src)
        self.assertEqual(report["entry"],"init")
        row=report["fields"][0]
        self.assertEqual(row["calls"],{})
        self.assertEqual(row["indirect"],{"act":1})
        self.assertEqual(row["writes"],{"act":1,"counter":1})
        self.assertEqual(inspect(src.replace("g(self)","g=print g(self)"))["fields"][0]["indirect"],{})
        self.assertEqual(inspect(src.replace("return t:init()","t={} return t:init()"))["entry"],"")
        self.assertEqual(inspect(src.replace("return t:init()","t:act() return t:init()"))["entry"],"")

    def test_alias_rejects_nil_name(self):
        text = self.trace('local a=game:GetService("Players"); local b=game:GetService("Players"); '
                          'a.Name="Test"; print(b.Name); assert(not pcall(function() a.Name=nil end)); return a==b,b.Name')
        self.assertIn('print("Test")', text)
        self.assertEqual(text[-1], 'return true, "Test"')

    def test_explicit_bindable_event(self):
        src="""local bus=Instance.new("BindableEvent")
local n=0
local c=bus.Event:Connect(function(a,b,c)
    assert(a==2 and b==nil and c=="ok")
    n+=a
end)
local first=bus.Event:Once(function() n+=10 end)
bus.Changed:Connect(function() error("not this signal") end)
bus:Fire(2,nil,"ok")
local send=bus.Fire
send(bus,2,nil,"ok")
c:Disconnect()
bus:Fire(2,nil,"ok")
return n,c.Connected,first.Connected"""
        for mode in ("--flow","--summary"):
            text=self.trace(src,mode)
            self.assertEqual(text[-1],"return 14, false, false")
            begins=[r for r in self.rows if r["event"]=="callback_begin"]
            self.assertEqual([r["fire"] for r in begins],[1,1,2])
            self.assertEqual([r["once"] for r in begins],[False,True,False])
            self.assertEqual(len({r["callback_thread"] for r in begins}),3)
            self.assertEqual(sum(r["event"]=="callback_end" for r in self.rows),3)

    def test_value_comparison_without_guest_equality(self):
        self.trace("""local p=Instance.new("Frame")
local changes=0
p.Changed:Connect(function() changes+=1 end)
local mt={__eq=function() print("unexpected") return true end}
local x=setmetatable({},mt)
p.Field=x
p.Field=x
p.Field=setmetatable({},mt)
p.Size=UDim2.new(1,0,1,0)
p.Size=UDim2.new(1,0,1,0)
p.Offset=Vector2.new(1,2)
p.Offset=Vector2.new(1,2)
return changes""","--infer-members")
        self.assertFalse(any(r["event"]=="output" for r in self.rows))
        self.assertEqual(self.rows[-1]["code"],"return 4")

    def test_color_values(self):
        text=self.trace("""
local c=Color3.fromRGB(255,0,128)
local a=Color3.fromHex("#f08")
local red=Color3.new(1,0,0)
local blue=Color3.fromHSV(2/3,1,1)
assert(red:ToHSV()==1 and Color3.new():ToHSV()==0)
assert(Color3.new(5/6,0,1):ToHex()=="d500ff")
assert(Color3.fromRGB(7,17,51):ToHSV()==0.6287878751754761)
local h,s,v=blue:ToHSV()
local mix=red:Lerp(blue,0.5)
return typeof(c),c.R,c.G,c:ToHex(),a==Color3.fromHex("FF0088"),h==0.6666666865348816,s,v,mix.R,mix.B
""")
        self.assertEqual(text[-1],'return "Color3", 1, 0, "ff0080", true, true, 1, 1, 0.5, 0.5')
        self.assertIn("local color = Color3.fromRGB(255, 0, 128)",text)

    def test_instance_constructor_alias(self):
        text=self.trace("""
local create=Instance.new
local parent=create("ScreenGui")
local child=create("TextButton",parent)
local invalid=pcall(create,"Frame",false)
return type(Instance),typeof(create),child.Parent==parent,invalid
""")
        self.assertEqual(text[-1],'return "table", "function", true, false')
        self.assertIn('local screenGui = Instance.new("ScreenGui")',text)
        self.assertIn('local textButton = Instance.new("TextButton", screenGui)',text)
        self.assertFalse(any('instanceNew' in line for line in text))

    def test_uncaught_error(self):
        self.trace('error("broken")', status=1)
        self.assertEqual(self.rows[-1]["event"], "error")
        self.assertIn("broken", self.rows[-1]["code"])

    def test_conditional_operands(self):
        for mode in ("--flow","--summary"):
            self.trace("""local function decide(x, label, enabled)
    if x < 5 and label == "ok" and enabled then print("yes") end
end
decide(2,"ok",true)
decide(8,"ok",true)""",mode)
            path=[r for r in self.rows if r["event"]=="condition"]
            self.assertEqual([r["result"] for r in path],[True,True,True,False],path)
            self.assertIn("x = 2",path[0]["values"])
            self.assertIn("label",path[1]["predicate"])
            self.assertIn("enabled",path[2]["predicate"])
            self.assertTrue(all("destination" in r for r in path))
            report=summarize(self.rows)
            self.assertEqual(len(report["comparisons"]),4)
            self.assertEqual(sum(site.get("true_count",0) for site in report["sites"]),3)
            self.assertEqual(sum(site.get("false_count",0) for site in report["sites"]),1)

    def test_condition_bounded_no_guest_format(self):
        self.trace("""local mt={__tostring=function() error("no") end}
local x=setmetatable({},mt)
for i=1,1000 do if x==nil then error("no") end end
return true""","--summary")
        self.assertTrue(any(r["event"]=="condition_limit" for r in self.rows))
        self.assertEqual(sum(r["event"]=="condition" for r in self.rows),12)
        self.assertTrue(any(r["event"]=="branch_summary" and r["jumps"]+r["passes"]>=1000 for r in self.rows))

    def test_metadata_and_value_defaults(self):
        self.trace("""local root=Instance.new("Folder")
local m=Instance.new("UnionOperation",root)
assert(m:IsA("PartOperation") and m:IsA("BasePart") and m:IsA("PVInstance"))
assert(root:FindFirstChildWhichIsA("BasePart")==m)
assert(workspace:IsA("WorldRoot") and workspace:IsA("Model"))
assert(game.PathfindingService==game:GetService("PathfindingService"))
assert(Instance.new("CFrameValue").Value==CFrame.identity)
assert(Instance.new("ObjectValue").Value==nil)
local flag=Instance.new("BoolValue")
local n=0
flag.Changed:Connect(function(v) if v then n+=1 end end)
assert(not flag.Value)
flag.Value=false
flag.Value=true
assert(n==1)""")

    def test_property_comparison_lineage(self):
        self.trace("""local p=Instance.new("Part")
if p.Material==Enum.Material.Plastic and not p.Anchored and p:IsA("BasePart") then
    print("ok")
end
local function other(flag) if flag then print("other") end end
other(false)""","--summary")
        conditions=[r for r in self.rows if r["event"]=="condition"]
        self.assertEqual([r["predicate"] for r in conditions],
            ['part.Material == Enum.Material.Plastic','truthy(part.Anchored)','truthy(part:IsA("BasePart"))','truthy(flag)'])
        self.assertTrue(all(r.get("inputs") for r in conditions[:3]))
        self.assertFalse(conditions[-1].get("inputs"))

    def test_local_actor_and_descendant(self):
        self.trace("""local root=Instance.new("Folder")
local actor=Instance.new("Actor",root)
local p=Instance.new("Part",actor)
p.Name="Tip"
assert(root:FindFirstChild("Tip")==nil)
assert(root:FindFirstDescendant("Tip")==p)
assert(p:GetActor()==actor)
p.Parent=root
assert(p:GetActor()==nil)
p:Destroy()
assert(root:FindFirstDescendant("Tip")==nil)""","--summary")

    def test_recent_branch_boundaries(self):
        src="""local function inner() print("inner") end
local function run(flag)
    if flag then
        print("before")
        inner()
        print("returned")
        task.wait()
        print("resumed")
    end
end
run(true)"""
        for mode in ("--flow","--summary"):
            self.trace(src,mode)
            outputs=[r for r in self.rows if r["event"]=="output"]
            self.assertEqual(len(outputs),4)
            self.assertIn("recent_branch",outputs[0])
            self.assertFalse(any("recent_branch" in r for r in outputs[1:]))

    def test_observed_stacks(self):
        src="""local function inner()
    for i=1,2 do print(i) end
end
local function outer()
    inner()
end
outer()
"""
        for mode in ("--summary","--flow"):
            self.trace(src,mode)
            first,second=[r for r in self.rows if r["event"]=="output"]
            self.assertEqual(first["stack_id"],second["stack_id"])
            self.assertNotIn("frames",second)
            frames=first["frames"]
            self.assertEqual([f["line"] for f in frames],[2,5,7])
            self.assertEqual([f["name"] for f in frames[:2]],["inner","outer"])
            self.assertFalse(any("stack_id" in r for r in self.rows if r["event"]=="step"))

    def test_stack_keys_separate_hosts_and_parent_sites(self):
        src="""local function log() print("item") end
local function wrapper() log() end
local function handle(err) return err end
for i=1,3 do
    wrapper() wrapper()
    pcall(wrapper)
    xpcall(wrapper,handle)
end"""
        for flags in ((),("--flow",),("--summary",)):
            self.trace(src,*flags)
            rows=[r for r in self.rows if r["event"]=="output"]
            keys=[r["stack_id"] for r in rows]
            self.assertEqual(len(set(keys)),4)
            self.assertEqual(keys,keys[:4]*3)
            self.assertEqual(len(keys),12)
            self.assertEqual([r["frames"][0]["name"] for r in rows[:4]],["log"]*4)
            self.assertNotEqual(rows[0]["frames"][-1]["pc"],rows[1]["frames"][-1]["pc"])
            self.assertEqual(rows[2]["frames"][2],{"host":"pcall"})
            self.assertEqual(rows[3]["frames"][2],{"host":"xpcall"})
            self.assertTrue(all("frames" not in r for r in rows[4:]))
            self.assertEqual(len({r["frame_calls"][1] for r in rows}),12)

    def test_recursive_and_protected_stacks(self):
        self.trace("""local function recurse(n)
    if n>0 then recurse(n-1) else print("leaf") end
end
pcall(recurse,42)
pcall(function() print("inside") error("caught") end)
""","--summary")
        leaf,inside=[r for r in self.rows if r["event"]=="output"]
        self.assertTrue(leaf["frames"][-1]["truncated"])
        self.assertGreater(sum(f.get("name")=="recurse" for f in leaf["frames"]),2)
        self.assertIn("pcall",[f.get("host") for f in inside["frames"]])
        self.assertTrue(any(r["event"]=="protected_error" and r.get("stack_id") for r in self.rows))

    def test_summary_cache_collisions(self):
        # Exercise more than 256 distinct source lines and conditional PCs.
        code = "local x=0\nfor j=1,3 do\n"+"if j%2==0 then x+=1 end\n"*320+"end\nreturn x"
        self.trace(code, "--flow")
        raw = summarize(self.rows)
        self.trace(code, "--summary")
        compact = summarize(self.rows)
        self.assertGreater(len(compact["sites"]),256)
        self.assertGreater(len(compact["lines"]),256)
        self.assertEqual(raw["lines"],compact["lines"])
        self.assertCountEqual(raw["sites"],compact["sites"])
        self.assertEqual(self.rows[-1]["code"],"return 320")

    def test_recursive_call_scope_survives_interleaving(self):
        src="""local function recur(n, tag)
    print(tag,n)
    if n>0 then recur(n-1,tag) else task.wait() end
    warn(tag,n)
end
task.spawn(function() recur(2,"child") end)
recur(2,"main")
print("outside")"""
        reference=None
        for flags in ((),("--summary",),("--flow",)):
            self.trace(src,*flags)
            outputs=[r for r in self.rows if r["event"]=="output"]
            self.assertEqual(len(outputs),13)
            self.assertNotIn("frame_calls",outputs[-1])
            by_thread={}
            for row in outputs[:-1]:
                by_thread.setdefault(row["thread"],[]).append(row["frame_calls"])
            self.assertEqual(len(by_thread),2)
            ids=set()
            for rows in by_thread.values():
                self.assertEqual(rows[:3],rows[3:][::-1])
                self.assertEqual(rows[2][::2],[0,1,2])
                self.assertEqual(rows[2][3::2],rows[1][1::2])
                self.assertEqual(rows[2][-1],rows[0][-1])
                ids.update(rows[2][1::2])
            self.assertEqual(len(ids),6)
            if reference is not None:
                self.assertEqual(reference,by_thread)
            reference=by_thread

    def test_observed_call_graph(self):
        src="""local function increment(n) return n+1 end
local function twice(n)
    return increment(increment(n))
end
local x=0
for i=1,5 do x=twice(x) end
return x"""
        self.trace(src,"--flow")
        calls=summarize(self.rows)["calls"]
        self.assertEqual(sorted((r["line"],r["definition"],r["count"]) for r in calls),
                         [(3,1,5),(3,1,5),(6,2,5)])
        self.trace(src,"--summary")
        self.assertEqual(summarize(self.rows)["calls"],calls)
        self.trace("local f=function() end; print(1); print(2); game.Changed:Connect(f)","--summary")
        self.assertEqual(summarize(self.rows)["calls"],[])

    def test_late_conditions(self):
        src="""local i=0
while true do
    i+=1
    if i<100 then i+=2 end
end"""
        for mode in ("--summary","--flow","--json"):
            self.trace(src,mode,"--limit","10000",status=3)
            rows=self.rows[-1]["recent_conditions"]
            self.assertEqual(len(rows),16)
            steps=[r["step"] for r in rows]
            self.assertEqual(steps,sorted(set(steps)))
            self.assertTrue(7952<steps[0]<steps[-1]<10000)
            self.assertTrue(all(r["thread"]==1 and r["depth"]>0 and r["pc"]>=0 for r in rows))
            comparisons=[r for r in rows if r["predicate"].endswith(" < 100")]
            self.assertGreaterEqual(len(comparisons),8)
            self.assertTrue(all(not r["result"] for r in comparisons))
            self.assertTrue(all((r["predicate"]=="truthy(true)") == r["result"] for r in rows))

    def test_long_trace(self):
        code = "local n=0; for i=1,60000 do n+=i end; return n"
        self.trace(code, "--summary")
        self.assertEqual(self.rows[-1]["code"], "return 1800030000")
        self.assertLess(len(self.rows), 20)
        self.trace(code, "--flow", status=3)
        self.assertEqual(len(self.rows), 20000)
        self.assertEqual(self.rows[-1]["seq"], 20000)
        self.assertIn("event budget", self.rows[-1]["code"])

    def test_table_snapshots(self):
        text=self.trace("""
local child={x=4}
local t={a=child,b=child}
t.self=t
print(t,t)
child.x=5
t.a=nil
print(t)
return t
""")
        self.assertEqual(text.count("local data = {}"),1)
        self.assertEqual(text.count("local data2 = {}"),1)
        for line in ["data.a = data2","data.b = data2","data.self = data","data2.x = 4","data2.x = 5","data.a = nil"]:
            self.assertEqual(text.count(line),1,text)
        self.assertLess(text.index("print(data, data)"),text.index("data.a = nil"))
        self.assertEqual(text[-1],"return data")

    def test_table_read_is_raw(self):
        text=self.trace("""
local function bad() error("do not invoke") end
local t=setmetatable({[2]=false,["end"]="ok"}, {__index=bad,__iter=bad,__tostring=bad})
print(t)
return t[2]
""")
        self.assertIn('data["end"] = "ok"',text)
        self.assertIn("data[2] = false",text)
        self.assertEqual(text[-1],"return false")

    def test_partial_table_retains_unseen_entries(self):
        text=self.trace("""
local t={a="ok"}
print(t)
t.a=string.rep("x",5000)
print(t)
t.a="new"
return t
""")
        self.assertIn("table_partial",[r["event"] for r in self.rows])
        self.assertNotIn("data.a = nil",text)
        self.assertIn('data.a = "new"',text)

    def test_printable_unicode_and_invalid_sequences(self):
        text=self.trace(r'print("한글 🌍", "a\255한\000", "\226\128\174", "\237\160\128", "\240\128\128\128")')
        self.assertIn(r'print("한글 🌍", "a\255한\000", "\226\128\174", "\237\160\128", "\240\128\128\128")',text)
        self.assertIn('data["제목"] = "메뉴"',self.trace('return {["제목"]="메뉴"}'))

    def test_table_alias_and_binary(self):
        text = self.trace(r'local t={}; print(t,t,"a\000\255\n")')
        self.assertIn(r'print(data, data, "a\000\255\n")', text)
