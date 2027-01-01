// Synthetic instructions only. Integration replays run under the isolated worker.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const js=['trace_ir','lua53_ir','execution','vm_flow','analysis'].map(f=>fs.readFileSync(path.resolve(__dirname,'../ui',f+'.js'),'utf8')).join('\n');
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
// An archive can exceed the recursive closure cap with independent leaves.
const previewLeaves=vm.runInNewContext(js+';liftArchive');
const leaves=previewLeaves({
  root:201,ids:()=>Array.from({length:202},(_,i)=>i),
  info:id=>({id,params:0,vararg:false,localCount:0,upCount:0,childCount:id===201?201:0,sites:2,observed:id%2}),
  bindings:()=>({locals:[],up:[]}),
  block:id=>({ops:id===201?[op(0,'?')]:[op(0,'LOADN',0,0,0,null,id),op(1,'RETURN',0,2)]})
},rows);
assert.equal(leaves.partial,true);
assert.equal(leaves.procedures.length,201);
assert.ok(leaves.procedures.some(p=>p.proto===200&&p.complete&&p.text==='return 200'&&!p.observed));
console.log('Bindings, coverage, partial recovery and optimization guards passed');

// Whole-input recovery is independent of observed-only rendering.
const program=vm.runInNewContext(js+';recoverProgram');
const crossed=make([
  op(0,'LOADB',0,1),op(1,'JUMPIFNOT',0,0,0,null,2),
  op(2,'JUMPIF',0,0,0,null,2),op(3,'LOADB',0),op(4,'LOADB',0,1),op(5,'RETURN',0,2)
]);
const recovered=program(crossed);
assert.match(recovered.text,/if r0 then/);
assert.match(recovered.text,/if jump <= 4 then/);
assert.equal(recovered.sites,6);
const loopProgram=make([op(0,'LOADB',0),op(1,'JUMPIFNOT',0,0,0,null,1),
  op(2,'JUMPBACK',0,0,0,null,-2),op(3,'RETURN',0,2)]);
assert.match(program(loopProgram).text,/while r0 do\nend/);
const recur=make([op(0,'CLOSURE',0,0,0,null,1),[1,2,0,-1,'capture',1],op(2,'RETURN',0,2)]);
recur.functions.push({id:1,params:0,vararg:false,locals:[],up:['f'],ops:[
  op(0,'GETUPVAL',0),op(1,'RETURN',0,2)]});
assert.match(program(recur).text,/outer1_1 = r0/);
recur.functions[0].ops[1][5]=257;
assert.match(program(recur).text,/local outer1_1 = r0\n +r0\[1\] = function/);
recur.functions[0].ops[1][5]=513;
assert.throws(()=>program(recur),/capture upvalue/);
// The parent frame, not the child's stack, determines how many
// captured values can become locals without exhausting compiler slots.
const wideCapture=make([op(0,'LOADN',0),op(1,'CLOSURE',1,0,0,null,1),
  ...Array.from({length:8},(_,j)=>[j+2,j+3,0,-1,'capture',j?1:257]),op(10,'RETURN',1,2)]);
wideCapture.functions.push({id:1,params:0,vararg:false,locals:[],up:Array(8).fill(''),
  ops:[op(0,'GETUPVAL',0,7),op(1,'SETUPVAL',0,0),op(2,'RETURN',0,1)]});
wideCapture.functions[0].stack=12;
assert.match(program(wideCapture).text,/outer1_1\[1\] = outer1_8/);
wideCapture.functions[0].stack=188;
assert.match(program(wideCapture).text,/up1\[1\]\[1\] = up1\[8\]/);
const mixed=make([[0,1,0,-1],op(1,'NEWTABLE',0),op(2,'LOADB',1,1),op(3,'SETTABLEKS',1,0,0,'"flag"'),
  op(4,'GETVARARGS',1),op(5,'SETLIST',0,1),op(6,'RETURN',0,2)]);
mixed.functions[0].ops[5][9]=1;
mixed.functions[0].vararg=true;
assert.match(program(mixed).text,/table\.pack\(\.\.\.\)/);
for(const bad of [
  [op(0,'LOADK',0)], [op(0,'LOADK',0,0,0,'"x" .. evil() .. ""')],
  [op(0,'MOVE',0,1)],[op(0,'DUPTABLE',0)],[op(0,'JUMP',0,0,0,null,3)],
  [op(0,'GETGLOBAL',0,0,0,'"r1"')], [op(0,'GETGLOBAL',0,0,0,'"repeat"')],
  [op(0,'LOADB',0),op(1,'JUMPIF',0,0,0,null,1),op(2,'LOADN',1),op(3,'MOVE',0,1)]
])assert.throws(()=>program(make([...bad,op(bad.length,'RETURN',0,2)])));
for(const event of ['limit','error','suspended']){
  const result=Analysis.inspect([{event:'start',runtime:'luau'},{event,static_ir:crossed,trace_ir:crossed}]);
  assert.equal(result.program,null);
}

// A single read in one arm is insufficient if the other arm or a
// subsequent iteration reads the same register.
const liveAcross=make([
  op(0,'GETGLOBAL',0,0,0,'"source"'),op(1,'JUMPIF',0,0,0,null,1),
  op(2,'LOADNIL',0),op(3,'RETURN',0,2)
]);
assert.match(program(liveAcross).text,/r0 = source\nif not \(r0\) then/);
const straight=make([
  op(0,'GETGLOBAL',0,0,0,'"math"'),op(1,'GETTABLEKS',0,0,0,'"abs"'),
  op(2,'LOADN',1,0,0,null,-3),op(3,'CALL',0,2,2),op(4,'RETURN',0,2)
]);
assert.match(program(straight).text,/r0 = math\.abs\(\(-3\)\)/);
assert.equal(program(straight).inlined,3);
const sideEffects=make([
  op(0,'GETGLOBAL',0,0,0,'"read"'),op(1,'GETGLOBAL',1,0,0,'"change"'),
  op(2,'CALL',1,1,1),op(3,'RETURN',0,2)
]);
assert.match(program(sideEffects).text,/r0 = read\nchange\(\)\nreturn r0/);
const twice=make([op(0,'GETGLOBAL',0,0,0,'"source"'),op(1,'ADD',1,0,0),op(2,'RETURN',1,2)]);
assert.match(program(twice).text,/r0 = source\nreturn \(r0 \+ r0\)/);
const choice=make([
  op(0,'GETGLOBAL',0,0,0,'"ready"'),op(1,'JUMPIFNOT',0,0,0,null,2),
  op(2,'LOADN',1,0,0,null,4),op(3,'JUMP',0,0,0,null,1),
  op(4,'LOADN',1,0,0,null,9),op(5,'RETURN',1,2)
]);
assert.match(program(choice).text,/if ready then\n  r1 = 4\nelse\n  r1 = 9\nend\nreturn r1/);
assert.equal(program(choice).guards,0);
const boolResult=make([
  op(0,'GETGLOBAL',0,0,0,'"value"'),op(1,'JUMPIF',0,0,0,null,1),
  op(2,'LOADB',1,0,1),op(3,'LOADB',1,1),op(4,'RETURN',1,2)
]);
assert.match(program(boolResult).text,/r1 = not not \(value\)/);
const nestedExit=make([
  op(0,'GETGLOBAL',0,0,0,'"active"'),op(1,'JUMPIFNOT',0,0,0,null,3),
  op(2,'GETGLOBAL',1,0,0,'"done"'),op(3,'JUMPIF',1,0,0,null,1),
  op(4,'JUMPBACK',0,0,0,null,-5),op(5,'RETURN',0,1)
]);
assert.match(program(nestedExit).text,/while active do\n  if done then break end/);
// A side entry into the false arm cannot be hidden behind a lexical else.
const sideEntry=make([
  op(0,'LOADB',0,1),op(1,'JUMPIFNOT',0,0,0,null,2),
  op(2,'JUMPIF',0,0,0,null,2),op(3,'JUMP',0,0,0,null,2),
  op(4,'LOADN',0,0,0,null,1),op(5,'LOADN',0,0,0,null,2),op(6,'RETURN',0,2)
]);
assert.equal(program(sideEntry).alternatives,0);
assert.match(program(sideEntry).text,/jump = 5/);
console.log('Whole-program expression and branch checks passed');

// Formatting should not change whitespace inside a string, and a replay
// layout must never allocate padding from an unbounded source location.
const located=make([op(0,'GETGLOBAL',0,0,0,'"error"'),op(1,'LOADK',1,0,0,'"a  b"'),
  op(2,'CALL',0,2,1),op(3,'RETURN',0,1)]);
for(const [i,x] of located.functions[0].ops.entries())x[11]=i===3?9:5;
const aligned=program(located);
assert.equal(aligned.replay,'\n\n\n\nerror("a  b")\n\n\n\nreturn');
assert.equal(aligned.shiftedLines,0);
assert.equal(aligned.text,'error("a  b")\nreturn');
located.functions[0].ops[3][11]=3;
assert.equal(program(located).shiftedLines,1);
located.functions[0].ops[3][11]=2**31;
assert.equal(program(located).replay,undefined);

