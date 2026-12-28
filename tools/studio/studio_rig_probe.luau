local function fmt(t)
 if type(t) ~= "table" then return tostring(t) end
 local out={}
 for k,v in pairs(t) do table.insert(out,tostring(k).."="..fmt(v))end
 table.sort(out)
 return "{"..table.concat(out,",").."}"
end
local function q(name,f)
 local a=table.pack(pcall(f))
 local s={}
 for i=1,a.n do s[i]=fmt(a[i]) end
 print("QA",name,table.concat(s,"|"))
end
local p=game:GetService("Players")
local d=Instance.new("HumanoidDescription")
local function build(r,n)
 local a=p:CreateHumanoidModelFromDescription(d,r)
 local h=a:FindFirstChildOfClass("Humanoid")
 local dec=h:GetAppliedDescription()
 q(n.."state",function()return h.RigType,h.RootPart,h.HipHeight,dec.HeadColor,dec.LeftArmColor,dec.HeightScale,dec.HeadScale,dec.BodyTypeScale,dec.ProportionScale,dec.WidthScale,dec.DepthScale,a:GetExtentsSize()end)
 local j=a:GetDescendants()
 local function idx(v)return v==a and 0 or table.find(j,v) or -1 end
 for i,v in j do
  q(n..i,function()
   local parent=idx(v.Parent)
   if v:IsA("BasePart") then return parent,v.ClassName,v.Name,v.Size,v.CFrame,v.CanCollide,v.Massless,v.Transparency,v.Color,v.Anchored,v.Material end
   if v:IsA("Motor6D") then return parent,v.ClassName,v.Name,idx(v.Part0),idx(v.Part1),v.C0,v.C1 end
   if v:IsA("NoCollisionConstraint") then return parent,v.ClassName,v.Name,idx(v.Part0),idx(v.Part1) end
   if v:IsA("Constraint") then return parent,v.ClassName,v.Name,idx(v.Attachment0),idx(v.Attachment1) end
   if v:IsA("Attachment") then return parent,v.ClassName,v.Name,v.CFrame end
   if v:IsA("ValueBase") then return parent,v.ClassName,v.Name,v.Value end
   return parent,v.ClassName,v.Name
  end)
 end
 a:Destroy()
end
q("default",function()return d.BodyTypeScale,d.ProportionScale,d.HeightScale,d.HeadScale,d.WidthScale,d.DepthScale end)
for i,r in {Enum.HumanoidRigType.R6,Enum.HumanoidRigType.R15} do q("builder"..i,function()build(r,i==1 and "r" or "s")end)end
