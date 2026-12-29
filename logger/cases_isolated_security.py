import isolated


class SecurityCases:
    def test_button_wait_and_limits(self):
        rows,paths=self.ui_trace(b"""
local signal=make("Confirm").Activated
local obj,n=signal:Wait()
print(typeof(obj),n)
""")
        self.assertEqual(rows[-1]["event"],"suspended")
        self.assertEqual(paths[0]["status"],"return")
        self.assertIn('print("Instance", 1)',[r["code"] for r in paths[0]["rows"]])
        for value in (0,-1,True,2**31,"1"):
            with self.assertRaises(ValueError):
                isolated.capture(b"",local_source=True,ui_choice=value)
        rows,paths=self.ui_trace(b"""
for i=1,8 do make(tostring(i)).Activated:Connect(function() print(i) end) end
""")
        self.assertEqual(len(paths),6)
        self.assertEqual(next(r["ui_skipped"] for r in rows if r["event"]=="ui_choices"),2)

    def test_button_isolation_and_prefix(self):
        from unittest.mock import patch
        rows,paths=self.ui_trace(b"""
make("Network").Activated:Connect(function()
    assert(io==nil and require==nil)
    game:HttpGet("https://invalid.invalid")
end)
""")
        self.assertEqual(rows[-1]["event"],"return")
        self.assertTrue(any(r["event"]=="blocked" for r in paths[0]["rows"]))
        self.assertTrue(any(r["event"]=="callback_error" for r in paths[0]["rows"]))
        src=b'local gui=Instance.new("ScreenGui",game:GetService("CoreGui"));local b=Instance.new("TextButton",gui);b.Activated:Connect(function() print("no") end)'
        _,base=isolated.collect(src,"logger-linux",buttons=False)
        import json
        choice=next(json.loads(r) for r in base.splitlines() if b'"event":"ui_choices"' in r)["choices"][0]
        changed=isolated.capture(b'print("different");'+src,local_source=True,ui_choice=choice["signal"])
        with patch.object(isolated,"capture",return_value=changed):
            result=isolated.explore_buttons(src,base)
        path=next(json.loads(r) for r in result.splitlines() if b'"event":"ui_choices"' in r)["ui_paths"][0]
        self.assertEqual(path["status"],"mismatch")
        self.assertNotIn("rows",path)

    def test_nested_source_limits(self):
        import json
        for src,reason in (
                (b'local f=assert(loadstring("while true do end"));coroutine.wrap(f)()','instruction budget'),
                (b'for i=1,129 do pcall(loadstring,"return 0") end','loadstring compile budget'),
                (b'local s=string.rep(" ",9*1024*1024);loadstring(s);loadstring(s)','loadstring compile budget')):
            rc,raw=isolated.capture(src,limit=20000,local_source=True)
            self.assertEqual(rc,3,raw[-500:])
            self.assertEqual(json.loads(raw.splitlines()[-1])['reason'],reason)

    def test_guest_network_denial_and_player_children(self):
        rc,out=isolated.capture(b"""
local p=game:GetService("Players").LocalPlayer
for _,k in {"PlayerGui","PlayerScripts","Backpack"} do
    local child=p:WaitForChild(k)
    assert(child==p[k] and child.Parent==p and child==p:FindFirstChildOfClass(k))
end
local get=game.HttpGet
assert(type(get)=="function")
assert(not pcall(get,game,"https://invalid.invalid/"))
assert(not pcall(function() game:HttpPost("https://invalid.invalid/","data") end))
""")
        self.assertEqual(rc,0,out[-450:])
        self.assertEqual(out.count(b'"event":"blocked"'),2)
        self.assertIn(b'"operation":"HttpGet"',out)
        self.assertIn(b'"operation":"HttpPost"',out)

    def test_legacy_globals(self):
        src=b"""assert(Workspace==workspace and Game==game and ypcall==pcall)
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
s:Destroy()
assert(Wait~=wait and Spawn~=spawn and Delay~=delay)
local t=elapsedTime()
assert(type(t)=="number" and ElapsedTime()>=t)
local x=0
Spawn(function() x+=1 end)
Delay(0.1,function() x+=10 end)
Wait(0.2)
assert(x==11 and elapsedTime()-t>=0.19)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_http_stub_loader(self):
        import json, subprocess, sys, tempfile
        from pathlib import Path
        urls=["https://example.invalid/one","https://example.invalid/two"]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            mapping=root/"map.json"
            mapping.write_text(json.dumps(dict(zip(urls,["one.lua","two.lua"]))))
            (root/"one.lua").write_text('loadstring(game:HttpGetAsync("'+urls[1]+'"))()')
            (root/"two.lua").write_text('assert(io==nil and require==nil) print(729)')
            source=b'loadstring(game:HttpGet("https://example.invalid/one"))()'
            proc=subprocess.run([sys.executable,"-I",str(isolated.ROOT/"isolated.py"),"--stdin",
                                 "--http-stubs",str(mapping)],input=source,capture_output=True,timeout=25)
            self.assertEqual(proc.returncode,0,proc.stderr)
            rows=list(map(json.loads,proc.stdout.splitlines()))
            self.assertEqual(rows[-1]["requested_urls"],urls)
            self.assertEqual([r["code"] for r in rows if r["event"]=="output"],["print(729)"])
            self.assertEqual(sum(r.get("compiled") is True for r in rows),2)
            self.assertNotIn(str(root).encode(),proc.stdout)
            (root/"two.lua").write_bytes(b"x"*(1024*1024+1))
            with self.assertRaises(ValueError):isolated.read_stubs(mapping)

    def test_http_stub_boundaries(self):
        for mapping in ({"file:///etc/passwd":b"x"},{"http://a":b"x"*(1024*1024+1)},
                        {f"https://example.invalid/{i}":b"" for i in range(33)},
                        {f"https://example.invalid/{i}":b"x"*(1024*1024) for i in range(5)}):
            with self.assertRaises(ValueError):isolated.capture(b"",stubs=mapping)
        rc,out=isolated.capture(b'''local url="https://example.invalid/key"
assert(not pcall(game.HttpGet,game,url.."?different"))
assert(not pcall(game.HttpPost,game,url,"body"))
assert(game:HttpGet(url)==string.char(0,10,255))
''',stubs={"https://example.invalid/key":bytes([0,10,255])})
        self.assertEqual(rc,0,out[-500:])

    def test_http_stub_request(self):
        import json
        url="https://example.invalid/test"
        src=b'local r=request({Url="https://example.invalid/test"}) assert(r.Success and r.StatusCode==200 and r.Body=="ok")'
        rc,out=isolated.capture(src,profile={"executor":"executor"},stubs={url:b"ok"})
        self.assertEqual(rc,0,out[-600:])
        rc,out=isolated.capture(src,profile={"executor":"executor"})
        self.assertEqual(rc,1)
        self.assertEqual(json.loads(out.splitlines()[-1])["requested_urls"],[url])
        self.assertIn(b'"event":"blocked"',out)

    def test_executor_sandbox(self):
        plain=b"assert(getgenv==nil and writefile==nil and readfile==nil and request==nil)"
        rc,out=isolated.capture(plain)
        self.assertEqual(rc,0,out[-600:])
        profile={"executor":"executor"}
        rc,out=isolated.capture(b'''assert(getgenv().readfile==readfile)
assert(not pcall(readfile,"/etc/passwd"))
writefile("state","abc")
assert(readfile("state")=="abc")
assert(not pcall(request,{Url="https://example.invalid/"}))
local full=string.rep("A",1024*1024)
writefile("full",full)
assert(readfile("full")==full)
assert(not pcall(writefile,"big",string.rep("A",1024*1024+1)))
''',profile=profile)
        self.assertEqual(rc,0,out[-600:])
        self.assertIn(b'"event":"blocked"',out)
        rc,out=isolated.capture(b'assert(not pcall(readfile,"state"))',profile=profile)
        self.assertEqual(rc,0,out[-600:])

    def test_profile_file(self):
        import json, subprocess, sys, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"profile.json"
            path.write_text('{"PlaceId":42,"PlayerName":"Test"}')
            proc=subprocess.run([sys.executable,"-I",str(isolated.ROOT/"isolated.py"),"--stdin",
                                 "--profile",str(path)],input=b'assert(game.PlaceId==42)',
                                 capture_output=True,timeout=25)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads(proc.stdout.splitlines()[0])["profile"]["PlayerName"],"Test")
            for bad in ('{"PlaceId":1,"PlaceId":2}'," "*4096+"{}","null"):
                path.write_text(bad)
                with self.assertRaises(ValueError):isolated.read_profile(path)

    def test_profile_validation(self):
        for bad in ([], {"PlaceId":True},{"GameId":-1},{"UserId":2**53},{"PlayerName":""},
                    {"PlayerName":"a/b"},{"JobId":"a"*129},{"executor":"other"},{"unknown":1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                isolated.capture(b"",profile=bad)

    def test_profile(self):
        import json
        profile=dict(PlaceId=920587237,GameId=11111111111,PlayerName="Alice",
                     UserId=5000000123,JobId="job-1",executor="plain")
        rc,out=isolated.capture(b'''assert(game.PlaceId==920587237 and game.GameId==11111111111)
local p=game.Players.LocalPlayer
assert(game.JobId=="job-1" and p.Name=="Alice" and p.UserId==5000000123)''',profile=profile)
        self.assertEqual(rc,0,out[-600:])
        self.assertEqual(json.loads(out.splitlines()[0])["profile"],profile)

    def test_load53_argument_checks(self):
        src=b"""local called=false
