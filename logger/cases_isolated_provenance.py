import isolated


class ProvenanceCases:
    def test_nested_source(self):
        import json
        src=b"""
local f=assert(loadstring([=[
    _G.counter+=1
    local name=...
    local inner=assert(loadstring("local x=...; print(x); return x,nil,12"))
    return inner(name)
]=],"=inner"))
assert(_G.counter==nil)
_G.counter=0
local a,b,c=f('through')
assert(_G.counter==1 and a=='through' and b==nil and c==12)
local empty=assert(loadstring(""))
assert(select("#",empty())==0)
local bad,why=loadstring("return +","=broken")
assert(bad==nil and type(why)=="string" and string.find(why,"broken",1,true))
local ok,msg=pcall(assert(loadstring("error('guest')","=late")))
assert(not ok and string.find(msg,'late',1,true))
local bytecode,reason=loadstring(string.char(27).."Lua")
assert(bytecode==nil and type(reason)=="string")
assert(not pcall(loadstring,nil) and not pcall(loadstring,{}))
local long=assert(loadstring(string.rep(" ",100000).."return 42"))
assert(long()==42)
return a,b,c
"""
        for opts in ({},dict(effects_only=True,optimize=True),dict(effects_only=True,optimize=True,compact=True)):
            rc,out=isolated.capture(src,local_source=True,**opts)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            loads=[x for x in rows if x['event']=='source_load']
            self.assertEqual(len(loads),6)
            self.assertEqual(sum(x['compiled'] for x in loads),5)
            self.assertEqual(len({x['entry_proto']for x in loads if x['compiled']}),5)
            self.assertEqual([x['code']for x in rows if x['event']=='output'],['print("through")'])
            self.assertTrue(rows[0]['local_source'])
            self.assertEqual(rows[-1]['event'],'return')

    def test_local_source_collection(self):
        import json
        src=b"""local f=assert(loadstring("assert(io==nil and require==nil);print(611)"))
task.defer(f)
local ok=pcall(function()loadstring(game:HttpGet("https://invalid.invalid/"))()end)
assert(not ok)
"""
        for clean in (False,True):
            rc,raw=isolated.collect(src,"logger-linux",clean=clean)
            self.assertEqual(rc,0,raw[-500:])
            rows=list(map(json.loads,raw.splitlines()))
            self.assertEqual([r['operation']for r in rows if r['event']=='blocked'],['HttpGet'])
            self.assertEqual([r['code']for r in rows if r['event']=='output'],['print(611)'])
        from unittest.mock import patch
        with patch.object(isolated,'CLEAN_INITIAL_STEPS',50):
            rc,raw=isolated.collect(b'local t=0;for i=1,200 do t+=i end;loadstring("print(718)")()',"logger-linux",clean=True)
        self.assertEqual(rc,0,raw[-500:])
        rows=list(map(json.loads,raw.splitlines()))
        self.assertTrue(rows[0]['compact'] and rows[0]['local_source'])
        self.assertEqual([r['code']for r in rows if r['event']=='output'],['print(718)'])

    def test_typed_results(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("typed_results_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])
        self.assertIn(b'typed results ok',out)
        self.assertNotIn(b'"event":"task_error"',out)

    def test_editable_resources(self):
        from pathlib import Path
        rc, out = isolated.capture(Path(__file__).with_name("editable_test.luau").read_bytes())
        self.assertEqual(rc, 0, out[-450:])

    def test_property_coercion_and_lookup(self):
        src=b"""local f=Instance.new("Frame")
f.Archivable=nil
assert(f.Archivable==false)
f.archivable={}
assert(f.Archivable==true)
f.Name="Title"..string.char(0).."suffix"
assert(f.Name=="Title" and f:GetFullName()=="Title")
for _,field in {"ClassName","className","IsA","Changed","name"} do
 assert(not pcall(function() f[field]=1 end))
end
local p=game:GetService("Players")
local ok,msg=pcall(function()p.localPlayer=1 end)
assert(not ok and msg=="Unable to assign property localPlayer. Player expected, got number",tostring(msg))
assert(game:FindService("Player")==nil and not pcall(game.GetService,game,"Player"))
assert(game:GetService("AuroraScriptObject")==nil and game:FindService("AuroraScript")==nil)
assert(not pcall(game.GetService,game,"AuroraScript"))
assert(DateTime.fromUniversalTime(2024,2,29,-1.2,-2.2,-3.2,-4.2):ToUniversalTime().Millisecond==996)"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_buffer_environment_contract(self):
        src=b"""local b=buffer.create(15)
buffer.fill(b,0,255)
local v=Vector3.new(1,-2.5,4)
assert(select("#",buffer.writevectorf32x2(b,1,v))==0)
assert(buffer.readvectorf32x2(b,1)==Vector3.new(1,-2.5,0))
assert(buffer.readu8(b,0)==255 and buffer.readu8(b,9)==255)
buffer.writevectorf32x3(b,3,v)
assert(buffer.readvectorf32x3(b,3)==v and buffer.readf32(b,11)==4)
assert(not pcall(buffer.writevectorf32x2,b,0,Vector2.new()))
assert(not pcall(buffer.writevectorf32x3,b,4,v))
assert(not pcall(buffer.readvectorf32x3,b,-1))
assert(not pcall(buffer.readvectorf32x2,b,8))
assert(getmetatable("")=="The metatable is locked" and ("a"):upper()=="A")
assert(rawget(_G,"print")==nil and rawget(_G,"_G")==nil)
_G.probe=12
assert(probe==nil and _G.probe==12)
local ok,f,e=pcall(loadstring,"return +")
assert(ok and f==nil and type(e)=="string")
assert(not pcall(loadstring,nil))
assert(not pcall(loadstring,"_G.probe=33") and _G.probe==12)
assert(debug.info(print,"n")=="print" and debug.info(warn,"n")=="warn")"""
        for optimized in (False,True):
            rc,out=isolated.capture(src,optimize=optimized)
            self.assertEqual(rc,0,out[-600:])

    def test_results_and_attempts(self):
        import json
        rc,out=isolated.collect('print("한글") return 12, nil, "hi", false'.encode(),"logger53-linux")
        rows=[json.loads(r) for r in out.splitlines()]
        self.assertEqual(rc,0)
        self.assertEqual(rows[-1]['code'],'return 12, nil, "hi", false')
        self.assertEqual(rows[-2]['code'],'print("한글")')
        rc,out=isolated.collect(b'string.dump(function() end);error(nil)',"logger53-linux")
        self.assertEqual(rc,1)
        h=json.loads(out.splitlines()[0])
        self.assertEqual([t['bits'] for t in h['layout_attempts']],[64,32])
        self.assertEqual(h['dump_width'],64)

    def test_result_does_not_call_guest(self):
        src=b"""local t=setmetatable({x=3},{__tostring=function() error("unexpected coercion") end,
          __pairs=function() error("unexpected iteration") end})
debug.sethook(function() error("unexpected callback") end,"c")
return t"""
        rc,raw=isolated.capture(src,binary='logger53-linux')
        self.assertEqual(rc,0,raw[-400:])
        self.assertNotIn(b"unexpected",raw)
        self.assertIn(b"return {",raw)

    def test_length_input_provenance(self):
        import json
        src=b"""local payload=workspace.UnknownField
local function size(v) return #v end
assert(not pcall(size,payload))
assert(not pcall(size,false))
assert(not pcall(error,"attempt to get length of a userdata value"))"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt,infer_members=True)
            self.assertEqual(rc,0,out[-500:])
            events=list(map(json.loads,out.splitlines()))
            read=next(r for r in events if r["event"]=="read" and "UnknownField" in r["code"])
            errors=[r for r in events if r["event"]=="protected_error"]
            self.assertEqual(len(errors),3)
            self.assertEqual(errors[0].get("failed_operation"),"length")
            self.assertEqual(errors[0].get("inputs"),[read["seq"]])
            self.assertFalse(any("failed_operation" in r for r in errors[1:]))

    def test_packed_value_transfers(self):
        import json
        src=b"""local r=Random.new(11)
local x=r:NextInteger(5,5)
local t=table.pack(nil,x,7)
local y,z=table.unpack(t,2,3)
if y==5 then print("tracked") end
if z==7 then print("constant") end
local k=table.pack(r:NextInteger(2,2))
local n=table.unpack(k)
if n==2 then print("first") end
rawset(k,1,2)
if k[1]==2 then print("removed") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('NextInteger(5, 5)',linked[0]['input_expression'])
            self.assertIn('NextInteger(2, 2)',linked[1]['input_expression'])

    def test_raw_slot_transfers(self):
        import json
        src=b"""local r=Random.new(9)
local t={}
local n=r:NextInteger(5,5)
t.keep=n
rawset(t,"x",n)
local x=rawget(t,"x")
if x==5 then print("raw") end
rawset(t,"x",5)
if t.x==5 then print("replaced") end
if t.keep==5 then print("kept") end
local function via(set,get,v)
    set(t,2,v)
    return get(t,2)
end
if via(rawset,rawget,n)==5 then print("alias") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            tests=[r for r in rows if r['event']=='condition']
            # Effects-only mode omits conditions with no external dependency.
            expected=[True,True,True] if opt else [True,False,True,True]
            self.assertEqual([bool(r.get('inputs')) for r in tests],expected,opt)
            self.assertEqual([r['code'] for r in rows if r['event']=='output'],
                             ['print("raw")','print("replaced")','print("kept")','print("alias")'])
            self.assertEqual(rows[-1]["transfers"]["loads"],3)

    def test_string_unpack_field_sources(self):
        import json
        src=br"""local r=Random.new(5)
local a=r:NextInteger(65,65)
local b=r:NextInteger(66,66)
local c=r:NextInteger(67,67)
local t={string.pack("<BxI2c2",a,b,string.char(c,0))}
local x,y,z,after,pad=string.unpack("<BxI2c2",t[1])
if x==65 then print("one") end
if y==66 then print("two") end
if z=="C\0" then print("three") end
if after==7 then print("end") end
if pad==nil then print("pad") end
local m=string.pack("s1Bx",string.char(b),a)
local str,num,cursor=string.unpack("s1Bx",m)
if str=="B" then print("text") end
if num==65 then print("num") end
if cursor==5 then print("length") end
local p,q=string.unpack("BB",m)
if p==1 then print("prefix") end
if q==66 then print("payload") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            a,b,c=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            self.assertEqual([r.get("inputs") for r in checks],
                [[a],[b],[c],None,None,[b],[a],[b],[a,b],[a,b]])

    def test_move_unpack_range_dependencies(self):
        import json
        src=b"""local r=Random.new(23)
local a=r:NextInteger(2,2)
local b=r:NextInteger(3,3)
local t={10,r:NextInteger(20,20),30,40}
local dst={}
table.move(t,a,b,1,dst)
if dst[1]==20 then print("moved") end
if dst[2]==30 then print("selected") end
local x,y,z=table.unpack(t,a,b)
if x==20 then print("first") end
if y==30 then print("next") end
if z==nil then print("pad") end
local _,v=table.unpack(t,nil,nil)
if v==20 then print("optional") end
local u=table.unpack(t,2.7,3.5)
if u==20 then print("fraction") end
local plain={10,20,30}
local w=table.unpack(plain,a,a)
if w==20 then print("plain") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            a,b,v=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            self.assertEqual([r.get("inputs") for r in checks],
                [[a,b,v],[a,b],[a,b,v],[a,b],None,[v],[v],[a]])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],
                [True,True,True,True,False,False,False,True])

    def test_packed_string_inputs(self):
        import json
        src=b"""local r=Random.new(11)
local v=r:NextInteger(5,5)
local t={data=string.pack("<I4",v)}
local raw=t.data
local x=string.unpack("<I4",raw)
if x==5 then print("unpacked") end
if #raw==4 then print("length") end
local other=string.pack("<I4",5)
if #other==4 then print("constant") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('string.unpack',linked[0]['input_expression'])
            self.assertIn('string.pack',linked[1]['input_expression'])
            self.assertEqual(linked[0]['inputs'],linked[1]['inputs'])

    def test_buffer_write_selection_and_rollback(self):
        import json
        src=b"""local rng=Random.new(7)
