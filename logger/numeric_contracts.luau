-- Independent checks for Roblox Studio and the isolated Luau observer.
-- No files, services, dynamic code or network access.
local function compareSeeds(seed, expected)
    local a = Random.new(seed)
    local b = Random.new(expected)
    for i = 1, 4 do
        assert(a:NextNumber() == b:NextNumber(), "seed rounding " .. seed)
        assert(a:NextInteger(-256, 256) == b:NextInteger(-256, 256), "integer draw " .. seed)
    end
end
compareSeeds(0.99, 0)
compareSeeds(-0.01, 0)
compareSeeds(-1.25, -1)
compareSeeds(-4294967296.5, -4294967296)
compareSeeds(9007199254740992, 0)
compareSeeds(-9007199254740992, 0)
compareSeeds(-9007199254740991, -9007199254740991)

local a = Vector3.new(1000000, -1000000, 0)
local b = Vector3.new(1000001, -999999, 0.000001)
assert(a:FuzzyEq(b) and b:FuzzyEq(a), "large components")
assert(not a:FuzzyEq(b, 1e-8), "explicit tolerance")
assert(not a:FuzzyEq(Vector3.new(a.X, a.Y, 0.1)), "independent axes")
local p2, q2 = Vector2.new(1000000, 0), Vector2.new(1000001, 0)
assert(p2:FuzzyEq(q2) and not p2:FuzzyEq(q2, 1e-8), "relative Vector2 tolerance")
assert(not CFrame.identity:FuzzyEq(CFrame.Angles(0.000999,0.000999,0.000999),0.001), "rotation distance")
assert(not a:FuzzyEq(Vector3.new(math.huge, a.Y, a.Z)), "nonfinite component")
local axis = Vector3.zAxis
local values = {
    Vector3.new(1, 2, 3),
    Vector3.new(-2.75, 0.375, 4.25),
    Vector3.new(1e10, -3e8, 0.5),
}
for _, v in ipairs(values) do
    local w = vector.create(v.X, v.Y, v.Z)
    assert(w == v and typeof(w) == "Vector3", "vector conversion")
    assert(vector.magnitude(v) == v.Magnitude, "magnitude")
    assert(vector.normalize(v) == v.Unit, "normalize")
    assert(vector.cross(w, axis) == v:Cross(axis), "cross")
    assert(vector.dot(w, axis) == v:Dot(axis), "dot")
    assert(vector.floor(w) == v:Floor() and vector.ceil(w) == v:Ceil(), "round")
    assert(vector.abs(w) == v:Abs() and vector.sign(w) == v:Sign(), "sign")
    assert(vector.min(v, axis) == v:Min(axis) and vector.max(v, axis) == v:Max(axis), "min/max")
    assert(vector.lerp(v, vector.one, 1) == vector.one, "native lerp endpoint")
    assert(v:Lerp(Vector3.one,1) == v+(Vector3.one-v), "method float arithmetic")
