import unittest
import isolated

class IsolationTests(unittest.TestCase):
    def ui_trace(self,source,**options):
        import json
        rc,out=isolated.collect(b"""
local screen=Instance.new("ScreenGui",game:GetService("CoreGui"))
local function make(label)
    local b=Instance.new("TextButton",screen)
    b.Text=label
    return b
end
""" + source,"logger-linux",**options)
        rows=[json.loads(line) for line in out.splitlines()]
        offers=[x for x in rows if x['event']=='ui_choices']
        return rows,offers[0].get('ui_paths',[]) if offers else []

    def test_independent_button_paths(self):
        src=b"""
local pressed=false
local a,b=make("One"),make("Two")
a.Activated:Connect(function(input,n)
    assert(not pressed and input.UserInputType==Enum.UserInputType.MouseButton1 and n==1)
    pressed=true
    print("A")
    task.wait(.02)
    screen:Destroy()
end)
b.MouseButton1Click:Once(function(...)
    assert(not pressed and select("#",...)==0)
    pressed=true
    print("B")
    screen:Destroy()
end)
while screen.Parent do task.wait(.1) end
print("after")
"""
        rows,paths=self.ui_trace(src,clean=True)
        self.assertEqual(rows[-1]["event"],"suspended")
        self.assertFalse(any(x["event"]=="output" for x in rows))
        self.assertEqual([x["label"] for x in paths],["One","Two"])
        for path,value in zip(paths,("A","B")):
            self.assertEqual(path["status"],"return")
            self.assertFalse(path["clipped"])
            self.assertEqual([x["code"] for x in path["rows"] if x["event"]=="output"],
                             ['print("'+value+'")','print("after")'])

    def test_button_eligibility(self):
        rows,paths=self.ui_trace(b"""
local a=make("Hidden")
a.Visible=false
a.Activated:Connect(function() error("hidden") end)
local b=make("Gone")
b.Activated:Once(function() error("destroyed") end)
b:Destroy()
local c=make("Detached")
c.Activated:Connect(function() error("detached") end)
c.Parent=nil
local d=make("Inactive")
d.Active=false
d.Activated:Connect(function() error("inactive") end)
local e=make("Unused")
e.Activated:Connect(function() error("disconnected") end):Disconnect()
local active=make("Ready")
active.Activated:Once(function() print("ok") end)
active.Activated:Connect(function() print("also") end)
""")
        self.assertEqual(rows[-1]["event"],"return")
        self.assertEqual([p["label"] for p in paths],["Ready"])
        self.assertEqual(sum(r["event"]=="output" for r in paths[0]["rows"]),2)

    def test_button_wait_and_limits(self):
        rows,paths=self.ui_trace(b"""
local signal=make("Confirm").Activated
local obj,n=signal:Wait()
print(typeof(obj),n)
""")
        self.assertEqual(rows[-1]["event"],"suspended")
        self.assertEqual(paths[0]["status"],"return")
        self.assertIn('print("Instance", 1)',[r["code"] for r in paths[0]["rows"]])
        for value in (0,-1,True,2**31,"1"):
            with self.assertRaises(ValueError):
                isolated.capture(b"",local_source=True,ui_choice=value)
        rows,paths=self.ui_trace(b"""
for i=1,8 do make(tostring(i)).Activated:Connect(function() print(i) end) end
""")
        self.assertEqual(len(paths),6)
        self.assertEqual(next(r["ui_skipped"] for r in rows if r["event"]=="ui_choices"),2)

    def test_button_isolation_and_prefix(self):
        from unittest.mock import patch
        rows,paths=self.ui_trace(b"""
make("Network").Activated:Connect(function()
    assert(io==nil and require==nil)
    game:HttpGet("https://invalid.invalid")
end)
""")
        self.assertEqual(rows[-1]["event"],"return")
        self.assertTrue(any(r["event"]=="blocked" for r in paths[0]["rows"]))
        self.assertTrue(any(r["event"]=="callback_error" for r in paths[0]["rows"]))
        src=b'local gui=Instance.new("ScreenGui",game:GetService("CoreGui"));local b=Instance.new("TextButton",gui);b.Activated:Connect(function() print("no") end)'
        _,base=isolated.collect(src,"logger-linux",buttons=False)
        import json
        choice=next(json.loads(r) for r in base.splitlines() if b'"event":"ui_choices"' in r)["choices"][0]
        changed=isolated.capture(b'print("different");'+src,local_source=True,ui_choice=choice["signal"])
        with patch.object(isolated,"capture",return_value=changed):
            result=isolated.explore_buttons(src,base)
        path=next(json.loads(r) for r in result.splitlines() if b'"event":"ui_choices"' in r)["ui_paths"][0]
        self.assertEqual(path["status"],"mismatch")
        self.assertNotIn("rows",path)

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

    def test_nested_source(self):
        import json
        src=b"""
local f=assert(loadstring([=[
    _G.counter+=1
    local name=...
    local inner=assert(loadstring("local x=...; print(x); return x,nil,12"))
    return inner(name)
]=],"=inner"))
assert(_G.counter==nil)
_G.counter=0
local a,b,c=f('through')
assert(_G.counter==1 and a=='through' and b==nil and c==12)
local empty=assert(loadstring(""))
assert(select("#",empty())==0)
local bad,why=loadstring("return +","=broken")
assert(bad==nil and type(why)=="string" and string.find(why,"broken",1,true))
local ok,msg=pcall(assert(loadstring("error('guest')","=late")))
assert(not ok and string.find(msg,'late',1,true))
local bytecode,reason=loadstring(string.char(27).."Lua")
assert(bytecode==nil and type(reason)=="string")
assert(not pcall(loadstring,nil) and not pcall(loadstring,{}))
local long=assert(loadstring(string.rep(" ",100000).."return 42"))
assert(long()==42)
return a,b,c
"""
        for opts in ({},dict(effects_only=True,optimize=True),dict(effects_only=True,optimize=True,compact=True)):
            rc,out=isolated.capture(src,local_source=True,**opts)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            loads=[x for x in rows if x['event']=='source_load']
            self.assertEqual(len(loads),6)
            self.assertEqual(sum(x['compiled'] for x in loads),5)
            self.assertEqual(len({x['entry_proto']for x in loads if x['compiled']}),5)
            self.assertEqual([x['code']for x in rows if x['event']=='output'],['print("through")'])
            self.assertTrue(rows[0]['local_source'])
            self.assertEqual(rows[-1]['event'],'return')

    def test_nested_source_limits(self):
        import json
        for src,reason in (
                (b'local f=assert(loadstring("while true do end"));coroutine.wrap(f)()','instruction budget'),
                (b'for i=1,129 do pcall(loadstring,"return 0") end','loadstring compile budget'),
                (b'local s=string.rep(" ",9*1024*1024);loadstring(s);loadstring(s)','loadstring compile budget')):
            rc,raw=isolated.capture(src,limit=20000,local_source=True)
            self.assertEqual(rc,3,raw[-500:])
            self.assertEqual(json.loads(raw.splitlines()[-1])['reason'],reason)

    def test_local_source_collection(self):
        import json
        src=b"""local f=assert(loadstring("assert(io==nil and require==nil);print(611)"))
task.defer(f)
local ok=pcall(function()loadstring(game:HttpGet("https://invalid.invalid/"))()end)
assert(not ok)
"""
        for clean in (False,True):
            rc,raw=isolated.collect(src,"logger-linux",clean=clean)
            self.assertEqual(rc,0,raw[-500:])
            rows=list(map(json.loads,raw.splitlines()))
            self.assertEqual([r['operation']for r in rows if r['event']=='blocked'],['HttpGet'])
            self.assertEqual([r['code']for r in rows if r['event']=='output'],['print(611)'])
        from unittest.mock import patch
        with patch.object(isolated,'CLEAN_INITIAL_STEPS',50):
            rc,raw=isolated.collect(b'local t=0;for i=1,200 do t+=i end;loadstring("print(718)")()',"logger-linux",clean=True)
        self.assertEqual(rc,0,raw[-500:])
        rows=list(map(json.loads,raw.splitlines()))
        self.assertTrue(rows[0]['compact'] and rows[0]['local_source'])
        self.assertEqual([r['code']for r in rows if r['event']=='output'],['print(718)'])

    def test_rotation_interpolation_precision(self):
        from pathlib import Path
        src=Path(__file__).with_name("rotation_precision_test.luau").read_bytes()
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-700:])

    def test_client_registry(self):
        from pathlib import Path
        script=Path(__file__).with_name("test_registry_test.luau").read_bytes()
        rc,out=isolated.capture(script,client_startup=True)
        self.assertEqual(rc,0,out[-600:])
        self.assertIn(b'registry ok',out)
        rc,out=isolated.capture(b'local s=game:GetService("TestService") assert(not s.Enabled and not pcall(s.ListTests,s))')
        self.assertEqual(rc,0,out[-600:])

    def test_guest_network_denial_and_player_children(self):
        rc,out=isolated.capture(b"""
local p=game:GetService("Players").LocalPlayer
for _,k in {"PlayerGui","PlayerScripts","Backpack"} do
    local child=p:WaitForChild(k)
    assert(child==p[k] and child.Parent==p and child==p:FindFirstChildOfClass(k))
end
local get=game.HttpGet
assert(type(get)=="function")
assert(not pcall(get,game,"https://invalid.invalid/"))
assert(not pcall(function() game:HttpPost("https://invalid.invalid/","data") end))
""")
        self.assertEqual(rc,0,out[-450:])
        self.assertEqual(out.count(b'"event":"blocked"'),2)
        self.assertIn(b'"operation":"HttpGet"',out)
        self.assertIn(b'"operation":"HttpPost"',out)

    def test_action_events(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("action_events_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_collection_motion(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("collection_motion_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_screen_hits(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("screen_hits_test.luau").read_bytes())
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

    def test_camera_controls(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("camera_controls_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'orbit ok',out)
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

    def test_geometry_queries(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("geometry_queries_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'geometry queries ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_offline_settings(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("offline_settings_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'offline settings ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_display_effects(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("display_effects_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'display effects ok',out)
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

    def test_local_systems(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_systems_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local systems ok',out)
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

    def test_local_callbacks(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_callbacks_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local callbacks ok',out)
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

    def test_typed_results(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("typed_results_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'typed results ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_observed_defaults(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("observed_defaults_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'observed defaults ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_checks(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_checks_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local checks ok',out)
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

    def test_local_remote(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_remote_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'remote callbacks ok',out)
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

    def test_local_services(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_services_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local services ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_text_objects(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("text_objects_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'text objects ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_local_objects(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_objects_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'local objects ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_terrain_grid(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("terrain_grid_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'terrain ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_option_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("option_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'options ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_rig_queries(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("rig_queries_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'rig ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_page_layout(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("page_layout_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'page ok',out)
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

    def test_rigid_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("rigid_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'rigid ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_clip_markers(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("clip_markers_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'markers ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_gui_text(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("gui_text_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_property_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("property_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_studio_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("studio_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_local_text(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_text_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_environment_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("environment_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_editable_resources(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("editable_test.luau").read_bytes())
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

    def test_large_path_length_cache(self):
        src=b"""
local frame=Instance.new("Frame")
frame.Size=UDim2.fromOffset(204419,192338)
frame.Position=UDim2.fromOffset(77726,69690)
local p=Instance.new("Path2D",frame)
local u=UDim2.fromOffset
local pts={}
for i,v in ipairs({{-104993,164946,-45378,-34811,-56877,43961},{-161649,-82491,-50746,-36433,-38803,26373},{58279,193957,-39517,20427,-38264,33229},{-66099,-125557,24093,-41203,-27963,43076},{-140774,-62939,-24408,-33736,19438,-64565},{-82223,89509,38127,-65207,-30900,-45608}}) do
pts[i]=Path2DControlPoint.new(u(v[1],v[2]),u(v[3],v[4]),u(v[5],v[6]))
end
p:SetControlPoints(pts)
assert(p:GetLength()==1361950.625)
for i=1,32 do assert(typeof(p:GetPositionOnCurveArcLength(i/32))=="UDim2") end
p:SetControlPoints({pts[1],pts[2]})
assert(p:GetLength()==304213.625)
frame:Destroy()
"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-430:])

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

    def test_property_coercion_and_lookup(self):
        src=b"""local f=Instance.new("Frame")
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
assert(DateTime.fromUniversalTime(2024,2,29,-1.2,-2.2,-3.2,-4.2):ToUniversalTime().Millisecond==996)"""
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

    def test_camera_import_order(self):
        import json
        src=b"""if game.Name=="unused" then print(CFrame.identity.Position) end
assert(CFrame.identity.LookVector==-Vector3.zAxis)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])
            rows=[json.loads(line) for line in out.splitlines()]
            self.assertEqual(rows[0]["event"],"start")
            self.assertNotIn(b"CFrame.identity.Position",out)
            self.assertIn(b"CFrame.identity.LookVector",out)

    def test_camera_projection_mouse(self):
        src=b"""local c=Instance.new("Camera",workspace)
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
assert(m.Target==nil)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_scene_raycast(self):
        src=b"""local b=Instance.new("Part",workspace)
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
assert(not cast())"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_legacy_globals(self):
        src=b"""assert(Workspace==workspace and Game==game and ypcall==pcall)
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
s:Destroy()
assert(Wait~=wait and Spawn~=spawn and Delay~=delay)
local t=elapsedTime()
assert(type(t)=="number" and ElapsedTime()>=t)
local x=0
Spawn(function() x+=1 end)
Delay(0.1,function() x+=10 end)
Wait(0.2)
assert(x==11 and elapsedTime()-t>=0.19)"""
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

    def test_geometry_values(self):
        src=b"""local N,A=Enum.NormalId,Enum.Axis
local f=Faces.new(N.Back,N.Left,N.Top,N.Front,N.Bottom,N.Right,N.Top)
assert(tostring(f)=="Right, Top, Back, Left, Bottom, Front")
assert(Faces.new("Top",1,{})==Faces.new() and tostring(Axes.new())=="")
assert(Faces.new(N.Left,nil,N.Top)==Faces.new(N.Top,N.Left))
assert(not pcall(Faces.new,A.X) and not pcall(Axes.new,Enum.Material.Plastic))
local x=Axes.new(N.Left)
assert(x.X and x.Left and x.Right and not x.Y and not x.Z)
assert(x==Axes.new(A.X,A.X) and x~=Faces.new(N.Right))
assert(not pcall(function()x.Right=false end) and not pcall(function()return f.right end))
local n,r=Vector3int16.new,Region3int16.new
local a=n(-32768,0,32767)
local v=r(a)
assert(v.Min==a and v.Max==n() and r()==r(n(),n()))
assert(typeof(v.Max)=="Vector3int16" and not rawequal(v,r(a)))
assert(v==r(n(-32768,0,32767),n()) and v~=r(a,a))
assert(not pcall(function()v.Min=n() end) and not pcall(function()return v.Size end))
print(f,x,v)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_variant_curve_keys(self):
        src=b"""local rot,value=RotationCurveKey.new,ValueCurveKey.new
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
print(r,v)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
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

    def test_spatial_binding_names(self):
        src=b"""local function observe(operation)
    local handler
    local ok=xpcall(operation,function()
        handler=debug.info(2,"f")
    end)
    assert(not ok and type(handler)=="function")
    return handler
end
local function check(fn,expected)
    local src,line,name,n,vararg=debug.info(fn,"slna")
    assert(src=="[C]" and line==-1 and name==expected and n==0 and vararg)
end
check(CFrame.new,"new")
check(CFrame.Angles,"Angles")
check(math.floor,"floor")
local cf=CFrame.Angles(0.1,0.2,0.3)
assert(cf.Position==Vector3.zero)
for _,v in ipairs({cf,Ray.new(Vector3.zero,Vector3.one),Region3.new(Vector3.zero,Vector3.one),DateTime.fromUnixTimestamp(0)}) do
    local read=observe(function() return v.NoSuchProperty end)
    local call=observe(function() return v:NoSuchMethod() end)
    assert(read~=call)
    check(read,"")
    check(call,"")
end
local function named() end
assert(debug.info(named,"n")=="named")
assert(debug.info(CFrame.Angles,"n")=="Angles")"""
        for optimized in (False,True):
            rc,raw=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,raw[-600:])

    def test_physical_materials(self):
        import json
        src=b"""local make=PhysicalProperties.new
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
assert(not pcall(make,1,2,3,4))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-500:])
            warnings=[r for r in map(json.loads,out.splitlines()) if r["event"]=="warning"]
            self.assertEqual(len(warnings),6)
            self.assertIn("FrictionWeight value of 200",warnings[3]["code"])

    def test_http_stub_loader(self):
        import json, subprocess, sys, tempfile
        from pathlib import Path
        urls=["https://example.invalid/one","https://example.invalid/two"]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            mapping=root/"map.json"
            mapping.write_text(json.dumps(dict(zip(urls,["one.lua","two.lua"]))))
            (root/"one.lua").write_text('loadstring(game:HttpGetAsync("'+urls[1]+'"))()')
            (root/"two.lua").write_text('assert(io==nil and require==nil) print(729)')
            source=b'loadstring(game:HttpGet("https://example.invalid/one"))()'
            proc=subprocess.run([sys.executable,"-I",str(isolated.ROOT/"isolated.py"),"--stdin",
                                 "--http-stubs",str(mapping)],input=source,capture_output=True,timeout=25)
            self.assertEqual(proc.returncode,0,proc.stderr)
            rows=list(map(json.loads,proc.stdout.splitlines()))
            self.assertEqual(rows[-1]["requested_urls"],urls)
            self.assertEqual([r["code"] for r in rows if r["event"]=="output"],["print(729)"])
            self.assertEqual(sum(r.get("compiled") is True for r in rows),2)
            self.assertNotIn(str(root).encode(),proc.stdout)
            (root/"two.lua").write_bytes(b"x"*(1024*1024+1))
            with self.assertRaises(ValueError):isolated.read_stubs(mapping)

    def test_http_stub_boundaries(self):
        for mapping in ({"file:///etc/passwd":b"x"},{"http://a":b"x"*(1024*1024+1)},
                        {f"https://example.invalid/{i}":b"" for i in range(33)},
                        {f"https://example.invalid/{i}":b"x"*(1024*1024) for i in range(5)}):
            with self.assertRaises(ValueError):isolated.capture(b"",stubs=mapping)
        rc,out=isolated.capture(b'''local url="https://example.invalid/key"
assert(not pcall(game.HttpGet,game,url.."?different"))
assert(not pcall(game.HttpPost,game,url,"body"))
assert(game:HttpGet(url)==string.char(0,10,255))
''',stubs={"https://example.invalid/key":bytes([0,10,255])})
        self.assertEqual(rc,0,out[-500:])

    def test_http_stub_request(self):
        import json
        url="https://example.invalid/test"
        src=b'local r=request({Url="https://example.invalid/test"}) assert(r.Success and r.StatusCode==200 and r.Body=="ok")'
        rc,out=isolated.capture(src,profile={"executor":"executor"},stubs={url:b"ok"})
        self.assertEqual(rc,0,out[-600:])
        rc,out=isolated.capture(src,profile={"executor":"executor"})
        self.assertEqual(rc,1)
        self.assertEqual(json.loads(out.splitlines()[-1])["requested_urls"],[url])
        self.assertIn(b'"event":"blocked"',out)

    def test_executor_sandbox(self):
        plain=b"assert(getgenv==nil and writefile==nil and readfile==nil and request==nil)"
        rc,out=isolated.capture(plain)
        self.assertEqual(rc,0,out[-600:])
        profile={"executor":"executor"}
        rc,out=isolated.capture(b'''assert(getgenv().readfile==readfile)
assert(not pcall(readfile,"/etc/passwd"))
writefile("state","abc")
assert(readfile("state")=="abc")
assert(not pcall(request,{Url="https://example.invalid/"}))
local full=string.rep("A",1024*1024)
writefile("full",full)
assert(readfile("full")==full)
assert(not pcall(writefile,"big",string.rep("A",1024*1024+1)))
''',profile=profile)
        self.assertEqual(rc,0,out[-600:])
        self.assertIn(b'"event":"blocked"',out)
        rc,out=isolated.capture(b'assert(not pcall(readfile,"state"))',profile=profile)
        self.assertEqual(rc,0,out[-600:])

    def test_profile_file(self):
        import json, subprocess, sys, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"profile.json"
            path.write_text('{"PlaceId":42,"PlayerName":"Test"}')
            proc=subprocess.run([sys.executable,"-I",str(isolated.ROOT/"isolated.py"),"--stdin",
                                 "--profile",str(path)],input=b'assert(game.PlaceId==42)',
                                 capture_output=True,timeout=25)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads(proc.stdout.splitlines()[0])["profile"]["PlayerName"],"Test")
            for bad in ('{"PlaceId":1,"PlaceId":2}'," "*4096+"{}","null"):
                path.write_text(bad)
                with self.assertRaises(ValueError):isolated.read_profile(path)

    def test_profile_validation(self):
        for bad in ([], {"PlaceId":True},{"GameId":-1},{"UserId":2**53},{"PlayerName":""},
                    {"PlayerName":"a/b"},{"JobId":"a"*129},{"executor":"other"},{"unknown":1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                isolated.capture(b"",profile=bad)

    def test_profile(self):
        import json
        profile=dict(PlaceId=920587237,GameId=11111111111,PlayerName="Alice",
                     UserId=5000000123,JobId="job-1",executor="plain")
        rc,out=isolated.capture(b'''assert(game.PlaceId==920587237 and game.GameId==11111111111)
local p=game.Players.LocalPlayer
assert(game.JobId=="job-1" and p.Name=="Alice" and p.UserId==5000000123)''',profile=profile)
        self.assertEqual(rc,0,out[-600:])
        self.assertEqual(json.loads(out.splitlines()[0])["profile"],profile)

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

    def test_buffer_environment_contract(self):
        src=b"""local b=buffer.create(15)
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
assert(not pcall(loadstring,"_G.probe=33") and _G.probe==12)
assert(debug.info(print,"n")=="print" and debug.info(warn,"n")=="warn")"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_load53_argument_checks(self):
        src=b"""local called=false
local function reader() called=true end
assert(not pcall(load) and not pcall(load,nil) and not pcall(load,{}))
assert(not pcall(load,reader,{}) and not pcall(load,"",nil,{}))
local f,e=load(reader)
assert(f==nil and type(e)=="string" and not called)"""
        rc,out=isolated.capture(src,binary="logger53-linux")
        self.assertEqual(rc,0,out[-600:])

    def test_isolation_before_source(self):
        import subprocess
        import selectors
        import time
        from unittest.mock import patch

        for binary in ("logger-linux", "logger53-linux"):
            with self.subTest(binary=binary):
                # Hold the input pipe empty until the kernel policy is active.
                with subprocess.Popen(
                    [isolated.ROOT/".build"/binary, "trace", "-", "--json", "--summary", "--limit", "10000"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    close_fds=True, env={}, cwd="/", bufsize=0
                ) as child, selectors.DefaultSelector() as sel:
                    try:
                        sel.register(child.stdout, selectors.EVENT_READ)
                        isolated.await_isolation(sel, child, time.monotonic()+3)
                        lines = isolated.Path(f"/proc/{child.pid}/status").read_text().splitlines()
                        fields = dict(line.split(":",1) for line in lines if ":" in line)
                        self.assertEqual(int(fields["Seccomp"]), 2)
                        self.assertEqual(int(fields["NoNewPrivs"]), 1)
                        self.assertNotIn("0", fields["Uid"].split())
                        for key in ("CapPrm", "CapEff", "CapInh", "CapAmb"):
                            self.assertEqual(int(fields[key],16), 0)
                    finally:
                        if child.poll() is None:
                            child.kill()
                        child.wait(timeout=3)

                with patch.object(isolated, "READY", b"wrong-marker"), patch.object(isolated.os, "write") as send:
                    with self.assertRaisesRegex(RuntimeError, "Isolation unavailable"):
                        isolated.capture(b"return 1", binary=binary)
                    send.assert_not_called()

    def test_workers(self):
        for worker in ('logger-linux','logger53-linux'):
            with self.subTest(worker=worker):
                isolated.verify(worker)
                rc,raw=isolated.capture(b'assert(loadfile==nil and dofile==nil and package==nil); print(12345)',binary=worker)
                self.assertEqual(rc,0)
                self.assertIn(b'print(12345)',raw)
                rc,raw=isolated.capture(b'pcall(loadstring,"return 7")',binary=worker)
                self.assertIn(b'"event":"blocked"',raw)
                self.assertEqual(isolated.summarize(rc,raw)['outcome'],'dynamic_load')
                rc,raw=isolated.capture(b'error("intentional")',binary=worker)
                self.assertEqual(rc,1)
                self.assertIn(b'"event":"error"',raw)
                with self.assertRaises(ValueError):
                    isolated.capture(b' '*(isolated.MAX+1),binary=worker)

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

    def test_error_context(self):
        rc,out=isolated.capture(b'local a=unavailable; a()')
        self.assertEqual(rc,1)
        self.assertIn(b'"nil_reads":["unavailable"]',out)
        rc,out=isolated.capture(b'local function inner() error(nil,0) end inner()',binary='logger53-linux')
        self.assertEqual(rc,1)
        self.assertIn(b'error_frame',out)
        self.assertIn(b'inner',out)

    def test_lua53_coroutine_limit(self):
        rc,out=isolated.capture(b"for i=1,1000 do coroutine.wrap(function() for j=1,500 do end end)() end",limit=20000,binary="logger53-linux")
        self.assertEqual(rc,3)
        self.assertIn(b'"event":"limit"',out)

    def test_results_and_attempts(self):
        import json
        rc,out=isolated.collect('print("한글") return 12, nil, "hi", false'.encode(),"logger53-linux")
        rows=[json.loads(r) for r in out.splitlines()]
        self.assertEqual(rc,0)
        self.assertEqual(rows[-1]['code'],'return 12, nil, "hi", false')
        self.assertEqual(rows[-2]['code'],'print("한글")')
        rc,out=isolated.collect(b'string.dump(function() end);error(nil)',"logger53-linux")
        self.assertEqual(rc,1)
        h=json.loads(out.splitlines()[0])
        self.assertEqual([t['bits'] for t in h['layout_attempts']],[64,32])
        self.assertEqual(h['dump_width'],64)

    def test_result_does_not_call_guest(self):
        src=b"""local t=setmetatable({x=3},{__tostring=function() error("unexpected coercion") end,
          __pairs=function() error("unexpected iteration") end})
debug.sethook(function() error("unexpected callback") end,"c")
return t"""
        rc,raw=isolated.capture(src,binary='logger53-linux')
        self.assertEqual(rc,0,raw[-400:])
        self.assertNotIn(b"unexpected",raw)
        self.assertIn(b"return {",raw)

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

    def test_guest_hooks_cannot_reset_meter(self):
        for body in (b'debug.sethook();while true do end',
                     b'debug.sethook(function() while true do end end,"",5);while true do end',
                     b'while true do debug.sethook(nil) end'):
            rc,raw=isolated.capture(body,binary='logger53-linux',limit=10000)
            self.assertEqual(rc,3)
            self.assertIn(b'instruction limit',raw)
        rc,out=isolated.capture(b'local l=os.setlocale();assert(os.setlocale("invalid")==nil and os.setlocale()==l)',binary='logger53-linux')
        self.assertEqual(rc,0,out[-300:])

    def test_effects_meter_equivalence(self):
        import json
        src=b"""local function spin(i)
    local s=0
    for j=1,i do s+=j end
    return s
end
local co=coroutine.create(function() task.wait(0.01) print(spin(9)) end)
assert(coroutine.resume(co))
assert(coroutine.resume(co))
task.spawn(function() spin(12) end)
local n=0
while true do n+=spin(17) end"""
        for budget in (1,16,100,65535,65536,65537,135001):
            def run(light):
                rc,raw=isolated.capture(src,limit=budget,effects_only=light)
                trace=[json.loads(x) for x in raw.splitlines()]
                self.assertEqual(rc,3,raw[-500:])
                end=trace[-1]
                self.assertEqual(end["observed_steps"],budget)
                self.assertEqual(end["reason"],"instruction budget")
                self.assertEqual(len(end["recent_steps"]),min(budget,16))
                return (end["recent_steps"],end["proto"],end["pc"],
                        [(r['thread'],r['code']) for r in trace if r['event'] in ('output','task_manual')])
            self.assertEqual(run(False),run(True))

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

    def test_ui_methods_and_scaled_path(self):
        src=b"""local a,b=Color3.new(),Color3.new(1,0,0)
local x,y=UDim2.new(),UDim2.fromOffset(3,4)
local m={[a.Lerp]=1,[x.Lerp]=2,[a.ToHex]=3,[a.ToHSV]=4}
assert(m[b.Lerp]==nil and m[y.Lerp]==nil and m[b.ToHex]==nil and m[b.ToHSV]==nil)
assert(not pcall(a.Lerp,x,y,1) and not pcall(y.Lerp,a,b,1))
assert(a:Lerp(b,1)==b and x:Lerp(y,1)==y)
assert(a.ToHex(b)=="ff0000" and a.ToHSV(b)==1 and a:ToHSV()==0)
print(a.Lerp,x.Lerp,a.ToHex,a.ToHSV)
local frame=Instance.new("Frame")
local scale=Instance.new("UIScale",frame)
local p=Instance.new("Path2D",frame)
p:SetControlPoints({Path2DControlPoint.new(x),Path2DControlPoint.new(y)})
assert(math.abs(p:GetLength()-5)<0.001)
scale.Scale=2
assert(p:GetLength()==5)
p:SetControlPoints(p:GetControlPoints())
assert(p:GetLength()==5)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-500:])
            self.assertIn(b"print(Color3.new().Lerp, UDim2.new().Lerp, Color3.new().ToHex, Color3.new().ToHSV)",out)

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

    def test_compact_direct_counts(self):
        import json
        src=b"""local b=buffer.create(128)
-- Indirect lookup keeps a direct CALL instead of the compiler's FASTCALL.
local ops={buffer.readu8,buffer.writeu8}
local read, write=ops[1],ops[2]
local function args(i) return b,i end
local f=string.byte
local i=0
while true do
    write(b,i,f("x"))
    assert(read(args(i))==120)
    i=(i+1)%128
end"""
        for n in (65535,65536,65537,220003):
            def observe(compact):
                rc,raw=isolated.capture(src,limit=n,optimize=True,effects_only=True,compact=compact)
                self.assertEqual(rc,3,raw[-500:])
                tail=json.loads(raw.splitlines()[-1])
                self.assertEqual(tail['observed_steps'],n)
                calls=tail['recent_builtins']
                self.assertTrue(any(r.get('distinct_offsets')==128 and r['range_calls']>128 for r in calls))
                return calls
            self.assertEqual(observe(True),observe(False))

    def test_numeric_store_suffix(self):
        import json
        for expr,period in [(b'i%3',3),(b'i',0),(b'1',1),(b'i%2048',2048),(b'i%2049',0)]:
            src=b'local t={0};local i=0;while true do i+=1;t[1]='+expr+b' end'
            rc,out=isolated.capture(src,limit=150000,effects_only=True,optimize=True)
            self.assertEqual(rc,3,out[-500:])
            tail=json.loads(out.splitlines()[-1])
            self.assertGreater(tail['numeric_store_pairs'],16384)
            self.assertEqual(tail['numeric_store_period'],period)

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

    def test_store_pattern_distinguishes_drift(self):
        import json
        src=b"""local t={0,0,0,0}
local i=0
while true do
    i+=1
    t[1]=9
    t[2]=i*2
    t[3]=-i
    t[4]=i%7
end"""
        for n in (8000,150000,150013):
            rc,out=isolated.capture(src,limit=n,effects_only=True,optimize=True)
            self.assertEqual(rc,3,out[-500:])
            tail=json.loads(out.splitlines()[-1])
            if n==8000:
                self.assertNotIn("store_site_period",tail)
                continue
            self.assertEqual(tail["numeric_store_period"],0)
            self.assertEqual(tail["store_site_period"],4)
            self.assertEqual(tail["store_fixed_slots"],1)
            self.assertEqual(tail["store_linear_slots"],2)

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

    def test_direct_integer_buffer_progress(self):
        import json
        src=b"""local b=buffer.create(8)
local function write(fn,...) fn(...) end
local f=buffer.writei32
write(f,b,1,-1)
write(f,b,1,-1)
write(f,b,1,0)
write(f,b,4,0)
write(buffer.writeu8,b,7,256)
write(buffer.writeu8,b,7,123)
local ok=pcall(write,f,b,1)
assert(not ok)
while true do end"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,limit=5000,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,3,out[-500:])
            stats=[x for x in json.loads(out.splitlines()[-1])['recent_builtins'] if 'compared_writes' in x]
            self.assertEqual(sorted((x['compared_writes'],x['changed_writes']) for x in stats),[(2,1),(4,2)])
            self.assertTrue(all(0<x['last_changed_write']<=x['last_step'] for x in stats))

    def test_clean_early_handoff(self):
        import json
        from unittest.mock import patch
        src=b'local n=0 for i=1,10000 do n+=i end print(n)'
        with patch.object(isolated,"CLEAN_INITIAL_STEPS",1000):
            rc,out=isolated.collect(src,"logger-linux",clean=True,replay_seed=135)
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(rc,0,out[-300:])
            self.assertTrue(rows[0]["compact"])
            self.assertEqual(rows[0]["initial_steps"],1000)
            self.assertEqual(rows[0]["replay_seed"],135)
            self.assertEqual([x["code"] for x in rows if x["event"]=="output"],["print(50005000)"])
            for text,clean in [(src,False),(b"print(1)",True)]:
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

    def test_clean_last_attempt_on_compact_cpu_limit(self):
        import json,time
        from unittest.mock import patch
        seed=712
        src=b'print(1) while true do end'
        opts=dict(compact=True,effects_only=True,optimize=True,replay_seed=seed)
        rc,first=isolated.capture(src,limit=1000,replay_seed=seed)
        alt,raw=isolated.capture(src,limit=2000,**opts)
        header,sep,last=raw.rstrip().rpartition(b'\n')
        limit=json.loads(last)
        limit['reason']='CPU budget'
        limited=alt,header+sep+json.dumps(limit).encode()+b'\n'
        final=isolated.capture(b'print(1) loadstring("return 7")()',limit=2000,**opts)
        deadline=time.monotonic()+25
        with patch.object(isolated,'capture',side_effect=[limited,final]) as cap:
            code,out=isolated.clean_retry(src,rc,first,deadline)
            self.assertEqual(cap.call_count,2)
            for call in cap.call_args_list:
                self.assertTrue(call.kwargs['compact'])
                self.assertEqual(call.kwargs['deadline_cap'],deadline)
                self.assertEqual(call.kwargs['replay_seed'],seed)
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual(code,1)
        self.assertEqual(rows[0]['prior_compact_retry']['reason'],'CPU budget')
        self.assertEqual(rows[0]['compact_retry']['status'],'error')
        self.assertEqual(sum(r['event']=='output' for r in rows),1)
        self.assertEqual(sum(r['event']=='blocked' for r in rows),1)
        with patch.object(isolated,'capture',side_effect=[limited,limited]) as cap:
            code,out=isolated.clean_retry(src,rc,first,deadline)
            self.assertEqual(code,3)
            self.assertEqual(cap.call_count,2)
            self.assertNotIn('compact',json.loads(out.splitlines()[0]))
        with patch.object(isolated,'capture',return_value=limited) as cap, patch.object(isolated,'retry_effects',return_value=(rc,first)) as effects:
            isolated.clean_retry(src,rc,first,time.monotonic()+4)
            self.assertEqual(cap.call_count,1)
            effects.assert_called_once()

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

    def test_optimized_metering(self):
        import json
        src=b"""assert(io==nil and require==nil and os.execute==nil and debug.sethook==nil)
local function run()
    print(math.floor(42.1))
    pcall(loadstring,"print(1234)")
    while true do end
end
coroutine.wrap(run)()"""
        for opt in (0,1):
            for budget in (65535,65536,65537):
                rc,out=isolated.capture(src,limit=budget,effects_only=True,optimize=opt)
                rows=list(map(json.loads,out.splitlines()))
                self.assertEqual(rc,3,out[-400:])
                self.assertEqual(rows[0]['optimization'],opt)
                self.assertEqual(rows[-1]['observed_steps'],budget)
                self.assertEqual(rows[-1]['reason'],'instruction budget')
                self.assertEqual(sum(x['event']=='blocked' for x in rows),1)
                self.assertEqual([x['code'] for x in rows if x['event']=='output'],['print(42)'])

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

    def test_cpu_checkpoint_retry(self):
        import json, time
        src=b"local i=0 while i<10000 do i+=1 end return i"
        rc,out=isolated.capture(src,limit=5000,replay_seed=52)
        self.assertEqual(rc,3)
        # Simulate a soft CPU checkpoint without depending on machine speed.
        rows=out.splitlines()
        tail=json.loads(rows[-1])
        tail["reason"]="CPU budget"
        cpu=b"\n".join(rows[:-1]+[json.dumps(tail).encode()])+b"\n"
        alt,trace=isolated.retry_effects(src,rc,cpu,time.monotonic()+5)
        self.assertEqual(alt,0)
        first=json.loads(trace.splitlines()[0])
        self.assertEqual(first["initial_steps"],5000)
        self.assertEqual(first["replay_seed"],52)
        self.assertTrue(first["effects_only"])
        sealed=rows[0]+b'\n{"event":"blocked"}\n'+cpu.partition(b"\n")[2]
        self.assertEqual(isolated.retry_effects(src,rc,sealed,time.monotonic()+5),(rc,sealed))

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

    def test_binary_layouts(self):
        import json
        for size,word in ((8,8),(4,4),(8,4)):
            src=b"""local s,l=string.packsize("T"),string.packsize("L")
assert(s==%d and l==%d)
assert(string.dump(function() end,true):byte(14)==s)
assert(string.packsize("jJd")==24 and string.packsize("Ll")==2*l)
local data=string.pack("<lLTs",-32,127,512,"ok")
assert(#data==2*l+2*s+2)
local a,b,c,d,e=string.unpack("<lLTs",data)
assert(a==-32 and b==127 and c==512 and d=="ok" and e==#data+1)
assert(#string.pack("s2","ab")==4)
print("complete")"""%(size,word)
            rc,out=isolated.collect(src,"logger53-linux")
            self.assertEqual(rc,0,out[-500:])
            header=json.loads(out.splitlines()[0])
            self.assertEqual((header["dump_width"],header["long_width"]),(size*8,word*8))
            self.assertEqual(out.count(b'"event":"output"'),1)
            self.assertNotIn(b'"event":"raised"',out)
        rc,out=isolated.collect(b'assert(string.packsize("l")==4);assert(string.packsize("T")==4)',"logger53-linux")
        self.assertEqual(rc,0,out[-500:])
        self.assertEqual(len(json.loads(out.splitlines()[0])["layout_attempts"]),3)
        rc,out=isolated.collect(b'string.pack("s4","ok");error(nil)',"logger53-linux")
        self.assertEqual(rc,1)
        self.assertNotIn(b'layout_attempts',out)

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

    def test_dump_layout(self):
        for width in (4,8):
            src=b"local s=string.dump(function() return '"+b'a'*280+b"' end,true);assert(s:byte(14)=="+str(width).encode()+b");print(42)"
            rc,out=isolated.collect(src,'logger53-linux')
            self.assertEqual(rc,0,out[-512:])
            self.assertIn(str(width*8).encode()+b'-bit dump',out)
            self.assertEqual(out.count(b'"event":"output"'),1)
            self.assertNotIn(b'"event":"error"',out)
        rc,out=isolated.collect(b"string.dump(function() end); load('print(123)');error(1)",'logger53-linux')
        self.assertIn(b'64-bit dump',out)
        self.assertIn(b'"event":"blocked"',out)
        self.assertNotIn(b'"event":"output"',out)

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

    def test_calendar_iso_fields_and_zone_limits(self):
        rc,out=isolated.capture(b"""local function zone(s)
    local d=DateTime.fromIsoDate("1970-01-01T00:00:00"..s)
    return d and d.UnixTimestampMillis
end
assert(zone("-12")==43200000 and zone("-12:01")==nil)
assert(zone("+14")==-50400000 and zone("+14:01")==nil)
assert(zone("-11:60")==43200000 and zone("+13:60")==-50400000)
assert(zone("+00:120")==-7200000 and zone("+00:99")==-5940000)
assert(zone("+1:02:03")==-3723000 and zone("+1.5")==-3900000)
assert(zone("+0010")==-36000000 and zone("+010")==-36000000)
assert(zone("Z+02")==-7200000 and zone(" UTC")==0 and zone("+01 ")==-3600000)
assert(zone("+")==nil and zone("-")==0 and zone("+:30")==nil)
assert(zone("+01Z")==nil and zone("!")==nil)
assert(zone("+"..string.rep("9",100))==nil)
local function parse(s)
    local d=DateTime.fromIsoDate(s)
    return d and d.UnixTimestampMillis
end
assert(parse(" 1970-01-01")==0 and parse("1970/01/02")==86400000)
assert(parse("1970-01-01T12/34/56")==45296000 and parse("1970-01-01T12x34y56")==45296000)
assert(parse("1970-01-01T12+01")==43260000 and parse("1970-01-01T12:34+01")==45241000)
assert(parse("1970-01-01T12::34")==nil and parse("1970-01-01T12:34:5")==nil)
assert(parse("1970-01-01T12:34:56abc+02")==38096000)""")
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

    def test_float_curve_edits(self):
        rc,out=isolated.capture(b"""local c=Instance.new("FloatCurve")
local function indices(t,lo,hi)
    local v=c:GetKeyIndicesAtTime(t)
    assert(#v==2 and v[1]==lo and v[2]==hi)
end
indices(0,0,0)
local a=FloatCurveKey.new(1,3)
assert(a.Interpolation==Enum.KeyInterpolationMode.Cubic)
a.RightTangent=4
a.Interpolation=Enum.KeyInterpolationMode.Linear
assert(a.RightTangent==nil)
local b=FloatCurveKey.new(3,7)
assert(c:SetKeys({b,a,FloatCurveKey.new(1,42)})==2)
assert(c:GetValueAtTime(2)==5)
indices(0,1,2)
indices(1,1,2)
indices(2,1,2)
indices(3,1,2)
indices(9,1,2)
local result=c.InsertKey(c,FloatCurveKey.new(2,6))
assert(result[1] and result[2]==1 and c.Length==3)
result=c:InsertKey(FloatCurveKey.new(2,8))
assert(not result[1] and result[2]==1 and c.Length==3)
local keys=c:GetKeys()
local k=keys[2]
keys[2]=a
k.Value=9
assert(c:GetValueAtTime(2)==8)
local copy=c:Clone()
assert(c:RemoveKeyAtIndex(2)==1 and c.Length==2 and copy.Length==3)
assert(c:RemoveKeyAtIndex(1,2)==2 and #c:GetKeys()==0)
assert(not pcall(c.InsertKey,c,{}))""")
        self.assertEqual(rc,0,out[-500:])
        self.assertEqual(out.count(b':GetKeys()'),2)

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

    def test_float_curve(self):
        rc,out=isolated.capture(b"""local c=Instance.new("FloatCurve")
local m=Enum.KeyInterpolationMode
local a=FloatCurveKey.new(0,0,m.Cubic)
local b=FloatCurveKey.new(2,2,m.Linear)
local d=FloatCurveKey.new(4,6,m.Constant)
a.RightTangent=2
b.LeftTangent=0
assert(c:GetValueAtTime(3)==nil)
assert(c.SetKeys(c,{a,b,d})==3 and c.Length==3)
a.Value=10
assert(c:GetValueAtTime(1)==1.5 and c:GetValueAtTime(3)==4)
assert(c:Clone():GetValueAtTime(1)==1.5)
assert(c:GetKeyAtIndex(1).Interpolation==m.Cubic)
assert(not pcall(function() c:SetKeys({a,1}) end) and c.Length==3)""")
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

    def test_vector_library_trace(self):
        src=b"""local a=Vector3.new(1,2,3)
local v=vector.normalize(a)
local part=Instance.new("Part")
part.Position=v
assert(CFrame.new(v).Position==v)
assert(not pcall(function() vector.dot=nil end))
assert(not pcall(vector.normalize,{}))
print(vector.cross(v,Vector3.zAxis))"""
        for mode in (False,True):
            rc,out=isolated.capture(src,optimize=mode,effects_only=mode)
            self.assertEqual(rc,0,out[-550:])
            self.assertNotIn(b"local vector =",out)
            self.assertIn(b"part.Position = vector.normalize(vec)",out)
            self.assertIn(b"print(vector.cross(vector.normalize(vec)",out)

    def test_length_input_provenance(self):
        import json
        src=b"""local payload=workspace.UnknownField
local function size(v) return #v end
assert(not pcall(size,payload))
assert(not pcall(size,false))
assert(not pcall(error,"attempt to get length of a userdata value"))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt,infer_members=True)
            self.assertEqual(rc,0,out[-500:])
            events=list(map(json.loads,out.splitlines()))
            read=next(r for r in events if r["event"]=="read" and "UnknownField" in r["code"])
            errors=[r for r in events if r["event"]=="protected_error"]
            self.assertEqual(len(errors),3)
            self.assertEqual(errors[0].get("failed_operation"),"length")
            self.assertEqual(errors[0].get("inputs"),[read["seq"]])
            self.assertFalse(any("failed_operation" in r for r in errors[1:]))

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

    def test_detached_gui_coordinates(self):
        rc,out=isolated.capture(b"""local root=Instance.new("Frame")
root.Size=UDim2.fromOffset(381,237)
root.Position=UDim2.fromOffset(-32,55)
root.Rotation=15
local pane=Instance.new("Frame",root)
pane.Size=UDim2.new(.55,17,.72,-14)
pane.Position=UDim2.new(.3,7,.42,15)
pane.AnchorPoint=Vector2.new(.5,.25)
local leaf=Instance.new("Frame",pane)
leaf.Size=UDim2.new(.37,-3,.61,5)
leaf.Position=UDim2.new(.12,20,.89,-21)
leaf.AnchorPoint=Vector2.new(.15,.75)
assert(leaf.AbsolutePosition==Vector2.new(43.087471008300781,118.37677764892578))
Instance.new("UIScale",root).Scale=1.125
Instance.new("UIScale",pane).Scale=.63
pane.Rotation=-32.5
leaf.Rotation=73.25
assert(leaf.AbsoluteRotation==40.75)
assert(leaf.AbsolutePosition==Vector2.new(90.91900634765625,144.31216430664062))""")
        self.assertEqual(rc,0,out[-400:])

    def test_rotation_blend_rounding(self):
        src=b"""local a=CFrame.Angles(-7*.729,7*.234,-2.31)
local b=CFrame.Angles(7*.29,-1.05,7*-.149)
local v=a:Lerp(b,.5)
assert(v.RightVector==Vector3.new(-.31389200687408447,-.43740665912628174,-.84270226955413818))
assert(v.UpVector==Vector3.new(.92732095718383789,.049308419227600098,-.37100464105606079))"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-550:])

    def test_bezier_path_bounds_rounding(self):
        src=b"""local f=Instance.new("Frame")
f.Size=UDim2.fromOffset(128,128)
local p=Instance.new("Path2D",f)
p.Thickness=0
local function v(x) return UDim2.fromScale(x/128,0) end
local P=Path2DControlPoint.new
p:SetControlPoints({P(v(-51.5625),v(0),v(50.6875)),P(v(-34.625))})
local r=p:GetBoundingRect()
assert(r.Min.X==-51.5625 and r.Max.X==-21.134990692138672)
p:SetControlPoints({P(v(0),v(0),v(1)),P(v(0),v(-23),v(0))})
r=p:GetBoundingRect()
assert(r.Min.X==-10.003596305847168 and r.Max.X==0.03060242347419262)
p:SetControlPoints({P(v(0),v(0),UDim2.fromOffset(1,1)),P(v(0),v(1),v(0))})
r=p:GetBoundingRect()
assert(r.Max.X==0 and r.Max.Y==0.44444438815116882)
f:Destroy()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-550:])

    def test_scaled_anchor_rounding(self):
        src=b"""local root=Instance.new("ScreenGui")
local parent=Instance.new("Frame",root)
parent.Size=UDim2.fromOffset(820,640)
Instance.new("UIScale",parent).Scale=.826
local f=Instance.new("Frame",parent)
Instance.new("UIScale",f).Scale=1.522
f.Position=UDim2.new(.1357,220,.385,-528)
f.AnchorPoint=Vector2.new(.275,.45)
f.Size=UDim2.new(.32,-318,.415,378)
assert(f.AbsoluteSize==Vector2.new(-69.898765563964844,809.11578369140625))
assert(f.AbsolutePosition==Vector2.new(292.85446166992188,-596.7037353515625))
root:Destroy()"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-550:])

    def test_gui_inherited_precision(self):
        src=b"""local root=Instance.new("Frame")
local child=Instance.new("TextLabel",root)
local leaf=Instance.new("ImageLabel",child)
root.Parent=Instance.new("ScreenGui")
root.Rotation=64
child.Rotation=-64
leaf.Rotation=0.0000001
assert(leaf.AbsoluteRotation==leaf.Rotation)
leaf.BackgroundTransparency=0.123456789
assert(leaf.BackgroundTransparency==Vector3.new(0.123456789,0,0).X)
assert(leaf:Clone().Rotation==leaf.Rotation)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-550:])
            self.assertIn(b"BackgroundTransparency = 0.123456789",out)

    def test_closed_path_arc_join(self):
        src=b"""local f=Instance.new("Frame")
f.Size=UDim2.fromOffset(320,180)
local path=Instance.new("Path2D",f)
path.Closed=true
for _,x in ipairs({4,6,9,11}) do
    local pt,d=Path2DControlPoint.new,UDim2.fromOffset
    path:SetControlPoints({pt(d(0,0)),pt(d(x,4)),pt(d(30,140))})
    local wrap=x==6 or x==9
    assert(path:GetTangentOnCurveArcLength(1)==(wrap and Vector2.new(x,4) or Vector2.new(-30,-140)))
    assert(path:GetTangentOnCurve(1)==Vector2.new(-30,-140))
end
f:Destroy()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])

    def test_rotation_between_and_size_precision(self):
        src=b"""local x,y=Vector3.xAxis,Vector3.yAxis
local quarter=CFrame.fromRotationBetweenVectors(x,y)
assert(quarter.RightVector.Y==1.0000001192092896)
assert(quarter.RightVector.X==-1.1920928955078125e-07)
assert(CFrame.fromRotationBetweenVectors(x,-x).ZVector==Vector3.zAxis)
local a=UDim2.new(-.3990273361514469,-8,.9770499646976254,-118)
local b=UDim2.new(.7472608223791253,2,-.28540735397871475,-72)
local c=a:Lerp(b,.8782174114658032)
assert(c.X.Scale==.60766279697418213 and c.Y.Scale==-.13166213035583496)"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])

    def test_ray_and_region_boundaries(self):
        src=b"""local v=Vector3.new
local r=Ray.new(v(1,2,3),v(4,5,6))
assert(tostring(r)=="{1, 2, 3}, {4, 5, 6}")
local z=Ray.new().Unit.Direction.X
assert(z~=z)
assert(Ray.new(v(),v(.003162293,0,0)):ClosestPoint(v(1,0,0)).X==0)
assert(Ray.new(v(),v(.003162294,0,0)):ClosestPoint(v(1,0,0)).X==1)
assert(Ray.new(v(),v(1e-16,0,0)).Unit.Direction.X==1)
assert(Region3.new(v(1,2,3)).Size==v(-1,-2,-3))
local b=Region3.new(v(1,0,0),v(2,0,0)):ExpandToGrid(.3)
assert(b.CFrame.Position.X==1.5000001192092896)
assert(tostring(CFrame.new(.1,0,0)):sub(1,11)=="0.100000001")"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-380:])

    def test_look_reference_axes(self):
        src=b"""local p=Vector3.zero
local d=Vector3.new(0,.999,.04471018)
assert(CFrame.new(p,d).UpVector.X>.99)
assert(CFrame.lookAt(p,d).RightVector.X<-.99)
local parallel=Vector3.new(1,2,3)
local r=CFrame.lookAlong(p,parallel,parallel)
assert(r.RightVector.X==0 and r.RightVector.Y==.8320502638816833)
local q=CFrame.lookAlong(p,Vector3.yAxis,p)
assert(q.RightVector.X~=q.RightVector.X and q.LookVector==Vector3.yAxis)
assert(CFrame.lookAt(p,Vector3.new(0,1,4e-7)).RightVector.Z<-.99)
assert(CFrame.lookAt(p,Vector3.new(0,1,5e-7)).RightVector.X<-.99)"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-350:])

    def test_direction_precision(self):
        src=b"""local a=Vector3.new(.35791611671447754,.803083598613739,.9543275237083435)
local b=Vector3.new(.107083760201931,.7856808304786682,.6612274050712585)
assert(a:Angle(b)==.24316205084323883)
local old=CFrame.new(a,a+b)
local modern=CFrame.lookAt(a,a+b)
assert(old.RightVector.Y==-7.4505805969238281e-09)
assert(old.UpVector.X==-.12165282666683197)
assert(modern.UpVector.X==-.12165281921625137)"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])

    def test_pixel_curve_derivative_rounding(self):
        src=b"""local f=Instance.new("Frame")
f.Size=UDim2.fromOffset(123,102)
local p=Instance.new("Path2D",f)
local d=UDim2.new
local pt=Path2DControlPoint.new
p:SetControlPoints({pt(d(.125,-6,0,6),d(),d(0,2,-.0625,4)),pt(d(.5,-1,.5,-7),d(0,3,0,-8),d())})
local v=p:GetTangentOnCurve(6/7)
assert(v==Vector2.new(31.806125640869141,41.272968292236328))
f:Destroy()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])

    def test_packed_value_transfers(self):
        import json
        src=b"""local r=Random.new(11)
local x=r:NextInteger(5,5)
local t=table.pack(nil,x,7)
local y,z=table.unpack(t,2,3)
if y==5 then print("tracked") end
if z==7 then print("constant") end
local k=table.pack(r:NextInteger(2,2))
local n=table.unpack(k)
if n==2 then print("first") end
rawset(k,1,2)
if k[1]==2 then print("removed") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('NextInteger(5, 5)',linked[0]['input_expression'])
            self.assertIn('NextInteger(2, 2)',linked[1]['input_expression'])

    def test_raw_slot_transfers(self):
        import json
        src=b"""local r=Random.new(9)
local t={}
local n=r:NextInteger(5,5)
t.keep=n
rawset(t,"x",n)
local x=rawget(t,"x")
if x==5 then print("raw") end
rawset(t,"x",5)
if t.x==5 then print("replaced") end
if t.keep==5 then print("kept") end
local function via(set,get,v)
    set(t,2,v)
    return get(t,2)
end
if via(rawset,rawget,n)==5 then print("alias") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            tests=[r for r in rows if r['event']=='condition']
            # Effects-only mode omits conditions with no external dependency.
            expected=[True,True,True] if opt else [True,False,True,True]
            self.assertEqual([bool(r.get('inputs')) for r in tests],expected,opt)
            self.assertEqual([r['code'] for r in rows if r['event']=='output'],
                             ['print("raw")','print("replaced")','print("kept")','print("alias")'])
            self.assertEqual(rows[-1]["transfers"]["loads"],3)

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

    def test_string_unpack_field_sources(self):
        import json
        src=br"""local r=Random.new(5)
local a=r:NextInteger(65,65)
local b=r:NextInteger(66,66)
local c=r:NextInteger(67,67)
local t={string.pack("<BxI2c2",a,b,string.char(c,0))}
local x,y,z,after,pad=string.unpack("<BxI2c2",t[1])
if x==65 then print("one") end
if y==66 then print("two") end
if z=="C\0" then print("three") end
if after==7 then print("end") end
if pad==nil then print("pad") end
local m=string.pack("s1Bx",string.char(b),a)
local str,num,cursor=string.unpack("s1Bx",m)
if str=="B" then print("text") end
if num==65 then print("num") end
if cursor==5 then print("length") end
local p,q=string.unpack("BB",m)
if p==1 then print("prefix") end
if q==66 then print("payload") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            a,b,c=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            self.assertEqual([r.get("inputs") for r in checks],
                [[a],[b],[c],None,None,[b],[a],[b],[a,b],[a,b]])

    def test_move_unpack_range_dependencies(self):
        import json
        src=b"""local r=Random.new(23)
local a=r:NextInteger(2,2)
local b=r:NextInteger(3,3)
local t={10,r:NextInteger(20,20),30,40}
local dst={}
table.move(t,a,b,1,dst)
if dst[1]==20 then print("moved") end
if dst[2]==30 then print("selected") end
local x,y,z=table.unpack(t,a,b)
if x==20 then print("first") end
if y==30 then print("next") end
if z==nil then print("pad") end
local _,v=table.unpack(t,nil,nil)
if v==20 then print("optional") end
local u=table.unpack(t,2.7,3.5)
if u==20 then print("fraction") end
local plain={10,20,30}
local w=table.unpack(plain,a,a)
if w==20 then print("plain") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            a,b,v=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            self.assertEqual([r.get("inputs") for r in checks],
                [[a,b,v],[a,b],[a,b,v],[a,b],None,[v],[v],[a]])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],
                [True,True,True,True,False,False,False,True])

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

    def test_packed_string_inputs(self):
        import json
        src=b"""local r=Random.new(11)
local v=r:NextInteger(5,5)
local t={data=string.pack("<I4",v)}
local raw=t.data
local x=string.unpack("<I4",raw)
if x==5 then print("unpacked") end
if #raw==4 then print("length") end
local other=string.pack("<I4",5)
if #other==4 then print("constant") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('string.unpack',linked[0]['input_expression'])
            self.assertIn('string.pack',linked[1]['input_expression'])
            self.assertEqual(linked[0]['inputs'],linked[1]['inputs'])

    def test_buffer_write_selection_and_rollback(self):
        import json
        src=b"""local rng=Random.new(7)
local i=rng:NextInteger(1,1)
local n=rng:NextInteger(2,2)
local v=rng:NextInteger(65,65)
local b=buffer.create(8)
buffer.writeu8(b,i,v)
if buffer.readu8(b,1)==65 then print("both") end
buffer.writeu16(b,i,123)
if buffer.readu16(b,1)==123 then print("address") end
buffer.fill(b,i,v,n)
if buffer.readu8(b,2)==65 then print("fill") end
buffer.copy(b,n,b,i,n)
if buffer.readu8(b,3)==65 then print("overlap") end
buffer.copy(b,i,buffer.fromstring("abc"),0,n)
if buffer.readu8(b,1)==97 then print("copy") end
buffer.writestring(b,i,"abc",n)
if buffer.readu8(b,2)==98 then print("string") end
if buffer.readu8(b,4)==0 then print("outside") end
buffer.writeu32(b,0,0)
if buffer.readu8(b,1)==0 then print("clear") end
buffer.writeu8(b,6,v)
pcall(function() buffer.writeu16(b,7,4) end)
if buffer.readu8(b,6)==65 then print("intact") end
pcall(function() buffer.copy(b,7,b,0,4) end)
pcall(function() buffer.fill(b,0,3,-1) end)
pcall(function() buffer.writestring(b,6,"a",2) end)
if buffer.readu8(b,6)==65 then print("intact again") end
buffer.fill(b,"0",0,3.5)
if buffer.readu8(b,6)==65 then print("separate") end
buffer.writeu8(b,6.9,0)
if buffer.readu8(b,6)==0 then print("overwritten") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            i,n,v=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            self.assertEqual([r.get("inputs") for r in checks],
                [[i,v],[i],[i,n,v],[i,n,v],[i,n],[i,n],None,None,[v],[v],[v],None])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],[True]*6+[False]*6)

    def test_path_edit_copy_and_conversion(self):
        src=b"""local f=Instance.new("Frame")
f.Size=UDim2.fromOffset(200,100)
local p=Instance.new("Path2D",f)
local function pt(n)return Path2DControlPoint.new(UDim2.fromOffset(n,0)) end
p:SetControlPoints({pt(4),pt(17)})
assert(p:GetLength()==13 and p:GetControlPoint(1.5)==pt(17))
local a=p:GetControlPoints()[1]
local alias=a
a.Position=UDim2.fromOffset(10,0)
assert(alias.Position.X.Offset==10 and p:GetControlPoint(true)==pt(4))
p:UpdateControlPoint(1,a)
a.LeftTangent=UDim2.fromOffset(20,0)
assert(p:GetControlPoint(1)==pt(10) and p:GetLength()==7)
assert(not pcall(p.RemoveControlPoint,p,3))
assert(not pcall(p.SetControlPoints,p,{a=pt(2)}))
assert(#p:GetControlPoints()==2)
assert(not pcall(p.SetControlPoints,p,{pt(7),3}))
assert(#p:GetControlPoints()==1 and p:GetLength()==7)
assert(not pcall(p.SetControlPoints,p,table.create(101,pt(1))))
assert(#p:GetControlPoints()==100 and p:GetLength()==0)
assert(not pcall(p.InsertControlPoint,p,1,pt(3)))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-400:])
            self.assertIn(b".Position = ",out)
            self.assertIn(b".LeftTangent = ",out)

    def test_buffer_ranges(self):
        import json
        src=b"""local r=Random.new(11)
local t=buffer.create(12)
local other=buffer.create(12)
buffer.writeu32(t,2,r:NextInteger(513,513))
if buffer.readu8(t,3)==2 then print("byte") end
buffer.writeu8(t,2,r:NextInteger(3,3))
if buffer.readu16(t,2)==515 then print("mixed") end
buffer.writeu16(t,2,515)
if buffer.readu16(t,2)==515 then print("overwritten") end
if buffer.readu32(other,2)==0 then print("other") end
if buffer.readu32(t,2)==515 then print("partial") end
buffer.fill(t,0,0)
if buffer.readu32(t,2)==0 then print("clear") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual([len(r['inputs']) for r in linked],[1,2,1],(linked,rows[-1].get('input_history')))
            self.assertTrue(linked[-1]['inputs_partial'])
            self.assertFalse(linked[1].get('inputs_partial'))
            self.assertEqual(rows[-1]['buffer_transfers'],dict(writes=2,reads=3,dropped=0))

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

    def test_numeric_for_inputs(self):
        import json
        src=b"""local r=Random.new(17)
local x=r:NextInteger(2,2)
local y=r:NextInteger(6,6)
local z=r:NextInteger(2,2)
local keep=r:NextInteger(15,15)
for i=x,y,z do
 if i==4 then print("four") end
end
for i=y,x,-z do
 if i==6 then print("six") end
end
for i=y,x,z do print("bad") end
if keep==15 then print("after") end
for j=1,y,2 do
 if j==1 then print("literal") end
end
if keep==15 then print("end") end"""
        for opt,light in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=opt,effects_only=light)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            x,y,z,keep=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            loops=[r for r in checks if r.get("numeric_for")]
            self.assertEqual([r["result"] for r in loops],[True,True,True,False]*2+[False]+[True,True,True,False])
            self.assertEqual([r["inputs"] for r in loops],[[x,y,z]]*9+[[y]]*4)
            observed=[r["inputs"] for r in checks if not r.get("numeric_for") and r.get("inputs")]
            # The bound must not taint a constant index, and an identical
            # start and stride must remain distinguishable by source.
            self.assertEqual(observed,[[x],[x,z],[x,z],[y],[y,z],[y,z],[keep],[keep]])
            self.assertNotIn(b'print("bad")',out)

    def test_logical_and_concat_inputs(self):
        import json
        src=b"""local r=Random.new(17)
local x=r:NextInteger(1,1)
local y=r:NextInteger(9,9)
local z=r:NextInteger(7,7)
local flag=x==1
local a=flag and y
if a==9 then print("chosen") end
if z==7 then print("kept") end
local b=flag or y
if b==true then print("short") end
local c=flag and 4
if c==4 then print("literal") end
local d=not flag or x
if d==1 then print("other") end
local e="x"..x.."y"..y
if e=="x1y9" then print("concat") end
if z==7 then print("after") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            x,y,z=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            inputs=[r.get("inputs") for r in checks]
            self.assertEqual(inputs[:4],[[x],[x,y],[z],[x]])
            self.assertEqual(inputs[4:-3],[[x]] if opt else [[x],[x]])
            self.assertEqual(inputs[-3:],[[x],[x,y],[z]])
            self.assertIn(" .. ",checks[-2]["input_expression"])
            self.assertNotIn("unmodeled_register_resets",rows[-1])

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

    def test_lookup_site_budget(self):
        import json
        src=b"""local r=Random.new(11)
local t={1,2}
local k=r:NextInteger(1,1)
local n=0
for i=1,1500 do
    if i==1499 then t[1]=2 end
    if t[k]==1 then n+=1 end
end
if r:NextInteger(9,9)==9 then print(n) end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            tests=[r for r in rows if r.get('input_expression')]
            self.assertEqual(sum(bool(x.get('key_dependency')) for x in tests),2,tests[:3])
            self.assertIn('NextInteger(9, 9)',tests[-1]['input_expression'])
            sites=rows[-1]['lookup_sites']
            self.assertEqual(len(sites),1,sites)
            site=sites[0]
            self.assertEqual(sorted([site['yes'],site['no']]),[2,1498])
            self.assertEqual(site['changes'],1)
            self.assertGreater(site['last_change'],site['first'])
            self.assertEqual(rows[-1]['late_input_count'],1498)

    def test_table_key_dependencies(self):
        import json
        src=b"""local r=Random.new(11)
local t={5,6,r:NextInteger(9,9)}
local proxy=setmetatable({}, {__index=function(_,i) return t[i] end})
local x=proxy[r:NextInteger(3,3)]
if x+1==10 then print("both") end
local k=r:NextInteger(4,4)
if t[k]==nil then print("absent") end
if t[3]==9 then print("value") end
k=2
if t[k]==6 then print("constant") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            tests=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(tests),3,tests)
            self.assertEqual([len(r['inputs']) for r in tests],[2,1,1])
            self.assertEqual([r.get('key_dependency',False) for r in tests],[True,True,False])
            self.assertIn('lookup[',tests[0]['input_expression'])

    def test_shared_table_capacity(self):
        import json
        src=b"""local r=Random.new(11)
local t={}
for i=1,96 do t[i]=r:NextInteger(3,3) end
local u=table.clone(t)
table.move(u,1,96,97,u)
if u[192]==3 then print("last") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(rows[-1]['transfers']['dropped'],0)
            linked=[row for row in rows if row.get('input_expression')]
            calls=[row['seq'] for row in rows if row.get('event')=='call' and 'NextInteger' in row.get('code','')]
            self.assertEqual(len(calls),96)
            self.assertEqual(linked[-1]['inputs'],[calls[-1]])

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

    def test_live_source_across_deep_recursion(self):
        import json
        src=b"""local function deep(n)
    if n>0 then return deep(n-1) end
    return 7
end
local x=Random.new(11):NextInteger(5,5)
local y=deep(120)
if y==7 then print(y) end
if x==5 then print(x) end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            self.assertGreater(rows[-1]["evicted_frames"],0)
            self.assertEqual(rows[-1]["evicted_live_frames"],0)
            links=[r for r in rows if r.get("input_expression")]
            self.assertEqual(len(links),1)
            self.assertIn("NextInteger(5, 5)",links[0]["input_expression"])

    def test_shared_slots_many_small_tables(self):
        import json
        src=b"""local x=Random.new(77):NextInteger(8,8)
local t={}
for i=1,1200 do t[i]={x} end
if t[1200][1]==8 then print('last') end
local a,b,c,d=table.create(4096,x),table.create(4096,x),table.create(4096,x),table.create(4096,x)
table.clear(a)
local z=table.create(4096,x)
if z[4096]==8 then print('reused') end
table.remove(z,1)
table.insert(z,1,x)
z[2]=nil
table.move(z,1,4,5,z)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            self.assertEqual(len([r for r in rows if r.get('input_expression')]),2)
            self.assertEqual(rows[-1]['tracked_slots'],dict(peak=16384,used=16382,tables=1204))
            self.assertEqual(rows[-1]['transfer_drops']['total_cells'],1200)

    def test_table_fill_and_clear_sources(self):
        import json
        src=b"""local r=Random.new(7)
local x=r:NextInteger(2,2)
local a=table.create(5,x)
if a[5]==2 then print(5) end
a[3]=2
if a[3]==2 then print(3) end
table.clear(a)
a[5]=2
if a[5]==2 then print(0) end
local b=table.create(4100,x)
if b[4096]==2 then print(4) end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            self.assertEqual(len([r for r in rows if r.get('input_expression')]),2)
            self.assertEqual(rows[-1]['transfer_drops']['per_table'],4)
            self.assertEqual(sum(rows[-1]['transfer_drops'].values()),rows[-1]['transfers']['dropped'])

    def test_list_edit_sources(self):
        import json
        src=b"""local r=Random.new(7)
local t={}
local other={r:NextInteger(9,9)}
local a=r:NextInteger(1,1)
table.insert(t,a)
table.insert(t,1,1)
if t[1]==1 then print("untracked") end
if t[2]==1 then print("shifted") end
table.insert(t,2,r:NextInteger(2,2))
local b=table.remove(t,2)
if b==2 then print("removed") end
table.remove(t,1)
if t[1]==1 then print("shifted back") end
local last=table.remove(t)
if last==1 then print("last") end
table.insert(t,1)
if t[1]==1 then print("replaced") end
if other[1]==9 then print("unrelated") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-550:])
            rows=[json.loads(line) for line in out.splitlines()]
            calls=[r['seq'] for r in rows if r['event']=='call' and 'NextInteger' in r['code']]
            self.assertEqual(len(calls),3)
            self.assertEqual([r['inputs'] for r in rows if r.get('input_expression')],
                             [[calls[i]] for i in [1,2,1,1,0]])

    def test_retained_origin_capacity(self):
        import json
        for n in (10,32,41):
            src=b"local r=Random.new(7) local v=0\n"+b"v+=r:NextInteger(1,1)\n"*n
            src+=b"if v=="+str(n).encode()+b" then print('ok') end"
            rc,out=isolated.capture(src,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            events=[r['seq'] for r in rows if r['event']=='call' and 'NextInteger' in r['code']]
            self.assertEqual(len(events),n)
            last=next(r for r in rows if r.get("input_expression"))
            self.assertEqual(last["inputs"],events if n<=32 else events[:8]+events[-24:])
            self.assertEqual(bool(last.get("inputs_partial")),n>32)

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

    def test_late_table_history(self):
        import json
        src=b"""local r=Random.new(11)
local t={r:NextInteger(5,5)}
local v=0
for i=1,5000 do v+=i end
local n=t[1]
for i=1,5000 do v+=i end
local m=t[1]
if m==5 then print(n,v) end"""
        rc,out=isolated.capture(src,optimize=True,effects_only=True)
        self.assertEqual(rc,0,out[-360:])
        rows=list(map(json.loads,out.splitlines()))
        hist=rows[-1]['input_history']
        self.assertLessEqual(len(hist),16)
        self.assertTrue(any(h['kind']=='reload' for h in hist),hist)
        self.assertTrue(any(row.get('input_expression') for row in rows),hist)
        self.assertTrue(all(0<h['input']<rows[-1]['seq'] for h in hist),hist)

    def test_variadic_sources(self):
        import json
        src=b"""local r=Random.new(11)
local function relay(k,...)
    local a,b=...
    if a+k==7 then print('a') end
    local t=table.pack(...)
    return t[2]+b
end
local n=relay(r:NextInteger(2,2),r:NextInteger(5,5),r:NextInteger(8,8))
if n==16 then print('b') end
local plain=relay(2,5,8)
if plain==16 then print('plain') end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            linked=[row for row in map(json.loads,out.splitlines()) if row.get('input_expression')]
            self.assertEqual(len(linked),2,linked)
            self.assertEqual(len(linked[0]['inputs']),2,linked)
            self.assertEqual(linked[1]['input_expression'].count('NextInteger(8, 8)'),2,linked)

    def test_bounded_origin_history(self):
        import json
        src=b"local r=Random.new(11)\nlocal v=r:NextInteger(5,5)\n"
        src+=b"v+=1\n"*75+b"local t={v}\nif math.floor(t[1])==80 then print('long') end\n"
        src+=b"local w=0\n"+b"w+=r:NextInteger(1,1)\n"*10
        src+=b"if w==10 then print('many') end\nif r:NextInteger(2,2)==2 then print('clean') end"
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            linked=[row for row in map(json.loads,out.splitlines()) if row.get('input_expression')]
            self.assertEqual(len(linked),3,linked)
            self.assertTrue(linked[0]['expression_partial'])
            self.assertEqual(len(linked[0]['inputs']),1)
            self.assertFalse(linked[0].get('inputs_partial'))
            self.assertTrue(linked[1]['inputs_partial'])
            self.assertEqual(len(linked[1]['inputs']),8)
            self.assertFalse(linked[2].get('expression_partial') or linked[2].get('inputs_partial'))

    def test_math_call_inputs(self):
        import json
        src=b"""local r=Random.new(11)
local v=r:NextInteger(5,5)
local t={v/2}
local n=math.floor(t[1])
if n==2 then print("floor") end
local w=r:NextInteger(7,7)
local k=bit32.band(w,3)
if k==3 then print("mask") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('math.floor',linked[0]['input_expression'])
            self.assertIn('bit32.band',linked[1]['input_expression'])
            self.assertNotEqual(linked[0]['inputs'],linked[1]['inputs'])

    def test_light_transfers_across_branch(self):
        import json
        src=b"""local source=UDim2.fromScale(.25, .75)
local t={}
local function twice(v)
    if v < 0 then return 0 end
    return v*2
end
t.x=source.X.Scale
local y=twice(t.x)
if y==.5 then print("observed") end"""
        for light in (False,True):
            rc,out=isolated.capture(src,effects_only=light,optimize=light)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('.X.Scale * 2',linked[-1]['input_expression'])
            self.assertEqual(linked[0]['inputs'],linked[1]['inputs'])
            self.assertTrue(linked[-1]['result'])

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

    def test_anchor_storage_and_component_transfer(self):
        import json
        src=b"""local root=Instance.new("Frame")
local f=Instance.new("Frame",root)
f.Size=UDim2.fromOffset(100,200)
f.AnchorPoint=Vector2.new(1.25,-0.25)
local v=f.AbsolutePosition
local t={x=v.X}
if t.x+100==0 then print("position") end
assert(f.AnchorPoint==Vector2.new(1,0))
assert(v==Vector2.new(-100,0))
f.AnchorPoint=Vector2.new(-1,2)
assert(f.AbsolutePosition==Vector2.new(0,-200))
assert(f.AnchorPoint==Vector2.new(0,1))
root:Destroy()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual(rows[-1]['event'],'return')
        test=next(r for r in rows if r['event']=='condition')
        self.assertIn('.X + 100',test['input_expression'])
        self.assertTrue(test['result'])


    def test_loadb_skip_preserves_other_sources(self):
        import json
        src=b"""local n=Random.new(12):NextInteger(5,5)
local check=n==9
local t={check,n}
if t[2]==5 then print("kept") end
if t[1] then print("unused") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-240:])
            tests=[x for x in map(json.loads,out.splitlines()) if x["event"]=="condition"]
            self.assertTrue(tests[0].get("inputs"))
            self.assertEqual(tests[0].get("inputs"),tests[1].get("inputs"))

    def test_fastcall_open_result_and_live_local(self):
        import json
        src=b"""local rng=Random.new(17)
local function compute()
    local n=rng:NextInteger(42,42)
    local x=math.abs(-17)
    if n==42 then print(x) end
    return bit32.bxor(n,12)
end
local t={compute()}
if t[1]+7==45 then print("ok") end
local plain=math.abs(-42)
if plain==42 then print("plain") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-240:])
            rows=[x for x in map(json.loads,out.splitlines()) if x['event']=='condition']
            self.assertEqual([bool(x.get('inputs')) for x in rows],[True,True,False])
            self.assertIn("bit32.bxor",rows[1]['input_expression'])

    def test_live_capture_updates_owner(self):
        import json
        src=b"""local rng=Random.new(17)
local n=rng:NextInteger(7,7)
local function read() if n==7 then print("read") end end
local function write(v) n=v end
local function nested() read() end
nested()
write(7)
read()
if n==7 then print("untagged") end
write(rng:NextInteger(7,7))
nested()
if n==7 then print("tagged") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],
                             [True,False,False,True,True])

    def test_buffer_string_and_offset_sources(self):
        import json
        src=br"""local rng=Random.new(3)
local b=buffer.create(12)
local n=rng:NextInteger(2,2)
local v=rng:NextInteger(65,65)
if buffer.readu8(b,n)==0 then print("offset") end
buffer.writestring(b,2,string.char(v,0,66),2)
if buffer.readstring(b,2,2)=="A\0" then print("string") end
if buffer.readu8(b,n)==65 then print("combined") end
if buffer.readu8(b,4)==0 then print("outside") end
buffer.writestring(b,2,"",0)
if buffer.readu8(b,2)==65 then print("preserved") end
buffer.writestring(b,2,"AB")
if buffer.readstring(b,2,n)=="AB" then print("length") end
if buffer.readu16(b,2)==16961 then print("reset") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            checks=[r for r in map(json.loads,out.splitlines()) if r["event"]=="condition"]
            self.assertEqual([len(r.get("inputs",[])) for r in checks],[1,1,2,0,1,1,0])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],
                             [True,False,True,False,False,True,False])

    def test_protected_host_results(self):
        import json
        src=b"""local f=CFrame.new(10,20,30)
f:GetComponents()
local ok,x,y=pcall(f.GetComponents,f)
if ok then print("success") end
if x==10 then print("first") end
if y==20 then print("second") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([bool(r.get("inputs")) for r in rows if r["event"]=="condition"],
                             [False,True,True])
            arity=[(r["result_count"],r["requested_results"]) for r in rows
                   if r["event"]=="calculation" and "GetComponents" in r["code"]]
            self.assertEqual(arity,[(12,0),(12,2 if optimize else -1)])

    def test_frame_result_sources(self):
        import json
        src=b"""local f=CFrame.new(2,3,4)
local x,y,z,r00,_,_,_,r11,_,_,_,r22,missing=f:GetComponents()
local function row(n) print("ANG|"..n.."|ok|end") end
if x==2 then row(1) end
if y==3 then row(2) end
if z==4 then row(3) end
if r00==1 then row(4) end
if r11==1 then row(5) end
if r22==1 then row(6) end
if missing==nil then row(7) end
local _,a,b=f:ToOrientation()
if a==0 then row(8) end
if b==0 then row(9) end
local function pick(...) return select(12,...) end
local last=pick(f:GetComponents())
if last==1 then row(10) end
local first,second=f:GetComponents()
local c=4
if first==2 then row(11) end
if second==3 then row(12) end
if c==4 then row(13) end
local _,angle=f:ToAxisAngle()
if angle==0 then row(14) end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            checks={r["line"]:r for r in rows if r["event"]=="condition"}
            self.assertEqual({line for line,r in checks.items() if r.get("inputs")},
                             {4,5,6,7,8,9,12,13,16,19,20,23})
            arity=[(r["result_count"],r["requested_results"]) for r in rows
                   if r["event"]=="calculation" and "GetComponents" in r["code"]]
            self.assertEqual(arity,[(12,13),(12,-1),(12,2)])
            for line,slot in ((4,1),(9,12),(13,3),(16,12),(20,2),(23,2)):
                self.assertIn("select("+str(slot)+", ",str(checks[line]))

    def test_scalar_fastcall_inputs(self):
        import json
        src=br"""local rng=Random.new(11)
local a=rng:NextInteger(12,12)
local b=rng:NextInteger(2,2)
local function row(id,x) print("ANG|"..id.."|"..tostring(x).."|end") end
if bit32.lrotate(a,2)==48 then row("left",true) end
if bit32.rrotate(a,2)==3 then row("right",true) end
if bit32.extract(a,2,2)==3 then row("field",true) end
if bit32.countlz(a)==28 then row("leading",true) end
if bit32.countrz(a)==2 then row("trailing",true) end
if bit32.btest(a,8) then row("flag",true) end
if bit32.bnot(a)==4294967283 then row("inverse",true) end
if bit32.bor(b,0,4,a)==14 then row("many",true) end
if bit32.replace(0,b,4,2)==32 then row("replace",true) end
if math.max(0,1,2,b,a)==12 then row("max",true) end
if math.round(a/5)==2 then row("round",true) end
if math.sign(a)==1 then row("sign",true) end
if math.pow(b,3)==8 then row("power",true) end
if math.sin(a)<0 then row("sin",true) end
if string.char(65,66,67,68,69,a)=="ABCDE\12" then row("char",true) end
if string.len(string.rep("a",a))==12 then row("len",true) end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            inputs=[r.get("inputs",[]) for r in rows if r["event"]=="condition"]
            self.assertEqual([len(x) for x in inputs],[1]*7+[2,1,2]+[1]*6)
            self.assertEqual(inputs[7],inputs[9])
            self.assertNotEqual(inputs[0],inputs[8])

    def test_frozen_array_sources(self):
        import json
        src=b"""local rng=Random.new(3)
local a={rng:NextInteger(41,41)}
local freeze=table.freeze
local read=table.isfrozen
local b=freeze(a)
local c=table.clone(b)
print("ANG|status|"..tostring(rawequal(a,b))..","..tostring(read(a))..","..tostring(read(c)).."|end")
if a[1]==41 then print("ANG|index|ok|end") end
if rawget(b,1)==41 then print("ANG|raw|ok|end") end
local ok=pcall(function() a[1]=42 end)
print("ANG|write|"..tostring(ok).."|end")
if b[1]==41 then print("ANG|after|ok|end") end
if c[1]==41 then print("ANG|copy|ok|end") end
local d={}
table.move(b,1,1,1,d)
if d[1]==41 then print("ANG|move|ok|end") end
c[1]=41
if c[1]==41 then print("ANG|replace|ok|end") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            inputs=[bool(r.get("inputs")) for r in rows if r["event"]=="condition"]
            self.assertEqual(inputs,[True,True,True,True,True,False])

    def test_register_source_budget(self):
        import json
        for count in (24,80):
            src=("local rng=Random.new(10)\nlocal t=table.create("+str(count)+",rng:NextInteger(5,5))\n"
                 "local function last(...) return select(-1,...) end\n"
                 "if last(table.unpack(t))==5 then print('found') end").encode()
            for optimize in (False,True):
                rc,out=isolated.capture(src,optimize=optimize)
                self.assertEqual(rc,0,out[-300:])
                rows=list(map(json.loads,out.splitlines()))
                stats=rows[-1]["tracked_registers"]
                self.assertEqual(stats["limit"],64)
                self.assertEqual(stats["peak"],min(count,64))
                if count==24:
                    self.assertTrue(next(r for r in rows if r["event"]=="condition").get("inputs"))
                    self.assertEqual(rows[-1]["transfers"]["dropped"],0)
                else:
                    self.assertGreaterEqual(rows[-1]["transfer_drops"]["registers"],16)

    def test_open_result_sources_above_fixed_registers(self):
        import json
        src=b"""local rng=Random.new(3)
local a=rng:NextInteger(65536,65536)
local b=rng:NextInteger(2,2)
local buf=buffer.create(8)
buffer.writeu32(buf,0,a)
buffer.writeu32(buf,4,b)
local function parts(x)
 return 0,nil,0,nil,0,buffer.readu32(x,2),nil,buffer.readu32(x,1)
end
local function save(out,x,y)
 out[1]=x
 out[2]=y
end
local t={}
local _,_,_,_,_,u,_,v=parts(buf)
save(t,u,v)
print("ANG|pair|"..tostring(t[1])..","..tostring(t[2]).."|end")
if t[1]==131073 then print("ANG|sixth|ok|end") end
if t[2]==33554688 then print("ANG|eighth|ok|end") end
local function relay(...)
 return select(6,...)
end
local i,blank,j=relay(parts(buf))
if i==131073 then print("ANG|relay1|ok|end") end
if blank==nil then print("ANG|relay2|ok|end") end
if j==33554688 then print("ANG|relay3|ok|end") end
local success,_,_,_,_,_,k,_,l=pcall(parts,buf)
if k==131073 then print("ANG|pcall1|ok|end") end
if l==33554688 then print("ANG|pcall2|ok|end") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            sources=[r.get("inputs",[]) for r in rows if r["event"]=="condition"]
            self.assertEqual([len(v) for v in sources],[2,2,2,0,2,2,2])
            self.assertTrue(all(not v or v==sources[0] for v in sources))

    def test_range_precision_and_fields(self):
        src=b"""assert(NumberRange.new(1.00000001,1)==NumberRange.new(1))
assert(not pcall(NumberRange.new,2,1))
assert(NumberRange.new(1e40).Max==math.huge)
assert(NumberRange.new(1e-44).Min==0)
local f=NumberRange.new(.1,.2)
assert(f.Min==.10000000149011612 and tostring(f)=="0.1 0.2 ")
local p=Instance.new("ParticleEmitter")
assert(p.Lifetime==NumberRange.new(5,10) and p.Speed==NumberRange.new(5))
p.Lifetime=f
assert(not pcall(function() p.Lifetime=UDim.new(1,1) end))
assert(p.Lifetime==f and p:Clone().Lifetime==f)
local a=Instance.new("AudioPlayer")
assert(a.LoopRegion==NumberRange.new(0,60000))"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-450:])

    def test_quaternion_constructor(self):
        src=b"""local q=CFrame.new(1,2,3,1,2,3,4)
assert(q==CFrame.new(1,2,3,.1,.2,.3,.4))
assert(q.Position==Vector3.new(1,2,3))
assert(q.RightVector.X==.13333332538604736)
assert(q.UpVector.Z==.66666662693023682)
assert(CFrame.new(0,0,0,1,0,0,1).UpVector.Y==5.9604644775390625e-8)
local x=CFrame.new(0,0,0,0,0,0,0).RightVector.X
assert(x~=x)"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-350:])

    def test_direct_call_result_requests(self):
        import json
        src=b"""local a=Random.new(1)
a:NextNumber()
local v=a:NextNumber()
local w,pad=a:NextNumber()
local function consume(...) return select("#",...) end
assert(consume(a:NextNumber())==1)
assert(v~=nil and w~=nil and pad==nil)
assert(pcall(a.NextNumber,a))"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            rows=[r for r in map(json.loads,out.splitlines()) if r["event"]=="call" and "NextNumber" in r["code"]]
            self.assertEqual([r.get("requested_results") for r in rows],[0,1,2,-1,None])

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

    def test_selected_sources(self):
        import json
        src=b"""local rng=Random.new(10)
local x=rng:NextInteger(4,4)
local arr={x}
local function observe(...)
    local second=select(2,...)
    if second==4 then print("fast") end
    local head,last=select(-2,...)
    if head==4 then print("relative") end
    if last==4 then print("constant") end
    if select("#",...)==3 then print("arity") end
end
observe(nil,x,4)
local _,value=select(1,nil,x,nil)
if value==4 then print("suffix") end
if select("#",arr)==1 then print("table") end
if arr[1]==4 then print("intact") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            checks=[r for r in map(json.loads,out.splitlines()) if r["event"]=="condition"]
            self.assertEqual([bool(r.get("inputs")) for r in checks],
                             [True,True,False,False,True,False,True])

    def test_buffer_string_roundtrip_and_copy_index(self):
        import json
        src=br"""local rng=Random.new(13)
local n=rng:NextInteger(1,1)
local x=rng:NextInteger(65,65)
local b=buffer.fromstring(string.char(x,0))
local out=buffer.create(4)
if buffer.tostring(b)=="A\0" then print("serialized") end
buffer.copy(out,0,b,n,1)
if buffer.readu8(out,0)==0 then print("selected") end
buffer.copy(out,1,buffer.fromstring("ab"),n,1)
if buffer.readu8(out,1)==98 then print("lookup") end
if buffer.readu8(out,2)==0 then print("outside") end
buffer.fill(out,0,0)
if buffer.tostring(out)=="\0\0\0\0" then print("cleared") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            checks=[r for r in map(json.loads,out.splitlines()) if r["event"]=="condition"]
            self.assertEqual([len(r.get("inputs",[])) for r in checks],[1,2,1,0,0])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],[False,True,True,False,False])
            self.assertTrue(checks[1]["inputs_partial"])

    def test_range_copy_and_partial_fill(self):
        import json
        src=b"""local rng=Random.new(17)
local a,b=buffer.create(8),buffer.create(8)
buffer.writeu32(a,0,rng:NextInteger(123,123))
buffer.copy(b,0,a)
buffer.copy(b,1,b,0,4)
buffer.fill(b,0,0,1)
local t={buffer.readu32(b,1)}
if t[1]==123 then print("kept") end
buffer.fill(b,1,0,4)
if buffer.readu32(b,1)==0 then print("cleared") end
buffer.fill(b,5,rng:NextInteger(6,6))
if buffer.readu8(b,7)==6 then print("filled") end
buffer.copy(b,5,a,5)
if buffer.readu8(b,7)==0 then print("reset") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],
                             [True,False,True,False])

    def test_shared_closed_capture(self):
        import json
        src=b"""local rng=Random.new(11)
local function factory()
    local n=rng:NextInteger(5,5)
    return function() if n==5 then print("read") end end, function(v) n=v end
end
local read,write=factory()
read()
write(5)
read()
write(rng:NextInteger(5,5))
read()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],[True,False,True])
        self.assertEqual(rows[-1].get("closed_transfers"),dict(reads=2,writes=2))

    def test_nested_capture(self):
        import json
        src=b"""local n=Random.new(11):NextInteger(5,5)
local function factory()
    return function() if n==5 then print("captured") end end
end
local f=factory()
f()
if n==5 then print("outer") end"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],[True,True])

    def test_table_call_provenance(self):
        import json
        src=b"""local rng=Random.new(11)
local function scale(a)
    return a*2
end
local function add(a)
    local x=scale(a)
    return x+3
end
local function api()
    local n=rng:NextInteger(5,5)
    return n
end
local n=api()
local box={}
box.x=n
local copy=box
local v=copy.x
local a=add(v)
if a==13 then print("call") end
local t={rng:NextInteger(5,5)}
local y=t[1]
if y==5 then print("array") end
local key="hi"
local z=rng:NextInteger(2,2)
box[key]=z
local q=box.hi
if q==2 then print("key") end
box.hi=2
local wrong=box.hi
if wrong==2 then print("overwritten") end
local alt={x=5}
local other=alt.x
if other==5 then print("other") end
return 1"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        tests=[r for r in rows if r['event']=='condition']
        self.assertEqual(len(tests),5)
        self.assertEqual([bool(t.get('inputs')) for t in tests],[True,True,True,False,False])
        self.assertIn('NextInteger(5, 5) * 2',tests[0]['input_expression'])
        self.assertIn('+ 3',tests[0]['input_expression'])
        self.assertEqual(rows[-1]['transfers'],dict(writes=3,loads=3,arguments=2,returns=3,dropped=0))

    def test_arithmetic_inputs_and_rolling_tail(self):
        import json
        src=b"""local rng=Random.new(11)
local a=rng:NextInteger(5,5)
local b=rng:NextInteger(2,2)
local c=(a*3+b)%10
if c==7 then print("ok") end
local p=Instance.new("Part")
local m=p.Mass
local v=(m+4)*2
if v>0 then print("part") end
local u=3
for i=1,1200 do
    local y=p.Mass*2+3
    if y>0 then u+=1 end
end
return u"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        linked=[r for r in rows if r.get('input_expression')]
        self.assertEqual(len(set(linked[0]['inputs'])),2)
        for term in ('NextInteger(5, 5)','NextInteger(2, 2)','* 3',' + ','% 10'):
            self.assertIn(term,linked[0]['input_expression'])
        self.assertIn('Mass',linked[1]['input_expression'])
        tail=rows[-1]
        self.assertEqual(tail['late_input_count']+len(linked),1202)
        self.assertEqual(len(tail['late_inputs']),16)
        self.assertEqual(len(tail['recent_conditions']),16)
        self.assertTrue(all('Mass' in x['input_expression'] for x in tail['late_inputs']))

    def test_late_result_comparisons(self):
        import json
        prefix=b"local n=0\n"+b"for j=1,14 do if n<0 then n-=1 else n+=1 end end\n"*68
        src=prefix+b"""local p=Instance.new("Part")
local r=Random.new(1)
if r:NextInteger(3,3)==3 then print("random") end
local value=p.Mass
local copied=value
if copied>0 then print("mass") end
local old=p.Mass
old=n
if old>0 then print("unrelated") end
if Vector3.one:Dot(Vector3.one)==3 then print("dot") end
if p:GetMass()>0 then print("method") end"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        decisions=[r for r in rows if r['event']=='condition']
        self.assertEqual(len(decisions),773)
        for r,name in zip(decisions[768:],['NextInteger','part.Mass',None,'Dot','GetMass']):
            self.assertTrue(r['result'])
            if name is None:
                self.assertNotIn('inputs',r)
                self.assertIn('part.Mass',rows[r['after_event']-1]['code'])
                self.assertTrue(0<r['steps_after_event']<=64)
            else:
                self.assertEqual(len(r['inputs']),1)
                self.assertIn(name,rows[r['inputs'][0]-1]['code'])
                self.assertNotIn('after_event',r)
        rc,out=isolated.capture(prefix+b"local p=Instance.new('Part');for j=1,300 do if p.Mass>0 then n+=1 end end")
        self.assertEqual(rc,0,out[-300:])
        decisions=[r for r in map(json.loads,out.splitlines()) if r['event']=='condition']
        self.assertEqual(sum('inputs' in r for r in decisions),128)
        self.assertLessEqual(len(decisions),768+128+64)
        rc,out=isolated.capture(prefix+b"local p=Instance.new('Part');for j=1,100 do p.Transparency=j;if j>0 then n+=1 end end")
        self.assertEqual(rc,0,out[-300:])
        tests=[r for r in map(json.loads,out.splitlines()) if r['event']=='condition'][768:]
        self.assertEqual(len(tests),2)
        self.assertTrue(all('after_event' in r and 'inputs' not in r for r in tests))

    def test_vector_pool_collects_temporaries(self):
        src=b"""local weak=setmetatable({},{__mode="vs"})
local keyed=setmetatable({},{__mode="ks"})
local regular={}
local data=vector.create
local function add()
    for i=1,600 do
        local k=data(i,-i,0)
        weak[i]=k
        keyed[k]=i
        regular[k]=i
    end
end
add()
for i=1,900000 do
    local v=data(i,i*0.01,i%73)
    if i%1000==0 then
        local j=(i/1000)%600+1
        local k=data(j,-j,-0.0)
        assert(keyed[k]==j and regular[k]==j and rawequal(weak[j],k))
    end
end
for i=1,600 do
 local k=data(i,-i,-0.0)
 assert(keyed[k]==i and regular[k]==i and rawequal(weak[i],k))
end
return 600"""
        rc,out=isolated.capture(src,optimize=True,effects_only=True)
        self.assertEqual(rc,0,out[-600:])
        self.assertIn(b"return 600",out.splitlines()[-1])

    def test_weak_vector_tables(self):
        src=b"""local keys=setmetatable({},{__mode="k"})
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
assert(next(copy)==nil)"""
        for opt,fast in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt,compact=fast)
            self.assertEqual(rc,0,out[-600:])

    def test_relative_positions_and_inverse(self):
        src=b"""for i=1,24 do
    local a=Vector3.new(i/7,3-i/9,i*.23-5)*(i%2==0 and 1e6 or .001)
    local b=Vector3.new(.33-i/3,i*.49,5-i/11)
    local f=CFrame.new(a)*CFrame.Angles((i-5)/13,(i+3)/7,(17-i)/9)
    local g=CFrame.new(b)*CFrame.fromOrientation(-.1*i,.3,.23*i)
    local v,w=f:PointToObjectSpace(a,b)
    assert(v==Vector3.zero and w==f:VectorToObjectSpace(b-a))
    assert(f:Inverse().Position==f:VectorToObjectSpace(-a))
    assert(f:ToObjectSpace(f).Position==Vector3.zero)
    assert(f:ToObjectSpace(g)==f:Inverse()*g)
end
local _,r=CFrame.Angles(-.891,1.24,3.101):ToAxisAngle()
assert(r==2.6047134399414062)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-450:])

    def test_euler_reduced_sine(self):
        src=b"""for _,pair in ipairs({
            {0.39905330538749695,0.4104841351509094},
            {0.5400784611701965,0.5705302953720093},
            {0.8032046556472778,0.9326554536819458},
            {0.5920727252960205,0.6336283683776855},
            {0.99774038791656494,1.5035585165023804},
            {0.97389447689056396,1.3417989015579224},
            {0.96491622924804688,1.3051241636276245},
            {2^-100,2^-100}
        }) do
            for _,sign in ipairs({1,-1}) do
                local f=CFrame.new(0,0,0,1,0,sign*pair[1],0,1,0,0,0,1)
                local _,angle=f:ToEulerAnglesXYZ()
                assert(angle==sign*pair[2])
            end
        end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-320:])

    def test_euler_pole_boundary(self):
        src=b"""for j=7,8 do
    local s=1-j*2^-24
    local f=CFrame.new(0,0,0,.11,.22,s,.44,.55,.66,.77,.88,.99)
    local a,b,c=f:ToEulerAnglesXYZ()
    if j==7 then
        assert(a==0.6747409105300903 and b==1.5707963705062866 and c==0)
    else
        assert(b==1.5698196887969971 and c~=0)
    end
end
local x=CFrame.Angles(0,-7/6,10/3):ToEulerAngles(Enum.RotationOrder.YZX)
assert(x==3.1415927410125732)"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])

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

    def test_rotation_roundtrip_and_nested_pixels(self):
        src=b"""local origin=CFrame.Angles(.3,-.71,.2)
