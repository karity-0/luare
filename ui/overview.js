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
  function recoveryView(r){
    const rows=r.render?.blocks||[],graph=r.definitions;
    const countLabel=(n,label)=>n+' '+label+(n===1?'':'s');
    if(r.observedResult){
      const {lines,result,other}=r.observedResult;
      const box=make('section','');box.className='recovery';
      make('strong','Observed result · this run only',box).className='recovery-title';
      make('div',countLabel(lines.length,'output')+' · '+
        (result===null?'return unknown':countLabel(result.length,'return value'))+
        (other?' · '+other+' other events excluded':'')+' · input logic not recovered',box).className='recovery-caption';
      make('pre',lines.map(x=>x.text).concat(result===null?[]:['return'+(result.length?' '+result.join(', '):'')]).join('\n'),box);
    }
    const vm=r.vmSummary;
    if(vm){
      const projection=vm.projection;
      make('h3','VM recovery · '+vm.steps+' steps · '+vm.fragments+' fragments');
      make('div',!projection?'Partial · check VM flow and observed events':
        (projection.partial?'Partial':'Candidate')+' · '+projection.outputs+' outputs · '+
        (projection.returned?'return recovered':'no recovered return'));
      if(projection)make('pre',projection.blocks.map(x=>x.text).join('\n'));
      if(!projection||projection.partial){
        const events=reports[0].filter(e=>['call','write','output','return','error'].includes(e.event));
        make('pre',events.slice(0,80).map(e=>'#'+e.seq+'  '+e.code).join('\n'));
      }
    }
    function fragments(pieces,prior){
      const box=make('section','');box.className='recovery';
      const heading=make('div','',box);heading.className='recovery-title';
      make('strong',prior?'Separate worker · fragments only':'Partial recovery · '+r.status,heading);
      const search=make('input','',heading);search.type='search';
      search.placeholder='Filter by function or text';
      search.setAttribute('aria-label',search.placeholder);
      const summary=make('div','',box);summary.className='recovery-caption';
      const items=pieces.map(f=>{
        const row=make('details','',box);
        const name='ƒ'+f.proto+(f.params?' ('+f.params.join(', ')+')':'');
        make('summary',name+' · '+(f.complete?'full instruction range':'fragment')+
          (f.nestedSource?' · nested source':'')+(f.captures?.length?' · captures '+f.captures.join(', '):'')+
          ' · '+countLabel(f.text.split('\n').length,'line'),row);
        row.ontoggle=()=>{if(row.open&&!row.querySelector('pre'))make('pre',f.text,row);};
        return {row,text:(row.textContent+' '+f.text).toLowerCase()};
      });
      search.oninput=()=>{
        const q=search.value.trim().toLowerCase();
        let n=0;
        for(const {row,text} of items){row.hidden=!text.includes(q);if(!row.hidden)n++;}
        summary.textContent=n+' / '+pieces.length+' fragments · behavior unverified';
      };
      search.oninput();
      if(items.length&&!prior)items[0].row.open=true;
    }
    if(r.parts?.pieces.length)fragments(r.parts.pieces,false);
    if(r.parts?.failures.length){
      const issues=make('details','');
      make('summary',countLabel(r.parts.failures.length,'recovery gap'),issues);
      for(const f of r.parts.failures)make('div','ƒ'+f.proto+' · PC '+(f.pc??'?')+' · '+f.reason,issues);
    }
    if(r.priorParts?.length)fragments(r.priorParts,true);
    const conflicts=r.diagnostics.filter(d=>d.type==='CONFLICTING');
    for(const d of conflicts.slice(0,8))make('div','Conflict · '+d.kind+' · '+d.detail).className='recovery-warning';
    const anchored=r.sites.filter(s=>s.method&&s.sid);
    if(anchored.length&&source){
      const items=new Map(source.statements.map(s=>[s.id,s.text]));
      const group=make('details','');
      make('summary',countLabel(anchored.length,'inferred branch link')+' · '+
        countLabel(new Set(anchored.map(s=>s.sid)).size,'source statement'),group);
      const filter=make('input','',group);filter.type='search';filter.placeholder='Find PC or condition';
      filter.setAttribute('aria-label',filter.placeholder);
      const list=make('div','',group),more=make('button','Show more',group);
      list.className='recovery-list';
      let pos=0;
      const append=()=>{
        const q=filter.value.toLowerCase().trim();
        let shown=0;
        while(pos<anchored.length&&shown<100){
          const s=anchored[pos++],text='PC '+s.key+' · '+items.get(s.sid).slice(0,180);
          if(q&&!text.toLowerCase().includes(q))continue;
          const button=make('button',text,list);
          button.className='branch-source';
          button.title='L'+s.line+' · '+s.method+' · bytes '+s.bytes.join('–');
          button.onclick=()=>{modal.close();jumpToSource(s.sid);};
          shown++;
        }
        more.hidden=pos>=anchored.length;
      };
      more.onclick=append;
      filter.oninput=()=>{pos=0;list.replaceChildren();append();};
      append();
    }
    if(!rows.length){
      if(graph?.nodes.length)drawFlow(panel);
      return;
    }
    const box=make('section','');
    box.className='recovery';
    const header=make('div','',box);
    header.className='recovery-title';
    make('strong',conflicts.length?'Review conflicts':r.render.holes?'Partial candidate':'Reconstructed candidate',header);
    const filter=make('select','',header);
    filter.setAttribute('aria-label','Filter recovery evidence');
    const labels={INFERRED:'Inferred',STATIC:'Static',MIXED:'Mixed',UNRESOLVED:'Missing',CONFLICTING:'Conflict'};
    make('option','All lines · '+rows.length,filter).value='';
    for(const [kind,label] of Object.entries(labels)){
      const n=r.mapped.filter(m=>m.type===kind).length;
      if(n)make('option',label+' · '+n,filter).value=kind;
    }
    const caption=make('div',r.mapped.filter(m=>m.sid).length+' / '+rows.length+' source links · '+
      countLabel(r.checks?.checked||0,'return sample')+' checked · behavior unverified',box);
    caption.title='Checks fixed return counts and comparable literals against recorded samples. No code is executed.';
    caption.className='recovery-caption';
    const list=make('div','',box),more=make('button','Show more',box);
    list.className='recovery-list';
    let at=0;
    const append=()=>{
      let count=0;
      while(at<rows.length&&count<200){
        const b=rows[at],m=r.mapped[at++];
        if(filter.value&&m.type!==filter.value)continue;
        count++;
        const row=make('div','',list);row.className='recovery-line';
        row.dataset.kind=m.type;
        make('span',labels[m.type],row);
        const body=make('div','',row);
        const code=make(m.sid?'button':'code',b.text,body);
        if(m.sid){
          code.title='Open source · L'+m.line+(m.bytes?' · bytes '+m.bytes.join('–'):'');
          code.onclick=()=>{modal.close();jumpToSource(m.sid);};
        }else if(m.candidates.length){
          const pick=make('select','',body);
          pick.setAttribute('aria-label','Possible source statements for line '+m.output);
          make('option','Possible sources',pick).value='';
          for(const sid of m.candidates){
            const s=source.statements.find(x=>x.id===sid);
            make('option','L'+m.line+'  '+s.text.slice(0,72),pick).value=sid;
          }
          pick.onchange=()=>{if(pick.value){modal.close();jumpToSource(pick.value);}};
        }
        if(m.issue)make('div',m.issue,body).className='recovery-warning';
        const action=make(m.tick?'button':'span',m.tick?'Step '+m.tick:m.hits?countLabel(m.hits,'hit'):'—',row);
        action.title='ƒ'+m.proto+' · PC '+m.pc+(m.tick?' · Open Trace':'');
        if(m.tick)action.onclick=()=>{modal.close();Overview.onStep(m.tick);};
      }
      more.hidden=at>=rows.length;
    };
    more.onclick=append;
    filter.onchange=()=>{at=0;list.replaceChildren();list.scrollTop=0;append();};
    append();
    if(graph)drawFlow(box);
    function drawFlow(box){
      const details=make('details','',box);
      make('summary','Data flow · '+countLabel(graph.merges?.length||0,'merge')+' · '+
        countLabel(graph.unresolved.length,'unresolved site'),details);
      const def=id=>'PC '+graph.nodes[id].pc+' '+graph.nodes[id].op;
      const paths=graph.slices||[],isReturn=x=>graph.nodes[x.sink].op==='RETURN';
      for(const path of [...paths.filter(isReturn).slice(0,32),...paths.filter(x=>!isReturn(x)).slice(0,32)]){
        const trace=make('details','',details);
        make('summary','ƒ'+graph.nodes[path.sink].proto+' '+def(path.sink)+' · '+path.dependencies.length+
          ' sites'+(path.roots.length?' · '+path.roots.slice(0,12).join(', '):'')+
          (path.gaps.length||path.truncated?' · partial':''),trace);
        make('pre',path.dependencies.slice(0,128).map(def).join('\n')+(path.dependencies.length>128?'\n…':''),trace);
      }
      for(const m of (graph.merges||[]).slice(0,128))
        make('div','ƒ'+m.proto+' PC '+m.pc+' · '+(m.loop?'loop':'join')+' ← '+
          (m.parameter?'parameter, ':'')+m.sources.map(def).join(', '),details);
      for(const id of graph.unresolved.slice(0,64)){
        const n=graph.nodes[id];
        make('div','ƒ'+n.proto+' '+def(id)+' · '+(n.inputs.filter(x=>x.from===null)
          .map(x=>x.origin).join(', ')||'missing operand'),details);
      }
    }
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
      if(v)recoveryView(v);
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
          sourceJump(s.sid,'L'+s.line+'   PC '+s.key+'   '+observed+'   '+s.samples+(s.samples===1?' sample   ':' samples   ')+
            (s.omitted??'?')+' omitted   '+(s.sid?'candidate @'+s.sid:'unmapped')+
            (s.method?' · '+s.method+(s.bytes?' · bytes '+s.bytes.join('–'):''):'')+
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