// Static-only results must never appear as normal returns.
const simpleArchive={...archive,code:literalBlocks(blob.map((x,i)=>i===15?67:x))};
// The same worker compiled two independent chunks after the outer program.
// Neither chunk may inherit code or constants from its neighbours.
{
  const code=[0,1,2].flatMap(id=>blob.map((x,i)=>i===0?id:i===4?1:i===15?67+id:x));
  const visits=[...counts,...counts,...counts];
  const all={...archive,functions:3,sites:777,words:780,bytes:code.length,coverageBytes:visits.length,
    code:literalBlocks(code),visits:literalBlocks(visits)};
  const load={event:'source_load',operation:'loadstring',compiled:true,entry_proto:1,prototype_count:1,seq:1};
  const inspect=(events,key='ir_index')=>Analysis.inspect([{event:'start',runtime:'luau'},...events,{event:'limit',[key]:all}]);
  const report=inspect([load,{...load,entry_proto:2,seq:2}]);
  assert.equal(report.staticProgram.functions,1);
  assert.equal(report.loadedPrograms.length,2);
  const [first,second]=report.loadedPrograms.map(item=>item.recover());
  assert.equal(first.functions,1);
  assert.equal(second.sites,259);
  assert.notEqual(first.text,second.text);
  assert.equal(inspect([load],'prior_index').loadedPrograms.length,0);
  assert.equal(inspect([{...load,compiled:false}]).loadedPrograms.length,0);
  assert.equal(inspect([load,load]).loadedPrograms.length,0);
  assert.equal(inspect([{...load,entry_proto:0}]).loadedPrograms.length,0);
  assert.equal(inspect([{...load,entry_proto:3}]).loadedPrograms.length,0);
  const invalid=inspect([{...load,prototype_count:2}]).loadedPrograms[0];
  assert.throws(()=>invalid.recover(),/unlinked/);
  const preview='return "한"\n',n=Buffer.byteLength(preview);
  const recorded={...load,preview,preview_bytes:n,source_bytes:n};
  const fromPreview=change=>inspect([{...recorded,...change}],'prior_index').loadedPrograms;
  assert.equal(fromPreview({})[0].recover().text,preview);
  assert.equal(fromPreview({})[0].recover().sourceBytes,n);
  const text='--'+'한'.repeat(4000)+'\r\nreturn "🎈"';
  const retained=(value,enabled=true)=>Analysis.inspect([{event:'start',runtime:'luau',retain_chunks:enabled},
    {...load,chunk_source:value,source_bytes:Buffer.byteLength(text)},{event:'return',ir_index:all}]).loadedPrograms[0];
  assert.equal(retained(text).source.text,text);
  assert.equal(retained(text).reconstruct().text,first.text);
  assert.equal(retained(text,false).source,undefined);
  for(const invalid of [text.slice(1),text.replace('한','\u202e'),text.replace('한','\ud800')])
    assert.equal(retained(invalid).source,undefined);
  for(const change of [{preview_escaped:true},{source_bytes:n+1},{preview:'\ud800'},
    {preview_bytes:n+1,source_bytes:n+1},{compiled:false},{run_id:'foreign'}])
    assert.equal(fromPreview(change).length,0);
}
for(const event of ['error','limit']){
  const report=Analysis.inspect([{event:'start',runtime:'luau'},{event,ir_index:simpleArchive}]);
  assert.equal(report.program,null);
  assert.equal(report.staticProgram?.sites,259);
  assert.equal(report.stages.behavior,'not tested');
  assert.equal(Analysis.inspect([{event:'start',runtime:'luau'},{event,ir_windows:pages}]).staticProgram,null);
}
const archProgram=(ops,children=[])=>program(null,{
  root:0,ids:()=>[0],info:()=>({sites:ops.length,childCount:children.length,upCount:0,stack:4,params:0}),
  bindings:()=>({children,up:[]}),block:()=>({ops,rows:[]})
},0);
const wide=archProgram([
  op(0,'LOADB',0,1),op(1,'JUMP',0,0,0,null,1),op(2,'JUMPX',2),
  op(3,'JUMPIFNOT',0,0,0,null,-2),op(4,'LOADN',0,0,0,null,2),op(5,'RETURN',0,2)
]);
assert.match(wide.text,/if r0 then/);
assert.throws(()=>archProgram([op(0,'RETURN',0,1)],[2]),/unlinked/);
const multiExit=program(make([op(0,'LOADB',0),op(1,'JUMPIF',0,0,0,null,2),
  op(2,'JUMPBACK',0,0,0,null,-2),op(3,'LOADN',0),op(4,'RETURN',0,2)]));
assert.match(multiExit.text,/escapePC = 4 break/);
assert.match(multiExit.text,/jump = escapePC/);
const arithmeticK=archProgram([op(0,'LOADN',0,0,0,null,5),op(1,'SUBRK',0,1,0,9),op(2,'RETURN',0,2)]);
assert.equal(arithmeticK.text,'return (9 - 5)');
assert.throws(()=>archProgram([op(0,'FASTCALL2',0,1,0),op(1,'RETURN',0,1)]),/fallback/);

// Lua 5.3 instructions use six opcode bits and one-based line records.
const luaPlan=(k='i9223372036854775807')=>({version:1,functions:[
  [0,1,2,0,0,[256],[k],[1,1,38+(2<<23),1]]
]});
const inspect53=(plan,event='return',id='a')=>Analysis.inspect([
  {event:'start',runtime:'lua53',run_id:'a'},{event,run_id:id,lua53_ir:plan}
]);
assert.match(inspect53(luaPlan()).staticProgram.text,/9223372036854775807/);
assert.match(inspect53(luaPlan('s22005cff'),'error').staticProgram.text,/\\034\\000\\092\\255/);
assert.match(inspect53(luaPlan('f-0')).staticProgram.replay,/-0\.0/);
assert.equal(inspect53(luaPlan()).program,null);
{
  const limit={event:'error',code:'input:201: too many local variables (limit is 200) in main function',
    local_limit_plan:{blocks:[[201,3]],ir:luaPlan()}};
  const check=patch=>Analysis.inspect([{event:'start',runtime:'lua53'},{...limit,...patch}]);
  const r=check({});
  assert.equal(r.status,'error');
  assert.equal(r.stages.behavior,'not tested');
  assert.equal(r.program,null);
  assert.equal(r.staticProgram,null);
  assert.equal(r.localLimitProgram.slots,3);
  assert.equal(r.localLimitProgram.bindings,201);
  const comments=n=>check({local_limit_plan:{...limit.local_limit_plan,commentOnlyBranches:n}});
  assert.equal(comments(16).localLimitProgram.commentOnlyBranches,16);
  const errorLine=n=>check({local_limit_plan:{...limit.local_limit_plan,trailingErrorLine:n}}).localLimitProgram.trailingErrorLine;
  assert.equal(errorLine(202),202);
  for(const n of ['202',-1,0,1.5,1e10])assert.equal(errorLine(n),undefined);
  for(const n of ['16',-1,0,1e10])assert.equal(comments(n).localLimitProgram.commentOnlyBranches,undefined);
  const repeated=n=>({...luaPlan('s'+'61'.repeat(4096)),locals:[[]],
    syntax:{version:1,folded:0,layout:Array(n).fill([512,59]).flat()}});
  const largeCopy=ir=>check({local_limit_plan:{blocks:[[201,3]],ir}}).localLimitProgram;
  assert.ok(largeCopy(repeated(800)).replay.length>3*1024*1024);
  assert.equal(inspect53(repeated(800)).staticProgram,null);
  assert.equal(largeCopy(repeated(2600)),null);
  assert.match(r.localLimitProgram.text,/9223372036854775807/);
  for(const patch of [{event:'return'},{run_id:'another'},{code:'bad syntax'},{lua53_ir:luaPlan()},
      {local_limit_plan:{blocks:[[201,201]],ir:luaPlan()}},{local_limit_plan:{blocks:[[201,3]],ir:{}}}])
    assert.equal(check(patch).localLimitProgram,null);
}
// Compiler-assisted replay references only indexed data. Invalid references
// and names must not be interpreted as unchecked Lua source.
const syntax53=(layout,value='i6',vars=[])=>inspect53({...luaPlan(value),locals:[vars],
  syntax:{version:1,folded:1,layout}}).staticProgram;
const replay53=syntax53([269,513,61,512,-1,274,513],'i6',[['x',1,2]]);
assert.equal(replay53.replay,'local x = 6\nreturn x');
assert.equal(replay53.compilerReplay,true);
assert.equal(syntax53([274,514],'s6e616d65').replay,'return name');
assert.equal(syntax53([274,512],'s00225c').replay,'return "\\000\\034\\092"');
assert.equal(syntax53([274,513],'i1',[['x() --',0,2]]),null);
for(const bad of [[],[274,515],[274,513],[274,9999],[274,"x"],[274,34],[300],[274,-1000001]])
  assert.equal(syntax53(bad),null);
