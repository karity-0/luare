"""Linux-only batch checks. Never fall back to a host interpreter."""
from pathlib import Path
from contextvars import ContextVar
import json, os, selectors, subprocess, sys, time, stat

ROOT=Path(__file__).resolve().parent
MIB=1024*1024
MAX=10*MIB
# Presentation must never select a different VM or retry policy.
INITIAL_STEPS=8_000_000
READY=b'luaRE-isolated-v2\n'
# Set once by the single-request CLI after worker verification. Every retry
# must use the same chunk label, including compact and button traces.
_script_path=None
_profile=None
_replay_clock=ContextVar('replay_clock',default=(None,None))
_retain_chunks=ContextVar('retain_chunks',default=False)
_strict_services=ContextVar('strict_services',default=False)

_stubs=None

def stub_frame(stubs):
    import struct
    if type(stubs) is not dict or len(stubs)>32:
        raise ValueError("Expected at most 32 HTTP stubs")
    parts=[struct.pack("<I",len(stubs))]
    remaining=4*MIB
    for url,body in stubs.items():
        if (not isinstance(url,str) or not url.startswith(("https://","http://")) or
                any(ord(c)<=32 or ord(c)==127 for c in url) or len(url.encode())>2048):
            raise ValueError("Invalid stub URL")
        if type(body) is not bytes or len(body)>min(MIB,remaining):
            raise ValueError("HTTP stub byte limit")
        remaining-=len(body)
        key=url.encode()
        parts.extend((struct.pack("<II",len(key),len(body)),key,body))
    return b"".join(parts)


def read_stubs(manifest):
    # Local CLI only. Guest-supplied URLs are never used as paths.
    def read(path,limit):
        fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
        with os.fdopen(fd,"rb") as stream:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size>limit:
                raise ValueError("Invalid or oversized HTTP stub file")
            data=stream.read(limit+1)
            if len(data)>limit:raise ValueError("HTTP stub byte limit")
            return data
    def unique(pairs):
        result=dict(pairs)
        if len(result)!=len(pairs):raise ValueError("Duplicate stub URL")
        return result
    path=Path(manifest)
    paths=json.loads(read(path,128*1024).decode("utf8"),object_pairs_hook=unique)
    if type(paths) is not dict:raise ValueError("Expected URL to file mapping")
    stub_frame(dict.fromkeys(paths,b""))
    stubs={}
    remaining=4*MIB
    for url,name in paths.items():
        if not isinstance(name,str) or not name or name.startswith("//"):
            raise ValueError("Expected local stub filename")
        stubs[url]=read(path.parent/name,min(remaining,MIB))
        remaining-=len(stubs[url])
    return stubs


def profile_args(profile):
    """Validate before spawn. Only bounded scalar arguments cross into Luau."""
    import re
    flags={"PlaceId":"--place-id","GameId":"--game-id","UserId":"--user-id",
           "PlayerName":"--player-name","JobId":"--job-id","executor":"--executor"}
    if type(profile) is not dict or profile.keys()-flags.keys():
        raise ValueError("Invalid environment profile keys")
    args=[]
    for key,value in profile.items():
        if key in ("PlaceId","GameId","UserId"):
            valid=type(value) is int and 0<=value<2**53
        elif key=="executor":
            valid=value in ("plain","executor")
        else:
            pattern=r"[A-Za-z0-9_]{1,32}" if key=="PlayerName" else r"[A-Za-z0-9_-]{0,128}"
            valid=isinstance(value,str) and re.fullmatch(pattern,value)
        if not valid:raise ValueError("Invalid environment profile field "+key)
        args.extend((flags[key],str(value)))
    return args


def read_profile(path):
    with Path(path).open('rb') as stream:
        raw=stream.read(4097)
    if len(raw)>4096:raise ValueError("Profile exceeds 4096 bytes")
    def unique(pairs):
        obj=dict(pairs)
        if len(obj)!=len(pairs):raise ValueError("Duplicate profile key")
        return obj
    profile=json.loads(raw.decode("utf8"),object_pairs_hook=unique)
    profile_args(profile)
    return profile



def await_isolation(selector, child, deadline):
    # Never queue source for stale workers or a failed sandbox setup.
    pending=bytearray()
    while len(pending)<len(READY):
        remaining=deadline-time.monotonic()
        if remaining<=0 or not selector.select(remaining):
            raise RuntimeError('Isolation startup timed out. Rebuild the isolated workers.')
        chunk=os.read(child.stdout.fileno(),len(READY)-len(pending))
        # Both workers reject invalid CLI options before reading the script.
        if not chunk and not pending and child.wait(timeout=max(0, deadline-time.monotonic())) == 2:
            return False
        pending.extend(chunk)
        if not chunk or not READY.startswith(pending):
            raise RuntimeError('Isolation unavailable. Check Landlock ABI 3+ and rebuild the workers.')
    return True


def capture(data, *, limit=50000000, binary='logger-linux', optimize=False, dump32=False, llp64=False, effects_only=False, deadline_cap=None, opaque_geometry=False, compact=False, float_angle=False, replay_seed=None, replay_epoch_ms=None, replay_tick_us=None, replay_frame_hz=None, replay_peers=None, replay_events=False, long_timers=False, retain_inputs=False, branch_window=False, infer_members=False, deferred_signals=False, client_startup=False, view_events=(), probe_arg=None, static_plan=False, local_source=False, pooled_retry=False, ui_choice=None, inspect_next_menu=False, input_after_ms=None, script_path=None, profile=None, stubs=None, compile_only=False, legacy53=False, table_seed=None, long_compute=False, retain_legacy_chunks=False, strict_services=False, studio_restricted_globals=False, detail_from=None, origin_from=None):
    if binary not in ('logger-linux','logger53-linux'):
        raise ValueError('Unknown isolated worker')
    if len(data)>MAX:
        raise ValueError('input limit')
    args=[ROOT/'.build'/binary,'trace','-','--json','--summary','--limit',str(limit)]
    if origin_from is not None:
        if binary!='logger-linux' or type(origin_from) is not int or not 1<=origin_from<=limit:
            raise ValueError('Invalid origin window')
        args.extend(('--origin-from',str(origin_from)))
    if detail_from is not None:
        if binary!='logger-linux' or type(detail_from) is not int or not 1<=detail_from<=limit:
            raise ValueError('Invalid diagnostic window')
        args.extend(('--detail-from',str(detail_from)))
    if retain_legacy_chunks and (retain_legacy_chunks is not True or not legacy53):
        raise ValueError('Chunk retention requires legacy Lua 5.3')
    if legacy53:
        if legacy53 is not True or binary!='logger53-linux' or compile_only or dump32 or llp64:
            raise ValueError('Legacy API mode requires standalone Lua 5.3 with default widths')
        args.append('--legacy53-retain' if retain_legacy_chunks else '--legacy53')
    if compile_only:
        if binary!='logger53-linux' or dump32 or llp64:
            raise ValueError('Compile-only diagnostics require default Lua 5.3')
        args.append('--compile-only')
    if stubs is None:stubs=_stubs
    if stubs is not None:
        if binary!='logger-linux':raise ValueError("Stubs require Luau")
        data=stub_frame(stubs)+data
        args.append("--stub-input")
    if profile is None:profile=_profile
    if profile is not None:
        if binary!='logger-linux':raise ValueError('Profiles require Luau')
        args.extend(profile_args(profile))
    if script_path is None:script_path=_script_path
    if script_path is not None:
        if (binary!='logger-linux' or not isinstance(script_path,str) or not script_path
            or len(script_path.encode())>128 or script_path.count('.')>15 or '' in script_path.split('.')
            or any(c in ':/\\' or ord(c)<32 or ord(c)==127 for c in script_path)):
            raise ValueError('Invalid Luau script path')
        args.extend(('--script-path',script_path))
    if ui_choice is not None:
        choices=ui_choice if isinstance(ui_choice,(tuple,list)) else (ui_choice,)
        if (not local_source or not 1<=len(choices)<=4
                or any(type(i) is not int or not 0<i<2**31 for i in choices)):
            raise ValueError('invalid UI signal sequence')
        for signal in choices:
            args.extend(('--ui-choice',str(signal)))
    if input_after_ms is not None:
        if (not replay_events or type(input_after_ms) is not int
                or not 1<=input_after_ms<=3600000):
            raise ValueError('Delayed input requires isolated replay and 1..3600000 ms')
        args.extend(('--input-after-ms',str(input_after_ms)))
    if inspect_next_menu:
        if not local_source or ui_choice is None:
            raise ValueError('next menu requires an input')
        args.append('--inspect-next-menu')
    if pooled_retry:
        if not (compact and local_source and deadline_cap is not None):
            raise ValueError("pooled retry requires bounded compact source trace")
        args.append('--pooled-retry')
    if studio_restricted_globals:
        if studio_restricted_globals is not True or binary!='logger-linux' or local_source:
            raise ValueError('Restricted Studio globals require Luau with local source loading disabled')
        args.append('--studio-restricted-globals')
    if local_source:
        if binary!='logger-linux':raise ValueError('local source requires isolated Luau')
        args.append('--local-source')
        if _retain_chunks.get() and not replay_events:
            args.append('--retain-chunks')
    if static_plan:args.append('--static-plan')
    if probe_arg is not None:
        if binary!='logger-linux':raise ValueError('probe requires Luau')
        args.extend(('--probe-arg',probe_arg))
    if view_events:
        if binary!="logger-linux" or len(view_events)>256:
            raise ValueError("invalid viewport schedule")
        for event in view_events:
            if len(event)!=8 or any(type(n) is not int or abs(n)>2147483647 for n in event):
                raise ValueError("invalid viewport event")
            args.extend(("--view-at",",".join(map(str,event))))
    if client_startup:
        if binary!="logger-linux":raise ValueError("client startup requires Luau")
        args.append("--client-startup")
    if deferred_signals:
        if binary!="logger-linux":raise ValueError("deferred signals require Luau")
        args.append("--deferred-signals")
    strict_services=strict_services or _strict_services.get()
    if strict_services:
        if strict_services is not True or binary!='logger-linux' or not local_source or infer_members:
            raise ValueError('Strict services require local Luau without member inference')
        args.append('--strict-services')
    if infer_members:
        if binary!="logger-linux":raise ValueError("member inference requires Luau")
        args.append("--infer-members")
    if replay_seed is not None:
        if binary!='logger-linux' or type(replay_seed) is not int or not 0<=replay_seed<2**53:
            raise ValueError('invalid Luau replay seed')
        args.extend(('--replay-seed',str(replay_seed)))
    if replay_epoch_ms is None and replay_tick_us is None:
        replay_epoch_ms,replay_tick_us=_replay_clock.get()
    if replay_peers is not None:
        if not local_source or replay_epoch_ms is None or type(replay_peers) is not int or not 1<=replay_peers<=11:
            raise ValueError('replay peers require local source, a fixed epoch and 1..11 peers')
        args.extend(('--replay-peers',str(replay_peers)))
    if replay_frame_hz is not None:
        if replay_epoch_ms is None or type(replay_frame_hz) is not int or replay_frame_hz not in (30,60):
            raise ValueError('replay frame rate requires a fixed epoch and 30 or 60 Hz')
        args.extend(('--replay-frame-hz',str(replay_frame_hz)))
    if replay_tick_us is not None:
        if replay_epoch_ms is None or type(replay_tick_us) is not int or not 1<=replay_tick_us<=1000000:
            raise ValueError('replay tick requires a fixed epoch and 1..1000000 microseconds')
        args.extend(('--replay-tick-us',str(replay_tick_us)))
    if replay_epoch_ms is not None:
        if binary!='logger-linux' or type(replay_epoch_ms) is not int or not 0<=replay_epoch_ms<=253402300799999:
            raise ValueError('invalid Luau replay epoch')
        args.extend(('--replay-epoch-ms',str(replay_epoch_ms)))
    if replay_events:
        if not compact or not local_source or replay_epoch_ms is None:
            raise ValueError('replay summary requires compact local source and a fixed epoch')
        args.append('--replay-events')
    if long_compute is not False:
        if long_compute is not True or not (pooled_retry and replay_events):
            raise ValueError('long compute requires pooled replay')
        args.append('--long-compute')
    if long_timers:
        if not replay_events:
            raise ValueError('long timers require replay summary')
        args.append('--long-timers')
    if compact:
        if binary!='logger-linux' or not effects_only or not optimize:raise ValueError('invalid compact pass')
        args.append('--compact')
    if branch_window:
        if binary!='logger-linux' or compact or not effects_only:
            raise ValueError('branch window requires noncompact Luau effects capture')
        args.append('--branch-window')
    if retain_inputs:
        if binary!='logger-linux' or compact or not effects_only:
            raise ValueError('retained inputs require noncompact Luau effects capture')
        args.append('--retain-inputs')
    if float_angle:
        if not compact:raise ValueError('angle precision requires compact pass')
        args.append('--float-angle')
    if opaque_geometry:
        if binary!='logger-linux':raise ValueError('unsupported geometry mode')
        args.append('--opaque-geometry')
    if effects_only:
        if binary!='logger-linux':raise ValueError('unsupported effects mode')
        args.append('--effects-only')
    if llp64 and dump32:raise ValueError('conflicting serialization widths')
    if llp64 and binary=='logger53-linux':args.append('--llp64')
    if dump32 and binary=='logger53-linux':
        args.append('--dump32')
    if table_seed is not None:
        if binary!='logger53-linux' or type(table_seed) is not int or not 0<=table_seed<2**32:
            raise ValueError('Table order requires Lua 5.3 and an unsigned 32-bit seed')
        args.extend(('--table-seed',str(table_seed)))
    if optimize and binary=='logger-linux':
        args.append('--optimize')
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          close_fds=True,env={},cwd='/',start_new_session=True,bufsize=0) as child, selectors.DefaultSelector() as sel:
        try:
            deadline=time.monotonic()+(115 if long_compute else 26 if pooled_retry else 16)
            if deadline_cap is not None:deadline=min(deadline,deadline_cap)
            out=bytearray()
            sel.register(child.stdout,selectors.EVENT_READ)
            if not await_isolation(sel,child,min(deadline,time.monotonic()+3)):
                return 2,b""
            data=memoryview(data)
            if data:
                sel.register(child.stdin,selectors.EVENT_WRITE)
            else:
                child.stdin.close()
            while sel.get_map():
                left=deadline-time.monotonic()
                if left<=0:
                    raise TimeoutError('wall time')
                for key,_ in sel.select(left):
                    if key.fileobj is child.stdin:
                        try:
                            data=data[os.write(child.stdin.fileno(),data[:4096]):]
                        except BrokenPipeError:
                            data=b''
                        if not data:
                            sel.unregister(child.stdin)
                            child.stdin.close()
                    else:
                        chunk=os.read(child.stdout.fileno(),65536)
                        if not chunk:
                            sel.unregister(child.stdout)
                        out.extend(chunk)
                        if len(out)>16*MIB:
                            raise ValueError('output limit')
            rc=child.wait(timeout=max(0,deadline-time.monotonic()))
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    if rc==125:
        raise RuntimeError('isolation unavailable')
    if studio_restricted_globals and (not out or json.loads(out.partition(b'\n')[0]).get('studio_restricted_globals') is not True):
        raise RuntimeError('Restricted Studio globals unavailable. Rebuild the isolated worker.')
    if strict_services and (not out or json.loads(out.partition(b'\n')[0]).get('strict_services') is not True):
        raise RuntimeError('Strict service lookup unavailable. Rebuild the isolated worker.')
    if legacy53 and (not out or json.loads(out.partition(b'\n')[0]).get('legacy53') is not True):
        raise RuntimeError('Legacy Lua 5.3 mode unavailable. Rebuild the isolated worker.')
    if retain_legacy_chunks and json.loads(out.partition(b'\n')[0]).get('retain_chunks') is not True:
        raise RuntimeError('Lua 5.3 source retention unavailable. Rebuild the isolated worker.')
    if table_seed is not None and (not out or json.loads(out.partition(b'\n')[0]).get('table_seed')!=table_seed):
        raise RuntimeError('Lua 5.3 table seed unavailable. Rebuild the isolated worker.')
    return rc,bytes(out)

