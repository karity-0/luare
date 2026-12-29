from pathlib import Path

ROOT = Path(__file__).resolve().parent


class GeometryCases:
    def test_geometry_queries(self):
        rows=self.trace((ROOT / "geometry_queries_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "geometry queries ok")',rows)

    def test_terrain_grid(self):
        rows=self.trace((ROOT / "terrain_grid_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "terrain ok")',rows)

    def test_rigid_values(self):
        rows=self.trace((ROOT / "rigid_values_test.luau").read_text(encoding="utf8"))
        self.assertIn('print("QA", "rigid ok")',rows)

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

    def test_axis_component_methods(self):
        self.trace("""local a=Vector3.new(-1.5,0,2.25)
assert(a:Sign()==Vector3.zAxis-Vector3.xAxis)
assert(a:Abs():Ceil()==Vector3.new(2,0,3))
assert(a:Floor()==Vector3.new(-2,0,2))
assert(Vector2.xAxis:Max(Vector2.yAxis,Vector2.zero)==Vector2.one)
assert(Vector3.one:Min(Vector3.xAxis,Vector3.yAxis)==Vector3.zero)""")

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

    def test_enum_directions(self):
        code=self.trace("""for _,a in Enum.Axis:GetEnumItems() do
    assert(Vector3.FromAxis(a)==Vector3[string.lower(a.Name).."Axis"])
end
local normals={Right=Vector3.xAxis,Left=-Vector3.xAxis,Top=Vector3.yAxis,Bottom=-Vector3.yAxis,Front=-Vector3.zAxis,Back=Vector3.zAxis}
for name,v in normals do assert(Vector3.fromNormalId(Enum.NormalId[name])==v) end
assert(not pcall(Vector3.FromAxis,Enum.NormalId.Front))
assert(not pcall(Vector3.FromNormalId,Enum.Axis.X))""","--summary")
        self.assertTrue(any("Vector3.FromNormalId(Enum.NormalId.Front)" in x for x in code))
