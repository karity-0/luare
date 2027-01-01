// Convert the covered Luau instruction graph to ordered statements and
if(typeof module==='object'&&module.exports)
  Object.assign(module.exports,{liftTraceIR,renderTraceIR,optimizeTraceIR,joinTracePlan});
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
      // Reduce a short-circuit decision graph only when every jump stays
      // on a guard boundary or reaches one of the two statement edges.
      function decision(start,first){
        const parts=[];
        let i=start;
        while(i<end&&parts.length<32){
          const from=i;
          let load=null;
          if(i>start&&ops[i].op==='GETUPVAL'&&ops[i].available){
            load=ops[i++];
            if(local(load.a,load.pc)||local(load.a,load.next)||!up[load.b])break;
          }
          const g=ops[i];
          if(i>=end||!guard(g)||g.dest<=g.next)break;
          if(i>start&&(!['JUMPIF','JUMPIFNOT'].includes(g.op)||
              (load?g.a!==load.a:!local(g.a,g.pc))))break;
          parts.push({from,pass:i+1,fail:index(g.dest),g,load});
          i++;
        }
        if(parts.length<3||parts.at(-1).fail>end||ops[i]?.op==='LOADB')return null;
        const last=i-1;
        // Do not absorb a node that another condition can still enter.
        while(parts.length>1){
          const j=parts.findIndex((l,j)=>{
            const r=parts[j+1];
            return r&&(l.fail===r.fail||l.fail===r.pass)&&!parts.some(p=>p.fail===r.from);
          });
          if(j<0)return null;
          const l=parts[j],r=parts[j+1];
          parts.splice(j,2,{from:l.from,pass:r.pass,fail:r.fail,and:l.fail===r.fail,l,r});
        }
        function build(p,flip=false){
          if(p.g){
            if(p.from===start)return flip?negate(first):first;
            const v=p.load?ref(up[p.load.b]):val('ref',{name:identifier(local(p.g.a,p.g.pc).name),local:true});
            return (p.g.op==='JUMPIF')!==flip?negate(v):v;
          }
          return bin(p.and!==flip?'and':'or',build(p.l,!p.and!==flip),build(p.r,flip));
        }
        return {last,test:build(parts[0]),target:parts[0].fail};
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
          const group=decision(i,test);
          if(group){
            test=group.test;target=group.target;i=group.last;
          }else{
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
            const body=block(i+1,target-1,depth+1,false,target);
            // Fold fall-through guards only. Preserve explicit positive
            // break branches and never hoist across a statement or write.
            let guards=0;
            while(guards<16&&body[guards]?.kind==='if'&&!body[guards].other&&
              body[guards].site.op.startsWith('JUMPIFNOT')&&
              body[guards].body.length===1&&body[guards].body[0].kind==='break'){
              test=bin('and',test,negate(body[guards++].test));
            }
            stmt('while',{test,body:body.slice(guards)});
            i=target-1;
          }else{
            const hasElse=['JUMP','jump'].includes(tail.op)&&tail.dest>(ops[target]?.pc??cursor);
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
    for(let i=0;i<xs.length;i++){
      let x=xs[i];
      // A local immediately returned as the sole value needs no extra
      // binding. Preserve Luau's one-result adjustment on calls and "...".
      const ret=xs[i+1];
      if(ir.compactReturns&&x.kind==='assign'&&x.declare&&x.targets.length===1&&
         ret?.kind==='return'&&ret.args.length===1&&ret.args[0].local&&
         ret.args[0].name===x.targets[0].name&&!x.site.planned&&!ret.site.planned&&
         x.v.kind!=='function'&&(!['call','varargs'].includes(x.v.kind)||x.v.single)){
        x={...ret,args:[x.v]};
        i++;
      }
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
  const finish=body=>({...ir,root:{...ir.root,body},compactReturns:!ir.holes&&enabled('compactReturns'),
    stats:body===xs?{}:stats});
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
// A zero hit count on a successor is evidence of missing coverage only
// when the decision itself ran. Never infer an edge from two hit counts.
function staticArms(f,byPC,paths,owners){
  for(const [pc,next,hits,,op,,,,d] of f.ops){
    if(paths.length>=256)break;
    if(!(hits>0)||!(/^(JUMPIF|FORNPREP|FORNLOOP|FORGLOOP)/.test(op)))continue;
    for(const start of new Set([next,pc+1+d])){
      const i=byPC.get(start),x=f.ops[i];
      if(!x||x[2]!==0||!x[4])continue;
      const arm={proto:f.id,pc,start,line:x[11],sites:0,returns:[],calls:[],branches:0};
      const pending=[start],seen=new Set(),exits=new Set();
      // Traverse both successors of nested tests and follow jumps over
      // unrelated blocks. An observed join is a boundary, not a new path.
      while(pending.length&&seen.size<512){
        const at=pending.pop();
        if(seen.has(at))continue;
        seen.add(at);
        const y=f.ops[byPC.get(at)];
        if(y?.[2]>0){exits.add('observed block');continue;}
        const tag=y?.[4];
        if(!tag||y[2]!==0||['jump','back','loop','JUMPX'].includes(tag)){
          exits.add('gap');arm.partial=true;continue;
        }
        if(owners){
          if(!owners.has(at))owners.set(at,[]);
          owners.get(at).push(arm);
        }
        arm.sites++;
        if(tag==='RETURN'){arm.returns.push(at);exits.add('return');continue;}
        if(tag==='CALL'||tag==='CALLFB')arm.calls.push(at);
        if(tag==='LOADB'&&y[7]){pending.push(at+1+y[7]);continue;}
        if(/^(JUMP|FOR)/.test(tag)){
          pending.push(at+1+y[8]);
          if(tag==='JUMP'||tag==='JUMPBACK'||tag.startsWith('FORGPREP'))continue;
          arm.branches++;
        }
        pending.push(y[1]);
      }
      if(pending.length){arm.partial=true;exits.add('budget');}
      arm.exit=[...exits].join(', ')||'cycle';
      paths.push(arm);
    }
  }
}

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
      if(op==='MOVE'){
        const v=read(b);n.alias=v?.alias??v?.id;
        if(v&&'constant' in v)n.constant=v.constant;
        write(a);
      }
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
        const field=knownField(op.endsWith('KS')?k:op.endsWith('N')?c+1:read(c)?.constant);
        const table=obj?.alias;
        const source=get?null:read(a);
        if(table!==undefined&&nodes[table]?.alias===table&&field!=null){
          const at=table+'/'+field;
          n.table=table;n.field=field;
          if(get){
            const prior=stores.get(at);
            n.priorWrite=prior?.write;
            if(prior?.source!=null){
              const v=nodes[prior.source];
              n.fieldSource=v.id;
              if(v.alias!==undefined)n.alias=v.alias;
              if('constant' in v)n.constant=v.constant;
            }
          }else stores.set(at,{write:n.id,source:source?.id});
        }else stores.clear();
        if(get)write(a);
      }else if(op==='SETLIST'){
        const table=read(a)?.alias;
        const tracked=c&&table!==undefined&&nodes[table]?.alias===table;
        if(!tracked)stores.clear();
        for(let i=0;i<c-1;i++){
          const v=read(b+i);
          if(tracked)stores.set(table+'/'+(aux+i),{write:n.id,source:v?.id});
        }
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
  const calls=[],paths=[],returns=new Map(),functions=new Map();
  for(const f of data.functions){
    functions.set(f.id,f);
    staticArms(f,new Map(f.ops.map((x,i)=>[x[0],i])),paths);
  }
  for(const n of nodes)if(n.op==='RETURN'){
    if(!returns.has(n.proto))returns.set(n.proto,[]);
    returns.get(n.proto).push(n.id);
  }
  // Resolve only a single reaching closure through copies. A CALL can
  // have several possible returns, including code seen only in the plan.
  for(const n of nodes){
    if(n.op!=='CALL'&&n.op!=='CALLFB')continue;
    let origin=nodes[n.inputs[0]?.from];
    for(let i=0;i<32&&origin;i++){
      if(origin.op==='MOVE')origin=nodes[origin.inputs[0]?.from];
      else if(origin.fieldSource!=null)origin=nodes[origin.fieldSource];
      else break;
    }
    if(origin?.op!=='CLOSURE')continue;
    const target=functions.get(origin.binding),exits=returns.get(origin.binding);
    if(!target||!exits||calls.length>=512)continue;
    const args=n.inputs.slice(1,1+target.params).map(x=>x.from);
    n.call=calls.length;
    calls.push({site:n.id,callee:target.id,args,returns:exits.slice(0,32),partial:exits.length>32||!!n.open});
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
      if(n.call!==undefined){
        const call=calls[n.call];
        todo.push(...call.returns);
        if(call.partial)gaps.add(id);
      }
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
  return {nodes,unresolved,merges,origins,slices,calls,paths,partial:!!unresolved.length||fuel<0||edgesLeft<0};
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
  function block(id,start=0,withGraph=true){
    const section=page(id,start),ops=[],constants=new Map();
    for(const r of section.rows){
      let {op,pc,next,hits,before,a,b,c,d,k,aux,line}=r,value=null;
      if(k!==null&&uint(k)&&k<funcs.get(id).pool){
        if(!constants.has(k)){
          const v=constant(id,k);
          constants.set(k,typeof v==='number'&&Number.isFinite(v)?v:quoteArchiveBytes(v,2048));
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
  function descriptor(id,leaf=false){
    const f=index.info(id);
    check(f.localCount<=512&&f.upCount<=256&&f.childCount<=512,'procedure limit');
    if(leaf)check(!f.childCount,'not a leaf');
    else{
      check(seen.size<512&&!seen.has(id),'procedure limit');
      seen.add(id);
    }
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
    // Independent leaves do not consume recursive closure slots. Bound the
    // entire pass by sites, descriptors and rendered bytes, including failures.
    const prefixes=[];
    fuel=32768;
    for(const {id,sites,observed} of eligible){
      if(fuel<=0||room<=0)break;
      if(sites>fuel)continue;
      try{
        let f;
        pages(descriptor(id,true),body=>{f=body;});
        const piece=procedurePreview(f,rows,true);
        if(!piece||piece.text.length>room)continue;
        piece.nestedSource=id>index.root;
        piece.observed=observed;
        piece.sites=sites;
        if(piece.complete){
          procedures.push(piece);
          room-=piece.text.length;
        }else if(prefixes.length<32&&piece.text.length<=room){
          prefixes.push(piece);
          room-=piece.text.length;
        }
      }catch{/* Missing bindings leave the raw instructions available. */}
    }
    procedures.push(...prefixes);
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

function quoteArchiveBytes(bytes,limit=524288){
  if(!(bytes instanceof Uint8Array)||bytes.length>limit)return null;
  // Large literal pools can otherwise retain one string node per byte.
  if(bytes.length>65536){
    const chunks=[];
    for(let i=0;i<bytes.length;i+=8192){
      const part=String.fromCharCode(...bytes.subarray(i,i+8192));
      chunks.push(part.replace(/[^\x20-\x7e]|["\\]/g,c=>'\\'+String(c.charCodeAt(0)).padStart(3,'0')));
    }
    return '"'+chunks.join('')+'"';
  }
  let s='"';
  for(const c of bytes)s+=c>=32&&c<=126&&c!==34&&c!==92?String.fromCharCode(c):
    '\\'+String(c).padStart(3,'0');
  return s+'"';
}

function exactInteger(op,l,r){
  if(!Number.isSafeInteger(l)||op!=='MINUS'&&!Number.isSafeInteger(r))return;
  let result;
  if(op==='MINUS')result=-l;
  if(op==='ADD')result=l+r;
  if(op==='SUB')result=l-r;
  if(op==='MUL')result=l*r;
  if(op==='DIV'&&r!==0&&l%r===0)result=l/r;
  if(op==='IDIV'&&r!==0&&Math.abs(l)<=2147483647&&Math.abs(r)<=2147483647)result=Math.floor(l/r);
  if(op==='MOD'&&r>0){
    // Scaling a safe integer by a power of two is exact, including
    // for a 32-bit wrap. Avoid adding the modulus to positive residues.
    const dyadic=r<=2**52&&Number.isInteger(Math.log2(r))&&2**Math.log2(r)===r;
    if(dyadic||Math.abs(l)<=2147483647&&r<=2147483647){
      const rem=l%r;
      result=rem<0?rem+r:rem;
    }
  }
  if(op==='POW'&&r>=0&&r<=52){
    result=1;
    for(let n=0;n<r;n++){
      result*=l;
      if(!Number.isSafeInteger(result))return;
    }
  }
  if(Number.isSafeInteger(result)&&!Object.is(result,-0))return result;
}

// Keep fractional binary64 results in the analysis only. Source rewriting
// below still requires an exact integer. Do not model libm or metamethods.
function numericFact(op,l,r){
  const integer=exactInteger(op,l,r);
  if(integer!==undefined)return integer;
  if(!Number.isFinite(l)||op!=='MINUS'&&!Number.isFinite(r))return;
  let n;
  if(op==='DIV'&&r!==0)n=l/r;
  if(op==='MINUS')n=-l;
  if(op==='ADD')n=l+r;
  if(op==='SUB')n=l-r;
  if(op==='MUL')n=l*r;
  if(Number.isFinite(n)&&Math.abs(n)<=Number.MAX_SAFE_INTEGER&&!Object.is(n,-0))return n;
}

// Length in Luau is a byte count. The archive quotes arbitrary bytes
// using three decimal digits, whereas plain text may contain UTF-8.
function stringFact(text){
  if(typeof text!=='string'||text.length<2||text[0]!=='"'||text.at(-1)!=='"')return;
  let bytes=0,key='"';
  const emit=n=>{
    if(++bytes<=128)key+=n>=32&&n<127&&n!==34&&n!==92?
      String.fromCharCode(n):'\\'+String(n).padStart(3,'0');
  };
  for(let i=1;i<text.length-1;i++){
    const cp=text.codePointAt(i);
    if(cp===92){
      const ch=text[++i];
      if(i>=text.length-1)return;
      if(!'\\nrt"'.includes(ch)){
        if(!/^\d{3}$/.test(text.slice(i,i+3))||Number(text.slice(i,i+3))>255)return;
        emit(Number(text.slice(i,i+3)));
        i+=2;
      }else emit(ch==='n'?10:ch==='r'?13:ch==='t'?9:ch.charCodeAt(0));
    }else{
      if(cp<32||cp===34||cp>=0xd800&&cp<=0xdfff)return;
      if(cp<128)emit(cp);
      else{
        if(cp<2048)emit(192|(cp>>6));
        else{
          if(cp<65536)emit(224|(cp>>12));
          else{emit(240|(cp>>18));emit(128|((cp>>12)&63));}
          emit(128|((cp>>6)&63));
        }
        emit(128|(cp&63));
      }
      if(cp>=65536)i++;
    }
  }
  return {bytes,key:bytes<=128?key+'"':undefined};
}

// Luau concatenates bytes, not Unicode code points. Only join bounded,
// known pieces; an unknown piece might invoke a user metamethod.
function joinedKey(b,c,get){
  if(c<b||c-b>32)return;
  let key='"';
  for(let i=b;i<=c;i++){
    const x=get(i);
    if(x?.key!=null)key+=x.key.slice(1,-1);
    else if(Number.isSafeInteger(x)&&Math.abs(x)<1e9&&!Object.is(x,-0))key+=String(x);
    else return;
    if(key.length>513)return;
  }
  return stringFact(key+'"');
}

function scalarFact(x){
  return Number.isFinite(x)||x?.bytes!==undefined||x?.literal!==undefined;
}

function testFact(op,left,right){
  const plain=x=>x?.literal!==undefined?x.literal:x?.key??x;
  const neg=op.startsWith('JUMPIFNOT'),cmp=op.slice(neg?9:6);
  const truthy=x=>x?.callee!=null||x?.choices||x?.typeHint==='table'||x?.typeHint==='function';
  if(!cmp&&truthy(left))return !neg;
  if(cmp==='EQ'&&((truthy(left)&&scalarFact(right))||(truthy(right)&&scalarFact(left))))return neg;
  if(!scalarFact(left))return;
  let ok;
  if(!cmp)ok=left?.literal!==null&&left?.literal!==false;
  else if(!scalarFact(right))return;
  else if(cmp==='EQ'){
    if(left?.bytes!==undefined&&right?.bytes!==undefined&&
       (left.key===undefined||right.key===undefined))return;
    ok=plain(left)===plain(right);
  }else if(Number.isFinite(left)&&Number.isFinite(right)){
    if(cmp==='LT')ok=left<right;
    else if(cmp==='LE')ok=left<=right;
  }
  if(ok!==undefined)return neg?!ok:ok;
}

// Only identical facts survive a join. Equal lengths alone never imply
// equal strings, and two allocations with the same fields can differ.
function sameFact(x,y){
  return Object.is(x,y)||x?.literal!==undefined&&x.literal===y?.literal||
    x?.key!==undefined&&x.key===y?.key;
}

// Keep alternatives separate from executable closures. In particular,
// equal prototype IDs do not imply equal upvalues or function identity.
function mergePointers(a,b){
  const ids=x=>x?.callee!=null?[x.callee]:x?.choices;
  const left=ids(a),right=ids(b);
  if(!left||!right)return;
  const choices=[...new Set([...left,...right])];
  if(choices.length<=8)return {choices};
}

function copyTables(source,roots=source.keys()){
  const copy=new Map(),todo=[...roots];
  let room=2048;
  while(todo.length){
    const t=todo.pop(),m=source.get(t);
    if(!m||copy.has(t))continue;
    if((room-=1+m.size+(m.children?.size||0))<0)return;
    const n=new Map(m);
    n.lengthFact=m.lengthFact;
    n.complete=m.complete;
    if(m.children){
      n.children=new Set(m.children);
      for(const child of m.children)todo.push(child);
    }
    copy.set(t,n);
  }
  return copy;
}

function joinTables(left,right){
  for(const [t,m] of left){
    const n=right.get(t);
    if(!n){left.delete(t);continue;}
    if(n.lengthFact!==m.lengthFact)m.lengthFact=undefined;
    if(!n.complete||m.size!==n.size)m.complete=false;
    for(const [k,x] of m){
      const y=n.get(k);
      if(!y||!sameFact(x.value,y.value)){m.delete(k);m.complete=false;}
      else if(x.pc!==y.pc||x.proto!==y.proto)m.set(k,{value:x.value,pc:null});
    }
    if(n.children)for(const item of n.children)(m.children??=new Set()).add(item);
  }
  return left;
}

// A tuple may have a known prefix and an unknown tail. Only a closed
// tuple supplies implicit nils for missing parameters or results.
function tupleSlot(values,open,j){
  return j<values.length?values[j]:open?undefined:{literal:null};
}

function branchOperand(x,params){
  if(x?.literal!==undefined)return x.literal===null?'nil':String(x.literal);
  if(Number.isFinite(x))return String(x);
  const i=x!=null?params.indexOf(x):-1;
  if(i>=0)return 'arg'+(i+1);
}

// Interpret on private copies. Only a completed path can publish effects.
// Both sides of an uncertain forward jump share the same work budget.
function callValues(f,args,up,tables,peek,open=false,budget={left:192,forks:8},depth=0){
  if(depth>5)return {reason:'nested calls'};
  const initial=Array.from({length:f.params},(_,j)=>tupleSlot(args,open,j)??{});
  const extra=args.slice(f.params);
  const operand=v=>branchOperand(v,initial);
  // Resolve a backward PC once per body, including instructions with AUX.
  const backTargets=new Map();
  function rewind(i,target){
    if(backTargets.has(target))return backTargets.get(target);
    while(i>0&&f.ops[i-1][0]>=target){
      if(--budget.left<0)return;
      i--;
    }
    if(f.ops[i]?.[0]!==target)return;
    backTargets.set(target,i);
    return i;
  }
  function access(receiver,key,pc,kind,prior){
    if(depth||!budget.accesses||budget.accesses.size>=64||!receiver||scalarFact(receiver))return;
    const arg=initial.indexOf(receiver);
    if(arg<0)return;
    const definite=budget.forks===8&&prior?.pc!=null&&prior.proto===undefined;
    if(budget.accesses.get(pc)?.write!=null)return;
    budget.accesses.set(pc,{arg,key,pc,kind,source:definite?valueOrigin(prior.value):null,
      write:definite?prior.pc:undefined});
  }
  function run(i,slots,local){
    let tail;
    const loops=[];
    function write(map,key,value,pc){
      if(local.has(value))(map.children??=new Set()).add(value);
      storeField(map,key,value,pc,f.id);
      const loop=loops.at(-1);
      if(loop&&budget.forks===8){
        if(!loop.writes.has(map))loop.writes.set(map,new Set());
        loop.writes.get(map).add(key);
      }
    }
    while(i<f.ops.length){
      if(--budget.left<0)return {reason:'path budget'};
      const [pc,,,,op,a,b,c,d,aux,k]=f.ops[i++];
      if(!op&&pc===0&&f.vararg||op==='NOP')continue;
      const prev=tail;
      tail=undefined;
      const tuple=(base,count)=>{
        if(count)return {values:Array.from({length:count-1},(_,j)=>slots[base+j]),open:false};
        if(!prev||prev.base<base)return;
        return {values:Array.from({length:prev.base-base},(_,j)=>slots[base+j]).concat(prev.values),open:prev.open};
      };
      if(op==='RETURN'){
        const result=tuple(a,b);
        if(!result)return {reason:'open return'};
        const {values,open}=result;
        return {values,open,arity:open?null:values.length,pc,tables:local,
          reason:open?'open return':!values.length?'no values':
            values.some(x=>!scalarFact(x))?'unknown operand':null};
      }
      if(op==='MOVE')slots[a]=slots[b];
      else if(op==='GETUPVAL')slots[a]=up[b];
      else if(op==='GETVARARGS'){
        if(!b)tail={base:a,values:extra,open};
        else for(let j=0;j<b-1;j++)slots[a+j]=tupleSlot(extra,open,j);
      }else if(op==='LOADN')slots[a]=d;
      else if(op==='CONCAT'){
        const fact=joinedKey(b,c,r=>slots[r]);
        if(!fact)return {reason:'unknown concatenation'};
        slots[a]=fact;
      }
      else if(op==='LOADK')slots[a]=Number.isFinite(k)?k:stringFact(k);
      else if(op==='LOADNIL')slots[a]={literal:null};
      else if(op==='LOADB'){
        slots[a]={literal:!!b};
        if(c){
          const skip=pc+1+c;
          while(i<f.ops.length&&f.ops[i][0]<skip){
            if(--budget.left<0)return {reason:'path budget'};
            i++;
          }
          if(f.ops[i]?.[0]!==skip)return {reason:'invalid edge'};
        }
      }
      else if(op==='NOT'){
        const flag=testFact('JUMPIFNOT',slots[b]);
        slots[a]=flag===undefined?{typeHint:'boolean',proto:f.id,pc}:{literal:flag};
      }
      else if(op==='LENGTH'){
        const n=slots[b]?.bytes??denseLength(local.get(slots[b]));
        if(n===undefined&&local.has(slots[b]))return {reason:'unknown length'};
        slots[a]=n??calculation(op,slots[b],undefined,f.id,pc);
      }else if(Object.hasOwn(mathSymbol,op)||op==='MINUS'){
        const n=numericFact(op,slots[b],slots[c]);
        // A metamethod must not gain access to private state. Otherwise
        // the other slots of a returned tuple can still be evaluated.
        if(n===undefined&&(local.has(slots[b])||op!=='MINUS'&&local.has(slots[c])))
          return {reason:'unknown arithmetic'};
        slots[a]=n??calculation(op,slots[b],slots[c],f.id,pc);
      }else if(op==='AND'||op==='OR'){
        const useLeft=testFact(op==='AND'?'JUMPIFNOT':'JUMPIF',slots[b]);
        if(useLeft===undefined&&!sameFact(slots[b],slots[c])){
          if(local.has(slots[b])||local.has(slots[c]))return {reason:'ambiguous alias'};
          slots[a]=undefined;
        }else slots[a]=useLeft===false?slots[c]:slots[b];
      }else if(op==='FORNPREP'||op==='FORNLOOP'){
        const limit=slots[a],step=slots[a+1],index=slots[a+2];
        if(!step||![limit,step,index].every(Number.isSafeInteger))return {reason:'unknown loop bounds'};
        const prep=op==='FORNPREP',next=prep?index:index+step;
        if(!Number.isSafeInteger(next))return {reason:'loop overflow'};
        const active=step>0?next<=limit:next>=limit;
        if(!prep)slots[a+2]=next;
        if(active){
          if(prep)loops.push({pc,a,iterations:0,writes:new Map()});
          if(loops.at(-1)?.a===a)loops.at(-1).iterations++;
          if(!prep){
            if(d>=0)return {reason:'invalid loop'};
            i=rewind(i,pc+1+d);
            if(i===undefined)return {reason:'invalid loop'};
          }
          budget.iterations=(budget.iterations||0)+1;
        }else{
          // This is the state at the loop exit, not necessarily at RETURN.
          // Keep it even if a later instruction cannot be interpreted.
          if(!prep&&loops.at(-1)?.a===a){
            const loop=loops.pop();
            if(budget.forks===8&&budget.exits?.length<16){
              const fields=[];
              let known=0;
              for(const [map,keys] of loop.writes)for(const key of keys){
                const entry=map.get(key);
                if(!scalarFact(entry?.value))continue;
                known++;
                if(fields.length<8)fields.push({key,pc:entry.pc,value:valueOrigin(entry.value)});
              }
              budget.exits.push({proto:f.id,pc:loop.pc,iterations:loop.iterations,known,fields});
            }
          }
          if(prep){
            const end=pc+1+d;
            while(i<f.ops.length&&f.ops[i][0]<end){
              if(--budget.left<0)return {reason:'path budget'};
              i++;
            }
            if(d<=0||f.ops[i]?.[0]!==end)return {reason:'invalid loop'};
          }
          budget.finished=(budget.finished||0)+1;
        }
      }else if(op==='JUMPBACK'){
        if(d>=0)return {reason:'invalid loop'};
        i=rewind(i,pc+1+d);
        if(i===undefined)return {reason:'invalid loop'};
        budget.backEdges=(budget.backEdges||0)+1;
      }else if(op==='JUMP'||op?.startsWith('JUMPIF')){
        const right=op.endsWith('EQK')?(k==='nil'?{literal:null}:k==='true'||k==='false'?
          {literal:k==='true'}:Number.isFinite(k)?k:stringFact(k)):slots[aux];
        const cmp=op.endsWith('EQK')?op.slice(0,-1):op;
        const take=op==='JUMP'||testFact(cmp,slots[a],right);
        if(take===false)continue;
        const target=pc+1+d,fall=i;
        if(target<=pc)return {reason:'back edge'};
        while(i<f.ops.length&&f.ops[i][0]<target){
          if(--budget.left<0)return {reason:'path budget'};
          i++;
        }
        if(f.ops[i]?.[0]!==target)return {reason:'invalid edge'};
        if(take===true)continue;
        if(--budget.forks<0)return {reason:'branch budget'};
        const fork=copyTables(local);
        if(!fork)return {reason:'table budget'};
        const lhs=operand(slots[a]),rhs=operand(right);
        // A key after a split is certain only when both completed
        // continuations visit the same instruction with that key.
        const parent=budget.keys;
        const yesKeys=budget.keys=new Map();
        const yes=run(i,slots.slice(),fork);
        if(!yes.values)return yes;
        const noKeys=budget.keys=new Map();
        const no=run(fall,slots,local);
        if(!no.values)return no;
        budget.keys=parent;
        for(const [id,entry] of yesKeys){
          const other=noKeys.get(id);
          if(!other)continue;
          const prior=entry.prior===other.prior?entry.prior:undefined;
          if(parent)parent.set(id,{...entry,prior});
          else budget.onIndex?.(entry.owner,entry.at,entry.op,entry.key,prior);
        }
        const fixed=yes.arity!==null&&yes.arity===no.arity;
        const values=Array.from({length:Math.min(yes.values.length,no.values.length)},(_,j)=>
          sameFact(yes.values[j],no.values[j])?yes.values[j]:mergePointers(yes.values[j],no.values[j]));
        const label=x=>x.formula??operand(x.values[0]);
        const opLabel={JUMPIFEQ:'==',JUMPIFNOTEQ:'~=',JUMPIFLT:'<',JUMPIFLE:'<='}[cmp];
        const condition=opLabel?rhs&&lhs&&lhs+' '+opLabel+' '+rhs:
          cmp==='JUMPIF'?lhs:cmp==='JUMPIFNOT'&&lhs?'not '+lhs:undefined;
        let formula;
        if(fixed&&values.length===1&&condition&&label(yes)&&label(no)){
          const text='if '+condition+' then ('+label(yes)+') else ('+label(no)+')';
          if(text.length<=320)formula=text;
        }
        return {values,open:!fixed,arity:fixed?values.length:null,formula,
          tables:joinTables(yes.tables,no.tables),branches:1+(yes.branches||0)+(no.branches||0),
          reason:'conditional result'};
      }else if(op==='CLOSURE'){
        const fn={pc,proto:f.id,callee:d,captures:[]};
        while(f.ops[i]?.[4]==='capture'){
          if(--budget.left<0)return {reason:'path budget'};
          const descriptor=f.ops[i++][5]-1,r=descriptor&255;
          if(descriptor>=256&&descriptor<512)return {reason:'mutable capture'};
          const v=descriptor>=512?up[r]:r===a?fn:slots[r];
          if(local.has(v))return {reason:'captured table'};
          fn.captures.push(v);
        }
        slots[a]=fn;
      }else if(op==='NEWTABLE'){
        const t=slots[a]={pc,proto:f.id,typeHint:'table'};
        local.set(t,freshFields());
      }else if(op==='SETLIST'&&local.has(slots[a])){
        const list=tuple(b,c),map=local.get(slots[a]);
        if(!list)return {reason:'open list'};
        if(list.open)storeField(map,undefined);
        for(const [j,v] of list.values.entries())write(map,aux+j,v,pc);
      }else if(/^(GET|SET)TABLE(KS|N)?$/.test(op)){
        const key=knownField(op.endsWith('KS')?k:op.endsWith('N')?c+1:slots[c]?.key??slots[c]);
        const map=local.get(slots[b]);
        if((op==='GETTABLE'||op==='SETTABLE')&&key!==undefined&&budget.onIndex){
          const prior=map?.get(key);
          if(!budget.keys)budget.onIndex(f.id,pc,op,key,prior);
          else budget.keys.set([f.id,pc,typeof key,key].join('/'),{owner:f.id,at:pc,op,key,prior});
        }
        if(op.startsWith('GET')){
          if(!map&&op==='GETTABLE'&&local.has(slots[c]))return {reason:'unknown receiver'};
          const prior=map?.get(key);
          if(prior?.update&&budget.forks===8)budget.onRead?.(prior,f.id,pc);
          access(slots[b],key,pc,'read',map?.get(key));
          slots[a]=key!==undefined&&map?.complete&&!map.has(key)?{literal:null}:map?.get(key)?.value;
        }else{
          access(slots[b],key,pc,'write');
          // Unknown keys invalidate all fields on this receiver. An
          // external write cannot retain private operands unnoticed.
          if(op==='SETTABLE'&&local.has(slots[c]))return {reason:'unknown write'};
          if(map)write(map,key,slots[a],pc);
          else if(local.has(slots[a])||scalarFact(slots[b]))return {reason:'unknown write'};
        }
      }else if(op==='NAMECALL'){
        const receiver=slots[b],method=local.get(receiver)?.get(knownField(k));
        if(method?.value?.callee==null)return {reason:'unknown method'};
        if(method.update&&budget.forks===8)budget.onRead?.(method,f.id,pc);
        slots[a]=method.value;slots[a+1]=receiver;
      }else if(op==='CALL'){
        const target=slots[a],input=tuple(a+1,b);
        if(!input)return {reason:'open arguments'};
        let result;
        if(target?.callee!==undefined){
          result=callValues(peek(target.callee),input.values,target.captures,
            local,peek,input.open,budget,depth+1);
          if(!result.values)return result;
          local=result.tables;
        }else{
          // An opaque call may keep any private object it receives.
          if(local.has(target)||input.values.some(v=>local.has(v)))return {reason:'opaque escape'};
          result={values:[],open:true};
        }
        if(!c)tail={base:a,values:result.values,open:result.open};
        else for(let j=0;j<c-1;j++)slots[a+j]=tupleSlot(result.values,result.open,j);
      }else return {reason:op||'missing instruction'};
    }
    return {reason:'missing return'};
  }
  return run(0,initial.slice(),tables);
}

// Only serialize provenance, never the closure's captured value graph.
function valueOrigin(x){
  if(x?.callee!=null)return {proto:x.proto,pc:x.pc,callee:x.callee};
  if(x?.choices)return {choices:x.choices};
  if(typeof x==='number')return {constant:x};
  if(x?.literal!==undefined)return {constant:x.literal};
  if(x?.bytes!==undefined)return {bytes:x.bytes};
  if(x?.parameter!=null)return {parameter:x.parameter,proto:x.proto};
  if(x?.pc!=null)return {pc:x.pc,proto:x.proto};
  return null;
}

// Canonical byte keys equate different spellings of the same string.
// A numeric key remains distinct from a string containing its digits.
function knownField(key){
  if(Number.isFinite(key))return key;
  if(typeof key?.literal==='boolean')return key.literal;
  if(typeof key==='string'&&key.length<=514)return stringFact(key)?.key;
}

function freshFields(dense=true){
  const fields=new Map();
  fields.complete=dense;
  if(dense)fields.lengthFact=0;
  return fields;
}

// A reverse fill may become dense only on the final iteration. Never
// use the largest index as a length unless every slot is accounted for.
function denseLength(map){
  if(!map||map.lengthFact!==undefined||!map.complete||map.size>2048)return map?.lengthFact;
  let count=0,last=0;
  for(const [key,{value}] of map){
    if(!Number.isInteger(key)||key<1||value?.literal===null)continue;
    if(!scalarFact(value)&&value?.callee===undefined&&!map.children?.has(value))return;
    count++;last=Math.max(last,key);
  }
  if(count===last)return map.lengthFact=count;
}

// The length of a sparse array is not implied by its highest index.
// Updates can destroy density without invalidating other known keys.
function storeField(fields,key,value,pc,proto){
  if(key===undefined){
    fields.clear();fields.lengthFact=undefined;fields.complete=false;
    return;
  }
  const n=fields.lengthFact;
  if(n!==undefined&&Number.isInteger(key)&&key>=1){
    if(value?.literal===null){
      if(key===n)fields.lengthFact--;
      else if(key<n)fields.lengthFact=undefined;
    }else if((!scalarFact(value)&&value?.callee===undefined&&!fields.children?.has(value))||key>n+1)fields.lengthFact=undefined;
    else if(key===n+1)fields.lengthFact++;
  }
  fields.set(key,{value,pc,proto});
}

// A prototype can use one caller's facts only when its closure cannot
// escape. Check the original operand masks before any copy propagation.
// Forward branches in argument preparation must remain inside the region.
function privateCalls(ops,info,cells){
  const result=new Map(),incoming=new Map();
  for(const x of info)if(x.target!=null)
    incoming.set(x.target,(incoming.get(x.target)||0)+1);
  let room=65536;
  for(let i=0;i<ops.length&&room>0;i++){
    const [, , , ,kind,r,,,child]=ops[i];
    if(kind!=='CLOSURE'||r>=190||cells.has(r))continue;
    const mask=1n<<BigInt(r);
    let balance=0,furthest=i;
    for(let j=i+1;j<ops.length&&--room>0;j++){
      const [,,,,op,a,b,c]=ops[j],x=info[j];
      balance-=incoming.get(j)||0;
      if(op==='CALL'&&a===r){
        if(balance||furthest>j||!b)break;
        if(c<2){
          let n=j+1;
          while(ops[n]?.[4]==='CLOSEUPVALS')n++;
          if(c||ops[n]?.[4]!=='RETURN'||ops[n][5]!==r||ops[n][6])break;
        }
        result.set(j,child);
        break;
      }
      if(((x.uses|x.defs)&mask)!==0n||op==='RETURN'||op?.startsWith('FOR')||
         (op==='CALL'||op==='NAMECALL'||op==='GETVARARGS')&&a<=r)break;
      if(x.target!=null){
        if(x.target<=j)break;
        balance++;
        furthest=Math.max(furthest,x.target);
      }
    }
  }
  return result;
}

function argumentType(v,tables){
  if(v?.callee!=null||v?.choices)return 'function';
  if(Number.isFinite(v))return 'number';
  if(v?.bytes!=null)return 'string';
  if(v?.literal!==undefined)return v.literal===null?'nil':'boolean';
  if(tables.has(v))return 'table';
  return v?.typeHint??'unknown';
}

// Intersect loop entry facts with the registers left untouched on every
// back edge. An edge entering the middle can bypass the entry definition.
function loopInvariants(ops,info){
  const ends=new Map(),incoming=new Map(),keep=new Map();
  for(const [i,{target}] of info.entries()){
    if(target==null)continue;
    if(target<=i)ends.set(target,i);
    const span=incoming.get(target);
    if(span)span.last=i;
    else incoming.set(target,{first:i,last:i});
  }
  let room=ops.length*8;
  for(const [start,end] of ends){
    if((room-=end-start+1)<0)break;
    let mask=(1n<<190n)-1n,tableMask=mask;
    for(let i=start;i<=end&&tableMask;i++){
      const entry=incoming.get(i);
      if(i!==start&&entry&&(entry.first<start||entry.last>end)){mask=tableMask=0n;break;}
      const [,,,,op,a]=ops[i];
      const retain=/^(CALL|GETVARARGS|NAMECALL|FOR)/.test(op)?(1n<<BigInt(a))-1n:~info[i].defs;
      mask&=retain;
      // A fresh allocation changes identity but preserves the type
      // when every possible assignment constructs another table.
      if(op!=='NEWTABLE'&&op!=='DUPTABLE')tableMask&=retain;
    }
    keep.set(start,{mask,tableMask});
  }
  return keep;
}

const mathSymbol={ADD:'+',SUB:'-',MUL:'*',DIV:'/',IDIV:'//',MOD:'%',POW:'^'};

// A bounded expression explains the key or operand without claiming a
// concrete value. In particular an opaque operand can have metamethods.
function calculation(op,l,r,proto,pc){
  const unary=op==='MINUS'||op==='LENGTH';
  const describe=v=>Number.isFinite(v)?String(v):v?.expression??
    (v?.parameter!=null?'arg'+(v.parameter+1):v?.pc!=null?'ƒ'+v.proto+'@'+v.pc:null);
  const a=describe(l),b=describe(r);
  const value={proto,pc};
  const number=x=>Number.isFinite(x)||x?.typeHint==='number';
  if(op==='LENGTH'?l?.bytes!=null||l?.typeHint==='string':number(l)&&(unary||number(r)))
    value.typeHint='number';
  if(a&&(unary||b)){
    const expr=unary?(op==='MINUS'?'-':'#')+a:'('+a+' '+mathSymbol[op]+' '+b+')';
    if(expr.length<=120)value.expression=expr;
  }
  return value;
}

// A value survives a join only if all arriving versions agree.
function programVersions(ops,info,cells,params,stats,flow){
  const pending=new Map(),headers=new Set(),pure=new Set();
  const invariants=loopInvariants(ops,info);
  const immediate=new Map();
  let assignedUpvalue;
  const loopStates=new Map(),edges=new Map();
  let tables=new Map(),tail,tableRoom=65536;
  const incomingTables=new Map();
  // References inside private tables do not themselves escape. On a
  // real escape, forget the whole reachable graph, including cycles.
  // Retain edges after overwrites to err on the side of invalidation.
  function escape(root){
    if(!tables.has(root))return;
    const work=[root];
    while(work.length){
      const item=work.pop(),map=tables.get(item);
      if(!map)continue;
      tables.delete(item);
      if(map.children)for(const child of map.children)work.push(child);
    }
  }
  function retain(map,value){
    if(!tables.has(value))return;
    if(!map)escape(value);
    else (map.children??=new Set()).add(value);
  }
  // For receivers of unknown provenance, retain a last *candidate*
  // write for inspection only. This map never feeds register facts.
  let hints=new WeakMap();
  const width=190;
  let state=new Map(),budget=800000;
  const positions={MOVE:[6],MINUS:[6],NOT:[6],LENGTH:[6],
    ADD:[6,7],SUB:[6,7],MUL:[6,7],DIV:[6,7],MOD:[6,7],IDIV:[6,7],POW:[6,7],
    GETTABLE:[6,7],GETTABLEKS:[6],GETTABLEN:[6]};
  const unknown=()=>({}),valid=r=>Number.isInteger(r)&&r>=0&&r<width&&!cells.has(r);
  const exclusive=privateCalls(ops,info,cells);
  const context=flow.contexts.get(flow.proto);
  for(let r=0;r<params;r++)if(valid(r)){
    const v=context?.args[r],param={parameter:r,proto:flow.proto};
    if(v?.callee!=null){
      param.callee=v.callee;
      param.captures=v.captures;
      param.binding={proto:context.proto,pc:context.pc,callee:flow.proto,arg:r};
    }
    if(context)param.typeHint=context.types[r];
    state.set(r,scalarFact(v)?v:param);
  }
  for(const [i,x] of info.entries()){
    if(x.target!=null)edges.set(x.target,(edges.get(x.target)||0)+1);
    if(x.target<=i)headers.add(x.target);
    // The fallthrough of FORNLOOP is an exit, merged with the
    // zero-iteration edge from FORNPREP, not a new loop header.
    if(ops[i][4]?.startsWith('FOR')&&ops[i][4]!=='FORNLOOP')headers.add(i+1);
  }
  const merge=(left,right)=>{
    if(!left)return right;
    if(!right)return left;
    for(const [r,v] of left){
      if(!right.has(r))left.delete(r);
      else if(!sameFact(v,right.get(r))){
        const other=right.get(r),type=argumentType(v,tables);
        const shared=type!=='unknown'&&type===argumentType(other,tables);
        left.set(r,mergePointers(v,other)??(shared?{typeHint:type}:unknown()));
        stats.joins++;
      }
    }
    return left;
  };
  for(const [i,x] of info.entries()){
    const [pc,,,,op,a,b,c,d,aux,k]=ops[i];
    const boundary=pending.has(i)||headers.has(i);
    if(boundary||!/^(MOVE|LOADK|LOADN|LOADNIL|LOADB|GETUPVAL|NOP)$/.test(op))assignedUpvalue=undefined;
    if(boundary){
      const from=incomingTables.get(i);
      tables=headers.has(i)||!from?new Map():state?joinTables(tables,from):from;
      incomingTables.delete(i);
      tail=undefined;
      hints=new WeakMap();
    }
    state=merge(state,pending.get(i));
    pending.delete(i);
    if(headers.has(i)){
      const entry=invariants.get(i);
      if(!entry||!state)state=new Map();
      else{
        for(const [r,v] of state){
          const bit=1n<<BigInt(r);
          if(!(entry.mask&bit)){
            if(entry.tableMask&bit&&argumentType(v,tables)==='table')state.set(r,{typeHint:'table'});
            else state.delete(r);
          }
          else if(!scalarFact(v)){
            // Preserve types and provenance, never mutable fields,
            // closure captures or alias identities across iterations.
            state.set(r,{typeHint:argumentType(v,tables),proto:v?.proto,pc:v?.pc,parameter:v?.parameter});
          }
        }
        const prep=ops[i-1];
        if(prep?.[4]==='FORNPREP'&&valid(prep[5]+2)&&edges.get(i)===1&&
           ops[info[i-1].target-1]?.[4]==='FORNLOOP'&&ops[info[i-1].target-1][5]===prep[5]&&info[info[i-1].target-1].target===i)
          state.set(prep[5]+2,{typeHint:'number',proto:flow.proto,pc:prep[0]});
      }
    }
    if(loopStates.has(i)){
      const after=loopStates.get(i);
      tables=after.tables;
      for(const [r,v] of after.values.entries()){
        if(tables.has(v)||scalarFact(v))state.set(r,v);
      }
      loopStates.delete(i);
    }
    if(!state)continue;
    if(--budget<0){stats.bounded++;break;}
    const input=state.get(b),previous=tail;
    tail=undefined;
    // A straight-line numeric body has one entry and one exit. Replay
    // on private copies and publish only after all iterations finish.
    if(op==='FORNPREP'&&a>0&&a+2<width&&!cells.size&&
       edges.get(x.target)===1&&x.target>i+1&&x.target-i<=128&&budget>2048){
      const end=x.target,body=ops.slice(i,end),last=body.at(-1);
      if(last[4]==='FORNLOOP'&&last[5]===a&&info[end-1].target===i+1&&
         !edges.has(end-1)&&body.slice(1,-1).every((y,j)=>
           (j===0?edges.get(i+1)===1:!edges.has(i+j+1))&&
           /^(MOVE|LOADN|LOADK|LOADNIL|GETUPVAL|NEWTABLE|SETLIST|GETTABLE(KS|N)?|SETTABLE(KS|N)?|ADD|SUB|MUL|DIV|IDIV|MOD|POW|MINUS|NOT|LENGTH|CONCAT)$/.test(y[4]))){
        const args=Array.from({length:a+3},(_,r)=>state.get(r));
        const snapshot=copyTables(tables,args);
        if(snapshot&&args.slice(a).every(Number.isSafeInteger)){
          body.push([last[1],last[1]+1,0,0,'RETURN',0,a+1]);
          const keys=new Map();
          const work={left:2048,forks:8,onIndex:(_,at,op,key)=>{
            if(!keys.has(at))keys.set(at,new Set());
            keys.get(at).add(key);
          }};
          const result=callValues({id:flow.proto,params:a+3,ops:body},args,flow.up,snapshot,flow.peek,false,work);
          budget-=2048-work.left;
          if(result.tables){
            loopStates.set(end,result);
            for(const [at,values] of keys){
              stats.loopKeys+=values.size;
              if(flow.loopKeys.length<128)flow.loopKeys.push({proto:flow.proto,pc:at,
                count:values.size,keys:[...values].slice(0,16)});
            }
            stats.loopBlocks++;
          }
        }
      }
    }
    let value={pc:ops[i][0],proto:flow.proto},outputs=[],method,updates;
    if(op==='RETURN'){
      const exit=flow.returns.find(entry=>entry.pc===pc);
      if(exit){
        if(b)exit.sources=Array.from({length:Math.min(16,b-1)},(_,j)=>valueOrigin(state.get(a+j)));
        else{
          const prev=ops[i-1];
          if(prev?.[4]==='CALL'&&!prev[7]&&prev[5]>=a){
            exit.sources=Array.from({length:Math.min(16,prev[5]-a)},(_,j)=>valueOrigin(state.get(a+j)));
            exit.forwarded=prev[0];
          }
        }
      }
    }
    if(op==='NEWTABLE'||op==='DUPTABLE'){
      value.typeHint='table';
      tables.set(value,freshFields(op==='NEWTABLE'));
    }
    else if(op==='SETLIST'){
      const fields=tables.get(state.get(a));
      const pack=!c&&previous?.base>=b?previous:null;
      if(!c&&!pack)tables.clear();
      else{
        const count=c?c-1:pack.base-b+pack.values.length;
        if(pack?.open&&fields)storeField(fields,undefined);
        for(let j=0;j<count;j++){
          const v=pack&&b+j>=pack.base?pack.values[b+j-pack.base]:state.get(b+j);
          retain(fields,v);
          if(fields)storeField(fields,aux+j,v,pc);
        }
      }
    }else if(/^(GET|SET)TABLE(KS|N)?$/.test(op)){
      const fields=tables.get(input);
      let keyValue=state.get(c);
      // A captured register may change at a call or a join. A literal
      // written by the immediately preceding instruction is still valid.
      if(keyValue===undefined&&!boundary&&cells.has(c)&&i>0){
        const prev=ops[i-1];
        if(prev[5]===c&&prev[1]===pc){
          if(prev[4]==='LOADN')keyValue=prev[8];
          if(prev[4]==='LOADK')keyValue=Number.isFinite(prev[10])?prev[10]:stringFact(prev[10]);
          if(prev[4]==='LOADB'&&!prev[7])keyValue={literal:!!prev[6]};
        }
      }
      const key=knownField(op.endsWith('KS')?k:op.endsWith('N')?c+1:keyValue?.key??keyValue);
      if(op==='GETTABLE'||op==='SETTABLE'){
        stats.dynamicIndices++;
        if(key!==undefined){
          stats.knownIndices++;
          if(op==='GETTABLE'&&fields?.has(key))stats.indexReads++;
        }else if(keyValue?.expression){
          stats.indexExpressions++;
          if(flow.keyExpressions.length<128)
            flow.keyExpressions.push({proto:flow.proto,pc,op,expression:keyValue.expression});
        }
      }
      if(input&&typeof input==='object'){
        if(op.startsWith('SET')){
          if(key===undefined)hints.delete(input);
          else{
            if(!hints.has(input))hints.set(input,new Map());
            hints.get(input).set(key,{pc,value:state.get(a)});
          }
        }else if(!fields?.has(key)&&hints.get(input)?.has(key)){
          const prior=hints.get(input).get(key);
          stats.possibleFields++;
          if(flow.hints.length<128)flow.hints.push({proto:flow.proto,write:prior.pc,read:pc,
            receiver:valueOrigin(input),key,source:valueOrigin(prior.value)});
        }
      }
      if(op.startsWith('SET')){
        retain(fields,state.get(a));
        if(op==='SETTABLE')retain(fields,keyValue);
        if(fields)storeField(fields,key,state.get(a),pc);
      }else if(fields?.has(key)){
        const prior=fields.get(key);
        if(prior.update)flow.refs.read(prior,flow.proto,pc);
        stats.fieldReads++;
        if(prior.proto!==undefined&&prior.proto!==flow.proto)stats.crossReads++;
        if(flow.fields.length<256)flow.fields.push({proto:flow.proto,table:input.pc,
          write:prior.pc,writer:prior.proto,read:pc,key,source:valueOrigin(prior.value)});
        if(prior.value!==undefined)value=prior.value;
      }else if(fields?.complete&&key!==undefined)value.literal=null;
      else if(!fields&&op==='GETTABLE')escape(keyValue);
    }else if(op==='SETGLOBAL'||op==='SETUPVAL'){
      const v=state.get(a);
      if(op==='SETUPVAL'&&(v?.callee!=null||scalarFact(v)))assignedUpvalue={index:b,value:v};
      escape(v);
    }
    else if(op==='NAMECALL'){
      const entry=tables.get(input)?.get(knownField(k));
      if(entry?.value?.callee!=null&&valid(a)&&valid(a+1)){
        method=entry.value;
        if(entry.update)flow.refs.read(entry,flow.proto,pc);
      }else escape(input);
    }
    else if(op==='capture'&&a<=512&&!immediate.has(i))escape(state.get((a-1)&255));
    else if(!/^(LOADN|LOADNIL|LOADK|LOADB|MOVE|NOP|NOT|GETUPVAL|GETGLOBAL|CALL|CLOSURE|capture|GETVARARGS|LENGTH)$/.test(op)){
      // A metamethod may retain either operand, but cannot inspect
      // unrelated tables that have never escaped this activation.
      if(op?.startsWith('FOR')||op==='JUMPBACK'||op==='CLOSEUPVALS')tables.clear();
      else for(const r of x.reads)escape(state.get(r));
    }
    if(op==='CLOSURE'){
      value.callee=d;
      const up=value.captures=[];
      let j=i+1;
      for(;ops[j]?.[4]==='capture';j++){
        const v=ops[j][5]-1,r=v&255;
        // By-reference captures can change between any two invocations.
        up.push(v>=512?flow.up[r]:v<256?r===a?value:state.get(r):undefined);
      }
      // A closure consumed immediately by CALL has no intervening user
      // code that can retain its captured tables. Include those roots
      // in the transaction and invalidate them if evaluation fails.
      if(valid(a)&&ops[j]?.[4]==='CALL'&&ops[j][5]===a&&!edges.has(j)&&
          up.some(v=>tables.has(v))){
        for(let n=i+1;n<j;n++)if(ops[n][5]<=256)immediate.set(n,up);
        immediate.set(j,up);
      }
      flow.children.set(d,up);
    }
    if(op==='GETUPVAL'&&flow.up[b]!==undefined)value=flow.up[b];
    if(op==='GETUPVAL'&&assignedUpvalue?.index===b)value=assignedUpvalue.value;
    const target=state.get(a);
    if(op==='GETVARARGS'&&!b)tail={base:a,pc,values:[],open:true};
    if(op==='CALL'){
      const producer=!b&&previous?.base>a?previous:null;
      const fixed=b?b-1:producer?producer.base-a-1:0;
      const actual=Array.from({length:fixed},(_,j)=>state.get(a+1+j));
      const truncated=producer&&fixed+producer.values.length>256;
      const open=!b&&(!producer||producer.open||truncated);
      if(truncated)for(const v of producer.values.slice(256-fixed))escape(v);
      if(producer)actual.push(...producer.values.slice(0,256-fixed));
      flow.refs.call(flow.proto,pc,target,actual,ops[i][2]);
      if(!c)tail={base:a,pc,values:[],open:true};
      let committed=false;
      if(target?.callee!==undefined){
        const callee=target.callee;
        stats.calls++;
        if(!b){
          stats.openSites++;
          if(producer)stats.openLinked++;
          if(!open)stats.openClosed++;
          stats.prefixArgs+=fixed;
        }
        const seen=!b&&flow.observed?.get(flow.proto+'/'+pc+'/'+callee);
        const observed=seen?[...seen].filter(n=>n>=fixed).sort((a,b)=>a-b):[];
        if(observed.length){
          stats.openObserved++;
          if(open)stats.openObservedOnly++;
        }
        // A captured slot is still known just after a literal assignment
        // on the only incoming edge.
        const prev=ops[i-1],last=actual.length-1;
        if(b&&!boundary&&prev&&last>=0&&actual[last]===undefined&&prev[5]===a+1+last&&
           prev[1]===pc&&prev[4]==='LOADK'){
          actual[last]=Number.isFinite(prev[10])?prev[10]:stringFact(prev[10]);
        }
        const types=actual.map(v=>argumentType(v,tables));
        stats.typedArgs+=types.filter(t=>t!=='unknown').length;
        stats.argSlots+=types.length;
        if(exclusive.get(i)===callee&&!open){
          const args=Array.from({length:flow.peek(callee).params},(_,n)=>tupleSlot(actual,false,n));
          flow.contexts.set(callee,{proto:flow.proto,pc,args,types:args.map(v=>argumentType(v,tables))});
          stats.privateCalls++;
        }
        const roots=immediate.has(i)?actual.concat(immediate.get(i)):actual;
        const local=copyTables(tables,roots),accesses=new Map();
        const work={left:2048,forks:8,accesses,exits:[],
          onIndex:(owner,at,op,key,prior)=>flow.refs.index(flow.proto,pc,owner,at,op,key,prior),
          onRead:(entry,reader,at)=>flow.refs.read(entry,reader,at,{proto:flow.proto,pc})};
        const result=!b&&!producer?{reason:'open arguments'}:!local?{reason:'table budget'}:
          callValues(flow.peek(callee),actual,target.captures,local,flow.peek,open,work);
        const effects=[...accesses.values()];
        stats.loopExits+=work.exits.length;
        for(const exit of work.exits)stats.loopFields+=exit.known;
        stats.argumentReads+=effects.filter(x=>x.write!=null).length;
        stats.inspectedTables+=Number(!!effects.length);
        outputs=result.values??[];
        // A fixed-result CALL fills only the missing suffix with nil.
        // Never pad a tuple whose arity is unknown or branch-dependent.
        if(c>1&&result.arity!=null&&outputs.length<c-1){
          outputs=Array.from({length:c-1},(_,j)=>tupleSlot(outputs,false,j));
        }
        if(result.tables){
          committed=true;
          if(actual.some(v=>tables.has(v)))stats.tableCalls++;
          // Publish only reachable objects. Newly allocated temporaries
          // that did not leave the callee are not caller state.
          const live=copyTables(result.tables,[...roots,...outputs]);
          if(live)for(const [t,m] of live){
            const prior=tables.get(t);
            if(prior)for(const [key,x] of m)if(x.proto!=null&&prior.get(key)!==x){
              stats.updatedFields++;
              const update=flow.refs.write(flow.proto,pc,x,key);
              m.set(key,{...x,update});
              (updates??=[]).push({t,update});
            }
            tables.set(t,m);
          }
          else committed=false;
          if(!c)tail={base:a,pc,values:outputs,open:result.open};
          if(result.branches)stats.mergedCalls++;
          if(result.formula)stats.conditionalCalls++;
          if(work.finished||work.backEdges)stats.loopCalls++;
        }else if(!c){
          // A constant result count can be known independently of values.
          const body=flow.peek(callee).ops;
          if(body.length<=512){
            const exits=body.filter(x=>x[4]==='RETURN');
            const count=exits[0]?.[6];
            if(count&&exits.every(x=>x[6]===count))
              tail={base:a,pc,values:Array(count-1).fill(undefined),open:false};
            else if(exits.length&&exits.every(x=>x[6]))
              tail.counts=[...new Set(exits.map(x=>x[6]-1))].sort((a,b)=>a-b);
          }
        }
        const requested=c?c-1:result.arity;
        const wanted=outputs.slice(0,requested??outputs.length);
        const exact=wanted.filter(scalarFact).length;
        const resolved=exact>0&&exact===requested;
        if(ops[i][2]===1&&flow.visitedCalls.length<8192)
          flow.visitedCalls.push({proto:flow.proto,pc,callee,resolved,discarded:c===1});
        const tableSlots=[];
        for(const [j,v] of wanted.entries())if(result.tables?.has(v)){
          stats.tableResults++;
          tableSlots.push(j+1);
        }
        const reason=c===1?'discarded':result.reason??'incomplete tuple';
        stats.returnValues+=exact;
        if(resolved){
          stats.resolvedCalls++;
          if(ops[i][2]>0)stats.coveredCalls++;
        }else stats.blockers[reason]=(stats.blockers[reason]||0)+1;
        const summary=flow.summaries.get(callee)??{callee,calls:0,resolved:0,values:0,types:[]};
        for(let n=0;n<Math.min(32,types.length);n++){
          const known=summary.types[n]??=[];
          if(!known.includes(types[n]))known.push(types[n]);
        }
        summary.calls++;summary.resolved+=Number(resolved);summary.values+=exact;
        flow.summaries.set(callee,summary);
        const counts=producer?.counts?.map(n=>n+fixed);
        if(counts)stats.openAlternatives++;
        if(flow.calls.length<512){
          flow.calls.push({proto:flow.proto,pc,callee,args:actual.slice(0,32).map(valueOrigin),types:types.slice(0,32),
            counts,observed,loops:work.exits,
            open,producer:producer?.pc,prefix:fixed,more:actual.length>32,results:c?c-1:null,tableSlots,effects,
            values:outputs.slice(0,16).map(valueOrigin),formula:result.formula,
            resolved,covered:ops[i][2]>0,reason:resolved?null:reason});
        }
      }
      if(!committed){
        if(immediate.has(i))for(const v of immediate.get(i))escape(v);
        if(!b&&!producer)tables.clear();
        else for(const v of actual)escape(v);
      }
      escape(target);
      for(let j=0;j<outputs.length;j++)if(cells.has(a+j))escape(outputs[j]);
    }
    if(op==='LOADN'&&Number.isSafeInteger(d))value=d;
    if(op==='LOADK'&&Number.isFinite(k))value=k;
    else if(op==='LOADK'&&typeof k==='string')Object.assign(value,stringFact(k));
    if(op==='LOADB'||op==='LOADNIL')value.literal=op==='LOADB'?!!b:null;
    if(op==='MOVE'&&input!==undefined)value=input;
    if(op==='CONCAT')Object.assign(value,joinedKey(b,c,r=>state.get(r)));
    if(op==='NOT'){
      const flag=testFact('JUMPIFNOT',input);
      if(flag===undefined)value.typeHint='boolean';
      else value.literal=flag;
    }
    if(op==='LENGTH')value=input?.bytes??denseLength(tables.get(input))??calculation(op,input,undefined,flow.proto,pc);
    if(op==='MINUS'||Object.hasOwn(mathSymbol,op))
      value=numericFact(op,input,state.get(c))??calculation(op,input,state.get(c),flow.proto,pc);
    if(x.defs&&cells.has(a))escape(value);
    if(valid(a)&&Object.hasOwn(positions,op)){
      const result=exactInteger(op,input,state.get(c));
      if(Number.isSafeInteger(result)&&!Object.is(result,-0)){
        ops[i]=ops[i].slice();
        ops[i][4]='LOADK';ops[i][10]=value=result;
        x.reads=[];x.uses=0n;
        stats.constants++;
      }else{
        // A copy is interchangeable only while both slots still carry
        // the same version. Never rewrite a fixed argument/result tuple.
        for(const [j,pos] of positions[op].entries()){
          const r=ops[i][pos],v=state.get(r);
          if(v===undefined||typeof v==='number'||!valid(r)||r===0)continue;
          for(let s=0;s<r;s++){
            if(--budget<0)break;
            if(!Object.is(v,state.get(s)))continue;
            ops[i]=ops[i].slice();ops[i][pos]=x.reads[j]=s;
            x.uses=x.reads.reduce((bits,t)=>bits|1n<<BigInt(t),0n);
            stats.copies++;break;
          }
        }
      }
    }
    if(valid(a)&&(typeof value==='number'&&['LOADN','LOADK'].includes(ops[i][4])||
       op==='MOVE'&&input!==undefined))pure.add(i);
    if(op==='CALL'||op==='NAMECALL'||op==='GETVARARGS'){
      for(const r of state.keys())if(r>=a)state.delete(r);
    }
    if(op?.startsWith('FOR'))for(const r of state.keys())if(r>=a)state.delete(r);
    if(method){state.set(a,method);state.set(a+1,input);}
    if(x.defs&&valid(a))state.set(a,value);
    for(let j=0;j<outputs.length&&j<c-1;j++)
      if(valid(a+j)&&outputs[j]!==undefined)state.set(a+j,outputs[j]);
    if(updates){
      const roots=[...state.values(),...(tail?.values??[])];
      const reachable=copyTables(tables,roots);
      if(reachable)for(const {t,update} of updates)update.retained=reachable.has(t);
      // A tail return can forward the table itself without reading any
      // field. CLOSEUPVALS closes bindings but preserves the open tuple.
      let j=i+1;
      while(ops[j]?.[4]==='CLOSEUPVALS')j++;
      const exit=ops[j];
      if(exit?.[4]==='RETURN'){
        const base=exit[5],count=exit[6];
        const values=count?Array.from({length:count-1},(_,n)=>state.get(base+n)):
          tail&&tail.base>=base?Array.from({length:tail.base-base},(_,n)=>state.get(base+n)).concat(tail.values):[];
        for(const {t,update} of updates){
          const slot=values.indexOf(t);
          if(slot<0)continue;
          update.forwarded={pc:exit[0],slot:slot+1};
          stats.returnedUpdates++;
        }
      }
    }
    if(x.target>i){
      budget-=state.size;
      pending.set(x.target,merge(pending.get(x.target),new Map(state)));
      const snapshot=tables.size&&tableRoom>0?copyTables(tables):null;
      if(snapshot)for(const map of snapshot.values())tableRoom-=1+map.size+(map.children?.size||0);
      const old=incomingTables.get(x.target);
      incomingTables.set(x.target,!snapshot?new Map():old?joinTables(old,snapshot):snapshot);
    }
    if(x.stop)state=null;
  }
  return pure;
}

// A private string table factory can be removed only if every use of its
// result is accounted for. Interpret a small, closed subset of the IR. No
// guest code, globals, host libraries or sampled values enter this pass.
function privateStringTable(ops,info,cells,flow){
  if(flow.optimized||!flow.strings||flow.strings.room<=0||ops.length>4096)return false;
  const i=ops.findIndex(x=>x[4]==='CLOSURE');
  if(i<0)return false;
  const [,,,,,temp,,,factory]=ops[i],init=ops[i+1],bind=ops[i+2];
  if(init?.[4]!=='CALL'||init[5]!==temp||init[6]!==1||init[7]!==2||
     bind?.[4]!=='MOVE'||bind[6]!==temp||cells.has(temp)||cells.has(bind[5])||
     temp<=bind[5]||temp>=190)return false;
  const slot=bind[5],mask=1n<<BigInt(slot),entries=new Set(),uses=[];
  // The factory must dominate all calls. A branch may enter at the MOVE
  // that begins a lookup, never midway through argument preparation.
  if(ops.slice(0,i).some(x=>x[4]&&x[4]!=='LOADNIL'))return false;
  for(const x of info)if(x.target!=null){
    if(x.target<=i+2)return false;
    entries.add(x.target);
  }
  let overwritten=false;
  for(let j=i+3;j<ops.length;j++){
    const [,,,,op,a,b]=ops[j],x=info[j];
    if(!overwritten){
      if(x.target!=null||x.uses&(1n<<BigInt(temp)))return false;
      overwritten=!!(x.defs&(1n<<BigInt(temp)));
    }
    if(x.defs&mask||op?.startsWith('FOR')||op==='NAMECALL'&&a<=slot||
       (op==='CALL'||op==='GETVARARGS')&&a<=slot)return false;
    if(!(x.uses&mask))continue;
    const key=ops[j+1],call=ops[j+2],next=ops[j+3];
    if(op!=='MOVE'||b!==slot||a<=slot||cells.has(a)||cells.has(a+1)||
       entries.has(j+1)||entries.has(j+2)||key?.[5]!==a+1||
       !['LOADK','LOADN'].includes(key[4])||call?.[4]!=='CALL'||call[5]!==a||call[6]!==2||
       !(call[7]===2||call[7]===0&&next?.[4]==='CALL'&&!next[6]&&next[5]<a&&!entries.has(j+3)))return false;
    const arg=key[4]==='LOADN'?key[8]:key[10];
    if(!Number.isSafeInteger(arg)||Math.abs(arg)>0x7fffffff||uses.length>=256)return false;
    uses.push({j,arg});
  }
  if(!uses.length)return false;
  const leaf=decodePrivateStrings(flow.peek(factory),uses,flow);
  if(leaf===undefined)return false;
  // Commit only after every lookup succeeds. Retain the argument load for
  // the ordinary liveness pass. Open calls now forward exactly one string.
  const drop=j=>{ops[j]=[...ops[j].slice(0,4),'NOP'];};
  for(const {j,value} of uses){
    const call=ops[j+2],next=ops[j+3];
    if(!call[7]){
      ops[j+3]=next.slice();
      ops[j+3][6]=call[5]-next[5]+1;
    }
    drop(j);
    ops[j+2]=[...call.slice(0,4),'LOADK',call[5],0,0,0,0,value];
  }
  drop(i);drop(i+1);drop(i+2);
  flow.strings.elided.add(factory);
  flow.strings.elided.add(leaf);
  return uses.length;
}

function decodePrivateStrings(f,uses,flow){
  if(f.params||f.vararg||f.up.length||f.ops.length>4096)return;
  const regs=[],up=[];
  const number=x=>Number.isSafeInteger(x)&&Math.abs(x)<=0x7fffffff;
  const constant=x=>x[4]==='LOADN'?x[8]:number(x[10])?x[10]:
    typeof x[10]==='string'&&/^"[\x20-\x21\x23-\x5b\x5d-\x7e]{0,128}"$/.test(x[10])?x[10].slice(1,-1):undefined;
  let t=0;
  for(;t<f.ops.length;t++){
    const x=f.ops[t],[,,,,op,a,b,c,,offset]=x;
    if(op==='CLOSURE')break;
    if(op==='NEWTABLE')regs[a]=new Map();
    else if(op==='LOADK'||op==='LOADN'){
      regs[a]=constant(x);
      if(regs[a]===undefined)return;
    }else if(op==='SETLIST'&&regs[a] instanceof Map&&c>1&&offset>=1){
      for(let k=0;k<c-1;k++){
        const v=regs[b+k];
        if(!number(v)&&typeof v!=='string')return;
        regs[a].set(offset+k,v);
      }
    }else return;
  }
  const closure=f.ops[t++],exit=f.ops.at(-1);
  if(!closure||exit[4]!=='RETURN'||exit[5]!==closure[5]||exit[6]!==2)return;
  for(;t<f.ops.length-1;t++){
    const x=f.ops[t],r=x[5]-1;
    if(x[4]!=='capture'||r<0||r>=256||r===closure[5]||regs[r]===undefined)return;
    up.push(regs[r]);
  }
  const leaf=closure[8],fn=flow.peek(leaf),body=fn.ops;
  if(fn.params!==1||fn.vararg||fn.up.length!==up.length||body.length<9||body.length>512)return;
  // The only write must memoize exactly the returned string under the
  // original argument. The cache cannot be aliased by another capture.
  const [get,read,nil,test,hit]=body,[dest,store,ret]=body.slice(-3);
  const memo=up[get[6]];
  if(get[4]!=='GETUPVAL'||!(memo instanceof Map)||memo.size||up.filter(v=>v===memo).length!==1||
     read[4]!=='GETTABLE'||read[6]!==get[5]||read[7]!==0||nil[4]!=='LOADNIL'||nil[5]===read[5]||
     test[4]!=='JUMPIFEQ'||test[5]!==read[5]||test[9]!==nil[5]||test[0]+1+test[8]!==body[5][0]||
     hit[4]!=='RETURN'||hit[5]!==read[5]||hit[6]!==2||dest[4]!=='GETUPVAL'||dest[6]!==get[6]||
     store[4]!=='SETTABLE'||store[6]!==dest[5]||store[7]!==0||store[5]===dest[5]||
     ret[4]!=='RETURN'||ret[5]!==store[5]||ret[6]!==2||[get,read,nil,dest].some(x=>!x[5]))return;
  const pc=new Map(body.map((x,j)=>[x[0],j]));
  function decode(arg){
    const r=[arg];
    r[get[5]]=memo;r[read[5]]=null;r[nil[5]]=null;
    let j=5;
    while(j!==body.length-3){
      if(--flow.strings.room<0||!(j>=5&&j<body.length-3))return;
      const x=body[j++],[p,,,,op,a,b,c,d,aux]=x;
      if(op==='JUMPBACK'||op==='JUMP'||op==='JUMPIF'||op==='JUMPIFNOTLT'){
        if(op==='JUMPIF'&&r[a]===undefined)return;
        if(op==='JUMPIFNOTLT'&&(!number(r[a])||!number(r[aux])))return;
        if(op==='JUMPIF'?r[a]!==null:op==='JUMPIFNOTLT'?r[a]>=r[aux]:true)j=pc.get(p+1+d);
        continue;
      }
      if(!a)return;
      if(op==='GETUPVAL'&&up[b]!==memo)r[a]=up[b];
      else if(op==='MOVE')r[a]=r[b];
      else if(op==='LOADK'||op==='LOADN')r[a]=constant(x);
      else if(op==='GETTABLE'&&r[b] instanceof Map&&r[b]!==memo&&number(r[c]))r[a]=r[b].get(r[c]);
      else if(op==='CONCAT'&&c===b+1&&typeof r[b]==='string'&&typeof r[c]==='string'){
        if(r[b].length+r[c].length>256)return;
        r[a]=r[b]+r[c];
      }else{
        const l=r[b],v=r[c];
        if(!number(l)||!number(v))return;
        if(op==='ADD')r[a]=l+v;
        else if(op==='SUB')r[a]=l-v;
        else if(op==='MUL')r[a]=l*v;
        else if(op==='DIV'&&v!==0)r[a]=l/v;
        else if(op==='MOD'&&v>0)r[a]=((l%v)+v)%v;
        else return;
        if(!number(r[a]))return;
      }
      if(r[a]===undefined)return;
    }
    if(typeof r[ret[5]]==='string')return '"'+r[ret[5]]+'"';
  }
  for(const use of uses){
    use.value=decode(use.arg);
    if(use.value===undefined)return;
  }
  return leaf;
}

function programExpressions(ops,byPC,cells,lastCopies,templates,identifier,returnCopies,params,stats,flow){
  const n=ops.length,all=(1n<<256n)-1n;
  const span=(a,len)=>((1n<<BigInt(len))-1n)<<BigInt(a);
  const mask=r=>r>=0&&r<256?1n<<BigInt(r):all;
  const range=(a,len)=>Array.from({length:len},(_,i)=>a+i);
  // For a trailing call or varargs, only the fixed prefix is read
  // from the old register file. The producer supplies the rest.
  function prefix(i,start){
    let j=i-1;
    if(ops[j]?.[4]==='CLOSEUPVALS'||ops[j]?.[4]==='NAMECALL')j--;
    const prev=ops[j];
    if(prev&&(prev[4]==='CALL'&&!prev[7]||prev[4]==='GETVARARGS'&&!prev[6])&&prev[5]>=start)
      return span(start,prev[5]-start);
    return all;
  }
  const starts=new Set(),info=ops.map(([pc,,,,op,a,b,c,d,aux,k],i)=>{
    let reads=[],uses=0n,defs=0n,target,stop=false,candidate=false;
    if(/^(LOADNIL|LOADB|LOADK|LOADN|GETGLOBAL|GETUPVAL|MOVE|GETTABLE|GETTABLEKS|GETTABLEN|MINUS|NOT|LENGTH|ADD|SUB|DIV|IDIV|MUL|MOD|POW|CONCAT)$/.test(op)){
      defs=mask(a);
      candidate=!cells.has(a)&&!(op==='LOADB'&&c)&&!(typeof k==='string'&&k.length>96);
      if(/^(MOVE|GETTABLEKS|GETTABLEN|MINUS|NOT|LENGTH)$/.test(op))reads=[b];
      else if(/^(GETTABLE|ADD|SUB|DIV|IDIV|MUL|MOD|POW)$/.test(op))reads=[b,c];
      else if(op==='CONCAT'&&c>=b)reads=range(b,c-b+1);
    }else if(op==='GETIMPORT'){
      defs=mask(a);
      candidate=!cells.has(a);
    }else if(/^(ADD|SUB|MUL|DIV|IDIV|MOD|POW|SUBR|DIVR)K$/.test(op)){
      defs=mask(a);
      reads=[op.endsWith('RK')?c:b];
      candidate=!cells.has(a);
    }else if(op==='GETVARARGS')defs=b?span(a,b-1):0n;
    else if(op==='CLOSURE'||op==='DUPTABLE'||op==='NEWTABLE')defs=mask(a);
    else if(op==='capture'&&a<=512)uses=mask((a-1)&255);
    else if(op==='SETGLOBAL'||op==='SETUPVAL')reads=[a];
    else if(op==='SETTABLE'||op==='SETTABLEKS'||op==='SETTABLEN'){
      // A table store evaluates its address separately from its value.
      uses=mask(b)|mask(a)|(op==='SETTABLE'?mask(c):0n);
      if(a!==b&&(op!=='SETTABLE'||a!==c)&&!cells.has(b)&&!(op==='SETTABLE'&&cells.has(c)))reads=[a];
    }else if(op==='SETLIST')uses=mask(a)|(c?span(b,c-1):prefix(i,b));
    else if(op==='AND'||op==='OR'){
      // Both operands are already evaluated, unlike Lua short-circuit syntax.
      uses=mask(b)|mask(c);defs=mask(a);
    }else if(op==='CALL'||op==='RETURN'){
      if(!b)uses=prefix(i,a);
      else reads=range(a,op==='CALL'?b:b-1);
      if(op==='CALL'&&c)defs=span(a,c-1);
    }else if(op==='NAMECALL')uses=mask(b);
    else if(op?.startsWith('JUMPIF'))reads=op==='JUMPIF'||op==='JUMPIFNOT'||op.endsWith('EQK')?[a]:[a,aux];
    else if(op?.startsWith('FOR'))uses=span(a,3);
    if(op?.startsWith('JUMP')||op?.startsWith('FOR')||op==='LOADB'&&c){
      target=byPC.get(pc+1+(op==='LOADB'?c:d));
      starts.add(target);starts.add(i+1);
    }
    stop=op==='RETURN'||op==='JUMP'||op==='JUMPBACK'||op==='LOADB'&&!!c;
    for(const r of reads)uses|=mask(r);
    return {a,reads,uses,defs,target,stop,candidate,live:0n};
  });
  const restored=privateStringTable(ops,info,cells,flow);
  if(restored){
    stats.restoredStrings+=restored;
    return programExpressions(ops,byPC,cells,lastCopies,templates,identifier,returnCopies,params,stats,{...flow,strings:null});
  }
  // Optimized instructions expose constant operands and import chains.
  // Use their exact register effects for expression folding, but keep
  // the symbolic evaluator confined to its supported instruction set.
  const pure=flow.optimized?new Set():programVersions(ops,info,cells,params,stats,flow);
  let changed=true;
  for(let pass=0;changed;pass++){
    if(pass>=32)return new Map();
    changed=false;
    for(let i=n-1;i>=0;i--){
      const x=info[i];
      const out=(x.stop?0n:info[i+1]?.live??0n)|(info[x.target]?.live??0n);
      x.dead=pure.has(i)&&!(out&x.defs);
      const live=x.dead?out:x.uses|(out&~x.defs);
      if(live!==x.live){x.live=live;changed=true;}
      x.after=out&~x.defs;
    }
  }
  for(const i of pure){
    const x=info[i];
    if(!x.dead)continue;
    // Keep the address, even if it is a branch destination.
    ops[i]=ops[i].slice();ops[i][4]='NOP';
    x.reads=[];x.uses=x.defs=0n;x.candidate=false;
    stats.dead++;
  }
  // Luau DUPTABLE templates reserve every record key with a numeric
  // zero before filling the values. Starting from {} can change pairs()
  // order. Recover only literal fields whose initialization cannot be
  // skipped and whose temporary table cannot escape during evaluation.
  for(const [i,x] of info.entries()){
    if(ops[i][4]!=='DUPTABLE'||cells.has(x.a)||cells.has(x.a+1))continue;
    const fields=[],stop=Math.min(n,i+129),slots=mask(x.a)|mask(x.a+1);
    let j=i+1;
    while(j<stop&&fields.length<32){
      const load=ops[j];
      if(load[4]!=='LOADK'||load[5]!==x.a+1)break;
      const key=load[10];
      if(!identifier(key)||key.length>98||fields.includes(key))break;
      // All branches while evaluating this value must converge no
      // later than its store. Calls must not overwrite the two slots.
      let furthest=++j;
      for(;j<stop;j++){
        const y=info[j],op=ops[j][4];
        if((y.uses|y.defs)&slots||y.stop&&y.target===undefined||
           op==='NAMECALL'||op==='CLOSURE'||op==='capture'||op==='GETIMPORT'||
           op==='CLOSEUPVALS'||op?.startsWith('FOR')||
           op==='CALL'&&(!ops[j][7]||y.a<=x.a+1))break;
        if(y.target!==undefined){
          if(y.target<=j)break;
          furthest=Math.max(furthest,y.target);
        }
      }
      const store=ops[j];
      if(j>=stop||j<furthest||store[4]!=='SETTABLE'||store[6]!==x.a||
         store[7]!==x.a+1||store[5]===x.a)break;
      fields.push(key);
      j++;
    }
    if(fields.length)templates.set(i,fields);
  }
  const fold=new Map(),stack=[];
  for(const [i,x] of info.entries()){
    if(starts.has(i))stack.length=0;
    if(x.dead)continue;
    // A single-result call immediately copied out of a dead temporary
    // may write its destination directly. Never delay it past the MOVE.
    if(ops[i][4]==='MOVE'&&!(x.after&mask(ops[i][6])))lastCopies.add(i);
    const prevCall=ops[i-1];
    if(ops[i][4]==='MOVE'&&prevCall?.[4]==='CALL'&&prevCall[7]===2&&
       ops[i-2]?.[4]!=='NAMECALL'&&!starts.has(i)&&prevCall[11]===ops[i][11]&&
       ops[i][6]===prevCall[5]&&!cells.has(prevCall[5])&&!(x.after&mask(prevCall[5]))){
      fold.set(i-1,i);stack.length=0;continue;
    }
    let cost=1;
    // Match a suffix in argument order. Disallow crossing a register
    // mutation, a call, or a second use of any operand.
    for(let j=x.reads.length-1;j>=0&&stack.length;j--){
      const r=x.reads[j],prev=stack.at(-1);
      if(cells.has(r))break;
      if(prev.a!==r){
        if(stack.some(t=>t.a===r))break;
        continue;
      }
      if((x.after&mask(r))||x.reads.indexOf(r)!==j||cost+prev.cost>12)break;
      fold.set(prev.index,i);cost+=prev.cost;stack.pop();
    }

    // An open result list is emitted at the next CALL or RETURN. Fold
    // the preceding fixed arguments in the same left-to-right order.
    const call=ops[i],outer=ops[i+1];
    if(stack.length&&outer&&!starts.has(i+1)&&call[11]===outer[11]&&
       ((call[4]==='CALL'&&!call[7]&&call[6])||(call[4]==='GETVARARGS'&&!call[6]))&&
       (outer[4]==='CALL'||outer[4]==='RETURN')&&!outer[6]&&
       call[5]>outer[5]&&ops[i-1]?.[4]!=='NAMECALL'){
      const next=info[i+1];
      for(let r=call[5]-1;r>=outer[5]&&stack.length;r--){
        const prev=stack.at(-1);
        if(prev.a!==r||cells.has(r)||cost+prev.cost>12||((next.after|x.uses)&mask(r)))break;
        fold.set(prev.index,i+1);
        cost+=prev.cost;stack.pop();
      }
    }
    if(!x.candidate||stack.some(t=>t.a===x.a||x.uses&mask(t.a)))stack.length=0;
    if(x.candidate){
      stack.push({a:x.a,index:i,cost});
      if(stack.length>12)stack.shift();
    }
  }
  // Isolate each temporary's lifetime until its first use or overwrite.
  // A copy can cross unrelated operations only if its own source version
  // is still live. A folded producer can contain effects, so exclude it.
  const consumers=new Set(fold.values());
  // SETLIST reuses the same temporary slots for successive batches.
  // Bind each version to its own literal, only while the new table has
  // no other readers and the batch temporaries die at their store.
  for(let i=0;i<n;i++){
    const a=ops[i][5];
    if(ops[i][4]!=='NEWTABLE'||cells.has(a))continue;
    const values=[];
    let end=i;
    while(end+1<n&&values.length<512){
      let j=end+1;
      for(;j<n&&!starts.has(j)&&j-end<=32;j++){
        const x=ops[j];
        if(x[5]!==a+j-end||cells.has(x[5])||fold.has(j)||consumers.has(j)||
           !(x[4]==='LOADN'||x[4]==='LOADK'&&x[10]!=null||x[4]==='LOADB'&&!x[7]))break;
      }
      const store=ops[j];
      if(!store||starts.has(j)||j===end+1||store[4]!=='SETLIST'||store[5]!==a||
         store[6]!==a+1||store[7]!==j-end||store[9]!==values.length+1||
         info[j].after&span(a+1,j-end-1))break;
      values.push(...ops.slice(end+1,j));end=j;
    }
    if(values.length){
      flow.lists.set(i,{end,values});
      stats.listValues+=values.length;
      i=end;
    }
  }
  for(const [i,x] of info.entries()){
    if(!x.candidate||fold.has(i)||consumers.has(i))continue;
    const copy=ops[i][4]==='MOVE',source=ops[i][6];
    if(copy?(cells.has(source)||source>=x.a):!['LOADNIL','LOADN','LOADB','LOADK'].includes(ops[i][4]))continue;
    const bit=mask(x.a),dependency=copy?mask(source):0n;
    for(let j=i+1;j<n&&j<=i+32&&!starts.has(j);j++){
      const y=info[j],op=ops[j][4];
      if(op==='NAMECALL'||op==='CLOSURE'||op==='capture'||op?.startsWith('FOR'))break;
      if(y.uses&bit){
        if(!(y.after&bit)&&y.reads.includes(x.a)&&y.reads.indexOf(x.a)===y.reads.lastIndexOf(x.a)&&
           (!copy||!fold.has(j))&&(op==='MOVE'&&!copy||
             !y.target&&['ADD','SUB','MUL','DIV','MOD','IDIV','POW','GETTABLE','GETTABLEKS',
               'GETTABLEN','MINUS','NOT','LENGTH','SETGLOBAL','SETUPVAL','SETTABLE','SETTABLEKS',
               'SETTABLEN','RETURN'].includes(op))){
          fold.set(i,j);
          consumers.add(j);stats.forwarded++;
        }
        break;
      }
      if(y.stop||y.defs&(bit|dependency)||y.target!==undefined||
         copy&&op==='CALL'&&source>=y.a)break;
    }
  }
  // Feed a single result straight into a table store or the trailing
  // arguments of another call. Preserve the evaluation order of every
  // nonliteral operand, including locals a callback could mutate.
  const callDepth=new Map();
  for(let i=0;i+1<n;i++){
    const x=ops[i],a=x[5];
    if(x[4]!=='CALL'||x[7]!==2||ops[i-1]?.[4]==='NAMECALL'||cells.has(a)||
       fold.has(i)||starts.has(i+1)||(callDepth.get(i)||0)>=8)continue;
    let j=i+1;
    const literal=ops[j];
    if(literal[4]==='LOADK'&&literal[5]===a+1&&fold.get(j)===j+1&&literal[11]===x[11])j++;
    if(j>=n||starts.has(j)||ops[j][11]!==x[11]||(info[j].after&mask(a)))continue;
    const consumer=ops[j];
    if(consumer[4]==='CALL'){
      if(consumer[5]>=a||consumer[5]+consumer[6]!==a+j-i||
         info[j].reads.some(r=>cells.has(r)))continue;
      callDepth.set(j,(callDepth.get(i)||0)+1);
    }else if(consumer[4]==='GETTABLE'){
      // Calling a decoder for a single key may be inlined only when
      // fetching the receiver first is a plain, non-captured local read.
      if(j!==i+1||consumer[7]!==a||consumer[6]>=a||cells.has(consumer[6])||
         consumers.has(j)||fold.has(j))continue;
    }else if(j!==i+1||consumer[4]!=='SETTABLE'||info[j].reads[0]!==a)continue;
    fold.set(i,j);
  }
  // NAMECALL consumes its arguments at the following CALL. Only move
  // plain locals from below the call frame, with no folded expressions
  // or captured cells that could observe a change in evaluation order.
  for(const i of fold.values())consumers.add(i);
  for(let i=0;i<n;i++){
    const [,,,,op,a,b,c,,,,line]=ops[i];
    if(op==='FORNPREP'&&!starts.has(i)){
      const end=info[i].target,control=span(a,3);
      // The visible iterator gets written on entry. Bounds and step
      // can disappear only if no body or exit reads those slots.
      if(ops[end-1]?.[4]!=='FORNLOOP'||end-i>1024||
         (info[end]?.live??0n)&control||[a,a+1,a+2].some(r=>cells.has(r)))continue;
      let safe=true,immutable=true;
      for(let j=i+1;j<end-1;j++){
        if((info[j].uses|info[j].defs)&span(a,2)){safe=false;break;}
        if(info[j].defs&mask(a+2)||ops[j][4]?.startsWith('FOR')&&ops[j][5]<=a+2)immutable=false;
      }
      if(!safe)continue;
      if(immutable)flow.iterators.add(i);
      let written=0n;
      for(let j=i-1;j>=0&&j>=i-16;j--){
        const y=ops[j],r=y[5];
        if(!info[j].dead){
          if(r<a||r>a+2||y[11]!==line||consumers.has(j)||fold.has(j)||
             !(['LOADK','LOADN'].includes(y[4])||y[4]==='MOVE'&&y[6]<a&&!cells.has(y[6]))||
             written&mask(r))break;
          fold.set(j,i);written|=mask(r);stats.bounds++;
        }
        if(starts.has(j))break;
      }
    }
    if(op==='NAMECALL'&&b<a&&!starts.has(i)){
      const call=ops[i+1];
      if(call?.[4]!=='CALL'||call[5]!==a||!call[6]||starts.has(i+1))continue;
      for(let j=i-1,r=a+call[6]-1;j>=0&&r>=a+2;j--,r--){
        const x=ops[j];
        if(x[4]!=='MOVE'||x[5]!==r||x[6]>=a||x[11]!==line||
           cells.has(r)||cells.has(x[6])||consumers.has(j)||fold.has(j)||
           info[i+1].after&mask(r))break;
        fold.set(j,i);
        if(starts.has(j))break;
      }
    }
    // A contiguous copy of the entire result tuple can be assigned
    // directly. Overlap, another entry, or a live source requires the
    // original sequential moves, including nil slots.
    if(op!=='CALL'||c<2||c>33||i+c>n||fold.has(i))continue;
    const count=c-1;
    if(info[i+count].after&span(a,count))continue;
    const dest=new Set();
    for(let j=1;j<=count;j++){
      const x=ops[i+j];
      if(x[4]!=='MOVE'||x[6]!==a+j-1||x[5]>=a||x[11]!==line||
         starts.has(i+j)||fold.has(i+j)||consumers.has(i+j)||
         cells.has(x[5])||cells.has(x[6]))break;
      dest.add(x[5]);
    }
    if(dest.size===count)returnCopies.set(i,[...dest]);
  }
  // Rebuild nested dense constructors from the inside out. Each child
  // owns all of its scratch slots until SETLIST, with no branches and
  // no later users of the staged values. No key order or nil arity changes.
  for(let i=n-1;i>=0;i--){
    const base=ops[i][5];
    if(ops[i][4]!=='NEWTABLE'||cells.has(base)||flow.lists.has(i))continue;
    const values=[];
    let end=i,depth=0;
    while(end+1<n&&values.length<512){
      const batch=[];
      let j=end+1;
      while(j<n&&batch.length<32&&!starts.has(j)){
        const x=ops[j],r=x[5];
        if(r!==base+batch.length+1||cells.has(r)||fold.has(j)||consumers.has(j))break;
        const nested=flow.lists.get(j);
        if(nested){
          depth=Math.max(depth,1+(nested.depth||0));
          if(depth>6)break;
          batch.push({reg:r,children:nested.values});
          j=nested.end+1;
        }else if(x[4]==='LOADN'||x[4]==='LOADK'&&x[10]!=null||x[4]==='LOADB'&&!x[7]){
          batch.push(x);j++;
        }else break;
      }
      const store=ops[j];
      if(!batch.length||!store||starts.has(j)||store[4]!=='SETLIST'||store[5]!==base||
         store[6]!==base+1||store[7]!==batch.length+1||store[9]!==values.length+1||
         info[j].after&span(base+1,batch.length))break;
      values.push(...batch);end=j;
    }
    if(values.length&&depth&&depth<=6){
      flow.lists.set(i,{end,values,depth});
      stats.nestedLists++;
      stats.listValues+=values.length;
    }
  }
  // A literal has no evaluation effects. Unlike a pending expression it
  // can cross an unrelated assignment and can serve as a store address.
  // A register captured elsewhere in this function is private again
  // after CLOSEUPVALS. Compute the union of open cells at every entry.
  const opened=Array(n).fill(0n);
  if(cells.size){
    const pending=[0],queued=new Uint8Array(n),seen=new Uint8Array(n);
    const push=(i,bits)=>{
      if(i==null||i<0||i>=n)return;
      const next=opened[i]|bits;
      if(!seen[i]||next!==opened[i]){
        opened[i]=next;seen[i]=1;
        if(!queued[i]){pending.push(i);queued[i]=1;}
      }
    };
    let left=n*12;
    while(pending.length&&left-->0){
      const i=pending.pop(),x=info[i],op=ops[i][4];
      queued[i]=0;
      let bits=opened[i];
      if(op==='capture'&&x.a>256&&x.a<=512)bits|=mask(x.a-257);
      if(op==='CLOSEUPVALS')bits&=mask(x.a)-1n;
      if(!x.stop)push(i+1,bits);
      push(x.target,bits);
    }
    if(pending.length)opened.fill(all);
  }
  const reserved=new Set();
  for(const [i,list] of flow.lists)for(let j=i;j<=list.end;j++)reserved.add(j);
  for(const [i,dest] of returnCopies)for(let j=i;j<=i+dest.length;j++)reserved.add(j);
  for(const i of fold.values())consumers.add(i);
  for(let i=0;i<n;i++){
    const x=info[i],r=x.a,op=ops[i][4];
    if(!['LOADK','LOADN','LOADNIL','LOADB','MOVE'].includes(op)||fold.has(i)||
       consumers.has(i)||reserved.has(i)||op==='LOADB'&&ops[i][7]||
       typeof ops[i][10]==='string'&&ops[i][10].length>160)continue;
    const bit=mask(r),copy=op==='MOVE',source=ops[i][6];
    if((opened[i]&bit)||copy&&(source>=r||cells.has(source)))continue;
    for(let j=i+1;j<Math.min(n,i+65)&&!starts.has(j);j++){
      const y=info[j],use=ops[j][4];
      if(reserved.has(j)||use==='NAMECALL'||use==='CLOSURE'||use==='capture'||
         use==='CLOSEUPVALS'||use?.startsWith('FOR'))break;
      if(y.uses&bit){
        if(y.after&bit||copy&&(fold.has(j)||consumers.has(j)))break;
        const [,,,,,a,b,c]=ops[j];
        const store=/^SETTABLE(KS|N)?$/.test(use);
        const operands=store?[a,b,...(use==='SETTABLE'?[c]:[])]:y.reads;
        if(operands.indexOf(r)<0||operands.indexOf(r)!==operands.lastIndexOf(r))break;
        // An address can be a literal key, never a literal receiver.
        if(store&&r===b&&!copy)break;
        if(!store&&!/^(JUMPIF(NOT)?(LE|LT|EQ)?|CALL|RETURN|GETTABLE(KS|N)?|SETUPVAL|SETGLOBAL|LENGTH|NOT|MINUS|MOVE|ADD|SUB|MUL|DIV|IDIV|MOD|POW)$/.test(use))break;
        if(use==='CALL'&&(a===r||ops[j-1]?.[4]==='NAMECALL'))break;
        if(use.startsWith('JUMP')&&(copy||!/(LE|LT|EQ)$/.test(use)))break;
        fold.set(i,j);consumers.add(j);
        stats.forwarded++;
        if(store&&use==='SETTABLE'&&r===c)stats.directKeys++;
        if(use.startsWith('JUMP'))stats.directTests++;
        break;
      }
      if(y.target!==undefined||y.stop||y.defs&bit||
         copy&&(y.defs&mask(source)||use==='CALL'&&source>=y.a))break;
    }
  }
  return fold;
}

// Each successful local compilation gets a disjoint, contiguous range of
// prototype IDs starting at its entry. Do not splice it into its caller:
// loadstring may use a different environment and may never be invoked.
function loadedProgramIndex(index,entry,size){
  const end=entry+size;
  if(!index||index.prior||!Number.isSafeInteger(entry)||entry<=index.root||
     !Number.isSafeInteger(size)||size<1||size>2048||end>1048576)
    throw Error('invalid loaded prototype range');
  function info(id){
    if(!Number.isSafeInteger(id)||id<entry||id>=end)throw Error('cross-chunk reference');
    return index.info(id);
  }
  const root=info(entry);
  if(root.upCount||root.params||!root.vararg)throw Error('invalid loaded entry');
  const ids=Array.from({length:size},(_,i)=>entry+i);
  return {...index,root:entry,functions:size,loaded:true,ids:()=>ids.values(),info};
}

// A whole-program fallback for graphs whose expression joins cannot be
// folded. Keep values in registers and emit nested functions in lexical
// order. Never substitute a trace window or an observed value for code.
// Roles belong to a whole printed slot. Reject a hint if another lifetime
// of the same register has a different job, even in an unobserved arm.
function programRoles(ops,params,cells,fold){
  const writes=new Map(),reads=new Set(),returned=new Set(),limits=new Set();
  const roles=new Map(),taken=new Set(),copied=new Set();
  const assign=(r,x)=>{
    if(!writes.has(r))writes.set(r,[]);
    writes.get(r).push(x);
  };
  for(const [i,x] of ops.entries()){
    const [,,,,op,a,b,c]=x;
    if(op==='MOVE'&&a!==b)copied.add(b);
    if(op==='RETURN'&&b===2)returned.add(a);
    if(op==='FORNPREP'){
      assign(a+2,x);
      continue;
    }
    if(op==='FORGLOOP')for(let j=0;j<(x[9]&255);j++)assign(a+3+j,x);
    if(op==='CALL'||op==='GETVARARGS'){
      const n=op==='CALL'?c:b;
      for(let j=1;j<n;j++)assign(a+j-1,x);
    }else if(op==='MOVE'&&ops[fold.get(i)]?.[4]==='FORNPREP'&&ops[fold.get(i)][5]===a){
      limits.add(b);
    }else if(!fold.has(i)&&/^(LOAD|GET|MOVE|CLOSURE|NEWTABLE|DUPTABLE|MINUS|LENGTH|NOT|ADD|SUB|DIV|IDIV|MUL|MOD|POW|AND|OR|CONCAT)/.test(op))assign(a,x);
    if(op==='GETTABLE'||op==='SETLIST')reads.add(op==='SETLIST'?a:b);
  }
  const hint=(r,role)=>{
    if(cells.has(r)||roles.has(r))return;
    let name=role;
    if(taken.has(name))name+=r+1;
    if(!taken.has(name)){taken.add(name);roles.set(r,name);}
  };
  for(const r of limits)if(r<params&&!writes.has(r))hint(r,'limit');
  for(const [r,defs] of writes){
    if(r<params)continue;
    const [,,,,op,,,,d,,k]=defs[0];
    if(defs.length===1){
      if((op==='NEWTABLE'||op==='DUPTABLE')&&reads.has(r))hint(r,'items');
      if(op==='LENGTH')hint(r,'length');
      if(op==='GETTABLEKS'&&/^"(Name|Parent|Position|Size|Value|Text|Character|Player|UserId|ClassName)"$/.test(k))
        hint(r,k[1].toLowerCase()+k.slice(2,-1));
      if(op==='CLOSURE'&&copied.has(r))hint(r,'fn');
    }else if(returned.has(r)&&(op==='LOADN'&&d===0||op==='LOADK'&&k===0)&&
        defs.slice(1).every(x=>['ADD','SUB'].includes(x[4])&&x[6]===r))hint(r,'total');
  }
  return roles;
}

// Detail rows contain at most twelve arguments and an optional count
// marker. Observations describe this run only and never drive folding.
function observedArity(execution){
  const seen=new Map();
  for(const x of execution||[]){
    if(x?.kind!=='call'||!Array.isArray(x.args)||!/^fn\d+$/.test(x.name))continue;
    let n=x.args.length;
    if(n===13){
      const more=/^<more:([1-9]\d{0,6})>$/.exec(x.args[12]);
      if(!more)continue;
      n=12+Number(more[1]);
    }
    const key=x.proto+'/'+x.pc+'/'+x.name.slice(2);
    if(!seen.has(key))seen.set(key,new Set());
    seen.get(key).add(n);
  }
  return seen;
}

// Join argument bindings with uses only after all procedures are seen.
// A parameter can receive different callbacks from different callers.
// Neither these context-specific edges nor trace hits authorize folding.
function functionReferences(observed,stats){
  const certified=[],contextCalls=new Map();
  const indices=[],seenKeys=new Set();
  function index(proto,pc,owner,at,op,key,prior){
    const id=[proto,pc,owner,at,typeof key,key].join('/');
    if(seenKeys.size>=65536||seenKeys.has(id))return;
    seenKeys.add(id);
    stats.contextKeys++;
    const read=op==='GETTABLE',linked=read&&prior?.pc!=null;
    if(linked)stats.contextIndexReads++;
    if(indices.length<512)indices.push({proto,pc,owner,at,op,key,write:linked?prior.pc:undefined});
  }
  const sites=[],bindings=new Map(),pending=[],writes=[],reads=new Set();
  const runtime=new Map();
  for(const key of observed.keys()){
    const [from,pc,to]=key.split('/'),site=from+'/'+pc;
    if(!runtime.has(site))runtime.set(site,new Set());
    runtime.get(site).add(Number(to));
  }
  const parameter=v=>v?.parameter!=null?v.proto+'/'+v.parameter:null;
  const targets=v=>v?.callee!=null?[v.callee]:v?.choices;
  const edges=new Map();
  function bind(slot,id,via){
    let m=bindings.get(slot);
    if(!m)bindings.set(slot,m=new Map());
    if(m.has(id)||m.size>=32||pending.length>=65536)return;
    m.set(id,via);
    pending.push([slot,id,via]);
  }
  function call(proto,pc,target,actual,hits){
    stats.callSites++;
    const slot=parameter(target),at=proto+'/'+pc;
    if(target?.callee==null){
      if(slot||target?.choices||runtime.has(at))
        sites.push({proto,pc,slot,choices:target?.choices,seen:runtime.get(at)});
      return;
    }
    if(target.binding){
      stats.certified++;
      if(hits>0)stats.certifiedHits++;
      if(certified.length<4096)
        certified.push({proto,pc,callee:target.callee,via:target.binding,executed:hits>0});
    }
    if(runtime.get(at)?.has(target.callee))stats.confirmedTargets++;
    for(const [arg,value] of actual.entries()){
      const dest=target.callee+'/'+arg,src=parameter(value);
      if(value?.callee!=null){
        if(!contextCalls.has(dest))contextCalls.set(dest,[]);
        const list=contextCalls.get(dest);
        if(list.length<64)list.push({proto,pc,callee:target.callee,arg,id:value.callee});
      }
      if(src&&!targets(value)){
        if(!edges.has(src))edges.set(src,new Set());
        edges.get(src).add(dest);
      }else if(targets(value)){
        stats.callbackArgs++;
        for(const id of targets(value))bind(dest,id,{proto,pc,arg,callee:target.callee});
      }
    }
  }
  function write(proto,pc,x,key){
    const update={proto,pc,key,writer:x.proto,write:x.pc,id:stats.updatedFields,uses:[]};
    if(writes.length<512)writes.push(update);
    return update;
  }
  function read(entry,reader,pc,via){
    const u=entry.update,identity=[u.id,reader,pc,via?.proto,via?.pc].join('/');
    if(reads.has(identity))return;
    reads.add(identity);
    if(!u.uses.length)stats.usedUpdates++;
    if(via)stats.forwardedReads++;
    if(u.uses.length<16)u.uses.push({reader,pc,via});
  }
  function finish(used,targets){
    for(let i=0;i<pending.length;i++){
      const [src,id,via]=pending[i];
      for(const dest of edges.get(src)||[])bind(dest,id,via);
    }
    const dispatch=[];
    for(const {proto,pc,slot,choices,seen} of sites){
      const bound=bindings.get(slot);
      const observed=[...new Set([...(seen||[]),...(targets.get(proto+'/'+pc)||[])])].filter(id=>used.has(id));
      const candidates=choices??[...(bound?.keys()||[])];
      if(!observed.length&&!candidates.length)continue;
      if(choices?.length===1)stats.fixedPointers++;
      if(bound?.size)stats.callbackSites++;
      if(observed.length)stats.observedIndirect++;
      if(observed.length>1)stats.polymorphic++;
      if(observed.length&&observed.every(id=>candidates.includes(id)))stats.correlated++;
      stats.linkedIndirect++;
      const contexts=contextCalls.get(slot)??[];
      if(contexts.length)stats.scopedSites++;
      if(dispatch.length<1024)dispatch.push({proto,pc,slot,observed,candidates,contexts,
        bindings:bound?[...bound].map(([id,via])=>({id,...via})):[]});
    }
    return {dispatch,writes,certified,indices};
  }
  return {call,write,read,finish,index};
}

// Visit counts are scoped to one archive. When a procedure was entered
// once and has a complete forward path, the executed instructions are
// ordered by PC. Never feed this evidence to the static optimizer.
function recordedResults(entries,peek){
  const memo=new Map(),sites=new Map(),evidence=[];
  for(const entry of entries)sites.set(entry.proto+'/'+entry.pc,entry);
  function evaluate(id,depth){
    if(depth>12)return;
    if(memo.has(id))return memo.get(id);
    memo.set(id,null);
    const ops=peek(id).ops;
    if(ops.length>4096||ops[0]?.[2]!==1||ops.some(x=>x[2]>1))return;
    const path=ops.filter(x=>x[2]===1);
    if(path.at(-1)?.[4]!=='RETURN')return;
    const cells=new Set(),regs=[];
    for(const x of ops)if(x[4]==='capture'&&x[5]>256&&x[5]<=512)cells.add(x[5]-257);
    const get=r=>cells.has(r)?undefined:regs[r];
    let tail;
    for(const [i,x] of path.entries()){
      const [pc,end,,,op,a,b,c,d,,k]=x;
      if(op==='RETURN'){
        if(i!==path.length-1)return;
        const values=b?Array.from({length:b-1},(_,n)=>get(a+n)):tail?.base===a?tail.values:null;
        if(!values?.length||!values.every(v=>Number.isFinite(v)||v?.literal!==undefined||v?.key!=null))return;
        const result={ret:pc,values};
        memo.set(id,result);
        return result;
      }
      let next=end;
      if(op==='CLOSURE'){
        let j=ops.indexOf(x)+1;
        while(ops[j]?.[4]==='capture')next=ops[j++][1];
      }
      if(op==='LOADB'&&c)next=pc+1+c;
      if(op==='JUMP'||op?.startsWith('JUMPIF')&&path[i+1]?.[0]!==end)next=pc+1+d;
      if(op==='JUMPBACK'||next<=pc||path[i+1]?.[0]!==next)return;
      if(op!=='CLOSEUPVALS')tail=undefined;
      if(op==='MOVE')regs[a]=get(b);
      else if(op==='LOADN')regs[a]=d;
      else if(op==='LOADK')regs[a]=Number.isFinite(k)?k:stringFact(k);
      else if(op==='LOADB'||op==='LOADNIL')regs[a]={literal:op==='LOADB'?!!b:null};
      else if(op==='NOT'){
        const flag=testFact('JUMPIFNOT',get(b));
        regs[a]=flag===undefined?undefined:{literal:flag};
      }else if(op==='LENGTH')regs[a]=get(b)?.bytes;
      else if(op==='CONCAT')regs[a]=joinedKey(b,c,get);
      else if(op==='MINUS'||Object.hasOwn(mathSymbol,op))regs[a]=numericFact(op,get(b),get(c));
      else if(op==='CALL'){
        const target=sites.get(id+'/'+pc);
        const child=target&&evaluate(target.callee,depth+1);
        regs.length=a;
        if(child){
          if(!c)tail={base:a,values:child.values};
          else for(let j=0;j<c-1;j++)regs[a+j]=tupleSlot(child.values,false,j);
        }
      }else if(op==='NAMECALL'||op==='GETVARARGS')regs.length=a;
      else if(/^(GET|NEWTABLE|DUPTABLE|CLOSURE)/.test(op))regs[a]=undefined;
      else if(!/^(SET|JUMP|NOP|CLOSEUPVALS)/.test(op))return;
    }
  }
  for(const x of entries){
    const proof=evaluate(x.callee,0);
    if(!proof)continue;
    const values=proof.values.map(v=>v?.literal===null?'nil':v?.key??String(v?.literal??v));
    evidence.push({...x,ret:proof.ret,values});
  }
  return evidence;
}

function recoverProgram(plan,index,optimization,naming=true,execution,dynamic){
  const observed=observedArity(execution);
  const stringSites=new Map();
  const check=(ok,reason)=>{if(!ok)throw Error(reason);};
  const root=index?index.root:plan.root,used=new Set(),lines=[];
  const strings=index?{elided:new Set(),room:262144}:null;
  let sourceLine=0;
  const stats={joins:0,bounded:0,constants:0,copies:0,dead:0,bounds:0,elseifs:0,repeats:0,calls:0};
  const calls=[],paths=[],fields=[],returns=new Map(),globals=new Set(),inferred=new Set();
  const hints=[],keyExpressions=[],loopKeys=[],visitedCalls=[],summaries=new Map();
  stats.blockers=Object.create(null);
  stats.restoredStrings=0;
  stats.resolvedCalls=stats.coveredCalls=0;
  stats.openSites=stats.openLinked=stats.openClosed=stats.prefixArgs=0;
  stats.mergedCalls=stats.conditionalCalls=stats.tableResults=stats.crossReads=stats.tableCalls=0;
  stats.argumentReads=stats.inspectedTables=0;
  stats.loopCalls=stats.updatedFields=stats.openAlternatives=0;
  stats.loopExits=stats.loopFields=stats.loopBlocks=0;
  stats.callSites=stats.callbackArgs=stats.callbackSites=stats.fixedPointers=0;
  stats.observedIndirect=stats.polymorphic=stats.confirmedTargets=stats.correlated=stats.linkedIndirect=0;
  stats.usedUpdates=stats.forwardedReads=stats.returnedUpdates=0;
  stats.privateCalls=stats.certified=stats.certifiedHits=stats.scopedSites=0;
  stats.typedArgs=stats.argSlots=stats.indexExpressions=stats.loopKeys=0;
  stats.dynamicIndices=stats.knownIndices=stats.indexReads=stats.contextKeys=stats.contextIndexReads=0;
  const contexts=new Map();
  const refs=functionReferences(observed,stats);
  stats.openObserved=stats.openObservedOnly=0;
  stats.fieldReads=stats.possibleFields=0;
  stats.directKeys=stats.directTests=stats.lexicalCells=stats.nestedLists=0;
  stats.names=stats.returnValues=stats.forwarded=stats.iterators=stats.listValues=0;
  const cached=new Map(),children=new Map();
  function peek(id){
    if(!cached.has(id))cached.set(id,load(id));
    return cached.get(id);
  }
  check(!plan||plan.root===root,'root mismatch');
  const identifier=s=>typeof s==='string'&&/^"[_a-zA-Z]\w*"$/.test(s)&&
    !/^"(and|break|do|else|elseif|end|false|for|function|if|in|local|nil|not|or|repeat|return|then|true|until|while|continue)"$/.test(s);
  const limit=8*1024*1024,quoted=new WeakSet();
  let sites=0,loops=0,guards=0,inlined=0,alternatives=0,conditions=0,room=limit,poolRoom=limit,depth=0;
  const emit=text=>{
    check(depth<=96&&(room-=text.length+depth*2+1)>=0,'program size');
    lines.push({text:'  '.repeat(depth)+text,line:sourceLine});
  };
  const open=s=>{emit(s);depth++;};
  const close=()=>{depth--;emit('end');};
  const series=(start,n,fn)=>Array.from({length:n},(_,j)=>fn(start+j)).join(', ');
  const arithmetic=new Map(Object.entries({ADD:'+',SUB:'-',DIV:'/',IDIV:'//',MUL:'*',POW:'^',MOD:'%',AND:'and',OR:'or'}));
  function load(id){
    check(cached.size<2048,'closure graph');
    if(!index){
      const f=plan.functions.find(x=>x.id===id);
      check(f,'missing procedure');
      sites+=f.ops.length;
      return f;
    }
    const f=index.info(id);
    check((sites+=f.sites)<=196608&&f.upCount<=200&&f.childCount<=2048,'procedure size');
    const expected=plan?.functions.find(x=>x.id===id);
    check(!plan||expected&&expected.ops.length===f.sites&&expected.params===f.params&&
      expected.vararg===f.vararg&&expected.up.length===f.upCount,'procedure mismatch');
    const binding=index.bindings(id),ops=[],children=new Set(binding.children);
    let pc=0;
    do{
      const page=index.block(id,pc,false);
      for(const [i,x] of page.ops.entries()){
        if(expected){
          const row=expected.ops[ops.length];
          check(row.length===x.length&&row.every((v,j)=>j===2||j===3||v===x[j]),'instruction mismatch');
        }
        if(x[4]==='LOADK'&&x[10]==null){
          const bytes=index.constant(id,page.rows[i].k);
          check(bytes instanceof Uint8Array&&bytes.length<=2097152&&(poolRoom-=bytes.length)>=0,'missing literal');
          x[10]=quoteArchiveBytes(bytes,2097152);
          // Only byte strings escaped here may skip the textual literal validator.
          quoted.add(x);
        }
        if(x[4]==='DUPCLOSURE'){
          const proto=index.constant(id,x[8])?.proto;
          check(Number.isSafeInteger(proto),'missing closure');
          x[4]='CLOSURE';x[8]=proto;
        }
        if(x[4]==='CLOSURE')check(children.delete(x[8]),'closure binding');
        if(x[4]==='GETIMPORT'){
          const aux=x[9],n=aux>>>30;
          check(n,'empty import');
          const names=[];
          for(let j=0;j<n;j++){
            const v=index.constant(id,(aux>>>(20-10*j))&1023);
            const key=quoteArchiveBytes(v,256);
            check(identifier(key),'import path');
            names.push(key.slice(1,-1));
          }
          check(!/^(?:r\d+|arg\d+|up\d+|outer\d+_\d+|item\d+|jump|escapePC)$/.test(names[0]),'global name');
          x[10]=names.join('.');
        }
        if(/^JUMPXEQK(NIL|B|N|S)$/.test(x[4])){
          const aux=x[9];
          if(x[4]==='JUMPXEQKNIL')x[10]='nil';
          else if(x[4]==='JUMPXEQKB')x[10]=aux&1?'true':'false';
          else check(x[4]==='JUMPXEQKN'?Number.isFinite(x[10]):typeof x[10]==='string','comparison constant');
          x[4]=aux>>>31?'JUMPIFNOTEQK':'JUMPIFEQK';
        }
        if(x[4]==='JUMPX'){
          // Sign-extend the full E operand, including the low A byte.
          x[8]=(x[5]<<8|x[6]<<16|x[7]<<24)>>8;
          x[4]=x[8]<0?'JUMPBACK':'JUMP';
        }
        ops.push(x);
      }
      pc=page.next;
    }while(pc!==undefined);
    check(!children.size,'unlinked functions');
    // Long conditional branches use a short backward hop to a wide jump.
    // Preserve its PC so external edges into the sequence remain checkable.
    for(let i=2;i<ops.length;i++){
      const x=ops[i],wide=ops[i-1],skip=ops[i-2];
      const forward=(x[4]?.startsWith('JUMPIF')||x[4]==='JUMP')&&wide[4]==='JUMP'&&wide[8]>1;
      const backward=x[4]==='JUMPBACK'&&wide[4]==='JUMPBACK';
      if((forward||backward)&&x[8]===-2&&skip[4]==='JUMP'&&skip[8]===1&&wide[0]+1===x[0]){
        x[8]=wide[8]-1;
        wide[4]=skip[4]='NOP';
      }
    }
    return {...f,up:binding.up,ops};
  }
  function procedure(id,level,destination,captures,captureRoom=5){
    check(level<32,'closure depth');
    check(!used.has(id),'closure graph');
    used.add(id);
    const f=peek(id),ops=f.ops.slice(),byPC=new Map(),tails=new Map(),targets=new Set(),cells=new Set();
    const parentLine=sourceLine;
    sourceLine=f.lineDefined||parentLine;
    check(f.up.length===captures.length&&ops.at(-1)?.[4]==='RETURN','incomplete function');
    // Captures are declared in the parent's block. Use lexical bindings
    // when they fit there, so each read needs only GETUPVAL. Keep the
    // shared cell for mutable bindings, including forwarded references.
    const lexical=captures.length<=captureRoom;
    const binds=captures.some(c=>!c.direct);
    const direct=new Set();
    const up=j=>captures[j].direct??(lexical?'outer'+id+'_'+(j+1):'up'+id+'['+(j+1)+']');
    let roles;
    const name=i=>direct.has(i)?'shared'+id+'_'+i:roles?.get(i)??(i<f.params?'arg'+(i+1):'r'+i);
    if(level){
      if(binds){
        open('do');
        if(!lexical)emit('local up'+id+' = {}');
        captures.forEach(({value,direct},j)=>{
          if(direct)return;
          if(lexical)emit('local '+up(j)+(value==null?'':' = '+value));
          else if(value!=null)emit(up(j)+' = '+value);
        });
      }
    }else check(!f.params,'root parameters');
    let pc=0;
    for(const [i,x] of ops.entries()){
      check(pc===x[0],'instruction gap');
      pc=x[1];byPC.set(x[0],i);
      if(x[4]==='capture'){
        check(x[5]>0&&x[5]<=768,'capture descriptor');
        if(((x[5]-1)>>8)===1)cells.add((x[5]-1)&255);
      }else if(x[4]==='JUMPBACK'){
        const head=x[0]+1+x[8];
        check(head<=x[0]&&byPC.has(head)&&!tails.has(head),'loop layout');
        tails.set(head,i);
      }
    }
    // A captured register can use its lexical local directly if every
    // close exits the procedure. Interior closes require a fresh identity
    // for each subsequent capture, in particular on a loop back edge.
    if(naming&&f.stack!=null&&cells.size){
      let boundary=Infinity;
      for(let i=0;i<ops.length;i++)if(ops[i][4]==='CLOSEUPVALS'&&ops[i+1]?.[4]!=='RETURN')
        boundary=Math.min(boundary,ops[i][5]);
      // Keep separate boxes for slots also snapshotted by value.
      const copied=new Set(ops.filter(x=>x[4]==='capture'&&x[5]<=256).map(x=>x[5]-1));
      for(const r of cells)if(r<boundary&&!copied.has(r)){
        direct.add(r);
        inferred.add(name(r));
        stats.lexicalCells++;
      }
    }
    const owners=new Map();
    staticArms(f,byPC,paths,owners);
    returns.set(id,ops.filter(x=>x[4]==='RETURN').slice(0,32).map(x=>({pc:x[0],arity:x[6]?x[6]-1:null})));
    const jumps=new Map(),firstFrom=new Map(),shared=new Set();
    for(const [i,x] of ops.entries()){
      const op=x[4];
      if(op==='JUMP'||op?.startsWith('JUMPIF')||op==='LOADB'&&x[7]){
        const target=x[0]+1+(op==='LOADB'?x[7]:x[8]),j=byPC.get(target);
        check(j>i&&ops[j][4]!=='capture'&&ops[j][4]!=='NOP','forward target');
        targets.add(j);jumps.set(i,j);
        if(!firstFrom.has(j))firstFrom.set(j,i);else shared.add(j);
      }
    }
    // Minimum predecessor per 64 instructions keeps interval checks
    // bounded even in large nested conditional trees.
    const earliest=new Int32Array(Math.ceil(ops.length/64)).fill(ops.length);
    for(const [to,from] of firstFrom)earliest[to>>6]=Math.min(earliest[to>>6],from);
    // Forward predecessors must agree that a register is defined. A back
    // edge cannot establish a value on the first trip through a loop.
    const incoming=new Map();
    const optimized=ops.some(x=>/^(GETIMPORT|FASTCALL2|JUMPIF(?:NOT)?EQK|(?:ADD|SUB|MUL|DIV|IDIV|MOD|POW|SUBR|DIVR)K)$/.test(x[4]));
    const iterators=new Set(),activeIterators=new Map(),lists=new Map();
    const lastCopies=new Set(),templates=new Map(),returnCopies=new Map();
    const fold=programExpressions(ops,byPC,cells,lastCopies,templates,identifier,returnCopies,
      f.params,stats,{optimized,proto:id,calls,peek,children,iterators,lists,fields,hints,keyExpressions,loopKeys,visitedCalls,summaries,observed,refs,contexts,returns:returns.get(id),
        strings,up:children.get(id)??[]}),deferred=new Map(),named=new Set(cells);
    if(naming&&!optimized){
      roles=programRoles(ops,f.params,cells,fold);
      stats.names+=roles.size;
      for(const value of roles.values())inferred.add(value);
    }
    if(level){
      const args=series(0,f.params,name)+(f.vararg?(f.params?', ...':'...'):'');
      open(destination+' = function('+args+')');
    }
    let current;
    // Attach excerpts from the actual emission, without executing any
    // unvisited block or adding diagnostic comments to either layout.
    const statement=text=>{
      emit(text);
      for(const arm of owners.get(ops[current]?.[0])||[]){
        const preview=arm.preview??=[];
        if(preview.length<12)preview.push({pc:ops[current][0],text:text.length>160?text.slice(0,157)+'...':text});
      }
    };
    const fresh=new Set(),pendingTables=new Map();
    let defined=(1n<<BigInt(f.params))-1n,pack=null;
    const slot=i=>{
      check(Number.isInteger(i)&&i>=0&&i<(f.stack??190)&&i<190,'register range');
      return name(i)+(cells.has(i)&&!direct.has(i)?'[1]':'');
    };
    const bit=i=>1n<<BigInt(i);
    const read=(i,base=false)=>{
      const text=slot(i);fresh.delete(i);
      if(activeIterators.has(i))return activeIterators.get(i);
      if(deferred.has(i)){
        const expr=deferred.get(i);
        check(expr.at===current,'expression boundary');
        deferred.delete(i);
        return base&&!expr.prefix?'('+expr.value+')':expr.value;
      }
      named.add(i);
      check(defined===null||defined&bit(i),'undefined register');
      return text;
    };
    const write=i=>{
      const text=slot(i);fresh.delete(i);
      check(!deferred.has(i),'unconsumed temporary');
      named.add(i);
      if(defined!==null)defined|=bit(i);
      return text;
    };
    const edge=j=>{
      if(defined===null)return;
      incoming.set(j,incoming.has(j)?incoming.get(j)&defined:defined);
      if(!pendingTables.has(j))pendingTables.set(j,new Set(fresh));
      else for(const i of pendingTables.get(j))if(!fresh.has(i))pendingTables.get(j).delete(i);
    };
    const join=j=>{
      if(!incoming.has(j))return;
      if(defined===null){
        fresh.clear();
        for(const i of pendingTables.get(j))fresh.add(i);
      }else for(const i of fresh)if(!pendingTables.get(j).has(i))fresh.delete(i);
      defined=defined===null?incoming.get(j):defined&incoming.get(j);
    };
    const args=(a,n)=>{
      if(n>=0){check(!pack,'unused results');return series(a,n,read);}
      check(pack&&pack.start>=a,'missing results');
      const {start,text}=pack;pack=null;
      return (start>a?series(a,start-a,read)+', ':'')+text;
    };
    const result=(a,n,expr)=>{
      if(n<0){slot(a);pack={start:a,text:expr};}
      else if(n===0)statement(expr.startsWith('(')?'do '+expr+' end':expr);
      else statement(series(a,n,write)+' = '+expr);
    };
    const literal=k=>{
      if(Number.isFinite(k))return Object.is(k,-0)?'-0':String(k);
      check(typeof k==='string'&&k.length<=room&&/^"(?:[^"\\\x00-\x1f\u2028\u2029]|\\(?:[\\nrt"]|[01]\d\d|2[0-4]\d|25[0-5]))*"$/.test(k),'missing literal');
      return k;
    };
    const decl=lines.length,indent='  '.repeat(depth);
    for(const r of cells)if(!direct.has(r))emit(name(r)+' = {'+(r<f.params?name(r):'')+'}');
    // Collapse consecutive tests only when there is one entry and both
    // paths reconverge at a shared successor. Keep short-circuit order.
    function chain(start,stop,condition,inverse){
      const tests=[{from:start,last:start,to:jumps.get(start),show:flip=>flip?inverse:condition,
        negative:ops[start][4].startsWith('JUMPIFNOT')}];
      for(let j=start+1;j<stop&&tests.length<12;){
        const from=j,x=ops[j];
        if(firstFrom.get(j)<start||tails.has(x[0]))break;
        const constant=x[4]==='LOADK'||x[4]==='LOADN';
        if(constant){
          if(fold.get(j)!==j+1||targets.has(j+1)||tails.has(ops[j+1]?.[0]))break;
          j++;
        }
        if(j>=stop)break;
        const [,,,,op,a,,, ,b,,line]=ops[j];
        const cmp=/^JUMPIF(NOT)?(LE|LT|EQ)?$/.exec(op);
        if(!cmp||line!==ops[start][11]||x[11]!==line)break;
        tests.push({from,last:j,to:jumps.get(j),negative:!!cmp[1],show:flip=>{
          const arg=r=>constant&&r===x[5]?literal(x[4]==='LOADN'?x[8]:x[10]):read(r);
          const s=arg(a)+(cmp[2]?' '+({LE:'<=',LT:'<',EQ:'=='})[cmp[2]]+' '+arg(b):'');
          return !!cmp[1]!==flip?'not ('+s+')':s;
        }});
        j++;
      }
      for(let i=tests.length-2;i>=0;i--){
        const left=tests[i];
        while(i+1<tests.length){
          const right=tests[i+1];
          if(tests.slice(0,i).some(t=>t.to>=right.from&&t.to<=right.last))break;
          const either=left.to===right.to;
          if(!either&&left.to!==right.last+1)break;
          const show=left.show;
          left.negative||=right.negative;
          left.show=flip=>{
            const lhs=!either!==flip;
            return (lhs&&!left.negative?'not (':'(')+show(lhs&&left.negative)+
              (either!==flip?') or (':') and (')+right.show(flip)+')';
          };
          left.to=right.to;left.last=right.last;
          tests.splice(i+1,1);
        }
      }
      return tests[0];
    }
    let needsEscape=false;
    function range(start,end,exit,nesting,whileHeader=-1,loopSlots=0){
      check(nesting<=40,'loop depth');
      // Crossed forward branches use a local destination. It only moves
      // forward within this iteration, so each basic block occurs once.
      let until=start,guard=false,needJump=false,elseLine=-1,repeatTest=null;
      const ends=[],otherwise=new Map(),escapes=new Set();
      function endBranches(i){
        while(ends.at(-1)===i){close();ends.pop();}
      }
      function singleEntry(i,j){
        if(guard||j>(ends.at(-1)??end)||ends.length>=24||depth>72)return false;
        for(let k=i+1;k<j;){
          if(k%64===0&&k+64<=j){
            if(earliest[k>>6]<i)return false;
            k+=64;
          }else if(firstFrom.get(k++)<i)return false;
        }
        return true;
      }
      // A short-circuit value can reach the join via either arm. The
      // first value must still be tested, even for arithmetic (__sub
      // and friends can return false or nil). Neither arm may have
      // another entry or leave a live temporary behind.
      function branchValue(first,i,j,test){
        const skip=ops[j-1],join=jumps.get(j-1),dest=skip?.[5];
        if(skip?.[4]!=='JUMPIF'||cells.has(dest)||!(join>j&&join<=end)||
           j-i<3||j-i>4||join-j>2||!singleEntry(first,join))return false;
        for(let k=i+1;k<join;k++)
          if((k!==i+1&&k!==j&&targets.has(k))||tails.has(ops[k][0])||ops[k][11]!==sourceLine)return false;
        const arm=(start,last)=>{
          const x=ops[last],y=ops[start];
          if(x[5]!==dest||fold.has(last))return null;
          const constant=v=>v[4]==='LOADN'||v[4]==='LOADK'&&Number.isFinite(v[10]);
          const value=v=>literal(v[4]==='LOADN'?v[8]:v[10]);
          if(start===last&&constant(x))return ()=>value(x);
          if(!arithmetic.has(x[4])||x[6]===dest||x[7]===dest)return null;
          if(start!==last&&(!constant(y)||fold.get(start)!==last))return null;
          const operand=r=>start!==last&&r===y[5]?'('+value(y)+')':read(r);
          return ()=>operand(x[6])+' '+arithmetic.get(x[4])+' '+operand(x[7]);
        };
        const left=arm(i+1,j-2),right=arm(j,join-1);
        if(!left||!right)return false;
        const expr='(('+test+') and ('+left()+')) or ('+right()+')';
        // Write straight to the final destination only if the copy
        // has no other predecessor and the temporary dies at that copy.
        const move=ops[join];
        const copy=join<(ends.at(-1)??end)&&lastCopies.has(join)&&move[6]===dest&&
          !cells.has(move[5])&&!fold.has(join)&&!shared.has(join)&&!tails.has(move[0])&&move[11]===sourceLine;
        emit(write(copy?move[5]:dest)+' = '+expr);
        conditions++;
        return copy?join+1:join;
      }
      const at=lines.length,pad='  '.repeat(depth);
      function finish(){if(guard){close();guard=false;}}
      for(let i=start;i<end;i++){
        current=i;
        const [p,next,,,op,a,b,c,d,aux,k,line]=ops[i];
        if(line>0)sourceLine=line;
        if(targets.has(i)){
          check(!pack,'jump into open results');
          finish();endBranches(i);join(i);
        }
        if(!guard&&i<until){open('if jump <= '+p+' then');guard=true;}
        const tail=tails.get(p);
        const numeric=op==='FORNPREP',generic=op==='FORGPREP';
        if(tail!==undefined&&tail!==end||numeric||generic){
          check(!pack,'open loop');
          const back=tail!==undefined&&tail!==end;
          let t=back?tail:byPC.get(p+1+d)-(numeric?1:0);
          if(!back&&numeric&&ops[t]?.[4]==='NOP'&&ops[t-1]?.[4]==='NOP')t-=2;
          const y=ops[t];
          check(t>=i&&t<end&&y[4]===(back?'JUMPBACK':numeric?'FORNLOOP':'FORGLOOP')&&
            (back||y[5]===a&&y[0]+1+y[8]===next),'loop boundary');
          // An outside branch must land at the header, never halfway
          // into the body or directly on a FOR loop's update instruction.
          for(let j=i+1;j<=t;j++)check(!(firstFrom.get(j)<i),'loop entry');
          fresh.clear();loops++;
          if(back)open('while true do');
          else{
            edge(t+1);
            const n=numeric?1:y[9]&255;
            check(n>0&&n<=64,'iteration variables');
            const scoped=numeric&&iterators.has(i)&&!activeIterators.has(a+2);
            const vars=scoped?'item0'+(a+2):series(0,n,r=>'item'+r);
            let bounds;
            if(numeric){
              bounds=[read(a+2),read(a),read(a+1)];
              if(bounds[2]==='1')bounds.pop();
            }
            open('for '+vars+(numeric?' = '+bounds.join(', '):' in '+series(a,3,read))+' do');
            if(scoped){
              activeIterators.set(a+2,vars);
              stats.iterators++;
            }else emit(series(a+(numeric?2:3),n,write)+' = '+vars);
          }
          // Count loop-control registers as well as visible iterators.
          const slots=back?0:numeric?4:3+(y[9]&255);
          const {escapes:skipped,repeatTest:tailTest}=range(i+(back?0:1),t,t+1,nesting+1,back?lines.length-1:-1,loopSlots+slots);
          if(numeric&&iterators.has(i))activeIterators.delete(a+2);
          if(tailTest){
            depth--;emit('until '+tailTest);
          }else close();
          fresh.clear();defined=null;join(t+1);
          // Carry a non-local break through enclosing loops until the
          // target belongs to the current range. Normal exits leave nil.
          for(const j of skipped){
            open('if escapePC == '+ops[j][0]+' then');
            if(j<=end){
              needJump=true;until=Math.max(until,j);
              emit('jump = escapePC');emit('escapePC = nil');
            }else{
              if(j===exit)emit('escapePC = nil');else escapes.add(j);
              emit('break');
            }
            close();
          }
          if(skipped.size)finish();
          i=t;continue;
        }
        check(!pack||op==='CALL'&&!b||op==='RETURN'&&!b||op==='SETLIST'&&!c||op==='NAMECALL'||
          op==='CLOSEUPVALS'&&ops[i+1]?.[4]==='RETURN','open results');
        const put=v=>{
          if(!fold.has(current)){statement(write(a)+' = '+v);return;}
          check(!deferred.has(a),'overwritten expression');
          slot(a);fresh.delete(a);
          if(defined!==null)defined|=bit(a);
          const prefix=/^(GETIMPORT|GETGLOBAL|GETTABLE|GETTABLEKS|GETTABLEN|GETUPVAL)$/.test(op)||
            op==='MOVE'&&/^[A-Za-z_]/.test(v)&&!['true','false','nil'].includes(v);
          const wrap=arithmetic.has(op)||/^(ADD|SUB|MUL|DIV|IDIV|MOD|POW|SUBR|DIVR)K$/.test(op)||['CONCAT','MINUS','LENGTH','NOT'].includes(op)||v.startsWith('-');
          deferred.set(a,{at:fold.get(current),value:wrap?'('+v+')':v,prefix});
          inlined++;
        };
        const callResult=(n,expr)=>{
          const dest=returnCopies.get(i);
          if(!dest||i+dest.length>=end){result(a,n,expr);return;}
          for(let r=0;r<n;r++)slot(a+r);
          emit(dest.map(write).join(', ')+' = '+expr);
          i+=n;
          inlined+=n;
        };
        if(ops[i].length===4&&i===0&&f.vararg)continue;
        if(op==='LOADB')put(b?'true':'false');
        if(jumps.has(i)){
          let j=jumps.get(i);
          const first=i;
          let condition='';
          if(op.startsWith('JUMPIF')){
            const cmp=op.replace(/^JUMPIF(?:NOT)?/,'');
            check(['','LE','LT','EQ','EQK'].includes(cmp),'comparison');
            if(cmp==='EQK')condition=read(a)+' == '+(['true','false','nil'].includes(k)?k:literal(k));
            else condition=read(a)+(cmp?' '+({LE:'<=',LT:'<',EQ:'=='})[cmp]+' '+read(aux):'');
            if(op.startsWith('JUMPIFNOT'))condition='not ('+condition+')';
          }
          let test=op.startsWith('JUMPIFNOT')?condition.slice(5,-1):'not ('+condition+')';
          if(condition&&i+1<end&&!deferred.size){
            const combined=chain(i,end,condition,test);
            if(combined.last>i){
              condition=combined.show(false);
              test=combined.negative?combined.show(true):'not ('+condition+')';
              j=combined.to;i=combined.last;
              conditions++;
            }
          }
          check(j<=end||exit>=0,'loop escape');
          const left=ops[i+1],right=ops[j];
          if(first===i&&condition&&j===i+2&&j<end&&!targets.has(i+1)&&!shared.has(j)&&
             left[4]==='LOADB'&&left[7]===1&&right[4]==='LOADB'&&!right[7]&&
             left[5]===right[5]&&left[6]+right[6]===1&&jumps.get(i+1)===j+1){
            // A comparison materialized as a pair of opposite boolean loads.
            let value=right[6]?condition:test;
            if((op==='JUMPIF'||op==='JUMPIFNOT')&&!value.startsWith('not ('))value='not not ('+value+')';
            emit(write(left[5])+' = '+value);
            conditions++;i=j;continue;
          }
          const resume=condition&&j<end&&!deferred.size&&branchValue(first,i,j,test);
          if(resume){i=resume-1;continue;}
          edge(j);
          if(condition&&j===exit&&whileHeader>=0&&lines.length===whileHeader+1){
            // All instructions preceding the exit test folded into it.
            // Re-evaluate the expression at the top of each iteration.
            lines[whileHeader]={text:'  '.repeat(depth-1)+'while '+test+' do',line:sourceLine};
            whileHeader=-1;conditions++;continue;
          }
          if(condition&&j===exit&&whileHeader>=0&&i===end-1&&!guard&&!ends.length&&
             !needJump&&!escapes.size&&!targets.has(end)){
            lines[whileHeader].text='  '.repeat(depth-1)+'repeat';
            repeatTest=condition;stats.repeats++;continue;
          }
          if(otherwise.has(i)){
            // The forward edge at the end of the true arm skips the
            // entire false arm. The join is covered by the lexical end.
            finish();
            check(ends.pop()===i+1&&otherwise.get(i)===j,'else boundary');
            ends.push(j);depth--;open('else');elseLine=lines.length-1;defined=null;
            continue;
          }
          if(condition&&singleEntry(first,j)){
            // This interval has no other entry, so a lexical block can
            // replace the skip marker without duplicating the condition.
            const join=jumps.get(j-1);
            // Both arms must be single-entry. An edge from the first
            // arm into the middle of the second still needs a marker.
            const hasElse=j>i+2&&!shared.has(j)&&ops[j-1][4]==='JUMP'&&join>j&&singleEntry(j,join);
            if(hasElse){
              otherwise.set(j-1,join);
              alternatives++;
            }
            // A lone nested decision occupying the entire false arm.
            // No intervening assignment or different join may be hidden.
            if(elseLine>=0&&elseLine===lines.length-1&&ends.at(-1)===(hasElse?join:j)){
              ends.pop();lines.pop();depth--;elseLine=-1;
              open('elseif '+test+' then');ends.push(j);stats.elseifs++;continue;
            }
            open('if '+test+' then');ends.push(j);
            continue;
          }
          let action='break';
          if(j>end&&j!==exit){
            needsEscape=true;escapes.add(j);guards++;
            action='do escapePC = '+ops[j][0]+' break end';
          }else if(j!==exit){
            needJump=true;until=Math.max(until,j);guards++;
            action='jump = '+ops[j][0];
          }
          emit(condition?'if '+condition+' then '+action+' end':action==='break'?'do break end':action);
          if(!condition)defined=null;
          finish();continue;
        }
        if(op==='LOADB'||op==='NOP')continue;
        if(op==='FASTCALL2'){
          // Emit the ordinary call sequence present on the fallback path.
          check(ops[byPC.get(p+1+c)]?.[4]==='CALL','missing call fallback');
          continue;
        }
        if(op==='GETIMPORT'){check(index,'import outside index');globals.add(k.split('.')[0]);put(k);}
        else if(op==='LOADNIL')put('nil');
        else if(op==='LOADN')put(String(d));
        else if(op==='LOADK')put(quoted.has(ops[current])?k:literal(k));
        else if(op==='MOVE')put(read(b));
        else if(op==='GETGLOBAL'||op==='SETGLOBAL'){
          const key=literal(k).slice(1,-1);
          globals.add(key);
          check(identifier(k)&&!/^(?:r\d+|arg\d+|up\d+|outer\d+_\d+|item\d+|jump|escapePC)$/.test(key),'global name');
          if(op==='GETGLOBAL')put(key);else statement(key+' = '+read(a));
        }else if(op==='GETUPVAL'||op==='SETUPVAL'){
          check(b<f.up.length,'upvalue');
          check(op==='GETUPVAL'||captures[b].ref,'immutable capture');
          const key=up(b)+(captures[b].ref&&!captures[b].direct?'[1]':'');
          if(op==='GETUPVAL')put(key);else statement(key+' = '+read(a));
        }else if(op==='NEWTABLE'||op==='DUPTABLE'){
          const list=lists.get(i);
          if(list&&list.end<end){
            const element=x=>{
              if(x.children){
                slot(x.reg);
                return '{'+x.children.map(element).join(', ')+'}';
              }
              slot(x[5]);
              if(x[4]==='LOADB')return x[6]?'true':'false';
              return quoted.has(x)?x[10]:literal(x[4]==='LOADN'?x[8]:x[10]);
            };
            const fields=list.values.map(element);
            if(fields.length<=8)put('{'+fields.join(', ')+'}');
            else{
              open(write(a)+' = {');
              for(let j=0;j<fields.length;j+=8)emit(fields.slice(j,j+8).join(', ')+',');
              depth--;emit('}');
            }
            i=list.end;continue;
          }
          // In the pinned Luau compiler only optimization >= 1 folds
          // values into a template. At level 0 the stores are explicit.
          check(op==='NEWTABLE'||optimization===0,'opaque template');
          const fields=templates.get(i)??[];
          put('{'+fields.map(k=>literal(k).slice(1,-1)+' = 0').join(', ')+'}');fresh.add(a);
        }else if(/^(GET|SET)TABLE(KS|N)?$/.test(op)){
          const key=op.endsWith('KS')?literal(k):op.endsWith('N')?c+1:read(c);
          const object=read(b,true);
          const field=object+(identifier(key)?'.'+key.slice(1,-1):'['+key+']');
          if(op.startsWith('GET')){
            put(field);
            const prev=ops[i-1];
            if(dynamic&&op==='GETTABLE'&&prev?.[4]==='CALL'&&prev[5]===c&&prev[7]===2&&
               fold.get(i-1)===i&&!fold.has(i)){
              const row=lines.at(-1);
              stringSites.set(id+'/'+prev[0],{row,receiver:object,prefix:row.text.slice(0,-field.length)});
            }
          }else statement(field+' = '+read(a));
        }else if(op==='SETLIST'){
          if(!c){
            check(aux>=1&&aux<=0x7fffffff,'table offset');
            if(aux===1&&fresh.has(a))put('{'+args(b,-1)+'}');
            else{
              // A mixed constructor already contains named fields. Keep
              // that table and use the explicit arity to preserve nil gaps.
              open('do');
              emit('local values = table.pack('+args(b,-1)+')');
              open('for j = 1, values.n do');
              emit(read(a)+'[j + '+(aux-1)+'] = values[j]');
              close();close();
            }
          }else for(let j=0;j<c-1;j++)emit(read(a)+'['+(aux+j)+'] = '+read(b+j));
        }else if(arithmetic.has(op))put(read(b)+' '+arithmetic.get(op)+' '+read(c));
        else if(/^(ADD|SUB|MUL|DIV|IDIV|MOD|POW|SUBR|DIVR)K$/.test(op)){
          check(Number.isFinite(k),'number operand');
          const reverse=op.endsWith('RK'),symbol=arithmetic.get(op.slice(0,reverse?-2:-1));
          put(reverse?literal(k)+' '+symbol+' '+read(c):read(b)+' '+symbol+' '+literal(k));
        }
        else if(['NOT','MINUS','LENGTH'].includes(op))put(({NOT:'not ',MINUS:'-',LENGTH:'#'})[op]+read(b));
        else if(op==='CONCAT'){
          check(b<c,'concat range');
          put(Array.from({length:c-b+1},(_,j)=>read(b+j)).join(' .. '));
        }else if(op==='NAMECALL'){
          const call=ops[++i],key=literal(k).slice(1,-1);
          check(call?.[4]==='CALL'&&call[5]===a&&!targets.has(i)&&
            (call[6]===0||call[6]>=2)&&identifier(k),'method call');
          callResult(call[7]-1,read(b)+':'+key+'('+args(a+2,call[6]?call[6]-2:-1)+')');
        }else if(op==='CALL'){
          const call=read(a,true)+'('+args(a+1,b-1)+')';
          // An unparenthesized final argument would forward all results.
          if(fold.has(i))put(ops[fold.get(i)][4]==='CALL'?'('+call+')':call);
          else{
            const site=id+'/'+p;
            callResult(c-1,call);
            if(c===2&&dynamic?.sites?.has(site)){
              const row=lines.at(-1);
              if(row.text.endsWith(' = '+call))stringSites.set(site,{row,prefix:row.text.slice(0,-call.length)});
            }
          }
        }else if(op==='GETVARARGS'){
          check(f.vararg&&b!==1,'varargs');
          result(a,b-1,'...');
        }else if(op==='RETURN'){
          const v=args(a,b-1),s='return'+(v?' '+v:'');
          statement(i+1===end||ends.at(-1)===i+1?s:'do '+s+' end');defined=null;
        }else if(op==='CLOSURE'){
          const values=[];
          while(ops[i+1]?.[4]==='capture'){
            const v=ops[++i][5]-1,r=v&255;
            if(v>=512){
              check(r<f.up.length,'capture upvalue');
              values.push({value:up(r),ref:captures[r].ref,direct:captures[r].direct});
            }else if(v>=256){
              if(r!==a)read(r);
              values.push({value:name(r),ref:true,direct:direct.has(r)?name(r):undefined});
            }else values.push({value:r===a?null:read(r),ref:false});
          }
          // Reserve space for guards in each enclosing range, the escape
          // target and compiler temporaries. Old plans lack a stack bound.
          const room=f.stack==null?5:Math.max(0,190-f.stack-loopSlots-nesting);
          procedure(d,level+1,write(a),values,room);
        }else if(op==='CLOSEUPVALS'){
          if(!pack)for(const r of cells)if(r>=a&&!direct.has(r))emit(name(r)+' = {'+slot(r)+'}');
        }else check(false,'unsupported instruction');
      }
      finish();endBranches(end);
      check(!ends.length,'branch boundary');
      if(needJump)lines.splice(at,0,{text:pad+'local jump = 0',line:0});
      check(!pack,'dangling results');
      return {escapes,repeatTest};
    }
    check(!range(0,ops.length,-1,0).escapes.size,'loop escape');
    check(!deferred.size,'dangling expression');
    const locals=[...named].filter(r=>r>=f.params).sort((a,b)=>a-b).map(name);
    if(needsEscape)locals.push('escapePC');
    const declarations=[];
    for(let i=0;i<locals.length;i+=14)
      declarations.push({text:indent+'local '+locals.slice(i,i+14).join(', '),line:0});
    lines.splice(decl,0,...declarations);
    if(level){
      close();
      // NEWCLOSURE assigns the destination before capturing itself by value.
      captures.forEach(({value},j)=>{if(value===null)emit(up(j)+' = '+destination);});
      if(binds)close();
    }
    sourceLine=parentLine;
  }
  procedure(root,0,null,[]);
  // A global in a deeper closure could be shadowed by an ancestor's
  // inferred local. Retry without aliases instead of rewriting Lua text.
  if(naming&&[...inferred].some(s=>globals.has(s)))return recoverProgram(plan,index,optimization,false,execution,dynamic);
  // Compiler IDs can have gaps. Every declared child is checked in load().
  check(index?[...index.ids()].every(id=>(!index.loaded&&id>root)||used.has(id)||strings.elided.has(id)):used.size===plan.functions.length,'unlinked functions');
  const text=lines.map(x=>x.text).join('\n');
  check(text.length<=limit,'program size');
  const layout=programLayout(lines,limit);
  stats.returnLinks=0;
  for(const c of calls){
    c.returns=returns.get(c.callee);
    if(c.results===0)continue;
    c.origins=c.returns.map(exit=>{
      const values=(exit.sources??[]).slice(0,c.results??16).map(source=>
        source?.proto===c.callee&&source.parameter!=null?c.args[source.parameter]??source:source);
      return {pc:exit.pc,values,forwarded:exit.forwarded};
    });
    if(c.origins.some(x=>x.forwarded!=null||x.values.some(Boolean)))stats.returnLinks++;
  }
  // Resolve against this exact primary archive. Older archives and loaded
  // chunks can reuse PCs. Require matching bytecode and tuple arities.
  const runtimeCalls=[],runtimeLinks=[],targets=new Map();
  if(dynamic){
    const byFunction=new Map();
    function instruction(id,pc){
      if(!used.has(id))return;
      if(!byFunction.has(id))byFunction.set(id,new Map(peek(id).ops.map(op=>[op[0],op])));
      return byFunction.get(id).get(pc);
    }
    const examples=new Map();
    for(const c of dynamic.calls){
      const call=instruction(c.proto,c.pc),ret=instruction(c.target,c.ret);
      if(!call||!['CALL','CALLFB'].includes(call[4])||ret?.[4]!=='RETURN'||
         (call[6]&&call[6]!==c.argc+1)||(ret[6]&&ret[6]!==c.retc+1))continue;
      const key=c.proto+'/'+c.pc+'/'+c.target;
      const site=c.proto+'/'+c.pc;
      if(!targets.has(site))targets.set(site,new Set());
      targets.get(site).add(c.target);
      if(!examples.has(key))examples.set(key,[]);
      examples.get(key).push(c);
      runtimeCalls.push(c);
    }
    for(const c of calls){
      const values=examples.get(c.proto+'/'+c.pc+'/'+c.callee);
      if(values)c.examples=values;
    }
    const matches=x=>{
      const op=instruction(x.proto,x.pc);
      if(!op)return false;
      if(x.kind==='S'||x.kind==='U')return op[4]===(x.kind==='U'?'GETUPVAL':'SETUPVAL')&&String(op[6])===x.key;
      return x.kind==='R'?/^GETTABLE(KS|N)?$/.test(op[4]):/^(SETTABLE(KS|N)?|SETLIST)$/.test(op[4]);
    };
    for(const x of dynamic.links)if(matches(x)&&matches(x.source))runtimeLinks.push(x);
  }
  // Only project values from this exact primary archive. Repeated calls
  // with different answers stay calls; show their distinct results together.
  // This layout is a trace reading aid, never the replay or optimizer input.
  let decoded;
  stats.decodedSites=stats.decodedFields=stats.stringSets=0;
  if(runtimeCalls.length&&stringSites.size){
    const groups=new Map();
    for(const c of runtimeCalls){
      const key=c.proto+'/'+c.pc;
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push(c);
    }
    const replacements=new Map();
    for(const [key,site] of stringSites){
      const examples=groups.get(key);
      if(!examples||examples.length!==dynamic.sites.get(key)?.examples.length||
         examples.some(c=>c.retc!==1||!/^"[a-zA-Z0-9_ .:/-]{1,40}"$/.test(c.results[0])))continue;
      const values=[...new Set(examples.slice().sort((a,b)=>a.tick-b.tick).map(c=>c.results[0]))];
      if(values.length===1){
        const value=values[0];
        if(site.receiver){
          const field=identifier(value)?'.'+value.slice(1,-1):'['+value+']';
          replacements.set(site.row,site.prefix+site.receiver+field);
          stats.decodedFields++;
        }else replacements.set(site.row,site.prefix+value);
        stats.decodedSites++;
      }else{
        replacements.set(site.row,site.row.text+'  -- observed: '+values.slice(0,32).join(', ')+(values.length>32?' …':''));
        stats.stringSets++;
      }
    }
    if(replacements.size){
      const view=lines.map(row=>replacements.get(row)??row.text).join('\n');
      if(view.length<=limit)decoded='-- Sampled string values only. Calls and their side effects may be omitted.\n'+view;
    }
  }
  stats.runtimeCalls=runtimeCalls.length;
  stats.runtimeLinks=runtimeLinks.length;
  const evidence=recordedResults(visitedCalls,peek);
  stats.pathReturns=evidence.length;
  return {text,...layout,functions:used.size,sites,loops,guards,inlined,alternatives,conditions,stats,calls,paths,fields,hints,keyExpressions,loopKeys,evidence,
    decoded,runtimeCalls,runtimeLinks,...refs.finish(used,targets),summaries:[...summaries.values()]};
}

// Preserve the failed whole program and offer a separate entry point for
// a returned module. Accept only a direct, observed producer followed by
// a terminal zero-argument or vararg call. Never guess a method to invoke.
function returnedTableProgram(index,program,site){
  if(!index||index.prior||!program||program.prior||index.root!==site?.proto||
     site.operation!=='call'||site.operand!=='plain_table'||site.definition!=='call_result'||
     site.returned_by?.count!==1||site.returned_by.copies||!(site.function_entries>0))return;
  const get=(id,pc)=>{
    return index.block(id,pc,false).ops.find(op=>op[0]===pc);
  };
  const r=site.register,at=site.proto;
  const origin=get(site.returned_by.proto,site.returned_by.pc);
  const producer=get(at,site.definition_pc);
  if(origin?.[4]!=='RETURN'||!origin[2]||producer?.[4]!=='CALL'||producer[2]!==1||
     producer[5]!==r||producer[7]!==2)return;
  const next=get(at,producer[1]),spread=next?.[4]==='GETVARARGS';
  if(spread&&(next[5]!==r+1||next[6]!==0||next[2]!==1))return;
  const call=spread?get(at,next[1]):next;
  if(call?.[0]!==site.pc||call[4]!=='CALL'||call[5]!==r||call[6]!==Number(!spread)||
     call[7]!==0||call[2]!==1)return;
  const ret=get(at,call[1]);
  if(ret?.[4]!=='RETURN'||ret[5]!==r||ret[6]!==0||ret[2]!==0||ret[1]!==index.info(at).words)return;
  const end='return r'+r, suffix=end+(spread?'(...)':'()');
  if(!program.text.endsWith('\n'+suffix))return;
  const change=code=>code.slice(0,-suffix.length)+end;
  const replay=program.replay?.endsWith(suffix)?change(program.replay):undefined;
  return {text:change(program.text),replay,entry:at,pc:call[0],
    functions:program.functions,tableEntries:site.table_entries,methods:site.function_entries};
}

// Lua exposes source locations in errors. Keep an alternative layout
// derived from the same statements, changing only whitespace between them.
function programLayout(lines,limit){
  let at=1,matched=0,late=0;
  const parts=[];
  for(const {text,line} of lines){
    if(line>limit||!Number.isSafeInteger(line))return {};
    if(line>0){
      if(line<at)late++;
      else matched++;
    }
    if(line>at){parts.push('\n'.repeat(line-at));at=line;}
    else if(parts.length)parts.push(' ');
    parts.push(text.trimStart());
  }
  const replay=parts.join('');
  return matched&&replay.length<=limit?{replay,mappedLines:matched,shiftedLines:late}:{};
}
