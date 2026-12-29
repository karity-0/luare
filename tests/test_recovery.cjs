// Synthetic instructions only. Integration replays run under the isolated worker.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const js=['trace_ir','execution','vm_flow','analysis'].map(f=>fs.readFileSync(path.resolve(__dirname,'../ui',f+'.js'),'utf8')).join('\n');
const {liftTraceIR,renderTraceIR,optimizeTraceIR,joinTracePlan,traceDefinitions,Analysis}=
  vm.runInNewContext(js+'\n;({liftTraceIR,renderTraceIR,optimizeTraceIR,joinTracePlan,traceDefinitions,Analysis})');
const rows=[{event:'start'},{event:'return'}];
const op=(pc,name,a,b=0,c=0,k=null,d=0)=>[pc,pc+1,1,1,name,a,b,c,d,0,k,1];
function make(ops,locals=[]){
  return {version:1,root:0,functions:[{id:0,params:0,vararg:false,up:[],ops,locals}]};
}
const show=ir=>renderTraceIR(ir,rows).map(b=>b.text).join('\n');
const varargTable=make([[0,1,0,-1],op(1,'GETVARARGS',0,2),op(2,'GETTABLEN',1,0,0),op(3,'RETURN',1,2)]);
varargTable.functions[0].vararg=true;
assert.equal(show(liftTraceIR(varargTable)),'return (...)[1]');
const raw=make([op(0,'LOADK',0,0,0,7),op(1,'LOADK',1,0,0,9),
  op(2,'MOVE',2,1),op(3,'MOVE',1,0),op(4,'MOVE',0,2),op(5,'RETURN',0,3)],
  [[0,2,6,'a'],[1,2,6,'b']]);
assert.match(show(liftTraceIR(raw)),/a, b = b, a/);
const graph=traceDefinitions(raw);
assert.deepEqual(Array.from(graph.nodes[5].inputs,x=>x.from),[4,3]);
assert.equal(graph.nodes[2].inputs[0].from,1);
// A join carries both definitions and retains identity up to the return.
const fork=make([op(0,'GETVARARGS',0,2),op(1,'JUMPIFNOT',0,0,0,null,2),
  op(2,'LOADK',1,0,0,3),op(3,'JUMP',0,0,0,null,1),op(4,'LOADNIL',1),
  op(5,'RETURN',1,2)],[[0,1,6,'x'],[1,5,6,'answer']]);
const branchDefs=traceDefinitions(fork);
assert.deepEqual([...branchDefs.merges[0].sources].sort(),[2,4]);
assert.ok(branchDefs.slices[0].dependencies.includes(2)&&branchDefs.slices[0].dependencies.includes(4));
assert.match(show(liftTraceIR(fork)),/local answer = if x then 3 else nil\nreturn answer/);
const carried=traceDefinitions(make([op(0,'LOADN',0),op(1,'ADDK',0,0,0,1),
  op(2,'JUMPIF',0,0,0,null,-2),op(3,'RETURN',0,2)]));
assert.ok(carried.merges.some(m=>m.loop&&m.sources.length===2));
const one=make([op(0,'LOADK',0,0,0,3),op(1,'RETURN',0,2)]);
function observed(args){
  return Analysis.inspect([rows[0],{...rows[1],trace_ir:one,detail_trace:{version:1,steps:2,covered:2,
    ops:[[2,1,1,1,0,1,1,'return','',args,0,null,-1,0,0]]}}]);
}
assert.equal(observed(['3']).checks.checked,1);
for(const args of [[],['3','nil'],['4']]){
  const conflict=observed(args);
  assert.equal(conflict.stages.render,'conflicting');
  assert.equal(conflict.mapped[0].type,'CONFLICTING');
  assert.ok(conflict.diagnostics.some(d=>d.type==='CONFLICTING'));
}
const incomplete=make([op(0,'LOADK',0,0,0,7),op(1,'ADD',1,0,7),op(2,'RETURN',1,2)],
  [[0,1,3,'initial']]);
