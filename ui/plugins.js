async function previewPluginGraph(job,category,key){
  const dialog=document.createElement('dialog');
  dialog.id='static-preview';
  const bar=document.createElement('header'), title=document.createElement('span');
  title.textContent='Building static graph…';
  const close=document.createElement('button');
  close.textContent='Close';
  close.onclick=()=>dialog.close();
  bar.append(title,close); dialog.append(bar);
  const controller=new AbortController();
  dialog.onclose=()=>{controller.abort();dialog.remove();};
  document.body.append(dialog);
  dialog.showModal();
  try {
    const response=await fetch('/api/plugins/preview',{method:'POST',headers:{'Content-Type':'application/json'},
      signal:controller.signal,body:JSON.stringify({number:job.number,category,key})});
    if(!response.ok) throw Error((await response.json()).error||'Could not build graph');
    const page=await response.text();
    if(!dialog.open) return;
    const frame=document.createElement('iframe');
    frame.title='Static analysis';
    frame.setAttribute('sandbox','allow-scripts');
    frame.srcdoc=page;
    title.textContent='Static preview · '+(key||'Result');
    dialog.append(frame);
  } catch(error) {title.textContent=error.message;}
}

function showPluginOutput(job) {
  const output=document.getElementById('plugin-output');
  const tools=document.getElementById('plugin-views');
  const patch=document.getElementById('plugin-use-patch');
  const current=job.status==='complete' && job.number!=null && job.plugin_id===pluginsState.selected?.id;
  if(current && tools.dataset.job===String(job.number)) return;
  if(current) tools.dataset.job=String(job.number);
  else delete tools.dataset.job;
  document.getElementById('plugin-index')?.remove();
  tools.replaceChildren();
  output.onclick=null;
  output.value='';
  patch.disabled=true;
  if (job.status!=='complete' || job.plugin_id!==pluginsState.selected?.id) return;
  const d=job.details||{};
  const title=document.createElement('span');
  title.textContent=[d.family,d.kind,d.elapsed_ms!=null?d.elapsed_ms+' ms':''].filter(Boolean).join(' · ');
  title.className='result-title';
  tools.append(title);
  const source=['fragments only','unparsed','structure only','unsupported'].includes(d.kind)?'Original':'Result';
  const views=new Map([[source,job.result],...Object.entries(d.views||{})]);
  if (d.metrics?.length) views.set('Passes',d.metrics.map(row=>'#'+row.iteration+'   '+row.pass+'   '+row.proposed+' proposed   Δ '+row.delta+' chars').join('\n'));
  const selector=document.createElement('select');
  selector.setAttribute('aria-label','Plugin result view');
  for (const [name] of views) selector.add(new Option(name,name));
  tools.append(selector);
  const methods=document.createElement('select');
  methods.setAttribute('aria-label','Method body');
  const entries=d.methods||d.blocks||d.fragments;
  const detailName=d.methods?'Method body':d.fragments?'Fragment':'Dispatch block';
  if(entries) {
    methods.setAttribute('aria-label',detailName);
    selector.add(new Option(detailName,detailName));
    for (const name of Object.keys(entries)) methods.add(new Option(name===d.entry?name+' · entry':name,name));
    tools.append(methods);
    if(d.methods) selector.value='Method map';
    if(d.fragments) selector.value='Fragments';
  }
  const find=document.createElement('input');
  find.type='search';find.placeholder='Find in output';find.setAttribute('aria-label',find.placeholder);
  let cursor=0;
  function locate() {
    const q=find.value.toLowerCase(), text=output.value.toLowerCase();
    let at=text.indexOf(q,cursor);
    if(at<0) at=text.indexOf(q);
    find.classList.toggle('not-found',at<0);
    if(at<0 || !q) return;
    output.focus();
    if(!callSelect.hidden && output.onclick) selectCallAt(at);
    output.setSelectionRange(at,at+q.length);
    const line=text.slice(0,at).split('\n').length;
    output.scrollTop=Math.max(0,(line-1)*parseFloat(getComputedStyle(output).lineHeight)-output.clientHeight/2);
    cursor=at+q.length;
  }
  find.oninput=()=>{cursor=0;find.classList.remove('not-found');};
  find.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();locate();}};
  const next=document.createElement('button');next.textContent='Find next';next.onclick=locate;
  const preview=document.createElement('button');
  preview.textContent='Open graph';
  preview.onclick=()=>{
    if(selector.value===detailName)
      previewPluginGraph(job,d.methods?'methods':d.blocks?'blocks':'fragments',methods.value);
    else previewPluginGraph(job,'result','');
  };
  tools.append(preview,find,next);
  const note=document.createElement('small');note.textContent=(d.notes||[]).join('  ·  ');tools.append(note);
  const panel=document.createElement('section'), index=document.createElement('div');
  const names=new Map();
  const relations=document.createElement('div');
  const backlinks=new Map(), stack=[];
  function go(name) {
    if (!names.has(name)) return;
    if(selector.value===detailName && methods.value!==name) stack.push(methods.value);
    selector.value=detailName;methods.value=name;display();
  }
  if (entries) {
    panel.id='plugin-index';
    const heading=document.createElement('div');heading.className='section-label';
    heading.textContent=Object.keys(entries).length+(d.methods?' methods':d.fragments?' fragments':' blocks');
    const filter=document.createElement('input');filter.type='search';filter.placeholder='Filter names or code';
    filter.setAttribute('aria-label',filter.placeholder);
    panel.append(heading,filter,index);
    document.getElementById('plugin-list').append(panel);
    for (const [name,text] of Object.entries(entries)) {
      const button=document.createElement('button');
      button.textContent=name;
      const meta=document.createElement('small');
      const refs=d.links?.[name];
      meta.textContent=d.fragments?text.length.toLocaleString()+' chars':name===d.entry?'entry':refs==null?'unresolved':refs.length?refs.length+(d.methods?' calls':' targets'):(d.methods?'':'exit');
      if(d.may_exit && Object.hasOwn(d.may_exit,name)) meta.textContent+=' + exit';
      button.append(meta);button.onclick=()=>go(name);
      names.set(name,button);index.append(button);
      for (const ref of refs||[]) {
        if(!backlinks.has(ref)) backlinks.set(ref,new Set());
        backlinks.get(ref).add(name);
      }
    }
    const scope=document.createElement('select'), reached=new Set(d.reached||[]), possible=new Set(d.possible||[]);
    if(d.inputs?.length){
      const pick=document.createElement('select');
      pick.setAttribute('aria-label','Entry candidate');
      d.inputs.forEach((r,i)=>pick.add(new Option(r.value+' → '+r.key,String(i))));
      const open=document.createElement('button');
      open.textContent='Go to entry';
      open.onclick=()=>go(d.inputs[pick.selectedIndex].key);
      const row=document.createElement('div');
      row.className='plugin-seed';
      row.append(pick,open);
      scope.setAttribute('aria-label','Block scope');
      scope.add(new Option('All blocks','all'));
      scope.add(new Option('From entry · '+reached.size,'entry'));
      if(possible.size>reached.size) scope.add(new Option('Including closures · '+possible.size,'possible'));
      scope.onchange=()=>filter.oninput();
      panel.insertBefore(row,index);
      panel.insertBefore(scope,index);
    }
    const only=document.createElement('input');
    if(d.unresolved) {
      only.type='checkbox';only.id='pending-only';
      const label=document.createElement('label');
      label.append(only,' Unresolved ('+d.unresolved+')');panel.insertBefore(label,index);
      only.onchange=()=>filter.oninput();
    }
    filter.oninput=()=>{
      const q=filter.value.trim().toLowerCase();
      const within=scope.value==='entry'?reached:scope.value==='possible'?possible:null;
      for (const [name,button] of names) button.hidden=(within && !within.has(name)) || (only.checked && !Object.hasOwn(d.reasons,name)) || !!q && !name.toLowerCase().includes(q) && !entries[name].toLowerCase().includes(q);
    };
    relations.id='plugin-relations';tools.append(relations);
  }
  const cases=d.cases||[];
  if(cases.length && !entries){relations.id='plugin-relations';tools.append(relations);}
  const groups=new Map();
  const groupPicker=document.createElement('select');
  groupPicker.setAttribute('aria-label','Condition group');
  const casePicker=document.createElement('select');
  casePicker.setAttribute('aria-label','Integer guard');
  if(cases.length){
    selector.add(new Option('Guard detail','Guard detail'));
    cases.forEach((r,i)=>{
      if(!groups.has(r.group)) groups.set(r.group,[]);
      groups.get(r.group).push(i);
    });
    for(const [label,items] of groups)
      groupPicker.add(new Option(label+' ('+items.length+')',label));
    function fillCases(){
      casePicker.replaceChildren();
      for(const i of groups.get(groupPicker.value)||[])
        casePicker.add(new Option(cases[i].guard,String(i)));
    }
    fillCases();
    groupPicker.onchange=()=>{fillCases();display();};
    tools.insertBefore(groupPicker,find);
    tools.insertBefore(casePicker,find);
    casePicker.onchange=display;
  }
  function renderCase(){
    const row=cases[Number(casePicker.value)];
    const text=row.origin==='Result'?(d.views?.['Static source']??job.result):entries[row.origin];
    const body=row.span?Array.from(text).slice(...row.span).join(''):'-- No matching arm';
    output.value='-- '+row.group+'    '+row.guard+'\n\n'+body;
    output.scrollTop=0;output.scrollLeft=0;
    const btn=document.createElement('button');
    btn.textContent='Open '+row.origin;
    btn.onclick=()=>{
      if(row.origin==='Result'){
        selector.value=views.has('Static source')?'Static source':source;
        display();
      } else go(row.origin);
      if(row.span){
        const chars=Array.from(text);
        output.focus();
        output.setSelectionRange(...row.span.map(i=>chars.slice(0,i).join('').length));
      }
    };
    relations.append(btn);
  }
  const routePicker=document.createElement('select');
  routePicker.setAttribute('aria-label','State range');
  const routes=d.routes||[], routeHistory=[];
  if(routes.length) {
    selector.add(new Option('State detail','State detail'));
    routes.forEach((r,i)=>routePicker.add(new Option(r.guard+' · '+r.method,String(i))));
    tools.insertBefore(routePicker,find);
    routePicker.onchange=()=>{routeHistory.length=0;display();};
  }
  const membership=new Map();
  for(const [label,keys] of Object.entries(d.graph?.cycles||{}))
    for(const key of keys) membership.set(String(key),label);
  function graphStatus(key,targets,follow){
    if(!d.graph) return;
    const cycle=membership.get(String(key));
    if(cycle) relations.append('Cycle '+cycle);
    for(const [id,title] of [['exit','Exit'],['pending','Unresolved']]){
      const distance=d.graph[id]?.[key];
      if(!(distance>0)) continue;
      const target=targets.find(k=>d.graph[id][k]===distance-1);
      if(target==null) continue;
      const btn=document.createElement('button');
      btn.textContent=title+' in '+distance+' →';
      btn.title='Follow one known edge toward the nearest '+title.toLowerCase();
      btn.onclick=()=>follow(target);
      relations.append(btn);
    }
  }
  function renderRoute(){
    const pos=routePicker.selectedIndex, row=routes[pos];
    if(!row) return;
    const button=(text,fn)=>{
      const b=document.createElement('button');b.textContent=text;b.onclick=fn;relations.append(b);
    };
    if(routeHistory.length) button('‹ Back',()=>{routePicker.selectedIndex=routeHistory.pop();display();});
    button('Method · '+row.method,()=>go(row.method));
    const targets=row.values.map((v,i)=>v+' → '+routes[row.targets[i]].method);
    const status=targets.join(' / ') || (row.terminal?'Return':'Unresolved');
    output.value='-- '+row.guard+'    '+status+'\n\n'+row.source;
    output.scrollTop=0; output.scrollLeft=0;
    graphStatus(pos,row.targets,next=>{
      routeHistory.push(pos);routePicker.selectedIndex=next;display();
    });
    if(targets.length) relations.append('To');
    targets.forEach((text,i)=>button(text,()=>{
      routeHistory.push(pos);routePicker.selectedIndex=row.targets[i];display();
    }));
    for (const [name,btn] of names) btn.classList.toggle('active',name===row.method);
  }
  const calls=[...(d.field_calls||[]),...(d.join_calls||[])].sort((a,b)=>a.span[0]-b.span[0]);
  const locations=new Map();
  const incomingLabel=item=>item.joins
    ?item.joins.map(edge=>edge.join(' → ')).join(' / ')
    :(item.back_edge?'loop ':'')+item.edge.join(' → ');
  const callSelect=document.createElement('select');
  callSelect.setAttribute('aria-label','Field call');
  callSelect.hidden=true;
  const byBlock=new Map();
  const callLines=[];
  if(calls.length){
    selector.add(new Option('Field calls','Field calls'));
    const direct=new Set(d.reached);
    calls.forEach((row,i)=>{
      const id=row.span.join(',');
      if(!locations.has(id)) locations.set(id,[]);
      locations.get(id).push(i);
      const scope=row.edge?'via '+incomingLabel(row):direct.has(row.block)?'entry':Object.hasOwn(d.paths||{},row.block)?'closure':'unlinked';
      callSelect.add(new Option(row.path+' · L'+row.line+' · '+scope,String(i)));
      if(!byBlock.has(row.block)) byBlock.set(row.block,i);
      callLines.push(row.block+'  '+scope+'  L'+row.line+'    '+row.path+row.args.replace(/\s+/g,' ')+'    ← '+row.via.replace(/\s+/g,' '));
    });
    tools.insertBefore(callSelect,find);
    callSelect.onchange=display;
  }
  function selectCallAt(offset){
    const ix=output.value.slice(0,offset).split('\n').length-3;
    if(ix<0 || ix>=calls.length || callSelect.selectedIndex===ix) return;
    callSelect.selectedIndex=ix;
    relations.replaceChildren();
    renderCalls(true);
  }

  function renderCalls(keepSelection=false){
    const i=Number(callSelect.value), row=calls[i];
    output.onclick=()=>selectCallAt(output.selectionStart);
    if(!keepSelection){
      output.value='Static field origins · source order · calls not confirmed\n\n'+callLines.join('\n');
      const start=output.value.indexOf('\n\n')+2+callLines.slice(0,i).reduce((n,s)=>n+s.length+1,0);
      output.setSelectionRange(start,start+callLines[i].length);
      output.scrollTop=Math.max(0,(i-2)*parseFloat(getComputedStyle(output).lineHeight));
    }
    const button=(label,action)=>{
      const b=document.createElement('button');b.textContent=label;b.onclick=action;relations.append(b);
    };
    const variants=locations.get(row.span.join(','));
    if(variants.length>1){
      const picker=document.createElement('select');
      picker.setAttribute('aria-label','Incoming path');
      for(const pos of variants){
        const item=calls[pos];
        picker.add(new Option(item.edge?incomingLabel(item)+' · '+item.path:'Local inputs',String(pos)));
      }
      picker.value=String(i);
      picker.onchange=()=>{
        const related=!output.onclick;
        callSelect.value=picker.value;
        display();
        if(related) relations.querySelector('[data-related]')?.click();
      };
      relations.append(picker);
    }
    button('Open block',()=>go(row.block));
    const staticView=views.has('Static source')?'Static source':source;
    function show(span){
      selector.value=staticView;display();reveal(views.get(staticView),span);
    }
    if(row.support?.length){
      button('Related lines',()=>{
        const chars=Array.from(views.get(staticView));
        const parts=['-- '+row.path+' · register inputs in '+row.block,'-- Other statements and table mutations may be omitted'];
        if(row.route){
          parts.unshift('-- Candidate path · conditions unverified','-- '+row.route.join(' → '));
          if(row.equivalent) parts.push('-- Same inputs on '+row.equivalent+' candidate paths');
        }else if(row.edge) parts.unshift((row.back_edge?'-- Candidate loop edge ':'-- Candidate incoming edge ')+row.edge.join(' → ')+' · conditions unverified');
        if(row.truncated) parts.push('-- Earlier inputs omitted at the statement limit');
        const writes=new Set(row.table_writes||[]), possibleWrites=new Set(row.possible_writes||[]);
        let previous;
        row.support.forEach(([a,b],i)=>{
          const owner=row.support_blocks?.[i]||row.block;
          if(owner!==previous) parts.push('-- Block '+owner);
          previous=owner;
          if(writes.has(i)) parts.push('-- Table write');
          if(possibleWrites.has(i)) parts.push('-- Possible write · same field expression, value unknown');
          parts.push(chars.slice(a,b).join(''));
        });
        output.value=parts.join('\n');
        output.onclick=null;
        cursor=0;
        output.scrollTop=output.scrollHeight;
        const back=document.createElement('button');
        back.textContent='All calls';back.onclick=display;
        relations.prepend(back);
        const groups=new Set(row.support_blocks||[]);
        if(groups.size>1){
          const picker=document.createElement('select');
          picker.setAttribute('aria-label','Related block');
          for(const name of groups) picker.add(new Option(name,name));
          const open=document.createElement('button');
          open.textContent='Show block';
          open.onclick=()=>go(picker.value);
          back.after(picker,open);
        }
        back.focus();
        for(const el of relations.querySelectorAll('button')) if(el.textContent==='Related lines') el.hidden=true;
      });
      relations.lastElementChild.dataset.related='';
    }
    button('Call L'+row.line,()=>show(row.span));
    for(const line of row.reads){
      button('Read L'+line,()=>{
        const text=views.get(staticView);
        const lines=text.split('\n');
        const a=Array.from(lines.slice(0,line-1).join('\n')).length+(line>1?1:0);
        show([a,a+Array.from(lines[line-1]).length]);
      });
    }
    const destination=row.route?.[0]||row.edge?.[0]||row.block;
    if(Object.hasOwn(d.paths||{},destination)){
      button(row.route?'Path to first block':row.edge?'Path to predecessor':'Path from entry',()=>{selector.value='Path from entry';pathSelect.value=destination;display();});
    }
    for(const [name,btn] of names) btn.classList.toggle('active',name===row.block);
  }
  const pathSelect=document.createElement('select');
  pathSelect.setAttribute('aria-label','Path destination');
  pathSelect.hidden=true;
  if(d.paths && Object.keys(d.paths).length){
    selector.add(new Option('Path from entry','Path from entry'));
    const labels=Object.keys(d.paths).sort((a,b)=>d.paths[a].distance-d.paths[b].distance);
    for(const name of labels)
      pathSelect.add(new Option(name+' · '+d.paths[name].distance+' steps',name));
    tools.insertBefore(pathSelect,find);
    pathSelect.onchange=display;
  }
  const exitSelect=document.createElement('select');
  exitSelect.setAttribute('aria-label','Conditional exit');
  exitSelect.hidden=true;
  if(d.conditional_exits?.length){
    selector.add(new Option('Conditional exits','Conditional exits'));
    const direct=new Set(d.reached);
    for(const name of d.conditional_exits){
      const r=d.reasons[name];
      exitSelect.add(new Option(name+' · '+r.literal+(direct.has(name)?'':' (closure)'),name));
    }
    tools.insertBefore(exitSelect,find);
    exitSelect.onchange=display;
  }
  function renderPath(destination,exit){

    const chain=[],seen=new Set();
    let key=destination;
    while(key!=null && Object.hasOwn(d.paths,key) && !seen.has(key)){
      chain.push(key);
      seen.add(key);
      key=d.paths[key].parent;
    }
    chain.reverse();
    const parts=[d.methods?'-- Static call references · execution order unknown':'-- Candidate path · conditions not verified'];
    for(const name of chain){
      const item=d.paths[name];
      if(item.closure) parts.push('-- Closure reference · invocation not established');
      if(d.methods) parts.push('-- Method '+name);
      parts.push(entries[name]);
    }
    let tail='';
    if(exit){
      const r=d.reasons[destination];
      const domain=d.domains[r.domain];
      const text=views.get(views.has('Static source')?'Static source':source);
      tail=Array.from(text).slice(...domain.after).join('');
      parts.unshift('-- Assuming '+r.binding+'["'+r.literal+'"] yields nil or false at L'+r.line+' and the block completes');
      parts.push('-- After loop · '+domain.state+' is falsy at the next test\n'+tail);
    }
    output.value=parts.join('\n\n');
    output.scrollTop=0;output.scrollLeft=0;
    const path=document.createElement('select');
    path.setAttribute('aria-label','Path step');
    chain.forEach((k,i)=>path.add(new Option((i+1)+' · '+k+(d.paths[k].closure?' (closure)':''),k)));
    path.selectedIndex=chain.length-1;
    const open=document.createElement('button');
    open.textContent=d.methods?'Open method':'Open block';open.onclick=()=>go(path.value);
    relations.append(path,open);
    if(exit){
      const jump=document.createElement('button');
      jump.textContent='After loop';
      jump.onclick=()=>{
        output.focus();
        output.setSelectionRange(output.value.length-tail.replace(/\r\n?/g,'\n').length,output.value.length);
        output.scrollTop=output.scrollHeight;
      };
      relations.append(jump);
    }
    const marker=document.createElement('span');
    marker.textContent=chain.length+(d.methods?' methods':' blocks');
    relations.append(marker);
    for(const [name,btn] of names) btn.classList.toggle('active',name===destination);
  }
  function reveal(text,span){
    // AST offsets are code points, DOM selections count UTF-16 code units.
    const [a,b]=span;
    const chars=Array.from(text);
    const before=chars.slice(0,a).join('');
    const selected=chars.slice(a,b).join('');
    output.focus();
    output.setSelectionRange(before.length,before.length+selected.length);
    output.scrollTop=Math.max(0,(before.split('\n').length-3)*parseFloat(getComputedStyle(output).lineHeight));
  }
  function display(){
    output.onclick=null;
    for(const btn of names.values()) btn.classList.remove('active');
    methods.hidden=selector.value!==detailName;
    preview.hidden=job.plugin_id!=='lua-deobfuscator'||job.number==null||
      (methods.hidden && !(selector.value==='Result' && ['transformed','pool candidate','VM candidate'].includes(d.kind)));
    routePicker.hidden=selector.value!=='State detail';
    groupPicker.hidden=casePicker.hidden=selector.value!=='Guard detail';
    pathSelect.hidden=selector.value!=='Path from entry';
    exitSelect.hidden=selector.value!=='Conditional exits';
    callSelect.hidden=selector.value!=='Field calls';
    if(!callSelect.hidden){
      patch.disabled=true;relations.replaceChildren();cursor=0;renderCalls();return;
    }
    if(!pathSelect.hidden || !exitSelect.hidden){
      patch.disabled=true;
      relations.replaceChildren();cursor=0;renderPath(exitSelect.hidden?pathSelect.value:exitSelect.value,!exitSelect.hidden);return;
    }
    if(!casePicker.hidden) {
      patch.disabled=true;
      relations.replaceChildren();cursor=0;renderCase();return;
    }
    if(!routePicker.hidden) {
      patch.disabled=true;
      relations.replaceChildren();cursor=0;renderRoute();return;
    }
    output.value=methods.hidden?views.get(selector.value):entries[methods.value];
    relations.replaceChildren();
    for (const [name,btn] of names) btn.classList.toggle('active',!methods.hidden && methods.value===name);
    if(!methods.hidden) {
      const link=(value,action)=>{
        const button=document.createElement('button');button.textContent=value;
        button.onclick=action;relations.append(button);
      };
      if(stack.length) link('‹ Back',()=>{methods.value=stack.pop();display();});
      const current=methods.value;
      if(d.paths && Object.hasOwn(d.paths,current)){
        link('Path from entry',()=>{selector.value='Path from entry';pathSelect.value=current;display();});
      }
      if(byBlock.has(current)){
        link('Field calls',()=>{selector.value='Field calls';callSelect.value=String(byBlock.get(current));display();});
      }
      const location=d.spans?.[current]||d.block_spans?.[current];
      const staticView=views.has('Static source')?'Static source':source;
      if(location){
        const [a,b]=location;
        link(d.fragments?'Original · '+a+'–'+b:'In result',()=>{
          selector.value=staticView;display();
          reveal(views.get(staticView),location);
        });
      }
      const after=d.domains?.[d.may_exit?.[current]]?.after;
      if(after) link('Exit loop',()=>{
        selector.value=staticView;display();
        reveal(views.get(staticView),after);
      });
      if(d.blocks) graphStatus(current,d.links[current]||[],go);
      for(const r of d.closures||[]){
        if(r.from===current) link('Closure → '+r.key,()=>go(r.key));
        if(r.key===current) link('Created in '+r.from,()=>go(r.from));
      }
      const reason=d.reasons?.[current], prefix=reason?.domain;
      if(prefix && d.domains?.[prefix]) {
        const values=d.domains[prefix];
        const input=document.createElement('input'), route=document.createElement('button');
        input.placeholder='nil, false or integer';
        input.title='Preview a hypothetical next state';
        input.setAttribute('aria-label','Hypothetical state');
        input.maxLength=20;
        const expr=document.createElement('span');expr.textContent=reason.expression;expr.title=reason.expression;
        relations.append(expr,input,route);
        function update(){
          if(output.value!==entries[current]) {output.value=entries[current];output.scrollTop=0;}
          const text=input.value.trim();
          route.disabled=true;route.onclick=null;
          if (!text) {route.textContent='Preview';return;}
          if (text==='false'||text==='nil') {
            route.textContent='Exit loop';
            if(values.after) {
              route.disabled=false;
              route.onclick=()=>{
                const tail=Array.from(views.get(staticView)).slice(...values.after).join('');
                output.value=entries[current]+'\n\n-- After loop · assuming '+values.state+' is '+text+' at the next test\n'+tail;
                output.scrollTop=output.scrollHeight;
                route.textContent='Show block';
                route.onclick=()=>{output.value=entries[current];output.scrollTop=0;update();};
              };
            }
            return;
          }
          const n=Number(text);
          if (!/^[+-]?\d+$/.test(text) || !Number.isSafeInteger(n)){
            route.textContent='Invalid state';return;
          }
          let i=0;
          while(i<values.cuts.length && n>=values.cuts[i]) ++i;
          const key=prefix+(i+1);
          route.textContent='Preview → '+key;
          route.disabled=!names.has(key);route.onclick=()=>go(key);
        }
        input.oninput=update;update();
      }
      for (const [title,items] of [['From',backlinks.get(current)],['To',new Set(d.links?.[current]||[])]]) {
        if (!items?.size) continue;
        relations.append(document.createTextNode(title));
        for (const name of items) link(name,()=>go(name));
      }
    }
    output.scrollTop=0;output.scrollLeft=0;cursor=0;
    patch.disabled=selector.value!==source || ['unparsed','structure only','fragments only','unsupported'].includes(d.kind);
  }
  selector.onchange=methods.onchange=display;
  display();
}