local function reader() called=true end
assert(not pcall(load) and not pcall(load,nil) and not pcall(load,{}))
assert(not pcall(load,reader,{}) and not pcall(load,"",nil,{}))
local f,e=load(reader)
assert(f==nil and type(e)=="string" and not called)"""
        rc,out=isolated.capture(src,binary="logger53-linux")
        self.assertEqual(rc,0,out[-600:])

    def test_isolation_before_source(self):
        import subprocess
        import selectors
        import time
        from unittest.mock import patch

        for binary in ("logger-linux", "logger53-linux"):
            with self.subTest(binary=binary):
                # Hold the input pipe empty until the kernel policy is active.
                with subprocess.Popen(
                    [isolated.ROOT/".build"/binary, "trace", "-", "--json", "--summary", "--limit", "10000"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    close_fds=True, env={}, cwd="/", bufsize=0
                ) as child, selectors.DefaultSelector() as sel:
                    try:
                        sel.register(child.stdout, selectors.EVENT_READ)
                        isolated.await_isolation(sel, child, time.monotonic()+3)
                        lines = isolated.Path(f"/proc/{child.pid}/status").read_text().splitlines()
                        fields = dict(line.split(":",1) for line in lines if ":" in line)
                        self.assertEqual(int(fields["Seccomp"]), 2)
                        self.assertEqual(int(fields["NoNewPrivs"]), 1)
                        self.assertNotIn("0", fields["Uid"].split())
                        for key in ("CapPrm", "CapEff", "CapInh", "CapAmb"):
                            self.assertEqual(int(fields[key],16), 0)
                    finally:
                        if child.poll() is None:
                            child.kill()
                        child.wait(timeout=3)

                with patch.object(isolated, "READY", b"wrong-marker"), patch.object(isolated.os, "write") as send:
                    with self.assertRaisesRegex(RuntimeError, "Isolation unavailable"):
                        isolated.capture(b"return 1", binary=binary)
                    send.assert_not_called()

    def test_workers(self):
        for worker in ('logger-linux','logger53-linux'):
            with self.subTest(worker=worker):
                isolated.verify(worker)
                rc,raw=isolated.capture(b'assert(loadfile==nil and dofile==nil and package==nil); print(12345)',binary=worker)
                self.assertEqual(rc,0)
                self.assertIn(b'print(12345)',raw)
                rc,raw=isolated.capture(b'pcall(loadstring,"return 7")',binary=worker)
                self.assertIn(b'"event":"blocked"',raw)
                self.assertEqual(isolated.summarize(rc,raw)['outcome'],'dynamic_load')
                rc,raw=isolated.capture(b'error("intentional")',binary=worker)
                self.assertEqual(rc,1)
                self.assertIn(b'"event":"error"',raw)
                with self.assertRaises(ValueError):
                    isolated.capture(b' '*(isolated.MAX+1),binary=worker)

    def test_lua53_coroutine_limit(self):
        rc,out=isolated.capture(b"for i=1,1000 do coroutine.wrap(function() for j=1,500 do end end)() end",limit=20000,binary="logger53-linux")
        self.assertEqual(rc,3)
        self.assertIn(b'"event":"limit"',out)

    def test_guest_hooks_cannot_reset_meter(self):
        for body in (b'debug.sethook();while true do end',
                     b'debug.sethook(function() while true do end end,"",5);while true do end',
                     b'while true do debug.sethook(nil) end'):
            rc,raw=isolated.capture(body,binary='logger53-linux',limit=10000)
            self.assertEqual(rc,3)
            self.assertIn(b'instruction limit',raw)
        rc,out=isolated.capture(b'local l=os.setlocale();assert(os.setlocale("invalid")==nil and os.setlocale()==l)',binary='logger53-linux')
        self.assertEqual(rc,0,out[-300:])

    def test_effects_meter_equivalence(self):
        import json
        src=b"""local function spin(i)
    local s=0
    for j=1,i do s+=j end
    return s
