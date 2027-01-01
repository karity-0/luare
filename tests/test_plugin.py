import base64
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from luare import IntegratedApplication
from lua_flow import normalize_source
import luau_backend

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"plugins"/"lua-deobfuscator"))
from plugin import transform


def job_result(app):
    for _ in range(240):
        state=app.plugin_state()["job"]
        if state["status"]!="running":
            return state
        time.sleep(.05)
    raise AssertionError("plugin did not finish")


class PluginCases(TestCase):
    def test_large_isolated_outline_keeps_source(self):
        from plugin import analyze_source, locate_engine
        self.enterContext(patch.object(sys, "path", [str(locate_engine()), *sys.path]))
        from ts_utils import analysis_scope
        src = "local function price(n) return n+2 end\n" + "price(1)\n"*42000
        with analysis_scope():
            out, info = analyze_source(src, {"structures": False, "decompile": True}, bounded=True)
        self.assertEqual(src, out)
        self.assertEqual(info["kind"], "structure only")
        self.assertFalse(info["decompiled"])
        self.assertIn("function_call  42000", info["views"]["Source outline"])
        self.assertIn("return n+2", info["views"]["Function excerpts"])

    def test_no_recovery_status(self):
        src="local value=first();print(value)"
        _,formatted=transform(src,{})
        self.assertEqual(formatted["kind"],"formatted only")
        self.assertEqual(formatted["passes"],[])
        out,unsupported=transform(src,{"decompile":True})
        self.assertEqual(unsupported["kind"],"unsupported")
        self.assertEqual(out,src)
        self.assertFalse(unsupported["decompiled"])
        out,folded=transform("return 4+5",{})
        self.assertEqual(folded["kind"],"transformed")
        self.assertIn("9",out)

    def test_comment_before_payload(self):
        rows=normalize_source('--[=[ header ]=] print("--[[") -- ok')
        self.assertEqual(rows[0].text,'print("--[[")')
        rows=normalize_source('--[[ start\nprint("ghost")\n]] return 7')
        self.assertEqual(rows[-1].text,"return 7")
        self.assertEqual(rows[-1].src_line,3)
        self.assertTrue(all(r.kind=="comment" for r in rows[:-1]))

    def test_pool(self):
        src='local t={"first","second"} local function g(i) return t[i-10] end print(g(10+2),g(x))'
        out,d=transform(src,{})
        self.assertEqual(d["pool"]["lookups"],1)
        self.assertEqual(d["pool"]["unresolved"],1)
        self.assertIn('("second")',out)
        self.assertIn("g(x)",out)

    def test_rotation_and_alphabet(self):
        alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        reverse=alphabet[::-1]
        mapping=",".join('["'+ch+'"]='+str(i) for i,ch in enumerate(reverse))
        encoded=base64.b64encode(b"ok").decode().translate(str.maketrans(alphabet,reverse))
        src=('local a={"", "'+encoded+'"} '
             'for i,r in ipairs({{1,2}}) do while r[1]<r[2] do '
             'a[r[1]],a[r[2]],r[1],r[2]=a[r[2]],a[r[1]],r[1]+1,r[2]-1 end end '
             'local function k(i) return a[i+2] end '
             'do local b=a local alphabet={'+mapping+'} '
             'local f,g,h,j=string.char,string.sub,math.floor,table.concat '
             'for i=1,#b do local v=b[i] local t={} local s=0 local bits=0 '
             'for p=1,#v do local m=alphabet[g(v,p,p)] if m then s=s*64+m bits=bits+6 '
             'if bits>=8 then bits=bits-8 t[#t+1]=f(h(s/2^bits)%256) end end end b[i]=j(t) end end '
             'return k(-1)')
        out,d=transform(src,{})
        self.assertEqual(d["pool"]["reversals"],1)
        self.assertEqual(d["pool"]["encoding"],"base64")
        self.assertIn('return ("ok")',out)

    def test_mutable_tables_and_rebindings(self):
        pre='local a={"a","b"} local function get(i) return a[i] end '
        for mid in ('a[1]="changed";','get=print;','expose(a);','local alias=get;'):
            _,d=transform(pre+mid+'print(get(1))',{})
            self.assertNotIn("pool",d)
        src=pre+'local function f(get) return get(1) end do local get=print get(1) end print(get(2))'
        _,d=transform(src,{})
        self.assertEqual(d['pool']['lookups'],1)

    def test_shadowed_sibling_getter(self):
        src='local a={"A"} local function get(i) return a[i] end print(get(1)) local get=print get(1)'
        out,d=transform(src,{})
        self.assertEqual(d["pool"]["lookups"],1)
        self.assertIn("get(1)",out)

    def test_entry_inputs_and_forwarded_parameter(self):
        body="while pc do if pc<1 then pc=2 else if pc<3 then pc=false else pc=env.key end end end"
        direct="local function go(pc) "+body+" end return go(0)"
        _,d=transform(direct,{})
        self.assertEqual(d["inputs"][0]["key"],"D1.1")
        self.assertEqual(d["reached"],["D1.1","D1.2"])
        paired=("local go,make go,make=function(v,pc) "+body+
                " end,function(tag,n) local f=function(x) return go(x,n) end return f end return make(3,2)(1)")
        _,d=transform(paired,{})
        self.assertEqual(d["reached"],["D1.2"])
        wrapped=paired.replace("pc=false","f=make(4,0) pc=false")
        _,d=transform(wrapped,{})
        self.assertEqual(d["reached"],["D1.2"])
        self.assertEqual(d["possible"],["D1.1","D1.2"])
        self.assertEqual(d["closures"][0]["from"],"D1.2")
        self.assertEqual(d["links"]["D1.2"],[])
        _,shadowed=transform(wrapped.replace("f=make","local make=other f=make"),{})
        self.assertNotIn("closures",shadowed)
        simultaneous=paired.replace("local go,make go,make=","local go,make=")
        self.assertNotIn("inputs",transform(simultaneous,{})[1])
        hidden=direct.replace("return go(0)","local go return go(0)")
        self.assertNotIn("inputs",transform(hidden,{})[1])
        for src in [paired.replace("(3,2)(1)","(3,2)"),paired.replace("function(x)","function(n)"),
                    direct.replace("return go","go=other return go"),direct.replace("go(0)","go(input)")]:
            self.assertNotIn("inputs",transform(src,{})[1])

    def test_loop_exit_spans(self):
        src='local function f(pc) local msg="🚀" while pc do if pc<3 then pc=false else if pc<4 then pc=3 else pc=env.key log() end end end log(msg) return msg end'
        out,d=transform(src,{})
        tail=out[slice(*d["domains"]["D1."]["after"])]
        self.assertTrue(tail.startswith("log(msg)"))
        self.assertTrue(tail.endswith("return msg"))
        block=out[slice(*d["block_spans"]["D1.3"])]
        self.assertIn("env.key",block)
        self.assertIn("log()",block)

    def test_truthiness_and_outer_origins(self):
        raw=("return (function(env) local function go(pc) while pc do if pc<1 then "
             "local v=true pc=v and 2 or 3 else if pc<3 then pc=not 0 and 1 or 4 "
             "else pc=env.missing end end end end return go(0) end)(_ENV)")
        _,d=transform(raw,{})
        self.assertEqual(d["links"]["D1.1"],["D1.2"])
        self.assertEqual(d["links"]["D1.2"],["D1.3"])
        self.assertIsNone(d["links"]["D1.3"])
        self.assertEqual(d["reasons"]["D1.3"]["initial"],"_ENV")
        for change in ["local env=other ","env=other "]:
            _,d=transform(raw.replace("while pc",change+"while pc"),{})
            self.assertNotIn("initial",d["reasons"]["D1.3"])
        _,d=transform(raw.replace("pc=env.missing","pc=true"),{})
        self.assertIsNone(d["links"]["D1.3"])

    def test_conditional_exit_preserves_unknown_and_tail(self):
        template="""return (function(env)
            local function go(pc)
                while pc do
                    if pc<1 then pc=2 else if pc<3 then pc=4
                    else pc=env[("flag")] notify() end end
                end
                finish() return "🚀"
            end return go(0)
        end)(_ENV)"""
        for expr in ['env[("flag")]','env.flag']:
            out,d=transform(template.replace('env[("flag")]',expr),{})
            self.assertEqual(d['conditional_exits'],['D1.3'])
            self.assertEqual(d['reasons']['D1.3']['literal'],'flag')
            self.assertIsNone(d['links']['D1.3'])
            self.assertNotIn('D1.3',d['graph']['exit'])
            self.assertIn('notify()',d['blocks']['D1.3'])
            self.assertIn('finish()',out[slice(*d['domains']['D1.']['after'])])
        for edit in ['pc=env[key]', 'pc=env.flag if x then pc=2 end',
                     'pc=env.flag pc=unknown()', 'pc=env.flag local function capture() return pc end']:
            _,d=transform(template.replace('pc=env[("flag")]',edit),{})
            self.assertNotIn('conditional_exits',d)

    def test_registers_across_calls(self):
        body="""while pc do
            if pc<1 then pc=2 external()
            else if pc<3 then pc=0 x=f() else pc=g["key"] end end
        end"""
        _,d=transform("local function f(pc) "+body+" end",{})
        self.assertEqual(d["links"],{"D1.1":["D1.2"],"D1.2":["D1.1"],"D1.3":None})
        self.assertEqual(d["reasons"]["D1.3"]["reason"],"field lookup")
        self.assertEqual(d["domains"][d["reasons"]["D1.3"]["domain"]]["cuts"],[1,3])
        _,captured=transform("local function f(pc) local function change() pc=22 end "+body+" end",{})
        self.assertIsNone(captured["links"]["D1.1"])
        self.assertIsNone(captured["links"]["D1.2"])

    def test_dispatch_mixed_exit_and_zero(self):
        raw="""local function go(pc)
            while pc do if pc<1 then pc=flag and 2
            else if pc<3 then pc=other and 0 else pc=0 end end end
            return result
        end return go(4)"""
        out,d=transform(raw,{})
        self.assertEqual(d['links'],{'D1.1':['D1.2'],'D1.2':['D1.1'],'D1.3':['D1.1']})
        self.assertEqual(d['may_exit'],{'D1.1':'D1.','D1.2':'D1.'})
        self.assertEqual(d['graph']['exit'],{'D1.1':0,'D1.2':0,'D1.3':1})
        self.assertFalse(d['graph']['pending'])
        self.assertEqual(d['reached'],list(d['links']))
        self.assertIn('return result',out[slice(*d['domains']['D1.']['after'])])
        _,other=transform(raw.replace('other and 0','other and true'),{})
        self.assertIsNone(other['links']['D1.2'])
        self.assertNotIn('D1.2',other['may_exit'])

    def test_dispatch_call_provenance(self):
        src="""local function run(pc)
            local k,f,g,r
            while pc do if pc<1 then
                k="game" r=env[k] k="GetService"
                f=r[k] k,f=f,"new" f=k f(r,"🚀") pc=2
            else if pc<3 then
                f(r) f=env.queue f=other f(1) pc=3
            else
                k="end" g=r[k] g(r) pc=false
            end end end end return run(0)"""
        out,d=transform(src,{})
        rows=d["field_calls"]
        self.assertEqual([r["path"] for r in rows],["env.game.GetService","env.game.GetService",'env.game["end"]'])
        self.assertEqual(rows[0]["via"],"f")
        for row in rows:
            self.assertEqual(out[slice(*row["span"])],row["via"]+row["args"])
        self.assertNotIn("field_calls",transform(src.replace("local k,f,g,r","local k,f,g,r local function write() k=1 f=1 g=1 r=1 end"),{})[1])

    def test_dispatch_related_lines(self):
        src="""local function run(pc)
          local k,f,g,x,y,z
          while pc do if pc<1 then
            k="stale" k="fetch" f=env[k] g=env.finish
            z="unrelated" x={f("문자")} y=x x=8 g(wrap(y),{z=1}) pc=4
          else if pc<3 then x=7 pc=nil else g=env.other g(y) pc=nil end end end
        end return run(0)"""
        out,d=transform(src,{})
        groups={row["path"]:"\\n".join(out[a:b] for a,b in row["support"]) for row in d["field_calls"]}
        lines=groups['env.finish']
        self.assertIn('fetch',lines)
        self.assertIn('wrap',lines)
        self.assertNotIn('stale',lines)
        self.assertNotIn('unrelated',lines)
        self.assertNotIn('8',lines)
        self.assertIn('fetch',groups['env.other'])
        long=src.replace('y=x x=8','y=x '+('y=wrap(y) '*120)+'x=8')
        _,d=transform(long,{})
        end=next(row for row in d['field_calls'] if row['path']=='env.finish')
        self.assertTrue(end['truncated'])
        self.assertEqual(len(end['support']),96)

    def test_unique_predecessor_forks_and_writes(self):
        src="""local function run(pc)
          local t,a,b,f,k
          while pc do if pc<1 then
            t={} a=t k="key" f=env.send pc=flag and 1 or 2
          else if pc<2 then
            a[k]="left" t.new=1 a={} a.bad=2 f(t) pc=3
          else if pc<3 then
            t.key="right" f(a) pc=3
          else f(t) pc=nil end end end end
        end return run(0)"""
        out,d=transform(src,{})
        left,right=d["field_calls"]
        self.assertEqual([r["path"] for r in (left,right)],["env.send"]*2)
        def source(r):
            return " ".join(out[a:b] for a,b in r["support"])
        self.assertEqual(len(left["table_writes"]),2)
        self.assertEqual(len(right["table_writes"]),1)
        self.assertIn("left",source(left))
        self.assertNotIn("bad",source(left))
        self.assertNotIn("right",source(left))
        self.assertIn("right",source(right))
        self.assertNotIn("left",source(right))
        self.assertEqual(set(right["support_blocks"]),{"D1.1","D1.3"})
        _,again=transform(src.replace("return run(0)","run(1) return run(0)"),{})
        self.assertEqual([r["block"] for r in again["field_calls"]],["D1.3"])

    def test_external_table_write_candidates(self):
        src="""local function run(pc)
            local k,f,t,x
            while pc do if pc<1 then
                k=getkey() f=env.send store[k]=data notify() x=store[k] f(x) pc=1
            else if pc<2 then pc=nil else pc=false end end end
        end return run(0)"""
        out,d=transform(src,{})
        row=d['field_calls'][0]
        self.assertEqual(row['path'],'env.send')
        self.assertEqual(len(row['possible_writes']),1)
        a,b=row['support'][row['possible_writes'][0]]
        self.assertIn('data',out[a:b])
        for action in ('store=other','k=newkey()','local k'):
            row=transform(src.replace('notify()',action),{})[1]['field_calls'][0]
            self.assertFalse(row['possible_writes'])

    def test_join_variants_keep_arguments_and_receivers_together(self):
        src="""local function go(pc)
            local f,t
            while pc do if pc<1 then pc=flag and 1 or 2
            else if pc<2 then f=env.left t="one" pc=3
            else if pc<3 then f=env.right t="two" pc=3
            else f(t) pc=false end end end end
        end return go(0)"""
        out,d=transform(src,{})
        self.assertNotIn("field_calls",d)
        rows=d["join_calls"]
        self.assertEqual([r["path"] for r in rows],["env.left","env.right"])
        self.assertEqual(rows[0]["span"],rows[1]["span"])
        for r,expected,absent in zip(rows,["one","two"],["two","one"]):
            excerpt=" ".join(out[a:b] for a,b in r["support"])
            self.assertIn(expected,excerpt)
            self.assertNotIn(absent,excerpt)
            self.assertEqual(r["edge"][1],r["block"])
        _,seeded=transform(src.replace("return go(0)","go(3) return go(0)"),{})
        self.assertNotIn("join_calls",seeded)
        _,loop=transform(src.replace("pc=false","pc=1"),{})
        self.assertNotIn("env.left",[r["path"] for r in loop.get("join_calls",[]) if r["edge"]==["D1.4","D1.2"]])

    def test_join_loop_input_is_not_a_second_entry(self):
        src="""local function run(pc)
            local f,v
            while pc do if pc<1 then f=env.start v=1 pc=1
            else if pc<2 then f(v) pc=2
            else f=env.next v=2 pc=1 end end end
        end return run(0)"""
        out,d=transform(src,{})
        first,again=d["join_calls"]
        self.assertFalse(first['back_edge'])
        self.assertTrue(again['back_edge'])
        self.assertEqual(again['path'],'env.next')
        self.assertEqual(again['edge'],['D1.3','D1.2'])
        self.assertEqual(again['support_blocks'],['D1.3','D1.3','D1.2'])
        self.assertNotIn('start',' '.join(out[a:b] for a,b in again['support']))
        self.assertEqual([i['key'] for i in d['inputs']],['D1.1'])

    def test_two_joins_do_not_mix_register_origins(self):
        src="""local function run(pc)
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
    end return run(0)"""
        out,d=transform(src,{})
        self.assertNotIn("field_calls",d)
        variants=d["join_calls"]
        self.assertEqual(len(variants),4)
        self.assertEqual(len({tuple(r["span"]) for r in variants}),1)
        for r in variants:
            self.assertEqual(len(r["joins"]),2)
            self.assertEqual(r["route"][-1],r["block"])
            expected="alpha" if r["path"]=="env.left" else "beta"
            text=" ".join(out[a:b] for a,b in r["support"])
            self.assertIn(expected,text)
            self.assertNotIn("beta" if expected=="alpha" else "alpha",text)
        _,dedup=transform(src.replace("y=x pc=6","pc=6").replace("f(y)","f(x)"),{})
        self.assertEqual(len(dedup["join_calls"]),2)
        self.assertTrue(all(r["equivalent"]==2 for r in dedup["join_calls"]))
        _,reset=transform(src.replace("return run(0)","run(3) return run(0)"),{})
        self.assertNotIn("join_calls",reset)

    def test_multi_join_writes_are_not_merged(self):
        src="""local function run(pc)
            local f,t
            while pc do if pc<1 then pc=flag and 1 or 2
            else if pc<2 then f=env.write t={} pc=3
            else if pc<3 then f=env.send t={} pc=3
            else if pc<4 then pc=mode and 4 or 5
            else if pc<5 then t.x="apple" pc=6
            else if pc<6 then t.x="orange" pc=6
            else f(t) pc=nil end end end end end end
            end
        end return run(0)"""
        out,d=transform(src,{})
        combinations=set()
        for row in d['join_calls']:
            self.assertEqual(len(row['table_writes']),1)
            a,b=row["support"][row["table_writes"][0]]
            combinations.add((row['path'],out[a:b].split('"')[1]))
        self.assertEqual(combinations,{(f,x) for f in ("env.write","env.send") for x in ("apple","orange")})

    def test_numeric_dispatch_paths(self):
        src="""while pc do
            if pc < 5 then
                a,b=10,6
                pc=flag and a
                a=6
                pc=pc or a
            else
                if 10 > pc then pc=false else pc=env[key] end
            end
        end"""
        _,d=transform(src,{})
        self.assertEqual(d["links"],{"D1.1":["D1.3","D1.2"],"D1.2":[],"D1.3":None})
        self.assertEqual(d["unresolved"],1)
        _,disabled=transform(src,{"dispatch":False})
        self.assertNotIn("links",disabled)

    def test_numeric_dispatch_boundaries(self):
        src="while x do if x<=0 then x=0 else if x>5 then x=5 else x=0 external() end end end"
        _,d=transform(src,{})
        self.assertEqual(d["links"],{"D1.1":["D1.1"],"D1.2":None,"D1.3":["D1.2"]})

    def test_escape_digits_and_failed_parse(self):
        out,_=transform(r'print("\1\049")',{})
        self.assertIn(r'"\0011"',out)
        invalid='local = ; print("hello")'
        out,d=transform(invalid,{})
        self.assertEqual(invalid,out)
        self.assertIn("Parser issues",d["views"])

    def test_parse_cache_is_job_local(self):
        transform("return 1",{})
        from ts_utils import analysis_scope,parse
        for code in ["return 42", "return '루아🚀'"]:
            with analysis_scope():
                first=parse(code)
                self.assertIs(first,parse(code))
                self.assertEqual(first.span(first.root),(0,len(code)))
                with analysis_scope():
                    self.assertIsNot(first,parse(code))
                self.assertIs(first,parse(code))
                self.assertNotEqual(parse(code+" ").script,first.script)
            self.assertIsNot(first,parse(code))

    def test_integer_guard_partition(self):
        transform("return 1",{})
        from integer_guards import index,split
        import operator
        for op,fn in zip(["<","<=",">",">=","==","~="],[operator.lt,operator.le,operator.gt,operator.ge,operator.eq,operator.ne]):
            for cut in range(-5,6):
                rows=list(split(-3,4,op,cut))
                self.assertEqual([(x,hit) for lo,hi,hit in rows for x in range(lo,hi)],
                                 [(x,fn(x,cut)) for x in range(-3,4)])
        src='-- 한글\nif x<2 then if x==0 then a() elseif 1==x then b() end elseif 2>=x then c() else d() end'
        rows=index(src)
        self.assertEqual([src[slice(*r["span"])] if r["span"] else None for r in rows],
                         [None,"a()","b()","c()","d()"])
        self.assertEqual(rows[2]["guard"],"x == 1")
        self.assertFalse(index(src.replace("1==x","1==y")))
        _,d=transform("local = ; local function f(x) "+src+" end; }",{})
        self.assertEqual(d["cases"][1]["origin"],"F1")

    def test_malformed_envelope(self):
        inner="local function f(x) return x+1 end"
        raw="-- 한글\nlocal = ; "+inner+"; end }"
        out,d=transform(raw,{})
        self.assertEqual(out,raw)
        self.assertEqual(d["kind"],"fragments only")
        start,end=d["spans"]["F1"]
        self.assertEqual(raw[start:end],inner)
        self.assertFalse(d["decompiled"])

    def test_static_strings(self):
        out,d=transform('print(string.char(104,105) .. "\\033")',{})
        self.assertIn('"hi!"',out)
        self.assertTrue(d["metrics"])

    @skipUnless(luau_backend.executable().is_file(),"requires native inspector")
    def test_native_map(self):
        src=('-- Luraph Obfuscator v15.2\n-- 한글\n'
             'return setmetatable({[3]=math.abs,go=function(a) local n=a[3](-7); '
             'return a:done(n) end, done=function(a,x) return x end},{}):go()')
        out,d=transform(src,{})
        self.assertEqual(src,out)
        self.assertFalse(d["decompiled"])
        self.assertEqual(d["entry"],"go")
        self.assertIn("math.abs",d["views"]["Method map"])
        self.assertIn("done  ←  go",d["views"]["Callers"])
        self.assertIn("\n    return a:done(n)",d["methods"]["go"])

    @skipUnless(luau_backend.executable().is_file(),"requires native inspector")
    def test_local_method_table(self):
        src="""local methods={go=function(self) local a=self.work return a(self) end,
        work=function(self) self.counter+=1 end, other=function() return 1 end}
        return methods:go()"""
        out,d=transform(src,{})
        self.assertEqual(out,src)
        self.assertEqual(d["entry"],"go")
        self.assertEqual(d["links"]["go"],["work"])
        self.assertEqual(d["indirect"]["go"],{"work":1})
        self.assertEqual(d["writes"]["work"],{"counter":1})
        self.assertIn("Field writes",d["views"])

    def test_interprocedural_routes(self):
        transform("return 1",{})
        from method_routes import build
        methods={
            "start":"function(t,x) while true do if x<3 then x,y=t:next(y,x) elseif x<=6 then x,y=10,2 else return y end end end",
            "next":"function(t,z,n) if n<1 then return 2,z else return z and 3 or 8,z end end",
        }
        routes=build(methods,"start")
        self.assertEqual([(r["low"],r["high"],r["values"]) for r in routes],
                         [(None,1,[2]),(1,3,[3,8]),(3,7,[10]),(7,None,[])])
        self.assertTrue(routes[-1]["terminal"])
        methods["next"]="function(n,z,n) if n<1 then return 2 else return 3 end end"
        self.assertEqual(build(methods,"start")[0]["values"],[2])
        methods["next"]="function(t,z,n,n) return 2 end"
        self.assertEqual(build(methods,"start")[0]["values"],[])
        methods["next"]="function(t,z,n) return dynamic(z) end"
        self.assertEqual(build(methods,"start")[0]["values"],[])

    def test_path_prefers_direct_edges(self):
        transform("return 1",{})
        from dispatch_graph import explain
        links={"a":["b"],"b":["c"],"c":["a"],"d":None,"e":[]}
        paths=explain(links,["a"],[{"from":"a","key":"c"},{"from":"c","key":"d"}])
        self.assertEqual(paths["c"],{"parent":"b","closure":False,"distance":2})
        self.assertTrue(paths["d"]["closure"])
        self.assertNotIn("e",paths)

    def test_dispatch_cycles_unknown_and_exit_distances(self):
        transform("return 1",{})
        from dispatch_graph import summarize
        graph=summarize({"a":["b"],"b":["a","c","d"],"c":None,"d":[],"e":["e"]})
        self.assertEqual({frozenset(v) for v in graph["cycles"].values()},
                         {frozenset("ab"),frozenset("e")})
        self.assertEqual(graph["exit"],{"a":2,"b":1,"d":0})
        self.assertEqual(graph["pending"],{"a":2,"b":1,"c":0})
        chain={i:[i+1] for i in range(4000)}
        chain[4000]=[]
        self.assertEqual(summarize(chain)["exit"][0],4000)

    def test_skip_shadowed_dispatch(self):
        transform("return 1",{})
        from method_routes import build
        for pre in ("local t=other","local x","x=4","t=other"):
            methods={"start":f"function(t,x) while true do if x<3 then {pre}; x=t:next(x) elseif x<=6 then x=10 else return end end end",
                     "next":"function(t,n) return 2 end"}
            self.assertEqual(build(methods,"start")[0]["values"],[])
        methods["start"]="function(t,x) while true do local x; if x<3 then x=1 elseif x<4 then x=2 else return end end end"
        self.assertIsNone(build(methods,"start"))

    def test_tagged_returns(self):
        transform("return 1",{})
        from method_routes import build
        methods={
            "entry":"function(t,q) while true do if q<2 then tag,n=t:test(q) if tag==2 then return q elseif tag==1 then q=n end elseif q<3 then q=0 else return end end end",
            "test":"function(t,x) if x<1 then return 2 else if a then return 1,0 else return 1,2 end end end",
        }
        rows=build(methods,"entry")
        self.assertTrue(rows[0]["terminal"])
        self.assertEqual(rows[1]["values"],[0,2])
        self.assertEqual(rows[1]["targets"],[0,2])
        self.assertIn("return 1,0",rows[1]["source"])
        methods["test"]="function(t,x) return 99,2 end"
        self.assertFalse(build(methods,"entry")[0]["values"])

    def test_old_worker_is_ignored(self):
        import threading
        running=threading.Event()
        resume=threading.Event()
        def delayed(*args, **kwargs):
            running.set()
            resume.wait(3)
            raise RuntimeError("late result")
        app=IntegratedApplication()
        try:
            with patch("luare.subprocess.run",side_effect=delayed):
                app.plugins.run("lua-deobfuscator",Path("demo.lua"),{},b"return 1")
                self.assertTrue(running.wait(2))
                app.plugins.reset()
                resume.set()
                time.sleep(.05)
                self.assertEqual(app.plugin_state()["job"]["status"], "idle")
        finally:
            resume.set()
            app.close()

    def test_snapshot_and_reset(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/"original.lua"
            path.write_text('print(1+2)')
            app=IntegratedApplication()
            try:
                app.load_target(path)
                path.write_text("print(55)")
                app.run_plugin("lua-deobfuscator",{})
                state=job_result(app)
                self.assertEqual(state["status"],"complete",state)
                self.assertIn("print(3)",state["result"])
                app.load_target(path)
                self.assertEqual(app.plugin_state()["job"]["status"],"idle")
                self.assertIsNone(app.session)
                self.assertIsNone(app.logger)
            finally:
                app.close()

    def test_trace_does_not_replace_static(self):
        transform("return 1",{})
        import vm_frontends
        with patch.object(vm_frontends,"to_ir_any",return_value={"functions":[],"observed_only":True}), \
             patch("vm_decompile.decompile",return_value="print(1)"):
            out,d=transform("return 7",{"decompile":True})
            self.assertIn("return 7",out)
            self.assertEqual(d["views"]["Modeled calls"],"print(1)")
            self.assertFalse(d["decompiled"])

    def test_audit_paths_and_clock(self):
        from tools import audit_static
        with TemporaryDirectory() as td:
            path=Path(td)/"case.lua"
            path.write_text("""local function go(pc) local f,v
                while pc do if pc<1 then f=env.print v={} pc=1
                else if pc<2 then v.key=true f(v) pc=2 else pc=nil end end end
                end return go(0)""",encoding="utf-8")
            with patch.object(audit_static,"monotonic",side_effect=[20,20.25,20.5]):
                row=audit_static.inspect(path,graphs=True)
            self.assertNotIn("error",row)
            self.assertEqual(row["cross_block_calls"],1)
            self.assertEqual(row["calls_with_writes"],1)
            self.assertEqual((row["plugin_ms"],row["ms"]),(250,500))
