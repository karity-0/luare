// The 5.3 observer records the compiler's prototype tree in preorder.
// Decode data only. No host evaluation, binary loading or event substitution.
function recoverLua53(plan,diagnostic=false){
  const check=(ok,reason='invalid Lua 5.3 plan')=>{if(!ok)throw Error(reason);};
  const uint=(v,max=0xffffffff)=>Number.isSafeInteger(v)&&v>=0&&v<=max;
  const ops=('MOVE LOADK LOADKX LOADBOOL LOADNIL GETUPVAL GETTABUP GETTABLE SETTABUP SETUPVAL SETTABLE NEWTABLE SELF '+
    'ADD SUB MUL MOD POW DIV IDIV BAND BOR BXOR SHL SHR UNM BNOT NOT LEN CONCAT JMP EQ LT LE TEST TESTSET CALL TAILCALL '+
    'RETURN FORLOOP FORPREP TFORCALL TFORLOOP SETLIST CLOSURE VARARG EXTRAARG').split(' ');
  const binary=new Map(Object.entries({ADD:'+',SUB:'-',MUL:'*',MOD:'%',POW:'^',DIV:'/',IDIV:'//',
    BAND:'&',BOR:'|',BXOR:'~',SHL:'<<',SHR:'>>',EQ:'==',LT:'<',LE:'<='}));
  const limit=6*1024*1024,lines=[];
  let cursor=0,sites=0,depth=0,room=limit,pool=limit,loops=0,guards=0,inlined=0,named=0,nativeCaptures=0;
  check(plan?.version===1&&Array.isArray(plan.functions)&&plan.functions.length<=1024);
  function literal(k){
    if(k===null)return 'nil';
    if(typeof k==='boolean')return String(k);
    check(typeof k==='string'&&(pool-=k.length)>=0);
    const v=k.slice(1);
    if(/^i-?\d{1,19}$/.test(k)){
      const n=BigInt(v);
      check(BigInt.asIntN(64,n)===n);
      return v==='-9223372036854775808'?'0x8000000000000000':v;
    }
    if(k.length<=48&&/^f-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/.test(k)){
      check(Number.isFinite(Number(v)));
      return /[.e]/.test(v)?v:v+'.0';
    }
    check(k[0]==='s'&&v.length%2===0&&v.length<=1048576&&/^[0-9a-f]*$/.test(v));
    const bytes=new Uint8Array(v.length/2);
    for(let j=0;j<bytes.length;j++)bytes[j]=parseInt(v.slice(j*2,j*2+2),16);
    return quoteArchiveBytes(bytes);
  }
  // Debug lifetimes describe a stack. Ignore reusable slots for naming:
  // the register fallback intentionally spans multiple lexical scopes.
  function localNames(id,params,stack,length){
    const names=new Map(),live=[],reused=new Set(),taken=new Set();
    const rows=plan.locals?.[id];
    if(!Array.isArray(rows)||rows.length>32767)return names;
    let previous=0;
    for(const row of rows){
      if(!Array.isArray(row)||row.length!==3)return new Map();
      const [key,start,end]=row;
      if(!uint(start,length)||!uint(end,length)||start<previous||end<start)return new Map();
      previous=start;
      while(live.length&&live.at(-1)<=start)live.pop();
      const r=live.length;
      if(r>=stack||r&&end>live.at(-1))return new Map();
      live.push(end);
      if(reused.has(r)){names.delete(r);continue;}
      reused.add(r);
      if((r<params?start!==0:end!==length)||typeof key!=='string'||key.length>96||
         !/^[A-Za-z_]\w*$/.test(key)||taken.has(key)||
         /^(?:and|break|do|else|elseif|end|false|for|function|goto|if|in|local|nil|not|or|repeat|return|then|true|until|while|_ENV|table|values|item\d+|arg\d+|r\d+|u\d+|f\d+r\d+)$/.test(key))continue;
      names.set(r,key);taken.add(key);
    }
    return names;
  }
  // A straight-line return can be expressed without materializing each
  // temporary. Require single use and preserve the producer order, including
  // table accesses and operators that can dispatch metamethods.
  function returnExpression(f,reg,up,constant){
    const {code,params}=f;
    if(code.length>64||code.length<2||f.children.length||code.at(-1).b!==1||
       plan.locals?.[f.id]?.length>params||code.some(x=>x.line!==code[0].line))return null;
    const values=new Map(),order=[];
    const atom=text=>({text,ops:[]});
    const read=r=>{
      if(r<params)return atom(reg(r));
      const v=values.get(r);values.delete(r);return v;
    };
    const operand=r=>r>=256?atom(constant(r-256)):read(r);
    const expr=(a,b,op)=>a&&b&&{text:'('+a.text+' '+op+' '+b.text+')',ops:a.ops.concat(b.ops)};
    const list=(a,n)=>{
      if(n<0||n>64)return null;
      const args=Array.from({length:n},(_,i)=>read(a+i));
      if(args.every(Boolean))return {text:args.map(v=>v.text).join(', '),ops:args.flatMap(v=>v.ops)};
    };
    for(let i=0;i<code.length-1;i++){
      const x=code[i],{op,a,b,c,k}=x;
      if(op==='RETURN'||op==='TAILCALL'){
        let v;
        if(op==='RETURN'&&i===code.length-2&&b>1)v=list(a,b-1);
        if(op==='TAILCALL'&&i===code.length-3&&code[i+1].op==='RETURN'&&!code[i+1].b&&b){
          const fn=read(a),args=list(a+1,b-1);
          if(fn&&args)v={text:'('+fn.text+')('+args.text+')',ops:fn.ops.concat(args.ops)};
        }
        if(!v||values.size||order.length!==v.ops.length||order.some((j,t)=>j!==v.ops[t]))return null;
        return {text:'return '+v.text,line:x.line};
      }
      if(a<params||a>=f.stack)return null;
      let v;
      if(op==='MOVE')v=read(b);
      else if(op==='GETUPVAL')v=atom(up(b));
      else if(op==='LOADK')v=atom(constant(k));
      else if(op==='LOADBOOL'&&!c)v=atom(b?'true':'false');
      else if(op==='LOADNIL'&&!b)v=atom('nil');
      else if(op==='GETTABLE'||op==='GETTABUP'){
        const base=op==='GETTABLE'?read(b):atom(up(b)),key=operand(c);
        if(base&&key)v={text:'('+base.text+')['+key.text+']',ops:base.ops.concat(key.ops)};
      }else if(binary.has(op)&&!['EQ','LT','LE'].includes(op)){
        const left=operand(b);
        if(left&&op==='POW')left.text='('+left.text+')';
        v=expr(left,operand(c),binary.get(op));
      }else if(['UNM','BNOT','NOT','LEN'].includes(op)){
        const r=read(b);
        if(r)v={text:'('+({UNM:'-',BNOT:'~',NOT:'not ',LEN:'#'})[op]+'('+r.text+'))',ops:r.ops};
      }else if(op==='CONCAT'&&b<c&&c<f.stack){
        const parts=Array.from({length:c-b+1},(_,j)=>read(b+j));
        if(parts.every(Boolean))v={text:'('+parts.map(x=>x.text).join(' .. ')+')',ops:parts.flatMap(x=>x.ops)};
      }
      if(!v||values.has(a)||v.text.length>8192)return null;
      v.ops.push(i);order.push(i);values.set(a,v);
    }
    return null;
  }
  const constants=[];
  // The parser retains punctuation and production order separately from
  // operands. Values are looked up in the validated prototype tree; no
  // source buffer, guest code execution or binary loader is needed here.
  function compilerLayout(){
    const {version,layout,folded}=plan.syntax;
    check(version===1&&uint(folded,300000)&&Array.isArray(layout)&&layout.length&&
      layout.length<=600000&&Array.isArray(plan.locals)&&plan.locals.length===cursor);
    const words=('and break do else elseif end false for function goto if in local nil not or repeat return then true until while '+
      '// .. ... == >= <= ~= << >> ::').split(' ');
    const symbols=[];
    for(const rows of plan.locals){
      check(Array.isArray(rows)&&symbols.length+rows.length<=100000);
      for(const row of rows){
        check(Array.isArray(row)&&row.length===3);
        symbols.push(row[0]);
      }
    }
    const parts=[];
    // Compiler-only copies can reference the same large literal repeatedly.
    let remaining=(diagnostic===true?10:3)*1024*1024,space=false;
    for(const id of layout){
      check(Number.isSafeInteger(id)&&id>=-1000000&&id<1000000);
      if(id<0){
        check((remaining+=id)>=0);
        parts.push('\n'.repeat(-id));space=false;continue;
      }
      let value;
      if(id<128){
        value=String.fromCharCode(id);
        check('+-*/%^#&~|<>=(){}[];:,.'.includes(value));
      }else if(id>=257&&id<257+words.length)value=words[id-257];
      else{
        const index=(id-512)>>2,kind=id&3;
        check(index>=0&&kind!==3);
        value=kind===1?symbols[index]:constants[index];
        check(typeof value==='string'&&value.length>0);
        if(kind===2){
          check(value[0]==='"'&&value.endsWith('"'));
          value=value.slice(1,-1);
        }
        if(kind)check(value.length<=96&&/^[a-zA-Z_]\w*$/.test(value)&&!words.includes(value));
      }
      check((remaining-=value.length+Number(space))>=0);
      if(space)parts.push(' ');
      parts.push(value);space=true;
    }
    const replay=parts.join('');
    check(replay.trim().length>0);
    return {replay,compilerReplay:true,folded};
  }
  function parse(level){
    const id=cursor++,row=plan.functions[id];
    check(level<32&&Array.isArray(row)&&row.length===8);
    const [params,vararg,stack,line,count,up,pool,words]=row;
    check(uint(stack,180)&&stack>=2&&uint(params,stack)&&uint(vararg,1)&&uint(line,0x7fffffff)&&
      uint(count,1024)&&Array.isArray(up)&&up.length<=255&&up.every(x=>uint(x,511))&&
      Array.isArray(pool)&&pool.length<=100000&&Array.isArray(words)&&words.length&&
      words.length%2===0&&(sites+=words.length/2)<=120000);
    const code=[];
    for(let j=0;j<words.length;j+=2){
      const word=words[j];
      check(uint(word)&&uint(words[j+1],0x7fffffff)&&ops[word&63]);
      code.push({op:ops[word&63],a:word>>6&255,b:word>>>23,c:word>>>14&511,
        k:word>>>14,target:j/2+1+(word>>>14)-131071,line:words[j+1]});
    }
    check(code.at(-1).op==='RETURN','incomplete procedure');
    const values=pool.map(literal);
    if(plan.syntax){
      check(constants.length+values.length<=100000);
      for(const value of values)constants.push(value);
    }
    const children=Array.from({length:count},()=>parse(level+1));
    return {id,params,vararg,stack,line,up,code,children,constants:values};
  }
  const root=parse(0),seen=new Set();
  check(cursor===plan.functions.length&&!root.params&&root.up.length===1&&root.up[0]===256);
  const seq=(a,n,fn)=>Array.from({length:n},(_,i)=>fn(a+i)).join(', ');
  function procedure(f,dest,captures){
    const {code,stack,id}=f,labels=new Set(),cells=new Set(),generic=new Map(),emitted=new Set();
    check(!seen.has(id));seen.add(id);
    let line=f.line,pack=null;
    function emit(text){
      check((room-=text.length+2*depth+1)>=0&&depth<96,'Lua 5.3 output size');
      lines.push({text:'  '.repeat(depth)+text,line});
    }
    const begin=text=>{emit(text);depth++;},end=()=>{depth--;emit('end');};
    const names=localNames(id,f.params,stack,code.length),shared=new Set();
    const name=r=>{
      check(uint(r,stack-1),'register range');
      if(shared.has(r))return 'f'+id+'r'+r;
      return names.get(r)??(r<f.params?'arg'+(r+1):'r'+r);
    };
    const reg=r=>name(r)+(cells.has(r)?'[1]':'');
    const up=r=>{check(uint(r,f.up.length-1),'upvalue range');return captures[r];};
    const literals=new Map();
    const constant=i=>{check(uint(i,f.constants.length-1),'constant range');return literals.get(i)??f.constants[i];};
    const operand=r=>r>=256?constant(r-256):reg(r);
    // A register closed by a jump may be reused on a later iteration.
    // All others can be captured directly by the lexical Lua closure.
    let closed=stack;
    for(const x of code)if(x.op==='JMP'&&x.a)closed=Math.min(closed,x.a-1);
    for(const child of f.children)for(const v of child.up)if(v>=256){
      const r=v-256;
      name(r);
      if(r>=closed)cells.add(r);
      else{shared.add(r);names.delete(r);}
    }
    named+=names.size;
    for(const [pc,x] of code.entries()){
      if(x.op==='JMP')labels.add(x.target);
      if(x.op==='LOADBOOL'&&x.c)labels.add(pc+2);
      if(x.op==='TFORLOOP'){
        const head=x.target-1;
        check(code[head]?.op==='JMP'&&code[head].target===pc-1&&code[pc-1]?.op==='TFORCALL','iterator shape');
        generic.set(head,pc-1);
      }
    }
    for(const pc of labels)check(uint(pc,code.length-1),'jump target');
    if(dest){
      begin(dest+' = function('+seq(0,f.params,name)+(f.vararg?(f.params?', ...':'...'):'')+')');
    }
    const expression=returnExpression(f,reg,up,constant);
    if(expression){
      line=expression.line;emit(expression.text);
      inlined+=code.length-2;
      if(dest){line=code.at(-1).line;end();}
      return;
    }
    if(stack>f.params)emit('local '+seq(f.params,stack-f.params,name));
    // Repeating a large string at every LOADK can exhaust the source budget
    // even for small constant pools. Keep immutable strings in this frame,
    // outside jump targets, without introducing table reads or captures.
    const counts=new Map();
    for(const {op,k} of code)if(op==='LOADK'&&f.constants[k]?.length>=256)
      counts.set(k,(counts.get(k)||0)+1);
    const reserved=new Set([...names.values(),...captures]);
    const savings=([k,n])=>(n-1)*f.constants[k].length;
    for(const [k,n] of [...counts].filter(([,n])=>n>1).sort((a,b)=>savings(b)-savings(a)).slice(0,8)){
      let symbol='literal'+id+'_'+k;
      while(reserved.has(symbol))symbol='_'+symbol;
      emit('local '+symbol+' = '+constant(k));
      literals.set(k,symbol);
    }
    for(const r of cells)emit(name(r)+' = {'+(r<f.params?name(r):'')+'}');
    function args(a,n){
      if(n>=0){check(!pack,'unused results');return seq(a,n,reg);}
      check(pack&&pack.start>=a,'missing results');
      const {start,text}=pack;pack=null;
      return (start>a?seq(a,start-a,reg)+', ':'')+text;
    }
    function label(pc){
      if(labels.has(pc)){check(!pack,'jump into open results');emitted.add(pc);emit('::L'+pc+'::');}
    }
    function jump(x){
      if(x.a)for(const r of cells)if(r>=x.a-1)emit(name(r)+' = {'+reg(r)+'}');
      emit('goto L'+x.target);guards++;
    }
    function range(start,stop){
      for(let i=start;i<stop;i++){
        const x=code[i],{op,a,b,c,k}=x;
        line=x.line;label(i);
        const put=v=>emit(reg(a)+' = '+v);
        if(pack)check((op==='CALL'||op==='RETURN'||op==='TAILCALL'||op==='SETLIST')&&!b,'open results');
        if(op==='FORPREP'||generic.has(i)){
          const numeric=op==='FORPREP',tail=x.target,last=numeric?tail:tail+1;
          const y=code[tail],z=code[last],base=numeric?a:y?.a;
          check(tail>i&&last<stop&&z.target===i+1&&y.a===base&&
            (numeric?y.op==='FORLOOP':!a&&z.a===base+2&&y.c>0&&y.c<=64),'loop layout');
          const n=numeric?1:y.c,vars=seq(0,n,r=>'item'+r);
          begin('for '+vars+(numeric?' = ':' in ')+seq(base,3,reg)+' do');
          emit(seq(base+3,n,reg)+' = '+vars);
          loops++;range(i+1,tail);label(tail);end();i=last;
        }else if(op==='MOVE')put(reg(b));
        else if(op==='LOADK')put(constant(k));
        else if(op==='LOADNIL')emit(seq(a,b+1,reg)+' = nil');
        else if(op==='LOADBOOL'){
          put(b?'true':'false');
          if(c){emit('goto L'+(i+2));guards++;}
        }else if(op==='GETUPVAL')put(up(b));
        else if(op==='SETUPVAL')emit(up(b)+' = '+reg(a));
        else if(op==='GETTABLE'||op==='GETTABUP')put((op==='GETTABLE'?reg(b):up(b))+'['+operand(c)+']');
        else if(op==='SETTABLE'||op==='SETTABUP')emit((op==='SETTABLE'?reg(a):up(a))+'['+operand(b)+'] = '+operand(c));
        else if(op==='NEWTABLE')put('{}');
        else if(op==='SELF')emit(reg(a)+', '+reg(a+1)+' = '+reg(b)+'['+operand(c)+'], '+reg(b));
        else if(op==='JMP')jump(x);
        else if(['EQ','LT','LE','TEST','TESTSET'].includes(op)){
          const test=op==='TEST'||op==='TESTSET';
          const value=test?reg(op==='TEST'?a:b):operand(b)+' '+binary.get(op)+' '+operand(c);
          const branch=code[++i];
          check(i<stop&&branch.op==='JMP'&&!labels.has(i),'conditional target');
          begin('if '+((test?c:a)?value:'not ('+value+')')+' then');
          if(op==='TESTSET')put(reg(b));
          jump(branch);end();
        }else if(binary.has(op))put((op==='POW'?'('+operand(b)+')':operand(b))+' '+binary.get(op)+' '+operand(c));
        else if(['UNM','BNOT','NOT','LEN'].includes(op))put(({UNM:'-',BNOT:'~',NOT:'not ',LEN:'#'})[op]+reg(b));
        else if(op==='CONCAT'){check(c>b);put(seq(b,c-b+1,reg).replaceAll(', ',' .. '));}
        else if(op==='CLOSURE'){
          const child=f.children[k];check(child,'missing closure');
          const refs=[];
          const bindings=child.up.map(v=>{
            if(v<256)return up(v);
            const r=v-256;
            if(!cells.has(r)){nativeCaptures++;return name(r);}
            refs.push(name(r));
            return 'u'+child.id+'['+refs.length+'][1]';
          });
          if(refs.length){begin('do');emit('local u'+child.id+' = {'+refs.join(', ')+'}');}
          procedure(child,reg(a),bindings);
          if(refs.length)end();
        }else if(op==='CALL'||op==='TAILCALL'||op==='VARARG'){
          if(op==='VARARG')check(f.vararg,'vararg scope');
          const text=op==='VARARG'?'...':reg(a)+'('+args(a+1,b-1)+')';
          const count=op==='VARARG'?b:c;
          if(op==='TAILCALL'){
            const next=code[++i];check(i<stop&&next.op==='RETURN'&&!next.b&&!labels.has(i),'tail call');
            emit('do return '+text+' end');
          }else if(!count)pack={text,start:a};
          else if(count===1){if(op!=='VARARG')emit(text);}
          else emit(seq(a,count-1,reg)+' = '+text);
        }else if(op==='RETURN'){
          const values=args(a,b-1);
          emit('do return'+(values?' '+values:'')+' end');
        }else if(op==='SETLIST'){
          check(c>0,'list offset');
          if(b)for(let j=1;j<=b;j++)emit(reg(a)+'['+((c-1)*50+j)+'] = '+reg(a+j));
          else{
            begin('do');emit('local values = table.pack('+args(a+1,-1)+')');
            begin('for j = 1, values.n do');
            emit(reg(a)+'[j + '+(c-1)*50+'] = values[j]');end();end();
          }
        }else check(false,'unsupported Lua 5.3 instruction');
      }
      check(!pack,'unfinished results');
    }
    range(0,code.length);
    check(emitted.size===labels.size,'jump into folded instruction');
    if(dest)end();
  }
  procedure(root,null,['_ENV']);
  check(seen.size===cursor,'unlinked functions');
  const layout=plan.syntax?compilerLayout():programLayout(lines,limit);
  return {text:lines.map(x=>x.text).join('\n'),...layout,
    runtime:'lua53',functions:cursor,sites,loops,guards,inlined,named,nativeCaptures};
}
