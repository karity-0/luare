from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest
from flow import summarize

ROOT = Path(__file__).resolve().parent
EXE = ROOT / ".build/native" / ("karity-logger.exe" if os.name == "nt" else "karity-logger")


class ServicesCases:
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

    def test_collection_motion(self):
        self.trace((ROOT / "collection_motion_test.luau").read_text(encoding="utf8"))

    def test_property_visibility(self):
        self.trace((ROOT / "property_visibility_test.luau").read_text(encoding="utf8"))

    def test_offline_assets(self):
        rows=self.trace((ROOT / "offline_assets_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "assets ok")',rows)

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

    def test_offline_settings(self):
        rows=self.trace((ROOT / "offline_settings_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "offline settings ok")',rows)

    def test_joint_ops(self):
        rows=self.trace((ROOT / "joint_ops_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "joint ops ok")',rows)

    def test_client_player(self):
        rows=self.trace((ROOT / "client_player_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "client player ok")',rows)

    def test_asset_copies(self):
        rows=self.trace((ROOT / "asset_copies_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "asset copies ok")',rows)

    def test_navigation(self):
        rows=self.trace((ROOT / "navigation_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "navigation ok")',rows)

    def test_solid_ops(self):
        rows=self.trace((ROOT / "solid_ops_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "solid ops ok")',rows)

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

    def test_observed_defaults(self):
        rows=self.trace((ROOT / "observed_defaults_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "observed defaults ok")',rows)

    def test_scene_analysis(self):
        rows=self.trace((ROOT / "scene_analysis_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "scene analysis ok")',rows)

    def test_media_services(self):
        rows=self.trace((ROOT / "media_services_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "media services ok")',rows)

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

    def test_rig_queries(self):
        rows=self.trace((ROOT / "rig_queries_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "rig ok")',rows)

    def test_devices(self):
        rows=self.trace((ROOT / "devices_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "devices ok")',rows)

    def test_avatar_playback(self):
        rows=self.trace((ROOT / "avatar_playback_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "avatar ok")',rows)

    def test_virtual_frames(self):
        rows=self.trace((ROOT / "virtual_frames_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "frames ok")',rows)

    def test_clip_markers(self):
        rows=self.trace((ROOT / "clip_markers_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "markers ok")',rows)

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

    @unittest.skipUnless(os.name=="nt", "Windows system ICU")
    def test_windows_unicode(self):
        self.trace("""assert(utf8.nfcnormalize("한")=="한")
assert(utf8.nfdnormalize("é")=="é")
assert(not pcall(utf8.nfcnormalize,string.char(255)))
local ranges={}
for i,j in utf8.graphemes("é가") do table.insert(ranges,i..":"..j) end
assert(table.concat(ranges,",")=="1:3,4:6")""")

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

    def test_no_host_io_or_dynamic_load(self):
        text = self.trace('print(io,os,require,loadfile,debug); '
                          'local ok=pcall(function() loadstring(game:HttpGet("https://invalid.invalid"))() end); return ok')
        self.assertIn("print(nil, nil, nil, nil, nil)", text)
        self.assertTrue(any(row["event"] == "blocked" for row in self.rows))
        self.assertEqual(text[-1], "return false")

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

    def test_adjacent_tests_keep_outer_boundary(self):
        self.trace('local a,b=true,true if a then if b then print("inside") end print("outer") end print("done")',"--summary")
        self.assertEqual([(r["first"],r["last"]) for r in self.rows[-1]["regions"]],[(2,5),(3,4)])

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