end
local co=coroutine.create(function() task.wait(0.01) print(spin(9)) end)
assert(coroutine.resume(co))
assert(coroutine.resume(co))
task.spawn(function() spin(12) end)
local n=0
while true do n+=spin(17) end"""
        for budget in (1,16,100,65535,65536,65537,135001):
            def run(light):
                rc,raw=isolated.capture(src,limit=budget,effects_only=light)
                trace=[json.loads(x) for x in raw.splitlines()]
                self.assertEqual(rc,3,raw[-500:])
                end=trace[-1]
                self.assertEqual(end["observed_steps"],budget)
                self.assertEqual(end["reason"],"instruction budget")
                self.assertEqual(len(end["recent_steps"]),min(budget,16))
                return (end["recent_steps"],end["proto"],end["pc"],
                        [(r['thread'],r['code']) for r in trace if r['event'] in ('output','task_manual')])
            self.assertEqual(run(False),run(True))

    def test_clean_last_attempt_on_compact_cpu_limit(self):
        import json,time
        from unittest.mock import patch
        seed=712
        src=b'print(1) while true do end'
        opts=dict(compact=True,effects_only=True,optimize=True,replay_seed=seed)
        rc,first=isolated.capture(src,limit=1000,replay_seed=seed)
        alt,raw=isolated.capture(src,limit=2000,**opts)
        header,sep,last=raw.rstrip().rpartition(b'\n')
        limit=json.loads(last)
        limit['reason']='CPU budget'
        limited=alt,header+sep+json.dumps(limit).encode()+b'\n'
        final=isolated.capture(b'print(1) loadstring("return 7")()',limit=2000,**opts)
        deadline=time.monotonic()+25
        with patch.object(isolated,'capture',side_effect=[limited,final]) as cap:
            code,out=isolated.clean_retry(src,rc,first,deadline)
            self.assertEqual(cap.call_count,2)
            for call in cap.call_args_list:
                self.assertTrue(call.kwargs['compact'])
                self.assertEqual(call.kwargs['deadline_cap'],deadline)
                self.assertEqual(call.kwargs['replay_seed'],seed)
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual(code,1)
        self.assertEqual(rows[0]['prior_compact_retry']['reason'],'CPU budget')
        self.assertEqual(rows[0]['compact_retry']['status'],'error')
        self.assertEqual(sum(r['event']=='output' for r in rows),1)
        self.assertEqual(sum(r['event']=='blocked' for r in rows),1)
        with patch.object(isolated,'capture',side_effect=[limited,limited]) as cap:
            code,out=isolated.clean_retry(src,rc,first,deadline)
            self.assertEqual(code,3)
            self.assertEqual(cap.call_count,2)
            self.assertNotIn('compact',json.loads(out.splitlines()[0]))
        with patch.object(isolated,'capture',return_value=limited) as cap, patch.object(isolated,'retry_effects',return_value=(rc,first)) as effects:
            isolated.clean_retry(src,rc,first,time.monotonic()+4)
            self.assertEqual(cap.call_count,1)
            effects.assert_called_once()

    def test_optimized_metering(self):
        import json
        src=b"""assert(io==nil and require==nil and os.execute==nil and debug.sethook==nil)