for(const k of ['i9223372036854775808','sff2','s"','f1e500','i1 + print()'])
  assert.equal(inspect53(luaPlan(k)).staticProgram,null);
assert.equal(inspect53(luaPlan(),'return','b').staticProgram,null);
for(const words of [[63,1],[1,1],[1,1,38,1],[1<<14|1,1,38+(2<<23),1]]){
  const p=luaPlan();p.functions[0][7]=words;
  assert.equal(inspect53(p).staticProgram,null);
}
console.log('Interrupted traces, long branches and Lua 5.3 plan checks passed');

// Emit direct captures for lexical bindings, but keep a distinct cell
// when a jump closes the stack slot before the next iteration.
const word53=(op,a=0,b=0,c=0)=>(op|(a<<6)|(b<<23)|(c<<14))>>>0;
// Repeated long constants should fit even when expanding them at every
// use would exceed the renderer's 6 MiB ceiling. Avoid debug name capture.
const large53=luaPlan('s'+'61'.repeat(4096));
const loads53=Array.from({length:1700},(_,i)=>[word53(1,0),i+1]).flat();
large53.functions[0][7]=[...loads53,word53(38,0,2),1701];
large53.locals=[[['literal0_0',0,1701]]];
const pooled53=inspect53(large53).staticProgram;
assert.equal(pooled53.text.split('a'.repeat(4096)).length,2);
assert.match(pooled53.text,/local _literal0_0 = "a+"/);
assert.equal(pooled53.replay.match(/literal0_0 = _literal0_0/g).length,1700);
assert.ok(pooled53.replay.length<60000);
const symbols53={version:1,functions:[
  [0,1,2,0,1,[256],['i2'],[1,1,word53(44,1),2,word53(38,1,2),3,word53(38,0,1),3]],
  [1,0,2,2,0,[256],[],[word53(5,1),2,word53(13,1,0,1),2,word53(38,1,2),2,word53(38,0,1),2]]
],locals:[[['base',1,4]],[['amount',0,4]]]};
const lexical53=inspect53(symbols53).staticProgram;
assert.equal(lexical53.nativeCaptures,1);
assert.match(lexical53.text,/function\(amount\)\s+return \(amount \+ f0r0\)/);
for(const unsafe of ['end','goto','f0r0','_ENV','a) error(1) --']){
  const p=structuredClone(symbols53);
  p.locals[1][0][0]=unsafe;
  assert.match(inspect53(p).staticProgram.text,/function\(arg1\)/);
}
const close53=structuredClone(symbols53);
close53.functions[0][7].splice(4,0,word53(30,1)+(131071<<14),2);
assert.match(inspect53(close53).staticProgram.text,/local u1 = \{r0\}/);
const callMove=make([op(0,'GETGLOBAL',0,0,0,'"work"'),op(1,'CALL',0,1,2),
  op(2,'MOVE',1,0),op(3,'RETURN',1,2)]);
assert.match(program(callMove).text,/r1 = work\(\)/);
callMove.functions[0].ops[3]=op(3,'RETURN',0,3);
assert.match(program(callMove).text,/r0 = work\(\)/);
// A record template is observable via iteration order. Both fields
// are initialized before the table is read, including a nil value.
const record=make([op(0,'DUPTABLE',0),op(1,'LOADK',1,0,0,'"alpha"'),
  op(2,'LOADNIL',2),op(3,'SETTABLE',2,0,1),op(4,'LOADK',1,0,0,'"beta"'),
  op(5,'LOADN',2,0,0,null,3),op(6,'SETTABLE',2,0,1),op(7,'RETURN',0,2)]);
assert.match(program(record,null,0).text,/r0 = \{alpha = 0, beta = 0\}/);
record.functions[0].ops[5]=op(5,'MOVE',2,0);
assert.match(program(record,null,0).text,/r0 = \{alpha = 0\}/);
record.functions[0].ops[2]=op(2,'JUMP',0,0,0,null,1);
assert.match(program(record,null,0).text,/r0 = \{\}/);
const tupleMethod=make([
  op(0,'MOVE',5,1),op(1,'MOVE',6,2),op(2,'NAMECALL',3,0,0,'"split"'),
  op(3,'CALL',3,4,3),op(4,'MOVE',2,3),op(5,'MOVE',1,4),op(6,'RETURN',1,3)
]);
function methodText(plan){
  const wrapper=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'RETURN',0,2)]);
  wrapper.functions.push({...plan.functions[0],id:1,params:3});
  return program(wrapper).text;
}
assert.match(methodText(tupleMethod),/arg3, arg2 = arg1:split\(arg2, arg3\)/);
// The inner call forwards its entire result list, including trailing nils.
const openArgs=make([op(0,'MOVE',3,0),op(1,'MOVE',4,1),op(2,'MOVE',5,2),
  op(3,'CALL',5,1,0),op(4,'CALL',3,0,2),op(5,'RETURN',3,2)]);
assert.match(methodText(openArgs),/arg1\(arg2, arg3\(\)\)/);
const openReturn=make([op(0,'MOVE',3,0),op(1,'MOVE',4,1),op(2,'CALL',4,1,0),
  op(3,'RETURN',3,0)]);
assert.match(methodText(openReturn),/return arg1, arg2\(\)/);
const livePrefix=structuredClone(openArgs);
livePrefix.functions[0].ops[5]=op(5,'RETURN',4,2);
assert.match(methodText(livePrefix),/r4 = arg2/);
const splitPrefix=structuredClone(openArgs);
splitPrefix.functions[0].ops[4][11]=2;
assert.match(methodText(splitPrefix),/r4 = arg2/);
// A live argument and a live result must both stay in the register file.
const keepTuple=structuredClone(tupleMethod);
keepTuple.functions[0].ops[6]=op(6,'RETURN',1,7);
assert.match(methodText(keepTuple),/r3, r4 = arg1:split\(r5, r6\)/);
const aliasTuple=structuredClone(tupleMethod);
aliasTuple.functions[0].ops[5]=op(5,'MOVE',2,4);
assert.match(methodText(aliasTuple),/r3, r4 = arg1:split/);
const separateLines=structuredClone(tupleMethod);
separateLines.functions[0].ops[1][11]=2;
separateLines.functions[0].ops[5][11]=2;
assert.match(methodText(separateLines),/r3, r4 = arg1:split\(r5, r6\)/);
// Fixed-size results also apply to ordinary calls. A sequential copy
// overwriting a later source is not a parallel assignment.
const tupleCall=make([op(0,'MOVE',3,0),op(1,'CALL',3,1,3),
  op(2,'MOVE',1,3),op(3,'MOVE',2,4),op(4,'SETGLOBAL',2,0,0,'"value"'),op(5,'RETURN',1,3)]);
assert.match(methodText(tupleCall),/arg2, arg3 = arg1\(\)/);
tupleCall.functions[0].ops[2]=op(2,'MOVE',4,3);
assert.match(methodText(tupleCall),/r3, r4 = arg1\(\)/);
// A method lookup must not delay evaluating a preceding expression.
const priorEffect=structuredClone(tupleMethod);
priorEffect.functions[0].ops[0]=op(0,'GETGLOBAL',5,0,0,'"lookup"');
assert.match(methodText(priorEffect),/r5 = lookup\n\s*arg3, arg2 = arg1:split\(r5, arg3\)/);
// Nested calls consume exactly one result, even in final position.
const nestedCall=make([op(0,'MOVE',3,0),op(1,'MOVE',4,1),
  op(2,'CALL',4,1,2),op(3,'CALL',3,2,2),op(4,'RETURN',3,2)]);
assert.match(methodText(nestedCall),/r3 = r3\(\(arg2\(\)\)\)/);
const withLiteral=make([op(0,'MOVE',3,0),op(1,'MOVE',4,1),op(2,'CALL',4,1,2),
  op(3,'LOADK',5,0,0,7),op(4,'CALL',3,3,2),op(5,'RETURN',3,2)]);
assert.match(methodText(withLiteral),/r3 = r3\(\(arg2\(\)\), 7\)/);
const keepInner=structuredClone(nestedCall);
keepInner.functions[0].ops[4]=op(4,'RETURN',3,3);
assert.match(methodText(keepInner),/r4 = arg2\(\)/);
const callStore=make([op(0,'MOVE',3,0),op(1,'CALL',3,1,2),
  op(2,'SETTABLE',3,1,2),op(3,'RETURN',1,2)]);
assert.match(methodText(callStore),/arg2\[arg3\] = arg1\(\)/);
callStore.functions[0].ops[2]=op(2,'SETTABLE',3,1,3);
assert.match(methodText(callStore),/r3 = arg1\(\)/);
const copyBatch=make([op(0,'LOADN',2,0,0,null,12),op(1,'LOADNIL',3),
  op(2,'MOVE',0,2),op(3,'MOVE',1,3),op(4,'RETURN',0,3)]);
