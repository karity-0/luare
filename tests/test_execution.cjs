// End-to-end tests. Only these small authored sources are executed.
const fs=require('node:fs'), os=require('node:os'), path=require('node:path');
const vm=require('node:vm'), assert=require('node:assert/strict'), {spawnSync}=require('node:child_process');
const render=vm.runInNewContext(fs.readFileSync(path.join(__dirname,'..','ui','execution.js'),'utf8')+'\n;executionBlocks');
const logger=process.env.LUARE_LOGGER||path.resolve(__dirname,'../logger/.build/native',process.platform==='win32'?'karity-logger.exe':'karity-logger');
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'luare-modes-'));
function capture(source,expected=0,flags=[]){
  const file=path.join(dir,'fixture.luau');
  fs.writeFileSync(file,source);
  const p=spawnSync(logger,['trace',file,'--json','--summary',...flags],{encoding:'utf8',timeout:8000,maxBuffer:16*1024*1024});
  assert.equal(p.status,expected,p.stderr);
  return p.stdout.trim().split('\n').map(JSON.parse);
}
const code=(rows,trace=false)=>render(rows,trace).map(b=>b.text).join('\n');
{
  const {readableTrace}=require('../ui/control.js');
  const clean=rows=>readableTrace(rows,new WeakMap(),rows).map(b=>b.text).join('\n');
  const effects=rows=>rows.filter(r=>['output','return'].includes(r.event)).map(r=>r.code);
  for(const [src,expected] of [
    ['local ok,v=pcall(function() print("inside");return 42 end);print(ok,v)',/local ok, v = pcall\(function\(\)[\s\S]*return 42[\s\S]*print\(ok, v\)/],
    ['local function f(x) print(x);return x+1 end;local function g(x) print("begin");print(f(x)) end;g(2);g(4)',/local function f\(x\)[\s\S]*return x \+ 1[\s\S]*local function g\(x\)[\s\S]*print\(f\(x\)\)/],
    ['local function f(x) if x then print("left") else print("right") end end; f(true); f(false)',/if x then[\s\S]*else[\s\S]*print\("right"\)/],
    ['local function f(x) if x then print("left") else print("right") end end; f(true)',/print\("right"\) -- static, not observed/],
    ['for i=1,4 do print(i);print(i*2) end',/for i = 1, 4 do[\s\S]*print\(i\)[\s\S]*print\(i \* 2\)/],
    ['task.defer(function() print("child") end);print("parent")',/task\.defer\(function\(\)[\s\S]*print\("child"\)/]
  ]){
    const rows=capture(src,0,['--static-plan']),text=clean(rows);
    assert.match(text,expected);
    assert.deepEqual(effects(capture(text)),effects(rows));
  }
  const table=capture('pcall(function() Missing({a=1,b={4}}) end)');
  assert.match(clean(table),/Missing\(\{\["a"\] = 1, \["b"\] = \{\[1\] = 4\}\}\)/);
  const cyclic=capture('pcall(function() local t={} t.self=t Missing(t) end)');
  assert.match(clean(cyclic),/<table>/);
}
{
  const {recoverDynamicTrace}=require('../ui/execution.js');
  const rows=capture(`
    local t, n = {}, 1
    local function push(x) n=n+x; t.k=n; return n,false,nil end
    local function pop() return t.k,n end
    for i=1,12 do local a,b,c=push(0) end
    push(3)
    return pop()
  `);
  const trace=rows.at(-1).dynamic_trace;
  const x=recoverDynamicTrace(trace);
  assert.ok(x && x.merged>0);
  assert.ok(x.calls.some(c=>c.results.join()==='4,false,nil'&&c.args.join()==='3'));
  assert.ok(x.calls.some(c=>c.results.join()==='4,4'&&c.argc===0));
  assert.equal(x.retained,14);
  assert.ok(x.links.some(r=>r.kind==='R'&&r.after==='4'&&r.source.proto!==r.proto));
  assert.ok(x.links.some(r=>r.kind==='U'&&r.after==='4'&&r.source.proto!==r.proto));
  assert.equal(recoverDynamicTrace({...trace,calls:[trace.calls[0].slice(1)]}),null);
  assert.equal(recoverDynamicTrace({...trace,accesses:[[1,1,0,0,'W',1,'0','nil','true\\nprint(1)']]}),null);
  const fake={...trace,calls:[],accesses:[[1,1,0,0,'W',1,'1','nil','3'],[2,1,0,1,'R',2,'1','nil','3']]};
  assert.equal(recoverDynamicTrace(fake).links.length,0);
  const loop=capture(`
    local t={}
    for i=1,40000 do t[i]=i end
    t.final=99
    return t.final
  `).at(-1).dynamic_trace;
  assert.ok(loop.clipped && loop.sampled && loop.accesses.length<=2048);
  assert.ok(loop.accesses.some(x=>x[6]==='1')&&loop.accesses.some(x=>Number(x[6])>15000));
}
{
  const collect=vm.runInNewContext(fs.readFileSync(path.join(__dirname,'..','ui','execution.js'),'utf8')+'\n;recordedOperands');
  const row={thread:1,proto:2,pc:8,kind:'read',args:['<table>',1]};
  const evidence=collect([null,{id:1,thread:1,kind:'calc',args:['1','2'],want:1,result:['3']},
    {...row,id:2},{...row,id:3,thread:2},{...row,id:4,args:['<table>','3']},
    {...row,id:5,args:['<table>','"3"']},{...row,id:6,kind:'return',args:[1,'false']},
    {...row,id:7,kind:'return',args:['<unknown>']}]);
  assert.equal(evidence.keys.length,2);
  assert.equal(evidence.keys[0].hits,2);
  assert.equal(evidence.linked,1);
  assert.equal(evidence.returns.length,1);
  assert.deepEqual(Array.from(evidence.returns[0].values),['3','false']);
}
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
  const cycle=Array.from({length:4},(_,j)=>[
    ['task_wait','task.wait(0.1)'],['task_resume','-- thread 1 resumed'],
    ['read','do local _ = player.Character end'],['read','do local _ = game.Loaded end']
  ].map(([event,code],i)=>({event,code,line:1,seq:j*4+i+1,stack_id:i+1,thread:1,virtual_time:j}))).flat();
  const spans=new WeakMap(), groupedCycles=readableTrace(cycle,spans);
  assert.equal(groupedCycles.length,4);
  assert.match(groupedCycles[0].text,/4 recorded wait cycles/);
  assert.equal(spans.get(cycle[0]).last,cycle.at(-1));
  assert.equal(readableTrace(cycle,new WeakMap(),cycle,false,true).length,16);
  const both=vm.runInNewContext(['control','execution'].map(f=>fs.readFileSync(path.join(__dirname,'../ui',f+'.js'),'utf8')).join('\n')+';executionBlocks');
  assert.ok(both(cycle).some(b=>b.folded));
  assert.equal(both(cycle,false,true).filter(b=>b.row.event==='read').length,8);
  for(const patch of [{action:'other'},{seq:777},{thread:3},{timed_out:true},{event:'source_load'},{code:'other'}]){
    const changed=cycle.map((r,i)=>i===5?{...r,...patch}:r);
    assert(!readableTrace(changed,new WeakMap()).some(b=>b.folded));
    assert(!both(changed).some(b=>b.folded));
  }
  const prints=cycle.map(r=>({...r,stack_id:1,event:'output',code:'print(1)'}));
  assert.match(readableTrace(prints,new WeakMap())[0].text,/16 identical outputs/);
  assert.equal(readableTrace(prints,new WeakMap(),prints,false,true).length,16);
  const errors=capture(Array.from({length:46},()=> 'pcall(function() error("bad 22") end)').join('\n'));
  const raw=JSON.stringify(errors), protectedRows=errors.filter(r=>r.event==='protected_error');
  assert.equal(protectedRows.length,46);
  const ranges=new WeakMap(), folded=readableTrace(protectedRows,ranges,errors);
  assert.equal(folded.length,1);
  assert.match(folded[0].text,/pcall\(function\(\)\n    error\(".*bad 22", 0\)\nend\) -- failed × 46$/);
  assert.equal(ranges.get(folded[0].row).last,protectedRows.at(-1));
  assert.equal(JSON.stringify(errors),raw);
  const first=protectedRows[0];
  for(const other of [{thread:2},{code:first.code.replace('22','23')},{code:first.code.replace('Workspace','Other')}]){
    assert.equal(readableTrace([first,{...first,...other}],new WeakMap()).length,2);
  }
  const cleanRows=rows=>readableTrace(rows,new WeakMap()).map(b=>b.text).join('\n');
  {
    const failedOps=capture('pcall(function() game() end);pcall(function() game:GetService("UserInputService"):GetPlatform() end);pcall(function() local a=nil local b=nil local c=a[b] end)').filter(r=>r.event==='protected_error');
    assert.match(cleanRows(failedOps),/\n    game\(\)\nend\) -- failed/);
    assert.match(cleanRows(failedOps),/userInputService:GetPlatform\(\)/);
    assert.match(cleanRows(failedOps),/local _ = \(nil\)\[nil\]/);
    const parts=Array.from({length:5},(_,i)=>[
      'local item'+i+' = Instance.new("Frame")','item'+i+'.Size = UDim2.new(0, '+i+', 0, 1)','item'+i+'.Visible = true'
    ]).flat().map((code,i)=>({event:i%3?'write':'call',code,seq:i+1,thread:1}));
    const grouped=cleanRows(parts);
    assert.match(grouped,/5 observed instances/);
    assert.match(grouped,/0, observedValues\[1\], 0, 1/);
    assert(!cleanRows([...parts,{event:'read',thread:1,code:'do local _ = item2.Size end'}]).includes('observed instances'));
    assert(!cleanRows(parts.map((r,i)=>i===7?{...r,thread:2}:r)).includes('observed instances'));
    const listener=Array.from({length:5},(_,i)=>[
      'do local _ = item'+i+'.Parent end','item'+i+'.Position = UDim2.new(0, '+i+', 0, -1)'
    ]).flat().map(code=>({code,event:code.startsWith('do')?'read':'write',thread:2}));
    const callback={event:'callback',thread:1,seq:16,code:'-- callback1 defined',callback_id:1,params:1,vararg:false};
    const link={event:'call',thread:1,seq:17,code:'signal:Connect(callback1)',action:'Connect',connection:3,callback_id:1};
    const trial={event:'RenderStepped',signal:2,name:'runService',label:'frame',rows:[],status:'return',
      callbacks:[{callback_id:1,connection:3,thread:2,status:'returned',rows:listener}]};
    const menu={event:'ui_choices',seq:18,code:'-- input',ui_paths:[trial]};
    const animated=cleanRows([...parts,callback,link,menu]);
    assert.match(animated,/5 observed instances/);
    assert.match(animated,/local item = observedInstances0\[index\]/);
    assert.match(animated,/observed frame positions/);
    assert.doesNotMatch(animated,/\bitem4\b/);
    const nilCalls=capture('pcall(function(...) (...)[...]=nil end);pcall(function(...) return (...)() end)').filter(r=>r.event==='protected_error');
    assert.match(cleanRows(nilCalls),/\(nil\)\[nil\] = nil/);
    assert.match(cleanRows(nilCalls),/pcall\(function\(\.\.\.\)\n    \(\.\.\.\)\(\)/);
  }
  const attempts=capture('pcall(function() Missing("one") end);pcall(function() Missing("two") end)')
    .filter(r=>r.event==='protected_error');
  assert.equal(attempts.length,2);
  assert.match(cleanRows(attempts),/pcall\(function\(\)\n    Missing\("one"\)\nend\) -- failed[\s\S]*Missing\("two"\)/);
  assert(!cleanRows(attempts).includes('× 2'));
  assert(!cleanRows([{...attempts[0],protected_by:undefined}]).includes('pcall(function'));
  assert(!cleanRows([{...attempts[0],failed_call:'Bad() end) print(1)'}]).includes('pcall(function'));
  assert(readableTrace(attempts,new WeakMap(),attempts,false,true)[0].text.includes('protected error:'));
  const direct=capture('pcall(nil, "direct", 1)').filter(r=>r.event==='protected_error');
  assert.equal(cleanRows(direct),'pcall(nil, "direct", 1) -- failed');
  const tableCall=capture('local handlers={} pcall(function() handlers.missing(1) end)').filter(r=>r.event==='protected_error');
  assert.match(cleanRows(tableCall),/\.missing\(1\)/);
  assert.equal(capture(cleanRows(attempts)).filter(r=>r.event==='protected_error').length,2);
  const lookup=capture('pcall(function() local t={} t[0]=First t[0]=Last t[0]("sample") end)')
    .filter(r=>r.event==='protected_error');
  assert.match(cleanRows(lookup),/Last\("sample"\)/);
  const rawLookup=readableTrace(lookup,new WeakMap(),lookup,false,true)[0].text;
  assert.match(rawLookup,/First @\d+ → Last @\d+/);
  const fields=capture('pcall(function() local api={} local slot={} slot[0]=api.First slot[0]=api.Last slot[0]("missing") end)')
    .filter(r=>r.event==='protected_error');
  assert.match(cleanRows(fields),/slotValue = missingFields\.First[\s\S]*slotValue = missingFields\.Last[\s\S]*local Last = slotValue\n    Last\("missing"\)/);
  assert.equal(capture(cleanRows(fields)).filter(r=>r.event==='protected_error').length,1);
  const badLookup={...lookup[0],nil_origins:[{key:'bad()',global:true,read:1,write:2}]};
  assert(!cleanRows([badLookup]).includes('bad()'));
  const fullNested=capture('pcall(function() local ok,msg=pcall(function() NoFn(1) end) if not ok then error(msg,0) end end)');
  const nestedErrors=fullNested.filter(r=>r.event==='protected_error');
  const nestedText=rows=>readableTrace(rows,new WeakMap(),fullNested.filter(r=>r.event==='condition').concat(rows)).map(b=>b.text).join('\n');
  assert.match(nestedText(nestedErrors),/^pcall\(function\(\)\n    pcall\(function\(\)\n        NoFn\(1\)\n    end\) -- failed\n    error\(/);
  const outer=nestedErrors[1];
  for(const patch of [{thread:99},{seq:99},{frames:[]},{frames:outer.frames.map((r,i)=>i===2?{...r,pc:888}:r)}]){
    assert(!nestedText([nestedErrors[0],{...outer,...patch}]).includes('\n    pcall('));
  }
  const badCall='Missing("a"); print(1)';
  assert(!cleanRows([{...attempts[0],failed_call:badCall,code:'-- protected error: "bad" | attempted '+badCall}]).includes('pcall(function'));
  const series=[1,2,3,4].map(n=>({event:'output',seq:n,thread:1,line:2,stack_id:7,
    frames:[{proto:10}],frame_calls:[0,11],code:'print('+n+')'}));
  assert.match(cleanRows(series),/local function observedFn10_11\(\)[\s\S]*for i = 1, 4 do/);
  assert.equal(readableTrace(series,new WeakMap(),series,false,true).length,4);
  for(const change of [{thread:2},{seq:99},{stack_id:2},{frame_calls:[0,44]},{code:'print(7)'}]){
    assert(!cleanRows(series.map((r,i)=>i===1?{...r,...change}:r)).includes('for i'));
  }
  const pairs=series.map((r,i)=>({...r,code:'print('+(i+1)+', "'+'hell'[i]+'")'}));
  assert.match(cleanRows(pairs),/ipairs\(\{"h", "e", "l", "l"\}\)/);
  const grid=[3,1,-1].flatMap(x=>[0,3,6].map(y=>'print('+x+', '+y+')'))
    .map((code,k)=>({...series[0],seq:k+1,code}));
  assert.match(cleanRows(grid),/for i = 3, -1, -2 do[\s\S]*for j = 0, 6, 3 do/);
  for(const bad of [grid.slice(1),grid.slice(0,-1),grid.map((r,k)=>k===4?{...r,code:'print(1, 7)'}:r)])
    assert(!cleanRows(bad).includes('for j'));
  // Round-trip only generated test fixtures through the native interpreter.
  for(const group of [series,pairs,grid]){
    const effects=capture(cleanRows(group)).filter(r=>r.event==='output').map(r=>r.code);
    assert.deepEqual(effects,group.map(r=>r.code));
  }
  const guard={step:2,left:0,right:1,lhs:'7',rhs:'8',op:' == ',result:false};
  const guarded={...series[0],recent_branch:{proto:10,pc:3,guard}};
  assert.match(cleanRows([guarded]),/if not \(r0 == r1\) then/);
  guard.rhs='7';
  assert.equal(cleanRows([guarded]),'print(1)');
  guard.rhs='untrusted()';
  assert.equal(cleanRows([guarded]),'print(1)');
  const callback={callback_id:2,thread:5,connection:1,status:'returned',
    rows:[{event:'output',thread:5,code:'print(120)'}]};
  const offer={event:'ui_choices',code:'',ui_paths:[{event:'Idled',label:'idle',name:'player',status:'return',
    rows:[{event:'output',thread:3,code:'print("background")'}],callbacks:[callback]}]};
  assert.match(cleanRows([offer]),/local function callback2\(\.\.\.\)[\s\S]*print\(120\)/);
  assert(!cleanRows([offer]).includes('background'));
  assert(readableTrace([offer],new WeakMap(),[offer],false,true)[0].text.includes('background'));
  const decl={event:'callback',thread:1,seq:1,callback_id:2,code:'-- callback2 defined',params:1,vararg:false};
  const conn={event:'call',thread:1,seq:2,callback_id:2,connection:1,action:'Connect',code:'idled:Connect(callback2)'};
  const linked=[decl,conn,offer];
  assert.match(cleanRows(linked),/local function callback2\(arg1\)[\s\S]*print\(120\)\nend\nidled:Connect\(callback2\)/);
  assert(!cleanRows(linked).includes('simulatedInput'));
  assert(cleanRows([decl,{...conn,connection:3},offer]).includes('simulatedInput'));
  assert(cleanRows([decl,conn,conn,offer]).includes('simulatedInput'));
  assert(cleanRows([decl,conn,{...offer,ui_paths:[...offer.ui_paths,...offer.ui_paths]}]).includes('simulatedInput'));
  callback.clipped=true;
  assert(cleanRows(linked).includes('simulatedInput'));
  delete callback.clipped;
  callback.rows=grid.map(r=>({...r,thread:5}));
  assert.match(cleanRows(linked),/local function callback2\(arg1\)[\s\S]*for j = 0, 6, 3 do/);
  callback.rows=series.map((r,k)=>({...r,thread:5,frame_calls:undefined,listener_root:true,
    recent_branch:k?{proto:0,pc:8,destination:4,outcome:'jump'}:
      {proto:0,pc:3,destination:4,outcome:'fallthrough',
       guard:{step:14,result:true,left:2,right:0,op:' <= ',lhs:'1',rhs:'4'}}}));
  assert.match(cleanRows(linked),/if r2 <= r0 then\n +for i = 1, 4 do/);
  assert(!cleanRows(callback.rows).includes('for i'));
  callback.rows[1].listener_root=false;
  assert(!cleanRows(linked).includes('for i'));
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
