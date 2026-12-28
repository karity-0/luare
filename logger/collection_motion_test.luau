local cs=game:GetService("CollectionService")
local root=Instance.new("Folder",workspace)
local a=Instance.new("Frame",root)
local b=Instance.new("Frame",root)
a.Name="A" b.Name="B"
local set=cs:CreateCollection("> Frame",root)
assert(typeof(set)=="CollectionHandle" and set:GetCount()==2)
local names={}
set:ForEach(function(i)names[i.Name]=true end)
assert(names.A and names.B)
set.Enabled=false
assert(set:GetCount()==0)
set.Enabled=true
assert(set:GetCount()==2 and cs:GetCollections(a)[1]==set)
assert(not pcall(function()set.Query=".foo"end))
a.Parent=nil
assert(set:GetCount()==1)
a.Parent=root
task.wait()
assert(set:GetCount()==2)
set:Destroy()
assert(not pcall(function()return set:GetCount()end))
local target=UDim2.fromOffset(50,24)
local goal=UDim2.fromOffset(5,8)
local callbacks={}
local function cb(name)return function(s)callbacks[name]=s end end
assert(a:TweenSizeAndPosition(target,target,"Out","Linear",.05,false,cb("size")))
assert(not a:TweenSize(goal))
assert(a:TweenPosition(goal,Enum.EasingDirection.Out,Enum.EasingStyle.Linear,0,true,cb("pos")))
assert(b:TweenSize(goal,"Out","Linear",1,false,cb("old")))
assert(b:TweenSize(target,"Out","Linear",0,true,cb("new")))
assert(not next(callbacks))
for i=1,20 do task.wait(.025) end
assert(a.Size==target and a.Position==goal and b.Size==target)
assert(callbacks.size==Enum.TweenStatus.Completed and callbacks.pos==Enum.TweenStatus.Completed)
assert(callbacks.old==Enum.TweenStatus.Canceled and callbacks.new==Enum.TweenStatus.Completed)
root:Destroy()
print("QA","motion ok")
