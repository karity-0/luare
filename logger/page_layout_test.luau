local p=Instance.new("Frame")
p.Size=UDim2.fromOffset(300,100)
local a,b,c=Instance.new("Frame",p),Instance.new("Frame",p),Instance.new("Frame",p)
a.Name="z" b.Name="b" c.Name="a"
local l=Instance.new("UIPageLayout",p)
l.Animated=false
assert(l.CurrentPage==c)
l:Next()
assert(l.CurrentPage==b)
assert(c.AbsolutePosition.X==-300)
l:JumpToIndex(-1)
assert(l.CurrentPage==a)
l:Next()
assert(l.CurrentPage==a)
l.Circular=true
l:Next()
assert(l.CurrentPage==c)
l.Padding=UDim.new(.1,3)
assert(l.AbsoluteContentSize==Vector2.new(966,100))
l.FillDirection=Enum.FillDirection.Vertical
assert(l.AbsoluteContentSize==Vector2.new(300,326))
l:JumpTo(b)
assert(b.AbsolutePosition==Vector2.new(0,-339))
l.Circular=false
l:JumpTo(c)
assert(c.AbsolutePosition==Vector2.new(0,-339))
assert(not pcall(l.JumpTo,l,p))
p:Destroy()
print("QA","page ok")
