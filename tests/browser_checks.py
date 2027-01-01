"""Default browser checks are inert. --native-trace runs only the inline fixtures."""
import argparse
import json
import os
import luau_backend
from pathlib import Path
import subprocess
import threading

from luare import IntegratedApplication, make_app_server

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "local-limit": "local x=1;\n"*201,
    "loaded-source": "return 1",
    "loaded-legacy": "return 1",
    "logger": 'print("test")',
    "literals": "local n=1\nprint(n)\n",
    "structured": "local n=1\nprint(n)\nwarn(n)\n",
    "report": "\n".join(json.dumps(row) for row in [
        {"event":"start","line":-1,"code":"-- trace"},
        {"event":"output","line":7,"code":"print('한글 </script><img id=bad>')",
         "thread":1,"stack_id":1,"frames":[{"proto":1,"line":7}],"frame_calls":[0,20]},
        {"event":"output","line":7,"code":"next","thread":1,"stack_id":1,"frame_calls":[0,20]},
        {"event":"output","line":7,"code":"other","thread":2,"stack_id":1,"frame_calls":[0,20]},
        {"event":"output","line":7,"code":"invalid","thread":1,"stack_id":1,"frame_calls":[0,20,0,20]},
    ]),
    "flow": "local function early()\nreturn 1\nend\n-- note\n"+"local x=2\n"*650+"early()\n",
    "patch": "local x=1+2\nprint(x)\n",
    "guards": """local = ; local function f(x) -- 한글
        if x<2 then if x==0 then a() elseif 1==x then b() end elseif 2>=x then c() else d() end
    end; }""",
    "dispatch": """local function f(pc)
        while pc do
            if pc<1 then pc=2 external()
            else if pc<3 then pc=0 x=f() else pc=g["key"] end end
        end
    end""",
    "entry": """local go,make
    go,make=function(v,pc)
        while pc do if pc<1 then pc=2 else if pc<3 then f=make(4,0) pc=false else pc=env.key end end end
        return v
    end,function(tag,n) local f=function(x) return go(x,n) end return f end
    return make(3,2)(1)""",
    "methods": """-- Luraph Obfuscator v15.2 · synthetic fixture
return setmetatable({[4]=math.floor,[9]=string.sub,
init=function(self,x) local score=self[4](x) while true do if score<1 then score=2 elseif score<3 then return self:format(score) else return self:fallback() end end end,
format=function(self,n) return self[9]("processed",1,n) end,
fallback=function(self) return "empty" end},{}):init(3)""",
    "exits": """return (function(env) local function go(pc)
        while pc do if pc<1 then pc=flag and 2 else if pc<3 then pc=4
        else pc=env.flag notify() end end end
        finish() return "🚀"
    end return go(0) end)(_ENV)""",
    "fields": """local function go(pc)
        local k,f,a,t
        while pc do if pc<1 then
            k="sample" f=env[k] f("🌎") f=env.nextField t={} a=t pc=2
        else if pc<3 then holder.flag=true a.ok=holder.flag f(t) pc=4 else pc=nil end end end
    end return go(0)""",
    "join": """local function go(pc)
        local f,v
        while pc do if pc<1 then pc=flag and 1 or 2
        else if pc<2 then f=env.left v="one" pc=3
        else if pc<3 then f=env.right v="two" pc=3
        else f(v) pc=false end end end end
    end return go(0)""",
    "upstream": """local function run(pc)
        local f,x,y
        while pc do
            if pc<1 then pc=flag and 1 or 2
            else if pc<2 then f=env.left x="alpha" pc=3
            else if pc<3 then f=env.right x="beta" pc=3
            else if pc<4 then pc=mode and 4 or 5
            else if pc<5 then y=x pc=6
            else if pc<6 then y=x pc=6
            else f(y) pc=nil end end end end end end
        end
    end return run(0)""",
    "stop": "print(123)\n",
    "observed": 'local x="첫 줄"\nprint(x)\nreturn x\n',
    "continuations": "local bus = Instance.new(\"BindableEvent\")\nbus:Fire()\n",
    "compact": "for i=1,4 do\n    print(1)\n    print(2)\nend\n",
    "external": "local value = game:Read()\nloadstring(value)\n",
    "tasks": "task.defer(print, 42)\n",
    "invocations": "local bus = Instance.new(\"BindableEvent\")\nbus.Event:Once(function() error(\"fail\") end)\nbus:Fire()\n",
    "events": "local f=function() end\nlocal x=game.Changed:Connect(f)\nx:Disconnect()\n",
}


