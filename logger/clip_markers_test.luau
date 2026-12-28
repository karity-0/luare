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

local mark=Instance.new("KeyframeMarker",ks:FindFirstChild("K1"))
mark.Name="mid" mark.Value="ok"
local id=clips:RegisterAnimationClip(ks)
assert(type(id)=="string" and #id==32 and provider:RegisterKeyframeSequence(ks)==id)
local saved=clips:GetAnimationClipAsync(id)
assert(saved~=ks and #saved:GetKeyframes()==3)
ks.Name="changed"
assert(clips:RegisterAnimationClip(ks)~=id and saved.Name=="KeyframeSequence")
a.AnimationId=id
local t=ar:LoadAnimation(a)
local key=""
t.KeyframeReached:Connect(function(k) key=k end)
t:Play(0,1,2)
local value=t:GetMarkerReachedSignal("mid"):Wait()
assert(value=="ok" and key=="K1" and t.TimePosition>=.5)
t.Ended:Wait()
assert(not t.IsPlaying and t.TimePosition==1 and #ar:GetPlayingAnimationTracks()==0)
t:Play(0,1,-1)
task.wait(.1)
assert(t.TimePosition<1 and t.TimePosition>.8)
t:Stop(.05)
t.Ended:Wait()
assert(#ar:GetPlayingAnimationTracks()==0)
print("QA","markers ok")
