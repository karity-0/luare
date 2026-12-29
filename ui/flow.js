const symbolMap = __SYMBOL_MAP__;
const graphData = __CFG_JSON__;
const xrefData = __XREF_JSON__;
const traceData = __TRACE_JSON__;
const statementInfo = __STATEMENT_INFO_JSON__;
const originalStatementText = Object.fromEntries(statementInfo.map(item=>[item.sid,item.text]));
const statementText = {...originalStatementText};
for (const item of statementInfo) {
  item.html=document.getElementById('stmt-'+item.sid)?.querySelector('code')?.innerHTML || '';
}
function hydrateGraph(data) {
  for (const node of data.nodes) node.text=node.statements.map(sid=>originalStatementText[sid]).join('\n');
}
hydrateGraph(graphData);
const originalSource = __SOURCE_TEXT_JSON__;
const sourceName = __SOURCE_NAME_JSON__;
const sourceDigest = __SOURCE_DIGEST_JSON__;
const analysisSource = __ANALYSIS_CONTEXT__;
for(const s of analysisSource.statements)s.text=originalStatementText[s.id];
const liveDebug = __LIVE_DEBUG__;
const appMode = __APP_MODE__;
const embeddedProject = __PROJECT_JSON__;
if (embeddedProject) {
  embeddedProject.analysis.xrefs=xrefData;
  hydrateGraph(embeddedProject.analysis.cfg);
}
const historyStack = [];
let activeView = 'source';
const scrollByView = {source:0, flow:0};

// Large workspaces keep just one set of source nodes. Preserve their IDs,
 // event listeners, patch preview and scroll history while changing order.
let originalRows=null, orderedRows=null;
function orderFlow(entering) {
  const source=document.getElementById('source-view'), flow=document.getElementById('flow-view');
  if(!originalRows){
    originalRows=Array.from(source.childNodes);
    orderedRows=originalRows.filter(r=>r.dataset?.statement).sort((a,b)=>
      Number(a.dataset.statement)-Number(b.dataset.statement));
  }
  const fragment=document.createDocumentFragment();
  for(const node of entering?orderedRows:originalRows) fragment.appendChild(node);
  (entering?flow:source).replaceChildren(fragment);
}
const loggerRuntime=document.getElementById('logger-runtime');
loggerRuntime.value=appMode?'isolated-luau':'luau';
loggerRuntime.hidden=!appMode;
loggerRuntime.onchange=()=>switchView('logger');
function switchView(name) {
  if (name==='logger' && loggerRuntime.value!=='lua53') name='luau';
  if (name==='logger' || name==='luau') {
    if (loggerRuntime.disabled && (name==='luau') !== (loggerRuntime.value!=='lua53')) return;
    if(name==='logger')loggerRuntime.value='lua53';
    else if(loggerRuntime.value==='lua53')loggerRuntime.value='isolated-luau';
    loggerRuntime.dispatchEvent(new Event('runtimechange'));
    const bar=document.getElementById(name==='luau'?'event-actions':'logger-tools');
    if (loggerRuntime.parentNode!==bar) bar.prepend(loggerRuntime);
  }
  if (name === activeView) return;
  if (activeView === 'source' || activeView === 'flow') scrollByView[activeView] = window.scrollY;
  if (__SHARED_FLOW__ && (activeView==='flow' || name==='flow')) orderFlow(name==='flow');
  activeView = name;
  document.body.dataset.view = name;
  document.querySelectorAll('.tab').forEach(button => button.setAttribute('aria-selected', String(button.dataset.view === (name==='luau'?'logger':name))));
  document.querySelectorAll('.view').forEach(view => view.classList.toggle('active', view.id === name + '-view'));
  document.body.classList.toggle('graph-mode', name === 'graph');
  document.body.classList.toggle('debug-mode', name === 'debug');
  document.body.classList.toggle('analysis-mode', name === 'analysis');
  document.body.classList.toggle('patch-mode', name === 'patch');
  document.body.classList.toggle('logger-mode', name === 'logger' || name === 'luau');
  document.body.classList.toggle('plugins-mode', name === 'plugins');
  if (name === 'graph') { initGraph(); if (graph.traceDirty) { rebuildGraph(); graph.traceDirty=false; } }
  else if (name === 'debug') initTrace();
  else if (name === 'analysis') initAnalysis();
  else if (name === 'patch') initPatch();
  else if (name === 'logger') initLogger();
  else if (name === 'plugins') initPlugins();
  else requestAnimationFrame(() => window.scrollTo({top:scrollByView[name] || 0}));
}
document.querySelectorAll('.tab').forEach(button => button.addEventListener('click', () => switchView(button.dataset.view)));
async function openTargetFile() {
  if (!appMode || !window.pywebview?.api?.open_file) return;
  await window.pywebview.api.open_file();
}
if (appMode) {
  document.getElementById('logger-tab').hidden=false;
  document.getElementById('plugins-tab').hidden=false;
  document.getElementById('live-restart').textContent='Start / Restart F2';
  document.addEventListener('keydown',event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==='o') { event.preventDefault(); openTargetFile(); }
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==='s' && activeView!=='patch') { event.preventDefault(); window.pywebview?.api?.save_project(!!event.shiftKey); }
  });
}

