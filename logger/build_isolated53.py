"""Build the optional isolated 5.3 observer using luaRE's vendored source."""
from pathlib import Path
import subprocess,shutil,tempfile,os
root=Path(__file__).resolve().parent
app=root.parent
src=app/'vendor/lua-5.3.6/src'
with tempfile.TemporaryDirectory() as d:
    for pattern in ('*.h','*.c','Makefile'):
        for p in src.glob(pattern):shutil.copyfile(p,Path(d)/p.name)
    # Each guest thread receives a monotonic identifier, never a VM address.
    state=Path(d)/'lstate.c'
    code=state.read_text()
    mark='  luai_userstatethread(L, L1);'
    assert code.count(mark)==1
    code=code.replace(mark,'  { extern void logger_thread(lua_State*); logger_thread(L1); }\n'+mark)
    # Independent processes normally have different orders for string
    # keys in pairs(). Only a paired offline run can request a shared seed.
    seed='  g->seed = makeseed(L);'
    assert code.count(seed)==1
    state.write_text(code.replace(seed,'''  { extern int logger_table_seed53(unsigned int*);
    if (!logger_table_seed53(&g->seed)) g->seed = makeseed(L);
  }'''))
    # Lua 5.3 interns integer constants using pointer-sized keys. The
    # compiler checks the full integer before reuse, but key collisions
    # affect the ordering and number of constants in string.dump.
    compiler=Path(d)/'lcode.c'
    code=compiler.read_text()
    key='setpvalue(&k, cast(void*, cast(size_t, n)));'
    assert code.count(key)==1
    compiler.write_text('extern int observer_dump_width;\n'+code.replace(
        key,'setpvalue(&k, cast(void*, observer_dump_width == 4 ? cast(size_t, cast(unsigned int, n)) : cast(size_t, n)));'))
    # Record the parser's typed operands and its own constant reductions.
    # The observer is enabled only for the initial text chunk.
    lex=Path(d)/'llex.c'
    code=lex.read_text()
    mark='    ls->t.token = llex(ls, &ls->t.seminfo);  /* read next token */'
    assert code.count(mark)==1
    lex.write_text(code.replace(mark,mark+'''
  { extern void logger_token53(LexState*,const char*);
    int t=ls->t.token;
    logger_token53(ls,t>=FIRST_RESERVED && t<TK_EOS ? luaX_tokens[t-FIRST_RESERVED] : NULL);
  }'''))
    parser=Path(d)/'lparser.c'
    code=parser.read_text()
    start='static BinOpr subexpr (LexState *ls, expdesc *v, int limit) {'
    end='  return op;  /* return first untreated operator */'
    assert code.count(start)==code.count(end)==1
    parser.write_text(code.replace(start,start+'''
  extern size_t logger_mark53(void);
  extern void logger_reduce53(size_t,const expdesc*);
  size_t mark=logger_mark53();
  int firstpc=ls->fs->pc;''').replace(end,'''  if (ls->fs->pc == firstpc) logger_reduce53(mark,v);
'''+end))
    # Keep native allocation sizes and text-only loading.
    dump=Path(d)/'ldump.c'
    code=dump.read_text()
    assert code.count('DumpVar(size, D);')==code.count('DumpByte(sizeof(size_t), D);')==1
    dump.write_text('extern int observer_dump_width;\n'+code.replace(
        'DumpVar(size, D);','if(observer_dump_width==4){unsigned int len=(unsigned int)size; DumpVar(len,D);}else DumpVar(size,D);'
    ).replace('DumpByte(sizeof(size_t), D);','DumpByte(observer_dump_width, D);'))
    st=Path(d)/'lstrlib.c'
    code=st.read_text()
    # Lua integers and numbers stay 64 bit.
    packmark='static const union {'
    assert code.count(packmark)==1
    code=code.replace(packmark,'extern int logger_pack_width(lua_State*,int);\n'+packmark)
    for name,kind,expected in (('long',1,2),('size_t',0,1)):
        old=f'*size = sizeof({name});'
        assert code.count(old)==expected
        code=code.replace(old,f'*size = logger_pack_width(h->L,{kind});')
    key='*size = getnumlimit(h, fmt, sizeof(size_t));'
    assert code.count(key)==1
    code=code.replace(key,"*size = getnumlimit(h, fmt, (**fmt >= '0' && **fmt <= '9') ? 0 : logger_pack_width(h->L,0));")
    mark='  luaL_pushresult(&b);'
    start=code.index('static int str_dump (')
    pos=code.index(mark,start)
    assert pos<code.index('return 1;',start)
    st.write_text(code[:pos]+'  { extern void logger_dump(lua_State*); logger_dump(L); }\n'+code[pos:])
    # Observe errors before protected calls catch them. The handler only
    # reads raw values and leaves the error object and stack unchanged.
    debug=Path(d)/'ldebug.c'
    code=debug.read_text()
    entry='l_noret luaG_errormsg (lua_State *L) {'
    assert code.count(entry)==1
    debug.write_text(code.replace(entry, 'extern void logger_error(lua_State *L);\n'+entry+'\n  logger_error(L);'))
    observe='''extern void logger_miss(lua_State*,const void*,const char*,size_t);
    if(ttisstring(key)) logger_miss(L,hvalue(t),getstr(tsvalue(key)),tsslen(tsvalue(key)));'''
    vm=Path(d)/'lvm.c'
    code=vm.read_text()
    entry='setnilvalue(val);  /* result is nil */'
    assert code.count(entry)==1
    # Instrument the successful store itself. A user __newindex can discard
    # or redirect an assignment, so observing the opcode alone is not enough.
    decl='void luaV_finishset (lua_State *L, const TValue *t, TValue *key,'
    assert code.count(decl)==1
    code=code.replace(decl,'static void stored53(lua_State*,Table*,const TValue*,const TValue*);\n'+decl)
    for old,new in [
        ('        invalidateTMcache(h);','        stored53(L,h,key,val);\n        invalidateTMcache(h);'),
        ('if (luaV_fastset(L, t, key, slot, luaH_get, val))\n      return;', 'if (luaV_fastset(L, t, key, slot, luaH_get, val)) {\n      stored53(L,hvalue(t),key,val);\n      return;\n    }'),
        ('    Protect(luaV_finishset(L,t,k,v,slot)); }', '    { Protect(luaV_finishset(L,t,k,v,slot)); } \\\n  else stored53(L,hvalue(t),k,v); }')]:
        assert code.count(old)==1,old
        code=code.replace(old,new)
    fetch='    vmfetch();'
    assert code.count(fetch)==1
    code=code.replace(fetch,'    { extern void logger_step(lua_State*); logger_step(L); }\n'+fetch)
    code=code.replace('void luaV_execute (lua_State *L) {',(root/'compare53.inc').read_text()+'\nvoid luaV_execute (lua_State *L) {')
    for old,args in [('luaV_equalobj(L, rb, rc)','rb,rc'),('luaV_lessthan(L, RKB(i), RKC(i))','RKB(i),RKC(i)'),('luaV_lessequal(L, RKB(i), RKC(i))','RKB(i),RKC(i)')]:
        assert code.count(old+' != GETARG_A(i)')==1
        code=code.replace(old+' != GETARG_A(i)','observe53(L,ci,cl->p,i,'+args+') != GETARG_A(i)')
    for reg in ('ra','rb'):
        test=f'GETARG_C(i) ? l_isfalse({reg}) : !l_isfalse({reg})'
        assert code.count(test)==1
        code=code.replace(test,f'observe53(L,ci,cl->p,i,{reg},NULL) != GETARG_C(i)')
    vm.write_text(code.replace(entry,observe+'\n        '+entry))
    api=Path(d)/'lapi.c'
    code=api.read_text()
    entry='setobj2s(L, L->top - 1, luaH_get(hvalue(t), L->top - 1));'
    assert code.count(entry)==1
    api.write_text(code.replace(entry,'''{
    TValue *key=L->top-1;
    const TValue *result=luaH_get(hvalue(t),key);
    if(ttisnil(result)){'''+observe+'''}
    setobj2s(L,key,result);
  }'''))
    subprocess.run(['make','-s','-j4','liblua.a','MYCFLAGS=-fPIE -fstack-protector-strong'],cwd=d,check=True)
    subprocess.run(['g++','-std=c++17','-I.','-fPIE','-pie','-fstack-protector-strong','-Wl,-z,relro,-z,now',root/'isolated53.cpp','liblua.a','-l:libgcrypt.so.20','-o','observer'],cwd=d,check=True)
    out=root/'.build/logger53-linux'
    out.parent.mkdir(exist_ok=True)
    tmp=out.with_suffix('.new')
    shutil.copyfile(Path(d)/'observer',tmp)
    os.chmod(tmp,0o755)
    os.replace(tmp,out)
