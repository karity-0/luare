(() => {
  const el=id=>document.getElementById(id);
  const list=el('event-list'), preview=el('event-source'), status=el('event-status');
  const check=el('check-luau'), traceButton=el('trace-luau'), save=el('save-events');
  const stop=el('stop-luau');
  let activeRun='';
  const type=el('event-type'), filter=el('event-query');
  const levels=el('code-levels');
  let executionLevel='', dynamicTrace=null;
  const expandDetail=document.createElement('button');
  expandDetail.id='expand-detail';
  expandDetail.hidden=true;
  levels.after(expandDetail);
  let expanded=false,cleanExpanded=false;
  expandDetail.onclick=()=>{
    if(readable){cleanExpanded=!cleanExpanded;readable=false;}
    else{expanded=!expanded;executionLevel='';}
    render();
  };
  const reportOnly=document.body.hasAttribute('data-report-only');
  let selectedEvent=null;
  const sourceLines=reportOnly?[]:originalSource.split(/\r?\n/), byLine=new Map();
  for (const s of reportOnly?[]:statementInfo) if (!byLine.has(s.line)) byLine.set(s.line,s.sid);
  let events=[], sites=[], calls=[], connections=[], imported=false, linked=false;
  check.hidden=traceButton.hidden=el('trace-mode').hidden=reportOnly||!appMode;
  const label=(tag,value)=>{const node=document.createElement(tag);node.textContent=value;return node;};
  function context(line) {
    preview.replaceChildren();
    const formula=row=>{
      if(typeof row?.input_expression!=='string'||!row.input_expression)return '';
      const text=row.input_expression.slice(0,512);
      return (row.key_dependency===true?'Via table key · ':'')+text+(row.expression_partial===true?' [shortened]':'')+(row.inputs_partial===true?' [partial inputs]':'');
    };
    if(Number.isSafeInteger(selectedEvent?.detailStep)){
      const r=selectedEvent;
      preview.append(label('pre','Step '+r.detailStep+' · T'+r.thread+' · ƒ'+r.proto+' pc '+r.pc+' · L'+r.line+'\n'+r.code));
    }
    if(formula(selectedEvent))preview.append(label('pre','Input expression · '+formula(selectedEvent)));
    const flowDetail=outputFlow?.details.get(selectedEvent);
    if(flowDetail)preview.append(label('pre',flowDetail));
    const transfers=selectedEvent?.transfers;
    const tally=x=>Number.isSafeInteger(x)&&x>=0;
    if(transfers&&['writes','loads','arguments','returns','dropped'].every(k=>tally(transfers[k]))){
      const t=transfers;
      preview.append(label('pre','Tracked table writes '+t.writes+' · reads '+t.loads+
        '\nFunction arguments '+t.arguments+' · returns '+t.returns+(t.dropped?' · dropped '+t.dropped:'')));
    }
    if(selectedEvent?.event==='suspended'&&selectedEvent.main_returned===true){
      if(typeof selectedEvent.main_result==='string'&&selectedEvent.main_result)
        preview.append(label('pre','Main returned · '+selectedEvent.main_result.slice(0,512)));
      if(tally(selectedEvent.pending_jobs)&&tally(selectedEvent.background_resumes))
        preview.append(label('pre','Pending jobs '+selectedEvent.pending_jobs+
          ' · background resumes '+selectedEvent.background_resumes));
      const {timer_thread:id,consecutive_waits:waits,timer_interval:interval}=selectedEvent;
      if(tally(id)&&tally(waits)&&Number.isFinite(interval)&&interval>0)
        preview.append(label('pre','Timer T'+id+' · '+waits.toLocaleString()+' consecutive waits · '+
          (interval*1000).toFixed(2)+' ms'));
    }
    if(Array.isArray(selectedEvent?.lookup_sites)){
      const sites=selectedEvent.lookup_sites.slice(0,256).filter(s=>s&&
        ['thread','proto','pc','yes','no','unknown','changes','last','last_change'].every(k=>tally(s[k])));
      sites.sort((a,b)=>b.last-a.last);
      if(sites.length){
        const extra=selectedEvent.ungrouped_lookups;
        const heading='Table key comparisons · '+sites.length+' sites'+(tally(extra)&&extra?' · ungrouped '+extra:'');
        preview.append(label('pre',heading+'\n'+sites.slice(0,8).map(s=>
          'T'+s.thread+' ƒ'+s.proto+' pc '+s.pc+'  true '+s.yes+' · false '+s.no+
          (s.unknown?' · unknown '+s.unknown:'')+(s.changes?' · last change #'+s.last_change:'')).join('\n')));
      }
    }
    const count=selectedEvent?.late_input_count;
    if(Number.isSafeInteger(count)&&count>0&&Array.isArray(selectedEvent.late_inputs)){
      const tail=selectedEvent.late_inputs.slice(-16).filter(row=>formula(row)&&Number.isSafeInteger(row.step));
      preview.append(label('pre','Additional linked tests · '+count+'\n'+tail.map(row=>
        '#'+row.step+'  '+formula(row)+'  →  '+(typeof row.predicate==='string'?row.predicate.slice(0,240):'?')+
        '  →  '+(typeof row.result==='boolean'?String(row.result):'?')).join('\n')));
    }
    const seed=events[0]?.replay_seed;
    if(Number.isSafeInteger(seed) && seed>=0 && ['start','limit'].includes(selectedEvent?.event))
      preview.append(label('pre','Random seed · '+seed));
    function showOperands(title,pair){
      const valid=x=>typeof x==='string' && /^[A-Za-z_][A-Za-z0-9_. ]{0,63}$/.test(x);
      if(!pair || !valid(pair.lhs) || !valid(pair.rhs))return;
      const side=(type,name)=>valid(name)?type+' ('+name+')':type;
      preview.append(label('pre',title+' · Left: '+side(pair.lhs,pair.lhs_builtin)+
        ' · Right: '+side(pair.rhs,pair.rhs_builtin)));
    }
    const tail=callTail(selectedEvent);
    if(tail.length)preview.append(label('pre','Last calls and returns\n'+tail.join('\n')));
    if(selectedEvent?.event==='error' && Array.isArray(selectedEvent.recent_ops))
      showOperands('Last arithmetic operation',selectedEvent.recent_ops.at(-1));
    if(selectedEvent?.event==='limit'){
      const comparisons=events.filter(e=>e.event==='condition');
      if(comparisons.length && events.some(e=>e.event==='condition_limit')){
        const bySeq=new Map(events.map(e=>[e.seq,e]));
        const source=(n,row)=>Number.isSafeInteger(n)&&n>0&&n<row.seq&&
          ['read','call','calculation'].includes(bySeq.get(n)?.event);
        let linked=0,nearby=0;
        for(const row of comparisons){
          if(Array.isArray(row.inputs)&&row.inputs.slice(0,16).some(n=>source(n,row)))linked++;
          else if(Number.isSafeInteger(row.after_event)&&row.after_event>0&&
                  row.after_event<row.seq&&bySeq.has(row.after_event))nearby++;
        }
        const info=document.createElement('details');
        info.append(label('summary','Comparison sample · '+comparisons.length.toLocaleString()+' recorded'));
        info.append(label('pre','Recorded input links · '+linked.toLocaleString()+
          '\nTiming only · '+nearby.toLocaleString()+'\nSome comparisons were omitted.'));
        preview.append(info);
      }
      const q=selectedEvent.scheduler;
      if(q && ['ready','delayed','waiting','returned','yielded','errors'].every(k=>Number.isSafeInteger(q[k]) && q[k]>=0)){
        const info=document.createElement('details');
        info.append(label('summary','Tasks · '+q.ready+' ready · '+q.delayed+' delayed · '+q.waiting+' waiting'));
        info.append(label('pre','Coroutine resumes · '+q.returned+' returned · '+q.yielded+' yielded · '+q.errors+' errors'));
        preview.append(info);
      }
      const showCalls=(title,record,steps)=>{
        const tests=record?.recent_conditions;
        if(Array.isArray(tests) && tests.length>0 && tests.length<=16 &&
           tests.every((t,i)=>t && [steps,t.step,t.thread,t.proto,t.pc,t.depth].every(n=>Number.isSafeInteger(n)&&n>=0) &&
             t.step<steps && t.step>(i?tests[i-1].step:0) && typeof t.result==='boolean' &&
             typeof t.predicate==='string' && t.predicate.length<=128 && !/[\x00-\x1f]/.test(t.predicate))){
          const info=document.createElement('details');
          info.append(label('summary',(record===selectedEvent?'Trace':title)+' · Last comparisons ('+tests.length+')'));
          const latest=record?.last_new_site;
          if(Number.isSafeInteger(latest)&&latest>0&&latest<tests[0].step)
            info.append(label('pre','All displayed comparisons follow the last new instruction site.'));
          info.append(label('pre',tests.map(t=>'#'+t.step+'  T'+t.thread+'  P'+t.proto+':'+t.pc+'  '+t.predicate+' → '+t.result).join('\n')));
          preview.append(info);
        }
        const {vm_depth:depth,protected_count:count,protected_peak:peak,last_protected_step:at}=record||{};
        if([steps,depth,count,peak,at].every(n=>Number.isSafeInteger(n)&&n>=0) && at<=steps && count){
          const info=document.createElement('details');
          const mode=record===selectedEvent?'Trace':title;
          info.append(label('summary',mode+' · '+count.toLocaleString()+' protected errors'));
          info.append(label('pre','Peak error depth '+peak.toLocaleString()+' · stop depth '+depth.toLocaleString()+
            '\n'+(steps-at).toLocaleString()+' steps after last protected error'));
          preview.append(info);
        }
        const {visited_sites:n,last_new_site:last,table_store_ops:w,table_create_ops:t}=record||{};
        if([steps,n,last,w,t].every(Number.isSafeInteger) && n>0 && n<=last && last<=steps &&
           w>=0 && t>=0 && w+t<=steps){
          const info=document.createElement('details');
          info.append(label('summary',(record===selectedEvent?'Trace':'Retry')+' · '+n.toLocaleString()+
            ' instruction sites · last new site at step '+last.toLocaleString()));
          info.append(label('pre',(steps-last).toLocaleString()+' steps since last new site\n'+
            'Table store instructions × '+w.toLocaleString()+' · create × '+t.toLocaleString()));
          const {numeric_store_pairs:pairs,numeric_store_changes:changes,last_numeric_store_change:at,
                 numeric_store_period:period}=record;
          if([pairs,changes,at,period].every(Number.isSafeInteger) && pairs>0 && pairs<=w &&
             changes>=0 && changes<=pairs && at>=changes && at<=steps && period>=0 && period<=2048){
            const repeat=pairs<8192?'':period?' · repeating every '+period.toLocaleString()+' writes':' · no short repeat';
            info.append(label('pre','Numeric array changes '+changes.toLocaleString()+'/'+pairs.toLocaleString()+
              (changes?' · last at step '+at.toLocaleString():'')+repeat));
            const {store_site_period:stride,store_fixed_slots:fixed,store_linear_slots:linear}=record;
            if(pairs>=8192 && [stride,fixed,linear].every(Number.isSafeInteger) &&
               stride>0 && stride<=2048 && fixed>=0 && linear>=0 && fixed+linear<=stride){
              info.append(label('pre','Site and index pattern · '+stride.toLocaleString()+' writes per cycle'+
                '\nValues by position · '+fixed.toLocaleString()+' fixed · '+linear.toLocaleString()+
                ' constant step · '+(stride-fixed-linear).toLocaleString()+' other'+
                '\nLast 8,192 numeric writes across tables'));
              const {store_pattern_start:start,store_pattern_previous:previous,store_pattern_count:n}=record;
              if([start,previous,n].every(tally)&&start>previous&&start<=steps&&n>=8192&&n<=pairs){
                info.append(label('pre','Current pattern from step '+start.toLocaleString()+
                  ' · '+n.toLocaleString()+' numeric writes · '+Math.floor(n/stride).toLocaleString()+' full cycles'+
                  (previous?'\nPrevious numeric write at step '+previous.toLocaleString():'') ));
              }
            }
          }
          preview.append(info);
        }
        if(!Array.isArray(record?.recent_builtins)||!Number.isSafeInteger(steps))return;
        const rows=record.recent_builtins.slice(0,16).filter(x=>
          x && typeof x.name==='string' && /^[A-Za-z_][A-Za-z0-9_.]{0,71}$/.test(x.name) &&
          Number.isSafeInteger(x.calls) && Number.isSafeInteger(x.last_step) &&
          x.calls>0 && x.calls<=x.last_step && x.last_step<=steps);
        if(!rows.length)return;
        const box=document.createElement('details');
        box.append(label('summary',title+' · '+rows[0].name+' at step '+rows[0].last_step.toLocaleString()));
        box.append(label('pre',rows.map(x=>{
          let line=x.name+' × '+x.calls.toLocaleString()+' · last step '+x.last_step.toLocaleString();
          const {compared_writes:checked,changed_writes:changed,last_changed_write:at}=x;
          if(x.name.startsWith('buffer.write') && [checked,changed,at].every(Number.isSafeInteger) &&
             checked>0 && checked<=x.calls && changed>=0 && changed<=checked && at>=changed && at<=x.last_step)
            line+='\n  Writes with different bytes '+changed.toLocaleString()+'/'+checked.toLocaleString()+
              (changed?' · last at step '+at.toLocaleString():'');
          const {block_low:lo,block_high:hi,block_count:n,block_adjacent:adj,range_calls:count}=x;
          if(!x.name.startsWith('buffer.') || ![lo,hi,n,adj,count].every(Number.isSafeInteger) ||
             lo<0 || hi<lo || n<2 || n>4096 || adj<0 || adj>=n || count<n || count>x.calls)return line;
          const range=line+'\n  Last '+n.toLocaleString()+' offsets across buffers · '+
            lo.toLocaleString()+'–'+hi.toLocaleString()+' · sequential '+adj+'/'+(n-1);
          const {distinct_offsets:d,untracked_offsets:u,last_new_offset:last,block_new_offsets:newCount}=x;
          if(![d,u,last,newCount].every(Number.isSafeInteger) || u!==0 || d<1 || d>Math.min(count,1048576) ||
             newCount<0 || newCount>Math.min(n,d) || last<d || last>x.last_step)return range;
          return range+' · first visits '+newCount.toLocaleString()+
            '\n  Distinct offsets '+d.toLocaleString()+' · last new offset at step '+last.toLocaleString();
        }).join('\n')));
        preview.append(box);
      };
      showCalls('Direct built-ins',selectedEvent,selectedEvent.observed_steps);
      const retry=events[0]?.effects_retry;
      if(retry?.status==='error' && !events[0]?.effects_only){
        if(typeof retry.reason==='string')preview.append(label('pre','Retry · '+retry.reason.slice(0,160)));
        showOperands('Retry operands',retry.operands);
      }
      const after=retry?.calls_after_error, last=retry?.last_call;
      if(!events[0]?.effects_only && Number.isSafeInteger(after) && after>0 && after<=20000 && last){
        const method=typeof last.method==='string' && /^[A-Za-z_][A-Za-z_0-9]{0,63}$/.test(last.method)
          ? ' · '+last.method+'()' : '';
        preview.append(label('p','Retry · '+after.toLocaleString()+' calls after last protected error'+method+
          (last.approximate===true?' (approximate)':'')));
        if(Number.isSafeInteger(last.step) && Number.isSafeInteger(retry.steps) &&
           last.step>0 && last.step<=retry.steps && retry.steps<=500000000){
          const parts=[(retry.steps-last.step).toLocaleString()+' steps after last call'];
          if(Number.isSafeInteger(last.later_resumes) && last.later_resumes>0 && last.later_resumes<=20000)
            parts.push(last.later_resumes.toLocaleString()+' coroutine resume events');
          if(Number.isSafeInteger(retry.last_new_site) && retry.last_new_site>last.step && retry.last_new_site<=retry.steps)
            parts.push('Last new instruction site '+(retry.last_new_site-last.step).toLocaleString()+' steps later');
          preview.append(label('pre',parts.join(' · ')));
        }
      }
      const differences=retry?.angle_differences;
      if(Number.isSafeInteger(differences) && differences>0 && Number.isSafeInteger(retry.steps) && differences<=retry.steps){
        const info=document.createElement('details');
        info.append(label('summary','Vector angles · '+differences.toLocaleString()+' precision differences'));
        info.append(label('pre','The Windows and Linux Luau builds round the square root differently. This count covers the optimized pass.'));
        preview.append(info);
      }
      if(!events[0]?.effects_only)showCalls('Retry',retry,retry?.steps);
      const compact=events[0]?.compact_retry;
      if(!events[0]?.compact&&compact?.status==='error'&&typeof compact.reason==='string'&&compact.reason)
        preview.append(label('pre','Compact retry · '+compact.reason.slice(0,160)));
      if(!events[0]?.compact)showCalls('Compact retry',compact,compact?.steps);
    }
    if(reportOnly){
      preview.append(label('p','Imported · unverified trace'+(line?' · L'+line:'')));
      if(selectedEvent){
        // The terminal row can carry megabytes of nested IR. Those arrays
        // have dedicated views and remain available in the JSONL export.
        const omit=new Set(['trace_ir','static_ir','lua53_ir','local_limit_plan','chunk_source',
          'vm_ir','vm_evidence','detail_trace','regions']);
        const summary=JSON.stringify(selectedEvent,(key,value)=>omit.has(key)&&value?'[see trace views]':value,2);
        preview.append(label('pre',summary.length>16384?summary.slice(0,16384)+'?':summary));
      }
      return;
    }
    if(imported) preview.append(label('p',linked?'Imported · matching source hash · unverified trace':
      'Imported · source not matched · line numbers are hints'));
    const start=Math.max(1,line-9);
    for (let i=start;i<=Math.min(sourceLines.length,start+23);i++) {
      const row=document.createElement('button');
      row.append(label('small',i),label('code',sourceLines[i-1].slice(0,4096)));
      if (i===line) row.className='at-line';
      if (byLine.has(i)) row.onclick=()=>jumpToSource(byLine.get(i));
      else row.disabled=true;
      preview.append(row);
    }
    preview.querySelector('.at-line')?.scrollIntoView({block:'center'});
  }
  const framePicker=el('stack-frame'), frameDef=el('stack-definition'), heading=el('event-heading');
  let stacks=new Map();
  const validLine=n=>Number.isSafeInteger(n)&&n>0&&(reportOnly||n<=sourceLines.length);
  function indexStacks(rows){
    const map=new Map();
    for(const r of rows){
      if(!Number.isSafeInteger(r.stack_id)||r.stack_id<=0||!Array.isArray(r.frames)) continue;
      // Duplicate definitions from imported files are ambiguous.
      if(map.has(r.stack_id)){map.set(r.stack_id,null);continue;}
      if(!r.frames.length||r.frames.length>33) continue;
      const frames=r.frames.filter(f=>f&&typeof f==='object'&&
        (f.truncated===true || f.host==='pcall' || f.host==='xpcall' ||
          (f.host===undefined&&Number.isSafeInteger(f.proto)&&f.proto>=0&&Number.isSafeInteger(f.line))));
      if(frames.length===r.frames.length) map.set(r.stack_id,frames);
    }
    return map;
  }
  const sameSite=el('same-site');
  let relatedSites=new WeakMap();
  function indexActivitySites(rows){
    const groups=new Map();
    relatedSites=new WeakMap();
    for(const row of rows){
      if(!['output','read','write','call','blocked'].includes(row.event)) continue;
      const f=stacks.get(row.stack_id)?.find(frame=>Number.isSafeInteger(frame.proto));
      if(!f||!Number.isSafeInteger(f.pc)||f.pc<0||f.proto<0) continue;
      const key=f.proto+'/'+f.pc+'/'+row.event;
      if(!groups.has(key)) groups.set(key,[]);
      const group=groups.get(key);
      group.push(row);
      relatedSites.set(row,group);
    }
  }
  function recentBranch(row){
    const b=row?.recent_branch;
    if(!b || ![b.proto,b.pc,b.destination].every(n=>Number.isSafeInteger(n)&&n>=0) ||
       !Number.isSafeInteger(b.line) || !['jump','fallthrough'].includes(b.outcome)) return;
    const top=stacks.get(row.stack_id)?.find(f=>Number.isSafeInteger(f.proto));
    if(top && b.proto===top.proto) return b;
  }
  function branchActivity(nav,site){
    if(![site.proto,site.pc,site.target,site.fallthrough].every(Number.isSafeInteger)) return;
    for(const [side,pc,name] of [['jump',site.target,'After jump'],['fallthrough',site.fallthrough,'After fallthrough']]){
      const rows=activity.filter(row=>{
        const b=recentBranch(row);
        return b && b.proto===site.proto && b.pc===site.pc && b.outcome===side && b.destination===pc;
      });
      if(!rows.length) continue;
      const title=name+' · '+rows.length;
      const button=label('button',title);
      button.onclick=()=>focusActivity(rows,title);
      nav.append(button);
    }
  }
  const frameCall=el('frame-call');
  let directRuns=new WeakMap();
  function indexDirectRuns(rows){
    directRuns=new WeakMap();
    const groups=new Map();
    for(const row of rows){
      const pairs=row.frame_calls, frames=stacks.get(row.stack_id);
      if(!frames || !Array.isArray(pairs) || !pairs.length || pairs.length>64 || pairs.length%2 ||
         !Number.isSafeInteger(row.thread) || row.thread<=0) continue;
      // Each outer call started earlier. Reject duplicate or reordered identities.
      let prev=-1, entry=Infinity, valid=true;
      for(let i=0;i<pairs.length;i+=2){
        const index=pairs[i], id=pairs[i+1];
        if(!Number.isSafeInteger(index) || index<=prev || !Number.isSafeInteger(frames[index]?.proto) ||
           !Number.isSafeInteger(id) || id<=0 || id>=entry){valid=false;break;}
        prev=index;entry=id;
      }
      if(!valid) continue;
      const runs=[];
      for(let i=0;i<pairs.length;i+=2){
        const index=pairs[i], id=pairs[i+1], key=row.thread+'/'+id+'/'+frames[index].proto;
        let run=groups.get(key);
        if(!run){run={id,rows:[]};groups.set(key,run);}
        run.rows.push(row);
        runs[index]=run;
      }
      directRuns.set(row,runs);
    }
  }
  function showContext(r){
    selectedEvent=r;
    const range=(structured||readable) && ranges.get(r);
    expandRun.hidden=!range;
    expandRun.onclick=null;
    if(range){
      expandRun.textContent='Show '+range.count+' events';
      expandRun.onclick=()=>showRecord(range.first,range.last);
    }
    frameCall.hidden=true;
    frameCall.onclick=null;
    const trail=r?.event==='limit' && Array.isArray(r.recent_steps)
      ? r.recent_steps.slice(-16).filter(t=>t && [t.thread,t.proto,t.pc,t.line].every(Number.isSafeInteger)
          && t.thread>0 && t.proto>=0 && t.pc>=0).reverse():[];
    const frames=stacks.get(r?.stack_id)||(trail.length?[]:null);
    const site=relatedSites.get(r);
    sameSite.hidden=!site || site.length<2;
    sameSite.onclick=null;
    if(!sameSite.hidden){
      sameSite.textContent='Same site · '+site.length.toLocaleString();
      sameSite.title='Show this event type at this instruction across all recorded threads';
      sameSite.onclick=()=>focusActivity(site,'Same site');
    }
    framePicker.replaceChildren();
    framePicker.hidden=!frames;
    heading.hidden=!!frames;
    heading.textContent=reportOnly?'Event details':r?.stack_omitted?'Stack limit · source':'Original source';
    frameDef.hidden=true;
    framePicker.onchange=frameDef.onclick=null;
    const line=validLine(r?.line)?r.line:0;
    context(line);
    if(!frames) return;
    const thread=Number.isSafeInteger(r?.thread)&&r.thread>0?'T'+r.thread+' · ':'';
    const position=r.before_instruction===true && Number.isSafeInteger(r.pc)?'Stopped before pc '+r.pc:'Event';
    const depth=Number.isSafeInteger(r.vm_depth)&&r.vm_depth>=0?' · depth '+r.vm_depth.toLocaleString():'';
    framePicker.add(new Option(thread+position+(line?' L'+line:'')+depth,'-1'));
    frames.forEach((f,i)=>{
      const short=typeof f.name==='string'&&f.name.length<=64&&f.name?f.name:'ƒ'+f.proto;
      const offset=Number.isSafeInteger(f.pc)&&f.pc>=0?' · '+(f.name?'ƒ'+f.proto+' ':'')+'pc '+f.pc:'';
      const label=f.truncated?'… earlier frames omitted':f.host?'↳ '+f.host:(i+1)+' · '+short+'   L'+f.line+offset;
      const option=new Option(label,String(i));
      option.disabled=!!f.truncated||!!f.host||!validLine(f.line);
      framePicker.add(option);
    });
    const branch=recentBranch(r);
    if(branch){
      const opt=new Option('Previous '+branch.outcome+' · L'+branch.line+' · ƒ'+branch.proto+' pc '+branch.pc+' → '+branch.destination,'-2');
      opt.disabled=!validLine(branch.line);
      framePicker.add(opt);
    }
    if(trail.length){
      const group=document.createElement('optgroup');
      group.label='Recent steps · newest first';
      trail.forEach((t,i)=>{
        const opt=new Option((i?'−'+i:'Last recorded')+' · T'+t.thread+' · ƒ'+t.proto+' pc '+t.pc+' · L'+t.line,String(-3-i));
        opt.disabled=!validLine(t.line);
        group.append(opt);
      });
      framePicker.append(group);
    }
    function select(index,move){
      const frame=index<=-3?trail[-3-index]:frames[index];
      if(move) context(index===-2 && branch?branch.line:frame?frame.line:line);
      const run=directRuns.get(r)?.[index];
      frameCall.hidden=!run;
      if(run){
        frameCall.textContent='This call · '+run.rows.length;
        frameCall.onclick=()=>focusActivity(run.rows,'Call #'+run.id);
      }
      const def=frame?.definition;
      frameDef.hidden=!validLine(def);
      if(!frameDef.hidden){
        frameDef.textContent='Definition L'+def;
        frameDef.onclick=()=>{
          if(framePicker.value==='-1'){framePicker.value=String(index);}
          const showing=frameDef.dataset.showing==='yes';
          frameDef.dataset.showing=showing?'no':'yes';
          frameDef.textContent=showing?'Definition L'+def:'Back to L'+frame.line;
          context(showing?frame.line:def);
        };
        frameDef.dataset.showing='no';
      }
    }
    framePicker.onchange=()=>select(Number(framePicker.value),true);
    if(!line && validLine(trail[0]?.line)){
      framePicker.value='-3';
      select(-3,true);
    }else if(!r.before_instruction && line>0 && frames[0]?.line===line && !framePicker.options[1].disabled){
      framePicker.value='0';
      select(0,false);
    }
  }
  function comparisonCounts(sites,samples){
    const examples=new Map();
    for(const sample of samples){
      if(typeof sample.jump_when_true!=='boolean' || typeof sample.predicate!=='string')continue;
      const key=sample.proto+'/'+sample.pc;
      const first=examples.get(key);
      if(!first)examples.set(key,{label:sample.predicate,positive:sample.jump_when_true});
      else if(first.label!==sample.predicate)first.label='';
    }
    return sites.map(site=>{
      const compared=site.loop_comparisons, changed=site.numeric_changes;
      let stats=Number.isSafeInteger(compared)&&Number.isSafeInteger(changed)&&compared>0&&changed>=0&&changed<=compared
        ?' · numeric changes '+changed+'/'+compared+' samples':'';
      if(stats && changed>0 && Number.isSafeInteger(site.last_change_step) &&
         Number.isSafeInteger(site.last_sample_step) && site.last_change_step>0 && site.last_change_step<=site.last_sample_step)
        stats+=' · last change at step '+site.last_change_step;
      if(Number.isSafeInteger(site.loop_resets) && site.loop_resets>0 && Number.isSafeInteger(site.loop_samples) &&
         site.loop_resets<site.loop_samples) stats+=' · '+site.loop_resets+' context switches';
      const windows=site.numeric_windows, visits=site.numeric_revisits;
      if(Number.isSafeInteger(windows)&&Number.isSafeInteger(visits)&&windows>0&&visits>=0&&visits<=windows)
        stats+=' · repeated numeric samples '+visits+'/'+windows;
      const test=examples.get(site.proto+'/'+site.pc);
      if(!test || ![site.jumps,site.passes,site.unknown].every(n=>Number.isSafeInteger(n)&&n>=0))return stats?{...site,code:site.code+stats}:site;
      const yes=test.positive?site.jumps:site.passes,no=test.positive?site.passes:site.jumps;
      const name=test.label || 'Comparison';
      return {...site,code:name+'    '+yes+' true · '+no+' false'+(site.unknown?' · '+site.unknown+' unknown':'')+'    ƒ'+site.proto+' pc '+site.pc+stats};
    });
  }
  function transitions(rows) {
    const pending=new Map(), found=new Map();
    const summaries=rows.filter(r=>r.event==='branch_summary');
    if (summaries.length) return summaries;
    function count(r,outcome,line) {
      const key=[r.proto,r.pc,r.line,r.target,r.fallthrough].join('/');
      const site=found.get(key)||{line:r.line,event:'branch',proto:r.proto,pc:r.pc,
        target:r.target,fallthrough:r.fallthrough,jumps:0,passes:0,unknown:0};
      site[outcome]++;
      if(outcome==='jumps' && line>0) site.jump_line=line;
      if(outcome==='passes' && line>0) site.pass_line=line;
      found.set(key,site);
    }
    for (const r of rows) {
      if(r.event!=='step'||![r.thread,r.proto,r.depth,r.pc].every(Number.isInteger)) continue;
      const prev=pending.get(r.thread);
      if(prev){
        const same=prev.proto===r.proto && prev.depth===r.depth && prev.target!==prev.fallthrough;
        count(prev,!same?'unknown':prev.target===r.pc?'jumps':prev.fallthrough===r.pc?'passes':'unknown',r.line);
      }
      pending.delete(r.thread);
      if(Number.isInteger(r.target)) pending.set(r.thread,r);
    }
    for(const r of pending.values()) count(r,'unknown');
    return [...found.values()].map(s=>({...s,code:'ƒ'+s.proto+'   pc '+s.pc+' → '+s.target+'    '+s.jumps+' jumps  ·  '+s.passes+' fallthrough  ·  '+s.unknown+' unknown'}));
  }
  function callSites(rows) {
    const summary=rows.filter(r=>r.event==='call_summary');
    if(summary.length) return summary;
    const counts=new Map();
    for(const row of rows){
      if(row.event!=='step'||![row.caller,row.call_pc,row.call_line,row.proto,row.definition].every(Number.isSafeInteger)) continue;
      const key=[row.caller,row.call_pc,row.call_line,row.proto,row.definition].join('/');
      const record=counts.get(key)||{event:'call_summary',line:row.call_line,definition:row.definition,count:0};
      record.count++;
      record.code='ƒ'+row.caller+' pc '+row.call_pc+' → ƒ'+row.proto+' defined L'+row.definition+' ×'+record.count;
      counts.set(key,record);
    }
    return [...counts.values()];
  }
  function registrations(rows) {
    const taskStates=new Map([
      ['task_resume','incomplete'],['task_wait','waiting'],['task_manual','manual'],
      ['task_pending','waiting'],['task_cancel','cancelled'],['task_end','finished'],['task_error','error'],
      ['task_yield','yielded']
    ]);
    const definitions=new Map(), observed=new Map(), threads=new Map();
    for(const row of rows){
      if(row.event==='callback' && Number.isSafeInteger(row.callback_id))
        definitions.set(row.callback_id,row.line);
      // Scheduled continuations carry the original VM thread, not the connection.
      const pending=threads.get(row.task_thread);
      if(pending && pending.scheduled){
        const state=taskStates.get(row.event);
        if(state){
          pending.status=state;
          if(!['incomplete','waiting','manual'].includes(state)){
            pending.end=row;
            threads.delete(row.task_thread);
          }
        }
      }
      if(!Number.isSafeInteger(row.connection)) continue;
      if((row.action==='Connect'||row.action==='Once') && Number.isSafeInteger(row.callback_id)){
        observed.set(row.connection,{line:row.line,code:row.code,definition:definitions.get(row.callback_id),
          runs:[],event:row.active===false?'inactive':'registered'});
      }else if(row.event==='callback_begin' && Number.isSafeInteger(row.callback_thread)){
        const hit=observed.get(row.connection);
        if(!hit) continue;
        const run={begin:row,status:'incomplete'};
        hit.runs.push(run);
        threads.set(row.callback_thread,run);
        if(row.once===true){
          hit.event='consumed';
          hit.closed=row.line;
        }
      }else if(['callback_error','callback_end','callback_yield'].includes(row.event)){
        const run=threads.get(row.callback_thread);
        if(run && run.begin.connection===row.connection && run.begin.fire===row.fire){
          if(row.event==='callback_yield' && row.waiting===true){
            run.scheduled=true;
            run.status='waiting';
          }else{
            run.end=row;
            run.status=row.event==='callback_end'?'finished':row.event==='callback_error'?'error':'yielded';
            threads.delete(row.callback_thread);
          }
        }
      }else if(row.action==='Disconnect'||row.action==='Destroy'){
        const hit=observed.get(row.connection);
        if(hit && !hit.closed){
          hit.event=row.action==='Destroy'?'destroyed':'disconnected';
          hit.closed=row.line;
        }
      }
    }
    for(const item of observed.values()){
      if(item.definition>0) item.code+='  ·  defined L'+item.definition;
      if(item.runs.length){
        item.code+='  ·  '+item.runs.length+' observed';
        const cancelled=item.runs.filter(run=>run.status==='cancelled').length;
        if(cancelled) item.code+='  ·  '+cancelled+' cancelled';
        const issues=item.runs.filter(run=>!['finished','cancelled'].includes(run.status)).length;
        if(issues) item.code+='  ·  '+issues+' incomplete or failed';
      }
      if(item.closed>0) item.code+='  ·  closed L'+item.closed;
    }
    return [...observed.values()];
  }
  const branchFilters={
    branches:()=>true,
    unconfirmed:r=>r.unknown>0,
    backward:r=>r.target<=r.pc && r.jumps>0,
    single:r=>Number.isInteger(r.fallthrough) && r.target!==r.fallthrough &&
      ((r.jumps>0 && r.passes===0) || (r.passes>0 && r.jumps===0)),
    both:r=>r.jumps>0 && r.passes>0
  };
  const code=el('trace-code');
  const decisionRow=r=>r.event==='condition'||r.event==='condition_limit';
  const calculationValue=r=>{
    if(r.event==='call' && Number.isSafeInteger(r.shuffle_length) &&
       r.shuffle_length>=0 && r.shuffle_length<=65536){
      const n=r.shuffle_length, order=r.shuffle_order;
      if(n<=128 && Array.isArray(order) && order.length===n &&
         order.every(i=>Number.isSafeInteger(i) && i>=1 && i<=n) && new Set(order).size===n)
        return 'Original indices ['+order.join(', ')+']';
      return n.toLocaleString()+' items shuffled';
    }
    if(r.event==='call' && r.simulated===true && Number.isSafeInteger(r.effective_seed) &&
       typeof r.automatic_seed==='boolean')
      return (r.automatic_seed?'simulated seed ':'seed ')+r.effective_seed;
    return typeof r.scalar_result==='string'?r.scalar_result.slice(0,512):'';
  };
  const calculationRow=r=>r.event==='calculation'||(['read','call'].includes(r.event)&&!!calculationValue(r));
  const detailEvents=new Set(['calculation','condition','condition_limit','step','branch_summary','line_summary','call_summary']);
  let activity=[], offsets=[], codeText='', current=-1, cursor=0;
  const scope=document.createElement('option');
  scope.value='thread';
  function clearScope(){
    if(!scope.parentNode) return;
    scope.remove();
    buildCode(events);
  }
  function showThread(id,begin,end){
    const first=begin?events.indexOf(begin):0;
    const last=end?events.indexOf(end):events.length-1;
    if(first<0 || last<first) return;
    const rows=events.slice(first,last+1).filter(r=>
      r.thread===id || r.callback_thread===id || r.task_thread===id || r.resumed_thread===id);
    focusActivity(rows,(begin?'Invocation ':'Thread ')+'#'+id);
  }
  function focusActivity(rows,title){
    scope.textContent=title;
    type.prepend(scope);
    type.value=scope.value;
    filter.value='';
    buildCode(rows);
    render();
    code.focus();
    code.setSelectionRange(0,codeText.length,'backward');
    syncLine();
  }
  // Only compress witnessed, contiguous literal outputs and writes. The loop describes
  // this trace; it is not evidence of a loop in the original program.
  const expandRun=el('expand-run');
  let outputFlow=null, outputVisible=false, fragments=null, fragmentsVisible=false, projection=null, projectionVisible=false, plan=null, planVisible=false, vmFlow=null, vmVisible=false, lifted=null, irVisible=false, readable=false, controlVisible=false, pathVisible=false, structured=false, ranges=new WeakMap();
  function structuredRows(rows){
    // Parse only complete literal lists emitted by the native logger. Keep
    // quotes and escapes verbatim. Never run or interpolate imported expressions.
    const token=/"(?:[^"\\\x00-\x1f\u2028\u2029]|\\(?:["\\nrt]|[0-9]{3}))*"|true|false|nil|-?(?:0|[1-9]\d{0,8})/y;
    function statement(r){
      const frames=stacks.get(r.stack_id);
      if(!Number.isSafeInteger(r.thread)||r.thread<=0||!frames||frames.at(-1)?.truncated||
         r.stack_omitted||r.code.length>1024||r.action!==undefined||r.external!==undefined||
         (r.frame_calls!==undefined&&!directRuns.has(r))) return null;
      const text=r.code;
      let head,tail;
      if(r.event==='output' && (text.startsWith('print(')||text.startsWith('warn(')) && text.endsWith(')')){
        head=text.slice(0,text.indexOf('(')+1);
        tail=')';
      }else if(r.event==='write'){
        head=/^[A-Za-z_]\w{0,63}\.[A-Za-z_]\w{0,63} = /.exec(text)?.[0];
        if(!head) return null;
        tail='';
      }else return null;
      const args=[], end=text.length-tail.length;
      let pos=head.length;
      while(pos<end){
        token.lastIndex=pos;
        const atom=token.exec(text)?.[0];
        if(!atom||atom==='-0'||args.length>=16) return null;
        args.push(/^-?\d+$/.test(atom)?Number(atom):atom);
        pos=token.lastIndex;
        if(pos===end) break;
        if(!tail||text.slice(pos,pos+2)!==', '||pos+2>=end) return null;
        pos+=2;
      }
      if(!args.length||pos!==end) return null;
      // Separate decimal columns from literal text. Never split byte escapes,
      // leading zeros, or numbers too large for the bounded integer model.
      const values=[];
      function column(n){values.push(n);return values.length-1;}
      const layout=args.map(arg=>{
        if(typeof arg==='number') return column(arg);
        if(arg[0]!=='"'||arg.includes('\\')||!/[0-9]/.test(arg)) return arg;
        const parts=arg.slice(1,-1).split(/([0-9]+)/);
        if(parts.length>9||parts.some((p,k)=>k%2 && (p.length>9||/^0\d/.test(p)))) return arg;
        return parts.map((p,k)=>k%2?column(Number(p)):p);
      });
      if(values.length>24) return null;
      return {head,tail,args,layout,shape:JSON.stringify(layout),values,run:directRuns.get(r)?.find(Boolean)};
    }
    const statements=rows.map(statement);
    function matches(i,j,prior=null){
      const a=rows[i], b=rows[j], x=statements[i], y=statements[j];
      if(!x||!y||a.thread!==b.thread||a.line!==b.line||a.stack_id!==b.stack_id||
         x.head!==y.head||x.run!==y.run||x.shape!==y.shape) return false;
      if(prior) for(let k=0;k<x.values.length;k++){
        if(y.values[k]-x.values[k]!==x.values[k]-prior.values[k]) return false;
      }
      return true;
    }
    function pattern(i){
      let length=0,width=0;
      for(let w=1;w<=8 && i+3*w<=rows.length;w++){
        let k=0;
        for(;k<w;k++){
          if(!matches(i+k,i+w+k)||rows[i+k].thread!==rows[i].thread||
             statements[i+k].run!==statements[i].run) break;
        }
        if(k!==w) continue;
        let end=i+2*w;
        while(end<rows.length && matches(end-w,end,statements[end-2*w])) end++;
        const len=Math.floor((end-i)/w)*w;
        if(len>=3*w && len>length){length=len;width=w;}
      }
      if(!width) return null;
      const count=length/width, unit=statements.slice(i,i+width);
      let index='i';
      while(unit.some(s=>s.head.startsWith(index+'.'))) index+='_';
      const varying=[];
      const diffs=unit.map((s,j)=>s.values.map((arg,k)=>{
        const d=statements[i+j+width].values[k]-arg;
        if(d) varying.push({start:arg,step:d});
        return d;
      }));
      // Compare equivalent integer ranges. A shared offset can turn both
      // "1 + i" and "2 + 2 * i" into "i" and "2 * i".
      const single=varying.length===1;
      const step=single?varying[0].step:1;
      const starts=new Set(single?[varying[0].start]:[0]);
      if(!single) for(const v of varying){
        const offset=v.start/v.step;
        if(Number.isSafeInteger(offset) && Math.abs(offset)<=count) starts.add(offset);
      }
      function renderLoop(start){
        const end=start+step*(count-1);
        const body=unit.map((s,j)=>{
          function expression(k){
            const arg=s.values[k], d=diffs[j][k];
            if(!d) return String(arg);
            if(single) return index;
            const base=arg-start*d;
            const term=(Math.abs(d)===1?'':Math.abs(d)+' * ')+index;
            return base===0?(d<0?'-':'')+term:base+(d>0?' + ':' - ')+term;
          }
          const args=s.layout.map((item,k)=>{
            if(typeof item==='number') return expression(item);
            if(!Array.isArray(item)) return item;
            const chunks=[];
            let pending='';
            for(const part of item){
              if(typeof part==='string') pending+=part;
              else if(!diffs[j][part]) pending+=s.values[part];
              else{
                if(pending) chunks.push('"'+pending+'"');
                pending='';
                const term=expression(part);
                chunks.push(term===index?term:'('+term+')');
              }
            }
            if(!chunks.length) return s.args[k];
            if(pending) chunks.push('"'+pending+'"');
            if(chunks.length===1) chunks.unshift('""');
            return chunks.join(' .. ');
          });
          return '    '+s.head+args.join(', ')+s.tail;
        });
        const header='for '+index+' = '+start+', '+end+(step===1?'':', '+step)+' do';
        return [header,...body,'end'].join('\n');
      }
      let best='';
      for(const start of starts){
        const candidate=renderLoop(start);
        if(!best||candidate.length<best.length) best=candidate;
      }
      return {length,width,text:best};
    }
    // A short, ordered list preserves non-numeric labels without inventing
    // an arithmetic relationship. Only one literal may change at this site.
    function labelList(i){
      const first=statements[i], origin=rows[i];
      const plain=x=>typeof x==='string' && x.startsWith('"') && !/[\\0-9]/.test(x);
      let slot=-1, size=0;
      const labels=[];
      for(let j=i;j<Math.min(i+16,rows.length);j++){
        const next=statements[j], row=rows[j];
        if(!next||row.stack_id!==origin.stack_id||row.thread!==origin.thread||
           row.line!==origin.line||first.run!==next.run||first.head!==next.head||
           next.args.length!==first.args.length) break;
        let changed=-1;
        for(let k=0;k<first.args.length;k++){
          if(first.args[k]===next.args[k]) continue;
          if(changed!==-1||!plain(first.args[k])||!plain(next.args[k])){
            changed=-2;break;
          }
          changed=k;
        }
        if(changed===-2||(slot>=0&&changed>=0&&slot!==changed)) break;
        if(slot<0 && changed>=0){
          slot=changed;
          for(let k=i;k<j;k++) labels.push(first.args[slot]);
        }
        if(slot>=0) labels.push(next.args[slot]);
        size+=row.code.length+1;
      }
      if(labels.length<5) return null;
      const list=labels.join(', ');
      if(list.length>120) return null;
      const name=first.head.startsWith('item.')?'label':'item';
      const unused=first.head.startsWith('_.')?'_index':'_';
      const args=first.args.slice();
      args[slot]=name;
      const text='for '+unused+', '+name+' in ipairs({'+list+'}) do\n    '+
        first.head+args.join(', ')+first.tail+'\nend';
      return text.length<size-1?{length:labels.length,width:1,text}:null;
    }
    const blocks=[];
    let previous=[],lastThread=0;
    for(let i=0;i<rows.length;){
      const row=rows[i], runs=directRuns.get(row), frames=stacks.get(row.stack_id);
      const path=[], lines=[];
      if(Number.isSafeInteger(row.thread) && row.thread>0){
        if(lastThread && lastThread!==row.thread) lines.push('-- thread '+row.thread);
        lastThread=row.thread;
      }
      if(runs) for(let k=runs.length-1;k>=0;k--){
        if(!runs[k]) continue;
        const frame=frames[k], id=runs[k].id, depth=path.length;
        path.push(id);
        if(previous[depth]===id) continue;
        const name=typeof frame.name==='string' && /^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(frame.name)
          ?frame.name:'function '+frame.proto;
        lines.push('    '.repeat(depth)+'-- '+name+(validLine(frame.definition)?' · L'+frame.definition:'')+' · #'+id);
      }
      previous=path;
      const pad='    '.repeat(path.length);
      const loop=statements[i] && (pattern(i)||labelList(i));
      if(!i) lines.unshift('-- Observed calls and output patterns · original control flow unknown');
      if(loop){
        // Each generated statement points back to its first witnessed event.
        const range={first:row,last:rows[i+loop.length-1],count:loop.length};
        const body=loop.text.split('\n');
        lines.push(pad+body[0]);
        for(let j=0;j<loop.width;j++){
          const origin=rows[i+j];
          ranges.set(origin,range);
          const chunk=j===0?lines:[];
          chunk.push(pad+body[j+1]);
          if(j===loop.width-1) chunk.push(pad+'end');
          blocks.push({row:origin,text:chunk.join('\n')});
        }
      }else{
        lines.push(pad+row.code);
        blocks.push({row,text:lines.join('\n')});
      }
      i+=loop?loop.length:1;
    }
    return blocks;
  }
  function buildCode(rows,outline=false,path=false,control=false,clean=false,ir=false,vm=false,preview=false,residual=false,parts=false,output=false,level=""){
    executionLevel=level;
    outputVisible=output;
    fragmentsVisible=parts;
    projectionVisible=residual;
    planVisible=preview;
    vmVisible=vm;
    irVisible=ir;
    readable=clean;
    controlVisible=control;
    pathVisible=path;
    structured=outline||control;
    ranges=new WeakMap();
    const usedReads=new Set();
    if(path||control)for(const row of rows){
      if(row.event==='condition' && Array.isArray(row.inputs))
        for(const n of row.inputs.slice(0,16))if(Number.isSafeInteger(n)&&n<row.seq)usedReads.add(n);
    }
    activity=rows.filter(r=>!(clean && r.event==='source_load' && r.compiled===true) && ((path||control) && decisionRow(r) || !detailEvents.has(r.event)) &&
      !(r.event==='read' && (r.cached_value===true || usedReads.has(r.seq)) && r.code.startsWith('do local _ = ')));
    const blocks=level==="dynamic"?dynamicTrace?.blocks.map(b=>({...b,row:rows.at(-1)})):level?executionBlocks(rows,level==="trace",expanded):output&&outputFlow?outputFlow.blocks:parts&&fragments?fragments.blocks:residual&&projection?projection.blocks:preview&&plan?plan.blocks:vm&&vmFlow?vmFlow.blocks:ir&&lifted?lifted.blocks:clean?readableTrace(activity,ranges,rows,false,cleanExpanded):control?recoveredFlow(activity,rows.at(-1)?.regions,ranges):outline?structuredRows(activity):null;
    const showingAll=clean?cleanExpanded:expanded;
    expandDetail.hidden=(!clean&&level!=='detailed')||!showingAll&&!blocks?.some(b=>b.folded||b.text.includes(' repeated operations · steps '));
    expandDetail.textContent=showingAll?'Fold repeats':'Expand repeats';
    expandDetail.setAttribute('aria-pressed',String(showingAll));
    if(blocks) activity=blocks.map(b=>b.row);
    offsets=[];
    let at=0;
    codeText=activity.map((r,i)=>{
      let text=(blocks?blocks[i].text:r.code).replace(/\r\n?/g,'\n');
      if(path && decisionRow(r)){
        text='-- '+text.replace(/^--\s*/,'').replace(/[\r\n\u2028\u2029]+/g,' ');
        if(r.event==='condition' && typeof r.predicate==='string' && r.predicate.startsWith('truthy(')
            && r.predicate.endsWith(')') && Number.isSafeInteger(r.line) && typeof r.result==='boolean'){
          const name=r.predicate.slice(7,-1);
          if(r.values===name+' = '+r.result && !/[\r\n\u2028\u2029]/.test(name))
            text='-- L'+r.line+'  '+name+' → '+r.result;
        }
        if(Number.isSafeInteger(r.thread) && r.thread>1)text='-- #'+r.thread+'  '+text.slice(3);
      }
      offsets.push(at);
      at+=text.length+1;
      return text;
    }).join('\n');
    current=-1;
    cursor=0;
    code.value=codeText;
    code.scrollTop=code.scrollLeft=0;
  }
  function syncLine(){
    if(code.hidden || !offsets.length) return;
    const pos=code.selectionDirection==='backward'?code.selectionStart:code.selectionEnd;
    let lo=0,hi=offsets.length;
    while(lo<hi){
      const mid=(lo+hi)>>1;
      if(offsets[mid]<=pos) lo=mid+1;
      else hi=mid;
    }
    if(current===lo-1) return;
    current=lo-1;
    const r=activity[current];
    el('event-count').textContent=(current+1)+' / '+activity.length;
    showContext(r);
  }
  function searchCode(){
    if(code.hidden || !filter.value) return;
    const needle=filter.value;
    let start=-1,end=-1;
    if(/^:\d+$/.test(needle)){
      const line=Number(needle.slice(1));
      const find=from=>activity.findIndex((r,i)=>offsets[i]>=from && r.line===line);
      let i=find(cursor);
      if(i<0) i=find(0);
      if(i>=0){
        start=offsets[i];end=(offsets[i+1]??codeText.length+1)-1;
      }
    }else{
      const re=new RegExp(needle.replace(/[.*+?^$()|[\]\\]/g,'\\$&'),'giu');
      re.lastIndex=cursor;
      const match=re.exec(codeText)||re.exec(codeText);
      if(match){start=match.index;end=start+match[0].length;}
    }
    if(start<0){el('event-count').textContent='No match';return;}
    cursor=Math.max(start+1,end);
    code.setSelectionRange(start,end);
    const lineHeight=parseFloat(getComputedStyle(code).lineHeight);
    code.scrollTop=Math.max(0,(codeText.slice(0,start).split('\n').length-4)*lineHeight);
    current=-1;
    syncLine();
  }
  code.onclick=code.onkeyup=code.onselect=syncLine;
  code.onkeydown=e=>{
    if(!(e.ctrlKey||e.metaKey)||e.shiftKey||!['Home','End'].includes(e.key)) return;
    e.preventDefault();
    const pos=e.key==='Home'?0:code.value.length;
    code.setSelectionRange(pos,pos);
    code.scrollTop=pos?code.scrollHeight:0;
    syncLine();
  };
  filter.onkeydown=e=>{
    if(!code.hidden && e.key==='Enter'){e.preventDefault();searchCode();}
  };
  const blockedDialog=el('blocked-preview'), blockedContent=el('blocked-content');
  el('close-blocked').onclick=()=>blockedDialog.close();
  blockedDialog.onclose=()=>{blockedContent.value='';};
  function previewLink(nav,r){
    if(!['blocked','source_load'].includes(r.event)||!['load','loadstring'].includes(r.operation)||!Number.isSafeInteger(r.source_bytes)||r.source_bytes<0) return;
    const total=r.source_bytes.toLocaleString();
    if(r.preview_omitted===true){
      nav.append(label('span',total+' bytes · preview limit'));
      return;
    }
    if(typeof r.preview!=='string'||r.preview.length>32768||!Number.isSafeInteger(r.preview_bytes)||
       r.preview_bytes<0||r.preview_bytes>Math.min(8192,r.source_bytes)) return;
    const button=label('button','Preview · '+total+' B');
    button.onclick=()=>{
      const truncated=r.preview_bytes<r.source_bytes;
      const text=r.preview.replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069\ufeff]/g,
        c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
      const escaped=r.preview_escaped===true||text!==r.preview;
      el('blocked-size').textContent=(truncated?'First '+r.preview_bytes.toLocaleString()+' of ':'')+
        total+' bytes'+(escaped?' · escaped bytes':'')+(imported?' · imported':'');
      el('blocked-title').textContent=(r.event==='blocked'?'Blocked ':r.compiled?'Compiled ':'Compile error · ')+r.operation;
      blockedContent.value=text;
      blockedDialog.showModal();
      blockedContent.scrollTop=blockedContent.scrollLeft=0;
    };
    nav.append(button);
  }
  function externalCall(row){
    return row.event==='blocked'||row.event==='source_load'||(row.event==='call' && row.external===true);
  }
  function showInputs(row){
    // Reports are untrusted. Only unique, strictly earlier event numbers
    // may be linked. Use a worklist so deep table histories stay bounded.
    const positions=new Map();
    for(let i=0;i<events.length;i++){
      const seq=events[i].seq;
      if(Number.isSafeInteger(seq) && seq>0) positions.set(seq,positions.has(seq)?-1:i);
    }
    const start=events.indexOf(row);
    if(start<0) return;
    const selected=new Set([start]), work=[start];
    let partial=false;
    while(work.length){
      const index=work.pop(), item=events[index];
      if(item.inputs_partial===true || item.clone_partial===true || item.event==='table_partial') partial=true;
      if(item.inputs===undefined) continue;
      if(!Array.isArray(item.inputs)){partial=true; continue;}
      if(item.inputs.length>128) partial=true;
      for(const seq of item.inputs.slice(0,128)){
        const i=positions.get(seq);
        if(i===undefined||i<0||i>=index||!['call','read','write','clone_member','table_new','table_write','table_partial','table_resume'].includes(events[i].event)){
          partial=true;
          continue;
        }
        if(!selected.has(i)){selected.add(i);work.push(i);}
      }
    }
    focusActivity(events.filter((_,i)=>selected.has(i)),partial?'Inputs · partial':'Inputs');
  }
  function showRecord(origin,last=origin){
    type.value='code'; filter.value=''; cursor=0;render();
    const i=activity.indexOf(origin), j=last===origin?i:activity.indexOf(last);
    if(i<0||j<i) return;
    code.focus();
    code.setSelectionRange(offsets[i],(offsets[j+1]??codeText.length+1)-1,'backward');
    code.scrollTop=Math.max(0,(codeText.slice(0,offsets[i]).split('\n').length-4)*parseFloat(getComputedStyle(code).lineHeight));
    syncLine();
  }
  Overview.onStep=tick=>{
    type.value='trace';filter.value='';cursor=0;render();
    const i=activity.findIndex(r=>r.detailStep===tick);
    if(i<0)return;
    code.focus();
    code.setSelectionRange(offsets[i],(offsets[i+1]??codeText.length+1)-1,'backward');
    code.scrollTop=Math.max(0,(codeText.slice(0,offsets[i]).split('\n').length-4)*parseFloat(getComputedStyle(code).lineHeight));
    syncLine();
  };
  // These counts describe adjacent displayed events, never inferred loop trips.
  // Group only whole units on one thread. Keep control and issue rows visible.
  const repetitions=new WeakMap();
  let compactRows=null;
  function compactActivity(){
    if(compactRows) return compactRows;
    const n=activity.length, widths=new Uint8Array(n), lengths=new Uint16Array(n);
    const vocabulary=new Map();
    const ids=activity.map(r=>{
      if(!['read','write','call','output'].includes(r.event)||r.action!==undefined||
         r.external!==undefined||r.inputs!==undefined||r.stack_omitted||
         !Number.isSafeInteger(r.thread)||r.thread<=0||
         (r.stack_id!==undefined&&!stacks.get(r.stack_id))||
         (r.frames!==undefined&&!r.stack_id)) return 0;
      const key=JSON.stringify([r.event,r.thread,r.line,r.stack_id,r.code]);
      if(!vocabulary.has(key)) vocabulary.set(key,vocabulary.size+1);
      return vocabulary.get(key);
    });
    // A reverse scan computes common-prefix lengths for each candidate width
    // without rescanning long identical runs. Longest coverage wins, then
    // the smallest width. The trace adapter caps n at 20,000.
    for(let width=1;width<=32 && width*2<=n;width++){
      let match=0;
      for(let i=n-width-1;i>=0;i--){
        if(!ids[i] || ids[i]!==ids[i+width]){match=0;continue;}
        match=1+(activity[i].thread===activity[i+1].thread?match:0);
        if(match<width) continue;
        const length=width*(1+Math.floor(match/width));
        if(length>lengths[i]){lengths[i]=length;widths[i]=width;}
      }
    }
    compactRows=[];
    for(let i=0;i<n;){
      if(!lengths[i]){compactRows.push(activity[i++]);continue;}
      const block=activity.slice(i,i+widths[i]);
      const row={...activity[i],event:'repeat',code:block.map(r=>r.code).join('\n')};
      repetitions.set(row,{start:i,width:widths[i],count:lengths[i]/widths[i],block});
      compactRows.push(row);
      i+=lengths[i];
    }
    return compactRows;
  }
  function repeatNav(group){
    const nav=label('div','');
    nav.className='event-links';
    const number=document.createElement('input');
    number.type='number'; number.min='1'; number.max=String(group.count);
    number.value='1'; number.required=true; number.setAttribute('aria-label','Occurrence');
    const jump=label('button','Show occurrence'), all=label('button','Show all');
    jump.onclick=()=>{
      if(!number.reportValidity()) return;
      const i=group.start+(number.valueAsNumber-1)*group.width;
      showRecord(activity[i],activity[i+group.width-1]);
    };
    number.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();jump.click();}};
    all.onclick=()=>showRecord(activity[group.start],activity[group.start+group.width*group.count-1]);
    nav.append(number,label('span','/ '+group.count.toLocaleString()),jump,all);
    preview.prepend(nav);
  }
  function deliveryLink(nav,row){
    nav.querySelector('[data-delivery]')?.remove();
    if(!Number.isSafeInteger(row.fire)) return;
    const origin=events.find(e=>e.fire===row.fire && ['Fire','Change'].includes(e.action));
    if(!origin) return;
    const source=label('button','Show '+(origin.action==='Fire'?'Fire':'change')+' #'+row.fire);
    source.dataset.delivery=String(row.fire);
    source.onclick=()=>showRecord(origin);
    nav.append(source);
  }
  function render() {
    if(type.value!=='thread') clearScope();
    const outline=type.value==='structured';
    const path=type.value==='path';
    el('path-toggle').setAttribute('aria-pressed',String(path));
    const control=type.value==='control';
    el('flow-toggle').setAttribute('aria-pressed',String(control));
    const clean=type.value==='clean';
    const level=['detailed','trace','dynamic'].includes(type.value)?type.value:'';
    for(const button of levels.children)
      button.setAttribute('aria-pressed',String(type.value===button.dataset.level));
    const ir=type.value==='decompiled';
    const vm=type.value==='vm';
    const staticView=type.value==='static';
    const output=type.value==='output-flow';
    const parts=type.value==='fragments';
    const residual=type.value==='projection';
    if(executionLevel!==level||outputVisible!==output||fragmentsVisible!==parts||projectionVisible!==residual||planVisible!==staticView||vmVisible!==vm||irVisible!==ir||readable!==clean||structured!==(outline||control)||controlVisible!==control||pathVisible!==path)
      buildCode(events,outline,path,control,clean,ir,vm,staticView,residual,parts,output,level);
    const viewing=!!level||output||parts||residual||staticView||vm||ir||clean||control||path||outline||type.value==='code'||type.value==='thread';
    code.hidden=!viewing;
    list.hidden=viewing;
    filter.placeholder=viewing?'Find or :line · Enter':'Filter · :line · #thread';
    if(viewing){
      current=-1;
      if(!activity.length){showContext(null);el('event-count').textContent='0';}
      else if(filter.value) searchCode();
      else syncLine();
      return;
    }
    const q=filter.value.toLowerCase();
    const byNumber=/^:[0-9]+$/.test(q)?Number(q.slice(1)):null;
    const threadId=/^#[0-9]+$/.test(q)?Number(q.slice(1)):null;
    const branchFilter=branchFilters[type.value];
    const pool=type.value==='compact'?compactActivity():branchFilter?sites:type.value==='connections'?connections:type.value==='calls'?calls:events;
    let rows=pool.filter(r=>{
      if(branchFilter && !branchFilter(r)) return false;
      if(['recent','activity'].includes(type.value) && detailEvents.has(r.event)) return false;
      if(type.value==='conditions' && !decisionRow(r))return false;
      if(type.value==='result-tests' && (r.event!=='condition' ||
         (!(Array.isArray(r.inputs) && r.inputs.length) && !Number.isSafeInteger(r.after_event))))return false;
      if(type.value==='calculations' && !calculationRow(r))return false;
      if(type.value==='external' && !externalCall(r)) return false;
      if(type.value==='tasks' && !r.event.startsWith('task_') && !r.event.startsWith('coroutine_')) return false;
      if(type.value==='callbacks' && r.event!=='callback' && !r.event.startsWith('callback_')) return false;
      if(type.value==='lines' && !['line_summary','step'].includes(r.event)) return false;
      if(type.value==='issues' && ((r.event==='callback_yield' && r.waiting===true) || !['task_pending','task_error','task_yield','coroutine_error','protected_error','callback_error','callback_yield','error','limit','blocked'].includes(r.event))) return false;
      if(threadId!==null) return [r.thread,r.task_thread,r.callback_thread,r.resumed_thread].includes(threadId);
      const group=repetitions.get(r);
      if(group){
        if(byNumber!==null) return group.block.some(item=>item.line===byNumber);
        return !q || group.block.some(item=>item.event.includes(q)||item.code.toLowerCase().includes(q));
      }
      if(byNumber!==null) return r.line===byNumber;
      return !q || r.event.toLowerCase().includes(q) || r.code.toLowerCase().includes(q) ||
        (type.value==='calculations' && calculationValue(r).toLowerCase().includes(q));
    });
    if(type.value==='recent') rows=rows.slice(-25);
    list.replaceChildren(); list.scrollTop=0;
    el('event-count').textContent=rows.length.toLocaleString();
    if (!rows.length) {
      const empty=label('div',branchFilter?'No matching jump sites.':'No matching events.');
      empty.className='event-empty'; list.append(empty);
    }
    let n=0;
    function more() {
      const end=Math.min(n+250,rows.length);
      while(n<end) {
        const r=rows[n++], button=document.createElement('button');
        const line=validLine(r.line)?r.line:0;
        button.dataset.kind=r.event;
        const stamp=type.value==='tasks' && Number.isSafeInteger(r.task_thread) && Number.isFinite(r.virtual_time)
          ? '#'+r.task_thread+' · '+Number(r.virtual_time.toFixed(4))+'s'+
            (Number.isSafeInteger(r.argument_count) && r.argument_count>=0?
              ' · '+r.argument_count+(r.argument_count===1?' arg':' args'):'')+'  ':'';
        const group=repetitions.get(r);
        const kind=type.value==='result-tests'?(Array.isArray(r.inputs)&&r.inputs.length?'input':'nearby'):group?'× '+group.count.toLocaleString():type.value==='external' && r.event==='call'?'simulated':r.event;
        const calculation=type.value==='calculations' && calculationValue(r);
        const display=calculation && r.event==='read'?r.code.replace(/^do local _ = (.+) end$/,'$1'):r.code;
        button.append(label('small',line?'L'+line:'—'),label('b',kind),label('code',stamp+display+(calculation?' → '+calculation:'')));
        button.onclick=()=>{
          list.querySelector('.at-line')?.classList.remove('at-line');
          button.classList.add('at-line');
          showContext(group?.block.find(item=>item.line===byNumber)||group?.block[0]||r);
          if(group) repeatNav(group);
          if(r.event==='clone_member'||(r.event==='call'&&r.action==='Clone')){
            const nav=label('div','');
            nav.className='event-links';
            if(r.event==='clone_member' && Number.isSafeInteger(r.clone_seq)){
              const root=events.find(e=>e.event==='call' && e.action==='Clone' && e.seq===r.clone_seq);
              if(root){
                const jump=label('button','Show clone');
                jump.onclick=()=>showRecord(root);
                nav.append(jump);
              }
            }else if(Number.isSafeInteger(r.seq)){
              const copies=events.filter(e=>e.event==='clone_member' && e.clone_seq===r.seq);
              if(copies.length){
                const jump=label('button','Show copies · '+copies.length);
                jump.onclick=()=>focusActivity([r,...copies],'Cloned objects');
                nav.append(jump);
              }
            }
            if(nav.childElementCount) preview.prepend(nav);
          }
          if(externalCall(r) || (['output','call','read','write'].includes(r.event) && Array.isArray(r.inputs) && r.inputs.length)){
            const nav=label('div','');
            nav.className='event-links';
            const jump=label('button',r.event==='output'?'Show output':r.event==='call'?'Show call':'Show code');
            jump.onclick=()=>showRecord(r);
            nav.append(jump);
            previewLink(nav,r);
            if(Array.isArray(r.inputs) && r.inputs.length){
              const inputs=label('button','Show inputs');
              inputs.onclick=()=>showInputs(r);
              nav.append(inputs);
            }
            preview.prepend(nav);
          }
          const targetThread=r.resumed_thread??r.task_thread;
          if(['tasks','issues'].includes(type.value) && Number.isSafeInteger(targetThread)){
            const nav=label('div','');
            nav.className='event-links';
            const jump=label('button','Show thread #'+targetThread);
            jump.onclick=()=>showThread(targetThread);
            nav.append(jump);
            deliveryLink(nav,r);
            preview.prepend(nav);
          }
          if(r.event==='condition'){
            const nav=label('div','');
            nav.className='event-links';
            const jump=label('button','Show in path');
            jump.onclick=()=>{
              type.value='path'; filter.value=''; render();
              const i=activity.indexOf(r);
              if(i<0)return;
              code.focus();code.setSelectionRange(offsets[i],offsets[i]+r.code.length,'backward');
              code.scrollTop=Math.max(0,(codeText.slice(0,offsets[i]).split('\n').length-4)*parseFloat(getComputedStyle(code).lineHeight));
              syncLine();
            };
            nav.append(jump);
            const direct=Array.isArray(r.inputs) && r.inputs.length>0;
            const nearby=Number.isSafeInteger(r.steps_after_event) && r.steps_after_event>0 && r.steps_after_event<=64;
            const refs=direct?r.inputs.slice(0,16):nearby?[r.after_event]:[];
            for(const seq of refs){
              if(!Number.isSafeInteger(seq)||seq<1||!Number.isSafeInteger(r.seq)||seq>=r.seq)continue;
              const matches=events.filter(x=>x.seq===seq);
              if(matches.length!==1)continue;
              const src=matches[0];
              if(events.indexOf(src)>=events.indexOf(r)||src.thread!==r.thread||
                 !['read','write','call','calculation'].includes(src.event))continue;
              const title=direct?'Comparison input':'Earlier event · '+r.steps_after_event+' steps before';
              const text=src.code.slice(0,512).replace(/^do local _ = (.+) end$/,'$1');
              const value=calculationValue(src);
              preview.prepend(label('pre',title+'\n'+text+(value?' → '+value:'')));
            }
            if(validLine(r.destination_line)){
              const next=label('button','Next · L'+r.destination_line);
              next.onclick=()=>context(r.destination_line);
              nav.append(next);
            }
            preview.prepend(nav);
          }
          if(branchFilter||type.value==='connections'||type.value==='calls'){
            const nav=document.createElement('div');
            nav.className='event-links';
            const links=branchFilter
              ?[['Branch',line],['Jump',r.jumps>0?r.jump_line:null],['Fallthrough',r.passes>0?r.pass_line:null]]
              :[[type.value==='calls'?'Caller':'Registered',line],['Definition',r.definition],['Closed',r.closed]];
            for(const [name,pos] of links){
              if(!validLine(pos)) continue;
              const jump=label('button',name+' L'+pos);
              jump.onclick=()=>{context(pos);preview.prepend(nav);};
              nav.append(jump);
            }
            if(branchFilter) branchActivity(nav,r);
            if(type.value==='connections' && r.runs?.length){
              const picker=document.createElement('select');
              picker.setAttribute('aria-label','Callback invocation');
              r.runs.forEach((run,i)=>picker.add(new Option('#'+(i+1)+' · L'+run.begin.line+' · '+run.status,String(i))));
              const jump=label('button','Show invocation');
              jump.onclick=()=>{
                const run=r.runs[picker.selectedIndex];
                if(run.scheduled) return showThread(run.begin.callback_thread,run.begin,run.end);
                showRecord(run.begin,run.end||run.begin);
              };
              nav.append(picker,jump);
              picker.onchange=()=>deliveryLink(nav,r.runs[picker.selectedIndex].begin);
              picker.onchange();
            }
            preview.prepend(nav);
          }
        };
        list.append(button);
      }
      if(n<rows.length) {
        const next=label('button','Show more');next.onclick=()=>{next.remove();more();};list.append(next);
      }
    }
    more();
    const focus=type.value==='recent'?[...rows].reverse():rows;
    const initial=focus.find(r=>validLine(r.line)||(r.event==='limit'&&Array.isArray(r.recent_steps)&&r.recent_steps.length));
    showContext(repetitions.get(initial)?.block[0]||initial);
  }
  function updateSource(rows,external){
    observedLines.clear(); observedSteps.clear();
    if (linked) for (const r of rows) {
      const count=r.event==='step'?1:r.event==='line_summary'?r.steps:0;
      if (!Number.isSafeInteger(count) || count<=0 || count>50000000 || r.line<=0 || r.line>sourceLines.length) continue;
      observedLines.add(r.line);
      observedSteps.set(r.line,(observedSteps.get(r.line)||0)+count);
    }
    graph.traceDirty=true;
    for (const row of document.querySelectorAll('#source-view .code')) {
      const line=Number(row.dataset.sourceLine), count=observedSteps.get(line);
      row.classList.toggle('observed',!!count);
      row.querySelector('.step-count')?.remove();
      if(count && row.id==='stmt-'+byLine.get(line)) {
        const button=label('button',count.toLocaleString()+' steps');
        button.className='step-count';
        button.title='All VM steps at source line '+line+' · click for events';
        button.onclick=e=>{
          e.stopPropagation();
          historyStack.push({view:'source',top:window.scrollY});
          switchView('luau');type.value='all';filter.value=':'+line;render();
        };
        row.append(button);
      }
    }
    const badge=el('seen-label');
    badge.hidden=!observedLines.size;
    badge.textContent=(external?'Imported · ':'')+observedLines.size.toLocaleString()+' observed lines';
  }
  function load(rows,external,message,merged=null,reports=[rows]) {
    // Older logger versions only emitted a reason for the terminal limit row.
    if(Array.isArray(rows) && rows.at(-1)?.event==='limit' && !rows.at(-1).code) {
      const end=rows.at(-1);
      end.code='-- stopped: '+String(end.reason||'limit');
      end.line=-1;
    }
    if(!Array.isArray(rows)||!rows.length||rows.length>20000||rows.some(r=>!r||typeof r.event!=='string'||typeof r.code!=='string'||!Number.isInteger(r.line))) throw Error('Expected 1–20,000 karity-logger events.');
    scope.remove();
    imported=external;
    expanded=cleanExpanded=false;
    const current=Overview.set(reports);
    dynamicTrace=current?.dynamic;
    const dynamicOption=type.querySelector('[value="dynamic"]');
    dynamicOption.disabled=!dynamicTrace?.calls.length&&!dynamicTrace?.accesses.length;
    dynamicOption.textContent='Calls & state'+(dynamicOption.disabled?'':' · '+dynamicTrace.retained+' calls · '+dynamicTrace.writes+' writes');
    linked=!reportOnly && !!current?.linked;
    stacks=indexStacks(rows);
    indexActivitySites(rows);
    indexDirectRuns(rows);
    compactRows=null;
    levels.hidden=rows[0].event!=='start';
    buildCode(rows);
    el('copy-activity').disabled=!activity.length;
    const calculations=rows.filter(calculationRow);
    const calc=type.querySelector('[value="calculations"]');
    calc.disabled=!calculations.length;
    calc.textContent='Calculations · '+calculations.filter(r=>!r.sample_limit).length+
      (calculations.some(r=>r.sample_limit)?'+':'');
    const samples=rows.filter(r=>r.event==='condition');
    const partial=rows.some(r=>r.event==='condition_limit');
    const opt=type.querySelector('[value="conditions"]');
    opt.textContent='Comparisons · '+samples.length+(partial?'+':'');
    opt.disabled=!samples.length;
    type.querySelector('[value="path"]').disabled=!samples.length;
    plan=staticPaths(rows);
    type.querySelector('[value="static"]').disabled=!plan;
    vmFlow=projection=fragments=outputFlow=null;
    try{
      vmFlow=renderVMFlow(rows);
      projection=projectVM(vmFlow,rows);
    }catch{/* Untrusted optional metadata must not hide raw events. */}
    try{fragments=vmFragments(vmFlow,rows);}catch{/* Keep the underlying flow accessible. */}
    try{outputFlow=vmOutputFlow(rows);}catch{/* Raw events remain available. */}
    const outputOption=type.querySelector('[value="output-flow"]');
    outputOption.disabled=!outputFlow;
    outputOption.textContent='Output flow'+(outputFlow?' · '+outputFlow.events.length:'');
    const fragmentOption=type.querySelector('[value="fragments"]');
    fragmentOption.disabled=!fragments;
    fragmentOption.textContent='VM fragments'+(fragments?' · '+fragments.items.length:'');
    type.querySelector('[value="projection"]').disabled=!projection;
    type.querySelector('[value="projection"]').textContent=projection?.partial?'VM code · partial':'VM code · inferred';
    if(current&&vmFlow)current.vmSummary={projection,steps:vmFlow.graph.steps.length,
      fragments:fragments?.items?.length||0,partial:!!vmFlow.graph.partial};
    type.querySelector('[value="vm"]').disabled=!vmFlow;
    const exploration=rows.at(-1)?.exploration;
    if(plan)message+=' · Static paths available';
    if(Array.isArray(exploration?.attempts)&&Array.isArray(exploration.added)){
      message+=' · '+(1+exploration.attempts.length)+' runs · '+exploration.added.length+' retained · activity from run 1';
      if(!merged)merged=exploredTrace(rows);
    }
    // Decompiled and merged runs share the same observed-only contract.
    // The Combined view can additionally include marked static paths.
    const observed=current?.stages.render==='conflicting'?null:current?.render&&current.stages.coverage?decompileTrace(rows):current?.render;
    lifted=merged||observed||(!current?decompileTrace(rows):null);
    const decompiled=type.querySelector('[value="decompiled"]');
    decompiled.disabled=!lifted;
    decompiled.textContent='Decompiled'+(merged?' · '+merged.runs+' runs':'')+(lifted?.holes?' · '+lifted.holes+' unobserved':'');
    const flow=rows.at(-1);
    const available=flow.event==='return' && Array.isArray(flow.regions) && flow.regions.length>0 && flow.regions.length<=1200;
    type.querySelector('[value="control"]').disabled=!available;
    el('flow-toggle').hidden=!available;
    el('path-toggle').hidden=!samples.length;
    el('path-toggle').textContent='Path · '+samples.length+(partial?'+':'');
    const computedSites=comparisonCounts(transitions(rows),samples), computedConnections=registrations(rows);
    events=rows; sites=computedSites; connections=computedConnections; calls=callSites(rows);
    if(!reportOnly) updateSource(rows,external);
    const stopped=events.at(-1)?.event==='limit';
    if(stopped){
      const end=events.at(-1);
      message='Stopped · '+(end.reason||'limit');
      if(Number.isSafeInteger(end.observed_steps)) message+=' · '+end.observed_steps.toLocaleString()+' steps';
      if(end.summary_partial===true) message+=' · partial summary';
    }
    if(events.at(-1)?.event==='suspended') message=events.at(-1).main_returned===true?
      'Main returned · background tasks pending':'Main thread waiting';
    if(events.at(-1)?.event==='suspended'&&events.at(-1).reason==='event budget')message+=' · Event budget reached';
    const blocked=events.filter(r=>r.event==='blocked').length;
    const loadSite=events.find(r=>r.event==='blocked'&&
      (['load','loadstring'].includes(r.operation)||r.code==='-- dynamic load blocked'));
    if(loadSite) message='Dynamic load captured · blocked · '+message;
    const compiled=events.filter(r=>r.event==='source_load'&&r.compiled===true).length;
    const failedLoads=events.filter(r=>r.event==='source_load'&&r.compiled===false).length;
    if(compiled||failedLoads)message+=' · Local loads '+compiled+' compiled, '+failedLoads+' failed';
    if(blocked && (!loadSite || blocked>1)) message+=' · '+blocked+' blocked';
    const header=events[0];
    if(header.opaque_geometry===true){
      message+=' · Geometry unknown';
      if(header.approximate_run?.status==='error')message+=' · Estimated path failed';
    }
    if(header.effects_only===true)
      message+=header.optimization===1?' · Optimized effects only':' · Effects only';
    else if(header.effects_retry){
      const n=header.effects_retry.steps;
      const name=header.effects_retry.optimization===1?'Optimized retry':'Retry';
      message+=Number.isSafeInteger(n) && n>=0?' · '+name+' '+n.toLocaleString()+' steps':' · Retry interrupted';
    }
    if(header.compact_retry || header.compact===true){
      const n=header.compact_retry?.steps??events[events.length-1]?.observed_steps;
      message+=Number.isSafeInteger(n) && n>0?' · Compact '+n.toLocaleString()+' steps':' · Compact interrupted';
      if(header.angle_sqrt==='float32')message+=' · Float32 angle trace';
      else if(header.compact_retry?.angle_sqrt==='float32')message+=' · Float32 angle retry';
    }
    if([32,64].includes(header.dump_width)&&Array.isArray(header.layout_attempts)){
      const size=header.dump_width, word=header.long_width;
      const label=word===32 && size===64?'LLP64':word===32?'ILP32':word===64 && size===64?'LP64':size+'-bit dump';
      message+=' · '+label;
      if(header.layout_attempts.length>1)message+=' · '+header.layout_attempts.length+' layouts tested';
    }
    const omitted=events.at(-1)?.omitted_waits;
    if(Number.isSafeInteger(omitted)&&omitted>0)
      message+=' · '+omitted.toLocaleString()+' repeated waits omitted';
    const childErrors=events.filter(r=>r.event==='task_error'||r.event==='callback_error');
    const firstFailure=childErrors[0];
    if(firstFailure){
      const count=childErrors.length;
      const detail=count+' background error'+(count===1?'':'s')+
        (validLine(firstFailure.line)?' · L'+firstFailure.line:'');
      if(message==='Trace finished') message='Main returned';
      message+=' · '+detail;
    }
    const waiting=events.filter(r=>r.event==='task_pending').length;
    if(waiting) message+=' · '+waiting+' pending';
    const expired=events.filter(r=>r.event==='task_resume' && r.timed_out===true).length;
    if(expired) message+=' · '+expired+' timed out';
    if(outputFlow)message+=' · '+outputFlow.events.length+' linked event'+(outputFlow.events.length===1?'':'s');
    if(fragments&&!projection)message+=' · '+fragments.items.length+' VM fragments';
    else if(vmFlow?.graph.partial)message+=' · VM flow available ('+vmFlow.captures.length+' partial)';
    status.textContent=message+'  ·  '+events.length+' events  ·  '+sites.length+' jump sites';
    const failed=rows.at(-1)?.event==='error';
    const nativeTrace=rows[0].event==='start' && rows.some(r=>['call','write','output'].includes(r.event));
    const preferIR=lifted?.structures && !lifted.holes && lifted.blocks.length<=500 && !blocked &&
      !childErrors.length && !waiting && !rows.some(r=>r.event.endsWith('_error')||r.external===true);
    const inputs=rows.find(r=>r.event==='ui_choices' && Array.isArray(r.ui_paths));
    if(inputs)status.textContent+=' · '+inputs.ui_paths.length+' simulated inputs';
    type.value=inputs?'clean':stopped?'recent':projection&&!projection.partial?'projection':vmFlow&&!vmFlow.graph.partial&&!merged&&!blocked&&!failed?'vm':merged||preferIR?'decompiled':nativeTrace?'clean':rows[0].event==='start'?'code':failed?'issues':'activity';
    filter.value=''; save.disabled=false; render();
    if(loadSite && rows[0].isolation==='linux-seccomp-v1'){
      showRecord(loadSite);
    }else if(failed && (type.value==='code'||type.value==='clean')){
      const index=activity.length-1;
      let start=offsets[index]??0;
      // Clean output may separate the failure from earlier statements.
      if(type.value==='clean')while(codeText[start]==='\n')start++;
      code.setSelectionRange(start,codeText.length);
      code.scrollTop=code.scrollHeight;
      syncLine();
    }else if(firstFailure && (type.value==='code'||type.value==='clean') && activity.includes(firstFailure)){
      showRecord(firstFailure);
    }
  }
  const live=el('trace-live'),tail=el('trace-tail');
  let pollTimer=0;
  async function pollTrace(id){
    if(!id||id!==activeRun||typeof window.pywebview?.api?.luau_progress!=='function') return;
    try {
      const state=await window.pywebview.api.luau_progress(id);
      if(id!==activeRun) return;
      if(state && !stop.disabled && Array.isArray(state.rows)){
        if(live.hidden){
          live.hidden=false;
          el('event-layout').inert=true;
          save.disabled=el('copy-activity').disabled=true;
        }
        status.textContent='Tracing · '+(state.elapsed_ms/1000).toFixed(1)+' s · '+Math.ceil(state.bytes/1024).toLocaleString()+' KiB';
        const rows=state.rows.slice(-8).map(r=>{
          const row=label('div','');
          row.append(label('small',validLine(r.line)?'L'+r.line:'—'),label('code',r.code));
          return row;
        });
        tail.replaceChildren(...rows);
        if(!rows.length) tail.append(label('p','Waiting for activity…'));
        tail.scrollTop=tail.scrollHeight;
      }
    } catch {
      // Status is optional. The confirmed trace owns the final report.
    }
    if(id===activeRun) pollTimer=setTimeout(()=>pollTrace(id),250);
  }
  function finishProgress(){
    activeRun='';
    clearTimeout(pollTimer);
    if(live.hidden) return;
    live.hidden=true;
    tail.replaceChildren();
    el('event-layout').inert=false;
    save.disabled=!events.length;
    el('copy-activity').disabled=!activity.length;
  }
  stop.onclick=async()=>{
    const id=activeRun;
    if(!id) return;
    stop.disabled=true;
    try {
      const accepted=await window.pywebview.api.stop_luau(id);
      if(id===activeRun && accepted) status.textContent='Stopping…';
    } catch(err) {
      if(id===activeRun) status.textContent=err.message;
    } finally {
      if(id===activeRun) stop.disabled=false;
    }
  };
  async function run(action) {
    if(reportOnly) return;
    const explore=action==='explore';
    el('explore-luau').disabled=true;
    if(el('logger-runtime')) el('logger-runtime').disabled=true;
    check.disabled=traceButton.disabled=el('trace-mode').disabled=el('import-events').disabled=true;
    try {
      status.textContent=action==='check'?'Checking…':'Waiting for trace…';
      if (!window.pywebview?.api?.luau) throw Error('Requires the luaRE desktop app.');
      if(action==='trace'||explore){
        const id=activeRun=crypto.randomUUID();
        pollTimer=setTimeout(()=>pollTrace(id),250);
        stop.hidden=false;stop.disabled=false;
        traceButton.hidden=true;
      }
      const mode=el('trace-mode').value;
      const runtime=el('logger-runtime')?.value||'';
      const isolated=runtime.startsWith('isolated-')?runtime:'';
      const result=await window.pywebview.api.luau(action,sourceDigest,mode==='summary',activeRun,isolated);
      if (result.error) throw Error(result.error);
      if (action==='check' && events.length && events[0].event==='start') {
        status.textContent=result.exit?result.events.at(-1).code:'Syntax OK · trace retained';
        return;
      }
      load(result.events,false,result.exit?'Exit '+result.exit:action==='check'?'Syntax OK':'Trace finished');
    } catch(e) { status.textContent=e.message; }
    finally {el('explore-luau').disabled=false;if(el('logger-runtime')) el('logger-runtime').disabled=false;finishProgress();stop.hidden=true;traceButton.hidden=reportOnly||!appMode;check.disabled=traceButton.disabled=el('trace-mode').disabled=el('import-events').disabled=false;}
  }
  function updateIsolation(){
    const isolated=el('logger-runtime')?.value.startsWith('isolated-');
    el('explore-luau').hidden=reportOnly||!appMode||el('logger-runtime')?.value!=='isolated-luau';
    el('trace-mode').hidden=reportOnly||!appMode||isolated;
    check.hidden=reportOnly||!appMode||isolated;
    traceButton.title=isolated?'Linux seccomp worker required':'Execute trusted code after confirmation';
  }
  el('logger-runtime')?.addEventListener('runtimechange',updateIsolation);
  updateIsolation();
  el('explore-luau').onclick=()=>run('explore');
  check.onclick=()=>run('check'); traceButton.onclick=()=>run('trace');
  el('import-events').onclick=()=>el('event-file').click();
  el('event-file').onchange=async e=>{
    const files=Array.from(e.target.files); if(!files.length) return;
    e.target.value='';
    try {
      if(files.length>8||files.reduce((n,f)=>n+f.size,0)>16*1024*1024)
        throw Error('Select up to 8 traces totaling at most 16 MiB.');
      const reports=[];
      for(const file of files){
        const lines=(await file.text()).trim().split(/\r?\n/);
        if(lines.length>20000) throw Error('Too many events.');
        const rows=[];
        for(const [i,line] of lines.entries()){
          try{rows.push(JSON.parse(line));}
          catch(e){
            if(i!==lines.length-1||!rows.length||!line.trimStart().startsWith('{'))throw e;
            rows.push({event:'limit',reason:'truncated or invalid final record',line:-1,code:'-- truncated JSONL'});
          }
        }
        reports.push(rows);
      }
      let merged=null, message='Imported';
      if(reports.length>1){
        try{merged=mergeTraceCoverage(reports);message='Merged '+reports.length+' runs'+(merged.runs<reports.length?' · '+merged.runs+' unique':'')+' · Activity and export use run 1';}
        catch{message='Separate reports · coverage not merged · Activity uses run 1';}
      }
      load(reports[0],true,message,merged,reports);
    } catch(err) {status.textContent=err.message.slice(0,140);}
  };
  el('copy-activity').onclick=async()=>{
    const text=codeText;
    try { await navigator.clipboard.writeText(text); status.textContent='Activity copied'; }
    catch { status.textContent='Clipboard unavailable'; }
  };
  save.onclick=async()=>{
    if ((reportOnly||appMode) && window.pywebview?.api?.save_events) {
      try {
        if (await window.pywebview.api.save_events(events)) status.textContent='Saved '+events.length+' events';
      } catch (err) {status.textContent=err.message;}
      return;
    }
    const a=document.createElement('a'); a.download=(reportOnly?'trace':sourceName)+'.jsonl';
    a.href=URL.createObjectURL(new Blob([events.map(r=>JSON.stringify(r)).join('\n')+'\n'],{type:'application/x-ndjson'}));
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  el('flow-toggle').onclick=()=>{
    type.value=type.value==='control'?'code':'control';
    type.onchange();
  };
  el('path-toggle').onclick=()=>{
    type.value=type.value==='path'?'code':'path';
    type.onchange();
  };
  for(const button of levels.children)button.onclick=()=>{
    type.value=button.dataset.level;
    type.onchange();
  };
  type.onchange=()=>{cursor=0;filter.value='';render();};
  filter.oninput=()=>{cursor=0;if(code.hidden||!filter.value) render();};
  if(reportOnly){
    el('import-events').hidden=true;
    const open=()=>window.pywebview?.api?.open_file();
    el('open').onclick=open;
    document.addEventListener('keydown',e=>{
      if(e.ctrlKey && e.key.toLowerCase()==='o'){e.preventDefault();open();}
    });
    try {load(JSON.parse(el('report-data').textContent),true,'Imported');}
    catch(err){status.textContent=err.message.slice(0,140);}
  }else context(0);
})();