for _,axis in ipairs({Vector3.new(1,2,-3).Unit,Vector3.new(-5,1,2).Unit,Vector3.new(1,-4,3).Unit}) do
 for _,d in ipairs({1e-3,1e-5,1e-6,1e-7,1e-8,0,-1e-7,-1e-5}) do
  local f=CFrame.fromAxisAngle(axis,math.pi-d)
  local a,t=f:ToAxisAngle()
  -- The skew loses significant digits near pi in Studio as well.
  assert(math.abs(a.Magnitude-1)<2e-6 and math.abs(t-math.pi)<.002)
  if d==1e-3 then assert(f:FuzzyEq(CFrame.fromAxisAngle(a,t),.001)) end
  local target=origin*f
  local half=origin:ToObjectSpace(origin:Lerp(target,.5))
  assert((origin*half*half):FuzzyEq(target,2e-6))
 end
end
for _,back in ipairs({Vector3.xAxis,Vector3.zAxis,Vector3.zero}) do
 local f=CFrame.fromMatrix(Vector3.zero,Vector3.zAxis,Vector3.zAxis,back):Orthonormalize()
 -- Studio propagates a zero Gram-Schmidt residual through both columns.
 assert(f.RightVector==Vector3.zAxis)
 for _,v in ipairs({f.UpVector,f.LookVector}) do
  assert(v.X~=v.X and v.Y~=v.Y and v.Z~=v.Z)
 end