local i=rng:NextInteger(1,1)
local n=rng:NextInteger(2,2)
local v=rng:NextInteger(65,65)
local b=buffer.create(8)
buffer.writeu8(b,i,v)
if buffer.readu8(b,1)==65 then print("both") end
buffer.writeu16(b,i,123)
if buffer.readu16(b,1)==123 then print("address") end
buffer.fill(b,i,v,n)
if buffer.readu8(b,2)==65 then print("fill") end
buffer.copy(b,n,b,i,n)
if buffer.readu8(b,3)==65 then print("overlap") end
buffer.copy(b,i,buffer.fromstring("abc"),0,n)
if buffer.readu8(b,1)==97 then print("copy") end
buffer.writestring(b,i,"abc",n)
if buffer.readu8(b,2)==98 then print("string") end
if buffer.readu8(b,4)==0 then print("outside") end
buffer.writeu32(b,0,0)
if buffer.readu8(b,1)==0 then print("clear") end
buffer.writeu8(b,6,v)
pcall(function() buffer.writeu16(b,7,4) end)
if buffer.readu8(b,6)==65 then print("intact") end
pcall(function() buffer.copy(b,7,b,0,4) end)
pcall(function() buffer.fill(b,0,3,-1) end)
pcall(function() buffer.writestring(b,6,"a",2) end)
if buffer.readu8(b,6)==65 then print("intact again") end
buffer.fill(b,"0",0,3.5)
if buffer.readu8(b,6)==65 then print("separate") end
buffer.writeu8(b,6.9,0)
if buffer.readu8(b,6)==0 then print("overwritten") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            i,n,v=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            self.assertEqual([r.get("inputs") for r in checks],
                [[i,v],[i],[i,n,v],[i,n,v],[i,n],[i,n],None,None,[v],[v],[v],None])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],[True]*6+[False]*6)

    def test_buffer_ranges(self):
        import json
        src=b"""local r=Random.new(11)
local t=buffer.create(12)
local other=buffer.create(12)
buffer.writeu32(t,2,r:NextInteger(513,513))
if buffer.readu8(t,3)==2 then print("byte") end
buffer.writeu8(t,2,r:NextInteger(3,3))
if buffer.readu16(t,2)==515 then print("mixed") end
buffer.writeu16(t,2,515)
if buffer.readu16(t,2)==515 then print("overwritten") end
if buffer.readu32(other,2)==0 then print("other") end
if buffer.readu32(t,2)==515 then print("partial") end
buffer.fill(t,0,0)
if buffer.readu32(t,2)==0 then print("clear") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual([len(r['inputs']) for r in linked],[1,2,1],(linked,rows[-1].get('input_history')))
            self.assertTrue(linked[-1]['inputs_partial'])
            self.assertFalse(linked[1].get('inputs_partial'))
            self.assertEqual(rows[-1]['buffer_transfers'],dict(writes=2,reads=3,dropped=0))

    def test_numeric_for_inputs(self):
        import json
        src=b"""local r=Random.new(17)
