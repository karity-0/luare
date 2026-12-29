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
function executionBlocks(rows, trace=false) {
  const blocks=[],nums=Number.isSafeInteger,matching=new Map(),packed=new Map();
  const single=s=>String(s).replace(/[\r\n\u2028\u2029]/g,' ');
  const {ops,recognized,invalid,sampled,data}=decodeExecution(rows);
  const push=(row,text)=>blocks.push({row,text});
  const metadata=o=>'#'+o.tick+' · T'+o.thread+' · d'+o.depth+' · ƒ'+o.proto+' pc '+o.pc+' · L'+o.line;
  const val=v=>typeof v==='number'?'v'+v:!trace&&/^<[a-z]+(?::\d+)?>$/.test(v)?'unknown_'+v.slice(1,-1).replace(':','_'):v;
  const list=a=>a===null?'?':a.map(val).join(', ');
  const multi=o=>o.want===-1;
  const fmt=r=>r.length?r.join(', '):'no values';
  const call=o=>o.name+'('+list(o.args)+')';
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
  const keep=new Set(), frequency=new Map();
  for(let i=1;i<ops.length;i++){
    const o=ops[i];
    const key=[o.thread,o.proto,o.pc,o.kind,o.name,branch(o)?o.edge:''].join('/');
    const count=frequency.get(key)||0;frequency.set(key,count+1);
    if(!sampled||trace||count<3||o.output||o.source||o.kind==='return'||o.kind==='call'&&o.result===null)
      keep.add(i);
  }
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
  let last=0, skipped=0;
  function flush(){
    if(skipped){push(rows[0],indent()+'-- '+skipped+' repeated operations · see Trace');skipped=0;}
  }
  function render(o){
    const {id,kind,name,args,want,result,edge,output}=o;
    if(!trace)close(o);
    if(sampled&&o.tick-last>256){
      flush();close();push(o.row,'-- … step '+o.tick.toLocaleString('en-US'));
    }
    last=o.tick;
    if(!keep.has(id)){skipped++;return;}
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
      expr='-- '+val(args?.[0])+'['+val(args?.[1])+'] = '+val(args?.[2]);
    }else{
      if(kind==='read')expr=val(args?.[0])+'['+val(args?.[1])+']';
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
            const names=result.map((_,i)=>'v'+id+(i?'_'+(i+1):''));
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
    if(!trace&&(summaries.has(r.event)||matching.has(r)||packed.has(r.seq)||expanded.has(r.seq)))continue;
    if(!trace&&r.event==='read'&&r.cached_value===true)continue;
    flush();
    if(j===rows.length-1)close();
    if(r.event==='error'){
      const tail=callTail(r,trace);
      if(tail.length)push(r,'-- Last operations\n-- '+tail.join('\n-- '));
    }
    const tag=trace?'-- event '+r.seq+' · '+single(r.event)+' · T'+(r.thread??'?')+' · L'+r.line+'\n':'';
    push(r,tag+indent()+r.code);
  }
  return blocks;
}

if (typeof module === 'object' && module.exports) module.exports = {executionBlocks};
