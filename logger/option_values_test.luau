for _,cls in {"DataStoreSetOptions","DataStoreIncrementOptions"} do
    local options=Instance.new(cls)
    local source={nested={1,2}}
    options:SetMetadata(source)
    source.nested[1]=9
    local snapshot=options:GetMetadata()
    snapshot.nested[2]=9
    assert(options:GetMetadata().nested[1]==1 and options:GetMetadata().nested[2]==2)
    assert(not pcall(options.SetMetadata,options,{"bad"}))
    options:Destroy()
end
local style=Instance.new("StyleQuery")
style:SetConditions({a=false,b=1})
style:SetCondition("b",{})
assert(style:GetCondition("b")==1 and style:GetCondition("a")==false)
style:SetCondition("b",nil)
assert(style:GetCondition("b")==nil)
local rig=Instance.new("DigitsRigDescription")
rig:SetFingerControl(2,Vector3.new(2,.25,-3))
assert(rig:GetFingerControl(2)==Vector3.new(1,.25,-1))
assert(rig:GetFingerControl(0)==Vector3.zero)
local input=Instance.new("AudioDeviceInput")
input:SetUserIdAccessList({1,4,1,2})
local ids=input:GetUserIdAccessList()
table.sort(ids)
assert(table.concat(ids,",")=="1,2,4")
input:Destroy() rig:Destroy() style:Destroy()
print("QA","options ok")