def verify(binary):
    def check(src,**kw):return capture(src,binary=binary,**kw)
    rc,out=check(b'assert(not pcall(error,1)) assert(io==nil and (os==nil or (os.execute==nil and os.remove==nil)) and require==nil and debug.getregistry==nil and debug.setupvalue==nil and debug.getupvalue==nil) print(42)')
    if rc or b'"isolation":"linux-seccomp-v1"' not in out or b'print(42)' not in out:
        raise RuntimeError('isolation checks failed')
    # Prove that guest hooks cannot turn off metering, even in a coroutine.
    probe=b'while true do end'
    if binary=='logger53-linux':
        probe=b'debug.sethook(function() end,"",10);debug.sethook();coroutine.wrap(function() while true do end end)()'
    else:
        probe=b'assert(debug.sethook==nil);while true do end'
    rc,out=check(probe,limit=10000)
    if rc!=3 or b'"event":"limit"' not in out:
        raise RuntimeError('step limit failed')

    if binary=='logger-linux':
        # Check the exact compiler settings used by automatic retry. Verify
        # that a denied load cannot run its body before the coroutine limit.
        source=b"""assert(io==nil and require==nil and debug.sethook==nil)
local function unused() return TweenInfo.new,workspace.NeverRead end
coroutine.wrap(function()
    assert(not pcall(loadstring,"print(1234)"))
    while true do end
end)()"""
        rc,out=check(source,limit=10000,effects_only=True,optimize=True)
        rows=[json.loads(line) for line in out.splitlines()]
        if (rc!=3 or not rows or rows[0].get('event')!='start' or rows[0].get('isolation')!='linux-seccomp-v1'
            or rows[0].get('effects_only') is not True or rows[0].get('optimization')!=1
            or rows[-1].get('observed_steps')!=10000 or rows[-1].get('event')!='limit'
            or rows[-1].get('reason')!='instruction budget'
            or not any(e.get('event')=='blocked' and e.get('operation')=='loadstring' for e in rows)
            or any(e.get('event')=='output' for e in rows)):
            raise RuntimeError('optimized effects mode isolation failed')
        rc,raw=check(source,limit=10000,effects_only=True,optimize=True,compact=True)
        compact=[json.loads(line) for line in raw.splitlines()]
        if (rc!=3 or not compact or compact[0].get('compact') is not True
            or compact[0].get('isolation')!='linux-seccomp-v1'
            or compact[-1].get('observed_steps')!=10000 or compact[-1].get('reason')!='instruction budget'
            or compact[-1].get('recent_steps')!=[]
            or not any(e.get('operation')=='loadstring' and e.get('event')=='blocked' for e in compact)
            or any(e.get('event')=='output' for e in compact)):
            raise RuntimeError('compact mode isolation failed')
        # A loaded closure must have the same restrictions and instruction
        # meter as its parent, including in an optimized coroutine.
        rc,raw=check(b"""local f=assert(loadstring([[assert(io==nil and require==nil and debug.sethook==nil)
assert(not pcall(function() game:HttpGet("https://invalid.invalid/") end))
while true do end]]))
coroutine.wrap(f)()""",limit=10000,local_source=True,effects_only=True,optimize=True,compact=True,
           pooled_retry=True,deadline_cap=time.monotonic()+5)
        rows=[json.loads(line) for line in raw.splitlines()]
        if (rc!=3 or not rows or rows[0].get('local_source') is not True or rows[0].get('pooled_retry') is not True
            or rows[0].get('isolation')!='linux-seccomp-v1' or rows[-1].get('observed_steps')!=10000
            or rows[-1].get('reason')!='instruction budget'
            or not any(e.get('event')=='source_load' and e.get('compiled') is True for e in rows)
            or not any(e.get('event')=='blocked' and e.get('operation')=='HttpGet' for e in rows)):
            raise RuntimeError('local source isolation failed')

def summarize(rc,out):
    counts={}
    reason=''
    kind="interrupted"
    if not out or out.count(b'\n')>20000:
        return dict(exit=rc,status='invalid output')
    loads=0
    compiled=failed=0
    pending={}
    retries={}
    first_child=None
    for line in out.split(b'\n'):
        if not line: continue
        r=json.loads(line)
        kind=r['event']
        counts[kind]=counts.get(kind,0)+1
        if kind=='start':
            for key in ('effects_retry','compact_retry','prior_compact_retry','detail_retry'):
                trial=r.get(key)
                if isinstance(trial,dict):
                    retries[key]={k:trial[k] for k in ('status','reason','steps') if k in trial}
        if kind=='source_load':
            compiled+=r.get('compiled') is True
            failed+=r.get('compiled') is False
        if kind=='task_pending':
            pending[r.get('task_thread',r.get('thread'))]=r.get('code','')[:160]
        if kind=='blocked' and (r.get('operation') in ('load','loadstring') or r.get('code')=='-- dynamic load blocked'):
            loads+=1
        if kind in ('task_error','callback_error') and first_child is None:
            first_child={k:r[k] for k in ('event','seq','line','thread','task_thread','callback_thread') if k in r}
            reason=r.get('code','')[:160]
        if kind in ('error','limit'):
            reason=r['code'][:160]
        elif kind=='suspended':
            reason=(r.get('reason') or pending.get(r.get('thread')) or r.get('code') or 'suspended')[:160]
    if rc<0 or kind not in ("error","return","limit","suspended"):kind="interrupted"
    # A return only terminates the entry thread. Caught pcall and
    # coroutine.resume failures are not unhandled background failures.
    # Keep the historical load milestone for retry selection. A blocked
    # load never changes the terminal result or the child error count.
    terminal=kind
    if kind=='return' and rc==0:
        terminal='background_error' if first_child else 'returned'
    outcome='dynamic_load' if loads else terminal if terminal in ('returned','background_error') else 'unresolved'
    result=dict(exit=rc,status=kind,outcome=outcome,loads=loads,reason=reason,events=counts,
                terminal=terminal,
                blocked_loads=loads,compiled_loads=compiled,failed_loads=failed,
                background_errors=counts.get('task_error',0)+counts.get('callback_error',0))
    if retries:result['retries']=retries
    if kind=='suspended' and r.get('thread') in pending:
        result['waiting_for']=pending[r['thread']]
    if counts and (detail:=r.get('detail_trace')):
        covered,steps=detail.get('covered'),detail.get('steps')
        if type(covered) is int and type(steps) is int and 0<=covered<=steps:
            result['coverage']=dict(covered=covered,steps=steps,sampled=covered<steps,
                                    clipped=bool(detail.get('clipped')))
    if first_child:
        result['first_background_error']=first_child
    return result

