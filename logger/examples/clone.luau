local template = Instance.new("Model")
local part = Instance.new("Part", template)
part.Name = "Handle"
part:SetAttribute("label", "original")
template.PrimaryPart = part

local hidden = Instance.new("Folder", template)
hidden.Archivable = false

local copy = template:Clone()
copy.Handle:SetAttribute("label", "copy")
return copy.PrimaryPart == copy.Handle, copy.Parent, #copy:GetChildren(),
    part:GetAttribute("label"), copy.Handle:GetAttribute("label")
