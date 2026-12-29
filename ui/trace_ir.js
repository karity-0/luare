// Convert the covered Luau instruction graph to ordered statements and
// immutable expression nodes. Reject unsupported shapes as a whole: the
// ordinary event projection is always available, including on old reports.
function liftTraceIR(data,staticPlan=false,recovery=null) {
  let cursorSite;
  const requireIR = ok => {
    if (!ok) throw Object.assign(new Error('Unsupported trace shape'),{site:cursorSite});
  };
  const validName=s=>typeof s==='string' && /^[A-Za-z_]\w{0,63}$/.test(s) &&
    !/^(and|break|do|else|elseif|end|false|for|function|if|in|local|nil|not|or|repeat|return|then|true|until|while|continue)$/.test(s);
  const identifier = s => {
    requireIR(validName(s));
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
  // The renderer flattens lexical do/end blocks. Give overlapping local
  // lifetimes distinct spellings, without renaming a captured binding blindly.
  const reserved=new Set(), globals=new Set();
  for(const f of funcs.values()){
    for(const l of f.locals)reserved.add(l[3]);
    for(const name of f.up)reserved.add(name);
    for(const op of f.ops)if(typeof op[10]==='string'){
      const name=op[10].slice(1,-1);
      reserved.add(name);
      if(op[4]==='GETGLOBAL'||op[4]==='SETGLOBAL')globals.add(name);
    }
  }
  const binary=new Map(Object.entries({ADD:'+',SUB:'-',DIV:'/',IDIV:'//',MUL:'*',POW:'^',MOD:'%',AND:'and',OR:'or'}));
  function lift(id,level,up=[]){
    requireIR(funcs.has(id)&&!used.has(id)&&level<32);
    used.add(id);
    const f=funcs.get(id), ops=[], byPC=new Map(), locals=new Map(), back=new Map();
    const bindings=new Map(), localNames=new Map(), declarations=new Map();
    for(const slot of [...f.locals].sort((a,b)=>a[1]-b[1]||a[0]-b[0])){
      const [reg,start,end,original]=slot;
      let name=original;
      if(bindings.get(original)>start||globals.has(original)||up.includes(original)){
        let i=2;
        do{name=original+'_'+i++;}while(reserved.has(name));
        reserved.add(name);
      }
      bindings.set(original,Math.max(bindings.get(original)||0,end));
      localNames.set(slot,name);
      if(!declarations.has(start))declarations.set(start,[]);
      declarations.get(start).push(slot);
      requireIR([reg,start,end].every(integer)&&reg>=0&&reg<256);
      if(!locals.has(reg))locals.set(reg,[]);
      locals.get(reg).push({start,end,name});
    }
    const local=(r,pc)=>locals.get(r)?.find(l=>l.start<=pc&&pc<l.end);
    let cursor=recovery?.start||0;
    for(const raw of f.ops){
      const [pc,next,hits,before,op,a,b,c,d,aux,k]=raw;
      requireIR(pc===cursor&&[next,hits,before].every(integer)&&next>pc&&next<=pc+2&&hits>=0&&before>=-1);
      const available=hits>0||staticPlan&&raw.length===12;
      if(available)requireIR(typeof op==='string'&&op.length<=24&&[a,b,c,d,aux].every(integer)&&
        [a,b,c].every(n=>n>=0&&n<=255));
      const dest=available?pc+1+d:a;
      byPC.set(pc,ops.length);
      ops.push({proto:id,pc,next,hits,available,planned:staticPlan==='combined'&&available&&!hits,before:staticPlan===true||!hits?-1:before,op,a,b,c,d,aux,k,dest,line:integer(raw[11])?raw[11]:-1});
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
      if(guard(ops[i-1])&&ops[i-1].dest===x.next){
        // A break at the tail of a pre-tested loop is not a repeat test.
        let j=head;
        while(j<i-1&&!guard(ops[j])){requireIR(--work>0);j++;}
        if(j===i-1||ops[j].dest!==x.next)back.set(head,i-1);
      }
    }
    const params=Array.from({length:f.params},(_,r)=>identifier(local(r,f.vararg?1:0)?.name));
    if(f.vararg)params.push('...');
    const hole=site=>{holes++;return [{kind:'hole',site}];};
    function block(start,end,depth,ignoreRepeat=false,exit=-1,result=-1){
      requireIR(depth<=48 && start>=0 && end<=ops.length && end>=start);
      if(start<end&&!ops[start].available && !(start===0&&f.vararg)){
        requireIR(!ops.slice(start,end).some(x=>x.available));
        return hole(ops[start]);
      }
      const body=[], regs=new Map();
      if(recovery&&level===0&&depth===0)recovery.prefix=body;
      let open=null, site, consumed=0;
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
        if(l)return val('ref',{name:identifier(l.name),local:true});
        const v=regs.get(r);
        if(!v)throw Object.assign(Error('Undefined register'),{site});
        return v;
      };
      const list=(r,n)=>{
        if(n>=0)return Array.from({length:n},(_,i)=>read(r+i));
        requireIR(open&&open.r>=r);
        const tail=open;open=null;
        return [...list(r,tail.r-r),tail.v];
      };
      function put(r,v,at=site.next){
        if(r===result&&at===ops[end]?.pc){regs.set(r,v);return;}
        const l=local(r,at);
        if(l){
          // Consecutive initializers enter scope together. Emit one parallel
          // declaration so references on the RHS still see the outer scope.
          const group=l.start===at?declarations.get(at):[];
          if(group.length>1){
            requireIR(group.at(-1)[0]===r);
            const args=group.map(([slot])=>slot===r?v:regs.get(slot));
            requireIR(args.every(Boolean));
            stmt('locals',{targets:group.map(t=>ref(localNames.get(t))),args});
            for(const [slot] of group)regs.delete(slot);
          }else{
            // A parallel assignment computes left RHS temporaries first.
            // The rightmost expression may write directly to a local, then
            // MOVEs commit the saved values in reverse order.
            const targets=[ref(l.name)],args=[v];
            if(l.start<site.pc+1&&at===site.next&&local(r,site.pc)===l){
              const minPC=body.at(-1)?.site.pc??-1;
              for(let j=index(at);j<end&&ops[j].op==='MOVE';j++){
                const m=ops[j],dest=local(m.a,m.pc),saved=regs.get(m.b);
                if(!dest||local(m.a,m.next)!==dest||local(m.b,m.pc)||!saved||
                   targets.some(t=>t.name===dest.name)||saved.site.pc<=minPC||saved.site.pc>=site.pc)break;
                targets.push(ref(dest.name));args.push(saved);
                regs.delete(m.b);consumed++;
              }
            }
            if(targets.length>1)stmt('parallel',{targets:targets.reverse(),args:args.reverse()});
            else stmt('assign',{declare:l.start===at,targets,v});
            regs.delete(r);
          }
        }else regs.set(r,v);
      }
      const bin=(op,left,right)=>val('binary',{op,left,right});
      // A join may introduce a local, or leave a value in a scratch
      // register consumed by a surrounding expression. Never emit a local
      // scoped to one arm if the binding starts at the join.
      const writesValue=x=>x?.available&&
        /^(LOAD(K|N|NIL|B)|GET(GLOBAL|UPVAL|TABLE(KS|N)?)|MOVE|NOT|MINUS|LENGTH|CONCAT|ADDK?|SUBK?|MULK?|I?DIVK?|MODK?|POWK?|AND|OR)$/.test(x.op) ||
        x?.available&&/^CALL(FB)?$/.test(x.op)&&x.c===2;
      const joinValue=(r,join,v)=>{
        const at=ops[join].pc;
        if(r===result&&join===end)regs.set(r,v);
        else put(r,v,at);
        structures++;
      };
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
        if(consumed){consumed--;continue;}
        requireIR(--work>0);
        const x=cursorSite=site=ops[i], {op,a,b,c,d,aux,k,pc,next}=x;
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
          // Conditional value diamonds. Lift each arm without executing it.
          // Both arms must define the same temporary without extra statements.
          const edge=ops[target-1];
          // Luau "if cond then A else B" can select false or nil. A
          // boolean and/or rewrite would evaluate B incorrectly.
          if(target>i+2&&edge.op==='JUMP'&&edge.dest>x.dest&&index(edge.dest)<=end){
            const join=index(edge.dest),left=ops[target-2],right=ops[join-1],r=left.a;
            if(join<ops.length&&writesValue(left)&&writesValue(right)&&right.a===r&&
               !local(r,pc)&&!local(r,left.pc)&&!local(r,right.pc)){
              const yes=block(i+1,target-1,depth+1,false,-1,r);
              const no=block(target,join,depth+1,false,-1,r);
              joinValue(r,join,val('select',{test,yes,no,staticArm:yes.site.planned||no.site.planned}));
              i=join-1;continue;
            }
          }
          // The jump bypasses a replacement for a live temporary. Keep
          // the original value and the lazy RHS, including chained tests.
          if(target>i+1&&target<=end&&target<ops.length&&writesValue(edge)&&
             !local(edge.a,pc)&&!local(edge.a,edge.pc)&&regs.has(edge.a)){
            const r=edge.a,prior=regs.get(r);
            const lazy=r===a&&['JUMPIF','JUMPIFNOT'].includes(op);
            const boolean=prior.kind==='literal'&&['true','false'].includes(prior.value)&&
              !['JUMPIF','JUMPIFNOT'].includes(op);
            if(lazy||boolean){
              const rhs=block(i+1,target,depth+1,false,-1,r);
              const or=lazy?op==='JUMPIF':prior.value==='true';
              const choice=bin(or?'or':'and',lazy?prior:or?negate(test):test,rhs);
              choice.staticArm=!!rhs.site.planned;
              joinValue(r,target,choice);
              i=target-1;continue;
            }
          }
          if(target>i+2&&target<end&&edge.op==='JUMPIF'&&edge.dest>x.dest&&
              !local(edge.a,pc)&&index(edge.dest)<=end&&ops[target-2].a===edge.a&&
              ops[index(edge.dest)-1].a===edge.a){
            const join=index(edge.dest);
            const yes=block(i+1,target-1,depth+1,false,-1,edge.a);
            const no=block(target,join,depth+1,false,-1,edge.a);
            const choice=bin('or',bin('and',test,yes),no);
            choice.staticArm=!!(yes.site.planned||no.site.planned);
            put(edge.a,choice,edge.dest);
            i=join-1;structures++;continue;
          }
          // A single skipped constant store to the same temporary is the
          // value-producing and/or idiom, not a statement-level branch.
          if(target===i+2&&['JUMPIF','JUMPIFNOT'].includes(op)&&sibling.a===a&&
             regs.has(a)&&!local(a,pc)&&['LOADK','LOADN','LOADB','LOADNIL'].includes(sibling.op)){
            requireIR(sibling.op!=='LOADB'||!sibling.c);
            const rhs=sibling.op==='LOADK'?constant(sibling.k):sibling.op==='LOADN'?lit(sibling.d):
              sibling.op==='LOADNIL'?lit('nil'):lit(sibling.b?'true':'false');
            put(a,bin(op==='JUMPIF'?'or':'and',read(a),rhs),sibling.next);
            i++;continue;
          }
          // The two LOADBs materialize a comparison rather than an if body.
          if(target===i+2&&sibling.op==='LOADB'&&sibling.c===1&&ops[target].op==='LOADB'){
            const other=ops[target];
            requireIR(sibling.a===other.a&&sibling.b!==other.b&&!other.c);
            put(sibling.a,sibling.b?test:negate(test),other.next);
            i=target;continue;
          }
          // Successive comparisons sharing the same failure edge may load
          // their own constant in a scratch register between the guards.
          while(i+2<target&&!isBack(ops[target-1])&&ops[i+1].op==='LOADK'&&guard(ops[i+2])&&
              ops[i+2].dest===ops[target].pc&&!local(ops[i+1].a,ops[i+1].next)&&
              [ops[i+2].a,ops[i+2].aux].includes(ops[i+1].a)){
            regs.set(ops[i+1].a,constant(ops[i+1].k));
            i+=2;test=bin('and',test,condition(ops[i]));
          }
          // A failed first guard falls through to a second comparison.
          // The other guard can jump directly into the shared true body.
          const load=ops[i+2], last=ops[i+3];
          if(op==='JUMPIFNOT'&&sibling?.op==='JUMPIF'&&x.dest===sibling.next&&
             i+3<end&&load.op==='LOADK'&&last.op==='JUMPIFNOTEQ'&&last.aux===load.a&&
             last.a!==load.a&&!local(load.a,load.pc)&&!local(load.a,load.next)&&
             sibling.dest===last.next&&last.dest>last.next&&
             [sibling,load,last].every(t=>t.line===x.line)){
            test=bin('or',bin('and',test,read(sibling.a)),bin('==',read(last.a),constant(load.k)));
            target=index(last.dest);
            i+=3;
          }else if(i+2<end&&sibling?.op==='LOADK'&&guard(load)&&x.dest===load.next&&
             load.dest>load.next&&!local(sibling.a,sibling.next)&&
             [load.a,load.aux].includes(sibling.a)){
            regs.set(sibling.a,constant(sibling.k));
            test=bin('or',negate(test),condition(load));
            target=index(load.dest);i+=2;
          }else if(guard(sibling)&&i+1<end&&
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
          case 'GETUPVAL':put(a,ref(up[b]));break;
          case 'SETGLOBAL':case 'SETUPVAL':
            stmt('assign',{targets:[ref(op==='SETGLOBAL'?key(k):up[b])],v:read(a)});break;
          case 'NAMECALL':regs.set(a,val('method',{object:read(b),name:key(k)}));break;
          case 'GETTABLEKS':case 'GETTABLE':case 'GETTABLEN':
          case 'SETTABLEKS':case 'SETTABLE':case 'SETTABLEN':{
            const target=op.endsWith('KS')?val('field',{object:read(b),name:key(k)}):
              val('index',{object:read(b),key:op.endsWith('N')?lit(c+1):read(c)});
            if(op.startsWith('GET'))put(a,target);
            else if(target.object.kind==='table'){
              const table=target.object;
              const k=target.key?.value;
              const name=target.name||(typeof k==='string'&&validName(k.slice(1,-1))?k.slice(1,-1):null);
              table.items.push(val('entry',{key:target.key,name,v:read(a)}));
              put(b,table);
            }else{
              const v=read(a),prev=body.at(-1);
              // Effectful index expressions are safe to regroup only in
              // their original order, strictly before the first RHS.
              const keyPC=target.key&&!['literal','ref'].includes(target.key.kind)?target.key.site.pc:-1;
              // Only combine consecutive table stores whose RHS values
              // were evaluated before the first store. Never move a fresh
              // read past a mutation, even through another table alias.
              if(prev?.store&&v.site.pc<prev.site.pc&&prev.store.last<v.site.pc&&
                 prev.store.next===pc&&target.object.kind==='ref'&&
                 (keyPC<0||keyPC>prev.store.keyPC&&keyPC<prev.store.first)){
                if(prev.kind==='assign'){prev.kind='parallel';prev.args=[prev.v];delete prev.v;}
                prev.targets.push(target);prev.args.push(v);
                prev.store={...prev.store,keyPC:Math.max(keyPC,prev.store.keyPC),last:v.site.pc,next};
              }else stmt('assign',{targets:[target],v,store:target.object.kind==='ref'&&keyPC<v.site.pc?
                {keyPC,first:v.site.pc,last:v.site.pc,next}:null});
            }
            break;
          }
          case 'DUPTABLE':case 'NEWTABLE':put(a,val('table',{items:[]}));break;
          case 'SETLIST':{
            const table=regs.get(a);
            requireIR(table?.kind==='table'&&aux===(table.arraySize||0)+1);
            const items=list(b,c-1);
            table.arraySize=(table.arraySize||0)+items.length;
            table.items.push(...items);put(a,table);break;
          }
          case 'CLOSURE':{
            let at=next;
            const descriptors=[];
            while(i+1<end&&ops[i+1].op==='capture'){
              const desc=ops[++i];descriptors.push(desc.a);at=desc.next;
            }
            const child=funcs.get(d)||recovery?.child?.(d);
            const bindings=(child?.up||[]).map((name,j)=>{
              const descriptor=descriptors[j];
              if(descriptor){
                requireIR(integer(descriptor)&&descriptor>0&&descriptor<=768);
                const index=(descriptor-1)%256;
                if(descriptor>512){requireIR(f.up[index]===name);return up[index];}
                const l=local(index,pc)||(index===a&&local(a,at));
                requireIR(l&&f.locals.some(s=>s[0]===index&&s[1]===l.start&&s[3]===name));
                return l.name;
              }
              // Legacy reports carry names only. Decline an ambiguous capture.
              const possible=f.locals.filter(s=>s[3]===name&&
                (s[1]<=pc&&pc<s[2]||s[0]===a&&s[1]===at)).map(s=>localNames.get(s));
              if(f.up.includes(name))possible.push(up[f.up.indexOf(name)]);
              requireIR(possible.length===1);
              return possible[0];
            });
            let fn;
            if(child&&recovery?.child){
              // Each archived procedure gets a separate register map and
              // instruction budget. Never inherit the caller's temporaries.
              const nested=liftTraceIR({version:1,root:d,functions:[child]},staticPlan,
                {...recovery,level:level+1,up:bindings,start:0});
              fn=nested.root;
              for(const v of nested.values)values.push(v);
              holes+=nested.holes;structures+=nested.structures;
            }else fn=child?lift(d,depth+1,bindings):{params:['...'],body:hole(x)};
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
            else if(!local(a,next)&&i+count<end&&ops.slice(i+1,i+1+count).every((m,j)=>
              m.op==='MOVE'&&m.b===a+j&&m.a<a&&local(m.a,m.pc)&&local(m.a,m.pc)===local(m.a,m.next))){
              const targets=ops.slice(i+1,i+1+count).map(m=>ref(local(m.a,m.pc).name));
              requireIR(new Set(targets.map(t=>t.name)).size===count);
              stmt('assign',{targets,v});i+=count;
            }
            else{
              const targets=Array.from({length:count},(_,j)=>{
                const l=local(a+j,next);requireIR(l?.start===next);return ref(l.name);
              });
              const leading=(declarations.get(next)||[]).filter(t=>t[0]<a);
              const prefix=leading.map(t=>regs.get(t[0]));
              requireIR(prefix.every(Boolean));
              if(leading.length)stmt('locals',{targets:[...leading.map(t=>ref(localNames.get(t))),...targets],args:[...prefix,v]});
              else stmt('assign',{declare:true,targets,v});
              for(const t of leading)regs.delete(t[0]);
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
      if(result>=0){
        requireIR(!body.length&&regs.has(result));
        return regs.get(result);
      }
      return body;
    }
    return {params,body:block(0,ops.length,level)};
  }
  const root=lift(data.root,recovery?.level||0,recovery?.up);
  requireIR(used.size===funcs.size);
  return {root,values,structures,holes};
}

function renderTraceIR(ir,rows){
  const blocks=[], calls=new Set();
  let remaining=512*1024, visits=24000, bytes=4*1024*1024;
  const priority=new Map([['or',1],['and',2],['==',3],['~=',3],['<',3],['<=',3],
    ['..',4],['+',5],['-',5],['*',6],['/',6],['//',6],['%',6],['^',8]]);
  const indent=depth=>'    '.repeat(depth);
  let staticArm=false,locals=new Set(ir.root.params),lastStore=-1,inner=[];
  const conflict=(site,message)=>{throw Object.assign(new Error(message),{site,conflict:true});};
  function line(site,depth,s){
    if((remaining-=s.length+depth*4+1)<0)throw Error('Trace display budget');
    const event=rows[site.before]||rows[0];
    const row=site.before===-1||site.line>0&&event.line!==site.line?{event:'instruction',line:site.line,code:s}:event;
    const note=site.planned?' -- static, not observed':staticArm?' -- includes an unobserved expression':'';
    const origin=site.planned?'static':staticArm?'mixed':'inferred';
    const meta={row,origin,pc:site.pc,proto:site.proto,hits:site.hits,before:site.before};
    const lines=(indent(depth)+s+note).split('\n');
    for(const [i,text] of lines.entries()){
      const b=i>0&&inner[i-1];
      blocks.push({...b||meta,text});
    }
    inner=[];
    staticArm=false;
  }
  function expr(v,depth,min=0){
    if(--visits<0||depth>64)throw Error('Trace expression budget');
    if(v.staticArm)staticArm=true;
    let text,p=10;
    switch(v.kind){
      case 'ref':
        if(v.local&&!locals.has(v.name))conflict(v.site,'Out-of-scope local '+v.name);
        text=v.name;break;
      case 'varargs':p=9;text='...';break;
      case 'literal':text=String(v.value);p=text.startsWith('-')?7:9;break;
      case 'unary':p=7;text=v.op+expr(v.arg,depth,p+1);break;
      case 'select':p=0;text='if '+expr(v.test,depth)+' then '+expr(v.yes,depth)+' else '+expr(v.no,depth);break;
      case 'binary':{
        p=priority.get(v.op);
        const right=v.op==='^'||v.op==='..';
        text=expr(v.left,depth,p+Number(right||p===3))+' '+v.op+' '+expr(v.right,depth,p+Number(!right));
        break;
      }
      case 'entry':text=(v.name||'['+expr(v.key,depth)+']')+' = '+expr(v.v,depth);break;
      case 'table':p=9;text='{'+args(v.items,depth)+'}';break;
      case 'field':case 'method':case 'index':
        if(v.site.pc<lastStore)conflict(v.site,'Read moved across a table write');
        text=expr(v.object,depth,10)+(v.kind==='index'?'['+expr(v.key,depth)+']':(v.kind==='method'?':':'.')+v.name);
        break;
      case 'call':
        if(calls.has(v))throw Error('Repeated call');
        calls.add(v);
        text=expr(v.callee,depth,10)+'('+args(v.args,depth)+')';break;
      case 'function':{
        p=9;
        const pos=blocks.length;
        const saved=inner,arm=staticArm;
        inner=[];staticArm=false;
        body(v.body,depth+1,v.params,true);
        const nested=blocks.splice(pos),lines=nested.map(x=>x.text);
        inner=saved.concat(nested,[null]);staticArm=arm;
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
  function body(xs,depth,names=[],functionBody=false,until=null){
    const outer=locals,store=lastStore;
    locals=new Set(functionBody?[]:outer);
    for(const name of names)locals.add(name);
    if(functionBody)lastStore=-1;
    for(const x of xs){
      const emit=s=>line(x.site,depth,s), show=v=>expr(v,depth);
      switch(x.kind){
        case 'parallel':case 'locals':emit((x.kind==='locals'?'local ':'')+args(x.targets,depth)+' = '+args(x.args,depth));break;
        case 'assign':{
          const left=args(x.targets,depth);
          if(x.declare&&x.v.kind==='function'){
            emit('local function '+left+'('+x.v.params.join(', ')+')');
            body(x.v.body,depth+1,x.v.params,true);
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
        case 'repeat':emit('repeat');body(x.body,depth+1,[],false,()=>emit('until '+show(x.test)));break;
        case 'for':{
          const vs=x.numeric&&x.args[2].value===1?x.args.slice(0,2):x.args;
          emit('for '+x.names.join(', ')+(x.numeric?' = ':' in ')+args(vs,depth)+' do');
          body(x.body,depth+1,x.names);emit('end');break;
        }
      }
      if(x.declare||x.kind==='locals')for(const t of x.targets)locals.add(t.name);
      if(x.targets?.some(t=>t.kind==='field'||t.kind==='index'))lastStore=x.site.pc;
    }
    if(until)until();
    locals=outer;lastStore=store;
  }
  body(ir.root.body,0);
  if(ir.values.some(v=>v.kind==='call'&&!calls.has(v)))throw Error('Unplaced call');
  return blocks;
}


// Plan bodies are admitted only from the same instruction layout. Keep the
// observed-only projection separately, including its holes and event offsets.
function joinTracePlan(trace,plan){
  const same=(a,b,from=0)=>a.length===b.length&&a.every((v,i)=>i<from||Object.is(v,b[i]));
  if(!trace||!plan||trace.version!==1||plan.version!==1||trace.root!==plan.root||
      trace.run_id&&plan.run_id&&trace.run_id!==plan.run_id)return null;
  const seen=new Map(trace.functions.map(f=>[f.id,f]));
  const functions=[];
  for(const p of plan.functions){
    const f=seen.get(p.id);
    if(!f){if(p.ops.some(x=>x[2]))return null;functions.push(p);continue;}
    if(f.params!==p.params||f.vararg!==p.vararg||f.locals.length!==p.locals.length||
       f.locals.some((l,i)=>!same(l,p.locals[i]))||!same(f.up,p.up)||
        f.ops.length!==p.ops.length)return null;
    const ops=[];
    for(const [i,y] of p.ops.entries()){
      const x=f.ops[i];
      if(y[2]||x[0]!==y[0]||x[1]!==y[1])return null;
      if(x[2]&&!same(x,y,4))return null;
      if(x.length===6){
        const kind={JUMP:'jump',JUMPBACK:'back',FORNLOOP:'loop',FORGLOOP:'loop'}[y[4]];
        if(x[4]==='capture'?!same(x,y):kind!==x[4]||x[5]!==y[0]+1+y[8])return null;
      }
      ops.push(x[2]?x:y);
    }
    functions.push({...p,ops});seen.delete(f.id);
  }
  return seen.size?null:{...plan,functions};
}

// Only straight-line, single-definition locals are substitution candidates.
// An effect or a control edge is a barrier. No coercion or host number parsing.
function optimizeTraceIR(ir,options={}){
  const stats={propagate:0,copy:0,fold:0,unused:0};
  const enabled=name=>options[name]!==false;
  const finish=body=>({...ir,root:{...ir.root,body},stats:body===xs?{}:stats});
  const xs=ir.root.body,immutable=new Set(),known=new Map(),copies=new Map();
  if(ir.holes||ir.structures||xs.some(x=>!['assign','return','effect'].includes(x.kind)||
    x.kind==='assign'&&(!x.declare||x.targets.length!==1||x.targets[0].kind!=='ref')))return finish(xs);
  for(const x of xs)if(x.declare){
    const name=x.targets[0].name;
    if(immutable.has(name))return finish(xs);
    immutable.add(name);
  }
  let fuel=24000;
  const active=new Set(),used=new Set();
  function rewrite(v,depth=0){
    if(--fuel<0||depth>64)throw Error('optimization budget');
    if(v.kind==='ref'){
      let name=v.name;
      if(enabled('copy')&&copies.has(name)){name=copies.get(name);stats.copy++;}
      if(enabled('propagate')&&known.has(name)){
        stats.propagate++;return {...v,kind:'literal',value:known.get(name),from:name};
      }
      return name===v.name?v:{...v,name};
    }
    if(v.kind!=='binary')return v;
    const left=rewrite(v.left,depth+1),right=rewrite(v.right,depth+1);
    if(enabled('fold')&&left.kind==='literal'&&right.kind==='literal'&&
       [left.value,right.value].every(x=>Number.isSafeInteger(x)&&!Object.is(x,-0))){
      const a=left.value,b=right.value;
      const value=v.op==='+'?a+b:v.op==='-'?a-b:v.op==='*'?a*b:null;
      if(Number.isSafeInteger(value)&&!Object.is(value,-0)){
        stats.fold++;return {kind:'literal',id:v.id,site:v.site,value,from:[left.id,right.id]};
      }
    }
    return {...v,left,right};
  }
  function use(v,depth=0){
    if(--fuel<0||depth>64)throw Error('liveness budget');
    if(v.kind==='ref')used.add(v.name);
    for(const key of ['left','right','object','key','v','arg','callee'])if(v[key])use(v[key],depth+1);
    for(const item of v.args||v.items||[])use(item,depth+1);
  }
  try{
    const body=[];
    for(const x of xs){
      if(x.kind==='effect'||x.site.planned)return finish(xs);
      if(x.kind==='return'){
        body.push({...x,args:x.args.map(v=>rewrite(v))});continue;
      }
      const name=x.targets[0].name,v=rewrite(x.v);
      const copy=v.kind==='ref'&&active.has(v.name);
      if(v.kind==='literal')known.set(name,v.value);
      else if(copy)copies.set(name,copies.get(v.name)||v.name);
      else if(v.kind!=='varargs'&&v.kind!=='binary')return finish(xs);
      active.add(name);
      body.push({...x,v,discardable:copy||v.kind==='literal'});
    }
    const kept=[];
    for(let i=body.length-1;i>=0;i--){
      const x=body[i];
      if(enabled('unused')&&x.discardable&&!used.has(x.targets[0].name)){stats.unused++;continue;}
      for(const v of x.args||[x.v])use(v);
      kept.push(x);
    }
    if(kept.length)return finish(kept.reverse());
  }catch{}
  return {...ir,stats:{}};
}


// A definition identifies a program point, not a runtime instance. Frame IDs
// in dynamic tapes remain separate. Resolve non-local reads on demand.
function traceDefinitions(data){
  const nodes=[],unresolved=[],merges=[],origins={};
  let fuel=65536,edgesLeft=160000;
  for(const f of data.functions){
    const first=nodes.length;
    const regs=new Map(),joins=new Set(),slots=new Map(),stores=new Map(),captured=new Set();
    for(const l of f.locals){
      if(!slots.has(l[0]))slots.set(l[0],[]);
      slots.get(l[0]).push(l);
    }
    const binding=(r,pc)=>slots.get(r)?.find(l=>l[1]<=pc&&pc<l[2]);
    for(const [pc,next,,,op,a,,c,d] of f.ops){
      if(/^(JUMP|FOR)/.test(op))joins.add(pc+1+d);
      if(op==='LOADB'&&c)joins.add(next+c);
      if(op==='capture'&&a>=257&&a<=512)captured.add(a-257);
      if(['back','jump','loop'].includes(op))joins.add(a);
    }
    let previous=-1;
    for(const [pc,next,hits,,op,a,b,c,d,aux,k] of f.ops){
      if(--fuel<0)return {nodes,unresolved,partial:true};
      if(joins.has(pc)||previous!==pc){regs.clear();stores.clear();}
      previous=next;
      if(op==='capture'||!op&&pc===0&&f.vararg)continue;
      const n={id:nodes.length,proto:f.id,pc,op:op||'unknown',hits,inputs:[],outputs:[]};
      nodes.push(n);
      const key=r=>f.id+'/'+r+'/'+(binding(r,pc)?.[1]??'temp');
      const read=r=>{
        if(--fuel<0)return;
        const from=regs.get(r);
        n.inputs.push({slot:key(r),from:from??null,register:r});
        return nodes[from];
      };
      const write=r=>{
        if(--fuel<0)return;
        n.outputs.push(f.id+'/'+r+'/'+(binding(r,next)?.[1]??'temp'));
        regs.set(r,n.id);
      };
      if(op==='MOVE'){const v=read(b);n.alias=v?.alias??v?.id;write(a);}
      else if(op==='NEWTABLE'||op==='DUPTABLE'){n.alias=n.id;write(a);}
      else if(op==='LOADK'||op==='LOADN'||op==='LOADNIL'||op==='LOADB'){
        if(op==='LOADK'&&k==null){n.missingLiteral=true;unresolved.push(n.id);}
        else n.constant=op==='LOADK'?k:op==='LOADN'?d:op==='LOADB'?!!b:null;
        write(a);
      }else if(op==='GETVARARGS'){
        n.input=true;
        if(!b){n.open=true;write(a);}
        for(let i=0;i<b-1;i++)write(a+i);
      }else if(op==='GETGLOBAL'||op==='GETUPVAL'||op==='CLOSURE'){
        n.binding=op==='GETGLOBAL'?k:op==='GETUPVAL'?f.id+'/up/'+b:d;write(a);
        if(op==='GETGLOBAL')stores.clear();
      }else if(op==='SETGLOBAL'||op==='SETUPVAL'){
        n.binding=op==='SETGLOBAL'?k:f.id+'/up/'+b;read(a);stores.clear();
      }else if(/^(GET|SET)TABLE/.test(op)){
        const get=op.startsWith('GET'),obj=read(b);
        const field=op.endsWith('KS')?k:op.endsWith('N')?c+1:read(c)?.constant;
        const table=obj?.alias;
        if(!get)read(a);
        if(table!==undefined&&nodes[table]?.alias===table&&field!=null){
          const at=table+'/'+field;
          n.table=table;n.field=field;
          if(get)n.priorWrite=stores.get(at);
          else stores.set(at,n.id);
        }else stores.clear();
        if(get)write(a);
      }else if(op==='SETLIST'){
        read(a);for(let i=0;i<c-1;i++)read(b+i);stores.clear();
      }else if(op==='NAMECALL'){read(b);write(a);write(a+1);stores.clear();}
      else if(op==='RETURN'||op==='CALL'||op==='CALLFB'){
        for(let i=0;i<(op==='RETURN'?b-1:Math.max(1,b));i++)read(a+i);
        if(!b){
          n.open=true;
          const tail=nodes[n.id-1];
          if(tail?.proto===f.id&&tail.open&&tail.outputs.length){
            const last=Number(tail.outputs[0].split('/')[1]);
            for(let i=a+Number(op!=='RETURN');i<=last;i++)read(i);
          }
        }
        if(op!=='RETURN'){
          for(const r of regs.keys())if(r>=a||captured.has(r))regs.delete(r);
          if(!c){n.open=true;write(a);}
          for(let i=0;i<c-1;i++)write(a+i);
        }else regs.clear();
        stores.clear();
      }else if(op?.startsWith('JUMPIF')){
        read(a);if(!['JUMPIF','JUMPIFNOT'].includes(op))read(aux);
      }else if(['NOT','MINUS','LENGTH'].includes(op)){read(b);write(a);}
      else if(op==='CONCAT'){for(let i=b;i<=c;i++)read(i);write(a);}
      else if(/^(ADD|SUB|MUL|DIV|MOD|IDIV|POW|AND|OR)K?$/.test(op)){
        read(b);if(!op.endsWith('K'))read(c);else n.immediate=k;write(a);
      }else if(op==='FORNPREP'||op==='FORNLOOP'){
        read(a);read(a+1);read(a+2);write(a+2);stores.clear();
      }else if(op?.startsWith('FORGPREP')||op==='FORGLOOP'){
        read(a);read(a+1);read(a+2);
        if(op==='FORGLOOP')for(let j=0;j<=(aux&255)&&a+2+j<256;j++)write(a+2+j);
        regs.clear();stores.clear();
      }else if(op!=='CLOSEUPVALS'){
        if(!op||!/^JUMP|^FOR|^(jump|back|loop)$/.test(op))unresolved.push(n.id);
        regs.clear();stores.clear();
      }
    }
    // Backward SSA construction. Walk each predecessor only as far as
    // its first defining write. Preserve alternatives, including loop-carried
    // values. A missing page or a call clobber is never a definition.
    const byPC=new Map(),incoming=new Map(),defs=new Map();
    for(let i=first;i<nodes.length;i++)byPC.set(nodes[i].pc,nodes[i]);
    const edge=(from,to)=>{
      if(!incoming.has(to))incoming.set(to,[]);
      incoming.get(to).push(from);
    };
    for(const x of f.ops){
      const [pc,next,,,op,a,,c,d]=x,n=byPC.get(pc);
      if(n)defs.set(pc,new Set(n.outputs.map(s=>Number(s.split('/')[1]))));
      if(/^(JUMP|FOR)/.test(op))edge(x,pc+1+d);
      if(['back','jump','loop'].includes(op))edge(x,a);
      if(op==='LOADB'&&c)edge(x,next+c);
      else if(!['RETURN','JUMP','JUMPBACK','jump','back'].includes(op)&&!op?.startsWith('FORGPREP'))edge(x,next);
    }
    for(let i=first;i<nodes.length;i++){
      const n=nodes[i];
      for(const input of n.inputs){
        if(input.from!==null)continue;
        const r=input.register,work=[n.pc],seen=new Set(),sources=new Set();
        let parameter=false,loop=false,reason='';
        while(work.length&&!reason){
          const at=work.pop();
          if(seen.has(at))continue;
          seen.add(at);
          if(at===0&&r<f.params)parameter=true;
          const prev=incoming.get(at);
          if(!prev&&!(at===0&&parameter)){reason=at?'gap':'undefined';break;}
          for(const p of prev||[]){
            const [pc,,,,op,a]=p;
            if(--edgesLeft<0||sources.size>32){reason='budget';break;}
            if(pc>=at)loop=true;
            if(defs.get(pc)?.has(r)){sources.add(byPC.get(pc).id);continue;}
            if(!op&&!(pc===0&&f.vararg)||op==='loop'){reason='unobserved';break;}
            if((op==='CALL'||op==='CALLFB')&&(r>=a||captured.has(r))){reason='call';break;}
            work.push(pc);
          }
        }
        if(!parameter&&!sources.size&&!reason)reason='undefined';
        if(reason){
          input.origin=reason;
          if(unresolved.at(-1)!==i)unresolved.push(i);
        }else if(sources.size===1&&!parameter){
          input.from=sources.values().next().value;
          input.origin='reaching';
        }else if(!sources.size){
          input.origin='parameter';
        }else{
          input.origin=loop?'loop':'join';
          input.merge=merges.length;
          merges.push({id:input.merge,proto:f.id,pc:n.pc,slot:input.slot,loop,parameter,sources:[...sources]});
        }
        origins[input.origin]=(origins[input.origin]||0)+1;
      }
    }
  }
  // Back-slice return/effect sites, following versions rather than names.
  // Only a witnessed storage link may add a table write to the slice.
  const slices=[];
  let sliceBudget=32768;
  for(const sink of nodes){
    if(!['RETURN','SETGLOBAL','CALL','CALLFB'].includes(sink.op)||!sink.inputs.length)continue;
    if(sliceBudget<=0||slices.length>=256)break;
    const todo=[sink.id],seen=new Set(),roots=new Set(),gaps=new Set();
    while(todo.length&&--sliceBudget>0){
      const id=todo.pop();
      if(seen.has(id))continue;
      seen.add(id);
      const n=nodes[id];
      if(n.input)roots.add('... @'+n.pc);
      if(n.op==='GETUPVAL'||n.op==='GETGLOBAL')roots.add(n.binding);
      if(n.priorWrite!==undefined)todo.push(n.priorWrite);
      if(n.missingLiteral)gaps.add(n.id);
      for(const x of n.inputs){
        if(x.from!==null)todo.push(x.from);
        else if(x.merge!==undefined){
          const m=merges[x.merge];
          if(m.parameter)roots.add('arg'+(x.register+1));
          todo.push(...m.sources);
        }else if(x.origin==='parameter')roots.add('arg'+(x.register+1));
        else gaps.add(n.id);
      }
    }
    slices.push({sink:sink.id,dependencies:[...seen],roots:[...roots],gaps:[...gaps],truncated:todo.length>0});
  }
  return {nodes,unresolved,merges,origins,slices,partial:!!unresolved.length||fuel<0||edgesLeft<0};
}


// Full instruction archive. Validate streams once, then seek in bounded
// blocks without creating a graph object for every instruction in the input.
function openTraceIndex(data){
  const check=v=>{if(!v)throw Error('invalid instruction index');};
  const uint=(x,max=0xffffffff)=>Number.isSafeInteger(x)&&x>=0&&x<=max;
  const token=r=>{
    let v=0;
    for(let k=0;k<35;k+=7){
      const b=r.buf[r.pos++];check(b!==undefined);
      v+=(b&127)*2**k;
      if(b<128){check(v<=0xffffffff);return v;}
    }
    throw Error('invalid integer');
  };
  function expand(text,size){
    check(typeof text==='string'&&text.length<=16*1024*1024&&text.length%4!==1);
    check(uint(size,24*1024*1024)&&size>0);
    const alpha='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
    const table=new Int16Array(128).fill(-1);
    for(let i=0;i<64;i++)table[alpha.charCodeAt(i)]=i;
    const raw=new Uint8Array(Math.floor(text.length*3/4));
    let bits=0,n=0,k=0;
    for(let i=0;i<text.length;i++){
      const c=table[text.charCodeAt(i)];check(c>=0);
      bits=(bits<<6)|c;n+=6;
      if(n>=8){n-=8;raw[k++]=bits>>n;}
    }
    check(!(bits&((1<<n)-1)));
    const dst=new Uint8Array(size),r={buf:raw,pos:0};
    let at=0;
    while(r.pos<raw.length){
      const b=raw[r.pos++];
      if(b<128){
        const len=b+1;check(at+len<=size&&r.pos+len<=raw.length);
        dst.set(raw.subarray(r.pos,r.pos+len),at);
        r.pos+=len;at+=len;
      }else{
        const len=(b&127)+4+(b===255?token(r):0);
        check(r.pos+2<=raw.length&&at+len<=size);
        const dist=raw[r.pos++]|(raw[r.pos++]<<8);
        check(dist>0&&dist<=at);
        for(let end=at+len;at<end;at++)dst[at]=dst[at-dist];
      }
    }
    check(at===size);return dst;
  }
  check(data?.version===1&&uint(data.words,4194304)&&uint(data.sites,data.words)&&data.sites>0&&
    uint(data.functions,Math.min(data.sites,1048576))&&uint(data.root,1048575)&&
    Array.isArray(data.ops)&&data.ops.length>0&&data.ops.length<=256);
  for(const pair of data.ops)check(Array.isArray(pair)&&pair.length===2&&typeof pair[0]==='string'&&
    /^[A-Z0-9_?]{1,32}$/.test(pair[0])&&(pair[1]===1||pair[1]===2));
  const code=expand(data.code,data.bytes),visits=expand(data.visits,data.coverageBytes);
  const view=new DataView(code.buffer),r={buf:code,pos:0};
  const v={buf:visits,pos:0,left:0,hits:0,first:-1};
  const stringBytes=q=>{
    const len=token(q);
    if(!len)return null;
    const p=q.pos;q.pos+=len-1;check(q.pos<=code.length);
    return code.subarray(p,q.pos);
  };
  const atom=(q,read=false)=>{
    const tag=token(q);
    if(tag===3){
      const p=q.pos;q.pos+=8;check(q.pos<=code.length);
      if(read)return view.getFloat64(p,true);
    }else if(tag===4){
      const b=stringBytes(q);check(b);if(read)return b;
    }else if(tag===5||tag===6){
      const id=token(q);if(read)return tag===5?{proto:id}:{opaqueType:id};
    }else{check(tag<=2);if(read)return tag===0?null:tag===2;}
  };
  const advance=q=>{
    if(!q.left){
      q.left=token(q);check(q.left>0);
      q.hits=token(q);q.first=q.hits?token(q):-1;
    }
    --q.left;
  };
  const nextLine=(q,line)=>{
    const z=token(q),n=line+((z>>>1)^-(z&1));check(n>=-1&&n<=2147483647);return n;
  };
  // Pages refer into the two streams. No decoded guest expressions or
  // constants are evaluated. Strings remain byte slices, including NULs.
  const funcs=new Map();
  let sites=0,observed=0,steps=0,words=0,opaque=0;
  for(let f=0;f<data.functions;f++){
    const id=token(r),size=token(r),params=token(r),vararg=token(r),stack=token(r),lineDefined=token(r);
    check(id<1048576&&!funcs.has(id)&&size>0&&words+size<=data.words&&params<=255&&vararg<=1&&stack<=255);
    const name=stringBytes(r),childCount=token(r),children=r.pos;
    check(childCount<data.functions);
    for(let i=0;i<childCount;i++)check(token(r)<1048576);
    const upCount=token(r),up=r.pos;check(upCount<=255);
    for(let i=0;i<upCount;i++)stringBytes(r);
    const localCount=token(r),locals=r.pos;
    for(let i=0;i<localCount;i++){
      const reg=token(r),a=token(r),b=token(r);
      check(reg<256&&a<=b&&b<=size);stringBytes(r);
    }
    const pool=token(r),constants=[];
    for(let i=0;i<pool;i++){
      if(!(i%128))constants.push(r.pos);
      if(code[r.pos]===6)opaque++;
      atom(r);
    }
    const blocks=[];
    let line=0,pc=0,executed=0,count=0;
    while(pc<size){
      if(!(count%256))blocks.push({pc,line,pos:r.pos,visit:{...v}});
      line=nextLine(r,line);
      const op=data.ops[code[r.pos]];check(op);
      r.pos+=op[1]*4;check(r.pos<=code.length);
      advance(v);
      if(v.hits){executed++;steps+=v.hits;check(Number.isSafeInteger(steps));}
      if(op[1]===2){advance(v);check(!v.hits);}
      pc+=op[1];count++;
    }
    check(pc===size);
    funcs.set(id,{id,size,params,vararg:!!vararg,stack,lineDefined,name,childCount,children,
      upCount,up,localCount,locals,pool,constants,blocks,count,executed});
    words+=size;sites+=count;observed+=executed;
  }
  check(!v.left&&r.pos===code.length&&v.pos===visits.length&&sites===data.sites&&
        words===data.words&&funcs.has(data.root));
  function info(id){
    const f=funcs.get(id);check(f);
    const {size,params,vararg,stack,name,lineDefined,count,executed,pool,childCount,localCount,upCount}=f;
    return {id,words:size,params,vararg,stack,name,lineDefined,sites:count,observed:executed,pool,childCount,localCount,upCount};
  }
  function constant(id,i){
    const f=funcs.get(id);check(f&&uint(i)&&i<f.pool);
    const q={buf:code,pos:f.constants[i>>>7]};
    for(let j=0;j<i%128;j++)atom(q);
    return atom(q,true);
  }
  function bindings(id){
    const f=funcs.get(id);check(f);
    const q={buf:code,pos:f.children};
    const children=Array.from({length:f.childCount},()=>token(q));
    q.pos=f.up;
    const up=Array.from({length:f.upCount},()=>stringBytes(q));
    q.pos=f.locals;
    const locals=Array.from({length:f.localCount},()=>[token(q),token(q),token(q),stringBytes(q)]);
    return {children,up,locals};
  }
  function page(id,start=0){
    const f=funcs.get(id);check(f&&uint(start)&&start<f.size);
    let i=0,end=f.blocks.length;
    while(i+1<end){
      const mid=(i+end)>>>1;
      if(f.blocks[mid].pc<=start)i=mid;else end=mid;
    }
    const block=f.blocks[i],q={buf:code,pos:block.pos},cv={...block.visit},rows=[];
    let {pc,line}=block;
    const next=f.blocks[i+1]?.pc??f.size;
    while(pc<next){
      line=nextLine(q,line);
      const [op,len]=data.ops[code[q.pos]];
      const word=view.getUint32(q.pos,true),aux=len===2?view.getUint32(q.pos+4,true):null;
      q.pos+=len*4;advance(cv);
      const a=word>>>8&255,b=word>>>16&255,c=word>>>24,d=word>>16;
      const k=/^(LOADK|DUPCLOSURE|DUPTABLE|GETIMPORT)$/.test(op)?d:
          /^(LOADKX|GETGLOBAL|SETGLOBAL|GETTABLEKS|SETTABLEKS|NAMECALL|FASTCALL2K)$/.test(op)?aux:
          /^(ADD|SUB|MUL|DIV|POW|IDIV|MOD|AND|OR)K$/.test(op)?c:
          /^(SUBRK|DIVRK)$/.test(op)?b:/^JUMPXEQK[NS]$/.test(op)?aux&0xffffff:null;
      rows.push({pc,next:pc+len,op,a,b,c,d,aux,line,hits:cv.hits,before:cv.first,k});
      if(len===2)advance(cv);
      pc+=len;
    }
    return {rows,previous:f.blocks[i-1]?.pc,next:next===f.size?undefined:next};
  }
  // Convert a requested range back to the same operand layout as trace_ir.
  // Register propagation starts afresh at a block boundary. The raw pool
  // stays available via constant() even if a display literal is too large.
  function printable(bytes,limit=2048){
    if(!(bytes instanceof Uint8Array)||bytes.length>limit)return null;
    let s='"';
    for(const c of bytes)s+=c>=32&&c<=126&&c!==34&&c!==92?String.fromCharCode(c):
      '\\'+String(c).padStart(3,'0');
    return s+'"';
  }
  function block(id,start=0,withGraph=true){
    const section=page(id,start),ops=[],constants=new Map();
    for(const r of section.rows){
      let {op,pc,next,hits,before,a,b,c,d,k,aux,line}=r,value=null;
      if(k!==null&&uint(k)&&k<funcs.get(id).pool){
        if(!constants.has(k)){
          const v=constant(id,k);
          constants.set(k,typeof v==='number'&&Number.isFinite(v)?v:printable(v));
        }
        value=constants.get(k);
      }
      if(op==='CAPTURE')ops.push([pc,next,hits,before,'capture',1+a*256+b]);
      else if(op==='PREPVARARGS')ops.push([pc,next,hits,before]);
      else{
        if(op==='NEWCLOSURE'){
          const f=funcs.get(id);
          if(!f.childOffsets){
            const q={buf:code,pos:f.children};
            f.childOffsets=Array.from({length:f.childCount},()=>token(q));
          }
          op='CLOSURE';d=f.childOffsets[d];
        }
        if(op==='LOADKX')op='LOADK';
        ops.push([pc,next,hits,before,op,a,b,c,d,aux??0,value,line]);
      }
    }
    if(!withGraph)return {...section,ops};
    const graph=traceDefinitions({functions:[{id,ops,locals:[],vararg:funcs.get(id).vararg}]});
    graph.partial ||= section.previous!==undefined||section.next!==undefined;
    return {...section,ops,graph};
  }
  return {root:data.root,functions:funcs.size,sites,words,observed,steps,opaque,info,bindings,constant,page,block,
    ids:()=>funcs.keys()};
}

// Read an archive incrementally. A cut is legal only at a completed
// statement, with no control transfer between chunks. Scratch values are
// discarded at each cut, so unexpected live-ins fail closed.
function liftArchive(index,rows){
  const seen=new Set(),blocks=[],procedures=[];
  let fuel=32768,room=512*1024,structures=0;
  const check=(condition,reason)=>{if(!condition)throw Error(reason);};
  function identifier(bytes){
    check(bytes&&bytes.length<=64&&bytes.every(b=>b<128),'archived binding');
    return String.fromCharCode(...bytes);
  }
  function descriptor(id){
    const f=index.info(id);
    check(seen.size<512&&!seen.has(id)&&f.localCount<=512&&f.upCount<=256&&f.childCount<=512,'procedure limit');
    seen.add(id);
    const b=index.bindings(id);
    return {...f,locals:b.locals.map(([r,start,end,s])=>[r,start,end,identifier(s)]),up:b.up.map(identifier)};
  }
  function pages(f,emit){
    let start=0,ops=[];
    do{
      const page=index.block(f.id,start,false);
      check((fuel-=page.ops.length)>=0,'archive preview budget');
      ops.push(...page.ops);
      if(f.sites>8192){
        check(!page.ops.some(x=>/^(JUMP|FOR|CLOSURE)/.test(x[4])||x[4]==='LOADB'&&x[7]),'cross-page control flow');
        if(ops.length>=2048&&page.next!==undefined){
          let at=ops.length;
          while(at>0){
            const x=ops[at-1];
            if(/^(ADD|SUB|DIV|MUL|MOD|POW|IDIV|MOVE|LOADN|LOADK)K?$/.test(x[4])&&
               f.locals.some(l=>l[0]===x[5]&&l[1]<x[0]&&l[2]>x[1]))break;
            at--;
          }
          if(at){emit({...f,ops:ops.splice(0,at)});}
        }
      }
      check(ops.length<=8192,'no safe page boundary');
      start=page.next;
    }while(start!==undefined);
    check(ops.at(-1)?.[4]==='RETURN','incomplete procedure');
    emit({...f,ops});
  }
  const child=id=>{
    const f=descriptor(id);
    check(f.sites<=8192,'large child');
    let result;
    pages(f,body=>{result=body;});
    return result;
  };
  try{
    pages(descriptor(index.root),f=>{
      const start=f.ops[0][0];
      const ir=liftTraceIR({version:1,root:f.id,functions:[f]},'combined',{child,start});
      check(!ir.holes,'incomplete closure');
      if(start)ir.root.params.push(...f.locals.filter(l=>l[1]<=start&&start<l[2]).map(l=>l[3]));
      const slice=renderTraceIR(ir,rows);
      for(const b of slice)check((room-=b.text.length+1)>=0,'archive display budget');
      blocks.push(...slice);structures+=ir.structures;
    });
    check(blocks.length,'empty archive');
    return {blocks,holes:0,structures,functions:seen.size};
  }catch(e){
    // Prefer small complete functions over the prefix of a very large one.
    // Include named captures only as explicit external dependencies.
    const eligible=[];
    for(const id of index.ids()){
      if(eligible.length>=2048)break;
      const info=index.info(id);
      if(id===index.root||info.childCount||info.sites>8192)continue;
      eligible.push(info);
    }
    eligible.sort((a,b)=>Number(!!a.upCount)-Number(!!b.upCount)||
      Number(!a.observed)-Number(!b.observed)||Number(a.sites<5)-Number(b.sites<5)||
      Number(a.sites>512)-Number(b.sites>512));
    const prefixes=[];
    for(const {id,sites} of eligible){
      if(fuel<=0||room<=0||procedures.length>=128||seen.size>=512)break;
      if(sites>fuel)continue;
      try{
        seen.delete(id);
        const f=child(id);
        const piece=procedurePreview(f,rows,true);
        if(!piece||piece.text.length>room)continue;
        piece.nestedSource=id>index.root;
        if(piece.complete){
          procedures.push(piece);
          room-=piece.text.length;
        }else if(prefixes.length<32)prefixes.push(piece);
      }catch{/* Missing bindings leave the raw instructions available. */}
    }
    for(const p of prefixes)if(p.text.length<=room){procedures.push(p);room-=p.text.length;}
    return {blocks,procedures,reason:e.message,partial:true};
  }
}

function procedurePreview(f,rows,planned){
  if(new Set(f.up).size!==f.up.length||f.up.some(n=>typeof n!=='string'||!/^[A-Za-z_]\w{0,63}$/.test(n)))return null;
  const state={up:f.up};
  let ir,complete=false;
  try{
    ir=liftTraceIR({version:1,root:f.id,functions:[f]},planned?'combined':false,state);
    complete=!ir.holes&&f.ops.at(-1)[4]==='RETURN'&&f.ops.every((x,i)=>
      (planned||x[2]>0)&&x.length===12||x[4]==='capture'||(i===0&&f.vararg));
  }catch(e){
    if(!state.prefix?.length)return null;
    ir={root:{params:f.locals.filter(l=>l[0]<f.params&&l[1]===(f.vararg?1:0)).map(l=>l[3]),body:state.prefix},values:[]};
    if(f.vararg)ir.root.params.push('...');
  }
  const blocks=renderTraceIR(ir,rows);
  if(!blocks.some(b=>b.text.trim()&&!b.text.trim().startsWith('--'))){
    if(!complete||f.ops.some(x=>!['RETURN','PREPVARARGS',undefined].includes(x[4])))return null;
    return {proto:f.id,complete,params:ir.root.params,captures:f.up,text:'return',empty:true};
  }
  return {proto:f.id,complete,params:ir.root.params,captures:f.up,
    text:blocks.map(b=>b.text).join('\n')};
}

// A bounded preview may include intact procedures and fully lifted
// statements before the first unsupported site. Never label it runnable.
function recoverTraceParts(data,rows,planned){
  const pieces=[],failures=[];
  let room=96000,fuel=16384;
  for(const f of data.functions){
    if(room<=0||fuel<=0)break;
    if(f.id!==data.root&&f.up.length)continue;
    const state={};
    const source=f.id===data.root?data:{version:1,root:f.id,functions:[f]};
    fuel-=source.functions.reduce((n,g)=>n+g.ops.length,0);
    let ir,complete=false;
    try{
      ir=liftTraceIR(source,planned?'combined':false,state);
      complete=!ir.holes&&f.ops.at(-1)[4]==='RETURN'&&f.ops.every((x,i)=>
        (planned||x[2]>0)&&x.length===12||x[4]==='capture'||(i===0&&f.vararg));
    }
    catch(e){
      failures.push({proto:e.site?.proto??f.id,pc:e.site?.pc,reason:e.message});
      if(!state.prefix?.length)continue;
      ir={root:{params:f.locals.filter(l=>l[0]<f.params&&l[1]===(f.vararg?1:0)).map(l=>l[3]),body:state.prefix},values:[]};
    }
    try{
      const blocks=renderTraceIR(ir,rows);
      if(!blocks.length)continue;
      const text=blocks.map(b=>b.text).join('\n');
      if((room-=text.length)>=0)pieces.push({proto:f.id,text,params:ir.root.params,complete,nestedSource:f.id>data.root});
    }catch(e){failures.push({proto:f.id,pc:e.site?.pc,reason:e.message});}
  }
  // A failed root must not suppress later closures with named upvalues.
  const known=new Set(pieces.map(p=>p.proto));
  let extra=8192;
  for(const f of data.functions){
    if(f.id===data.root||!f.up.length||known.has(f.id)||f.ops.length>extra||pieces.length>=128)continue;
    extra-=f.ops.length;
    try{
      const piece=procedurePreview(f,rows,planned);
      if(piece&&piece.text.length<=room){pieces.push(piece);room-=piece.text.length;}
    }catch{/* Never invent a missing closure parent. */}
  }
  return {pieces,failures};
}

// Window records are partial evidence, never a standalone candidate. PCs
// stay in the original prototype space, even across missing pages.
function inspectWindows(data,known,context){
  const count=x=>Number.isSafeInteger(x)&&x>=0;
  const check=x=>{if(!x)throw Error('invalid IR window');};
  check(data?.version===1&&data.partial===true&&count(data.root)&&data.root<1048576&&count(data.evictions)&&
        count(data.omitted)&&Array.isArray(data.pages)&&data.pages.length<=48);
  const functions=new Map(),seen=new Set(),sites=new Map(),edges=[],procedures=[];
  let budget=262144,observed=0,missing=0,regions=0;
  for(const w of data.pages){
    const {proto,base,words,params,vararg,ops}=w;
    check([proto,base,words,params].every(count)&&proto<1048576&&words<=0x7fffffff&&
          base%64===0&&base<words&&params<256&&typeof vararg==='boolean'&&
          Array.isArray(ops)&&ops.length>0&&ops.length<=64);
    const id=proto+'/'+base;
    check(!seen.has(id));seen.add(id);
    if(!functions.has(proto))functions.set(proto,{id:proto,params,vararg,words,ops:[],locals:[],up:[]});
    const f=functions.get(proto);
    check(f.words===words&&f.params===params&&f.vararg===vararg);
    for(const x of ops){
      check(Array.isArray(x)&&(x.length===12||x.length===6));
      const [pc,next,hits,before,op,a,b,c,d,aux,k,line]=x;
      check([pc,next,hits].every(count)&&pc>=base&&pc<base+64&&next<=words&&
        (next===pc+1||next===pc+2)&&(hits?count(before):before===-1));
      if(x.length===6)check(op==='capture'&&count(a)&&a<=768);
      else{
        check((known.has(op)||op==='?')&&[a,b,c].every(r=>count(r)&&r<256)&&Number.isSafeInteger(d)&&
          count(aux)&&aux<=0xffffffff&&Number.isSafeInteger(line)&&line>=-1&&line<=0x7fffffff&&
          (!context||proto>data.root||line<=context.source.lines));
        check(k==null||Number.isFinite(k)||(typeof k==='string'&&k.length<=8194&&(budget-=k.length)>=0));
        if(/^JUMPIF.+(LT|EQ|LE)$/.test(op))check(aux<256);
        if(/^(JUMP|FOR)/.test(op)){
          const to=pc+1+d;
          check(to>=0&&to<=words);
          edges.push({proto,pc,to});
        }
      }
      f.ops.push(x);
      if(hits)observed++;
      sites.set(proto+'/'+pc,x);
    }
  }
  const bodies=[...functions.values()].sort((a,b)=>a.id-b.id);
  for(const f of bodies){
    f.ops.sort((a,b)=>a[0]-b[0]);
    let next=0;
    for(const x of f.ops){
      check(x[0]>=next);
      if(!next||x[0]!==next)regions++;
      missing+=x[0]-next;
      next=x[1];
    }
    missing+=f.words-next;
  }
  for(const e of edges)e.retained=sites.has(e.proto+'/'+e.to);
  // Reuse the ordinary lifter for complete leaf functions only. Missing
  // lexical metadata forbids guessing upvalues, globals or mutable locals.
  let remaining=32768;
  for(const f of bodies){
    if(f.id===data.root||f.words>256||remaining<=0||f.ops.at(-1)[4]!=='RETURN')continue;
    let pc=f.vararg?1:0;
    const safe=f.ops.every(([at,next,,,op,a])=>{
      if(at!==pc||!(/^(LOADK|LOADN|LOADB|LOADNIL|MOVE|NOT|MINUS|LENGTH|CONCAT|RETURN|GETVARARGS|ADD|SUB|DIV|IDIV|MOD|POW|MUL|JUMPIF\w*)$/.test(op))||
         (a<f.params&&op!=='RETURN'&&!op.startsWith('JUMPIF')))return false;
      pc=next;return true;
    });
    if(!safe||pc!==f.words||f.ops.some(x=>x[4]==='LOADK'&&x[10]==null))continue;
    const ops=f.vararg?[[0,1,0,0],...f.ops]:f.ops;
    const locals=Array.from({length:f.params},(_,r)=>[r,f.vararg?1:0,f.words,'arg'+(r+1)]);
    try{
      const ir=liftTraceIR({version:1,root:f.id,functions:[{...f,ops,locals}]},'combined');
      if(ir.holes)continue;
      const body=renderTraceIR(ir,[{}]).map(b=>'    '+b.text).join('\n');
      if(!body)continue;
      const text='function('+ir.root.params.join(', ')+')\n'+body+'\nend';
      if(text.length<=remaining){procedures.push({proto:f.id,text});remaining-=text.length;}
    }catch{/* Keep the validated sites when an expression cannot be lifted. */}
  }
  const definitions=traceDefinitions({functions:bodies,windowed:true});
  definitions.partial=true;
  const {nodes}=definitions;
  const symbols={ADD:'+',SUB:'-',MUL:'*',DIV:'/',IDIV:'//',MOD:'%',POW:'^',AND:'and',OR:'or'};
  function describe(n){
    const x=sites.get(n.proto+'/'+n.pc),op=n.op,base=op.replace(/K$/,'');
    const arg=i=>{
      const q=n.inputs[i];
      if(!q)return '?';
      const def=nodes[q.from];
      if(def?.op==='LOADNIL')return 'nil';
      if(def?.constant!==undefined&&!def.missingLiteral)return literal(def.constant);
      if(def?.op==='GETGLOBAL'&&typeof def.binding==='string'&&/^"[a-zA-Z_]\w*"$/.test(def.binding))
        return def.binding.slice(1,-1)+'@'+def.pc;
      const name='R'+q.slot.split('/')[1];
      return name+(def?'@'+def.pc:'?');
    };
    const literal=k=>k==null?'?':typeof k==='string'?k.slice(0,96).replace(/[\x00-\x1f\u2028\u2029]/g,' '):String(k);
    const args=n.inputs.slice(0,10).map((_,i)=>arg(i)).join(', ')+(n.inputs.length>10?', …':'');
    const write='R'+x[5]+'@'+n.pc+' = ';
    if(symbols[base])return write+arg(0)+' '+symbols[base]+' '+(op===base?arg(1):literal(x[10]));
    if(op==='RETURN')return 'return'+(n.open?' …':args?' '+args:'');
    if(op==='CALL'||op==='CALLFB')return (x[7]===1?'':write)+'call '+(args||'R'+x[5])+(n.open?' …':'');
    if(op==='CLOSURE')return write+'function ƒ'+x[8];
    if(op.startsWith('JUMPIF'))return op+' '+args+' → '+(n.pc+1+x[8]);
    if(op.startsWith('SETTABLE'))return op+' '+args+(op.endsWith('KS')?' '+literal(x[10]):'');
    if(op==='GETVARARGS')return write+'...';
    return '';
  }
  const fragments=[];
  const display=new Map();
  for(const n of nodes){
    const x=sites.get(n.proto+'/'+n.pc);
    n.origin=n.hits?'observed':'static';
    const text=describe(n);
    if(text){
      display.set(n.id,text);
      // A locally compiled chunk receives fresh IDs above the primary root.
      // Its line numbers never point into the parent document.
      fragments.push({proto:n.proto,pc:n.pc,line:n.proto>data.root?null:x[11],origin:n.origin,text});
    }
  }
  const hot=nodes.filter(n=>n.hits>1).sort((a,b)=>b.hits-a.hits).slice(0,12)
    .map(({id,proto,pc,op,hits})=>({proto,pc,op,hits,text:display.get(id)}));
  return {definitions,fragments,procedures,hot,edges,observed,missing,regions,functions:bodies.length,
    reason:typeof data.reason==='string'?data.reason.slice(0,80):'',
    evictions:data.evictions,omitted:data.omitted,root:data.root,pages:data.pages.length};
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

// Use a matching pre-execution plan only to identify a boolean materialization.
// Never borrow a body, hit count or event index from an unobserved branch.
function comparisonSlots(trace,plan){
  if(!trace||!plan||plan.version!==1||trace.root!==plan.root||!Array.isArray(plan.functions)||
     plan.functions.length>128||!Array.isArray(trace.functions)||trace.functions.length>128)return trace;
  const byID=new Map(plan.functions.map(f=>[f.id,f]));
  if(byID.size!==plan.functions.length)return trace;
  const functions=trace.functions.map(f=>{
    const p=byID.get(f.id);
    if(!p||!Array.isArray(p.ops)||p.ops.length!==f.ops.length||p.ops.length>8192||
       f.ops.some((x,i)=>x[0]!==p.ops[i][0]||x[1]!==p.ops[i][1]||
          x[2]&&JSON.stringify(x.slice(4))!==JSON.stringify(p.ops[i].slice(4))))return f;
    let ops=f.ops;
    for(let i=1;i+1<p.ops.length;i++){
      const [a,b]=[p.ops[i],p.ops[i+1]], g=f.ops[i-1];
      if(!g[2]||!g[4]?.startsWith('JUMPIF')||g[0]+1+g[8]!==b[0]||
         a[4]!=='LOADB'||b[4]!=='LOADB'||a[5]!==b[5]||a[7]!==1||b[7]!==0||
         ![0,1].includes(a[6])||a[6]+b[6]!==1||!(f.ops[i][2]||f.ops[i+1][2]))continue;
      if(ops===f.ops)ops=f.ops.slice();
      for(const j of [i,i+1])if(!ops[j][2])ops[j]=p.ops[j].slice();
    }
    return ops===f.ops?f:{...f,ops};
  });
  return {...trace,functions};
}

function decompileTrace(rows){
  const end=rows.at(-1);
  if(end?.event!=='return'||!end.trace_ir)return null;
  try{
    const ir=liftTraceIR(comparisonSlots(end.trace_ir,end.static_ir));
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
    check(first?.runtime===header?.runtime&&first?.source_version===header?.source_version&&
      first?.engine_version===header?.engine_version);
    const prior=first?.run_id&&reports.slice(0,run).find(r=>r[0]?.run_id===first.run_id);
    if(prior){
      check(JSON.stringify(prior)===JSON.stringify(rows));
      continue; // duplicate import is idempotent
    }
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
          if(old[2]||!x[2]){check(Number.isSafeInteger(old[2]+x[2]));old[2]+=x[2];continue;}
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
  return {blocks,structures:ir.structures,holes:ir.holes,runs:new Set(reports.map(r=>r[0]?.run_id||r)).size};
}