def include_background_errors(meta,summary):
    # Retry headers carry coordinates only. Never embed guest error text.
    if summary.get('background_errors'):
        meta.update(background_errors=summary['background_errors'],
                    first_background_error=summary['first_background_error'])
        if summary.get('outcome')=='background_error':
            meta['reason']='background error'

def annotate_layout(raw, layout, attempts):
    first,sep,tail=raw.partition(b'\n')
    header=json.loads(first)
    if header.get('event')!='start':return raw
    header.update(dump_width=layout['bits'],long_width=layout['long_bits'],layout_attempts=attempts)
    new=json.dumps(header,separators=(',',':')).encode()+sep+tail
    return new if len(new)<=16*MIB else raw

def with_header(raw,**meta):
    first,sep,rest=raw.partition(b'\n')
    header=json.loads(first)
    header.update(meta)
    updated=json.dumps(header,separators=(',',':')).encode()+sep+rest
    return updated if len(updated)<=16*MIB else raw

def _failure_chain(tail):
    """Walk only backward links from the failing instruction, never equal-value guesses."""
    trace=tail.get('detail_trace') or {}
    ops=trace.get('ops',[])
    slots=trace.get('slots',{})
    frames=tail.get('frames',[])
    if not ops or not frames or trace.get('clipped'):return []
    end=ops[-1]
    # An indexed instruction can span two words. savedpc points after
    # the auxiliary word whereas failure_site identifies the opcode.
    site=tail.get('failure_site') or frames[0]
    if (end[0]!=trace.get('steps') or end[2]!=tail.get('thread') or
        end[4]!=site.get('proto') or end[5]!=site.get('pc') or
        end[7] not in ('call','calc','read','write','bind')):return []

    def slot(op):
        return slots.get(str(op[0]),[None,'',0,0])
    def value(arg,before):
        if type(arg) is str:return arg
        if type(arg) is int and 0<arg<before:
            result=ops[arg-1][11]
            if isinstance(result,list) and len(result)==1:return result[0]
        return None

    # A table address can be recycled and native writes can be invisible.
    # Keep these edges explicitly separate from register definitions.
    writes={}
    candidates={}
    transfers={}
    last_move=None
    for i,x in enumerate(ops,1):
        if x[7]=='call':
            last_move=None
            if x[8]=='table.move' and x[11]==[] and len(x[9] or [])==5:
                source,first,last,dest,_=x[9]
                # A single element from a freshly packed return value.
                # The destination argument is opaque, so a following read
                # with the right index is a candidate, never a proven alias.
                for _ in range(8):
                    if type(source) is not int or not 0<source<i:break
                    pack=ops[source-1]
                    if pack[7:9]==['bind','move']:
                        source=pack[9][0]
                        continue
                    if (pack[7:9]==['call','table.pack'] and len(pack[9] or [])==1
                        and value(first,i)==value(last,i)=='1' and value(dest,i) is not None):
                        last_move=(i,value(dest,i),value(pack[9][0],source))
                    break
        table=slot(x)[2]
        if not table or x[7] not in ('read','write'):continue
        args=x[9]
        key=value(args[1],i)
        if key is None or key.startswith('<'):continue
        loc=(table,key)
        if x[7]=='write':
            writes[loc]=(i,value(args[2],i))
            if last_move and key==last_move[1]:last_move=None
        elif (last_move and key==last_move[1] and last_move[2] is not None
              and not last_move[2].startswith('<') and x[11]==[last_move[2]]):
            call=ops[last_move[0]-1]
            if x[2:5]==call[2:5] and x[0]-call[0]<=64:
                transfers[i]=last_move[0]
        elif loc in writes:
            origin,v=writes[loc]
            if v is not None and not v.startswith('<') and x[11]==[v]:
                candidates[i]=origin

    from collections import deque
    selected={}
    pending=deque([len(ops)])
    secondary=deque()
    # Follow values before expanding the computation of array indices.
    # A long index expression must not hide the actual failing operand.
    while (pending or secondary) and len(selected)<42:
        i=(pending or secondary).popleft()
        if i in selected or not 1<=i<=len(ops):continue
        x=ops[i-1]
        reg,name,table,callee=slot(x)
        args=x[9] or []
        refs=[a if type(a) is int and 0<a<i else 0 for a in args]
        node=dict(id=i,step=x[0],proto=x[4],pc=x[5],line=x[6],kind=x[7],op=x[8][:64],
                  args=[(value(a,i) or '?')[:72] for a in args],refs=refs)
        if reg is not None:node.update(register=reg,local=name)
        if table:node['table']=table
        if isinstance(x[11],list) and x[11]:node['value']=x[11][0][:72]
        selected[i]=node
        if callee and 0<callee<i and x[7]=='call':
            node['callee']=callee
            secondary.append(callee)
        if i in candidates:
            node['possible_write']=candidates[i]
            pending.append(candidates[i])
        if i in transfers:
            node['possible_move']=transfers[i]
            pending.append(transfers[i])
        for j,r in enumerate(refs):
            if not r:continue
            low=x[7] in ('read','write') and j<2
            (secondary if low else pending).append(r)
    return list(selected.values())


def _failure_options(head,deadline):
    return dict(limit=head.get('step_limit',50000000),
        replay_epoch_ms=head.get('replay_epoch_ms'),replay_tick_us=head.get('replay_tick_us'),
        strict_services=bool(head.get('strict_services')),
        replay_seed=head['replay_seed'],deadline_cap=deadline,local_source=bool(head.get('local_source')),
        optimize=head.get('optimization')==1,compact=bool(head.get('compact')),
        effects_only=bool(head.get('effects_only')),opaque_geometry=bool(head.get('opaque_geometry')),
        float_angle=head.get('angle_sqrt')=='float32',pooled_retry=bool(head.get('pooled_retry')))


def _profile_difference(data,head,tail,report,origin,deadline):
    # A missing key elsewhere in the trace is not a reason to change profiles.
    if (report.get('indirect') or report.get('evidence')!='matched replay'
        or origin.get('op')!='global' or origin.get('value')!='nil'
        or head.get('profile',{}).get('executor')!='plain'):return
    name=next((n for n in ('getgenv','request','writefile','readfile','identifyexecutor')
               if origin['args']==[json.dumps(n)]),None)
    if not name:return
    env=report['environment']=dict(api=name,profile='executor',outcome='unverified')
    if time.monotonic()>=deadline:return
    options=_failure_options(head,min(deadline,time.monotonic()+6))
    profile=dict(head['profile'],executor='executor')
    try:
        rc,raw=capture(data,profile=profile,**options)
        if not raw or rc not in (0,1,3):return
        first=json.loads(raw.partition(b'\n')[0])
        if (first.get('isolation')!='linux-seccomp-v1' or first.get('profile')!=profile or
            any(first.get(k)!=head.get(k) for k in ('replay_seed','replay_epoch_ms','replay_tick_us',
                'optimization','local_source','strict_services','compact','effects_only','script_path'))):return
        end=json.loads(raw.rstrip(b'\n').rsplit(b'\n',1)[-1])
        info=summarize(rc,raw)
        env['blocked']=info['events'].get('blocked',0)
        if rc==0 and end['event']=='return':
            env['outcome']='background error' if info['background_errors'] else 'returned'
        elif end['event']=='error':
            env['outcome']='same failure' if all(end.get(k)==tail.get(k) for k in ('frames','code')) else 'different failure'
        else:env['outcome']='incomplete'
    except (TimeoutError,subprocess.TimeoutExpired,ValueError,KeyError,TypeError,RecursionError,OSError):
        return


def _replay_failure(data,head,tail,deadline):
    steps=(tail.get('detail_trace') or {}).get('steps')
    if not steps or not tail.get('frames') or head.get('replay_seed') is None:
        return None,'no runtime location'
    if time.monotonic()>=deadline:return None,'deadline'
    # Reuse the controller's clock, profile, stubs and isolation. The focused
    # trace stays private and can never replace the original event stream.
    rc,raw=capture(data,detail_from=max(1,steps-49151),**_failure_options(head,deadline))
    if rc!=1 or not raw:return None,'failure not repeated'
    first=json.loads(raw.partition(b'\n')[0])
    other=json.loads(raw.rstrip(b'\n').rsplit(b'\n',1)[-1])
    if (first.get('isolation')!='linux-seccomp-v1' or
        any(head.get(k)!=first.get(k) for k in ('profile','replay_seed','replay_epoch_ms','replay_tick_us',
            'optimization','local_source','strict_services','compact','effects_only','script_path')) or
        any(other.get(k)!=tail.get(k) for k in ('event','code','frames','thread','failure_site')) or
        (other.get('detail_trace') or {}).get('steps')!=steps):
        return None,'replay diverged'
    return other,'matched replay'


def diagnose_failure(data,binary,raw,deadline):
    prefix,sep,last=raw.rstrip(b'\n').rpartition(b'\n')
    if not sep:return raw
    head=json.loads(raw.partition(b'\n')[0])
    tail=json.loads(last)
    event=tail.get('event')
    if event not in ('error','limit','suspended','return'):return raw
    msg=tail.get('code','')
    category='unresolved'
    if event=='return':
        for line in prefix.splitlines():
            if b'"event":"task_error"' in line or b'"event":"callback_error"' in line:
                item=json.loads(line)
                if item.get('event') in ('task_error','callback_error'):
                    category='background'
                    break
        else:return raw
    elif event!='error':category='waiting' if event=='suspended' else 'budget'
    elif msg=='-- error: "Network access is disabled"' and b'"http_url":' in prefix:category='network'
    elif 'attempt to index nil' in msg or 'attempt to index a nil' in msg:category='nil receiver'
    elif 'attempt to call a nil' in msg:category='nil callee'
    elif 'attempt to perform arithmetic' in msg and 'nil' in msg:category='nil arithmetic'
    elif 'attempt to compare' in msg and 'nil' in msg:category='nil comparison'
    elif msg=='-- error: "Cannot teleport to invalid place id. Aborting teleport."' and head.get('profile',{}).get('PlaceId')==0:
        category='invalid place'
    elif 'attempt to call a table' in msg:category='table call'
    elif 'attempt to concatenate' in msg:category='concat types'
    elif 'invalid argument' in msg or 'bad argument' in msg:category='argument'
    report=dict(category=category,evidence='original',chain=[])
    if category=='background':
        report['background_event']=item['seq']
    if event=='error' and binary=='logger-linux' and category!='network':
        try:
            replay,status=_replay_failure(data,head,tail,deadline)
            report['replay']=status
            if replay:
                report['chain']=_failure_chain(replay)
                if report['chain']:report['evidence']='matched replay'
        except (TimeoutError,subprocess.TimeoutExpired,ValueError,KeyError,IndexError,TypeError,RecursionError,OSError):
            report['replay']='unavailable'
        if not report['chain']:
            report['chain']=_failure_chain(tail)
    chain=report['chain']
    # Describe the first witnessed production of the offending value along
    # the operand path, not the first equal scalar anywhere in the run.
    if chain:
        root=chain[0]
        by_id={x['id']:x for x in chain}
        index=None
        if category=='nil receiver':index=0
        if category in ('nil arithmetic','nil comparison'):
            index=next((i for i,v in enumerate(root['args']) if v=='nil'),None)
        if category=='argument':
            import re
            match=re.search(r'argument #(\d{1,2})\b',msg)
            if match:index=int(match[1])-1
        if category=='concat types':
            index=next((i for i,v in enumerate(root['args']) if v=='<table>' and root['refs'][i]),None)
        ref=root.get('callee') if category in ('nil callee','table call') else None
        if index is not None and 0<=index<len(root['refs']):
            ref=root['refs'][index]
            report['operand']=index+1
        while ref in by_id:
            x=by_id[ref]
            report['producer']=ref
            if x['kind']=='read' and 'possible_write' in x:
                write=by_id.get(x['possible_write'])
                if not write or not write['refs'][2]:break
                report['indirect']=True
                ref=write['refs'][2]
            elif x['op']=='move' and x['refs']:ref=x['refs'][0]
            else:break
        if category in ('nil receiver','nil callee') and report.get('producer'):
            _profile_difference(data,head,tail,report,by_id[report['producer']],deadline)
        report['truncated']=any(r and r not in by_id for node in chain
            for r in [*node['refs'],node.get('callee'),node.get('possible_move'),node.get('possible_write')])
    if not last.endswith(b'}'):return raw
    result=prefix+sep+last[:-1]+b',"failure_diagnosis":'+json.dumps(report,separators=(',',':')).encode()+b'}\n'
    return result if len(result)<=16*MIB else raw