local x=r:NextInteger(2,2)
local y=r:NextInteger(6,6)
local z=r:NextInteger(2,2)
local keep=r:NextInteger(15,15)
for i=x,y,z do
 if i==4 then print("four") end
end
for i=y,x,-z do
 if i==6 then print("six") end
end
for i=y,x,z do print("bad") end
if keep==15 then print("after") end
for j=1,y,2 do
 if j==1 then print("literal") end
end
if keep==15 then print("end") end"""
        for opt,light in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=opt,effects_only=light)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            x,y,z,keep=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            loops=[r for r in checks if r.get("numeric_for")]
            self.assertEqual([r["result"] for r in loops],[True,True,True,False]*2+[False]+[True,True,True,False])
            self.assertEqual([r["inputs"] for r in loops],[[x,y,z]]*9+[[y]]*4)
            observed=[r["inputs"] for r in checks if not r.get("numeric_for") and r.get("inputs")]
            # The bound must not taint a constant index, and an identical
            # start and stride must remain distinguishable by source.
            self.assertEqual(observed,[[x],[x,z],[x,z],[y],[y,z],[y,z],[keep],[keep]])
            self.assertNotIn(b'print("bad")',out)

    def test_logical_and_concat_inputs(self):
        import json
        src=b"""local r=Random.new(17)
local x=r:NextInteger(1,1)
local y=r:NextInteger(9,9)
local z=r:NextInteger(7,7)
local flag=x==1
local a=flag and y
if a==9 then print("chosen") end
if z==7 then print("kept") end
local b=flag or y
if b==true then print("short") end
local c=flag and 4
if c==4 then print("literal") end
local d=not flag or x
if d==1 then print("other") end
local e="x"..x.."y"..y
if e=="x1y9" then print("concat") end
if z==7 then print("after") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-500:])
            rows=list(map(json.loads,out.splitlines()))
            x,y,z=[r["seq"] for r in rows if r["event"]=="call" and ":NextInteger(" in r["code"]]
            checks=[r for r in rows if r["event"]=="condition"]
            inputs=[r.get("inputs") for r in checks]
            self.assertEqual(inputs[:4],[[x],[x,y],[z],[x]])
            self.assertEqual(inputs[4:-3],[[x]] if opt else [[x],[x]])
            self.assertEqual(inputs[-3:],[[x],[x,y],[z]])
            self.assertIn(" .. ",checks[-2]["input_expression"])
            self.assertNotIn("unmodeled_register_resets",rows[-1])

    def test_table_key_dependencies(self):
        import json
        src=b"""local r=Random.new(11)
local t={5,6,r:NextInteger(9,9)}
local proxy=setmetatable({}, {__index=function(_,i) return t[i] end})
local x=proxy[r:NextInteger(3,3)]
if x+1==10 then print("both") end
local k=r:NextInteger(4,4)
if t[k]==nil then print("absent") end
if t[3]==9 then print("value") end
k=2
if t[k]==6 then print("constant") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            tests=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(tests),3,tests)
            self.assertEqual([len(r['inputs']) for r in tests],[2,1,1])
            self.assertEqual([r.get('key_dependency',False) for r in tests],[True,True,False])
            self.assertIn('lookup[',tests[0]['input_expression'])

    def test_live_source_across_deep_recursion(self):
        import json
        src=b"""local function deep(n)
    if n>0 then return deep(n-1) end
    return 7
end
local x=Random.new(11):NextInteger(5,5)
local y=deep(120)
if y==7 then print(y) end
if x==5 then print(x) end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            self.assertGreater(rows[-1]["evicted_frames"],0)
            self.assertEqual(rows[-1]["evicted_live_frames"],0)
            links=[r for r in rows if r.get("input_expression")]
            self.assertEqual(len(links),1)
            self.assertIn("NextInteger(5, 5)",links[0]["input_expression"])

    def test_shared_slots_many_small_tables(self):
        import json
        src=b"""local x=Random.new(77):NextInteger(8,8)
local t={}
for i=1,1200 do t[i]={x} end
if t[1200][1]==8 then print('last') end
local a,b,c,d=table.create(4096,x),table.create(4096,x),table.create(4096,x),table.create(4096,x)
table.clear(a)
local z=table.create(4096,x)
if z[4096]==8 then print('reused') end
table.remove(z,1)
table.insert(z,1,x)
z[2]=nil
table.move(z,1,4,5,z)"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            self.assertEqual(len([r for r in rows if r.get('input_expression')]),2)
            self.assertEqual(rows[-1]['tracked_slots'],dict(peak=16384,used=16382,tables=1204))
            self.assertEqual(rows[-1]['transfer_drops']['total_cells'],1200)

    def test_table_fill_and_clear_sources(self):
        import json
        src=b"""local r=Random.new(7)
