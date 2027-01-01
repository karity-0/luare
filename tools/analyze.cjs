// Read the adapter's JSON over stdin. Only repository assets are compiled.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const js=['trace_ir','lua53_ir','vm_flow','execution','analysis'].map(f=>fs.readFileSync(path.join(__dirname,'../ui',f+'.js'),'utf8')).join('\n');
const api=vm.runInNewContext(js+'\n;Analysis');
const {reports,context}=JSON.parse(fs.readFileSync(0,'utf8'));
const result=api.compare(reports,context);
for(const run of result.runs){
  run.candidate=run.render?.blocks.map(b=>b.text).join('\n');
  delete run.render;
}
console.log(JSON.stringify({context,...result}));
