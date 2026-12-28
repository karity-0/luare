do
local r=game:GetService("ReflectionService")
local j=game:GetService("HttpService")
local function normalize(t)
 local k=typeof(t)
 if k=="string" or k=="number" or k=="boolean" then return t end
 if k=="table" then
  local out={}
  for key,val in t do out[key]=normalize(val) end
  return out
 end
 return {__value=k,text=tostring(t)}
end
local function dump(k,c,t)
 local v=j:JSONEncode(normalize(t))
 for i=1,#v,1500 do print("RMD",k,c,i,v:sub(i,i+1499))end
end
local classes=r:GetClasses()
for _,c in classes do
 dump("C",c.Name,c)
 for _,kind in {"GetPropertiesOfClass","GetMethodsOfClass","GetEventsOfClass"} do
  local ok,items=pcall(r[kind],r,c.Name)
  if ok and items then
   local direct={}
   local order={}
   for _,item in items do
    if item.Owner==c.Name then table.insert(direct,item) end
    if order[#order]~=item.Owner then table.insert(order,item.Owner) end
   end
   dump(kind:sub(4,4),c.Name,direct)
  end
 end
end
print("RMD_END",#classes)
end
do
local r=game:GetService("ReflectionService")
local classes=r:GetClasses()
local nameToIndex={}
for i,x in classes do nameToIndex[x.Name]=i end
for idx,x in classes do
 local names={}
 for _,fn in {"GetPropertiesOfClass","GetMethodsOfClass","GetEventsOfClass"}do
 local sequence={}
 local prev,count=nil,0
 for _,v in r[fn](r,x.Name)do
  if v.Owner~=prev then
   if prev then table.insert(sequence,tostring(nameToIndex[prev]).."x"..count) end
   prev=v.Owner count=0
  end
  count+=1
 end
 if prev then table.insert(sequence,tostring(nameToIndex[prev]).."x"..count)end
 table.insert(names,table.concat(sequence,","))
 end
 print("RORD",x.Name,table.concat(names,"/"))
end
for _,cap in {SecurityCapabilities.new(),SecurityCapabilities.new(Enum.SecurityCapability.Basic),SecurityCapabilities.new(Enum.SecurityCapability.Animation)}do
 local visible={}
 for _,c in r:GetClasses({Security=cap})do table.insert(visible,tostring(nameToIndex[c.Name]))end
 print("RCAP",tostring(cap).."=",table.concat(visible,","))
end
print("RORD_END",#classes)
end
do
local r=game:GetService("ReflectionService")
local classes=r:GetClasses()
local index={}
for i,c in classes do index[c.Name]=i end
local function capture(name,cap)
 local items={}
 for _,c in r:GetClasses({Security=cap})do table.insert(items,index[c.Name]) end
 print("RSEC",name,table.concat(items,","))
end
capture("None",SecurityCapabilities.new())
for _,cap in Enum.SecurityCapability:GetEnumItems()do capture(cap.Name,SecurityCapabilities.new(cap))end
capture("Pair",SecurityCapabilities.new(Enum.SecurityCapability.Basic,Enum.SecurityCapability.Animation))
print("RSEC_END")
end
do
local r=game:GetService("ReflectionService")
local caps={SecurityCapabilities.new()}
for _,v in Enum.SecurityCapability:GetEnumItems()do table.insert(caps,SecurityCapabilities.new(v))end
local n=0
for _,c in r:GetClasses()do
 for _,kind in {"P","E"} do
  local query=if kind=="P" then r.GetPropertiesOfClass else r.GetEventsOfClass
  local pending={}
  for _,m in query(r,c.Name,{ExcludeInherited=true})or{}do
   if m.Owner==c.Name and next(m.Permits or {})==nil then pending[m.Name]={}end
  end
  if next(pending)then
   for i,mask in caps do
    local items=query(r,c.Name,{Security=mask,ExcludeInherited=true})
    if items then
     for _,v in items do
      local list=pending[v.Name]
      if list then table.insert(list,i-1)end
     end
    end
   end
   for name,ids in pending do
    print("RACCESS",kind,c.Name,name.."="..table.concat(ids,","))
    n+=1
   end
  end
 end
end
print("RACCESS_END",n)
end
