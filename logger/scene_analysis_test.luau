local s = game:GetService("SceneAnalysisService")
local function count(root, cls)
    local n = 0
    for _, group in root.Children do
        for _, item in group.Children do
            if item.Name == cls then n += item.Size end
        end
    end
    return n
end
local before = s:GetInstanceCompositionAsync()
local detached = s:GetUnparentedInstancesAsync()
local folder = Instance.new("Folder")
local flag = Instance.new("BoolValue",folder)
flag.Name = "User label"
local pending = s:GetUnparentedInstancesAsync()
assert(pending.Size == detached.Size + 2 and count(pending,"BoolValue") == 1)
folder.Parent = workspace
local current = s:GetInstanceCompositionAsync()
assert(current.Size == before.Size + 2 and count(current,"BoolValue") == count(before,"BoolValue")+1)
assert(s:GetUnparentedInstancesAsync().Size == detached.Size)
current.Children[1].Size = -1
assert(s:GetInstanceCompositionAsync().Children[1].Size >= 0)
local copy = folder:Clone()
assert(s:GetUnparentedInstancesAsync().Size == detached.Size + 1)
copy.Parent = workspace
assert(s:GetInstanceCompositionAsync().Size == before.Size+4)
folder:Destroy()
assert(s:GetInstanceCompositionAsync().Size == before.Size+2)
assert(s:GetUnparentedInstancesAsync().Size == detached.Size+2)
local memory = s:GetScriptMemoryAsync()
assert(memory.Size >= 0 and memory.Children[1].Size == memory.Size)
assert(s:GetAudioMemoryAsync().Size == 0)
assert(s:GetTriangleCompositionAsync().Sizes.Drawcalls == 0)
print("QA", "scene analysis ok")