const loggerState={initialized:false,polling:false,autoPoll:false};
async function loggerRequest(path,body={}) {
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const text=await response.text(); let result={};
  if (text) { try { result=JSON.parse(text); } catch(error) { throw new Error(`logger server returned invalid JSON (${response.status})`); } }
  if (!response.ok) throw new Error(result.error || 'logger request failed');
}
function renderLogger(state) {
  loggerState.run=state.run;
  loggerState.autoPoll=!!state.running || state.devirtualization_status==='running';
  document.getElementById('logger-status').textContent=state.error || state.devirtualization_error || (state.devirtualization_status ? `${state.status} / devirtualizer ${state.devirtualization_status}` : state.status) || 'idle';
  const mode=document.getElementById('logger-mode');
  if(state.mode) mode.value=state.mode;
  loggerRuntime.disabled=mode.disabled=!!state.running || state.status==='approval' || state.status==='input';
  const output=document.getElementById('logger-reconstructed');
  output.value=state.reconstructed || '';
  if(typeof Overview!=='undefined')Overview.legacy(state,output);
  output.placeholder=state.current?.message || loggerHint(mode.value,state.status);
  document.getElementById('logger-sandbox').textContent=state.runtime || '';
  const side=document.getElementById('logger-side'); side.textContent='';
  if (state.current?.event==='approval_required') {
    const card=document.createElement('div'); card.className='logger-approval';
    const title=document.createElement('div'); title.textContent='Approval required · '+(state.current.capability || 'protected operation');
    const call=document.createElement('code'); call.textContent=state.current.pseudo_source || state.current.callee || '';
    const actions=document.createElement('div'); actions.className='logger-actions';
    for (const decision of ['deny','approve']) { const button=document.createElement('button'); button.textContent=decision==='approve'?'Allow once':'Deny'; button.addEventListener('click',()=>loggerDecision(decision,state.current.request_id,state.run)); actions.appendChild(button); }
    card.append(title,call,actions); side.appendChild(card);
  } else if (state.current?.event==='input_request') {
    const card=document.createElement('div'); card.className='logger-approval';
    const title=document.createElement('div'); title.textContent='Program input required · '+JSON.stringify(state.current.formats || []);
    const field=document.createElement('input'); field.className='logger-input'; field.type='text'; field.placeholder='Input for sandboxed program';
    const actions=document.createElement('div'); actions.className='logger-actions'; const send=document.createElement('button'); send.textContent='Send input';
    const submit=()=>loggerInput(field.value,state.run,state.inputs?.length||0); send.addEventListener('click',submit); field.addEventListener('keydown',event=>{ if(event.key==='Enter'){ event.preventDefault(); submit(); }});
    actions.appendChild(send); card.append(title,field,actions); side.appendChild(card); setTimeout(()=>field.focus(),0);
  }
  for (const [index,value] of (state.inputs || []).entries()) { const row=document.createElement('div'); row.className='logger-event'; row.textContent=`input #${index+1}: ${JSON.stringify(value)}`; side.appendChild(row); }
  for (const event of (state.events || []).slice(-300).reverse()) {
    const row=document.createElement('div'); row.className='logger-event'; const code=document.createElement('code');
    code.textContent=event.symbolic_source || event.behavior_source || (event.event==='decoded_chunk' ? `stage ${event.stage_id} via ${event.callee} (${event.source_size || 0} bytes)` : '') || event.pseudo_source || event.message || event.event; row.append('#'+(event.seq || '?')+' '+(event.behavior_kind || event.event)+' ',code); side.appendChild(row);
  }
  document.getElementById('logger-run').disabled=!!state.running || state.status==='approval' || state.status==='input';
  document.getElementById('logger-stop').disabled=!state.running && state.status!=='approval' && state.status!=='input';
}
async function pollLogger() {
  if (!appMode) return;
  if (loggerState.polling) { loggerState.refresh=true; return; }
  loggerState.polling=true;
  try { const response=await fetch('/api/logger/state',{cache:'no-store'}); renderLogger(await response.json()); }
  catch (error) { document.getElementById('logger-status').textContent=error.message; }
  finally { loggerState.polling=false;
    clearTimeout(loggerState.timer);
    if (loggerState.refresh) { loggerState.refresh=false; pollLogger(); }
    else if (loggerState.initialized && loggerState.autoPoll) loggerState.timer=setTimeout(pollLogger,350); }
}
function loggerHint(mode,status){
  const done=status==='complete';
  if(mode==='native') return done?'No visible activity or return values.':'Records global writes, print, guarded calls and returns.';
  if(mode==='behavior') return 'Missing globals become symbolic objects. This can change control flow.';
  if(mode==='decoded') return done?'No loaded source captured. Try Environment Logger.':'Only source passed to load or loadstring appears here.';
  return 'VM diagnostics record internal instructions. For environment activity select Environment Logger.';
}
function initLogger() { if (loggerState.initialized) return;
  document.getElementById('logger-mode').onchange=e=>{
    const output=document.getElementById('logger-reconstructed');
    output.value=''; output.placeholder=loggerHint(e.target.value,'idle');
    document.getElementById('logger-side').replaceChildren();
    document.getElementById('logger-sandbox').textContent='';
    document.getElementById('logger-status').textContent='Idle';
  };
 loggerState.initialized=true; document.getElementById('logger-run').addEventListener('click',runLogger); document.getElementById('logger-stop').addEventListener('click',stopLogger); pollLogger(); }
async function runLogger() {
  if (!confirm('Run the Lua 5.3 logger? This executes the opened snapshot without OS isolation. Only run trusted code.')) return;
  loggerRuntime.disabled=document.getElementById('logger-mode').disabled=document.getElementById('logger-run').disabled=true;
  loggerState.autoPoll=true;
  try { await loggerRequest('/api/logger/start',{digest:sourceDigest,mode:document.getElementById('logger-mode').value}); pollLogger(); } catch(error) {
    loggerState.autoPoll=false;
    loggerRuntime.disabled=document.getElementById('logger-mode').disabled=document.getElementById('logger-run').disabled=false;
    document.getElementById('logger-status').textContent=error.message;
  } }
async function stopLogger() { try { await loggerRequest('/api/logger/stop',{digest:sourceDigest,run:loggerState.run}); pollLogger(); } catch(error) { document.getElementById('logger-status').textContent=error.message; } }
async function loggerDecision(decision,requestId,run) { try { await loggerRequest('/api/logger/decision',{decision,request_id:requestId,run,digest:sourceDigest}); pollLogger(); } catch(error) { document.getElementById('logger-status').textContent=error.message; } }
async function loggerInput(value,run,index) { try { await loggerRequest('/api/logger/input',{value,run,index,digest:sourceDigest}); pollLogger(); } catch(error) { document.getElementById('logger-status').textContent=error.message; } }