local x=r:NextInteger(2,2)
local a=table.create(5,x)
if a[5]==2 then print(5) end
a[3]=2
if a[3]==2 then print(3) end
table.clear(a)
a[5]=2
if a[5]==2 then print(0) end
local b=table.create(4100,x)
if b[4096]==2 then print(4) end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-400:])
            rows=[json.loads(x) for x in out.splitlines()]
            self.assertEqual(len([r for r in rows if r.get('input_expression')]),2)
            self.assertEqual(rows[-1]['transfer_drops']['per_table'],4)
            self.assertEqual(sum(rows[-1]['transfer_drops'].values()),rows[-1]['transfers']['dropped'])

    def test_list_edit_sources(self):
        import json
        src=b"""local r=Random.new(7)
local t={}
local other={r:NextInteger(9,9)}
local a=r:NextInteger(1,1)
table.insert(t,a)
table.insert(t,1,1)
if t[1]==1 then print("untracked") end
if t[2]==1 then print("shifted") end
table.insert(t,2,r:NextInteger(2,2))
local b=table.remove(t,2)
if b==2 then print("removed") end
table.remove(t,1)
if t[1]==1 then print("shifted back") end
local last=table.remove(t)
if last==1 then print("last") end
table.insert(t,1)
if t[1]==1 then print("replaced") end
if other[1]==9 then print("unrelated") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=True,retain_inputs=True)
            self.assertEqual(rc,0,out[-550:])
            rows=[json.loads(line) for line in out.splitlines()]
            calls=[r['seq'] for r in rows if r['event']=='call' and 'NextInteger' in r['code']]
            self.assertEqual(len(calls),3)
            self.assertEqual([r['inputs'] for r in rows if r.get('input_expression')],
                             [[calls[i]] for i in [1,2,1,1,0]])

    def test_late_table_history(self):
        import json
        src=b"""local r=Random.new(11)
local t={r:NextInteger(5,5)}
local v=0
for i=1,5000 do v+=i end
local n=t[1]
for i=1,5000 do v+=i end
local m=t[1]
if m==5 then print(n,v) end"""
        rc,out=isolated.capture(src,optimize=True,effects_only=True)
        self.assertEqual(rc,0,out[-360:])
        rows=list(map(json.loads,out.splitlines()))
        hist=rows[-1]['input_history']
        self.assertLessEqual(len(hist),16)
        self.assertTrue(any(h['kind']=='reload' for h in hist),hist)
        self.assertTrue(any(row.get('input_expression') for row in rows),hist)
        self.assertTrue(all(0<h['input']<rows[-1]['seq'] for h in hist),hist)

    def test_variadic_sources(self):
        import json
        src=b"""local r=Random.new(11)
local function relay(k,...)
    local a,b=...
    if a+k==7 then print('a') end
    local t=table.pack(...)
    return t[2]+b
end
local n=relay(r:NextInteger(2,2),r:NextInteger(5,5),r:NextInteger(8,8))
if n==16 then print('b') end
local plain=relay(2,5,8)
if plain==16 then print('plain') end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            linked=[row for row in map(json.loads,out.splitlines()) if row.get('input_expression')]
            self.assertEqual(len(linked),2,linked)
            self.assertEqual(len(linked[0]['inputs']),2,linked)
            self.assertEqual(linked[1]['input_expression'].count('NextInteger(8, 8)'),2,linked)

    def test_bounded_origin_history(self):
        import json
        src=b"local r=Random.new(11)\nlocal v=r:NextInteger(5,5)\n"
        src+=b"v+=1\n"*75+b"local t={v}\nif math.floor(t[1])==80 then print('long') end\n"
        src+=b"local w=0\n"+b"w+=r:NextInteger(1,1)\n"*10
        src+=b"if w==10 then print('many') end\nif r:NextInteger(2,2)==2 then print('clean') end"
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            linked=[row for row in map(json.loads,out.splitlines()) if row.get('input_expression')]
            self.assertEqual(len(linked),3,linked)
            self.assertTrue(linked[0]['expression_partial'])
            self.assertEqual(len(linked[0]['inputs']),1)
            self.assertFalse(linked[0].get('inputs_partial'))
            self.assertTrue(linked[1]['inputs_partial'])
            self.assertEqual(len(linked[1]['inputs']),8)
            self.assertFalse(linked[2].get('expression_partial') or linked[2].get('inputs_partial'))

    def test_math_call_inputs(self):
        import json
        src=b"""local r=Random.new(11)
local v=r:NextInteger(5,5)
local t={v/2}
local n=math.floor(t[1])
if n==2 then print("floor") end
local w=r:NextInteger(7,7)
local k=bit32.band(w,3)
if k==3 then print("mask") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt,effects_only=opt)
            self.assertEqual(rc,0,out[-360:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('math.floor',linked[0]['input_expression'])
            self.assertIn('bit32.band',linked[1]['input_expression'])
            self.assertNotEqual(linked[0]['inputs'],linked[1]['inputs'])

    def test_light_transfers_across_branch(self):
        import json
        src=b"""local source=UDim2.fromScale(.25, .75)
local t={}
local function twice(v)
    if v < 0 then return 0 end
    return v*2
end
t.x=source.X.Scale
local y=twice(t.x)
if y==.5 then print("observed") end"""
        for light in (False,True):
            rc,out=isolated.capture(src,effects_only=light,optimize=light)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            linked=[r for r in rows if r.get('input_expression')]
            self.assertEqual(len(linked),2)
            self.assertIn('.X.Scale * 2',linked[-1]['input_expression'])
            self.assertEqual(linked[0]['inputs'],linked[1]['inputs'])
            self.assertTrue(linked[-1]['result'])

    def test_loadb_skip_preserves_other_sources(self):
        import json
        src=b"""local n=Random.new(12):NextInteger(5,5)
local check=n==9
local t={check,n}
if t[2]==5 then print("kept") end
if t[1] then print("unused") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-240:])
            tests=[x for x in map(json.loads,out.splitlines()) if x["event"]=="condition"]
            self.assertTrue(tests[0].get("inputs"))
            self.assertEqual(tests[0].get("inputs"),tests[1].get("inputs"))

    def test_fastcall_open_result_and_live_local(self):
        import json
        src=b"""local rng=Random.new(17)
local function compute()
    local n=rng:NextInteger(42,42)
    local x=math.abs(-17)
    if n==42 then print(x) end
    return bit32.bxor(n,12)
end
local t={compute()}
if t[1]+7==45 then print("ok") end
local plain=math.abs(-42)
if plain==42 then print("plain") end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,optimize=opt)
            self.assertEqual(rc,0,out[-240:])
            rows=[x for x in map(json.loads,out.splitlines()) if x['event']=='condition']
            self.assertEqual([bool(x.get('inputs')) for x in rows],[True,True,False])
            self.assertIn("bit32.bxor",rows[1]['input_expression'])

    def test_live_capture_updates_owner(self):
        import json
        src=b"""local rng=Random.new(17)