assert.equal(program(copyBatch).text,'return 12, nil');
copyBatch.functions[0].ops[4]=op(4,'RETURN',0,5);
assert.match(program(copyBatch).text,/return r2, r3, r2, r3/);
const fallback=make([op(0,'GETGLOBAL',0,0,0,'"ready"'),op(1,'JUMPIFNOT',0,0,0,null,3),
  op(2,'LOADN',2,0,0,null,9),op(3,'SUB',1,2,0),op(4,'JUMPIF',1,0,0,null,1),
  op(5,'LOADN',1,0,0,null,6),op(6,'RETURN',1,2)]);
assert.match(program(fallback).text,/r1 = \(\(r0\) and \(\(9\) - r0\)\) or \(6\)/);
assert.equal(program(fallback).guards,0);
const mergedCopy=structuredClone(fallback);
mergedCopy.functions[0].ops.splice(6,1,op(6,'MOVE',0,1),op(7,'ADD',0,0,0),op(8,'RETURN',0,2));
assert.match(program(mergedCopy).text,/r0 = \(\(r0\) and .* or \(6\)\nreturn \(r0 \+ r0\)/);
mergedCopy.functions[0].ops[8]=op(8,'RETURN',0,3);
assert.match(program(mergedCopy).text,/r1 = \(\(r0\) and .* or \(6\)\nr0 = r1/);
// A fallback reading the destination can observe either the old value
// or a false result from a metamethod. Keep both paths explicit.
fallback.functions[0].ops.unshift(op(-1,'LOADNIL',1));
fallback.functions[0].ops.forEach((x,i)=>{x[0]=i;x[1]=i+1;});
fallback.functions[0].ops[6]=op(6,'SUB',1,1,0);
assert.ok(program(fallback).guards>0);
const chainCase=make([op(0,'LOADB',0,1),op(1,'LOADB',1,0),
  op(2,'JUMPIF',0,0,0,null,1),op(3,'JUMPIF',1,0,0,null,1),
  op(4,'LOADN',1,0,0,null,6),op(5,'RETURN',1,2)]);
assert.match(program(chainCase).text,/not \(r0\) and \(r1\)/);
chainCase.functions[0].ops[2][8]=2;
assert.match(program(chainCase).text,/\(r0\) or \(r1\)/);

// Equal incoming constants can cross a join. Disagreement must keep the
// runtime expression even if only the true arm was observed.
const phi=make([op(0,'GETGLOBAL',0,0,0,'"flag"'),op(1,'JUMPIFNOT',0,0,0,null,2),
  op(2,'LOADN',1,0,0,null,4),op(3,'JUMP',0,0,0,null,1),op(4,'LOADN',1,0,0,null,4),
  op(5,'LOADN',2,0,0,null,3),op(6,'ADD',3,1,2),op(7,'RETURN',3,2)]);
phi.functions[0].ops[4][2]=0;
const originalPhi=JSON.stringify(phi);
assert.match(program(phi).text,/return 7/);
assert.equal(JSON.stringify(phi),originalPhi);
assert.equal(program(phi).paths[0].start,4);
phi.functions[0].ops[4][8]=9;
assert.match(program(phi).text,/r1 \+ 3/);
assert.ok(program(phi).stats.joins);
const copiedValue=make([op(0,'GETGLOBAL',0,0,0,'"value"'),op(1,'MOVE',1,0),
  op(2,'ADD',2,0,1),op(3,'RETURN',2,2)]);
assert.equal(program(copiedValue).stats.copies,1);
assert.doesNotMatch(program(copiedValue).text,/r1/);
const overwritten=make([op(0,'GETGLOBAL',0,0,0,'"value"'),op(1,'MOVE',1,0),
  op(2,'LOADN',0,0,0,null,3),op(3,'ADD',2,0,1),op(4,'RETURN',2,2)]);
assert.equal(program(overwritten).stats.copies,0);
const effectful=make([op(0,'GETGLOBAL',0,0,0,'"nextValue"'),op(1,'CALL',0,1,2),
  op(2,'LOADN',1),op(3,'MUL',2,0,1),op(4,'RETURN',0,1)]);
assert.match(program(effectful).text,/nextValue\(\)[\s\S]+\* 0/);
const bottomTest=make([op(0,'GETGLOBAL',0,0,0,'"advance"'),op(1,'CALL',0,1,1),
  op(2,'GETGLOBAL',0,0,0,'"done"'),op(3,'JUMPIF',0,0,0,null,1),
  op(4,'JUMPBACK',0,0,0,null,-5),op(5,'RETURN',0,1)]);
assert.match(program(bottomTest).text,/repeat\n  advance\(\)\nuntil done/);
const cascade=make([op(0,'GETGLOBAL',0,0,0,'"first"'),op(1,'JUMPIFNOT',0,0,0,null,2),
  op(2,'LOADN',0,0,0,null,1),op(3,'JUMP',0,0,0,null,5),
  op(4,'GETGLOBAL',0,0,0,'"second"'),op(5,'JUMPIFNOT',0,0,0,null,2),
  op(6,'LOADN',0,0,0,null,2),op(7,'JUMP',0,0,0,null,1),
  op(8,'LOADN',0,0,0,null,3),op(9,'RETURN',0,2)]);
assert.match(program(cascade).text,/elseif second then/);
const direct=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'MOVE',1,0),
  op(2,'LOADN',2,0,0,null,7),op(3,'CALL',1,2,2),op(4,'RETURN',1,2)]);
direct.functions.push({id:1,params:1,vararg:false,locals:[],up:[],ops:[
  op(0,'JUMPIFNOT',0,0,0,null,1),op(1,'RETURN',0,2),op(2,'RETURN',0,1)]});
const linkedCall=program(direct).calls[0],linkedGraph=traceDefinitions(direct);
assert.equal(linkedCall.args[0].constant,7);
assert.deepEqual(Array.from(linkedCall.returns,r=>r.arity),[1,0]);
assert.equal(linkedGraph.calls[0].args[0],2);
assert.ok(linkedGraph.slices.find(s=>s.sink===4).dependencies.includes(6));
assert.match(program(direct).text,/fn = function/);
direct.functions[1].ops[1]=op(1,'SETGLOBAL',0,0,0,'"fn"');
assert.doesNotMatch(program(direct).text,/local fn\b/);
console.log('Whole-program value, loop, call and naming checks passed');

const passthrough=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'LOADN',1,0,0,null,9),
  op(2,'CALL',0,2,3),op(3,'ADD',2,0,1),op(4,'RETURN',2,2)]);
passthrough.functions.push({id:1,params:1,vararg:false,locals:[],up:[],ops:[
  op(0,'LOADN',1,0,0,null,3),op(1,'RETURN',0,3)]});
const propagated=program(passthrough);
assert.equal(propagated.calls[0].values[0].constant,9);
assert.equal(propagated.calls[0].origins[0].values[1].constant,3);
assert.match(propagated.text,/r0, r1 = r0\(9\)[\s\S]*return 12/);
const openTuple=structuredClone(passthrough);
openTuple.functions[1].ops=[op(0,'GETGLOBAL',1,0,0,'"producer"'),op(1,'CALL',1,1,0),
  op(2,'RETURN',0,0)];
assert.equal(program(openTuple).calls[0].origins[0].forwarded,1);
assert.doesNotMatch(program(openTuple).text,/return 12/);

const batch=make([op(0,'NEWTABLE',0),op(1,'LOADK',1,0,0,7),op(2,'SETLIST',0,1,2),
  op(3,'LOADK',1,0,0,9),op(4,'SETLIST',0,1,2),op(5,'RETURN',0,2)]);
batch.functions[0].ops[2][9]=1;
batch.functions[0].ops[4][9]=2;
assert.match(program(batch).text,/\{7, 9\}/);
batch.functions[0].ops[5][6]=3;
assert.doesNotMatch(program(batch).text,/\{7, 9\}/);
assert.match(program(batch).text,/return \w+, r1/);

const fields=make([op(0,'NEWTABLE',0),op(1,'MOVE',1,0),op(2,'LOADK',2,0,0,9),
  op(3,'SETTABLEKS',2,1,0,'"qty"'),op(4,'GETTABLEKS',3,0,0,'"qty"'),
  op(5,'LOADN',4,0,0,null,2),op(6,'MUL',5,3,4),op(7,'RETURN',5,2)]);
assert.equal(program(fields).fields[0].write,3);
assert.equal(traceDefinitions(fields).nodes[4].fieldSource,2);
assert.match(program(fields).text,/return 18/);
const escaped=structuredClone(fields);
escaped.functions[0].ops.splice(4,0,op(4,'GETGLOBAL',4,0,0,'"change"'),
  op(5,'MOVE',5,0),op(6,'CALL',4,2,1));
escaped.functions[0].ops.forEach((x,i)=>{x[0]=i;x[1]=i+1;});
const uncertain=program(escaped);
assert.equal(uncertain.fields.length,0);
assert.equal(uncertain.hints[0].write,3);
assert.doesNotMatch(uncertain.text,/return 18/);
const unseenCascade=structuredClone(cascade);
for(const x of unseenCascade.functions[0].ops.slice(4,9))x[2]=0;
const arm=program(unseenCascade).paths[0];
assert.equal(arm.branches,1);
assert.equal(arm.sites,5);
assert.ok(arm.preview.some(x=>x.pc===6)&&arm.preview.some(x=>x.pc===8));
assert.equal(arm.exit,'observed block');
console.log('Return propagation, register lifetimes, table fields and static paths passed');

