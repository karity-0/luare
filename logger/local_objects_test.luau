local a=game:GetService("AvatarEditorService")
assert(a:GetAccessoryType(Enum.AvatarAssetType.HairAccessory)==Enum.AccessoryType.Hair)
assert(a:GetAccessoryType(Enum.AvatarAssetType.Shirt)==Enum.AccessoryType.Unknown)
local h=Instance.new("HapticEffect")
assert(not pcall(h.GetWaveformKeys,h))
h.Type=Enum.HapticEffectType.Custom
h:SetWaveformKeys({FloatCurveKey.new(.5,.1),FloatCurveKey.new(0,1),FloatCurveKey.new(.5,.2)})
local keys=h:GetWaveformKeys()
assert(#keys==2 and keys[1].Time==0 and keys[2].Value==math.abs(Vector3.new(.1,0,0).X))
local path=game:GetService("PathfindingService"):CreatePath({AgentHeight=5})
assert(path.Status==Enum.PathStatus.NoPath and #path:GetWaypoints()==0)
local p=Instance.new("Part")
p.CFrame=CFrame.new(3,4,5)
local d=Instance.new("DragDetector")
local att=Instance.new("Attachment",p)
att.Position=Vector3.new(1,2,3)
d.ReferenceInstance=att
assert(d:GetReferenceFrame().Position==Vector3.new(4,6,8))
local s=Instance.new("StyleSheet")
local r,t=Instance.new("StyleRule"),Instance.new("StyleRule")
s:SetStyleRules({t,r})
assert(s:GetStyleRules()[2]==r and r.Parent==s and r.Priority==1)
local service=game:GetService("LogService")
local root=service:GetLogger("Root")
local child=root:GetLogger("Child")
assert(root==service:GetLogger("Root") and child.FullPath=="Root.Child")
assert(typeof(child)=="Object" and not child:IsA("Instance"))
child:Info("qa-sample-local")
task.wait()
local found=false
for _,item in service:GetLogHistory()do
 if item.message=="qa-sample-local" then found=item.messageType==Enum.MessageType.MessageInfo end
end
assert(found)
for _,x in {h,path,p,d,s}do x:Destroy()end
print("QA","local objects ok")
