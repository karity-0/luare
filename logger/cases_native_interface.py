from pathlib import Path

ROOT = Path(__file__).resolve().parent


class InterfaceCases:
    def test_screen_hits(self):
        self.trace((ROOT / "screen_hits_test.luau").read_text(encoding="utf8"))

    def test_camera_controls(self):
        rows=self.trace((ROOT / "camera_controls_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "orbit ok")',rows)

    def test_display_effects(self):
        rows=self.trace((ROOT / "display_effects_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "display effects ok")',rows)

    def test_text_objects(self):
        rows=self.trace((ROOT / "text_objects_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "text objects ok")',rows)

    def test_page_layout(self):
        rows=self.trace((ROOT / "page_layout_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "page ok")',rows)

    def test_gui_text(self):
        self.trace((ROOT / "gui_text_test.luau").read_text(encoding="utf8"))

    def test_local_text(self):
        self.trace((ROOT / "local_text_test.luau").read_text(encoding="utf8"))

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

    def test_large_display_preserves_values(self):
        self.trace("""local s=string.rep("q",20000)
local ok,err=pcall(error,s,0)
print(s)
task.spawn(function() error(s,0) end)
return ok,#err,err==s""")
        for kind in ("output","protected_error","task_error"):
            self.assertTrue(any(r["event"]==kind and "512/20000 bytes" in r["code"] for r in self.rows))
        self.assertEqual(self.rows[-1]["code"],"return false, 20000, true")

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
