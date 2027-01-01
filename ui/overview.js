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
  function showFailure(r,expand=false){
    const d=r.diagnosis;
    if(!d)return;
    const box=make('section','');box.className='failure-info';
    make('strong',d.title,box).className='recovery-title';
    make('pre',[d.message,...d.summary].join('\n'),box);
    if(d.lines.length){
      const details=make('details','',box);
      make('summary','Trace backwards · '+d.lines.length+' operations · '+d.evidence,details);
      details.open=expand;
      make('div','Numbers after # refer to earlier operations. T denotes a table, r a register.',details);
      if(d.uncertain)make('div','Possible writes share the same table slot and value. Intervening changes cannot be ruled out.',details);
      make('pre',d.lines.join('\n'),details);
    }else if(d.replay)make('div','No verified operand path · '+d.replay,box);
  }
  const countLabel=(n,label)=>n+' '+label+(n===1?'':'s');
  function recoveryView(r){
    showFailure(r);
    const rows=r.render?.blocks||[],graph=r.definitions;
    const candidate=r.program||r.staticProgram;
    const loadedLabel=r.runtime==='lua53'?'Loaded Lua 5.3 chunk':'Loaded Luau chunk';
    function drawCandidate(candidate,box,loaded=false){
      const {text,functions,sites,loops,inlined,guards}=candidate;
      const diagnostic=candidate===r.localLimitProgram;
      const moduleResult=candidate===r.returnedTable;
      const title=moduleResult?'Recovered table · before failed call':diagnostic?'Lua 5.3 · diagnostic copy only':
        candidate.sourceBytes!=null?loadedLabel+' · captured source':
        loaded?'Loaded Luau chunk · static candidate':
        r.staticProgram?(candidate.runtime==='lua53'?'Lua 5.3 · static candidate':'Interrupted run · static Luau candidate'):
        (candidate.prior?'Separate worker · whole input candidate':'Whole input · Luau candidate');
      make('strong',(r.staticProgram&&candidate.prior?'Separate worker · ':'')+title,box).className='recovery-title';
      if(moduleResult)make('div','The last call failed on a plain table. This separate copy returns the table instead. '+
        candidate.tableEntries+(candidate.tableEntries===1?' entry':' entries')+' · '+countLabel(candidate.methods,'function')+
        ' · no method selected. The whole input above keeps the failed call.',box).className='recovery-caption';
      else if(diagnostic&&candidate.scopeGroups)make('div',candidate.bindings+' original local declarations retained in '+
        candidate.scopeGroups+' scopes. Only live values cross the boundaries. This separate copy was compiled without execution. '+
        'Local visibility and object lifetimes can change.',box).className='recovery-caption';
      else if(diagnostic)make('div','The original exceeded the local variable limit. A separate copy compiled with '+
        candidate.bindings+' local bindings mapped to '+countLabel(candidate.slots,'slot')+'. This copy was never run. '+
        'Local names and object lifetimes can change.',box).className='recovery-caption';
      else if(candidate.runtime==='lua53')make('div',candidate.compilerReplay?
        'The worker reports identical compiled functions and debug data. Use the same Lua 5.3 build and dump width for replay.':
        'Recompilation can change function bytes and debug information.',box).className='recovery-caption';
      if(diagnostic&&candidate.commentOnlyBranches)
        make('div',candidate.commentOnlyBranches+
          (candidate.commentOnlyBranches===1?' conditional branch contains':' conditional branches contain')+
          ' only comments. The input provides no statements for those paths.',box).className='recovery-caption';
      if(diagnostic&&candidate.trailingErrorLine)
        make('div','A block ends with a call named error on input line '+candidate.trailingErrorLine+
          '. Its message is in the input. Execution of that line is unverified.',box).className='recovery-caption';
      if(diagnostic&&candidate.compilerReplay)
        make('div','The worker recompiled the replay and verified the compiled functions and debug information against the diagnostic copy.',box).className='recovery-caption';
      if(candidate.sourceBytes!=null)
        make('div',(functions==null?'':countLabel(functions,'function')+' · ')+countLabel(candidate.sourceBytes,'byte')+' passed to loadstring',box).className='recovery-caption';
      else if(!moduleResult)make('div',countLabel(functions,'function')+' · '+countLabel(sites,'instruction')+
        ' · '+countLabel(loops,'loop')+' · '+countLabel(inlined,'inlined expression')+
        (guards?' · '+countLabel(guards,'remaining jump'):'')+
        (candidate.named?' · '+countLabel(candidate.named,'recorded name')+' with synthetic fallbacks':' · synthetic names')+
        ' · includes static paths · behavior unverified',box).className='recovery-caption';
      if(candidate.stats){
        const s=candidate.stats;
        make('div',s.constants+' constant expressions · '+s.copies+' forwarded operands · '+
          s.dead+' discarded assignments · '+s.names+' inferred names · '+s.calls+' statically linked calls'+
          (s.bounded?' · analysis budget reached':''),box).className='recovery-caption';
        make('div',s.returnLinks+' call sites with result origins in preview · '+s.iterators+' scoped iterators · '+
          s.forwarded+' single-use expressions · '+s.listValues+' list elements · '+
          s.fieldReads+' linked field reads',box).className='recovery-caption';
        if(!loaded&&candidate.runtimeCalls?.length+candidate.runtimeLinks?.length>0){
          const group=make('details','',box);
          make('summary','Matched to bytecode · '+candidate.runtimeCalls.length+' call examples · '+
            candidate.runtimeLinks.length+' matching reads',group);
          make('div','Observed in this run. Calls show up to six values per tuple. Matching reads may have intervening writes.',group);
          for(const c of candidate.runtimeCalls.slice(0,32))
            make('div','fn'+c.proto+' @'+c.pc+' → fn'+c.target+'('+c.args.join(', ')+(c.argc>6?', …':'')+
              ') → ('+c.results.join(', ')+(c.retc>6?', …':'')+') ×'+c.hits,group);
          for(const x of candidate.runtimeLinks.slice(0,32))
            make('div','fn'+x.source.proto+' @'+x.source.pc+' → fn'+x.proto+' @'+x.pc+' · '+
              (x.kind==='U'?'upvalue#'+x.id:'table#'+x.id+'['+x.key+']')+' = '+x.after,group);
        }
        if(!loaded&&(r.operands?.keys.length||r.operands?.returns.length)){
          const group=make('details','',box);
          make('summary','Primary trace · '+r.operands.keys.length+' table site/key pairs · '+
            r.operands.returns.length+' scalar returns',group);
          make('div','Sampled operations only. '+r.operands.linked+' key uses linked to earlier results.',group);
          for(const x of r.operands.returns.slice(0,32))
            make('div','ƒ'+x.proto+' RETURN '+x.pc+' · step '+x.tick+' · '+x.values.join(', '),group);
          for(const x of r.operands.keys.slice(0,128))
            make('div','ƒ'+x.proto+' PC '+x.pc+' · '+x.kind+' ['+x.key+'] × '+x.hits,group);
        }
        if(candidate.evidence?.length){
          const group=make('details','',box);
          make('summary','Return values on a single recorded path · '+candidate.evidence.length,group);
          make('div',(candidate.prior?'Separate archive. ':'')+
            'Inferred from instruction visits in this run. Other runs can return different values.',group);
          for(const x of candidate.evidence.slice(0,128))
            make('div','ƒ'+x.proto+' PC '+x.pc+' → ƒ'+x.callee+' RETURN '+x.ret+' · '+
              x.values.join(', ')+(x.discarded?' · discarded by caller':''),group);
        }
        if(candidate.summaries?.length){
          const group=make('details','',box);
          make('summary','Static results on normal return · '+s.resolvedCalls+' of '+s.calls+
            ' direct sites · '+s.coveredCalls+' of those sites executed',group);
          make('div','Static results do not establish that the call returned at runtime.',group);
          make('div',s.typedArgs+' of '+s.argSlots+' supplied argument slots typed · '+
            s.privateCalls+' private call contexts',group);
          if(s.openSites)make('div','Open arguments · '+s.openLinked+'/'+s.openSites+
            ' producers linked · '+s.prefixArgs+' fixed arguments · '+s.openClosed+' exact argument counts · '+
            s.openAlternatives+' with count alternatives · '+s.openObservedOnly+' more observed at runtime',group);
          if(s.loopExits||s.loopBlocks||s.updatedFields)make('div',s.loopBlocks+' local loops tracked · '+
            s.loopExits+' numeric loop exits in calls · '+s.loopFields+' known field values at exit · '+
            s.updatedFields+' caller fields updated on return',group);
          if(s.mergedCalls)make('div','Branches merged at '+s.mergedCalls+
            ' sites · '+s.conditionalCalls+' conditional return expressions',group);
          if(s.tableResults||s.inspectedTables||s.tableCalls)make('div',s.tableResults+
            ' table result slots · '+s.tableCalls+' calls with tracked table inputs completed · '+
            s.argumentReads+' reads linked to caller writes · '+s.crossReads+' reads linked to callee writes',group);
          const reasons=Object.entries(s.blockers).sort((a,b)=>b[1]-a[1]);
          if(reasons.length)make('div','Unresolved or unused · '+reasons.map(([k,n])=>k+' '+n).join(' · '),group);
          const sorted=candidate.summaries.slice().sort((a,b)=>b.calls-a.calls||a.callee-b.callee);
          make('pre',sorted.map(x=>'ƒ'+x.callee+'('+(x.types||[]).map(t=>t.join(' | ')).join(', ')+')  '+x.resolved+'/'+x.calls+
            ' sites resolved · '+countLabel(x.values,'known value')).join('\n'),group);
        }
        if(candidate.certified?.length){
          const group=make('details','',box);
          make('summary','Fixed callback targets · '+s.certified+' sites · '+s.certifiedHits+' with execution hits',group);
          make('div','The receiving closure has one call site and cannot escape before that call. A fixed target does not imply execution.',group);
          for(const x of candidate.certified.slice(0,128)){
            const from=x.via;
            make('div','ƒ'+x.proto+' PC '+x.pc+' → ƒ'+x.callee+' · arg'+(from.arg+1)+
              ' of ƒ'+from.callee+' supplied at ƒ'+from.proto+' PC '+from.pc+
              (x.executed?' · site executed':''),group);
          }
        }
        if(s.dynamicIndices||s.contextKeys){
          const group=make('details','',box);
          make('summary','Register keys · '+s.knownIndices+'/'+s.dynamicIndices+' known · '+
            s.contextIndexReads+' reads linked to writes inside calls',group);
          for(const x of (candidate.indices||[]).slice(0,64))
            make('div','ƒ'+x.proto+' PC '+x.pc+' → ƒ'+x.owner+' PC '+x.at+' · '+
              x.op+' ['+x.key+']'+(x.write!=null?' from write PC '+x.write:''),group);
          if(s.loopKeys){
            make('h3','Keys in completed numeric loops · '+s.loopKeys,group);
            for(const x of candidate.loopKeys.slice(0,64))
              make('div','ƒ'+x.proto+' PC '+x.pc+' · '+x.keys.join(', ')+(x.count>x.keys.length?' …':''),group);
          }
          if(s.indexExpressions){
            make('h3','Unresolved key expressions · '+s.indexExpressions,group);
            make('div','ƒ and @ identify the function and instruction that produced an operand.',group);
            for(const x of (candidate.keyExpressions||[]).slice(0,64))
              make('div','ƒ'+x.proto+' PC '+x.pc+' · '+x.op+' ['+x.expression+']',group);
          }
        }
        if(candidate.dispatch?.length){
          const group=make('details','',box);
          make('summary','Indirect calls · '+s.linkedIndirect+' additional sites with target evidence',group);
          make('div',s.callbackSites+' via argument bindings · '+s.observedIndirect+' observed · '+
            s.polymorphic+' observed with multiple targets',group);
          make('div','Candidates depend on the caller. Observations cover this execution only.',group);
          const names=ids=>ids.map(id=>'ƒ'+id).join(', ');
          const rank=x=>Number(x.observed.length>1)*4+Number(!!x.bindings.length)*2+Number(!!x.observed.length);
          for(const x of candidate.dispatch.slice().sort((a,b)=>rank(b)-rank(a)).slice(0,64)){
            const at='ƒ'+x.proto+' PC '+x.pc;
            make('div',at+(x.candidates.length?' · candidates '+names(x.candidates):'')+
              (x.observed.length?' · observed '+names(x.observed):''),group);
            for(const b of (x.contexts?.length?x.contexts:x.bindings).slice(0,8))
              make('div','ƒ'+b.proto+' PC '+b.pc+' passed ƒ'+b.id+' to ƒ'+b.callee+' as arg'+(b.arg+1),group);
          }
        }
        if(candidate.writes?.length){
          const group=make('details','',box);
          make('summary','Callee writes · '+s.usedUpdates+' of '+s.updatedFields+' linked to later reads · '+
            s.returnedUpdates+' carried by returned tables',group);
          const sorted=candidate.writes.slice().sort((a,b)=>b.uses.length-a.uses.length);
          for(const x of sorted.slice(0,64)){
            const status=x.forwarded?' · table returned at PC '+x.forwarded.pc+' in slot '+x.forwarded.slot:
              x.uses.length?'':x.retained===false?' · no tracked alias after return':' · no later read proven';
            make('div','ƒ'+x.proto+' PC '+x.pc+' called ƒ'+x.writer+' · write PC '+x.write+
              ' ['+x.key+']'+status,group);
            for(const u of x.uses)
              make('div','Read in ƒ'+u.reader+' PC '+u.pc+
                (u.via?' via ƒ'+u.via.proto+' PC '+u.via.pc:''),group);
          }
        }
        if(candidate.fields?.length||candidate.hints?.length){
          const links=make('details','',box);
          make('summary','Table field origins (up to 64)',links);
          for(const field of candidate.fields.slice(0,64)){
            make('div','ƒ'+field.proto+' ['+field.key+'] · '+
              (field.write==null?'merged writes':(field.writer!=null?'ƒ'+field.writer+' ':'')+
              'write PC '+field.write)+' → read PC '+field.read,links);
          }
          for(const field of candidate.hints.slice(0,64))
            make('div','Possible write only · ƒ'+field.proto+' ['+field.key+'] PC '+
              field.write+' → PC '+field.read+' · intervening changes unknown',links);
        }
        showArms(candidate.paths,box);
        if(candidate.calls?.length){
          const links=make('details','',box);
          make('summary','Static call sites and possible returns (up to 64)',links);
          const arg=x=>x?.callee!=null?'function ƒ'+x.callee:x?.choices?'functions '+x.choices.join(' / '):
            x?.parameter!=null?'ƒ'+x.proto+' arg'+(x.parameter+1):x?.pc!=null?'ƒ'+x.proto+' PC '+x.pc:
            x?.bytes!=null?'string ('+x.bytes+' bytes)':x?.constant===null?'nil':x?.constant!=null?String(x.constant):'?';
          const rank=c=>Number(!!c.observed?.length)*32+Number(!!c.loops?.length)*16+
            Number(!!c.counts?.length)*8+Number(!!c.formula)*4+Number(!!c.effects?.length)*2+Number(c.producer!=null);
          for(const c of candidate.calls.slice().sort((a,b)=>rank(b)-rank(a)).slice(0,64)){
            const detail=c.origins?.length||c.effects?.length||c.loops?.length;
            const row=make(detail?'details':'div','',links);
            const args=c.args.map((x,j)=>arg(x)+(c.types?.[j]&&c.types[j]!=='unknown'?' ('+c.types[j]+')':''));
            if(c.more)args.push('…');
            if(c.open)args.push('...');
            make(detail?'summary':'span','ƒ'+c.proto+' PC '+c.pc+' → ƒ'+c.callee+'('+
              args.join(', ')+')'+(c.producer!=null?' · tail from PC '+c.producer:'')+' · returns at '+
              c.returns.map(x=>'PC '+x.pc).join(', ')+
              (c.counts?.length?' · possible argument counts '+c.counts.join(' / '):'')+
              (c.observed?.length?' · observed argument counts '+c.observed.join(' / '):'')+
              (c.formula?' · '+c.formula:'')+
              (c.tableSlots?.length?' · table in result '+c.tableSlots.join(', '):'')+
              (c.values?.length?' · '+(c.resolved?'static result ':'result origins ')+c.values.map(arg).join(', '):'')+
              (c.reason?' · '+c.reason:'')+(c.covered?' · site executed':' · no site hits'),row);
            for(const loop of c.loops||[]){
              make('div','ƒ'+loop.proto+' loop PC '+loop.pc+' · '+loop.iterations+
                ' iterations · '+loop.known+' known fields at loop exit, before return',row);
              for(const field of loop.fields)
                make('div','Write PC '+field.pc+' ['+field.key+'] = '+arg(field.value),row);
            }
            for(const e of c.effects||[])
              make('div','Possible '+e.kind+' at PC '+e.pc+' · arg'+(e.arg+1)+'['+(e.key??'?')+']'+
                (e.write!=null?' from caller write PC '+e.write+' ('+arg(e.source)+')':''),row);
            for(const x of c.origins||[])
              make('div','Return PC '+x.pc+' · '+(x.values.map(arg).join(', ')||'no fixed source')+
                (x.forwarded!=null?' · forwards call at PC '+x.forwarded:''),row);
          }
        }
      }
      const {replay,shiftedLines}=candidate;
      const layout=make('select','',box);
      layout.setAttribute('aria-label',loaded?'Loaded chunk layout':'Candidate layout');
      make('option','Readable',layout).value='readable';
      if(candidate.decoded){
        make('option','Decoded strings · observed',layout).value='decoded';
        make('div',candidate.stats.decodedFields+' decoded lookups · '+candidate.stats.decodedSites+
          ' single-value sites · '+candidate.stats.stringSets+' sites with multiple results',box).className='recovery-caption';
      }
      if(replay){
        make('option',candidate.compilerReplay?'Compiler-assisted replay':'Replay with source lines',layout).value='replay';
        if(candidate.compilerReplay)layout.value='replay';
      }else layout.hidden=!candidate.decoded;
      const copyLabel=moduleResult?'Copy table entry point':diagnostic?'Copy diagnostic code':loaded?'Copy loaded chunk':'Copy candidate';
      const copy=make('button',copyLabel,box);
      const hint=make('div','',box);hint.className='recovery-caption';
      const view=make('details','',box);
      make('summary','View full code',view);
      const code=()=>layout.value==='decoded'?candidate.decoded:layout.value==='replay'?replay:text;
      function display(){
        hint.textContent=layout.value==='decoded'?
          'Preview only. Observed strings replace calls here. Use Readable or Replay to preserve side effects.':
          candidate.compilerReplay?(layout.value==='replay'?
          'Rebuilt from parser structure and compiled values. Original obfuscation may remain.':
          'Register reconstruction changes the bytes returned by string.dump.'):
          !replay?'':layout.value==='readable'?
          'Formatting changes line numbers. Use the replay layout for line-sensitive errors.':
          (shiftedLines?shiftedLines+' statements could not keep their source line.':'Uses recorded source lines.');
        const pre=view.querySelector('pre');
        if(pre)pre.textContent=code();
        else if(view.open)make('pre',code(),view);
      }
      layout.onchange=()=>{copy.textContent=layout.value==='decoded'?'Copy preview':copyLabel;display();};
      view.ontoggle=display;
      copy.onclick=async()=>{
        try{await navigator.clipboard.writeText(code());copy.textContent='Copied';}
        catch{copy.textContent='Clipboard unavailable · select the code below';view.open=true;}
      };
      display();
    }
    if(candidate){
      const box=make('section','');box.className='recovery';
      drawCandidate(candidate,box);
    }
    if(r.returnedTable){
      const box=make('section','');box.className='recovery';
      drawCandidate(r.returnedTable,box);
    }
    if(r.localLimitProgram){
      const box=make('section','');box.className='recovery';
      drawCandidate(r.localLimitProgram,box);
    }
    if(r.loadedPrograms?.length){
      const box=make('section','');box.className='recovery';
      make('strong','Compiled by loadstring',box).className='recovery-title';
      make('div','Each chunk has its own entry point. Compilation alone does not confirm execution.',box).className='recovery-caption';
      const select=make('select','',box);
      select.setAttribute('aria-label',loadedLabel);
      make('option','Select a chunk to view',select);
      const choices=[];
      for(const chunk of r.loadedPrograms){
        const label='Event '+chunk.seq+' · '+(chunk.entry==null?countLabel(chunk.source.sourceBytes,'byte'):
          'ƒ'+chunk.entry+' · '+countLabel(chunk.size,'function'));
        if(chunk.source){
          make('option',label+' · captured source',select);
          choices.push(()=>chunk.source);
        }
        if(chunk.reconstruct){
          make('option',label+' · reconstruction',select);
          choices.push(chunk.reconstruct);
        }
      }
      const content=make('div','',box);
      select.onchange=()=>{
        content.replaceChildren();
        const chunk=choices[select.selectedIndex-1];
        if(!chunk)return;
        try{drawCandidate(chunk(),content,true);}
        catch{make('div','Unable to reconstruct the full chunk from the recorded instructions.',content);}
      };
    }
    if(r.failure){
      const {missing,callee,site}=r.failure;
      const box=make('section','');box.className='failure-info';
      make('strong','Stopped with an error',box).className='recovery-title';
      if(site){
        const op={call:'Function call',index:'Field read',assign:'Field write'}[site.operation];
        make('div',op+' · ƒ'+site.proto+' PC '+site.pc+' · r'+site.register+' = '+
          (site.operand==='plain_table'?'table without a metatable':'nil'),box);
        if(site.definition){
          const origin={call_result:'the first return value of a call',lookup:'a table lookup',
            global:'a global lookup',upvalue:'an upvalue',new_table:'a new table',
            nil_literal:'a nil constant',move:'another register'}[site.definition];
          make('div','PC '+site.definition_pc+' assigned '+origin+' to r'+site.register+'.',box);
          if(site.lookup_receiver)
            make('div','Lookup target · '+({plain_table:'table without a metatable',
              metatable:'table with a metatable',environment:'execution environment'})[site.lookup_receiver],box);
          if(site.returned_by){
            const ret=site.returned_by;
            make('div','ƒ'+ret.proto+' PC '+ret.pc+' returned '+ret.count+
              (ret.count===1?' value.':' values.')+' The caller used the first as a function.'+
              (ret.copies?' Register copies · '+ret.copies:''),box);
          }
          if(site.lookup_key)
            make('div','The lookup used a '+site.lookup_key+' key and returned nil.',box);
        }
        if(site.table_entries!=null)
          make('div','Raw table entries · '+site.table_entries+' · functions · '+site.function_entries,box);
        if(site.string_keys!=null)
          make('div','Keys · '+site.string_keys+' string · '+site.number_keys+' number · '+
            (site.table_entries-site.string_keys-site.number_keys)+' other',box);
      }else if(callee)make('div','Last recorded call · ƒ'+callee.proto+' PC '+callee.pc+' · '+callee.type,box);
      if(r.failure.offline)
        make('div','An HTTP request was blocked. The run ended with the network-disabled error. An exact local response can be supplied for offline testing.',box);
      if(r.failure.tableCall)
        make('div','The call targeted a table with no metatable. It has no __call handler.',box);
      if(r.failure.approximate)
        make('div','This run used an estimated geometry result. Its effect on the failure is unknown.',box);
      if(missing.length)make('pre','Keys read as nil · cause unverified\n'+missing.join(', '),box);
      if(r.runtime==='lua53'&&!r.settings.legacy53&&missing.some(k=>k==='_G.getfenv'||k==='_G.setfenv'))
        make('div','The Lua 5.3 worker uses _ENV. Reads of Lua 5.1 environment functions returned nil. To test guest function environments, select Isolated · Lua 5.3 + legacy APIs in the desktop logger.',box);
      if(r.settings.profile?.executor==='plain'&&missing.some(k=>/^(getgenv|\[getgenv\])$/.test(k)))
        make('div','The plain profile does not provide getgenv. To test it offline, select Isolated · Luau + guest APIs in the desktop logger.',box);
    }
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
      // Share identical display text, not identities or closure environments.
      const groups=new Map();
      for(const f of pieces){
        const key=JSON.stringify([f.text,f.params,f.captures,!!f.complete,!!f.nestedSource,!!f.empty,
          f.observed==null?null:f.observed>0]);
        if(!groups.has(key))groups.set(key,{f,ids:[]});
        groups.get(key).ids.push('ƒ'+f.proto);
      }
      const items=[...groups.values()].map(({f,ids})=>{
        const hit=f.observed==null?'':f.observed?' · observed sites':' · static only';
        const name=ids[0]+(f.params?' ('+f.params.join(', ')+')':'');
        const title=name+' · '+(f.complete?'full instruction range':'fragment')+hit+
          (f.nestedSource?' · nested source':'')+(f.captures?.length?' · captures '+f.captures.join(', '):'')+
          ' · '+countLabel(f.text.split('\n').length,'line')+(ids.length>1?' · '+ids.length+' identical bodies':'');
        return {f,ids,title,text:(title+' '+ids.join(' ')+' '+f.text).toLowerCase()};
      });
      const list=make('div','',box),more=make('button','Show more',box);
      let matches=[],shown=0;
      function append(){
        for(const {f,ids,title} of matches.slice(shown,shown+64)){
          const row=make('details','',list);
          make('summary',title,row);
          row.ontoggle=()=>{
            if(!row.open||row.querySelector('pre'))return;
            if(ids.length>1)make('div','Matching text only · '+ids.join(', '),row);
            make('pre',f.text,row);
          };
          if(!shown&&!prior)row.open=true;
          shown++;
        }
        summary.textContent=shown+' / '+matches.length+' bodies · '+pieces.length+' fragments · behavior unverified';
        more.hidden=shown===matches.length;
      }
      more.onclick=append;
      search.oninput=()=>{
        const q=search.value.trim().toLowerCase();
        matches=items.filter(item=>item.text.includes(q));
        list.replaceChildren();shown=0;append();
      };
      search.oninput();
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
      const def=id=>'ƒ'+graph.nodes[id].proto+' PC '+graph.nodes[id].pc+' '+graph.nodes[id].op;
      showArms(graph.paths,details);
      for(const c of (graph.calls||[]).slice(0,64))
        make('div',def(c.site)+' → ƒ'+c.callee+' · possible returns '+c.returns.map(def).join(', '),details);
      const paths=graph.slices||[],isReturn=x=>graph.nodes[x.sink].op==='RETURN';
      for(const path of [...paths.filter(isReturn).slice(0,32),...paths.filter(x=>!isReturn(x)).slice(0,32)]){
        const trace=make('details','',details);
        make('summary',def(path.sink)+' · '+path.dependencies.length+
          ' sites'+(path.roots.length?' · '+path.roots.slice(0,12).join(', '):'')+
          (path.gaps.length||path.truncated?' · partial':''),trace);
        make('pre',path.dependencies.slice(0,128).map(def).join('\n')+(path.dependencies.length>128?'\n…':''),trace);
      }
      for(const m of (graph.merges||[]).slice(0,128))
        make('div','ƒ'+m.proto+' PC '+m.pc+' · '+(m.loop?'loop':'join')+' ← '+
          (m.parameter?'parameter, ':'')+m.sources.map(def).join(', '),details);
      for(const id of graph.unresolved.slice(0,64)){
        const n=graph.nodes[id];
        make('div',def(id)+' · '+(n.inputs.filter(x=>x.from===null)
          .map(x=>x.origin).join(', ')||'missing operand'),details);
      }
    }
  }
  function showArms(paths,box){
    if(!paths?.length)return;
    const list=make('details','',box);
    make('summary','Unobserved branch blocks · static only (up to 64)',list);
    for(const p of paths.slice(0,64)){
      const row=make(p.preview?.length?'details':'div','',list);
      make(p.preview?.length?'summary':'span','ƒ'+p.proto+' PC '+p.pc+' → PC '+p.start+
        (p.line?' · L'+p.line:'')+' · '+countLabel(p.sites,'instruction')+
        ' · '+p.branches+' nested tests · '+p.calls.length+' calls · '+p.returns.length+' returns · '+
        p.exit+(p.partial?' · partial':''),row);
      if(p.preview?.length)make('pre',p.preview.map(x=>'PC '+x.pc+'  '+x.text).join('\n'),row);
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
      make('div',v.runtime+(v.settings.legacy53?' + legacy APIs':'')+'  ·  '+v.status+'  ·  '+v.usage.events+' events  ·  '+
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
        make('h3','Plugin result · '+(job.details?.kind||'text')+' · '+(job.details?.elapsed_ms??'?')+' ms');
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
        make('h3','Run '+(i+1)+' · '+r.runtime+(r.settings.legacy53?' + legacy APIs':'')+' · '+r.status);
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
        showFailure(r,true);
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
        if(r.settings.strictServices)make('div','Service lookup · declared members and local children');
        if(Number.isInteger(r.settings.tableSeed))make('div','Lua table seed · '+r.settings.tableSeed);
        if(r.settings.epoch!=null)make('div','Replay epoch · '+r.settings.epoch+' ms');
        if(r.settings.tickUs!=null)make('div','Guest clock · '+r.settings.tickUs+' µs per read');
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
        const classified=r.sites.filter(s=>s.truth);
        if(classified.length){
          const mixed=classified.filter(s=>s.truth.yes&&s.truth.no).length;
          make('div',classified.length+' sites with inferred truth counts · '+mixed+' took both outcomes · unsampled sites excluded');
        }
        for(const s of r.sites.slice(0,500)){
          const observed=s.total==null?'counts unknown':s.jumps+' jump / '+s.passes+' pass / '+s.unknown+' unknown';
          sourceJump(s.sid,'L'+s.line+'   PC '+s.key+'   '+observed+
            (s.truth?'   inferred '+s.truth.yes+' true / '+s.truth.no+' false':'')+'   '+s.samples+(s.samples===1?' sample   ':' samples   ')+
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
