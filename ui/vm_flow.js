// Distinguish the host instruction address from a candidate interpreter PC.
// No opcode dictionary: infer dispatch from a repeated read -> decision/call.
const vmBitOps=new Set(['bit32.bxor','bit32.band','bit32.bor','bit32.lshift','bit32.rshift','bit32.lrotate','bit32.rrotate']);
function observedVMNumber(op,a,b){
  switch(op){
    case '+':return a+b;
    case '-':return a-b;
    case '*':return a*b;
    case '/':return a/b;
    case '//':return Math.floor(a/b);
    case '%':return a-Math.floor(a/b)*b;
    case '^':return a**b;
    case 'bit32.bxor':return (a^b)>>>0;
    case 'bit32.bor':return (a|b)>>>0;
    case 'bit32.band':return (a&b)>>>0;
    case 'bit32.lshift':return b>=0&&b<32?(a<<b)>>>0:NaN;
    case 'bit32.rshift':return b>=0&&b<32?a>>>b:NaN;
    case 'bit32.lrotate':return ((a<<b)|(a>>>(32-b)))>>>0;
    case 'bit32.rrotate':return ((a>>>b)|(a<<(32-b)))>>>0;
  }
}
function vmLiteral(v){
  return Object.is(v,-0)?'-0':String(v);
}

function formatVMCalculation(op,a,b){
  if(vmBitOps.has(op))return op+'('+a+', '+b+')';
  if(op==='^'&&a.startsWith('-'))a='('+a+')';
  return '('+a+' '+op+' '+b+')';
}

// Validate each operand against its consumer before constructing the tree.
// The expression contains only numbers, indexed numeric reads and known ops.
function vmOperand(nodes,step,until,id,expected,depth=0,floor=step.fetch.id){
  if(!Number.isFinite(expected)||depth>5)return null;
  if(!id)return {value:expected};
  const n=nodes[id];
  if(!n||id<floor||id>=until)return null;
  if(n.op==='fetch'||n.op==='field'||n.op==='buffer'){
    if(!Object.is(n.value,expected))return null;
    if(n.op==='buffer'||n.x===step.fetch.id)return {value:expected};
    if(step.writes.length>256||step.writes.some(w=>w.id>id&&w.id<until&&w.table===n.table&&w.key===n.key))return null;
    return {value:expected,read:n};
  }
  if(!Array.isArray(n.value)||n.value.length!==2||!n.value.every(Number.isFinite))return null;
  if(vmBitOps.has(n.op)&&!n.value.every(Number.isSafeInteger))return null;
  if(!Object.is(observedVMNumber(n.op,...n.value),expected))return null;
  const a=vmOperand(nodes,step,until,n.x,n.value[0],depth+1,floor);
  const b=vmOperand(nodes,step,until,n.y,n.value[1],depth+1,floor);
  return a&&b?{op:n.op,a,b,value:expected,producer:n}:null;
}

function vmSlot(n){return 't'+n.table+'['+n.key+']';}

function numericVMWrite(nodes,step,store){
  const expr=vmOperand(nodes,step,store.id,store.x,store.value);
  if(!expr)return null;
  let refs=0;
  function render(n){
    if(n.read){refs++;return vmSlot(n.read);}
    if(!n.op)return vmLiteral(n.value);
    return formatVMCalculation(n.op,render(n.a),render(n.b));
  }
  return {rhs:render(expr),refs};
}


