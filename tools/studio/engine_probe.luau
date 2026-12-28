-- Standalone deterministic comparison. Use a blank place in Studio.
-- Never paste a sample, recovered code or a trace into this file.
local function row(name, query)
    local ok, payload = pcall(function()
        local values = table.pack(query())
        local fields = {}
        for i = 1, values.n do
            local v = values[i]
            if type(v) == "number" then
                fields[i] = string.format("%.17g", v)
            elseif type(v) == "boolean" or v == nil then
                fields[i] = tostring(v)
            else
                error("expected scalar")
            end
        end
        return table.concat(fields, ",")
    end)
    print("LRE1|" .. name .. "|" .. (ok and payload or "error") .. "|")
end

row("random.reference", function()
    local r = Random.new(123)
    return r:NextNumber(), r:NextNumber(), r:NextNumber()
end)
row("random.fraction", function()
    local r = Random.new(-12345678901.25)
    return r:NextNumber(), r:NextNumber(-500000, 800000)
end)
row("random.seedConversion", function()
    local x = Random.new(-1.25):NextNumber()
    return x == Random.new(-1):NextNumber(), x == Random.new(-2):NextNumber(),
        Random.new(-0.01):NextNumber() == Random.new(0):NextNumber()
end)
row("random.clone", function()
    local a = Random.new(123)
    a:NextInteger(8900000000000000, 8900000000999999)
    local b = a:Clone()
    local list = {1,2,3,4,5}
    a:Shuffle(list)
    for i = #list, 2, -1 do b:NextInteger(1, i) end
    local u, v = a:NextNumber(), b:NextNumber()
    return u, v, u == v
end)
row("random.integer", function()
    local r = Random.new(712)
    return r:NextInteger(-12.9, 8.25), r:NextInteger(9000000000000000, 9000000000999999),
        r:NextInteger(-2^45, 2^45), r:NextNumber()
end)
row("random.shuffle", function()
    local r = Random.new(71)
    local a = {1, 2, 3, 4, 5, 6}
    r:Shuffle(a)
    return a[1], a[2], a[3], a[4], a[5], a[6], r:NextNumber()
end)
row("random.direction", function()
    local r = Random.new(71)
    local v = r:NextUnitVector()
    return v.X, v.Y, v.Z, r:NextNumber()
end)
row("vector.native", function()
    local n = vector.normalize(vector.zero)
    local ok = pcall(rawset, {}, n, true)
    local div = 5 // vector.create(5 / 71, 1, -5 / 71)
    return type(Vector3.one) == "vector", typeof(n) == "Vector3", rawequal(n,n), ok, div.X, div.Z
end)
row("vector.angle", function()
    local a = Vector3.new(0.125, 0.7, -0.6)
    local b = Vector3.new(-0.365, 0.3, 0.05)
    return a:Angle(b), b:Angle(a, Vector3.zAxis), a:Dot(b), a.Unit.X, a.Magnitude
end)
row("vector.library", function()
    local a = vector.create(0.125, 0.7, -0.6)
    local b = vector.create(-0.365, 0.3, 0.05)
    return vector.angle(a, b), vector.angle(b, a, Vector3.zAxis)
end)
row("vector.equality", function()
    local a = Vector3.new(1000000, 1, 0)
    local b = Vector3.new(1000001, 1, 0)
    local lookup = {[a] = 8}
    return a:FuzzyEq(b), a:FuzzyEq(b, 1e-8), lookup[Vector3.new(1000000, 1, 0)]
end)
row("vector.plane", function()
    local a, b = Vector2.new(0.31, 0.19), Vector2.new(0.2, 0.7)
    return a:Angle(b), b:Angle(a, true), a:Cross(b), a:Dot(b)
end)
row("frame.cardinal", function()
    local x = CFrame.Angles(math.pi, 0, 0)
    local y = CFrame.fromOrientation(0, math.pi / 2, 0)
    local z = CFrame.fromAxisAngle(Vector3.zAxis, -math.pi)
    local part = Instance.new("Part")
    part.Orientation = Vector3.new(0, 90, 0)
    local component = part.CFrame.RightVector.X
    part:Destroy()
    return x.UpVector.Z, x.LookVector.Y, y.RightVector.X, z.RightVector.Y, component
end)
row("frame.quarterturn", function()
    local x, y, z = CFrame.Angles(0, math.pi/2, 0):ToEulerAnglesXYZ()
    return x, y, z, CFrame.fromOrientation(-math.pi/2, 0, 0):ToOrientation()
end)
row("frame.order", function()
    local x,y,z = math.rad(30), math.rad(45), math.rad(60)
    local a,b,c = CFrame.Angles(x,0,0), CFrame.Angles(0,y,0), CFrame.Angles(0,0,z)
    local f = CFrame.new(Vector3.zero,Vector3.yAxis)
    return CFrame.Angles(x,y,z) == a*b*c, CFrame.fromOrientation(x,y,z) == b*a*c,
        f.UpVector.X, f.UpVector.Y, f.UpVector.Z
end)
row("frame.compose", function()
    local a = CFrame.fromOrientation(math.pi / 2 + 3e-8, math.pi / 2, 1.5 * math.pi)
    local b = CFrame.Angles(0, math.pi + 8e-8, math.pi)
    return ((a + Vector3.new(2, 5, 6)) * (b + Vector3.new(14, -13, -24))):GetComponents()
end)
row("frame.interpolate", function()
    local a = CFrame.fromOrientation(0.15, 0.85, 1.9)
    local b = CFrame.Angles(2, 1.4, -0.9)
    return a:Lerp(b, 0.34):GetComponents()
end)
row("frame.halfturn", function()
    local f = CFrame.fromAxisAngle(Vector3.new(1, 2, -3).Unit, math.pi - 1e-7)
    local axis, angle = f:ToAxisAngle()
    local h = CFrame.identity:Lerp(f, 0.5)
    return angle, f:AngleBetween(CFrame.fromAxisAngle(axis, angle)), f:AngleBetween(h * h)
end)
row("gui.nested", function()
    local root = Instance.new("Frame")
    root.Size = UDim2.fromOffset(321, 107)
    local parent = Instance.new("Frame", root)
    parent.Size = UDim2.fromScale(.33, .67)
    local child = Instance.new("Frame", parent)
    child.Size = UDim2.fromScale(.05, .05)
    local size, expected = child.AbsoluteSize, parent.AbsoluteSize * child.Size.X.Scale
    root:Destroy()
    return size.X, size.Y, expected.X, expected.Y
end)
row("frame.vertical", function()
    return CFrame.Angles(0.15, math.pi / 2 - 0.0001, 1.5):ToEulerAnglesXYZ()
end)
row("dimensions.offset", function()
    local a = UDim2.new(0.3333333, -14.75, 0.665, 19.6)
    local b = UDim2.fromOffset(-1, 2)
    local c = a:Lerp(b, 0.5)
    return a.X.Scale, a.X.Offset, a.Y.Offset, c.X.Scale, c.X.Offset, c.Y.Offset
end)
row("instance.enums", function()
    local part = Instance.new("Part")
    part.Shape = "Cylinder"
    part.Material = "ForceField"
    local frame = Instance.new("Frame")
    frame.SizeConstraint = "RelativeXX"
    local ok = pcall(function() frame.Size = Vector2.one end)
    local shape, material, constraint = part.Shape, part.Material, frame.SizeConstraint
    frame:Destroy()
    part:Destroy()
    return shape == Enum.PartType.Cylinder, material == Enum.Material.ForceField, constraint == Enum.SizeConstraint.RelativeXX, ok
end)
row("gui.padding", function()
    local f = Instance.new("Frame")
    f.Size = UDim2.fromOffset(400, 200)
    local pad = Instance.new("UIPadding", f)
    pad.PaddingLeft = UDim.new(.125, 10)
    pad.PaddingRight = UDim.new(.25, 0)
    pad.PaddingTop = UDim.new(0, 10)
    local c = Instance.new("Frame", f)
    c.Size = UDim2.fromScale(1, 1)
    local size, offset = c.AbsoluteSize, c.AbsolutePosition - f.AbsolutePosition
    local limit = Instance.new("UISizeConstraint", c)
    limit.MaxSize = Vector2.new(100, 150)
    local bounded = c.AbsoluteSize
    f:Destroy()
    return size.X, size.Y, offset.X, offset.Y, bounded.X, bounded.Y
end)
row("gui.layout", function()
    local gui = Instance.new("ScreenGui")
    local outer = Instance.new("Frame", gui)
    outer.Size = UDim2.fromOffset(321, 107)
    outer.Position = UDim2.fromOffset(10, -3)
    outer.Rotation = 15.333333
    local child = Instance.new("Frame", outer)
    child.SizeConstraint = Enum.SizeConstraint.RelativeXX
    child.Size = UDim2.new(0.33, -2, 0.75, 3)
    child.Position = UDim2.fromScale(0.5, 0.75)
    child.AnchorPoint = Vector2.new(0.5, 0.25)
    child.Rotation = -21.65
    local size, delta = child.AbsoluteSize, child.AbsolutePosition - outer.AbsolutePosition
    local angle = child.AbsoluteRotation
    gui:Destroy()
    return size.X, size.Y, delta.X, delta.Y, angle
end)
row("curve.sample", function()
    local c = Instance.new("FloatCurve")
    local a = FloatCurveKey.new(-0.75, 1.25)
    local b = FloatCurveKey.new(1.1, 2.3)
    local d = FloatCurveKey.new(3.2, -1.6)
    a.RightTangent = -1.75
    b.LeftTangent = -0.3
    b.RightTangent = 0.8
    c:SetKeys({a, b, d})
    local x, y, z = c:GetValueAtTime(-0.2), c:GetValueAtTime(0.75), c:GetValueAtTime(2.36)
    c:Destroy()
    return x, y, z, d.LeftTangent
end)
row("path.stroke", function()
    local parent = Instance.new("Frame")
    local path = Instance.new("Path2D",parent)
    local start = Path2DControlPoint.new(UDim2.new(),UDim2.new(),UDim2.fromOffset(0,120))
    local finish = Path2DControlPoint.new(UDim2.fromOffset(100,0),UDim2.fromOffset(0,240),UDim2.new())
    path:SetControlPoints({start,finish})
    path.Thickness = 0
    local thin = path:GetBoundingRect()
    path.Thickness = 4
    local wide = path:GetBoundingRect()
    parent:Destroy()
    return thin.Min.X,thin.Min.Y,thin.Max.X,thin.Max.Y,wide.Min.X,wide.Min.Y,wide.Max.X,wide.Max.Y
end)
row("gui.scaleChain", function()
    local outer = Instance.new("Frame")
    outer.Size = UDim2.fromOffset(753,391)
    local mid = Instance.new("Frame",outer)
    mid.Size = UDim2.new(.37,-9,.65,3)
    mid.Position = UDim2.fromScale(.5,.25)
    mid.SizeConstraint = Enum.SizeConstraint.RelativeXX
    mid.AnchorPoint = Vector2.new(.25,.75)
    Instance.new("UIScale",mid).Scale = .75
    local leaf = Instance.new("Frame",mid)
    leaf.Size = UDim2.new(.45,12,.5,15)
    leaf.Position = UDim2.new(.2,20,.7,-7)
    leaf.AnchorPoint = Vector2.new(.5,.25)
    Instance.new("UIScale",leaf).Scale = .5
    local a,b = mid.AbsoluteSize,leaf.AbsoluteSize
    local d = leaf.AbsolutePosition - mid.AbsolutePosition
    outer:Destroy()
    return a.X,a.Y,b.X,b.Y,d.X,d.Y
end)
row("path.line", function()
    local parent = Instance.new("Frame")
    parent.Size = UDim2.fromOffset(300, 400)
    local path = Instance.new("Path2D", parent)
    path:SetControlPoints({Path2DControlPoint.new(UDim2.fromOffset(0, 0)),
        Path2DControlPoint.new(UDim2.fromOffset(30, 40))})
    local length = path:GetLength()
    local p = path:GetPositionOnCurve(0.5)
    parent:Destroy()
    return length, p.X.Offset, p.Y.Offset
end)
row("part.box", function()
    local p = Instance.new("Part")
    p.CustomPhysicalProperties = PhysicalProperties.new(1, 0, 0)
    p.Size = Vector3.new(0.01, 2, 3)
    local size, bounds, mass = p.Size, p.ExtentsSize, p.Mass
    p:Destroy()
    return size.X, bounds.X, mass
end)
row("part.ball", function()
    local p = Instance.new("Part")
    p.Shape = Enum.PartType.Ball
    p.Material = Enum.Material.ForceField
    p.Size = Vector3.new(8, 4, 6)
    local size, bounds = p.Size, p.ExtentsSize
    local density, mass = p.CurrentPhysicalProperties.Density, p:GetMass()
    p:Destroy()
    return size.X, size.Y, size.Z, bounds.X, bounds.Y, bounds.Z, density, mass
end)
row("instance.rounding", function()
    local v = Instance.new("IntValue")
    v.Value = -1.5
    local a = v.Value
    v.Value = 1.5
    local b = v.Value
    v:Destroy()
    return a, b
end)
row("gui.list", function()
    local gui = Instance.new("ScreenGui")
    local root = Instance.new("Frame", gui)
    root.Size = UDim2.fromOffset(240, 160)
    local scale = Instance.new("UIScale", root)
    scale.Scale = 1.5
    local list = Instance.new("UIListLayout", root)
    list.SortOrder = Enum.SortOrder.LayoutOrder
    list.VerticalAlignment = Enum.VerticalAlignment.Center
    list.Padding = UDim.new(0, 4)
    local a = Instance.new("Frame", root)
    local hidden = Instance.new("Frame", root)
    hidden.Visible = false
    local b = Instance.new("Frame", root)
    a.Size = UDim2.fromOffset(50, 30)
    b.Size = UDim2.fromOffset(40, 20)
    local size = list.AbsoluteContentSize
    local first = a.AbsolutePosition.Y - root.AbsolutePosition.Y
    local second = b.AbsolutePosition.Y - root.AbsolutePosition.Y
    a.Parent = nil
    a.Parent = root
    local last = a.AbsolutePosition.Y - root.AbsolutePosition.Y
    gui:Destroy()
    return size.X, size.Y, first, second, last
end)
row("dimensions.arithmetic", function()
    local a = UDim.new(0.1, -0.25)
    local b = UDim.new(0.2, 5)
    local c = a + b
    local d = UDim2.new(a, b) - UDim2.fromOffset(4, 7)
    return a.Offset, 1 / a.Offset == math.huge, c.Scale, c.Offset, d.Width.Offset, d.Height.Offset
end)
row("instance.health", function()
    local h = Instance.new("Humanoid")
    local initial, maximum = h.Health, h.MaxHealth
    h.MaxHealth = 200
    h.Health = 155
    h.MaxHealth = 80
    local reduced = h.Health
    h.Health = 500
    local capped = h.Health
    h.MaxHealth = 90
    local raised = h.Health
    h.Health = -5
    local minimum = h.Health
    h:Destroy()
    return initial, maximum, reduced, capped, raised, minimum
end)
row("instance.constraints", function()
    local d = Instance.new("DoubleConstrainedValue")
    local i = Instance.new("IntConstrainedValue")
    local upper, intUpper = d.MaxValue, i.MaxValue
    d.MinValue = 2.25
    local minVal, maxVal, value = d.MinValue, d.MaxValue, d.Value
    d.MaxValue = 6.75
    d.Value = -5
    local low = d.Value
    d.Value = 12
    local high = d.Value
    d.MaxValue = 4.5
    local reduced = d.Value
    d:Destroy()
    i:Destroy()
    return upper, intUpper, minVal, maxVal, value, low, high, reduced
end)
row("curve.tangents", function()
    local curve = Instance.new("FloatCurve")
    local mode = Enum.KeyInterpolationMode.Cubic
    local a = FloatCurveKey.new(-1.5, 2.25, mode)
    local b = FloatCurveKey.new(0.75, -1.125, mode)
    local c = FloatCurveKey.new(3.5, 4.25, Enum.KeyInterpolationMode.Linear)
    a.RightTangent, b.LeftTangent = -1.25, 0.5
    b.RightTangent, c.LeftTangent = 1.75, -0.75
    curve:SetKeys({c, b, a})
    local left, center = curve:GetValueAtTime(-1.1), curve:GetValueAtTime(0.75)
    local right, endValue = curve:GetValueAtTime(2.3), curve:GetValueAtTime(3.5)
    curve:Destroy()
    return left, center, right, endValue
end)
row("vector.text", function()
    local v = Vector3.new(100000, 1e-6, 0.1)
    local w = Vector3.new(-0.0, math.huge, 0/0)
    local function components(x)
        return tostring(x.X) .. ", " .. tostring(x.Y) .. ", " .. tostring(x.Z)
    end
    return tostring(v) == components(v), tostring(w) == components(w),
        tostring(Vector2.new(100000, -0.0)) == "100000, -0", #tostring(v)
end)
row("methods.keys", function()
    local v = Vector3.new(1, 2, 3)
    local c = CFrame.new(v)
    local methods = {[v.Dot] = 1, [c.Inverse] = 2}
    return methods[v.Dot], methods[c.Inverse], Vector3.zero.Dot == v.Dot,
        CFrame.identity.Inverse == c.Inverse, Enum.Axis.GetEnumItems == Enum.NormalId.GetEnumItems
end)
row("path.defaults", function()
    local p = Instance.new("Path2D")
    local visible, width, index, black = p.Visible, p.Thickness, p.ZIndex, p.Color3 == Color3.new()
    p.Thickness = 102
    local upper = p.Thickness
    p.Thickness = -1
    local lower = p.Thickness
    p:Destroy()
    return visible, width, index, black, upper, lower
end)

