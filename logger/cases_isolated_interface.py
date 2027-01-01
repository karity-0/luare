import isolated


class InterfaceCases:
    def test_drag_sequence(self):
        rows,paths=self.ui_trace(b'''
local dragging=false
local user=game:GetService("UserInputService")
make("Drag").InputBegan:Connect(function() dragging=true end)
user.InputChanged:Connect(function() if dragging then print("dragging") end end)
user.InputEnded:Connect(function() if dragging then print("released") end end)
''')
        drag=next(p for p in paths if p['event']=='InputChanged' and p.get('via'))
        end=next(p for p in paths if p['event']=='InputEnded' and len(p.get('via',[]))==2)
        self.assertIn('print("dragging")',[r['code'] for r in drag['rows']])
        self.assertIn('print("released")',[r['code'] for r in end['rows']])

    def test_input_frame_and_exported_callbacks(self):
        rows,paths=self.ui_trace(b'''
local box=Instance.new("TextBox",screen)
box.FocusLost:Connect(function(enter,input) print("focus",enter,input.KeyCode.Name) end)
box.InputBegan:Connect(function(input) print("begin",input.UserInputType.Name) end)
local user=game:GetService("UserInputService")
user.InputChanged:Connect(function(input,processed) print("change",processed) end)
user.InputEnded:Connect(function(input,processed) print("end",processed) end)
game:GetService("RunService").RenderStepped:Connect(function(dt) print("frame",dt>0) end)
game:GetService("CoreGui").ChildRemoved:Connect(function(child) print("child",child==screen) end)
return {Close=function() print("closed") end}
''')
        self.assertEqual(rows[-1]['event'],'return')
        effects={p['event']:[r['code'] for f in p.get('callbacks',[]) for r in f['rows'] if r['event']=='output'] for p in paths}
        for event,expected in [('FocusLost','"focus", true, "Return"'),('InputBegan','"begin", "MouseButton1"'),
                ('InputChanged','"change", false'),('InputEnded','"end", false'),('RenderStepped','"frame", true'),
                ('ChildRemoved','"child", true'),('Close','"closed"')]:
            self.assertIn('print('+expected+')',effects.get(event,[]),effects)
        self.assertFalse(any(r['event']=='output' and r['code']=='print("closed")' for r in rows))

    def test_hover_followup_and_child_jobs(self):
        rows,paths=self.ui_trace(b'''
local open=make("Open")
open.MouseEnter:Connect(function(x,y) print("hover",x,y) end)
open.Activated:Connect(function()
    local nextButton=make("Next")
    nextButton.Activated:Connect(function() print("second") end)
    task.defer(function()
        task.wait(.01)
        print("child")
        task.spawn(function() print("grandchild") end)
    end)
end)
''')
        by_event={(p["event"],p["label"]):p for p in paths}
        hover=by_event["MouseEnter","Open"]
        self.assertIn('print("hover", 0, 0)',[r['code'] for r in hover['rows']])
        click=by_event["Activated","Open"]
        follow=by_event["Activated","Next"]
        self.assertEqual(follow["via"],[click["signal"]])
        self.assertIn('print("second")',[r['code'] for r in follow["rows"]])
        job,=click['callbacks'][0]['tasks']
        self.assertIn('print("child")',[r['code'] for r in job["rows"]])
        self.assertIn('print("grandchild")',[r['code'] for r in job["tasks"][0]['rows']])
        self.assertFalse(any(r['event']=='output' for r in rows))

    def test_listener_loop_metadata(self):
        rows,paths=self.ui_trace(b"""
local b=make("Loop")
b.Activated:Connect(function(input,n)
    for i=1,5 do print(i) end
    task.wait(.02)
    print("resumed")
end)
""")
        fn,=paths[0]['callbacks']
        self.assertEqual(fn['status'],'returned')
        outputs=[r for r in fn['rows'] if r['event']=='output']
        self.assertEqual([r['code'] for r in outputs],['print(%s)'%i for i in range(1,6)]+['print("resumed")'])
        self.assertTrue(all(r.get('stack_id') and r.get('listener_root') for r in outputs[:5]))
        self.assertTrue(any(r.get('connection')==fn['connection'] and r.get('callback_id')==fn['callback_id']
                            for r in rows if r.get('action')=='Connect'))

    def test_idle_replay_separate(self):
        import json
        src=b'''local p=game:GetService("Players").LocalPlayer
p.Idled:Connect(function(seconds)
    print(seconds)
    game:GetService("VirtualUser"):CaptureController()
end)'''
        rc,raw=isolated.collect(src,"logger-linux",replay_seed=7,replay_epoch_ms=1000,replay_tick_us=1000)
        rows=list(map(json.loads,raw.splitlines()))
        self.assertEqual(rc,0)
        self.assertFalse(any(r['event']=='output' for r in rows))
        offer=next(r for r in rows if r['event']=='ui_choices')
        path,=offer['ui_paths']
        self.assertEqual((path['event'],path['status']),('Idled','return'))
        events=path['rows']
        begin=next(r for r in events if r['event']=='callback_begin')
        output=next(r for r in events if r['event']=='output')
        self.assertEqual((output['thread'],output['code']),(begin['callback_thread'],'print(120)'))
        self.assertTrue(any('no host input' in r['code'] for r in events))
        self.assertEqual(path['callbacks'][0]['status'],'returned')
        rc,_=isolated.capture(b'game:GetService("VirtualUser"):CaptureController()')
        self.assertEqual(rc,1)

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
            callback,=path['callbacks']
            self.assertEqual(callback['status'],'returned')
            self.assertEqual([r['code'] for r in callback['rows'] if r['event']=='output'],['print("'+value+'")'])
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

    def test_screen_hits(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("screen_hits_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_camera_controls(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("camera_controls_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'orbit ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_display_effects(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("display_effects_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'display effects ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_text_objects(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("text_objects_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'text objects ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_page_layout(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("page_layout_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'page ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_gui_text(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("gui_text_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_local_text(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("local_text_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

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

    def test_error_context(self):
        rc,out=isolated.capture(b'local a=unavailable; a()')
        self.assertEqual(rc,1)
        self.assertIn(b'"nil_reads":["unavailable"]',out)
        rc,out=isolated.capture(b'local function inner() error(nil,0) end inner()',binary='logger53-linux')
        self.assertEqual(rc,1)
        self.assertIn(b'error_frame',out)
        self.assertIn(b'inner',out)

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
