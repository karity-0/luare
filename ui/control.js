
// Render a compact view without changing the captured rows or evaluating text.
// Only combine adjacent activity within one thread. Every fold has a raw range.
// Fold whole recorded polling cycles, never a guessed loop or a partial tail.
// Match raw events too: a cached read can be hidden in either display.
function foldRecordedCycles(blocks,source,ranges){
  const positions=new Map(source.map((r,i)=>[r,i])), keys=new Map(), view=[];
  const identity=r=>{
    if(keys.has(r))return keys.get(r);
    if(!r||!Number.isSafeInteger(r.stack_id)||!Number.isSafeInteger(r.thread)||
       r.external||r.clipped||r.stack_omitted||r.action||r.timed_out||r.sample_limit||
       typeof r.code!=='string'||r.code.length>1024||/[\r\n\u2028\u2029]/.test(r.code))return null;
    // Time advances between waits. Keep every other field, including branch
    // and frame provenance, and retain the original range for inspection.
    const {seq,virtual_time,due,...fields}=r;
    let key;
    try{key=JSON.stringify(fields);}catch{return null;}
    keys.set(r,key);
    return key;
  };
  for(let i=0;i<blocks.length;){
    const b=blocks[i],r=b.row,at=positions.get(r);
    const output=r.event==='output'&&ranges;
    if(at===undefined||!Number.isSafeInteger(r.seq)||(!output&&r.event!=='task_wait')||!identity(r)){
      view.push(b);i++;continue;
    }
    let width=1;
    if(!output){
      const resume=source[at+1];
      if(resume?.event!=='task_resume'||resume.thread!==r.thread||
         resume.code!=='-- thread '+r.thread+' resumed'){view.push(b);i++;continue;}
      width=2;
      while(width<24){
        const q=source[at+width];
        if(!q||q.thread!==r.thread||!['read','call'].includes(q.event))break;
        width++;
      }
      if(width<3||source[at+width]?.event!=='task_wait'){view.push(b);i++;continue;}
    }
    let n=1;
    while(n<=width&&i+n<blocks.length&&positions.get(blocks[i+n].row)<at+width)n++;
    if(n>width||positions.get(blocks[i+n]?.row)!==at+width){view.push(b);i++;continue;}
    let count=1;
    next:while(i+(count+1)*n<=blocks.length){
      const index=at+width*count;
      for(let j=0;j<width;j++){
        const q=source[index+j];
        if(!q||q.seq!==r.seq+width*count+j||source[at+j]?.seq!==r.seq+j||
           q.thread!==r.thread||!identity(q)||identity(q)!==identity(source[at+j]))break next;
      }
      for(let j=0;j<n;j++){
        const a=blocks[i+j],z=blocks[i+count*n+j];
        if(a.text!==z.text||positions.get(a.row)+width*count!==positions.get(z.row))break next;
      }
      count++;
      if(!output&&source[index+width]?.event!=='task_wait')break;
    }
    if(count<3){view.push(b);i++;continue;}
    const last=source[at+width*count-1];
    const label=count+(output?' identical outputs':' recorded wait cycles')+' · events '+r.seq+'–'+last.seq;
    if(ranges)ranges.set(r,{first:r,last,count:width*count});
    view.push({...b,text:'-- '+label+' · expand for all\n'+b.text,folded:true});
    for(let j=1;j<n;j++)view.push(blocks[i+j]);
    i+=count*n;
  }
  return view;
}
// A print sequence can identify a compact equivalent loop. It cannot
// distinguish a source loop from unrolled calls or a VM dispatch loop.
// Reuse a constructor body only if every instance stays local to its
// iteration. Preserve varying literals in execution order (including repeats).
function foldInstanceRuns(blocks,source,ranges){
  if(!ranges||!blocks.some(b=>b.text.includes('Instance.new(')))return blocks;
  const positions=new Map(source.map((r,i)=>[r,i])),view=[],refs=new Map();
  const ids=/[A-Za-z_]\w*/g;
  blocks.forEach((b,i)=>{
    for(const [id] of b.text.matchAll(ids)){
      if(!refs.has(id))refs.set(id,[i,i]);
      else refs.get(id)[1]=i;
    }
  });
  if(refs.has('_')&&blocks.some(b=>/\b_\b/.test(b.text.replace(/do local _ = /g,''))))return blocks;
  let variable='observedValues';
  while(refs.has(variable))variable+='_';
  const ctor=/^local ([A-Za-z_]\w*) = Instance\.new\("(\w+)"\)$/;
  function group(start,kind,width=48){
    const first=blocks[start]?.row,at=positions.get(first),names=new Map(),lines=[],numbers=[];
    if(at===undefined||!Number.isSafeInteger(first.thread))return;
    let end=start,last=at-1;
    for(;end<blocks.length&&end-start<width;end++){
      const b=blocks[end],line=b.text.trim(),m=ctor.exec(line);
      if(end>start&&m?.[2]===kind)break;
      if(/[\x00-\x1f]/.test(line)||line.length>256||/[\r\n'\\;]|--/.test(line))break;
      if(m){
        if(names.has(m[1]))return;
        names.set(m[1],names.size);
      }else{
        const target=/^(?:do local _ = )?(\w+)\.\w+(?: = | end$)/.exec(line);
        if(!target||!names.has(target[1]))break;
      }
      const until=positions.get(ranges.get(b.row)?.last||b.row);
      if(positions.get(ranges.get(b.row)?.first||b.row)!==last+1||!(until>last)||until-last>5)return;
      for(let k=last+1;k<=until;k++){
        const r=source[k];
        if(r.thread!==first.thread||r.clipped||r.external||r.stack_omitted||
           !['call','write','read'].includes(r.event))return;
      }
      last=until;
      lines.push(line.replace(/"[^"]*"|[A-Za-z_]\w*|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g,(v,k)=>{
        if(names.has(v)&&line[k-1]!=='.')return '\x01'+names.get(v)+'\x01';
        if(/^-?\d/.test(v))return '\x02'+(numbers.push(v)-1)+'\x02';
        return v;
      }));
    }
    if(!names.size||lines.length<3||lines.some(l=>/[\x00\x03-\x1f]/.test(l)))return;
    for(const [id,k] of names){
      const [a,z]=refs.get(id);
      if(a<start||z>=end&&(k!==0||blocks[z].row.event!=='callback'))return;
    }
    return {at,last,end,thread:first.thread,names:[...names.keys()],body:lines.join('\n'),numbers};
  }
  for(let i=0;i<blocks.length;){
    const b=blocks[i],kind=ctor.exec(b.text.trim())?.[2],first=kind&&group(i,kind);
    if(!first){view.push(b);i++;continue;}
    const groups=[first];
    while(groups.length<256){
      const prev=groups.at(-1),next=group(prev.end,kind,first.end-i);
      if(!next||next.at!==prev.last+1||next.thread!==first.thread||next.body!==first.body)break;
      groups.push(next);
    }
    if(groups.length<3){view.push(b);i++;continue;}
    // A frame listener may update every created object. Require the exact
    // same object order and no other use outside the creation sites.
    const escaped=groups.filter(g=>refs.get(g.names[0])[1]>=g.end);
    let array='',update=null;
    if(escaped.length){
      const index=refs.get(escaped[0].names[0])[1],target=blocks[index];
      if(escaped.length!==groups.length||groups.some(g=>refs.get(g.names[0])[1]!==index)||
         !target.text.includes('  -- observed listener')||target.text.length>131072){
        view.push(b);i++;continue;
      }
      const names=new Set(groups.map(g=>g.names[0]));
      let shared=false;
      for(let j=groups.at(-1).end;j<index&&!shared;j++)
        for(const [id] of blocks[j].text.matchAll(ids))if(names.has(id)){shared=true;break;}
      const lines=target.text.split('\n'),data=[];
      if(shared||lines.length!==3+groups.length*2||lines.at(-1)!=='end'){
        view.push(b);i++;continue;
      }
      for(let k=0;k<groups.length;k++){
        const id=groups[k].names[0],line=lines[3+2*k];
        if(lines[2+2*k]!=='    do local _ = '+id+'.Parent end'||!line.startsWith('    '+id+'.Position = '))break;
        const m=/^    \w+\.Position = UDim2\.new\(0, (-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?), 0, (-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\)$/.exec(line);
        if(!m)break;
        data.push('{'+m[1]+', '+m[2]+'}');
      }
      if(data.length!==groups.length){view.push(b);i++;continue;}
      array='observedInstances'+i;
      while(refs.has(array))array+='_';
      update=()=>{target.text=lines.slice(0,2).join('\n')+'\n    for index, xy in ipairs({\n        '+
        data.join(',\n        ')+'\n    }) do  -- observed frame positions\n        local item = '+array+
        '[index]\n        do local _ = item.Parent end\n        item.Position = UDim2.new(0, xy[1], 0, xy[2])\n    end\nend';};
    }
    const cols=first.numbers.map((_,j)=>j).filter(j=>groups.some(g=>g.numbers[j]!==first.numbers[j]));
    const body=first.body.replace(/\x01(\d+)\x01/g,(_,j)=>first.names[j])
      .replace(/\x02(\d+)\x02/g,(_,j)=>cols.includes(+j)?variable+'['+(cols.indexOf(+j)+1)+']':first.numbers[j]);
    const data=groups.map(g=>'{'+cols.map(j=>g.numbers[j]).join(', ')+'}');
    const header=cols.length?'for _, '+variable+' in ipairs({\n    '+data.join(',\n    ')+'\n}) do':'for _ = 1, '+groups.length+' do';
    const last=source[groups.at(-1).last];
    ranges.set(b.row,{first:b.row,last,count:groups.at(-1).last-first.at+1});
    if(update)update();
    view.push({row:b.row,folded:true,text:(array?'local '+array+' = {}\n':'')+header+'  -- '+groups.length+
      ' observed instances\n    '+body.replace(/\n/g,'\n    ')+(array?'\n    '+array+'[#'+array+' + 1] = '+first.names[0]:'')+'\nend'});
    i=groups.at(-1).end;
  }
  return view;
}

function numericGrid(pairs,i){
  // A rectangle is valid only when every inner sequence is identical.
  const width=pairs.findIndex(p=>p[0]!==pairs[0][0]);
  if(width<2||pairs.length%width||pairs.length/width<2)return;
  const axis=values=>{
    const step=values[1]-values[0];
    if(!step||!Number.isSafeInteger(step)||!Number.isSafeInteger(values.at(-1)+step)||
       !values.every((v,n)=>!n||v-values[n-1]===step))return;
    return values[0]+', '+values.at(-1)+(step===1?'':', '+step);
  };
  const inner=axis(pairs.slice(0,width).map(p=>p[1]));
  const outer=axis(pairs.filter((_,n)=>n%width===0).map(p=>p[0]));
  if(!inner||!outer||!pairs.every(([x,y],n)=>x===pairs[n-n%width][0]&&y===pairs[n%width][1]))return;
  return {end:i+pairs.length-1,text:'for i = '+outer+' do  -- inferred from '+pairs.length+
    ' outputs\n    for j = '+inner+' do\n        print(i, j)\n    end\nend'};
}
function outputRun(rows,i,listener){
  const first=rows[i];
  const root=listener&&first.listener_root===true&&first.frame_calls===undefined;
  if(first.event!=='output'||!Number.isSafeInteger(first.stack_id)||!Number.isSafeInteger(first.seq)||
     !Number.isSafeInteger(first.thread)||!root&&(!Array.isArray(first.frame_calls)||!first.frame_calls.length||
     first.frame_calls.length>64||!first.frame_calls.every(Number.isSafeInteger)))return;
  const values=[],grid=[],prev=rows[i-1];
  const pairPattern=/^print\((-?\d+), (-?\d+)\)$/;
  if(pairPattern.test(first.code)&&prev?.event==='output'&&prev.thread===first.thread&&
     prev.stack_id===first.stack_id&&prev.seq+1===first.seq&&pairPattern.test(prev.code))return;
  let start,step,paired;
  for(let j=i;j<rows.length&&j<i+256;j++){
    const r=rows[j],n=j-i;
    if(r.event!=='output'||n&&r.recent_branch?.guard||r.thread!==first.thread||r.line!==first.line||r.stack_id!==first.stack_id||
       r.external||r.stack_omitted||r.clipped||r.seq!==first.seq+n||r.code.length>128)break;
    if(root ? r.listener_root!==true||r.frame_calls!==undefined :
       !Array.isArray(r.frame_calls)||r.frame_calls.length!==first.frame_calls.length||
       !first.frame_calls.every((v,k)=>r.frame_calls[k]===v))break;
    const pair=pairPattern.exec(r.code);
    if(pair&&!values.length){
      const nums=pair.slice(1).map(Number);
      if(!nums.every((v,k)=>Number.isSafeInteger(v)&&String(v)===pair[k+1]))break;
      grid.push(nums);
      continue;
    }
    if(grid.length)break;
    const m=/^print\((-?\d+)(?:, ("[\x20-\x21\x23-\x5b\x5d-\x7e]{1,64}"))?\)$/.exec(r.code);
    if(!m||!Number.isSafeInteger(+m[1])||String(+m[1])!==m[1])break;
    const v=+m[1];
    if(!n){start=v;paired=!!m[2];}
    if(!!m[2]!==paired||paired&&v!==n+1)break;
    if(n===1)step=v-start;
    if(n&&(!step||!Number.isSafeInteger(step)||v-(start+(n-1)*step)!==step||!Number.isSafeInteger(n*step)))break;
    values.push(paired?m[2]:v);
  }
  if(grid.length){
    if(grid.length===256&&rows[i+256]?.event==='output'&&pairPattern.test(rows[i+256].code))return;
    return numericGrid(grid,i);
  }
  if(values.length<3||!paired&&!Number.isSafeInteger(values.at(-1)+step))return;
  const header=paired?'i, value in ipairs({'+values.join(', ')+'})':'i = '+start+', '+values.at(-1)+(step===1?'':', '+step);
  return {end:i+values.length-1,text:'for '+header+' do  -- inferred from '+values.length+' outputs\n    print('+
    (paired?'i, value':'i')+')\nend'};
}

function observedGuard(row,text){
  const branch=row.recent_branch,g=branch?.guard;
  if(row.event!=='output'||!g||typeof g.result!=='boolean'||!Number.isSafeInteger(g.step)||
     !Number.isSafeInteger(branch.pc)||!Number.isSafeInteger(branch.proto)||
     ![' == ',' < ',' <= ','truthy'].includes(g.op))return text;
  const scalar=v=>typeof v==='string'&&v.length<=40&&/^(?:nil|true|false|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)$/.test(v);
  const reg=n=>Number.isInteger(n)&&n>=0&&n<=255;
  if(!reg(g.left)||!scalar(g.lhs))return text;
  const literal=s=>s==='nil'?null:s==='true'?true:s==='false'?false:Number(s);
  const lhs=literal(g.lhs);
  if(typeof lhs==='number'&&!Number.isFinite(lhs))return text;
  let expr='r'+g.left;
  const defs=['local '+expr+' = '+g.lhs];
  if(g.op!=='truthy'){
    if(!scalar(g.rhs)||!(g.right===-1||reg(g.right)))return text;
    const rhs=literal(g.rhs);
    if(typeof rhs==='number'&&!Number.isFinite(rhs)||g.left===g.right&&lhs!==rhs)return text;
    if(g.op!==' == '&&!(typeof lhs==='number'&&typeof rhs==='number'))return text;
    if((g.op===' == '?lhs===rhs:g.op===' < '?lhs<rhs:lhs<=rhs)!==g.result)return text;
    if(g.right>=0&&g.right!==g.left)defs.push('local r'+g.right+' = '+g.rhs);
    expr+=g.op+(g.right===-1?g.rhs:'r'+g.right);
  }else if((lhs!==null&&lhs!==false)!==g.result)return text;
  if(!g.result)expr='not ('+expr+')';
  return 'do  -- observed VM branch ƒ'+branch.proto+' PC '+branch.pc+'\n    '+defs.join('\n    ')+
    '\n    if '+expr+' then\n        '+text.replace(/\n/g,'\n        ')+'\n    end\nend';
}

// Keep the original row objects and click targets. Entry steps identify
// separate calls even when their source lines coincide.
function observedFunctions(blocks,source,ranges){
  const frames=new Map(),positions=new Map();
  source.forEach((r,i)=>{
    positions.set(r,i);
    if(Number.isSafeInteger(r.stack_id)&&Array.isArray(r.frames))frames.set(r.stack_id,r.frames);
  });
  const indent=text=>text.split('\n').map(line=>'    '+line).join('\n');
  function activation(r){
    if(!['output','read','protected_error'].includes(r.event)||r.stack_omitted||r.external||
       !Number.isSafeInteger(r.thread)||!Array.isArray(r.frame_calls)||r.frame_calls.length<2||
       r.frame_calls.length>64||!r.frame_calls.every(Number.isSafeInteger))return;
    if(r.event==='read'&&!r.code.startsWith('do local _ = '))return;
    const [idx,entry]=r.frame_calls,proto=frames.get(r.stack_id)?.[idx]?.proto;
    if(Number.isSafeInteger(proto)&&proto>=0&&entry>0)return {entry,proto,thread:r.thread};
  }
  for(let i=0;i<blocks.length;){
    const b=blocks[i],first=b.row,a=activation(first);
    if(!a||first.event!=='output'){i++;continue;}
    let end=i,outputs=1;
    for(let j=i+1;j<blocks.length;j++){
      const r=blocks[j].row,next=activation(r);
      if(!next||a.thread!==next.thread||a.entry!==next.entry||a.proto!==next.proto)break;
      const prev=blocks[j-1].row;
      const from=positions.get(ranges?.get(prev)?.last||prev),to=positions.get(r);
      if(!(from<to)||source.slice(from+1,to).some(x=>x.thread!==a.thread||
        !['condition','condition_limit','calculation','step'].includes(x.event)))break;
      if(r.event==='output')outputs++;
      end=j;
    }
    if(outputs>=2||b.text.startsWith('for ')){
      const name='observedFn'+a.proto+'_'+a.entry;
      b.folded=true;
      // Identical guards separated by an effect must stay on either side
      // of it. Factor only identical, self-contained scalar print branches.
      const guards=new Map();
      for(let j=i;j<=end;j++){
        const t=blocks[j].text;
        if(t.startsWith('do  -- observed VM branch ')&&/\n        print\((?:nil|true|false|-?\d+)\)\n    end\nend$/.test(t)){
          if(!guards.has(t))guards.set(t,[]);
          guards.get(t).push(j);
        }
      }
      for(const [guard,sites] of guards)if(sites.length>1){
        const helper='observedBranch'+a.entry+'_'+sites[0];
        for(const j of sites)blocks[j].text=helper+'()';
        blocks[sites[0]].text='local function '+helper+'()  -- repeated observed branch\n'+indent(guard)+'\nend\n'+helper+'()';
      }
      for(let j=i;j<=end;j++)blocks[j].text=indent(blocks[j].text);
      b.text='local function '+name+'()  -- observed effects only\n'+b.text;
      blocks[end].text+='\nend\n'+name+'()';
    }
    i=end+1;
  }
  return blocks;
}

function lookupHistory(row){
  const history=row.nil_origins;
  if(!Array.isArray(history)||!history.length||history.length>8||!Number.isSafeInteger(row.error_step))return;
  let previous=0;
  for(const entry of history){
    if(!entry||typeof entry.key!=='string'||!/^[A-Za-z_]\w{0,63}$/.test(entry.key)||
       /^(and|break|do|else|elseif|end|false|for|function|if|in|local|nil|not|or|repeat|return|then|true|until|while|continue)$/.test(entry.key)||
       !Number.isSafeInteger(entry.read)||!Number.isSafeInteger(entry.write)||typeof entry.global!=='boolean'||
       entry.read<=previous||entry.read>=row.error_step||entry.write>=row.error_step||
       (entry.write<=entry.read&&!(history.length===1&&entry.write===0&&entry.global)))return;
    previous=entry.write;
  }
  return history;
}

// Parse only the logger's scalar grammar. A string containing a closing
// parenthesis or a comment must never escape its quoted argument.
function protectedCall(row,count){
  if(row.protected_by!=='pcall'||row.external||row.clipped||row.stack_omitted)return;
  const suffix=' -- failed'+(count>1?' × '+count:'');
  const literal=/^(?:"(?:[^"\\\x00-\x1f\u2028\u2029]|\\[^\r\n\u2028\u2029])*"|nil|true|false|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/;
  let call=row.failed_call;
  const wrap=expr=>'pcall(function()\n    '+expr+'\nend)'+suffix;
  if(row.failed_operation==='write'&&call==='(nil)[nil] = nil'&&row.code.endsWith(' | attempted '+call))return wrap(call);
  if(row.failed_operation==='read'&&typeof call==='string'&&row.code.endsWith(' | attempted '+call)&&
     (call==='(nil)[nil]'||/^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+$/.test(call)))return wrap('local _ = '+call);
  if(row.failed_operation==='environment'&&typeof call==='string'&&row.code.endsWith(' | attempted '+call)&&
     /^setfenv\((?:[A-Za-z_]\w*(?:\.\w+)*|\d+), environment\)$/.test(call))
    return wrap(call+' -- placeholder arguments');
  if(row.error_host==='error'){
    const prefix='-- protected error: ';
    if(!row.code.startsWith(prefix))return;
    const value=row.code.slice(prefix.length);
    if(value.length>1024||literal.exec(value)?.[0]!==value)return;
    // The captured error already contains its location.
    call='error('+value+', 0)';
  }else{
    if(typeof call!=='string'||call.length>2048||!call.endsWith(')')||!row.code.includes(' | attempted '+call))return;
    const name=row.failed_operation==='vararg'&&call.startsWith('(...)(')?'(...)(':
      row.failed_operation==='literal'&&call.startsWith('(nil)(')?'(nil)(':
      /^[A-Za-z_]\w*(?:(?:\.[A-Za-z_]\w*)|(?:\[-?\d+(?:\.\d+)?\]))*(?::[A-Za-z_]\w*)?\(/.exec(call)?.[0];
    if(!name)return;
    let rest=call.slice(name.length,-1),n=0;
    function consume(depth){
      const token=literal.exec(rest)?.[0];
      if(token){rest=rest.slice(token.length);return true;}
      if(depth===3||!rest.startsWith('{'))return false;
      rest=rest.slice(1);
      if(rest.startsWith('}')){rest=rest.slice(1);return true;}
      for(let j=0;j<12;j++){
        if(!rest.startsWith('['))return false;
        const key=literal.exec(rest.slice(1))?.[0];
        if(!key||key==='nil'||!rest.startsWith('] = ',key.length+1))return false;
        rest=rest.slice(key.length+5);
        if(!consume(depth+1))return false;
        if(rest.startsWith('}')){rest=rest.slice(1);return true;}
        if(!rest.startsWith(', '))return false;
        rest=rest.slice(2);
      }
      return false;
    }
    while(rest){
      if(++n>7||!consume(0))return;
      if(!rest)break;
      if(!rest.startsWith(', ')||rest.length===2)return;
      rest=rest.slice(2);
    }
    if(name==='pcall('&&row.call_pc===undefined&&/^pcall\(nil(?:, |\))/.test(call))
      return n===row.argument_count+1?call+suffix:undefined;
    if(n!==row.argument_count)return;
    if(name==='(...)(')return 'pcall(function(...)\n    '+call+'\nend)'+suffix;
    const history=lookupHistory(row),lookup=history?.at(-1);
    if(history?.length>1&&history.every(x=>x.write>0)&&!lookup.global){
      // Nil is observed, the originating table's identity may be unknown.
      // Never turn a field lookup into a call on an unrelated global.
      // Model only the nil results. This local is a snapshot, not an
      // assertion that all of the reads used a single original table.
      const fields=lookup.key==='missingFields'?'observedFields':'missingFields';
      const slot=lookup.key==='slotValue'?'observedSlot':'slotValue';
      const writes=['local '+fields+' = {}  -- observed nil fields only',
        ...history.map((x,i)=>{
          const base=typeof x.base==='string'&&/^[a-zA-Z_]\w{0,63}$/.test(x.base)?x.base+'.':'';
          return (i?'':'local ')+slot+' = '+fields+'.'+x.key+
            (i===0?'  -- '+name.slice(0,-1):'')+(x.global||base?'  -- '+(x.global?'global ':base)+x.key:'');
        }), 'local '+lookup.key+' = '+slot];
      return wrap(writes.join('\n    ')+'\n    '+lookup.key+'('+call.slice(name.length));
    }
    if(lookup&&name!==lookup.key+'('){
      // A table key is a useful alias, not proof of a global binding.
      const alias=lookup.global?'':'local '+lookup.key+' = '+name.slice(0,-1)+'\n    ';
      call=alias+lookup.key+'('+call.slice(name.length);
    }
  }
  return 'pcall(function()\n    '+call+'\nend)'+suffix;
}

// Prefer the instruction graph when it can account for the entire run.
// Fail closed on unplaced calls, dynamic loads and input-dependent effects.
function structuredClean(source){
  const tail=source.at(-1);
  if(!tail?.trace_ir||tail.event!=='return'||tail.exploration||tail.requested_urls?.length||
     source.some(r=>r.external||r.clipped||['protected_error','blocked','error','source_load',
       'task_error','callback_error','ui_choices','task_pending','task_cancel'].includes(r.event)))return;
  try{
    const api=typeof liftTraceIR==='function'?{liftTraceIR,optimizeTraceIR,renderTraceIR,joinTracePlan}:
      typeof require==='function'?require('./trace_ir.js'):null;
    if(!api)return;
    const plan=tail.static_ir&&api.joinTracePlan(tail.trace_ir,tail.static_ir);
    const ir=api.liftTraceIR(plan||tail.trace_ir,plan?'combined':false);
    if(ir.holes)return;
    const blocks=api.renderTraceIR(api.optimizeTraceIR(ir),source);
    if(!blocks.length||!blocks.some(b=>/\b(?:function|for|if|while|repeat)\b/.test(b.text)&&
      !b.text.trimStart().startsWith('--')))return;
    if(blocks.some(b=>b.origin==='static'&&!b.text.includes('not observed')))
      blocks.unshift({row:source[0],text:'-- Includes static paths not observed during this run'});
    blocks[0].folded=true;
    return blocks;
  }catch{return;}
}

// Each task has its own thread. Attach it only to its recorded schedule,
// retaining nested tasks and yields without borrowing background events.
function listenerBody(fn,rename,depth=0,budget={rows:512},context){
  if(!Array.isArray(fn?.rows)||fn.rows.length>budget.rows||depth>8||
     !fn.rows.every(r=>r&&r.thread===fn.thread&&typeof r.code==='string'&&typeof r.event==='string'))
    return ['-- partial task'];
  budget.rows-=fn.rows.length;
  const blocks=readableTrace(fn.rows,new WeakMap(),fn.rows,true);
  const code=blocks.map(b=>rename(b.text));
  if(depth<8&&Array.isArray(fn.tasks))for(const child of fn.tasks.slice(0,48)){
    if(!Number.isSafeInteger(child?.thread))continue;
    const at=blocks.findIndex(b=>b.row.event==='task_schedule'&&b.row.task_thread===child.thread);
    if(at<0)continue;
    const ref=/task\.(defer|delay|spawn)\((?:[-+.\deE]+, )?(callback\d+)(?=[,)])/.exec(code[at]);
    const body=listenerBody(child,rename,depth+1,budget,context);
    if(child.status!=='returned'||child.clipped)body.push('-- task '+(child.status==='error'?'failed':'partial'));
    const target=ref&&blocks[at-1]?.row;
    if(target?.event==='callback'&&'callback'+target.callback_id===ref[2]&&
       Number.isInteger(target.params)&&target.params>=0&&target.params<65&&
       blocks.filter(b=>b.row.event==='task_schedule'&&b.text.includes(ref[2])).length===1){
      const args=Array.from({length:target.params},(_,k)=>'arg'+(k+1));
      if(target.vararg)args.push('...');
      const name=ref[1]+'Task'+child.thread;
      code[at-1]='local function '+name+'('+args.join(', ')+')\n    '+body.join('\n').replace(/\n/g,'\n    ')+'\nend';
      code[at]=code[at].replace(ref[2],name);
    }else code[at]+='\n-- Observed task T'+child.thread+'\n'+body.join('\n');
  }
  if(context&&depth<8){
    const {paths,attached,trail}=context;
    for(let i=1;i<blocks.length;i++){
      const def=blocks[i-1].row,link=blocks[i].row;
      if(def.event!=='callback'||link.event!=='call'||!['Connect','Once'].includes(link.action)||
         !Number.isSafeInteger(link.connection)||def.callback_id!==link.callback_id||
         link.seq!==def.seq+1||!Number.isInteger(def.params)||def.params<0||def.params>64||
         !Number.isSafeInteger(def.callback_id)||!link.code.endsWith(':'+link.action+'(callback'+def.callback_id+')'))continue;
      const matching=paths.filter(p=>Array.isArray(p?.via)&&p.via.length===trail.length&&
        p.via.every((v,k)=>v===trail[k])&&p.status==='return'&&Array.isArray(p.callbacks)&&
        p.callbacks.length===1&&p.callbacks[0]?.connection===link.connection&&p.callbacks[0]?.callback_id===link.callback_id);
      if(matching.length!==1)continue;
      const path=matching[0],listener=path.callbacks[0];
      if(attached.has(path)||listener.clipped||listener.status!=='returned'||!Number.isSafeInteger(path.signal)||
         !['MouseEnter','MouseLeave','MouseButton1Down','MouseButton1Up','Activated','MouseButton1Click'].includes(path.event))continue;
      const name='on'+path.event+def.callback_id;
      if(blocks.filter(b=>b.text.includes('callback'+def.callback_id)).length>2)continue;
      attached.add(path);
      const body=listenerBody(listener,rename,depth+1,{rows:512},{paths,attached,trail:[...trail,path.signal]});
      const args=Array.from({length:def.params},(_,k)=>'arg'+(k+1));
      if(def.vararg)args.push('...');
      const label=JSON.stringify(String(path.label)).replace(/[\u2028\u2029]/g,' ');
      code[i-1]='-- Simulated follow-up '+label+'\nlocal function '+name+'('+args.join(', ')+')\n    '+
        (body.join('\n')||'-- no observable effects').replace(/\n/g,'\n    ')+'\nend';
      code[i]=code[i].replace('(callback'+def.callback_id+')','('+name+')');
    }
  }
  return code;
}

function readableTrace(rows, ranges, source=rows, nested=false, expand=false){
  if(!nested&&!expand){
    const program=structuredClean(source);
    if(program)return program;
  }
  const offer=!nested && rows.find(r=>r.event==='ui_choices' && Array.isArray(r.ui_paths));
  if(offer)rows=rows.filter(r=>r!==offer);
  const uses=new Map(), blocks=[];
  const stacks=new Map(),conditions=new Map();
  for(const r of source){
    if(Number.isSafeInteger(r.stack_id)&&Array.isArray(r.frames))stacks.set(r.stack_id,r.frames);
    if(r.event==='condition')conditions.set(r.seq,r.thread);
  }
  function nestedFailure(a,b){
    if(!a?.failed_call||b?.error_host!=='error'||a.thread!==b.thread||!Number.isSafeInteger(a.seq)||
       !Number.isSafeInteger(b.seq)||b.seq<=a.seq||b.seq-a.seq>8||
       !a.code.startsWith(b.code+' | attempted '))return;
    for(let seq=a.seq+1;seq<b.seq;seq++)if(conditions.get(seq)!==a.thread)return;
    const x=stacks.get(a.stack_id),y=stacks.get(b.stack_id);
    if(!x||!y||x.length!==y.length+2||y.length<3||x[1]?.host!=='pcall'||y[1]?.host!=='pcall'||
       !Number.isInteger(y[0]?.proto)||x[2]?.proto!==y[0].proto||
       !y.slice(1).every((f,k)=>f&&!f.truncated&&f.proto===x[k+3]?.proto&&
          f.host===x[k+3]?.host&&f.pc===x[k+3]?.pc))return;
    const inner=protectedCall(a,1),outer=protectedCall(b,1);
    if(inner&&outer)return outer.replace('\n',()=>'\n    '+inner.replace(/\n/g,'\n    ')+'\n');
  }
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
    (lookupHistory(r)?.map(x=>x.key).join('>')||'')+'|'+(r.protected_by==='pcall'?'pcall:':'')+(r.error_host==='error'?'error:':'vm:')+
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
    const branch=row.recent_branch,back=next?.recent_branch;
    const entry=branch?.guard&&branch.outcome==='fallthrough'&&back?.outcome==='jump'&&
      back.proto===branch.proto&&Number.isSafeInteger(branch.destination)&&
      branch.pc<branch.destination&&back.pc>branch.destination&&back.destination===branch.destination;
    const loop=repeatedWrites(i)||(!expand&&(!branch?.guard||entry)&&outputRun(rows,i,nested));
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
    const pair=!expand&&end===i&&first.event==='protected_error'&&nestedFailure(first,next);
    if(pair)end++;
    if(end>i)ranges.set(row,{first,last:rows[end],count:end-i+1});
    // Keep the call, drop just its unused synthetic result binding.
    const unused=row.event==='call' && safe(row) && /^local ([A-Za-z_]\w*) = ([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*[:.][A-Za-z_]\w*\([^()]*\))$/.exec(text);
    if(unused && uses.get(unused[1])===1 && !create.test(text) && !text.includes('--') &&
       !rows[end+1]?.code.startsWith('('))text=unused[2];
    text=rename(text);
    if(!expand&&row.event==='protected_error'&&row.error_host==='error'&&row.code.startsWith('-- protected error: '))
      text=text.replace('-- protected error: ','-- protected error (raised by error()): ');
    if(!expand&&row.event==='protected_error'&&typeof row.failed_call==='string'&&
       !/[\r\n\u2028\u2029]/.test(row.failed_call)){
      const site=Number.isSafeInteger(row.call_proto)&&Number.isSafeInteger(row.call_pc);
      const suffix=' | attempted '+row.failed_call+(site?' [nil, proto '+row.call_proto+' pc '+row.call_pc+']':'');
      if(row.code.endsWith(suffix)){
        text='-- attempted: '+row.failed_call+(site?'  -- nil · ƒ'+row.call_proto+' PC '+row.call_pc:'')+
          '\n'+row.code.slice(0,-suffix.length)+(end>i?'  × '+(end-i+1):'');
      }
    }
    const caught=pair||!expand&&row.event==='protected_error'&&protectedCall(row,end-i+1);
    if(caught)text=rename(caught);
    if(expand&&row.event==='protected_error'){
      const history=lookupHistory(row);
      if(history)text+=(history[0].write?'\n-- Lookup keys in write order: ':'\n-- Global read: ')+
        history.map(h=>h.key+' @'+(h.write||h.read)).join(' → ');
    }
    if(!expand&&(i===end||entry&&loop)&&safe(row))text=observedGuard(row,text);
    const prev=blocks.at(-1)?.row;
    if(prev && (prev.event==='write' && (create.test(first.code) || ctor.test(first.code) && create.test(next?.code||'')) ||
        prev.thread!==first.thread && !first.event.startsWith('task_')))text='\n'+text;
    blocks.push({row,text,folded:!!caught||!!loop&&row.event==='output'});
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
    const parts=[],attached=new Set();
    // Only splice unique, complete trials into their original declaration.
    // Reused handlers may observe different state on different inputs.
    const definitions=new Map(),links=new Map(),trials=new Map(),bindings=new Map();
    const unique=(map,id,value)=>map.set(id,map.has(id)?null:value);
    if(!expand){
      for(const b of blocks){
        const r=b.row,id=r.callback_id;
        if(!Number.isSafeInteger(id)||id<=0)continue;
        if(r.event==='callback')unique(definitions,id,b);
        if(r.event==='call'&&['Connect','Once'].includes(r.action)){
          unique(links,id,r);bindings.set(r,b);
        }
      }
      for(const p of offer.ui_paths.slice(0,16))if(!p?.via&&Array.isArray(p?.callbacks))
        for(const f of p.callbacks.slice(0,16))if(f)unique(trials,f.callback_id,f);
    }
    for(const [i,path] of offer.ui_paths.slice(0,16).entries()){
      if(attached.has(path))continue;
      if(!path || typeof path.label!=='string' || !['InputBegan','InputChanged','InputEnded','RenderStepped','FocusLost','ChildRemoved','Close','Activated','MouseButton1Click','Idled','MouseEnter','MouseLeave','MouseButton1Down','MouseButton1Up'].includes(path.event))continue;
      const via=Array.isArray(path.via)?path.via.slice(0,3).map(id=>JSON.stringify(offer.ui_paths.find(p=>p?.signal===id)?.label??id)).join(' → ')+' → ':'';
      const title=("-- Simulated "+via+path.name+"."+path.event+" · "+JSON.stringify(path.label)+" · "+path.status)
        .replace(/[\r\n\u2028\u2029]/g,' ');
      if(!Array.isArray(path.rows)){parts.push(title);continue;}
      if(!expand&&Array.isArray(path.callbacks)){
        const bodies=[];
        let remaining=512,linked=0;
        for(const fn of path.callbacks.slice(0,16)){
          if(!fn||![fn.callback_id,fn.connection,fn.thread].every(n=>Number.isSafeInteger(n)&&n>0)||
             !Array.isArray(fn.rows)||fn.rows.length>remaining||
             !fn.rows.every(r=>r&&r.thread===fn.thread&&typeof r.event==='string'&&typeof r.code==='string'))continue;
          remaining-=fn.rows.length;
          const trail=Array.isArray(path.via)?[...path.via,path.signal]:[path.signal];
          const code=listenerBody(fn,rename,0,{rows:512},{paths:offer.ui_paths.slice(0,16),attached,trail});
          if(fn.clipped||fn.status!=='returned')code.push(fn.status==='error'?'-- callback failed':'-- partial callback');
          if(!code.length&&!path.via&&path.event==='InputChanged'&&path.status==='return'){
            // A drag may require an earlier press. Keep the precondition
            // visible and only attach a unique verified listener replay.
            const follow=offer.ui_paths.slice(0,16).filter(p=>Array.isArray(p?.via)&&p.via.length===1&&
              p.signal===path.signal&&p.event===path.event&&p.status==='return'&&
              Array.isArray(p.callbacks)&&p.callbacks.length===1&&p.callbacks[0]?.callback_id===fn.callback_id&&
              p.callbacks[0].connection===fn.connection&&!p.callbacks[0].clipped&&p.callbacks[0].status==='returned'&&
              Array.isArray(p.callbacks[0].rows)&&p.callbacks[0].rows.length>0&&p.callbacks[0].rows.length<=remaining);
            const prior=follow.length===1&&offer.ui_paths.slice(0,16).find(p=>p?.signal===follow[0].via[0]&&
              p.event==='InputBegan'&&!p.via&&p.status==='return');
            if(prior&&typeof prior.name==='string'&&/^[\w.]{1,96}$/.test(prior.name)){
              const replay=follow[0].callbacks[0];
              if(replay.rows.every(r=>r&&r.thread===replay.thread&&typeof r.event==='string'&&typeof r.code==='string')){
                remaining-=replay.rows.length;
                code.push('-- Only observed after '+rename(prior.name)+'.InputBegan (standalone input had no effects)',
                  ...listenerBody(replay,rename,0,{rows:512}));
                attached.add(follow[0]);
              }
            }
          }
          if(!code.length)code.push('-- no observable effects'+(Number.isSafeInteger(fn.elapsed_steps)&&fn.elapsed_steps>=0?
            ' ('+fn.elapsed_steps+' VM steps elapsed)':''));
          const id=fn.callback_id,def=definitions.get(id),link=links.get(id),r=def?.row;
          const body='\n    '+code.join('\n').replace(/\n/g,'\n    ')+'\nend';
          if(!path.via&&path.event==='Close'&&id===2147483646&&path.signal===id&&fn.connection===id&&
             fn.status==='returned'&&!fn.clipped&&path.status==='return'){
            const result=/^return ([a-zA-Z_]\w*)$/.exec(rows.at(-1)?.code||'')?.[1];
            const writes=blocks.filter(b=>b.row.event==='table_write'&&b.text.startsWith(result+'.Close = '));
            const ref=writes.length===1&&/\.Close = callback(\d+)$/.exec(writes[0].text);
            const target=ref&&definitions.get(Number(ref[1]));
            if(result&&target&&target.row.seq+1===writes[0].row.seq&&target.row.params===0){
              let handler='callback'+ref[1];
              if(!reserved.has('onResultClose')&&!uses.has('onResultClose')&&
                 !rows.some(x=>x!==target.row&&x!==writes[0].row&&new RegExp('\\b'+handler+'\\b').test(x.code))){
                writes[0].text=result+'.Close = onResultClose';
                reserved.add('onResultClose');
                handler='onResultClose';
              }
              target.text=title+'\nlocal function '+handler+'('+(target.row.vararg?'...':'')+')'+body;
              target.folded=true;linked++;continue;
            }
          }
          if(!path.via&&r&&link&&trials.get(id)===fn&&link.connection===fn.connection&&
             link.code.endsWith(':'+link.action+'(callback'+id+')')&&
             r.thread===link.thread&&Number.isSafeInteger(r.seq)&&link.seq===r.seq+1&&
             Number.isInteger(r.params)&&r.params>=0&&r.params<=64&&typeof r.vararg==='boolean'&&
             fn.status==='returned'&&!fn.clipped&&path.status==='return'){
            const hints={InputBegan:['input','processed'],InputChanged:['input','processed'],InputEnded:['input','processed'],
              FocusLost:['enterPressed','input'],RenderStepped:['deltaTime'],ChildRemoved:['child'],Activated:['input','clickCount'],Idled:['idleSeconds'],
              MouseEnter:['x','y'],MouseLeave:['x','y'],MouseButton1Down:['x','y'],MouseButton1Up:['x','y']};
            const args=Array.from({length:r.params},(_,k)=>Number.isSafeInteger(path.signal)&&hints[path.event]?.[k]||'arg'+(k+1));
            if(r.vararg)args.push('...');
            let handler='callback'+id;
            const owner=String(path.name).split('.').at(-1);
            if(Number.isSafeInteger(path.signal)&&/^[a-zA-Z_]\w{0,48}$/.test(owner)&&uses.get(handler)===undefined&&
               !rows.some(x=>x!==r&&x!==link&&new RegExp('\\bcallback'+id+'\\b').test(x.code))){
              const label=aliases.get(owner)||owner;
              let base='on'+label[0].toUpperCase()+label.slice(1)+path.event;
              let candidate=base,n=1;
              while(reserved.has(candidate)||uses.has(candidate))candidate=base+(++n);
              reserved.add(candidate);
              const binding=bindings.get(link);
              binding.text=binding.text.replace('('+handler+')','('+candidate+')');
              handler=candidate;
            }
            def.text=title+'\nlocal function '+handler+'('+args.join(', ')+')  -- observed listener'+body;
            if(path.clipped)def.text+='\n-- Background timeline truncated';
            def.folded=true;
            linked++;
          }else bodies.push('local function callback'+id+'(...)  -- simulated · T'+fn.thread+body);
        }
        if(bodies.length){
          parts.push(title+'\nlocal function simulatedInput'+(i+1)+'()\n    '+
            bodies.join('\n').replace(/\n/g,'\n    ')+'\nend\n-- Listener effects only · expand for replay timeline'+
            (path.clipped?' (partial)':''));
          continue;
        }
        if(linked)continue;
      }
      const seen=path.rows.slice(0,4096).filter(r=>r && typeof r.event==='string' && typeof r.code==='string');
      const rendered=readableTrace(seen,new WeakMap(),seen,true,expand).map(b=>rename(b.text));
      if(path.clipped)rendered.push('-- partial replay');
      const body=rendered.join('\n').split('\n').map(s=>s?'    '+s:'').join('\n');
      parts.push(title+'\nlocal function simulatedInput'+(i+1)+'()\n'+body+'\nend');
    }
    if(Number.isSafeInteger(offer.ui_skipped) && offer.ui_skipped>0)
      parts.push('-- '+offer.ui_skipped+' additional inputs not explored');
    const index=blocks.at(-1)?.row?.event==='return'?blocks.length-1:blocks.length;
    if(parts.length)blocks.splice(index,0,{row:offer,text:'\n'+parts.join('\n\n'),folded:!expand&&offer.ui_paths.some(p=>p?.callbacks?.length)});
  }
  return expand||nested?blocks:observedFunctions(foldInstanceRuns(foldRecordedCycles(blocks,source,ranges),source,ranges),source,ranges);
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