const pluginsState={initialized:false,plugins:[],selected:null,polling:false};
function selectPlugin(plugin) {
  if (pluginsState.selected?.id===plugin.id) return;
  pluginsState.selected=plugin;
  document.querySelectorAll('.plugin-card').forEach(card=>card.classList.toggle('selected',card.dataset.pluginId===plugin.id));
  document.getElementById('plugin-heading').textContent=plugin.name+' '+(plugin.version || '');
  const controls=document.getElementById('plugin-controls'); controls.textContent='';
  for (const option of (plugin.options || [])) {
    const label=document.createElement('label'); label.className='plugin-option'; const input=document.createElement('input'); input.type='checkbox'; input.dataset.optionId=option.id; input.checked=!!option.default; label.append(input,option.label); controls.appendChild(label);
  }
  const run=document.createElement('button'); run.id='plugin-run'; run.textContent='Analyze'; run.addEventListener('click',runPlugin);
  const use=document.createElement('button'); use.id='plugin-use-patch'; use.disabled=true; use.textContent='Use as Patch'; use.addEventListener('click',usePluginResult);
  const copy=document.createElement('button'); copy.id='plugin-copy'; copy.textContent='Copy'; copy.addEventListener('click',()=>navigator.clipboard?.writeText(document.getElementById('plugin-output').value));
  const status=document.createElement('span'); status.id='plugin-status'; status.textContent='Ready'; controls.append(run,use,copy,status);
  showPluginOutput(pluginsState.latest || {status:'idle'});
}
function renderPlugins(state) {
  pluginsState.plugins=state.plugins || [];
  const list=document.getElementById('plugin-list');
  if (!list.children.length) {
    for (const plugin of pluginsState.plugins) { const card=document.createElement('button'); card.className='plugin-card'; card.dataset.pluginId=plugin.id; card.append(document.createTextNode(plugin.name)); const detail=document.createElement('small'); detail.textContent=plugin.description || plugin.id; card.appendChild(detail); card.addEventListener('click',()=>selectPlugin(plugin)); list.appendChild(card); }
    if (pluginsState.plugins.length) selectPlugin(pluginsState.plugins[0]); else list.textContent='No plugins found in plugins/.';
  }
  const job=state.job || {}; const status=document.getElementById('plugin-status');
  if (status) status.textContent=job.error || job.status || 'idle';
  const run=document.getElementById('plugin-run'); if (run) run.disabled=job.status==='running';
  pluginsState.latest=job;
  if (pluginsState.selected) showPluginOutput(job);
  if (job.status==='running') setTimeout(pollPlugins,500);
}
async function pollPlugins() {
  if (!appMode || pluginsState.polling) return; pluginsState.polling=true;
  try { const response=await fetch('/api/plugins/state',{cache:'no-store'}); const state=await response.json(); if (!response.ok) throw new Error(state.error || 'plugin state failed'); renderPlugins(state); }
  catch(error) { const status=document.getElementById('plugin-status'); if(status) status.textContent=error.message; }
  finally { pluginsState.polling=false; }
}
function initPlugins() { if (pluginsState.initialized) { pollPlugins(); return; } pluginsState.initialized=true; pollPlugins(); }
async function runPlugin() {
  if (!pluginsState.selected) return; const options={}; document.querySelectorAll('#plugin-controls input[data-option-id]').forEach(input=>options[input.dataset.optionId]=input.checked);
  const status=document.getElementById('plugin-status'); status.textContent='starting';
  document.getElementById('plugin-run').disabled=true;
  showPluginOutput({status:'running'});
  try { const response=await fetch('/api/plugins/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({plugin_id:pluginsState.selected.id,options})}); const result=await response.json(); if(!response.ok) throw new Error(result.error || 'plugin start failed'); pollPlugins(); }
  catch(error) { status.textContent=error.message; document.getElementById('plugin-run').disabled=false; }
}
function usePluginResult() {
  const output=document.getElementById('plugin-output').value;
  if(!output || document.getElementById('plugin-use-patch').disabled) return;
  initPatch();
  if(patchDraft.value!==patchOriginal.value && patchDraft.value!==output &&
     !confirm('Replace your current patch draft with the plugin result?')) return;
  patchDraft.value=output;
  persistPatch();
  switchView('patch');
}

function statementTarget(sid) {
  const prefix = activeView === 'flow' ? 'flow-stmt-' : 'stmt-';
  return document.getElementById(prefix + sid) || document.getElementById('stmt-' + sid);
}
function targetFor(href) {
  if (href.startsWith('#sym-')) { const sid=symbolMap[href.slice(5)]; return sid ? statementTarget(sid) : null; }
  if (href.startsWith('#stmt-')) return statementTarget(href.slice(6));
  if (href.startsWith('#nav-') && activeView === 'flow') return document.getElementById('flow-' + href.slice(1)) || document.querySelector(href);
  return document.querySelector(href);
}
document.addEventListener('click', event => {
  const anchor=event.target.closest('a.jump'); if (!anchor) return; event.preventDefault();
  let target=targetFor(anchor.getAttribute('href')); if (!target) return;
  historyStack.push({view:activeView,top:window.scrollY});
  if (!target.getClientRects().length) target=target.closest('.statement-unit') || target;
  target.scrollIntoView({behavior:'smooth',block:'center'}); target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'),900);
});
function goBack() {
  const previous=historyStack.pop(); if (!previous) return; switchView(previous.view);
  requestAnimationFrame(() => window.scrollTo({top:previous.top,behavior:'smooth'}));
}
document.addEventListener('keydown', event => {
  if ((event.key==='Backspace' && !/INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) || (event.altKey && event.key==='ArrowLeft')) { event.preventDefault(); goBack(); }
});

const project = embeddedProject || {version:1,source:document.title,source_hash:document.title,analysis:{xrefs:xrefData,cfg:graphData},user:{renames:{},symbol_comments:{},statement_comments:{},bookmarks:[],graph_layout:{}}};
project.user ||= {}; project.user.renames ||= {}; project.user.symbol_comments ||= {}; project.user.statement_comments ||= {}; project.user.bookmarks ||= []; project.user.graph_layout ||= {};
const projectStorageKey='luare-project:'+project.source_hash;
try { const stored=JSON.parse(localStorage.getItem(projectStorageKey)); if (stored?.user) project.user={...project.user,...stored.user}; } catch (_) {}
function saveProjectLocal() { try { localStorage.setItem(projectStorageKey,JSON.stringify(project)); } catch (_) {} }
function renamed(name) { return project.user.renames[name] || name; }
const analysis = {initialized:false,type:'symbols',selected:null};
const analysisList=document.getElementById('analysis-list'), analysisDetail=document.getElementById('analysis-detail'), analysisSearch=document.getElementById('analysis-search');
function initAnalysis() {
  if (analysis.initialized) return; analysis.initialized=true;
  analysisSearch.addEventListener('input',renderAnalysisList);
  document.querySelectorAll('.analysis-type').forEach(button => button.addEventListener('click',() => {
    analysis.type=button.dataset.analysisType; analysis.selected=null;
    document.querySelectorAll('.analysis-type').forEach(item => item.classList.toggle('active',item===button)); renderAnalysisList();
    analysisDetail.innerHTML='<div class="debug-empty">Select an item to inspect cross-references.</div>';
  }));
  document.getElementById('project-export').addEventListener('click',exportProject);
  document.getElementById('project-import-button').addEventListener('click',() => document.getElementById('project-import').click());
  document.getElementById('project-import').addEventListener('change',importProject);
  renderAnalysisList();
}
function analysisItems() { return analysis.type==='symbols' ? xrefData.symbols : xrefData.strings; }
function renderAnalysisList() {
  analysisList.textContent=''; const query=analysisSearch.value.trim().toLowerCase();
  analysisItems().filter(item => ((item.name ? renamed(item.name) : item.value)+' '+(item.name || '')).toLowerCase().includes(query)).slice(0,2000).forEach(item => {
    const row=document.createElement('div'); row.className='analysis-item'+(analysis.selected===item?' selected':'');
    const name=document.createElement('div'); name.className='analysis-name'; name.textContent=item.name ? renamed(item.name) : item.value;
    const meta=document.createElement('div'); meta.className='analysis-meta';
    meta.textContent=analysis.type==='symbols' ? `${item.kind} · ${item.definitions.length} defs · ${item.reads.length+item.writes.length+item.calls.length} refs` : `${item.references.length} references`;
    row.append(name,meta); row.addEventListener('click',() => { analysis.selected=item; renderAnalysisList(); renderAnalysisDetail(item); }); analysisList.appendChild(row);
  });
}
function jumpToSource(sid) {
  historyStack.push({view:activeView,top:window.scrollY}); switchView('source');
  requestAnimationFrame(() => { const target=document.getElementById('stmt-'+sid); target?.scrollIntoView({behavior:'smooth',block:'center'}); target?.closest('.statement-unit')?.classList.add('flash'); });
}
function appendXrefGroup(container,title,references) {
  if (!references?.length) return; const group=document.createElement('section'); group.className='xref-group';
  const heading=document.createElement('div'); heading.className='xref-title'; heading.textContent=title;
  const list=document.createElement('div'); list.className='xref-list';
  references.forEach(sid => { const button=document.createElement('button'); button.className='xref-link'+(project.user.bookmarks.includes(sid)?' bookmarked':''); button.title='Click to open Source · right-click to toggle bookmark'; button.textContent='@'+sid+'  '+(statementText[sid] || ''); button.addEventListener('click',() => jumpToSource(sid)); button.addEventListener('contextmenu',event => { event.preventDefault(); const index=project.user.bookmarks.indexOf(sid); if (index>=0) project.user.bookmarks.splice(index,1); else project.user.bookmarks.push(sid); saveProjectLocal(); button.classList.toggle('bookmarked',index<0); }); list.appendChild(button); });
  group.append(heading,list); container.appendChild(group);
}
function renderAnalysisDetail(item) {
  analysisDetail.textContent=''; const heading=document.createElement('h2'); heading.className='analysis-heading'; heading.textContent=item.name ? renamed(item.name) : item.value;
  const kind=document.createElement('div'); kind.className='analysis-kind'; kind.textContent=analysis.type==='symbols' ? item.kind : 'string literal'; analysisDetail.append(heading,kind);
  if (analysis.type==='symbols') {
    const editor=document.createElement('div'); editor.className='project-editor';
    const renameLabel=document.createElement('label'); renameLabel.textContent='Display name'; const renameInput=document.createElement('input'); renameInput.value=project.user.renames[item.name] || '';
    const commentLabel=document.createElement('label'); commentLabel.textContent='Comment'; const commentInput=document.createElement('textarea'); commentInput.rows=3; commentInput.value=project.user.symbol_comments[item.name] || '';
    const save=document.createElement('button'); save.textContent='Save annotation'; save.addEventListener('click',() => { if (renameInput.value.trim()) project.user.renames[item.name]=renameInput.value.trim(); else delete project.user.renames[item.name]; if (commentInput.value.trim()) project.user.symbol_comments[item.name]=commentInput.value; else delete project.user.symbol_comments[item.name]; saveProjectLocal(); renderAnalysisList(); renderAnalysisDetail(item); });
    editor.append(renameLabel,renameInput,commentLabel,commentInput,save); analysisDetail.appendChild(editor);
    appendXrefGroup(analysisDetail,'Definitions',item.definitions); appendXrefGroup(analysisDetail,'Writes',item.writes);
    appendXrefGroup(analysisDetail,'Reads',item.reads); appendXrefGroup(analysisDetail,'Calls',item.calls);
  } else appendXrefGroup(analysisDetail,'References',item.references);
}
function exportProject() {
  const blob=new Blob([JSON.stringify(project,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url; link.download=document.title.replace(/\.[^.]+$/,'')+'.luare.json'; link.click(); setTimeout(() => URL.revokeObjectURL(url),1000);
}
async function importProject(event) {
  const file=event.target.files?.[0]; if (!file) return;
  try { const imported=JSON.parse(await file.text()); if (!imported.user) throw new Error('missing user project data'); project.user={...project.user,...imported.user}; saveProjectLocal(); renderAnalysisList(); if (analysis.selected) renderAnalysisDetail(analysis.selected); }
  catch (error) { alert('Invalid luaRE project: '+error.message); }
  event.target.value='';
}

const patchState = {initialized:false,storageKey:'luare-patch:'+sourceDigest};
const patchOriginal=document.getElementById('patch-original'), patchDraft=document.getElementById('patch-draft'), patchStatus=document.getElementById('patch-status');
function patchFilename() {
  const stem=sourceName.replace(/\.luau?$/i,'');
  return /\.luau$/i.test(sourceName)?stem+'.patched.luau':stem+'.patched.lua';
}
function updatePatchStatus(message) {
  if (typeof message!=='string' && patchState.unsaved) { patchStatus.textContent='Browser storage unavailable · download to keep edits'; return; }
  if (message) { patchStatus.textContent=message; return; }
  const original=originalSource.split(/\r?\n/), draft=patchDraft.value.split(/\r?\n/), count=Math.max(original.length,draft.length);
  let changed=0; for (let index=0; index<count; index++) if (original[index]!==draft[index]) changed++;
  patchStatus.textContent=changed ? `${changed} changed line${changed===1?'':'s'} · draft saved locally` : 'Unmodified';
}
function applyPatchPreview() {
  const originalLines=originalSource.split(/\r?\n/), patchedLines=patchDraft.value.split(/\r?\n/), compatible=originalLines.length===patchedLines.length;
  const counts=new Map(); statementInfo.forEach(item => counts.set(item.line,(counts.get(item.line)||0)+1));
  let ambiguous=0;
  statementInfo.forEach(item => {
    const canMap=compatible && counts.get(item.line)===1, text=canMap && originalLines[item.line-1]!==patchedLines[item.line-1] ? (patchedLines[item.line-1] ?? '').trim() : originalStatementText[item.sid];
    if (!canMap && originalLines[item.line-1]!==patchedLines[item.line-1]) ambiguous++;
    if (statementText[item.sid]===text) return;
    statementText[item.sid]=text;
    for (const prefix of ['stmt-','flow-stmt-']) { const row=document.getElementById(prefix+item.sid),code=row?.querySelector('code'); if (code) { if (text===originalStatementText[item.sid]) code.innerHTML=item.html; else code.textContent=text; } }
    const debugCode=debugSource.querySelector(`.debug-source-row[data-sid="${item.sid}"] .debug-code`); if (debugCode) { if (text===originalStatementText[item.sid]) debugCode.innerHTML=item.html; else debugCode.textContent=text; }
  });
  graphData.nodes.forEach(node => { if (node.statements) node.text=node.statements.map(sid => statementText[sid] || '').join('\n'); });
  if (graph.initialized) graph.traceDirty=true;
  if (trace.initialized) renderTraceList();
  const modified=patchDraft.value!==patchOriginal.value, note=document.getElementById('patch-note');
  note.textContent=!modified?'Browser-only draft · current debug process is unchanged':!compatible?'Preview unavailable after adding/removing lines · download and re-analyze':ambiguous?'Some multi-statement lines remain original · CFG/XREF still use original analysis':'Source/Flow/Graph preview updated · CFG/XREF still use original analysis';
}
function persistPatch() { patchState.unsaved=false; try { if (patchDraft.value===patchOriginal.value) localStorage.removeItem(patchState.storageKey); else localStorage.setItem(patchState.storageKey,patchDraft.value); } catch (_) { patchState.unsaved=true; } applyPatchPreview(); updatePatchStatus(); }
function initPatch() {
  if (patchState.initialized) return; patchState.initialized=true; patchOriginal.value=originalSource;
  try { patchDraft.value=localStorage.getItem(patchState.storageKey) ?? originalSource; } catch (_) { patchDraft.value=originalSource; }
  patchDraft.addEventListener('input',persistPatch);
  patchDraft.addEventListener('keydown',event => {
    if (event.key==='Tab') { event.preventDefault(); const start=patchDraft.selectionStart,end=patchDraft.selectionEnd; patchDraft.setRangeText('  ',start,end,'end'); persistPatch(); }
    else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase()==='s') { event.preventDefault(); downloadPatch(); }
  });
  const sync=(source,target) => { target.scrollTop=source.scrollTop; target.scrollLeft=source.scrollLeft; };
  patchOriginal.addEventListener('scroll',() => sync(patchOriginal,patchDraft)); patchDraft.addEventListener('scroll',() => sync(patchDraft,patchOriginal));
  document.getElementById('patch-save').addEventListener('click',downloadPatch);
  document.getElementById('patch-reset').addEventListener('click',() => { if (patchDraft.value!==patchOriginal.value && !confirm('Discard the browser patch draft?')) return; patchDraft.value=originalSource; persistPatch(); });
  document.getElementById('patch-copy').addEventListener('click',async () => { try { await navigator.clipboard.writeText(patchDraft.value); updatePatchStatus('Copied patched source'); setTimeout(updatePatchStatus,1200); } catch (_) { updatePatchStatus('Clipboard permission denied'); } });
  if (patchDraft.value!==patchOriginal.value) applyPatchPreview();
  updatePatchStatus();
}
function downloadPatch() {
  const blob=new Blob([patchDraft.value],{type:'text/x-lua;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url; link.download=patchFilename(); link.click(); setTimeout(() => URL.revokeObjectURL(url),1000); updatePatchStatus('Downloaded '+patchFilename()); setTimeout(updatePatchStatus,1400);
}

const traceSession = traceData || {events:[],console:[],stderr:[],exit_code:null};
const trace = {initialized:false,index:0,events:traceSession.events || [],lastLiveCount:0,polling:false,cursorLine:null,breakpoints:new Set(),liveSnapshot:null,liveEditable:false,waitingInput:false,approvalPending:null,exited:false};
const traceEvents=document.getElementById('trace-events'), debugInspector=document.getElementById('debug-inspector'), debugSource=document.getElementById('debug-source');
function eventSid(event) { return event?.sid || event?.statements?.[0] || null; }
function sourceRowsAtLine(line) { return [...debugSource.querySelectorAll(`.debug-source-row[data-line="${line}"]`)]; }
function selectDebugSource(row) {
  debugSource.querySelectorAll('.cursor').forEach(element => element.classList.remove('cursor'));
  row.classList.add('cursor'); trace.cursorLine=Number(row.dataset.line);
  document.getElementById('live-break-line').value=trace.cursorLine;
}
function renderDebugSource() {
  debugSource.textContent='';
  if (!statementInfo.length) { const empty=document.createElement('div'); empty.className='debug-empty'; empty.textContent='No source statements.'; debugSource.appendChild(empty); return; }
  statementInfo.forEach(item => {
    const row=document.createElement('div'); row.className='debug-source-row'; row.dataset.sid=item.sid; row.dataset.line=item.line;
    const breakpoint=document.createElement('button'); breakpoint.className='debug-breakpoint'; breakpoint.title=liveDebug?'Toggle breakpoint (F9)':'Breakpoints require a live debug session'; breakpoint.disabled=!liveDebug;
    const line=document.createElement('span'); line.className='debug-line'; line.textContent=item.line;
    const code=document.createElement('code'); code.className='debug-code'; if (statementText[item.sid]===originalStatementText[item.sid]) code.innerHTML=item.html; else code.textContent=statementText[item.sid];
    row.append(breakpoint,line,code);
    row.addEventListener('click',() => selectDebugSource(row));
    row.addEventListener('dblclick',event => { if (liveDebug && !event.target.closest('.debug-breakpoint')) toggleBreakpoint(item.line); });
    breakpoint.addEventListener('click',event => { event.stopPropagation(); selectDebugSource(row); toggleBreakpoint(item.line); });
    debugSource.appendChild(row);
  });
}
function snapshotText(snapshot) {
  if (!snapshot) return 'nil';
  if (snapshot.type==='string') return JSON.stringify(snapshot.value)+(snapshot.clipped?' …':'');
  if (snapshot.type==='number' || snapshot.type==='boolean' || snapshot.type==='nil') return String(snapshot.value ?? 'nil');
  if (snapshot.type==='function') return `function ${snapshot.name || '<anonymous>'} @ ${snapshot.source || '?'}:${snapshot.line ?? '?'}`;
  if (snapshot.type==='thread') return `thread (${snapshot.status || '?'})`;
  if (snapshot.type==='table') {
    if (snapshot.recursive) return '{<recursive>}'
    const entries=(snapshot.entries || []).map(entry => `[${snapshotText(entry.key)}] = ${snapshotText(entry.value)}`);
    return '{ '+entries.join(', ')+(snapshot.truncated ? ', …' : '')+' }';
  }
  return `<${snapshot.type || 'unknown'}>`;
}
function makePanel(title,wide=false) {
  const panel=document.createElement('section'); panel.className='inspect-panel'+(wide?' wide':'');
  const heading=document.createElement('div'); heading.className='inspect-title'; heading.textContent=title;
  const body=document.createElement('div'); body.className='inspect-body'; panel.append(heading,body); return {panel,body};
}
function renderValues(title,items,scope,allowEdit=false) {
  const section=makePanel(title);
  if (!items?.length) { const row=document.createElement('div'); row.className='value-row'; row.textContent='No values captured'; section.body.appendChild(row); }
  else items.forEach(item => {
    const editable=allowEdit && Number.isInteger(item.index) && (scope==='local' || scope==='upvalue');
    const row=document.createElement('div'); row.className='value-row'+(editable?' editable':'');
    const name=document.createElement('span'); name.className='value-name'; name.textContent=item.name;
    const value=document.createElement('span'); value.className='value-data'; value.textContent=snapshotText(item.value);
    row.append(name,value);
    if (editable) { const edit=document.createElement('button'); edit.className='value-edit'; edit.title=`Edit ${scope} ${item.name}`; edit.textContent='Edit'; edit.addEventListener('click',() => editPausedValue(scope,item)); row.appendChild(edit); }
    section.body.appendChild(row);
  });
  return section.panel;
}
function encodeUtf8Hex(text) { return [...new TextEncoder().encode(text)].map(byte => byte.toString(16).padStart(2,'0')).join(''); }
function editPausedValue(scope,item) {
  if (!trace.liveEditable) return;
  const expression=prompt(`Set ${scope} ${item.name} to a Lua literal/expression:`,snapshotText(item.value));
  if (expression===null || !expression.trim()) return;
  sendLiveCommand(`set${scope} ${item.index} lua ${encodeUtf8Hex(expression)}`);
}
function markTraceStatement(event) {
  document.querySelectorAll('.runtime-current').forEach(element => element.classList.remove('runtime-current'));
  debugSource.querySelectorAll('.current').forEach(element => element.classList.remove('current'));
  for (const sid of event?.statements || (event?.sid ? [event.sid] : [])) {
    for (const prefix of ['stmt-','flow-stmt-']) document.getElementById(prefix+sid)?.closest('.statement-unit')?.classList.add('runtime-current');
    debugSource.querySelector(`.debug-source-row[data-sid="${sid}"]`)?.classList.add('current');
  }
  if (!eventSid(event) && event?.line) sourceRowsAtLine(event.line).forEach(row => row.classList.add('current'));
  const current=debugSource.querySelector('.current');
  if (current && trace.cursorLine===null) selectDebugSource(current);
  if (current && activeView==='debug') current.scrollIntoView({block:'nearest'});
}
function renderTraceList() {
  traceEvents.textContent='';
  if (!trace.events.length) {
    const empty=document.createElement('div'); empty.className='debug-empty'; empty.textContent='No runtime trace loaded. Run luaRE with --trace --html to record execution.'; traceEvents.appendChild(empty); return;
  }
  const start=Math.max(0,Math.min(trace.index-100,trace.events.length-220));
  const end=Math.min(trace.events.length,start+220);
  for (let index=start; index<end; index++) {
    const event=trace.events[index], row=document.createElement('div'); row.className='trace-event'+(index===trace.index?' selected':''); row.dataset.index=index;
    const seq=document.createElement('span'); seq.className='trace-seq'; seq.textContent='#'+(event.seq ?? index+1);
    const kind=document.createElement('span'); kind.className='trace-kind'; kind.textContent=event.event || 'event';
    const location=document.createElement('span'); location.className='trace-location'; location.textContent=event.sid ? '@'+event.sid : event.line ? 'line '+event.line : '—';
    const code=document.createElement('span'); code.className='trace-code'; code.textContent=event.symbolic_source || event.pseudo_source || statementText[eventSid(event)] || event.message || event.function_name || event.target || '';
    row.append(seq,kind,location,code); row.addEventListener('click',() => selectTrace(index)); row.addEventListener('dblclick',showTraceSource); traceEvents.appendChild(row);
  }
  traceEvents.querySelector('.selected')?.scrollIntoView({block:'nearest'});
}
function renderTraceInspector(event) {
  debugInspector.textContent='';
  if (!event) { const empty=document.createElement('div'); empty.className='debug-empty'; empty.textContent='No event selected.'; debugInspector.appendChild(empty); return; }
  const grid=document.createElement('div'); grid.className='inspect-grid';
  const snapshot=liveDebug && trace.liveSnapshot ? trace.liveSnapshot : event, editable=liveDebug && trace.liveEditable;
  const state=document.createElement('div'); state.className='variables-state'+(editable?'':' readonly');
  state.textContent=trace.approvalPending ? 'Execution thread is suspended before a protected operation.' : editable ? `Current frame @ line ${snapshot?.line ?? '?'} · Locals and upvalues can be changed with Edit` : trace.waitingInput ? 'Target is waiting inside io.read(); submit program input before editing the next paused frame' : liveDebug ? 'Variables are read-only while the target is running or after it exits' : 'Recorded snapshots are read-only';
  grid.appendChild(state);
  if (event.event==='approval_required') {
    const panel=document.createElement('section'); panel.className='panel approval-panel';
    const title=document.createElement('h3'); title.textContent=`Approval required · ${event.capability || 'protected operation'}`;
    const call=document.createElement('div'); call.className='approval-call'; call.textContent=event.pseudo_source || event.callee || '';
    const effects=document.createElement('div'); effects.className='approval-effects'; effects.textContent='Direct effects:\n'+JSON.stringify(event.effects || [],null,2);
    const actions=document.createElement('div'); actions.className='approval-actions';
    const deny=document.createElement('button'),approve=document.createElement('button'); deny.className='deny'; approve.className='approve'; deny.textContent='Deny'; approve.textContent='Allow once';
    const active=trace.approvalPending===event.request_id; deny.disabled=!active; approve.disabled=!active;
    deny.addEventListener('click',()=>sendLiveCommand('deny '+event.request_id)); approve.addEventListener('click',()=>sendLiveCommand('approve '+event.request_id));
    actions.append(deny,approve); panel.append(title,call,effects,actions); grid.appendChild(panel);
  }
  grid.append(renderValues(editable?'Current Locals · editable':'Locals',snapshot?.locals,'local',editable),renderValues(editable?'Current Upvalues · editable':'Upvalues',snapshot?.upvalues,'upvalue',editable));
  const meta=makePanel('Event',true), list=document.createElement('dl'); list.className='event-meta';
  [['Event',event.event],['Sequence',event.seq],['Request',event.request_id],['Capability',event.capability],['Callee',event.callee],['Symbolic source',event.symbolic_source],['Pseudo-source',event.pseudo_source],['Registers',event.registers ? JSON.stringify(event.registers) : null],['Decision',event.decision],['Statement',event.sid || event.statements?.join(', ')],['Source line',event.line],['Function',event.function_name],['Call depth',event.depth],['Message',event.message]].forEach(([key,value]) => {
    if (value===undefined || value===null) return; const dt=document.createElement('dt'),dd=document.createElement('dd'); dt.textContent=key; dd.textContent=String(value); list.append(dt,dd);
  });
  meta.body.appendChild(list); grid.appendChild(meta.panel);
  const stack=makePanel('Call Stack',true);
  if (!snapshot?.stack?.length) { const row=document.createElement('div'); row.className='stack-row'; row.textContent='No stack captured'; stack.body.appendChild(row); }
  else snapshot.stack.forEach((frame,index) => { const row=document.createElement('div'); row.className='stack-row'; const number=document.createElement('span'),name=document.createElement('span'),line=document.createElement('span'); number.textContent='#'+index; name.textContent=frame.name || '<anonymous>'; line.className='stack-line'; line.textContent='line '+frame.line; row.append(number,name,line); stack.body.appendChild(row); });
  grid.appendChild(stack.panel);
  const output=makePanel('Console / stderr',true), lines=[...(traceSession.console || []),...(traceSession.stderr || []).map(line => '[stderr] '+line)];
  if (!lines.length) { const row=document.createElement('div'); row.className='console-row'; row.textContent='No output'; output.body.appendChild(row); }
  else lines.forEach(text => { const row=document.createElement('div'); row.className='console-row'; row.textContent=text; output.body.appendChild(row); });
  grid.appendChild(output.panel); debugInspector.appendChild(grid);
}
function selectTrace(index) {
  if (!trace.events.length) return; trace.index=Math.max(0,Math.min(index,trace.events.length-1)); const event=trace.events[trace.index];
  document.getElementById('trace-position').textContent=`${trace.index+1} / ${trace.events.length}`;
  document.getElementById('trace-prev').disabled=trace.index===0; document.getElementById('trace-first').disabled=trace.index===0;
  document.getElementById('trace-next').disabled=trace.index===trace.events.length-1; document.getElementById('trace-last').disabled=trace.index===trace.events.length-1;
  renderTraceList(); renderTraceInspector(event); markTraceStatement(event);
}
function initTrace() {
  if (trace.initialized) return; trace.initialized=true;
  renderDebugSource();
  const lines=trace.events.filter(event => event.event==='line').length;
  document.getElementById('trace-summary').textContent=(traceData || liveDebug) ? `${lines} line events · ${liveDebug ? 'live session' : 'exit '+(traceSession.exit_code ?? 'timeout')}` : 'No trace loaded';
  selectTrace(trace.events.findIndex(event => event.event==='line') >= 0 ? trace.events.findIndex(event => event.event==='line') : 0);
  if (!trace.events.length) { renderTraceList(); renderTraceInspector(null); ['trace-first','trace-prev','trace-next','trace-last','trace-source'].forEach(id => document.getElementById(id).disabled=true); }
  if (liveDebug) { document.querySelectorAll('.live-only').forEach(element => element.hidden=false); pollLiveState(); }
}
function showTraceSource() {
  const sid=eventSid(trace.events[trace.index]); if (!sid) return; historyStack.push({view:'debug',top:0}); switchView('source');
  requestAnimationFrame(() => document.getElementById('stmt-'+sid)?.scrollIntoView({behavior:'smooth',block:'center'}));
}
document.getElementById('trace-first').addEventListener('click',() => selectTrace(0));
document.getElementById('trace-prev').addEventListener('click',() => selectTrace(trace.index-1));
document.getElementById('trace-next').addEventListener('click',() => selectTrace(trace.index+1));
document.getElementById('trace-last').addEventListener('click',() => selectTrace(trace.events.length-1));
document.getElementById('trace-source').addEventListener('click',showTraceSource);
document.addEventListener('keydown',event => { if (activeView==='debug' && event.key==='ArrowUp') { event.preventDefault(); selectTrace(trace.index-1); } else if (activeView==='debug' && event.key==='ArrowDown') { event.preventDefault(); selectTrace(trace.index+1); } });

function setLiveControls(running,exited,waitingInput=false) {
  ['live-step','live-over','live-out','live-runto','live-continue','live-break'].forEach(id => document.getElementById(id).disabled=running || exited);
  if (waitingInput) ['live-step','live-over','live-out','live-runto','live-continue','live-break'].forEach(id => document.getElementById(id).disabled=true);
  document.getElementById('live-break-line').disabled=running || exited;
  document.getElementById('live-input').disabled=!waitingInput || exited;
  document.getElementById('live-input-send').disabled=!waitingInput || exited;
  document.getElementById('live-restart').disabled=running;
  document.getElementById('live-status').textContent=exited ? 'Exited' : waitingInput ? 'Waiting for input' : running ? 'Running…' : 'Paused';
}
async function pollLiveState() {
  if (!liveDebug || trace.polling) return; trace.polling=true;
  try {
    const response=await fetch('/api/state',{cache:'no-store'}), state=await response.json();
    traceSession.events=state.events || []; traceSession.console=state.console || []; traceSession.stderr=state.stderr || []; trace.events=traceSession.events;
    const notStarted=!!state.not_started,exited=state.process_exit!==null || state.current?.event==='session_end' || state.current?.event==='error',waitingInput=!state.running && state.current?.event==='input_request',approvalPending=!state.running && state.current?.event==='approval_required' ? state.current.request_id : null;
    trace.liveSnapshot=state.last_pause || trace.liveSnapshot; trace.waitingInput=waitingInput; trace.approvalPending=approvalPending; trace.exited=exited; trace.liveEditable=!state.running && !waitingInput && !approvalPending && !exited && !!trace.liveSnapshot;
    const changed=trace.events.length!==trace.lastLiveCount; trace.lastLiveCount=trace.events.length;
    if (changed && trace.events.length) selectTrace(trace.events.length-1);
    else if (!trace.events.length) { renderTraceList(); renderTraceInspector(null); }
    else renderTraceInspector(trace.events[trace.index]);
    setLiveControls(state.running || !!approvalPending,exited,waitingInput);
    if (notStarted) document.getElementById('live-status').textContent='Not started';
    if (waitingInput && document.activeElement!==document.getElementById('live-input')) document.getElementById('live-input').focus();
    if (state.error) document.getElementById('live-status').textContent=state.error;
    const lines=trace.events.filter(event => event.event==='line').length; document.getElementById('trace-summary').textContent=`${lines} line events · ${state.running?'running':approvalPending?'approval required':exited?'stopped':'paused'}`;
  } catch (error) {
    document.getElementById('live-status').textContent='Disconnected';
  } finally {
    trace.polling=false; setTimeout(pollLiveState,250);
  }
}
async function sendLiveCommand(command) {
  if (!liveDebug) return; trace.liveEditable=false; renderTraceInspector(trace.events[trace.index]); setLiveControls(true,false);
  try {
    const response=await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({command,digest:sourceDigest})});
    if (!response.ok) { const result=await response.json(); throw new Error(result.error || 'command rejected'); }
    return true;
  } catch (error) {
    document.getElementById('live-status').textContent=error.message;
    return false;
  }
}
async function toggleBreakpoint(line=trace.cursorLine) {
  if (!liveDebug || !line) return;
  const enabled=!trace.breakpoints.has(line), command=(enabled?'break ':'clear ')+line;
  if (!await sendLiveCommand(command)) return;
  if (enabled) trace.breakpoints.add(line); else trace.breakpoints.delete(line);
  sourceRowsAtLine(line).forEach(row => row.classList.toggle('has-breakpoint',enabled));
}
function runToCursor() { if (trace.cursorLine) sendLiveCommand('runto '+trace.cursorLine); }
function restartDebug() {
  if (appMode && !confirm('Start the Lua 5.3 debugger? This executes the opened snapshot. Only run trusted code.')) return;
  trace.liveSnapshot=null; trace.liveEditable=false; trace.waitingInput=false; trace.exited=false; trace.lastLiveCount=0;
  sendLiveCommand('restart');
}
function sendProgramInput() {
  const field=document.getElementById('live-input'), encoded=encodeUtf8Hex(field.value);
  sendLiveCommand('input '+(encoded || '-')); field.value='';
}
document.getElementById('live-restart').addEventListener('click',restartDebug);
document.getElementById('live-step').addEventListener('click',() => sendLiveCommand('step'));
document.getElementById('live-over').addEventListener('click',() => sendLiveCommand('over'));
document.getElementById('live-out').addEventListener('click',() => sendLiveCommand('out'));
document.getElementById('live-runto').addEventListener('click',runToCursor);
document.getElementById('live-continue').addEventListener('click',() => sendLiveCommand('continue'));
document.getElementById('live-break').addEventListener('click',() => { const line=document.getElementById('live-break-line').valueAsNumber; if (line>0) toggleBreakpoint(line); });
document.getElementById('live-input-send').addEventListener('click',sendProgramInput);
document.getElementById('live-input').addEventListener('keydown',event => { if (event.key==='Enter') { event.preventDefault(); sendProgramInput(); } });
document.addEventListener('keydown',event => {
  if (!liveDebug || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return;
  const command=event.key==='F2'?'restart':event.key==='F7'?'step':event.key==='F8'?'over':event.key==='F5'?'continue':event.key==='F4'?'runto':event.key==='F9'?'breakpoint':(event.shiftKey&&event.key==='F11')?'out':null;
  if (!command) return; event.preventDefault(); if (activeView!=='debug') switchView('debug');
  if (command==='restart') restartDebug(); else if (command==='runto') runToCursor(); else if (command==='breakpoint') toggleBreakpoint(); else sendLiveCommand(command);
});

const graph = {initialized:false,scale:1,panX:30,panY:30,page:0,pageSize:36,scopeNodes:[],positions:new Map(),visibleNodes:[],visibleEdges:[],drag:null,pan:null};
const viewport=document.getElementById('graph-view'), world=document.getElementById('graph-world');
const nodesLayer=document.getElementById('graph-nodes'), edgeSvg=document.getElementById('graph-edges');
const scopeSelect=document.getElementById('scope-select');
function numericId(id) { return parseInt(id.slice(2),16); }
function edgeClass(label) { return label.startsWith('call ') ? 'call' : label.replace(/[^a-z]/gi,'-').toLowerCase(); }

const statementLines=new Map(statementInfo.map(s=>[s.sid,s.line]));
const observedLines=new Set(), observedSteps=new Map();
function initGraph() {
  if (graph.initialized) return; graph.initialized=true;
  const scopes=[...new Set(graphData.nodes.map(node => node.scope))].sort((a,b) => a==='<main>'?-1:b==='<main>'?1:a.localeCompare(b));
  [{value:'<main>',label:'Main'},{value:'*',label:'All scopes'},...scopes.filter(scope => scope!=='<main>').map(scope => ({value:scope,label:scope}))]
    .forEach(item => { const option=document.createElement('option'); option.value=item.value; option.textContent=item.label; scopeSelect.appendChild(option); });
  scopeSelect.value='<main>';
  if (__STATIC_PREVIEW__) {
    const sizes=new Map();
    for(const n of graphData.nodes) sizes.set(n.scope,(sizes.get(n.scope)||0)+1);
    if(sizes.size) scopeSelect.value=[...sizes].sort((a,b)=>b[1]-a[1])[0][0];
  }
  scopeSelect.addEventListener('change',() => { graph.page=0; rebuildGraph(); }); rebuildGraph();
}
function rebuildGraph() {
  const scope=scopeSelect.value;
  graph.scopeNodes=graphData.nodes.filter(node => scope==='*' || node.scope===scope).sort((a,b) => numericId(a.id)-numericId(b.id));
  const pageCount=Math.max(1,Math.ceil(graph.scopeNodes.length/graph.pageSize)); graph.page=Math.max(0,Math.min(graph.page,pageCount-1));
  const pageStart=graph.page*graph.pageSize, pageEnd=Math.min(pageStart+graph.pageSize,graph.scopeNodes.length);
  graph.visibleNodes=graph.scopeNodes.slice(pageStart,pageEnd);
  const ids=new Set(graph.visibleNodes.map(node => node.id));
  graph.visibleEdges=graphData.edges.filter(edge => ids.has(edge.from) && ids.has(edge.to));
  graph.positions.clear(); renderGraphNodes(); layoutGraph(); drawEdges();
  document.getElementById('graph-page').textContent=`${graph.page+1} / ${pageCount}`;
  document.getElementById('graph-prev').disabled=graph.page===0;
  document.getElementById('graph-next').disabled=graph.page>=pageCount-1;
  const range=graph.scopeNodes.length ? `${pageStart+1}–${pageEnd} / ${graph.scopeNodes.length}` : '0 / 0';
  document.getElementById('graph-status').textContent=`${range} nodes · ${graph.visibleEdges.length} edges`;
  requestAnimationFrame(fitGraph);
}
function layoutGraph() {
  const depth=new Map(graph.visibleNodes.map(node => [node.id,0]));
  const outgoing=new Map(graph.visibleNodes.map(node => [node.id,[]]));
  graph.visibleEdges.forEach(edge => outgoing.get(edge.from)?.push(edge));
  graph.visibleNodes.forEach(node => (outgoing.get(node.id)||[]).forEach(edge => {
    if (numericId(edge.to)>numericId(edge.from)) depth.set(edge.to,Math.max(depth.get(edge.to),depth.get(edge.from)+1));
  }));
  const rows=new Map();
  graph.visibleNodes.forEach(node => { const rank=depth.get(node.id); if (!rows.has(rank)) rows.set(rank,[]); rows.get(rank).push(node); });
  // Size each rank from rendered text, including wrapped and multi-statement blocks.
  const elements=new Map([...nodesLayer.children].map(el=>[el.dataset.id,el]));
  let y=40;
  for (const [,nodes] of [...rows.entries()].sort((a,b)=>a[0]-b[0])) {
    let h=0;
    nodes.forEach((node,column)=>{
      const x=40+(column-(nodes.length-1)/2)*348;
      const el=elements.get(node.id);
      h=Math.max(h,el.offsetHeight);
      graph.positions.set(node.id,{x,y});
      el.style.transform='translate('+x+'px,'+y+'px)';
    });
    y+=h+62;
  }
}
function renderGraphNodes() {
  nodesLayer.textContent=''; const controls=new Set(['if','elseif','else','while','for','repeat','until']);
  graph.visibleNodes.forEach(node => {
    const element=document.createElement('div');
    element.className='graph-node'+(controls.has(node.kind)?' control':'')+(node.kind==='terminal'?' terminal':''); element.dataset.id=node.id;
    const coverage=typeof Overview==='undefined'?null:Overview.block(node);
    const seen=coverage?coverage.visited:node.statements.some(sid=>observedLines.has(statementLines.get(sid)));
    element.classList.toggle('observed',seen);
    if (seen) {
      const lines=[...new Set(node.statements.map(sid=>statementLines.get(sid)))].filter(n=>observedSteps.has(n));
      element.title=lines.map(n=>'L'+n+' · '+observedSteps.get(n)+' VM steps on this source line').join(' / ');
    }
    const head=document.createElement('div'); head.className='node-head';
    const anchor=document.createElement('span'); anchor.textContent='@'+node.id;
    if(coverage){anchor.textContent=coverage.label;anchor.title='@'+node.id;}
    const line=document.createElement('span'); line.className='node-line'; line.textContent='src:'+node.line+(node.end_line!==node.line?'–'+node.end_line:''); head.append(anchor,line);
    const code=document.createElement('div'); code.className='node-code'; code.textContent=node.text; element.append(head,code);
    element.addEventListener('pointerdown',startNodeDrag); nodesLayer.appendChild(element);
  });
}
function drawEdges() {
  edgeSvg.querySelectorAll('.graph-edge,.edge-label').forEach(element => element.remove());
  const byId=new Map([...nodesLayer.children].map(element => [element.dataset.id,element])), ns='http://www.w3.org/2000/svg';
  graph.visibleEdges.forEach(edge => {
    const source=byId.get(edge.from), target=byId.get(edge.to); if (!source || !target) return;
    const a=graph.positions.get(edge.from), b=graph.positions.get(edge.to);
    const sx=a.x+source.offsetWidth/2, sy=a.y+source.offsetHeight, tx=b.x+target.offsetWidth/2, ty=b.y;
    const bend=Math.max(20,Math.abs(ty-sy)*.45), path=document.createElementNS(ns,'path');
    path.setAttribute('d',`M ${sx} ${sy} C ${sx} ${sy+bend}, ${tx} ${ty-bend}, ${tx} ${ty}`); path.setAttribute('class','graph-edge '+edgeClass(edge.label)); edgeSvg.appendChild(path);
    const label=document.createElementNS(ns,'text'); label.setAttribute('x',String((sx+tx)/2+5)); label.setAttribute('y',String((sy+ty)/2-5));
    if (ty<=sy) {
      const side=Math.max(a.x+source.offsetWidth,b.x+target.offsetWidth)+30;
      const midY=(b.y+target.offsetHeight/2);
      path.setAttribute('d','M '+sx+' '+sy+' v18 H'+side+' V'+midY+' H'+(b.x+target.offsetWidth));
      label.setAttribute('x',side+4);label.setAttribute('y',(sy+midY)/2);
    }
    label.setAttribute('class','edge-label'); label.textContent=edge.label; edgeSvg.appendChild(label);
    if(typeof Overview!=='undefined')label.textContent+=Overview.edge(edge);
  });
}
function applyTransform() { world.style.transform=`translate(${graph.panX}px,${graph.panY}px) scale(${graph.scale})`; }
function setZoom(next,clientX=viewport.clientWidth/2,clientY=viewport.clientHeight/2) {
  next=Math.max(.15,Math.min(2.5,next)); const rect=viewport.getBoundingClientRect(), x=clientX-rect.left, y=clientY-rect.top;
  const wx=(x-graph.panX)/graph.scale, wy=(y-graph.panY)/graph.scale; graph.panX=x-wx*next; graph.panY=y-wy*next; graph.scale=next; applyTransform();
}
function fitGraph() {
  if (!graph.visibleNodes.length) return; const elements=[...nodesLayer.children];
  const bounds=elements.reduce((box,element) => { const p=graph.positions.get(element.dataset.id); return {minX:Math.min(box.minX,p.x),minY:Math.min(box.minY,p.y),maxX:Math.max(box.maxX,p.x+element.offsetWidth),maxY:Math.max(box.maxY,p.y+element.offsetHeight)}; },{minX:Infinity,minY:Infinity,maxX:-Infinity,maxY:-Infinity});
  const padding=80,width=bounds.maxX-bounds.minX,height=bounds.maxY-bounds.minY;
  graph.scale=Math.max(.15,Math.min(1.25,(viewport.clientWidth-padding*2)/width,(viewport.clientHeight-padding*2)/height));
  graph.panX=(viewport.clientWidth-width*graph.scale)/2-bounds.minX*graph.scale; graph.panY=(viewport.clientHeight-height*graph.scale)/2-bounds.minY*graph.scale; applyTransform();
}
function startNodeDrag(event) {
  event.stopPropagation(); const element=event.currentTarget,id=element.dataset.id,position=graph.positions.get(id);
  graph.drag={element,id,startX:event.clientX,startY:event.clientY,x:position.x,y:position.y,moved:false}; element.setPointerCapture(event.pointerId);
  element.addEventListener('pointermove',moveNode); element.addEventListener('pointerup',endNodeDrag,{once:true});
}
function moveNode(event) {
  if (!graph.drag) return; const dx=(event.clientX-graph.drag.startX)/graph.scale,dy=(event.clientY-graph.drag.startY)/graph.scale;
  graph.drag.moved ||= Math.abs(dx)+Math.abs(dy)>4; const position={x:graph.drag.x+dx,y:graph.drag.y+dy}; graph.positions.set(graph.drag.id,position);
  graph.drag.element.style.transform=`translate(${position.x}px,${position.y}px)`; drawEdges();
}
function endNodeDrag() {
  const drag=graph.drag; if (!drag) return; drag.element.removeEventListener('pointermove',moveNode); graph.drag=null;
  if (!drag.moved) { historyStack.push({view:'graph',top:0}); switchView('source'); requestAnimationFrame(() => document.getElementById('stmt-'+drag.id)?.scrollIntoView({block:'center'})); }
}
viewport.addEventListener('pointerdown',event => { if (event.target.closest('.graph-node') || event.target.closest('#graph-tools')) return; graph.pan={x:event.clientX,y:event.clientY,panX:graph.panX,panY:graph.panY}; viewport.setPointerCapture(event.pointerId); });
viewport.addEventListener('pointermove',event => { if (!graph.pan) return; graph.panX=graph.pan.panX+event.clientX-graph.pan.x; graph.panY=graph.pan.panY+event.clientY-graph.pan.y; applyTransform(); });
viewport.addEventListener('pointerup',() => { graph.pan=null; });
viewport.addEventListener('wheel',event => { event.preventDefault(); setZoom(graph.scale*(event.deltaY<0?1.12:.89),event.clientX,event.clientY); },{passive:false});
document.getElementById('zoom-in').addEventListener('click',() => setZoom(graph.scale*1.2));
document.getElementById('zoom-out').addEventListener('click',() => setZoom(graph.scale/1.2));
document.getElementById('graph-prev').addEventListener('click',() => { if (graph.page>0) { graph.page--; rebuildGraph(); } });
document.getElementById('graph-next').addEventListener('click',() => { if ((graph.page+1)*graph.pageSize<graph.scopeNodes.length) { graph.page++; rebuildGraph(); } });
document.getElementById('fit-graph').addEventListener('click',fitGraph);
document.getElementById('reset-graph').addEventListener('click',rebuildGraph);
initPatch();
if (liveDebug && !appMode) switchView('debug');
if (__STATIC_PREVIEW__) {
  document.querySelectorAll('.tab[data-view="patch"], .tab[data-view="debug"], .tab[data-view="logger"]').forEach(t=>t.hidden=true);
  requestAnimationFrame(()=>switchView('graph'));
}
