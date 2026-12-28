local ui=Instance.new("ScreenGui")
local f=Instance.new("Frame",ui)
f.Size=UDim2.fromOffset(100,100)
local b=Instance.new("TextButton",f)
b.Position=UDim2.fromOffset(50,50)
b.Size=f.Size
assert(#ui:GetGuiObjectsAtPosition(70,70)==0)
ui.Parent=game:GetService("StarterGui")
assert(#ui:GetGuiObjectsAtPosition(70,70)==0)
local p=game:GetService("Players").LocalPlayer
if p then
 local pg=p.PlayerGui
 ui.Parent=pg
 local targets=pg:GetGuiObjectsAtPosition(60,60)
 assert(targets[1]==b and targets[2]==f and #targets==2)
 f.ZIndex=2
 assert(ui:GetGuiObjectsAtPosition(60,60)[1]==f)
 ui.ZIndexBehavior=Enum.ZIndexBehavior.Sibling
 assert(ui:GetGuiObjectsAtPosition(60,60)[1]==b)
 assert(pg:GetGuiObjectsAtPosition(125,125)[1]==b)
 f.ClipsDescendants=true
 assert(#pg:GetGuiObjectsAtPosition(125,125)==0)
 f.Visible=false
 assert(#pg:GetGuiObjectsAtPosition(70,70)==0)
 f.Visible=true
 local top=Instance.new("ScreenGui",pg)
 top.DisplayOrder=5
 local overlay=Instance.new("Frame",top)
 overlay.Size=f.Size
 assert(pg:GetGuiObjectsAtPosition(70,70)[1]==overlay)
 top.Enabled=false
 assert(pg:GetGuiObjectsAtPosition(70,70)[1]==b)
 top:Destroy()
end
ui:Destroy()
print("QA","hit ok")
