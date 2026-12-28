local t=game:GetService("TextService")
local p=Instance.new("GetTextBoundsParams")
assert(p.Size==20 and p.Text=="" and p.Width==0 and not p.RichText)
p.Size=16.9 p.Text="abc"
assert(t:GetTextBoundsAsync(p)==Vector2.new(20,16))
p.Width=15
assert(t:GetTextBoundsAsync(p)==Vector2.new(14,32))
p.Size=150
assert(p.Size==100)
p:Destroy()
local s=game:GetService("LocalizationService")
local x=Instance.new("LocalizationTable",s)
x:SetEntries({{Key="one",Source="Hello",Values={fr="Salut"}}})
local a=s:GetTableEntries()
assert(a[1][1].Key=="one" and a[1][1].Values.fr=="Salut")
a[1][1].Key="changed"
assert(s:GetTableEntries()[1][1].Key=="one")
local label=Instance.new("TextLabel")
local z=Instance.new("LocalizationTable")
z:SetEntries({{Key="other",Source="Bye",Values={}}})
label.RootLocalizationTable=z
local list=s:GetTableEntries(label)
assert(list[1][1].Key=="other" and list[2][1].Key=="one")
label:Destroy() z:Destroy()
x:Destroy()
local m,n=Instance.new("Part"),Instance.new("Part")
n.Position=Vector3.new(8,0,0)
local em=Instance.new("AudioEmitter",m)
local li=Instance.new("AudioListener",n)
assert(em:GetAudibilityFor(li)==.5 and li:GetAudibilityFor(em)==.5)
em:SetDistanceAttenuation({[0]=1,[32]=0})
assert(em:GetAudibilityFor(li)==.75)
li.AudioInteractionGroup="other"
assert(em:GetAudibilityFor(li)==.75)
m.Anchored=true n.Anchored=true
m.Parent=workspace n.Parent=workspace
assert(em:GetAudibilityFor(li)==0)
m:Destroy() n:Destroy()
local filter=Instance.new("AudioFilter")
filter.Gain=6
assert(math.abs(filter:GetGainAt(2000)-6)<.001)
filter.FilterType=Enum.AudioFilterType.Lowpass24dB
assert(math.abs(filter:GetGainAt(4000)+23.93645)<.001)
filter.Q=100
assert(filter.Q==10)
filter:Destroy()
print("QA","local services ok")