end
local zero=Vector3.zero
local tiny=Vector3.new(1,1e-6,0)
assert(CFrame.fromMatrix(zero,Vector3.xAxis,tiny).ZVector.Z==tiny.Y)
local above=Vector3.new(1,1.0001e-6,0)
assert(CFrame.fromMatrix(zero,Vector3.xAxis,above).ZVector.Z>0.99999)
local bad=CFrame.fromAxisAngle(zero,0).RightVector
assert(bad.X~=bad.X and bad.Y~=bad.Y and bad.Z~=bad.Z)
local turn=CFrame.fromRotationBetweenVectors(zero.Unit,Vector3.yAxis).UpVector
assert(turn.X~=turn.X and turn.Y~=turn.Y and turn.Z~=turn.Z)
local root=Instance.new("Frame")
root.Size=UDim2.fromOffset(321,107)
local parent=Instance.new("Frame",root)
parent.Size=UDim2.fromScale(.33,.67)
local child=Instance.new("Frame",parent)
child.Size=UDim2.fromScale(.05,.05)
assert(child.AbsoluteSize==parent.AbsoluteSize*child.Size.X.Scale)
parent.Size=UDim2.fromScale(.67,.33)
assert(child.AbsoluteSize==parent.AbsoluteSize*child.Size.X.Scale)"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-800:])

    def test_axis_angle_outputs(self):
        import json
        src=b"""local f=CFrame.fromAxisAngle(Vector3.yAxis,1)
local v,a=f:ToAxisAngle()
assert(v==Vector3.yAxis and math.abs(a-1)<1e-6)"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-500:])
        e=next(x for x in map(json.loads,out.splitlines()) if x['event']=='calculation')
        self.assertIn(":ToAxisAngle()",e['code'])
        self.assertIn("Vector3.new(0, 1, 0), ",e["scalar_result"])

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

    def test_vector_underflow(self):
        import json
        src=b"""local k=1e-20
