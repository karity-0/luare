local frame = Instance.new("Frame")
frame.Name = "Status"
frame.Size = UDim2.new(1, -16, 0, 48)
frame.Position = UDim2.fromOffset(8, 12)

local function applyTheme(target, color)
    target.BackgroundColor3 = color
    target:SetAttribute("Accent", color)
    return target.Size.Height.Offset, target:GetAttribute("Accent"):ToHex()
end

local height, accent = applyTheme(frame, Color3.fromRGB(32, 96, 160))
print(frame.Name, height, accent)
return frame
