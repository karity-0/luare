// Shared by saved reports, the desktop and tools/analyze.cjs. No DOM or guest execution.
const Analysis=(()=>{
  const integer=Number.isSafeInteger;
  const count=v=>integer(v)&&v>=0;
  const address=(p,i)=>p+'/'+i;
  const list=v=>Array.isArray(v)?v:[];
  // Dense source is split at AST statement boundaries. Luau numbers the
  // nested functions in closing order. Require a complete matching tree
  // before using that order, then align by opcode and *compiled* constants.
  // A runtime number by itself is never a source anchor.
  function compactHints(context,tail,index,hints){
    const functions=context.functions||[],root=index?.root??tail.trace_ir?.root;
    if(!count(root)||root!==functions.length||root>8192)return;
    const statements=context.statements;
    const ends=new Map(),owners=new Map();
    for(const s of statements)if(s.functionBytes)ends.set(s.id,s.functionBytes[1]);
    if(!functions.every(f=>ends.has(f.id))||new Set(ends.values()).size!==root)return;
    [...functions].sort((a,b)=>ends.get(a.id)-ends.get(b.id)).forEach((f,i)=>owners.set(f.id,i));
    owners.set('main',root);
    const src=new Map(),sites=new Map();
    const add=(map,key,val)=>{
      if(!map.has(key))map.set(key,[]);
      map.get(key).push(val);
    };
    const reverse={'<':'>','<=':'>=','>':'<','>=':'<=','==':'==','~=':'~='};
    const signature=(op,n)=>op+':'+Number(n);
    const cmp={JUMPIFNOTEQ:'==',JUMPIFEQ:'~=',JUMPIFNOTLE:'<=',JUMPIFNOTLT:'<',JUMPIFLE:'>',JUMPIFLT:'>='};
    for(const [i,s] of statements.entries()){
      if(!s.bytes||!owners.has(s.function)||s.text.length>1024)continue;
      const prefix=owners.get(s.function)+'/'+s.line+'/';
      const entry={s,n:i+1,span:s.conditions?.[0]?.bytes||s.bytes};
      if(s.kind==='for'){add(src,prefix+'for',entry);continue;}
      if(!['if','elseif','while'].includes(s.kind))continue;
      const m=/^(?:if|elseif|while)\s*(.+?)\s*(?:then|do)$/.exec(s.text);
      if(!m||/\b(?:and|or|not)\b|["'`]/.test(m[1]))continue;
      const x=/^([^<>=~]+)(<=|>=|==|~=|<|>)([^<>=~]+)$/.exec(m[1]);
      if(!x)continue;
      const num=v=>/^-?(?:0[xX][a-fA-F0-9]+|\d+(?:\.\d+)?)$/.test(v.trim())&&Number.isFinite(Number(v));
      const a=num(x[1]),b=num(x[3]);
      if(a===b)continue;
      add(src,prefix+(a?signature(reverse[x[2]],x[1]):signature(x[2],x[3])),entry);
    }
    let budget=160000;
    const scan=(id,ops,prev)=>{
      if(!count(id)||id>root)return;
      for(const x of ops){
        if(--budget<0)break;
        if(!Array.isArray(x)||x.length!==12||!count(x[0])||!count(x[11])){prev=null;continue;}
        const op=x[4],key=address(id,x[0]),prefix=id+'/'+x[11]+'/';
        if(op==='FORNPREP'||op==='FORGPREP'||op==='FORGPREP_NEXT'||op==='FORGPREP_INEXT'){
          add(sites,prefix+'for',{key,loop:address(id,x[0]+1+x[8]-(op==='FORNPREP'?1:0))});
        }else if(typeof op==='string'&&Object.hasOwn(cmp,op)&&prev?.[1]===x[0]&&prev[11]===x[11]){
          const value=prev[4]==='LOADK'?prev[10]:prev[4]==='LOADN'?prev[8]:null;
          if(Number.isFinite(value)&&(prev[5]===x[5]||prev[5]===x[9])){
            const relation=prev[5]===x[5]?reverse[cmp[op]]:cmp[op];
            add(sites,prefix+signature(relation,value),{key});
          }
        }
        prev=x;
      }
      return prev;
    };
    if(index){
      for(const id of index.ids()){
        if(budget<=0)break;
        if(id>root||!index.info(id).observed)continue;
        let pc=0,prev;
        do{
          const page=index.block(id,pc,false);
          prev=scan(id,page.ops,prev);
          pc=page.next;
        }while(pc!==undefined&&budget>0);
      }
    }else{
      const data=tail.static_ir?.root===root?tail.static_ir:tail.trace_ir;
      for(const f of list(data?.functions).slice(0,128))scan(f?.id,list(f?.ops));
    }
    if(budget<0)return;
    for(const [signature,keys] of sites){
      const matches=src.get(signature);
      if(!matches||keys.length!==matches.length)continue;
      if(keys.length>1&&!index&&!tail.static_ir)continue;
      keys.forEach(({key,loop},i)=>{
        const hint={...matches[i],method:loop?'loop scope':'comparison operand'};
        hints.set(key,hint);
        if(loop)hints.set(loop,hint);
      });
    }
  }
  const ops=new Set(('LOADNIL LOADN LOADB MOVE GETUPVAL SETUPVAL GETTABLE SETTABLE GETTABLEN SETTABLEN '+
    'ADD SUB MUL DIV IDIV POW MOD MINUS LENGTH NOT CONCAT AND OR CALL CALLFB RETURN GETVARARGS CAPTURE '+
    'CLOSEUPVALS NEWTABLE DUPTABLE SETLIST JUMP JUMPBACK JUMPIF JUMPIFNOT JUMPIFEQ JUMPIFNOTEQ '+
    'JUMPIFLE JUMPIFNOTLE JUMPIFLT JUMPIFNOTLT FORNPREP FORNLOOP FORGLOOP FORGPREP FORGPREP_NEXT '+
    'FORGPREP_INEXT CLOSURE LOADK GETGLOBAL SETGLOBAL GETTABLEKS SETTABLEKS NAMECALL ADDK SUBK MULK DIVK MODK POWK IDIVK').split(' '));
  function validate(ir,context,plan=null,run=null){
    const check=(ok,msg)=>{if(!ok)throw Error(msg);};
    check(ir?.version===1&&count(ir.root)&&Array.isArray(ir.functions)&&ir.functions.length<=128,'IR header');
    check(!ir.run_id||ir.run_id===run,'run mismatch');
    const ids=new Set(),unseen=[];
    for(const f of ir.functions){
      check(count(f.id)&&f.id<128&&!ids.has(f.id),'function ID');
      ids.add(f.id);
    }
    check(ids.has(ir.root),'missing root');
    let remaining=8192;
    for(const f of ir.functions){
      check(count(f.params)&&f.params<256&&typeof f.vararg==='boolean'&&Array.isArray(f.locals)&&
        f.locals.length<=512&&Array.isArray(f.up)&&f.up.length<=256&&Array.isArray(f.ops)&&
        f.ops.length&&(remaining-=f.ops.length)>=0,'function shape');
      const starts=new Set(),targets=[];
      let pc=0;
      for(const x of f.ops){
        check(Array.isArray(x)&&[4,6,12].includes(x.length)&&x[0]===pc&&
          integer(x[1])&&x[1]>pc&&x[1]<=pc+2&&count(x[2])&&integer(x[3])&&x[3]>=-1,'instruction location');
        starts.add(pc);pc=x[1];
        if(x.length!==12){
          check(!x[2],'missing instruction');
          if(x.length===6){
            check(['jump','back','loop','capture'].includes(x[4])&&count(x[5]),'invalid skeleton');
            if(x[4]!=='capture')targets.push(x[5]);
          }
          continue;
        }
        const [at,,,before,op,a,b,c,d,aux,k,line]=x;
        check(ops.has(op),'unsupported opcode');
        check([a,b,c].every(v=>count(v)&&v<256)&&integer(d)&&count(aux),'register or operand');
        check(integer(line)&&line>=-1&&(!context||line<=context.source.lines),'source location');
        if(/^(JUMP|FOR)/.test(op))targets.push(at+1+d);
        if(/^JUMPIF.+(LT|EQ|LE)$/.test(op))check(aux<256,'comparison register');
        if(op==='CLOSURE'){
          check(count(d)&&d<128,'function reference');
          if(!ids.has(d)){
            check(!plan||plan.functions.some(t=>t.id===d),'missing function');
            unseen.push(d);
          }
        }
        if(op==='GETUPVAL'||op==='SETUPVAL')check(b<f.up.length,'upvalue reference');
        if(op==='CALL'||op==='CALLFB')check(a+b<=256&&a+c<=257,'call register range');
        if(op==='RETURN'||op==='GETVARARGS')check(a+b<=257,'result register range');
        if(op==='LOADB')check(b<=1,'boolean operand');
        check(k==null||Number.isFinite(k)||typeof k==='string','constant type');
      }
      for(const dst of targets)check(starts.has(dst),'branch destination');
      for(const slot of f.locals)check(Array.isArray(slot)&&slot.length===4&&
        count(slot[0])&&slot[0]<256&&count(slot[1])&&count(slot[2])&&slot[1]<=slot[2]&&slot[2]<=pc&&
        typeof slot[3]==='string','local binding');
    }
    return unseen;
  }

  // Compare fields only when a caller supplies an independent oracle.
  function modelDifferences(reference,actual){
    const differences=[];
    for(const [i,x] of reference.entries()){
      const y=actual[i];
      if(!y||x.event!==y.event){differences.push({i,kind:'event order',expected:x.event,actual:y?.event});continue;}
      for(const [key,kind] of Object.entries({scalar_result:'state',result_type:'type',callback:'callback',code:'operation'})){
        if(key in x&&x[key]!==y[key])differences.push({i,kind,expected:x[key],actual:y[key]});
      }
    }
    if(actual.length>reference.length)differences.push({kind:'extra events',i:reference.length});
    return differences;
  }
  // Compare only facts established independently by the operation tape.
  // A matching sample is evidence for that execution, never equivalence.
  // Only literal print/warn arguments and a witnessed top-frame return
  // belong to this one-run projection. Never execute imported event text.
  function observedResult(rows,execution,runtime){
    const end=rows.at(-1),last=execution?.at(-1);
    if(end?.event!=='return'||end.summary_partial||rows[0]?.event!=='start')return null;
    const token=/(?:true|false|nil|-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?|"(?:[^"\\\x00-\x1f\u2028\u2029]|\\(?:[nrt"\\]|\d{3}))*")/y;
    function literals(text){
      const args=[];
      let i=0;
      while(i<text.length){
        token.lastIndex=i;
        const m=token.exec(text);
        if(!m||args.length>=64||m[0].length>2048)return null;
        args.push(m[0]);i=token.lastIndex;
        if(i===text.length)break;
        if(text.slice(i,i+2)!==', '||i+2>=text.length)return null;
        i+=2;
      }
      return args;
    }
    let remaining=64000,other=0;
    const lines=[];
    for(const r of rows){
      if(r.event!=='output'){
        if(['blocked','call','write','read','table_write','task_schedule','source_load','dump','protected_error','raised'].includes(r.event))other++;
        continue;
      }
      if(r.clipped||r.sample_limit||typeof r.code!=='string'||(remaining-=r.code.length)<0||lines.length>=512)return null;
      const match=/^(print|warn)\((.*)\)$/.exec(r.code);
      if(!match)return null;
      const args=literals(match[2]);
      if(!args)return null;
      lines.push({seq:r.seq,text:match[1]+'('+args.join(', ')+')'});
    }
    let result=null;
    if(runtime==='lua53'&&end.return_count===0)result=[];
    if(last?.kind==='return'&&last.depth===1&&last.thread===1&&last.tick===end.detail_trace?.steps&&
       last.args.length<13&&(end.trace_ir?.root==null||last.proto===end.trace_ir.root)){
      const args=last.args.map(a=>typeof a==='number'?execution[a]?.result?.[0]:a);
      if(args.every(v=>typeof v==='string'&&literals(v)?.length===1))result=args;
    }
    if(!lines.length&&(!result||!result.length))return null;
    return {lines,result,other};
  }

  function checkRecovery(ir,execution){
    const conflicts=[],returns=new Map();
    let checked=0;
    function scan(body){
      for(const s of body){
        if(s.kind==='return')returns.set(address(s.site.proto,s.site.pc),s);
        if(s.body)scan(s.body);
        if(s.other)scan(s.other);
      }
    }
    scan(ir.root.body);
    for(const v of ir.values)if(v.kind==='function')scan(v.body);
    for(const o of execution?.slice(1)||[]){
      if(o.kind!=='return'||!o.args||o.args.length>=13)continue;
      const s=returns.get(address(o.proto,o.pc));
      if(!s)continue;
      const last=s.args.at(-1);
      if(last&&!last.single&&['varargs','call'].includes(last.kind))continue;
      checked++;
      const mismatch=message=>{
        if(conflicts.length<32)conflicts.push({proto:o.proto,pc:o.pc,tick:o.tick,message});
      };
      if(s.args.length!==o.args.length){
        mismatch('Expected '+s.args.length+' return values, observed '+o.args.length);
        continue;
      }
      s.args.forEach((v,i)=>{
        if(v.kind!=='literal')return;
        const arg=o.args[i],value=typeof arg==='number'?execution[arg]?.result?.[0]:arg;
        if(typeof value!=='string'||! /^(true|false|nil|-?\d+)$/.test(value))return;
        if(typeof v.value==='number'&&Number(value)===v.value)return;
        if(String(v.value)!==value)mismatch('Return '+(i+1)+' · expected '+v.value+', observed '+value);
      });
    }
    return {checked,conflicts};
  }
  function inspect(rows,context=null,index=1){
    const head=rows[0]||{},tail=rows.at(-1)||{},session=context?.session||'import';
    const run=session+'/'+index, runtime=head.runtime||(/^-- Lua 5\.3/.test(head.code)?'lua53':
      tail.trace_ir||tail.ir_index||tail.ir_windows||tail.prior_windows||head.optimization!=null?'luau':'unknown');
    const diagnostics=[],evidence=[],order=[],sites=[],blocks=Object.create(null);
    const byLine=new Map(),bySite=new Map(),seen=new Set(),seenLines=new Set();
    const diagnostic=(kind,at=null,detail='',type='UNRESOLVED')=>{
      if(diagnostics.length<512)diagnostics.push({kind,at,detail,type,run});
      else if(diagnostics.length===512)diagnostics.push({kind:'more diagnostics omitted',run,type:'UNRESOLVED'});
    };
    const conflict=(kind,r,detail)=>diagnostic(kind,r?.seq??null,detail,'CONFLICTING');
    const linked=!!context&&head.source_sha256===context.source.hash&&
      (head.source_version==null||head.source_version===context.source.version);
    if(context&&!linked){
      if(head.source_sha256)conflict('source mismatch',head);
      else diagnostic('unbound source');
    }
    const statements=linked?context.statements:[];
    for(const [i,s] of statements.entries()){
      if(!byLine.has(s.line))byLine.set(s.line,[]);
      byLine.get(s.line).push({s,n:i+1});
      if(!blocks[s.block])blocks[s.block]={visited:false,steps:0,sites:[],partial:false};
    }
    const validLine=l=>integer(l)&&l>0&&(!linked||l<=context.source.lines);
    // Match sites in instruction order within one function. There may be
    // several independent conditions on one physical line. Equal numbers
    // of AST guards and bytecode tests allow an ordered match.
    const siteHints=new Map(),opBySite=new Map(),groups=new Map();
    const dense=linked&&statements.length>64&&[...byLine.values()].some(a=>a.length>32);
    let primaryIndex;
    if(dense){
      try{
        if(tail.ir_index)primaryIndex=openTraceIndex(tail.ir_index);
        compactHints(context,tail,primaryIndex,siteHints);
      }catch{siteHints.clear();}
    }
    let hintBudget=8192;
    if(linked)for(const f of list(tail.trace_ir?.functions).slice(0,128)){
      if(!count(f?.id))continue;
      for(const x of list(f.ops)){
        if(--hintBudget<0)break;
        if(!Array.isArray(x)||!x[2]||typeof x[4]!=='string')continue;
        const key=address(f.id,x[0]),op=x[4];
        opBySite.set(key,x);
      if(dense||!/^(JUMPIF|FOR.*PREP)/.test(op))continue;
        const group=f.id+'/'+x[11]+'/'+(op.startsWith('FOR')?'for':'condition');
        if(!groups.has(group))groups.set(group,[]);
        groups.get(group).push(key);
      }
    }
    let matchBudget=100000;
    for(const [group,keys] of groups){
      const [proto,line,family]=group.split('/');
      const entries=byLine.get(Number(line))||[];
      if((matchBudget-=entries.length)<0)break;
      const matches=entries.flatMap(p=>list(p.s.conditions).filter(c=>c.family===family).map(c=>({...p,span:c.bytes})));
      // Nested comparisons produce their result before the parent test.
      matches.sort((a,b)=>a.span[1]-b.span[1]||b.span[0]-a.span[0]);
      if(keys.length===matches.length)keys.forEach((key,i)=>siteHints.set(key,matches[i]));
      if(family==='for')for(const key of keys){
        const x=opBySite.get(key),end=x[0]+1+x[8]-(x[4]==='FORNPREP'?1:0);
        const loop=address(proto,end);
        if(siteHints.has(key)&&opBySite.get(loop)?.[4]?.endsWith('LOOP'))siteHints.set(loop,siteHints.get(key));
      }
    }
    const location=(line,branch=false,key=null)=>{
      const same=byLine.get(line);
      if(!same)return null;
      const hint=siteHints.get(key);
      if(hint?.s.line===line)return hint;
      if(same.length===1&&!branch)return same[0];
      if(!branch)return null;
      if(dense&&same.length>32)return null;
      if((matchBudget-=same.length)<0)return null;
      const op=opBySite.get(key)?.[4]||'';
      const matches=same.filter(x=>op.startsWith('FOR')?x.s.kind==='for':
        op==='JUMPBACK'?['while','until'].includes(x.s.kind):
        ['if','elseif','while','until'].includes(x.s.kind)||(!op&&x.s.kind==='for')||
        list(x.s.conditions).some(c=>c.family==='condition'));
      return matches.length===1?matches[0]:null;
    };
    function site(r){
      if(!count(r.proto)||!count(r.pc)){diagnostic('invalid PC',r.seq);return null;}
      const key=address(r.proto,r.pc);
      if(!bySite.has(key)){
        const match=location(r.line,true,key);
        const s={id:run+'/'+key,key,line:r.line,sid:match?.s.id??null,number:match?.n,
          bytes:match?.span||match?.s.bytes||null,method:match?.method,
          candidates:match?[]:(byLine.get(r.line)||[]).slice(0,12).map(x=>x.s.id),
          samples:0,total:null,omitted:null,jumps:0,passes:0,unknown:0,observed:[],sampled:false,
          jumpSamples:0,passSamples:0,possible:[],evidence:['OBSERVED']};
        bySite.set(key,s);sites.push(s);
        if(match){
          const b=blocks[match.s.block];b.visited=true;b.sites.push(key);
          s.evidence.push('INFERRED');
        }
      }
      const s=bySite.get(key);
      if(s.line!==r.line)conflict('site line conflict',r,key);
      return s;
    }
    function summary(r){
      const s=site(r);
      if(!s)return;
      if(s.total!==null||![r.jumps,r.passes,r.unknown].every(count)||
         !count(r.jumps+r.passes+r.unknown)){conflict('count conflict',r,s.key);return;}
      Object.assign(s,{total:r.jumps+r.passes+r.unknown,jumps:r.jumps,passes:r.passes,unknown:r.unknown,
        jumpLine:r.jump_line,passLine:r.pass_line,possible:[r.target,r.fallthrough].filter(count)});
      for(const [n,pc] of [[r.jumps,r.target],[r.passes,r.fallthrough]]){
        if(n>0&&count(pc)&&!s.observed.includes(pc))s.observed.push(pc);
      }
    }
    let previous=0,unscoped=false,invalidRun=false;
    const actions=[],lines=new Map(),modeledIDs=new Set(),visits=[];
    const visit=(seq,line,suffix='')=>{
      const p=location(line);
      if(p)visits.push({seq,sid:p.s.id,line,label:'<'+p.n+suffix+'>'});
    };
    for(const [pos,r] of rows.entries()){
      if(r.run_id&&head.run_id!==r.run_id){conflict('run mismatch',r);invalidRun=true;continue;}
      if(count(r.seq)){
        if(seen.has(r.seq)){conflict('duplicate event',r);continue;}
        if(r.seq!==previous+1)diagnostic(r.seq<previous?'out of order':'missing event',r.seq);
        previous=r.seq;seen.add(r.seq);
      }
      if(r.line!=null&&(!integer(r.line)||r.line< -1||r.line>0&&!validLine(r.line))){
        diagnostic('invalid line',r.seq);continue;
      }
      const usesModel=list(r.inputs).some(id=>modeledIDs.has(id));
      if(usesModel&&count(r.seq))modeledIDs.add(r.seq);
      if(usesModel||r.inputs_partial){
        evidence.push({run,engine:runtime,type:usesModel?'MODELED':'UNRESOLVED',event:r.event,
          at:r.seq,line:r.line,inputs:r.inputs,code:r.code,missing:!!r.inputs_partial});
        if(r.inputs_partial)diagnostic('partial dependencies',r.seq);
      }
      if(r.event==='condition'){
        const s=site(r);
        if(!s)continue;
        const value=typeof r.result==='boolean'?r.result:null;
        const jumped=value!==null&&typeof r.jump_when_true==='boolean'?value===r.jump_when_true:null;
        const dst=jumped===null?null:jumped?r.target:r.fallthrough;
        if(count(dst)&&r.destination!==dst)conflict('branch conflict',r,s.key);
        if(jumped===true)s.jumpSamples++;
        if(jumped===false)s.passSamples++;
        s.samples++;
        if(usesModel&&!s.evidence.includes('MODELED'))s.evidence.push('MODELED');
        if(count(r.destination)&&!s.observed.includes(r.destination))s.observed.push(r.destination);
        if(!count(r.destination)||value===null)diagnostic('unknown outcome',r.seq,s.key);
        const label='<'+(s.number??('pc '+s.key))+'-'+(value===null?'?':value?'T':'F')+'>';
        visits.push({seq:r.seq,sid:s.sid,line:s.line,label});
        order.push({label,id:s.id,key:s.key,sid:s.sid,line:s.line,seq:r.seq??pos+1,
                    thread:r.thread,visit:s.samples,result:value,destination:r.destination});
      }else if(r.event==='branch_summary')summary(r);
      else if(r.event==='condition_limit'){
        if(count(r.pc)&&count(r.proto)){const s=site(r);if(s)s.sampled=true;}
        else unscoped=true;
        diagnostic('comparison sampling',r.seq);
      }else if((r.event==='line_summary'||r.event==='step')&&validLine(r.line)){
        const v=lines.get(r.line)||{summary:0,steps:0};
        if(r.event==='step'){v.steps++;visit(r.seq,r.line);}else if(count(r.steps))v.summary+=r.steps;
        lines.set(r.line,v);
      }
      if(['call','read','write','output','return','error','blocked','callback_error','task_error','source_load'].includes(r.event)){
        const modeled=['read','write','call','blocked'].includes(r.event);
        const fact={type:modeled?'MODELED':'OBSERVED',run,engine:runtime,at:r.seq??pos+1,
          line:r.line,sid:location(r.line)?.s.id??null,event:r.event,code:r.code};
        if(modeled&&count(r.seq))modeledIDs.add(r.seq);
        if(!usesModel&&!r.inputs_partial)evidence.push(fact);
        actions.push(fact);
        if(r.event==='output'||r.event==='write'||r.event==='call')visit(r.seq,r.line);
        if(modeled&&r.scalar_result==='nil')diagnostic('modeled nil',r.seq,r.code,'MODELED');
        if(r.event==='call'&&r.requested_results>0&&r.scalar_result===undefined&&r.external)
          diagnostic('opaque return',r.seq,r.code,'MODELED');
        if(r.event==='blocked'||r.event.endsWith('error'))diagnostic(r.event,r.seq,r.code);
        if(modeled&&/placeholder|opaque|unsupported|unknown member/i.test(r.code))diagnostic('placeholder or unsupported',r.seq,r.code);
        if(modeled&&/(?:modeled:|=)\s*nil\b/.test(r.code))diagnostic('modeled nil',r.seq,r.code,'MODELED');
      }
      if(r.sample_limit||r.clipped)diagnostic('sample limit',r.seq,r.event);
    }
    for(const item of list(tail.comparison_sites).slice(0,4096)){
      if(!Array.isArray(item)||item.length!==7){diagnostic('invalid comparison counts');continue;}
      const [proto,pc,line,target,jumps,passes,unknown]=item;
      summary({proto,pc,line,target,fallthrough:pc+2,jumps,passes,unknown});
    }
    for(const [line,v] of lines){
      const p=location(line);
      if(!p){for(const x of byLine.get(line)||[])blocks[x.s.block].partial=true;continue;}
      const b=blocks[p.s.block];b.steps+=v.summary||v.steps;b.visited=b.visited||b.steps>0;
    }
    for(const s of sites){
      if(s.total!==null){
        if(s.total<s.samples||s.jumps<s.jumpSamples||s.passes<s.passSamples||
           s.observed.some(pc=>s.possible.length===2&&!s.possible.includes(pc)))conflict('count conflict',null,s.key);
        else s.omitted=s.total-s.samples;
      }
      s.sampled||=s.omitted>0||unscoped&&s.total===null;
      if(s.sampled||s.unknown)diagnostic('incomplete branch detail',null,s.key);
      if(linked&&!s.sid)diagnostic('ambiguous source branch',null,s.key);
    }
    for(const s of Object.values(blocks))s.partial ||= s.sites.some(k=>bySite.get(k).sampled||bySite.get(k).unknown);
    if(head.event!=='start')diagnostic('missing header');
    if(!['return','error','limit','suspended'].includes(tail.event))diagnostic('interrupted');
    if(tail.event==='limit'||tail.event==='suspended')diagnostic(tail.event,tail.seq,tail.reason||tail.code);
    if(tail.summary_partial||tail.comparison_unindexed)diagnostic('partial summary',null,tail.summary_skipped??tail.comparison_unindexed);
    if(head.effects_only||head.compact)diagnostic('reduced instrumentation');
    let detailOrder=[],execution=null;
    if(tail.detail_trace){
      const decoded=decodeExecution(rows);
      if(decoded.invalid||!decoded.recognized)diagnostic('invalid detail references');
      else{
        execution=decoded.ops;
        if(decoded.sampled)diagnostic('detail window clipped');
        for(const op of decoded.ops.slice(1)){
          if(op.kind!=='if'&&op.kind!=='loop')continue;
          const key=address(op.proto,op.pc),s=bySite.get(key);
          detailOrder.push({key,tick:op.tick,line:op.line,thread:op.thread,kind:op.kind,
            destination:op.edge,result:op.result,sid:s?.sid??null});
          if(s)s.operationSamples=(s.operationSamples||0)+1;
        }
      }
    }
    if(tail.vm_ir?.partial||tail.vm_ir?.windows?.length)diagnostic('VM window');
    if(tail.vm_ir?.activity_windows?.length)diagnostic('activity windows');
    if(head.opaque_geometry)diagnostic('opaque geometry',null,'geometry results are modeled','MODELED');
    if(tail.unmodeled_register_resets)diagnostic('unmodeled registers');
    if(tail.branch_window?.length)diagnostic('branch suffix only');
    if(head.exploration_stop)diagnostic('exploration stopped',null,head.exploration_stop);
    const stages={analysis:'observed',ir:'absent',static:'absent',vm:'absent',render:'unavailable',
      syntax:'not tested',behavior:'not tested'};
    let render=null,staticOK=null,definitions=null,segments=null,parts=null,recoveryData=null,checks=null;
    if(tail.static_ir){
      try{validate(tail.static_ir,linked?context:null,null,head.run_id);staticOK=tail.static_ir;stages.static='validated';}
      catch(e){diagnostic('static IR',null,e.message);stages.static='invalid';}
    }
    if(tail.trace_ir){
      stages.ir='generated';
      try{
        if(invalidRun)throw Error('run mismatch');
        const unseen=validate(tail.trace_ir,linked?context:null,staticOK,head.run_id);
        if(unseen.length)diagnostic('unobserved closure',null,unseen.join(','));
        let combined=null;
        if(staticOK){
          combined=joinTracePlan(tail.trace_ir,staticOK);
          if(!combined){conflict('static instruction conflict',null,'layout or binding mismatch');staticOK=null;}
        }
        stages.ir='validated';
        recoveryData=combined||tail.trace_ir;
        definitions=traceDefinitions(recoveryData);
        if(tail.event==='return'){
          let ir;
          if(combined){
            try{ir=liftTraceIR(combined,'combined');}
            catch(e){diagnostic('static recovery',null,e.message);}
          }
          if(!ir)ir=liftTraceIR(comparisonSlots(tail.trace_ir,staticOK));
          const optimized=optimizeTraceIR(ir);
          stages.optimization=optimized.stats;
          const blocks=renderTraceIR(optimized,rows);
          checks=checkRecovery(optimized,execution);
          for(const issue of checks.conflicts)diagnostic('return conflict',null,
            'ƒ'+issue.proto+' PC '+issue.pc+' · '+issue.message,'CONFLICTING');
          if(combined&&blocks.some(b=>b.origin!=='inferred'||b.text.includes('-- static, not observed'))){
            stages.coverage='includes static paths';
            diagnostic('static paths',null,'unobserved statements marked inline');
          }
          if(!blocks.length)throw Error('no statements');
          render={blocks,holes:ir.holes,structures:ir.structures};
          stages.render=checks.conflicts.length?'conflicting':'candidate';
          if(ir.holes)diagnostic('unobserved regions',null,ir.holes);
        }else diagnostic('incomplete trace IR');
      }catch(e){
        stages.render='failed';
        if(stages.ir==='generated'||e.message==='Undefined register')stages.ir='invalid';
        diagnostic('trace IR',null,e.message+(e.site?' · ƒ'+e.site.proto+' PC '+e.site.pc:''),
          e.conflict?'CONFLICTING':'UNRESOLVED');
      }
      if(!render&&recoveryData){
        parts=recoverTraceParts(recoveryData,rows,recoveryData!==tail.trace_ir);
        if(parts.pieces.length)stages.render='partial';
      }
    }
    if(!tail.trace_ir&&(tail.ir_windows||tail.prior_windows)){
      try{
        if(invalidRun)throw Error('run mismatch');
        const prior=!tail.ir_windows;
        const {definitions:graph,...summary}=inspectWindows(tail.ir_windows||tail.prior_windows,ops,linked?context:null);
        segments={...summary,prior};
        if(prior)segments.definitions=graph;
        else definitions=graph;
        stages.ir=prior?'separate windows':'windowed';
        diagnostic(prior?'IR from separate worker':tail.ir_index?'bounded IR preview':'partial instruction coverage',null,
          summary.pages+' pages, '+summary.evictions+' evictions');
      }catch(e){stages.ir='invalid';diagnostic('IR windows',null,e.message);}
    }
    let indexIR=null,priorParts=null;
    if(tail.prior_index_omitted)diagnostic('separate index omitted',null,tail.prior_index_omitted);
    if(tail.ir_index_omitted)diagnostic('instruction index omitted',null,tail.ir_index_omitted);
    if(!invalidRun&&(tail.ir_index||tail.prior_index)){
      try{
        const prior=!tail.ir_index;
        const archive=primaryIndex||openTraceIndex(tail.ir_index||tail.prior_index);
        if(segments&&segments.prior===prior&&segments.root!==archive.root)throw Error('root mismatch');
        indexIR={...archive,prior};
        if(!prior||!tail.trace_ir&&!tail.ir_windows)stages.ir=prior?'separate index':'indexed';
        if(archive.opaque)diagnostic('opaque constants',null,archive.opaque);
        if(prior&&!tail.trace_ir){
          const preview=liftArchive(archive,rows);
          priorParts=preview.procedures||[];
          if(preview.blocks.length)priorParts.unshift({proto:archive.root,text:preview.blocks.map(b=>b.text).join('\n')});
        }else if(!prior&&!tail.trace_ir){
          const lifted=liftArchive(archive,rows);
          if(!lifted.partial&&tail.event==='return'){
            render=lifted;stages.render='candidate';stages.archiveFunctions=lifted.functions;
            if(render.blocks.some(b=>b.origin!=='inferred'))stages.coverage='includes static paths';
          }else{
            const pieces=lifted.procedures||[];
            if(lifted.blocks.length)pieces.unshift({proto:archive.root,text:lifted.blocks.map(b=>b.text).join('\n')});
            const reason=lifted.reason||'incomplete run';
            if(pieces.length){parts={pieces,failures:[{proto:archive.root,reason}]};stages.render='partial';}
            diagnostic('archive recovery',null,reason);
          }
        }
      }catch(e){diagnostic('instruction index',null,e.message);}
    }
    if(execution&&!invalidRun){
      definitions??={nodes:[],unresolved:[],partial:true};
      const sites=new Map(definitions.nodes.map(n=>[address(n.proto,n.pc),n]));
      definitions.operations=[];
      for(const op of execution.slice(1)){
        const n=sites.get(address(op.proto,op.pc));
        // Different hits at the same bytecode site are separate versions.
        // A partial tape can reference runtime values without a static site.
        const at=n?.hits?n.id:null;
        if(at!==null)(n.instances??=[]).push(op.id);
        definitions.operations.push({id:op.id,at,thread:op.thread,tick:op.tick,
          depth:op.depth,kind:op.kind,args:op.args,observed:op.result,edge:op.edge});
      }
    }
    if(tail.vm_ir){
      try{
        const tape=tail.vm_ir;
        if(tape.run_id&&tape.run_id!==head.run_id)throw Error('run mismatch');
        if(list(tape.windows).length>4||list(tape.activity_windows).length>5||
           ![tape,...list(tape.windows),...list(tape.activity_windows)].every(t=>parseVMTape(t)))
          throw Error('node or window reference');
        stages.vm='validated';
      }catch(e){diagnostic('VM IR',null,e.message);stages.vm='invalid';}
    }
    const attempts=list(tail.exploration?.attempts).slice(0,7);
    const added=list(tail.exploration?.added).slice(0,7);
    const related=[];
    for(const [i,t] of attempts.entries()){
      const fragment=added.find(x=>x?.trial===i+1);
      let partialIR;
      if(fragment?.ir_windows&&!invalidRun){
        try{
          const w=inspectWindows(fragment.ir_windows,ops,linked?context:null);
          partialIR={observed:w.observed,functions:w.functions,hot:w.hot,procedures:w.procedures};
        }catch{diagnostic('invalid trial windows',null,i+1);}
      }
      const trialIndex=fragment?.ir_index||(fragment?.index_coverage&&tail.ir_index?
        {...tail.ir_index,coverageBytes:fragment.index_coverage.coverageBytes,visits:fragment.index_coverage.visits}:null);
      const openIndex=trialIndex&&!invalidRun?()=>openTraceIndex(trialIndex):undefined;
      related.push({id:run+'/trial/'+(i+1),kind:'separate worker',status:t?.status,partialIR,openIndex,
        reason:t?.reason||(fragment?'retained':'no detail saved'),changes:list(t?.changes),
        retained:!!fragment,observations:fragment?.observations,seed:t?.seed,arg:t?.arg,
        profile:t?.profile,conditions:list(t?.conditions).slice(0,32)});
      if(t?.retained!=null&&!!t.retained!==!!fragment)conflict('retention mismatch',null,i+1);
    }
    for(const k of ['effects_retry','compact_retry','prior_compact_retry','approximate_run','opaque_retry']){
      const retry=head[k];
      if(retry)related.push({id:run+'/'+k,kind:k,status:retry.status||String(retry),reason:'retry metadata only'});
    }
    for(const r of rows)if(r.event==='ui_choices'){
      for(const [i,p] of list(r.ui_paths).entries())related.push({id:run+'/input/'+r.seq+'/'+i,kind:'simulated input',
        status:p?.status,reason:p?.clipped?'partial replay':'separate replay',observations:{outputs:list(p?.rows).map(x=>x?.code)}});
      if(r.ui_skipped)diagnostic('unexplored inputs',r.seq,r.ui_skipped);
    }
    if(tail.vm_evidence)diagnostic('separate VM evidence',null,'not joined to primary frames','INFERRED');
    if(head.event==='start'&&runtime==='luau'&&!tail.trace_ir&&!segments&&!indexIR&&!head.effects_only)
      diagnostic('trace IR unavailable');
    const partial=diagnostics.length>0;
    stages.analysis=partial?'partial':'observed';
    const observedOps=new Map();
    for(const op of execution?.slice(1)||[]){
      const key=address(op.proto,op.pc);
      if(!observedOps.has(key))observedOps.set(key,op);
    }
    const sourceByFunction=new Map();
    if(linked&&recoveryData){
      for(const f of recoveryData.functions)for(const x of f.ops)if(x[4]==='CLOSURE'){
        const same=byLine.get(x[11])||[];
        if((matchBudget-=same.length)<0)break;
        const choices=same.filter(v=>v.s.functionBytes);
        if(choices.length===1)sourceByFunction.set(x[8],choices[0].s.id);
      }
    }
    const mapped=render?.blocks.map((b,i)=>{
      const line=b.row?.line,key=address(b.proto,b.pc),all=byLine.get(line)||[];
      let p=location(line),candidates=all;
      const text=b.text.trim().replace(/ -- (static, not observed|includes an unobserved expression)$/,'');
      const head=text.split(/\s+/)[0],owner=sourceByFunction.get(b.proto);
      if(head==='return'&&all.length&&(matchBudget-=all.length)>0){
        const matches=all.flatMap(entry=>list(entry.s.members)
          .filter(m=>m.kind==='return_statement'&&(owner?m.owner===owner:
            b.proto===recoveryData?.root?!m.owner:true))
          .map(m=>({...entry,span:m.bytes})));
        if(matches.length===1)p=matches[0];
      }
      if(!p&&all.length&&(matchBudget-=all.length)>0){
        const compact=t=>t.replace(/"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\s+/g,m=>m.trim()?m:'');
        const same=all.filter(x=>compact(x.s.text)===compact(text));
        const binding=/^(?:local\s+)?(?:function\s+)?([a-zA-Z_]\w*)\s*[,=(.\[]/.exec(text);
        const roles=all.filter(({s})=>head==='return'?/^return\b/.test(s.text)&&(!owner||s.owner===owner):
          head==='break'?s.text==='break':head===s.kind&&head!=='stmt'||
          binding&&compact(s.text).replace(/^local(function)?/,'').startsWith(binding[1])&&
            !/\w/.test(compact(s.text).replace(/^local(function)?/,'')[binding[1].length]||''));
        candidates=same.length?same:roles.length?roles:all;
        p=candidates.length===1?candidates[0]:null;
        if(!p&&!['end','else'].includes(head))p=siteHints.get(key);
      }
      const operation=observedOps.get(key);
      const issue=checks?.conflicts.find(x=>x.proto===b.proto&&x.pc===b.pc);
      return {output:i+1,line,sid:p?.s.id??null,bytes:p?.span||p?.s.bytes||null,
        candidates:p?[]:candidates.slice(0,12).map(x=>x.s.id),proto:b.proto,pc:b.pc,
        tick:operation?.tick,hits:b.hits,issue:issue?.message,
        type:issue?'CONFLICTING':b.origin==='static'?'STATIC':b.origin==='mixed'?'MIXED':
          text.startsWith('-- not observed')?'UNRESOLVED':'INFERRED'};
    })||[];
    const recorded=!invalidRun&&!render?observedResult(rows,execution,runtime):null;
    return {run,runtime,linked,partial,stages,diagnostics,evidence,order,visits,detailOrder,sites,blocks,render,definitions,segments,indexIR,related,mapped,parts,priorParts,checks,observedResult:recorded,
      status:tail.event,stop:tail.exploration?.stop,engine:head.engine_version||'unknown',
      conditions:list(tail.exploration?.primary?.conditions).slice(0,32),
      settings:{profile:head.profile,isolation:head.isolation,optimization:head.optimization,seed:head.replay_seed,
        effects:head.effects_only,compact:head.compact,mode:head.capture_mode},
      usage:{events:rows.length,steps:tail.observed_steps??tail.detail_trace?.steps,ms:head.elapsed_ms},
      counts:{total:tail.comparison_total??(sites.every(s=>s.total!=null)&&sites.length?sites.reduce((n,s)=>n+s.total,0):null),
        retained:order.length,limited:unscoped||sites.some(s=>s.sampled)},
      windows:{recent:list(tail.recent_conditions).length,branches:list(tail.branch_window).length,
        activity:list(tail.vm_ir?.activity_windows).length,detail:tail.detail_trace?.covered},
      source:head.source_sha256,outputs:actions.filter(x=>x.event==='output').map(x=>x.code)};
  }

  function compare(reports,context=null){
    if(!reports.length||reports.length>8)throw Error('Expected 1–8 runs');
    const runs=reports.map((r,i)=>inspect(r,context,i+1)),first=runs[0];
    const ids=new Set();
    let compatible=true;
    for(const [i,r] of runs.entries()){
      const header=reports[i][0],id=header?.run_id;
      const same=typeof r.source==='string'&&/^[a-f0-9]{64}$/.test(r.source)&&r.source===first.source&&
        r.runtime===first.runtime&&r.engine===first.engine&&r.settings.optimization===first.settings.optimization&&
        r.settings.isolation===first.settings.isolation&&header.source_version===reports[0][0]?.source_version&&
        (!context||r.linked)&&(!id||!ids.has(id));
      if(id)ids.add(id);
      compatible&&=same;
      r.changes=[];
      const here=reports[i].at(-1)?.ir_index,base=reports[0].at(-1)?.ir_index;
      if(here?.code!==base?.code||here?.visits!==base?.visits)r.changes.push('instruction index');
      if(!same)r.changes.push('independent identity');
      for(const [key,get] of Object.entries({status:x=>x.status,outputs:x=>x.outputs,
        regions:x=>Object.keys(x.blocks).filter(k=>x.blocks[k].visited),
        summary:x=>x.sites.map(s=>[s.key,s.total,s.jumps,s.passes,s.unknown,s.samples]).sort(),
        order:x=>x.order.map(v=>[v.key,v.destination,v.result]),
        operations:x=>x.detailOrder.map(v=>[v.key,v.destination,v.result]),
        effects:x=>x.evidence.map(v=>[v.event,v.code]),
        omissions:x=>x.diagnostics.map(d=>d.kind),stages:x=>x.stages})){
        if(JSON.stringify(get(r))!==JSON.stringify(get(first)))r.changes.push(key);
      }
    }
    return {compatible,runs,consistent:compatible&&runs.length>1&&runs.every(r=>!r.changes.length)};
  }
  return {inspect,compare,validate,modelDifferences};
})();
