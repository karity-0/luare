// Only the checked-in fixtures are round-tripped by measure.py.
const fs=require('node:fs'), vm=require('node:vm'), readline=require('node:readline');
const files=['trace_ir','vm_flow','execution'];
if(process.argv.includes('--combined')) files.push('analysis');
const api=vm.runInNewContext(files.map(f=>fs.readFileSync('ui/'+f+'.js','utf8')).join('\n')+
  '\n;({decompileTrace,renderVMFlow,inspect:typeof Analysis==="object"?Analysis.inspect:null})');
const input=readline.createInterface({input:process.stdin});
input.on('line',line=>{
  const {rows,context,collect}=JSON.parse(line);
  if(collect){
    global.gc();
    console.log(JSON.stringify(process.memoryUsage()));
    return;
  }
  const t=performance.now();
  const view=api.inspect?.(rows,context);
  const printed=view?view.render:api.decompileTrace(rows);
  const code=printed?.blocks?.map(x=>x.text).join('\n')||null;
  const candidate=!!api.renderVMFlow(rows);
  const ms=performance.now()-t;
  console.log(JSON.stringify({ms,code,candidate,rss:process.memoryUsage().rss,
    issues:view?.diagnostics.map(x=>x.kind),mapped:view?.sites.filter(x=>x.sid).length,
    partial:view?.partial,stage:view?.stages,observations:view?.order.length}));
});
