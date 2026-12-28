local root=workspace
local pf=game:GetService("PathfindingService")
local p=pf:CreatePath()
local function info(x)
 local w=x:GetWaypoints()local a,b=w[1],w[#w]
 return x.Status,#w,a and a.Position,b and b.Position,a and a.Label,w[2]and w[2].Position
end
local platform=Instance.new("Part")
platform.Anchored=true
platform.Size=Vector3.new(256,2,256)
platform.Position=Vector3.new(0,200,0)
platform.Material=Enum.Material.Brick
platform.Parent=root

local a,b=Vector3.new(-16,204,0),Vector3.new(16,204,0)
p:ComputeAsync(a,b)
assert(p.Status==Enum.PathStatus.Success and #p:GetWaypoints()==9)
local w=p:GetWaypoints()
assert(w[1].Position==Vector3.new(-16,201,0) and w[2].Label=="Brick")
assert(w[2].Action==Enum.PathWaypointAction.Walk)
assert(p:GetPointCoordinates()[9]==Vector3.new(16,201,0))
assert(p:CheckOcclusionAsync(1)==-1 and not pcall(function()p:CheckOcclusionAsync(0)end))
local wall=Instance.new("Part")
wall.Anchored=true
wall.Size=Vector3.new(4,12,16)
wall.Position=Vector3.new(0,207,0)
wall.Parent=workspace
local turn=pf:CreatePath({WaypointSpacing=math.huge})
turn:ComputeAsync(a,b)
local corners=turn:GetPointCoordinates()
assert(#corners>=4 and math.abs(corners[2].Z)>=8)
wall:Destroy()
assert(#pf:FindPathAsync(a,b):GetWaypoints()==9)
assert(#pf:ComputeRawPathAsync(a,b,50):GetWaypoints()==9)
assert(#pf:ComputeSmoothPathAsync(a,b,50):GetWaypoints()==9)
p:ComputeAsync(a,a)
assert(p.Status==Enum.PathStatus.NoPath and #p:GetWaypoints()==0)
assert(not pcall(function()p:ComputeAsync(a,Vector3.new(4000,0,0))end))
platform:Destroy()
print("QA","navigation ok")
