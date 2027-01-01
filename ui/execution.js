// Error tails remain useful after the expression budget has been exhausted.
// The return type is the first value crossing a frame, never a guessed link.
function callTail(row,verbose=false){
  if(row?.event!=='error'||!Array.isArray(row.recent_ops))return [];
  const label=x=>typeof x==='string'&&/^[a-zA-Z ]{1,32}$/.test(x)?x:'?';
  const lines=[];
  for(const op of row.recent_ops.slice(-16)){
    if(!op||![op.thread,op.proto,op.pc,op.depth].every(Number.isSafeInteger))continue;
    let what;
    if(Number.isSafeInteger(op.return_count)&&op.return_count>=0)
      what=op.return_count?'return '+label(op.first_return)+(op.return_count>1?' + '+(op.return_count-1):''):'return (no values)';
    else if(op.callee_type)what='call '+label(op.callee_type);
    else if(verbose&&Number.isSafeInteger(op.opcode))what='opcode '+op.opcode;
    else continue;
    if(typeof op.table_metatable==='boolean')what+=op.table_metatable?' (metatable present)':' (no metatable)';
    lines.push('T'+op.thread+' · ƒ'+op.proto+' pc '+op.pc+' · '+what);
  }
  return lines;
}

// A sampled execution can include a different worker from the static
// archive. Keep its keys and result tuples local to the source recording.
function recordedOperands(ops,dynamic){
  const keys=new Map(),returns=[];
  let linked=0;
  function literal(x,op){
    if(typeof x==='number'){
      const p=ops[x];
      if(!p||p.thread!==op.thread||p.id>=op.id||p.want!==1||
         !Array.isArray(p.result)||p.result.length!==1)return;
      x=p.result[0];
    }
    if(typeof x!=='string')return;
    if(/^(true|false|nil)$/.test(x)||/^"(?:[^"\\]|\\.)*"$/.test(x))return x;
    if(/^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(x)&&Number.isFinite(Number(x)))return x;
  }
  for(const op of ops){
    if(!op?.args)continue;
    const {proto,pc,kind,tick}=op;
    if(kind==='return'&&op.args.length){
      const values=op.args.map(v=>literal(v,op));
      if(values.every(v=>v!==undefined))returns.push({proto,pc,tick,values});
    }else if(kind==='read'||kind==='write'){
      const key=literal(op.args[1],op);
      if(key===undefined||key==='nil')continue;
      const id=[proto,pc,kind,key].join('/');
      let entry=keys.get(id);
      if(!entry){
        entry={proto,pc,kind,key,tick,hits:0};
        keys.set(id,entry);
      }
      entry.hits++;
      if(typeof op.args[1]==='number')linked++;
    }
  }
  if(dynamic){
    const recorded=new Set(returns.map(x=>[x.proto,x.pc,x.tick].join('/')));
    for(const c of dynamic.calls){
      if(!c.retc||c.retc!==c.results.length||!c.results.every(v=>literal(v)!==undefined))continue;
      const id=[c.target,c.ret,c.end].join('/');
      if(recorded.has(id))continue;
      recorded.add(id);
      returns.push({proto:c.target,pc:c.ret,tick:c.end,values:c.results,caller:c.proto,callPC:c.pc});
    }
    returns.sort((a,b)=>a.tick-b.tick);
    for(const x of dynamic.accesses){
      if(!['R','W'].includes(x.kind)||literal(x.key)===undefined)continue;
      const kind=x.kind==='R'?'read':'write';
      const id=[x.proto,x.pc,kind,x.key].join('/');
      // The same read may be in both channels. Add only new site/key pairs.
      if(!keys.has(id))keys.set(id,{proto:x.proto,pc:x.pc,kind,key:x.key,tick:x.tick,hits:1});
    }
  }
  return {keys:[...keys.values()],linked,returns};
}

