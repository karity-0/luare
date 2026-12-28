local cs=game:GetService("CollectionService")
local tag="__traceTag"
local root=Instance.new("Folder")
local a=Instance.new("Folder",root)
a.Name="first"
a:AddTag(tag)
assert(not table.find(cs:GetAllTags(),tag))
local plus,minus=cs:GetInstanceAddedSignal(tag),cs:GetInstanceRemovedSignal(tag)
assert(table.find(cs:GetAllTags(),tag) and #cs:GetTagged(tag)==0)
assert(plus==cs:GetInstanceAddedSignal(tag) and plus~=minus)
assert(not rawequal(plus,cs:GetInstanceAddedSignal(tag)))
assert(not pcall(cs.GetInstanceRemovedSignal,cs,""))
local seen={}
local once=nil
plus:Once(function(i)once=i end)
local link=plus:Connect(function(i) table.insert(seen,"+"..i.Name) end)
minus:Connect(function(i) table.insert(seen,"-"..i.Name) end)
root.Parent=workspace
cs:AddTag(a,tag)
root.Parent=game:GetService("ReplicatedStorage")
local b=a:Clone()
b.Name="second" b.Parent=root
b:RemoveTag(tag)
cs:RemoveTag(b,tag)
root.Parent=nil
root.Parent=workspace
root:ClearAllChildren()
task.wait()
assert(once==a and table.concat(seen,",")=="+first,+second,-second,-first,+first,-first",table.concat(seen,","))
assert(#cs:GetTagged(tag)==0)
link:Disconnect()
local got=nil
task.spawn(function() got=plus:Wait() end)
root:AddTag(tag)
task.wait()
assert(got==root and #seen==6)
root:Destroy()
local c=game:GetService("ContextActionService")
local function cb()return Enum.ContextActionResult.Pass end
assert(not next(c:GetBoundActionInfo("__test")))
c:BindAction("__test",cb,true,Enum.KeyCode.One,"tool")
c:BindActionAtPriority("__first",cb,false,-1.6,Enum.UserInputType.MouseButton1)
c:SetTitle("__test","primary")
c:SetDescription("__test","select")
c:SetImage("__test","asset")
c:SetPosition("__test",UDim2.fromOffset(20,30))
local info=c:GetAllBoundActionInfo()
assert(info.__first.priorityLevel==-2 and info.__first.stackOrder<info.__test.stackOrder)
assert(info.__test.title=="primary" and info.__test.description=="select" and info.__test.image=="asset")
info.__test.inputTypes[1]="bad"
assert(not pcall(c.BindAction,c,"__test",cb,false,42))
assert(c:GetBoundActionInfo("__test").inputTypes[1]==Enum.KeyCode.One)
c:BindAction("__test",cb,false)
assert(not c:GetBoundActionInfo("__test").title and not c:GetBoundActionInfo("__test").inputTypes)
c:UnbindAction("__first")
assert(not next(c:GetBoundActionInfo("__first")))
c:UnbindAllActions()
assert(not c:GetAllBoundActionInfo().__test)
print("QA","events ok")