function evaluateHelper(argument,body,hit=1){
  const pc=argument.length+1,call=op(pc,'CALL',0,2,2);
  call[2]=hit;
  const input=make([op(0,'CLOSURE',0,0,0,null,1),...argument,call,op(pc+1,'RETURN',0,2)]);
  input.functions.push({id:1,params:1,vararg:false,locals:[],up:[],ops:body});
  return program(input);
}
const byteOffset=[op(0,'LENGTH',2,0),op(1,'LOADK',3,0,0,2),
  op(2,'SUB',1,2,3),op(3,'RETURN',1,2)];
for(const [text,expected] of [['"한😀"',5],['"\\000\\255a"',1],['"\\n\\"\\\\"',1],['""',-2]]){
  const res=evaluateHelper([op(1,'LOADK',1,0,0,text)],byteOffset,0);
  assert.equal(res.calls[0].values[0].constant,expected);
  assert.equal(res.stats.resolvedCalls,1);
  assert.equal(res.stats.coveredCalls,0);
  assert.equal(res.summaries[0].resolved,1);
}
assert.throws(()=>evaluateHelper([op(1,'LOADK',1,0,0,'"\\256"')],byteOffset),/missing literal/);
const selectPath=[op(0,'JUMPIFNOT',0,0,0,null,2),op(1,'LOADN',1,0,0,null,7),
  op(2,'RETURN',1,2),op(3,'LOADNIL',1),op(4,'RETURN',1,2)];
assert.equal(evaluateHelper([op(1,'LOADB',1,0)],selectPath).calls[0].values[0].constant,null);
assert.equal(evaluateHelper([op(1,'LOADN',1)],selectPath).calls[0].values[0].constant,7);
assert.equal(evaluateHelper([op(1,'GETGLOBAL',1,0,0,'"flag"')],selectPath).stats.resolvedCalls,0);
const listArgs=[op(1,'NEWTABLE',1),op(2,'LOADK',2,0,0,7),op(3,'LOADB',3,0),op(4,'SETLIST',1,2,3)];
listArgs[3][9]=1;
assert.equal(evaluateHelper(listArgs,byteOffset).calls[0].values[0].constant,0);
listArgs[3][9]=2;
assert.equal(evaluateHelper(listArgs,byteOffset).stats.resolvedCalls,0);
const lookup=[op(0,'GETTABLEKS',1,0,0,'"qty"'),op(1,'RETURN',1,2)];
const writes=[op(1,'NEWTABLE',1),op(2,'MOVE',2,1),op(3,'LOADK',3,0,0,7),
  op(4,'SETTABLEKS',3,1,0,'"qty"'),op(5,'LOADK',3,0,0,9),op(6,'SETTABLEKS',3,2,0,'"qty"')];
assert.equal(evaluateHelper(writes,lookup).calls[0].values[0].constant,9);
const mutator=[op(0,'SETTABLEKS',0,0,0,'"qty"'),...lookup.map(x=>[x[0]+1,x[1]+1,...x.slice(2)])];
assert.equal(evaluateHelper(writes,mutator).stats.resolvedCalls,0);
writes.push(op(7,'GETGLOBAL',4,0,0,'"key"'),op(8,'SETTABLE',3,2,4));
assert.equal(evaluateHelper(writes,lookup).stats.resolvedCalls,0);

const privateTable=structuredClone(escaped);
privateTable.functions[0].ops[6][6]=1;
assert.equal(program(privateTable).stats.fieldReads,1);
const nestedTable=make([op(0,'NEWTABLE',0),op(1,'NEWTABLE',1),op(2,'LOADK',2,0,0,7),
  op(3,'SETTABLEKS',2,0,0,'"x"'),op(4,'SETTABLEKS',0,1,0,'"child"'),
  op(5,'SETTABLEKS',1,0,0,'"parent"'),op(6,'GETGLOBAL',3,0,0,'"change"'),
  op(7,'MOVE',4,1),op(8,'CALL',3,2,1),op(9,'GETTABLEKS',2,0,0,'"x"'),op(10,'RETURN',2,2)]);
assert.equal(program(nestedTable).stats.fieldReads,0);
console.log('Function paths, byte lengths, sparse arrays and transitive table escapes passed');

// A trailing function can return zero, one or many values. Keep the
// prefix even when the tail comes from an opaque global.
const withTail=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'LOADK',1,0,0,7),
  op(2,'CLOSURE',2,0,0,null,2),op(3,'CALL',2,1,0),op(4,'CALL',0,0,2),op(5,'RETURN',0,2)]);
withTail.functions.push(
  {id:1,params:1,vararg:true,locals:[],up:[],ops:[op(0,'GETVARARGS',1,3),
    op(1,'ADD',3,1,2),op(2,'ADD',4,0,3),op(3,'RETURN',4,2)]},
  {id:2,params:0,vararg:false,locals:[],up:[],ops:[op(0,'LOADK',0,0,0,2),
    op(1,'LOADK',1,0,0,3),op(2,'RETURN',0,3)]});
const fullTail=program(withTail);
assert.equal(fullTail.stats.openClosed,1);
assert.equal(fullTail.calls[1].values[0].constant,12);
assert.equal(fullTail.calls[1].producer,3);
withTail.functions[1].ops=[op(0,'GETVARARGS',1,0),op(1,'RETURN',0,0)];
assert.deepEqual(Array.from(program(withTail).calls[1].values,x=>x.constant),[7,2,3]);
withTail.functions.pop();
withTail.functions[0].ops[2]=op(2,'GETGLOBAL',2,0,0,'"source"');
const prefixOnly=program(withTail);
assert.equal(prefixOnly.stats.openClosed,0);
assert.equal(prefixOnly.calls[0].open,true);
assert.equal(prefixOnly.calls[0].values[0].constant,7);
withTail.functions[1].ops=[op(0,'GETVARARGS',1,2),op(1,'RETURN',1,2)];
assert.equal(program(withTail).stats.resolvedCalls,0);

const unknownFlag=[op(1,'GETGLOBAL',1,0,0,'"flag"')];
const agreeing=[op(0,'JUMPIFNOT',0,0,0,null,2),op(1,'LOADK',1,0,0,5),
  op(2,'RETURN',1,2),op(3,'LOADK',1,0,0,5),op(4,'RETURN',1,2)];
assert.equal(evaluateHelper(unknownFlag,agreeing).calls[0].values[0].constant,5);
agreeing[3][10]=6;
const splitCall=evaluateHelper(unknownFlag,agreeing);
assert.equal(splitCall.stats.resolvedCalls,0);
assert.equal(splitCall.stats.mergedCalls,1);
assert.match(splitCall.calls[0].formula,/if not arg1 then \(6\) else \(5\)/);

function tableChange(body){
  const input=make([op(0,'NEWTABLE',0),op(1,'LOADK',1,0,0,3),
    op(2,'SETTABLEKS',1,0,0,'"n"'),op(3,'CLOSURE',2,0,0,null,1),
    op(4,'MOVE',3,0),op(5,'GETGLOBAL',4,0,0,'"flag"'),op(6,'CALL',2,3,1),
    op(7,'GETTABLEKS',1,0,0,'"n"'),op(8,'LOADK',2,0,0,1),op(9,'ADD',3,1,2),op(10,'RETURN',3,2)]);
  input.functions.push({id:1,params:2,vararg:false,locals:[],up:[],ops:body});
  return program(input);
}
const increment=[op(0,'GETTABLEKS',2,0,0,'"n"'),op(1,'LOADK',3,0,0,4),
  op(2,'ADD',2,2,3),op(3,'SETTABLEKS',2,0,0,'"n"'),op(4,'RETURN',0,1)];
const updated=tableChange(increment);
assert.equal(updated.stats.argumentReads,1);
assert.equal(updated.stats.crossReads,1);
assert.equal(updated.fields[0].writer,1);
assert.match(updated.text,/return 8/);
const optionalWrite=[op(0,'JUMPIFNOT',1,0,0,null,2),op(1,'LOADK',2,0,0,7),
  op(2,'SETTABLEKS',2,0,0,'"n"'),op(3,'RETURN',0,1)];
assert.equal(tableChange(optionalWrite).stats.fieldReads,0);
optionalWrite[1][10]=3;
assert.match(tableChange(optionalWrite).text,/return 4/);
increment.splice(4,1,op(4,'GETGLOBAL',3,0,0,'"change"'),op(5,'MOVE',4,0),
  op(6,'CALL',3,2,1),op(7,'RETURN',0,1));
assert.equal(tableChange(increment).stats.fieldReads,0);
console.log('Open tuples, branch joins and transactional table effects passed');

const reverseFill=[op(0,'NEWTABLE',1),op(1,'LOADN',2,0,0,null,1),
  op(2,'LOADN',3,0,0,null,-1),op(3,'LOADN',4,0,0,null,3),
  op(4,'FORNPREP',2,0,0,null,2),op(5,'SETTABLE',4,1,4),
  op(6,'FORNLOOP',2,0,0,null,-2),op(7,'LENGTH',5,1),op(8,'RETURN',5,2)];