local a,b=Vector3.xAxis*k,Vector3.yAxis*k
assert(a:Angle(b)==0 and a:Dot(a)==0 and a:Cross(b).Z==0)
assert(Vector2.new(k,0):Angle(Vector2.new(0,k))==0)
local buf=buffer.create(4)
buffer.writeu32(buf,0,1)
assert(buffer.readf32(buf,0)>0)
assert(Vector3.new(1e-40,0,0).X==0)
local x=Vector3.new(.35,.81,.95)
assert(x:Angle(Vector3.new(.11,.78,.66))>0)
while true do end"""
        rc,out=isolated.capture(src,limit=5000,optimize=True,effects_only=True)
        self.assertEqual(rc,3,out[-300:])
        self.assertNotIn('angle_differences',json.loads(out.splitlines()[-1]))

    def test_vector_angle_precision_retry(self):
        import json,time
        src=b"""local a=vector.create(.334,-12.6+1/314.1,1/71)
local b=vector.create(1,-7.63,1/120)
local theta=vector.angle(a,b)
assert(vector.create(theta,0,0).X==a:Angle(b))
if theta==0.10381033738235529 then print("single") return end
assert(theta==0.10381033707327238)
while true do end"""
        with self.assertRaises(ValueError):
            isolated.capture(src,float_angle=True)
        opt=dict(optimize=True,effects_only=True,limit=10000)
        rc,raw=isolated.capture(src,**opt)
        self.assertEqual(rc,3,raw[-500:])
        end=json.loads(raw.splitlines()[-1])
        self.assertEqual(end['angle_differences'],1)
        # Use a small real trace with synthetic budget metadata for selection.
        rc,base=isolated.capture(src,limit=10000)
        self.assertEqual(rc,3,base[-500:])
        retry=dict(steps=500000000,status='limit',reason='instruction budget',
                   angle_differences=end['angle_differences'])
        initial=isolated.with_header(base,effects_retry=retry)
        code,trace=isolated.retry_compact(src,rc,initial,time.monotonic()+5)
        self.assertEqual(code,0,trace[-500:])
        rows=list(map(json.loads,trace.splitlines()))
        self.assertEqual(rows[0]['angle_sqrt'],'float32')
        self.assertEqual(rows[0]['compact_retry']['angle_sqrt'],'float32')
        self.assertEqual(rows[0]['isolation'],'linux-seccomp-v1')
        self.assertEqual([r['code'] for r in rows if r['event']=='output'],['print("single")'])
        code,trace=isolated.retry_compact(b'error("failed")',rc,initial,time.monotonic()+5)
        self.assertEqual(trace.splitlines()[1:],base.splitlines()[1:])
        self.assertNotIn("angle_sqrt",json.loads(trace.splitlines()[0]))
        for bad in (0,-1,True,500000001,None):
            retry.update(angle_differences=bad)
            raw=isolated.with_header(base,effects_retry=retry)
            self.assertEqual(isolated.retry_compact(src,rc,raw,time.monotonic()+5),(rc,raw))
        rc,out=isolated.capture(b"""for i=1,110 do
 local a=vector.create(i*.334,-12.6+i/314.1,i/71)
 local b=vector.create(1/i,-7.63,i/120)
 local c=vector.cross(a,b)
 local len=vector.create(math.sqrt(vector.dot(c,c)),0,0).X
 assert(vector.angle(a,b)==math.atan2(len,vector.dot(a,b)))
 assert(a:Angle(b)==vector.create(vector.angle(a,b),0,0).X)
