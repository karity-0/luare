// End-to-end tests. Only these small authored sources are executed.
const fs=require('node:fs'), os=require('node:os'), path=require('node:path');
const vm=require('node:vm'), assert=require('node:assert/strict'), {spawnSync}=require('node:child_process');
const render=vm.runInNewContext(fs.readFileSync(path.join(__dirname,'..','ui','execution.js'),'utf8')+'\n;executionBlocks');
const logger=process.env.LUARE_LOGGER||path.resolve(__dirname,'../logger/.build/native',process.platform==='win32'?'karity-logger.exe':'karity-logger');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'luare-modes-'));
function capture(source,expected=0){
  const file=path.join(dir,'fixture.luau');
  fs.writeFileSync(file,source);
  const p=spawnSync(logger,['trace',file,'--json','--summary'],{encoding:'utf8',timeout:8000,maxBuffer:16*1024*1024});
  assert.equal(p.status,expected,p.stderr);
  return p.stdout.trim().split('\n').map(JSON.parse);
}
const code=(rows,trace=false)=>render(rows,trace).map(b=>b.text).join('\n');
try{
  const rows=capture('local p=table.pack(print("add",22,3.5)) assert(p.n==0) print("after")');
  const original=JSON.stringify(rows);
  const detailed=code(rows),trace=code(rows,true);
  assert(detailed.includes('table.pack(print("add", 22, 3.5))'));
  assert.equal((detailed.match(/print\(/g)||[]).length,2);
  assert(trace.includes('returns no values')&&trace.includes('forwarded #'));
  assert.equal(original,JSON.stringify(rows));
  const legacy=JSON.parse(original);delete legacy.at(-1).detail_trace;
  assert(code(legacy).includes('Events only')&&!code(legacy).includes('table.pack'));
  const broken=JSON.parse(original);broken.at(-1).detail_trace.ops[0][9]=[5000];
  assert(code(broken).includes('Events only'));
  const changed=JSON.parse(original);
  changed.at(-1).detail_trace.ops.find(a=>a[8]==='table.pack')[2]++;
  assert(!code(changed).includes('table.pack(print'));
  const fixed=code(capture('local p=table.pack((print(1))) assert(p.n==1)'));
  assert(!fixed.includes('table.pack(print('));
  const separate=code(capture('print(1) local x=table.pack() assert(x.n==0)'));
  assert(!separate.includes('table.pack(print('));
  const packed=code(capture('local t=table.pack(string.byte("abc",1,3)) print(t.n)'));
  assert(packed.includes('table.pack(string.byte(')&&packed.includes('97, 98, 99'));
  const nested=code(capture('print(string.byte("abc",1,3))'));
  assert(nested.includes('print(string.byte(')&&nested.includes('97, 98, 99'));
  const arithmetic=code(capture('local function f(n) local x=math.floor(n*2.5) if x>=5 then return x,nil,x+10 end end local a,b,c=f(3) print(a,b,c)'));
  assert.match(arithmetic,/math\.floor\(v\d+\)/);
  assert.match(arithmetic,/local x = math\.floor\(v\d+\)/);
  assert.match(arithmetic,/if 5 <= x then/);
  assert.match(arithmetic,/7, nil, 17/);
  assert(arithmetic.includes('return x, nil, v'));
  const tables=code(capture('local a,b={},{} a.n=5 b.n=6 print(a.n+b.n)'));
  assert(tables.includes('a["n"]')&&tables.includes('b["n"]')&&!tables.includes('unknown_table'));
  const repeated=capture('local s=0 for i=1,100 do s+=i end print(s)');
  const compact=code(repeated),expanded=render(repeated,false,true).map(x=>x.text).join('\n');
  assert(compact.includes('repeated operations')&&compact.includes('print(5050)'));
  assert(compact.length<expanded.length/3&&!expanded.includes('repeated operations'));
  const copies=[{event:'start',code:'-- start'},...Array.from({length:12},(_,i)=>({
    event:'output',code:'print(1)',thread:i<7?1:2,line:1,stack_id:1,seq:i+2
  })),{event:'return',code:'return'}];
  const grouped=code(copies);
  assert(grouped.includes('7 identical outputs')&&grouped.includes('5 identical outputs'));
  assert.equal(render(copies,false,true).filter(b=>b.row.event==='output').length,12);
  assert.equal(render(copies,true).filter(b=>b.row.event==='output').length,12);
  const object=code(capture('local p=Instance.new("Part")\np.Name="Panel"\nprint(p.Name)'));
  assert(!object.includes('unknown_call')&&object.includes('Instance.new("Part")'));
  assert.equal((object.match(/"Panel"/g)||[]).length,3);
  const loop=code(capture('local s=0 for i=1,3 do s+=i end print(s)'));
  assert(loop.includes('next index')&&loop.includes('false'));
  const failure=capture('error("bad")',1);
  assert(failure.at(-1).code.includes('Workspace.Script:1: bad'));
  assert.equal(failure[0].script_path,'Workspace.Script');
  const err=code(capture('local function f() return {} end return f()(...)',1));
  assert(err.includes('return table (no metatable)')&&err.includes('call table (no metatable)'));
  const meta=code(capture('local t=setmetatable({},{__call=function()return 42 end}) print(t())'));
  assert(meta.includes('print(42)'));
  const long=code(capture('local n=0 for i=1,12000 do n+=i end local p=table.pack(print(n)) assert(p.n==0)'));
  assert(long.includes('sampled')&&long.includes('table.pack(print('));
  const {readableTrace}=require('../ui/control.js');
  const errors=capture(Array.from({length:46},()=> 'pcall(function() error("bad 22") end)').join('\n'));
  const raw=JSON.stringify(errors), protectedRows=errors.filter(r=>r.event==='protected_error');
  assert.equal(protectedRows.length,46);
  const ranges=new WeakMap(), folded=readableTrace(protectedRows,ranges,errors);
  assert.equal(folded.length,1);
  assert.match(folded[0].text,/bad 22"  × 46$/);
  assert.equal(ranges.get(folded[0].row).last,protectedRows.at(-1));
  assert.equal(JSON.stringify(errors),raw);
  const first=protectedRows[0];
  for(const other of [{thread:2},{code:first.code.replace('22','23')},{code:first.code.replace('Workspace','Other')}]){
    assert.equal(readableTrace([first,{...first,...other}],new WeakMap()).length,2);
  }
  const cleanRows=rows=>readableTrace(rows,new WeakMap()).map(b=>b.text).join('\n');
  const writes=capture('for i=1,200 do workspace.Gravity=i end').filter(r=>r.event==='write');
  assert.equal(writes.length,200);
  assert.equal(cleanRows(writes),'for i = 1, 200 do  -- 관측한 반복을 요약함 × 200\n    workspace.Gravity = i\nend');
  const waits=capture('for i=6,2,-2 do task.wait() workspace.Gravity=i end')
    .filter(r=>['task_wait','task_resume','write'].includes(r.event));
  assert.equal(cleanRows(waits),'for i = 6, 2, -2 do  -- 관측한 반복을 요약함 × 3\n    task.wait()\n    workspace.Gravity = i\nend');
  for(const patch of [{code:'workspace.Gravity = 7'},{thread:2},{event:'output'},{stack_id:99}]){
    assert(!cleanRows([writes[0],{...writes[1],...patch},writes[2]]).includes('for i'));
  }
  const hidden=[writes[0],{event:'source_load',compiled:true,code:'-- loaded'},...writes.slice(1,3)];
  assert.equal(readableTrace(writes.slice(0,3),new WeakMap(),hidden).length,3);
  // Non-arithmetic sequences retain every value and the same hidden-effect
  // boundaries as arithmetic runs.
  const irregular=[2,7,1,4,8].map((n,i)=>({...writes[0],stack_id:1,seq:i+1,code:'workspace.Gravity = '+n}));
  assert.match(cleanRows(irregular),/ipairs\(\{2, 7, 1, 4, 8\}\)/);
  const interrupted=[...irregular.slice(0,2),hidden[1],...irregular.slice(2)];
  assert.equal(readableTrace(irregular,new WeakMap(),interrupted).length,5);
  assert(!cleanRows(waits.slice(0,-1)).includes('for i'));
  const report=cleanRows([{event:'error',code:'-- failed',requested_urls:['https://example.invalid/a']}]);
  assert(report.includes('-- Requested URLs') && report.includes('https://example.invalid/a'));
  const predicate="game.PlaceId == 920587237";
  const explored=cleanRows([{event:'output',code:'print("outside")'},
    {event:'return',code:'-- finished',exploration:{
      primary:{seed:7,profile:{PlaceId:0},conditions:[{predicate,result:false}]},
      attempts:[{seed:7,profile:{PlaceId:920587237},conditions:[{predicate,result:true}]}],
      added:[{trial:1,observations:{outputs:['print("inside")']}}]}}]);
  assert.match(explored,/Run 1.*"PlaceId":0.*\n-- game.PlaceId == 920587237 → false\n-- print\("outside"\)/);
  assert.match(explored,/Run 2.*"PlaceId":920587237.*\n-- game.PlaceId == 920587237 → true\n-- print\("inside"\)/);
  assert(!explored.split('\n').includes('print("inside")'));
  console.log('Execution views passed');
}finally{fs.rmSync(dir,{recursive:true,force:true});}