local n=rng:NextInteger(7,7)
local function read() if n==7 then print("read") end end
local function write(v) n=v end
local function nested() read() end
nested()
write(7)
read()
if n==7 then print("untagged") end
write(rng:NextInteger(7,7))
nested()
if n==7 then print("tagged") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],
                             [True,False,False,True,True])

    def test_buffer_string_and_offset_sources(self):
        import json
        src=br"""local rng=Random.new(3)
local b=buffer.create(12)
local n=rng:NextInteger(2,2)
local v=rng:NextInteger(65,65)
if buffer.readu8(b,n)==0 then print("offset") end
buffer.writestring(b,2,string.char(v,0,66),2)
if buffer.readstring(b,2,2)=="A\0" then print("string") end
if buffer.readu8(b,n)==65 then print("combined") end
if buffer.readu8(b,4)==0 then print("outside") end
buffer.writestring(b,2,"",0)
if buffer.readu8(b,2)==65 then print("preserved") end
buffer.writestring(b,2,"AB")
if buffer.readstring(b,2,n)=="AB" then print("length") end
if buffer.readu16(b,2)==16961 then print("reset") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            checks=[r for r in map(json.loads,out.splitlines()) if r["event"]=="condition"]
            self.assertEqual([len(r.get("inputs",[])) for r in checks],[1,1,2,0,1,1,0])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],
                             [True,False,True,False,False,True,False])

    def test_protected_host_results(self):
        import json
        src=b"""local f=CFrame.new(10,20,30)
f:GetComponents()
local ok,x,y=pcall(f.GetComponents,f)
if ok then print("success") end
if x==10 then print("first") end
if y==20 then print("second") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([bool(r.get("inputs")) for r in rows if r["event"]=="condition"],
                             [False,True,True])
            arity=[(r["result_count"],r["requested_results"]) for r in rows
                   if r["event"]=="calculation" and "GetComponents" in r["code"]]
            self.assertEqual(arity,[(12,0),(12,2 if optimize else -1)])

    def test_frame_result_sources(self):
        import json
        src=b"""local f=CFrame.new(2,3,4)
local x,y,z,r00,_,_,_,r11,_,_,_,r22,missing=f:GetComponents()
local function row(n) print("ANG|"..n.."|ok|end") end
if x==2 then row(1) end
if y==3 then row(2) end
if z==4 then row(3) end
if r00==1 then row(4) end
if r11==1 then row(5) end
if r22==1 then row(6) end
if missing==nil then row(7) end
local _,a,b=f:ToOrientation()
if a==0 then row(8) end
if b==0 then row(9) end
local function pick(...) return select(12,...) end
local last=pick(f:GetComponents())
if last==1 then row(10) end
local first,second=f:GetComponents()
local c=4
if first==2 then row(11) end
if second==3 then row(12) end
if c==4 then row(13) end
local _,angle=f:ToAxisAngle()
if angle==0 then row(14) end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            checks={r["line"]:r for r in rows if r["event"]=="condition"}
            self.assertEqual({line for line,r in checks.items() if r.get("inputs")},
                             {4,5,6,7,8,9,12,13,16,19,20,23})
            arity=[(r["result_count"],r["requested_results"]) for r in rows
                   if r["event"]=="calculation" and "GetComponents" in r["code"]]
            self.assertEqual(arity,[(12,13),(12,-1),(12,2)])
            for line,slot in ((4,1),(9,12),(13,3),(16,12),(20,2),(23,2)):
                self.assertIn("select("+str(slot)+", ",str(checks[line]))

    def test_scalar_fastcall_inputs(self):
        import json
        src=br"""local rng=Random.new(11)
local a=rng:NextInteger(12,12)
local b=rng:NextInteger(2,2)
local function row(id,x) print("ANG|"..id.."|"..tostring(x).."|end") end
if bit32.lrotate(a,2)==48 then row("left",true) end
if bit32.rrotate(a,2)==3 then row("right",true) end
if bit32.extract(a,2,2)==3 then row("field",true) end
if bit32.countlz(a)==28 then row("leading",true) end
if bit32.countrz(a)==2 then row("trailing",true) end
if bit32.btest(a,8) then row("flag",true) end
if bit32.bnot(a)==4294967283 then row("inverse",true) end
if bit32.bor(b,0,4,a)==14 then row("many",true) end
if bit32.replace(0,b,4,2)==32 then row("replace",true) end
if math.max(0,1,2,b,a)==12 then row("max",true) end
if math.round(a/5)==2 then row("round",true) end
if math.sign(a)==1 then row("sign",true) end
if math.pow(b,3)==8 then row("power",true) end
if math.sin(a)<0 then row("sin",true) end
if string.char(65,66,67,68,69,a)=="ABCDE\12" then row("char",true) end
if string.len(string.rep("a",a))==12 then row("len",true) end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            inputs=[r.get("inputs",[]) for r in rows if r["event"]=="condition"]
            self.assertEqual([len(x) for x in inputs],[1]*7+[2,1,2]+[1]*6)
            self.assertEqual(inputs[7],inputs[9])
            self.assertNotEqual(inputs[0],inputs[8])

    def test_open_result_sources_above_fixed_registers(self):
        import json
        src=b"""local rng=Random.new(3)
local a=rng:NextInteger(65536,65536)
local b=rng:NextInteger(2,2)
local buf=buffer.create(8)
buffer.writeu32(buf,0,a)
buffer.writeu32(buf,4,b)
local function parts(x)
 return 0,nil,0,nil,0,buffer.readu32(x,2),nil,buffer.readu32(x,1)
end
local function save(out,x,y)
 out[1]=x
 out[2]=y
end
local t={}
local _,_,_,_,_,u,_,v=parts(buf)
save(t,u,v)
print("ANG|pair|"..tostring(t[1])..","..tostring(t[2]).."|end")
if t[1]==131073 then print("ANG|sixth|ok|end") end
if t[2]==33554688 then print("ANG|eighth|ok|end") end
local function relay(...)
 return select(6,...)
end
local i,blank,j=relay(parts(buf))
if i==131073 then print("ANG|relay1|ok|end") end
if blank==nil then print("ANG|relay2|ok|end") end
if j==33554688 then print("ANG|relay3|ok|end") end
local success,_,_,_,_,_,k,_,l=pcall(parts,buf)
if k==131073 then print("ANG|pcall1|ok|end") end
if l==33554688 then print("ANG|pcall2|ok|end") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-320:])
            rows=list(map(json.loads,out.splitlines()))
            sources=[r.get("inputs",[]) for r in rows if r["event"]=="condition"]
            self.assertEqual([len(v) for v in sources],[2,2,2,0,2,2,2])
            self.assertTrue(all(not v or v==sources[0] for v in sources))

    def test_selected_sources(self):
        import json
        src=b"""local rng=Random.new(10)