end""",compact=True,float_angle=True,effects_only=True,optimize=True,limit=50000)
        self.assertEqual(rc,0,out[-500:])

    def test_native_vector_edges(self):
        src=b"""assert(type(Vector3.one)=="vector" and type(Vector2.one)=="userdata")
assert(type(vector.zero)=="vector" and typeof(vector.zero)=="Vector3")
assert(type({})=="table" and type(nil)=="nil" and not pcall(type))
local v=vector.normalize(vector.zero)
assert(typeof(v)=="Vector3" and not rawequal(v,v) and v~=v)
assert(v.X~=v.X and v.Magnitude~=v.Magnitude)
assert(not pcall(function()local t={[v]=1} end))
assert(not pcall(rawset,{},v,true))
assert(not pcall(rawset,{},Vector3.new(0,0/0,1),true))
assert(not pcall(rawset,{},Vector3.zero.Unit,true))
local w=Vector3.new(0/0,1,2)
assert(typeof(v+w)=="Vector3")
assert((w+Vector3.one).Y==2 and (Vector3.one+w).Z==3)
assert(w:Dot(Vector3.one)~=w:Dot(Vector3.one))
assert(w:Cross(Vector3.zAxis).X==1)
assert(tostring(w)=="nan, 1, 2")
local t={[vector.one]=9}
assert(t[v]==nil and t[Vector3.one]==9)
local b=vector.create(5/71, .1, -5/71)
assert((5//b).X==70 and (5//b).Z==-71)
assert((vector.create(5,5,5)//b).X==70)
for i=1,110 do
 local a=vector.create(i*.334,-12.6+i/314.1,i/71)
 local b=vector.create(1/i,-7.63,i/120)
 local c=vector.cross(a,b)
 assert(vector.angle(a,b)==math.atan2(math.sqrt(vector.dot(c,c)),vector.dot(a,b)))
 assert((i//a).Z==math.floor(i/a.Z))
end
print(w)"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-700:])
            self.assertIn(b"print(Vector3.new((0/0), 1, 2))",out)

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

    def test_vector_keys_and_origins(self):
        import json
        source=b"""local a = Vector3.new(1,2,3)
local b = vector.create(1,2,3)
local c = Vector3.new(1,2,2) + Vector3.zAxis
local t = {[a] = 17}
assert(a == b and b == c)
assert(t[b] == 17 and rawget(t,c) == 17, "equal Vector3 keys")
assert(rawequal(a,b))
t[b] = 18
assert(t[c] == 18 and next(t,a) == nil)
print(a,b,c)
local saved={a,b,c}
local function later() return saved[2],a,c end
local d=Vector3.new(1,2,3)
for i=1,20000 do local tmp=d*i end
assert(t[d]==18)
print(later())
print(d)"""
        for opt in (False,True):
            rc,out=isolated.capture(source,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-450:])
            rows=[x for x in map(json.loads,out.splitlines()) if x["event"]=="output"]
            self.assertEqual([x["code"] for x in rows],[
                "print(vec, vector.create(1, 2, 3), (vec2 + Vector3.zAxis))",
                "print(vector.create(1, 2, 3), vec, (vec2 + Vector3.zAxis))",
                "print(vec3)"])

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

    def test_numeric_contracts(self):
        # This fixture also runs unmodified in Studio without any services.
        from pathlib import Path
        src=Path(__file__).with_name("numeric_contracts.luau").read_bytes()
        for optimized in (False,True):
            rc,out=isolated.capture(src,effects_only=optimized,optimize=optimized)
            self.assertEqual(rc,0,out[-550:])
            self.assertIn(b"numeric contracts passed",out)

    def test_random_range_consumption(self):
        src=b"""local r=Random.new(321)
assert(r:NextInteger(-2^31,2^31-1)==824051528)
assert(r:NextNumber()==.54545432561801255)
local a=Random.new(91)
a:NextUnitVector()
a:NextInteger(-10,10)
local b=a:Clone()
assert(a:NextInteger(-2^46+1,2^46-1)==-29551312588600)
b:NextNumber()
assert(a:NextNumber()==b:NextNumber())
assert(Random.new(0/0):NextNumber()==.20012743358005303)
assert(Random.new(321):NextInteger(-2^53,2^53)==3456322620491479)
assert(Random.new(777):NextNumber(1.1,-2.2)==.3974665121529472)"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-350:])

    def test_finite_interpolation(self):
        src=b"""local r=Random.new(123)
local a=r:Clone()
local t=a:NextNumber()
local v=r:NextNumber(-1e308,1e308)
assert(math.abs(v/1e308-(2*t-1))<1e-14)
assert(a:NextNumber()==r:NextNumber())
local curve=Instance.new("FloatCurve")
local m=Enum.KeyInterpolationMode
for _,mode in ipairs({m.Linear,m.Cubic}) do
    local lo=FloatCurveKey.new(-3e38,-3e38,mode)
    local hi=FloatCurveKey.new(3e38,3e38,mode)
    curve:SetKeys({lo,hi})
    assert(curve:GetValueAtTime(lo.Time)==lo.Value)
    assert(curve:GetValueAtTime(0)==0)
    assert(curve:GetValueAtTime(hi.Time)==hi.Value)
end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-400:])

    def test_shuffle_holes_and_result_limit(self):
        import json
        src=b"""local r=Random.new(77)
local copy=r:Clone()
local sparse=table.create(8)
sparse[1]=1
sparse[7]=7
assert(not pcall(r.Shuffle,r,sparse))
assert(r:NextNumber()==copy:NextNumber())
for _,n in ipairs({0,1,128,129}) do
    local t=table.create(n+10)
    for i=1,n do t[i]=i end
    r:Shuffle(t)
    for i=n,2,-1 do copy:NextInteger(1,i) end
    assert(r:NextNumber()==copy:NextNumber())
end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-500:])
            rows=[x for x in map(json.loads,out.splitlines()) if "shuffle_length" in x]
            self.assertEqual([x["shuffle_length"] for x in rows],[0,1,128,129])
            for x in rows[:-1]:
                self.assertEqual(sorted(x["shuffle_order"]),list(range(1,x["shuffle_length"]+1)))
            self.assertNotIn("shuffle_order",rows[-1])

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

    def test_native_array_read_sources(self):
        import json
        src=b"""local r=Random.new(10)
local a=r:NextInteger(1,1)
local b=r:NextInteger(2,2)
local c=r:NextInteger(3,3)
local t={a,b,c}
local index=table.find(t,2)
if index==2 then print("found") end
if t[1]==1 then print("first") end
local text=table.concat(t,",",2,3)
if text=="2,3" then print("joined") end
if t[3]==3 then print("last") end
local tail=table.find(t,3,3)
if tail==3 then print("suffix") end
local sep=string.char(r:NextInteger(44,44))
local one=table.concat(t,sep,2,2)
if one=="2" then print("one") end
local all=table.concat(t,sep)
if all=="1,2,3" then print("all") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            a,b,c,sep=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            results=[r.get("inputs") for r in rows if r["event"]=="condition"]
            self.assertEqual(results,[[a,b],[a],[b,c],[c],[c],[b],[a,b,c,sep]])

    def test_shuffle_cell_sources(self):
        import json
        for optimize in (False,True):
            for equal,call in ((False,"s:Shuffle(t)"),(True,"s.Shuffle(s,t)"),(True,"assert(pcall(s.Shuffle,s,t))")):
                src="""local r=Random.new(123)
local function draw(x) return r:NextInteger(x,x) end
local t={draw(1),draw(2),draw(3),draw(4),draw(5)}
local s=Random.new(3)
CALL
for i=1,5 do local a=t[i] if a>0 then print(a) end end"""
                if equal:src=src.replace("x,x","1,1")
                rc,out=isolated.capture(src.replace("CALL",call).encode(),optimize=optimize)
                self.assertEqual(rc,0,out[-350:])
                rows=list(map(json.loads,out.splitlines()))
                origins=[r["seq"] for r in rows if ":NextInteger(" in r.get("code","")]
                shuffle=next(r for r in rows if "shuffle_order" in r)
                order=shuffle["shuffle_order"]
                self.assertEqual(order,[3,2,4,5,1])
                observed=[r.get("inputs") for r in rows if r["event"]=="condition"]
                self.assertEqual(observed,[[origins[i-1],shuffle["seq"]] for i in order])
                self.assertEqual(rows[-1]["transfers"]["dropped"],0)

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

    def test_shuffle_partial_sources(self):
        import json
        for opt in (False,True):
            src=b"""local rng=Random.new(321)
local t=table.create(132,0)
t[2]=rng:NextInteger(11,11)
t[132]=rng:NextInteger(17,17)
t.head=rng:NextInteger(19,19)
local copy=table.create(132)
for ix=1,132 do copy[ix]=ix end
rng:Clone():Shuffle(copy)
local i=table.find(copy,2)
local j=table.find(copy,132)
rng:Shuffle(t)
if t[i]==11 then print("a") end
if t[j]==17 then print("b") end
if t.head==19 then print("c") end"""
            rc,out=isolated.capture(src,optimize=opt)
            rows=list(map(json.loads,out.splitlines()))
            calls=[r['seq'] for r in rows if r['event']=='call' and ':NextInteger(' in r.get('code','')]
            sf=next(r for r in rows if 'shuffle_length' in r and 'rng:' in r.get('code',''))
            obs=[r.get('inputs') for r in rows if r['event']=='condition']
            self.assertEqual(rc,0,out[-350:])
            self.assertEqual(sf["shuffle_length"],132)
            self.assertNotIn("shuffle_order",sf)
            self.assertEqual(obs,[[calls[0],sf["seq"]],[calls[1],sf["seq"]],[calls[2]]])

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

    def test_seeded_worker_retries(self):
        import json,time
        src=b"""local a=math.random()
local b=Random.new():NextNumber()
math.randomseed(1729)
print(a,b,math.random(),Random.new(123):NextNumber())
local n=0
for i=1,8000 do n+=i end
return n"""
        seed=543210987654321
        def values(raw):
            records=list(map(json.loads,raw.splitlines()))
            self.assertEqual(records[0]['replay_seed'],seed)
            return next(r["code"] for r in records if r["event"]=="output")
        rc,raw=isolated.capture(src,limit=1000,replay_seed=seed)
        self.assertEqual(rc,3,raw[-400:])
        expected=values(raw)
        rc,other=isolated.retry_effects(src,rc,raw,time.monotonic()+5)
        self.assertEqual(rc,0,other[-400:])
        self.assertTrue(json.loads(other.splitlines()[0])["effects_only"])
        self.assertEqual(values(other),expected)
        rc,fast=isolated.capture(src,compact=True,optimize=True,effects_only=True,replay_seed=seed)
        self.assertEqual(rc,0)
        self.assertEqual(values(fast),expected)
        rc,initial=isolated.collect(src,"logger-linux")
        seed=json.loads(initial.splitlines()[0])["replay_seed"]
        rc,replay=isolated.collect(src,"logger-linux",replay_seed=seed)
        self.assertEqual(values(initial),values(replay))
        for bad in (True,-1,2**53,"4"):
            with self.assertRaises(ValueError):isolated.capture(src,replay_seed=bad)

    def test_random_replay_and_origins(self):
        import json
        src=b"""local r=Random.new()
local first=r:NextNumber()
local c=r:Clone()
local arr={1,2,3,4}
r:Shuffle(arr)
local v=r:NextUnitVector()
local n=r:NextInteger(8900000000000000,8900000000999999)
local fixed=Random.new(-123.9)
local other=Random.new(nil)
assert(n>=8900000000000000 and n<=8900000000999999)
assert(first~=Random.new(1):NextNumber())"""
        seeds=None
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-500:])
            rows=[r for r in map(json.loads,out.splitlines()) if r['event']=='call']
            auto=[r['effective_seed'] for r in rows if r.get('automatic_seed')]
            self.assertEqual(len(set(auto)),2)
            self.assertTrue(all(0<=v<2**53 for v in auto))
            self.assertEqual([r['effective_seed'] for r in rows if r.get('automatic_seed') is False],[-123,1])
            if seeds is None:seeds=auto
            self.assertEqual(seeds,auto)
            first,clone,shuffle,unit,n=[next(r for r in rows if ':'+m+'(' in r['code']) for m in
                                      ('NextNumber','Clone','Shuffle','NextUnitVector','NextInteger')]
            for a,b in ((first,clone),(first,shuffle),(shuffle,unit),(unit,n)):
                self.assertIn(a['seq'],b['inputs'])
            self.assertTrue(unit['scalar_result'].startswith('Vector3.new('))
            replay=f"assert(Random.new({auto[0]}):NextNumber()=={first['scalar_result']})".encode()
            self.assertEqual(isolated.capture(replay)[0],0)
            independent=b"Random.new(123):Clone(); Random.new(); Random.new()"
            rc,out=isolated.capture(independent)
            self.assertEqual(rc,0)
            self.assertEqual([r['effective_seed'] for r in map(json.loads,out.splitlines()) if r.get('automatic_seed')],auto)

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

    def test_ui_expressions(self):
        rc,out=isolated.capture(b"""local a=UDim2.fromScale(1,1)
local b=UDim2.fromOffset(12,20)
local c=(a+b):Lerp(b,.5)
assert(c.X.Scale==.5 and c.Y.Offset==20)
print(c.X-b.X)
for i=1,1000 do c=c+b end
assert(c.X.Offset==12012)""")
        self.assertEqual(rc,0,out[-500:])
        self.assertIn(b"print(((size + size2):Lerp(size2, 0.5).X - size2.X))",out)

    def test_dynamic_buffer_arguments(self):
        import json
        src=b"""local b=buffer.create(8200)
local f=buffer.readu16
local function args(i) return b,i end
for i=0,8198,2 do f(args(i)) end
pcall(function() f(table.unpack({b})) end)
pcall(function() f(table.unpack({})) end)
while true do end"""
        for light in (False,True):
            rc,out=isolated.capture(src,limit=100000,effects_only=light)
            self.assertEqual(rc,3,out[-400:])
            item=next(x for x in json.loads(out.splitlines()[-1])["recent_builtins"] if x["name"]=="buffer.readu16")
            self.assertEqual((item["calls"],item["range_calls"],item["sequential"]),(4102,4100,4099))
            self.assertEqual((item["distinct_offsets"],item["block_new_offsets"]),(4100,4))
            self.assertEqual((item["block_count"],item["block_low"],item["block_high"],item["block_adjacent"]),(4,8192,8198,3))

    def test_buffer_range_counts(self):
        import json
        source=b"""local b=buffer.create(20)
local f=buffer.readu16
for i=0,18,2 do f(b,i) end
for i=1,100 do f(b,4) end
pcall(function() f(b,19) end)
pcall(function() f(b,-1) end)
pcall(function() f(b) end)
while true do end"""
        for light in (False,True):
            rc,out=isolated.capture(source,limit=10000,effects_only=light)
            self.assertEqual(rc,3,out[-400:])
            counts=json.loads(out.splitlines()[-1])["recent_builtins"]
            item=next(x for x in counts if x["name"]=="buffer.readu16")
            self.assertEqual((item["calls"],item["range_calls"],item["sequential"]),(113,110,9))
            self.assertEqual((item["min_offset"],item["max_offset"],item["max_length"]),(0,18,20))
            self.assertTrue(0<item["last_expansion"]<item["last_step"])
            self.assertEqual(item["distinct_offsets"],10)
            self.assertEqual(item["last_new_offset"],item["last_expansion"])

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

    def test_ui_scale_precision(self):
        rc,out=isolated.capture(b"""local function f32(x) return (string.unpack("<f",string.pack("<f",x))) end
local x=UDim.new(0.1,-3.75)
local y=UDim.new(0.2,5.25)
assert(x.Scale==f32(0.1) and x.Offset==-3 and y.Offset==5)
assert((x+y).Scale==f32(x.Scale+y.Scale))
local a=UDim2.new(x,y)
local b=UDim2.fromScale(0.75,0.125)
assert(a.X==x and a.Y==y and a.Width==x and a.Height==y)
assert(a:Lerp(b,0.5).X.Scale==0.42499998211860657)
assert(UDim.new(1,math.huge).Offset==-2147483648)
assert(UDim.new(0,0/0).Offset==-2147483648)
assert(UDim.new(0,20000001).Offset==20000001)
assert((-UDim.new(0,-2147483648)).Offset==-2147483648)
assert((UDim.new(0,2147483647)+UDim.new(0,10)).Offset==-2147483639)
assert(UDim2.new(x)==UDim2.new(x,UDim.new()))
assert(UDim2.fromScale(x,.5)==UDim2.new(0,0,.5,0))
assert(tostring(-UDim2.new(x,y))=="{-0.100000001, 3}, {-0.200000003, -5}")""")
        self.assertEqual(rc,0,out[-450:])

    def test_notification_queue(self):
        src=b"""local f=Instance.new("Frame")
local p=Instance.new("Path2D",f)
local q=Instance.new("Path2D",f)
local s=""
local sig=p.ControlPointChanged
local function mark(k)s=s..k end
local a=sig:Connect(function()mark("A")end)
task.spawn(function()sig:Wait() mark("1")end)
sig:Connect(function()mark("B")end)
local once=sig:Once(function()mark("O")end)
local drop=sig:Connect(function()mark("X")end)
q.ControlPointChanged:Connect(function()mark("Q")end)
p:SetControlPoints({})
q:SetControlPoints({})
q:Destroy()
task.defer(function()mark("D")end)
p:SetControlPoints({})
drop:Disconnect()
assert(s=="" and not once.Connected)
task.wait()
assert(s=="OB1AQDBA",s)
p.Parent=nil
assert(not pcall(p.InsertControlPoint,p,1,Path2DControlPoint.new()))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-500:])
            self.assertNotIn(b'"event":"callback_error"',out)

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

    def test_path_parametric_samples(self):
        src=b"""local frame=Instance.new("Frame")
frame.Size=UDim2.fromOffset(320,180)
local p=Instance.new("Path2D",frame)
local P,U=Path2DControlPoint.new,UDim2.fromOffset
local a,b,c=P(U(0,0)),P(U(30,40)),P(U(30,140))
p:SetControlPoints({a,b,c})
assert(p:GetTangentOnCurve(.25)==Vector2.new(30,40))
assert(p:GetTangentOnCurve(.5)==Vector2.new(0,100))
p.Closed=true
assert(p:GetTangentOnCurve(.9)==Vector2.new(-30,-140))
assert(p:GetPositionOnCurve(.9)==UDim2.fromScale(.028125017881393433,.23333349823951721))
p.Closed=false
p:SetControlPoints({a,a,b})
assert(p:GetTangentOnCurve(.2)==Vector2.zero)
p:SetControlPoints({a,P(U(100,20),U(-30,80),U(0,0))})
assert(p:GetTangentOnCurve(.3)==Vector2.new(116,91.999992370605469))
p:SetControlPoints({P(U(10,5),U(0,0),U(20,90)),P(U(150,55),U(-40,-80),U(0,0))})
assert(p:GetTangentOnCurve(.37)==Vector2.new(152.1300048828125,-27.813018798828125))
assert(p:GetPositionOnCurve(.37)==UDim2.fromScale(.16180220246315002,.2190040796995163))
frame:Destroy()"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-480:])

    def test_path_arc_samples(self):
        src=b"""local frame=Instance.new("Frame")
frame.Size=UDim2.fromOffset(320,180)
local path=Instance.new("Path2D",frame)
local P,U=Path2DControlPoint.new,UDim2.fromOffset
local a,b,c=P(U(0,0)),P(U(30,40)),P(U(30,140))
path:SetControlPoints({a,b,c})
assert(path:GetPositionOnCurveArcLength(.25)==UDim2.fromScale(.0703125,.1666666716337204))
assert(path:GetTangentOnCurveArcLength(.25)==Vector2.new(30,40))
assert(path:GetTangentOnCurveArcLength(.5)==Vector2.new(0,100))
path.Closed=true
assert(path:GetTangentOnCurveArcLength(.9)==Vector2.new(-30,-140))
path.Closed=false
path:SetControlPoints({a,a,b})
assert(path:GetTangentOnCurveArcLength(.2)==Vector2.new(30,40))
path:SetControlPoints({a,a})
assert(path:GetTangentOnCurveArcLength(.5)==Vector2.zero)
path:SetControlPoints({P(U(10,5),U(0,0),U(20,90)),P(U(150,55),U(-40,-80),U(0,0))})
local v=path:GetTangentOnCurveArcLength(.37)
assert(v==Vector2.new(154.25418090820312,-33.07794189453125))
local pos=path:GetPositionOnCurveArcLength(1)
assert(pos==UDim2.fromScale(.46874922513961792,.30555298924446106))
assert(path:GetTangentOnCurveArcLength(1)==Vector2.new(120.00046539306641,239.99774169921875))
path:SetControlPoints({a,P(U(100,20),U(-30,80),U(0,0))})
assert(path:GetLength()==141.23834228515625)
assert(path:GetTangentOnCurveArcLength(.3)==Vector2.new(123.89933013916016,127.5469970703125))
path:SetControlPoints({a,P(U(100,0),U(-85,0),U(0,0))})
assert(path:GetPositionOnCurveArcLength(1).X.Scale==.31250473856925964)
-- A stationary midpoint must not propagate NaN from inverse speed.
path:SetControlPoints({P(U(0,0),U(0,0),U(100,0)),P(U(100,0),U(-100,0),U(0,0))})
local mid=path:GetPositionOnCurveArcLength(.5)
assert(mid.X.Scale>=0 and mid.X.Scale<=1)
frame:Destroy()"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-480:])

    def test_path_geometry(self):
        rc,out=isolated.capture(b"""local frame=Instance.new("Frame")
frame.Size=UDim2.fromOffset(200,100)
local p=Instance.new("Path2D",frame)
assert(p:GetLength()==0 and #p:GetControlPoints()==0 and not p.Closed)
assert(not pcall(p.GetPositionOnCurve,p,0.5))
local function point(x,y) return Path2DControlPoint.new(UDim2.fromOffset(x,y)) end
local a,b,c=point(0,0),point(30,0),point(30,40)
p:SetControlPoints({a,b,c})
assert(p:GetLength()==70 and p:GetControlPoint(2)==b)
local rect=p:GetBoundingRect()
assert(rect.Min==Vector2.new(-1,-1) and rect.Max==Vector2.new(31,41))
p.Thickness=0
assert(p:GetBoundingRect().Max==Vector2.new(30,40))
assert(p:GetPositionOnCurve(0.5)==UDim2.fromScale(.15,0))
assert(p:GetPositionOnCurveArcLength(0.5)==UDim2.fromScale(.15,.05))
assert(p:GetTangentOnCurve(0)==Vector2.new(30,0))
assert(p:GetTangentOnCurveArcLength(1)==Vector2.new(0,40))
p.Closed=true
assert(p:GetLength()==120 and p:GetPositionOnCurve(1)==a.Position)
local ok,reason=pcall(function() p.SelectedControlPoint=99 end)
assert(not ok and reason:find("lacking capability RobloxScript",1,true))
assert(not pcall(function() return p.SelectedControlPoint end))
assert(p:GetControlPoint(3)==c)
local clone=p:Clone()
assert(not pcall(clone.GetLength,clone))
clone.Parent=frame
clone:RemoveControlPoint(3)
assert(clone:GetLength()==30 and p:GetLength()==120)
clone:InsertControlPoint(3,c)
clone:UpdateControlPoint(3,b)
assert(clone:GetControlPoint(3)==b)
assert(not pcall(p.GetControlPoint,p,0))
assert(not pcall(p.SetControlPoints,p,{b,0}))
-- Studio retains the converted prefix and the previously cached length.
local list=p:GetControlPoints()
assert(#list==1 and list[1]==b and p:GetLength()==120)
list[1]=c
assert(p:GetControlPoint(1)==b)
p:SetControlPoints({a,Path2DControlPoint.new(UDim2.fromScale(1,0))})
assert(p:GetLength()==200)
frame.Size=UDim2.fromOffset(300,100)
assert(p:GetLength()==200)
p:SetControlPoints(p:GetControlPoints())
assert(p:GetLength()==300)
local h=UDim2.fromOffset(0,40)
p:SetControlPoints({Path2DControlPoint.new(a.Position,UDim2.new(),h),Path2DControlPoint.new(b.Position,h,UDim2.new())})
assert(p:GetPositionOnCurve(0.5)==UDim2.fromScale(.05,.3))""")
        self.assertEqual(rc,0,out[-550:])

    def test_path_call_values(self):
        import json
        src=b"""local f=Instance.new("Frame")
f.Size=UDim2.fromOffset(100,200)
local path=Instance.new("Path2D",f)
local pt,d=Path2DControlPoint.new,UDim2.fromOffset
path:SetControlPoints({pt(d(0,0)),pt(d(50,100))})
local p=path:GetPositionOnCurve(.5)
local v=path:GetTangentOnCurveArcLength(.5)
f:Destroy()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=[e for e in map(json.loads,out.splitlines()) if e['event']=='call' and 'OnCurve' in e.get('code','')]
        self.assertEqual([e.get('scalar_result') for e in rows],
                         ['UDim2.new(0.25, 0, 0.25, 0)','Vector2.new(50, 100)'])

    def test_path_displacement_and_stationary_points(self):
        # Independent Studio measurements, including a sharply reversing segment.
        src=b"""local f=Instance.new("Frame")
local path=Instance.new("Path2D",f)
local pt,d=Path2DControlPoint.new,UDim2.fromScale
local function sample(i,j)
    f.Size=UDim2.fromOffset(157+i*2,240+i)
    local function at(j)
        local k=i*j
        local a=d((k%31)/17,(k%29)/33)
        local b=d((k%7)/14-.19,(k%13)/23-.31)
        local c=d((k%11)/15-.67,(k%23)/41-.17)
        return pt(a,j%4==1 and d(0,0) or b,j%3==0 and d(0,0) or c)
    end
    path:SetControlPoints({at(j),at(j+1)})
    return path:GetLength(),path:GetTangentOnCurveArcLength(1)
end
local length,tangent=sample(50,2)
assert(length==361.34136962890625)
assert(tangent==Vector2.new(-41.708740234375,9.0001201629638672))
local n,v=sample(19,4)
assert(n==158.45622253417969)
assert(v==Vector2.new(-441.28948974609375,-254.11328125))
f:Destroy()"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-400:])

    def test_path_signed_and_tiny_rectangles(self):
        rc,out=isolated.capture(b"""local f=Instance.new("Frame")
local z=Instance.new("UIScale",f)
local p=Instance.new("Path2D",f)
local P=Path2DControlPoint.new
local pts={P(UDim2.fromOffset(10,5)),P(UDim2.new(1,10,0,5))}
f.Size=UDim2.fromOffset(-200,100)
p:SetControlPoints(pts)
assert(f.AbsoluteSize.X==-200 and p:GetLength()==200)
assert(p:GetPositionOnCurve(0)==UDim2.fromScale(.05,.05))
z.Scale=-2
assert(z.Scale==Vector2.new(1e-7,0).X)
p:SetControlPoints(pts)
assert(p:GetPositionOnCurve(0)==UDim2.fromOffset(9,5))
z.Scale=.0001
p:SetControlPoints(pts)
assert(p:GetPositionOnCurve(0)==UDim2.fromScale(500,500))
f:Destroy()""")
        self.assertEqual(rc,0,out[-300:])

    def test_path_offsets_in_scaled_frame(self):
        rc,out=isolated.capture(b"""local frame=Instance.new("Frame")
frame.Size=UDim2.fromOffset(100,200)
Instance.new("UIScale",frame).Scale=2
local path=Instance.new("Path2D",frame)
local P=Path2DControlPoint.new
assert(frame.AbsoluteSize==Vector2.new(200,400))
path:SetControlPoints({P(UDim2.fromOffset(10,20)),P(UDim2.new(.25,-10,.125,10))})
assert(path:GetLength()==50)
assert(path:GetPositionOnCurve(.5)==UDim2.fromScale(.125,.1))
assert(path:GetTangentOnCurve(.5)==Vector2.new(30,40))
path:SetControlPoints({P(UDim2.new(),UDim2.new(),UDim2.fromOffset(15,30)),P(UDim2.fromOffset(50,0))})
assert(path:GetTangentOnCurve(0)==Vector2.new(30,60))
frame:Destroy()""")
        self.assertEqual(rc,0,out[-300:])

    def test_path_studio_length(self):
        rc,out=isolated.capture(b"""local frame=Instance.new("Frame")
frame.Size=UDim2.fromOffset(300,400)
local path=Instance.new("Path2D",frame)
local P,U=Path2DControlPoint.new,UDim2.fromOffset
for n,expected in pairs({[1]=1.9999520778656006,[100]=199.99969482421875,[1000]=1999.999267578125,[8192]=16383.9990234375}) do
    local a,b=P(U(0,0),U(0,0),U(0,n)),P(U(n,0),U(0,n),U(0,0))
    path:SetControlPoints({a,b})
    assert(path:GetLength()==expected)
    local mid=path:GetPositionOnCurveArcLength(.5)
    -- Chord length and integrated speed differ slightly on curved segments.
    assert(math.abs(mid.X.Scale-n/600)<1e-5)
end
path:SetControlPoints({P(U(0,0),U(0,0),U(160,0)),P(U(100,0),U(-160,0),U(0,0))})
assert(path:GetLength()==100)
path.Parent=nil
assert(path:GetLength()==100)
path:SetControlPoints({P(U(0,0)),P(U(1,1))})
assert(not pcall(path.GetLength,path))
path:Destroy()
frame:Destroy()""")
        self.assertEqual(rc,0,out[-400:])

    def test_geometry_uncertainty(self):
        import json
        src=b"""local p=Instance.new("Path2D",Instance.new("Frame"))
local n=p:GetLength()
if type(n)=="number" then error("estimated path") end
"""
        rc,out=isolated.collect(src+b'loadstring("return 123")',"logger-linux",local_source=False)
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual(rc,1)
        self.assertTrue(rows[0]['opaque_geometry'])
        self.assertIn('estimated path',rows[0]['approximate_run']['message'])
        self.assertEqual(sum(r['event']=='start' for r in rows),1)
        self.assertEqual([r['preview'] for r in rows if r['event']=='blocked'],['return 123'])
        rc,out=isolated.collect(src+b'print("other")',"logger-linux")
        self.assertEqual(rc,1)
        self.assertNotIn(b'print("other")',out)
        self.assertEqual(json.loads(out.splitlines()[0])['opaque_retry'],'return')

    def test_dimension_observations(self):
        import json
        rc,out=isolated.capture(b"""local a=UDim.new(0.25,-0.75)
local b=UDim.new(0.5,8)
assert(1/a.Offset==math.huge)
local c=a+b
assert(c.Scale==0.75 and c.Offset==8 and c~=b)
local d=UDim2.new(a,b)
local e=UDim2.fromOffset(4,12)
local frame=Instance.new("Frame")
frame.Size=d
frame.Position=e
local f=d:Lerp(e,0.5)
assert(f.Y.Offset==10 and f.X.Scale==0.125)
for i=1,40 do assert((c-b)==a) end""")
        self.assertEqual(rc,0,out[-500:])
        rows=[r for r in map(json.loads,out.splitlines()) if r['event']=='calculation']
        add=next(r for r in rows if r['code']=='(dimension + dimension2)')
        self.assertFalse(any('UDim2.new(' in r['code'] and ' == ' in r['code'] for r in rows))
        self.assertEqual(add['scalar_result'],'UDim.new(0.75, 8)')
        self.assertEqual(len(add['inputs']),2)
        self.assertTrue(any(r.get('scalar_result')=='UDim2.new(0.125, 2, 0.25, 10)' for r in rows))
        self.assertTrue(any(r['code'].endswith('.Y.Offset') and r['scalar_result']=='10' for r in rows))
        self.assertEqual(sum(bool(r.get('sample_limit')) for r in rows),2)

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

    def test_health_limits_and_signals(self):
        import json
        src=b"""local h=Instance.new("Humanoid")
assert(h.Health==100 and h.MaxHealth==100)
local changes,observed,named={},{},0
h.Changed:Connect(function(k) table.insert(changes,k) end)
h.HealthChanged:Connect(function(v)
    assert(v==h.Health and v<=h.MaxHealth)
    table.insert(observed,v)
end)
h:GetPropertyChangedSignal("Health"):Connect(function() named+=1 end)
h.MaxHealth=200
h.Health=155
h.MaxHealth=80
assert(h.Health==155 and named==1)
h.Health=500
h.MaxHealth=90
assert(h.Health==80 and #observed==2 and named==2)
assert(observed[1]==155 and observed[2]==80 and #changes==5)
local copy=h:Clone()
assert(copy.Health==80 and copy.MaxHealth==90)
copy.Health=-5
assert(copy.Health==0 and h.Health==80 and #observed==2)
local seen
task.spawn(function() seen=h.HealthChanged:Wait() end)
h.Health=85.25
task.wait()
assert(seen==85.25 and named==3)
h.Health={}
h.Health={}
assert(h.Health==0 and named==4 and #observed==4 and observed[4]==0)"""
        for light in (False,True):
            rc,out=isolated.capture(src,effects_only=light)
            self.assertEqual(rc,0,out[-700:])
            self.assertTrue(any(r.get("scalar_result")=="85.25" for r in map(json.loads,out.splitlines())))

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

    def test_gui_aspect_constraint(self):
        src=b"""local p=Instance.new("Frame")
p.Size=UDim2.fromOffset(400,300)
local f=Instance.new("Frame",p)
f.Size=UDim2.fromOffset(160,60)
f.AnchorPoint=Vector2.new(.5,.5)
f.Position=UDim2.fromScale(.5,.5)
local a=Instance.new("UIAspectRatioConstraint",f)
assert(a.AspectType==Enum.AspectType.FitWithinMaxSize)
assert(a.DominantAxis==Enum.DominantAxis.Width and a.AspectRatio==1)
assert(f.AbsoluteSize==Vector2.new(60,60) and f.AbsolutePosition==Vector2.new(170,120))
a.AspectRatio=2
assert(f.AbsoluteSize==Vector2.new(120,60))
a.AspectType="ScaleWithParentSize"
assert(f.AbsoluteSize==Vector2.new(160,80))
a.DominantAxis="Height"
a.AspectRatio=4
assert(f.AbsoluteSize==Vector2.new(240,60) and f.AbsolutePosition==Vector2.new(80,120))
a.AspectType="FitWithinMaxSize"
assert(f.AbsoluteSize==Vector2.new(160,40))
a.AspectType="ScaleWithParentSize"
a.AspectRatio=2
f.Size=UDim2.fromScale(.5,.5)
local scale=Instance.new("UIScale",f)
scale.Scale=1.5
assert(f.AbsoluteSize==Vector2.new(450,225) and f.AbsolutePosition==Vector2.new(-25,37.5))
local list=Instance.new("UIListLayout",p)
assert(list.AbsoluteContentSize==Vector2.new(450,225))
a.AspectType="FitWithinMaxSize"
assert(f.AbsoluteSize==Vector2.new(300,150) and list.AbsoluteContentSize==f.AbsoluteSize)
assert(not pcall(function() a.AspectRatio=0 end))
assert(not pcall(function() a.AspectRatio=-1 end))
assert(a.AspectRatio==2)
a.AspectRatio=1.23
assert(a.AspectRatio==1.2300000190734863)
local root=Instance.new("Frame")
root.Size=UDim2.fromOffset(397,269)
for i=1,2 do
    local child=Instance.new("Frame",root)
    child.Size=UDim2.fromOffset(160,60)
    local ratio=Instance.new("UIAspectRatioConstraint")
    ratio.AspectRatio=2
    local bounds=Instance.new("UISizeConstraint")
    bounds.MaxSize=Vector2.new(90,100)
    if i==1 then ratio.Parent=child end
    bounds.Parent=child
    if i==2 then ratio.Parent=child end
    assert(child.AbsoluteSize==Vector2.new(90,45))
    bounds.MaxSize=Vector2.new(200,200)
    bounds.MinSize=Vector2.new(140,20)
    assert(child.AbsoluteSize==Vector2.new(120,60))
    bounds.MinSize=Vector2.zero
    bounds.MaxSize=Vector2.new(80,35)
    ratio.AspectType="ScaleWithParentSize"
    assert(child.AbsoluteSize==Vector2.new(80,40))
end"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-600:])

    def test_gui_insets_and_size_constraints(self):
        src=b"""local root=Instance.new("Frame")
root.Size=UDim2.fromOffset(400,200)
local pad=Instance.new("UIPadding",root)
assert(pad.PaddingTop==UDim.new())
pad.PaddingLeft=UDim.new(.125,10)
pad.PaddingRight=UDim.new(.25,0)
pad.PaddingTop=UDim.new(0,10)
pad.PaddingBottom=UDim.new(0,20)
local child=Instance.new("Frame",root)
child.Size=UDim2.fromScale(1,1)
assert(root.AbsoluteSize==Vector2.new(400,200))
assert(child.AbsoluteSize==Vector2.new(240,170))
assert(child.AbsolutePosition==Vector2.new(60,10))
local bounds=Instance.new("UISizeConstraint",child)
bounds.MinSize=Vector2.new(100,180)
bounds.MaxSize=Vector2.new(200,300)
assert(not pcall(function() bounds.MaxSize=Vector2.new(15,10) end))
assert(child.AbsoluteSize==Vector2.new(200,180))
local list=Instance.new("UIListLayout",root)
list.HorizontalAlignment="Center"
assert(list.AbsoluteContentSize==Vector2.new(200,180))
assert(child.AbsolutePosition==Vector2.new(80,10))
bounds.MaxSize=Vector2.new(150,300)
assert(child.AbsolutePosition==Vector2.new(105,10))
pad.PaddingLeft=UDim.new(0,0)
assert(child.AbsolutePosition==Vector2.new(75,10))
local clone=root:Clone()
assert(clone.Frame.AbsolutePosition==child.AbsolutePosition)
bounds:Destroy()
assert(child.AbsoluteSize==Vector2.new(300,170))
pad.Parent=nil
assert(child.AbsoluteSize==root.AbsoluteSize)
assert(clone.Frame.AbsoluteSize==Vector2.new(150,180))"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-600:])

    def test_gui_text_size_constraint(self):
        src=b"""local c=Instance.new("UITextSizeConstraint")
assert(c.MinTextSize==1 and c.MaxTextSize==100)
for _,k in ipairs({"MinTextSize","MaxTextSize"}) do
    for _,pair in ipairs({{-3,1},{1.99,1},{17.75,17},{"24.5",24},{101,100},
                         {2147483647,100},{2147483648,1},{"wrong",1},{true,1},{Vector2.one,1}}) do
        c[k]=pair[1]
        assert(c[k]==pair[2])
    end
end
c.MaxTextSize=40
c.MinTextSize=35
c.MaxTextSize=34
assert(c.MinTextSize==35 and c.MaxTextSize==34)
c.MinTextSize=42
local copy=c:Clone()
assert(copy.MinTextSize==42 and copy.MaxTextSize==34)
c.MaxTextSize=nil
assert(c.MinTextSize==42 and c.MaxTextSize==1)
local changes=0
c:GetPropertyChangedSignal("MinTextSize"):Connect(function() changes+=1 end)
c.MinTextSize=42.5
c.MinTextSize=nil
assert(c.MinTextSize==1 and changes==1)"""
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-600:])

    def test_gui_list_snapshot(self):
        rc,out=isolated.capture(b"""local p=Instance.new("Frame")
local l=Instance.new("UIListLayout",p)
local scale=Instance.new("UIScale",p)
assert(l.SortOrder==Enum.SortOrder.Name and l.Padding==UDim.new(0,0))
l.SortOrder=Enum.SortOrder.LayoutOrder
assert(p.Visible and p.LayoutOrder==0 and p.Size==UDim2.new())
p.Size=UDim2.fromOffset(100,100)
assert(p.AnchorPoint==Vector2.zero and p.SizeConstraint==Enum.SizeConstraint.RelativeXY)
local items={}
for i=1,220 do
    local f=Instance.new("Frame",p)
    f.Size=UDim2.fromOffset(10,2)
    items[i]=f
end
for i,f in ipairs(items) do
    assert(f.AbsolutePosition.Y==(i-1)*2)
    assert(l.AbsoluteContentSize.Y==440)
end
local a,b=items[1],items[2]
a.Parent=nil
a.Parent=p
assert(a.AbsolutePosition.Y==438 and b.AbsolutePosition.Y==0)
a.LayoutOrder=-1
assert(b.AbsolutePosition.Y==2)
a.Visible=false
assert(b.AbsolutePosition.Y==0 and l.AbsoluteContentSize.Y==438)
a.Visible=true
scale.Scale=2
assert(b.AbsolutePosition.Y==4)
l.SortOrder=Enum.SortOrder.Name
a.Name="A"
assert(b.AbsolutePosition.Y==4)
a.Name="Z"
assert(b.AbsolutePosition.Y==0)
a:Destroy()
assert(l.AbsoluteContentSize.Y==876)
assert(not pcall(function() b.AbsolutePosition=Vector2.zero end))
p:ClearAllChildren()
assert(l.AbsoluteContentSize==Vector2.zero)""")
        self.assertEqual(rc,0,out[-600:])
        self.assertIn(b'"scalar_result":"Vector2.new(10, 440)"',out)

    def test_gui_layout(self):
        rc,out=isolated.capture(b"""local p=Instance.new("Frame")
p.Size=UDim2.fromOffset(300,200)
local a=Instance.new("Frame",p)
a.Size=UDim2.new(.5,0,0,40)
a.LayoutOrder=2
local b=Instance.new("Frame",p)
b.Size=UDim2.fromOffset(80,50)
local layout=Instance.new("UIListLayout",p)
layout.Padding=UDim.new(0,10)
layout.VerticalAlignment=Enum.VerticalAlignment.Center
layout.HorizontalAlignment=Enum.HorizontalAlignment.Center
assert(a.AbsoluteSize.X==150 and a.AbsolutePosition.X==75)
assert(layout.AbsoluteContentSize==Vector2.new(150,100))
assert(layout.SortOrder==Enum.SortOrder.Name)
assert(a.AbsolutePosition.Y==50 and b.AbsolutePosition.Y==100)
layout.SortOrder=Enum.SortOrder.LayoutOrder
assert(b.AbsolutePosition.Y==50 and a.AbsolutePosition.Y==110)
layout.SortOrder=Enum.SortOrder.Name
assert(b.AbsolutePosition.Y==50 and a.AbsolutePosition.Y==110)
b.Visible=false
assert(a.AbsolutePosition.Y==80 and layout.AbsoluteContentSize.Y==40)
layout.Parent=nil
a.AnchorPoint=Vector2.new(.5,.5)
a.Position=UDim2.fromScale(.5,.5)
assert(a.AbsolutePosition.X==75)
p.Rotation=30
a.Rotation=-45
assert(a.AbsoluteRotation==-45)
p.Parent=Instance.new("ScreenGui")
assert(a.AbsoluteRotation==-15)
a.Parent=nil
assert(a.AbsoluteRotation==-45)""")
        self.assertEqual(rc,0,out[-500:])

    def test_nested_gui_scale(self):
        rc,out=isolated.capture(b"""local p=Instance.new("Frame")
p.Size=UDim2.fromOffset(400,200)
local a=Instance.new("Frame",p)
a.Size=UDim2.fromScale(.5,.25)
a.SizeConstraint=Enum.SizeConstraint.RelativeXX
a.Position=UDim2.fromScale(.5,.5)
a.AnchorPoint=Vector2.new(.5,.5)
local scale=Instance.new("UIScale",a)
scale.Scale=.5
assert(a.AbsoluteSize==Vector2.new(100,50))
assert(a.AbsolutePosition==Vector2.new(150,75))
local b=Instance.new("Frame",a)
b.Size=UDim2.new(1,20,0,40)
b.SizeConstraint=Enum.SizeConstraint.RelativeYY
b.Position=UDim2.fromOffset(10,20)
local inner=Instance.new("UIScale",b)
inner.Scale=2
assert(b.AbsoluteSize==Vector2.new(120,40))
assert(b.AbsolutePosition==Vector2.new(155,85))
scale.Parent=nil
assert(b.AbsoluteSize==Vector2.new(240,80))""")
        self.assertEqual(rc,0,out[-512:])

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

    def test_vector_component_precision_and_special_values(self):
        src=b"""for _,V in ipairs({Vector2,Vector3}) do
 local a,b=V.new(0/0,4),V.new(3,0/0)
 for _,v in ipairs({a:Min(b),a:Max(b)}) do assert(v.X==3 and v.Y~=v.Y) end
 local x,y=V.new(-0.0,0),V.new(0,-0.0)
 for _,v in ipairs({x:Min(y),x:Max(y)}) do assert(1/v.X==math.huge and 1/v.Y==-math.huge) end
 local inf=V.new(math.huge,-math.huge)
 assert(inf:FuzzyEq(inf) and not inf:FuzzyEq(V.zero) and not V.zero:FuzzyEq(inf))
 assert(V.new(true,false)==V.zero and V.new("8","test")==V.new(8,0))
 assert(V.xAxis:Angle(-V.xAxis)==math.pi and V.xAxis:Angle(V.new(-1,1e-10))==math.pi)
 assert(not pcall(V.xAxis.Angle,V.xAxis,V.yAxis,nil))
end
assert(not pcall(Vector2.xAxis.Angle,Vector2.xAxis,Vector2.yAxis,1))
assert(Vector2.xAxis:Angle(-Vector2.yAxis,true)<0)
assert((Vector2.new(0,-98765.43)/7).Y==-14109.34765625)
local x,y=Vector2.new(.7,-.7),Vector2.new(.1,.1)
assert((x//.1).X==7 and (x//y).X==7 and (.7//y).X==7)
assert((Vector3.new(.7,0,0)//.1).X==6)
assert(Vector2.new(1e-19,-2e-19).Unit.X==0.49999997019767761)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-500:])

    def test_integer_vector_values(self):
        src=b"""for d,V in ipairs({Vector2int16,Vector3int16}) do
 local n=V.new
 local a,b=n(7,-9,11),n(-2,2,3)
 local low=n(-32768,32767,-1)
 assert(type(a)=="userdata" and typeof(a)=="Vector"..(d+1).."int16")
 assert(tostring(a)==(d==1 and "7, -9" or "7, -9, 11"))
 assert(a==n(7,-9,11) and not rawequal(a,n(7,-9,11)))
 assert(n()==n(0,0,0) and n("4",true,{})==n(4))
 assert(n(3.75,-2.75,65537)==n(3,-2,1))
 assert(n(32768,-32769,-1)==low and n(1e12,-1e12,math.huge)==n())
 assert(a.X==a.x and a.Y==a.y and (d==1 or a.z==11))
 assert(not pcall(function()a.X=9 end) and not pcall(function()return a.Magnitude end))
 assert(not pcall(function()return a//b end) and not pcall(function()return a+1 end))
 assert(-low==n(-32768,-32767,1) and low+b==n(32766,-32767,2))
 assert(low-b==n(-32766,32765,-4) and low*b==n(0,-2,-3))
 assert(a*1.75==(d==1 and n(12,-15) or a) and 1.75*a==a*1.75)
 assert(a*0.9999999999==a and n(16777217,3.999999999,65538.99999999)==n(1,3,2))
 assert(n(32767,32765,32763)*32767==(d==1 and n() or n(1,3,5)))
 local ok,q=pcall(function()return a/0 end)
 assert((d==1 and not ok) or (d==2 and ok and q==n()))
 assert(a/b==n(-3,-4,3) and a/1.75==n(4,-5,6) and 31/a==n(4,-3,2))
 assert(low/-1==-low and low/n(-1,-1,-1)==-low)
 assert(a*(d==1 and Vector2.one or Vector3.one)==n())
end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-500:])

    def test_vector_legacy_members(self):
        rc,out=isolated.capture(b"""local v=Vector3.new(3,0,4)
assert(v.x==3 and v.y==0 and v.z==4 and v.magnitude==5 and v.unit==v.Unit)
assert(v:isClose(v) and v.isClose(v,v))
assert(v:lerp(Vector3.zero,0.5)==v*0.5)
assert(Vector3.min(v,Vector3.one)==Vector3.new(1,0,1))
local a=Vector2.new(0,3)
assert(a.x==0 and a.y==3 and a.unit==Vector2.yAxis)
assert(a.lerp(a,Vector2.zero,1)==Vector2.zero)
assert(Vector2.max(a,Vector2.one)==Vector2.new(1,3))
assert(not pcall(Vector2.max,v,a))""")
        self.assertEqual(rc,0,out[-600:])

    def test_part_visual_and_physical_size(self):
        import json
        src=b"""local p=Instance.new("Part")
assert(p.CustomPhysicalProperties==nil)
p.Material=Enum.Material.Plastic
p.CustomPhysicalProperties=PhysicalProperties.new(1,0,0)
p.Size=Vector3.new(0.01,2,3)
assert(p.Size==Vector3.new(0.01,2,3))
assert(p.ExtentsSize==Vector3.new(0.05,2,3))
assert(math.abs(p.Mass-0.3)<1e-6)
p.Size=Vector3.new(0,5000,2)
assert(p.Size==Vector3.new(0.001,2048,2))
assert(p.ExtentsSize==Vector3.new(0.05,2048,2))
p.Size=Vector3.new(8,4,6)
p.Shape=Enum.PartType.Ball
assert(p.ExtentsSize==Vector3.new(4,4,4))
p.Shape=Enum.PartType.Cylinder
assert(p.ExtentsSize==Vector3.new(8,4,4))
p.CustomPhysicalProperties=nil
assert(p.CurrentPhysicalProperties==PhysicalProperties.new(Enum.Material.Plastic))
assert(not pcall(function() p.Mass=1 end))
assert(not pcall(function() p.Shape=Enum.Material.Wood end))
assert(not pcall(function() p.Size=Vector2.one end))
assert(p:Clone().Size==p.Size)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-600:])
            rows=list(map(json.loads,out.splitlines()))
            mass=next(r for r in rows if r["event"]=="read" and ".Mass " in r["code"])
            self.assertAlmostEqual(float(mass["scalar_result"]),.3,places=6)
            deps=[r["code"] for r in rows if r["seq"] in mass["inputs"]]
            self.assertTrue(any(".Size =" in line for line in deps))
            self.assertTrue(any(".CustomPhysicalProperties =" in line for line in deps))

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


    def test_cross_write_byte_history(self):
        import json
        src=b"""local x=buffer.create(8)
buffer.writeu32(x,0,0x10203040)
buffer.writeu32(x,4,0x50607080)
local a=buffer.readu32(x,2)
local b=buffer.readu32(x,1)
buffer.writeu8(x,2,99)
local c=buffer.readu32(x,1)
local y=buffer.create(8)
local d=buffer.readu32(y,0)
buffer.copy(y,0,x,0,4)
buffer.fill(y,1,5,2)
local e=buffer.readu32(y,0)
print(a,b,c,d,e)
while true do end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,limit=12000,optimize=opt,effects_only=True,branch_window=True,retain_inputs=True)
            self.assertEqual(rc,3,out[-160:])
            h=json.loads(out.splitlines()[-1])["byte_history"]
            self.assertEqual(h["reads"],5)
            self.assertEqual(h["copies"],[dict(step=h["recent"][4]["writers"][0],
                                               source_created=h["recent"][0]["created"])])
            a,b,c,d,e=[r["writers"] for r in h["recent"]]
            first,second=a[0],a[2]
            self.assertTrue(0<first<second)
            self.assertEqual(a,[first,first,second,second])
            self.assertEqual(b,[first,first,first,second])
            self.assertEqual(c,[first,c[1],first,second])
            self.assertGreater(c[1],second)
            self.assertEqual(d,[None]*4)
            self.assertEqual(e,[e[0],e[1],e[1],e[0]])
            self.assertTrue(c[1]<e[0]<e[1])
        rc,out=isolated.capture(src,limit=12000,effects_only=True,branch_window=True)
        self.assertNotIn(b'"byte_history"',out)

    def test_byte_history_pages_and_invalidations(self):
        import json
        src=b"""local a=buffer.create(520)
local b=buffer.create(70000)
buffer.writestring(a,254,"abcd")
buffer.writeu16(a,256,5)
buffer.fill(b,0,123)
print(buffer.readu32(a,254),buffer.readu32(b,0))
while true do end"""
        rc,out=isolated.capture(src,limit=12000,optimize=True,effects_only=True,branch_window=True,retain_inputs=True)
        self.assertEqual(rc,3,out[-160:])
        h=json.loads(out.splitlines()[-1])['byte_history']
        self.assertEqual(h['evictions'],0)
        self.assertEqual(h['invalidations'],0)
        a,b=h['recent']
        self.assertTrue(0<a['created']<b['created'])
        x,y,z,q=a['writers']
        self.assertTrue(x==y and z==q and 0<x<z)
        self.assertTrue(b['writers'][0]>z)
        self.assertEqual(b['writers'],[b['writers'][0]]*4)

    def test_byte_history_ring(self):
        import json
        src=b"""local b=buffer.create(8)
buffer.writef64(b,0,123)
for i=1,1100 do print(buffer.readu8(b,0)) end
while true do end"""
        rc,out=isolated.capture(src,limit=24000,effects_only=True,branch_window=True,retain_inputs=True)
        self.assertEqual(rc,3,out[-160:])
        h=json.loads(out.splitlines()[-1])["byte_history"]
        self.assertEqual(h["reads"],1100)
        rows=h["recent"]
        self.assertEqual(len(rows),1024)
        self.assertTrue(all(a["step"]<b["step"] for a,b in zip(rows,rows[1:])))
        self.assertTrue(rows[0]["writers"][0])
        self.assertTrue(all(x["writers"]==rows[0]["writers"] for x in rows))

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

    def test_point_sources(self):
        import json
        rc,out=isolated.capture(b"""local x=UDim.new(.25,42)
local y=UDim.new(.5,-3)
local position=UDim2.new(x,y)
local left=UDim2.fromOffset(1,2)
local p=Path2DControlPoint.new(position,left,position:Lerp(left,.5))
assert(p.Position.X.Offset==42 and p.LeftTangent.Y.Offset==2)
print(p.Position,p.LeftTangent,p.RightTangent)""")
        self.assertEqual(rc,0,out[-500:])
        rows=list(map(json.loads,out.splitlines()))
        calls=[r for r in rows if r["event"]=="call"]
        x,y,pos,left,point=calls
        self.assertEqual(pos["inputs"],[x["seq"],y["seq"]])
        self.assertEqual(point["inputs"],[pos["seq"],left["seq"]])
        out=next(r for r in rows if r["event"]=="output")
        name=point["code"].split()[1]
        self.assertEqual(out["inputs"],[point["seq"]])
        for field in ("Position","LeftTangent","RightTangent"):
            self.assertIn(name+"."+field,out["code"])

    def test_physics(self):
        rc,out=isolated.capture(b"""local p=Instance.new("Part")
p.Material=Enum.Material.Ice
assert(p.CurrentPhysicalProperties==PhysicalProperties.new(Enum.Material.Ice))
local x=PhysicalProperties.new(-10,3,2,200,-1,2)
assert(x.Density==9.999999747378752e-05 and x.Friction==2 and x.Elasticity==1)
assert(x.FrictionWeight==100 and x.ElasticityWeight==0 and x.AcousticAbsorption==1)
p.CustomPhysicalProperties=x
assert(p.CurrentPhysicalProperties==x)
p.Size=Vector3.new(1,2,3)
p.CustomPhysicalProperties=PhysicalProperties.new(2,0,0)
assert(p.Mass==12 and p:GetMass()==12 and p.GetMass(p)==12)
p.Shape=Enum.PartType.Cylinder
assert(math.abs(p.Mass-2*math.pi)<0.00001)
p.Size=Vector3.new(4,8,2)
assert(math.abs(p:GetMass()-8*math.pi)<0.00001)
p.Shape=Enum.PartType.Ball
assert(p.Size==Vector3.new(4,8,2) and math.abs(p.Mass-8*math.pi/3)<0.00001)
p.Size=Vector3.new(1,4,6)
assert(math.abs(p.Mass-math.pi/3)<0.00001)
p.Shape=Enum.PartType.CornerWedge
assert(p.Mass==16)
local corner=Instance.new("CornerWedgePart")
corner.Size=p.Size
corner.CustomPhysicalProperties=p.CustomPhysicalProperties
assert(corner:GetMass()==16)
assert(not pcall(PhysicalProperties.new,Enum.NormalId.Top))""")
        self.assertEqual(rc,0,out[-500:])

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

    def test_sandbox_globals(self):
        src=b'local r=Rect.new(Vector2.new(3,4),Vector2.new(9,7)); assert(r.Width==6 and r.Height==3 and r.Min==Vector2.new(3,4)); _G.flag=true; assert(getfenv()._G.flag)'
        self.assertEqual(isolated.capture(src)[0],0)
        self.assertEqual(isolated.capture(b"assert(_G.flag==nil)")[0],0)

if __name__=='__main__':
    unittest.main()
