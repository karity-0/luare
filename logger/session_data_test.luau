local r=game:GetService("SharedTableRegistry")
local a=r:GetSharedTable("a")
local b=r:GetSharedTable("a")
assert(a==b and not rawequal(a,b))
b.foo=4
assert(a.foo==4)
r:SetSharedTable("a",nil)
assert(r:GetSharedTable("a")~=a)
r:SetSharedTable("a",a)
assert(r:GetSharedTable("a").foo==4)
local t=Instance.new("TeleportOptions")
local data={nested={true,false}}
t:SetTeleportData(data)
data.nested[2]=true
assert(t:GetTeleportData().nested[2]==false)
t:GetTeleportData().nested[2]=true
assert(t:GetTeleportData().nested[2]==false)
assert(t:Clone():GetTeleportData()==nil)
local x=Instance.new("InputContext")
local y=Instance.new("InputAction",x)
local z=Instance.new("InputBinding",y)
local events={}
y.Pressed:Connect(function()table.insert(events,"+")end)
y.Released:Connect(function()table.insert(events,"-")end)
y.StateChanged:Connect(function(v)table.insert(events,tostring(v))end)
y:Fire(true)
y:Fire(true)
assert(y:GetState())
x.Enabled=false
assert(not y:GetState())
task.wait()
assert(table.concat(events,",")=="+,true,-,false")
x.Enabled=true
z.Type=Enum.InputBindingType.Scriptable
z:Fire(true)
assert(y:GetState())
y.Type=Enum.InputActionType.Direction2D
assert(y:GetState()==Vector2.zero)
y:Fire(Vector2.one)
assert(y:GetState()==Vector2.one)
local ts=game:GetService("Teams")
local tm=Instance.new("Team",ts)
assert(table.find(ts:GetTeams(),tm))
tm.Parent=nil
assert(not pcall(tm.GetPlayers,tm))
print("QA","local data ok")