local function run()
    print(math.floor(42.1))
    pcall(loadstring,"print(1234)")
    while true do end
end
coroutine.wrap(run)()"""
        for opt in (0,1):
            for budget in (65535,65536,65537):
                rc,out=isolated.capture(src,limit=budget,effects_only=True,optimize=opt)
                rows=list(map(json.loads,out.splitlines()))
                self.assertEqual(rc,3,out[-400:])
                self.assertEqual(rows[0]['optimization'],opt)
                self.assertEqual(rows[-1]['observed_steps'],budget)
                self.assertEqual(rows[-1]['reason'],'instruction budget')
                self.assertEqual(sum(x['event']=='blocked' for x in rows),1)
                self.assertEqual([x['code'] for x in rows if x['event']=='output'],['print(42)'])

    def test_cpu_checkpoint_retry(self):
        import json, time
        src=b"local i=0 while i<10000 do i+=1 end return i"
        rc,out=isolated.capture(src,limit=5000,replay_seed=52)
        self.assertEqual(rc,3)
        # Simulate a soft CPU checkpoint without depending on machine speed.
        rows=out.splitlines()
        tail=json.loads(rows[-1])
        tail["reason"]="CPU budget"
        cpu=b"\n".join(rows[:-1]+[json.dumps(tail).encode()])+b"\n"
        alt,trace=isolated.retry_effects(src,rc,cpu,time.monotonic()+5)
        self.assertEqual(alt,0)
        first=json.loads(trace.splitlines()[0])
        self.assertEqual(first["initial_steps"],5000)
        self.assertEqual(first["replay_seed"],52)
        self.assertTrue(first["effects_only"])
        sealed=rows[0]+b'\n{"event":"blocked"}\n'+cpu.partition(b"\n")[2]
        self.assertEqual(isolated.retry_effects(src,rc,sealed,time.monotonic()+5),(rc,sealed))

    def test_calendar_iso_fields_and_zone_limits(self):
        rc,out=isolated.capture(b"""local function zone(s)
    local d=DateTime.fromIsoDate("1970-01-01T00:00:00"..s)
    return d and d.UnixTimestampMillis