const preview=Analysis.inspect([rows[0],{...rows[1],trace_ir:incomplete}]);
assert.equal(preview.render,null);
assert.equal(preview.stages.render,'partial');
assert.equal(preview.parts.pieces[0].text,'local initial = 7');
assert.equal(preview.parts.failures[0].pc,1);
assert.ok(preview.definitions.unresolved.length);
const alt=structuredClone(raw);
for(const x of alt.functions[0].ops)x[2]=0;
assert.ok(joinTracePlan(raw,alt));
const other=structuredClone(alt);
other.functions[0].locals[0][3]='z';
assert.equal(joinTracePlan(raw,other),null);
alt.functions[0].ops[0][10]=0;
assert.equal(joinTracePlan(raw,alt),null);
const broken=make([op(0,'LOADK',0,0,0,3),op(1,'MOVE',1,7),op(2,'RETURN',1,2)]);
const failed=Analysis.inspect([rows[0],{event:'return',trace_ir:broken}]);
assert.equal(failed.stages.render,'failed');
assert.equal(failed.definitions.nodes[0].constant,3);
assert.equal(failed.definitions.nodes[1].inputs[0].from,null);
const partial=Analysis.inspect([rows[0],{event:'error',detail_trace:{version:1,steps:1,covered:1,
  ops:[[1,1,1,1,0,9,1,'calc','+',['1','2'],1,['3'],-1,0,0]]}}]);
assert.equal(partial.definitions.operations[0].at,null);
assert.equal(partial.definitions.operations[0].observed[0],'3');
assert.equal(partial.render,null);
const calc=make([op(0,'LOADK',0,0,0,5),op(1,'LOADK',1,0,0,7),op(2,'ADD',2,0,1),op(3,'RETURN',2,2)]);
const expr=liftTraceIR(calc);
assert.equal(show(expr),'return 5 + 7');
assert.equal(show(optimizeTraceIR(expr)),'return 12');
assert.equal(show(optimizeTraceIR(expr,{fold:false})),'return 5 + 7');
assert.equal(show(expr),'return 5 + 7');
for(const [operator,a,b] of [['DIV',1,0],['MUL',0,-2],['ADD',1,Number.MAX_SAFE_INTEGER],['ADD','"s"',2]]){
  const g=make([op(0,'LOADK',0,0,0,a),op(1,'LOADK',1,0,0,b),op(2,operator,2,0,1),op(3,'RETURN',2,2)]);
  const input=liftTraceIR(g);
  assert.equal(show(optimizeTraceIR(input)),show(input));
}
const mutable=make([op(0,'NEWTABLE',0),op(1,'MOVE',1,0),op(2,'LOADK',2,0,0,8),
  op(3,'SETTABLEKS',2,1,0,'"v"'),op(4,'GETTABLEKS',3,0,0,'"v"'),op(5,'RETURN',3,2)],
  [[0,1,6,'a'],[1,2,6,'b']]);
