-- All responses below are local. No prompt, user lookup or catalog request is sent.
local t = Instance.new("TextGenerator", workspace)
assert(t.Seed == 0 and t.SystemPrompt == "")
t.Seed = -2.75
t.Temperature = 3
t.TopP = -1
assert(t.Seed == -2 and t.Temperature == 1 and t.TopP == 0.5)
t.SystemPrompt = 42
assert(t.SystemPrompt == "42" and not pcall(function() t.SystemPrompt = true end))
local response = t:GenerateTextAsync({})
assert(response.GeneratedText == "" and response.Model == "" and response.ContextToken == "")
response.Model = "local"
assert(t:GenerateTextAsync({UserPrompt = "local"}).Model == "")
assert(not pcall(t.GenerateTextAsync,t,{ContextToken = false}))
t:Destroy()
assert(not pcall(t.GenerateTextAsync,t,{}))

local a = game:GetService("AvatarEditorService")
local items = a:GetBatchItemDetailsAsync({1.2}, Enum.AvatarItemType.Asset)
assert(type(items) == "table" and #items == 0)
items[1] = true
assert(#a:GetBatchItemDetails({1.2}, Enum.AvatarItemType.Asset) == 0)
assert(not pcall(a.GetBatchItemDetails,a,{1,"bad"},Enum.AvatarItemType.Asset))
assert(#a:GetRecommendedBundlesAsync(0) == 0)
local pages = game:GetService("Players"):GetFriendsAsync(1)
assert(pages:IsA("FriendPages") and pages:IsA("Pages") and pages.IsFinished)
local friends = pages:GetCurrentPage()
assert(#friends == 0 and not pcall(pages.AdvanceToNextPageAsync,pages))
assert(not pcall(game.Players.GetFriendsAsync,game.Players,0))

assert(typeof(workspace.GlobalWind) == "Vector3" and workspace.GlobalWind.Magnitude == 0)
local p = Instance.new("Part")
p.Anchored = true
local sensor = Instance.new("FluidForceSensor",p)
local z,x = Vector3.zero,Vector3.xAxis
local function sample(linear,angular,frame)
    return sensor:EvaluateAsync(linear,angular,frame or CFrame.identity)
end
assert(sensor.CenterOfPressure == z and sensor.BuoyancyForce == z and sensor.BuoyancyTorque == z)
assert(sample(x,z) == z)
p.Parent = workspace
local f,m,c = sample(x,z)
assert(math.abs(f.X+0.00288)<1e-8 and m.Magnitude<1e-6 and c.Magnitude<0.001)
assert(math.abs(sample(x,z,CFrame.Angles(0,math.pi/2,0)).X+0.00576)<1e-8)
assert(math.abs(sample(x,z,CFrame.new(0,100000,0)).X+0.000144)<1e-8)
local _,spinTorque = sample(z,x)
assert(math.abs(spinTorque.X+0.003030064) < 1e-6)
p.Size = Vector3.new(10,1,1)
local _,rodTorque = sample(z,x)
assert(math.abs(rodTorque.X+0.0003513642) < 1e-7)
p.Size = Vector3.one
f,m,c = sample(x,x)
assert(math.abs(f.X+0.001232883)<1e-7 and math.abs(m.X+0.000075359)<1e-7)
assert(typeof(c) == "Vector3" and sensor.Force == z)
p.EnableFluidForces = false
assert(sample(x,z) == z)
p:Destroy()
print("QA", "typed results ok")