def retry_geometry(data,rc,raw,deadline,light):
    # A numerically estimated result can select a different execution path.
    # Report a second path only for a witnessed load. Never treat a return
    # with unknown geometry as evidence that the first error was resolved.
    if rc!=1 or b'"used_approximation":true' not in raw or b'"event":"blocked"' in raw:
        return rc,raw
    first=json.loads(raw.rstrip(b'\n').rsplit(b'\n',1)[-1])
    if not first.get('used_approximation') or time.monotonic()>=deadline:return rc,raw
    try:
        alt,other=capture(data,limit=500000000 if light else 50000000,
                          effects_only=light,optimize=light,opaque_geometry=True,deadline_cap=deadline,
                          replay_seed=json.loads(raw.partition(b'\n')[0]).get('replay_seed'),
                          local_source=json.loads(raw.partition(b'\n')[0]).get('local_source') is True)
        if alt not in (0,1,3) or not other:return rc,raw
        head=json.loads(other.partition(b'\n')[0])
        if head.get('isolation')!='linux-seccomp-v1' or head.get('opaque_geometry') is not True:return rc,raw
        summary=summarize(alt,other)
        if summary.get('outcome')=='dynamic_load':
            return alt,with_header(other,approximate_run=dict(status='error',steps=first.get('observed_steps'),
                                   message=first.get('code','')[:160]))
        return rc,with_header(raw,opaque_retry=summary.get('status'))
    except (ValueError,TimeoutError,subprocess.TimeoutExpired,RecursionError,KeyError,TypeError):
        return rc,raw

def retry_activity(raw):
    """Keep retry counters separate. Never copy arguments or guest code into the header."""
    import re
    count=0
    seen_error=False
    last=None
    for line in raw.splitlines():
        row=json.loads(line)
        if row.get("event")=="protected_error":
            count=0
            seen_error=True
        elif row.get("event")=="call":
            count+=1
            code=row.get("code","")
            match=re.match(r"(?:local [A-Za-z_][A-Za-z_0-9]* = )?[A-Za-z_][A-Za-z_0-9]*:([A-Za-z_][A-Za-z_0-9]{0,63})[(]",code)
            last=dict(approximate=code.endswith(" -- approximate"))
            if match:last["method"]=match[1]
            step=row.get("observed_steps")
            if type(step) is int and 0<step<=500000000:last["step"]=step
        elif last and row.get("event")=="coroutine_resume":
            last["later_resumes"]=last.get("later_resumes",0)+1
    return dict(calls_after_error=count,last_call=last) if seen_error and last and count else {}

def extends_observations(first, later, *, allow_equal=False):
    """Optimized failures need a new effect. Same-mode continuations can stop at an error."""
    def observed(raw):
        for line in raw.splitlines():
            if not line:
                continue
            row = json.loads(line)
            if row.get("event") in ("output", "call", "write", "blocked", "source_load"):
                yield row["event"], row.get("code")
    follow = observed(later)
    for event in observed(first):
        if next(follow, None) != event:
            return False
    return allow_equal or next(follow, None) is not None


def useful_retry(first,other,summary,tail,*,partial=False,changed_math=False):
    if summary.get('outcome') in ('dynamic_load','returned','background_error'):
        return True
    status=summary['status']
    if status=='suspended' and tail.get('main_returned') is True:
        return True
    # Steps are not comparable across optimizations. A failed or partial
    # retry must preserve the observable prefix and add an actual effect.
    failed=summary['exit']==1 and status=='error'
    if not changed_math and (failed or (partial and status in ('limit','suspended'))):
        return extends_observations(first,other)
    return False


def retry_effects(data,rc,raw,deadline,*,clean=False):
    if rc!=3 or b'"event":"blocked"' in raw or not raw:return rc,raw
    end=json.loads(raw.rstrip(b'\n').rsplit(b'\n',1)[-1])
    if end.get('event')!='limit' or end.get('reason') not in ('instruction budget','CPU budget'):return rc,raw
    if end['reason']=='CPU budget':
        first=json.loads(raw.partition(b'\n')[0])
        if first.get('isolation')!='linux-seccomp-v1' or first.get('effects_only'):return rc,raw
    # A second worker starts from scratch. Never combine its effects with the
    # first run, even when the two follow different paths.
    selected=False
    tail={}
    retry=dict(status='interrupted')
    try:
        first=json.loads(raw.partition(b'\n')[0])
        alt,other=capture(data,limit=500000000,effects_only=True,optimize=True,deadline_cap=deadline,
                          replay_seed=first.get('replay_seed'),local_source=first.get('local_source') is True)
        alt,other=retry_geometry(data,alt,other,deadline,True)
        summary=summarize(alt,other)
        if alt in (0,1,3) and summary.get('status') in ('return','error','limit','suspended'):
            start=json.loads(other.partition(b'\n')[0])
            if start.get('effects_only') is True and start.get('optimization')==1 and start.get('isolation')=='linux-seccomp-v1':
                tail=json.loads(other.rstrip(b'\n').rsplit(b'\n',1)[-1])
                retry=dict(status=summary['status'],optimization=start.get('optimization'),steps=tail.get('observed_steps'),reason=tail.get('reason',tail.get('code',''))[:160])
                if summary['status'] in ('limit','error'):
                    retry.update(retry_activity(other))
                if summary['status']=='error':
                    ops=tail.get('recent_ops')
                    if isinstance(ops,list) and ops and isinstance(ops[-1],dict) and 'lhs' in ops[-1]:
                        retry['operands']={k:ops[-1][k] for k in ('lhs','rhs','lhs_builtin','rhs_builtin')
                                           if isinstance(ops[-1].get(k),str) and len(ops[-1][k])<=64}
                if summary['status']=='limit':
                    copy_depth(tail,retry)
                    for key in ('visited_sites','last_new_site','table_store_ops','table_create_ops',
                                'distinct_table_indices','last_new_index','numeric_store_pairs',
                                'numeric_store_changes','last_numeric_store_change','numeric_store_period','store_site_period',
                                'store_fixed_slots','store_linear_slots','angle_differences',
                                'store_pattern_start','store_pattern_previous','store_pattern_count'):
                        value=tail.get(key)
                        if type(value) is int and 0<=value<=retry['steps']:retry[key]=value
                    window=tail.get('numeric_window')
                    if isinstance(window,dict) and isinstance(window.get('comparisons'),list) and len(window['comparisons'])<=12:
                        retry['numeric_window']=window
                    conditions=tail.get('recent_conditions')
                    if isinstance(conditions,list) and len(conditions)<=16:
                        retry['recent_conditions']=conditions
                    builtins=tail.get('recent_builtins')
                    if isinstance(builtins,list) and len(builtins)<=16:
                        retry['recent_builtins']=builtins
                    for name in ('wall','clock','frame'):
                        for key in (name+'_reads','last_'+name+'_step'):
                            if type(tail.get(key)) is int:retry[key]=tail[key]
                include_background_errors(retry,summary)
                selected=useful_retry(raw,other,summary,tail,partial=clean)
    except (ValueError,TimeoutError,subprocess.TimeoutExpired,RecursionError,KeyError,TypeError):
        pass
    chosen=other if selected else raw
    # A complete index can exist without window pages. Keep it separate
    # when the faster retry finishes without a reconstructable archive.
    if selected and (end.get('ir_windows') or (end.get('ir_index') and not tail.get('ir_index'))):
        chosen=attach_vm_evidence(chosen,raw)
    if not selected and retry.get('status')=='limit' and tail.get('vm_ir'):
        chosen=attach_vm_evidence(chosen,other)
    first,sep,rest=chosen.partition(b'\n')
    header=json.loads(first)
    header.update(effects_retry=retry,initial_steps=end.get('observed_steps'))
    result=json.dumps(header,separators=(',',':')).encode()+sep+rest
    return (alt if selected else rc),result if len(result)<=16*MIB else chosen

def copy_depth(tail,info):
    for key in ('vm_depth','protected_count','protected_peak','last_protected_step'):
        value=tail.get(key)
        if type(value) is int and value>=0:
            info[key]=value

def attach_vm_evidence(chosen, earlier):
    # Compact execution has no instruction callbacks. Never splice events,
    # IDs or branch coverage across workers. Retain a separate diagnostic.
    before=json.loads(earlier.rstrip(b'\n').rsplit(b'\n',1)[-1])
    tape=before.get('vm_evidence',{}).get('tape') or before.get('vm_ir')
    windows=before.get('prior_windows') or before.get('ir_windows')
    archive=before.get('prior_index') or before.get('ir_index')
    if not tape and not windows and not archive:return chosen
    head,sep,last=chosen.rstrip(b'\n').rpartition(b'\n')
    if not sep:return chosen
    end=json.loads(last)
    if tape:end['vm_evidence']={'source':'separate worker','tape':tape}
    if windows:end['prior_windows']=windows
    if archive:
        end['prior_index']=archive
        # Keep the compilation mode with its own archive, even across retries.
        mode=(before.get('prior_optimization') if before.get('prior_index') else
              json.loads(earlier.partition(b'\n')[0]).get('optimization'))
        if type(mode) is int and mode in (0,1,2):end['prior_optimization']=mode
    out=head+sep+json.dumps(end,separators=(',',':')).encode()+b'\n'
    if len(out)>16*MIB and archive:
        end.pop('prior_index')
        end.pop('prior_optimization',None)
        end['prior_index_omitted']='report capacity'
        out=head+sep+json.dumps(end,separators=(',',':')).encode()+b'\n'
    return out if len(out)<=16*MIB else chosen