const reversed=evaluateHelper(unknownFlag,reverseFill);
assert.equal(reversed.calls[0].values[0].constant,3);
assert.equal(reversed.stats.loopFields,3);
assert.equal(reversed.stats.loopCalls,1);
const laterUnknown=[...reverseFill.slice(0,7),op(7,'GETGLOBAL',5,0,0,'"opaque"'),op(8,'RETURN',5,2)];
const prefixLoop=evaluateHelper(unknownFlag,laterUnknown);
assert.equal(prefixLoop.stats.loopFields,3);
assert.equal(prefixLoop.stats.resolvedCalls,0);
reverseFill[2][8]=-2;
assert.equal(evaluateHelper(unknownFlag,reverseFill).stats.resolvedCalls,0);
reverseFill[2][8]=0;
assert.equal(evaluateHelper(unknownFlag,reverseFill).stats.resolvedCalls,0);
reverseFill[2][8]=1;
assert.equal(evaluateHelper(unknownFlag,reverseFill).calls[0].values[0].constant,0);
const fillInCaller=make([op(0,'NEWTABLE',0),op(1,'LOADN',1,0,0,null,3),
  op(2,'LOADN',2,0,0,null,1),op(3,'LOADN',3,0,0,null,1),
  op(4,'FORNPREP',1,0,0,null,2),op(5,'SETTABLE',3,0,3),op(6,'FORNLOOP',1,0,0,null,-2),
  op(7,'GETTABLEN',4,0,1),op(8,'LOADK',5,0,0,9),op(9,'ADD',6,4,5),op(10,'RETURN',6,2)]);
const localLoop=program(fillInCaller);
assert.equal(localLoop.stats.loopBlocks,1);
assert.match(localLoop.text,/return 11/);
const loopWrite=tableChange([op(0,'LOADN',2,0,0,null,4),op(1,'LOADN',3,0,0,null,1),
  op(2,'LOADN',4,0,0,null,1),op(3,'FORNPREP',2,0,0,null,2),
  op(4,'SETTABLEKS',4,0,0,'"n"'),op(5,'FORNLOOP',2,0,0,null,-2),op(6,'RETURN',0,1)]);
assert.equal(loopWrite.stats.updatedFields,1);
assert.equal(loopWrite.stats.crossReads,1);
assert.match(loopWrite.text,/return 5/);

const sampleCall=(args,name='fn1')=>({kind:'call',name,proto:0,pc:4,args});
const sampled=program(withTail,null,null,true,[null,sampleCall(['a']),sampleCall(['a','b']),
  sampleCall(['a','b','c'],'fn2'),sampleCall([...Array(12).fill('nil'),'<more:6>'])]);
assert.deepEqual(Array.from(sampled.calls[0].observed),[1,2,18]);
assert.equal(sampled.stats.openObservedOnly,1);
assert.equal(sampled.stats.openClosed,0);
assert.equal(sampled.text,program(withTail).text);
const choices=structuredClone(withTail);
choices.functions[0].ops[2]=op(2,'CLOSURE',2,0,0,null,2);
choices.functions.push({id:2,params:0,vararg:false,locals:[],up:[],ops:[
  op(0,'GETGLOBAL',0,0,0,'"flag"'),op(1,'JUMPIFNOT',0,0,0,null,1),
  op(2,'RETURN',0,2),op(3,'RETURN',0,1)]});
assert.deepEqual(Array.from(program(choices).calls[1].counts),[1,2]);
console.log('Loop-exit facts, caller updates and observed argument counts passed');

function protoForTest(id,params,ops,up=[]){
  return {id,params,ops,up,locals:[],vararg:false};
}
const callbackPlan=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'CLOSURE',1,0,0,null,2),
  op(2,'CALL',0,2,2),op(3,'RETURN',0,2)]);
callbackPlan.functions.push(
  protoForTest(1,1,[op(0,'MOVE',1,0),op(1,'CALL',1,1,2),op(2,'RETURN',1,2)]),
  protoForTest(2,0,[op(0,'LOADK',0,0,0,17),op(1,'RETURN',0,2)]));
const privateCallback=program(callbackPlan);
assert.equal(privateCallback.stats.certified,1);
assert.equal(privateCallback.certified[0].callee,2);
assert.equal(privateCallback.certified[0].via.pc,2);
assert.equal(privateCallback.stats.callbackSites,0);
assert.equal(privateCallback.calls[0].types[0],'function');
// A second reference to the receiver invalidates the single-use proof.
const aliasedCallback=structuredClone(callbackPlan);
aliasedCallback.functions[0].ops=[op(0,'CLOSURE',2,0,0,null,1),op(1,'MOVE',0,2),
  op(2,'CLOSURE',1,0,0,null,2),op(3,'CALL',0,2,2),op(4,'RETURN',0,2)];
const callbackStatic=program(aliasedCallback);
assert.equal(callbackStatic.stats.certified,0);
assert.equal(callbackStatic.calls[0].values[0].constant,17);
assert.equal(callbackStatic.stats.callbackSites,1);
assert.deepEqual(Array.from(callbackStatic.dispatch[0].candidates),[2]);
assert.equal(callbackStatic.dispatch[0].bindings[0].pc,3);
const callbackRun=program(aliasedCallback,null,null,true,['fn1','fn2','fn2'].map(name=>
  ({kind:'call',name,proto:1,pc:1,args:[]})));
assert.equal(callbackRun.stats.polymorphic,1);
assert.equal(callbackRun.stats.linkedIndirect,1);
assert.equal(callbackRun.text,callbackStatic.text);

const factoryPlan=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'CALL',0,1,2),
  op(2,'CALL',0,1,2),op(3,'RETURN',0,2)]);
factoryPlan.functions.push(
  protoForTest(1,0,[op(0,'LOADK',0,0,0,17),op(1,'CLOSURE',1,0,0,null,2),
    [2,3,0,-1,'capture',1],op(3,'RETURN',1,2)]),
  protoForTest(2,0,[op(0,'GETUPVAL',0,0),op(1,'RETURN',0,2)],[0]));
assert.equal(program(factoryPlan).calls[1].values[0].constant,17);
factoryPlan.functions[1].ops[2][5]=257;
assert.equal(program(factoryPlan).stats.resolvedCalls,0);

const crossPlan=make([op(0,'NEWTABLE',0),op(1,'MOVE',1,0),
  op(2,'CLOSURE',2,0,0,null,1),op(3,'MOVE',3,0),op(4,'CALL',2,2,1),
  op(5,'CLOSURE',2,0,0,null,2),op(6,'MOVE',3,1),op(7,'CALL',2,2,2),op(8,'RETURN',2,2)]);
crossPlan.functions.push(
  protoForTest(1,1,[op(0,'LOADK',1,0,0,27),op(1,'SETTABLEKS',1,0,0,'"value"'),op(2,'RETURN',0,1)]),
  protoForTest(2,1,[op(0,'GETTABLEKS',1,0,0,'"value"'),op(1,'RETURN',1,2)]));
const throughAlias=program(crossPlan);
assert.equal(throughAlias.stats.usedUpdates,1);
assert.equal(throughAlias.stats.forwardedReads,1);
assert.equal(throughAlias.writes[0].retained,true);
assert.equal(throughAlias.writes[0].uses[0].reader,2);
assert.equal(throughAlias.writes[0].uses[0].via.pc,7);
assert.equal(throughAlias.calls[1].values[0].constant,27);
crossPlan.functions[0].ops[1]=op(1,'NEWTABLE',1);
assert.equal(program(crossPlan).stats.usedUpdates,0);
crossPlan.functions[0].ops[1]=op(1,'MOVE',1,0);
crossPlan.functions[0].ops.splice(5,0,op(5,'LOADK',2,0,0,33),op(6,'SETTABLEKS',2,0,0,'"value"'));
crossPlan.functions[0].ops.forEach((x,i)=>{x[0]=i;x[1]=i+1;});
assert.equal(program(crossPlan).stats.usedUpdates,0);
assert.equal(program(crossPlan).calls[1].values[0].constant,33);
assert.equal(loopWrite.stats.usedUpdates,1);
const privateMethod=make([op(0,'NEWTABLE',0),op(1,'CLOSURE',1,0,0,null,1),
  op(2,'SETTABLEKS',1,0,0,'"method"'),op(3,'NAMECALL',1,0,0,'"method"'),
  op(4,'CALL',1,2,2),op(5,'RETURN',1,2)]);
privateMethod.functions.push(protoForTest(1,1,[op(0,'LOADN',1,0,0,null,6),op(1,'RETURN',1,2)]));
assert.equal(program(privateMethod).calls[0].values[0].constant,6);
console.log('Callback bindings, closure factories, methods and post-call table uses passed');
const tailTable=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'NEWTABLE',1),
  op(2,'CALL',0,2,0),op(3,'CLOSEUPVALS',0),op(4,'RETURN',0,0)]);
