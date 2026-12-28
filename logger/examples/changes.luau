local folder = Instance.new("Folder")

folder:GetPropertyChangedSignal("Name"):Connect(function()
    folder:SetAttribute("label", folder.Name)
end)

task.defer(function()
    folder.Name = "Workspace items"
    folder.Name = "Workspace items"
end)

local key = folder.AttributeChanged:Wait()
return key, folder:GetAttribute(key)
