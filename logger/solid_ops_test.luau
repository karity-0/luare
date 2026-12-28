local g=game:GetService("GeometryService")
local function part(x,y,z,sx,sy,sz)
 local p=Instance.new("Part")
 p.Size=Vector3.new(sx or 4,sy or 4,sz or 4)
 p.CFrame=CFrame.new(x,y,z)
 p.Anchored=true
 return p
end
local a,b=part(0,0,0),part(2,0,0)
a.Name="Source" a.Color=Color3.new(1,0,0) a.Transparency=.25 a.Material=Enum.Material.Wood a.CanCollide=false
local function near(x,y)assert(math.abs(x-y)<0.0001)end
local union=g:UnionAsync(a,{b})[1]
assert(union:IsA("UnionOperation") and union.Position==a.Position and union.Size==Vector3.new(6,4,4))
assert(union.ExtentsCFrame.Position==Vector3.xAxis and union.Color==a.Color)
near(union.Mass,33.6)
local intersect=g:IntersectAsync(a,{b})[1]
assert(intersect.ClassName=="IntersectOperation" and intersect.Size==Vector3.new(2,4,4))
local cut=g:SubtractAsync(a,{b})[1]
near(cut.CenterOfMass.X,-1)
near(cut:GetMass(),11.2)
assert(#g:SubtractAsync(a,{a})==0)
local c=part(0,0,0,2,8,8)
local split=g:SubtractAsync(a,{c})
assert(#split==2 and split[1].Size==Vector3.new(1,4,4))
local whole=g:SubtractAsync(a,{c},{SplitApart=false})[1]
assert(whole.Size==a.Size)
near(whole.Mass,11.2)
local hollow=g:SubtractAsync(a,{part(0,0,0,2,2,2)})[1]
near(hollow.Mass,19.6)
a.Parent=workspace
local legacy=a:UnionAsync({b})
assert(legacy.Position==Vector3.xAxis and legacy.Size==union.Size)
b.Position=Vector3.new(12,0,0)
assert(a:IntersectAsync({b})==nil and #g:IntersectAsync(a,{b})==0)
assert(#g:UnionAsync(a,{b})==2)
local saved=union:Clone()
saved.Position=Vector3.new(10,0,0)
local sep=g:SeparateAsync({saved})
assert(#sep==2 and sep[1].Position==Vector3.new(12,0,0) and sep[2].Position==saved.Position)
local neg=g:NegateAsync({c})[1]
assert(neg:IsA("NegateOperation") and not neg.CanCollide)
assert(g:NegateAsync({neg})[1].ClassName=="Part")
local fragments=g:FragmentAsync(a,{Vector3.xAxis,-Vector3.xAxis})
assert(#fragments==2 and fragments[1].Index==1)
local first=fragments[1].Instance
assert(first.ClassName=="MeshPart" and first.Size==Vector3.new(2,4,4))
near(first.CenterOfMass.X,1)
local swept=g:SweepPartAsync(a,{CFrame.new(),CFrame.new(0,8,0)})
assert(swept.MeshSize==Vector3.new(4,12,4))
near(swept.Mass,67.2)
assert(not pcall(function()g:UnionAsync(a,{b},{Unknown=true})end))
assert(not pcall(function()g:UnionAsync(a,{true})end))
local ties=g:FragmentAsync(a,{Vector3.zero,Vector3.zero})
assert(#ties==2 and ties[1].Index~=ties[2].Index)
near(ties[1].Instance.Size.Y+ties[2].Instance.Size.Y,4)
local rounded=part(0,0,0)
rounded.Shape=Enum.PartType.Ball
local ball=g:UnionAsync(rounded,{})[1]
near(ball.Mass,4.05827923*8*.7)
local trail=g:SweepPartAsync(rounded,{CFrame.identity,CFrame.new(0,8,0)})
assert(trail.Size==Vector3.new(4,12,4))
near(trail.Mass,92.207695)
rounded.Shape=Enum.PartType.Cylinder
near(g:UnionAsync(rounded,{})[1].Mass,6.20369046*8*.7)
rounded:Destroy()
a:Destroy()
b:Destroy()
print("QA","solid ops ok")
