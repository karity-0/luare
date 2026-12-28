local rig=Instance.new("HumanoidRigDescription")
local j=Instance.new("Motor6D")
rig:SetJoint(Enum.RigLabel.Neck,j)
assert(rig:GetJointFromName("HEAD")==j and rig:GetJoint("Neck")==j)
assert(not pcall(rig.GetJoint,rig,"Head"))
rig:SetJoint("Neck",nil)
assert(rig:GetJoint("Neck")==nil)
assert(#rig:GetR6JointNames()==6 and #rig:GetR15JointLabels()==15)
local p=Instance.new("Part") p.Position=Vector3.new(10,20,30)
local b=Instance.new("Bone",p) b.CFrame=CFrame.new(3,4,0)
local ik=Instance.new("IKControl")
ik.ChainRoot=p ik.EndEffector=b
assert(ik:GetChainLength()==5 and ik:GetChainCount()==1)
assert(ik:GetNodeWorldCFrame(2).Position==Vector3.new(13,24,30))
assert(ik:GetNodeLocalCFrame(2).Position==Vector3.new(3,4,0))
ik.ChainRoot=nil
assert(ik:GetChainCount()==0 and ik:GetNodeWorldCFrame(1)==CFrame.identity)
local root=Instance.new("Frame")
local box=Instance.new("Frame",root)
local d=Instance.new("UIDragDetector",box)
root.Position=UDim2.fromScale(.25,.5)
root.Rotation=23
assert(d:GetReferencePosition()==root.Position and d:GetReferenceRotation()==23)
d.ReferenceUIInstance=box
assert(d:GetReferenceRotation()==0)
d.ReferenceUIInstance=nil
root.Size=UDim2.fromOffset(400,200)
d.DragRotation=15
d.DragUDim2=UDim2.new(.5,1,.25,2)
d.DragUDim2=UDim2.new(.5,1,.25,2)
assert(box.Rotation==15 and box.Position==UDim2.fromOffset(201,52))
local con=d:AddConstraintFunction(1,function() end)
assert(con.Connected)
con:Disconnect()
assert(not con.Connected)
for _,x in {root,ik,p,j,rig} do x:Destroy() end
print("QA","rig ok")
