local player = game:GetService("Players").LocalPlayer
local r = Instance.new("RemoteFunction")
local input = {v=2}
r.OnServerInvoke = function(peer, a, b, ...)
    assert(peer == nil and a ~= input and b ~= input and a ~= b)
    a.v = 13
    assert(b.v == 2)
    return a, b, select("#", ...), ...
end
local values = table.pack(r:InvokeServer(input, input, nil, 7, nil))
assert(values.n == 6 and values[1].v == 13 and values[2].v == 2 and input.v == 2)
assert(values[3] == 3 and values[4] == nil and values[5] == 7 and values[6] == nil)
assert(not pcall(function() return r.OnServerInvoke end))
r.OnClientInvoke = function(...) return select("#", ...), ... end
local result = table.pack(r:InvokeClient(player, "text", nil, false, nil))
assert(result.n == 5 and result[1] == 4 and result[2] == "text" and result[4] == false)
local cycle = {}
cycle[1] = cycle
local ok, why = pcall(r.InvokeServer, r, cycle)
assert(not ok and string.find(why, "cyclic", 1, true))
r.OnServerInvoke = nil
local order = {}
local completed = 0
for i=1,3 do
    local thread = task.spawn(function()
        local n = r:InvokeServer(i)
        assert(n == i*2)
        completed += 1
    end)
    if i == 2 then task.cancel(thread) end
end
r.OnServerInvoke = function(_, x)
    table.insert(order,x)
    return x * 2
end
r.OnServerInvoke = function() error("completed request delivered twice") end
r.OnServerInvoke = nil
assert(table.concat(order,",") == "1,3" and completed == 0)
task.wait()
assert(completed == 2)
r.OnClientInvoke = function(x)
    task.wait()
    return x, nil, 8
end
local y = table.pack(r:InvokeClient(player,9))
assert(y.n == 3 and y[1] == 9 and y[2] == nil and y[3] == 8)
r.OnServerInvoke = function()
    task.wait()
    error("waited",0)
end
ok, why = pcall(function() return r:InvokeServer() end)
assert(not ok and why == "waited",tostring(why))
r.Parent = game:GetService("ReplicatedStorage")
assert(not pcall(r.InvokeClient,r,player))
local resumed = false
local thread = task.spawn(function() r:InvokeServer() resumed = true end)
task.wait()
assert(not resumed and coroutine.status(thread) == "suspended")
task.cancel(thread)
print("QA","remote callbacks ok")