def retry_compact(data,rc,raw,deadline):
    """Retry late exploration or an observed precision difference, once."""
    if rc!=3 or not raw or deadline-time.monotonic()<2:return rc,raw
    header=json.loads(raw.partition(b'\n')[0])
    retry=header.get('effects_retry',{})
    if (header.get('isolation')!='linux-seccomp-v1' or header.get('effects_only')
        or retry.get('status')!='limit' or header.get('compact_retry')):return rc,raw
    steps=retry.get('steps')
    if type(steps) is not int or not 50000000<steps<=500000000:return rc,raw
    # CPU checkpoints can end the lightweight pass early. Judge the last
    # quarter of measured work, preserving the shared wall-clock deadline.
    if retry.get('reason')=='instruction budget':
        if steps!=500000000:return rc,raw
    elif retry.get('reason')!='CPU budget':return rc,raw
    late=steps*3//4
    # Nonperiodic array traffic is only a reason to try the bounded
    # fast pass. A periodic suffix cannot prove the task is stuck.
    active=(retry.get('numeric_store_pairs',0)>=8192 and
            retry.get('last_numeric_store_change',0)>late and retry.get('numeric_store_period')==0)
    float_angle=False
    if (not active and max(retry.get('last_new_site',0),retry.get('last_new_index',0))<=late and
        not any(x.get('last_new_offset',0)>late for x in retry.get('recent_builtins',[]))):
        differences=retry.get('angle_differences',0)
        if type(differences) is not int or not 0<differences<=steps:return rc,raw
        float_angle=True
    return run_compact(data,rc,raw,deadline,header,float_angle)


def run_compact(data,rc,raw,deadline,header,float_angle=False,*,clean=False):
    info=dict(status='interrupted')
    if float_angle:info['angle_sqrt']='float32'
    try:
        alt,other=capture(data,limit=4000000000,effects_only=True,optimize=True,compact=True,
                          float_angle=float_angle,deadline_cap=deadline,replay_seed=header.get('replay_seed'),
                          local_source=header.get('local_source') is True,
                          pooled_retry=clean and header.get('local_source') is True)
        result=summarize(alt,other)
        if alt in (0,1,3) and result.get('status') in ('return','error','limit','suspended'):
            start=json.loads(other.partition(b'\n')[0])
            tail=json.loads(other.rstrip(b'\n').rsplit(b'\n',1)[-1])
            if (start.get('isolation')=='linux-seccomp-v1' and start.get('compact') is True
                and start.get('optimization')==1 and start.get('effects_only') is True
                and start.get('angle_sqrt')==('float32' if float_angle else None)):
                info.update(status=result['status'],steps=tail.get('observed_steps'),
                            reason=(tail.get('reason') or result['reason'])[:160] if result['status']!='return' else '')
                if result['status']=='limit':copy_depth(tail,info)
                calls=tail.get('recent_builtins')
                if result['status']=='limit' and isinstance(calls,list) and len(calls)<=16:
                    info['recent_builtins']=calls
                if start.get('pooled_retry') and result['events'].get('source_load'):
                    info['pooled_retry']=True
                include_background_errors(info,result)
                if useful_retry(raw,other,result,tail,partial=clean,changed_math=float_angle):
                    meta=dict(initial_steps=header.get('initial_steps'),compact_retry=info)
                    if 'effects_retry' in header:meta['effects_retry']=header['effects_retry']
                    selected=with_header(other,**meta)
                    return alt,attach_vm_evidence(selected,raw)
    except (ValueError,TimeoutError,subprocess.TimeoutExpired,RecursionError,KeyError,TypeError):
        pass
    return rc,with_header(raw,compact_retry=info)

def clean_retry(data,rc,raw,deadline):
    # The code view needs observable effects. Give compact a full worker
    # window before spending the shared deadline on instruction diagnostics.
    if rc!=3 or not raw or deadline-time.monotonic()<2:return rc,raw
    start=json.loads(raw.partition(b'\n')[0])
    end=json.loads(raw.rstrip(b'\n').rsplit(b'\n',1)[-1])
    if (start.get('isolation')!='linux-seccomp-v1' or start.get('effects_only') or
        start.get('compact_retry') or end.get('event')!='limit' or
        end.get('reason') not in ('CPU budget','instruction budget') or
        b'"event":"blocked"' in raw):return rc,raw
    start['initial_steps']=end.get('observed_steps')
    code,chosen=run_compact(data,rc,raw,deadline,start,clean=True)
    head=json.loads(chosen.partition(b'\n')[0])
    if head.get('compact') or deadline-time.monotonic()<2:return code,chosen
    # CPU throughput can drop while other jobs are active. If the fastest
    # pass ran out of CPU without improving the trace, a more expensive
    # diagnostic pass is unlikely to get further. Spend the existing last
    # attempt on compact once more, with the same seed and deadline.
    attempt=head.get('compact_retry',{})
    # The worker has already used the final retry allocation.
    if attempt.get('pooled_retry'):return code,chosen
    # If compact found an error or wait without new effects, spend the
    # remaining retry on the original compiler to recover the actual site.
    if (start.get('local_source') and end.get('reason')=='instruction budget'
        and attempt.get('status') in ('error','suspended')):
        try:
            alt,other=capture(data,static_plan=True,local_source=True,deadline_cap=deadline,
                              replay_seed=start.get('replay_seed'))
            result=summarize(alt,other)
            if (alt in (0,1) and result['status'] in ('return','error','suspended')
                and extends_observations(raw,other,allow_equal=True)):
                return alt,with_header(other,initial_steps=start['initial_steps'],compact_retry=attempt)
            return code,with_header(chosen,detail_retry=dict(status=result['status'],reason=result.get('reason','')))
        except (TimeoutError,subprocess.TimeoutExpired,ValueError,RecursionError):
            return code,with_header(chosen,detail_retry=dict(status='interrupted'))
    if (attempt.get('status')=='limit' and attempt.get('reason')=='CPU budget'
        and deadline-time.monotonic()>=11):
        code,other=run_compact(data,rc,raw,deadline,start,clean=True)
        return code,with_header(other,prior_compact_retry=attempt)
    # If compact observed nothing new, retain the previous effects fallback.
    code,other=retry_effects(data,rc,chosen,deadline,clean=True)
    if 'compact_retry' in head and other!=chosen:
        other=with_header(other,compact_retry=head['compact_retry'])
    return code,other


def _clean_output(raw):
    # Drop only the static plan after collection. Changing compiler or
    # instrumentation settings here would change the path being displayed.
    if b'"static_ir":' not in raw:return raw
    prefix,sep,last=raw.rstrip(b'\n').rpartition(b'\n')
    tail=json.loads(last)
    if 'static_ir' not in tail:return raw
    del tail['static_ir']
    return prefix+sep+json.dumps(tail,ensure_ascii=False,separators=(',',':')).encode()+b'\n'

def recover_late_origins(data,raw,deadline,**options):
    """Add metadata only from an identical isolated execution prefix."""
    if b'"failed_call":' not in raw or time.monotonic()>=deadline:return raw
    lines=raw.splitlines(keepends=True)
    head=json.loads(lines[0])
    if head.get('isolation')!='linux-seccomp-v1' or head.get('replay_seed') is None:return raw
    def missing(row):
        return (row.get('failed_call') and row.get('call_pc') is not None and
                not row.get('nil_origins') and row.get('error_step',0)>49152)
    pending={i:row for i,line in enumerate(lines) if b'"failed_call":' in line
             and missing(row:=json.loads(line))}
    # Keep a bounded retry budget even for scripts that fail in a loop.
    for _ in range(2):
        if not pending or time.monotonic()+0.25>=deadline:break
        step=next(iter(pending.values()))['error_step']
        start=max(1,step-65535)
        try:
            params=_failure_options(head,deadline)
            params.update(options)
            _,other=capture(data,origin_from=start,**params)
            if not other:break
            trial=other.splitlines()
            again=json.loads(trial[0])
            if any(head.get(k)!=again.get(k) for k in ('isolation','script_path','profile','local_source',
                    'replay_seed','replay_epoch_ms','replay_tick_us','optimization','compact','effects_only')):break
            for i in range(1,min(len(trial),len(lines))):
                original=pending.get(i) or json.loads(lines[i])
                current=json.loads(trial[i])
                if any(original.get(k)!=current.get(k) for k in ('event','seq','thread','code','signal',
                           'call_pc','call_proto','error_step','stack_id','connection','callback_id')):break
                if i in pending and current.get('nil_origins'):
                    original.update(nil_origins=current['nil_origins'],origin_replayed=True)
                    lines[i]=json.dumps(original,separators=(',',':')).encode()+b'\n'
            pending={i:r for i,r in pending.items() if r['error_step']>step and not r.get('nil_origins')}
        except (TimeoutError,ValueError,KeyError,RuntimeError,subprocess.TimeoutExpired,OSError):break
    return b''.join(lines) if sum(map(len,lines))<=16*MIB else raw


def collect(data, binary, *, replay_seed=None, replay_epoch_ms=None, replay_tick_us=None, clean=False, local_source=True, buttons=True, retain_chunks=False, strict_services=False):
    # All retries and button trials inherit the caller's clock, scoped to
    # this request even when other collections are running concurrently.
    diagnostic_deadline=time.monotonic()+48
    token=_replay_clock.set((replay_epoch_ms,replay_tick_us))
    services=_strict_services.set(strict_services)
    try:
        retention=_retain_chunks.set(retain_chunks)
        try:
            rc,raw=_collect(data,binary,replay_seed=replay_seed,local_source=local_source)
            if binary=='logger-linux' and local_source:
                raw=recover_late_origins(data,raw,diagnostic_deadline,static_plan=True)
            if raw and (rc in (1,3) or b'"event":"task_error"' in raw or
                        b'"event":"callback_error"' in raw or b'"event":"suspended"' in raw):
                raw=diagnose_failure(data,binary,raw,diagnostic_deadline)
        finally:
            _retain_chunks.reset(retention)
        if buttons and binary=='logger-linux' and local_source and b'"event":"ui_choices"' in raw:
            raw=explore_buttons(data,raw)
        return rc,_clean_output(raw) if clean and binary=='logger-linux' else raw
    finally:
        _strict_services.reset(services)
        _replay_clock.reset(token)


def button_offer(raw):
    # Match the visible setup, including choices and owners, before attaching
    # any observations from a different VM. A seed alone is insufficient.
    prefix=[]
    for line in raw.splitlines():
        row=json.loads(line)
        if row['event']=='ui_choices':
            return row,prefix
        if row['event'] in ('output','call','write','source_load','blocked'):
            prefix.append((row['event'],row['code']))
    return None,None


