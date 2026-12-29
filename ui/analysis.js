// Shared by saved reports, the desktop and tools/analyze.cjs. No DOM or guest execution.
const Analysis=(()=>{
  const integer=Number.isSafeInteger;
  const count=v=>integer(v)&&v>=0;
  const address=(p,i)=>p+'/'+i;
  const list=v=>Array.isArray(v)?v:[];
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
    const location=(line,branch=false)=>{
      const same=byLine.get(line);
      if(!same)return null;
      if(same.length===1&&!branch)return same[0];
      if(!branch)return null;
      const matches=same.filter(x=>['if','elseif','while','for','until'].includes(x.s.kind));
      return matches.length===1?matches[0]:null;
    };
    function site(r){
      if(!count(r.proto)||!count(r.pc)){diagnostic('invalid PC',r.seq);return null;}
      const key=address(r.proto,r.pc);
      if(!bySite.has(key)){
        const match=location(r.line,true);
        const s={id:run+'/'+key,key,line:r.line,sid:match?.s.id??null,number:match?.n,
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
    let render=null,staticOK=null,definitions=null,segments=null;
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
        definitions=traceDefinitions(combined||tail.trace_ir);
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
          if(combined&&blocks.some(b=>b.origin!=='inferred'||b.text.includes('-- static, not observed'))){
            stages.coverage='includes static paths';
            diagnostic('static paths',null,'unobserved statements marked inline');
          }
          if(!blocks.length)throw Error('no statements');
          render={blocks,holes:ir.holes,structures:ir.structures};
          stages.render='candidate';
          if(ir.holes)diagnostic('unobserved regions',null,ir.holes);
        }else diagnostic('incomplete trace IR');
      }catch(e){
        stages.render='failed';
        if(stages.ir==='generated'||e.message==='Undefined register')stages.ir='invalid';
        diagnostic('trace IR',null,e.message);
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
    let indexIR=null;
    if(tail.prior_index_omitted)diagnostic('separate index omitted',null,tail.prior_index_omitted);
    if(tail.ir_index_omitted)diagnostic('instruction index omitted',null,tail.ir_index_omitted);
    if(!invalidRun&&(tail.ir_index||tail.prior_index)){
      try{
        const prior=!tail.ir_index;
        const archive=openTraceIndex(tail.ir_index||tail.prior_index);
        if(segments&&segments.prior===prior&&segments.root!==archive.root)throw Error('root mismatch');
        indexIR={...archive,prior};
        if(!prior||!tail.trace_ir&&!tail.ir_windows)stages.ir=prior?'separate index':'indexed';
        if(archive.opaque)diagnostic('opaque constants',null,archive.opaque);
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
    const mapped=render?.blocks.map((b,i)=>({output:i+1,line:b.row?.line,sid:location(b.row?.line)?.s.id??null,
      type:b.origin==='static'?'STATIC':'INFERRED'}))||[];
    return {run,runtime,linked,partial,stages,diagnostics,evidence,order,visits,detailOrder,sites,blocks,render,definitions,segments,indexIR,related,mapped,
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
