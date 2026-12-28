(() => {
  const el = id => document.getElementById(id);
  const icons = {
    source:'M8 6l-6 6 6 6m8-12 6 6-6 6m-2-15-4 18',
    flow:'M4 5h16M4 12h10m-4-4 4 4-4 4M4 19h16',
    graph:'M9 3h6v5H9zM3 16h6v5H3zm12 0h6v5h-6zM12 8v4M6 16v-4h12v4',
    analysis:'M4 4v16h16M9 15v-4m5 4V5m5 10V8',
    patch:'M4 20l1-5L17 3l4 4L9 19zm10-14 4 4',
    luau:'M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11ZM17 3v6m-3-3h6',
    debug:'M7 5l12 7-12 7z', logger:'M2 12h5l3-9 4 18 3-9h5',
    plugins:'M3 3h7v7H3zM3 14h7v7H3zm11 0h7v7h-7zM14 6h7m-3.5-3v6'
  };
  document.querySelectorAll('#tabs button').forEach(tab => {
    const path=icons[tab.dataset.view];
    if (path) tab.insertAdjacentHTML('afterbegin','<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+path+'"/></svg>');
  });
  el('filename').textContent=sourceName;
  if (sourceName.toLowerCase().endsWith('.luau')) el('patch-save').textContent='Save .patched.luau';
  el('choose-file').hidden=!appMode;
  el('choose-file').onclick=openTargetFile;
  el('toggle-outline').onclick=()=>el('toggle-outline').setAttribute('aria-pressed',String(!document.body.classList.toggle('closed')));
  const source=el('source-view');
  const lines=originalSource.split(/\r?\n/);
  el('source-summary').textContent=statementInfo.length.toLocaleString()+' statements   ·   '+graphData.nodes.length.toLocaleString()+' blocks';
  el('show-notes').onchange=e=>source.classList.toggle('annotated',e.target.checked);
  let lastLine=0, selected;
  const functions=[];
  for (const item of statementInfo) {
    const row=el('stmt-'+item.sid);
    if (!row) continue;
    const line=lines[item.line-1]||'';
    if (!/^\s/.test(item.text)) row.lastElementChild.style.paddingLeft=Math.min(72,line.match(/^\s*/)[0].replace(/\t/g,'    ').length)+'ch';
    if (item.line>lastLine+1 && !lines[item.line-2]?.trim()) row.parentElement.style.marginTop='13px';
    lastLine=item.line;
    if (row.parentElement.classList.contains('kind-function')) {
      const name=item.text.match(/\bfunction\s+([\w.:]+)/)?.[1] || item.text.match(/([\w.:]+)\s*=\s*function/)?.[1];
      functions.push({label:name||'function @'+item.line,sid:item.sid});
    }
  }
  function mark(row) {
    selected?.classList.remove('selected-line');
    selected=row; selected?.classList.add('selected-line');
  }
  source.addEventListener('click',e=>mark(e.target.closest('.statement-unit')));
  function visit(sid) {
    mark(el('stmt-'+sid)?.closest('.statement-unit'));
    jumpToSource(sid);
  }
  const groups=[
    ['Functions','ƒ',functions],
    ['Symbols','x',xrefData.symbols.map(s=>({label:s.name,sid:s.definitions[0]??s.writes[0]??s.reads[0]??s.calls[0]}))],
    ['Strings','“',xrefData.strings.map(s=>({label:s.value,sid:s.references[0]}))]
  ];
  const scopes=new Set(graphData.nodes.map(n=>n.scope));
  function populate() {
    const query=el('filter-symbol').value.toLowerCase();
    const panel=el('symbol-groups'); panel.replaceChildren();
    for (const [title,icon,items] of groups) {
      const matches=items.filter(i=>i.sid!=null&&i.label.toLowerCase().includes(query));
      if (!matches.length) continue;
      const section=document.createElement('details'); section.open=true;
      const head=document.createElement('summary'), count=document.createElement('span');
      head.textContent=title; count.textContent=matches.length; head.append(count); section.append(head);
      for (const item of matches.slice(0,500)) {
        const button=document.createElement('button'), glyph=document.createElement('i'), label=document.createElement('span');
        glyph.textContent=icon; label.textContent=item.label||'""'; button.title=item.label;
        button.append(glyph,label);
        button.onclick=()=>{panel.querySelector('.current')?.classList.remove('current'); button.classList.add('current'); visit(item.sid);};
        if (items===functions && scopes.has(item.label)) {
          const wrap=document.createElement('div'), link=document.createElement('button');
          wrap.className='function-link';
          link.title='Graph · '+item.label;
          link.setAttribute('aria-label',link.title);
          link.innerHTML='<svg width="15" height="15" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.6" fill="none"><path d="'+icons.graph+'"/></svg>';
          link.onclick=()=>{
            historyStack.push({view:'source',top:window.scrollY});
            switchView('graph'); scopeSelect.value=item.label; graph.page=0; rebuildGraph();
          };
          wrap.append(button,link);section.append(wrap);
        } else section.append(button);
      }
      panel.append(section);
    }
    if (!panel.childElementCount) panel.innerHTML='<div class="debug-empty">No matching names</div>';
  }
  el('filter-symbol').oninput=populate; populate();
  const finder=el('finder'), input=el('find-input'), results=el('find-results');
  let cursor=0;
  function choose(index) {
    const rows=results.querySelectorAll('button');
    if (!rows.length) return;
    rows[cursor]?.classList.remove('chosen');
    cursor=(index+rows.length)%rows.length;
    rows[cursor].classList.add('chosen'); rows[cursor].scrollIntoView({block:'nearest'});
  }
  function search() {
    results.replaceChildren();
    const query=input.value.trim().toLowerCase();
    for (const item of statementInfo) {
      if (query.startsWith(':') ? String(item.line)!==query.slice(1) : !item.text.toLowerCase().includes(query)) continue;
      const row=document.createElement('button'), line=document.createElement('small'), text=document.createElement('span');
      line.textContent=item.line; text.textContent=item.text.slice(0,500); row.append(line,text);
      row.onclick=()=>{finder.close();visit(item.sid);}; results.append(row);
      if(results.childElementCount>=80) break;
    }
    if (!results.childElementCount) results.innerHTML='<div class="debug-empty">No matching statements</div>';
    choose(0);
  }
  el('find-code').onclick=()=>{finder.showModal();input.focus();input.select();search();};
  finder.onclick=e=>{if(e.target===finder) finder.close();};
  input.oninput=search;
  input.onkeydown=e=>{
    if(e.key==='Enter') { e.preventDefault(); results.querySelector('.chosen')?.click(); }
    if(e.key==='ArrowUp'||e.key==='ArrowDown'){e.preventDefault();choose(cursor+(e.key==='ArrowUp'?-1:1));}
  };
  document.addEventListener('keydown',e=>{
    if ((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();el('find-code').click();}
  });
})();