def button_effects(raw,choice,skip_inputs=0):
    # Keep a bounded display projection. Never merge replay sequence numbers,
    # stacks, VM evidence or control flow into the unmodified primary path.
    entered=False
    effects=[]
    clipped=False
    remaining=512*1024
    last=None
    failure=None
    heap={}
    fire=None
    listeners={}
    scheduled={}
    stack_frames={}
    listener_bytes=96*1024
    listener_rows=512
    for line in raw.splitlines():
        row=json.loads(line)
        kind=row['event']
        if 'frames' in row and 'stack_id' in row:
            stack_frames[row['stack_id']]=row['frames']
        if kind=='ui_input':
            if skip_inputs:
                skip_inputs-=1
                continue
            if row.get('signal')!=choice['signal']:return dict(status='mismatch')
            entered=True
            heap={k:row[k] for k in ('heap_before','heap_after') if k in row}
            continue
        if not entered or kind=='ui_choices':continue
        # The first Fire belongs to the simulated input. Other signals (for
        # example a frame callback during task.wait) have different fire IDs.
        if kind=='call' and row.get('action')=='Fire' and fire is None:
            fire=row.get('fire')
        if (kind=='callback_begin' and fire is not None and row.get('fire')==fire
            and len(listeners)<16 and type(row.get('callback_thread')) is int):
            thread=row['callback_thread']
            listeners[thread]=dict(callback_id=row['callback_id'],connection=row['connection'],
                                   thread=thread,status='pending',rows=[])
            if type(row.get('observed_steps')) is int:listeners[thread]['start_step']=row['observed_steps']
        thread=row.get('callback_thread',row.get('thread'))
        listener=listeners.get(thread) or scheduled.get(thread)
        if (listener and kind=='task_schedule' and len(scheduled)<48 and
            type(row.get('task_thread')) is int and row['task_thread'] not in scheduled):
            child=dict(thread=row['task_thread'],status='pending',rows=[])
            scheduled[child['thread']]=child
            listener.setdefault('tasks',[]).append(child)
        if listener and listener['status']=='pending' and kind in ('callback_end','task_end','callback_error','task_error'):
            listener['status']='error' if kind.endswith('_error') else 'returned'
            start=listener.pop('start_step',None)
            if type(start) is int and type(row.get('observed_steps')) is int and row['observed_steps']>=start:
                listener['elapsed_steps']=row['observed_steps']-start
        if kind in ('callback_error','task_error') and failure is None:failure=kind
        last=kind
        if kind in ('step','branch_summary','line_summary','call_summary','condition','condition_limit',
                    'calculation','task_resume') or (kind=='source_load' and row.get('compiled')):
            continue
        if kind=='read' and row.get('cached_value'):continue
        if kind=='call' and row.get('action')=='Fire' and not effects:continue
        if kind=='return' and row['code']=='-- finished':continue
        code=row['code']
        if kind=='error' and not code.startswith('--'):code='-- error: '+code
        if kind=='return':code='-- entry '+code
        if kind in ('error','return','protected_error','callback_error','task_error'):
            code=code.replace('\r','\\r').replace('\n','\\n')
        size=len(code.encode('utf8'))
        # Reserve a bounded projection for the listener itself, even if a
        # different thread fills the timeline before this one resumes.
        if (listener and row.get('thread')==thread and kind not in ('callback_begin','callback_yield',
                'callback_end','task_end') and not listener.get('clipped')):
            item={k:row[k] for k in ('event','thread','seq','line','stack_id','frame_calls','recent_branch',
                                    'stack_omitted','clipped','external','action','timed_out',
                                    'failed_call','failed_operation','call_proto','call_pc','argument_count','error_host','protected_by',
                                    'nil_origins','error_step','task_thread','callback_id','connection','params','vararg') if k in row}
            item['code']=code
            frames=stack_frames.get(row.get('stack_id'),[])
            if len(frames)==1:item['listener_root']=True
            if kind=='protected_error' and row.get('protected_by')=='pcall' and frames:
                item['frames']=frames
            cost=len(json.dumps(item,ensure_ascii=False).encode('utf8'))
            if listener_rows and cost<=listener_bytes:
                listener['rows'].append(item)
                listener_bytes-=cost
                listener_rows-=1
            else:listener['clipped']=True
        if clipped or len(effects)>=4096 or size>remaining:
            clipped=True
            continue
        remaining-=size
        effects.append({k:row[k] for k in ('event','seq','line','thread','stack_id','callback_id',
                         'callback_thread','connection','fire','action','external','recent_branch',
                         'failed_call','failed_operation','call_proto','call_pc','argument_count','error_host','protected_by',
                         'nil_origins','error_step','task_thread','params','vararg') if k in row})
        effects[-1]['code']=code
    if not entered or last not in ('return','suspended','error','limit'):return dict(status='interrupted')
    if last=='return' and failure:last=failure
    return dict(status=last,rows=effects,clipped=clipped,callbacks=list(listeners.values()),**heap)


def explore_buttons(data,raw):
    from concurrent.futures import ThreadPoolExecutor
    head=json.loads(raw.partition(b'\n')[0])
    tail=json.loads(raw.rstrip(b'\n').rsplit(b'\n',1)[-1])
    if (head.get('isolation')!='linux-seccomp-v1' or not head.get('local_source')
        or tail['event'] not in ('return','suspended','limit')
        or (tail['event']=='limit' and tail.get('reason')!='event budget')):
        return raw
    offer,prefix=button_offer(raw)
    if not offer or not offer['choices']:return raw
    if offer['phase']=='timer' and tail['event']=='return':return raw
    compact=head.get('compact') is True
    light=head.get('effects_only') is True
    deadline=time.monotonic()+26
    # Preserve the click-only budget, reserve independent trials for
    # distinct listener types even in compact traces.
    choices=offer['choices'][:2 if light else 6]
    for item in offer['choices'][len(choices):]:
        if len(choices)>=12:break
        if item['event'] not in ('Activated','MouseButton1Click','Idled'):
            choices.append(item)
    def replay(choice,trail=(),expected=None):
        if deadline-time.monotonic()<0.25:return dict(status='deadline')
        try:
            sequence=(*trail,choice['signal'])
            opts=dict(local_source=True,ui_choice=sequence,inspect_next_menu=len(sequence)<4,
                replay_seed=head['replay_seed'],effects_only=light,compact=compact,
                optimize=head.get('optimization')==1,pooled_retry=head.get('pooled_retry') is True,
                float_angle=head.get('angle_sqrt')=='float32',opaque_geometry=head.get('opaque_geometry') is True,
                limit=4000000000 if compact else 500000000 if light else 50000000)
            rc,other=capture(data,deadline_cap=deadline,**opts)
            if not other or rc not in (0,1,3):return dict(status='interrupted')
            again,before=button_offer(other)
            if not again:
                stopped=json.loads(other.rstrip(b'\n').rsplit(b'\n',1)[-1])
                return dict(status='not_reached',reason=stopped['code'][:100])
            if before!=prefix or again['phase']!=offer['phase'] or again['choices']!=offer['choices']:
                return dict(status='mismatch')
            other=recover_late_origins(data,other,deadline,**opts)
            menus=[]
            seen=[]
            inputs=[]
            for line in other.splitlines():
                r=json.loads(line)
                if r['event']=='ui_choices':
                    menus.append(r['choices'])
                    if len(menus)==len(sequence) and expected is not None and (
                        seen!=expected or choice not in menus[-1]):return dict(status='mismatch')
                if r['event']=='ui_input' and (not menus or len(menus)>len(sequence)
                        or r.get('signal')!=sequence[len(menus)-1]):return dict(status='mismatch')
                if r['event']=='ui_input':inputs.append(r['signal'])
                if r['event'] in ('ui_input','call','write','output','blocked','source_load','protected_error','callback','task_schedule'):
                    seen.append((r['event'],r['code'],r.get('thread'),r.get('connection'),r.get('callback_id')))
                if len(menus)>len(sequence):break
            if tuple(inputs)!=sequence:return dict(status='mismatch')
            result=button_effects(other,choice,len(trail))
            if len(menus)>len(sequence) and result['status']=='return':
                # A changed label alone is not a new listener. Explicitly
                # exercise the bounded drag sequence on existing signals.
                new=[c for c in menus[-1] if not any(c['signal']==old['signal'] for menu in menus[:-1] for old in menu)]
                phase=choice['event']
                if phase=='InputBegan' and not trail and choice['name']!='userInputService':
                    for event in ('InputChanged','InputEnded'):
                        new.extend(c for c in menus[-1] if c['event']==event and c not in new)
                elif phase=='InputChanged' and len(trail)==1:
                    new.extend(c for c in menus[-1] if c['event']=='InputEnded' and c not in new)
                if new:result['_next']=(new,seen)
            return result
        except (ValueError,TimeoutError,RuntimeError,subprocess.TimeoutExpired,OSError,KeyError):
            return dict(status='interrupted')
    with ThreadPoolExecutor(max_workers=2) as pool:
        # Thread-pool workers do not inherit the request clock or service policy.
        from contextvars import copy_context
        trials=[pool.submit(copy_context().run,replay,choice) for choice in choices]
        paths=[dict(choice,**trial.result()) for choice,trial in zip(choices,trials)]
        # Run siblings within the same two-worker limit. Consume results
        # in menu order so scheduling cannot affect which paths get shown.
        level=paths[:]
        while level:
            pending=[]
            for path in level:
                follow=path.pop('_next',None)
                if not follow:continue
                trail=(*path.get('via',[]),path['signal'])
                for choice in follow[0]:
                    if len(paths)+len(pending)>=min(16,len(choices)+6) or time.monotonic()+0.25>=deadline:break
                    task=pool.submit(copy_context().run,replay,choice,trail,follow[1])
                    pending.append((choice,trail,task))
            level=[dict(choice,via=list(trail),**task.result()) for choice,trail,task in pending]
            paths.extend(level)
    # Keep the primary timeline intact, including the original terminal
    # event. Reports and clients without a JS renderer use the text form.
    lines=raw.splitlines(keepends=True)
    index=offer['seq']-1
    if not 0<=index<len(lines) or json.loads(lines[index])!=offer:return raw
    available=16*MIB-len(raw)+len(lines[index])
    while True:
        offer.update(ui_paths=paths,ui_skipped=len(offer['choices'])-sum('via' not in p for p in paths))
        offer['code']=button_code(offer)
        encoded=json.dumps(offer,separators=(',',':')).encode()+b'\n'
        if len(encoded)<=available:
            lines[index]=encoded
            return b''.join(lines)
        if not paths:return raw
        paths.pop()


def button_code(offer):
    sections=[]
    for i,path in enumerate(offer['ui_paths'],1):
        label=json.dumps(path['label'],ensure_ascii=False).replace('\u2028',' ').replace('\u2029',' ')
        via=''.join(str(i)+' → ' for i in path.get('via',[]))
        summary=f"-- Simulated {via}{path['name']}.{path['event']} · {label} · {path['status']}"
        rows=path.get('rows')
        if rows is None:
            sections.append(summary)
            continue
        lines=[summary,f'local function simulatedInput{i}()']
        for row in rows:
            lines.extend('    '+line for line in row['code'].split('\n'))
        if path.get('clipped'):lines.append('    -- partial replay')
        lines.append('end')
        sections.append('\n'.join(lines))
    if offer['ui_skipped']:sections.append(f"-- {offer['ui_skipped']} additional inputs not explored")
    return '\n\n'.join(sections)


def _collect(data, binary, *, replay_seed=None, local_source=True):
    """Retry only observed ABI-sensitive formats. Never join paths across runs."""
    deadline=time.monotonic()+30
    if binary=='logger-linux' and replay_seed is None:
        # Only the controller draws entropy. All workers in one analysis replay it.
        replay_seed=int.from_bytes(os.urandom(7),'little')>>3
    kwargs = dict(static_plan=True,limit=INITIAL_STEPS if local_source else 50_000_000) if binary=='logger-linux' else {}
    rc,raw=capture(data,binary=binary,replay_seed=replay_seed,
                   local_source=local_source and binary=='logger-linux',**kwargs)
    if binary=='logger-linux':
        if rc==1:return retry_geometry(data,rc,raw,deadline,False)
        if local_source:return clean_retry(data,rc,raw,deadline)
        rc,raw=retry_effects(data,rc,raw,deadline)
        return retry_compact(data,rc,raw,deadline)
    if binary!='logger53-linux' or rc not in (0,1,3):return rc,raw
    sized=b'"event":"dump"' in raw or b'"event":"pack_size"' in raw
    long_used=b'"event":"pack_long"' in raw
    if not (sized or long_used):return rc,raw
    result=summarize(rc,raw)
    first=dict(bits=64,long_bits=64,status=result['status'],outcome=result.get('outcome'))
    attempts=[first]
    if rc==1 and result.get('outcome')=='unresolved' and result['status']=='error':
        # LP64 is the initial run. For long alone, LLP64 covers the other width.
        pending=[(32,32)] if sized else []
        if long_used:pending.append((64,32))
        for bits,long_bits in pending:
            entry=dict(bits=bits,long_bits=long_bits,status='interrupted',outcome='unresolved')
            attempts.append(entry)
            try:
                alt,other=capture(data,binary=binary,dump32=bits==32,llp64=bits==64,deadline_cap=deadline)
                detail=summarize(alt,other)
            except (ValueError,TimeoutError,subprocess.TimeoutExpired,RecursionError):
                continue
            entry.update(status=detail['status'],outcome=detail.get('outcome'))
            if detail.get('outcome') in ('dynamic_load','returned') and alt in (0,1,3):
                return alt,annotate_layout(other,entry,attempts)
            if len(pending)==1 and alt==1:
                if bits==64 and (b'"event":"dump"' in other or b'"event":"pack_size"' in other):
                    pending.append((32,32))
                elif bits==32 and b'"event":"pack_long"' in other:
                    pending.append((64,32))
    return rc,annotate_layout(raw,first,attempts)

