from pathlib import Path

ROOT = Path(__file__).resolve().parent


class ProvenanceCases:
    def test_typed_results(self):
        rows=self.trace((ROOT / "typed_results_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "typed results ok")',rows)

    def test_editable_resources(self):
        self.trace((ROOT / "editable_test.luau").read_text(encoding="utf8"))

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