local x=rng:NextInteger(4,4)
local arr={x}
local function observe(...)
    local second=select(2,...)
    if second==4 then print("fast") end
    local head,last=select(-2,...)
    if head==4 then print("relative") end
    if last==4 then print("constant") end
    if select("#",...)==3 then print("arity") end
end
observe(nil,x,4)
local _,value=select(1,nil,x,nil)
if value==4 then print("suffix") end
if select("#",arr)==1 then print("table") end
if arr[1]==4 then print("intact") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            checks=[r for r in map(json.loads,out.splitlines()) if r["event"]=="condition"]
            self.assertEqual([bool(r.get("inputs")) for r in checks],
                             [True,True,False,False,True,False,True])

    def test_buffer_string_roundtrip_and_copy_index(self):
        import json
        src=br"""local rng=Random.new(13)
local n=rng:NextInteger(1,1)
local x=rng:NextInteger(65,65)
local b=buffer.fromstring(string.char(x,0))
local out=buffer.create(4)
if buffer.tostring(b)=="A\0" then print("serialized") end
buffer.copy(out,0,b,n,1)
if buffer.readu8(out,0)==0 then print("selected") end
buffer.copy(out,1,buffer.fromstring("ab"),n,1)
if buffer.readu8(out,1)==98 then print("lookup") end
if buffer.readu8(out,2)==0 then print("outside") end
buffer.fill(out,0,0)
if buffer.tostring(out)=="\0\0\0\0" then print("cleared") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            checks=[r for r in map(json.loads,out.splitlines()) if r["event"]=="condition"]
            self.assertEqual([len(r.get("inputs",[])) for r in checks],[1,2,1,0,0])
            self.assertEqual([bool(r.get("key_dependency")) for r in checks],[False,True,True,False,False])
            self.assertTrue(checks[1]["inputs_partial"])

    def test_range_copy_and_partial_fill(self):
        import json
        src=b"""local rng=Random.new(17)
local a,b=buffer.create(8),buffer.create(8)
buffer.writeu32(a,0,rng:NextInteger(123,123))
buffer.copy(b,0,a)
buffer.copy(b,1,b,0,4)
buffer.fill(b,0,0,1)
local t={buffer.readu32(b,1)}
if t[1]==123 then print("kept") end
buffer.fill(b,1,0,4)
if buffer.readu32(b,1)==0 then print("cleared") end
buffer.fill(b,5,rng:NextInteger(6,6))
if buffer.readu8(b,7)==6 then print("filled") end
buffer.copy(b,5,a,5)
if buffer.readu8(b,7)==0 then print("reset") end"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-300:])
            rows=list(map(json.loads,out.splitlines()))
            self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],
                             [True,False,True,False])

    def test_shared_closed_capture(self):
        import json
        src=b"""local rng=Random.new(11)
local function factory()
    local n=rng:NextInteger(5,5)
    return function() if n==5 then print("read") end end, function(v) n=v end
end
local read,write=factory()
read()
write(5)
read()
write(rng:NextInteger(5,5))
read()"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],[True,False,True])
        self.assertEqual(rows[-1].get("closed_transfers"),dict(reads=2,writes=2))

    def test_nested_capture(self):
        import json
        src=b"""local n=Random.new(11):NextInteger(5,5)
local function factory()
    return function() if n==5 then print("captured") end end
end
local f=factory()
f()
if n==5 then print("outer") end"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        self.assertEqual([bool(r.get('inputs')) for r in rows if r['event']=='condition'],[True,True])

    def test_table_call_provenance(self):
        import json
        src=b"""local rng=Random.new(11)
local function scale(a)
    return a*2
end
local function add(a)
    local x=scale(a)
    return x+3
end
local function api()
    local n=rng:NextInteger(5,5)
    return n
end
local n=api()
local box={}
box.x=n
local copy=box
local v=copy.x
local a=add(v)
if a==13 then print("call") end
local t={rng:NextInteger(5,5)}
local y=t[1]
if y==5 then print("array") end
local key="hi"
local z=rng:NextInteger(2,2)
box[key]=z
local q=box.hi
if q==2 then print("key") end
box.hi=2
local wrong=box.hi
if wrong==2 then print("overwritten") end
local alt={x=5}
local other=alt.x
if other==5 then print("other") end
return 1"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        tests=[r for r in rows if r['event']=='condition']
        self.assertEqual(len(tests),5)
        self.assertEqual([bool(t.get('inputs')) for t in tests],[True,True,True,False,False])
        self.assertIn('NextInteger(5, 5) * 2',tests[0]['input_expression'])
        self.assertIn('+ 3',tests[0]['input_expression'])
        self.assertEqual(rows[-1]['transfers'],dict(writes=3,loads=3,arguments=2,returns=3,dropped=0))

    def test_arithmetic_inputs_and_rolling_tail(self):
        import json
        src=b"""local rng=Random.new(11)
local a=rng:NextInteger(5,5)
local b=rng:NextInteger(2,2)
local c=(a*3+b)%10
if c==7 then print("ok") end
local p=Instance.new("Part")
local m=p.Mass
local v=(m+4)*2
if v>0 then print("part") end
local u=3
for i=1,1200 do
    local y=p.Mass*2+3
    if y>0 then u+=1 end
