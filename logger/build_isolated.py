#!/usr/bin/env python3
"""Build a Linux x86-64 isolated Luau runner from the pinned local sources."""
import os, shutil, subprocess, tempfile, concurrent.futures
from pathlib import Path

import ctypes.util,re
icu=ctypes.util.find_library("icuuc") or ""
match=re.fullmatch(r"libicuuc[.]so[.]([0-9]+)",icu)
if not match:raise SystemExit("Install the system ICU runtime before building.")
root=Path(__file__).resolve().parent
out=root/'.build'
out.mkdir(exist_ok=True)
src=out/'luau-0.747'
if not (src/'VM/src/lvmexecute.cpp').is_file():
    raise SystemExit("First run python logger/build.py --prepare-only from the luaRE directory.")
libs=['Common','Ast','Bytecode','Compiler','VM']
with tempfile.TemporaryDirectory(prefix='logger-build-') as td:
    work=Path(td)
    for lib in libs:
        for sub in ('src','include'):
            if (src/lib/sub).exists():
                shutil.copytree(src/lib/sub,work/lib/sub)
    import sys
    subprocess.run([sys.executable, "-I", root/"stage_values.py", src/"VM/src", work/"VM/src"], check=True)
    # Adapt only the floating conversions of the staged Luau string library.
    string_lib = work / 'VM/src/lstrlib.cpp'
    source = string_lib.read_text()
    original = "snprintf(buff, sizeof(buff), form, (double)luaL_checknumber(L, arg));"
    if source.count(original) != 1:
        raise RuntimeError('Unexpected Luau float format dispatch')
    shutil.copyfile(root/'float_format.h', string_lib.with_name('float_format.h'))
    string_lib.write_text('#include "float_format.h"\n' + source.replace(original,
        "loggerFormatFloat(buff, sizeof(buff), form, (double)luaL_checknumber(L, arg));"))
    # The isolated allocator rejects live heaps above 64 MiB. An adaptive
    # trigger beyond that point can strand dead objects before the first
    # coroutine yield. Reserve 12 MiB for incremental work, retaining Luau's
    # normal trigger below that range. Only edit the pinned build copy.
    gc=work/'VM/src/lgc.cpp'
    source=gc.read_text()
    trigger='g->GCthreshold = heaptrigger;'
    if source.count(trigger)!=1:raise RuntimeError('unexpected Luau GC trigger')
    # Shorten the interval to the next step only under pressure. Leaving
    # the higher multiplier enabled after a sweep starves long pure-Lua runs.
    step='size_t actualstepsize = work * 100 / g->gcstepmul;'
    if source.count(step)!=1:raise RuntimeError('unexpected Luau GC step')
    source=source.replace(step,'''size_t rate = g->gcstepmul;
    if (g->totalbytes >= 48u * 1024 * 1024 && rate < 1000)
        rate = 1000;
    size_t actualstepsize = work * 100 / rate;''')
    gc.write_text(source.replace(trigger,'''constexpr size_t triggerLimit = 52u * 1024 * 1024;
        size_t floor = g->totalbytes > triggerLimit ? g->totalbytes : triggerLimit;
        g->GCthreshold = heaptrigger > floor ? floor : heaptrigger;'''))
    # Retain single-step dispatch and its skip rules. On ordinary effects-only
    # steps the observer needs no Lua stack or debug frame.
    coro=work/'VM/src/lcorolib.cpp'
    data=coro.read_text()
    resume="int status = lua_resume(co, L, narg);"
    if data.count(resume)!=1:raise RuntimeError("unexpected Luau coroutine dispatch")
    coro.write_text(data.replace(resume,"int argumentTypes[8] = {};\n    for (int i = 0; i < narg && i < 8; ++i) argumentTypes[i] = lua_type(co, i - narg);\n    "+resume+"\n    extern void loggerResume(lua_State*, lua_State*, int, bool, int, const int*);\n    loggerResume(L, co, status, Wrap, narg, argumentTypes);")+"\nlua_CFunction loggerWrappedEntry() { return auxwrapy; }\n")
    vm=work/'VM/src/lvmexecute.cpp'
    # Record successful integer stores at the write itself. FASTCALL skips
    # the regular CALL, and a failed fast path can fall back to the library.
    for unit,fn,store,length in (
        ('lbuiltins.cpp','luauF_writeinteger','bufvalue(arg0)->data + unsigned(offset)','bufvalue(arg0)->len'),
        ('lbuflib.cpp','buffer_writeinteger','buf + offset','len'),
    ):
        path=work/'VM/src'/unit
        source=path.read_text()
        start=source.index('static int '+fn+'(')
        end=source.index('\n}',start)
        body=source[start:end]
        line='memcpy((char*)'+store+', &val, sizeof(T));'
        if body.count(line)!=1:
            raise RuntimeError('Unexpected Luau integer store')
        hook=('\n        extern void loggerBufferWrite(lua_State*, unsigned, unsigned, unsigned, unsigned) noexcept;'
              '\n        loggerBufferWrite(L, unsigned('+length+'), unsigned(offset), sizeof(T), unsigned(val));')
        path.write_text(source[:start]+body.replace(line,line+hook)+source[end:])
    code=vm.read_text()
    hook='VM_PROTECT(luau_callhook(L, L->global->cb.debugstep, NULL));'
    if code.count(hook)!=1:raise RuntimeError("unexpected Luau step dispatch")
    # Only the compact pass takes a direct dispatch path. Use the same
    # skip rules and a shared counter for nested calls and coroutines.
    def change(old,new):
        global code
        if code.count(old)!=1:raise RuntimeError("unexpected VM dispatch layout")
        code=code.replace(old,new)
    change("template<bool SingleStep>\nstatic void luau_execute(lua_State* L)",
           "template<bool SingleStep, bool Compact=false>\nstatic void luau_execute(lua_State* L, size_t* ticks=nullptr, const size_t* boundary=nullptr)")
    change("#define VM_NEXT() goto*(SingleStep ? &&dispatch : kDispatchTable[LUAU_INSN_OP(*pc)])",
           "#define VM_NEXT() do { if(Compact){ unsigned op=LUAU_INSN_OP(*pc); if (!luau_skipstep(op)){ if(*ticks>=*boundary)goto dispatch; ++*ticks; } goto *kDispatchTable[op]; } goto*(SingleStep ? &&dispatch : kDispatchTable[LUAU_INSN_OP(*pc)]); } while(0)")
    change("    if (L->singlestep)\n        luau_execute<true>(L);", """    extern size_t* loggerCompactMeter(lua_State*, const size_t**) noexcept;
    const size_t* boundary=nullptr;
    size_t* ticks=L->singlestep ? loggerCompactMeter(L,&boundary) : nullptr;
    if (ticks)
        luau_execute<true,true>(L,ticks,boundary);
    else if (L->singlestep)
        luau_execute<true>(L);""")
    # Count only directly dispatched calls, once, including meter boundaries.
    # Do not insert a branch on all non-call instructions.
    for op in ('LOP_CALL','LOP_CALLFB'):
        # Compact dispatch has no instruction trail. Preserve only the failed
        # call site, before the VM pushes its error object onto the stack.
        start=code.index('VM_CASE('+op+')\n            {')
        at=code.index('luaV_tryfuncTM(L, ra);',start)
        distance=1 if op=='LOP_CALL' else 2
        code=code[:at]+"""if (Compact && ttisnil(ra))
                    {
                        extern void loggerCompactNilCall(lua_State*, const Instruction*) noexcept;
                        loggerCompactNilCall(L, pc - %d);
                    }
                    """%distance+code[at:]
        start='VM_CASE('+op+')\n            {\n'
        change(start,start+"""                if (Compact)
                {
                    extern void loggerCompactCall(const lua_State*, Instruction) noexcept;
                    loggerCompactCall(L, *pc);
                }
""")
    # Consume adjacent numeric comparisons without redispatching each load.
    # This is the pinned VM's LOADN body. Keep the normal handler at every
    # step boundary, including a boundary between the load and the test.
    load="                setnvalue(ra, LUAU_INSN_D(insn));"
    change(load+"\n                VM_NEXT();",load+"""
                if (Compact)
                {
                    // Each successful comparison consumes a separate step.
                    // Resume ordinary dispatch before hooks or metamethods.
                    size_t tick = *ticks;
                    size_t stop = *boundary;
                    while (tick < stop)
                    {
                        Instruction test = *pc;
                        unsigned op = LUAU_INSN_OP(test);
                        if (op != LOP_JUMPIFNOTLE && op != LOP_JUMPIFNOTLT)
                            break;
                        StkId x = VM_REG(LUAU_INSN_A(test));
                        StkId y = VM_REG(pc[1]);
                        if (!ttisnumber(x) || !ttisnumber(y))
                            break;
                        ++tick;
                        bool pass = op == LOP_JUMPIFNOTLE ? nvalue(x) <= nvalue(y) : nvalue(x) < nvalue(y);
                        pc += 1 + (pass ? 1 : LUAU_INSN_D(test));
                        VM_ASSERT_PC(pc);
                        if (tick == stop || LUAU_INSN_OP(*pc) != LOP_LOADN)
                            break;
                        Instruction load = *pc++;
                        setnvalue(VM_REG(LUAU_INSN_A(load)), LUAU_INSN_D(load));
                        ++tick;
                    }
                    *ticks = tick;
                }
                VM_NEXT();""")

    # A mutable environment disables compiler imports, but an actual call
    # can still be identified by the original library function pointer.
    for unit,fn in (('lbaselib','luaB_type'),('lmathlib','math_floor')):
        path=work/'VM/src'/(unit+'.cpp')
        source=path.read_text()
        if source.count('static int '+fn+'(')!=1:
            raise RuntimeError('Unexpected Luau library function')
        path.write_text(source+'\nextern const lua_CFunction logger_'+fn+' = '+fn+';\n')
    entry="                Closure* ccl = clvalue(ra);\n                L->ci->savedpc = pc;\n"
    start=code.index('VM_CASE(LOP_CALL)\n')
    end=code.index('VM_CASE(LOP_CALLFB)\n',start)
    if code.count(entry,start,end)!=1:
        raise RuntimeError('Unexpected Luau call setup')
    code=code[:start]+code[start:end].replace(entry,entry+"""
                // The closure itself, not its spelling or its environment,
                // identifies the built-in. Only handle fixed unary calls.
                if (Compact && nparams == 1 && nresults == 1 && ccl->isC &&
                    L->ci != L->end_ci && L->stack_last - argtop > ccl->stacksize && !luaC_needsGC(L))
                {
                    extern const lua_CFunction logger_luaB_type;
                    extern const lua_CFunction logger_math_floor;
                    lua_CFunction fn = ccl->c.f;
                    if (fn == logger_luaB_type || fn == logger_math_floor)
                    {
                        int id = fn == logger_luaB_type ? LBF_TYPE : LBF_MATH_FLOOR;
                        if (luauF_table[id](L, ra, ra + 1, 1, nullptr, 1) == 1)
                        {
                            L->top = L->ci->top;
                            VM_NEXT();
                        }
                    }
                }
""")+code[end:]
    results="                int nresults = ci->nresults;\n\n                // copy return values into parent stack"
    change(results, """                if (SingleStep && ci->nresults != 0 && vali < valend && ttistable(vali))
                {
                    extern void loggerTableReturn(const lua_State*, const Instruction*, int) noexcept;
                    loggerTableReturn(L, pc - 1, int(valend - vali));
                }
""" + results)
    vm.write_text(code.replace(hook, """extern bool loggerMeterStep(lua_State*, const Instruction*) noexcept;
                if (!loggerMeterStep(L, pc))
                {
                    VM_PROTECT(luau_callhook(L, L->global->cb.debugstep, NULL));
                }"""))
    flags=['g++','-std=c++17','-O1','-DNDEBUG','-fstack-protector-strong','-fPIE','-IVM/src']+['-I'+x+'/include' for x in libs]
    def compile_one(f):
        obj=str(f)+'.o'
        extra=[]
        if f.name=='lvmexecute.cpp':
            # Preserve distinct dispatch branches in the computed-goto loop.
            extra=['-O3','-fno-gcse','-fno-crossjumping','-fno-tree-tail-merge']
        elif f.name in ('lstrlib.cpp','lapi.cpp','lvmutils.cpp','lbuiltins.cpp','ltable.cpp','lgc.cpp'):
            extra=['-O3']
        subprocess.run(flags+extra+['-c',str(f),'-o',obj],cwd=work,check=True)
        return obj
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        objects=list(pool.map(compile_one,[f.relative_to(work) for lib in libs for f in sorted((work/lib/'src').glob('*.cpp'))]))
    for f in [root/'main.cpp',root/'offline_http.h',root/'offline_http.cpp',root/'environment_profile.h',root/'environment_profile.cpp',root/'isolation.h',*root.glob('*.inc')]:
        shutil.copyfile(f,work/f.name)
    subprocess.run(flags+['-O3','-DLOGGER_ISOLATED','-DICU_MAJOR='+match[1],'main.cpp','offline_http.cpp','environment_profile.cpp',*objects,'-l:libzstd.so.1','-l:libgcrypt.so.20','-l:'+icu,'-pie','-Wl,-z,relro,-z,now','-o','isolated'],cwd=work,check=True)
    shutil.copyfile(work/'isolated',out/'logger-linux.new')
    os.chmod(out/'logger-linux.new',0o755)
    os.replace(out/'logger-linux.new',out/'logger-linux')

    subprocess.run(['g++', '-std=c++17', '-O2', '-fPIC', '-shared', '-Wl,-z,relro,-z,now',
                    root/'deob_isolation.cpp', '-o', work/'guard.so'], check=True)
    shutil.copyfile(work/'guard.so', out/'deob-isolation.so.new')
    os.replace(out/'deob-isolation.so.new', out/'deob-isolation.so')
