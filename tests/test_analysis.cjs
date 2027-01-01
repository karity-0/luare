const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {inspect,compare,validate}=vm.runInNewContext(['trace_ir','vm_flow','execution','analysis'].map(
  name=>fs.readFileSync('ui/'+name+'.js','utf8')).join('\n')+'\n;Analysis');
const hash='1'.repeat(64);
const ctx={source:{hash,lines:5,version:1},session:'s',statements:[
  {id:'a',line:1,kind:'if',text:'if n then',block:'A'},
  {id:'b',line:2,kind:'stmt',text:'print(n)',block:'B'},
  {id:'c',line:3,kind:'if',text:'if n then',block:'C'},
  {id:'d',line:3,kind:'if',text:'if n then',block:'D'}
],edges:[{from:'a',to:'b',label:'true'}]};
const start={event:'start',source_sha256:hash,seq:1,runtime:'luau',run_id:'x'};
{
  const waiting={event:'suspended',thread:1,seq:4,failure_diagnosis:{category:'waiting',chain:[]}};
  const rows=[start,{event:'task_pending',seq:2,task_thread:2,code:'other'},
    {event:'task_pending',seq:3,task_thread:1,code:'CharacterAdded'},waiting];
  assert.equal(inspect(rows,ctx).diagnosis.summary[0],'CharacterAdded');
  waiting.reason='event budget';
  assert.match(inspect(rows,ctx).diagnosis.summary[0],/Event budget/);
  const retry={status:'error',reason:'nil call'};
  const end={event:'limit',seq:2,failure_diagnosis:{category:'budget',chain:[]}};
  assert.match(inspect([{...start,compact_retry:retry},end],ctx).diagnosis.summary[0],/nil call/);
}
{
  const row={event:'error',seq:2,thread:1,line:2,observed_steps:7,
    frames:[{proto:1,pc:9,line:2}],code:'invalid argument',
    failure_diagnosis:{category:'argument',producer:1,evidence:'matched replay',chain:[
      {id:2,step:7,line:2,proto:1,pc:9,kind:'call',op:'table.create',args:['-2'],refs:[1]},
      {id:1,step:6,line:1,proto:1,pc:8,kind:'calc',op:'-',args:['1','3'],refs:[0,0],value:'-2',local:'size',register:3}
    ]}};
  const explain=()=>inspect([start,row],ctx).diagnosis;
  assert.match(explain().summary[1],/size r3.*1 - 3 → -2/);
  assert.match(explain().lines[0],/table.create\(-2 #1\)/);
  row.failure_diagnosis.chain[0].refs=[2];
  assert.equal(explain(),null);
}
{
  const text='--'+'한'.repeat(3000)+'\r\nreturn 1';
  const header={...start,runtime:'lua53',legacy53:true,retain_chunks:true};
  const row={event:'source_load',seq:2,compiled:true,operation:'loadstring',source_bytes:Buffer.byteLength(text),chunk_source:text};
  const chunks=(change,options)=>inspect([{...header,...options},{...row,...change},{event:'return',seq:3}]).loadedPrograms;
  assert.equal(chunks()[0].recover().text,text);
  assert.equal(chunks({chunk_source:'',source_bytes:0})[0].recover().text,'');
  assert.equal(chunks({}, {retain_chunks:false}).length,0);
  assert.equal(chunks({}, {legacy53:false}).length,0);
  assert.equal(chunks({compiled:false}).length,0);
  assert.equal(chunks({chunk_source:text.slice(1)}).length,0);
  assert.equal(chunks({chunk_source:undefined,preview:text.slice(0,200),preview_bytes:200}).length,0);
}
const cond={event:'condition',seq:2,proto:1,pc:3,line:1,destination:4,fallthrough:4,target:8,result:true,jump_when_true:false};
const summary={event:'branch_summary',seq:3,proto:1,pc:3,line:1,target:8,fallthrough:4,passes:2,jumps:1,unknown:1,pass_line:2};
const end={event:'return',seq:4};
const a=[start,cond,summary,end];
const baseProfile={PlaceId:0}, trialProfile={PlaceId:920587237};
const observed={predicate:"game.PlaceId == 920587237",result:false};
const runs=inspect([{...start,profile:baseProfile},cond,summary,{...end,exploration:{
  primary:{profile:baseProfile,conditions:[observed]},
  attempts:[{profile:trialProfile,conditions:[{...observed,result:true}],retained:true}],
  added:[{trial:1,observations:{outputs:['print("inside")']}}]}}],ctx);
assert.equal(runs.settings.profile.PlaceId,0);
assert.equal(runs.conditions[0].result,false);
assert.equal(runs.related[0].profile.PlaceId,920587237);
assert.equal(runs.related[0].conditions[0].result,true);
assert.equal(runs.related[0].observations.outputs[0],'print("inside")');
assert.equal(runs.outputs.length,0);
const result=inspect(a,ctx);
assert.equal(result.sites[0].total,4);
assert.equal(result.sites[0].omitted,3);
assert.equal(result.order.length,1);
assert.equal(result.order[0].label,'<1-T>');
assert.equal(result.blocks.A.visited,true);
assert.equal(result.blocks.C.visited,false);
assert.equal(result.partial,true);
assert.equal(result.stages.behavior,'not tested');
// A dense line must resolve by compiler operands, not by the sampled value.
const packed={...ctx,functions:[],statements:Array.from({length:90},(_,i)=>({
  id:'g'+i,block:'g'+i,kind:'if',function:'main',line:1,text:'if n < '+i+' then',
  bytes:[i*20,i*20+14],conditions:[{bytes:[i*20+3,i*20+9],family:'condition'}]
}))};
const packedIR={version:1,root:0,functions:[{id:0,params:0,vararg:false,locals:[],up:[],ops:[
  [0,1,1,1,'LOADK',1,0,0,0,0,37,1],[1,3,1,1,'JUMPIFNOTLT',0,0,0,2,1,null,1],
  [3,4,1,1,'RETURN',0,1,0,0,0,null,1],[4,5,1,1,'RETURN',0,1,0,0,0,null,1]]}]};
const packedRows=[start,{...cond,pc:1,proto:0,fallthrough:3,target:4,destination:3},
  {...end,seq:3,trace_ir:packedIR}];
assert.equal(inspect(packedRows,packed).sites[0].sid,'g37');
const guarded=JSON.parse(JSON.stringify(packed));
guarded.statements[37]={...guarded.statements[37],text:'if(n<37)then',bytes:[740,752],
  conditions:[{bytes:[742,748],family:'condition'},{bytes:[743,747],family:'condition'}]};
assert.equal(inspect(packedRows,guarded).sites[0].method,'AST comparison');
guarded.statements[36]={...guarded.statements[37],id:'other'};
assert.equal(inspect(packedRows,guarded).sites[0].sid,null);
const failed=inspect([start,{event:'error',code:'-- error',nil_reads:['[getgenv]','[getgenv]'],
  recent_ops:[{callee_type:'nil',proto:2,pc:9}]}],ctx);
assert.deepEqual([...failed.failure.missing],['[getgenv]']);
assert.equal(failed.failure.callee.pc,9);
assert.equal(failed.render,null);
const blockedHTTP={seq:2,event:'blocked',http_url:'https://example.invalid/private',code:'-- blocked'};
const networkError={seq:3,event:'error',code:'-- error: "Network access is disabled"'};
assert.equal(inspect([start,blockedHTTP,networkError],ctx).failure.offline,true);
assert.equal(inspect([start,{...networkError,seq:2}],ctx).failure,null);
const tableError={event:'error',code:'-- error: "input:1: attempt to call a table value"',
  used_approximation:true,recent_ops:[{callee_type:'table',proto:2,pc:9,table_metatable:false}]};
const details=inspect([start,blockedHTTP,tableError],ctx).failure;
assert.equal(details.tableCall,true);
assert.equal(details.approximate,true);
assert.equal(details.offline,false);
assert(!JSON.stringify(details).includes('private'));
delete tableError.recent_ops[0].table_metatable;
assert.equal(inspect([start,tableError],ctx).failure.tableCall,false);
const site={operation:'call',operand:'plain_table',register:0,proto:393,pc:100,
  definition:'call_result',definition_pc:98};
const compactFailure={event:'error',code:tableError.code,failure_site:site};
const stopped=inspect([start,compactFailure],ctx).failure;
assert.deepEqual({...stopped.site},site);
assert.equal(stopped.tableCall,true);
const failureSite=patch=>inspect([start,{...compactFailure,failure_site:{...site,...patch}}],ctx).failure.site;
assert.equal(failureSite({table_entries:5,function_entries:3}).function_entries,3);
assert.equal(failureSite({table_entries:2,function_entries:3}).table_entries,undefined);
assert.equal(failureSite({definition:'lookup',lookup_receiver:'environment'}).lookup_receiver,'environment');
assert.equal(failureSite({definition:'lookup',lookup_receiver:'other'}).lookup_receiver,undefined);
assert.equal(failureSite({lookup_receiver:'environment'}).lookup_receiver,undefined);
const lookup={operand:'nil',operation:'index',definition:'lookup',lookup_receiver:'plain_table',
  table_entries:4,function_entries:1,string_keys:2,number_keys:1,lookup_key:'string'};
assert.equal(failureSite(lookup).lookup_key,'string');
assert.equal(failureSite(lookup).number_keys,1);
assert.equal(failureSite({...lookup,number_keys:3}).string_keys,undefined);
assert.equal(failureSite({...lookup,lookup_receiver:'metatable'}).table_entries,undefined);
assert.equal(failureSite({...lookup,lookup_key:'private'}).lookup_key,undefined);
const returnSite={proto:392,pc:11,count:1};
assert.deepEqual({...failureSite({returned_by:{...returnSite,secret:'private'}}).returned_by},returnSite);
assert.equal(failureSite({...lookup,returned_by:returnSite}).returned_by,undefined);
assert.equal(failureSite({definition:'move',returned_by:{...returnSite,copies:2}}).returned_by.copies,2);
assert.equal(failureSite({definition:'move',returned_by:returnSite}).returned_by,undefined);
assert.equal(failureSite({returned_by:{...returnSite,copies:2}}).returned_by,undefined);
assert.equal(failureSite({definition:'move',returned_by:{...returnSite,copies:16}}).returned_by,undefined);
for(const invalid of [{proto:-1},{pc:262144},{count:0},{count:'1'}])
  assert.equal(failureSite({returned_by:{...returnSite,...invalid}}).returned_by,undefined);
for(const invalid of [{register:255},{pc:-1},{operand:'unknown'},{operation:'index'}]){
  assert.equal(inspect([start,{...compactFailure,failure_site:{...site,...invalid}}],ctx).failure,null);
}
for(const invalid of [{definition_pc:100},{definition:'untrusted'}])
  assert.equal(inspect([start,{...compactFailure,failure_site:{...site,...invalid}}],ctx).failure.site.definition,undefined);
assert.equal(inspect([{...start,runtime:'lua53'},compactFailure],ctx).failure,null);
const miss53={event:'nil_read',code:'-- nil read: _G.getfenv'};
const fail53=[{...start,runtime:'lua53'},miss53,miss53,
  {...miss53,event:'output',code:'-- nil read: _G.fake'},
  {...miss53,code:'-- nil read: _G.private.path'},
  {...miss53,code:'-- nil read: math.'+'x'.repeat(65)},
  {...miss53,code:'-- nil read: debug.setmetatable'},{event:'error'}];
assert.deepEqual([...inspect(fail53,ctx).failure.missing],['_G.getfenv','debug.setmetatable']);
assert.equal(inspect([start,miss53,{event:'error'}],ctx).failure,null);
assert.equal(inspect([{...start,runtime:'lua53'},miss53,{event:'return'}],ctx).failure,null);
const truthEvents=[{...start,runtime:'lua53'},cond,summary,end];
const truth=inspect(truthEvents,ctx).sites[0].truth;
assert.equal(truth.yes,2);
assert.equal(truth.no,1);
assert.equal(inspect([truthEvents[0],{...cond,destination:8},summary,end],ctx).sites[0].truth,undefined);
packed.statements[15].text='if n < 37 then';
assert.equal(inspect(packedRows,packed).sites[0].sid,null);
const recorded=code=>inspect([start,{seq:2,event:'output',code,line:1},{...end,seq:3}],ctx);
assert.equal(recorded('print("done", nil)').observedResult.lines[0].text,'print("done", nil)');
assert.equal(recorded('print("done")').render,null);
assert.equal(recorded('print("a");run()').observedResult,null);
assert.equal(recorded('warn(fn())').observedResult,null);
assert.equal(recorded('print(false)').observedResult.result,null);
const change=(row,values)=>a.map(x=>x===row?{...x,...values}:x);
for(const [events,reason] of [
  [change(start,{source_sha256:'2'.repeat(64)}),'source mismatch'],
  [change(cond,{line:100}),'invalid line'],
  [change(cond,{run_id:'other'}),'run mismatch'],
  [change(cond,{seq:1}),'duplicate event'],
  [change(cond,{destination:8}),'branch conflict'],
  [change(summary,{passes:0}),'count conflict'],
  [[start,summary,end],'missing event'],
  [[start,cond],'interrupted'],
]){
  const view=inspect(events,ctx);
  assert.ok(view.diagnostics.some(d=>d.kind===reason),reason);
  assert.equal(view.partial,true);
}
assert.equal(inspect(change(start,{source_sha256:'2'.repeat(64)}),ctx).sites[0].sid,null);
assert.equal(inspect([start,{...cond,line:3},{...cond,line:3,pc:6,seq:3},end],ctx).sites[1].sid,null);
const b=[{...start,run_id:'y'}, {...cond,result:false,destination:8},summary,end];
assert.ok(compare([a,b],ctx).runs[1].changes.includes('order'));
assert.equal(compare([a,a],ctx).compatible,false);
const otherProfile=compare([a,[{...b[0],profile:{executor:'executor'}},...b.slice(1)]],ctx);
assert.equal(otherProfile.compatible,false);
assert.ok(otherProfile.runs[1].changes.includes('guest profile'));
{
  const run=(id,pc,code,extra={})=>[{...start,run_id:id,...extra},
    {seq:2,event:'error',code,frames:[{proto:0,pc}]}];
  const ref=run('a',1,'missing key');
  const diff=compare([ref,run('b',2,'missing key'),run('c',1,'different')],ctx);
  assert.equal(diff.consistent,false);
  assert.ok(diff.runs[1].changes.includes('failure location'));
  assert.ok(diff.runs[2].changes.includes('terminal result'));
  for(const extra of [{profile:{UserId:3}},{studio_restricted_globals:true},{replay_frame_hz:30}])
    assert.equal(compare([ref,run('b',1,'missing key',extra)],ctx).compatible,false);
}
assert.equal(compare([a,[{...b[0],strict_services:true},...b.slice(1)]],ctx).compatible,false);
const lua53Run=(id,settings)=>[{...start,run_id:id,runtime:'lua53',...settings},...a.slice(1)];
const legacy=lua53Run('legacy',{legacy53:true,table_seed:0});
const legacyDiff=compare([lua53Run('plain',{}),legacy],ctx);
assert.equal(legacyDiff.compatible,false);
assert.ok(legacyDiff.runs[1].changes.includes('guest profile'));
assert.equal(legacyDiff.runs[1].settings.tableSeed,0);
assert.ok(compare([legacy,lua53Run('other',{legacy53:true,table_seed:9})],ctx).runs[1].changes.includes('table seed'));
const otherClock=compare([a,[{...b[0],replay_tick_us:1000},...b.slice(1)]],ctx);
assert.equal(otherClock.compatible,false);
assert.ok(otherClock.runs[1].changes.includes('replay clock'));
assert.equal(compare([a,change(start,{runtime:'lua53'})],ctx).compatible,false);
const ir=ops=>({version:1,root:1,functions:[{id:1,vararg:false,locals:[],up:[],params:0,ops}]});
const ret=[0,1,1,1,'RETURN',0,1,0,1,0,null,1];
assert.doesNotThrow(()=>validate(ir([ret]),ctx));
for(const [i,v] of [[0,7],[4,'nonsense'],[5,256],[6,'1'],[11,10]]){
  const op=ret.slice();op[i]=v;
  assert.throws(()=>validate(ir([op]),ctx));
}
for(const op of ['JUMP','CLOSURE']){
  assert.throws(()=>validate(ir([[0,1,1,1,op,0,1,0,999,0,null,1]]),ctx));
}
const bad=ir([[0,1,1,1,'MOVE',1,2,0,0,0,null,1]]);
const raw=[start,{...end,seq:2,trace_ir:bad,vm_ir:{version:1,nodes:[[1,2,3,4,'fetch',0,0,0,5,0,0,0]]}}];
const fail=inspect(raw,ctx);
assert.equal(fail.stages.render,'failed');
assert.equal(fail.stages.vm,'invalid');
assert.equal(fail.stages.ir,'invalid');
assert.equal(raw[1].trace_ir,bad);
const modeled=inspect([start,{event:'blocked',seq:2,line:1,code:'-- blocked'},
  {event:'read',seq:3,line:1,code:'local n = api.Value -- modeled: nil'},end],ctx);
assert.ok(modeled.evidence.some(e=>e.type==='MODELED'));
assert.ok(modeled.partial);
const {modelDifferences}=vm.runInNewContext(fs.readFileSync('ui/analysis.js','utf8')+'\n;Analysis');
const oracle=[{event:'read',result_type:'number',scalar_result:'4'},{event:'call',callback:'A'},{event:'return'}];
const changed=[{event:'read',result_type:'nil',scalar_result:'nil'},{event:'call',callback:'B'},{event:'yield'}];
assert.equal(modelDifferences(oracle,oracle).length,0);
assert.equal(modelDifferences(oracle,changed).map(d=>d.kind).join('/'),'state/type/callback/event order');
const linked=inspect([start,{event:'read',seq:2,scalar_result:'nil',line:1,code:'local a = obj.X'},
  {...cond,seq:3,inputs:[2]},end],ctx);
assert.ok(linked.diagnostics.some(d=>d.kind==='modeled nil'));
assert.ok(linked.sites[0].evidence.includes('MODELED'));
const win=inspect([start,{...end,seq:2,branch_window:[{}],vm_ir:{version:1,nodes:[],activity_windows:[{version:1,nodes:[]}]}}],ctx);
assert.equal(win.windows.activity,1);
assert.equal(win.order.length,0);
assert.equal(win.partial,true);
assert.equal(inspect([{...start,effects_only:true},{...end,seq:2}],ctx).partial,true);
assert.equal(inspect([start,{...end,seq:2,detail_trace:{version:1,steps:1,covered:1,ops:[[]]}}],ctx).partial,true);
const over=ir(Array(8193).fill(ret));
assert.throws(()=>validate(over,ctx));
const invalid=inspect([start,{...end,seq:2,trace_ir:{...ir([ret]),run_id:'y'}}],ctx);
assert.equal(invalid.stages.ir,'invalid');
console.log('Analysis invariants passed');
