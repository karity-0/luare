// Offline projections. Only the repository's own JS is loaded as code.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const {performance}=require('node:perf_hooks');
const [root,dir]=process.argv.slice(2);
const scripts=['trace_ir','lua53_ir','execution','vm_flow','analysis'].map(f=>path.resolve(root,'ui',f+'.js'));
const js=scripts.filter(f=>fs.existsSync(f)).map(f=>fs.readFileSync(f,'utf8')).join('\n');
const api=vm.runInNewContext(js+'\n;({liftTraceIR,renderTraceIR,decompileTrace,renderVMFlow,projectVM,'+
  'analyze:typeof Analysis==="undefined"?null:Analysis.inspect,'+
  'opt:typeof optimizeTraceIR==="undefined"?null:optimizeTraceIR,'+
  'join:typeof joinTracePlan==="undefined"?null:joinTracePlan})');
const out={};
const code=view=>view?.blocks?.map(b=>b.text).join('\n')||'';
function evaluate({rows,context,group,features}){
  const times={},heap={},errors={},views={},info={group,features,views,times,heap,errors};
  const measure=(key,fn)=>{
    const start=performance.now(),mem=process.memoryUsage().heapUsed;
    try{return fn();}
    catch(e){errors[key]=e.message;return null;}
    finally{times[key]=performance.now()-start;heap[key]=Math.max(0,process.memoryUsage().heapUsed-mem);}
  };
  const last=rows.at(-1),ir=last.trace_ir,plan=last.static_ir;
  info.nodes=ir?.functions.reduce((n,f)=>n+f.ops.length,0)||0;
  info.gaps=ir?.functions.reduce((n,f)=>n+f.ops.filter(x=>x.length===4&&!(x[0]===0&&f.vararg)).length,0)||0;
  info.mapped=context?.statements.filter(s=>s.bytes).length;
  info.statements=context?.statements.length;
  info.effects=measure('C',()=>rows.filter(r=>['output','call','write','return','error'].includes(r.event)).map(r=>r.code));
  const raw=rows.slice();raw[raw.length-1]={...last,static_ir:null};
  views.E=measure('E',()=>code(api.decompileTrace(raw)));
  const flow=measure('F',()=>api.renderVMFlow(rows));
  info.vm=!!flow;
  if(flow){
    info.transfers=flow.graph.transfers?.length;
    info.fragment=flow.graph.steps.some(s=>s.effects?.some(e=>e.numeric));
    views.F=measure('projection',()=>code(api.projectVM(flow,rows)));
  }
  if(plan)views.I=measure('I',()=>api.renderTraceIR(api.liftTraceIR(plan,true),rows).map(b=>b.text).join('\n'));
  const view=api.analyze?measure('J',()=>api.analyze(rows,context)):measure('J',()=>api.decompileTrace(rows));
  info.stages=view?.stages;
  info.reason=view?.diagnostics?.map(d=>d.kind);
  const render=api.analyze?view?.render:view;
  views.J=code(render);
  info.holes=render?.holes;
  info.conditions=view?.order?.length;
  info.sites=view?.sites?.length;
  if(flow){
    views.host=views.J;
    views.J=views.F||'';
  }
  if(view?.definitions){
    info.defs=view.definitions.nodes.length;
    info.linked=view.definitions.nodes.flatMap(n=>n.inputs).filter(r=>r.from!==null).length;
    info.unknown=view.definitions.unresolved.length;
  }
  if(ir){
    const joined=api.join&&plan?measure('join',()=>api.join(ir,plan)):null;
    const lifted=measure('lift',()=>api.liftTraceIR(joined||ir,joined?'combined':false));
    if(lifted){
      info.values=lifted.values.length;
      views.G=measure('render',()=>api.renderTraceIR(lifted,rows).map(b=>b.text).join('\n'));
      if(api.opt){
        const opt=measure('optimize',()=>api.opt(lifted));
        info.optimizations=opt.stats;
        {
          const show=x=>api.renderTraceIR(x,rows).map(b=>b.text).join('\n');
          for(const name of Object.keys(opt.stats)){
            const flags=Object.fromEntries(Object.keys(opt.stats).map(k=>[k,k===name]));
            const once=api.opt(lifted,flags);
            views[name]=show(once);
            if(views[name]!==show(api.opt(once,flags)))throw Error('unstable '+name);
          }
          if(show(opt)!==show(api.opt(opt)))throw Error('unstable pipeline');
        }
        const noBranch=rows.map(x=>['condition','branch_summary'].includes(x.event)?{event:'omitted',seq:x.seq}:x);
        const masked=measure('noBranches',()=>api.analyze(noBranch,context));
        info.maskedConditions=masked?.order?.length;
        views.noBranches=flow?code(api.projectVM(api.renderVMFlow(noBranch),noBranch)):code(masked?.render);
      }
    }
  }
  info.irBytes=Buffer.byteLength(JSON.stringify(ir||null));
  info.projectionBytes=Buffer.byteLength(JSON.stringify(view||null));
  return info;
}
for(const file of fs.readdirSync(dir).filter(x=>x.endsWith('.json')).sort()){
  const data=JSON.parse(fs.readFileSync(path.join(dir,file),'utf8'));
  out[data.name]=evaluate(data);
}
fs.writeFileSync(dir+'/projection.txt',JSON.stringify({out,rss:process.resourceUsage().maxRSS}));
const all=Object.entries(out);
console.log(dir,all.length,'candidates',all.filter(([k,x])=>x.views.J).length,'VM',all.filter(([k,x])=>x.vm).map(([k])=>k));
console.log('empty',all.filter(([k,x])=>!x.views.J).map(([k,x])=>[k,x.errors,x.reason]));