NATIVE_SOURCE = """local bus = Instance.new("BindableEvent")
bus.Event:Once(function()
    for i=1,4 do
        print(1)
        print(2)
    end
    task.wait()
    print("continued")
end)
bus:Fire()
local function choose(x)
    if x then
        print("alpha")
    else
        print("beta")
    end
end
choose(true)
choose(false)
local function leafPrint(...)
    print(...)
end
local function groupPrint(...)
    print("enter")
    leafPrint(...)
    print("leave")
end
for i=1,2 do groupPrint(i+100) end
for i=1,3 do print(i+10) print(i+20) end
local function countdown()
    for i=9,1,-2 do warn(i) end
end
countdown()
local counter=Instance.new("NumberValue")
for i=1,4 do
    counter.Value=i
    print("score",i,10-i,true,nil)
end
for i=1,4 do warn("health",i*5) end
for i=1,5 do
    counter.Name="row"..i
    print("slot "..i.." ready",i)
end
for _,name in ipairs({"ready","busy","paused","busy","done"}) do
    print("state",name)
end
local root=Instance.new("Model")
local child=Instance.new("Folder",root)
local leaf=Instance.new("Part",child)
local duplicate=root:Clone()
local result = game:Read({label="demo",item=duplicate.Folder.Part})
pcall(loadstring,result)
pcall(loadstring,'print("not executed")')
return true
"""


NATIVE_LIMIT_SOURCE = """local function work()
    local n=0
    for i=1,3000000 do
        n+=i
    end
    return n
end
task.spawn(work)
"""