end
assert(vector.clamp(vector.create(-1, 0.5, 3), vector.zero, Vector3.one) == Vector3.new(0, 0.5, 1))
assert(not pcall(vector.dot, Vector2.one, Vector3.one))
local panel = Instance.new("Frame")
local scaler = Instance.new("UIScale", panel)
assert(panel.Rotation == 0 and scaler.Scale == 1)
local n = 0.123456789
local rounded = Vector3.new(n, 0, 0).X
assert(rounded ~= n)
panel.Rotation = n
scaler.Scale = n
assert(panel.Rotation == rounded and scaler.Scale == rounded, "float properties")
local exact = Instance.new("NumberValue")
exact.Value = n
assert(exact.Value == n, "double properties")
panel:Destroy()
exact:Destroy()
-- Studio preserves CFrame endpoints, but recomputes the intermediate rotation.
local from = CFrame.new(1e20,0,0)*CFrame.Angles(0.3,0.2,0.1)
local goal = CFrame.new(2,3,4)*CFrame.Angles(1,2,3)
assert(from:Lerp(goal,0)==from and from:Lerp(goal,1)==goal)
assert(from:Lerp(from,.5)~=from and from:Lerp(from,.5):FuzzyEq(from))
local size = UDim2.new(1e20,3,-1e20,4):Lerp(UDim2.new(0.125,7,0.5,8),1)
assert(size==UDim2.new(0,7,0,8))
assert(Color3.new(1,0,0):Lerp(Color3.new(1e-21,0.5,1),1)==Color3.new(0,0.5,1))
for _, order in ipairs(Enum.RotationOrder:GetEnumItems()) do
    for _, sign in ipairs({-1,1}) do
        for _, offset in ipairs({0, 0.0001, -0.0001, 0.0003}) do
            local angles = {0.4,-0.7,1.2}
            local middle = string.byte(order.Name,2)-string.byte("X")+1
            angles[middle] = sign * math.pi/2 + offset
            local c = CFrame.fromEulerAngles(angles[1],angles[2],angles[3],order)
            local x,y,z = c:ToEulerAngles(order)
            local roundTrip = CFrame.fromEulerAngles(x,y,z,order)
            assert(c:FuzzyEq(roundTrip, 0.0004), order.Name .. " near vertical")
        end
    end
end
do
    local a = Vector3.new(1,2,3)
    local b = vector.create(1,2,3)
    local c = Vector3.new(1,2,2) + Vector3.zAxis
    local t = {[a] = 17}
    assert(a == b and b == c)
    assert(t[b] == 17 and rawget(t,c) == 17, "equal Vector3 keys")
    assert(rawequal(a,b))
    t[b] = 18
    assert(t[c] == 18 and next(t,a) == nil)
    assert(t[Vector3.new(1,2,4)] == nil)
    local z = Vector3.new(-0.0, 0, 0)
    t[z] = 99
    assert(t[Vector3.zero] == 99)
    assert(1/z.X == -math.huge and 1/Vector3.zero.X == math.huge)
end
local first = Vector3.new(0.35,0.81,0.95)
local second = Vector3.new(0.11,0.78,0.66)
local normal = Vector3.zAxis
-- Studio rounds the vector method's cross magnitude to float before atan2.
assert(first:Angle(second) == 0.23018726706504822)
assert(second:Angle(first,normal) == -0.23018726706504822)
assert(vector.angle(first,second) == 0.23018727864710048)
assert(vector.angle(second,first,normal) == -0.23018727864710048)
assert(math.abs((Vector3.xAxis * 1e30):Angle(Vector3.yAxis * 1e30) - math.pi/2) < 1e-6)
assert((Vector3.xAxis * 1e-30):Angle(Vector3.yAxis * 1e-30) == 0)
do
local n = Vector3.new(-0.,-0.,-0.)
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
assert(1/Vector2.new(-0.,-0.):Dot(Vector2.one) == -math.huge)
end
-- Published example at https://devforum.roblox.com/t/saving-randomnext/511821
local seeded = Random.new(123)
for _, expected in ipairs({0.55763420027725, 0.56777438777716, 0.93235765263651}) do
    assert(math.abs(seeded:NextNumber()-expected) < 1e-14, "seeded stream")
end
local key = FloatCurveKey.new(0, 1)
assert(key.LeftTangent == nil and key.RightTangent == nil)
key.LeftTangent = 0
key.RightTangent = 3
key.Interpolation = Enum.KeyInterpolationMode.Linear
assert(key.RightTangent == nil and key.LeftTangent == 0)
key.Interpolation = Enum.KeyInterpolationMode.Cubic
assert(key.RightTangent == nil)
local curve = Instance.new("FloatCurve")
curve:SetKeys({key, FloatCurveKey.new(2, 9)})
assert(curve:GetKeyAtIndex(1).LeftTangent == 0 and curve:GetKeys()[1].RightTangent == nil)
assert(curve:GetValueAtTime(0.5) == 2.25)
curve:Destroy()
print("numeric contracts passed")
