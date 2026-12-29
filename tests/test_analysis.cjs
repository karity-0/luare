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
