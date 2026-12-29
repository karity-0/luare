from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest
from flow import summarize

ROOT = Path(__file__).resolve().parent
EXE = ROOT / ".build/native" / ("karity-logger.exe" if os.name == "nt" else "karity-logger")


class LoggerTests(unittest.TestCase):
    def test_instance_creation_catalog(self):
        self.trace("""
local parent=Instance.new("Folder")
for _,class in ipairs({"qwzx123","BasePart","Players","ServiceProvider","part"}) do
    local ok,err=pcall(Instance.new,class,parent)
    assert(not ok and err=='Unable to create an Instance of type "'..class..'"',tostring(err))
end
assert(#parent:GetChildren()==0)
assert(Instance.new("Part",parent):IsA("BasePart"))
local ok,err=pcall(Instance.new,"Player")
assert(not ok and err:find("WritePlayer",1,true))
""")

    def test_primitive_defaults(self):
        self.trace("""
assert(type(workspace.DistributedGameTime)=="number" and workspace.DistributedGameTime==0)
assert(type(game.CreatorId)=="number" and game.CreatorId==0)
workspace.Gravity=77
assert(workspace.Gravity==77)
""")
        modeled=[r["code"] for r in self.rows if r.get("modeled") is True]
        for field in ("DistributedGameTime","CreatorId"):
            self.assertEqual(sum(field in code for code in modeled),2)
        self.assertFalse(any("Gravity" in code for code in modeled))

    def test_primitive_catalog(self):
        import re
        data=(ROOT/"api_data.inc").read_text(encoding="utf8")
        def table(name):
            return data.split(name+"[]={",1)[1].split("};",1)[0]
        kinds={"double":"number","int":"number","int64":"number","float":"number",
               "bool":"boolean","string":"string"}
        rules=re.findall(r'\{"([^"]+)","(\w+)",',table("propertyRules"))
        props=dict(re.findall(r'\{"([^"]+)","([^"]+)"\}',table("propertyTypes")))
        declared={key:t for key,t in rules if t in kinds}
        self.assertEqual(set(declared.values()),set(kinds))
        missing=[key for key,t in declared.items() if props.get(key)!=t]
        self.assertEqual(len(missing),0,missing[:10])

        # Check every accessible class in batches below the worker event limits.
        classes=re.findall(r'\{"(\w+)","\w*",(true|false),(true|false)\}',table("classesDB"))
        groups={}
        for key,t in props.items():
            if t in kinds:
                cls,field=key.split(".",1)
                groups.setdefault(cls,[]).append((field,kinds[t]))
        cases=[]
        for cls,service,blocked in classes:
            if cls not in groups:
                continue
            if cls=="DataModel":expr="game"
            elif cls=="Player":expr="game.Players.LocalPlayer"
            elif service=="true":expr=f'game:GetService("{cls}")'
            elif blocked=="false":expr=f'Instance.new("{cls}")'
            else:continue
            fields=",".join('{"'+f+'","'+t+'"}' for f,t in groups[cls])
            cases.append(f'check(function() return {expr} end,{{{fields}}})')
        self.assertGreater(len(cases),100)
        for i in range(0,len(cases),12):
            self.trace("""
local function check(create,fields)
    local ok,obj=pcall(create)
    if not ok then return end
    for _,pair in ipairs(fields) do
        local readable,v=pcall(function() return obj[pair[1]] end)
        if readable then
            assert(type(v)==pair[2],obj.ClassName.."."..pair[1].." got "..type(v))
        end
    end
end
"""+"\n".join(cases[i:i+12]))

    def test_client_registry(self):
        rows=self.trace((ROOT / "test_registry_test.luau").read_text(encoding="utf8"),"--client-startup")
        self.assertIn('print("registry ok")',rows)
        self.trace('local s=game:GetService("TestService") assert(not s.Enabled and not pcall(s.ListTests,s))')

    def test_action_events(self):
        self.trace((ROOT / "action_events_test.luau").read_text(encoding="utf8"))

    def test_collection_motion(self):
        self.trace((ROOT / "collection_motion_test.luau").read_text(encoding="utf8"))

    def test_screen_hits(self):
        self.trace((ROOT / "screen_hits_test.luau").read_text(encoding="utf8"))

    def test_property_visibility(self):
        self.trace((ROOT / "property_visibility_test.luau").read_text(encoding="utf8"))

    def test_offline_assets(self):
        rows=self.trace((ROOT / "offline_assets_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "assets ok")',rows)

    def test_camera_controls(self):
        rows=self.trace((ROOT / "camera_controls_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "orbit ok")',rows)

    def test_empty_sha1(self):
        self.trace("""
local e=game:GetService("EncodingService")
local digest=e:ComputeStringHash("",Enum.HashAlgorithm.Sha1)
local hex=digest:gsub(".",function(c) return string.format("%02x",string.byte(c)) end)
assert(hex=="da39a3ee5e6b4b0d3255bfef95601890afd80709")
assert(buffer.tostring(e:ComputeBufferHash(buffer.create(0),Enum.HashAlgorithm.Sha1))==digest)
""")

    def test_content_digest(self):
        rows=self.trace((ROOT / "content_digest_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "content ok")',rows)

    def test_session_data(self):
        rows=self.trace((ROOT / "session_data_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local data ok")',rows)

    def test_sweep(self):
        rows=self.trace((ROOT / "sweep_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "spatial ok")',rows)

    def test_reflection(self):
        rows=self.trace((ROOT / "reflection_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "reflection ok")',rows)

    def test_value_codec(self):
        rows=self.trace((ROOT / "value_codec_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "value codec ok")',rows)

    def test_local_endpoints(self):
        rows=self.trace((ROOT / "local_endpoints_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local endpoints ok")',rows)

    def test_geometry_queries(self):
        rows=self.trace((ROOT / "geometry_queries_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "geometry queries ok")',rows)

    def test_offline_settings(self):
        rows=self.trace((ROOT / "offline_settings_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "offline settings ok")',rows)

    def test_display_effects(self):
        rows=self.trace((ROOT / "display_effects_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "display effects ok")',rows)

    def test_joint_ops(self):
        rows=self.trace((ROOT / "joint_ops_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "joint ops ok")',rows)

    def test_client_player(self):
        rows=self.trace((ROOT / "client_player_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "client player ok")',rows)

    def test_local_systems(self):
        rows=self.trace((ROOT / "local_systems_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local systems ok")',rows)

    def test_asset_copies(self):
        rows=self.trace((ROOT / "asset_copies_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "asset copies ok")',rows)

    def test_navigation(self):
        rows=self.trace((ROOT / "navigation_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "navigation ok")',rows)

    def test_solid_ops(self):
        rows=self.trace((ROOT / "solid_ops_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "solid ops ok")',rows)

    def test_local_callbacks(self):
        rows=self.trace((ROOT / "local_callbacks_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local callbacks ok")',rows)

    def test_studio_catalog(self):
        rows=self.trace((ROOT / "studio_catalog_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "studio catalog ok")',rows)

    def test_avatar_editor(self):
        rows=self.trace((ROOT / "avatar_editor_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "avatar editor ok")',rows)

    def test_account_calls(self):
        rows=self.trace((ROOT / "account_calls_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "account calls ok")',rows)

    def test_guest_input(self):
        rows=self.trace((ROOT / "guest_input_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "guest input ok")',rows)

    def test_service_scope(self):
        rows=self.trace((ROOT / "service_scope_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "service scope ok")',rows)

    def test_desktop_services(self):
        rows=self.trace((ROOT / "desktop_services_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "desktop services ok")',rows)

    def test_typed_results(self):
        rows=self.trace((ROOT / "typed_results_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "typed results ok")',rows)

    def test_observed_defaults(self):
        rows=self.trace((ROOT / "observed_defaults_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "observed defaults ok")',rows)

    def test_local_checks(self):
        rows=self.trace((ROOT / "local_checks_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local checks ok")',rows)

    def test_scene_analysis(self):
        rows=self.trace((ROOT / "scene_analysis_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "scene analysis ok")',rows)

    def test_media_services(self):
        rows=self.trace((ROOT / "media_services_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "media services ok")',rows)

    def test_local_remote(self):
        rows=self.trace((ROOT / "local_remote_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "remote callbacks ok")',rows)

    def test_client_services(self):
        rows=self.trace((ROOT / "client_services_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "client services ok")',rows)

    def test_character_rig(self):
        rows=self.trace((ROOT / "character_rig_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "character rig ok")',rows)

    def test_offline_calls(self):
        rows=self.trace((ROOT / "offline_calls_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "offline calls ok")',rows)

    def test_offline_translator(self):
        rows=self.trace((ROOT / "offline_translator_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "offline translator ok")',rows)

    def test_local_services(self):
        rows=self.trace((ROOT / "local_services_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local services ok")',rows)

    def test_text_objects(self):
        rows=self.trace((ROOT / "text_objects_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "text objects ok")',rows)

    def test_local_objects(self):
        rows=self.trace((ROOT / "local_objects_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "local objects ok")',rows)

    def test_terrain_grid(self):
        rows=self.trace((ROOT / "terrain_grid_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "terrain ok")',rows)

    def test_option_values(self):
        rows=self.trace((ROOT / "option_values_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "options ok")',rows)

    def test_rig_queries(self):
        rows=self.trace((ROOT / "rig_queries_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "rig ok")',rows)

    def test_page_layout(self):
        rows=self.trace((ROOT / "page_layout_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "page ok")',rows)

    def test_devices(self):
        rows=self.trace((ROOT / "devices_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "devices ok")',rows)

    def test_avatar_playback(self):
        rows=self.trace((ROOT / "avatar_playback_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "avatar ok")',rows)

    def test_virtual_frames(self):
        rows=self.trace((ROOT / "virtual_frames_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "frames ok")',rows)

    def test_rigid_values(self):
        rows=self.trace((ROOT / "rigid_values_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "rigid ok")',rows)

    def test_clip_markers(self):
        rows=self.trace((ROOT / "clip_markers_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "markers ok")',rows)

    def test_gui_text(self):
        self.trace((ROOT / "gui_text_test.luau").read_text(encoding="utf8"))

    def test_property_values(self):
        self.trace((ROOT / "property_values_test.luau").read_text(encoding="utf8"))

    def test_studio_values(self):
        self.trace((ROOT / "studio_values_test.luau").read_text(encoding="utf8"))

    def test_local_text(self):
        self.trace((ROOT / "local_text_test.luau").read_text(encoding="utf8"))

    def test_environment_values(self):
        self.trace((ROOT / "environment_test.luau").read_text(encoding="utf8"))

    def test_editable_resources(self):
        self.trace((ROOT / "editable_test.luau").read_text(encoding="utf8"))

    def test_local_service_values(self):
        self.trace((ROOT / "service_values_test.luau").read_text(encoding="utf8"))

    def test_http_generate_guid(self):
        self.trace("""
            local h = game:GetService("HttpService")
            local f = h.GenerateGUID
            local seen = {}
            local function check(s, braces)
                assert(type(s) == "string")
                if braces then
                    assert(#s == 38 and s:sub(1,1) == "{" and s:sub(-1) == "}")
                    s = s:sub(2,-2)
                end
                assert(#s == 36 and not seen[s])
                seen[s] = true
                assert(s:match("^%x%x%x%x%x%x%x%x%-%x%x%x%x%-4%x%x%x%-[89ab]%x%x%x%-%x%x%x%x%x%x%x%x%x%x%x%x$"))
            end
            check(h:GenerateGUID(), true)
            check(f(h,nil), true)
            check(f(h,true), true)
            check(f(h,0), false)
            for i=1,32 do check(f(h,false), false) end
            assert(not pcall(f,h,"hi") and not pcall(f,h,{}))
            assert(not pcall(f,workspace,false))
        """)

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

    def test_legacy_methods_and_brick_colors(self):
        self.trace("""local o=Instance.new("ObjectValue")
assert(o.Name=="Value" and o.ClassName=="ObjectValue" and o.value==nil)
assert(Instance.new("IntValue").Name=="Value")
assert(o.getChildren~=o.GetChildren and o.getChildren==game.getChildren)
assert(o.getAttribute==o.GetAttribute and o.getDescendants==o.GetDescendants)
assert(game.getService~=game.GetService and game:getService("Workspace")==workspace)
assert(game:FindService("Workspace")==workspace and game.findService==game.FindService)
assert(typeof(BrickColor.Random())=="BrickColor" and BrickColor.New(21)==BrickColor.new(21))
assert(BrickColor.Random~=BrickColor.random)""")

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

    def test_service_catalog_names(self):
        self.trace("""for _,lookup in {game.GetService,game.service,game.FindService} do
 assert(lookup(game,"Part")==nil and lookup(game,"workspace")==nil)
 assert(lookup(game,"Workspace"..string.char(0).."tail")==workspace)
 local ok,v=pcall(lookup,game,"UnknownClass")
 assert(not ok and v=="'UnknownClass' is not a valid Service name",tostring(v))
end
assert(game:FindService("RunService")==game:GetService("RunService"))""")

    def test_calendar_duration(self):
        self.trace("""local f=DateTime.fromUniversalTime
assert(f(1970,1,1,1,-2,3,-4).UnixTimestampMillis==-3723004)
assert(f(1970,1,1,0,0,0,2147484).UnixTimestampMillis==-2147483)
assert(f(1970,1,1,0,math.huge).UnixTimestampMillis==128849018880000)
assert(f(65536+1970).UnixTimestampMillis==0)
assert(not pcall(f,nil))
assert(not pcall(f,2023,2,29))
assert(not pcall(f,9999,12,31,24))
assert(not pcall(DateTime.fromUnixTimestampMillis,253402300800000))""")

    def test_heap_count(self):
        self.trace("""local before=gcinfo()
local value=collectgarbage("count")
assert(type(value)=="number" and value>=0 and value==math.floor(value))
local b=buffer.create(32768)
assert(collectgarbage("count")>=value+30 and buffer.len(b)==32768)
assert(not pcall(collectgarbage,"stop") and not pcall(collectgarbage,"collect"))
assert(not pcall(collectgarbage,nil) and before>=0)""")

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

    def test_property_coercion_and_lookup(self):
        self.trace("""local f=Instance.new("Frame")
f.Archivable=nil
assert(f.Archivable==false)
f.archivable={}
assert(f.Archivable==true)
f.Name="Title"..string.char(0).."suffix"
assert(f.Name=="Title" and f:GetFullName()=="Title")
for _,field in {"ClassName","className","IsA","Changed","name"} do
 assert(not pcall(function() f[field]=1 end))
end
local p=game:GetService("Players")
local ok,msg=pcall(function()p.localPlayer=1 end)
assert(not ok and msg=="Unable to assign property localPlayer. Player expected, got number",tostring(msg))
assert(game:FindService("Player")==nil and not pcall(game.GetService,game,"Player"))
assert(game:GetService("AuroraScriptObject")==nil and game:FindService("AuroraScript")==nil)
assert(not pcall(game.GetService,game,"AuroraScript"))
assert(DateTime.fromUniversalTime(2024,2,29,-1.2,-2.2,-3.2,-4.2):ToUniversalTime().Millisecond==996)""")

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

    def test_model_service_traversal(self):
        self.trace("""local players=game:GetService("Players")
local seen={}
local count=0
for _,child in game:GetChildren() do
 assert(not seen[child])
 seen[child]=true
 count+=1
end
local joints=game:FindFirstChildOfClass("JointsService")
assert(joints and seen[joints] and not joints.Archivable and seen[players] and seen[workspace])
assert(game:GetService("JointsService")==joints)
assert(game:QueryDescendants(">JointsService")[1]==joints)
assert(#game:children()==count and #game:GetDescendants()>=count)""")

    def test_camera_projection_mouse(self):
        self.trace("""local c=Instance.new("Camera",workspace)
workspace.CurrentCamera=c
c.CFrame=CFrame.identity
c.FieldOfView=200
assert(c.FieldOfView==120)
c.FieldOfView=70
local r=c:ViewportPointToRay(.5,.5,2)
assert(r.Origin==Vector3.new(0,0,-2.5) and r.Direction==-Vector3.zAxis)
local p,on=c:WorldToScreenPoint(r.Origin)
assert(on and p==Vector3.new(.5,.5,2.5))
local m=game.Players.LocalPlayer:GetMouse()
local old=m.UnitRay
c.CFrame=CFrame.new(0,100,0)
assert((m.UnitRay.Origin-old.Origin-Vector3.new(0,100,0)).Magnitude<.0001)
assert(m.Origin.Position==m.UnitRay.Origin)
local f=Instance.new("Folder",workspace)
local b=Instance.new("Part",f)
b.Anchored=true
b.Size=Vector3.new(4,4,4)
b.Position=m.UnitRay.Origin+m.UnitRay.Direction*20
assert(m.Target==nil)
assert(workspace:Raycast(m.UnitRay.Origin,m.UnitRay.Direction*100).Instance==b)
assert(m.Target==b and (m.Hit.Position-b.Position).Magnitude<4)
m.TargetFilter=f
assert(m.Target==nil)
m.TargetFilter=nil
assert(m.Target==b)
b.Parent=nil
b.Parent=f
assert(m.Target==nil)
task.wait()
assert(m.Target==b)
b:Destroy()
assert(m.Target==nil)""")

    def test_scene_raycast(self):
        self.trace("""local b=Instance.new("Part",workspace)
b.Size=Vector3.new(8,4,6)
b.Anchored=true
local o,d=Vector3.new(10,0,0),Vector3.new(-20,0,0)
local function cast(params) return workspace:Raycast(o,d,params) end
local a=cast()
assert(typeof(a)=="RaycastResult" and a.Instance==b and a.Distance==6)
assert(a.Material==Enum.Material.Plastic and a.Normal==Vector3.xAxis and a.Position.X==4)
assert(not workspace:Raycast(Vector3.zero,d) and not workspace:Raycast(o,d*.3))
local q=RaycastParams.new()
q.FilterType=Enum.RaycastFilterType.Include
assert(not cast(q))
q.FilterDescendantsInstances={b}
assert(cast(q).Instance==b)
b.Shape=Enum.PartType.Ball
assert(cast().Distance==8)
b.Shape=Enum.PartType.Cylinder
assert(cast().Distance==6)
b.CFrame=CFrame.Angles(0,math.pi/2,0)
assert(math.abs(cast().Distance-8)<1e-5)
b.CFrame=CFrame.identity
for _,shape in {Enum.PartType.Wedge,Enum.PartType.CornerWedge} do
 b.Shape=shape
 assert(workspace:Raycast(Vector3.yAxis*10,Vector3.yAxis*-20).Distance==10)
end
b.CanCollide=false
q.RespectCanCollide=true
assert(not cast(q) and cast())
b.CanQuery=false
assert(not cast())""")

    def test_legacy_globals(self):
        self.trace("""assert(Workspace==workspace and Game==game and ypcall==pcall)
local result=table.pack(ypcall(function() return 1,nil,2,nil end))
assert(result.n==5 and result[1] and result[2]==1 and result[4]==2)
assert(not ypcall(error,"caught"))
local s=Instance.new("Script")
assert(s.RunContext==Enum.RunContext.Legacy and script.RunContext==s.RunContext)
s.Enabled=nil
assert(s.Enabled==false and s.Disabled==true)
s.Enabled=1
assert(s.Enabled==true and s.Disabled==false)
s.Disabled="yes"
assert(s.Disabled==true and s.Enabled==false)
s:Destroy()""")

    def test_dock_info(self):
        self.trace("""local new=DockWidgetPluginGuiInfo.new
local d=new()
assert(typeof(d)=="DockWidgetPluginGuiInfo")
assert(d==new(Enum.InitialDockState.Right,false,false,0,0,0,0))
assert(d~=new(Enum.InitialDockState.Left))
assert(new(2,true,true,-5,-100,0.1,3.9)==new(Enum.InitialDockState.Left,true,true,-5,-100,0,3))
assert(tostring(d)=="InitialDockState:Right InitialEnabled:0 InitialEnabledShouldOverrideRestore:0 FloatingXSize:0 FloatingYSize:0 MinWidth:0 MinHeight:0")
assert(not pcall(function() return d.InitialEnabled end))
assert(not pcall(function() d.InitialEnabled=true end))
assert(not pcall(new,9) and not pcall(new,Enum.NormalId.Top) and not pcall(new,nil))
assert(not pcall(new,2,1) and not pcall(new,2,true,true,"2"))
print(d)""")

    def test_geometry_values(self):
        self.trace("""local N,A=Enum.NormalId,Enum.Axis
local f=Faces.new(N.Left,N.Top,N.Front,N.Top)
assert(type(f)=="userdata" and typeof(f)=="Faces" and tostring(f)=="Top, Left, Front")
assert(not f.Right and f.Left and not f.Bottom and f.Top and f.Front and not f.Back)
assert(f==Faces.new(N.Front,N.Left,N.Top) and not rawequal(f,Faces.new(N.Front,N.Left,N.Top)))
assert(not pcall(Faces.new,A.Z) and not pcall(function()return f.X end))
local axes=Axes.new(A.Y,N.Front)
assert(typeof(axes)=="Axes" and tostring(axes)=="Y, Z")
assert(axes.Y and axes.Z and not axes.X and axes.Back and axes.Front)
assert(axes==Axes.new(N.Bottom,N.Back) and axes~=f)
local new,n=Region3int16.new,Vector3int16.new
local a,b=n(7,-9,11),n(-2,8,-32768)
local r=new(a,b)
assert(typeof(r)=="Region3int16" and tostring(r)=="7, -9, 11; -2, 8, -32768")
assert(r.Min==a and r.Max==b and r==new(a,b,0) and r~=new(b,a))
assert(not pcall(new,Vector3.zero,Vector3.one))
print(f,axes,r)""")

    def test_variant_curve_keys(self):
        self.trace("""local rot,value=RotationCurveKey.new,ValueCurveKey.new
local mode=Enum.KeyInterpolationMode
for _,new in ipairs({rot,value}) do
    assert(not pcall(new) and not pcall(new,1))
    assert(not pcall(new,1,2,nil) and not pcall(new,1,2,mode.Cubic,3))
    assert(not pcall(new,1,2,Enum.Material.Air))
    local k=new(false,2)
    assert(k.Time==0 and k==new(0,2) and not rawequal(k,new(0,2)))
    assert(getmetatable(k)=="The metatable is locked")
    assert(not pcall(function() k.Interpolation=1 end))
    assert(not pcall(function() k.Unknown=4 end))
    k.Time="3.5"
    assert(k.Time==3.5)
    k.Time=false
    assert(k.Time==nil)
    k.Interpolation=mode.Cubic
    k.LeftTangent=2
    k.RightTangent=3
    assert(k.LeftTangent==2 and k.RightTangent==3)
    k.Interpolation=mode.Linear
    assert(k.LeftTangent==2 and k.RightTangent==nil)
    assert(not pcall(function() k.RightTangent=2 end))
end
local r=rot(2,CFrame.new(3,4,5),mode.Linear)
assert(typeof(r)=="RotationCurveKey" and r.Value==CFrame.identity)
assert(r.LeftTangent==0 and r.RightTangent==0)
assert(tostring(r)=="{Linear, 2, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0}")
assert(rot(1,nil).Interpolation==mode.Cubic)
r.Value=CFrame.new(2,3,4)*CFrame.Angles(0,math.pi/2,0)
assert(r.Value.Position==Vector3.zero and (r.Value.LookVector+Vector3.xAxis).Magnitude<1e-6)
r.Value=false
r.LeftTangent=nil
assert(r.Value==CFrame.identity and r.LeftTangent==nil)
assert(not pcall(value,1,nil))
local v=value(1,3.123456789)
assert(typeof(v)=="ValueCurveKey" and v.Interpolation==mode.Constant and tostring(v)=="")
assert(v.Value==3.123456789 and v~=value(1,3.125))
v.LeftTangent=5
v.LeftTangent=nil
assert(v.LeftTangent==5)
v.Value=Vector3.one
assert(v.Value==Vector3.one and not pcall(function() v.Value=nil end))
local t={part={x=3}}
v.Value=t
t.part.x=5
local copy=v.Value
copy.part.x=8
assert(v.Value.part.x==3 and t.part.x==5)
print(r,v)""")

    def test_catalog_search_params(self):
        self.trace("""local new=CatalogSearchParams.new
local p=new()
assert(type(p)=="userdata" and typeof(p)=="CatalogSearchParams" and p==new())
assert(p.MinPrice==0 and p.MaxPrice==2147483647 and p.CreatorId==0 and p.Limit==30)
assert(p.SearchKeyword=="" and p.CreatorName=="" and not p.IncludeOffSale)
assert(p.CategoryFilter==Enum.CatalogCategoryFilter.None and p.CreatorType==Enum.CreatorTypeFilter.All)
assert(p.SortType==Enum.CatalogSortType.Relevance and p.SortAggregation==Enum.CatalogSortAggregation.AllTime)
assert(p.SalesTypeFilter==Enum.SalesTypeFilter.All)
local hat,shirt=Enum.AvatarAssetType.Hat,Enum.AvatarAssetType.Shirt
local t={shirt,hat,shirt}
p.AssetTypes=t
t[1]=nil
assert(#p.AssetTypes==2 and p.AssetTypes[1]==shirt and p.AssetTypes[2]==hat)
assert(p.AssetTypes~=p.AssetTypes and table.isfrozen(p.AssetTypes) and table.isfrozen(p.BundleTypes))
local q=new(p)
assert(q==new() and p~=q)
q.AssetTypes={hat,shirt}
assert(q==p)
assert(not pcall(function() p.AssetTypes={hat,"bad"} end))
assert(not pcall(function() p.BundleTypes={hat} end) and q==p)
assert(not pcall(function() p.SortType="Relevance" end))
assert(not pcall(function() p.CreatorType=Enum.Material.Plastic end))
assert(not pcall(function() p.CreatorId=true end))
assert(not pcall(function() return p.Clone end))
assert(not pcall(function() p.Unknown=1 end))
p.BundleTypes={Enum.BundleType.BodyParts}
p.Limit="28"
p.CreatorName=27
p.CreatorType=Enum.CreatorTypeFilter.User
p.CreatorId=4294967297
p.IncludeOffSale=0
p.SearchKeyword="alpha"
p.MinPrice=-5.5
p.MaxPrice=20
assert(tostring(p)=="CatalogSearchParams{SearchKeyword=alpha, MinPrice=-5, MaxPrice=20, CategoryFilter=None, SortType=Relevance, SortAggregation=AllTime, SalesTypeFilter=All, CreatorName=27, Limit=28, CreatorId=4294967297, CreatorType=User, BundleTypes=1, AssetTypes=11,8, IncludeOffSale=true}")
assert(p.CreatorId==4294967297 and p.IncludeOffSale and p.CreatorName=="27" and p.Limit==28)
assert(p.MinPrice==-5 and p.MaxPrice==20 and p~=q)
p.MaxPrice=2147483648
assert(p.MaxPrice==-2147483648)
print(p)""")

    def test_query_and_content(self):
        self.trace("""local c=Content.fromUri("hello")
assert(typeof(c)=="Content" and c.Uri=="hello" and c.Object==nil)
assert(c.SourceType==Enum.ContentSourceType.Uri and c==Content.fromUri("hello"))
local ok,err=pcall(function() return c:Uri() end)
assert(not ok and string.find(err,"Uri is not a valid member of Content",1,true))
assert(c.Uri=="hello")
assert(Content.none==Content.fromUri("") and Content.none.Uri==nil)
assert(Content.fromAssetId(-2.5).Uri=="rbxassetid://-3" and Content.fromUri(123).Uri=="123")
assert(not pcall(Content.fromAssetId,math.huge) and not pcall(Content.fromObject,game))
for _,v in {CFrame.identity,Vector3.one,UDim.new(),Color3.new(),script,Enum.Axis,Enum.Axis.X,c} do
    assert(getmetatable(v)=="The metatable is locked")
    assert(not pcall(setmetatable,v,{}))
end
for _,lib in {RaycastParams,OverlapParams} do
    local q=lib.new()
    assert(q==lib.new() and not rawequal(q,lib.new()))
    assert(q.FilterType==Enum.RaycastFilterType.Exclude and q.IncludeInstances==nil)
    local t={workspace}
    q.FilterDescendantsInstances=t
    t[1]=game
    assert(q.FilterDescendantsInstances[1]==workspace)
    local copy=q.FilterDescendantsInstances
    copy[1]=nil
    assert(q.FilterDescendantsInstances[1]==workspace)
    q.FilterType=Enum.RaycastFilterType.Include
    assert(q.FilterType==Enum.RaycastFilterType.Include and not pcall(function()q.FilterType=0 end))
    assert(select("#",q:AddToFilter({workspace,game}))==0)
    assert(#q.FilterDescendantsInstances==3)
    q.IncludeInstances={game}
    q.ExcludeInstances={workspace}
    assert(q.ExcludeInstances[1]==workspace and q.IncludeInstances[1]==game)
    assert(not pcall(function() q.IncludeInstances={game,false} end))
    assert(#q.IncludeInstances==1)
    q.ExcludeInstances=nil
    assert(q.ExcludeInstances==nil)
    assert(not pcall(function()q.Bogus=true end))
    print(q,c)
end
local ray=RaycastParams.new()
ray.IgnoreWater=0
ray.Margin=0.1
ray.SizeGradient=-1
assert(ray.IgnoreWater and ray.Margin==0.10000000149011612 and ray.SizeGradient==-1)
assert(not pcall(function() ray.Margin=-1 end))
local o=OverlapParams.new()
o.MaxParts=-3.5
o.Tolerance=.05
assert(o.MaxParts==-3 and o.Tolerance==.05000000074505806)
assert(not pcall(function() o.Tolerance=.051 end))""")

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

    def test_physical_materials(self):
        self.trace("""local make=PhysicalProperties.new
local v=make(.8,.3,.5)
assert(v.Density==0.800000011920929 and v.Friction==0.30000001192092896)
assert(v.AcousticAbsorption==1 and make(.8,.3,.5,1,1).AcousticAbsorption==1)
assert(make(Enum.Material.Plastic).AcousticAbsorption==0.30000001192092896)
assert(make(Enum.Material.Water).Friction==0.004999999888241291)
assert(make(Enum.Material.Air).Density==0.009999999776482582)
assert(make(Enum.Material.Ice).AcousticAbsorption==0.20000000298023224)
local seen=false
warn=function() seen=true end
local x=make(-10,3,2,200,-1,2)
assert(not seen and x.Density==9.999999747378752e-05 and x.AcousticAbsorption==1)
assert(make(.5,1,0).FrictionWeight==1)
assert(not pcall(make,1,2,3,4))""")
        warnings=[r for r in self.rows if r["event"]=="warning"]
        self.assertEqual(len(warnings),6)
        self.assertIn("Density value of -10",warnings[0]["code"])
        self.assertIn("AcousticAbsorption value of 2",warnings[-1]["code"])

    def test_executor_sandbox(self):
        self.trace("assert(getgenv==nil and readfile==nil and writefile==nil and request==nil)")
        self.trace("""
assert(getgenv().request==request and type(request)=="function")
assert(not pcall(readfile,"/etc/passwd"))
writefile("a", "one")
writefile("a", "two"..string.char(0))
assert(readfile("a")=="two"..string.char(0))
assert(not pcall(request,{Url="https://example.invalid/"}))
""","--executor","executor")
        self.trace('assert(not pcall(readfile,"a"))',"--executor","executor")

    def test_environment_profile(self):
        self.trace("""
assert(game.PlaceId==920587237 and game.GameId==11111111111 and game.JobId=="job-1")
local p=game.Players.LocalPlayer
assert(p.Name=="Alice" and p.UserId==5000000123 and game.Players.Alice==p)
assert(game.Players:GetPlayerByUserId(p.UserId)==p)
""","--place-id","920587237","--game-id","11111111111","--job-id","job-1",
                   "--player-name","Alice","--user-id","5000000123","--executor","executor")
        self.assertEqual(self.rows[0]["profile"],dict(PlaceId=920587237,GameId=11111111111,
            JobId="job-1",PlayerName="Alice",UserId=5000000123,executor="executor"))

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

    def test_gui_transparency_attributes(self):
        self.trace("""local function verify(cls,key,initial,clamp)
    local o=Instance.new(cls)
    assert(o[key]==initial)
    o:SetAttribute("saved",o[key])
    assert(o:GetAttribute("saved")==initial)
    o[key]=1.5
    assert(o[key]==(clamp and 1 or 1.5))
    o[key]=-0.5
    assert(o[key]==(clamp and 0 or -0.5))
    o[key]="0.4"
    assert(o[key]==0.40000000596046448)
    o[key]=false
    assert(o[key]==0)
    assert(not pcall(function() o:SetAttribute("bad",{}) end))
end
verify("Frame","BackgroundTransparency",0,false)
verify("TextButton","TextTransparency",0,false)
verify("TextLabel","TextStrokeTransparency",1,false)
verify("ImageButton","ImageTransparency",0,true)
verify("ScrollingFrame","ScrollBarImageTransparency",0,true)
verify("CanvasGroup","GroupTransparency",0,true)
verify("UIStroke","Transparency",0,false)""")

    def test_buffer_environment_contract(self):
        self.trace("""local b=buffer.create(15)
buffer.fill(b,0,255)
local v=Vector3.new(1,-2.5,4)
assert(select("#",buffer.writevectorf32x2(b,1,v))==0)
assert(buffer.readvectorf32x2(b,1)==Vector3.new(1,-2.5,0))
assert(buffer.readu8(b,0)==255 and buffer.readu8(b,9)==255)
buffer.writevectorf32x3(b,3,v)
assert(buffer.readvectorf32x3(b,3)==v and buffer.readf32(b,11)==4)
assert(not pcall(buffer.writevectorf32x2,b,0,Vector2.new()))
assert(not pcall(buffer.writevectorf32x3,b,4,v))
assert(not pcall(buffer.readvectorf32x3,b,-1))
assert(not pcall(buffer.readvectorf32x2,b,8))
assert(getmetatable("")=="The metatable is locked" and ("a"):upper()=="A")
assert(rawget(_G,"print")==nil and rawget(_G,"_G")==nil)
_G.probe=12
assert(probe==nil and _G.probe==12)
local ok,f,e=pcall(loadstring,"return +")
assert(ok and f==nil and type(e)=="string")
assert(not pcall(loadstring,nil))
assert(not pcall(loadstring,"_G.probe=33") and _G.probe==12)""")

    @unittest.skipUnless(os.name=="nt", "Windows system ICU")
    def test_windows_unicode(self):
        self.trace("""assert(utf8.nfcnormalize("한")=="한")
assert(utf8.nfdnormalize("é")=="é")
assert(not pcall(utf8.nfcnormalize,string.char(255)))
local ranges={}
for i,j in utf8.graphemes("é가") do table.insert(ranges,i..":"..j) end
assert(table.concat(ranges,",")=="1:3,4:6")""")

    def trace(self, code, *args, status=0, mode="trace"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.luau"
            path.write_text(code, encoding="utf-8")
            proc = subprocess.run([EXE, mode, path, "--json", *args], capture_output=True, timeout=5)
            self.assertEqual(proc.returncode, status, (proc.stdout[-500:], proc.stderr[-500:]))
            self.rows = [json.loads(line) for line in proc.stdout.splitlines()]
            return [r.get("code") for r in self.rows]

    def test_rotation_interpolation_precision(self):
        self.trace((ROOT / "rotation_precision_test.luau").read_text(encoding="utf8"))

    def test_frame_interpolation_precision(self):
        self.trace("""
            local a = CFrame.new(Vector3.new(1.25,-2.375,.515))*CFrame.Angles(.52,-2.13,.11)
            local b = CFrame.new(Vector3.new(.065,-3.125,1.23))*CFrame.Angles(-1.82,.32,2.45)
            local f = a:Lerp(b,.1)
            assert(f.Position == Vector3.new(1.1315000057220459,-2.4500000476837158,.58649998903274536))
            assert(math.abs(f.RightVector.X - (-.652309775352478)) < 3e-7)
            local turn = CFrame.Angles(0,0,.0625)
            local extrapolated = CFrame.identity:Lerp(turn,-.5)
            assert(extrapolated:FuzzyEq(CFrame.Angles(0,0,-.03125),1e-6))
        """)

    def test_blank_studio_instance_defaults(self):
        self.trace("""
            assert(game.Name == tostring(game) and game.ClassName == "DataModel")
            assert(game.GameId == 0 and game.PlaceId == 0 and game.PlaceVersion == 0)
            assert(game.PrivateServerId == "" and game.JobId == "")
            assert(game.CreatorType == Enum.CreatorType.User)
            assert(tostring(workspace) == "Workspace")
            assert(Instance.new("Camera").ViewportSize == Vector2.one)
            local f = Instance.new("Folder")
            f.Name = "Item"
            assert(tostring(f) == "Item")
            f:Destroy()
            assert(tostring(f) == "Item")
        """)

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

    def test_path_cached_pixels(self):
        self.trace("""
            local f = Instance.new("Frame")
            f.Size = UDim2.fromOffset(100,200)
            local p = Instance.new("Path2D",f)
            assert(p:GetBoundingRect().Min.X < -1e38)
            local a = Path2DControlPoint.new(UDim2.fromOffset(10,20))
            local b = Path2DControlPoint.new(UDim2.fromOffset(40,60))
            p:SetControlPoints({a,b})
            assert(p:GetPositionOnCurve(-.1) == UDim2.fromScale(.1,.1))
            assert(p:GetPositionOnCurve(1.2) == UDim2.fromScale(.4,.3))
            f.Size = UDim2.fromOffset(200,400)
            assert(p:GetPositionOnCurve(0) == UDim2.fromScale(.1,.1))
            assert(f.AbsoluteSize.X == 200)
            assert(p:GetPositionOnCurve(0) == UDim2.fromScale(.05,.05))
            p.Parent = nil
            assert(p:GetLength()==50 and p:GetPositionOnCurve(.5)==UDim2.fromOffset(25,40))
            p:SetControlPoints({a,b})
            assert(not pcall(p.GetLength,p))
        """)

    def test_font_copy_and_tween_fields(self):
        self.trace("""
            local f = Font.fromEnum(Enum.Font.SourceSansBold)
            assert(f.Bold and typeof(f)=="Font" and f.Weight==Enum.FontWeight.Bold)
            assert(f == Font.fromName("SourceSansPro",Enum.FontWeight.Bold))
            assert(Font.fromId(123).Family=="rbxassetid://123")
            local label = Instance.new("TextLabel")
            assert(label.Font==Enum.Font.Legacy)
            label.FontFace=f
            f.Bold=false
            assert(label.FontFace.Bold and label.Font==Enum.Font.SourceSansBold)
            local copy=label.FontFace
            copy.Style=Enum.FontStyle.Italic
            assert(label.FontFace.Style==Enum.FontStyle.Normal)
            assert(not pcall(Font.fromEnum,Enum.Font.Unknown))
            local t=TweenInfo.new(.5,Enum.EasingStyle.Linear,Enum.EasingDirection.In,1.9,true,.25)
            assert(typeof(t)=="TweenInfo" and t.Time==.5 and t.DelayTime==.25 and t.RepeatCount==1)
            assert(t.Reverses and t.EasingDirection==Enum.EasingDirection.In)
            assert(not pcall(function()t.Time=1 end))
            assert(TweenInfo.new()==TweenInfo.new())
        """)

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

    def test_vector_iteration_pinned_vm(self):
        # Compatibility check against the pinned 0.747 CLI for this key set.
        # Luau does not guarantee a general order for dictionary iteration.
        self.trace("""local t={}
for i=1,32 do t[vector.create(i,i/2,-i)]=i end
local keys={}
for k,v in t do keys[#keys+1]=v end
return table.concat(keys,",")""")
        self.assertEqual(self.rows[-1]["code"],
            'return "4,32,31,30,21,29,28,27,9,26,25,24,23,22,20,8,5,18,16,3,17,15,14,13,11,12,10,1,19,7,6,2"')

    def test_replay_seed(self):
        values=[]
        for seed in (0,9007199254740991,0):
            self.trace("""local a=math.random()
local b=Random.new():NextNumber()
math.randomseed(1729)
print(a,b,math.random(),Random.new(123):NextNumber())""","--replay-seed",str(seed))
            self.assertEqual(self.rows[0]["replay_seed"],seed)
            values.append(next(r["code"] for r in self.rows if r["event"]=="output").split(","))
        self.assertEqual(values[0],values[2])
        self.assertEqual(values[0][2:],values[1][2:])
        for i in (0,1):self.assertNotEqual(values[0][i],values[1][i])
        for bad in ("-1","9007199254740992","12abc"):
            self.trace("print(1)","--replay-seed",bad,status=2)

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

    def test_point_sources(self):
        self.trace("""local x=UDim.new(.25,42)
local y=UDim.new(.5,-3)
local position=UDim2.new(x,y)
local left=UDim2.fromOffset(1,2)
local p=Path2DControlPoint.new(position,left,position:Lerp(left,.5))
assert(p.Position.X.Offset==42 and p.LeftTangent.Y.Offset==2)
print(p.Position,p.LeftTangent,p.RightTangent)""")
        calls=[r for r in self.rows if r["event"]=="call"]
        x,y,pos,left,point=calls
        self.assertEqual(pos["inputs"],[x["seq"],y["seq"]])
        self.assertEqual(point["inputs"],[pos["seq"],left["seq"]])
        out=next(r for r in self.rows if r["event"]=="output")
        name=point["code"].split()[1]
        self.assertEqual(out["inputs"],[point["seq"]])
        for field in ("Position","LeftTangent","RightTangent"):
            self.assertIn(name+"."+field,out["code"])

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

    def test_random_array_and_methods(self):
        self.trace("""local r=Random.new(0.85725)
assert(r:NextNumber()==0.5514556904749074)
local a=Random.new(123)
assert(a:NextNumber()==0.5576342002772471)
assert(a:NextNumber()==0.56777438777716)
assert(a:NextInteger(1,100)==25)
assert(not pcall(function() return a.Unknown end))
assert(not pcall(function() return a:Unknown() end))
assert(not pcall(function() return a() end))
local t=table.create(8)
t[1]=11
t[7]=17
local clone=a:Clone()
assert(not pcall(a.Shuffle,a,t))
assert(t[1]==11 and t[7]==17 and a:NextNumber()==clone:NextNumber())
local function trap() error("metamethod") end
local data=table.create(12)
for i=1,5 do data[i]=i end
data.name="keep"
data[999999]=123
setmetatable(data,{__len=trap,__index=trap,__newindex=trap,__iter=trap})
a:Shuffle(data)
assert(data.name=="keep" and data[999999]==123)
return data[1],data[2],data[3],data[4],data[5]""")
        rows=[r for r in self.rows if "shuffle_length" in r]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["shuffle_length"],5)
        order=rows[0]["shuffle_order"]
        self.assertEqual(sorted(order),list(range(1,6)))
        self.assertEqual(self.rows[-1]["code"],"return "+", ".join(map(str,order)))
        self.assertFalse(any(r.get("external") for r in self.rows))

    def test_weak_vector_tables(self):
        self.trace("""local keys=setmetatable({},{__mode="k"})
local values=setmetatable({},{__mode="v"})
local both=setmetatable({},{__mode="kv"})
local weak=setmetatable({},{__mode="v"})
local function fill()
    for i=1,32 do
        local v=vector.create(i,i/2,-i)
        keys[v]=i
        values[i]=v
        both[v]=v
        weak[i]={i}
    end
end
fill()
for i=1,50000 do local tmp=table.create(32,i) end
assert(next(weak)==nil)
for i=1,32 do
    local v=vector.create(i,i/2,-i)
    assert(keys[v]==i and rawequal(values[i],v) and rawequal(both[v],v))
end
local copy=table.clone(keys)
for i=1,32 do
    local v=vector.create(i,i/2,-i)
    copy[v]=nil
end
assert(next(copy)==nil)""","--limit","1500000")

    def test_vector_key_rehash_and_clone(self):
        self.trace("""local t={}
local function key(i)
    return vector.create(i%125, math.floor(i/125), -i)
end
for i=1,2000 do t[key(i)] = i end
local function check(tab)
    local n=0
    for k,v in pairs(tab) do
        assert(rawequal(k,key(v)))
        assert(rawget(tab,key(v)) == v)
        n+=1
    end
    assert(n==2000)
end
for i=1,75000 do local v = Vector3.xAxis*i end
check(t)
local copy = table.clone(t)
for i=1,2000 do t[key(i)]=nil end
assert(next(t)==nil)
check(copy)
print("passed")""")
        self.assertIn('print("passed")',[e["code"] for e in self.rows])

    def test_equal_coordinate_origins(self):
        self.trace("""local a=Vector3.new(2,3,4)
local b=Vector3.new(2,3,4)
local c=Vector3.new(2,3,4)
local t={[a]=1}
assert(t[b]==1 and t[c]==1)
print(b,c)""")
        output=next(r for r in self.rows if r["event"]=="output")
        calls=[r["seq"] for r in self.rows if r["event"]=="call"]
        self.assertEqual(output["inputs"],calls[1:])
        self.assertEqual(output["code"],"print(vec2, vec3)")

    def test_geometry_render_replay(self):
        source="""local p=Instance.new("Part",workspace)
local a=CFrame.new(1,2,3)
p.CFrame=a*CFrame.Angles(0,math.pi/2,0)
local v=p.CFrame:PointToWorldSpace(Vector3.xAxis*2)
local ray=Ray.new(v,Vector3.zAxis)
print(ray:ClosestPoint(Vector3.zero),p.CFrame.Position)"""
        self.trace(source)
        code="\n".join(r["code"] for r in self.rows if not r.get("cached_value") and r["event"] in {"read","write","call","output"})
        self.assertIn("PointToWorldSpace(Vector3.xAxis * 2)",code)
        self.assertIn("ray:ClosestPoint(Vector3.zero)",code)
        self.trace(code)
        self.assertTrue(any(r["event"]=="output" and len(r.get("inputs",[]))==2 for r in self.rows))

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

    def test_isolated_part_velocity(self):
        self.trace("""local p=Instance.new("Part")
p.Position=Vector3.one
p.AssemblyLinearVelocity=Vector3.xAxis
p.AssemblyAngularVelocity=Vector3.zAxis
local v=p:GetVelocityAtPosition(Vector3.new(3,1,1))
assert(v==Vector3.new(1,2,0))
print(v)""")
        sample=next(r for r in self.rows if ":GetVelocityAtPosition(" in r.get("code",""))
        self.assertEqual(sum(r["event"]=="write" and r["seq"] in sample["inputs"] for r in self.rows),3)

    def test_frame_radian_input_rounding(self):
        self.trace("""local pi=math.pi
local full=Vector3.new(pi,pi/2,-pi)
for _,make in ipairs({CFrame.Angles,CFrame.fromEulerAnglesXYZ,CFrame.fromEulerAnglesYXZ,CFrame.fromOrientation}) do
    local x=make(pi,0,0)
    assert(x.UpVector.Z==-8.742277657347586e-8)
    assert(make(0,pi/2,0).RightVector.X==-4.371138828673793e-8)
    assert(make(pi,pi/2,-pi)==make(full.X,full.Y,full.Z))
end
for _,order in ipairs(Enum.RotationOrder:GetEnumItems()) do
    assert(CFrame.fromEulerAngles(pi,pi/2,-pi,order)==CFrame.fromEulerAngles(full.X,full.Y,full.Z,order))
end
local p=Instance.new("Part")
p.Orientation=Vector3.new(0,90,0)
assert(p.CFrame==CFrame.fromOrientation(0,pi/2,0))
assert(CFrame.fromAxisAngle(Vector3.xAxis,pi)==CFrame.Angles(pi,0,0))
p:Destroy()""")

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

    def test_angle_and_tiny_rotation(self):
        self.trace("""assert(Vector2.xAxis:Angle(-Vector2.yAxis,true)<0)
assert(Vector3.xAxis:Angle(Vector3.yAxis,-Vector3.zAxis)<0)
assert(Vector3.xAxis:FuzzyEq(Vector3.new(1,0,0.000001)))
assert(not Vector3.one:FuzzyEq(Vector3.zero))
local r=CFrame.fromAxisAngle(Vector3.yAxis,1e-9)
assert(r:AngleBetween(CFrame.identity)==0)
local axis,angle=r:ToAxisAngle()
assert(axis==Vector3.xAxis and angle==0)
local a,b=CFrame.new(1,0,0),CFrame.new(.81,0,0)
assert(a:FuzzyEq(b,.1) and not b:FuzzyEq(a,.1))
assert(not pcall(a.FuzzyEq,a,b,1))
local f=CFrame.Angles(.23,-1.71,2.3)
assert(math.abs(f:AngleBetween(f)-.00012817234983690962)<1e-8)
local turn=CFrame.fromAxisAngle(Vector3.new(-1,2,-3),math.pi)
local dir,theta=turn:ToAxisAngle()
assert(dir.Z>0 and dir.Y<0 and math.abs(theta-math.pi)<1e-6)""")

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

    def test_part_transform_updates(self):
        self.trace("""local p=Instance.new("Part")
assert(p.CFrame==CFrame.identity and p.Position==Vector3.zero)
p.CFrame=CFrame.Angles(0,1,0)+Vector3.xAxis
assert(p.Position==Vector3.xAxis)
local dir=p.CFrame.LookVector
p.Position=Vector3.one
assert(p.CFrame.Position==Vector3.one and p.CFrame.LookVector==dir)
assert(p:Clone().CFrame==p.CFrame)""")
        self.assertTrue(any(r.get("cached_value") for r in self.rows))

    def test_complete_palette(self):
        self.trace("""local ids={}
for i=0,127 do
    local c=BrickColor.palette(i)
    assert(not ids[c.Number])
    ids[c.Number]=true
    assert(BrickColor.new(c.Number)==c)
end
assert(BrickColor.palette(0).Number==141 and BrickColor.palette(127).Number==1003)
assert(BrickColor.new(1,0,0).Number==1004)
assert(BrickColor.new(Color3.fromRGB(39,70,45)).Number==141)
assert(typeof(BrickColor.random())=="BrickColor")
assert(not pcall(BrickColor.palette,128))""")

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

    def test_frame_rotations(self):
        self.trace("""for _,order in ipairs({Enum.RotationOrder.XYZ,Enum.RotationOrder.XZY,Enum.RotationOrder.YXZ,Enum.RotationOrder.YZX,Enum.RotationOrder.ZXY,Enum.RotationOrder.ZYX}) do
    local c=CFrame.fromEulerAngles(0.3,0.8,-0.5,order)
    local x,y,z=c:ToEulerAngles(order)
    assert(CFrame.fromEulerAngles(x,y,z,order):FuzzyEq(c))
end
local a=CFrame.fromOrientation(0.7,-0.5,0)
assert(CFrame.fromOrientation(a:ToOrientation()):FuzzyEq(a))
assert(CFrame.Angles(a:ToEulerAnglesXYZ()):FuzzyEq(a))
local b=CFrame.fromAxisAngle(Vector3.yAxis,math.pi)
assert(CFrame.fromAxisAngle(b:ToAxisAngle()):FuzzyEq(b))
assert(math.abs(CFrame.identity:AngleBetween(CFrame.identity:Lerp(b,.5))-math.pi/2)<1e-6)
assert(CFrame.new(0,0,0,0,1,0,0):FuzzyEq(b))
assert(CFrame.fromRotationBetweenVectors(Vector3.xAxis,-Vector3.xAxis).RightVector.X < -.99)
assert(CFrame.fromMatrix(Vector3.zero,Vector3.xAxis,Vector3.yAxis):Orthonormalize():FuzzyEq(CFrame.identity))
assert(CFrame.lookAt(Vector3.zero,-Vector3.zAxis):FuzzyEq(CFrame.identity))
assert(CFrame.lookAlong(Vector3.zero,Vector3.yAxis).LookVector==Vector3.yAxis)""")

    def test_ray_region(self):
        self.trace("""local r=Ray.new(Vector3.zero,Vector3.xAxis*4)
assert(typeof(r)=="Ray" and r.Unit.Direction==Vector3.xAxis)
assert(r:ClosestPoint(Vector3.new(-1,2,0))==r.Origin)
assert(r:Distance(Vector3.new(5,4,3))==5)
local box=Region3.new(Vector3.new(-1,1,2),Vector3.new(3,5,6)):ExpandToGrid(4)
assert(box.Size==Vector3.new(8,8,8))
assert(box.CFrame.Position==Vector3.new(0,4,4))
assert(not pcall(function() return box:ExpandToGrid(0) end))""")

    def test_calendar(self):
        self.trace("""local a=DateTime.fromUniversalTime(2024,2,29,23,59,59,125)
assert(a:FormatUniversalTime("LLLL","en-us")=="Thursday, February 29, 2024 11:59 PM")
assert(a:FormatUniversalTime("DDDD","en-us")=="060")
assert(a:FormatUniversalTime("LL","ko-kr")=="2024년 2월 29일")
assert(a:FormatUniversalTime("LL","fr-fr")=="29 février 2024")
assert(a:FormatUniversalTime("L","en_GB")=="29/02/2024")
assert(a:FormatUniversalTime("L","de-DE")=="29.02.2024")
assert(a:FormatUniversalTime("dddd","ja-JP")=="木曜日")
assert(a:FormatUniversalTime("L","zh-cn")=="2024/02/29")
assert(a:ToIsoDate()=="2024-02-29T23:59:59Z")
assert(a==DateTime.fromIsoDate("2024-03-01T08:59:59.125+09:00"))
assert(DateTime.fromIsoDate("2023-02-29")==nil)
assert(a:FormatUniversalTime("YYYY-MM-DD HH:mm:ss.SSS","en-us")=="2024-02-29 23:59:59.125")
local t=a:ToUniversalTime()
assert(t.Millisecond==125 and t.Day==29)
local localtime=a:ToLocalTime()
assert(DateTime.fromLocalTime(localtime.Year,localtime.Month,localtime.Day,localtime.Hour,localtime.Minute,localtime.Second,125)==a)
assert(DateTime.fromUnixTimestampMillis(-1):ToIsoDate()=="1969-12-31T23:59:59Z")
assert(DateTime.fromUnixTimestamp(0)<a and a<=DateTime.fromUnixTimestampMillis(a.UnixTimestampMillis))
assert(DateTime.fromUnixTimestampMillis(a.UnixTimestampMillis)==a)
assert(typeof(a)=="DateTime")
print(t)""")

    def test_calendar_virtual_time(self):
        self.trace("""local a=DateTime.now()
task.wait(2)
assert(DateTime.now().UnixTimestampMillis-a.UnixTimestampMillis==2000)""")

    def test_brick_colors(self):
        codes=self.trace("""local grey=BrickColor.new("Medium stone grey")
local red=BrickColor.Red()
assert(grey.Number==194 and grey==BrickColor.Gray())
assert(red==BrickColor.new(21) and tostring(red)=="Bright red")
assert(red.Color.R==0.7686275243759155 and red.Color~=Color3.fromRGB(196,40,28))
assert(typeof(grey)=="BrickColor" and grey.Name=="Medium stone grey")
assert(not pcall(BrickColor.new,"missing color"))
local part=Instance.new("Part")
part.BrickColor=red
print(part.BrickColor)""")
        self.assertIn("local brickColor2 = BrickColor.Red()",codes)
        self.assertIn("part.BrickColor = brickColor2",codes)
        self.assertIn("print(brickColor2)",codes)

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

    def test_axis_component_methods(self):
        self.trace("""local a=Vector3.new(-1.5,0,2.25)
assert(a:Sign()==Vector3.zAxis-Vector3.xAxis)
assert(a:Abs():Ceil()==Vector3.new(2,0,3))
assert(a:Floor()==Vector3.new(-2,0,2))
assert(Vector2.xAxis:Max(Vector2.yAxis,Vector2.zero)==Vector2.one)
assert(Vector3.one:Min(Vector3.xAxis,Vector3.yAxis)==Vector3.zero)""")

    def test_instance_tags_paths_and_copy(self):
        self.trace("""local folder=Instance.new("Folder",workspace)
folder.Name="Root"
local part=Instance.new("Part",folder)
assert(part:GetFullName()=="Workspace.Root.Part")
part:AddTag("test")
part:AddTag("test")
local tags=part:GetTags()
assert(#tags==1)
tags[1]="changed"
local copy=part:Clone()
part:RemoveTag("test")
assert(not part:HasTag("test") and copy:HasTag("test"))
assert(copy:GetFullName()=="Part")
print(copy:GetTags())""")
        self.assertTrue(any(r.get("inputs") and r["event"]=="output" for r in self.rows))

    def test_collection_service_shared_tags(self):
        self.trace("""local cs=game:GetService("CollectionService")
local item=Instance.new("Part",workspace)
cs:AddTag(item,"marker")
assert(item:HasTag("marker") and #cs:GetTags(item)==1)
local copy=item:Clone()
assert(#cs:GetTagged("marker")==1)
copy.Parent=workspace
assert(#cs.GetTagged(cs,"marker")==2)
cs:RemoveTag(item,"marker")
assert(not cs:HasTag(item,"marker") and cs:GetTagged("marker")[1]==copy)
copy:Destroy()
assert(#cs:GetTagged("marker")==0)""")

    def test_number_range(self):
        codes=self.trace("""local r=NumberRange.new(-1,2.5)
assert(typeof(r)=="NumberRange" and r.Min==-1 and r.Max==2.5)
assert(NumberRange.new(3)==NumberRange.new(3,3))
local part=Instance.new("Part")
part:SetAttribute("Range",r)
print(part:GetAttribute("Range"))""")
        self.assertIn("print(range)",codes)

    def test_clone_input_lineage(self):
        self.trace("""local root=Instance.new("Model")
local child=Instance.new("Folder",root)
local leaf=Instance.new("Part",child)
game:Inspect(root:Clone().Folder.Part)""")
        a,b=[r for r in self.rows if r["event"]=="clone_member"]
        call=next(r for r in self.rows if r.get("operation")=="Inspect")
        self.assertIn(b["seq"],call["inputs"])
        self.assertIn(a["seq"],b["inputs"])
        self.assertEqual(a["clone_seq"],b["clone_seq"])

    def test_clone_tree_attributes_and_links(self):
        self.trace("""local a=Instance.new("Model",workspace)
a.Name="Template"
local ref=Instance.new("ObjectValue",a)
local b=Instance.new("Part",a)
local outside=Instance.new("Folder")
b.Name="Target"
b.Size=Vector3.new(1,2,3)
b:SetAttribute("foo",3)
a.PrimaryPart=b
ref.Value=b
b.Back=a
b.Self=b
a.Outside=outside
local c=a:Clone()
assert(c.Parent==nil and c.Name==a.Name and c~=a)
assert(c.PrimaryPart==c.Target and c.Value.Value==c.Target)
assert(c.Target.Back==c and c.Target.Self==c.Target)
assert(c.Outside==outside and c.Target.Size==b.Size)
assert(c.Target:GetAttribute("foo")==3)
c.Target:SetAttribute("foo",9)
b.Name="old"
c.Name="Copy"
a:Destroy()
return c.Target:GetAttribute("foo"),b:GetAttribute("foo"),#c:GetChildren(),c.Target.Parent==c""","--infer-members")
        self.assertEqual(self.rows[-1]["code"],"return 9, 3, 2, true")
        clone,=[r for r in self.rows if r.get("action")=="Clone"]
        self.assertEqual(clone["cloned"],3)
        self.assertFalse(clone.get("external"))
        self.assertEqual(sum(r.get("clone_seq")==clone["seq"] for r in self.rows),2)

    def test_clone_archivable(self):
        self.trace("""local f=Instance.new("Folder")
local hidden=Instance.new("Folder",f)
hidden.Archivable=false
Instance.new("Part",hidden)
Instance.new("TextLabel",f)
assert(f.Archivable==true and hidden:Clone()==nil)
local ok=pcall(function() f.Archivable=1 end)
local clone=f.Clone
local c=clone(f)
return ok,#c:GetDescendants(),c:FindFirstChild("Folder"),c.TextLabel:IsA("GuiObject")""")
        self.assertEqual(self.rows[-1]["code"],"return true, 1, nil, true")
        first,second=[r for r in self.rows if r.get("action")=="Clone"]
        self.assertEqual((first["cloned"],second["cloned"],second["excluded_subtrees"]),(0,2,1))

    def test_clone_does_not_copy_connections(self):
        self.trace("""local b=Instance.new("BindableEvent")
local hits=0
b.Event:Connect(function() hits+=1 end)
b.Changed:Connect(function() hits+=100 end)
local c=b:Clone()
c.Name="new"
c:Fire()
c.Event:Once(function() hits+=10 end)
b:Fire()
c:Fire()
c:Fire()
return hits,b.Event==c.Event""")
        self.assertEqual(self.rows[-1]["code"],"return 11, false")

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

    def test_child_added_and_removed(self):
        self.trace("""local a=Instance.new("Folder")
local b=Instance.new("Folder")
a.ChildAdded:Connect(function(x) print("in",x.Parent==a) end)
a.ChildRemoved:Connect(function(x) print("out",x.Parent==b) end)
b.ChildAdded:Connect(function(x) print("moved",x.Parent==b) end)
b.ChildRemoved:Once(function(x) print("gone",x.Parent==nil) end)
local x=Instance.new("Part",a)
x.Parent=a
x.Name="Ready"
x.Parent=b
x:Destroy()
x:Destroy()""")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],
                         ['print("in", true)','print("out", true)','print("moved", true)','print("gone", true)'])
        changes=[r["fire"] for r in self.rows if r.get("action")=="Change"]
        self.assertEqual([r["fire"] for r in self.rows if r["event"]=="callback_begin"],
                         [changes[0],changes[1],changes[1],changes[2]])

    def test_child_bulk_removal(self):
        self.trace("""local a=Instance.new("Folder")
local b=Instance.new("Part",a)
local c=Instance.new("Part",a)
Instance.new("Part",b)
a.ChildRemoved:Connect(function(x) print(x==b,x==c) end)
task.defer(function() a:ClearAllChildren() end)
return a.ChildRemoved:Wait()==b""")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],
                         ['print(true, false)','print(false, true)'])
        self.assertEqual(self.rows[-1]["code"],"return true")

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

    def test_task_signal_and_limits(self):
        self.trace("""local b=Instance.new("BindableEvent")
b.Event:Connect(function() task.wait() print("awake") end)
b:Fire()""")
        self.assertTrue(next(r for r in self.rows if r["event"]=="callback_yield")["waiting"])
        self.assertIn('print("awake")',[r["code"] for r in self.rows])
        self.trace("task.defer(function() while true do task.wait() end end)","--limit","500",status=3)
        self.assertEqual(self.rows[-1]["reason"],"instruction budget")
        self.trace("local function f() task.spawn(f) end f()",status=3)
        self.assertEqual(self.rows[-1]["reason"],"task nesting budget")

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

    @unittest.skipUnless(os.name=="nt","Windows job limits")
    def test_windows_job_limits(self):
        for mode in ("check","trace"):
            for flags in ((),("--job-limits",)):
                self.trace("return 42",*flags,mode=mode)
                self.assertEqual(self.rows[0]["windows_job"],
                    {"processes":1,"commit_mib":256,"user_cpu_seconds":15})

    def test_parse_only(self):
        code='return setmetatable({[9]=math.abs,init=function(t) local n=t[9](-1); return t:next(n) end, next=function(t,n) error(n) end},{}):init()'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "methods.luau"
            path.write_text(code)
            report = json.loads(subprocess.check_output([EXE,"inspect",path],timeout=5))
            self.assertEqual(report["entry"],"init")
            self.assertEqual(report["fields"][0]["alias"],"math.abs")
            method=report["fields"][1]
            self.assertEqual(method["calls"],{"[9]":1,"next":1})
            self.assertEqual(len(method["layout"]),3)
            self.assertEqual(code[method["start"]:method["end"]],"function(t) local n=t[9](-1); return t:next(n) end")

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

    def test_compile_only(self):
        self.assertEqual(self.trace("error('should not run')", mode="check"), ["-- compile OK"])
        for mode in ("check", "trace"):
            error = self.trace("local =", mode=mode, status=1)
            self.assertIn("Workspace.Script:1:", error[0])

    def test_demo(self):
        text = self.trace((ROOT / "examples/demo.luau").read_text())
        self.assertEqual(text[-1], "return false, frame")
        self.assertEqual([r["event"] for r in self.rows].count("protected_error"), 1)
        self.assertIn("print(\"Panel\")", text)
        self.assertTrue(any("Connect(callback1)" in line for line in text))
        self.assertNotIn("print(nil)", text)

    def test_alias_rejects_nil_name(self):
        text = self.trace('local a=game:GetService("Players"); local b=game:GetService("Players"); '
                          'a.Name="Test"; print(b.Name); assert(not pcall(function() a.Name=nil end)); return a==b,b.Name')
        self.assertIn('print("Test")', text)
        self.assertEqual(text[-1], 'return true, "Test"')

    def test_many_arguments_keep_guest_values(self):
        self.trace("""local s=string.rep("z",15998).."=1"
local bus=Instance.new("BindableEvent")
local count
bus.Event:Once(function(...) count=select("#",...) end)
bus:Fire(s,s,s,s,s,s)
local ok=pcall(loadstring,s,s,s,s,s,s)
return ok,count""")
        self.assertEqual(self.rows[-1]["code"],"return false, 6")
        blocked,=[r for r in self.rows if r["event"]=="blocked"]
        self.assertTrue(blocked["inputs_partial"])
        self.assertIn("arguments omitted",blocked["code"])

    def test_large_invalid_load_reports_syntax_without_execution(self):
        self.trace("""for _,src in {string.rep("z",16000),string.rep("z",50000).."tail"} do
    local ok,f,e=pcall(loadstring,src,"chunk")
    assert(ok and f==nil and type(e)=="string" and e:sub(1,6)=="chunk:")
end""")
        self.assertEqual(sum(r["event"]=="blocked" for r in self.rows),2)

    def test_blocked_large_string_continues(self):
        self.trace("""local src=string.rep("z",49998).."=_tail"
local ok=pcall(loadstring,src,"chunk")
print("still running")
return ok,#src,string.sub(src,-4)""")
        r,=[r for r in self.rows if r["event"]=="blocked"]
        self.assertEqual((r["source_bytes"],r["preview_bytes"]),(50004,8192))
        self.assertEqual(r["preview"],"z"*8192)
        self.assertIn("512/50004 bytes",r["code"])
        self.assertNotIn("tail",r["code"])
        self.assertEqual(self.rows[-1]["code"],'return false, 50004, "tail"')

    def test_blocked_string_preview_is_data(self):
        self.trace(r'''local src='print("never")\n주석\000\255\226\128\174'
return pcall(loadstring,src)''')
        r,=[r for r in self.rows if r["event"]=="blocked"]
        self.assertEqual(r["preview"],'print("never")\n주석'+r"\000\255\226\128\174")
        self.assertTrue(r["preview_escaped"])
        self.assertFalse(any(x["event"]=="output" for x in self.rows))
        self.assertEqual(r["source_bytes"],r["preview_bytes"])

    def test_blocked_preview_total_bound(self):
        self.trace('local s=string.rep("a",9000) for i=1,140 do pcall(loadstring,s) end return 9')
        blocked=[r for r in self.rows if r["event"]=="blocked"]
        self.assertEqual(len(blocked),140)
        self.assertLessEqual(sum(len(r.get("preview","")) for r in blocked),1024*1024)
        self.assertTrue(blocked[-1]["preview_omitted"])
        self.assertEqual(self.rows[-1]["code"],"return 9")

    def test_large_display_preserves_values(self):
        self.trace("""local s=string.rep("q",20000)
local ok,err=pcall(error,s,0)
print(s)
task.spawn(function() error(s,0) end)
return ok,#err,err==s""")
        for kind in ("output","protected_error","task_error"):
            self.assertTrue(any(r["event"]==kind and "512/20000 bytes" in r["code"] for r in self.rows))
        self.assertEqual(self.rows[-1]["code"],"return false, 20000, true")

    def test_external_result_identity_and_block(self):
        for mode in ("--summary","--flow"):
            self.trace("""local http=game:GetService("HttpService")
local opts={Url="https://example.invalid/",Headers={Mode="example"}}
local response=http:RequestAsync(opts)
local other=http:RequestAsync(opts)
local body=response.Body
local ok=pcall(loadstring,body)
return ok""",mode)
            rows={r["seq"]:r for r in self.rows}
            first,other=[r for r in self.rows if r.get("external")]
            self.assertEqual(first["operation"],"RequestAsync")
            self.assertEqual(first["inputs"],other["inputs"])
            self.assertTrue(any("GetService" in rows[i]["code"] for i in first["inputs"]))
            blocked,=[r for r in self.rows if r["event"]=="blocked"]
            self.assertEqual(blocked["operation"],"loadstring")
            read,=[rows[i] for i in blocked["inputs"]]
            self.assertEqual(read["inputs"],[first["seq"]])
            selected={blocked["seq"]}
            for i in reversed(rows):
                if i in selected:
                    selected.update(rows[i].get("inputs",[]))
            self.assertNotIn(other["seq"],selected)
            self.assertTrue(any("example.invalid" in rows[i]["code"] for i in selected))
            self.assertTrue(any(".Mode" in rows[i]["code"] for i in selected))
            self.assertEqual(self.rows[-1]["code"],"return false")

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

    def test_explicit_external(self):
        text = self.trace('local x=API.new(7); x["a b"]=false; return x["a b"]', "--external", "API")
        self.assertEqual(text[-1], "return false")

    def test_service_and_instance_identity(self):
        text = self.trace('local p=game.Players; local f=Instance.new("Folder",workspace); '
                          'return game.Workspace==workspace, game:GetService("Workspace")==workspace, '
                          'p==game:GetService("Players"), p.Parent==game, f.Parent==workspace, '
                          'f.ClassName,f.Name,typeof(f),f:IsA("Folder")')
        self.assertEqual(text[-1],'return true, true, true, true, true, "Folder", "Folder", "Instance", true')
        self.trace('Instance.new("Frame").ClassName="TextLabel"',status=1)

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

    def test_callback_budgets(self):
        self.trace('local b=Instance.new("BindableEvent") b.Event:Connect(function() b:Fire() end) b:Fire()',status=3)
        self.assertEqual(self.rows[-1]["reason"],"callback nesting budget")
        self.trace('local b=Instance.new("BindableEvent") b.Event:Connect(function() while true do end end) b:Fire()', "--limit","500","--summary",status=3)
        self.assertEqual(self.rows[-1]["reason"],"instruction budget")

    def test_change_named_and_general(self):
        self.trace("""local a=Instance.new("Folder")
local b=Instance.new("Folder")
local prop=a:GetPropertyChangedSignal("Name")
local attr=a:GetAttributeChangedSignal("Name")
assert(prop~=attr and prop==a:GetPropertyChangedSignal("Name"))
prop:Connect(function(...) print("p",select("#",...),a.Name) end)
attr:Connect(function(...) print("a",select("#",...),a:GetAttribute("Name")) end)
a.Changed:Connect(function(k) print("property",k) end)
a.AttributeChanged:Connect(function(k) print("attribute",k) end)
a.Name="Folder"
b.Name="other"
a.Name="alpha"
a.Name="alpha"
a:SetAttribute("Name","alpha")
a:SetAttribute("Name","alpha")
b:SetAttribute("Name",1)
a:SetAttribute("Name",nil)
a:SetAttribute("Name",nil)""")
        self.assertEqual([r["code"] for r in self.rows if r["event"]=="output"],[
            'print("p", 0, "alpha")','print("property", "Name")',
            'print("a", 0, "alpha")','print("attribute", "Name")',
            'print("a", 0, nil)','print("attribute", "Name")'])
        fires=[r["fire"] for r in self.rows if r.get("action")=="Change"]
        self.assertEqual([r["fire"] for r in self.rows if r["event"]=="callback_begin"],
                         [f for f in fires for _ in range(2)])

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

    def test_change_wait_no_arguments(self):
        self.trace("""local x=Instance.new("Folder")
task.defer(function() x:SetAttribute("flag",true) end)
return select("#",x:GetAttributeChangedSignal("flag"):Wait())""")
        self.assertEqual(self.rows[-1]["code"],"return 0")

    def test_change_budget(self):
        self.trace("""local x=Instance.new("Folder")
x.Changed:Connect(function() x.Name=x.Name.."!" end)
x.Name="go" """,status=3)
        self.assertEqual(self.rows[-1]["reason"],"callback nesting budget")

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

    def test_child_after_unknown_read(self):
        text=self.trace("""
        local root=Instance.new("Folder")
        local prior=root.Missing
        local f=Instance.new("Part",root)
        f.Name="Missing"
        print(root.Missing==f)
        f.Parent=nil
        print(root.Missing==prior)
        root.Missing=false
        f.Parent=root
        return root.Missing""","--infer-members")
        self.assertIn("print(true)",text)
        self.assertEqual(text[-1],"return false")

    def test_callback_location_and_arity(self):
        self.trace("local f=function(a,b,...) error('not called') end\n"
                   "game.Changed:Connect(f)\ngame.Changed:Connect(f)")
        callbacks=[r for r in self.rows if r["event"]=="callback"]
        self.assertEqual(len(callbacks),1)
        self.assertEqual(callbacks[0]["line"],1)
        self.assertEqual(callbacks[0]["params"],2)
        self.assertTrue(callbacks[0]["vararg"])
        self.assertGreaterEqual(callbacks[0]["proto"],0)

    def test_dot_service(self):
        text=self.trace('local get=game.GetService; local p=get(game,"Players"); '
                        'return p==game.Players, p.Parent==game')
        self.assertEqual(text[-1],"return true, true")

    def test_child_lifecycle(self):
        code="""local root=Instance.new("Folder")
        local part=Instance.new("Part",root)
        part.Name="Ball"
        local f=Instance.new("Folder",part)
        print(root.Ball==part,root:FindFirstChild("Ball")==part,root:FindFirstChild("missing"))
        print(#root:GetChildren(),#root:GetDescendants(),root:FindFirstChild("Folder",true)==f)
        print(root:IsAncestorOf(f),f:IsDescendantOf(root),root:FindFirstChildOfClass("Part")==part)
        local ok=pcall(function() root.Parent=f end)
        part:Destroy()
        local moved=pcall(function() f.Parent=root end)
        return ok,moved,#root:GetChildren(),part.Parent,f.Parent"""
        text=self.trace(code)
        self.assertIn("print(true, true, nil)",text)
        self.assertIn("print(1, 2, true)",text)
        self.assertIn("print(true, true, true)",text)
        self.assertEqual(text[-1],"return false, false, 0, nil, nil")

    def test_reparent(self):
        text=self.trace('local a=Instance.new("Folder"); local b=Instance.new("Folder"); '
                        'local f=Instance.new("Part",a); f.Parent=b; f.Name="Sphere"; '
                        'print(#a:GetChildren(),b.Sphere==f); b:ClearAllChildren(); '
                        'return #b:GetChildren(),f.Parent')
        self.assertIn("print(0, true)",text)
        self.assertEqual(text[-1],"return 0, nil")

    def test_instance_method_references(self):
        text=self.trace("""
        local outer=Instance.new("Folder")
        local inner=Instance.new("Model",outer)
        local part=Instance.new("Part",inner)
        local find=outer.FindFirstChild
        local ok=pcall(function() find("Model") end)
        print(find(inner,"Part")==part,find(outer,"Part",true)==part,ok)
        print(outer:FindFirstChildWhichIsA("BasePart",true)==part,inner:FindFirstChildOfClass("BasePart"))
        print(part:FindFirstAncestorWhichIsA("PVInstance")==inner,part:FindFirstAncestorOfClass("Folder")==outer)
        return part:FindFirstAncestor("Folder")==outer,inner.IsA(part,"BasePart")
        """)
        self.assertIn("print(true, true, false)",text)
        self.assertIn("print(true, nil)",text)
        self.assertIn("print(true, true)",text)
        self.assertEqual(text[-1],"return true, true")

    def test_observed_player_hierarchy(self):
        text=self.trace("""
        local player=game.Players.LocalPlayer
        local screen=Instance.new("ScreenGui",player.PlayerGui)
        local t=Instance.new("TextBox",screen)
        print(player:IsA("Player"),player.Parent==game.Players,player.PlayerGui.Parent==player)
        return t:IsA("GuiObject"),t:FindFirstAncestorOfClass("Player")==player,
            player:FindFirstChild("PlayerGui")==player.PlayerGui
        """)
        self.assertIn("print(true, true, true)",text)
        self.assertEqual(text[-1],"return true, true, true")

    def test_attributes(self):
        text=self.trace("""
        local a,b=Instance.new("Folder"),Instance.new("Folder")
        a:SetAttribute("Name",false)
        a:SetAttribute("offset",Vector3.one)
        local attrs=a:GetAttributes()
        attrs.Name="copy"
        local ok=pcall(function() a:SetAttribute("Name",{}) end)
        local value=a:GetAttribute("Name")
        a:SetAttribute("Name",nil)
        return a.Name,ok,value,a:GetAttribute("Name"),b:GetAttribute("offset"),attrs.offset.X
        """)
        self.assertEqual(text[-1],'return "Folder", false, false, nil, nil, 1')

    def test_partial_summary(self):
        self.trace("local n=0; while true do n+=1 end","--limit","500","--summary",status=3)
        self.assertEqual(self.rows[-1]["event"],"limit")
        self.assertEqual(sum(e.get("steps",0) for e in self.rows),500)
        self.assertTrue(any(e["event"]=="branch_summary" for e in self.rows))

    def test_instance_hierarchy(self):
        text = self.trace('local f=Instance.new("Frame");return f:IsA("Instance"),f:IsA("GuiObject"),f:IsA("Part")')
        self.assertEqual(text[-1],"return true, true, false")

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

    def test_color_roundtrips(self):
        text=self.trace("""
for _,code in ipairs({"000000","808080","ffffff","ff0033","f3e811","0ff033","00abcd","3344ee","c300fe"}) do
    local c=Color3.fromHex(code)
    local h,s,v=Color3.toHSV(c)
    assert(Color3.fromHSV(h,s,v):ToHex()==code)
end
return Color3.new():ToHex()
""")
        self.assertEqual(text[-1],'return "000000"')

    def test_dimension_values(self):
        text=self.trace("""
local x=UDim.new(0.5,-10)
local y=UDim.new(1,20)
local a=UDim2.new(x,y)
local b=UDim2.fromScale(0.5,1)+UDim2.fromOffset(-10,20)
local c=UDim2.new():Lerp(a,0.5)
return typeof(a),typeof(a.X),a==b,a.Width==x,a.Height==y,c.X.Scale,c.Y.Offset,
       (b-a)==UDim2.new(),(x+y).Offset,(y-x).Scale
""")
        self.assertEqual(text[-1],'return "UDim2", "UDim", true, true, true, 0.25, 10, true, 10, 0.5')
        self.assertIn("local size = UDim2.new(dimension, dimension2)",text)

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

    def test_ui_value_storage(self):
        text=self.trace("""
local frame=Instance.new("Frame")
frame.Size=UDim2.new(1,-8,0,48)
frame.BackgroundColor3=Color3.fromHex("#1276aa")
frame:SetAttribute("color",frame.BackgroundColor3)
frame:SetAttribute("size",frame.Size)
local a=frame:GetAttributes()
return a.size.X.Offset,a.color:ToHex(),frame.BackgroundColor3,frame.Size
""")
        self.assertIn('frame.Size = size',text)
        self.assertIn('frame.BackgroundColor3 = color',text)
        self.assertEqual(text[-1],'return -8, "1276aa", color, size')

    def test_ui_invalid_operations(self):
        text=self.trace("""
local a=UDim2.new()
local b=Color3.new()
local x=pcall(function() b.R=1 end)
local y=pcall(function() return a+UDim.new() end)
local z=pcall(function() return Color3.fromHex("#gxx") end)
local t=pcall(function() return Color3.fromHSV(0/0,1,1) end)
local u=pcall(function() return b:Lerp(a,.5) end)
return x,y,z,t,u,b==a,a.X.Offset
""")
        self.assertEqual(text[-1],"return false, false, false, false, false, false, 0")

    def test_dot_signed_zero(self):
        self.trace("""local n = Vector3.new(-0.,-0.,-0.)
local positive = Vector3.zero
local function matches(a,b)
    local v = a:Dot(b)
    assert(v == vector.dot(a,b) and 1/v == 1/vector.dot(a,b))
end
matches(n,Vector3.one)
matches(positive,-Vector3.one)
matches(Vector3.new(-0.,0.,-0.),Vector3.one)
matches(Vector3.new(2,3,-5),Vector3.one)
assert(1/n:Dot(Vector3.one) == -math.huge)
assert(1/positive:Dot(Vector3.one) == math.huge)
assert(1/Vector2.new(-0.,-0.):Dot(Vector2.one) == -math.huge)""")
        values=[r["scalar_result"] for r in self.rows if r["event"]=="calculation" and ":Dot(" in r["code"]]
        self.assertEqual(values,["-0","-0","0","0","-0","0","-0"])

    def test_vector_fields_and_arithmetic(self):
        text = self.trace("local v=Vector2.new(3,4); local w=v+Vector2.one; "
                          "return v.Magnitude, w.X, w.Y, v:Dot(w), typeof(v), typeof(1)")
        self.assertEqual(text[-1], 'return 5, 4, 5, 32, "Vector2", "number"')
        text = self.trace("local a,b=Vector3.new(1,0,0),Vector3.new(0,1,0); "
                          "return a:Cross(b).Z, (2*a):Lerp(2*b,.5), (-a).X, (b/2).Y")
        self.assertEqual(text[-1], 'return 1, (2 * vec):Lerp((2 * vec2), 0.5), -1, 0.5')

    def test_vector_constructor_identity(self):
        text=self.trace("""
local a=Vector2.new(3,4)
local b=Vector2.new(3,4)
workspace.Position=a
print(a,b)
return a,-a,a+Vector2.one
""","--infer-members")
        self.assertEqual(sum("Vector2.new(3, 4)" in line for line in text),2)
        self.assertIn("workspace.Position = vec",text)
        self.assertIn("print(vec, vec2)",text)
        self.assertEqual(text[-1],"return vec, (-vec), (vec + Vector2.one)")

    def test_vector_failures(self):
        text = self.trace("local a=Vector2.zero; local ok=pcall(function() a.X=3 end); "
                          "return ok,a==Vector2.new(),Vector2.one==Vector3.one")
        self.assertEqual(text[-1],"return false, true, false")
        self.trace("return Vector2.zero+Vector3.one",status=1)

    def test_no_host_io_or_dynamic_load(self):
        text = self.trace('print(io,os,require,loadfile,debug); '
                          'local ok=pcall(function() loadstring(game:HttpGet("https://invalid.invalid"))() end); return ok')
        self.assertIn("print(nil, nil, nil, nil, nil)", text)
        self.assertTrue(any(row["event"] == "blocked" for row in self.rows))
        self.assertEqual(text[-1], "return false")

    def test_uncaught_error(self):
        self.trace('error("broken")', status=1)
        self.assertEqual(self.rows[-1]["event"], "error")
        self.assertIn("broken", self.rows[-1]["code"])

    def test_budget(self):
        for code in ("while true do end", "pcall(function() while true do end end)",
                     "coroutine.resume(coroutine.create(function() while true do end end))"):
            self.trace(code, "--limit", "500", status=3)
            self.assertEqual(self.rows[-1]["event"], "limit")

    def test_flow(self):
        self.trace("for i=1,4 do if i==2 then print(i) end end", "--flow")
        info = summarize(self.rows)
        self.assertEqual(sum(e["backward_jumps"] for e in info["sites"]), 3)
        self.assertTrue(any(e["jumps"] and e["passes"] and e["target"]>e["pc"] for e in info["sites"]))
        self.assertEqual(info["status"], "return")

    def test_same_line_activity_sites(self):
        source="local function run(x) if x then print(7) else print(7) end end for i=1,4 do run(i%2==0) end"
        outcomes=[]
        for mode in ("--summary","--flow"):
            self.trace(source,mode)
            rows=[r for r in self.rows if r["event"]=="output"]
            self.assertEqual(len(rows),4)
            self.assertNotEqual(rows[0]["stack_id"],rows[1]["stack_id"])
            self.assertNotEqual(rows[0]["frames"][0]["pc"],rows[1]["frames"][0]["pc"])
            self.assertEqual(rows[0]["stack_id"],rows[2]["stack_id"])
            self.assertEqual(rows[1]["stack_id"],rows[3]["stack_id"])
            branches=[r["recent_branch"] for r in rows]
            self.assertEqual({b["outcome"] for b in branches},{"jump","fallthrough"})
            self.assertEqual(len({(b["proto"],b["pc"]) for b in branches}),1)
            outcomes.append(branches)
            if mode=="--flow":
                for r in rows:
                    steps=[s for s in self.rows if s["event"]=="step" and s["seq"]<r["seq"]]
                    b=r["recent_branch"]
                    i=max(i for i,s in enumerate(steps) if s["proto"]==b["proto"] and s["pc"]==b["pc"])
                    self.assertEqual(steps[i+1]["pc"],b["destination"])
                    frame=next(s["frames"][0] for s in rows if s["stack_id"]==r["stack_id"] and "frames" in s)
                    self.assertEqual(steps[-1]["pc"],frame["pc"])
        self.assertEqual(*outcomes)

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

    def test_reified_enums(self):
        self.trace("""local m=Enum.Material
assert(typeof(m)=="Enum" and typeof(m.Plastic)=="EnumItem")
assert(m.Plastic.EnumType==m and m.Plastic.Value==256)
assert(m:FromName("Plastic")==m.Plastic and m:FromValue(256)==m.Plastic)
assert(m:FromName("unknown")==nil)
assert(#Enum.RotationOrder:GetEnumItems()==6)
assert(#Enum:GetEnums()>600)
local p=Instance.new("Part")
if p.Material==Enum.Material.Plastic and not p.Anchored then
    p.Material=Enum.Material.Neon
    print(p.Material)
end""","--summary")
        self.assertIn("print(Enum.Material.Neon)",[r["code"] for r in self.rows])
        self.assertTrue(any("Enum.Material.Plastic" in r.get("predicate","") for r in self.rows))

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

    def test_observed_regions(self):
        src="""local function run(n)
    if n<2 then
        print("small")
    elseif n==2 then
        print("two")
    else
        print("large")
    end
    print("done")
end
for i=1,3 do run(i) end
local j=0
while j<3 do
    j+=1
    print(j)
end
repeat
    j-=1
    print(j)
until j==0
print("end")"""
        for flag in ("--summary","--flow"):
            self.trace(src,flag)
            events={r["seq"]:r for r in self.rows}
            regions=self.rows[-1]["regions"]
            self.assertEqual([b["index"] for b in regions if b["kind"]=="for"],[1,2,3])
            self.assertEqual([b["kind"] for b in regions if b["test"]],["then","else","then","else","else","while","while","while","exit","repeat","repeat","until"])
            for b in regions:
                if b["test"]:
                    self.assertEqual(events[b["test"]]["event"],"condition")
                    self.assertFalse(any(r["code"]=='print("done")' for k,r in events.items() if b["first"]<=k<=b["last"]))

    def test_enum_directions(self):
        code=self.trace("""for _,a in Enum.Axis:GetEnumItems() do
    assert(Vector3.FromAxis(a)==Vector3[string.lower(a.Name).."Axis"])
end
local normals={Right=Vector3.xAxis,Left=-Vector3.xAxis,Top=Vector3.yAxis,Bottom=-Vector3.yAxis,Front=-Vector3.zAxis,Back=Vector3.zAxis}
for name,v in normals do assert(Vector3.fromNormalId(Enum.NormalId[name])==v) end
assert(not pcall(Vector3.FromAxis,Enum.NormalId.Front))
assert(not pcall(Vector3.FromNormalId,Enum.Axis.X))""","--summary")
        self.assertTrue(any("Vector3.FromNormalId(Enum.NormalId.Front)" in x for x in code))

    def test_adjacent_tests_keep_outer_boundary(self):
        self.trace('local a,b=true,true if a then if b then print("inside") end print("outer") end print("done")',"--summary")
        self.assertEqual([(r["first"],r["last"]) for r in self.rows[-1]["regions"]],[(2,5),(3,4)])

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

    def test_observed_destinations(self):
        src="""for i=1,3 do
    if i==2 then
        print("first")
    else
        print("second")
    end
end"""
        self.trace(src,"--flow")
        raw=summarize(self.rows)["sites"]
        self.trace(src,"--summary")
        self.assertCountEqual(raw,summarize(self.rows)["sites"])
        self.assertTrue(any({r.get("jump_line"),r.get("pass_line")}=={3,5} for r in raw), raw)
        for row in raw:
            if not row["jumps"]:
                self.assertNotIn("jump_line",row)
            if not row["passes"]:
                self.assertNotIn("pass_line",row)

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

    def test_summary_equivalence(self):
        code = "local function f(x) if x>1 then print(x) end end; for i=1,4 do f(i) end"
        self.trace(code, "--flow")
        raw = summarize(self.rows)
        steps = sum(r["event"] == "step" for r in self.rows)
        self.trace(code, "--summary")
        compact = summarize(self.rows)
        self.assertEqual(steps, sum(r.get("steps", 0) for r in self.rows))
        self.assertCountEqual(raw["sites"], compact["sites"])
        self.assertEqual(raw["lines"], compact["lines"])
        self.assertEqual(raw["unconfirmed_transitions"], compact["unconfirmed_transitions"])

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

    def test_vararg_calls_and_dynamic_frames(self):
        src="""local function inner(...)
    print(...)
end
local function outer(...)
    print("begin")
    inner(...)
    print("end")
end
for i=1,2 do outer(i) end
print("done")"""
        for mode in ("--flow","--summary"):
            self.trace(src,mode)
            calls=summarize(self.rows)["calls"]
            self.assertEqual(sorted((r["line"],r["definition"],r["count"]) for r in calls),
                             [(6,1,2),(9,4,2)])
            outputs=[r for r in self.rows if r["event"]=="output"]
            a,b,c,d,e,f,g=outputs
            self.assertEqual(a["frame_calls"],c["frame_calls"])
            self.assertEqual(d["frame_calls"],f["frame_calls"])
            self.assertNotEqual(a["frame_calls"],d["frame_calls"])
            self.assertEqual(b["frame_calls"][2:],[1,a["frame_calls"][1]])
            self.assertEqual(e["frame_calls"][2:],[1,d["frame_calls"][1]])
            self.assertNotEqual(b["frame_calls"][1],e["frame_calls"][1])
            self.assertEqual(b["stack_id"],e["stack_id"])
            self.assertNotIn("frame_calls",g)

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

    def test_unconfirmed_sites(self):
        step=dict(event="step",thread=1,proto=0,depth=1,pc=3,line=1,target=7,fallthrough=5)
        for next_step in ([],[dict(step,depth=2,pc=7)],[dict(step,pc=6)]):
            if next_step:
                next_step[0].pop("target")
            result=summarize([step]+next_step)
            self.assertEqual(result["unconfirmed_transitions"],1)
            self.assertEqual(result["sites"][0]["unknown"],1)
            self.assertEqual(result["sites"][0]["jumps"],0)
        code="while true do end"
        for mode in ("--summary","--flow"):
            self.trace(code,"--limit","500",mode,status=3)
            result=summarize(self.rows)
            if mode=="--summary":
                compact=result
            else:
                self.assertCountEqual(compact["sites"],result["sites"])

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

    def test_limit_trail_and_stack(self):
        src="""local function work()
local n=0
while true do
n+=1
end
end
task.spawn(work)"""
        trails=[]
        for mode in ("--summary","--flow","--json"):
            self.trace(src,mode,"--limit","80",status=3)
            end=self.rows[-1]
            self.assertEqual((end["observed_steps"],end["step_limit"]),(80,80))
            self.assertEqual(end["reason"],"instruction budget")
            self.assertTrue(end["before_instruction"])
            self.assertGreater(end["thread"],1)
            self.assertIn(end["line"],[3,4])
            frame=next(r["frames"][0] for r in self.rows if r.get("stack_id")==end["stack_id"] and "frames" in r)
            self.assertEqual((frame["proto"],frame["pc"]),(end["proto"],end["pc"]))
            self.assertEqual(frame["name"],"work")
            trails.append(end["recent_steps"])
            self.assertEqual(len(trails[-1]),16)
            self.assertEqual(summarize(self.rows)["stop"]["recent_steps"],trails[-1])
        self.assertEqual(trails[0],trails[1])
        self.assertEqual(trails[1],trails[2])
        self.trace(src,"--flow","--limit","81",status=3)
        steps=[r for r in self.rows if r["event"]=="step"]
        fields=("thread","line","pc","proto")
        self.assertEqual([{k:r[k] for k in fields} for r in steps[-17:-1]],trails[0])
        self.assertEqual(steps[-1]["pc"],end["pc"])

    def test_short_limit_preserves_only_seen_steps(self):
        self.trace("local i=0 while true do i+=1 end","--limit","2",status=3)
        self.assertEqual(len(self.rows[-1]["recent_steps"]),2)
        self.assertEqual(summarize([{"event":"suspended"}])["status"],"suspended")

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


if __name__ == "__main__":
    unittest.main()