def main(native_trace=False):
    env = os.environ.copy()
    installed = ROOT / ".build/test-browser/node_modules"
    if installed.is_dir():
        env["NODE_PATH"] = str(installed)
    app = IntegratedApplication()
    server = make_app_server(app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cases={"native-control":'local function run(n)\n    if n<2 then\n        print("small")\n    elseif n==2 then\n        print("two")\n    else\n        print("large")\n    end\n    print("done")\nend\nfor i=1,3 do run(i) end\nlocal j=0\nwhile j<3 do\n    j+=1\n    print(j)\nend\nrepeat\n    j-=1\n    print(j)\nuntil j==0\nprint("end")\nlocal a,b=false,true\nif a or b then print("either") end\nif b and a then print("both") else print("single") end\nlocal p=Instance.new("Part")\nif p:IsA("BasePart") then print("base") end\nfor i=3,1,-1 do p.Reflectance=i print(i) end\nlocal k=3\nwhile k>0 do print(k) k-=1 end',"native-path":'local n=4\nif n<5 then print("chosen") else print("other") end\nlocal p=Instance.new("Part")\nlocal m=p.Mass\nif m>0 then print("mass") end\nlocal b=p.Mass\nb=n\nif b>0 then print("near") end',"native-linked":'local p=Instance.new("Part")\np.BrickColor=BrickColor.Red()\nprint(p.Color)',"native-geometry":'local p=Instance.new("Part",workspace)\np.CFrame=CFrame.new(2,3,4)*CFrame.Angles(0,1,0)\nprint(p.CFrame.Position)\nlocal a=Vector3.new(3,4,0)\nprint(a:Dot(a))\np.Size=Vector3.new(1,2,3)\np.CustomPhysicalProperties=PhysicalProperties.new(2,0,0)\nprint(p.Mass)\nRandom.new(-3.75)\nRandom.new()\nRandom.new(123):Shuffle({4,4,4})\ncoroutine.resume(coroutine.create(function() error("nested failure") end))',"native-summary":NATIVE_SOURCE,"native-flow":NATIVE_SOURCE,"native-limit":NATIVE_LIMIT_SOURCE} if native_trace else SOURCES
        if native_trace:
            cases["native-clean"] = 'for i=1,40 do print(1234) end'
            cases["native-fragments"] = 'local x=4\nlocal total=x*7\nprint(total)\nerror("stop",0)'
            cases["native-program"] = ('local i=0 while i<4 do i+=1 if (i<3 and i>0) or i==4 '
                                       'then print(i) else break end end')
            cases["native-dense"] = ('local function choose(x) ' +
                ' '.join(f'if x<{i} then x=x+1 end' for i in range(200)) +
                ' return x end print(choose(10))')
            cases["native-recovery"] = ("local x=5\nlocal y=if x>0 then x*3 else x-4\n"
                                        "local s=0\nfor i=1,100 do s+=i*y end\nprint(s)\nreturn s")
        for name, source in cases.items():
            if name == "methods" and not luau_backend.executable().is_file():
                print("Skipping method map (native Luau inspector unavailable)")
                continue
            path = app.temp_root / (name + (".jsonl" if name=="report" else ".lua" if name=="logger" else ".luau"))
            path.write_text(source, encoding="utf-8")
            app.load_target(path)
            args=["node", "tests/browser_checks.cjs", str(server.server_port), name]
            if native_trace:
                # No file input goes to the VM, including the displayed workspace file.
                trace=luau_backend.collect(source.encode("utf-8"),"trace",summary=name!="native-flow")
                if trace["exit"]!={"native-limit":3,"native-fragments":1}.get(name,0):
                    raise AssertionError("Native fixture failed")
                if name=="native-recovery":
                    # Both panels must coexist when a stored report has trial metadata.
                    trace["events"][0].update(profile={"PlaceId": 12}, replay_seed=7)
                    trace["events"][-1]["exploration"] = dict(
                        primary={"conditions": []},
                        attempts=[dict(seed=7, profile={"PlaceId": 34}, retained=True, status="return")],
                        added=[dict(trial=1, profile_trial=True, observations={"outputs": ['print("trial only")']})])
                if name=="native-limit":
                    # Synthetic fields for imported Linux reports in the Windows browser test.
                    trace["events"][0]["compact_retry"]=dict(steps=123,status="limit",angle_sqrt="float32",vm_depth=3,protected_count=2,protected_peak=99,last_protected_step=100,recent_builtins=[dict(name="string.byte",calls=3,last_step=100)])
                    trace["events"][0]["effects_retry"]=dict(steps=12000,angle_differences=17,visited_sites=13,last_new_site=301,
                                                              table_store_ops=9000,table_create_ops=1,
                                                              numeric_store_pairs=8192,numeric_store_changes=4096,
                                                              last_numeric_store_change=11980,numeric_store_period=0,
                                                              store_site_period=6,store_fixed_slots=3,store_linear_slots=2,
                                                              recent_conditions=[dict(step=11985,thread=1,depth=2,proto=3,pc=7,predicate="5 < 2",result=False)],
                                                              recent_builtins=[dict(name="buffer.readu8",calls=9,last_step=700,
                                                                block_low=0,block_high=8,block_count=9,block_adjacent=2,
                                                                range_calls=9,distinct_offsets=4,untracked_offsets=0,
                                                                last_new_offset=679,block_new_offsets=4),
                                                                dict(name="buffer.writei32",calls=6,last_step=650,
                                                                compared_writes=5,changed_writes=3,last_changed_write=640)])
                report=app.temp_root/(name+".jsonl")
                report.write_text("\n".join(json.dumps(row) for row in trace["events"]),encoding="utf-8")
                args.append(str(report))
            subprocess.run(args,
                           cwd=ROOT, env=env, check=True, timeout=40)
            if app.session or app.logger or path.read_text(encoding="utf-8") != source:
                raise AssertionError("Unexpected target change or runtime session")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        app.close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--native-trace",action="store_true",help="Run the fixed inline Luau fixtures in karity-logger and verify both trace modes")
    main(parser.parse_args().native_trace)
