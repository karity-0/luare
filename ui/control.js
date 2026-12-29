
// Render a compact view without changing the captured rows or evaluating text.
// Only combine adjacent activity within one thread. Every fold has a raw range.
function readableTrace(rows, ranges, source=rows, nested=false){
  const offer=!nested && rows.find(r=>r.event==='ui_choices' && Array.isArray(r.ui_paths));
  if(offer)rows=rows.filter(r=>r!==offer);
  const uses=new Map(), blocks=[];
  const ctor=/^local ([A-Za-z_]\w*) = ((?:Vector[23]\.new|UDim2?\.(?:new|fromScale|fromOffset)|Color3\.(?:new|fromRGB|fromHSV)|CFrame\.(?:new|Angles)|BrickColor\.new|TweenInfo\.new)\([A-Za-z0-9_., +\-]*\))$/;
  const write=/^([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+) = ([A-Za-z_]\w*)$/;
  const numericWrite=/^([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+) = (-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)$/;
  const read=/^do local _ = ([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.([A-Za-z_]\w*) end$/;
  const call=/^(?:local [A-Za-z_]\w* = )?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)[:.]([A-Za-z_]\w*)\(/;
  const isa=/^([A-Za-z_]\w*):IsA\("([A-Za-z_]\w*)"\) -- (true|false)(?: \(modeled hierarchy\))?$/;
  // Count conservatively, including references in hidden rows and strings.
  for(const row of rows){
    const m=/^local ([A-Za-z_]\w*) = /.exec(row.code);
    if(m)uses.set(m[1],0);
  }
  if(uses.size)for(const row of source){
    for(const [name] of row.code.matchAll(/[A-Za-z_]\w*/g))
      if(uses.has(name))uses.set(name,uses.get(name)+1);
  }
  // Name only logger locals whose declaration and initial Name write agree.
  // Unknown syntax disables renaming for the trace, never guess inside literals.
  const aliases=new Map(), pending=new Map(), reserved=new Set(
    'and break do else elseif end false for function if in local nil not or repeat return then true until while continue self'.split(' '));
  const create=/^local ([A-Za-z_]\w*) = Instance\.new\("[A-Za-z_]\w*"(?:, [A-Za-z_]\w*)?\)$/;
  let canRename=true;
  for(let i=0;i<rows.length;i++){
    const r=rows[i], init=r.event==='call' && create.exec(r.code);
    if(init)pending.set(init[1],i);
    const name=r.event==='write' && /^([A-Za-z_]\w*)\.Name = "([A-Za-z][A-Za-z0-9_ ]{1,46})"$/.exec(r.code);
    if(!name || !pending.has(name[1]))continue;
    const start=pending.get(name[1]);
    pending.delete(name[1]);
    if(i-start>16 || !rows.slice(start+1,i+1).every(x=>x.thread===r.thread && x.event==='write' && x.code.startsWith(name[1]+'.')))continue;
    const base=name[2].replace(/ +([A-Za-z0-9_])/g,(_,c)=>c.toUpperCase()).trim();
    if(base)aliases.set(name[1],base[0].toLowerCase()+base.slice(1));
  }
  if(aliases.size)for(const r of source){
    if(r.event==='ui_choices' || r.code.startsWith('--'))continue;
    if(r.code.includes(' = {') && /[{,]\s*\w+\s*=/.test(r.code)){canRename=false;break;}
    if(/[\r\n']|\[=*\[/.test(r.code)){canRename=false;break;}
    for(const [id] of r.code.matchAll(/[A-Za-z_]\w*/g)){
      if(reserved.size>=50000){canRename=false;break;}
      reserved.add(id);
    }
    if(!canRename)break;
  }
  if(!canRename)aliases.clear();
  const counters=new Map();
  for(const [id,base] of aliases){
    let candidate=base,n=counters.get(base)||1;
    if(base===id){aliases.delete(id);continue;}
    while(reserved.has(candidate))candidate=base+(++n);
    counters.set(base,n);reserved.add(candidate);aliases.set(id,candidate);
  }
  const rename=text=>!aliases.size?text:text.replace(/"(?:\\.|[^"\\])*(?:"|$)|--.*|[A-Za-z_]\w*/g,
    (id,pos)=>aliases.has(id) && !/[.:]/.test(text[pos-1]||'')?aliases.get(id):id);
  const safe=r=>r && !r.external && !r.stack_omitted && r.code.length<=1024 && !/[\r\n\u2028\u2029]/.test(r.code);
  // Only the location prefix varies. Numbers in the message are significant.
  const errorKey=r=>r.event==='protected_error' && r.code.startsWith('-- protected error: ') &&
    r.code.replace(/^(-- protected error: "[^":\r\n]+:)\d+:/,'$1*:');
  // Keep hidden effects (for example a source load) as boundaries.
  const group=new WeakMap();
  let segment=0;
  for(const r of source){
    if(!['write','task_wait','task_resume','calculation','condition','condition_limit','step',
         'branch_summary','line_summary','call_summary'].includes(r.event))++segment;
    group.set(r,segment);
  }
  function repeatedWrites(i){
    const first=rows[i], wait=first.event==='task_wait', width=wait?3:1;
    if(!wait && first.event!=='write')return;
    if(wait && !/^task\.wait\((?:\d+(?:\.\d+)?)?\)$/.test(first.code))return;
    let count=0, target, start, last, step;
    for(let j=i;j+width<=rows.length;j+=width){
      const batch=rows.slice(j,j+width);
      if(!batch.every((r,k)=>adjacent(first,r) && group.get(r)===group.get(first) &&
          r.stack_id===rows[i+k].stack_id && r.line===rows[i+k].line && !r.timed_out && !r.action))break;
      if(wait && (batch[0].event!=='task_wait' || batch[0].code!==first.code ||
          batch[1].event!=='task_resume' || batch[1].code!=='-- thread '+first.thread+' resumed'))break;
      const write=batch.at(-1);
      const m=write.event==='write' && /^([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)+) = (-?\d+(?:\.\d+)?)$/.exec(write.code);
      if(!m || count && target!==m[1])break;
      const n=Number(m[2]);
      if(String(n)!==m[2] || Math.abs(n)>Number.MAX_SAFE_INTEGER)break;
      if(!count){target=m[1];start=n;}
      else if(count===1)step=n-start;
      else if(n-last!==step || start+step*count!==n)break;
      last=n;
      ++count;
    }
    if(count<3)return;
    const variable=target.startsWith('i.')?'index':'i';
    const header=step?variable+' = '+start+', '+last+(step===1?'':', '+step):(target.startsWith('_.')?'index':'_')+' = 1, '+count;
    const text='for '+header+' do  -- 관측한 반복을 요약함 × '+count+'\n'+
      (wait?'    '+first.code+'\n':'')+'    '+target+' = '+(step?variable:start)+'\nend';
    return {text,end:i+count*width-1};
  }
  const adjacent=(a,b)=>safe(a)&&safe(b)&&a.thread===b.thread;
  for(let i=0;i<rows.length;){
    const first=rows[i], next=rows[i+1];
    let end=i,row=first,text=row.code;
    const loop=repeatedWrites(i);
    if(loop){text=loop.text;end=loop.end;}
    else if(adjacent(first,next)){
      const lookup=first.event==='read' && read.exec(first.code);
      const invoke=lookup && next.event==='call' && call.exec(next.code);
      const value=first.event==='call' && ctor.exec(first.code);
      const assign=value && next.event==='write' && write.exec(next.code);
      const series=first.event==='write'&&first.stack_id&&numericWrite.exec(first.code);
      if(series&&!first.action&&!first.timed_out&&!/^(?:_|observedValue|ipairs)\./.test(series[1])){
        // Display every recorded value, including repeats. No inferred
        // increment, intermediate value or loop count is synthesized.
        const values=[series[2]];
        for(let j=i+1;j<rows.length&&values.length<24;j++){
          const r=rows[j];
          if(!adjacent(first,r)||r.event!=='write'||r.line!==first.line||r.action||r.timed_out||
              group.get(r)!==group.get(first)||
              r.stack_id!==first.stack_id||r.seq!==first.seq+values.length)break;
          const m=numericWrite.exec(r.code);
          if(!m||m[1]!==series[1])break;
          values.push(m[2]);
        }
        if(values.length>=5){
          end=i+values.length-1;
          text='for _, observedValue in ipairs({'+values.join(', ')+'}) do  -- '+values.length+
            ' recorded writes\n    '+series[1]+' = observedValue\nend';
        }
      }else if(invoke && lookup[1]===invoke[1] && lookup[2]===invoke[2]){
        row=next; text=row.code; ++end;
      }else if(assign && value[1]===assign[2] && uses.get(value[1])===2){
        row=next; text=assign[1]+' = '+value[2]; ++end;
      }else if(first.event==='call' && isa.test(first.code)){
        const owner=isa.exec(first.code)[1], yes=[];
        let j=i;
        for(;j<rows.length && adjacent(first,rows[j]) && rows[j].event==='call';j++){
          const test=isa.exec(rows[j].code);
          if(!test || test[1]!==owner)break;
          if(test[3]==='true')yes.push(test[2]);
        }
        if(j-i>=3){
          end=j-1;
          text='-- '+(aliases.get(owner)||owner)+':IsA × '+(j-i)+'  →  '+(yes.join(', ')||'all false');
        }
      }else if(lookup && next.event==='task_wait' && /^task\.wait\((?:[0-9.eE+-]+)?\)$/.test(next.code)){
        // Fold only complete, identical read/wait/resume triples. Leave
        // a pending wait visible and never infer an unobserved loop guard.
        let j=i;
        while(adjacent(first,rows[j]) && adjacent(first,rows[j+1]) && adjacent(first,rows[j+2]) &&
              rows[j].event==='read' && rows[j].code===first.code && rows[j].stack_id===first.stack_id &&
              rows[j].line===first.line && rows[j+1].event==='task_wait' && rows[j+1].code===next.code &&
              rows[j+1].stack_id===next.stack_id && rows[j+1].line===next.line &&
              rows[j+2].event==='task_resume' && rows[j+2].code==='-- thread '+first.thread+' resumed' &&
              !rows[j+2].timed_out && !rows[j+2].action)j+=3;
        if(j-i>=9){
          end=j-1;
          text='for _ = 1, '+((j-i)/3)+' do  -- recorded waits\n    '+first.code+'\n    '+next.code+'\nend';
        }
      }else if(first.event==='task_wait' && first.code==='task.wait()'){
        // The logger can sample waits. Count visible pairs only.
        let j=i;
        while(adjacent(first,rows[j]) && adjacent(first,rows[j+1]) &&
              rows[j].event==='task_wait' && rows[j].line===first.line && rows[j].code===first.code &&
              rows[j+1].event==='task_resume' && rows[j+1].code==='-- thread '+first.thread+' resumed' &&
              !rows[j+1].timed_out && !rows[j+1].action)j+=2;
        if(j-i>=4){
          end=j-1;
          text='task.wait()  -- '+((j-i)/2)+' recorded waits on thread '+first.thread;
        }
      }else if(errorKey(first)){
        const key=errorKey(first);
        while(adjacent(first,rows[end+1]) && errorKey(rows[end+1])===key)++end;
        if(end>i)text+='  × '+(end-i+1);
      }else if(['coroutine_resume','protected_error','task_resume'].includes(first.event) &&
               text.startsWith('-- ') && first.line===next.line){
        while(adjacent(first,rows[end+1]) && rows[end+1].line===first.line &&
              rows[end+1].stack_id===first.stack_id && rows[end+1].event===first.event && rows[end+1].code===text)++end;
        if(end>i)text+='  × '+(end-i+1);
      }
    }
    if(end>i)ranges.set(row,{first,last:rows[end],count:end-i+1});
    // Keep the call, drop just its unused synthetic result binding.
    const unused=row.event==='call' && safe(row) && /^local ([A-Za-z_]\w*) = ([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*[:.][A-Za-z_]\w*\([^()]*\))$/.exec(text);
    if(unused && uses.get(unused[1])===1 && !create.test(text) && !text.includes('--') &&
       !rows[end+1]?.code.startsWith('('))text=unused[2];
    text=rename(text);
    const prev=blocks.at(-1)?.row;
    if(prev && (prev.event==='write' && (create.test(first.code) || ctor.test(first.code) && create.test(next?.code||'')) ||
        prev.thread!==first.thread && !first.event.startsWith('task_')))text='\n'+text;
    blocks.push({row,text});
    i=end+1;
  }
  const terminal=source.at(-1);
  const exploration=terminal?.exploration;
  if(exploration?.primary && Array.isArray(exploration.attempts)){
    const lines=[];
    const comment=value=>'-- '+String(value).slice(0,1024).replace(/[\r\n\u2028\u2029]/g,' ');
    for(const [id,run] of [exploration.primary,...exploration.attempts.slice(0,7)].entries()){
      if(!run?.profile)continue;
      lines.push(comment('Run '+(id+1)+' · seed '+run.seed+' · argument '+(run.arg??'none')+' · '+JSON.stringify(run.profile)));
      if(Array.isArray(run.conditions))for(const c of run.conditions.slice(0,32))
        if(typeof c?.predicate==='string' && typeof c.result==='boolean')
          lines.push(comment(c.predicate+' → '+c.result));
      const outputs=id===0?source.filter(r=>r.event==='output').map(r=>r.code):
        Array.isArray(exploration.added)?exploration.added.find(f=>f?.trial===id)?.observations?.outputs:null;
      if(Array.isArray(outputs))for(const value of outputs.slice(0,16))lines.push(comment(value));
      else if(run.reason)lines.push(comment(run.reason));
    }
    if(lines.length)blocks.push({row:terminal,text:lines.join('\n')});
  }
  if(Array.isArray(terminal?.requested_urls)){
    const urls=terminal.requested_urls.slice(0,64).filter(u=>typeof u==='string' && u.length<=2048);
    const lines=urls.map(u=>'-- '+JSON.stringify(u).replace(/[\u2028\u2029]/g,' '));
    if(terminal.urls_clipped)lines.push('-- More URLs omitted');
    if(lines.length)blocks.push({row:terminal,text:'-- Requested URLs\n'+lines.join('\n')});
  }
  if(offer){
    // Replay effects have their own thread and stack identifiers. Link the
    // display to the observation point, not a made-up primary row number.
    const parts=[];
    for(const [i,path] of offer.ui_paths.slice(0,16).entries()){
      if(!path || typeof path.label!=='string' || !['Activated','MouseButton1Click'].includes(path.event))continue;
      const title=("-- Simulated "+path.name+"."+path.event+" · "+JSON.stringify(path.label)+" · "+path.status)
        .replace(/[\r\n\u2028\u2029]/g,' ');
      if(!Array.isArray(path.rows)){parts.push(title);continue;}
      const seen=path.rows.slice(0,4096).filter(r=>r && typeof r.event==='string' && typeof r.code==='string');
      const rendered=readableTrace(seen,new WeakMap(),seen,true).map(b=>rename(b.text));
      if(path.clipped)rendered.push('-- partial replay');
      const body=rendered.join('\n').split('\n').map(s=>s?'    '+s:'').join('\n');
      parts.push(title+'\nlocal function simulatedInput'+(i+1)+'()\n'+body+'\nend');
    }
    if(Number.isSafeInteger(offer.ui_skipped) && offer.ui_skipped>0)
      parts.push('-- '+offer.ui_skipped+' additional inputs not explored');
    blocks.push({row:offer,text:'\n'+parts.join('\n\n')});
  }
  return blocks;
}

// The Discord worker uses the same renderer on JSON data from an isolated run.
if (typeof module === 'object' && module.exports) module.exports = {readableTrace};

// A projection of observed events. Never run expressions supplied by a trace.
function recoveredFlow(rows, regions, ranges){
  const decision=r=>r.event==='condition'||r.event==='condition_limit';
  const original=r=>decision(r)?'-- '+r.code.replace(/^--\s*/,'').replace(/[\r\n\u2028\u2029]/g,' '):r.code;
  const flat=()=>rows.map(row=>({row,text:original(row)}));
  if(!Array.isArray(regions)||regions.length>1200||!rows.length ||
     rows.some((r,i)=>!Number.isSafeInteger(r.seq)||r.seq<1||i&&rows[i-1].seq>=r.seq))return flat();
  const lower=n=>{
    let a=0,b=rows.length;
    while(a<b){const m=(a+b)>>1;if(rows[m].seq<n)a=m+1;else b=m;}
    return a;
  };
  const turns=[0];
  for(let i=1;i<rows.length;i++)turns.push(turns[i-1]+Number(rows[i].thread!==rows[i-1].thread));
  const spans=[];
  const keys=new Set(['then','else','skip','while','exit','repeat','until','for']);
  for(const b of regions){
    if(!b||!keys.has(b.kind)||![b.first,b.last,b.thread,b.proto,b.pc,b.test,b.join].every(Number.isSafeInteger)
       ||b.first<1||b.last<b.first||b.last>=rows.at(-1).seq)continue;
    const a=lower(b.first), z=lower(b.last+1)-1;
    if(a>z||rows[a].thread!==b.thread||turns[a]!==turns[z])continue;
    const site=[b.thread,b.proto,b.pc,b.join].join('/');
    if(b.kind==='for'){
      if(Number.isSafeInteger(b.index)&&Math.abs(b.index)<=1e9&&!b.test)
        spans.push({a,z,b,site,kind:'for',children:[]});
      continue;
    }
    const tail=['repeat','until'].includes(b.kind);
    const r=rows[tail?z:a];
    if(r.seq!==b.test||r.event!=='condition'||r.proto!==b.proto||r.pc!==b.pc||
       typeof r.result!=='boolean'||typeof r.jump_when_true!=='boolean'||typeof r.predicate!=='string'||
       r.predicate.length>192||typeof r.values!=='string'||r.values.length>256)continue;
    const jump=r.result===r.jump_when_true;
    if(jump!==['else','skip','exit','until'].includes(b.kind))continue;
    const truth=/^truthy\(([A-Za-z_]\w*(?:\.\w+)*(?::(?:IsA|HasTag|FindFirstChild|FindFirstDescendant|GetAttribute)\("[\w .-]{1,80}"\))?)\)$/.exec(r.predicate);
    const reversed=/^(-?\d{1,10}) (<|<=) ([A-Za-z_]\w*)$/.exec(r.predicate);
    const predicate=reversed?reversed[3]+' '+(reversed[2]==='<'?'>':'>=')+' '+reversed[1]:r.predicate;
    const cmp=/^([A-Za-z_]\w*(?:\.\w+)*) (==|~=|<|<=|>|>=) (true|false|nil|-?\d+(?:\.\d+)?|[A-Za-z_]\w*(?:\.\w+)*|"(?:[^"\\\x00-\x1f]|\\["\\])*")$/.exec(predicate);
    if(!truth&&!cmp||/[\r\n\u2028\u2029]/.test(r.predicate))continue;
    const invert=tail?!r.jump_when_true:r.jump_when_true;
    const expr=truth?(invert?'not ':'')+truth[1]:!invert?predicate:
      ['==','~='].includes(cmp[2])?cmp[1]+(cmp[2]==='=='?' ~= ':' == ')+cmp[3]:'not ('+predicate+')';
    const kind=['then','else','skip'].includes(b.kind)?'if':tail?'repeat':'while';
    const m=/^([A-Za-z_]\w*) = (-?\d{1,10})$/.exec(r.values);
    spans.push({a,z,b,r,site,expr,kind,tail,jump,children:[],name:m?.[1],value:m?Number(m[2]):null,cmp});
  }
  // Equal ranges can arise when a loop body consists of just one conditional.
  spans.sort((x,y)=>x.a-y.a||y.z-x.z||Number(y.kind==='for')-Number(x.kind==='for')||Number(y.tail===true)-Number(x.tail===true));
  // Consecutive tests with a shared false or true destination form
  // a short circuit. Never infer a right operand that wasn't evaluated.
  for(let i=spans.length-2;i>=0;i--){
    const a=spans[i], b=spans[i+1];
    if(!b||a.kind!=='if'||b.kind!=='if'||a.jump||a.a+1!==b.a||
        a.b.thread!==b.b.thread||a.b.proto!==b.b.proto||
        a.r.destination!==b.r.pc||!Number.isSafeInteger(a.r.target)||
        b.expr.length>384||b.compound)continue;
    const and=a.r.target===b.r.target&&a.b.join===b.b.join;
    const or=a.r.target===b.r.fallthrough;
    if(!and&&!or)continue;
    const left=and?a.expr:a.expr.startsWith('not ')?a.expr.slice(4):'not ('+a.expr+')';
    b.expr=left+(and?' and ':' or ')+b.expr;
    b.a=a.a;b.compound=true;b.cmp=null;
    spans.splice(i,1);
  }
  const root={a:0,z:rows.length-1,children:[]}, stack=[root];
  for(const x of spans){
    while(stack.length>1&&x.a>stack.at(-1).z)stack.pop();
    const parent=stack.at(-1);
    if(stack.length>24||x.z>parent.z||parent.r&&
        (parent.tail?x.z===parent.z:x.a===parent.a))continue;
    parent.children.push(x);
    stack.push(x);
  }
  function fill(x){
    let i=x.a+(x.compound?1:0)+Number(!!x.r&&!x.tail);
    const out=[];
    const leaves=end=>{while(i<end)out.push({row:rows[i],a:i,z:i++});};
    for(const child of x.children){
      leaves(child.a);fill(child);out.push(child);i=child.z+1;
    }
    leaves(x.z+1-Number(!!x.tail));
    x.body=out;
  }
  fill(root);
  const indent=s=>s.split('\n').map(line=>'    '+line).join('\n');
  const offset=(name,n)=>name+(n===0?'':(n>0?' + ':' - ')+Math.abs(n));
  const same=(xs,f)=>xs.every(x=>f(x)===f(xs[0]));
  // Merge only matching sites and reproduce every observed argument.
  function merge(bodies,values,name){
    if(!same(bodies,b=>b.length))return null;
    const lines=[];
    for(let i=0;i<bodies[0].length;i++){
      const group=bodies.map(b=>b[i]), first=group[0];
      if(first.row){
        const write=first.row.event==='write';
        if(!write&&first.row.event!=='output')return null;
        if(!group.every(x=>x.row?.event===first.row.event&&x.row.line===first.row.line))return null;
        if(write&&first.row.code.startsWith(name+'.'))return null;
        if(same(group,x=>x.row.code)){lines.push(first.row.code);continue;}
        const pattern=write?/^([A-Za-z_]\w*(?:\.\w+)+) = (-?\d{1,10})$/:/^(print|warn)\((-?\d{1,10})\)$/;
        const args=group.map(x=>pattern.exec(x.row.code));
        if(args.some(x=>!x)||!same(args,x=>x[1]))return null;
        const delta=Number(args[0][2])-values[0];
        if(!args.every((x,k)=>Number(x[2])===values[k]+delta))return null;
        lines.push(args[0][1]+(write?' = ':'(')+offset(name,delta)+(write?'':')'));
      }else{
        if(!group.every((x,k)=>x.kind==='if'&&x.name===name&&x.value===values[k]&&
            x.site===first.site&&x.expr===first.expr&&numericTest(x)))return null;
        const branch=conditional(group,name);
        if(branch===null)return null;
        lines.push(branch);
      }
    }
    return lines.join('\n');
  }
  function numericTest(x){
    if(!x.cmp||x.cmp[1]!==x.name||!/^-?\d{1,10}$/.test(x.cmp[3]))return false;
    const a=x.value,b=Number(x.cmp[3]);
    return x.r.result===({'==':a===b,'~=':a!==b,'<':a<b,'<=':a<=b,'>':a>b,'>=':a>=b})[x.cmp[2]];
  }
  function conditional(group,name){
    const yes=group.filter(x=>!x.jump), no=group.filter(x=>x.jump);
    const body=xs=>name?merge(xs.map(x=>x.body),xs.map(x=>x.value),name):sequence(xs[0].body).map(b=>b.text).join('\n');
    const t=yes.length?body(yes):'-- not observed';
    if(t===null)return null;
    let code='if '+group[0].expr+' then\n'+indent(t||'-- no logged effects');
    if(no.length&&no.every(x=>x.b.kind==='else')){
      const chain=no.every(x=>x.body.length===1&&x.body[0].kind==='if'&&
        x.body[0].b.join===x.b.join&&x.body[0].b.proto===x.b.proto);
      const f=body(no);
      if(f===null)return null;
      if(chain&&f.startsWith('if '))return code+'\nelse'+f;
      code+='\nelse\n'+indent(f||'-- no logged effects');
    }else if(no.some(x=>x.body.length))return null;
    return code+'\nend';
  }
  function loop(xs){
    const x=xs[0], last=xs.at(-1), numeric=x.kind==='for', pre=x.kind==='while';
    if(xs.length<2||!numeric&&(!last.jump||xs.slice(0,-1).some(y=>y.jump)||
       !xs.every(y=>y.expr===x.expr&&y.name===x.name&&numericTest(y))))return null;
    const v=xs.map(y=>numeric?y.b.index:y.value), step=v[1]-v[0];
    if(!step||!v.every((n,i)=>n===v[0]+i*step))return null;
    const name=numeric?x.body.find(y=>y.kind==='if')?.name||'i':x.name;
    if(!name||['print','warn','end','if','do','then','for','while','repeat','until','local','return'].includes(name))return null;
    const passes=pre?xs.slice(0,-1):xs;
    const body=merge(passes.map(y=>y.body),v,name);
    if(!body)return null;
    if(numeric)return 'for '+name+' = '+v[0]+', '+v.at(-1)+(step===1?'':', '+step)+' do\n'+indent(body)+'\nend';
    const update=name+(step>0?' += ':' -= ')+Math.abs(step);
    if(pre)return 'local '+name+' = '+v[0]+'\nwhile '+x.expr+' do\n'+indent(body+'\n'+update)+'\nend';
    return 'local '+name+' = '+(v[0]-step)+' -- inferred\nrepeat\n'+indent(update+'\n'+body)+'\nuntil '+x.expr;
  }
  function sequence(nodes){
    const blocks=[];
    let failedThrough=0;
    for(let i=0;i<nodes.length;){
      const x=nodes[i];
      if(x.row){blocks.push({row:x.row,text:original(x.row)});i++;continue;}
      let end=i+1, text=null;
      if(x.kind!=='if'&&i>=failedThrough){
        while(end<nodes.length&&nodes[end].kind===x.kind&&nodes[end].site===x.site&&
              (x.kind==='for'||!nodes[end-1].jump))end++;
        text=loop(nodes.slice(i,end));
        if(!text)failedThrough=end;
      }
      if(!text){
        end=i+1;
        if(x.kind==='if'&&(x.b.kind!=='skip'||x.compound))text=conditional([x],null);
        if(!text){
          const test=x.r?[{row:x.r,text:original(x.r)}]:[];
          const body=sequence(x.body);
          blocks.push(...(x.tail?body.concat(test):test.concat(body)));
          i++;continue;
        }
      }
      // A receiver test already in the guard must not appear as a second call.
      if(x.kind==='if' && !x.compound && x.r.inputs?.length===1 && Array.isArray(x.r.inputs)){
        const prev=blocks.at(-1);
        const call=x.expr.replace(/^not /,'');
        if(prev && prev.row.event==='call' && prev.row.seq===x.r.inputs[0] &&
           prev.text===prev.row.code && call.includes(':') &&
           [call+' -- true',call+' -- false',call+' -- modeled: nil'].includes(prev.text))blocks.pop();
      }
      const part=rows.slice(x.a,nodes[end-1].z+1).filter(r=>!decision(r));
      const row=part[0]||x.r;
      if(part.length>1)ranges.set(row,{first:row,last:part.at(-1),count:part.length});
      blocks.push({row,text});i=end;
    }
    return blocks;
  }
  const result=sequence(root.body);
  if(result[0]?.row.event==='start')result[0].text='-- Observed flow. External calls simulated. Loop updates inferred.';
  return result;
}
