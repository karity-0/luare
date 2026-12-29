import isolated


class ServicesCases:
    def test_instance_is_not_callable(self):
        import json
        src=b"""
local f=assert(loadstring("local obj=...; return obj()"))
for _,object in ipairs({game,workspace,game:GetService("TweenService"),Instance.new("Folder")}) do
    local ok,msg=pcall(f,object)
    assert(not ok and string.find(msg,"attempt to call",1,true),tostring(msg))
end
print("ok")
"""
        rc,raw=isolated.collect(src,'logger-linux',clean=True)
        self.assertEqual(rc,0,raw[-500:])
        rows=list(map(json.loads,raw.splitlines()))
        self.assertFalse(any(x.get('external') and x.get('event')=='call' for x in rows))
        self.assertEqual([r['code']for r in rows if r['event']=='output'],['print("ok")'])

    def test_client_registry(self):
        from pathlib import Path
        script=Path(__file__).with_name("test_registry_test.luau").read_bytes()
        rc,out=isolated.capture(script,client_startup=True)
        self.assertEqual(rc,0,out[-600:])
        self.assertIn(b'registry ok',out)
        rc,out=isolated.capture(b'local s=game:GetService("TestService") assert(not s.Enabled and not pcall(s.ListTests,s))')
        self.assertEqual(rc,0,out[-600:])

    def test_collection_motion(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("collection_motion_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_property_visibility(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("property_visibility_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_offline_assets(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("offline_assets_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'assets ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_content_digest(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("content_digest_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'content ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_session_data(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("session_data_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local data ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_sweep(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("sweep_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'spatial ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_reflection(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("reflection_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'reflection ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_offline_settings(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("offline_settings_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'offline settings ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_joint_ops(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("joint_ops_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'joint ops ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_client_player(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("client_player_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'client player ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_asset_copies(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("asset_copies_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'asset copies ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_navigation(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("navigation_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'navigation ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_solid_ops(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("solid_ops_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'solid ops ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_studio_catalog(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("studio_catalog_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'studio catalog ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_avatar_editor(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("avatar_editor_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'avatar editor ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_account_calls(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("account_calls_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'account calls ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_guest_input(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("guest_input_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'guest input ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_service_scope(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("service_scope_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'service scope ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_desktop_services(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("desktop_services_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'desktop services ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_observed_defaults(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("observed_defaults_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'observed defaults ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_scene_analysis(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("scene_analysis_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'scene analysis ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_media_services(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("media_services_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'media services ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_client_services(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("client_services_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'client services ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_character_rig(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("character_rig_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'character rig ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_offline_calls(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("offline_calls_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'offline calls ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_offline_translator(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("offline_translator_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'offline translator ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_rig_queries(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("rig_queries_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'rig ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_devices(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("devices_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'devices ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_avatar_playback(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("avatar_playback_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'avatar ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_virtual_frames(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("virtual_frames_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'frames ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_clip_markers(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("clip_markers_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'markers ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_legacy_methods_and_brick_colors(self):
        src=b"""local o=Instance.new("ObjectValue")
assert(o.Name=="Value" and o.ClassName=="ObjectValue" and o.value==nil)
assert(Instance.new("IntValue").Name=="Value")
assert(o.getChildren~=o.GetChildren and o.getChildren==game.getChildren)
assert(o.getAttribute==o.GetAttribute and o.getDescendants==o.GetDescendants)
assert(game.getService~=game.GetService and game:getService("Workspace")==workspace)
assert(game:FindService("Workspace")==workspace and game.findService==game.FindService)
assert(typeof(BrickColor.Random())=="BrickColor" and BrickColor.New(21)==BrickColor.new(21))
assert(BrickColor.Random~=BrickColor.random)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_service_catalog_names(self):
        src=b"""for _,lookup in {game.GetService,game.service,game.FindService} do
 assert(lookup(game,"Part")==nil and lookup(game,"workspace")==nil)
 assert(lookup(game,"Workspace"..string.char(0).."tail")==workspace)
 local ok,v=pcall(lookup,game,"UnknownClass")
 assert(not ok and v=="'UnknownClass' is not a valid Service name",tostring(v))
end
assert(game:FindService("RunService")==game:GetService("RunService"))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_calendar_duration(self):
        src=b"""local f=DateTime.fromUniversalTime
assert(f(1970,1,1,1,-2,3,-4).UnixTimestampMillis==-3723004)
assert(f(1970,1,1,0,0,0,2147484).UnixTimestampMillis==-2147483)
assert(f(1970,1,1,0,math.huge).UnixTimestampMillis==128849018880000)
assert(f(65536+1970).UnixTimestampMillis==0)
assert(not pcall(f,nil))
assert(not pcall(f,2023,2,29))
assert(not pcall(f,9999,12,31,24))
assert(not pcall(DateTime.fromUnixTimestampMillis,253402300800000))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_heap_count(self):
        src=b"""local before=gcinfo()
local value=collectgarbage("count")
assert(type(value)=="number" and value>=0 and value==math.floor(value))
local b=buffer.create(32768)
assert(collectgarbage("count")>=value+30 and buffer.len(b)==32768)
assert(not pcall(collectgarbage,"stop") and not pcall(collectgarbage,"collect"))
assert(not pcall(collectgarbage,nil) and before>=0)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_client_startup(self):
        for opt in (False,True):
            for deferred in (True,False):
                rc,out=isolated.capture(b"""assert(not game:IsLoaded() and game.Name=="Game")
local lighting=game:GetService("Lighting")
assert(lighting.ClockTime==14 and lighting.TimeOfDay=="14:00:00")
assert(math.abs(lighting.GeographicLatitude-41.7333)<1e-5)
assert(not workspace.Terrain.Decoration and workspace.Terrain.WaterColor==Color3.new(.05,.33,.36))
local count=0
game.Loaded:Once(function()count+=1 end)
local before=false
task.defer(function()before=not game:IsLoaded()end)
game.Loaded:Wait()
assert(game:IsLoaded() and before)
task.wait()
assert(count==1)
assert(game:GetService("DebugSettings")==nil)""",optimize=opt,client_startup=True,deferred_signals=deferred)
                self.assertEqual(rc,0,out[-500:])
                self.assertIn(b'"client_startup":true',out)
                self.assertNotIn(b'"event":"callback_error"',out)

    def test_model_service_traversal(self):
        src=b"""local players=game:GetService("Players")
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
assert(#game:children()==count and #game:GetDescendants()>=count)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_dock_info(self):
        src=b"""local new=DockWidgetPluginGuiInfo.new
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
print(d)"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-600:])

    def test_catalog_search_params(self):
        src=b"""local new=CatalogSearchParams.new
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
print(p)"""
        for light, compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-600:])

    def test_query_and_content(self):
        src=b"""local c=Content.fromUri("hello")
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
assert(not pcall(function() o.Tolerance=.051 end))"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_encoding_service(self):
        src=b"""local s=game:GetService("EncodingService")
local z=Enum.CompressionAlgorithm.Zstd
for _,value in {"", "hello", string.rep("abc", 4096)} do
    local compressed=s:CompressBuffer(buffer.fromstring(value), z, 3)
    assert(s:GetDecompressedBufferSize(compressed,z)==#value)
    local decode=s.DecompressBuffer
    local decoded=decode(s,compressed,z)
    assert(buffer.tostring(decoded)==value)
end
assert(not pcall(s.DecompressBuffer,s,buffer.fromstring("bad"),z))
assert(not pcall(s.CompressBuffer,s,buffer.create(1),Enum.Axis.X))
assert(not pcall(s.CompressBuffer,s,buffer.create(8388609),z))
"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-420:])
        self.assertIn(b'"output_bytes":12288',out)

    def test_protected_depth(self):
        import json
        src=b"""local function measure()
    local depth=0
    local function recur()
        depth+=1
        return recur()
    end
    local ok,err=pcall(recur)
    assert(not ok and string.find(err,"stack overflow",1,true))
    return depth
end
local one=measure()
local two=measure()
assert(one==two)
local co=coroutine.create(measure)
local ok,three=coroutine.resume(co)
assert(ok)
print(one,two,three)
while true do end"""
        outputs=[]
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,limit=2000000,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,3,out[-700:])
            rows=list(map(json.loads,out.splitlines()))
            tail=rows[-1]
            errors=[r for r in rows if r['event']=='protected_error']
            self.assertEqual(len(errors),3)
            self.assertEqual(tail['protected_count'],len(errors))
            self.assertEqual(tail['protected_peak'],max(r['vm_depth'] for r in errors))
            self.assertGreater(tail['protected_peak'],19000)
            self.assertLess(tail['vm_depth'],10)
            self.assertEqual(tail['last_protected_step'],errors[-1]['error_step'])
            self.assertLess(tail['last_protected_step'],tail['observed_steps'])
            outputs.append([r['code'] for r in rows if r['event']=='output'])
        self.assertEqual(outputs[0],["print(19996, 19996, 19997)"])
        self.assertEqual(outputs,[outputs[0]]*3)

    def test_enum_references(self):
        src=b"""local list=Enum.GetEnums
local items=Enum.Axis.GetEnumItems
local byName=Enum.Axis.FromName
local byValue=Enum.Axis.FromValue
local isa=Enum.Axis.Y.IsA
assert(#list(Enum)>600 and #items(Enum.NormalId)==6)
assert(items~=Enum.Material.GetEnumItems)
assert(byName(Enum.Material,"Plastic")==Enum.Material.Plastic)
assert(byValue(Enum.Material,256)==Enum.Material.Plastic)
assert(isa(Enum.Axis.X,"Axis") and not isa(Enum.Axis.X,"Material"))
assert(not pcall(items,Enum) and not pcall(isa,Enum.Axis) and not pcall(list))
local ok,err=pcall(function() return Enum.Axis.Missing end)
assert(not ok and string.find(err,"Enum.Axis",1,true) and string.find(err,"Missing",1,true))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-600:])

    def test_store_onset_survives_wrap_and_reset(self):
        import json
        src=b"""local a={0,0,0}
for i=1,24000 do a[1]=i end
a[3]=1
if a[3]==1 then print("before") end
local k=0
while true do k+=1 a[1]=k a[2]=k+1 end"""
        starts=[]
        for budget in (130000,290017,410003):
            rc,raw=isolated.capture(src,limit=budget,optimize=True,effects_only=True,replay_seed=41)
            self.assertEqual(rc,3,raw[-300:])
            rows=list(map(json.loads,raw.splitlines()))
            end=rows[-1]
            self.assertEqual(end['store_site_period'],2)
            self.assertEqual(end['numeric_store_pairs']-end['store_pattern_count'],24001)
            starts.append(end['store_pattern_start'])
            mark=next(e['observed_steps'] for e in rows if e['event']=='output')
            self.assertLess(end['store_pattern_previous'],mark)
            self.assertLess(mark,starts[-1])
        self.assertEqual(len(set(starts)),1)
        rc,raw=isolated.capture(src,limit=starts[0]-1,optimize=True,effects_only=True,replay_seed=41)
        before=json.loads(raw.splitlines()[-1])
        self.assertEqual(before['numeric_store_pairs'],24001)
        self.assertNotIn('store_pattern_start',before)

    def test_proxy_reads_after_start(self):
        import json
        source=b"""local function unused()
    return workspace.NeverRead, NumberSequence.new, Font.new, game.NeverRead
end
print("before")
local value=workspace.ClassName
print("after")
return unused"""
        for optimized in (False,True):
            rc,out=isolated.capture(source,effects_only=True,optimize=optimized)
            self.assertEqual(rc,0,out[-550:])
            rows=[json.loads(line) for line in out.splitlines()]
            self.assertEqual(rows[0]["event"],"start")
            self.assertEqual(rows[0]["isolation"],"linux-seccomp-v1")
            reads=[r for r in rows if r["event"]=="read"]
            self.assertEqual(len(reads),1)
            self.assertIn("workspace.ClassName",reads[0]["code"])
            before,after=[r["seq"] for r in rows if r["event"]=="output"]
            self.assertTrue(before<reads[0]["seq"]<after)
            self.assertGreater(reads[0]["observed_steps"],0)

    def test_lightweight_line_mapping(self):
        import json
        # Span multiple compressed line blocks and function frames.
        src=b"local function f(n)\n"+b"n+=1\n"*350+b"return n end\nlocal y=0\nwhile true do\ny=f(y)\nend"
        for level in (False,True):
            trails=[]
            for light in (False,True):
                rc,out=isolated.capture(src,limit=65541,effects_only=light,optimize=level)
                self.assertEqual(rc,3,out[-400:])
                trails.append(json.loads(out.splitlines()[-1])["recent_steps"])
            self.assertEqual(trails[0],trails[1])
            self.assertGreater(max(t["line"] for t in trails[1]),1)
        self.assertEqual(isolated.capture(src,limit=500000001,effects_only=True,optimize=True),(2,b''))

    def test_effects_pass(self):
        import json,time
        for suffix,want in ((b'print(42)',True),(b'loadstring("print(88)")',True),(b'error("late")',False)):
            src=b'local n=0 while n<10000 do n+=1 end '+suffix
            rc,out=isolated.capture(src,limit=5000)
            self.assertEqual(rc,3)
            code,raw=isolated.retry_effects(src,rc,out,time.monotonic()+5)
            rows=list(map(json.loads,raw.splitlines()))
            self.assertEqual(bool(rows[0].get("effects_only")),want)
            self.assertEqual(rows[0]["initial_steps"],5000)
            self.assertGreater(rows[0]["effects_retry"]["steps"],5000)
            self.assertEqual(rows[0]["effects_retry"]["optimization"],1)
            self.assertEqual(rows[0]["optimization"],int(want))
            self.assertEqual(sum(r["event"]=="start" for r in rows),1)
            self.assertEqual(any(r["event"]=="branch_summary" for r in rows),not want)
            self.assertNotIn(b'"code":"print(88)"',raw)
        rc,out=isolated.capture(b'while true do end',limit=50000001)
        self.assertEqual((rc,out),(2,b''))
        rc,out=isolated.capture(b'while true do end',limit=500000001,effects_only=True)
        self.assertEqual((rc,out),(2,b''))
        rc,out=isolated.capture(b'task.defer(coroutine.running(), 42); print(coroutine.yield())',effects_only=True)
        self.assertEqual(rc,0,out[-300:])
        self.assertIn(b'print(42)',out)

    def test_calendar_utc_conversions(self):
        rc,out=isolated.capture(b"""local d=DateTime.fromUnixTimestampMillis(-1.75)
assert(d.UnixTimestampMillis==-1 and d.UnixTimestamp==0)
assert(d:ToIsoDate()=="1969-12-31T23:59:59Z")
assert(d:ToUniversalTime().Millisecond==999)
assert(d:FormatUniversalTime("ss.SSS","en-us")=="59.999")
assert(DateTime.fromUnixTimestampMillis(-1001).UnixTimestamp==-1)
assert(DateTime.fromUnixTimestamp(-1.75).UnixTimestampMillis==-1000)
assert(DateTime.fromUnixTimestamp(-0.25).UnixTimestampMillis==0)
assert(DateTime.fromUnixTimestamp(1.75).UnixTimestampMillis==1000)
local t=DateTime.fromUniversalTime(2024,2,29,-1.2,-2.2,-3.2,-4.2)
assert(t:ToIsoDate()=="2024-02-28T22:57:56Z" and t:ToUniversalTime().Millisecond==996)
assert(DateTime.fromUniversalTime(9999,12,31,23,59,59,999):ToIsoDate()=="9999-12-31T23:59:59Z")""")
        self.assertEqual(rc,0,out[-500:])

    def test_calendar_iso_parser(self):
        rc,out=isolated.capture(b"""local function parse(s)
    local d=DateTime.fromIsoDate("2024-02-29"..s)
    return d and d.UnixTimestampMillis
end
assert(DateTime.fromIsoDate("1970").UnixTimestampMillis==0)
assert(DateTime.fromIsoDate("1970-01").UnixTimestampMillis==0)
assert(DateTime.fromIsoDate("1970-1-1")==nil and DateTime.fromIsoDate("2023-02-29")==nil)
assert(parse("T12")==1709208000000 and parse("T12Z")==1709208000000)
assert(parse("T12:34.5Z")==nil and parse("T1:02:03Z")==nil)
assert(parse("T12:34:56+1:00")==1709206496000 and parse("T12:34:56 +01:00")==1709206496000)
assert(parse("T12:34:56+01:60")==1709202896000 and parse("T12:34:56+14:15")==nil)
assert(parse("T12:34:56-02:30")==1709219096000)
assert(parse("T12:34")==1709210040000 and parse("T12:34Z")==1709210040000)
assert(parse(" 12:34:56Z")==1709210096000)
assert(parse("T12:34:56.1239Z")==1709210096123 and parse("T12:34:56.Z")==1709210096000)
assert(parse("T12:34:56.123+05:45")==1709189396123)
assert(parse("T12:34:56+02")==1709202896000)
assert(parse("T12:34:56-0230")==nil and parse("T12:34:56+25:00")==nil)
assert(parse("T12:34:56Zextra")==1709210096000)
assert(parse("T24:00:00Z")==1709251200000 and parse("T23:59:60Z")==1709251200000)
assert(parse("T12:60:88Z")==1709211688000)
local d=DateTime.fromUniversalTime(2024,2,29,13,4,5,67)
assert(d:FormatUniversalTime("[Monday] [abc","en-us")=="Monday abc")""")
        self.assertEqual(rc,0,out[-500:])

    def test_extracted_methods(self):
        rc,out=isolated.capture(b"""local f=CFrame.new(1,2,3)
local inv=f.Inverse
assert(inv(f).Y==-2 and inv(CFrame.identity).Y==0)
assert(not pcall(inv, {}) and not pcall(inv))
local v=Vector3.new(1,2,3)
assert(v.Dot(v,v)==14 and not pcall(v.Dot,Vector2.zero,v))
local d=DateTime.fromUnixTimestamp(0)
assert(d.ToUniversalTime(d).Year==1970)""")
        self.assertEqual(rc,0,out[-500:])

    def test_float_nonfinite_format(self):
        src=b"""local b=buffer.create(8)
local function make(hi,lo)
 buffer.writeu32(b,4,hi)
 buffer.writeu32(b,0,lo)
 return buffer.readf64(b,0)
end
local ind=make(0xfff80000,0)
local sig=make(0x7ff00000,1)
assert(string.format("%g %#.0f %G",ind,ind,sig)=="-nan(ind) -.nan(ind) NAN(SNAN)")
assert(string.format("%+013.1f",ind)=="    -nan(ind)")
assert(string.format("%#12.0G",math.huge)=="         INF")
assert(string.format("%+.2e",sig)=="+nan(snan)")
assert(string.format("%-.3E",make(0xfff80000,1))=="-NAN")
assert(string.format("%% -nan %s/%* %.2f", "-nan", ind, 1.25)=="% -nan -nan/nan 1.25")
assert(string.format("%#.0f",math.huge)=="i.nf")"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-420:])

    def test_implicit_index_calls(self):
        import json
        src=b"""local r=Random.new(11)
local dst={}
local obj=setmetatable({[4]=77},{
    __index=function(_,k) return k+3 end,
    __newindex=function(_,k,v) dst[k]=v*2 end
})
local key=r:NextInteger(5,5)
local x=obj[key]
if x==8 then print("read") end
obj[8]=r:NextInteger(3,3)
if dst[8]==6 then print("write") end
local present=obj[r:NextInteger(4,4)]
if present==77 then print("direct") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[row['input_expression'] for row in rows if row.get('input_expression')]
            self.assertEqual(len(linked),2,(linked,rows[-1].get('input_history')))
            self.assertIn('NextInteger(5, 5)',linked[0])
            self.assertIn('NextInteger(3, 3)',linked[1])

    def test_retained_input_range(self):
        import json
        src=b"""local t={Random.new(7):NextInteger(4,4)}
local n=0
for i=1,180000 do n+=i end
if t[1]==4 then print(n) end"""
        for retain in (False,True):
            rc,out=isolated.capture(src,optimize=True,effects_only=True,retain_inputs=retain)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(any(r.get('input_expression') for r in rows),retain)
            self.assertEqual('last_input_expiry' in rows[-1],not retain)
        with self.assertRaises(ValueError):
            isolated.capture(src,retain_inputs=True)

    def test_native_multiple_numbers(self):
        import json
        src=b"""local x=Random.new(8):NextInteger(65,65)
local a,b,c=math.modf(x+.5)
if a==65 then print("whole") end
if b==.5 then print("fraction") end
if c==nil then print("padding") end
local _,e=math.frexp(x)
if e==7 then print("power") end
local s=string.char(x,66,67)
local function check(first,second,third,extra)
 if first==65 then print("first") end
 if second==66 then print("second") end
 if third==67 then print("third") end
 if extra==nil then print("missing") end
end
check(string.byte(s,1,-1))
local byte=({string.byte})[1]
local _,last,pad=byte(s,2,3)
if last==67 then print("last") end
if pad==nil then print("nil") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            checks=[r for r in map(json.loads,out.splitlines()) if r["event"]=="condition"]
            self.assertEqual([bool(r.get("inputs")) for r in checks],
                             [True,True,False,True,True,True,True,False,True,False])

    def test_quarter_turns_all_orders(self):
        src=b"""local count=0
local index={X=1,Y=2,Z=3}
for _,order in ipairs(Enum.RotationOrder:GetEnumItems()) do
    local mid=index[string.sub(order.Name,2,2)]
    local last=index[string.sub(order.Name,3,3)]
    for _,sign in ipairs({-1,1}) do
        for _,offset in ipairs({0,1e-5,-1e-5,0.01,-0.01}) do
            local values={.35,-.8,1.15}
            values[mid]=sign*(math.pi/2+offset)
            local f=CFrame.fromEulerAngles(values[1],values[2],values[3],order)
            local angles={f:ToEulerAngles(order)}
            if math.abs(offset)<.001 then
                assert(angles[last]==0)
                assert(math.abs(angles[mid]-sign*math.pi/2)<1e-7)
            else
                assert(math.abs(angles[last])>.01)
            end
            local g=CFrame.fromEulerAngles(angles[1],angles[2],angles[3],order)
            -- Studio rounds the stored sine before Euler extraction.
            if math.abs(offset)<.001 then
                assert(f:FuzzyEq(g,2e-5))
            else
                assert(math.abs(angles[mid])==1.5607954263687134)
                assert(not f:FuzzyEq(g,5e-7))
            end
            count+=1
        end
    end
end
assert(count==60)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-600:])

    def test_engine_probe(self):
        from pathlib import Path
        from unittest.mock import patch
        import sys
        with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
            from tools import compare_engine as probe
        import contextlib,io
        console=io.StringIO()
        with contextlib.redirect_stdout(console):
            probe.observe()
        data=console.getvalue().encode()
        baseline=probe.parse(data)
        # Measured on an empty Studio server. Method and library precision differ.
        self.assertEqual(baseline["vector.angle"][:2],["1.2619149684906006","-1.2619149684906006"])
        self.assertEqual(baseline["vector.library"],["1.2619149612942011","-1.2619149612942011"])
        self.assertEqual(baseline["path.line"],["50","0","0"])
        self.assertEqual(list(map(float,baseline["frame.halfturn"])),[3.1409945487976074,0.24373535519187581,0])
        self.assertEqual(list(map(float,baseline["frame.interpolate"][3:])),[
            0.044604301452636719,-0.44190683960914612,0.89595150947570801,
            0.9949336051940918,-0.061235666275024414,-0.07973518967628479,
            0.090099543333053589,0.89496862888336182,0.43693637847900391])
        self.assertEqual(float(baseline["curve.sample"][2]),-0.065919995307922363)
        self.assertEqual(baseline["random.integer"][2],"-31610482507716")
        self.assertEqual(list(map(float,baseline["random.direction"])),[0.7408255934715271,-0.06749490648508072,0.6682977676391602,0.3616611584010816])
        self.assertEqual(baseline["instance.health"],["100","100","155","80","80","0"])
        self.assertEqual(baseline["instance.constraints"],["1","10","2.25","1","0","2.25","6.75","6.75"])
        self.assertEqual(baseline["methods.keys"],["nil","nil","false","false","false"])
        self.assertEqual(list(map(float,baseline["gui.layout"][2:4])),[85.34741973876953,16.191162109375])
        self.assertEqual(list(map(float,baseline["gui.scaleChain"])),[
            202.20751953125,369.33749389648438,49.996685028076172,97.959365844726562,30.443145751953125,228.79641723632812])
        self.assertEqual(list(map(float,baseline["frame.compose"]))[:3],[-11.999999046325684,29,19])
        sine=-8.742277657347586e-8
        self.assertEqual(list(map(float,baseline["frame.cardinal"])),
                         [sine,sine,sine/2,-sine,sine/2])
        stamped=b"".join(b"12:30:02  "+line+b"  -  Studio\n" for line in data.splitlines())
        self.assertEqual(probe.compare(baseline,probe.parse(stamped)),[])
        for bad in (data+data,data[:100],b"!"*(probe.LIMIT+1),
                    data.replace(b"true,false",b"print(17),false"),
                    data.replace(b"true,false",b"1e999,false")):
            with self.assertRaises(ValueError):
                probe.parse(bad)
        failed=probe.parse(data.replace(b"true,false,8",b"error"))
        self.assertTrue(probe.compare(failed,failed))
        changed=probe.parse(data.replace(b"true,false,8",b"true,false,9"))
        self.assertIn("vector.equality[3]",probe.compare(baseline,changed)[0])
        changed["vector.equality"][2]="-0"
        baseline["vector.equality"][2]="0"
        self.assertIn("signed zero",probe.compare(baseline,changed)[0])

    def test_new_offset_inside_range(self):
        import json
        src=b"""local b=buffer.create(1048577)
local f=({buffer.readu8})[1]
f(b,0) f(b,1048576)
for i=1,4094 do f(b,0) end
f(b,64) f(b,64) f(b,1048575) f(b,0)
while true do end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,limit=100000,effects_only=opt,optimize=opt)
            self.assertEqual(rc,3,out[-400:])
            op=next(x for x in json.loads(out.splitlines()[-1])["recent_builtins"] if x["name"]=="buffer.readu8")
            self.assertEqual((op["distinct_offsets"],op["untracked_offsets"],op["block_new_offsets"]),(3,1,2))
            self.assertTrue(op["last_expansion"]<op["last_new_offset"]<op["last_step"])

    def test_typed_instance_properties(self):
        src=b"""local f=Instance.new("Frame")
f.Size=UDim2.fromOffset(40,50)
local n=0
f.Changed:Connect(function() n+=1 end)
assert(not pcall(function() f.Size=Vector2.one end))
assert(not pcall(function() f.AnchorPoint=Vector3.one end))
assert(not pcall(function() f.SizeConstraint=Enum.Material.Plastic end))
assert(not pcall(function() f.SizeConstraint="wrong" end))
assert(f.Size==UDim2.fromOffset(40,50) and f.AbsoluteSize==Vector2.new(40,50) and n==0)
f.SizeConstraint="RelativeXX"
f.SizeConstraint=Enum.SizeConstraint.RelativeXX
assert(n==1 and f.SizeConstraint==Enum.SizeConstraint.RelativeXX)
local part=Instance.new("Part")
part.Shape="Cylinder"
part.Material="ForceField"
assert(part.Shape==Enum.PartType.Cylinder and part.Material==Enum.Material.ForceField)
assert(part:Clone().Shape==part.Shape)
local l=Instance.new("UIListLayout",f)
l.FillDirection="Horizontal"
assert(l.FillDirection==Enum.FillDirection.Horizontal)
assert(not pcall(function() l.Padding=UDim2.new() end))
assert(l.Padding==UDim.new())
local v=Instance.new("Vector3Value")
assert(not pcall(function() v.Value=Vector2.one end))
assert(v.Value==Vector3.zero)"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-600:])
            self.assertNotIn(b'frame.Size = Vector2',out)

    def test_frame_components(self):
        rc,out=isolated.capture(b"""local f=CFrame.new(.1,.2,.3)*CFrame.Angles(.2,.4,.6)
local x,y,z,r00,r01,r02,r10,r11,r12,r20,r21,r22=f:GetComponents()
assert(x==f.Position.X and x==f.x and y==f.p.y and z==f.z)
assert(r00==f.rightVector.X and r10==f.RightVector.y and r20==f.XVector.Z)
assert(r01==f.UpVector.X and r11==f.upVector.Y and r21==f.upVector.z)
assert(r02==-f.lookVector.x and r12==-f.LookVector.Y and r22==f.ZVector.Z)
assert(CFrame.new(f:components())==f)
assert(f:inverse()==f.Inverse(f))
local toWorld=f.pointToWorldSpace
assert(toWorld(f,Vector3.zero)==f.Position)
assert(f:toObjectSpace(f):FuzzyEq(CFrame.identity))
assert(f:lerp(CFrame.identity,0):FuzzyEq(f))
assert(not pcall(function() return f:INVERSE() end))""")
        self.assertEqual(rc,0,out[-500:])

    def test_unicode(self):
        src="""local a="é"
assert(utf8.nfcnormalize(a)=="é")
assert(utf8.nfdnormalize("é")==a)
assert(utf8.nfcnormalize("한")=="한")
local t={}
for i,j in utf8.graphemes("aé🇰🇷b") do table.insert(t,i..":"..j) end
assert(table.concat(t,",")=="1:1,2:4,5:12,13:13")
assert(not pcall(utf8.nfcnormalize,string.char(255)))"""
        rc,out=isolated.capture(src.encode())
        self.assertEqual(rc,0,out[-430:])

    def test_simulation(self):
        src=b"""local pos=UDim2.fromOffset(10,20)
local t=UDim2.fromOffset(-1,2)
local c=Path2DControlPoint.new(pos,t,pos)
assert(typeof(c)=="Path2DControlPoint" and c.Position==pos and c.LeftTangent==t and c.RightTangent==pos)
assert(Path2DControlPoint.new().Position==UDim2.new())
assert(not pcall(Path2DControlPoint.new,1))
assert(game:IsLoaded())
local orig=debug.getmemorycategory()
debug.profilebegin("sample")
assert(debug.setmemorycategory("physics")==orig)
assert(debug.getmemorycategory()=="physics")
debug.resetmemorycategory()
assert(debug.getmemorycategory()==orig)
debug.profileend()
local p=game:GetService("Players")
local f=Instance.new("Folder",p)
assert(#p:GetPlayers()==1 and p:GetPlayers()[1]==p.LocalPlayer)
local old=tick()
local fired=false
delay(0.1,function() fired=true end)
wait(0.25)
assert(fired and time()>=0.25 and tick()>old and type(os.clock())=="number")
assert(os.execute==nil and os.getenv==nil)
"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-430:])