row("gui.anchor", function()
    local root = Instance.new("Frame")
    local child = Instance.new("Frame", root)
    child.Size = UDim2.fromOffset(100, 200)
    child.AnchorPoint = Vector2.new(1.25, -0.25)
    local a, b = child.AnchorPoint, child.AbsolutePosition
    root:Destroy()
    return a.X, a.Y, b.X, b.Y
end)
row("gui.compose", function()
    local gui = Instance.new("ScreenGui")
    local root = Instance.new("Frame", gui)
    root.Size = UDim2.fromOffset(281, 142)
    root.Rotation = -219
    local parent = Instance.new("Frame", root)
    parent.Size = UDim2.fromScale(.375, .625)
    parent.Rotation = -172.8
    local child = Instance.new("Frame", parent)
    child.Size = UDim2.fromScale(.3125, .75)
    child.Position = UDim2.new(.5, 19, .125, 11)
    local p = child.AbsolutePosition
    gui:Destroy()
    return p.X, p.Y
end)
row("frame.direction", function()
    local a = Vector3.new(.35791611671447754, .803083598613739, .9543275237083435)
    local b = Vector3.new(.107083760201931, .7856808304786682, .6612274050712585)
    local old, modern = CFrame.new(a, a+b), CFrame.lookAt(a, a+b)
    return old.RightVector.Y, old.UpVector.X, modern.UpVector.X, a:Angle(b), vector.angle(a,b)
end)
row("path.derivative", function()
    local f = Instance.new("Frame")
    f.Size = UDim2.fromOffset(123,102)
    local path = Instance.new("Path2D", f)
    local pt, d = Path2DControlPoint.new, UDim2.new
    path:SetControlPoints({pt(d(.125,-6,0,6),d(),d(0,2,-.0625,4)),pt(d(.5,-1,.5,-7),d(0,3,0,-8),d())})
    local v = path:GetTangentOnCurve(6/7)
    local w = path:GetTangentOnCurveArcLength(2/7)
    f:Destroy()
    return v.X, v.Y, w.X, w.Y
end)
row("path.join", function()
    local f = Instance.new("Frame")
    f.Size = UDim2.fromOffset(320,180)
    local path = Instance.new("Path2D",f)
    path.Closed = true
    local pt, d = Path2DControlPoint.new, UDim2.fromOffset
    path:SetControlPoints({pt(d(0,0)),pt(d(6,4)),pt(d(30,140))})
    local a,b = path:GetTangentOnCurveArcLength(1), path:GetTangentOnCurve(1)
    f:Destroy()
    return a.X, a.Y, b.X, b.Y
end)
row("vector.rounding", function()
    local a,b=Vector3.new(.35,.81,.95),Vector3.new(.11,.78,.66)
    return a:Angle(b),b:Angle(a,Vector3.zAxis),vector.angle(a,b),vector.angle(b,a,Vector3.zAxis)
end)

