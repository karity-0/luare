local s=game:GetService("AvatarCreationService")
local rules=s:GetValidationRules()
local function token(k)
 if typeof(k)=="EnumItem" then return tostring(k) end
 if type(k)=="string"then return "str:"..k end
 if type(k)=="number"then return "num:"..string.format("%.17g",k)end
 return typeof(k)..":"..tostring(k)
end
local count=0
local function walk(path,t)
 for k,v in t do
  local name=path.."/"..token(k)
  if type(v)=="table" and next(v)~=nil then walk(name,v)
  else
   count+=1
   local value=if type(v)=="table" then "empty" elseif typeof(v)=="Vector3"then string.format("vec:%.17g,%.17g,%.17g",v.X,v.Y,v.Z) else token(v)
   print("AR",name,value)
  end
 end
end
walk("",rules)
print("QA","count",count)
local service=game:GetService("TextService")
local families={}
for _,e in Enum.Font:GetEnumItems() do
    if e.Name=="Unknown" then continue end
    local uri=Font.fromEnum(e).Family
    if families[uri] or not string.find(uri,"rbxasset://fonts/families/",1,true) then continue end
    families[uri]=true
    local spec=service:GetFamilyInfoAsync(uri)
    local a={spec.Name}
    for _,face in spec.Faces do
        table.insert(a,face.Name..":"..face.Weight.Name..":"..face.Style.Name)
    end
    print("QA",e.Name,"true|"..uri.."|"..table.concat(a,";"))
end
print("QA","catalog complete")
