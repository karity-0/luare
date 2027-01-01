// Project the exact same recordings through each checkout. Never run Luau here.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const [root,dir,version]=process.argv.slice(2);
const js=['trace_ir',...(version==='after'?['lua53_ir']:[]),'vm_flow','execution','analysis','control']
  .map(f=>fs.readFileSync(path.join(root,'ui',f+'.js'),'utf8')).join('\n');
const api=vm.runInNewContext(js+`
;({Analysis,executionBlocks,renderVMFlow,projectVM,readableTrace,liftTraceIR,renderTraceIR,decompileTrace,
  recoverProgram:typeof recoverProgram==='function'?recoverProgram:null,
  openTraceIndex:typeof openTraceIndex==='function'?openTraceIndex:null})`);
const read=file=>JSON.parse(fs.readFileSync(path.join(dir,file+'.json'),'utf8'));
const ctx=read(version+'-context'),out={};
const show=blocks=>blocks?.map(b=>b.text).join('\n')||'';
const lines=blocks=>show(blocks).split('\n').length;
const linked=items=>[items.filter(x=>x.sid).length,items.length];
for(const [key,rows] of Object.entries(read('rows'))){
  const machine=/^(machine|other-vm)\/|^legacy\/machine-/.test(key);
  const samples=[];
  let r,view,flow;
  const rounds=key.startsWith('large/')?3:11;
  for(let i=0;i<rounds;i++){
    const start=performance.now();
    r=api.Analysis.inspect(rows,ctx[key]);
    flow=machine&&api.renderVMFlow(rows);
    view=machine?api.projectVM(flow,rows):r.render;
    if(i>=2)samples.push(performance.now()-start);
  }
  const code=show(view?.blocks);
  const ms=samples.sort((a,b)=>a-b)[samples.length>>1];
  const g=r.definitions,inputs=g?.nodes.flatMap(n=>n.inputs)||[];
  const entry=out[key]={code,ms,partial:!!(view?.partial||view?.holes||r.stages.render==='conflicting'),
    issues:r.diagnostics.map(d=>d.kind),mapped:linked(r.mapped),sites:linked(r.sites),
    parts:r.parts?.pieces.length||0,inputs:inputs.length,unlinked:inputs.filter(x=>x.from===null&&
      x.merge===undefined&&x.origin!=='parameter').length,merges:g?.merges?.length||0,
    checks:r.checks?.checked,vm:!!flow,returnPaths:g?.slices?.filter(x=>g.nodes[x.sink].op==='RETURN'&&
      x.roots.length&&!x.gaps.length&&!x.truncated).length||0};
  // Exercise the whole-program path even where the normal renderer
  // succeeds first. Keep its replay separate from the existing score.
  const tail=rows.at(-1);
  if(version==='after'&&tail.event==='return'){
    const index=tail.ir_index?api.openTraceIndex(tail.ir_index):null;
    const candidate=api.recoverProgram(tail.static_ir,index,rows[0].optimization);
    entry.program={code:candidate.text,partial:false};
    entry.replay={code:candidate.replay||'',partial:false};
  }
  if(key.startsWith('general/')){
    entry.observed={code:show(api.decompileTrace(rows)?.blocks)};
    entry.static={code:''};
    try{
      entry.static.code=show(api.renderTraceIR(api.liftTraceIR(rows.at(-1).static_ir,true),rows));
    }catch(error){
      entry.static.issue=error.message;
    }
  }
  if(key==='general/loop-fn'&&version==='after'){
    const i=view.blocks.findIndex(x=>x.text.includes('return i + x'));
    const source=ctx[key].statements.find(x=>x.id===r.mapped[i]?.sid);
    if(!source?.text.includes('function()'))throw Error('Closure return linked to caller');
  }
  if(key.startsWith('display/')){
    const detail=api.executionBlocks(rows);
    entry.detail=show(detail);
    entry.detailLines=lines(detail);
    entry.expanded=lines(api.executionBlocks(rows,false,true));
    entry.trace=show(api.executionBlocks(rows,true));
    const hidden=new Set(['calculation','condition','condition_limit','step','branch_summary','line_summary','call_summary']);
    entry.clean=show(api.readableTrace(rows.filter(r=>!hidden.has(r.event)),new WeakMap(),rows));
    entry.recovered=r.parts?.pieces;
  }
}
fs.writeFileSync(path.join(dir,version+'.json'),JSON.stringify(out));
