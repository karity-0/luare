local players = game:GetService("Players")
local user = players.LocalPlayer
local frame = Instance.new("Frame")
frame.Name = "Panel"
frame.Parent = user.PlayerGui
print(frame.Name)
for i = 1, 3 do
    frame.Position = UDim2.fromOffset(i, i * 2)
end
frame.Changed:Connect(function(property)
    print(property)
end)
local ok = pcall(function()
    error("demo failure")
end)
return ok, frame