tailTable.functions.push(protoForTest(1,1,[op(0,'LOADK',1,0,0,42),
  op(1,'SETTABLEKS',1,0,0,'"status"'),op(2,'RETURN',0,2)]));
const forwardedUpdate=program(tailTable);
assert.equal(forwardedUpdate.stats.usedUpdates,0);
assert.equal(forwardedUpdate.stats.returnedUpdates,1);
assert.equal(forwardedUpdate.writes[0].forwarded.pc,4);
assert.equal(forwardedUpdate.writes[0].forwarded.slot,1);
tailTable.functions[1].ops[2]=op(2,'RETURN',1,2);
assert.equal(program(tailTable).stats.returnedUpdates,0);

const dispatchTwice=structuredClone(callbackPlan);
dispatchTwice.functions[0].ops=[
  op(0,'CLOSURE',0,0,0,null,1),op(1,'MOVE',1,0),op(2,'CLOSURE',2,0,0,null,2),
  op(3,'CALL',1,2,2),op(4,'MOVE',1,0),op(5,'CLOSURE',2,0,0,null,3),
  op(6,'CALL',1,2,2),op(7,'RETURN',1,2)];
dispatchTwice.functions.push(protoForTest(3,0,[op(0,'LOADN',0,0,0,null,9),op(1,'RETURN',0,2)]));
const twoContexts=program(dispatchTwice);
assert.equal(twoContexts.stats.certified,0);
assert.equal(twoContexts.stats.scopedSites,1);
assert.deepEqual(Array.from(twoContexts.dispatch[0].contexts,b=>[b.pc,b.id]),[[3,2],[6,3]]);
assert.deepEqual(Array.from(twoContexts.calls,c=>c.values[0].constant),[17,9]);
const escapingCallback=structuredClone(callbackPlan);
escapingCallback.functions[0].ops=[op(0,'CLOSURE',0,0,0,null,1),
  op(1,'SETGLOBAL',0,0,0,'"save"'),op(2,'CLOSURE',1,0,0,null,2),
  op(3,'CALL',0,2,2),op(4,'RETURN',0,2)];
assert.equal(program(escapingCallback).stats.certified,0);

const indexCall=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'NEWTABLE',1),
  op(2,'LOADN',2,0,0,null,23),op(3,'SETTABLEKS',2,1,0,'"key1"'),
  op(4,'LOADK',2,0,0,'"\\107ey"'),op(5,'LOADN',3,0,0,null,1),
  op(6,'CALL',0,4,2),op(7,'RETURN',0,2)]);
indexCall.functions.push(protoForTest(1,3,[op(0,'CONCAT',3,1,2),op(1,'GETTABLE',4,0,3),op(2,'RETURN',4,2)]));
const keyed=program(indexCall);
assert.deepEqual(Array.from(keyed.calls[0].types),['table','string','number']);
assert.equal(keyed.calls[0].values[0].constant,23);
assert.equal(keyed.stats.contextIndexReads,1);
assert.equal(keyed.indices[0].key,'"key1"');
indexCall.functions[0].ops[4]=op(4,'GETGLOBAL',2,0,0,'"prefix"');
assert.equal(program(indexCall).stats.contextIndexReads,0);
assert.equal(program(indexCall).stats.resolvedCalls,0);
const keyOf=vm.runInNewContext(js+';knownField');
assert.equal(keyOf('"한"'),keyOf('"\\237\\149\\156"'));
assert.notEqual(keyOf('"1"'),keyOf(1));
assert.notEqual(keyOf('"\\255"'),keyOf('"ÿ"'));
console.log('Private calls, distinct callback contexts, argument types and byte keys passed');

{
const carried=make([op(0,'NEWTABLE',0),op(1,'LOADN',1,0,0,null,4),
  op(2,'LOADN',2,0,0,null,1),op(3,'LOADN',3,0,0,null,1),
  op(4,'FORNPREP',1,0,0,null,7),op(5,'CLOSURE',4,0,0,null,1),
  op(6,'MOVE',5,0),op(7,'MOVE',6,3),op(8,'GETTABLE',7,0,3),
  op(9,'CALL',4,3,1),op(10,'LOADNIL',5),op(11,'FORNLOOP',1,0,0,null,-7),
  op(12,'RETURN',0,1)]);
carried.functions.push(protoForTest(1,2,[op(0,'RETURN',0,1)]));
assert.deepEqual(Array.from(program(carried).calls[0].types),['table','number']);
carried.functions[0].ops[10]=op(10,'NEWTABLE',0);
assert.equal(program(carried).calls[0].types[0],'table');
carried.functions[0].ops.splice(12,1,op(12,'CLOSURE',1,0,0,null,2),op(13,'MOVE',2,0),
  op(14,'CALL',1,2,1),op(15,'RETURN',0,1));
carried.functions.push(protoForTest(2,1,[op(0,'RETURN',0,1)]));
assert.equal(program(carried).calls[1].types[0],'table');
carried.functions[0].ops[10]=op(10,'LOADNIL',0);
assert.equal(program(carried).calls[0].types[0],'unknown');
assert.equal(program(carried).calls[1].types[0],'unknown');

const arithmeticTuple=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'GETGLOBAL',1,0,0,'"input"'),
  op(2,'CALL',0,2,3),op(3,'GETGLOBAL',2,0,0,'"items"'),op(4,'GETTABLE',3,2,0),op(5,'RETURN',3,2)]);
arithmeticTuple.functions.push(protoForTest(1,1,[op(0,'LOADN',1,0,0,null,2),
  op(1,'ADD',2,0,1),op(2,'LOADN',3,0,0,null,6),op(3,'DIV',3,3,1),op(4,'RETURN',2,3)]));
const partialMath=program(arithmeticTuple);
assert.equal(partialMath.calls[0].resolved,false);
assert.equal(partialMath.calls[0].values[1].constant,3);
assert.equal(partialMath.stats.knownIndices,0);
assert.equal(partialMath.keyExpressions[0].expression,'(ƒ0@1 + 2)');
}
console.log('Loop invariants, partial arithmetic tuples and symbolic index checks passed');

{
  const calc=vm.runInNewContext(js+';numericFact');
  assert.equal(calc('MOD',4294967301,4294967296),5);
  assert.equal(calc('MOD',-7,4294967296),4294967289);
  assert.equal(calc('POW',3,5),243);
  assert.equal(calc('DIV',3,2),1.5);
  assert.equal(calc('DIV',3,0),undefined);
  assert.equal(calc('MUL',Number.MAX_SAFE_INTEGER,2),undefined);

  const loop=make([op(0,'LOADN',0,0,0,null,0),op(1,'LOADN',1,0,0,null,3),
    op(2,'LOADN',2,0,0,null,1),op(3,'LOADN',3,0,0,null,1),
    op(4,'FORNPREP',1,0,0,null,2),op(5,'ADD',0,0,3),op(6,'FORNLOOP',1,0,0,null,-2),
    op(7,'CLOSURE',1,0,0,null,1),op(8,'MOVE',2,0),op(9,'CALL',1,2,2),op(10,'RETURN',1,2)]);
  loop.functions.push(protoForTest(1,1,[op(0,'RETURN',0,2)]));
  assert.equal(program(loop).calls[0].values[0].constant,6);

  const keyedTable=make([op(0,'NEWTABLE',0),op(1,'LOADB',1,0),op(2,'LOADN',2,0,0,null,21),
    op(3,'SETTABLE',2,0,1),op(4,'LOADN',1,0,0,null,0),op(5,'SETTABLE',1,0,1),
    op(6,'LOADB',1,0),op(7,'CLOSURE',2,0,0,null,1),op(8,'GETTABLE',3,0,1),
    op(9,'CALL',2,2,3),op(10,'RETURN',2,3)]);
  keyedTable.functions.push(protoForTest(1,1,[op(0,'RETURN',0,2)]));
  assert.deepEqual(Array.from(program(keyedTable).calls[0].values,v=>v.constant),[21,null]);

  const observed=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'GETGLOBAL',1,0,0,'"flag"'),
    op(2,'CALL',0,2,2),op(3,'RETURN',0,2)]);
  const body=[op(0,'JUMPIF',0,0,0,null,1),op(1,'LOADB',1,0,1),
    op(2,'LOADB',1,1,0),op(3,'RETURN',1,2)];
  observed.functions.push(protoForTest(1,1,body));
  body[1][2]=0;
  const yes=program(observed);
  assert.equal(yes.stats.resolvedCalls,0);
  assert.equal(yes.evidence[0].values[0],'true');
  body[1][2]=1;
  assert.equal(program(observed).stats.pathReturns,0);
  body[2][2]=0;
  assert.equal(program(observed).evidence[0].values[0],'false');
  body[0][2]=2;
  assert.equal(program(observed).stats.pathReturns,0);
  body[0][2]=1;
  body[1]=op(1,'LOADNIL',1);
  body[2]=op(2,'LOADNIL',1);
  assert.equal(program(observed).evidence[0].values[0],'nil');

  const branchKeys=make([op(0,'CLOSURE',0,0,0,null,1),op(1,'GETGLOBAL',1,0,0,'"flag"'),
    op(2,'NEWTABLE',2),op(3,'CALL',0,3,2),op(4,'RETURN',0,2)]);
  const lookup=[op(0,'LOADN',2,0,0,null,8),op(1,'JUMPIF',0,0,0,null,1),
    op(2,'LOADN',2,0,0,null,8),op(3,'GETTABLE',3,1,2),op(4,'RETURN',3,2)];
  branchKeys.functions.push(protoForTest(1,2,lookup));
  assert.equal(program(branchKeys).stats.contextKeys,1);
  lookup[2][8]=7;
  assert.equal(program(branchKeys).stats.contextKeys,0);
}
console.log('Numeric loops, distinct keys and recorded path evidence passed');