// Native trace schema v1. Integer operands refer to earlier producers by
// one-based operation number. All literal operands are already Luau text.
function decodeExecution(rows) {
  const data=rows.at(-1)?.detail_trace,nums=Number.isSafeInteger;
  const recognized=data?.version===1 && Array.isArray(data.ops) && data.ops.length<=5500 &&
    nums(data.steps)&&nums(data.covered)&&data.covered>=0&&data.steps>=data.covered;
  const ops=[null];
  let invalid=false;
  if(recognized)for(const raw of data.ops){
    if(!Array.isArray(raw)||raw.length!==15){invalid=true;break;}
    const [tick,before,thread,depth,proto,pc,line,kind,name,args,want,result,edge,source,output]=raw;
    const id=ops.length, prior=ops.at(-1);
    const literal=v=>typeof v==='string'&&v.length<=410&&!/[\r\n\u2028\u2029]/.test(v);
    if((kind!=='call'&&!Array.isArray(args))||![tick,before,thread,depth,proto,pc,line,want,edge,source,output].every(nums) ||
       before<1||before>=rows.length||tick<1||tick>data.steps||
       (prior&&(tick<=prior.tick||before<prior.before))||!literal(name)||
       !['call','return','if','loop','calc','read','write'].includes(kind)||
       !(args===null||(Array.isArray(args)&&args.length<=13&&args.every(v=>literal(v)||nums(v)&&v>0&&v<id)))||
       !(result===null||typeof result==='boolean'||Array.isArray(result)&&result.length<=13&&result.every(literal))){
      invalid=true;break;
    }
    const row={event:kind,code:'',line,thread,proto,pc,detailStep:tick,detailDepth:depth};
    ops.push({id,tick,before,thread,depth,proto,pc,line,kind,name,args,want,result,edge,source,output,row});
  }
  if(invalid)ops.length=1;
  const sampled=recognized&&!invalid && (data.clipped||data.covered<data.steps);
  return {ops,recognized,invalid,sampled,data};
}
// Enrich the decoded copy only. A name belongs to a register lifetime,
// and a logger event may replace an operation only at the same stack site.
function detailBindings(rows,ops){
  const functions=new Map(),stacks=new Map(),names=new Map(),merged=new Map(),calls=new Map();
  let left=8192;
  const valid=s=>typeof s==='string'&&/^[A-Za-z_]\w{0,63}$/.test(s);
  const tail=rows.at(-1);
  let ir=tail?.trace_ir;
  // For long runs the local scopes can be in the primary archive only.
  // Decode pages that contain a retained operation, never a retry's index.
  if(!ir&&tail?.ir_index&&typeof openTraceIndex==='function'){
    try{
      const index=openTraceIndex(tail.ir_index),wanted=new Map();
      for(const o of ops.slice(1)){
        if(o.proto>index.root||o.pc<0||!['read','write','call','calc'].includes(o.kind))continue;
        if(!wanted.has(o.proto))wanted.set(o.proto,new Set());
        wanted.get(o.proto).add(o.pc);
      }
      const bodies=[];
      let budget=32768;
      for(const [id,pcs] of wanted){
        if(bodies.length>=128||budget<=0)break;
        const info=index.info(id);
        if(info.localCount>512||!info.localCount)continue;
        const locals=index.bindings(id).locals.map(([r,a,b,s])=>
          [r,a,b,s?.length<=64&&s.every(x=>x<128)?String.fromCharCode(...s):'']);
        const sites=[];
        let end=-1;
        for(const pc of [...pcs].sort((a,b)=>a-b)){
          if(pc<end||pc>=info.words||budget<=0)continue;
          const page=index.block(id,pc,false);
          budget-=page.ops.length;
          end=page.next??info.words;
          for(const x of page.ops)if(pcs.has(x[0]))sites.push(x);
        }
        bodies.push({id,ops:sites,locals});
      }
      ir={functions:bodies};
    }catch{/* Missing scope metadata leaves the original placeholders. */}
  }
  if(!Array.isArray(ir?.functions)||ir.functions.length>128)return {names,merged,calls};
  for(const f of ir.functions){
    if(!Array.isArray(f?.ops)||!Array.isArray(f.locals)||f.locals.length>512||(left-=f.ops.length)<0)break;
    const sites=new Map(),slots=new Map();
    for(const x of f.ops)if(Array.isArray(x)&&x.length===12&&x[2]>0)sites.set(x[0],x);
    for(const l of f.locals)if(Array.isArray(l)&&valid(l[3])){
      if(!slots.has(l[0]))slots.set(l[0],[]);
      slots.get(l[0]).push(l);
    }
    functions.set(f.id,{sites,local:(r,pc)=>slots.get(r)?.find(l=>l[1]<=pc&&pc<l[2])});
  }
  for(const f of functions.values())for(const x of f.sites.values())if(x[4]==='CLOSURE'){
    const name=f.local(x[5],x[1])?.[3];
    if(name)calls.set('fn'+x[8],name);
  }
  for(const row of rows)if(row.stack_id&&row.frames?.length)stacks.set(row.stack_id,row.frames[0]);
  const bound=new Map();
  for(const o of ops.slice(1)){
    const f=functions.get(o.proto),x=f?.sites.get(o.pc);
    if(!x||x[11]!==o.line)continue;
    const r=rows[o.before],frame=stacks.get(r?.stack_id);
    const adjacent=r&&!r.external&&r.line===o.line&&r.thread===o.thread&&frame?.proto===o.proto&&
      (frame.pc===o.pc||frame.pc===x[1]-1)&&!merged.has(r);
    const key=l=>[o.thread,o.proto,o.depth,l[0],l[1]].join('/');
    if(o.kind==='call'&&adjacent&&r.event==='call'&&o.name==='<native>'&&
       o.want===1&&o.result?.[0]==='<object>'&&/^CALL(FB)?$/.test(x[4])){
      const target=/^local ([A-Za-z_]\w*) = Instance\.new\(/.exec(r.code)?.[1];
      const l=f.local(x[5],x[1]);
      if(target&&l&&l[1]===x[1]&&x[2]===1){
        bound.set(key(l),target);names.set(o.id,target);o.coalesced=true;
        merged.set(r,r.code+'  -- '+l[3]+' · L'+o.line);
      }
    }
    if((o.kind==='read'||o.kind==='write')&&/^(GET|SET)TABLE/.test(x[4])){
      const l=f.local(x[6],o.pc);
      if(l){
        const object=bound.get(key(l));
        if(['<table>','<object>'].includes(o.args?.[0]))o.receiver=object||l[3];
        if(adjacent&&object&&o.args?.[1]===x[10]&&/^"[A-Za-z_]\w*"$/.test(x[10])){
          const field=object+'.'+x[10].slice(1,-1);
          if(o.kind==='write'&&r.event==='write'&&r.code.startsWith(field+' = ')){
            const value=o.args[2],producer=ops[value];
            const actual=typeof value==='number'?producer?.result?.[0]:value;
            if(actual===r.code.slice(field.length+3)){
              merged.set(r,r.code+(typeof value==='number'?'  -- from '+(names.get(value)||'v'+value):''));
              o.coalesced=true;
            }
          }else if(o.kind==='read'&&r.event==='read'&&r.code==='do local _ = '+field+' end'){
            o.receiver=object;o.readEvent=r;
          }
        }
      }
    }
    if(['calc','read','call'].includes(o.kind)&&o.want===1&&o.result?.length===1&&!names.has(o.id)){
      const dest=f.local(x[5],x[1]);
      if(dest&&dest[1]===x[1]&&x[2]===1&&!/^v\d+$/.test(dest[3]))names.set(o.id,dest[3]);
    }
  }
  return {names,merged,calls};
}
function executionBlocks(rows, trace=false, expand=false) {
  const blocks=[],nums=Number.isSafeInteger,matching=new Map(),packed=new Map();
  const single=s=>String(s).replace(/[\r\n\u2028\u2029]/g,' ');
  const {ops,recognized,invalid,sampled,data}=decodeExecution(rows);
  const push=(row,text)=>blocks.push({row,text});
  const metadata=o=>'#'+o.tick+' · T'+o.thread+' · d'+o.depth+' · ƒ'+o.proto+' pc '+o.pc+' · L'+o.line;
  const bindings=trace?null:detailBindings(rows,ops);
  const val=v=>typeof v==='number'?(bindings?.names.get(v)||'v'+v):!trace&&/^<[a-z]+(?::\d+)?>$/.test(v)?'unknown_'+v.slice(1,-1).replace(':','_'):v;
  const list=a=>a===null?'?':a.map(val).join(', ');
  const multi=o=>o.want===-1;
  const fmt=r=>r.length?r.join(', '):'no values';
  const call=o=>(bindings?.calls.get(o.name)||o.name)+'('+list(o.args)+')';
  const test=o=>o.name?o.args.map(val).join(' '+o.name+' '):list(o.args);
  const branch=o=>o.kind==='if'||o.kind==='loop';
  const same=(a,b)=>a.thread===b.thread&&a.proto===b.proto&&a.depth===b.depth;
  const trustedOutput=o=>o.output===o.before+1 && rows[o.output-1]?.event==='output' &&
    ['print','warn'].includes(o.name)&&rows[o.output-1].code.startsWith(o.name+'(')&&rows[o.output-1].thread===o.thread;
  const paired=new Set(),used=new Set(),expanded=new Map();
  for(let i=1;i<ops.length;i++){
    const o=ops[i],p=ops[i-1];
    for(const a of o.args||[])if(nums(a))used.add(a);
    if(branch(o)){
      const r=rows[o.before];
      if(r?.event==='condition'&&r.thread===o.thread&&r.pc===o.pc&&r.proto===o.proto&&
         r.destination===o.edge && r.result===o.result)matching.set(r,o);
    }
    // Never fold by value coincidence. Require an explicit dynamic tail
    // forwarded into the very next call on the same thread and frame.
    if(!trace&&p&&o.source===i-1&&o.kind==='call'&&p.kind==='call'&&
       p.tick+1===o.tick&&same(o,p)&&multi(p)&&Array.isArray(p.result)&&
       o.args?.length===p.result.length && (trustedOutput(p)?o.before===p.output:o.before===p.before) &&
       (trustedOutput(p)||!p.output&&p.args&&/^[A-Za-z_]\w*(\.\w+)*$/.test(p.name))&&
       /^[A-Za-z_]\w*(\.\w+)*$/.test(o.name)){
      paired.add(p.id);
      if(trustedOutput(p))packed.set(p.output,o);
      if(trustedOutput(o))expanded.set(o.output,o);
    }
  }
  const region=new Map(), stack=[];
  // Fold by witnessed site and outcome, then walk producers backwards so a
  // retained expression can never reference a hidden intermediate.
  const keep=new Set(), frequency=new Map(),lastHit=new Map(),outcome=new Map();
  const dense=!trace&&!expand&&sampled&&ops.length>500;
  for(let i=1;i<ops.length;i++){
    const o=ops[i];
    const site=[o.thread,o.depth,o.proto,o.pc,o.kind,o.name].join('/');
    const key=site+'/'+(branch(o)?o.edge:'');
    const count=frequency.get(key)||0;frequency.set(key,count+1);
    if(trace||expand||ops.length<64||count<(dense?1:3)||o.output||o.source||paired.has(i)||o.coalesced||
       o.kind==='return'||!dense&&(['write','call'].includes(o.kind)||branch(o)&&outcome.get(site)!==o.edge))
      keep.add(i);
    if(branch(o))outcome.set(site,o.edge);
    lastHit.set(key,i);
  }
  for(const id of lastHit.values())keep.add(id);
  // Conditions not paired to an instruction still have independent PC and
  // outcome evidence. Leave the first and last sample of each edge visible.
  const foldedRows=new Set(),ends=new Map();
  if(dense)for(const r of rows){
    if(r.event!=='condition'||matching.has(r)||!nums(r.proto)||!nums(r.pc)||!nums(r.destination))continue;
    const key=[r.thread,r.proto,r.pc,r.destination,r.result].join('/');
    if(ends.has(key))foldedRows.add(r);
    ends.set(key,r);
  }
  for(const r of ends.values())foldedRows.delete(r);
  for(let i=ops.length-1;i>0;i--)if(keep.has(i)){
    for(const a of ops[i].args||[])if(nums(a))keep.add(a);
    if(ops[i].source>0&&ops[i].source<i)keep.add(ops[i].source);
  }
  for(const r of Array.isArray(rows.at(-1)?.regions)?rows.at(-1).regions:[]){
    if(r&&['then','else'].includes(r.kind)&&nums(r.join)&&nums(r.test))region.set(r.test,r);
  }
  const indent=()=> '    '.repeat(stack.length);
  function close(o){
    while(stack.length){
      const x=stack.at(-1);
      if(o&&x.thread===o.thread&&(x.depth<o.depth||same(x,o)&&o.pc>x.pc&&o.pc<x.join))break;
      stack.pop();push(x.row,indent()+'end');
    }
  }
  function show(o, expression, row=o.row){
    row.code=expression;
    row.operands=o.args;row.observed=o.result;
    if(o.edge>=0)row.destination=o.edge;
    if(trace)push(row,'-- '+metadata(o)+'\n'+expression);
    else push(row,indent()+expression);
  }
  const folded=new Map();
  let last=0, skipped=0,skipStart=0, writes=0, calls=0;
  function flush(){
    if(!skipped)return;
    push(rows[0],indent()+'-- '+skipped+' repeated operations · steps '+skipStart+'–'+last+
      (writes?' · '+writes+' writes':'')+(calls?' · '+calls+' calls':'')+' · see Trace');
    skipped=writes=calls=0;
  }
  function render(o){
    const {id,kind,name,args,want,result,edge,output}=o;
    if(!trace)close(o);
    if(sampled&&o.tick-last>256){
      flush();close();push(o.row,'-- … step '+o.tick.toLocaleString('en-US'));
    }
    if(keep.has(id)&&skipped)flush();
    last=o.tick;
    if(!keep.has(id)){
      if(!skipped)skipStart=o.tick;
      if(kind==='write')writes++;
      if(kind==='call')calls++;
      skipped++;return;
    }
    if(!trace&&o.coalesced)return;
    if(!trace&&o.readEvent&&used.has(id))packed.set(o.readEvent.seq,o);
    if(!trace&&paired.has(id)){
      const expr=trustedOutput(o)?rows[o.output-1].code:call(o);
      if(o.source===id-1 && folded.has(o.source)){
        const inner=folded.get(o.source);
        folded.delete(o.source);
        folded.set(id,inner.length<4096?name+'('+inner+')':expr);
      }else folded.set(id,expr);
      return;
    }
    if(output&&trustedOutput(o)&&!trace){
      if(expanded.has(output)&&folded.has(o.source)){
        flush();
        show(o,name+'('+folded.get(o.source)+')  -- '+fmt(ops[o.source].result));
        folded.delete(o.source);
      }
      return;
    }
    if(!trace&&kind==='read'&&!used.has(id))return;
    if(!trace&&kind==='call'&&name==='<native>'&&['read','call','write','blocked'].includes(rows[o.before]?.event)&&
       rows[o.before].thread===o.thread&&!used.has(id))return;
    flush();
    const text=list(args);
    let expr='',suffix='';
    if(branch(o)){
      let cond=kind==='if'?test(o):'for index = '+val(args?.[2])+', '+val(args?.[0])+', '+val(args?.[1]);
      if(kind==='loop'&&name==='next')cond='for · next index = '+val(args?.[2])+' + '+val(args?.[1])+', limit '+val(args?.[0]);
      const r=rows[o.before], bounds=region.get(r?.seq);
      const outcome=typeof result==='boolean'?String(result):'unconfirmed';
      if(!trace&&kind==='if'&&matching.get(r)===o&&bounds&&bounds.join>edge&&edge>o.pc&&
         bounds.thread===o.thread&&bounds.proto===o.proto&&bounds.pc===o.pc&&stack.length<12){
        const next=ops[id+1];
        if((next&&same(o,next)&&next.pc>=edge&&next.pc<bounds.join)||bounds.last>r.seq){
          show(o,'if '+(result?cond:'not ('+cond+')')+' then  -- observed');
          stack.push({...o,join:bounds.join});return;
        }
      }
      expr='-- '+(kind==='if'?'if '+cond+' then':cond)+'  → '+outcome+(trace&&edge>=0?' · pc '+edge:'');
    }else if(kind==='return'){
      expr='-- ƒ'+o.proto+' return'+(text?' '+text:' (no values)');
    }else if(kind==='write'){
      expr='-- '+(o.receiver||val(args?.[0]))+'['+val(args?.[1])+'] = '+val(args?.[2]);
    }else{
      if(kind==='read')expr=(o.receiver||val(args?.[0]))+'['+val(args?.[1])+']';
      if(kind==='calc')expr=args?.length===1?name+' '+text:(args||[]).map(val).join(' '+name+' ');
      if(kind==='call'){
        expr=output&&trustedOutput(o)?rows[output-1].code:call(o);
        if(!trace&&name.startsWith('<'))expr='unknown_call('+text+')';
        if(!trace&&paired.has(id-1)&&o.source===id-1){
          const inner=folded.get(id-1);
          expr=name+'('+inner+')';
          folded.delete(id-1);
        }
      }
      if(Array.isArray(result)){
        if(want!==0){
          if(result.length){
            const names=result.map((_,i)=>i?'v'+id+'_'+(i+1):val(id));
            expr='local '+names.join(', ')+' = '+expr;
          }
          suffix='  -- '+(multi(o)?'returns ':'')+fmt(result);
        }else if(trace)suffix='  -- discarded';
      }else if(kind==='call'&&trace)suffix='  -- result unobserved';
      if(trace&&o.source>0&&o.source<id)suffix+=' · forwarded #'+ops[o.source].tick;
    }
    if(!trace&&kind==='call'&&o.source===id-1&&paired.has(id-1)){
      const p=ops[id-1];
      const n=p.result.length;
      if(n<=12)suffix+=(suffix?' · ':'  -- ')+(n?fmt(p.result):'0 values')+' forwarded';
    }
    show(o,expr+suffix);
  }
  let i=1;
  const summaries=new Set(['line_summary','branch_summary','call_summary','step']);
  for(let j=0;j<rows.length;j++){
    const r=rows[j];
    while(i<ops.length&&ops[i].before<=j)render(ops[i++]);
    if(j===0){
      push(r,!recognized||invalid?'-- Events only · no valid instruction capture':
        '-- '+(trace?'Trace':'Detailed')+' · '+data.covered.toLocaleString('en-US')+' / '+data.steps.toLocaleString('en-US')+
        ' steps'+(sampled?' · sampled':'')+(data.clipped?' · capture limit':''));
    }
    if(!trace&&(summaries.has(r.event)||matching.has(r)||packed.has(r.seq)||expanded.has(r.seq)||foldedRows.has(r)))continue;
    if(!trace&&r.event==='read'&&r.cached_value===true)continue;
    flush();
    if(j===rows.length-1)close();
    if(r.event==='error'){
      const tail=callTail(r,trace);
      if(tail.length)push(r,'-- Last operations\n-- '+tail.join('\n-- '));
    }
    const tag=trace?'-- event '+r.seq+' · '+single(r.event)+' · T'+(r.thread??'?')+' · L'+r.line+'\n':'';
    push(r,tag+indent()+(bindings?.merged.get(r)||r.code));
  }
  if(trace||expand)return blocks;
  if(foldedRows.size)blocks.splice(1,0,{row:rows[0],text:'-- '+foldedRows.size+' repeated condition samples folded · expand for all',folded:true});
  // Consecutive identical visible prints share a count, never drop an
  // intervening visible event or combine different threads/call sites.
  const view=[];
  for(let j=0;j<blocks.length;j++){
    const b=blocks[j],r=b.row;
    view.push(b);
    if(r.event!=='output'||!nums(r.thread)||!nums(r.stack_id))continue;
    let end=j+1;
    while(end<blocks.length){
      const next=blocks[end],q=next.row;
      if(q.event!=='output'||q.thread!==r.thread||q.stack_id!==r.stack_id||q.line!==r.line||next.text!==b.text)break;
      end++;
    }
    if(end-j>=4){
      view[view.length-1]={...b,text:b.text+'  -- × '+(end-j)+' identical outputs · expand for all',folded:true};
      j=end-1;
    }else for(let at=j+1;at<end;at++)view.push(blocks[at]);
    j=end-1;
  }
  return typeof foldRecordedCycles==='function'?foldRecordedCycles(view,rows):view;
}

// Version 1 is a single worker's evidence. Never join object numbers
// across workers, or infer a constant result from a sampled invocation.
function recoverDynamicTrace(raw){
  if(raw?.version!==1||!Array.isArray(raw.calls)||raw.calls.length>1024||
     !Array.isArray(raw.accesses)||raw.accesses.length>2048)return null;
  const nat=x=>Number.isSafeInteger(x)&&x>=0;
  if(!['visited','started','completed','merged','reads','writes','unconfirmed','idDrops','skippedList'].every(k=>nat(raw[k]))||
     raw.completed>raw.started||raw.merged>raw.completed||typeof raw.sampled!=='boolean'||typeof raw.clipped!=='boolean')return null;
  const scalar=v=>/^(?:true|false|nil|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|"(?:[^"\\\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ufeff\u061c\u200e\u200f]|\\(?:\d{3}|[abfnrtv"\\]))*")$/.test(v);
  const value=v=>typeof v==='string'&&v.length<=170&&(scalar(v)||/^(?:table#\d+|fn\d+|<(?:native|unknown|table|string:\d+|nonfinite)>)$/.test(v));
  const tuple=(xs,n)=>Array.isArray(xs)&&xs.length===Math.min(n,6)&&xs.every(value);
  const calls=[],accesses=[],sites=new Map();
  let retained=0;
  for(const row of raw.calls){
    if(!Array.isArray(row)||row.length!==13)return null;
    const [tick,end,thread,proto,pc,target,ret,argc,retc,args,results,hits,last]=row;
    if(![tick,end,thread,proto,pc,target,ret,argc,retc,hits,last].every(nat)||!hits||!tick||
       end<=tick||last<end||!tuple(args,argc)||!tuple(results,retc))return null;
    const call={tick,end,thread,proto,pc,target,ret,argc,retc,args,results,hits,last};
    calls.push(call);
    retained+=hits;
    const key=proto+'/'+pc;
    if(!sites.has(key))sites.set(key,{targets:new Set(),examples:[]});
    const site=sites.get(key);
    site.targets.add(target);
    site.examples.push(call);
  }
  if(retained>raw.completed||raw.calls.length>raw.completed-raw.merged)return null;
  for(const row of raw.accesses){
    if(!Array.isArray(row)||row.length!==9)return null;
    const [tick,thread,proto,pc,kind,id,key,before,after]=row;
    if(![tick,thread,proto,pc,id].every(nat)||!tick||!id||!['R','W','U','S'].includes(kind)||
       ![key,before,after].every(value))return null;
    accesses.push({tick,thread,proto,pc,kind,id,key,before,after});
  }
  const writes=accesses.filter(x=>x.kind==='W'||x.kind==='S').length;
  if(writes>raw.writes||accesses.length-writes>raw.reads)return null;
  const observed=new Map(),links=[];
  const partial=raw.sampled||raw.clipped||!!(raw.idDrops||raw.skippedList||raw.unconfirmed);
  // These are matching observations, never a proof of the last writer.
  // The same upvalue can have different register indices in two closures.
  for(const x of accesses.sort((a,b)=>a.tick-b.tick)){
    const shared=x.kind==='U'||x.kind==='S';
    if(!shared&&!scalar(x.key))continue;
    const key=shared?'u'+x.id:'t'+x.id+'/'+x.key;
    if(x.kind==='S'||x.kind==='W')observed.set(key,x);
    else{
      const source=observed.get(key);
      if(source&&source.tick<x.tick&&source.after===x.after&&(scalar(x.after)||x.after.startsWith('table#'))){
        x.source=source;
        links.push(x);
      }else observed.delete(key);
    }
  }
  const at=x=>'fn'+x.proto+' @'+x.pc;
  const list=(xs,n)=>xs.join(', ')+(n>xs.length?', … ('+n+' total)':'');
  const blocks=[{text:'-- Observed Luau calls and state · '+retained+' paired calls · '+links.length+
    ' matching reads'+(partial?' · partial recording':'')+'\n-- Per-run examples only. Matching values do not prove the last writer.'}];
  for(const x of [...calls,...accesses].sort((a,b)=>a.tick-b.tick)){
    let text;
    if(x.args){
      text='fn'+x.target+'('+list(x.args,x.argc)+') → ('+list(x.results,x.retc)+') @'+x.ret+
        (x.hits>1?' · ×'+x.hits+' through step '+x.last:'');
    }else{
      const name=x.kind==='U'||x.kind==='S'?'upvalue#'+x.id+' (slot '+x.key+')':'table#'+x.id+'['+x.key+']';
      text=x.kind==='S'||x.kind==='W'?name+' = '+x.after+' (was '+x.before+')':
        name+' → '+x.after+(x.source?' · matches '+at(x.source)+' step '+x.source.tick:'');
    }
    blocks.push({text:'-- '+x.tick+' T'+x.thread+' · '+at(x)+' · '+text,proto:x.proto,pc:x.pc,tick:x.tick});
  }
  return {calls,accesses,sites,links,blocks,writes,retained,partial,merged:raw.merged,completed:raw.completed};
}

if (typeof module === 'object' && module.exports) module.exports = {executionBlocks,recoverDynamicTrace};