end
assert(zone("-12")==43200000 and zone("-12:01")==nil)
assert(zone("+14")==-50400000 and zone("+14:01")==nil)
assert(zone("-11:60")==43200000 and zone("+13:60")==-50400000)
assert(zone("+00:120")==-7200000 and zone("+00:99")==-5940000)
assert(zone("+1:02:03")==-3723000 and zone("+1.5")==-3900000)
assert(zone("+0010")==-36000000 and zone("+010")==-36000000)
assert(zone("Z+02")==-7200000 and zone(" UTC")==0 and zone("+01 ")==-3600000)
assert(zone("+")==nil and zone("-")==0 and zone("+:30")==nil)
assert(zone("+01Z")==nil and zone("!")==nil)
assert(zone("+"..string.rep("9",100))==nil)
local function parse(s)
    local d=DateTime.fromIsoDate(s)
    return d and d.UnixTimestampMillis
end
assert(parse(" 1970-01-01")==0 and parse("1970/01/02")==86400000)
assert(parse("1970-01-01T12/34/56")==45296000 and parse("1970-01-01T12x34y56")==45296000)
assert(parse("1970-01-01T12+01")==43260000 and parse("1970-01-01T12:34+01")==45241000)
assert(parse("1970-01-01T12::34")==nil and parse("1970-01-01T12:34:5")==nil)
assert(parse("1970-01-01T12:34:56abc+02")==38096000)""")
        self.assertEqual(rc,0,out[-500:])

    def test_lookup_site_budget(self):
        import json
        src=b"""local r=Random.new(11)
