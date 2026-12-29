// Display only. Keep the primary Activity stream and JSONL export unchanged.
const Overview=(()=>{
  const source=typeof analysisSource==='undefined'?null:analysisSource;
  const button=document.createElement('button');
  button.id='analysis-open';button.textContent='Analysis';
  document.getElementById('save-events').before(button);
  const modal=document.createElement('dialog');
  modal.id='analysis-overview';
  const bar=document.createElement('header'),panel=document.createElement('section');
  panel.id='analysis-content';
  modal.append(bar,panel);document.body.append(modal);
  const make=(tag,text,parent=panel)=>{
    const node=document.createElement(tag);node.textContent=text;parent.append(node);return node;
  };
  const tabs=['Original','Static','Dynamic','Combined','Diagnostics'];
  let selected='Combined',reports=[],data=null,current=null,problem='',legacyState=null;
  let sites=new Map(),links=new Map();
  const actions=tabs.map(name=>{
    const b=make('button',name,bar);
    b.onclick=()=>{selected=name;draw();};return b;
  });
  const save=make('button','Save analysis',bar);
  make('button','Close',bar).onclick=()=>modal.close();
  const plugin=()=>typeof pluginsState!=='undefined'?pluginsState.latest:null;
  const sourceJump=(sid,text)=>{
    if(!sid||!source)return make('div',text);
    const b=make('button',text);
    b.onclick=()=>{modal.close();jumpToSource(sid);};
    return b;
  };
  function state(){
    const job=plugin();
    if(problem||job?.status==='error')return 'Analysis error';
    if(job?.status==='complete'&&source&&job.source_sha256!==source.source.hash||
       current?.diagnostics.some(d=>d.type==='CONFLICTING'))return 'Conflicting result';
    if(current?.partial||['fragments only','structure only'].includes(job?.details?.kind))return 'Partial result';
    if(job?.details?.kind==='unparsed')return 'Unsupported';
    if(current||legacyState)return source?'Both available':'Dynamic result available';
    return source?'Static result available':'Unsupported';
  }
  function archiveView(index,parent=panel){
    const box=make('details','',parent);
    box.className='instruction-index';
    make('summary','Full IR'+(index.prior?' · separate worker':'')+' · '+index.functions+
      ' functions · '+index.sites+' instructions · '+index.observed+' observed · '+index.steps+' visits',box);
    let built=false;
    box.ontoggle=()=>{
      if(!box.open||built)return;
      built=true;
      const form=make('form','',box);
      function field(name,max,value){
        const control=make('input','',make('label',name+' ',form));
        control.type='number';control.min=0;control.max=max;control.value=value;
        control.required=true;control.style.width='7em';control.setAttribute('aria-label',name);
        return control;
      }
      const proto=field('Function',1048575,index.root),pc=field('PC',4194303,0);
      make('button','Go',form).type='submit';
      const prev=make('button','Previous',form),next=make('button','Next',form);
      prev.type=next.type='button';
      const caption=make('div','',box),body=make('pre','',box);
      body.style.maxHeight='50vh';body.style.overflow='auto';
      function show(start){
        const id=proto.valueAsNumber;
        try{
          const info=index.info(id);
          pc.value=start;
          const page=index.block(id,start);
          prev.disabled=page.previous===undefined;next.disabled=page.next===undefined;
          prev.onclick=()=>show(page.previous);next.onclick=()=>show(page.next);
          caption.textContent='ƒ'+id+' · '+info.params+' params · '+info.observed+' / '+info.sites+
            ' sites observed · '+info.pool+' constants · '+info.localCount+' locals';
          const rows=document.createDocumentFragment();
          let focus=null;
          for(const [i,r] of page.rows.entries()){
            const op=page.ops[i],value=op[10];
            let literal=value==null?'':String(value).slice(0,140);
            if(r.k!==null&&r.k>=0&&r.k<info.pool){
              const raw=index.constant(id,r.k);
              if(raw instanceof Uint8Array&&raw.length>128)literal='['+raw.length+' bytes]';
            }
            const note=r.k==null?'':'  K'+r.k+' '+literal;
            const row=make('span','PC '+r.pc+'   L'+r.line+'   '+(r.hits?'×'+r.hits:'[static]')+
              '   '+r.op+' '+r.a+' '+r.b+' '+r.c+'   D '+r.d+(r.aux===null?'':'   AUX '+r.aux)+note+'\n',rows);
            if(start>=r.pc&&start<r.next){focus=row;row.style.color='var(--accent)';}
          }
          body.replaceChildren(rows);
          body.scrollTop=focus?focus.offsetTop-body.firstChild.offsetTop:0;
        }catch{
          prev.disabled=next.disabled=true;
          caption.textContent='Unknown function or PC';body.replaceChildren();
        }
      }
      form.onsubmit=e=>{e.preventDefault();show(pc.valueAsNumber);};
      proto.onchange=()=>{pc.value=0;};
      show(0);
    };
  }
  function showInputs(profile,conditions,seed,arg){
    if(!profile)return;
    make('pre','Seed '+seed+' · argument '+(arg??'none')+'\n'+JSON.stringify(profile).slice(0,1024));
    for(const c of conditions||[]){
      if(typeof c?.predicate==='string' && typeof c.result==='boolean')
        make('div',c.predicate.slice(0,512)+' → '+c.result);
    }
  }
  function draw(){
    panel.replaceChildren();panel.scrollTop=0;
    actions.forEach((b,i)=>b.setAttribute('aria-pressed',String(tabs[i]===selected)));
    const job=plugin(),v=current;
    make('strong',state()+'  ·  '+(source?'Source CFG':'Saved report')+
      (job?.plugin_id?'  ·  '+job.plugin_id+' '+job.status:''));
    if(problem)make('pre',problem);
    if(v){
      make('div',v.runtime+'  ·  '+v.status+'  ·  '+v.usage.events+' events  ·  '+
        (v.usage.ms==null?'duration unknown':v.usage.ms+' ms')+'  ·  '+data.runs.length+' primary reports  ·  '+
        v.related.length+' related records');
      make('div','Branch samples '+v.counts.retained+' / '+(v.counts.total??'unknown')+
        '  ·  '+v.diagnostics.length+' diagnostics  ·  '+(v.linked?'source matched':'no source link'));
    }
    if(selected==='Original'){
      make('pre',source?originalSource:'Open the source and import its JSONL to link statements.');
    }else if(selected==='Static'){
      if(source)make('div',source.functions.length+' function declarations  ·  '+source.blocks.length+' blocks');
      if(job?.status==='complete'){
        make('h3','Plugin candidate · '+(job.details?.kind||'text')+' · '+(job.details?.elapsed_ms??'?')+' ms');
        make('pre',job.result);
      }
      if(legacyState?.static_result)make('pre',legacyState.static_result);
      const plan=reports.length&&staticPaths(reports[0]);
      if(plan)make('pre',plan.blocks.map(b=>b.text).join('\n'));
      if(source)for(const s of source.statements.slice(0,1000))sourceJump(s.id,'L'+s.line+'  @'+s.id+'   '+s.text.slice(0,240));
      if((source?.statements.length||0)>1000)make('div','First 1,000 statements · see Source for all');
    }else if(selected==='Dynamic'){
      if(legacyState)make('pre',legacyState.dynamic_result??legacyState.reconstructed);
      for(const [i,r] of (data?.runs||[]).entries()){
        make('h3','Run '+(i+1)+' · '+r.runtime+' · '+r.status);
        make('div','Sampled events · statement numbers and instruction outcomes');
        make('pre',r.visits.slice(0,500).map(x=>x.label).join(' ')+(r.visits.length>500?' …':''));
        if(r.detailOrder.length){
          make('div','Operation tape · separate sample');
          make('pre',r.detailOrder.slice(0,150).map(x=>'#'+x.tick+' PC '+x.key+' → '+x.destination).join('  '));
        }
        if(r.render){
          make('h3','Reconstructed candidate · syntax and behavior untested');
          for(const [j,b] of r.render.blocks.slice(0,500).entries())sourceJump(r.mapped[j].sid,b.text);
          if(r.render.blocks.length>500)make('div','First 500 blocks · see Decompiled for all');
        }
        make('h3','Observed effects · first 300');
        for(const e of r.evidence.slice(0,300))sourceJump(e.sid,'#'+e.at+'  '+e.type+'   '+String(e.code).slice(0,512));
      }
    }else if(selected==='Diagnostics'){
      if(job?.error)make('pre',job.error);
      for(const [i,r] of (data?.runs||[]).entries()){
        make('h3','Run '+(i+1)+' · '+r.engine+' · '+(r.source||'unknown source'));
        make('pre',JSON.stringify({stages:r.stages,settings:r.settings,usage:r.usage,windows:r.windows,stop:r.stop},null,2));
        for(const d of r.diagnostics)make('div',d.type+'  '+(d.at?'#'+d.at+'  ':'')+d.kind+'  '+d.detail);
        const saved=reports[i][0]?.analysis_snapshot;
        if(saved)make('pre','Saved metadata\n'+JSON.stringify(saved,null,2).slice(0,64000));
      }
    }else{
      if(job?.status==='complete'){
        make('div','Static candidate · '+(job.details?.kind||'unspecified')+' · '+(job.result_sha256||'unknown revision').slice(0,12));
        if(v?.linked&&job.source_sha256===source.source.hash){
          const original=new Map(),repeats=new Set();
          for(const s of source.statements){
            if(original.has(s.text))repeats.add(s.text);
            original.set(s.text,s);
          }
          const lines=job.result.split(/\r?\n/).map(x=>x.trim()),counts=new Map();
          for(const t of lines)counts.set(t,(counts.get(t)||0)+1);
          const links=lines.map((t,i)=>counts.get(t)===1&&!repeats.has(t)&&original.has(t)?[i+1,original.get(t)]:null).filter(Boolean);
          make('div',links.length+' unchanged text candidates · bindings unverified');
          for(const [line,s] of links.slice(0,100)){
            sourceJump(s.id,'Plugin L'+line+' → L'+s.line+' · '+(v.blocks[s.block]?.visited?'block observed':'unobserved')+' · '+s.text.slice(0,100));
          }
        }
      }
      if(!v){make('div','No execution report loaded');return;}
      if(data.runs.length>1)make('div',data.consistent?'Same recorded observations':
        data.compatible?'Comparable runs':'Independent runs · coverage not linked');
      const next=new Map();
      for(const e of source?.edges||[]){
        if(!next.has(e.from))next.set(e.from,[]);
        next.get(e.from).push(e.label+' → '+e.to);
      }
      for(const [i,r] of data.runs.entries()){
        make('h3','Run '+(i+1)+'  ·  '+r.status+(r.changes.length?'  ·  '+r.changes.join(', '):''));
        showInputs(r.settings.profile,r.conditions,r.settings.seed);
        make('pre',r.outputs.slice(0,32).join('\n'));
        for(const other of r.related){
          make('div',other.kind+' · '+other.status+' · '+other.reason+' '+(other.changes||[]).join(', '));
          showInputs(other.profile,other.conditions,other.seed,other.arg);
          if(Array.isArray(other.observations?.outputs))
            make('pre',other.observations.outputs.slice(0,16).join('\n'));
          if(other.observations)make('pre',JSON.stringify(other.observations).slice(0,4096));
          if(other.openIndex){
            const button=make('button','Open trial IR');
            button.onclick=()=>{
              button.disabled=true;
              const target=document.createElement('div');button.after(target);
              try{archiveView(other.openIndex(),target);target.firstChild.open=true;}
              catch{target.textContent='Invalid trial index';}
            };
          }
          if(other.partialIR){
            const trial=other.partialIR;
            const detail=make('details','');
            make('summary','Trial IR · '+trial.observed+' observed sites · '+trial.functions+' functions',detail);
            for(const proc of trial.procedures)make('pre','-- ƒ'+proc.proto+' · inferred\n'+proc.text,detail);
            for(const x of trial.hot)make('div','ƒ'+x.proto+'  PC '+x.pc+'  '+(x.text||x.op)+' × '+x.hits,detail);
          }
        }
        if(r.indexIR)archiveView(r.indexIR);
        if(r.segments){
          const w=r.segments;
          const indexed=r.indexIR&&r.indexIR.prior===w.prior;
          make('h3',(indexed?'IR preview':'Partial IR')+(w.prior?' · separate worker':'')+(indexed||!w.reason?'':' · '+w.reason));
          if(!indexed)make('div',w.functions+' functions · '+w.observed+' observed sites · '+w.evictions+
            ' evictions · '+w.missing+' missing words in retained functions · '+w.omitted+' omissions');
          for(const proc of w.procedures)make('pre','-- ƒ'+proc.proto+' · inferred\n'+proc.text);
          if(w.hot.length)make('pre',w.hot.map(x=>'ƒ'+x.proto+'  PC '+x.pc+'  '+(x.text||x.op)+' × '+x.hits).join('\n'));
          const format=f=>'ƒ'+f.proto+'  PC '+f.pc+'  '+(f.origin==='static'?'[static] ':'')+f.text;
          if(w.fragments.length>120){
            make('pre',w.fragments.slice(0,48).map(format).join('\n'));
            const middle=make('details','');
            make('summary','Show '+(w.fragments.length-120)+' more statements',middle);
            make('pre',w.fragments.slice(48,-72).map(format).join('\n'),middle);
            make('pre',w.fragments.slice(-72).map(format).join('\n'));
          }else if(w.fragments.length)make('pre',w.fragments.map(format).join('\n'));
        }
        make('h3','Runtime sites · aggregate counts and sampled order');
        make('pre',r.order.slice(0,500).map(x=>x.label).join(' ')+(r.order.length>500?' …':''));
        for(const s of r.sites.slice(0,500)){
          const observed=s.total==null?'counts unknown':s.jumps+' jump / '+s.passes+' pass / '+s.unknown+' unknown';
          sourceJump(s.sid,'L'+s.line+'   PC '+s.key+'   '+observed+'   '+s.samples+' samples   '+
            (s.omitted??'?')+' omitted   '+(s.sid?'candidate @'+s.sid:'unmapped')+
            (next.has(s.sid)?'   static '+next.get(s.sid).join(' · '):''));
        }
        if(r.sites.length>500)make('div','First 500 sites · see Branches for all');
        const untouched=Object.entries(r.blocks).filter(([,b])=>!b.visited);
        make('h3',untouched.length+' unobserved or ambiguous blocks');
        for(const [id,b] of untouched.slice(0,200))sourceJump(id,'@'+id+(b.partial?'  ·  incomplete':'  ·  static only'));
      }
    }
  }
  button.onclick=()=>{draw();modal.showModal();};
  function set(input){
    reports=input;data=current=null;problem='';sites.clear();links.clear();
    try{
      data=Analysis.compare(reports,source);
      current=data.runs[0];
      if(current.linked){
        for(const s of current.sites)sites.set(s.key,s);
        const lineIDs=new Map();
        for(const s of source.statements)lineIDs.set(s.line,lineIDs.has(s.line)?null:s.block);
        for(const [id,b] of Object.entries(current.blocks))for(const key of b.sites){
          const s=sites.get(key);
          for(const [l,n] of [[s.jumpLine,s.jumps],[s.passLine,s.passes]]){
            if(!n||!lineIDs.get(l))continue;
            const k=id+'>'+lineIDs.get(l);
            links.set(k,(links.get(k)||0)+n);
          }
        }
      }
    }catch(e){problem='Optional analysis unavailable · '+e.message;}
    return current;
  }
  function block(node){
    if(!current?.linked)return null;
    const b=current.blocks[node.id];
    if(!b)return null;
    const counts=b.sites.map(k=>sites.get(k));
    const visits=counts.reduce((n,s)=>n+(s.total??s.samples),0);
    const label=(b.visited?'Visited':'Unobserved')+(b.partial?' · partial':'')+
      (counts.length?' · '+visits+(counts.some(s=>s.total==null)?'+':'')+' tests':b.steps?' · '+b.steps+' steps':'');
    return {visited:b.visited,label};
  }
  function edge(e){
    if(!current?.linked||!['true','false','branch','loop'].includes(e.label))return '';
    const n=links.get(e.from+'>'+e.to);
    return n?' · '+n+' line hits':current.blocks[e.from]?.partial?' · unknown':' · static only';
  }
  function legacy(state,output){
    if(!state?.mode)return;
    legacyState=state;
    let b=document.getElementById('legacy-projection');
    if(!b){
      b=make('button','Dynamic',document.getElementById('logger-status').parentElement);
      b.id='legacy-projection';
    }
    b.hidden=state.dynamic_result==null;
    if(b.dataset.run!==String(state.run)){b.dataset.run=state.run;b.textContent='Dynamic';}
    if(!b.hidden&&b.textContent==='Static')output.value=state.dynamic_result;
    b.onclick=()=>{
      const dynamic=b.textContent==='Dynamic';
      output.value=dynamic?state.dynamic_result:state.static_result;
      b.textContent=dynamic?'Static':'Dynamic';
    };
  }
  save.onclick=async()=>{
    if(!current)return;
    const job=plugin();
    const snapshot={schema:1,engine:current.engine,settings:current.settings,usage:current.usage,
      stages:current.stages,counts:current.counts,diagnostics:current.diagnostics.slice(0,128),
      source:current.linked?source.source:null,plugin:job&&current.linked?{
        id:job.plugin_id,status:job.status,result_sha256:job.result_sha256}:null,
      reports:data.runs.map(r=>({source:r.source,status:r.status,changes:r.changes}))};
    const rows=reports[0].slice();
    rows[0]={...rows[0],analysis_snapshot:snapshot};
    const blob=new Blob([rows.map(x=>JSON.stringify(x)).join('\n')+'\n'],{type:'application/x-ndjson'});
    if(blob.size>16*1024*1024){make('div','Snapshot exceeds 16 MiB · use Export for primary events');return;}
    try{
      if(window.pywebview?.api?.save_events)await window.pywebview.api.save_events(rows);
      else{
        const a=document.createElement('a');a.download='analysis.jsonl';a.href=URL.createObjectURL(blob);
        a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
      }
    }catch(e){make('div',e.message);}
  };
  save.disabled=true;
  return {block,edge,legacy,set(input){const v=set(input);save.disabled=!v;return v;}};
})();
