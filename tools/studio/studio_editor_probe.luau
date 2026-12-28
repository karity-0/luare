local function fmt(t)
 if type(t) ~= "table" then return tostring(t) end
 local out={}
 for k,v in pairs(t) do table.insert(out,tostring(k).."="..fmt(v))end
 table.sort(out)
 return "{"..table.concat(out,",").."}"
end
local function q(name,f)
 local a=table.pack(pcall(f))
 local s={}
 for i=1,a.n do s[i]=fmt(a[i]) end
 print("QA",name,table.concat(s,"|"))
end
local e=game:GetService("AvatarEditorService")
local function visit(t,prefix)
 local count=0
 for k,v in pairs(t) do
  local key=prefix.."/"..(type(k)=="number" and "num:" or "str:")..tostring(k)
  if type(v)=="table" and next(v) then
   count+=visit(v,key)
  else
   local ty=typeof(v)
   local value=ty=="number" and string.format("%.17g",v) or tostring(v)
   if ty=="table" then value="empty" end
   q(key,function()return ty,value end)
   count+=1
  end
 end
 return count
end
q("count",function()return visit({rules=e:GetAvatarRulesAsync(),heads=e:GetHeadShapesAsync()},"")end)