local t={1,2}
local k=r:NextInteger(1,1)
local n=0
for i=1,1500 do
    if i==1499 then t[1]=2 end
    if t[k]==1 then n+=1 end
end
if r:NextInteger(9,9)==9 then print(n) end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            tests=[r for r in rows if r.get('input_expression')]
            self.assertEqual(sum(bool(x.get('key_dependency')) for x in tests),2,tests[:3])
            self.assertIn('NextInteger(9, 9)',tests[-1]['input_expression'])
            sites=rows[-1]['lookup_sites']
            self.assertEqual(len(sites),1,sites)
            site=sites[0]
            self.assertEqual(sorted([site['yes'],site['no']]),[2,1498])
            self.assertEqual(site['changes'],1)
            self.assertGreater(site['last_change'],site['first'])
            self.assertEqual(rows[-1]['late_input_count'],1498)

    def test_shared_table_capacity(self):
        import json
        src=b"""local r=Random.new(11)
local t={}
for i=1,96 do t[i]=r:NextInteger(3,3) end
local u=table.clone(t)
table.move(u,1,96,97,u)
if u[192]==3 then print("last") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual(rows[-1]['transfers']['dropped'],0)
            linked=[row for row in rows if row.get('input_expression')]
            calls=[row['seq'] for row in rows if row.get('event')=='call' and 'NextInteger' in row.get('code','')]
            self.assertEqual(len(calls),96)
            self.assertEqual(linked[-1]['inputs'],[calls[-1]])

    def test_retained_origin_capacity(self):
        import json
        for n in (10,32,41):
            src=b"local r=Random.new(7) local v=0\n"+b"v+=r:NextInteger(1,1)\n"*n
            src+=b"if v=="+str(n).encode()+b" then print('ok') end"
            rc,out=isolated.capture(src,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            events=[r['seq'] for r in rows if r['event']=='call' and 'NextInteger' in r['code']]
            self.assertEqual(len(events),n)
            last=next(r for r in rows if r.get("input_expression"))
            self.assertEqual(last["inputs"],events if n<=32 else events[:8]+events[-24:])
            self.assertEqual(bool(last.get("inputs_partial")),n>32)

    def test_register_source_budget(self):
        import json
        for count in (24,80):
            src=("local rng=Random.new(10)\nlocal t=table.create("+str(count)+",rng:NextInteger(5,5))\n"
                 "local function last(...) return select(-1,...) end\n"
                 "if last(table.unpack(t))==5 then print('found') end").encode()
            for optimize in (False,True):
                rc,out=isolated.capture(src,optimize=optimize)
                self.assertEqual(rc,0,out[-300:])
                rows=list(map(json.loads,out.splitlines()))
                stats=rows[-1]["tracked_registers"]
                self.assertEqual(stats["limit"],64)
                self.assertEqual(stats["peak"],min(count,64))
                if count==24:
                    self.assertTrue(next(r for r in rows if r["event"]=="condition").get("inputs"))
                    self.assertEqual(rows[-1]["transfers"]["dropped"],0)
                else:
                    self.assertGreaterEqual(rows[-1]["transfer_drops"]["registers"],16)

    def test_shuffle_holes_and_result_limit(self):
        import json
        src=b"""local r=Random.new(77)
local copy=r:Clone()
local sparse=table.create(8)
sparse[1]=1
sparse[7]=7
assert(not pcall(r.Shuffle,r,sparse))
assert(r:NextNumber()==copy:NextNumber())
for _,n in ipairs({0,1,128,129}) do
    local t=table.create(n+10)
    for i=1,n do t[i]=i end
    r:Shuffle(t)
    for i=n,2,-1 do copy:NextInteger(1,i) end
    assert(r:NextNumber()==copy:NextNumber())
