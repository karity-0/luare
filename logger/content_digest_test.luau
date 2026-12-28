local e=game:GetService("EncodingService")
local function hex(s)return (s:gsub(".",function(k)return string.format("%02x",string.byte(k))end))end
for m,expected in pairs({
 Md5="900150983cd24fb0d6963f7d28e17f72",
 Sha1="a9993e364706816aba3e25717850c26c9cd0d89d",
 Sha256="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
})do
 local algorithm=Enum.HashAlgorithm[m]
 local raw=e:ComputeStringHash("abc",algorithm)
 assert(hex(raw)==expected)
 assert(buffer.tostring(e:ComputeBufferHash(buffer.fromstring("abc"),algorithm))==raw)
end
assert(hex(e:ComputeStringHash("x\0\255y","Sha256"))=="a8c1a06223eec2a48f162176593ca7780818c72b3718ea2f58f3df1f9c0b2c34")
assert(buffer.len(e:ComputeBufferHash(buffer.create(0),4))==32)
assert(not pcall(e.ComputeBufferHash,e,"abc",2))
assert(not pcall(e.ComputeStringHash,e,"abc"))
local c=Instance.new("Camera")
assert(not pcall(c.Interpolate,c,CFrame.identity,CFrame.identity,.1))
c.CameraType=Enum.CameraType.Scriptable
local a,b=CFrame.new(1,2,3),CFrame.new(4,5,6)
c:Interpolate(b,a,.3)
c:Interpolate(a,b,.1)
c.InterpolationFinished:Wait()
assert(c.CFrame==a and c.Focus==b)
print("QA","content ok")