assert.equal(traceDefinitions(mutable).nodes[4].priorWrite,3);
const mutation=liftTraceIR(mutable);
assert.equal(show(optimizeTraceIR(mutation)),show(mutation));
mutable.functions[0].ops[1]=op(1,'NEWTABLE',1);
assert.equal(traceDefinitions(mutable).nodes[4].priorWrite,undefined);
// Page gaps fence both register versions and branches. A later retry is
// never a source of definitions for the selected run.
const pages={version:1,root:501,partial:true,evictions:3,omitted:1,pages:[
  {proto:501,base:0,words:134,params:0,vararg:false,ops:[op(0,'LOADK',0,0,0,7),op(1,'JUMPIF',0,0,0,null,70)]},
  {proto:501,base:128,words:134,params:0,vararg:false,ops:[op(128,'MOVE',1,0),
    [129,130,0,-1,'LOADK',2,0,0,0,0,null,1],op(130,'MOVE',3,2),op(131,'RETURN',1,2)]},
  {proto:499,base:0,words:3,params:1,vararg:false,ops:[op(0,'LOADK',1,0,0,4),op(1,'MUL',2,0,1),op(2,'RETURN',2,2)]}
]};
const inspectPages=(w,key='ir_windows')=>Analysis.inspect([rows[0],{event:'limit',[key]:w}]);
const win=inspectPages(pages);
assert.equal(win.stages.ir,'windowed');
assert.equal(win.segments.edges[0].retained,false);
assert.equal(win.segments.observed,8);
assert.match(win.segments.procedures[0].text,/return arg1 \* 4/);
assert.equal(win.definitions.nodes.find(n=>n.pc===128).inputs[0].from,null);
assert.equal(win.definitions.nodes.find(n=>n.pc===129).origin,'static');
assert.equal(win.definitions.nodes.find(n=>n.pc===129).missingLiteral,true);
const exploration={attempts:[{retained:true}],added:[{trial:1,ir_windows:pages}]};
const companion=Analysis.inspect([rows[0],{event:'return',exploration}]);
assert.equal(companion.related[0].partialIR.observed,8);
assert.ok(!companion.segments&&!companion.definitions);
const retry=inspectPages(pages,'prior_windows');
assert.ok(retry.segments.prior&&retry.segments.definitions.nodes.length);
assert.ok(!retry.definitions);
for(const change of [w=>w.pages.push(w.pages[0]),w=>w.pages[0].ops[0][1]=9,
                     w=>w.pages[1].ops[0][0]=0,w=>w.pages[1].ops[1][3]=0]){
  const w=structuredClone(pages);change(w);
  assert.equal(inspectPages(w).stages.ir,'invalid');
}
// Independent archive fixture. Split literals into valid packets and
// exercise auxiliary words and seeks past the first checkpoint.
const base64=bytes=>Buffer.from(bytes).toString('base64').replace(/=+$/,'');
function literalBlocks(bytes){
  const out=[];
  for(let i=0;i<bytes.length;i+=128){
    const piece=bytes.slice(i,i+128);
    out.push(piece.length-1,...piece);
  }
  return base64(out);
}
const blob=[0,0x84,2,0,0,4,1,0,0,0,0,1,4,4,65,0,66];
for(let i=0;i<257;i++)blob.push(2,0,1,0,0);
blob.push(0,1,1,0,0,0,0,0,0, 0,2,1,2,0);
const counts=[0x82,2,4,3,1,0,1,1,9];
const archive={version:1,functions:1,root:0,sites:259,words:260,
  ops:[['LOADK',1],['GETGLOBAL',2],['RETURN',1]],bytes:blob.length,coverageBytes:counts.length,
  code:literalBlocks(blob),visits:literalBlocks(counts)};
const indexed=Analysis.inspect([rows[0],{event:'return',ir_index:archive}]);
assert.equal(indexed.stages.ir,'indexed');
assert.equal(indexed.indexIR.observed,259);
assert.equal(indexed.indexIR.steps,1033);
assert.deepEqual([...indexed.indexIR.constant(0,0)],[65,0,66]);
const later=indexed.indexIR.block(0,258);
assert.equal(later.previous,0);
assert.equal(later.rows[0].line,257);
assert.equal(later.rows[1].pc,257);
assert.equal(later.rows[2].pc,259);
assert.equal(later.rows[2].before,9);
assert.equal(later.graph.nodes[2].inputs[0].from,1);
assert.throws(()=>indexed.indexIR.page(0,260));
const separate=Analysis.inspect([rows[0],{event:'return',prior_index:archive}]);
assert.ok(separate.indexIR.prior&&!separate.definitions);
const trial=Analysis.inspect([rows[0],{event:'return',ir_index:archive,exploration:{
  attempts:[{retained:true}],added:[{trial:1,index_coverage:{coverageBytes:3,visits:literalBlocks([0x84,2,0])}}]}}]);
assert.equal(trial.related[0].openIndex().observed,0);
assert.equal(trial.indexIR.observed,259);
for(const mutation of [{code:'!'},{visits:base64([128,0,0])},{words:261},{sites:260},{bytes:2**30},
                       {coverageBytes:4,visits:literalBlocks([0x84,2,1,1])}]){
  const invalid=Analysis.inspect([rows[0],{event:'limit',ir_index:{...archive,...mutation},ir_windows:pages}]);
  assert.ok(!invalid.indexIR&&invalid.segments);
}
console.log('Bindings, coverage, partial recovery and optimization guards passed');
