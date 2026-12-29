import isolated


class GeometryCases:
    def test_rotation_interpolation_precision(self):
        from pathlib import Path
        src=Path(__file__).with_name("rotation_precision_test.luau").read_bytes()
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-700:])

    def test_geometry_queries(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("geometry_queries_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'geometry queries ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_terrain_grid(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("terrain_grid_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'terrain ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_rigid_values(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("rigid_values_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'rigid ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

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