row("path.rounding", function()
    local f=Instance.new("Frame")
    f.Size=UDim2.fromOffset(136,94)
    local path=Instance.new("Path2D",f)
    local d,pt=UDim2.new,Path2DControlPoint.new
    local a,b,c=d(1/311,1,1/517,8),d(1/643,-1,1/325,13),d(.71,127,.66,142)
    local middle=pt(a:Lerp(c,1/27))
    path:SetControlPoints({pt(a,b,b),middle})
    local p=path:GetPositionOnCurve(1)
    path:SetControlPoints({middle,pt(c)})
    local length=path:GetLength()
    f:Destroy()
    return p.X.Scale,p.Y.Scale,length
end)

row("path.displacement", function()
    local f=Instance.new("Frame")
    f.Size=UDim2.fromOffset(1,1)
    local path=Instance.new("Path2D",f)
    local pt,d=Path2DControlPoint.new,UDim2.fromScale
    local i=5
    local a,b,c,e=d(i/11+11,i*3/7),d(i/13-33,i*11/17),d(i*7/5,87-i/127),d(i*2/3,-i*8/7)
    path:SetControlPoints({pt(a,d(0,0),b),pt(c,e,d(0,0))})
    local length=path:GetLength()
    local pos=path:GetPositionOnCurveArcLength(i/13)
    local vel=path:GetTangentOnCurveArcLength(i/13)
    f:Destroy()
    return length,pos.X.Scale,pos.Y.Scale,vel.X,vel.Y
end)
row("path.accumulation", function()
    local f=Instance.new("Frame")
    local pt,d=Path2DControlPoint.new,UDim2.new
    local function measure(i,closed)
        f.Size=UDim2.fromOffset(135+i,91+3*i)
        local path=Instance.new("Path2D",f)
        local a,b,c=d(i/311,i%9,i/517,8),d(i/643,-i,i/325,13),d(.71,127,.66,142)
        path:SetControlPoints({pt(a,b,b),pt(a:Lerp(c,i/27)),pt(c)})
        path.Closed=closed
        local length=path:GetLength()
        local v=path:GetTangentOnCurveArcLength(1)
        path:Destroy()
        return length,v.X,v.Y
    end
    local a,b,c=measure(4,true)
    local x,y,z=measure(11,false)
    f:Destroy()
    return a,b,c,x,y,z
end)

