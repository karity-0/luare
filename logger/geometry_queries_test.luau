local geo=game:GetService("GeometryService")
local p=Instance.new("Part",workspace)
p.Anchored=true
p.Size=Vector3.new(2,4,6)
local sites=geo:GenerateFragmentSites(p,{SiteSpacing=1})
assert(#sites==48 and typeof(sites[1])=="Vector3")
for i,site in sites do
 local v=site+p.Size/2
 local cell=math.floor(v.X)*24+math.floor(v.Y)*6+math.floor(v.Z)+1
 assert(cell==i)
end
local o=Vector3.new(7,0,-4)
local t=geo:GenerateFragmentSites(p,{Origin=o,Radius=2})
assert(type(t[1])=="table" and #t-1+#t[1]==343)
for _,v in t[1]do assert((v-o).Magnitude>=2)end
for i=2,#t do assert((t[i]-o).Magnitude<2)end
assert(not pcall(geo.GenerateFragmentSites,geo,p,{Origin=o}))
assert(not pcall(geo.GenerateFragmentSites,geo,p,{SiteSpacing=0}))
local part=p:Clone()
part.Parent=workspace
local peer=p:Clone()
peer.Position=Vector3.xAxis*2
peer.Parent=workspace
local weld=Instance.new("WeldConstraint",p)
weld.Part0=p
weld.Part1=peer
local function get(mode)
 return geo:CalculateConstraintsToPreserve(p,{part},{weldConstraintPreserve=mode})
end
local modes=Enum.WeldConstraintPreserve
assert(get(modes.Touching)[1].WeldConstraintPart0==part)
assert(#get(modes.None)==0)
part.Position=-Vector3.xAxis*.2
assert(get(modes.Touching)[1].WeldConstraintParent==nil)
assert(get(modes.All)[1].WeldConstraintParent==part)
assert(weld.Parent==p and weld.Part0==p)
part.Position=Vector3.zero
local x=Instance.new("Attachment",p)
local h=Instance.new("HingeConstraint",p)
h.Attachment0=x
assert(get(modes.None)[1].AttachmentParent==part)
assert(not pcall(function() return Instance.new("ScreenGui"):GetLayoutNodeTree()end))
p:Destroy()
part:Destroy()
peer:Destroy()
print("QA","geometry queries ok")
