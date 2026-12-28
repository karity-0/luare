local pending = task.delay(5, print, "cancelled")
task.cancel(pending)

task.spawn(function()
    print("started")
    task.wait(0.5)
    print("resumed")
end)
task.defer(print, "deferred")
print("main")
task.wait(0.25)
print("quarter")
return "done"
