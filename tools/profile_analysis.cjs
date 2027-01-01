// Profile only a directory of measure.py --dump outputs. Never evaluate guest text.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const dir=process.argv[2];
const api=vm.runInNewContext(['trace_ir','lua53_ir','execution','vm_flow','analysis'].map(
  f=>fs.readFileSync(path.join(__dirname,'../ui',f+'.js'),'utf8')).join('\n')+
  '\n;({decompileTrace,parseVMTape,Analysis,decodeExecution})');
const runs=fs.readdirSync(dir).filter(f=>f.endsWith('.jsonl')).sort().map(f=>
  fs.readFileSync(path.join(dir,f),'utf8').trim().split('\n').map(JSON.parse));
const stages={
  project:r=>api.decompileTrace(r),
  structure:r=>{const ir=r.at(-1).trace_ir;if(ir)api.Analysis.validate(ir);},
  tape:r=>api.decodeExecution(r),
  vm:r=>api.parseVMTape(r.at(-1).vm_ir),
  integrated:r=>api.Analysis.inspect(r)
};
for(const [name,fn] of Object.entries(stages)){
  let times=[];
  for(let pass=0;pass<12;pass++){
    const start=performance.now();
    for(const rows of runs)fn(rows);
    if(pass>=2)times.push((performance.now()-start)/runs.length);
  }
  times.sort((a,b)=>a-b);
  console.log(name,((times[4]+times[5])/2).toFixed(4),'ms per report');
}
