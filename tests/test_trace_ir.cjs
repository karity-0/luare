// Only these hand-written fixtures and their own recovered code are executed.
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const assert = require('node:assert/strict'), vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const js = fs.readFileSync(path.join(__dirname,'..','ui','trace_ir.js'),'utf8');
const api = vm.runInNewContext(js+'\n;({mergeTraceCoverage,liftTraceIR,renderTraceIR,decompileTrace})');
const logger = process.env.LUARE_LOGGER || path.resolve(__dirname,'../logger/.build/native',process.platform==='win32'?'karity-logger.exe':'karity-logger');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'luare-ir-'));
function run(source,seed=1){
  const file=path.join(dir,'test.luau');
  fs.writeFileSync(file,source);
  const rows=execFileSync(logger,['trace',file,'--summary','--json','--replay-seed',String(seed)],{encoding:'utf8',timeout:10000}).trim().split('\n').map(JSON.parse);
  assert.equal(rows.at(-1).event,'return');
  rows[0].source_sha256=require('node:crypto').createHash('sha256').update(source).digest('hex');
  return rows;
}
const cases=[
["local function show(n)\n    if n < 3 then\n        print(\"small\", n * 2)\n    elseif n == 3 then\n        warn(\"middle\",n)\n    else\n        print(\"large\",n+1)\n    end\nend\nfor i=1,5 do show(i) end\nlocal i=1\nwhile i<=4 do\n    print(i)\n    i+=1\nend",['local function show(n)','elseif n == 3 then','n * 2','for i = 1, 5 do','while i <= 4 do']],
["local p = Instance.new(\"Part\")\np.Name = \"Sample\"\nlocal function report(a,b)\n    local z = a*b+1\n    print(\"z\",z)\n    return z\nend\nlocal y = report(3,2)\nif y > 0 then print(y) else warn(\"no\") end\nlocal i = 0\nrepeat\n    i += 1\n    print(i)\nuntil i >= 3\nfor _,v in ipairs({1,2,3}) do print(v) end\np:Destroy()",['-- not observed','repeat','until','for _, v in ipairs','p:Destroy()']],
['local function f(x) return x*2,nil,x-1 end local a,b,c=f(8) print(a,b,c) print(f(7))',['local a, b, c = f(8)','print(f(7))']],
['local n=4 local function f(a) return function(b) return n+a*b end end local g=f(2) print(g(5))',['function(b)','n + a * b']],
['for i=3,1,-1 do for j=1,2 do print(i,j,i*j) end end',['for i = 3, 1, -1 do','for j = 1, 2 do']],
['local n=0 while n<3 do n+=1 if n==2 then warn(n) else print(n) end end',['while n < 3 do','if n == 2 then']],
['local function f(x) if x then return 1 end return 2 end print(f(true),f(false))',['if x then','return 2']],
['local function f(...) print(select("#", ...), ...) end f(nil, 1, nil)',['function f(...)']],
['local function f(a,b) if a and b then print(a,b) else warn("no") end end f(true,true) f(false,true)',['a and b']],
['local function f(a,b) if a or b then print("yes") else print("no") end end f(true,false) f(false,false)',['a or b']],
['local function f() return 1,2 end print((f()))',['print((f()))']],
['local function f(x) print(x) end f("a\\000b") f("한글")',['\\000','한글']],
['local x=2 print((x+2)*3, x-(x-2), -(x+1), x^2^3)',['(x + 2) * 3','x - (x - 2)']],
['local x=1 if x==0 then warn("hidden") else print("visible") end',['-- not observed','else']],
['local function f(n) if n<=0 then return 1 end return n*f(n-1) end print(f(5))',['local function f(n)','n * f(n - 1)']],
['local cfg={name="a",value=5} print(cfg.name,cfg.value)',['name = "a"','value = 5']],
['local function count(n) local v=0 for j=1,n do v+=j end return v end print(count(4))',['for j = 1, n do','v = v + j']],
['local function f(a,b) if a>0 and b>0 then print(a,b) end end f(1,2) f(0,1)',[' and ']],
['local function f(x) if x>1 then return "A" else return "B" end end print(f(2),f(1))',['return "A"','return "B"']],
['local x=1 local function add(a) x+=a end add(5) print(x)',['x = x + a']],
['local a,b=false,true if a or b then print("ok") end',['a or b']],
['local function f(n) local x=0 while x<n do x+=1 end return x end print(f(4))',['while x < n do']],
['local x=0 while x<2 do print(x) x+=1 end print("done")',['while x < 2 do']],
['local function f(x) return x*2 end local t={1,2,3} for i,v in ipairs(t) do print(f(v)) end',['ipairs(t)','print(f(v))']],
['local p=Instance.new("Part") if p:IsA("BasePart") then print(p.Name) end p:Destroy()',['if p:IsA("BasePart") then']],
['local function f(v) return v end local a=1 for i=1,3 do if i==2 then print(f(i)) else print(a) end end',['if i == 2 then']],
['local function f(n) return n%2==0 end print(f(2),f(3))',['return n % 2 == 0']],
['local function f(x) return x+1 end local ok,v=pcall(f,2) print(ok,v)',['local ok, v = pcall(f, 2)']],
['local x=5 if x<1 then print("never") end print("ok")',['-- not observed']],
['local ok,v=pcall(function(x) return x*2 end,3) print(ok,v)',['pcall(function(x)','return x * 2']],
['local t={1,2,3} for i=1,#t do print(t[i]) end',['#t','t[i]']],
['local n=4 for i=1,n do if i%2==0 then print("even",i) else print("odd",i) end end',['i % 2 == 0']],
['local function f(x) if x < 5 then return x+2 end end print(f(2))',['if x < 5 then']],
['local n=0 repeat print(n) n+=1 until n==1',['repeat','until n == 1']],
['local x=1 local y=x+3 print(y)',['local y = x + 3']],
['local a,b=1,2 print(a,b)',['local a, b = 1, 2']],
['local function f(a) if a then print("yes") else print("no") end end f(false)',['-- not observed','print("no")']],
['local x=0 while x<2 do local y=1 while y<3 do print(x,y) y+=1 end x+=1 end',['while x < 2 do','while y < 3 do']],
['local x=0 while x<3 do if x==2 then break end print(x) x+=1 end',['break']],
['local function f(n) if n<0 then print("neg") elseif n==0 then print("zero") else print("pos") end end f(1) f(-1) f(0)',['elseif n == 0 then']],
['local total=0 for _,n in ipairs({1,2,3}) do total+=n end print(total)',['total = total + n']],
['local x=1 local t={a=x,b={c=3}} print(t.b.c)',['b = {c = 3}']],
['local function f(x) return x end print(f(1)+f(2), f(3))',['f(1) + f(2)']],
['local function cb(n) print(n) end task.spawn(cb,1)',['local function cb(n)','task.spawn(cb, 1)']],
];
const effects=rows=>rows.filter(r=>['output','write','call','read','blocked','protected_error'].includes(r.event)).map(r=>r.code);
let errors=0;
try{
  for(const [i,[source,checks]] of cases.entries()){
    let rows,code;
    try{
      rows=run(source);
      const result=api.decompileTrace(rows);
      if(!result)api.renderTraceIR(api.liftTraceIR(rows.at(-1).trace_ir),rows);
      assert.ok(result);
      code=result.blocks.map(x=>x.text).join('\n');
      for(const text of checks)assert.ok(code.includes(text),text);
      assert.ok(!code.includes('hidden'));
      assert.deepEqual(effects(run(code)),effects(rows));
    }catch(e){
      errors++;
      console.error(i,code||JSON.stringify(rows?.at(-1).trace_ir?.functions.map(f=>f.ops.map(x=>[x[0],x[4],x[5],x[6],x[7]]))),e.stack.split('\n').slice(0,5).join('\n'));
    }
  }
  assert.equal(api.decompileTrace([{event:'return'}]),null);
  assert.equal(api.decompileTrace([{event:'return',trace_ir:{version:1,functions:[{}]}}]),null);
  const choose='local n=math.random(1,2) if n==1 then print("one") else print("two") end';
  const reports=[run(choose,1),run(choose,2)], before=JSON.stringify(reports);
  for(const rows of reports)assert.equal(api.decompileTrace(rows).holes,1);
  const merged=api.mergeTraceCoverage(reports);
  assert.equal(merged.holes,0);
  const combined=merged.blocks.map(b=>b.text).join('\n');
  for(const seed of [1,2])assert.deepEqual(effects(run(combined,seed)),effects(reports[seed-1]));
  assert.equal(JSON.stringify(reports),before);
  assert.throws(()=>api.mergeTraceCoverage([reports[0],run('print("other")')]));
  const broken=JSON.parse(before);
  broken[0].at(-1).trace_ir.functions[0].ops[1][4]='?';
  assert.throws(()=>api.mergeTraceCoverage(broken));
  assert.equal(errors,0);
  console.log(cases.length+' Luau round trips passed');
}finally{fs.rmSync(dir,{recursive:true,force:true});}
