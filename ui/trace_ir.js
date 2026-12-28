// Convert the covered Luau instruction graph to ordered statements and
// immutable expression nodes. Reject unsupported shapes as a whole: the
// ordinary event projection is always available, including on old reports.
function liftTraceIR(data,staticPlan=false) {
  const requireIR = ok => { if (!ok) throw new Error('Unsupported trace shape'); };
  const identifier = s => {
    requireIR(typeof s==='string' && /^[A-Za-z_]\w{0,63}$/.test(s) &&
      !/^(and|break|do|else|elseif|end|false|for|function|if|in|local|nil|not|or|repeat|return|then|true|until|while|continue)$/.test(s));
    return s;
  };
  const integer=Number.isSafeInteger;
  requireIR(data?.version===1 && Array.isArray(data.functions) && data.functions.length<=128);
  const funcs=new Map(), used=new Set(), values=[];
  let budget=8192, work=50000, structures=0, holes=0;
  for(const f of data.functions){
    requireIR(integer(f.id)&&!funcs.has(f.id)&&Array.isArray(f.ops)&&f.ops.length &&
      (budget-=f.ops.length)>=0 && Array.isArray(f.locals)&&f.locals.length<=512&&
      Array.isArray(f.up)&&integer(f.params)&&f.params>=0&&f.params<=255);
    funcs.set(f.id,f);
  }
  const binary=new Map(Object.entries({ADD:'+',SUB:'-',DIV:'/',IDIV:'//',MUL:'*',POW:'^',MOD:'%',AND:'and',OR:'or'}));
  function lift(id,level){
    requireIR(funcs.has(id)&&!used.has(id)&&level<32);
    used.add(id);
    const f=funcs.get(id), ops=[], byPC=new Map(), locals=new Map(), back=new Map();
    for(const [reg,start,end,name] of f.locals){
      requireIR([reg,start,end].every(integer)&&reg>=0&&reg<256);
      if(!locals.has(reg))locals.set(reg,[]);
      locals.get(reg).push({start,end,name});
    }
    const local=(r,pc)=>locals.get(r)?.find(l=>l.start<=pc&&pc<l.end);
    let cursor=0;
    for(const raw of f.ops){
      const [pc,next,hits,before,op,a,b,c,d,aux,k]=raw;
      requireIR(pc===cursor&&[next,hits,before].every(integer)&&next>pc&&next<=pc+2&&hits>=0&&before>=-1);
      const available=hits>0||staticPlan&&raw.length===12;
      if(available)requireIR(typeof op==='string'&&op.length<=24&&[a,b,c,d,aux].every(integer)&&
        [a,b,c].every(n=>n>=0&&n<=255));
      const dest=available?pc+1+d:a;
      byPC.set(pc,ops.length);
      ops.push({pc,next,hits,available,before:staticPlan?-1:before,op,a,b,c,d,aux,k,dest,line:integer(raw[11])?raw[11]:-1});
      cursor=next;
    }
    byPC.set(cursor,ops.length);
    const index=pc=>{requireIR(byPC.has(pc));return byPC.get(pc);};
    const isBack=x=>x?.op==='JUMPBACK'||x?.op==='back';
    const guard=x=>x?.available&&x.op.startsWith('JUMPIF');
    for(let i=1;i<ops.length;i++){
      const x=ops[i];
      if(!isBack(x))continue;
      const head=index(x.dest);
      requireIR(head<i);
      if(guard(ops[i-1])&&ops[i-1].dest===x.next)back.set(head,i-1);
    }
    const params=Array.from({length:f.params},(_,r)=>identifier(local(r,f.vararg?1:0)?.name));
    if(f.vararg)params.push('...');
    const hole=site=>{holes++;return [{kind:'hole',site}];};
    function block(start,end,depth,ignoreRepeat=false,exit=-1){
      requireIR(depth<=48 && start>=0 && end<=ops.length && end>=start);
      if(start<end&&!ops[start].available && !(start===0&&f.vararg)){
        requireIR(!ops.slice(start,end).some(x=>x.available));
        return hole(ops[start]);
      }
      const body=[], regs=new Map();
      let open=null, site;
      const stmt=(kind,fields={})=>body.push({kind,site,...fields});
      const val=(kind,fields={})=>{
        const node={id:values.length,kind,site,...fields};
        values.push(node);
        return node;
      };
      const ref=name=>val('ref',{name:identifier(name)});
      const lit=value=>val('literal',{value});
      const constant=k=>{
        requireIR(Number.isFinite(k)||typeof k==='string'&&k.length<=8194&&/^"(?:[^"\\\x00-\x1f\u2028\u2029]|\\(?:[\\nrt"]|\d{3}))*"$/.test(k));
        return lit(k);
      };
      const key=k=>{constant(k);return identifier(k.slice(1,-1));};
      const read=r=>{
        const l=local(r,site.pc);
        if(l)return ref(l.name);
        const v=regs.get(r);
        requireIR(v);
        return v;
      };
      const list=(r,n)=>{
        if(n>=0)return Array.from({length:n},(_,i)=>read(r+i));
        requireIR(open&&open.r>=r);
        const tail=open;open=null;
        return [...list(r,tail.r-r),tail.v];
      };
      function put(r,v,at=site.next){
        const l=local(r,at);
        if(l){
          // Consecutive initializers enter scope together. Emit one parallel
          // declaration so references on the RHS still see the outer scope.
          const group=l.start===at?f.locals.filter(t=>t[1]===at).sort((a,b)=>a[0]-b[0]):[];
          if(group.length>1){
            requireIR(group.at(-1)[0]===r);
            const args=group.map(([slot])=>slot===r?v:regs.get(slot));
            requireIR(args.every(Boolean));
            stmt('locals',{targets:group.map(t=>ref(t[3])),args});
            for(const [slot] of group)regs.delete(slot);
          }else{
            stmt('assign',{declare:l.start===at,targets:[ref(l.name)],v});
            regs.delete(r);
          }
        }else regs.set(r,v);
      }
      const bin=(op,left,right)=>val('binary',{op,left,right});
      function negate(test){
        if(test.kind==='unary'&&test.op==='not ')return test.arg;
        if(test.kind==='binary'&&['==','~='].includes(test.op))return bin(test.op==='=='?'~=':'==',test.left,test.right);
        return val('unary',{op:'not ',arg:test});
      }
      function condition(x){
        const left=read(x.a);
        if(x.op==='JUMPIFNOT')return left;
        if(x.op==='JUMPIF')return val('unary',{op:'not ',arg:left});
        const op=new Map([['JUMPIFNOTEQ','=='],['JUMPIFEQ','~='],['JUMPIFNOTLT','<'],
          ['JUMPIFNOTLE','<='],['JUMPIFLT','<'],['JUMPIFLE','<=']]).get(x.op);
        requireIR(op);
        const cmp=bin(op,left,read(x.aux));
        return x.op==='JUMPIFLT'||x.op==='JUMPIFLE'?val('unary',{op:'not ',arg:cmp}):cmp;
      }
      for(let i=start;i<end;i++){
        requireIR(--work>0);
        const x=site=ops[i], {op,a,b,c,d,aux,k,pc,next}=x;
        if(!x.available){
          if(i===0&&f.vararg)continue;
          requireIR(!ops.slice(i,end).some(y=>y.available));
          break;
        }
        if(back.has(i)&&!(ignoreRepeat&&i===start)&&back.get(i)+1<end){
          const test=back.get(i);
          const part=block(i,test+1,depth+1,true,test+2);
          const tail=part.pop();
          requireIR(tail?.kind==='until');
          stmt('repeat',{body:part,test:tail.test});
          structures++;i=test+1;regs.clear();continue;
        }
        if(guard(x)){
          let test=condition(x), target=index(x.dest);
          const sibling=ops[i+1];
          // The two LOADBs materialize a comparison rather than an if body.
          if(target===i+2&&sibling.op==='LOADB'&&sibling.c===1&&ops[target].op==='LOADB'){
            const other=ops[target];
            requireIR(sibling.a===other.a&&sibling.b!==other.b&&!other.c);
            put(sibling.a,sibling.b?test:negate(test),other.next);
            i=target;continue;
          }
          if(guard(sibling)&&i+1<end&&
            (sibling.dest===x.dest||x.dest===sibling.next)){
            const both=sibling.dest===x.dest;
            const left=both?test:test.kind==='unary'&&test.op==='not '?test.arg:val('unary',{op:'not ',arg:test});
            test=bin(both?'and':'or',left,condition(sibling));
            target=index(sibling.dest);
            i++;
          }
          if(ignoreRepeat&&i===end-1&&isBack(ops[end])){
            stmt('until',{test:negate(test)});
            continue;
          }
          if(target===exit&&exit>end){
            stmt('if',{test:negate(test),body:[{kind:'break',site}],other:null});
            structures++;continue;
          }
          requireIR(target>i&&target<=end);
          const tail=ops[target-1];
          if(isBack(tail)&&tail.dest<=pc){
            requireIR(index(tail.dest)>=start);
            stmt('while',{test,body:block(i+1,target-1,depth+1,false,target)});
            i=target-1;
          }else{
            const hasElse=['JUMP','jump'].includes(tail.op)&&tail.dest>x.dest;
            const join=hasElse?index(tail.dest):target;
            requireIR(join<=end);
            const yes=block(i+1,target-Number(hasElse),depth+1,false,exit);
            const other=hasElse?block(target,join,depth+1,false,exit):null;
            if(!other&&yes.length===1&&yes[0].kind==='if'&&!yes[0].other)
              stmt('if',{test:bin('and',test,yes[0].test),body:yes[0].body,other:null});
            else stmt('if',{test,body:yes,other});
            i=join-1;
          }
          structures++;regs.clear();continue;
        }
        if(op==='FORNPREP'||op.startsWith('FORGPREP')){
          const numeric=op==='FORNPREP', tail=index(x.dest)-Number(numeric);
          requireIR(tail>i&&tail<end);
          const y=ops[tail];
          requireIR(y.dest===next&&(y.op===(numeric?'FORNLOOP':'FORGLOOP')||y.op==='loop'));
          const count=numeric?1:y.aux&255;
          requireIR(count>0&&count<=64);
          const names=Array.from({length:count},(_,j)=>identifier(local(a+(numeric?2:3)+j,next)?.name));
          const args=numeric?[read(a+2),read(a),read(a+1)]:regs.get(a)?.kind==='call'?[regs.get(a)]:list(a,3);
          stmt('for',{numeric,names,args,body:block(i+1,tail,depth+1,false,tail+1)});
          structures++;i=tail;regs.clear();continue;
        }
        const base=op.endsWith('K')?op.slice(0,-1):op;
        if(binary.has(base)){put(a,bin(binary.get(base),read(b),op===base?read(c):constant(k)));continue;}
        switch(op){
          case 'LOADNIL':put(a,lit('nil'));break;
          case 'LOADB':requireIR(!c);put(a,lit(b?'true':'false'));break;
          case 'LOADN':put(a,lit(d));break;
          case 'LOADK':put(a,constant(k));break;
          case 'MOVE':put(a,read(b));break;
          case 'GETGLOBAL':put(a,ref(key(k)));break;
          case 'GETUPVAL':put(a,ref(f.up[b]));break;
          case 'SETGLOBAL':case 'SETUPVAL':
            stmt('assign',{targets:[ref(op==='SETGLOBAL'?key(k):f.up[b])],v:read(a)});break;
          case 'NAMECALL':regs.set(a,val('method',{object:read(b),name:key(k)}));break;
          case 'GETTABLEKS':case 'GETTABLE':case 'GETTABLEN':
          case 'SETTABLEKS':case 'SETTABLE':case 'SETTABLEN':{
            const target=op.endsWith('KS')?val('field',{object:read(b),name:key(k)}):
              val('index',{object:read(b),key:op.endsWith('N')?lit(c+1):read(c)});
            if(op.startsWith('GET'))put(a,target);
            else if(target.object.kind==='table'){
              const table=target.object;
              const k=target.key?.value;
              const name=target.name||(typeof k==='string'&&/^"[A-Za-z_]\w*"$/.test(k)?identifier(k.slice(1,-1)):null);
              table.items.push(val('entry',{key:target.key,name,v:read(a)}));
              put(b,table);
            }else stmt('assign',{targets:[target],v:read(a)});
            break;
          }
          case 'DUPTABLE':case 'NEWTABLE':put(a,val('table',{items:[]}));break;
          case 'SETLIST':{
            const table=regs.get(a);
            requireIR(table?.kind==='table'&&aux===table.items.length+1);
            table.items.push(...list(b,c-1));put(a,table);break;
          }
          case 'CLOSURE':{
            let at=next;
            while(i+1<end&&ops[i+1].op==='capture')at=ops[++i].next;
            const fn=funcs.has(d)?lift(d,depth+1):{params:['...'],body:hole(x)};
            put(a,val('function',fn),at);structures++;break;
          }
          case 'CLOSEUPVALS':break;
          case 'MINUS':case 'NOT':case 'LENGTH':
            put(a,val('unary',{op:op==='NOT'?'not ':op==='MINUS'?'-':'#',arg:read(b)}));break;
          case 'CONCAT':{
            requireIR(c>b);
            let v=read(c);
            for(let r=c-1;r>=b;r--)v=bin('..',read(r),v);
            put(a,v);break;
          }
          case 'GETVARARGS':case 'CALL':case 'CALLFB':{
            const varargs=op==='GETVARARGS',callee=varargs?null:read(a);
            const method=callee?.kind==='method'?1:0;
            const v=varargs?val('varargs'):val('call',{callee,args:list(a+1+method,b?b-1-method:-1)});
            const count=(varargs?b:c)-1;
            if(count===0)stmt('effect',{v});
            else if(count<0)open={r:a,v};
            else if(count===1){v.single=true;put(a,v);}
            else if(ops[i+1]?.op?.startsWith('FORGPREP'))regs.set(a,v);
            else{
              const targets=Array.from({length:count},(_,j)=>{
                const l=local(a+j,next);requireIR(l?.start===next);return ref(l.name);
              });
              stmt('assign',{declare:true,targets,v});
            }
            break;
          }
          case 'RETURN':
            if(b!==1||i!==ops.length-1)stmt('return',{args:list(a,b-1)});
            break;
          default:requireIR(false);
        }
      }
      requireIR(!open);
      return body;
    }
    return {params,body:block(0,ops.length,level)};
  }
  const root=lift(data.root,0);
  requireIR(used.size===funcs.size);
  return {root,values,structures,holes};
}

function renderTraceIR(ir,rows){
  const blocks=[], calls=new Set();
  let remaining=512*1024, visits=24000, bytes=4*1024*1024;
  const priority=new Map([['or',1],['and',2],['==',3],['~=',3],['<',3],['<=',3],
    ['..',4],['+',5],['-',5],['*',6],['/',6],['//',6],['%',6],['^',8]]);
  const indent=depth=>'    '.repeat(depth);
  function line(site,depth,s){
    if((remaining-=s.length+depth*4+1)<0)throw Error('Trace display budget');
    const event=rows[site.before]||rows[0];
    const row=site.before===-1||site.line>0&&event.line!==site.line?{event:'instruction',line:site.line,code:s}:event;
    blocks.push({row,text:indent(depth)+s});
  }
  function expr(v,depth,min=0){
    if(--visits<0||depth>64)throw Error('Trace expression budget');
    let text,p=10;
    switch(v.kind){
      case 'ref':text=v.name;break;
      case 'varargs':text='...';break;
      case 'literal':text=String(v.value);p=text.startsWith('-')?7:9;break;
      case 'unary':p=7;text=v.op+expr(v.arg,depth,p+1);break;
      case 'binary':{
        p=priority.get(v.op);
        const right=v.op==='^'||v.op==='..';
        text=expr(v.left,depth,p+Number(right||p===3))+' '+v.op+' '+expr(v.right,depth,p+Number(!right));
        break;
      }
      case 'entry':text=(v.name||'['+expr(v.key,depth)+']')+' = '+expr(v.v,depth);break;
      case 'table':p=9;text='{'+args(v.items,depth)+'}';break;
      case 'field':case 'method':text=expr(v.object,depth,10)+(v.kind==='method'?':':'.')+v.name;break;
      case 'index':text=expr(v.object,depth,10)+'['+expr(v.key,depth)+']';break;
      case 'call':
        if(calls.has(v))throw Error('Repeated call');
        calls.add(v);
        text=expr(v.callee,depth,10)+'('+args(v.args,depth)+')';break;
      case 'function':{
        p=9;
        const pos=blocks.length;
        body(v.body,depth+1);
        const lines=blocks.splice(pos).map(x=>x.text);
        text=['function('+v.params.join(', ')+')',...lines,indent(depth)+'end'].join('\n');
        break;
      }
      default:throw Error('Unknown expression');
    }
    if(text.length>65536||(bytes-=text.length)<0)throw Error('Trace expression length');
    return p<min?'('+text+')':text;
  }
  function args(xs,depth){
    return xs.map((x,i)=>{
      const t=expr(x,depth);
      return x.single&&i===xs.length-1?'('+t+')':t;
    }).join(', ');
  }
  function body(xs,depth){
    for(const x of xs){
      const emit=s=>line(x.site,depth,s), show=v=>expr(v,depth);
      switch(x.kind){
        case 'locals':emit('local '+args(x.targets,depth)+' = '+args(x.args,depth));break;
        case 'assign':{
          const left=args(x.targets,depth);
          if(x.declare&&x.v.kind==='function'){
            emit('local function '+left+'('+x.v.params.join(', ')+')');
            body(x.v.body,depth+1);
            emit('end');
          }else emit((x.declare?'local ':'')+left+' = '+show(x.v));
          break;
        }
        case 'effect':emit(show(x.v));break;
        case 'return':emit('return'+(x.args.length?' '+args(x.args,depth):''));break;
        case 'break':emit('break');break;
        case 'hole':emit('-- not observed');break;
        case 'if':{
          let node=x;
          for(;;){
            line(node.site,depth,(node===x?'if ':'elseif ')+show(node.test)+' then');
            body(node.body,depth+1);
            if(node.other?.length===1&&node.other[0].kind==='if'){node=node.other[0];continue;}
            if(node.other){emit('else');body(node.other,depth+1);}
            break;
          }
          emit('end');break;
        }
        case 'while':emit('while '+show(x.test)+' do');body(x.body,depth+1);emit('end');break;
        case 'repeat':emit('repeat');body(x.body,depth+1);emit('until '+show(x.test));break;
        case 'for':{
          const vs=x.numeric&&x.args[2].value===1?x.args.slice(0,2):x.args;
          emit('for '+x.names.join(', ')+(x.numeric?' = ':' in ')+args(vs,depth)+' do');
          body(x.body,depth+1);emit('end');break;
        }
      }
    }
  }
  body(ir.root.body,0);
  if(ir.values.some(v=>v.kind==='call'&&!calls.has(v)))throw Error('Unplaced call');
  return blocks;
}

function staticPaths(rows){
  const plan=rows.at(-1)?.static_ir;
  if(!plan)return null;
  try{
    const ir=liftTraceIR(plan,true);
    const blocks=renderTraceIR(ir,rows);
    if(!blocks.length||!ir.structures)return null;
    const text='-- Static paths · includes unexecuted code, reachability unknown';
    return {blocks:[{row:rows[0],text},...blocks]};
  }catch{return null;}
}

function decompileTrace(rows){
  const end=rows.at(-1);
  if(end?.event!=='return'||!end.trace_ir)return null;
  try{
    const ir=liftTraceIR(end.trace_ir);
    const blocks=renderTraceIR(ir,rows);
    return blocks.length?{blocks,structures:ir.structures,holes:ir.holes}:null;
  }catch{
    // A report is untrusted input. Failure must not hide its observed events.
    return null;
  }
}

// Merge coverage, never concatenate events. A hash is a compatibility hint,
// not authentication. Imported code is shown as text and never evaluated.
function mergeTraceCoverage(reports){
  const check=ok=>{if(!ok)throw Error('Select matching completed Luau traces of the same source.');};
  check(reports.length>=2&&reports.length<=8);
  const header=reports[0][0], root=reports[0].at(-1)?.trace_ir?.root;
  check(typeof header?.source_sha256==='string'&&/^[a-f0-9]{64}$/.test(header.source_sha256));
  const functions=new Map();
  let words=0;
  for(const [run,rows] of reports.entries()){
    const first=rows[0], last=rows.at(-1), ir=last?.trace_ir;
    check(first?.event==='start'&&first.source_sha256===header.source_sha256&&
      first.isolation===header.isolation&&first.optimization===header.optimization&&
      last?.event==='return'&&ir?.version===1&&ir.root===root&&Array.isArray(ir.functions)&&ir.functions.length<=128);
    const ids=new Set();
    for(const f of ir.functions){
      check(!ids.has(f.id)&&Array.isArray(f.ops)&&f.ops.length<=8192);
      ids.add(f.id);
      let dest=functions.get(f.id);
      if(!dest){
        words+=f.ops.length;
        check(words<=8192&&functions.size<128);
        dest={id:f.id,params:f.params,vararg:f.vararg,locals:f.locals,up:f.up,ops:[]};
        functions.set(f.id,dest);
      }else{
        check(dest.params===f.params&&dest.vararg===f.vararg&&dest.ops.length===f.ops.length&&
          JSON.stringify(dest.locals)===JSON.stringify(f.locals)&&JSON.stringify(dest.up)===JSON.stringify(f.up));
      }
      for(const [i,x] of f.ops.entries()){
        check(Array.isArray(x)&&x.length<=12&&Number.isSafeInteger(x[2])&&x[2]>=0);
        const old=dest.ops[i];
        if(old){
          check(x[0]===old[0]&&x[1]===old[1]);
          if(!!old[2]===!!x[2])check(JSON.stringify(old.slice(4))===JSON.stringify(x.slice(4)));
          if(old[2]||!x[2]){old[2]+=x[2];continue;}
        }
        dest.ops[i]=x.slice();
        // No event in the primary trace corresponds to a secondary-only PC.
        if(run)dest.ops[i][3]=-1;
      }
    }
    check(ids.has(root));
  }
  const ir=liftTraceIR({version:1,root,functions:[...functions.values()]});
  const blocks=renderTraceIR(ir,reports[0]);
  check(blocks.length);
  return {blocks,structures:ir.structures,holes:ir.holes,runs:reports.length};
}
