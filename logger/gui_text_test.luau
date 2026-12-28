for _,c in ipairs({"TextButton","TextBox","TextLabel"})do
 local v=Instance.new(c)
 local orig=c=="TextButton" and "Button" or c=="TextBox" and "TextBox" or "Label"
 assert(v.Text==orig and v.ContentText==orig and not v:IsPropertyModified("Text"))
 v.Text="hello"
 assert(v:GetStyled("Text")=="hello" and v:IsPropertyModified("Text"))
 v:ResetPropertyToDefault("Text")
 assert(v.Text==orig and v.ContentText==orig)
 v.RichText=true
 v.Text="<b>Hi</b> &amp; <i>you</i>"
 assert(v.ContentText=="Hi & you")
 v.Text="a<br/>b"
 assert(v.ContentText=="a\nb")
 v.TextScaled=true
 assert(v.TextWrapped and v.TextWrap)
 v.TextWrapped=false
 assert(not v.TextScaled and not v.TextWrap)
 v.TextSize=20
 assert(v.TextSize==20 and v.FontSize==Enum.FontSize.Size24)
 v.FontSize=Enum.FontSize.Size28
 assert(v.TextSize==28)
 v.TextSize=1000
 v.LineHeight=-4
 assert(v.TextSize==100 and v.LineHeight==0)
end
local f=Instance.new("Frame")
f.Transparency=.5
assert(f.BackgroundTransparency==.5 and f.SelectionOrder==0)
local i=Instance.new("ImageButton")
assert(i.AutoButtonColor and i.TileSize==UDim2.fromScale(1,1) and i.Image=="")
print("QA","gui text ok")