row("vector.exponents", function()
    local k=1e-20
    local a,b=Vector3.xAxis*k,Vector3.yAxis*k
    local f=buffer.create(4)
    buffer.writeu32(f,0,1)
    return a:Angle(b),a:Dot(a),a:Cross(b).Z,Vector2.new(k,0):Angle(Vector2.new(0,k)),
        buffer.readf32(f,0)>0,Vector3.new(1e-40,0,0).X==0,
        Vector3.new(1e13,2e13,3e13):Angle(Vector3.new(-3e13,2e13,1e13))
end)

row("task.cancel", function()
    local worker = coroutine.create(function() error("test", 0) end)
    coroutine.resume(worker)
    local ok = pcall(task.cancel, worker)
    local cleared = coroutine.close(worker)
    local done = task.spawn(function() end)
    local completed = pcall(task.cancel, done)
    local again = pcall(task.cancel, done)
    return ok, cleared, completed, again, coroutine.status(done) == "dead"
end)

row("coroutine.entry", function()
    local me = coroutine.running()
    local child = coroutine.wrap(function()
        coroutine.yield(false, 7, 9)
    end)
    local first, second = child()
    local third, fourth = child()
    return type(me) == "thread", coroutine.status(me) == "running",
        first, second, third == nil, fourth == nil
end)

row("buffer.boundaries", function()
    local x = buffer.create(8)
    buffer.writeu32(x, 0, 0x10203040)
    buffer.writeu32(x, 4, 0x50607080)
    local a = buffer.readu32(x, 2)
    local b = buffer.readu32(x, 1)
    buffer.writeu8(x, 2, 99)
    local c = buffer.readu32(x, 1)
    local y = buffer.create(8)
    local d = buffer.readu32(y, 0)
    buffer.copy(y, 0, x, 0, 4)
    buffer.fill(y, 1, 5, 2)
    return a, b, c, d, buffer.readu32(y, 0)
end)
