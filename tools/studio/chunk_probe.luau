-- Studio RunScript fixture for a blank place. No remote assets or guest code.
local module = Instance.new("ModuleScript")
module.Name = "Script"
module.Source = [[
local function fail()
    error("chunk probe")
end
local _, message = pcall(fail)
return {script:GetFullName(), debug.info(1,"s"), message, debug.traceback()}
]]
module.Parent = workspace
local ok, result = pcall(require, module)
module:Destroy()
assert(ok, result)
for i, value in ipairs(result) do
    print("LRE_CHUNK|" .. i .. "|" .. value)
end
