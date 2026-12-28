local root = Instance.new("Folder")

root.ChildAdded:Once(function(child)
    child.Name = "Panel"
end)

task.delay(1, function()
    Instance.new("Frame", root)
end)

local missing = root:WaitForChild("Other", 0.25)
local panel = root:WaitForChild("Panel", 2)
task.defer(function()
    panel:Destroy()
end)

return missing, root.ChildRemoved:Wait() == panel
