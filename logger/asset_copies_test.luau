local assets=game:GetService("AssetService")
local img=assets:CreateEditableImage({Size=Vector2.new(3,2)})
local m=assets:CreateEditableMesh()
local a=m:AddVertex(Vector3.new(1,2,3))
local b=m:AddVertex(Vector3.new(5,2,3))
local c=m:AddVertex(Vector3.new(1,9,3))
local tri=m:AddTriangle(a,b,c)
local u0=m:AddUV(Vector2.new(0,0))
local u1=m:AddUV(Vector2.new(1,0))
local u2=m:AddUV(Vector2.new(0,1))
m:SetFaceUVs(tri,{u0,u1,u2})
local function by(im)
 local x=im:ReadPixelsBuffer(Vector2.zero,im.Size)
 return buffer.len(x),buffer.readu32(x,0),buffer.readu32(x,4)
end

local cm=Content.fromObject(m)

local ci=Content.fromObject(img)
assert(ci.SourceType==Enum.ContentSourceType.Object and ci.Object==img and ci.Uri==nil)
assert(ci==Content.fromObject(img) and ci~=cm and ci~=Content.none)
assert(not pcall(Content.fromObject,workspace))
local clone=assets:CreateEditableImageAsync(ci)
local state,saved=assets:CreateDataModelContentAsync(ci)
assert(state==Enum.CreateContentResult.Success and saved.SourceType==Enum.ContentSourceType.Opaque and saved.Object==nil)
img:WritePixelsBuffer(Vector2.zero,Vector2.one,buffer.fromstring("abcd"))
local function first(i)return buffer.readu32(i:ReadPixelsBuffer(Vector2.zero,Vector2.one),0)end
assert(first(clone)==0 and first(assets:CreateEditableImageAsync(saved))==0)
assert(first(assets:CreateEditableImageAsync(ci))==0x64636261)
local surface=assets:CreateSurfaceAppearanceAsync({ColorMap=ci,NormalMap=ci})
assert(surface.ColorMapContent.Object==img and surface.NormalMapContent==ci)
local decal=assets:CreateDecalAsync({TextureContent=ci})
assert(decal.TextureContent==ci and decal.ColorMapContent==ci and decal.Texture=="")
decal.ColorMap=""
assert(decal.TextureContent==Content.none)
assert(assets:CreateTextureAsync({MetalnessMapContent=ci}).MetalnessMapContent==ci)
local label=Instance.new("ImageLabel")
label.ImageContent=ci
assert(label.ImageContent.Object==img and label.Image=="")
assert(not pcall(function()assets:CreateEditableImageAsync(cm)end))
local model=assets:CreateEditableMeshAsync(cm)
local flexible=assets:CreateEditableMeshAsync(cm,{FixedSize=false})
local part=assets:CreateMeshPartAsync(cm,{RenderFidelity=Enum.RenderFidelity.Performance})
assert(part.MeshContent==cm and part.RenderFidelity==Enum.RenderFidelity.Performance)
assert(model.FixedSize and not flexible.FixedSize and model:GetFaceUVs(tri)[1]==u0)
m:SetPosition(a,Vector3.zero)
assert(model:GetPosition(a)==Vector3.new(1,2,3) and part.MeshSize==Vector3.new(4,7,.001))
assert(not pcall(function()assets:CreateMeshPartAsync(cm,{Bad=true})end))
img:Destroy()
assert(img.Size==Vector2.one and first(img)==0)
do
local assets=game:GetService("AssetService")
local function square(flip,notex,solo)
 local m=assets:CreateEditableMesh()
 local v={}local u={}
 for i,s in {Vector2.new(0,0),Vector2.new(1,0),Vector2.new(1,1),Vector2.new(0,1)}do
  v[i]=m:AddVertex(Vector3.new(s.X*2-1,s.Y*2-1,0))
  u[i]=m:AddUV(s)
 end
 local function tri(i,j,k)
  if flip then i,j=j,i end
  local id=m:AddTriangle(v[i],v[j],v[k])
  if not notex then m:SetFaceUVs(id,{u[i],u[j],u[k]}) end
 end
 tri(1,2,3)if not solo then tri(1,3,4)end
 return m
end
local function make(n)return assets:CreateEditableImage({Size=Vector2.new(n,n)})end
local function pixels(r)
 local buf=r:ReadPixelsBuffer(Vector2.zero,r.Size)local out={}
 for i=0,buffer.len(buf)-1,4 do table.insert(out,string.format("%02x%02x",buffer.readu8(buf,i),buffer.readu8(buf,i+3)))end
 return table.concat(out,".")
end
local m=square()
local src=make(4)
local buf=buffer.create(64)
for i=0,15 do buffer.writeu32(buf,4*i,0xff000000+(i+1)*12)end
src:WritePixelsBuffer(Vector2.zero,src.Size,buf)
local proj={Position=Vector3.new(0,0,1),Direction=-Vector3.zAxis,Up=Vector3.yAxis,Size=Vector3.new(2,2,3)}
local brush={Decal=src,FadeAngle=90,BlendIntensity=1,ColorBlendType=Enum.ImageCombineType.Overwrite}
local read={AlphaBlendType=Enum.ImageAlphaType.Default,FadeAngle=90,ColorBlendType=Enum.ImageCombineType.Overwrite}

local out=make(4)
out:DrawImageProjected(m,proj,brush)
assert(first(out)==0xff00009c)
local inverse=make(4)
inverse:SampleImageProjected(m,out,proj,read)
assert(pixels(inverse)==pixels(src))
assert(not pcall(function()out:DrawImageProjected(m,proj,{Decal=src})end))
assert(not pcall(function()out:SampleImageProjected(m,src,proj,{})end))
local tilted=table.clone(proj)
tilted.Direction=Vector3.new(1,0,-1).Unit
tilted.Position=Vector3.zero
local fade=table.clone(brush)
fade.FadeAngle=0
local tile=make(1)
tile:WritePixelsBuffer(Vector2.zero,Vector2.one,buffer.fromstring(string.char(80,0,0,255)))
tile:DrawImageProjected(m,tilted,fade)
assert(first(tile)==0xff00007f)
local blank=make(4)
blank:DrawImageProjected(square(true),proj,brush)
assert(first(blank)==0)
end
print("QA","asset copies ok")