// Keep operand order and actual intermediate values (as in dispatch_index.ordered).
// Stop at the previous fetch: a recurrence is not part of address conversion.
function addressInputs(fetch,previous,nodes,math){
  const ops=[];
  // Check each producer against the observed operand, including after
  // register reuse. Do not invert a transformation to guess a logical PC.
  let n=nodes[fetch.y], expected=fetch.key;
  while(n&&n.id>previous&&ops.length<8&&math.has(n.op)){
    if(!n.value.every(Number.isSafeInteger)||observedVMNumber(n.op,...n.value)!==expected)break;
    const left=nodes[n.x],right=nodes[n.y];
    if(left&&right)break;
    ops.unshift({op:n.op,pc:n.pc,args:n.value,side:right?1:0});
    expected=n.value[right?1:0];
    n=left||right;
  }
  return ops;
}
function parseVMTape(tape){
  if(tape?.version!==1||!Array.isArray(tape.nodes)||tape.nodes.length>8192)return null;
  const parents=new Map();
  const nodes=[null], sites=new Map(), math=new Set(['+','-','*','/','%','^','//']);
  for(const name of vmBitOps)math.add(name);
  const conditions=new Map(Object.entries({truth:'',false:'not',eq:'==',ne:'~=',lt:'<',le:'<=',nlt:'not <',nle:'not <='}));
  const scalar=v=>v===null||typeof v==='boolean'||Number.isFinite(v)||
    typeof v==='string'&&v.length<=642&&/^"(?:[^"\\\x00-\x1f\u2028\u2029]|\\(?:[\\nrt"]|\d{3}))*"$/.test(v)||
    Array.isArray(v)&&(v.length===0||v.length===2&&['table','fn'].includes(v[0])&&Number.isSafeInteger(v[1]));
  for(const raw of tape.nodes){
    if(!Array.isArray(raw)||raw.length!==12)return null;
    const [proto,pc,frame,before,op,table,key,value,x,y,z,jump]=raw;
    if(![proto,pc,frame,before,table,key,x,y,z,jump].every(n=>Number.isSafeInteger(n)&&n>=0)||
       [x,y,z].some(n=>n>=nodes.length)||typeof op!=='string'||jump>2)return null;
    const pair=math.has(op)||conditions.has(op);
    if(pair?!(Array.isArray(value)&&value.length===2&&value.every(scalar)):!scalar(value))return null;
    const n={id:nodes.length,proto,pc,frame,before,op,table,key,value,x,y,z,jump};
    // Only join helper invocations when a witnessed direct caller, call
    // site and callee agree. Recursion and other threads retain separate IDs.
    const call=nodes.at(-1);
    if(op==='enter'&&call?.op==='call'&&call.frame===table&&call.value?.[0]==='fn'&&call.value[1]===proto)
      parents.set(frame,{owner:table,pc:call.pc});
    nodes.push(n);
    if((op==='fetch'||op==='buffer')&&table>0){
      const caller=parents.get(frame);
      const site=[caller?.owner??frame,caller?.pc??-1,proto,pc,table].join('/');
      if(!sites.has(site))sites.set(site,[]);
      sites.get(site).push(n);
    }
  }
  if(Array.isArray(tape.formats)&&tape.formats.length<=8192){
    for(const pair of tape.formats){
      if(!Array.isArray(pair)||pair.length!==2||!Number.isSafeInteger(pair[0])||
         !['i8','u8','i16','u16','i32','u32','f32','f64'].includes(pair[1]))continue;
      const n=nodes[pair[0]];
      if(n&&(n.op==='buffer'||n.op==='bufferStore'))n.type=pair[1];
    }
  }
  vmTextDefinitions(tape,nodes);
  return {nodes,parents,sites,math,conditions};
}

function liftVMFlow(tape,parsed=parseVMTape(tape)){
  if(!parsed)return [];
  const {nodes,parents,sites,math,conditions}=parsed;
  const groups=[...sites.values()].filter(g=>g.length>=3&&new Set(g.map(f=>f.key)).size>=3)
    .sort((a,b)=>b.length-a.length).slice(0,24);
  const candidates=[];
  for(const group of groups){
    const first=group[0], steps=[], edges=new Map(), seen=new Set(), tests=new Set(), handlers=new Set();
    const helper=group.some(n=>n.frame!==first.frame);
    const owner=helper?parents.get(first.frame)?.owner:first.frame;
    let votes=0,indirect=0,linked=0,computed=0;
    for(const [i,fetch] of group.entries()){
      const next=group[i+1], deps=new Set([fetch.id]), ops=[], dispatch=[], branches=[], writes=[];
      const step={fetch,address:fetch.key,next:next?.key,ops,dispatch,branches,writes};
      step.addressOps=addressInputs(fetch,i?group[i-1].id:0,nodes,math);
      for(let j=fetch.id+1;j<(next?.id||nodes.length);j++){
        const n=nodes[j];
        if(n.op==='return'&&n.frame===owner)break;
        ops.push(n);
        const dep=deps.has(n.x)||deps.has(n.y)||(n.z&&deps.has(n.z));
        if(dep&&(math.has(n.op)||n.op==='field'||n.op==='fetch'||n.op==='buffer'||n.op==='store'))deps.add(n.id);
        if(conditions.has(n.op)&&n.jump!==2){
          if(dep){dispatch.push(n);tests.add(n.proto+'/'+n.pc);}
          else if(n.x||n.y||!['truth','false'].includes(n.op))branches.push(n);
        }
        if(n.op==='store')writes.push(n);
        if(n.op==='call'&&deps.has(n.x)&&n.value?.[0]==='fn'){
          const start=nodes[j+1];
          if(start?.op==='enter'&&start.table===n.frame&&start.proto===n.value[1]){
            step.handler=start.proto;
            handlers.add(start.proto);
            dispatch.push(n);
          }
        }
      }
      if(dispatch.length)votes++;
      if(next){
        if(next.y&&next.y>=fetch.id&&(!math.has(nodes[next.y].op)||addressInputs(next,fetch.id,nodes,math).length))linked++;
        if(deps.has(next.y))computed++;
        step.back=seen.has(next.key)||next.key===fetch.key;
        const key=fetch.key+'/'+next.key;
        if(!edges.has(key))edges.set(key,{from:fetch.key,to:next.key,count:0});
        edges.get(key).count++;
        if(i&&next.key-fetch.key!==group[1].key-first.key)indirect++;
      }
      seen.add(fetch.key);
      steps.push(step);
    }
    // Require data-dependent dispatch AND evidence of a PC update. A plain
    // array scan with one filter or a list of callback values is insufficient.
    const viaHandlers=handlers.size>=2&&steps.some(s=>s.ops.some(n=>n.op==='return'&&
      n.proto===s.handler&&n.frame!==first.frame&&n.value===s.next));
    const stateful=tests.size>=3&&steps.filter(s=>s.writes.some(w=>w.table!==first.table)).length>=2;
    if(votes*2<steps.length||votes<3||
       !(viaHandlers||tests.size>=2&&linked>=2&&(indirect||computed||stateful)))continue;
    // Preserve storage identity across banks. Only link checked matching
    // writes, and never coalesce equal slot numbers from different tables.
    const banks=new Map(), transfers=[];
    for(const step of steps)for(const w of step.writes){
      const pending=[w.x], visited=new Set();
      while(pending.length&&visited.size<32){
        const n=nodes[pending.pop()];
        if(!n||visited.has(n.id))continue;
        visited.add(n.id);
        if(math.has(n.op)){pending.push(n.x,n.y);continue;}
        if(!['fetch','field'].includes(n.op)||n.table===first.table)continue;
        const prior=nodes[n.z];
        if(!prior||prior.op!=='store'||prior.table!==n.table||prior.key!==n.key)continue;
        transfers.push({from:n.id,store:prior.id,to:w.id,pc:step.address});
        for(const slot of [n,w]){
          if(!banks.has(slot.table))banks.set(slot.table,new Set());
          banks.get(slot.table).add(slot.key);
        }
      }
    }
    // A linear event queue can also dispatch and write fields. Without a
    // non-linear PC, require evidence of a subsequent read of stored state.
    if(!viaHandlers&&!indirect&&!computed&&!transfers.length)continue;
    const saved=new Map(), boundaries=[];
    for(let i=0;i<steps.length;i++){
      const step=steps[i];
      for(const w of step.writes){
        const v=nodes[w.x];
        if(v?.op==='+'&&v.id>step.fetch.id&&v.value[0]===step.address&&
          Number.isSafeInteger(v.value[1])&&v.value[1]!==0&&w.value===step.address+v.value[1]&&
          step.next!==w.value)saved.set(w.id,i);
      }
      const load=nodes[group[i+1]?.y];
      if(load?.op!=='fetch'||!saved.has(load.z)||load.value!==step.next)continue;
      const at=saved.get(load.z),store=nodes[load.z];
      if(at>=i||store.table!==load.table||store.key!==load.key||store.value!==load.value)continue;
      const span={call:at,entry:steps[at+1].address,leave:i,resume:step.next,store:store.id,load:load.id};
      if(boundaries.some(b=>b.call<at&&b.leave>=at))continue;
      boundaries.push(span);
      steps[at].call=span;step.leave=span;
    }
    candidates.push({first,helper,steps,banks,transfers,start:tape.start||1,last:tape.last,edges:[...edges.values()],boundaries,partial:!!tape.partial,
      distinct:seen.size, score:votes+computed*2+boundaries.length*4+handlers.size+(seen.size+edges.size)/2, nodes});
  }
  return candidates.sort((a,b)=>b.score-a.score);
}

function exploredTrace(rows){
  const added=rows.at(-1)?.exploration?.added;
  if(!Array.isArray(added)||!added.length||added.length>7)return null;
  const reports=[rows];
  for(const item of added){
    if(item?.profile_trial)continue;
    if(item?.trace_ir){
      const header={...rows[0],run_id:rows[0].run_id?rows[0].run_id+'/trial/'+item.trial:undefined};
      reports.push([header,{event:'return',trace_ir:item.trace_ir}]);
    }
  }
  try{return reports.length>1?mergeTraceCoverage(reports):null;}
  catch{return null;}
}

// A periodic stream need not be a fixed point. Compare only corresponding
// scalar writes to the very same cell in complete laps of this capture.
function vmPeriod(steps){
  if(steps.length<3||steps.some(s=>Array.isArray(s.fetch.value)))return null;
  const same=(a,b)=>a.address===b.address&&Object.is(a.fetch.value,b.fetch.value);
  const prefix=new Uint16Array(steps.length);
  for(let i=1,j=0;i<steps.length;i++){
    while(j&&!same(steps[i],steps[j]))j=prefix[j-1];
    if(same(steps[i],steps[j]))j++;
    prefix[i]=j;
  }
  const width=steps.length-prefix.at(-1);
  if(width*3>steps.length)return null;
  const laps=Math.floor(steps.length/width),changed=new Set(),compared=new Set();
  // Last fetch may have incomplete operations when the tape ends.
  for(let i=width;i<Math.min(laps*width,steps.length-1);i++){
    const current=steps[i].writes,prior=steps[i-width].writes;
    if(current.length!==prior.length)continue;
    for(const [j,w] of current.entries()){
      const p=prior[j];
      if(p.table!==w.table||p.key!==w.key||p.pc!==w.pc||p.proto!==w.proto||
         Array.isArray(w.value)||Array.isArray(p.value))continue;
      const cell='t'+w.table+'['+w.key+']';
      compared.add(cell);
      if(!Object.is(w.value,p.value))changed.add(cell);
    }
  }
  return {width,laps,changed,compared};
}

function renderVMFlow(rows){
  const endRow=rows.at(-1),captures=[];
  for(const [prior,tape] of [[false,endRow?.vm_ir],[true,endRow?.vm_evidence?.tape]]){
    if(!tape)continue;
    const samples=[tape,...(Array.isArray(tape.windows)?tape.windows.slice(0,4):[])];
    for(const [i,part] of samples.entries()){
      const graph=liftVMFlow(part)[0];
      if(!graph)continue;
      if(prior||samples.length>1||graph.start!==1)graph.partial=true;
      graph.period=vmPeriod(graph.steps);
      if(!prior&&Array.isArray(part.effects))graph.bindings=vmEventBindings(part,graph.nodes,rows);
      captures.push({graph,prior,index:i+1,total:samples.length});
    }
  }
  if(!captures.length)return null;
  // A complete observed run takes precedence over any separate worker.
  captures.sort((a,b)=>Number(a.graph.partial)-Number(b.graph.partial)||b.graph.score-a.graph.score);
  const blocks=[],budget=Math.floor(512*1024/captures.length);
  if(captures.length>1){
    blocks.push({row:rows[0],text:'-- VM flow · independent windows · IDs reset in each window'});
    for(const {graph:g,prior,index} of captures){
      const p=g.period;
      const cycle=p?' · period '+p.width+' × '+p.laps+' · changed cells '+p.changed.size+'/'+p.compared.size:'';
      blocks.push({row:rows[0],text:'-- '+(prior?'Retry':'Run')+' #'+index+' · ƒ'+g.first.proto+' @ '+g.first.pc+
        ' · '+g.steps.length+' fetches · '+g.distinct+' addresses · '+g.edges.length+' edges'+cycle});
    }
  }
  for(const capture of captures){
    for(const block of renderVMWindow(rows,capture,budget))blocks.push(block);
  }
  return {blocks,graph:captures[0].graph,captures};
}

function renderVMWindow(rows,{graph,prior,index,total},budget){
  const {first,steps,edges,nodes}=graph, blocks=[];
  const printed=new Set();
  let size=0;
  const emit=(n,text)=>{
    if(size>budget)return;
    size+=text.length+1;
    if(size>budget)text='-- Display limit reached for this window';
    blocks.push({row:prior||graph.partial?rows[0]:rows[n.before]||rows[0],text});
  };
  // Attach runtime nodes to matching host IR sites. Never share object IDs
  // across runs. Only union edges with the same host fetch site and at least
  // one identical scalar instruction at the same candidate address.
  const end=rows.at(-1), host=new Map();
  if(!prior&&Array.isArray(end.trace_ir?.functions)){
    for(const f of end.trace_ir.functions.slice(0,128)){
      if(!Array.isArray(f?.ops))continue;
      for(const op of f.ops.slice(0,8192))if(Array.isArray(op)&&op[2])host.set(f.id+'/'+op[0],op);
    }
  }
  for(const n of nodes.slice(1))n.host=host.get(n.proto+'/'+n.pc);
  const variants=new Map();
  graph.alternates=[];
  for(const edge of edges){
    if(!variants.has(edge.from))variants.set(edge.from,new Set());
    variants.get(edge.from).add(edge.to);
  }
  const added=end?.exploration?.added;
  if(!graph.partial&&Array.isArray(added)){
    const signatures=new Map(steps.filter(s=>!Array.isArray(s.fetch.value)).map(s=>[s.address,s.fetch.value]));
    for(const alt of added.slice(0,7)){
      if(alt?.profile_trial)continue;
      const peer=liftVMFlow(alt?.vm_ir).find(g=>g.first.pc===first.pc&&g.first.proto===first.proto);
      if(!peer||peer.partial||peer.start!==1||alt.vm_ir.windows?.length)continue;
      const common=peer.steps.filter(s=>signatures.has(s.address));
      if(!common.length||!common.every(s=>signatures.get(s.address)===s.fetch.value))continue;
      graph.alternates.push(peer);
      for(const edge of peer.edges)if(variants.has(edge.from))variants.get(edge.from).add(edge.to);
    }
  }
  graph.successors=variants;
  const slot=n=>(n.op==='buffer'?'buffer':'t')+n.table+'['+n.key+']';
  const show=v=>Array.isArray(v)?v.length?(v[0]==='fn'?'fn':'t')+v[1]:'?':v===null?'nil':String(v);
  const math=new Set(['+','-','*','/','%','^','//']);
  const cmp=new Map([['eq','=='],['ne','~='],['le','<='],['lt','<'],['nle','<='],['nlt','<']]);
  const val=(id,v,step,depth=0)=>{
    const n=nodes[id];
    if(!n||depth>5||n.id<step.fetch.id)return show(v);
    if(vmBitOps.has(n.op))return n.op+'('+val(n.x,n.value[0],step,depth+1)+', '+val(n.y,n.value[1],step,depth+1)+')';
    if(math.has(n.op))return '('+val(n.x,n.value[0],step,depth+1)+' '+n.op+' '+val(n.y,n.value[1],step,depth+1)+')';
    if(n.op==='buffer')return show(n.value);
    if(n.op==='fetch'||n.op==='field')return n.x===step.fetch.id?show(n.value):slot(n);
    return show(v);
  };
  if(total>1||prior)emit(first,'\n-- '+(prior?'Retry':'Run')+' #'+index+' / '+total);
  if(prior)emit(first,'-- Separate worker · no links to the displayed activity');
  emit(first,'-- VM candidate · host ƒ'+first.proto+' @ '+first.pc+' · '+steps.length+' steps · '+edges.length+
    ' edges'+(graph.partial?' · truncated':'')+' · observed path only');
  if(graph.last)emit(first,'-- capture '+graph.start+'–'+graph.last+ ' · '+graph.distinct+' addresses');
  if(graph.period){
    const p=graph.period;
    emit(first,'-- Repeated addresses and scalar reads · period '+p.width+' × '+p.laps+' full laps');
    if(p.compared.size)emit(first,'-- Changed cells among comparable scalar writes: '+p.changed.size+'/'+p.compared.size+
      (p.changed.size?' · '+[...p.changed].slice(0,12).join(', '):''));
  }
  if(graph.partial&&graph.period){
    // Show only calculations seen at the same position in every complete
    // lap. Gaps remain explicit because these are not standalone statements.
    const {width,laps}=graph.period,patterns=[];
    for(let i=0;i<width&&patterns.length<64;i++){
      const sample=steps[i];
      for(const [j,w] of sample.writes.entries()){
        const expr=numericVMWrite(nodes,sample,w);
        if(!expr?.refs)continue;
        let varying=false,matched=true;
        for(let k=1;k<laps;k++){
          const other=steps[i+k*width],next=other.writes[j];
          if(!next||other.writes.length!==sample.writes.length||next.table!==w.table||
             next.key!==w.key||next.proto!==w.proto||next.pc!==w.pc||
             numericVMWrite(nodes,other,next)?.rhs!==expr.rhs){matched=false;break;}
          if(!Object.is(next.value,w.value))varying=true;
        }
        if(matched&&varying)patterns.push('--   +'+i+'  pc '+sample.address+'   '+slot(w)+' = '+expr.rhs);
        if(patterns.length>=64)break;
      }
    }
    if(patterns.length){
      emit(first,'-- Recurring calculations · selected writes at offsets within each lap');
      for(const pattern of patterns)emit(first,pattern);
      emit(first,'-- Observed steps');
    }
  }
  if(graph.helper)emit(first,'-- instruction fetch via helper function');
  if(graph.banks.size>1)emit(first,'-- linked storage: '+[...graph.banks.keys()].slice(0,24).map(id=>'t'+id).join(', '));
  for(const [pc,targets] of variants)if(targets.size>1)
    emit(first,'-- pc '+pc+' → {'+[...targets].join(', ')+'} · observed successors');
  let depth=0;
  for(const s of steps){
    const pad='    '.repeat(depth);
    s.effects=[];
    const badge=s.handler!==undefined?' · handler ƒ'+s.handler:'';
    emit(s.fetch,pad+'-- pc '+s.address+'  '+slot(s.fetch)+' = '+show(s.fetch.value)+badge+
      (s.next===undefined?'':' → '+s.next+(s.back?' (revisited)':'')));
    if(s.addressOps.length&&size<budget){
      let formula;
      for(const {op,args,side} of s.addressOps){
        const parts=args.map(String);
        if(formula)parts[side]=formula;
        formula=vmBitOps.has(op)?op+'('+parts.join(', ')+')':'('+parts.join(' '+op+' ')+')';
      }
      if(s.addressOps.length>1||s.addressOps[0].op!=='+')
        emit(s.fetch,pad+'-- index '+formula+' → '+s.address);
    }
    for(const n of s.ops){
      if(n.op==='store'){
        const numeric=numericVMWrite(nodes,s,n);
        const rhs=numeric?.rhs??val(n.x,n.value,s);
        s.effects.push({kind:'store',node:n,target:slot(n),rhs,numeric:!!numeric});
        emit(n,pad+slot(n)+' = '+rhs+(rhs===show(n.value)?'':'  -- '+show(n.value)));
      }else if(!graph.partial&&n.op==='call'&&n.value?.[0]!=='fn'&&rows[n.before]?.event==='output'&&
               (!graph.bindings||graph.bindings.get(n.id)?.row===rows[n.before])&&!printed.has(n.before)){
        printed.add(n.before);
        const output=rows[n.before].code;
        const origin=nodes[n.y];
        const known=origin&&['fetch','field'].includes(origin.op)&&Number.isFinite(origin.value)&&
          (output==='print('+origin.value+')'||output==='warn('+origin.value+')');
        const text=known?output.slice(0,output.indexOf('(')+1)+slot(origin)+')':output;
        s.effects.push({kind:'output',node:n,text,source:known?origin:null});
        emit(n,pad+output);
      }else if(s.branches.includes(n)){
        const test=val(n.x,n.value[0],s)+(cmp.has(n.op)?' '+cmp.get(n.op)+' '+val(n.y,n.value[1],s):'');
        const inverted=['false','nlt','nle'].includes(n.op);
        const outcome=(n.jump===1)!==inverted;
        if(!s.tests)s.tests=[];
        const event=graph.partial?null:rows[n.before];
        const observed=event?.event==='condition'&&event.proto===n.proto&&event.pc===n.pc&&
          typeof event.predicate==='string'&&/^[A-Za-z_]\w* (?:==|~=|<|<=|>|>=) (?:true|false|nil|-?\d+)$/.test(event.predicate);
        s.tests.push({host:n.host,condition:n.id,outcome,inputs:[n.x,n.y],successor:s.next,
          label:observed?event.predicate:test,observed:!!observed,
          result:observed&&typeof event.result==='boolean'?event.result:outcome});
        emit(n,pad+'-- '+s.tests.at(-1).label+' → '+s.tests.at(-1).result);
      }
    }
    if(s.call){
      emit(s.fetch,pad+'-- possible call → pc '+s.call.entry+' · resume '+s.call.resume);
      depth=Math.min(16,depth+1);
    }
    if(s.leave){
      depth=Math.max(0,depth-1);
      emit(s.fetch,'    '.repeat(depth)+'-- possible return → pc '+s.leave.resume);
    }
  }
  return blocks;
}

// The native worker stores a quoted Luau byte string. Only decode its
// literal subset; never evaluate an expression or call a guest function.
function vmBytes(s){
  if(typeof s!=='string'||s.length<2||s.length>642||s[0]!=='"'||s.at(-1)!=='"')return null;
  let bytes='';
  for(let i=1;i<s.length-1;i++){
    const ch=s[i];
    if(ch==='\\'){
      if(++i>=s.length-1)return null;
      const escape=s[i];
      if(escape==='n')bytes+='\n';
      else if(escape==='r')bytes+='\r';
      else if(escape==='t')bytes+='\t';
      else if(escape==='\\'||escape==='"')bytes+=escape;
      else{
        const part=s.slice(i,i+3);
        if(!/^\d{3}$/.test(part)||Number(part)>255)return null;
        bytes+=String.fromCharCode(Number(part));i+=2;
      }
    }else{
      const cp=s.codePointAt(i);
      if(cp===34||cp<32||cp===127||(cp>=0xd800&&cp<=0xdfff)||
         (cp>=0x2028&&cp<=0x202e)||(cp>=0x2066&&cp<=0x2069))return null;
      if(cp<128)bytes+=ch;
      else{
        const encoded=encodeURIComponent(String.fromCodePoint(cp));
        for(let j=0;j<encoded.length;j+=3)bytes+=String.fromCharCode(parseInt(encoded.slice(j+1,j+3),16));
        if(cp>65535)i++;
      }
    }
    if(bytes.length>160)return null;
  }
  return bytes;
}

function vmTextResult(op,values){
  const args=values.map(v=>typeof v==='string'?vmBytes(v):Number.isSafeInteger(v)?v:null);
  if(args.includes(null))return null;
  const [s,a,b]=args;
  if(op==='concat')return args.join('');
  if(op==='string.char')return args.every(x=>Number.isInteger(x)&&x>=0&&x<=255)?String.fromCharCode(...args):null;
  if(typeof s!=='string')return null;
  if(op==='string.sub'&&(args.length===2||args.length===3)&&Number.isInteger(a)&&
      (b===undefined||Number.isInteger(b))){
    const from=Math.max(0,a<0?s.length+a:a-1);
    const to=b===undefined?s.length:Math.max(0,b<0?s.length+b+1:b);
    return s.slice(from,to);
  }
  if(op==='string.rep'&&args.length===2&&Number.isInteger(a)&&a>=0&&a<=160&&s.length*a<=160)return s.repeat(a);
  if(op==='string.format'){
    let result='',k=1;
    for(let j=0;j<s.length;j++){
      if(s[j]!=='%'){result+=s[j];continue;}
      const fmt=s[++j];
      if(fmt==='%')result+='%';
      else if(fmt==='s'&&typeof args[k]==='string')result+=args[k++];
      else if(fmt==='d'&&Number.isInteger(args[k]))result+=args[k++];
      else return null;
    }
    return k===args.length?result:null;
  }
  if(args.length!==1)return null;
  if(op==='string.reverse')return s.split('').reverse().join('');
  if(op==='string.lower')return s.replace(/[A-Z]/g,c=>c.toLowerCase());
  if(op==='string.upper')return s.replace(/[a-z]/g,c=>c.toUpperCase());
  return null;
}

function vmTextDefinitions(tape,nodes){
  if(!Array.isArray(tape.text_ops)||tape.text_ops.length>8192)return;
  for(const entry of tape.text_ops){
    if(!Array.isArray(entry)||entry.length!==3)continue;
    const [id,op,args]=entry;
    if(!Number.isSafeInteger(id)||nodes[id]?.op!=='text'||!Array.isArray(args)||
       !args.length||args.length>16||typeof op!=='string'||op.length>16)continue;
    if(args.some(p=>!Array.isArray(p)||p.length!==2||!Number.isSafeInteger(p[0])||p[0]<0||p[0]>=id))continue;
    const result=vmTextResult(op,args.map(p=>p[1]));
    if(result!==null&&result===vmBytes(nodes[id].value))nodes[id].text={op,args};
  }
}

// Split only the simple rendered argument grammar. Escapes and embedded
// commas in quoted strings cannot move a replacement to another argument.
function vmArguments(body){
  const args=[];
  let start=0,quoted=false;
  for(let i=0;i<body.length;i++){
    if(quoted&&body[i]==='\\'){i++;continue;}
    if(body[i]==='"')quoted=!quoted;
    if(!quoted&&body[i]===','){
      if(body[++i]!==' ')return null;
      args.push(body.slice(start,i-1));
      start=i+1;
    }
  }
  if(quoted)return null;
  args.push(body.slice(start));
  return args;
}


// Only explicit, strictly earlier object/table version IDs can add rows.
// Extend direct argument slices forward to their consumers, then add the
// producers of those consumers without following unrelated sibling uses.
function vmEventSlice(rows,direct,details){
  const bySeq=new Map(),known=new Set(direct.map(e=>e.row));
  const producers=new Set(['call','read','write','clone_member','table_new','table_write','table_partial','table_resume']);
  const consumers=new Set([...producers,'output','blocked']);
  for(const row of rows){
    const seq=row.seq;
    if(Number.isSafeInteger(seq)&&seq>0)bySeq.set(seq,bySeq.has(seq)?null:row);
  }
  const dependencies=new Map(),selected=new Set(known),partial=new Set();
  let edges=0;
  for(const row of rows){
    if(!consumers.has(row.event)||bySeq.get(row.seq)!==row||typeof row.code!=='string')continue;
    const deps=[];
    if(row.inputs_partial||row.clone_partial||row.event==='table_partial')partial.add(row);
    if(Array.isArray(row.inputs)){
      if(row.inputs.length>128)partial.add(row);
      for(const seq of row.inputs.slice(0,128)){
        if(++edges>65536){partial.add(row);break;}
        const source=bySeq.get(seq);
        if(!source||source.seq>=row.seq||!dependencies.has(source)||!producers.has(source.event)){
          partial.add(row);continue;
        }
        if(!deps.includes(source))deps.push(source);
      }
    }
    dependencies.set(row,deps);
    if(!deps.length)continue;
    const derived=deps.some(p=>known.has(p));
    if(derived)known.add(row);
    if(derived||row.event==='output'||row.event==='blocked'||row.external===true)
      selected.add(row);
  }
  const work=[...selected];
  while(work.length){
    const row=work.pop();
    for(const dep of dependencies.get(row)||[])if(!selected.has(dep)){
      selected.add(dep);work.push(dep);
    }
  }
  const sources=[];
  for(const row of selected){
    const deps=dependencies.get(row)||[];
    const info=deps.map(p=>'  #'+p.seq+'  '+p.code.slice(0,160)).join('\n');
    const head=details.get(row)||'Event '+row.seq+'\n'+row.code.slice(0,512);
    details.set(row,head+(info?'\nObject and table inputs\n'+info.slice(0,2048):'')+
      (partial.has(row)?'\nIncomplete input history':''));
    if(!dependencies.has(row))continue;
    sources.push(row);
  }
  return {sources,partial};
}



// Bind an observed event to a CALL by recorded identity, never by matching
// display text, adjacent sequence numbers alone or a value in another run.
function vmEventBindings(tape,nodes,rows){
  const bound=new Map();
  if(!Array.isArray(tape.effects)||tape.effects.length>8192)return bound;
  for(const link of tape.effects){
    if(!Array.isArray(link)||link.length<2||link.length>34)continue;
    const [seq,id,...args]=link;
    if(!Number.isSafeInteger(seq)||!Number.isSafeInteger(id)||seq<2||seq>=rows.length)continue;
    const row=rows[seq-1],call=nodes[id],frame=row?.frames?.[0];
    if(!row||row.seq!==seq||!call||call.before!==seq-1||
       (frame&&(frame.proto!==call.proto||!(frame.pc===call.pc||frame.pc===call.pc+1))))continue;
    if(call.op==='assign'){
      if(row.event!=='write'||args.length!==1||!Array.isArray(args[0])||args[0][0]!==1||
         !Object.is(args[0][2],call.value))continue;
    }else if(call.op!=='call'||!['call','output'].includes(row.event)||
             !Array.isArray(call.value)||call.value.length!==0)continue;
    if(bound.has(id)){bound.set(id,null);continue;}
    bound.set(id,{row,args});
  }
  return bound;
}

// Slice backwards from a single observed argument, checking each recorded
// intermediate. A gap is a literal snapshot, never another window's producer.
function vmArgument(nodes,id,expected,latest){
  let budget=128,operations=0,reads=0,stores=0;
  const positions=new Set(),cells=new Set();
  const input=nodes[id];
  let conversions=0;
  function walk(id,v,depth){
    if((!Number.isFinite(v)&&vmBytes(v)===null)||--budget<0||depth>24)return null;
    if(!id)return vmLiteral(v);
    const n=nodes[id];
    if(!n)return null;
    positions.add(id);
    if(n.op==='text'){
      if(!n.text||n.value!==v)return null;
      const values=n.text.args.map(([source,observed])=>walk(source,observed,depth+1));
      if(values.includes(null))return null;
      operations++;
      return n.text.op==='concat'?'('+values.join(' .. ')+')':n.text.op+'('+values.join(', ')+')';
    }
    if(n.op==='fetch'||n.op==='field'||n.op==='buffer'){
      if(!Object.is(n.value,v))return null;
      reads++;
      const name=n.op==='buffer'?'buffer'+n.table+'['+n.key+']':vmSlot(n);
      cells.add(name);
      if(!n.z)return vmLiteral(v);
      if(n.op==='buffer'){
        if(!Number.isFinite(v))return null;
        const w=nodes[n.z];
        if(!n.type||w?.op!=='bufferStore'||w.type!==n.type||w.table!==n.table||
           w.key!==n.key||!Number.isFinite(w.value))return vmLiteral(v);
        const expected=n.type==='f32'?Math.fround(w.value):w.value;
        if(!Object.is(v,expected))return vmLiteral(v);
        positions.add(w.id);stores++;
        // A binary32 conversion is not a Luau double-precision identity.
        if(!Object.is(v,w.value)){conversions++;return vmLiteral(v);}
        return walk(w.x,w.value,depth+1);
      }
      const source=nodes[n.z];
      if(source?.op!=='store'||source.table!==n.table||source.key!==n.key||
         !Object.is(source.value,v)||latest.get(n.id)!==source.id)return null;
      positions.add(n.z);
      stores++;
      return walk(source.x,v,depth+1);
    }
    if(!Number.isFinite(v)||!Array.isArray(n.value)||n.value.length!==2||!n.value.every(Number.isFinite)||
       (vmBitOps.has(n.op)&&!n.value.every(Number.isSafeInteger))||
       !Object.is(observedVMNumber(n.op,...n.value),v))return null;
    const a=walk(n.x,n.value[0],depth+1),b=walk(n.y,n.value[1],depth+1);
    if(a===null||b===null)return null;
    operations++;
    return formatVMCalculation(n.op,a,b);
  }
  const expression=walk(id,expected,0);
  if(expression===null||expression.length>1024||!(operations||reads))return null;
  return {expression,operations,stores,input,conversions,cells:[...cells],positions};
}

// Replace only checked literal tokens in a simple call. Opaque arguments,
// nested expressions, comments and omitted slots retain the original row.
function vmCallText(code,args,recipe=null){
  if(code.length>4096)return null;
  const m=/^((?:local [a-zA-Z_]\w* = )?[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*(?::[a-zA-Z_]\w*)?\()([^()\r\n]*)\)$/.exec(code);
  if(!m||m[0].length!==code.length)return null;
  const parts=vmArguments(m[2]),offset=m[1].includes(':')?2:1;
  const number=/^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/;
  if(!parts||!parts.every(t=>number.test(t)||/^[a-zA-Z_]\w*$/.test(t)||vmBytes(t)!==null))return null;
  for(const a of args){
    const i=a.index-offset;
    if(i<0||i>=parts.length)return null;
    if(typeof a.value==='string'){
      if(parts[i]!==a.value)return null;
    }else if(!number.test(parts[i])||!Object.is(Number(parts[i]),a.value))return null;
    if(a.operations)parts[i]=a.expression;
  }
  if(recipe){
    if(parts.length!==args.length||args.some((a,i)=>a.index!==i+offset))return null;
    return m[1]+recipe+')';
  }
  return m[1]+parts.join(', ')+')';
}

// A reusable reader is only an explanation of the input layout at one call.
// Its snapshots are not assumed to share contents or even object identity.
function vmReader(args){
  if(args.length<2||args.length>12||args.some(a=>a.operations||!Number.isFinite(a.value)))return null;
  const src=args[0].input;
  if(!src)return null;
  const terms=[],seen=new Map();
  for(const {input:n} of args){
    if(n.table!==src.table||n.op!==src.op)return null;
    if(seen.has(n.key)&&!Object.is(seen.get(n.key),n.value))return null;
    seen.set(n.key,n.value);
    if(n.op==='buffer'&&n.type)terms.push('buffer.read'+n.type+'(data, '+n.key+')');
    else if(n.op==='fetch'||n.op==='field')terms.push('data['+n.key+']');
    else return null;
  }
  return {body:terms.join(', '),source:(src.op==='buffer'?'buffer':'t')+src.table};
}

// Fold only consecutive, first-time literal writes to a fresh table.
// Later mutations, key collisions and references to other values stay explicit.
function vmInitialTables(events){
  const folded=new Map();
  for(let i=0;i<events.length;i++){
    const start=events[i].row;
    if(start.event!=='table_new')continue;
    const name=/^local ([a-zA-Z_]\w*) = \{\}$/.exec(start.code)?.[1];
    if(!name)continue;
    const keys=new Set(),fields=[];
    for(let j=i+1;j<events.length&&j<=i+32;j++){
      const row=events[j].row;
      if(row.event!=='table_write'||row.seq!==events[j-1].row.seq+1||
         row.thread!==start.thread||row.inputs?.length!==1||row.inputs[0]!==row.seq-1||
         row.code.length>256||!row.code.startsWith(name))break;
      const m=/^(?:\.([a-zA-Z_]\w*)|(\[(?:0|[1-9]\d{0,8})\])) = (.+)$/.exec(row.code.slice(name.length));
      if(!m||keys.has(m[1]||m[2]))break;
      const v=m[3];
      if(!/^(?:true|false|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)$/.test(v)&&vmBytes(v)===null)break;
      keys.add(m[1]||m[2]);
      fields.push((m[1]||m[2])+' = '+v);
    }
    if(!fields.length)continue;
    const simple=fields.join(', ');
    const body=simple.length<84?' '+simple+' ':'\n    '+fields.join(',\n    ')+'\n';
    folded.set(start,'local '+name+' = {'+body+'}');
    for(let j=1;j<=fields.length;j++)folded.set(events[i+j].row,'');
  }
  return folded;
}


function vmOutputFlow(rows){
  const tape=rows.at(-1)?.vm_ir||{};
  const samples=[tape,...(Array.isArray(tape.windows)?tape.windows.slice(0,4):[]),
    ...(Array.isArray(tape.activity_windows)?tape.activity_windows.slice(0,5):[])];
  const events=[],seen=new Set(),details=new WeakMap();
  for(const [i,part] of samples.entries()){
    if(!Array.isArray(part?.effects)||!part.effects.length)continue;
    const parsed=parseVMTape(part);
    if(!parsed)continue;
    const {nodes}=parsed,latest=new Map(),stored=new Map();
    for(const n of nodes.slice(1)){
      if(n.op==='store')stored.set(vmSlot(n),n.id);
      else if(n.z&&(n.op==='fetch'||n.op==='field'))latest.set(n.id,stored.get(vmSlot(n)));
    }
    const addresses=new Map();
    const graph=liftVMFlow(part,parsed)[0];
    if(graph)for(const step of graph.steps){
      addresses.set(step.fetch.id,step.address);
      for(const op of step.ops)addresses.set(op.id,step.address);
    }
    for(const [id,binding] of vmEventBindings(part,nodes,rows)){
      if(!binding||!binding.args.length)continue;
      const {row}=binding,args=[],indexes=new Set();
      if(typeof row.code!=='string'||row.code.length>8192||seen.has(row.seq))continue;
      for(const raw of binding.args){
        if(!Array.isArray(raw)||raw.length!==3)continue;
        const [index,def,value]=raw;
        if(!Number.isInteger(index)||index<1||index>32||!Number.isInteger(def)||def<1||def>=id||
           (!Number.isFinite(value)&&vmBytes(value)===null)||indexes.has(index)||(index===1&&nodes[id].y!==def))continue;
        indexes.add(index);
        const arg=vmArgument(nodes,def,value,latest);
        if(arg)args.push({index,value,...arg});
      }
      if(!args.length)continue;
      seen.add(row.seq);
      const call=nodes[id];
      const detail=['Event '+row.seq+' · capture '+(i+1),row.code];
      for(const a of args){
        const ids=[...a.positions].sort((x,y)=>x-y);
        const pcs=[...new Set([...ids,id].map(k=>addresses.get(k)).filter(Number.isSafeInteger))];
        detail.push((call.op==='assign'?'Assigned value':'Argument '+a.index)+' = '+vmLiteral(a.value));
        if(a.operations)detail.push('  '+a.expression);
        if(pcs.length)detail.push('  Candidate PC · '+pcs.slice(0,16).join(' → ')+(pcs.length>16?' …':''));
        for(const pos of ids.slice(-12)){
          const op=nodes[pos];
          if(op.op==='buffer'||op.op==='bufferStore'){
            detail.push('  buffer'+op.table+'['+op.key+'] · '+(op.op==='buffer'?'read':'write')+
              (op.type||'')+' · '+vmLiteral(op.value));
          }else if(op.op==='fetch'||op.op==='field'||op.op==='store'){
            detail.push('  '+vmSlot(op)+' · '+(op.op==='store'?'write':'read')+' · '+vmLiteral(op.value));
          }
        }
      }
      details.set(row,detail.join('\n').slice(0,8192));
      let code=null;
      if(call.op==='assign'){
        const a=args[0],at=row.code.indexOf(' = ');
        if(at>0&&row.code.slice(at+3)===vmLiteral(a.value))
          code=row.code.slice(0,at+3)+(a.operations?a.expression:vmLiteral(a.value));
      }else code=vmCallText(row.code,args);
      events.push({row,call,args,window:i+1,code});
    }
  }
  const direct=new Set(events.map(e=>e.row));
  const {sources,partial}=vmEventSlice(rows,events,details);
  for(const row of sources)if(!direct.has(row))events.push({row,args:[],object:true});
  if(!events.length)return null;
  events.sort((a,b)=>a.row.seq-b.row.seq);
  const layouts=new Map(),blocks=[],folded=vmInitialTables(events);
  for(const e of events){
    const recipe=vmReader(e.args);
    if(!recipe||!vmCallText(e.row.code,e.args,'reader(data)'))continue;
    if(!layouts.has(recipe.body))layouts.set(recipe.body,{body:recipe.body,count:0});
    const layout=layouts.get(recipe.body);
    e.layout=layout;e.source=recipe.source;layout.count++;
  }
  let bytes=0,names=0;
  const emit=(row,text)=>{blocks.push({row,text});bytes+=text.length+1;};
  emit(events[0].row,'-- Observed inputs · snapshots are local to each event');
  for(const {row,call,args,window,code,layout,source} of events){
    if(bytes>256*1024){emit(row,'-- Display limit reached');break;}
    if(partial.has(row))emit(row,'-- Incomplete input history');
    if(!call){
      const text=folded.get(row)??row.code;
      if(text)emit(row,text);
      continue;
    }
    const slots=[...new Set(args.flatMap(a=>a.cells))];
    const paths=call.op==='assign'?['Assigned '+vmLiteral(args[0].value)]:args.map(a=>'#'+a.index+' = '+vmLiteral(a.value));
    if(layout&&layout.count>=2&&!layout.name&&names<32){
      layout.name='readArgs'+(++names);
      emit(row,'local function '+layout.name+'(data)');
      emit(row,'    return '+layout.body);
      emit(row,'end');
    }
    const compact=layout?.name&&vmCallText(row.code,args,layout.name+'('+source+')');
    emit(row,'-- Event '+row.seq+' · capture '+window+' · ƒ'+call.proto+' @ '+call.pc+
      ' · '+paths.join(', ')+(!compact&&slots.length?' · '+slots.slice(0,8).join(', '):''));
    if(!code)for(const a of args)if(a.operations)emit(row,'-- Argument '+a.index+' ← '+a.expression);
    emit(row,compact||code||row.code);
  }
  return {blocks,events,details};
}

// Straight-line value slices. Build fresh definitions for each window. A
// store-to-load link needs both the recorded producer and an equal value.
// The generated functions summarize local computations, never whole paths.
function vmFragments(flow,rows){
  if(!flow?.captures?.length)return null;
  const groups=new Map();
  const comparisons=new Map([
    ['eq',['==',(a,b)=>a===b]],['ne',['~=',(a,b)=>a!==b]],
    ['lt',['<',(a,b)=>a<b]],['le',['<=',(a,b)=>a<=b]],
    ['nlt',['>=',(a,b)=>a>=b]],['nle',['>',(a,b)=>a>b]]
  ]);
  const names=new Map([['+','sum'],['-','difference'],['*','product'],['/','quotient'],
    ['//','quotient'],['%','remainder'],['^','power'],['bit32.band','masked'],
    ['bit32.bxor','xorValue'],['bit32.bor','combined'],['bit32.lrotate','rotated'],
    ['bit32.rrotate','rotated'],['bit32.lshift','shifted'],['bit32.rshift','shifted']]);

  for(const {graph,index,prior} of flow.captures){
    const {nodes,steps}=graph;
    // Infer an observed successor selection within a single stream. Never
    // join visits across windows to manufacture a missing branch outcome.
    const sites=new Map();
    for(const s of steps){
      if(s.next===undefined)continue;
      if(!sites.has(s.address))sites.set(s.address,[]);
      sites.get(s.address).push(s);
    }
    for(const [pc,visits] of sites){
      if(groups.size>=512||new Set(visits.map(s=>s.next)).size!==2)continue;
      const v=visits[0],n=v.branches[0],cmp=comparisons.get(n?.op);
      if(!cmp||Array.isArray(v.fetch.value)||v.fetch.value===null)continue;
      const numeric=n.value.every(Number.isFinite);
      if(!numeric&&(!['eq','ne'].includes(n.op)||!n.value.every(x=>typeof x==='boolean')))continue;
      const targets=new Map();
      const consistent=visits.every(s=>{
        const b=s.branches[0];
        if(s.branches.length!==1||!Object.is(s.fetch.value,v.fetch.value)||
           b.pc!==n.pc||b.proto!==n.proto||b.op!==n.op||
           !b.value.every(x=>numeric?Number.isFinite(x):typeof x==='boolean')||
           s.ops.some(o=>o.op==='call'||o.op==='return'||o.op==='enter'))return false;
        const result=cmp[1](...b.value);
        if(result!==(b.jump===1)||(targets.has(result)&&targets.get(result)!==s.next))return false;
        targets.set(result,s.next);
        return true;
      });
      if(!consistent||targets.size!==2)continue;
      const args='left, right';
      const lines=['if left '+cmp[0]+' right then','    return '+targets.get(true),
                   'else','    return '+targets.get(false),'end'];
      const signature=JSON.stringify(['next',graph.first.proto,graph.first.pc,pc,n.proto,n.pc,numeric,lines]);
      if(!groups.has(signature)){
        groups.set(signature,{args,lines,operations:0,condition:false,selector:true,count:0,
          sample:{prior,index,proto:graph.first.proto,first:pc,last:pc,inputs:['left','right'],
                  outputs:['next pc'],values:n.value,results:[v.next]}});
      }
      const selector=groups.get(signature);
      selector.count+=visits.length;
    }


    const slots=new Map(),inputs=new Map(),ops=[];
    let first,test,before,stores=0;
    function addOperand(tree){
      if(tree.read){
        const key=vmSlot(tree.read),prev=slots.get(key);
        if(prev){
          if(prev.id!==tree.read.z||!Object.is(prev.expr.value,tree.value))return null;
          return prev.expr;
        }
        if(!inputs.has(key))inputs.set(key,{input:key,value:tree.value});
        const arg=inputs.get(key);
        return Object.is(arg.value,tree.value)?arg:null;
      }
      if(!tree.op)return tree;
      const a=addOperand(tree.a),b=addOperand(tree.b);
      if(!a||!b||!Object.is(observedVMNumber(tree.op,a.value,b.value),tree.value))return null;
      const expr={op:tree.op,a,b,value:tree.value};
      ops.push(expr);
      return expr;
    }

    function collect(){
      if(!first||(!ops.length&&!test))return;
      // Nearby operations may belong to unrelated computations, especially
      // in nested interpreters. Group only outputs sharing an input or def.
      const parent=new Map();
      function root(x){
        if(!parent.has(x))parent.set(x,x);
        while(parent.get(x)!==x)x=parent.get(x);
        return x;
      }
      function union(a,b){
        const left=root(a),right=root(b);
        if(left!==right)parent.set(right,left);
      }
      for(const n of ops){
        if(n.a.op||n.a.input)union(n,n.a);
        if(n.b.op||n.b.input)union(n,n.b);
      }
      if(test){
        if(test.a.op||test.a.input)union(test,test.a);
        if(test.b.op||test.b.input)union(test,test.b);
      }
      const components=new Map();
      function component(n){
        const key=root(n);
        if(!components.has(key))components.set(key,{outputs:[],labels:[],test:null});
        return components.get(key);
      }
      for(const [key,{expr}] of slots){
        if(!expr.op)continue;
        const group=component(expr);
        const alias=group.outputs.indexOf(expr);
        if(alias<0){group.outputs.push(expr);group.labels.push(key);}
        else group.labels[alias]+=' = '+key;
      }
      if(test){
        const group=component(test);
        group.test=test;
        group.labels.push('condition');
      }
      for(const part of components.values())summarize(part);
    }
    function summarize({outputs,labels,test}){
      const used=new Map();
      function visit(n){
        used.set(n,(used.get(n)||0)+1);
        if(n.op&&used.get(n)===1){visit(n.a);visit(n.b);}
      }
      for(const output of outputs)visit(output);
      if(test){visit(test.a);visit(test.b);}
      const params=[...inputs.values()].filter(n=>used.has(n));
      const live=ops.filter(n=>used.has(n));
      if(!params.length||params.length>12||labels.length>10)return;
      if(!live.length&&!test?.linked)return;
      const ids=new Map(),counts=new Map(),lines=[];
      function name(base){
        const i=(counts.get(base)||0)+1;
        counts.set(base,i);
        return base+(i===1?'':i);
      }
      for(const [i,n] of params.entries())ids.set(n,'v'+(i+1));
      function format(n){
        if(ids.has(n))return ids.get(n);
        if(!n.op)return vmLiteral(n.value);
        return formatVMCalculation(n.op,format(n.a),format(n.b));
      }
      // Share expressions with multiple consumers and keep lines short.
      for(const n of live){
        const text=format(n);
        if(used.get(n)>1||text.length>56){
          const local=name(names.get(n.op)||'result');
          lines.push('local '+local+' = '+text);
          ids.set(n,local);
        }
      }
      const result=outputs.map(format);
      if(test)result.push(format(test.a)+' '+test.symbol+' '+format(test.b));
      if(result.join(', ').length>100){
        for(let i=0;i<outputs.length;i++){
          if(ids.has(outputs[i]))continue;
          const local=name(names.get(outputs[i].op)||'result');
          lines.push('local '+local+' = '+result[i]);
          result[i]=local;
        }
      }
      lines.push('return '+result.join(', '));
      const args=params.map(n=>ids.get(n)).join(', ');
      const signature=JSON.stringify([args,lines]);
      let group=groups.get(signature);
      if(!group){
        if(groups.size>=512)return;
        group={args,lines,operations:live.length,condition:!!test,count:0,
          sample:{prior,index,proto:graph.first.proto,first:live[0]?.address??test.address,last:test?.address??live.at(-1).address,
                  inputs:params.map(p=>p.input),outputs:labels,values:params.map(p=>p.value),
                  results:outputs.map(n=>n.value).concat(test?[test.result]:[])},
          outcomes:new Set()};
        groups.set(signature,group);
      }
      group.count++;
      if(test)group.outcomes.add(test.result);
    }
    function flush(){
      collect();
      slots.clear();inputs.clear();ops.length=0;
      first=test=before=undefined;stores=0;
    }
    function append(step,n,tree,guard){
      if(stores>=16||ops.length>=32)flush();
      // Roll back partially bound operands if one dependency is stale.
      let checkpoint=ops.length;
      let a=addOperand(tree),b=guard&&addOperand(guard.tree);
      if(!a||(guard&&!b)){
        ops.length=checkpoint;checkpoint=0;
        flush();
        a=addOperand(tree);b=guard&&addOperand(guard.tree);
        if(!a||(guard&&!b)){flush();return;}
      }
      for(let j=checkpoint;j<ops.length;j++)ops[j].address=step.address;
      first??=step;before=n.before;
      if(guard){
        test={a,b,address:step.address,symbol:guard.symbol,result:guard.result,linked:guard.linked};
        flush();
      }else{
        slots.set(vmSlot(n),{id:n.id,expr:a});
        stores++;
      }
    }

    for(const s of steps){
      const branches=new Set(s.branches);
      let floor=s.fetch.id;
      for(const n of s.ops){
        if(first&&before!==n.before){
          // The normal worker emits condition events between VM instructions.
          // A retry has no shared event numbers, so a gap there is opaque.
          const gap=n.before-before;
          let passive=!prior&&gap>0&&gap<=64&&n.before<=rows.length;
          for(let k=before;passive&&k<n.before;k++)passive=rows[k]?.event==='condition';
          if(!passive){flush();floor=n.id;}
          else before=n.before;
        }
        if(n.op==='call'||n.op==='enter'||n.op==='return'){flush();floor=n.id+1;continue;}
        if(n.op==='store'){
          const tree=vmOperand(nodes,s,n.id,n.x,n.value,0,floor);
          if(!tree){flush();floor=n.id+1;continue;}
          append(s,n,tree);
        }else if(branches.has(n)){
          const cmp=comparisons.get(n.op),start=floor;
          floor=n.id+1;
          if(cmp&&n.value.every(Number.isFinite)&&cmp[1](...n.value)===(n.jump===1)){
            const a=vmOperand(nodes,s,n.id,n.x,n.value[0],0,start);
            const b=vmOperand(nodes,s,n.id,n.y,n.value[1],0,start);
            if(a&&b){
              const linked=[a,b].some(t=>{
                const r=t.read,w=nodes[r?.z];
                return w?.op==='store'&&w.table===r.table&&w.key===r.key&&Object.is(r.value,w.value);
              });
              append(s,n,a,{tree:b,symbol:cmp[0],result:n.jump===1,linked});continue;
            }
          }
          flush();
        }
      }
      if(s.call||s.leave)flush();
    }
    flush();
  }
  if(!groups.size)return null;
  const score=g=>g.selector?24:g.operations*3+Math.min(6,Math.log2(g.count))+(g.condition?2:0);
  const items=[...groups.values()].sort((a,b)=>score(b)-score(a)).slice(0,96);
  const blocks=[];
  const line=text=>blocks.push({row:rows[0],text});
  line('-- Observed calculations · generated helpers, partial coverage');
  if(groups.size>items.length)line('-- Showing '+items.length+' of '+groups.size+' distinct calculations');
  line('-- Slot names refer to the first example of each calculation.');
  for(const [i,g] of items.entries()){
    const s=g.sample;
    g.name=(g.selector?'nextPc':g.condition&&!g.operations?'check':'compute')+'_'+(i+1);
    line('');
    line('-- '+(s.prior?'Retry':'Run')+' #'+s.index+' · ƒ'+s.proto+' · pc '+s.first+
      (s.last===s.first?'':' → '+s.last)+' · '+g.count+' observed'+
      (g.condition?' · condition '+[...g.outcomes].join(' / '):''));
    if(g.selector)line('-- Observed successors only · arguments are the comparison operands');
    else line('-- '+s.inputs.join(', ')+' → '+s.outputs.join(', '));
    line('local function '+g.name+'('+g.args+')');
    for(const text of g.lines)line('    '+text);
    line('end');
  }
  return {blocks,items,total:groups.size};
}


// Emit a residual program for a narrow, checkable subset of the VM graph.
// It describes observed scalar state changes. Unsupported effects stay in
// the event views rather than being silently dropped from this projection.
// Link a scalar store to an entry argument by register identity. Equal
// numbers alone never establish provenance. Refuse reused or captured slots.
function vmInputRegister(rows){
  const trace=rows.at(-1)?.trace_ir;
  const root=trace?.functions?.find(f=>f.id===trace.root);
  if(!root||!root.vararg||root.ops.length>8192||!root.locals?.length)return null;
  const at=root.ops.findIndex(x=>x[4]==='GETVARARGS');
  const arg=root.ops[at];
  if(arg?.[4]!=='GETVARARGS'||arg[6]!==2||!arg[2])return null;
  const reg=arg[5],slot=root.locals.find(l=>l[0]===reg&&l[1]===arg[1]);
  if(!slot||slot[2]!==root.ops.at(-1)[1])return null;
  for(const x of root.ops.slice(at+1)){
    if(!x[2]&&x[4]!=='capture')return null;
    if(x[4]==='capture'){
      if(!x[5]||x[5]===257+reg)return null;
    }else if(x[5]<=reg&&!/^(SET|JUMP|RETURN|CLOSEUPVALS)/.test(x[4]))return null;
  }
  return {reg,proto:root.id};
}

function projectVM(flow,rows){
  if(!flow)return null;
  const {steps,nodes,partial,boundaries,alternates}=flow.graph;
  if(partial||steps.length>512||rows.at(-1)?.event!=='return')return null;
  const emitted=[],cells=new Set(),tables=new Set(),saved=new Set(boundaries.map(b=>b.store));
  const outputCount=rows.filter(r=>r.event==='output').length;
  if(rows.some(r=>['blocked','write','read','call','protected_error'].includes(r.event)))return null;
  const at=(n,text)=>emitted.push({row:rows[n.before]||rows[0],text});
  const names=new Set(),input=vmInputRegister(rows),latest=new Map(),outputs=new Set();
  const trace=rows.at(-1).trace_ir,previous=new Map(),targets=new Set();
  for(const f of trace?.functions||[])for(const x of f.ops){
    if(x[2])previous.set(f.id+'/'+x[1],x);
    if(/^(JUMP|FOR)/.test(x[4]))targets.add(f.id+'/'+(x[0]+1+x[8]));
  }
  const before=(n,x)=>x&&!targets.has(n.proto+'/'+x[0])&&previous.get(n.proto+'/'+x[0]);
  // Resolve leaf operands by producer and register. Equal numbers alone
  // cannot establish input identity. Stop at control or call boundaries.
  function leaf(n,r,value){
    let x=n.host;
    for(let i=0;x&&i<32;i++){
      if(input&&n.proto===input.proto&&input.reg===r){
        names.add('inputValue');return 'inputValue';
      }
      x=before(n,x);
      if(!x||/^(JUMP|FOR|CALL|RETURN|GETVARARGS|CLOSURE|NAMECALL)/.test(x[4]))break;
      if(x[5]!==r)continue;
      if(x[4]==='MOVE'){r=x[6];continue;}
      if(x[4]==='LOADK'&&Object.is(value,x[10])||x[4]==='LOADN'&&Object.is(value,x[8]))return vmLiteral(value);
      break;
    }
    return null;
  }
  const uncertain=new Set();
  function formula(t,n,r){
    if(!t)return null;
    if(t.read){
      const load=t.read;
      if(!load.z||latest.get(vmSlot(load))!==load.z||!Object.is(nodes[load.z]?.value,load.value))return null;
      return vmSlot(load);
    }
    if(!t.op){
      const text=leaf(n,r,t.value);
      if(!text)uncertain.add(n.id);
      return text||vmLiteral(t.value);
    }
    const p=t.producer,h=p.host;
    const math=/^(ADD|SUB|MUL|DIV|IDIV|MOD|POW)K?$/.test(h?.[4]);
    const a=formula(t.a,p,math?h[6]:null);
    const b=math&&h[4].endsWith('K')&&Object.is(h[10],t.b.value)?vmLiteral(t.b.value):
      formula(t.b,p,math?h[7]:null);
    return a&&b?formatVMCalculation(t.op,a,b):null;
  }
  function literalOutput(n){
    const call=n.host,arg=before(n,call),fn=before(n,arg),row=rows[n.before];
    if(row?.event!=='output'||flow.graph.bindings?.get(n.id)?.row!==row||
       call?.[4]!=='CALL'||call[6]!==2||call[7]!==1||arg?.[4]!=='LOADK'||arg[5]!==call[5]+1||
       fn?.[4]!=='GETGLOBAL'||fn[5]!==call[5]||!['"warn"','"print"'].includes(fn[10]))return null;
    const k=arg[10];
    if(!Number.isFinite(k)&&!(typeof k==='string'&&/^"(?:[^"\\\x00-\x1f\u2028\u2029]|\\(?:[\\nrt"]|\d{3}))*"$/.test(k)))return null;
    const text=fn[10].slice(1,-1)+'('+k+')';
    return text===row.code?text:null;
  }
  for(const n of nodes.slice(1,steps[0].fetch.id)){
    if(n.op!=='call'||rows[n.before]?.event!=='output')continue;
    const text=literalOutput(n);
    if(!text||outputs.has(n.before))return null;
    outputs.add(n.before);at(n,text);
  }
  let depth=0;
  const line=(n,text)=>at(n,'    '.repeat(depth)+text);
  // A cycle needs the same state update, same outputs and an opposite
  // final decision. Repeating PCs or repeating print text alone never suffice.
  function cycle(start){
    if(boundaries.length||alternates.length)return null;
    const next=steps.findIndex((s,i)=>i>start&&s.address===steps[start].address);
    if(next<0)return null;
    const width=next-start;
    const tail=steps[next-1];
    if(tail.tests?.length!==1||!tail.tests[0].result)return null;
    const test=tail.tests[0].label;
    const m=/^(t\d+\[\d+\]) (?:<|<=|==|~=) -?\d+$/.exec(test);
    if(!m)return null;
    const lap=steps.slice(start,next);
    if(lap.slice(0,-1).some(s=>s.tests?.length))return null;
    const changes=lap.flatMap(s=>s.effects).filter(e=>e.target===m[1]);
    if(changes.length!==1||!changes[0].rhs.startsWith('('+m[1]+' ')||
       !/^\(t\d+\[\d+\] [+-] [1-9]\d*\)$/.test(changes[0].rhs))return null;
    const signature=s=>JSON.stringify([s.address,s.effects.map(e=>[e.kind,e.target,e.rhs,e.text])]);
    const pattern=lap.map(signature);
    for(let pos=next;pos+width<steps.length;pos+=width){
      const last=steps[pos+width-1];
      if(last.tests?.length!==1||last.tests[0].label!==test||
         steps.slice(pos,pos+width-1).some(t=>t.tests?.length)||
         !pattern.every((v,j)=>signature(steps[pos+j])===v))return null;
      if(!last.tests[0].result&&last.next!==steps[start].address)
        return {tail:next-1,after:pos+width,test};
    }
    return null;
  }
  const prior=new Set();
  let closeAt=-1,loop=null;
  for(let i=0;i<steps.length;i++){
    const s=steps[i];
    if(!prior.has(s.address)&&!depth&&!loop&&(loop=cycle(i))){
      line(s.fetch,'repeat');depth++;
    }
    prior.add(s.address);
    if(i===closeAt){depth--;line(s.fetch,'end');closeAt=-1;}
    for(const effect of s.effects){
      const n=effect.node;
      if(effect.kind==='output'){
        const src=effect.source;
        const text=src&&cells.has(src.table+'/'+src.key)&&src.z===latest.get(vmSlot(src))?
          effect.text:literalOutput(n);
        if(!text||outputs.has(n.before))return null;
        outputs.add(n.before);line(n,text);
      }else if(!saved.has(n.id)){
        if(!effect.numeric)return null;
        // Never emit a read from an instruction stream or unknown prior cell.
        for(const m of effect.rhs.matchAll(/t(\d+)\[(\d+)\]/g))if(!cells.has(m[1]+'/'+m[2]))return null;
        cells.add(n.table+'/'+n.key);tables.add(n.table);
        const tree=vmOperand(nodes,s,n.id,n.x,n.value);
        const rhs=formula(tree,n,n.host?.[5]);
        if(!rhs)return null;
        latest.set(vmSlot(n),n.id);
        line(n,effect.target+' = '+rhs+(uncertain.size?' -- observed operands':''));
      }
    }
    if(loop&&i===loop.tail){
      // A folded lap still consumes each witnessed output exactly once.
      // Advance the cell versions for reads following the last lap.
      for(const lap of steps.slice(i+1,loop.after))for(const e of lap.effects){
        if(e.kind==='output'){
          if(!e.source||outputs.has(e.node.before)||latest.get(vmSlot(e.source))!==e.source.z)return null;
          outputs.add(e.node.before);
        }else if(e.numeric)latest.set(vmSlot(e.node),e.node.id);
        else return null;
      }
      depth--;line(s.fetch,'until not ('+loop.test+')');
      i=loop.after-1;loop=null;continue;
    }
    if(s.tests?.length){
      const test=s.tests[0], branch=nodes[test.condition];
      const alternative=alternates.map(g=>g.steps.find(t=>t.address===s.address)).find(t=>
        t&&t.next!==s.next&&t.branches.some(n=>n.pc===branch.pc&&n.proto===branch.proto&&n.jump!==branch.jump));
      const join=alternative?steps.findIndex((t,j)=>j>i+1&&t.address===alternative.next):-1;
      if(join>i+1&&test.observed&&s.tests.length===1&&closeAt===-1&&!boundaries.length&&
        new Set(steps.map(t=>t.address)).size===steps.length){
        const name=test.label.split(' ')[0], ir=rows.at(-1).trace_ir;
        const root=ir?.functions?.find(f=>f.id===ir.root);
        if(!root?.locals?.some(l=>l[3]===name&&root.ops.some(o=>o[4]==='GETVARARGS'&&o[5]===l[0]&&o[1]===l[1])))return null;
        names.add(name);
        line(branch,'if '+(test.result?test.label:'not ('+test.label+')')+' then');
        depth++;closeAt=join;
      }else line(branch,'-- '+test.label+' → '+test.result);
    }
    if(s.call){
      if(depth>=16)return null;
      line(s.fetch,'local function sub_'+s.call.entry+'()');depth++;
    }
    if(s.leave){
      if(depth<=0)return null;
      depth--;line(s.fetch,'end');line(s.fetch,'sub_'+s.leave.entry+'()');
    }
  }
  if(outputs.size!==outputCount)return null;
  const ret=nodes.at(-1),tail=rows.at(-1),last=steps.at(-1);
  let returned=false;
  if(ret?.op==='return'&&ret.host?.[4]==='RETURN'&&ret.host[6]===2&&
     ret.proto===trace?.root&&ret.x&&nodes[ret.x]?.frame===ret.frame){
    const tree=vmOperand(nodes,last,ret.id,ret.x,ret.value);
    const expression=formula(tree,ret,ret.host[5]);
    if(expression){
      line(ret,'return '+expression);
      returned=true;
    }
  }
  if(depth||names.size>1||tables.size>64||!outputCount&&!returned)return null;
  const missingReturn=!returned&&(ret?.host?.[4]==='RETURN'&&ret.host[6]!==1||/^return\s+\S/.test(tail.code));
  if(missingReturn)emitted.push({row:tail,text:'-- Return not recovered · observed '+
    String(tail.code).replace(/[\r\n\u2028\u2029]/g,' ').slice(0,256)});
  const header=['-- VM projection · inferred from observed state changes'];
  if(uncertain.size)header.push('-- Partial · '+uncertain.size+' operations use observed operands');
  for(const name of names)header.push('local '+name+' = ...');
  for(const t of tables)header.push('local t'+t+' = {}');
  return {blocks:[{row:rows[0],text:header.join('\n')},...emitted],
    partial:!!missingReturn||uncertain.size>0,returned,outputs:outputs.size,observedOperands:uncertain.size};
}