def visited_ir(tail):
    """Retained sites in this execution only. Exclude static and retry data."""
    for f in tail.get('trace_ir',{}).get('functions',[]):
        for op in f['ops']:
            if op[2]:yield f['id'],op[0],op[2]
    for p in tail.get('ir_windows',{}).get('pages',[]):
        for op in p['ops']:
            if op[2]:yield p['proto'],op[0],op[2]


def indexed_visits(archive):
    """One low bit per word. Compare only archives with the same immutable stream."""
    import base64
    size,words=archive['coverageBytes'],archive['words']
    if not (0<size<=24*MIB and 0<words<=4*MIB):raise ValueError('coverage size')
    raw=base64.b64decode(archive['visits']+'===',validate=False)
    def token(buf,i):
        n=0
        for shift in range(0,35,7):
            if i>=len(buf):break
            b=buf[i]
            i+=1
            n|=(b&127)<<shift
            if b<128:return n,i
        raise ValueError('coverage integer')
    buf=bytearray()
    i=0
    while i<len(raw):
        tag=raw[i]
        i+=1
        if tag<128:
            n=tag+1
            if i+n>len(raw) or len(buf)+n>size:raise ValueError('coverage literal')
            buf.extend(raw[i:i+n])
            i+=n
        else:
            n=tag-128+4
            if tag==255:
                extra,i=token(raw,i)
                n+=extra
            if i+2>len(raw) or len(buf)+n>size:raise ValueError('coverage copy')
            back=raw[i]+256*raw[i+1]
            i+=2
            if not 0<back<=len(buf):raise ValueError('coverage distance')
            pos=len(buf)-back
            if n<=back:buf.extend(buf[pos:pos+n])
            else:buf.extend((buf[pos:]*((n+back-1)//back))[:n])
    if len(buf)!=size:raise ValueError('coverage length')
    mask=bytearray(words)
    i=offset=0
    while i<len(buf):
        n,i=token(buf,i)
        hits,i=token(buf,i)
        if not 0<n<=words-offset:raise ValueError('coverage run')
        if hits:
            _,i=token(buf,i)
            mask[offset:offset+n]=b'\1'*n
        offset+=n
    if offset!=words:raise ValueError('coverage words')
    return int.from_bytes(mask,'little')


def same_index(a,b):
    return bool(a and b and all(a.get(k)==b.get(k) for k in
                ('version','root','functions','sites','words','bytes','ops','code')))


def observations(records, *, indexed=None):
    """Only stable scalar observations, scoped to this worker, never handles."""
    import hashlib
    tail=records[-1]
    def fingerprint(values):
        return hashlib.sha256(json.dumps(values,separators=(',',':')).encode()).hexdigest()
    ordered=[(r['event'],r.get('thread'),r.get('proto'),r.get('pc'),r.get('destination'),r.get('result'))
             for r in records if r['event'] in ('step','condition')]
    detail=tail.get('detail_trace',{})
    # In summary mode the tape can distinguish call order even when counts agree.
    tape=[(op[2],op[4],op[5],op[7],op[12]) for op in detail.get('ops',[]) if len(op)>=13]
    counts=sorted((r['proto'],r['pc'],r['target'],r['jumps'],r['passes'],r['unknown'])
                  for r in records if r['event']=='branch_summary')
    outputs=[r['code'] for r in records if r['event']=='output']
    effects=[(r['event'],r.get('code')) for r in records if r['event'] in ('call','write','source_load')]
    archive=tail.get('ir_index')
    if archive and indexed is None:indexed=indexed_visits(archive)
    sites=[] if archive else sorted(visited_ir(tail))
    visited=indexed.bit_count() if archive else len(sites)
    missing=[]
    if any(r['event']=='condition_limit' for r in records):missing.append('sampled')
    if detail.get('clipped'):missing.append('detail clipped')
    if not ordered and not tape:missing.append('no order')
    if not visited:missing.append('no instruction coverage')
    elif not archive and tail.get('ir_windows'):missing.append('partial instruction coverage')
    if tail.get('summary_partial'):missing.append('partial summary')
    summary=dict(counts=counts[:64],outputs=[s[:256] for s in outputs[:16]],
                 order=ordered[:64],sites=visited,terminal=tail['event'],missing=missing,
                 result=tail.get('code','')[:256],events=len(records),
                 clipped=len(counts)>64 or len(outputs)>16 or len(ordered)>64 or
                 any(len(s)>256 for s in outputs) or len(tail.get('code',''))>256)
    marks={k:fingerprint(v) for k,v in dict(summary=counts,order=[ordered,tape],
           outputs=outputs,effects=effects,result=tail.get('code'),visits=sites,missing=missing).items()}
    if archive:
        digest=hashlib.sha256(archive['code'].encode('ascii'))
        digest.update(b'|')
        digest.update(archive['visits'].encode('ascii'))
        marks['visits']=digest.hexdigest()
    return summary,marks


def profile_conditions(records):
    """Only direct, complete reads compared with one literal are replayable."""
    import re
    by_seq={r.get('seq'):r for r in records if r.get('profile_field')}
    profile=records[0].get('profile',{})
    seen=set()
    for row in records:
        if row.get('event')!='condition' or type(row.get('result')) is not bool:continue
        if any(row.get(k) for k in ('inputs_partial','expression_partial','key_dependency','numeric_for')):continue
        ids=row.get('inputs',[])
        if len(ids)!=1 or ids[0] not in by_seq:continue
        read=by_seq[ids[0]]
        field=read['profile_field']
        path=row.get('input_expression','')
        if (not path or field not in profile or read.get('thread')!=row.get('thread') or
                read.get('code')!='do local _ = '+path+' end'):continue
        operand,sep,actual=row.get('values','').partition(' = ')
        if not sep or len(operand)>256 or actual!=json.dumps(profile[field]):continue
        predicate=row.get('predicate','')
        pair=re.fullmatch(r'(\S+) (==|~=|<=|>=|<|>) (\S+)',predicate)
        if not pair:continue
        left,operator,right=pair.groups()
        if left==operand:literal=right
        elif right==operand:
            literal=left
            operator={'<':'>','>':'<','<=':'>=','>=':'<=','==':'==','~=':'~='}[operator]
        else:continue
        if not re.fullmatch(r'-?[0-9]{1,16}|"[a-zA-Z0-9_-]{0,128}"',literal):continue
        value=json.loads(literal)
        if type(value)!=type(profile[field]):continue
        key=field,operator,value,row['result']
        if key in seen:continue
        seen.add(key)
        yield dict(field=field,operator=operator,constant=value,predicate=predicate,
                   result=row['result'],line=row.get('line'),seq=row.get('seq'))
        if len(seen)>=32:return


def alternate_value(condition):
    value=condition['constant']
    op=condition['operator']
    result=condition['result']
    if op in ('==','~='):
        if result==(op=='~='):return value
        if isinstance(value,str):return 'Other' if value!='Other' else 'Player'
        return 0 if value else 1
    if type(value) is not int:return None
    if op=='<':return value if result else value-1
    if op=='<=':return value+1 if result else value
    if op=='>':return value if result else value+1
    if op=='>=':return value-1 if result else value


def explore(data, *, profile=None):
    """Separate workers, one primary event stream, bounded coverage deltas."""
    deadline=time.monotonic()+23
    seed=int.from_bytes(os.urandom(6),'little')
    rc,raw=capture(data,replay_seed=seed,deadline_cap=deadline,static_plan=True,local_source=True,profile=profile)
    lines=raw.splitlines()
    if not lines:return rc,raw
    attempts=[]
    extra=[]
    base_profile=json.loads(lines[0]).get('profile',{})
    primary_run=dict(profile=base_profile,seed=seed,conditions=[])
    def finish(reason,covered=False):
        metadata=dict(primary=primary_run,attempts=attempts,added=extra,stop=reason,static_sites_covered=covered)
        if len(raw)>10*MIB:
            out=with_header(raw,exploration_stop=reason)
        else:
            end['exploration']=metadata
            lines[-1]=json.dumps(end,ensure_ascii=True,separators=(',',':')).encode()
            out=b'\n'.join(lines)+b'\n'
        return rc,out if len(out)<=16*MIB else raw
    if len(raw)>10*MIB:return finish('primary size limit')
    end=json.loads(lines[-1])
    if rc or end.get('event')!='return':return finish('primary incomplete')
    primary=end.get('trace_ir',{})
    def coverage(tail):
        return {(proto,pc) for proto,pc,hits in visited_ir(tail)}
    def branches(records):
        return {(r['proto'],r['pc'],r['destination']) for r in records
                if r['event']=='condition' and 'destination' in r}
    def risky(records):
        return any(r['event'] in ('blocked','task_error','callback_error','limit') for r in records)
    records=list(map(json.loads,lines))
    primary_run['conditions']=list(profile_conditions(records))
    if risky(records):return finish('primary blocked or callback failure')
    base_index=end.get('ir_index')
    bitmap=indexed_visits(base_index) if base_index else None
    seen=coverage(end)
    edges=branches(records)
    if not edges and not end.get('vm_ir') and not any(r['event']=='branch_summary' for r in records):
        return finish('no recorded decision')
    _,primary_marks=observations(records,indexed=bitmap)
    fingerprints={tuple(primary_marks.values())}
    root=next((f for f in primary.get('functions',[]) if f['id']==primary.get('root')),None)
    window=end.get('ir_windows',{})
    if not root and window:
        root=dict(id=window['root'],locals=[],ops=[
            op for p in window['pages'] if p['proto']==window['root'] for op in p['ops'] if op[2]])
    vararg=bool(root and any(len(op)>4 and op[4]=='GETVARARGS' for op in root['ops']))
    static=end.get('static_ir',{})
    reachable_candidates={(f['id'],op[0]) for f in static.get('functions',[])
                          for op in f['ops'] if len(op)==12}
    inputs={name for reg,start,stop,name in root['locals'] if any(
        len(op)>5 and op[4]=='GETVARARGS' and op[5]==reg and op[1]==start for op in root['ops'])} if root else set()
    rng=not static or any(len(op)==12 and op[10] in ('"random"','"Random"','"randomseed"','"noise"')
        for f in static.get('functions',[]) for op in f['ops'])
    planned=[]
    tried=set()
    profiles=[]
    queued={tuple(sorted(base_profile.items()))}
    def schedule_profiles(conditions,current,arg,replay):
        for c in conditions:
            value=alternate_value(c)
            if value is None:continue
            candidate={**current,c['field']:value}
            key=tuple(sorted(candidate.items()))
            if key in queued:continue
            try:profile_args(candidate)
            except ValueError:continue
            queued.add(key)
            profiles.append((candidate,arg,replay))
            if len(profiles)>=7:break
    schedule_profiles(primary_run['conditions'],base_profile,None,seed)
    def schedule(records):
        # Try comparison constants and their neighbours, never evaluate text.
        if not vararg:return
        import re
        choices=[]
        def rank(row):
            names=re.findall(r'[a-zA-Z_]\w*',row.get('predicate',''))
            if root and row.get('proto')==root['id'] and inputs.intersection(names):return 0
            if ' = nil' in row.get('values',''):return 1
            return 2
        for row in sorted((r for r in records if r.get('event')=='condition'),key=rank):
            pair=re.fullmatch(r'(\w+) (?:==|~=|<|>|<=|>=) (\w+|-?[0-9]+)',row.get('predicate',''))
            if not pair:continue
            for s in pair.groups():
                if s in ('true','false'):choices.append(s)
                elif re.fullmatch(r'-?[0-9]{1,9}',s):
                    n=int(s)
                    choices.extend([str(n),str(n+1),str(n-1)])
            if len(choices)>=12:break
        for s in reversed(choices):
            if s not in tried and (s,seed) not in planned:planned.insert(0,(s,seed))
    if vararg:planned=[(a,seed) for a in ('true','false','0','1','-1')]
    schedule(records)
    if rng:
        for i in range(1,8):planned.append((None,i if seed!=i else 8))
        if vararg:planned.insert(2,(None,9))
    size=0
    while (profiles or planned) and len(attempts)<7 and time.monotonic()+0.2<deadline:
        if profiles:
            current_profile,arg,replay=profiles.pop(0)
        else:
            current_profile=base_profile
            arg,replay=planned.pop(0)
            tried.add(arg)
        trial=dict(arg=arg,seed=replay,trial=len(attempts)+1,retained=False,
                   profile=current_profile,conditions=[])
        attempts.append(trial)
        try:
            code,buf=capture(data,limit=2000000,replay_seed=replay,probe_arg=arg,local_source=True,profile=current_profile,
                             deadline_cap=min(deadline,time.monotonic()+2.5))
        except (ValueError,TimeoutError,subprocess.TimeoutExpired):
            trial.update(status='budget',reason='worker budget')
            break
        trial.update(exit=code,bytes=len(buf))
        if code or len(buf)>4*MIB:
            trial.update(status='incomplete',reason='size limit' if len(buf)>4*MIB else 'incomplete')
            if buf and len(buf)<=4*MIB:
                last=json.loads(buf.splitlines()[-1])
                trial['terminal']=last.get('event')
                trial['stop']=str(last.get('reason',''))[:160]
            if code==3:break
            continue
        other=list(map(json.loads,buf.splitlines()))
        if other:trial['conditions']=list(profile_conditions(other))
        if not other or other[-1].get('event')!='return' or risky(other):
            trial.update(status='skipped',reason='blocked or incomplete')
            continue
        tail=other[-1]
        covered=coverage(tail)
        new=branches(other)
        archive=tail.get('ir_index')
        current=indexed_visits(archive) if archive else None
        shared=same_index(base_index,archive)
        added_sites=(current&~bitmap).bit_count() if shared else len(covered-seen)
        trial.update(status='return',sites=added_sites,edges=len(new-edges))
        if base_index or archive:trial['comparable_index']=shared
        observed,marks=observations(other,indexed=current)
        changes=[k for k,v in marks.items() if primary_marks[k]!=v]
        if trial['sites']:changes.append('site')
        if trial['edges']:changes.append('destination')
        trial.update(changes=changes,missing=observed['missing'],events=len(other))
        signature=tuple(marks.values())
        if signature in fingerprints and not trial['sites'] and not trial['edges']:
            trial['reason']='duplicate'
            continue
        fragment={k:tail[k] for k in ('trace_ir','ir_windows','vm_ir') if k in tail}
        if tail.get('ir_index'):
            # Only the immutable stream can be shared across workers.
            if shared:
                fragment['index_coverage']={k:archive[k] for k in ('coverageBytes','visits')}
            else:fragment['ir_index']=archive
        if current_profile!=base_profile:fragment['profile_trial']=True
        fragment.update(trial=len(attempts),observations=observed)
        cost=len(json.dumps(fragment))
        if size+cost>2*MIB:
            trial['reason']='retention limit'
            break
        size+=cost
        fingerprints.add(signature)
        trial.update(reason='retained',retained=True)
        extra.append(fragment)
        if shared:bitmap|=current
        if shared or not (base_index or archive):seen.update(covered)
        edges.update(new)
        schedule_profiles(trial['conditions'],current_profile,arg,replay)
        schedule(other)
    stop=('inputs exhausted' if not (planned or profiles) else 'trial limit' if len(attempts)>=7 else 'deadline')
    if attempts and attempts[-1]['reason'] in ('worker budget','retention limit'):stop=attempts[-1]['reason']
    if attempts and attempts[-1].get('exit')==3:stop='worker limit'
    return finish(stop,bool(not window and reachable_candidates and reachable_candidates<=seen))


if __name__=='__main__':
    if '--legacy53-stdin' in sys.argv[1:]:
        if sys.argv[1:]!=['--legacy53-stdin']:
            sys.exit('Legacy Lua 5.3 requires a standalone stdin request')
        import secrets
        verify('logger53-linux')
        rc,out=capture(sys.stdin.buffer.read(MAX+1),binary='logger53-linux',
                       legacy53=True,table_seed=secrets.randbits(32),retain_legacy_chunks=True)
        if rc not in (0,1,3) or not out:
            sys.exit('Legacy Lua 5.3 worker interrupted')
        sys.stdout.buffer.write(out)
        sys.exit(rc)
    if sys.argv[1:]==['--compile53-stdin']:
        # A distinct entry point prevents older controllers from treating
        # the diagnostic copy as a normal --stdin execution request.
        verify('logger53-linux')
        rc,out=capture(sys.stdin.buffer.read(MAX+1),binary='logger53-linux',compile_only=True)
        if rc not in (0,1) or not out:
            sys.exit('Compiler diagnostics unavailable')
        sys.stdout.buffer.write(out)
        sys.exit(rc)
    binary='logger53-linux' if '--lua53' in sys.argv[2:] else 'logger-linux'
    seed=None
    if '--replay-seed' in sys.argv[2:]:
        value=sys.argv[sys.argv.index('--replay-seed',2)+1:][:1]
        if (binary!='logger-linux' or sys.argv.count('--replay-seed')!=1 or not value or
            not value[0].isascii() or not value[0].isdigit() or len(value[0])>16 or int(value[0])>=2**53):
            sys.exit('Invalid Luau replay seed')
        seed=int(value[0])
    epoch=None
    if '--replay-epoch-ms' in sys.argv[2:]:
        value=sys.argv[sys.argv.index('--replay-epoch-ms',2)+1:][:1]
        if (binary!='logger-linux' or sys.argv.count('--replay-epoch-ms')!=1 or not value or
            not value[0].isascii() or not value[0].isdigit() or len(value[0])>15 or int(value[0])>253402300799999):
            sys.exit('Invalid Luau replay epoch')
        epoch=int(value[0])
    tick=None
    if '--replay-tick-us' in sys.argv[2:]:
        value=sys.argv[sys.argv.index('--replay-tick-us',2)+1:][:1]
        if (epoch is None or sys.argv.count('--replay-tick-us')!=1 or not value or
            not value[0].isascii() or not value[0].isdigit() or len(value[0])>7 or
            not 1<=int(value[0])<=1000000):
            sys.exit('Invalid Luau replay tick')
        tick=int(value[0])
    verify(binary)
    if '--http-stubs' in sys.argv[2:]:
        values=sys.argv[sys.argv.index('--http-stubs',2)+1:][:1]
        if binary!='logger-linux' or len(values)!=1 or sys.argv.count('--http-stubs')!=1:
            sys.exit('Invalid HTTP stub manifest')
        try:_stubs=read_stubs(values[0])
        except (OSError,ValueError,RecursionError) as exc:sys.exit(f'Invalid HTTP stubs. {exc}')
    if '--profile' in sys.argv[2:] or '--profile-json' in sys.argv[2:]:
        flag='--profile' if '--profile' in sys.argv[2:] else '--profile-json'
        values=sys.argv[sys.argv.index(flag,2)+1:][:1]
        if (binary!='logger-linux' or len(values)!=1 or
            sys.argv.count('--profile')+sys.argv.count('--profile-json')!=1):
            sys.exit('Invalid Luau environment profile')
        try:
            _profile=read_profile(values[0]) if flag=='--profile' else json.loads(values[0])
            profile_args(_profile)
        except (OSError,ValueError,RecursionError) as exc:
            sys.exit(f'Invalid profile. {exc}')
    if '--script-path' in sys.argv[2:]:
        values=sys.argv[sys.argv.index('--script-path',2)+1:][:1]
        if len(values)!=1 or sys.argv.count('--script-path')!=1:sys.exit('Invalid Luau script path')
        _script_path=values[0]
    strict='--strict-services' in sys.argv[2:]
    if strict and (sys.argv[1]!='--stdin' or binary!='logger-linux' or '--explore' in sys.argv):
        sys.exit('Strict service lookup requires a local Luau trace')
    if sys.argv[1]=='--stdin':
        data=sys.stdin.buffer.read(MAX+1)
        if '--explore' in sys.argv:
            if binary!='logger-linux' or seed is not None or epoch is not None:sys.exit('Invalid exploration mode')
            rc,out=explore(data)
        else:
            rc,out=collect(data,binary,replay_seed=seed,replay_epoch_ms=epoch,replay_tick_us=tick,strict_services=strict,
                           clean='--clean' in sys.argv[2:],retain_chunks='--retain-chunks' in sys.argv[2:])
        if rc not in (0,1,3) or not out:
            sys.exit('Isolated worker interrupted')
        sys.stdout.buffer.write(out)
        sys.exit(rc)
    print('Isolation checks passed',flush=True)
    dest=None
    if '--report' in sys.argv:
        import tempfile
        dest=Path(tempfile.mkdtemp(dir=ROOT/'.build',prefix='isolated-traces-'))
        print(dest.name,flush=True)
    for path in sorted(Path(sys.argv[1]).glob('*.lua')):
        if not stat.S_ISREG(path.lstat().st_mode):continue
        try:
            with path.open('rb') as stream:
                rc,out=collect(stream.read(MAX+1),binary,replay_seed=seed,replay_epoch_ms=epoch,replay_tick_us=tick)
                result=summarize(rc,out)
                if dest is not None:
                    (dest/(path.name+'.jsonl')).write_bytes(out)
        except (ValueError,TimeoutError,subprocess.TimeoutExpired,RecursionError,KeyError,TypeError) as e:
            result=dict(status=type(e).__name__)
        record=json.dumps([path.name,result],ensure_ascii=True)
        if dest is not None:
            with (dest/'results.jsonl').open('a',encoding='ascii') as file:print(record,file=file)
        print(record,flush=True)
