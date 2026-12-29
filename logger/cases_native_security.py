import os
import unittest
from flow import summarize


class SecurityCases:
    def test_legacy_globals(self):
        self.trace("""assert(Workspace==workspace and Game==game and ypcall==pcall)
local result=table.pack(ypcall(function() return 1,nil,2,nil end))
assert(result.n==5 and result[1] and result[2]==1 and result[4]==2)
assert(not ypcall(error,"caught"))
local s=Instance.new("Script")
assert(s.RunContext==Enum.RunContext.Legacy and script.RunContext==s.RunContext)
s.Enabled=nil
assert(s.Enabled==false and s.Disabled==true)
s.Enabled=1
assert(s.Enabled==true and s.Disabled==false)
s.Disabled="yes"
assert(s.Disabled==true and s.Enabled==false)
s:Destroy()""")

    def test_executor_sandbox(self):
        self.trace("assert(getgenv==nil and readfile==nil and writefile==nil and request==nil)")
        self.trace("""
assert(getgenv().request==request and type(request)=="function")
assert(not pcall(readfile,"/etc/passwd"))
writefile("a", "one")
writefile("a", "two"..string.char(0))
assert(readfile("a")=="two"..string.char(0))
assert(not pcall(request,{Url="https://example.invalid/"}))
""","--executor","executor")
        self.trace('assert(not pcall(readfile,"a"))',"--executor","executor")

    def test_environment_profile(self):
        self.trace("""
assert(game.PlaceId==920587237 and game.GameId==11111111111 and game.JobId=="job-1")
local p=game.Players.LocalPlayer
assert(p.Name=="Alice" and p.UserId==5000000123 and game.Players.Alice==p)
assert(game.Players:GetPlayerByUserId(p.UserId)==p)
""","--place-id","920587237","--game-id","11111111111","--job-id","job-1",
                   "--player-name","Alice","--user-id","5000000123","--executor","executor")
        self.assertEqual(self.rows[0]["profile"],dict(PlaceId=920587237,GameId=11111111111,
            JobId="job-1",PlayerName="Alice",UserId=5000000123,executor="executor"))

    def test_task_signal_and_limits(self):
        self.trace("""local b=Instance.new("BindableEvent")
b.Event:Connect(function() task.wait() print("awake") end)
b:Fire()""")
        self.assertTrue(next(r for r in self.rows if r["event"]=="callback_yield")["waiting"])
        self.assertIn('print("awake")',[r["code"] for r in self.rows])
        self.trace("task.defer(function() while true do task.wait() end end)","--limit","500",status=3)
        self.assertEqual(self.rows[-1]["reason"],"instruction budget")
        self.trace("local function f() task.spawn(f) end f()",status=3)
        self.assertEqual(self.rows[-1]["reason"],"task nesting budget")

    @unittest.skipUnless(os.name=="nt","Windows job limits")
    def test_windows_job_limits(self):
        for mode in ("check","trace"):
            for flags in ((),("--job-limits",)):
                self.trace("return 42",*flags,mode=mode)
                self.assertEqual(self.rows[0]["windows_job"],
                    {"processes":1,"commit_mib":256,"user_cpu_seconds":15})

    def test_callback_budgets(self):
        self.trace('local b=Instance.new("BindableEvent") b.Event:Connect(function() b:Fire() end) b:Fire()',status=3)
        self.assertEqual(self.rows[-1]["reason"],"callback nesting budget")
        self.trace('local b=Instance.new("BindableEvent") b.Event:Connect(function() while true do end end) b:Fire()', "--limit","500","--summary",status=3)
        self.assertEqual(self.rows[-1]["reason"],"instruction budget")

    def test_change_budget(self):
        self.trace("""local x=Instance.new("Folder")
x.Changed:Connect(function() x.Name=x.Name.."!" end)
x.Name="go" """,status=3)
        self.assertEqual(self.rows[-1]["reason"],"callback nesting budget")

    def test_budget(self):
        for code in ("while true do end", "pcall(function() while true do end end)",
                     "coroutine.resume(coroutine.create(function() while true do end end))"):
            self.trace(code, "--limit", "500", status=3)
            self.assertEqual(self.rows[-1]["event"], "limit")

    def test_limit_trail_and_stack(self):
        src="""local function work()
local n=0
while true do
n+=1
end
end
task.spawn(work)"""
        trails=[]
        for mode in ("--summary","--flow","--json"):
            self.trace(src,mode,"--limit","80",status=3)
            end=self.rows[-1]
            self.assertEqual((end["observed_steps"],end["step_limit"]),(80,80))
            self.assertEqual(end["reason"],"instruction budget")
            self.assertTrue(end["before_instruction"])
            self.assertGreater(end["thread"],1)
            self.assertIn(end["line"],[3,4])
            frame=next(r["frames"][0] for r in self.rows if r.get("stack_id")==end["stack_id"] and "frames" in r)
            self.assertEqual((frame["proto"],frame["pc"]),(end["proto"],end["pc"]))
            self.assertEqual(frame["name"],"work")
            trails.append(end["recent_steps"])
            self.assertEqual(len(trails[-1]),16)
            self.assertEqual(summarize(self.rows)["stop"]["recent_steps"],trails[-1])
        self.assertEqual(trails[0],trails[1])
        self.assertEqual(trails[1],trails[2])
        self.trace(src,"--flow","--limit","81",status=3)
        steps=[r for r in self.rows if r["event"]=="step"]
        fields=("thread","line","pc","proto")
        self.assertEqual([{k:r[k] for k in fields} for r in steps[-17:-1]],trails[0])
        self.assertEqual(steps[-1]["pc"],end["pc"])

    def test_short_limit_preserves_only_seen_steps(self):
        self.trace("local i=0 while true do i+=1 end","--limit","2",status=3)
        self.assertEqual(len(self.rows[-1]["recent_steps"]),2)
        self.assertEqual(summarize([{"event":"suspended"}])["status"],"suspended")
