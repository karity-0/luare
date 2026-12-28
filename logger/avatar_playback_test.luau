local m=Instance.new("Model",workspace)
local h=Instance.new("Humanoid",m)
local p=Instance.new("Part",m)
p.Anchored=true p.Name="HumanoidRootPart" m.PrimaryPart=p
local ar=Instance.new("Animator",h)
local a=Instance.new("Animation")
a.Name="Motion"
local ks=Instance.new("KeyframeSequence")
ks.Loop=false ks.Priority=Enum.AnimationPriority.Movement
for i=0,2 do
 local f=Instance.new("Keyframe",ks) f.Name="K"..i f.Time=i*.5
 local pose=Instance.new("Pose",f) pose.Name="HumanoidRootPart" pose.CFrame=CFrame.new(i,0,0)
end
local provider=game:GetService("KeyframeSequenceProvider")
local clips=game:GetService("AnimationClipProvider")

local id=clips:RegisterActiveAnimationClip(ks)
a.AnimationId=id
local t=h:LoadAnimation(a)
assert(t.Name=="Motion" and t.Parent==nil and t.Animation==a and t.Length==1)
assert(not t.IsPlaying and t:GetTimeOfKeyframe("K1")==.5)
assert(t:GetMarkerReachedSignal("start")==t:GetMarkerReachedSignal("start"))
assert(not pcall(t.GetTimeOfKeyframe,t,"none"))
assert(not pcall(t.GetInternalDebugData,t))
t:SetParameter("offset",33)
assert(t:GetParameter("offset")==33)
local events={}
ar.AnimationPlayed:Connect(function(x)assert(x==t)table.insert(events,1)end)
t.Stopped:Connect(function()table.insert(events,2)end)
t.Ended:Connect(function()table.insert(events,3)end)
t:Play(0,.75,2)
assert(ar:GetTrackByAnimationId(id)==t and t.WeightTarget==.75)
assert(h:GetPlayingAnimationTracks()[1]==t)
t.Looped=true
t.TimePosition=2.5
assert(t.TimePosition==.5)
t:AdjustSpeed(-2)
t:AdjustWeight(.25,0)
assert(t.Speed==-2 and t.WeightTarget==.25)
t:Stop(0)
assert(not t.IsPlaying and #ar:GetPlayingAnimationTracks()==1)
ar:StepAnimations(.1)
task.wait()
assert(table.concat(events,",")=="1,2,3" and #ar:GetPlayingAnimationTracks()==0)
local v=h:GetAppliedDescription()
assert(v.Parent==nil and v~=h:GetAppliedDescription() and v.HeadScale==1)
local tool=Instance.new("Tool")
h:EquipTool(tool) assert(tool.Parent==m)
h:UnequipTools() assert(tool.Parent==nil)
m:Destroy()
ks:Destroy()
print("QA","avatar ok")