end
return u"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        linked=[r for r in rows if r.get('input_expression')]
        self.assertEqual(len(set(linked[0]['inputs'])),2)
        for term in ('NextInteger(5, 5)','NextInteger(2, 2)','* 3',' + ','% 10'):
            self.assertIn(term,linked[0]['input_expression'])
        self.assertIn('Mass',linked[1]['input_expression'])
        tail=rows[-1]
        self.assertEqual(tail['late_input_count']+len(linked),1202)
        self.assertEqual(len(tail['late_inputs']),16)
        self.assertEqual(len(tail['recent_conditions']),16)
        self.assertTrue(all('Mass' in x['input_expression'] for x in tail['late_inputs']))

    def test_late_result_comparisons(self):
        import json
        prefix=b"local n=0\n"+b"for j=1,14 do if n<0 then n-=1 else n+=1 end end\n"*68
        src=prefix+b"""local p=Instance.new("Part")
local r=Random.new(1)
if r:NextInteger(3,3)==3 then print("random") end
local value=p.Mass
local copied=value
if copied>0 then print("mass") end
local old=p.Mass
old=n
if old>0 then print("unrelated") end
if Vector3.one:Dot(Vector3.one)==3 then print("dot") end
if p:GetMass()>0 then print("method") end"""
        rc,out=isolated.capture(src)
        self.assertEqual(rc,0,out[-300:])
        rows=list(map(json.loads,out.splitlines()))
        decisions=[r for r in rows if r['event']=='condition']
        self.assertEqual(len(decisions),773)
        for r,name in zip(decisions[768:],['NextInteger','part.Mass',None,'Dot','GetMass']):
            self.assertTrue(r['result'])
            if name is None:
                self.assertNotIn('inputs',r)
                self.assertIn('part.Mass',rows[r['after_event']-1]['code'])
                self.assertTrue(0<r['steps_after_event']<=64)
            else:
                self.assertEqual(len(r['inputs']),1)
                self.assertIn(name,rows[r['inputs'][0]-1]['code'])
                self.assertNotIn('after_event',r)
        rc,out=isolated.capture(prefix+b"local p=Instance.new('Part');for j=1,300 do if p.Mass>0 then n+=1 end end")
        self.assertEqual(rc,0,out[-300:])
        decisions=[r for r in map(json.loads,out.splitlines()) if r['event']=='condition']
        self.assertEqual(sum('inputs' in r for r in decisions),128)
        self.assertLessEqual(len(decisions),768+128+64)
        rc,out=isolated.capture(prefix+b"local p=Instance.new('Part');for j=1,100 do p.Transparency=j;if j>0 then n+=1 end end")
        self.assertEqual(rc,0,out[-300:])
        tests=[r for r in map(json.loads,out.splitlines()) if r['event']=='condition'][768:]
        self.assertEqual(len(tests),2)
        self.assertTrue(all('after_event' in r and 'inputs' not in r for r in tests))

    def test_random_range_consumption(self):
        src=b"""local r=Random.new(321)
assert(r:NextInteger(-2^31,2^31-1)==824051528)
assert(r:NextNumber()==.54545432561801255)
local a=Random.new(91)
a:NextUnitVector()
a:NextInteger(-10,10)
local b=a:Clone()
assert(a:NextInteger(-2^46+1,2^46-1)==-29551312588600)
b:NextNumber()
assert(a:NextNumber()==b:NextNumber())
assert(Random.new(0/0):NextNumber()==.20012743358005303)
assert(Random.new(321):NextInteger(-2^53,2^53)==3456322620491479)
assert(Random.new(777):NextNumber(1.1,-2.2)==.3974665121529472)"""
        for optimize in (False,True):
            rc,out=isolated.capture(src,optimize=optimize)
            self.assertEqual(rc,0,out[-350:])

    def test_shuffle_cell_sources(self):
        import json
        for optimize in (False,True):
            for equal,call in ((False,"s:Shuffle(t)"),(True,"s.Shuffle(s,t)"),(True,"assert(pcall(s.Shuffle,s,t))")):
                src="""local r=Random.new(123)
local function draw(x) return r:NextInteger(x,x) end
local t={draw(1),draw(2),draw(3),draw(4),draw(5)}
local s=Random.new(3)
CALL
for i=1,5 do local a=t[i] if a>0 then print(a) end end"""
                if equal:src=src.replace("x,x","1,1")
                rc,out=isolated.capture(src.replace("CALL",call).encode(),optimize=optimize)
                self.assertEqual(rc,0,out[-350:])
                rows=list(map(json.loads,out.splitlines()))
                origins=[r["seq"] for r in rows if ":NextInteger(" in r.get("code","")]
                shuffle=next(r for r in rows if "shuffle_order" in r)
                order=shuffle["shuffle_order"]
                self.assertEqual(order,[3,2,4,5,1])
                observed=[r.get("inputs") for r in rows if r["event"]=="condition"]
                self.assertEqual(observed,[[origins[i-1],shuffle["seq"]] for i in order])
                self.assertEqual(rows[-1]["transfers"]["dropped"],0)

    def test_shuffle_partial_sources(self):
        import json
        for opt in (False,True):
            src=b"""local rng=Random.new(321)
local t=table.create(132,0)
t[2]=rng:NextInteger(11,11)
t[132]=rng:NextInteger(17,17)
t.head=rng:NextInteger(19,19)
local copy=table.create(132)
for ix=1,132 do copy[ix]=ix end
rng:Clone():Shuffle(copy)
local i=table.find(copy,2)
local j=table.find(copy,132)
rng:Shuffle(t)
if t[i]==11 then print("a") end
if t[j]==17 then print("b") end
if t.head==19 then print("c") end"""
            rc,out=isolated.capture(src,optimize=opt)
            rows=list(map(json.loads,out.splitlines()))
            calls=[r['seq'] for r in rows if r['event']=='call' and ':NextInteger(' in r.get('code','')]
            sf=next(r for r in rows if 'shuffle_length' in r and 'rng:' in r.get('code',''))
            obs=[r.get('inputs') for r in rows if r['event']=='condition']
            self.assertEqual(rc,0,out[-350:])
            self.assertEqual(sf["shuffle_length"],132)
            self.assertNotIn("shuffle_order",sf)
            self.assertEqual(obs,[[calls[0],sf["seq"]],[calls[1],sf["seq"]],[calls[2]]])

    def test_random_replay_and_origins(self):
        import json
        src=b"""local r=Random.new()
local first=r:NextNumber()
local c=r:Clone()
local arr={1,2,3,4}
r:Shuffle(arr)
local v=r:NextUnitVector()
local n=r:NextInteger(8900000000000000,8900000000999999)
local fixed=Random.new(-123.9)
local other=Random.new(nil)
assert(n>=8900000000000000 and n<=8900000000999999)
assert(first~=Random.new(1):NextNumber())"""
        seeds=None
        for light,compact in ((False,False),(True,False),(True,True)):
            rc,out=isolated.capture(src,optimize=light,effects_only=light,compact=compact)
            self.assertEqual(rc,0,out[-500:])
            rows=[r for r in map(json.loads,out.splitlines()) if r['event']=='call']
            auto=[r['effective_seed'] for r in rows if r.get('automatic_seed')]
            self.assertEqual(len(set(auto)),2)
            self.assertTrue(all(0<=v<2**53 for v in auto))
            self.assertEqual([r['effective_seed'] for r in rows if r.get('automatic_seed') is False],[-123,1])
            if seeds is None:seeds=auto
            self.assertEqual(seeds,auto)
            first,clone,shuffle,unit,n=[next(r for r in rows if ':'+m+'(' in r['code']) for m in
                                      ('NextNumber','Clone','Shuffle','NextUnitVector','NextInteger')]
            for a,b in ((first,clone),(first,shuffle),(shuffle,unit),(unit,n)):
                self.assertIn(a['seq'],b['inputs'])
            self.assertTrue(unit['scalar_result'].startswith('Vector3.new('))
            replay=f"assert(Random.new({auto[0]}):NextNumber()=={first['scalar_result']})".encode()
            self.assertEqual(isolated.capture(replay)[0],0)
            independent=b"Random.new(123):Clone(); Random.new(); Random.new()"
            rc,out=isolated.capture(independent)
            self.assertEqual(rc,0)
            self.assertEqual([r['effective_seed'] for r in map(json.loads,out.splitlines()) if r.get('automatic_seed')],auto)

    def test_dynamic_buffer_arguments(self):
        import json
        src=b"""local b=buffer.create(8200)
local f=buffer.readu16
local function args(i) return b,i end
for i=0,8198,2 do f(args(i)) end
pcall(function() f(table.unpack({b})) end)
pcall(function() f(table.unpack({})) end)
while true do end"""
        for light in (False,True):
            rc,out=isolated.capture(src,limit=100000,effects_only=light)
            self.assertEqual(rc,3,out[-400:])
            item=next(x for x in json.loads(out.splitlines()[-1])["recent_builtins"] if x["name"]=="buffer.readu16")
            self.assertEqual((item["calls"],item["range_calls"],item["sequential"]),(4102,4100,4099))
            self.assertEqual((item["distinct_offsets"],item["block_new_offsets"]),(4100,4))
            self.assertEqual((item["block_count"],item["block_low"],item["block_high"],item["block_adjacent"]),(4,8192,8198,3))

    def test_buffer_range_counts(self):
        import json
        source=b"""local b=buffer.create(20)
local f=buffer.readu16
for i=0,18,2 do f(b,i) end
for i=1,100 do f(b,4) end
pcall(function() f(b,19) end)
pcall(function() f(b,-1) end)
pcall(function() f(b) end)
while true do end"""
        for light in (False,True):
            rc,out=isolated.capture(source,limit=10000,effects_only=light)
            self.assertEqual(rc,3,out[-400:])
            counts=json.loads(out.splitlines()[-1])["recent_builtins"]
            item=next(x for x in counts if x["name"]=="buffer.readu16")
            self.assertEqual((item["calls"],item["range_calls"],item["sequential"]),(113,110,9))
            self.assertEqual((item["min_offset"],item["max_offset"],item["max_length"]),(0,18,20))
            self.assertTrue(0<item["last_expansion"]<item["last_step"])
            self.assertEqual(item["distinct_offsets"],10)
            self.assertEqual(item["last_new_offset"],item["last_expansion"])

    def test_cross_write_byte_history(self):
        import json
        src=b"""local x=buffer.create(8)
buffer.writeu32(x,0,0x10203040)
buffer.writeu32(x,4,0x50607080)
local a=buffer.readu32(x,2)
local b=buffer.readu32(x,1)
buffer.writeu8(x,2,99)
local c=buffer.readu32(x,1)
local y=buffer.create(8)
local d=buffer.readu32(y,0)
buffer.copy(y,0,x,0,4)
buffer.fill(y,1,5,2)
local e=buffer.readu32(y,0)
print(a,b,c,d,e)
while true do end"""
        for opt in (False,True):
            rc,out=isolated.capture(src,limit=12000,optimize=opt,effects_only=True,branch_window=True,retain_inputs=True)
            self.assertEqual(rc,3,out[-160:])
            h=json.loads(out.splitlines()[-1])["byte_history"]
            self.assertEqual(h["reads"],5)
            self.assertEqual(h["copies"],[dict(step=h["recent"][4]["writers"][0],
                                               source_created=h["recent"][0]["created"])])
            a,b,c,d,e=[r["writers"] for r in h["recent"]]
            first,second=a[0],a[2]
            self.assertTrue(0<first<second)
            self.assertEqual(a,[first,first,second,second])
            self.assertEqual(b,[first,first,first,second])
            self.assertEqual(c,[first,c[1],first,second])
            self.assertGreater(c[1],second)
            self.assertEqual(d,[None]*4)
            self.assertEqual(e,[e[0],e[1],e[1],e[0]])
            self.assertTrue(c[1]<e[0]<e[1])
        rc,out=isolated.capture(src,limit=12000,effects_only=True,branch_window=True)
        self.assertNotIn(b'"byte_history"',out)

    def test_byte_history_pages_and_invalidations(self):
        import json
        src=b"""local a=buffer.create(520)
local b=buffer.create(70000)
buffer.writestring(a,254,"abcd")
buffer.writeu16(a,256,5)
buffer.fill(b,0,123)
print(buffer.readu32(a,254),buffer.readu32(b,0))
while true do end"""
        rc,out=isolated.capture(src,limit=12000,optimize=True,effects_only=True,branch_window=True,retain_inputs=True)
        self.assertEqual(rc,3,out[-160:])
        h=json.loads(out.splitlines()[-1])['byte_history']
        self.assertEqual(h['evictions'],0)
        self.assertEqual(h['invalidations'],0)
        a,b=h['recent']
        self.assertTrue(0<a['created']<b['created'])
        x,y,z,q=a['writers']
        self.assertTrue(x==y and z==q and 0<x<z)
        self.assertTrue(b['writers'][0]>z)
        self.assertEqual(b['writers'],[b['writers'][0]]*4)

    def test_byte_history_ring(self):
        import json
        src=b"""local b=buffer.create(8)
buffer.writef64(b,0,123)
for i=1,1100 do print(buffer.readu8(b,0)) end
while true do end"""
        rc,out=isolated.capture(src,limit=24000,effects_only=True,branch_window=True,retain_inputs=True)
        self.assertEqual(rc,3,out[-160:])
        h=json.loads(out.splitlines()[-1])["byte_history"]
        self.assertEqual(h["reads"],1100)
        rows=h["recent"]
        self.assertEqual(len(rows),1024)
        self.assertTrue(all(a["step"]<b["step"] for a,b in zip(rows,rows[1:])))
        self.assertTrue(rows[0]["writers"][0])
        self.assertTrue(all(x["writers"]==rows[0]["writers"] for x in rows))

    def test_point_sources(self):
        import json
        rc,out=isolated.capture(b"""local x=UDim.new(.25,42)
local y=UDim.new(.5,-3)
local position=UDim2.new(x,y)
local left=UDim2.fromOffset(1,2)
local p=Path2DControlPoint.new(position,left,position:Lerp(left,.5))
assert(p.Position.X.Offset==42 and p.LeftTangent.Y.Offset==2)
print(p.Position,p.LeftTangent,p.RightTangent)""")
        self.assertEqual(rc,0,out[-500:])
        rows=list(map(json.loads,out.splitlines()))
        calls=[r for r in rows if r["event"]=="call"]
        x,y,pos,left,point=calls
        self.assertEqual(pos["inputs"],[x["seq"],y["seq"]])
        self.assertEqual(point["inputs"],[pos["seq"],left["seq"]])
        out=next(r for r in rows if r["event"]=="output")
        name=point["code"].split()[1]
        self.assertEqual(out["inputs"],[point["seq"]])
        for field in ("Position","LeftTangent","RightTangent"):
            self.assertIn(name+"."+field,out["code"])
