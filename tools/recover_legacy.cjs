// Only repository assets are compiled. Pass the worker's plan as data.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const src=['trace_ir','lua53_ir'].map(name=>
  fs.readFileSync(path.join(__dirname,'../ui',name+'.js'),'utf8')).join('\n');
const recover=vm.runInNewContext(src+'\n;recoverLua53');
const program=recover(JSON.parse(fs.readFileSync(0,'utf8')));
process.stdout.write(program.replay||program.text);