end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,effects_only=opt,optimize=opt)
            self.assertEqual(rc,0,out[-500:])
            rows=[x for x in map(json.loads,out.splitlines()) if "shuffle_length" in x]
            self.assertEqual([x["shuffle_length"] for x in rows],[0,1,128,129])
            for x in rows[:-1]:
                self.assertEqual(sorted(x["shuffle_order"]),list(range(1,x["shuffle_length"]+1)))
            self.assertNotIn("shuffle_order",rows[-1])

    def test_seeded_worker_retries(self):
        import json,time
        src=b"""local a=math.random()
local b=Random.new():NextNumber()
math.randomseed(1729)
print(a,b,math.random(),Random.new(123):NextNumber())
local n=0
for i=1,8000 do n+=i end
return n"""
        seed=543210987654321
        def values(raw):
            records=list(map(json.loads,raw.splitlines()))
            self.assertEqual(records[0]['replay_seed'],seed)
            return next(r["code"] for r in records if r["event"]=="output")
        rc,raw=isolated.capture(src,limit=1000,replay_seed=seed)
        self.assertEqual(rc,3,raw[-400:])
        expected=values(raw)
        rc,other=isolated.retry_effects(src,rc,raw,time.monotonic()+5)
        self.assertEqual(rc,0,other[-400:])
        self.assertTrue(json.loads(other.splitlines()[0])["effects_only"])
        self.assertEqual(values(other),expected)
        rc,fast=isolated.capture(src,compact=True,optimize=True,effects_only=True,replay_seed=seed)
        self.assertEqual(rc,0)
        self.assertEqual(values(fast),expected)
        rc,initial=isolated.collect(src,"logger-linux")
        seed=json.loads(initial.splitlines()[0])["replay_seed"]
        rc,replay=isolated.collect(src,"logger-linux",replay_seed=seed)
        self.assertEqual(values(initial),values(replay))
        for bad in (True,-1,2**53,"4"):
            with self.assertRaises(ValueError):isolated.capture(src,replay_seed=bad)

    def test_health_limits_and_signals(self):
        import json
        src=b"""local h=Instance.new("Humanoid")
assert(h.Health==100 and h.MaxHealth==100)
local changes,observed,named={},{},0
h.Changed:Connect(function(k) table.insert(changes,k) end)
h.HealthChanged:Connect(function(v)
    assert(v==h.Health and v<=h.MaxHealth)
    table.insert(observed,v)
end)
h:GetPropertyChangedSignal("Health"):Connect(function() named+=1 end)
h.MaxHealth=200
h.Health=155
h.MaxHealth=80
assert(h.Health==155 and named==1)
h.Health=500
h.MaxHealth=90
assert(h.Health==80 and #observed==2 and named==2)
assert(observed[1]==155 and observed[2]==80 and #changes==5)
local copy=h:Clone()
assert(copy.Health==80 and copy.MaxHealth==90)
copy.Health=-5
assert(copy.Health==0 and h.Health==80 and #observed==2)
local seen
task.spawn(function() seen=h.HealthChanged:Wait() end)
h.Health=85.25
task.wait()
assert(seen==85.25 and named==3)
h.Health={}
h.Health={}
assert(h.Health==0 and named==4 and #observed==4 and observed[4]==0)"""
        for light in (False,True):
            rc,out=isolated.capture(src,effects_only=light)
            self.assertEqual(rc,0,out[-700:])
            self.assertTrue(any(r.get("scalar_result")=="85.25" for r in map(json.loads,out.splitlines())))

    def test_sandbox_globals(self):
        src=b'local r=Rect.new(Vector2.new(3,4),Vector2.new(9,7)); assert(r.Width==6 and r.Height==3 and r.Min==Vector2.new(3,4)); _G.flag=true; assert(getfenv()._G.flag)'
        self.assertEqual(isolated.capture(src)[0],0)
        self.assertEqual(isolated.capture(b"assert(_G.flag==nil)")[0],0)
