local bus = Instance.new("BindableEvent")

task.spawn(function()
    local label, value = bus.Event:Wait()
    print(label, value)
end)

task.delay(0.25, function()
    bus:Fire("ready", 42)
end)

return bus.Event:Wait()