// Constant table addresses survive independent value computations.
{
  const src=make([op(0,'NEWTABLE',0),op(1,'LOADN',1,0,0,null,17),op(2,'GETGLOBAL',2,0,0,'"choose"'),
    op(3,'CALL',2,1,2),op(4,'SETTABLE',2,0,1),op(5,'RETURN',0,2)]);
  const p=program(src);
  assert.match(p.text,/r0\[17\] = /);
  assert.equal(p.stats.directKeys,1);
  const list=(pc,a,b,c)=>{const row=op(pc,'SETLIST',a,b,c);row[9]=1;return row;};
  const nested=make([op(0,'NEWTABLE',0),op(1,'LOADN',1,0,0,null,7),op(2,'NEWTABLE',2),
    op(3,'LOADN',3,0,0,null,42),list(4,2,3,2),list(5,0,1,3),op(6,'RETURN',0,2)]);
  assert.match(program(nested).text,/items = \{7, \{42\}\}/);
  nested.functions[0].ops[6]=op(6,'RETURN',2,2);
  assert.equal(program(nested).stats.nestedLists,0);
}
// Closed loop captures keep their mutable boxes. A lifetime that extends
// to return can use one lexical local shared with its child instead.
{
  const parent=make([op(0,'LOADN',0),op(1,'CLOSURE',1,0,0,null,1),[2,3,0,-1,'capture',257],
    op(3,'CLOSEUPVALS',0),op(4,'RETURN',1,2)]);
  parent.functions[0].stack=3;
  parent.functions.push({id:1,params:0,vararg:false,up:['n'],ops:[op(0,'GETUPVAL',0),op(1,'RETURN',0,2)]});
  const shared=program(parent);
  assert.equal(shared.stats.lexicalCells,1);
  assert.match(shared.text,/return shared0_0/);
  parent.functions[0].ops.splice(4,1,op(4,'LOADN',0,0,0,null,7),op(5,'RETURN',1,2));
  const closed=program(parent);
  assert.equal(closed.stats.lexicalCells,0);
  assert.match(closed.text,/r0 = \{r0\[1\]\}/);
}
// Only a single matching observed string can become a field in the
// preview. Neither specialized values nor comments enter either export.
{
  const plan=make([op(0,'GETGLOBAL',0,0,0,'"objects"'),op(1,'CLOSURE',1,0,0,null,1),
    op(2,'CALL',1,1,2),op(3,'GETTABLE',1,0,1),op(4,'MOVE',2,1),op(5,'RETURN',1,3)]);
  plan.functions.push({id:1,params:0,vararg:false,up:[],ops:[op(0,'GETGLOBAL',0,0,0,'"key"'),op(1,'RETURN',0,2)]});
  const project=(names,ret=1)=>{
    const calls=names.map((v,tick)=>({proto:0,pc:2,target:1,ret,argc:0,retc:1,results:[v],tick}));
    return program(plan,null,0,true,null,{calls,sites:new Map([['0/2',{examples:calls}]]),links:[]});
  };
  const single=project(['"byte"']);
  assert.match(single.decoded,/r0\.byte/);
  assert.doesNotMatch(single.text+single.replay,/\.byte/);
  assert.equal(single.replay,program(plan).replay);
  const multi=project(['"byte"','"sub"']);
  assert.match(multi.decoded,/observed: "byte", "sub"/);
  assert.doesNotMatch(multi.decoded,/r0\.byte/);
  assert.equal(project(['"byte"'],0).decoded,undefined);
  assert.equal(project(['"byte"\nprint(1)']).decoded,undefined);
}
console.log('Nested constructors, capture lifetimes and decoded field previews passed');
// The original program still fails. The separate copy must stop just
// before a witnessed call on a module, never invoke a method by name.
{
  const extract=vm.runInNewContext(js+';returnedTableProgram');
  const body=[op(0,'CALL',0,1,2),op(1,'GETVARARGS',1,0),op(2,'CALL',0,0,0),op(3,'RETURN',0,0)];
  body[3][2]=0;
  const index={root:1,info:()=>({words:4}),block:id=>({ops:id===1?body:[op(0,'RETURN',3,2)]})};
  const code={text:'local r0\nr0 = factory()\nreturn r0(...)',replay:'local r0 r0 = factory() return r0(...)'};
  const site={proto:1,pc:2,register:0,operation:'call',operand:'plain_table',definition:'call_result',
    definition_pc:0,returned_by:{proto:0,pc:0,count:1},table_entries:3,function_entries:1};
  const m=extract(index,code,site);
  assert.equal(m.text,'local r0\nr0 = factory()\nreturn r0');
  assert.equal(m.replay,'local r0 r0 = factory() return r0');
  assert.ok(code.text.endsWith('r0(...)'));
  for(const patch of [{operation:'index'},{operand:'nil'},{pc:1},{function_entries:0},
      {returned_by:{proto:0,pc:0,count:2}},{definition:'move'}])
    assert.equal(extract(index,code,{...site,...patch}),undefined);
  assert.equal(extract({...index,prior:true},code,site),undefined);
  body[1]=op(1,'CALL',1,1,0);
  assert.equal(extract(index,code,site),undefined);
}

// A factory returns a cache-backed lookup. The two paths through the
// decoder include a negative modulo and a trailing multret argument.
{
  const aux=(x,n)=>{x[9]=n;return x;};
  function lookup(edit=()=>{}){
    const parent=[op(0,'LOADNIL',0),op(1,'CLOSURE',1,0,0,null,1),op(2,'CALL',1,1,2),
      op(3,'MOVE',0,1),op(4,'GETGLOBAL',1,0,0,'"sink"'),
      op(5,'MOVE',2,0),op(6,'LOADK',3,0,0,-1),op(7,'CALL',2,2,2),
      op(8,'MOVE',3,0),op(9,'LOADK',4,0,0,0),op(10,'CALL',3,2,0),
      op(11,'CALL',1,0,2),op(12,'RETURN',1,2)];
    const factory=[op(0,'NEWTABLE',0),op(1,'NEWTABLE',1),op(2,'LOADK',2,0,0,'"a"'),
      op(3,'LOADK',3,0,0,'"b"'),aux(op(4,'SETLIST',1,2,3),1),
      op(5,'CLOSURE',2,0,0,null,2),[6,7,0,-1,'capture',1],[7,8,0,-1,'capture',2],op(8,'RETURN',2,2)];
    const leaf=[op(0,'GETUPVAL',2),op(1,'GETTABLE',1,2,0),op(2,'LOADNIL',2),
      aux(op(3,'JUMPIFEQ',1,0,0,null,1),2),op(4,'RETURN',1,2),op(5,'GETUPVAL',2,1),
      op(6,'LOADK',3,0,0,2),op(7,'MOD',3,0,3),op(8,'LOADK',4,0,0,1),
      op(9,'ADD',3,3,4),op(10,'GETTABLE',1,2,3),
      op(11,'GETUPVAL',2),op(12,'SETTABLE',1,2,0),op(13,'RETURN',1,2)];
    edit(parent,factory,leaf);
    const all=[parent,factory,leaf];
    return program(null,{root:0,ids:()=>all.keys(),info:id=>({id,params:id===2?1:0,
      sites:all[id].length,upCount:id===2?2:0,childCount:id===2?0:1}),
      bindings:id=>({children:id===2?[]:[id+1],up:id===2?['cache','data']:[]}),
      block:id=>({ops:all[id]})});
  }
  const decoded=lookup();
  assert.equal(decoded.stats.restoredStrings,2);
  assert.doesNotMatch(decoded.text,/function/);
  assert.match(decoded.text,/"b"[\s\S]*"a"/);
  for(const edit of [
    (p,f,l)=>{l[12][7]=3;}, // Different cache key
    (p,f,l)=>{l[6]=op(6,'GETGLOBAL',3,0,0,'"divisor"');},
    (p,f,l)=>{l[6][10]=0;},
    (p,f,l)=>{l[7][4]='DIV';}, // Fractional array index
    (p,f)=>{f[6][5]=257;}, // Mutable capture
    p=>{p[9]=op(9,'MOVE',4,0);}, // Closure escapes as an argument
    p=>{p[12]=op(12,'RETURN',0,2);},
  ])assert.equal(lookup(edit).stats.restoredStrings,0);
}
