local bus = Instance.new("BindableEvent")
local total = 0

local function add(value)
    total += value
    print("Total", total)
end

local connection = bus.Event:Connect(add)
bus.Event:Once(function(value)
    print("First", value)
end)

bus:Fire(3)
bus:Fire(5)
connection:Disconnect()
bus:Fire(10)
return total
