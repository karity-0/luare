local p=Instance.new("Part")
p.Size=Vector3.new(2,4,6)
p.CustomPhysicalProperties=PhysicalProperties.new(1,0,0)
assert(p.AssemblyRootPart==nil and not pcall(p.GetNetworkOwner,p))
p.Parent=workspace
assert(p.AssemblyRootPart==p and p:GetNetworkOwner()==nil)
assert(p:GetMass()==48)
for _,a in ipairs({Vector3.new(1,2,3),Vector3.new(2,-3,-1)})do
 for _,b in ipairs({Vector3.zero,Vector3.one,Vector3.new(2,-1,3)})do
  local t=p:AngularAccelerationToTorque(a,b)
  assert((p:TorqueToAngularAcceleration(t,b)-a).Magnitude<1e-4)
 end
end
p.Anchored=true
assert(p.AssemblyMass==math.huge and p:GetMass()==48)
assert(p:TorqueToAngularAcceleration(Vector3.one)==Vector3.zero)
assert(not pcall(p.SetNetworkOwner,p,nil))
p.Parent=nil
assert(p.AssemblyMass==48)
p:Destroy()
print("QA","rigid ok")
