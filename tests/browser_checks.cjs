const {chromium}=require('playwright-core'), assert=require('assert');
(async()=>{
 const {join}=require('node:path'),{existsSync}=require('node:fs');
 const chrome=process.env.LUARE_CHROME||[process.env.ProgramFiles,process.env.LOCALAPPDATA,process.env['ProgramFiles(x86)']]
   .filter(Boolean).map(root=>join(root,'Google','Chrome','Application','chrome.exe')).find(path=>existsSync(path));
 const browser=await chromium.launch({executablePath:chrome,headless:true});
 try {
 const p=await browser.newPage({viewport:{width:1280,height:800}}),errors=[];
 p.setDefaultTimeout(9000);
 p.on('pageerror',e=>{errors.push(e.message);console.error(e.stack||e.message);});
 await p.goto('http://127.0.0.1:'+process.argv[2]+'/');
 const scenario=process.argv[3];
 if(scenario==='local-limit'){
   await p.click('#logger-tab');
   const ir={version:1,functions:[[0,1,2,0,0,[256],['i6'],[1,1,38+(2<<23),1]]]};
   const events=[
     {event:'start',runtime:'lua53',seq:1,line:-1,code:'-- Lua 5.3'},
     {event:'error',seq:2,line:-1,code:'input:201: too many local variables (limit is 200) in main function',
      local_limit_plan:{blocks:[[201,1]],commentOnlyBranches:2,trailingErrorLine:202,ir}}];
   await p.setInputFiles('#event-file',{name:'diagnostic.jsonl',mimeType:'application/json',
     buffer:Buffer.from(events.map(x=>JSON.stringify(x)).join('\n'))});
   await p.click('#analysis-open');
   const box=p.locator('.recovery').filter({hasText:'diagnostic copy only'});
   await box.locator('summary').click();
   assert.match(await box.locator('pre').textContent(),/r0 = 6/);
   assert.match(await box.innerText(),/201 local bindings mapped to 1 slot\b/);
   assert.match(await box.innerText(),/never run/);
   assert.match(await box.innerText(),/2 conditional branches contain only comments/);
   assert.match(await box.innerText(),/call named error on input line 202/);
   assert.equal(await box.getByRole('button',{name:'Copy diagnostic code'}).count(),1);
   assert.equal(await p.locator('.recovery:has-text("Lua 5.3 · static candidate")').count(),0);
   assert.deepEqual(errors,[]);
   return;
 }else if(scenario==='loaded-source'||scenario==='loaded-legacy'){
   await p.click('#logger-tab');
   const legacy=scenario==='loaded-legacy';
   const label=legacy?'Loaded Lua 5.3 chunk':'Loaded Luau chunk';
   const text='--'+'한'.repeat(4000)+'\r\nreturn "<img id=guest_node>"';
   const events=[
     {event:'start',runtime:legacy?'lua53':'luau',legacy53:legacy,seq:1,line:-1,code:'-- start',retain_chunks:true},
     {event:'source_load',seq:2,line:1,operation:'loadstring',compiled:true,code:'-- loadstring',
       ...(legacy?{}:{entry_proto:1,prototype_count:1}),chunk_source:text,source_bytes:Buffer.byteLength(text)},
     {event:'return',seq:3,line:2,code:'return 1'}];
   await p.setInputFiles('#event-file',{name:'chunk.jsonl',mimeType:'application/json',
     buffer:Buffer.from(events.map(x=>JSON.stringify(x)).join('\n'))});
   await p.click('#analysis-open');
   const box=p.locator('.recovery').filter({hasText:'Compiled by loadstring'});
   await box.getByLabel(label).selectOption({index:1});
   assert((await box.innerText()).includes(label+' · captured source'));
   assert(!(await box.innerText()).includes('undefined'));
   await box.locator('summary').click();
   assert.equal(await box.locator('pre').textContent(),text);
   assert.equal(await p.locator('#guest_node').count(),0);
   await box.getByLabel(label).selectOption({index:0});
   assert.equal(await box.locator('pre').count(),0);
   assert.deepEqual(errors,[]);
   return;
 }else if(scenario==='logger'){
   assert.equal(await p.locator('.tab:has-text("Logger")').count(),1);
   await p.click('#logger-tab');
   assert.equal(await p.inputValue('#logger-runtime'),'isolated-luau');
   assert(await p.isVisible('#explore-luau'));
   await p.selectOption('#logger-runtime','isolated-guest');
   assert(await p.isHidden('#explore-luau'));
   assert(await p.locator('#trace-mode').isHidden());
   assert(await p.locator('#check-luau').isHidden());
   assert(await p.isVisible('#trace-luau'));
   await p.selectOption('#logger-runtime','isolated-53');
   assert(await p.isHidden('#explore-luau'));
   assert(await p.locator('#trace-mode').isHidden());
   assert(await p.locator('#check-luau').isHidden());
   assert.equal(await p.inputValue('#logger-mode'),'native');
   await p.selectOption('#logger-runtime','isolated-53-legacy');
   assert(await p.isHidden('#explore-luau'));
   assert(await p.isHidden('#trace-mode'));
   assert(await p.isHidden('#check-luau'));
   assert(await p.isVisible('#trace-luau'));
   await p.selectOption('#logger-runtime','luau');
   await p.waitForSelector('#luau-view.active #logger-runtime');
   await p.selectOption('#logger-runtime','lua53');
   await p.waitForSelector('#logger-view.active #logger-runtime');
   assert.deepEqual(errors,[]);
   return;
 }
 if(scenario==='literals'){
   await p.click('#logger-tab');
   const rows=[{event:'start',line:-1,code:'-- trace'}];
   function group(event,codes){
     const id=rows.length;
     for(const [i,code] of codes.entries()) rows.push({event,line:2,thread:1,stack_id:id,
       ...(i===0?{frames:[{proto:1,line:2,pc:id}]}:{}),code});
   }
   group('write',['i.Value = 5','i.Value = 10','i.Value = 15']);
   group('output',[1,2,3].map(n=>'print("한글, \\"ok\\"", '+n+', nil, false)'));
   group('output',[1,2,3].map(()=> 'warn("unchanged")'));
   group('output',['print("a", 1)','print("b", 2)','print("c", 3)']);
   group('output',['print(1, f())','print(2, f())','print(3, f())']);
   group('output',['print(1, )','print(2, )','print(3, )']);
   group('output',['print(1, 2)','print(2, 4)','print(3, 9)']);
   group('write',['x.Value = obj','x.Value = obj','x.Value = obj']);
   const rawEnd=rows.length;
   group('output',['print("a01")','print("a02")','print("a03")']);
   group('output',['print("a\\001")','print("a\\002")','print("a\\003")']);
   group('output',['print("100")','print("200")','print("300")']);
   group('output',[1,2,3].map(i=>'print("zone2-slot'+i+' item'+(i*2)+'")'));
   group('write',[5,6,7].map(i=>'label.Text = "단계 '+i+' 완료"'));
   group('write',['red','green','red','blue','white','black'].map(x=>'item.ColorName = "'+x+'"'));
   group('output',['A','B','C','D','E','F'].map(x=>'print("status", "'+x+'", true)'));
   group('output',['A','B','C','D','E','F'].map(x=>'print("status", "'+x+'", "'+x+'")'));
   await p.setInputFiles('#event-file',{name:'literals.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(rows.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForSelector('#trace-code',{state:'visible'});
   await p.selectOption('#event-type','structured');
   const view=await p.inputValue('#trace-code');
   assert.equal(view.match(/for i_? =/g).length,6,view);
   assert(view.includes('for i_ = 5, 15, 5 do\n    i.Value = i_\nend'));
   assert(view.includes('print("한글, \\"ok\\"", i, nil, false)'));
   for(const row of rows.slice(10,rawEnd+6)) assert(view.includes(row.code),row.code);
   assert(view.includes('print("" .. i)')&&view.includes('for i = 100, 300, 100 do'),view);
   assert(view.includes('print("zone2-slot" .. i .. " item" .. (2 * i))'),view);
   assert(view.includes('label.Text = "단계 " .. i .. " 완료"'),view);
   assert(view.includes('for _, label in ipairs({"red", "green", "red", "blue", "white", "black"}) do\n    item.ColorName = label'),view);
   assert(view.includes('print("status", item, true)'),view);
   assert.equal(view.match(/in ipairs/g).length,2,view);
   assert(view.includes('print("status", "F", "F")'));
   await p.fill('#event-query','item.ColorName');
   await p.press('#event-query','Enter');
   await p.click('#expand-run');
   const expanded=await p.locator('#trace-code').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd));
   assert.equal(expanded,rows.slice(-18,-12).map(r=>r.code).join('\n'));
 }else if(scenario==='structured'){
   await p.click('#logger-tab');
   const out=(n,id=1,thread=1,entry=5)=>({event:'output',line:id+1,thread,stack_id:id,
     frame_calls:[0,entry],code:(id===1?'print':'warn')+'('+n+')'});
   const rows=[{event:'start',code:'-- test',line:-1}];
   for(let i=1;i<=4;i++) rows.push(out(i),out(2*i,2));
   rows[1].frames=[{proto:1,line:2,definition:1,name:'outer'}];
   rows[2].frames=[{proto:1,line:3,definition:1,name:'outer'}];
   rows.push({event:'blocked',line:2,code:'-- blocked'},out(21),out(22),out(23,1,2),
             out(24,1,1,30),out(25,1,1,31),out(26,1,1,32),out(27,1,1,33));
   await p.setInputFiles('#event-file',{name:'structured.jsonl',mimeType:'text/plain',
      buffer:Buffer.from(rows.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForSelector('#trace-code',{state:'visible'});
   assert.equal(await p.inputValue('#event-type'),'clean');
   assert((await p.textContent('#event-source')).includes('source not matched'));
   const original=rows.map(r=>r.code).join('\n');
   assert.equal((await p.inputValue('#trace-code')).replace(/\n\n+/g,'\n'),original);
   await p.selectOption('#event-type','structured');
   const view=await p.inputValue('#trace-code');
   assert.equal(view.match(/for i =/g).length,1);
   assert(view.includes('warn(2 * i)')&&view.includes('-- blocked')&&view.includes('print(27)'));
   await p.fill('#event-query',':3');
   await p.press('#event-query','Enter');
   assert((await p.innerText('#event-source .at-line')).includes('warn(n)'));
   await p.click('#expand-run');
   assert.equal(await p.inputValue('#trace-code'),original);
   assert.equal(await p.locator('#trace-code').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),
      rows.slice(1,9).map(r=>r.code).join('\n'));
   await p.selectOption('#event-type','structured');
   await p.selectOption('#event-type','code');
   assert.equal(await p.inputValue('#trace-code'),original);
   const pretty=[
     ['start','-- test'],['call','local frame7 = Instance.new("Frame")'],
     ['write','frame7.Name = "Status Bar"'],['call','local size1 = UDim2.fromOffset(60, 12)'],
     ['write','frame7.Size = size1'],['read','do local _ = frame7.Destroy end'],
     ['call','frame7:Destroy()'],['output','print("frame7")'],['return','return']
   ].map(([event,code],i)=>({event,code,seq:i+1,thread:1,line:i+1}));
   await p.setInputFiles('#event-file',{name:'pretty.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(pretty.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForFunction(()=>document.querySelector('#event-type').value==='clean');
   const compact=await p.inputValue('#trace-code');
   assert(compact.includes('statusBar.Size = UDim2.fromOffset(60, 12)') &&
      compact.includes('statusBar:Destroy()') && compact.includes('print("frame7")') &&
      !compact.includes('local size1') && !compact.includes('local _'),compact);
   await p.fill('#event-query','statusBar.Size');
   await p.press('#event-query','Enter');
   await p.click('#expand-run');
   assert.equal(await p.inputValue('#event-type'),'code');
   assert.equal(await p.inputValue('#trace-code'),pretty.map(r=>r.code).join('\n'));
   assert.equal(await p.locator('#trace-code').evaluate(e=>e.value.slice(e.selectionStart,e.selectionEnd)),
      pretty.slice(3,5).map(r=>r.code).join('\n'));
   assert.deepEqual(errors,[]);
 }else if(scenario==='report'){
   assert.deepEqual(errors,[]);
   await p.click('#analysis-open');
   await p.click('#analysis-overview button:text-is("Dynamic")');
   assert((await p.innerText('#analysis-content')).includes('한글'));
   assert.equal(await p.locator('#bad').count(),0);
   await p.click('#analysis-overview button:text-is("Close")');
   assert.equal(await p.locator('#bad,#trace-luau:visible,#check-luau:visible,#source-view').count(),0);
   assert((await p.inputValue('#trace-code')).includes('한글 </script><img id=bad>'),await p.textContent('#event-status'));
   await p.selectOption('#event-type','all');
   await p.click('#event-list [data-kind=output]');
   assert((await p.textContent('#event-source')).includes('L7'));
   assert((await p.textContent('#event-source pre')).includes('한글'));
   assert.equal(await p.innerText('#frame-call'),'This call · 2');
   await p.click('#frame-call');
   assert.equal(await p.inputValue('#trace-code'),"print('한글 </script><img id=bad>')\nnext");
   await p.selectOption('#event-type','all');
   await p.locator('#event-list [data-kind=output]').last().click();
   assert(await p.locator('#frame-call').isHidden());
   const download=p.waitForEvent('download');
   await p.click('#save-events');
   const path=await (await download).path();
   assert.equal(JSON.parse(require('fs').readFileSync(path,'utf8').trim().split('\n')[1]).line,7);
 }else if(scenario==='native-dense'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForFunction(()=>!document.querySelector('#code-levels').hidden);
   await p.click('#analysis-open');
   await p.locator('summary').filter({hasText:'inferred branch link'}).first().click();
   await p.getByLabel('Find PC or condition').fill('x<137 then');
   assert.equal(await p.locator('.branch-source').count(),1);
   await p.locator('.branch-source').click();
   await p.waitForFunction(()=>[...document.querySelectorAll('.statement-unit.flash')].some(el=>el.innerText.includes('137')));
   assert.deepEqual(errors,[]);
 }else if(scenario==='native-clean'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForFunction(()=>!document.querySelector('#code-levels').hidden);
   await p.selectOption('#event-type','clean');
   const summary=await p.inputValue('#trace-code');
   assert(summary.includes('identical outputs'));
   await p.click('#expand-detail');
   assert.equal((await p.inputValue('#trace-code')).split('print(1234)').length-1,40);
   await p.click('#expand-detail');
   assert.equal(await p.inputValue('#trace-code'),summary);
   assert.deepEqual(errors,[]);
 }else if(scenario==='native-program'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForFunction(()=>!document.querySelector('#code-levels').hidden);
   await p.click('#analysis-open');
   const program=p.locator('.recovery').filter({hasText:'Whole input'});
   await program.locator('summary').click({timeout:5000});
   const code=await program.locator('pre').innerText();
   assert(code.includes('while r0 < 4 do')&&code.includes('break')&&code.includes('print(r0)'));
   const layout=program.getByLabel('Candidate layout');
   await layout.selectOption('replay');
   const replay=await program.locator('pre').textContent();
   assert.equal(replay,code.split('\n').map(x=>x.trimStart()).join(' '));
   await layout.selectOption('readable');
   assert.equal(await program.locator('pre').textContent(),code);
   // An imported 5.3 report can provide a separate compiler replay.
   await p.locator('#analysis-overview').getByRole('button',{name:'Close',exact:true}).click();
   const ir={version:1,functions:[[0,1,2,0,0,[256],['i6'],[1,1,38+(2<<23),1]]],
     locals:[[]],syntax:{version:1,folded:1,layout:[274,512]}};
   const events=[{event:'start',runtime:'lua53',seq:1,line:-1,code:'-- Lua 5.3'},
     {event:'return',seq:2,line:1,return_count:1,code:'return 6',lua53_ir:ir}];
   await p.setInputFiles('#event-file',{name:'synthetic.jsonl',mimeType:'application/json',
     buffer:Buffer.from(events.map(x=>JSON.stringify(x)).join('\n'))});
   const lua=p.locator('.recovery').filter({hasText:'Lua 5.3 · static candidate'});
   await p.waitForFunction(()=>document.querySelector('option[value="conditions"]').disabled);
   await p.click('#analysis-open');
   await lua.locator('summary').click();
   assert.equal(await lua.getByLabel('Candidate layout').inputValue(),'replay');
   assert.equal(await lua.locator('pre').textContent(),'return 6');
   await lua.getByLabel('Candidate layout').selectOption('readable');
   assert.match(await lua.locator('pre').textContent(),/r0 = 6/);
   assert.deepEqual(errors,[]);
 }else if(scenario==='native-fragments'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForFunction(()=>!document.querySelector('#code-levels').hidden);
   await p.click('#analysis-open');
   const filter=p.locator('.recovery input[type=search]').first();
   await filter.fill('total');
   await p.waitForSelector('.recovery details pre');
   assert((await p.innerText('.recovery')).includes('x * 7'));
   await filter.fill('noSuchBinding');
   assert.equal(await p.locator('.recovery details:visible').count(),0);
   assert.deepEqual(errors,[]);
 }else if(scenario==='native-recovery'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForFunction(()=>!document.querySelector('#code-levels').hidden);
   await p.selectOption('#event-type','detailed');
   const folded=await p.inputValue('#trace-code');
   assert(folded.includes('repeated operations')&&folded.includes('print(75750)'));
   await p.click('#expand-detail');
   assert((await p.inputValue('#trace-code')).length>folded.length*3);
   await p.click('#expand-detail');
   assert.equal(await p.inputValue('#trace-code'),folded);
   await p.click('#analysis-open');
   await p.waitForSelector('.recovery-line');
   const text=await p.innerText('.recovery');
   assert(text.includes('local y = if')&&text.includes('Mixed')&&text.includes('Data flow'),text);
   const combined=await p.innerText('#analysis-content');
   assert(combined.includes('"PlaceId":12')&&combined.includes('"PlaceId":34'));
   assert(combined.includes('trial only')&&!text.includes('trial only'));
   assert(await p.locator('.recovery').evaluate(el=>el.scrollWidth<=el.clientWidth));
   if(process.env.LUARE_RECOVERY_SCREENSHOT)
     await p.locator('#analysis-overview').screenshot({path:process.env.LUARE_RECOVERY_SCREENSHOT});
   await p.locator('.recovery > details > summary').click();
   const paths=await p.locator('.recovery > details').innerText();
   assert(paths.includes('RETURN')&&paths.includes('CALL'),paths);
   await p.selectOption('.recovery-title select','MIXED');
   assert.equal(await p.locator('.recovery-line').count(),1);
   await p.click('.recovery-line > button');
   assert.equal(await p.inputValue('#event-type'),'trace');
   assert((await p.locator('#trace-code').evaluate(e=>e.value.slice(e.selectionStart,e.selectionEnd))).includes('pc '));
   await p.click('#analysis-open');
   assert(await p.locator('.recovery-line div button').count());
   await p.locator('.recovery-line div button').first().click();
   assert(!await p.isVisible('#analysis-overview'));
   assert.deepEqual(errors,[]);
 }else if(scenario==='native-control'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForFunction(()=>!document.querySelector('#event-type option[value="decompiled"]').disabled);
   await p.selectOption('#event-type','decompiled');
   assert((await p.textContent('#event-source')).includes('matching source hash'));
   const ir=await p.inputValue('#trace-code');
   for(const part of ['local function run(n)','elseif n == 2 then','for i = 1, 3 do','run(i)','while j < 3 do','repeat','until j == 0','-- not observed']) assert(ir.includes(part),ir);
   assert(!ir.includes('print("both")'));
   await p.click('#analysis-open');
   await p.click('#analysis-overview button:text-is("Combined")');
   assert((await p.innerText('#analysis-content')).includes('candidate @'));
   await p.click('#analysis-overview button:text-is("Diagnostics")');
   assert((await p.innerText('#analysis-content')).includes('not tested'));
   await p.click('#analysis-overview button:text-is("Original")');
   assert((await p.innerText('#analysis-content')).includes('local function run(n)'));
   await p.click('#analysis-overview button:text-is("Close")');
   await p.click('#flow-toggle');
   const out=await p.inputValue('#trace-code');
   for(const s of ['for n = 1, 3 do','if n < 2 then','elseif n == 2 then','else\n        print("large")','end\n    print("done")\nend','while j < 3 do','print(j + 1)','repeat','until j == 0','if a or b then','if b and a then','if part:IsA("BasePart") then','for i = 3, 1, -1 do','part.Reflectance = i','while k > 0 do'])assert(out.includes(s),out);
   assert.equal(out.split('part:IsA(').length,2);
   assert(!out.includes('print("both")'));
   await p.click('#path-toggle');
   assert((await p.inputValue('#trace-code')).includes('n = 2'));
   assert.deepEqual(errors,[]);
   const snapshot=require('node:fs').readFileSync(process.argv[4]);
   await p.setInputFiles('#event-file',['a','b'].map(id=>({name:id+'.jsonl',mimeType:'text/plain',buffer:snapshot})));
   await p.waitForFunction(()=>document.querySelector('#event-type').value==='decompiled');
   assert((await p.textContent('#event-status')).includes('Merged 2 runs'));
   assert.equal(await p.inputValue('#trace-code'),ir);
   const captured=[
     {event:'start',seq:1,line:-1,isolation:'linux-seccomp-v1',effects_only:true,opaque_geometry:true,approximate_run:{status:'error'},code:'-- isolated'},
     {event:'blocked',seq:2,line:1,operation:'load',source_bytes:8,preview_bytes:8,preview:'return 1',code:'-- blocked: load(8 bytes)'},
     {event:'error',seq:3,line:1,code:'-- dynamic loading disabled'}
   ];
   await p.setInputFiles('#event-file',{name:'isolated.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(captured.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForFunction(()=>document.querySelector('#event-status').textContent.includes('Dynamic load captured'));
   assert((await p.innerText('#event-status')).includes('Effects only'));
   assert((await p.innerText('#event-status')).includes('Geometry unknown · Estimated path failed'));
   assert.equal(await p.locator('#trace-code').evaluate(e=>e.value.slice(e.selectionStart,e.selectionEnd)),captured[1].code);
   assert.deepEqual(errors,[]);
   await p.selectOption('#event-type','external');
   await p.locator('#event-list [data-kind=blocked]').first().click();
   await p.getByRole('button',{name:/^Preview ·/}).click();
   assert.equal(await p.innerText('#blocked-title'),'Blocked load');
   assert.equal(await p.inputValue('#blocked-content'),'return 1');
   await p.keyboard.press('Escape');
   const loops=[
     {event:'start',seq:1,line:-1,dump_width:64,long_width:32,layout_attempts:[{},{},{}],code:'-- loop test'},
     {event:'branch_summary',seq:2,line:1,proto:1,pc:20,target:1,jumps:4096,passes:0,unknown:0,loop_comparisons:3,numeric_changes:2,last_sample_step:8192,last_change_step:6144,code:'-- loop'},
     {event:'return',seq:3,line:1,code:'-- done'}
   ];
   await p.setInputFiles('#event-file',{name:'loop.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(loops.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForFunction(()=>document.querySelector('#trace-code').value.includes('loop test'));
   assert((await p.innerText('#event-status')).includes('LLP64 · 3 layouts tested'));
   await p.selectOption('#event-type','backward');
   assert((await p.innerText('#event-list')).includes('numeric changes 2/3 samples · last change at step 6144'));
   assert.deepEqual(errors,[]);
   console.log('native-control OK');
   return;
 }else if(scenario==='native-path'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForSelector('#trace-code');
   assert(!(await p.inputValue('#trace-code')).includes('n = 4'));
   await p.selectOption('#event-type','conditions');
   await p.selectOption('#event-type','result-tests');
   assert.equal(await p.locator('#event-list button').count(),2);
   assert.deepEqual(await p.locator('#event-list button b').allTextContents(),['input','nearby']);
   await p.locator('#event-list button').filter({hasText:'m = 6.720000267028809'}).first().click();
   assert((await p.textContent('#event-source')).includes('Comparison input\npart.Mass'));
   await p.locator('#event-list button').filter({hasText:'b = 4'}).first().click();
   assert((await p.textContent('#event-source')).includes('Earlier event'));
   assert(!(await p.textContent('#event-source')).includes('Comparison input'));
   await p.selectOption('#event-type','conditions');
   await p.locator('#event-list button').filter({hasText:'n = 4'}).first().click();
   await p.getByText('Show in path',{exact:true}).click();
   const path=await p.inputValue('#trace-code');
   assert(path.includes('n < 5') && path.includes('true') && path.includes('print("chosen")') && !path.includes('print("other")'),path);
   assert.deepEqual(errors,[]);
   await p.click('#path-toggle');
   assert.equal(await p.inputValue('#event-type'),'code');
   await p.click('#path-toggle');
   assert.equal(await p.inputValue('#event-type'),'path');
   await p.selectOption('#event-type','branches');
   assert((await p.innerText('#event-list')).includes('1 true'));
   console.log('native-path OK');
   return;
 }else if(scenario==='native-linked'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForSelector('#trace-code');
   const code=await p.inputValue('#trace-code');
   assert(code.includes('part.BrickColor = brickColor') && code.includes('local color = part.Color'),code);
   assert(!code.includes('part.Color = '),code);
   await p.selectOption('#event-type','activity');
   await p.locator('#event-list button').filter({hasText:'print(color)'}).first().click();
   await p.getByText('Show inputs',{exact:true}).click();
   const linked=await p.innerText('#event-list');
   assert(linked.includes('part.BrickColor = brickColor') && linked.includes('BrickColor.Red()'),linked);
   assert.deepEqual(errors,[]);
   console.log('native-linked OK');
   return;
 }else if(scenario==='native-geometry'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForSelector('#trace-code');
   const code=await p.inputValue('#trace-code');
   assert(code.includes('part.CFrame = frame3') && code.includes('frame3.Position'),code);
   assert(!code.includes('do local _ = part.CFrame end'),code);
   assert(!code.includes(':Dot('),code);
   await p.selectOption('#event-type','calculations');
   assert((await p.innerText('#event-list')).includes(':Dot(vec2) → 25'));
   assert((await p.innerText('#event-list')).includes('part.Mass → 12'));
   assert((await p.innerText('#event-list')).includes('Random.new(-3.75) → seed -3'));
   assert.match(await p.innerText('#event-list'),/Random\.new\(\) → simulated seed \d+/);
   await p.fill('#event-query','25');
   assert((await p.innerText('#event-list')).includes(':Dot(vec2) → 25'));
   assert(!(await p.innerText('#event-list')).includes('part.Mass'));
   await p.fill('#event-query','Original indices');
   assert.equal(await p.locator('#event-list button').count(),1);
   assert.match(await p.innerText('#event-list'),/:Shuffle\(.+\) → Original indices \[[123], [123], [123]\]/);
   await p.fill('#event-query','seed -3');
   assert.equal(await p.locator('#event-list button').count(),1);
   await p.fill('#event-query','');
   await p.selectOption('#event-type','activity');
   assert((await p.innerText('#event-list')).includes('do local _ = part.CFrame end'));
   await p.locator('#event-list button').filter({hasText:'print(vec)'}).first().click();
   await p.getByText('Show inputs',{exact:true}).click();
   assert((await p.innerText('#event-list')).includes('CFrame.Angles'));
   assert.deepEqual(errors,[]);
   await p.fill('#event-query','');
   await p.selectOption('#event-type','issues');
   await p.click('#event-list [data-kind=coroutine_error]');
   assert((await p.innerText('#event-source')).includes('Show thread #2'));
   await p.selectOption('#event-type','tasks');
   await p.fill('#event-query','#2');
   assert((await p.innerText('#event-list')).includes('nested failure'));
   console.log('native-geometry OK');
   return;
 }else if(scenario==='native-limit'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   await p.waitForSelector('#event-list [data-kind=limit]');
   assert((await p.innerText('#event-status')).includes('instruction budget'));
   assert((await p.innerText('#event-status')).includes('Compact 123 steps'));
   assert((await p.innerText('#event-status')).includes('Float32 angle retry'));
   assert((await p.textContent('#event-source')).includes('Vector angles · 17 precision differences'));
   await p.waitForSelector('#event-source details summary');
   assert((await p.innerText('#event-source')).includes('13 instruction sites'));
   assert.match(await p.textContent('#event-source'),/Random seed · [0-9]+/);
   assert((await p.textContent('#event-source')).includes('Retry · Last comparisons (1)'));
   assert((await p.textContent('#event-source')).includes('All displayed comparisons follow the last new instruction site.'));
   assert((await p.textContent('#event-source')).includes('#11985  T1  P3:7  5 < 2 → false'));
   assert.match(await p.textContent('#event-source'),/Numeric array changes 4.?096\/8.?192 · last at step 11.980/);
   assert((await p.textContent('#event-source')).includes('Site and index pattern · 6 writes per cycle'));
   assert((await p.textContent('#event-source')).includes('3 fixed · 2 constant step · 1 other'));
   assert((await p.textContent('#event-source')).includes('Writes with different bytes 3/5 · last at step 640'));
   assert((await p.textContent('#event-source')).includes('Tasks · 0 ready · 0 delayed · 0 waiting'));
   assert((await p.textContent('#event-source')).includes('Distinct offsets 4 · last new offset at step 679'));
   assert((await p.textContent('#event-source')).includes('Compact retry · string.byte at step 100'));
   assert((await p.textContent('#event-source')).includes('Peak error depth 99 · stop depth 3'));
   assert((await p.textContent('#event-source')).includes('23 steps after last protected error'));
   assert.equal(await p.inputValue('#event-type'),'recent');
   assert.equal(await p.locator('#stack-frame optgroup option').count(),16);
   assert((await p.innerText('#stack-frame option:checked')).includes('Stopped before pc'));
   await p.selectOption('#stack-frame','-3');
   assert((await p.innerText('#stack-frame option:checked')).includes('T2'));
   assert.match(await p.innerText('#event-source .at-line'),/for i=|n\+=i/);
   await p.selectOption('#stack-frame','0');
   await p.click('#stack-definition');
   assert((await p.innerText('#event-source .at-line')).includes('function work'));
 }else if(scenario==='native-summary'||scenario==='native-flow'){
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',process.argv[4]);
   const code=p.locator('#trace-code');
   await code.waitFor({state:'visible'});
   // Expansion always selects the corresponding rows in Observed code.
   await p.selectOption('#event-type','code');
   const full=await code.inputValue();
   assert(full.includes('print("continued")'));
   assert(!full.split('\n').includes('print("not executed")'));
   await p.selectOption('#event-type','structured');
   const outline=await code.inputValue();
   assert(outline.includes('for i = 9, 1, -2 do\n        warn(i)\n    end'),outline);
   assert(outline.includes('for i = 0, 2 do\n    print(11 + i)\n    print(21 + i)\nend'));
   assert(outline.includes('-- groupPrint · L') && outline.includes('    -- leafPrint · L'));
   assert(outline.includes('        print(102)'));
   assert(outline.includes('in ipairs({"ready", "busy", "paused", "busy", "done"}) do\n    print("state", item)'),outline);
   assert(outline.includes('.Name = "row" .. i\n    print("slot " .. i .. " ready", i)'),outline);
   assert(outline.includes('.Value = i\n    print("score", i, 10 - i, true, nil)'),outline);
   assert(outline.includes('for i = 5, 20, 5 do\n    warn("health", i)\nend'));
   await p.fill('#event-query','warn(i)');
   await p.press('#event-query','Enter');
   await p.click('#expand-run');
   assert.equal(await code.inputValue(),full);
   assert.equal(await code.evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),'warn(9)\nwarn(7)\nwarn(5)\nwarn(3)\nwarn(1)');
   await p.selectOption('#event-type','compact');
   const group=p.locator('#event-list [data-kind=repeat]');
   assert.equal(await group.count(),1);
   assert((await group.innerText()).includes('× 4'));
   await group.click();
   await p.fill('[aria-label=Occurrence]','4');
   await p.getByText('Show occurrence',{exact:true}).click();
   assert.equal(await code.evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),'print(1)\nprint(2)');
   assert.equal(await code.inputValue(),full);
   await p.selectOption('#event-type','activity');
   await p.locator('#event-list [data-kind=output]').filter({hasText:'print(12)'}).click();
   assert.equal(await p.innerText('#same-site'),'Same site · 3');
   await p.click('#same-site');
   assert.equal(await code.inputValue(),'print(11)\nprint(12)\nprint(13)');
   await p.selectOption('#event-type','activity');
   await p.locator('#event-list [data-kind=output]').filter({hasText:'print(102)'}).click();
   assert.equal(await p.innerText('#frame-call'),'This call · 1');
   await p.click('#frame-call');
   assert.equal(await code.inputValue(),'print(102)');
   await p.selectOption('#stack-frame','1');
   assert.equal(await p.innerText('#frame-call'),'This call · 3');
   await p.click('#frame-call');
   assert.equal(await code.inputValue(),'print("enter")\nprint(102)\nprint("leave")');
   await p.selectOption('#stack-frame','1');
   assert(await p.locator('#frame-call').isHidden());
   await p.selectOption('#event-type','connections');
   await p.click('#event-list button');
   assert((await p.innerText('[aria-label="Callback invocation"]')).includes('finished'));
   await p.getByText('Show invocation',{exact:true}).click();
   assert((await code.inputValue()).includes('print("continued")'));
   assert(!(await code.inputValue()).includes('game:Read'));
   await p.selectOption('#event-type','external');
   await p.locator('#event-list [data-kind=blocked]').first().click();
   await p.getByText('Show inputs',{exact:true}).click();
   const inputs=await code.inputValue();
   assert(inputs.includes('.label = "demo"')&&inputs.includes('game:Read')&&!inputs.includes('print(1)'));
   assert(inputs.includes(':Clone()') && inputs.includes('copies part inside folderCopy'));
   await p.selectOption('#event-type','activity');
   await p.locator('#event-list [data-kind=clone_member]').first().click();
   await p.getByText('Show clone',{exact:true}).click();
   assert((await code.evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd))).includes(':Clone()'));
   await p.selectOption('#event-type','activity');
   await p.locator('#event-list [data-kind=call]').filter({hasText:':Clone()'}).click();
   await p.getByText('Show copies · 2',{exact:true}).click();
   assert.equal((await code.inputValue()).split('\n').length,3);
   await p.selectOption('#event-type','external');
   await p.locator('#event-list [data-kind=blocked]').last().click();
   await p.getByRole('button',{name:/^Preview ·/}).click();
   assert.equal(await p.inputValue('#blocked-content'),'print("not executed")');
   await p.click('#close-blocked');
   await p.selectOption('#event-type','both');
   const branch=p.locator('#event-list button').filter({hasText:'pc 0 '}).first();
   await branch.click();
   await p.getByRole('button',{name:'After jump · 1',exact:true}).click();
   const side=await code.inputValue();
   assert(['print("alpha")','print("beta")'].includes(side));
   const recent=p.locator('#stack-frame option[value="-2"]');
   assert((await recent.textContent()).includes('Previous jump'));
   await p.selectOption('#stack-frame','-2');
   assert((await p.innerText('#event-source .at-line')).includes('if x then'));
   await p.selectOption('#event-type','both');
   await branch.click();
   await p.getByRole('button',{name:'After fallthrough · 1',exact:true}).click();
   assert.notEqual(await code.inputValue(),side);
   assert((await recent.textContent()).includes('Previous fallthrough'));
 }else if(scenario==='observed'){
   const rows=[
     {event:'start',line:-1,code:'-- observed'},
     {event:'output',line:2,stack_id:7,thread:1,frames:[
       {proto:1,name:'inner',definition:1,line:2},{host:'pcall'},{proto:2,line:3,definition:1}
     ],code:'print("한글 🌍 [x]")'},
     {event:'step',line:2,code:'-- internal'},
     {event:'line_summary',proto:0,line:2,steps:7,code:'-- count'},
     {event:'output',line:3,stack_id:7,thread:1,code:'-- second\r\nreturn "한글"'}
   ];
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',{name:'trace.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(rows.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForSelector('#trace-code',{state:'visible'});
   await p.selectOption('#event-type','code');
   const text=await p.inputValue('#trace-code');
   assert.equal(text,'-- observed\nprint("한글 🌍 [x]")\n-- second\nreturn "한글"');
   const find=async q=>{
     await p.fill('#event-query',q);
     await p.press('#event-query','Enter');
   };
   await find('[x]');
   assert((await p.innerText('#event-source .at-line')).includes('print(x)'));
   assert.equal(await p.inputValue('#stack-frame'),'0');
   assert.equal(await p.locator('#stack-frame option').count(),4);
   assert(await p.locator('#stack-frame option[value="1"]').isDisabled());
   await p.selectOption('#stack-frame','2');
   assert((await p.innerText('#event-source .at-line')).includes('return x'));
   await p.click('#stack-definition');
   assert((await p.innerText('#event-source .at-line')).includes('첫 줄'));
   await p.click('#stack-definition');
   assert((await p.innerText('#event-source .at-line')).includes('return x'));
   await find('한글');
   await p.press('#event-query','Enter');
   assert((await p.innerText('#event-source .at-line')).includes('return x'));
   assert.equal(await p.locator('#stack-frame option').count(),4);
   await find(':2');
   assert((await p.innerText('#event-source .at-line')).includes('print(x)'));
   await p.focus('#trace-code');
   await p.press('#trace-code','Control+End');
   assert((await p.innerText('#event-source .at-line')).includes('return x'));
   assert((await p.innerText('#event-source p')).includes('not matched'));
   await p.selectOption('#event-type','activity');
   assert.equal(await p.locator('#event-list button').count(),3);
   await p.selectOption('#event-type','code');
   assert.equal(await p.inputValue('#trace-code'),text);
   const failed=rows.concat({event:'error',line:2,stack_id:7,code:'-- error: failed'});
   await p.setInputFiles('#event-file',{name:'failed.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(failed.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForFunction(()=>document.querySelector('#trace-code').value.endsWith('failed'));
   assert.equal(await p.locator('#trace-code').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),'-- error: failed');
   assert.equal(await p.inputValue('#stack-frame'),'0');
   assert((await p.innerText('#event-source .at-line')).includes('print(x)'));
   await p.selectOption('#event-type','issues');
   assert.equal(await p.locator('#event-list button').count(),1);
   await p.selectOption('#stack-frame','2');
   assert((await p.innerText('#event-source .at-line')).includes('return x'));
 }else if(scenario==='stop'){
   await p.evaluate(()=>{
     const api={};
     let current,resolve;
     api.luau=(action,digest,summary,id)=>new Promise(done=>{current=id;resolve=done});
     api.luau_progress=async id=>{
       if(!id||id!==current) throw Error('Wrong progress identifier');
       return {elapsed_ms:500,bytes:1500,rows:[{line:1,code:'print("<b>live</b>")'}]};
     };
     api.stop_luau=async id=>{
       if(!id||id!==current) throw Error('Wrong trace identifier');
       resolve({exit:3,events:[
         {event:'start',line:-1,code:'start'},
         ...Array.from({length:30},(_,i)=>({event:'output',line:1,code:'print('+i+')'})),
         {event:'limit',line:-1,code:'-- stopped: user stop',reason:'user stop',
           recent_steps:[{thread:1,line:1,proto:1,pc:4},{thread:2,line:1,proto:2,pc:7}]}]});
       return true;
     };
     window.pywebview={api};
   });
   await p.click('#logger-tab');
   await p.click('#trace-luau');
   await p.waitForSelector('#trace-live',{state:'visible'});
   assert((await p.innerText('#trace-tail')).includes('print("<b>live</b>")'));
   assert.equal(await p.locator('#trace-tail b').count(),0);
   assert((await p.innerText('#event-status')).includes('0.5 s'));
   assert(await p.isDisabled('#save-events'));
   assert(await p.isHidden('#event-layout'));
   await p.click('#stop-luau');
   await p.waitForFunction(()=>document.querySelector('#event-status').textContent.includes('Stopped · user stop'));
   assert(await p.isHidden('#trace-live'));
   assert.equal(await p.textContent('#trace-tail'),'');
   assert(await p.isVisible('#event-layout'));
   assert.equal(await p.inputValue('#event-type'),'recent');
   assert.equal(await p.inputValue('#stack-frame'),'-3');
   assert((await p.innerText('#stack-frame option:checked')).includes('T2 · ƒ2 pc 7'));
   await p.selectOption('#stack-frame','-4');
   assert((await p.innerText('#stack-frame option:checked')).includes('T1 · ƒ1 pc 4'));
   assert.equal(await p.locator('#event-list button').count(),25);
   assert((await p.innerText('#event-list')).includes('print(29)'));
   await p.selectOption('#event-type','activity');
   assert.equal(await p.locator('#event-list button').count(),32);
   assert(await p.isEnabled('#save-events'));
   assert(await p.isVisible('#trace-luau'));
   assert(await p.isHidden('#stop-luau'));
 }else if(scenario==='flow'){
   const before=await p.locator('#source-view .statement-unit').evaluateAll(rows=>rows.map(r=>r.dataset.statement));
   assert.equal(before.length,654);
   await p.click('button[data-view=flow]');
   const after=await p.locator('#flow-view .statement-unit').evaluateAll(rows=>rows.map(r=>r.dataset.statement));
   assert.deepEqual(after,[...before].sort());
   assert.notDeepEqual(before,after);
   await p.click('button[data-view=source]');
   assert.deepEqual(before,await p.locator('#source-view .statement-unit').evaluateAll(rows=>rows.map(r=>r.dataset.statement)));
   assert.equal(await p.locator('#source-view .comment').count(),1);
 }else if(scenario==='continuations'){
   const rows=[{event:'start',code:'-- original'},
     {event:'call',connection:1,callback_id:1,action:'Connect',code:'-- connection'}];
   for(const id of [2,3,4,5]){
     rows.push({event:'write',action:'Change',fire:id,code:'obj.Value = '+id},
       {event:'callback_begin',connection:1,fire:id,callback_thread:id,code:'-- begin '+id},
       {event:'output',thread:id,code:'print("before '+id+'")'},
       {event:'callback_yield',connection:1,fire:id,callback_thread:id,waiting:true,code:'-- waiting '+id});
   }
   rows.push({event:'task_resume',thread:2,task_thread:2,code:'-- resumed'},
     {event:'task_wait',thread:2,task_thread:2,code:'task.wait()'},
     {event:'task_cancel',task_thread:4,code:'task.cancel(worker)'},
     {event:'call',thread:1,action:'Fire',fire:22,code:'bus:Fire(42)'},
     {event:'task_resume',thread:3,task_thread:3,fire:22,code:'-- resumed'},
     {event:'task_error',thread:3,task_thread:3,code:'-- failure'},
     {event:'task_resume',thread:2,task_thread:2,code:'-- resumed'},
     {event:'output',thread:2,code:'print("after")'},
     {event:'task_end',thread:2,task_thread:2,code:'-- done'},
     {event:'task_resume',thread:6,task_thread:6,timed_out:true,code:'-- child timeout'},
     {event:'task_pending',thread:5,task_thread:5,signal:7,code:'-- pending signal'},
     {event:'limit',code:'-- stopped'});
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',{name:'trace.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(rows.map(r=>JSON.stringify({line:1,thread:1,...r})).join('\n'))});
   await p.waitForSelector('#event-list button[data-kind="limit"]');
   await p.selectOption('#event-type','connections');
   await p.click('#event-list button');
   const picker=p.locator('[aria-label="Callback invocation"]');
   assert.deepEqual(await picker.locator('option').allTextContents(),['finished','error','cancelled','waiting'].map((s,i)=>'#'+(i+1)+' · L1 · '+s));
   await picker.selectOption('1');
   await p.getByText('Show change #3',{exact:true}).click();
   assert.equal(await p.locator('#trace-code').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),'obj.Value = 3');
   await p.selectOption('#event-type','connections');
   await p.click('#event-list button');
   await p.getByText('Show invocation',{exact:true}).click();
   const trace=p.locator('#trace-code');
   assert.equal(await trace.inputValue(),'-- begin 2\nprint("before 2")\n-- waiting 2\n-- resumed\ntask.wait()\n-- resumed\nprint("after")\n-- done');
   await p.selectOption('#event-type','code');
   assert((await trace.inputValue()).includes('-- failure'));
   await p.selectOption('#event-type','tasks');
   await p.click('#event-list [data-kind=task_resume]:has-text("resumed") >> nth=1');
   await p.getByText('Show Fire #22',{exact:true}).click();
   assert.equal(await trace.evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),'bus:Fire(42)');
   await p.selectOption('#event-type','tasks');
   await p.click('#event-list [data-kind=task_error]');
   await p.getByText('Show thread #3',{exact:true}).click();
   assert((await trace.inputValue()).includes('-- failure'));
   assert(!(await trace.inputValue()).includes('print("after")'));
   await p.selectOption('#event-type','issues');
   assert.equal(await p.locator('#event-list button').count(),3);
   assert((await p.innerText('#event-status')).includes('1 pending · 1 timed out'));
   assert((await p.innerText('#event-status')).includes('1 background error · L1'));
   await p.click('#event-list [data-kind=task_pending]');
   await p.getByText('Show thread #5',{exact:true}).click();
   assert((await trace.inputValue()).includes('-- pending signal'));
   const failedTask=[
     {event:'start',code:'-- start'},
     {event:'task_begin',thread:2,task_thread:2,virtual_time:0,argument_count:8,code:'-- thread 2 started'},
     {event:'task_error',thread:2,task_thread:2,line:2,code:'-- thread 2 error'},
     {event:'protected_error',thread:1,code:'-- caught'},
     {event:'return',code:'-- finished'}
   ];
   await p.setInputFiles('#event-file',{name:'child.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(failedTask.map(r=>JSON.stringify({line:1,thread:1,...r})).join('\n'))});
   await p.waitForFunction(()=>document.querySelector('#event-status').textContent.includes('5 events'));
   assert((await p.innerText('#event-status')).includes('1 background error · L2'));
   assert.equal(await trace.evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),'-- thread 2 error');
   await p.selectOption('#event-type','tasks');
   assert((await p.innerText('#event-list')).includes('8 args'));
 }else if(scenario==='compact'){
   const loadTrace=async rows=>{
     await p.setInputFiles('#event-file',{name:'compact.jsonl',mimeType:'text/plain',
       buffer:Buffer.from(rows.map(r=>JSON.stringify(r)).join('\n'))});
     await p.waitForFunction(n=>document.querySelector('#event-status').textContent.includes(n+' events'),rows.length);
     await p.selectOption('#event-type','compact');
   };
   const out=(line,value,thread=1)=>({thread,event:'output',line,code:'print('+value+')'});
   const rows=[{event:'start',line:-1,code:'-- start'}];
   for(let i=0;i<4;i++){
     rows.push(out(2,1),{event:'step',thread:1,line:3,code:'-- step'},out(3,2));
   }
   rows.push({event:'blocked',line:3,thread:1,code:'-- blocked'},out(2,1),out(3,2),
     out(2,1,2),out(3,2,2),out(2,1),out(3,2,2),out(2,1),out(3,2,2),
     out(2,8),out(2,9),{...out(2,9),stack_id:2,frames:[{line:2}]},
     {event:'return',line:-1,code:'return'});
   await p.click('#logger-tab');
   await loadTrace(rows);
   const groups=p.locator('#event-list [data-kind=repeat]');
   assert.equal(await groups.count(),1);
   assert((await groups.innerText()).includes('× 4'));
   await p.fill('#event-query',':3');
   assert.equal(await groups.count(),1);
   await groups.click();
   await p.fill('[aria-label=Occurrence]','3');
   await p.getByText('Show occurrence',{exact:true}).click();
   const code=p.locator('#trace-code');
   const block='print(1)\nprint(2)';
   const selected=()=>code.evaluate(t=>[t.selectionStart,t.value.slice(t.selectionStart,t.selectionEnd)]);
   assert.deepEqual(await selected(),[('-- start\n'+(block+'\n').repeat(2)).length,block]);
   assert.equal(await code.inputValue(),rows.filter(r=>r.event!=='step').map(r=>r.code).join('\n'));
   await p.selectOption('#event-type','compact');
   await groups.click();
   await p.getByText('Show all',{exact:true}).click();
   assert.deepEqual(await selected(),[9,Array(4).fill(block).join('\n')]);
   await loadTrace(Array.from({length:20000},()=>out(2,1)));
   assert.equal(await groups.count(),1);
   await groups.click();
   assert.equal(await p.getAttribute('[aria-label=Occurrence]','max'),'20000');
   await p.fill('[aria-label=Occurrence]','20000');
   await p.press('[aria-label=Occurrence]','Enter');
   assert.deepEqual(await selected(),[19999*9,'print(1)']);
 }else if(scenario==='external'){
   const rows=[
     {event:'start',code:'-- start'},
     {event:'table_new',code:'local data = {}'},
     {event:'table_write',inputs:[2],code:'data.Key = "value"'},
     {event:'call',code:'bus:Fire()'},
     {event:'call',external:true,inputs:[3],code:'local response = game:Read(data)'},
     {event:'output',code:'print("unrelated")'},
     {event:'read',inputs:[5],code:'local body = response.Body'},
     {event:'blocked',inputs:[7],code:'-- blocked: loadstring(body)'},
     {event:'blocked',inputs:[9,10,1234,6],operation:'loadstring',source_bytes:55000,preview_bytes:40,
      preview:'<b id="guest-tag">text</b>\nhello\u202e',code:'-- malformed links'},
     {event:'return',code:'return false'}
   ].map((r,i)=>({seq:i+1,line:1,...r}));
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',{name:'trace.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(rows.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForSelector('#trace-code',{state:'visible'});
   assert((await p.innerText('#event-status')).includes('2 blocked'));
   await p.selectOption('#event-type','external');
   assert.equal(await p.locator('#event-list button').count(),3);
   await p.locator('#event-list [data-kind=blocked]').first().click();
   await p.getByText('Show inputs',{exact:true}).click();
   const code=p.locator('#trace-code');
   assert.equal(await code.inputValue(),[1,2,4,6,7].map(i=>rows[i].code).join('\n'));
   await p.selectOption('#event-type','external');
   await p.locator('#event-list [data-kind=blocked]').last().click();
   await p.getByRole('button',{name:/^Preview ·/}).click();
   assert((await p.innerText('#blocked-size')).includes('First 40 of'));
   assert.equal(await p.locator('#blocked-content').inputValue(),'<b id="guest-tag">text</b>\nhello\\u202e');
   assert.equal(await p.locator('#guest-tag').count(),0);
   await p.keyboard.press('Escape');
   await p.waitForFunction(()=>document.querySelector('#blocked-content').value==='');
   await p.getByText('Show inputs',{exact:true}).click();
   assert.equal(await code.inputValue(),'-- malformed links');
   assert.equal(await p.innerText('#event-type option:checked'),'Inputs · partial');
   await p.selectOption('#event-type','external');
   await p.click('#event-list [data-kind=call]');
   await p.getByText('Show call',{exact:true}).click();
   assert.equal(await code.evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),rows[4].code);
   assert((await code.inputValue()).includes('unrelated'));
 }else if(scenario==='tasks'){
   const rows=[
     {event:'start',line:-1,code:'-- example'},
     {event:'task_schedule',thread:1,task_thread:2,virtual_time:0,line:1,code:'task.defer(callback1)'},
     {event:'callback_yield',waiting:true,thread:1,callback_thread:3,line:1,code:'-- waiting'},
     {event:'output',thread:2,line:1,code:'print(42)'},
     {event:'task_error',thread:2,task_thread:2,virtual_time:0.25,line:1,code:'-- failed'}
   ];
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',{name:'trace.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(rows.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForSelector('#trace-code',{state:'visible'});
   await p.selectOption('#event-type','tasks');
   assert.equal(await p.locator('#event-list button').count(),2);
   assert((await p.innerText('#event-list')).includes('#2 · 0.25s'));
   await p.selectOption('#event-type','issues');
   assert.equal(await p.locator('#event-list button').count(),1);
   await p.selectOption('#event-type','activity');
   await p.fill('#event-query','#2');
   assert.equal(await p.locator('#event-list button').count(),3);
 }else if(scenario==='invocations'){
   const rows=[
     {event:'start',line:-1,code:'-- example'},
     {event:'callback',callback_id:1,line:2,code:'-- registered definition'},
     {event:'call',action:'Once',callback_id:1,connection:22,line:2,code:'local handle = event:Once(callback1)'},
     {event:'callback_begin',connection:22,fire:1,once:true,callback_thread:3,line:3,code:'-- callback1 begin'},
     {event:'output',thread:3,line:2,code:'print(42)'},
     {event:'callback_error',connection:22,fire:1,callback_thread:3,line:2,code:'-- failure'},
     {event:'return',line:-1,code:'-- finished'}
   ];
   await p.click('#logger-tab');
   await p.setInputFiles('#event-file',{name:'trace.jsonl',mimeType:'text/plain',
     buffer:Buffer.from(rows.map(r=>JSON.stringify(r)).join('\n'))});
   await p.waitForSelector('#trace-code',{state:'visible'});
   await p.selectOption('#event-type','connections');
   assert((await p.innerText('#event-list')).includes('consumed'));
   assert((await p.innerText('#event-list')).includes('1 observed'));
   await p.click('#event-list button');
   assert((await p.innerText('[aria-label="Callback invocation"]')).includes('error'));
   await p.getByText('Show invocation',{exact:true}).click();
   assert.equal(await p.locator('#trace-code').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),'-- callback1 begin\nprint(42)\n-- failure');
   await p.selectOption('#event-type','issues');
   assert.equal(await p.locator('#event-list button').count(),1);
   await p.selectOption('#event-type','callbacks');
   assert.equal(await p.locator('#event-list button').count(),3);
 }else if(scenario==='events'){
 const rows=[
   {event:'callback',line:1,callback_id:1,code:'callback1'},
   {event:'call',action:'Connect',line:2,callback_id:1,connection:7,code:'connection created'},
   {event:'call',action:'Disconnect',line:3,connection:7,code:'closed'},
   {event:'step',thread:1,depth:2,proto:2,pc:0,definition:1,caller:1,call_pc:3,call_line:2,line:1,code:'entry'},
   {event:'step',thread:2,depth:1,proto:2,pc:0,target:5,fallthrough:1,line:1,code:'branch'},
   {event:'step',thread:2,depth:1,proto:2,pc:5,line:3,code:'jump'},
   {event:'step',thread:2,depth:1,proto:2,pc:0,target:5,fallthrough:1,line:1,code:'branch'},
   {event:'step',thread:2,depth:1,proto:2,pc:1,line:2,code:'pass'},
   {event:'step',thread:1,depth:1,proto:1,pc:4,target:10,fallthrough:5,line:2,code:'unconfirmed'}
 ];
 await p.click('#logger-tab');
 await p.setInputFiles('#event-file',{name:'test.jsonl',mimeType:'text/plain',
   buffer:Buffer.from(rows.map(row=>JSON.stringify(row)).join('\n'))});
 await p.waitForFunction(()=>document.querySelector('#event-status').textContent.includes('9 events'));
 await p.selectOption('#event-type','connections');
 assert.equal(await p.locator('#event-list button').count(),1);
 assert((await p.innerText('#event-list')).includes('disconnected'));
 await p.click('#event-list button');
 await p.getByText('Definition L1',{exact:true}).click();
 assert((await p.innerText('#event-source .at-line')).includes('local f'));
 await p.getByText('Closed L3',{exact:true}).click();
 assert((await p.innerText('#event-source .at-line')).includes('Disconnect'));
 await p.selectOption('#event-type','calls');
 assert.equal(await p.locator('#event-list button').count(),1);
 await p.click('#event-list button');
 await p.getByText('Caller L2',{exact:true}).click();
 assert((await p.innerText('#event-source .at-line')).includes('Connect'));
 await p.selectOption('#event-type','both');
 await p.click('#event-list button');
 await p.getByText('Jump L3',{exact:true}).click();
 assert((await p.innerText('#event-source .at-line')).includes('Disconnect'));
 await p.getByText('Fallthrough L2',{exact:true}).click();
 assert((await p.innerText('#event-source .at-line')).includes('Connect'));
 await p.selectOption('#event-type','unconfirmed');
 assert.equal(await p.locator('#event-list button').count(),1);
 }else{
 await p.click('button[data-view=plugins]'); await p.click('#plugin-run');
 await p.waitForFunction(()=>document.querySelector('#plugin-status').textContent==='complete');
  if(scenario==='upstream'){
    const result='#plugin-output', paths='[aria-label="Incoming path"]';
    await p.selectOption('#plugin-views select','Field calls');
    assert.equal(await p.locator(paths+' option').count(),4);
    await p.getByRole('button',{name:'Related lines'}).click();
    for(let i=0;i<4;i++){
      await p.selectOption(paths,''+i);
      const text=await p.inputValue(result);
      assert(text.includes('Candidate path') && text.includes('D1.7'));
      assert(text.includes('alpha')!==text.includes('beta'));
      assert(text.includes('alpha')===text.includes('env.left'));
    }
    await p.getByRole('button',{name:'Path to first block'}).click();
    assert((await p.inputValue(result)).includes('D1.1'));
  }else if(scenario==='join'){
    const result='#plugin-output', paths='[aria-label="Incoming path"]';
    await p.selectOption('#plugin-views select','Field calls');
    assert.equal(await p.locator(paths+' option').count(),2);
    await p.getByRole('button',{name:'Related lines'}).click();
    assert((await p.inputValue(result)).includes('one'));
    assert(!(await p.inputValue(result)).includes('two'));
    await p.selectOption(paths,'1');
    assert((await p.inputValue(result)).includes('two'));
    assert(!(await p.inputValue(result)).includes('one'));
    assert(await p.isDisabled('#plugin-use-patch'));
    await p.getByRole('button',{name:'Path to predecessor'}).click();
    assert((await p.inputValue(result)).includes('env.right'));
    assert(!(await p.inputValue(result)).includes('env.left'));
  }else if(scenario==='fields'){
    const select='#plugin-views select', result='#plugin-output';
    const selected=()=>p.locator(result).evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd));
    await p.selectOption(select,'Field calls');
    assert((await selected()).includes('env.sample'));
    assert(await p.isDisabled('#plugin-use-patch'));
    await p.fill('[aria-label="Find in output"]','nextField');
    await p.press('[aria-label="Find in output"]','Enter');
    assert.equal(await p.inputValue('[aria-label="Field call"]'),'1');
    await p.getByRole('button',{name:'Related lines'}).click();
    assert((await p.inputValue(result)).includes('nextField'));
    assert(!(await p.inputValue(result)).includes('sample'));
    assert((await p.inputValue(result)).includes('Table write'));
    assert((await p.inputValue(result)).includes('Possible write'));
    assert.equal(await p.locator('[aria-label="Related block"] option').count(),2);
    await p.getByRole('button',{name:'All calls'}).click();
    assert((await selected()).includes('nextField'));
    await p.getByRole('button',{name:/^Call L/}).click();
    assert.equal(await selected(),'f(t)');
    await p.selectOption(select,'Field calls');
    await p.selectOption('[aria-label="Field call"]','0');
    await p.getByRole('button',{name:/^Read L/}).first().click();
    assert((await selected()).includes('sample'));
    await p.selectOption(select,'Field calls');
    await p.getByText('Open block',{exact:true}).click();
    await p.getByRole('button',{name:'Field calls',exact:true}).click();
    await p.getByRole('button',{name:'Path from entry',exact:true}).click();
    assert((await p.inputValue(result)).includes('D1.1'));
  }else if(scenario==='exits'){
    await p.getByText('Go to entry',{exact:true}).click();
    await p.getByText('Exit loop',{exact:true}).click();
    assert((await p.locator('#plugin-output').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd))).startsWith('finish()'));
    await p.selectOption('#plugin-views select','Conditional exits');
    const text=await p.inputValue('#plugin-output');
    assert(text.includes('nil or false') && text.includes('flag'));
    assert(text.includes('D1.1') && text.includes('D1.3'));
    assert(text.indexOf('notify()')>=0 && text.indexOf('notify()')<text.indexOf('finish()'));
    assert(await p.isDisabled('#plugin-use-patch'));
    await p.getByText('After loop',{exact:true}).click();
    assert((await p.locator('#plugin-output').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd))).startsWith('finish()'));
    await p.getByText('Open block',{exact:true}).click();
    assert(!(await p.inputValue('#plugin-output')).includes('finish()'));
  }else if(scenario==='methods'){
    const view='#plugin-views select', body='[aria-label="Method body"]';
    const links=p.locator('#plugin-relations');
    assert.equal(await p.inputValue(view),'Method map');
    assert(await p.isDisabled('#plugin-use-patch'));
    await p.selectOption(view,'Method body');
    assert((await p.inputValue('#plugin-output')).includes('math.floor'));
    await p.selectOption(body,'fallback');
    assert((await p.inputValue('#plugin-output')).includes('empty'));
    await links.getByText('init',{exact:true}).click();
    assert.equal(await p.inputValue(body),'init');
    await links.getByText('‹ Back',{exact:true}).click();
    assert.equal(await p.inputValue(body),'fallback');
    await p.selectOption(view,'State detail');
    assert((await p.inputValue('#plugin-output')).includes('score=2'));
    await links.locator('button').last().click();
    assert((await p.inputValue('#plugin-output')).includes('self:format'));
  }else if(scenario==='patch'){
    await p.getByText('Open graph',{exact:true}).click();
    const graph=p.frameLocator('#static-preview iframe');
    await graph.locator('#graph-view').waitFor({state:'visible'});
    await graph.locator('.graph-node').first().waitFor({state:'visible'});
    assert(!(await graph.locator('.tab[data-view=debug]').isVisible()));
    await graph.locator('.tab[data-view=source]').click();
    await graph.locator('#source-view').waitFor({state:'visible'});
    await p.click('#static-preview button');
    const result=await p.inputValue('#plugin-output');
    assert(result.includes('3'));
    await p.click('#plugin-use-patch');
    assert.equal(await p.inputValue('#patch-draft'),result);
    assert.equal(await p.evaluate(()=>localStorage.getItem(patchState.storageKey)),result);
    await p.fill('#patch-draft','print(55)');
    await p.click('button[data-view=plugins]');
    p.once('dialog',dialog=>dialog.dismiss());
    await p.click('#plugin-use-patch');
    assert.equal(await p.inputValue('#patch-draft'),'print(55)');
    p.once('dialog',dialog=>dialog.accept());
    await p.click('#plugin-use-patch');
    assert.equal(await p.inputValue('#patch-draft'),result);
    await p.click('button[data-view=plugins]');
    await p.selectOption('#plugin-views select','Passes');
    await p.click('button[data-view=patch]');
    await p.click('button[data-view=plugins]');
    await p.waitForTimeout(300);
    assert.equal(await p.inputValue('#plugin-views select'),'Passes');
    assert(await p.isDisabled('#plugin-use-patch'));
  }
  if(scenario==='guards'){
    await p.selectOption('#plugin-views select','Guard detail');
    assert(await p.isDisabled('#plugin-use-patch'));
    await p.selectOption('[aria-label="Integer guard"]',"2");
    assert((await p.inputValue('#plugin-output')).includes('b()'));
    await p.getByText('Open F1',{exact:true}).click();
    assert.equal(await p.inputValue('#plugin-views select'),'Fragment');
    assert.equal(await p.evaluate(()=>{let t=document.querySelector('#plugin-output');return t.value.slice(t.selectionStart,t.selectionEnd)}),'b()');
    await p.click('#plugin-relations button:last-child');
    assert.equal(await p.inputValue('#plugin-views select'),'Original');
    assert(await p.isDisabled('#plugin-use-patch'));
  }
  if(scenario==='dispatch'){
    await p.selectOption('#plugin-views select','Flow summary');
    assert((await p.inputValue('#plugin-output')).includes('C1'));
    assert(await p.isDisabled('#plugin-use-patch'));
    await p.check('#pending-only');
    const visible=p.locator('#plugin-index button:visible');
    assert.equal(await visible.count(),1);
    await visible.first().click();
    const value=p.locator('[aria-label="Hypothetical state"]');
    await value.fill("nil");
    assert(await p.getByText('Exit loop',{exact:true}).isDisabled());
    await value.fill("1.5");
    assert(await p.getByText('Invalid state',{exact:true}).isDisabled());
    await value.fill("1");
    await p.getByText("Preview → D1.2",{exact:true}).click();
    assert.equal(await p.inputValue('[aria-label="Dispatch block"]'),'D1.2');
    assert((await p.innerText('#plugin-relations')).includes('Cycle C1'));
    await p.getByText('‹ Back',{exact:true}).click();
    assert.equal(await p.inputValue('[aria-label="Dispatch block"]'),'D1.3');
  }
  if(scenario==='entry'){
    await p.getByText('Go to entry',{exact:true}).click();
    assert.equal(await p.inputValue('[aria-label="Dispatch block"]'),'D1.2');
    const visible=p.locator('#plugin-index > div:last-child button:visible');
    await p.selectOption('[aria-label="Block scope"]','entry');
    assert.equal(await visible.count(),1);
    await p.selectOption('[aria-label="Block scope"]','possible');
    assert.equal(await visible.count(),2);
    await p.getByText("Closure → D1.1",{exact:true}).click();
    assert.equal(await p.inputValue('[aria-label="Dispatch block"]'),'D1.1');
    await p.locator('#plugin-relations').getByText('Path from entry',{exact:true}).click();
    assert((await p.inputValue('#plugin-output')).includes('invocation not established'));
    assert.equal(await p.locator('[aria-label="Path step"] option').count(),2);
    assert(await p.isDisabled('#plugin-use-patch'));
    await p.getByText("Open block",{exact:true}).click();
    await p.getByText("Created in D1.2",{exact:true}).click();
    assert.equal(await p.inputValue('[aria-label="Dispatch block"]'),'D1.2');
    await p.check('#pending-only');
    assert.equal(await visible.count(),0);
    await p.selectOption('[aria-label="Block scope"]','all');
    assert.equal(await visible.count(),1);
    await visible.first().click();
    const state=p.locator('[aria-label="Hypothetical state"]');
    await state.fill('nil');
    await p.getByText('Exit loop',{exact:true}).click();
    assert((await p.inputValue('#plugin-output')).includes('return v'));
    assert(await p.isDisabled('#plugin-use-patch'));
    await state.fill('2');
    assert(!(await p.inputValue('#plugin-output')).includes('return v'));
    await p.getByText('In result',{exact:true}).click();
    assert((await p.evaluate(()=>{const t=document.querySelector('#plugin-output');return t.value.slice(t.selectionStart,t.selectionEnd)})).includes('env.key'));
  }
 }
 await p.setViewportSize({width:900,height:600});
 assert((await p.evaluate(()=>document.documentElement.scrollWidth))<=900);
 assert.deepEqual(errors,[]);
 console.log(scenario+' OK');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
