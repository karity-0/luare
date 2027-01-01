"""Optional karity-logger adapter. Never run a guest from a report or HTTP request."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import uuid
import time


LOGGER_ROOT = Path(__file__).resolve().parent / "logger"


def executable() -> Path:
    override = os.environ.get("LUARE_LOGGER")
    if override:
        return Path(override).expanduser().resolve()
    name = "karity-logger.exe" if os.name == "nt" else "karity-logger"
    return LOGGER_ROOT / ".build" / "native" / name


MAX_SOURCE=10*1024*1024
MAX_REPORT=16*1024*1024


def logger_environment(directory):
    """Keep host tokens and runtime hooks out of the native process."""
    env={key:os.environ[key] for key in ("SystemRoot","WINDIR")
         if os.name=="nt" and key in os.environ}
    env.update({name:os.fspath(directory) for name in ("TMP","TEMP","TMPDIR")})
    return env


class TraceControl(threading.Event):
    """Cancellation and a bounded preview for one approved desktop trace."""
    def __init__(self):
        super().__init__()
        self._lock=threading.Lock()
        self._latest=None
        self._tail=[]
        self._seen=0
        self._started=None

    def sample(self,reader,now):
        if self._started is None:
            self._started=now
        # Independent handle: never seek the child's stdout file pointer.
        # Read only a bounded recent window. Final parsing uses the full file.
        size=os.fstat(reader.fileno()).st_size
        if size>self._seen:
            first=max(self._seen,size-256*1024)
            reader.seek(first)
            raw=reader.read(size-first)
            end=raw.rfind(b"\n")+1
            if end:
                lines=raw[:end].split(b"\n")
                if first>self._seen:
                    # This window can begin inside a JSON object.
                    lines=lines[1:]
                    self._tail.clear()
                self._seen=first+end
                # Only eight visible records survive each preview. Read newest first.
                latest=[]
                for line in reversed(lines):
                    if not line.strip():
                        continue
                    try:
                        record=json.loads(line)
                    except (ValueError,RecursionError):
                        continue
                    if not isinstance(record,dict):
                        continue
                    kind=record.get("event")
                    code=record.get("code")
                    if not isinstance(code,str) or kind in ("start","calculation","condition","condition_limit","step","line_summary","branch_summary","call_summary"):
                        continue
                    number=record.get("line")
                    latest.append({"line":number if type(number) is int else -1,
                                       "code":code[:320]+("…" if len(code)>320 else "")})
                    if len(latest)==8:
                        break
                self._tail=(self._tail+latest[::-1])[-8:]
        with self._lock:
            self._latest={"elapsed_ms":int((now-self._started)*1000),
                          "bytes":size,"rows":list(self._tail)}

    def progress(self):
        with self._lock:
            return None if self.is_set() else self._latest


def _open_reader(path,flags):
    # Windows requires delete sharing to reopen a delete-on-close file.
    return os.open(path,flags|getattr(os,"O_TEMPORARY",0))


def parse_records(raw: bytes) -> tuple[list, bool]:
    """Decode UTF-8 JSONL without guessing a different encoding for each row."""
    rows=[]
    decode=json.JSONDecoder().raw_decode
    for data in raw.splitlines():
        data=data.strip(b" \t")
        if not data:
            continue
        if len(rows)>=20000:
            return rows,True
        text=data.decode("utf-8")
        row,end=decode(text)
        if end!=len(text) or not isinstance(row,dict) or not isinstance(row.get("event"),str):
            raise ValueError("Invalid logger event")
        rows.append(row)
    return rows,False


def capture(args, directory, cancel=None, *, timeout=12, max_bytes=MAX_REPORT, stdin=subprocess.DEVNULL):
    """Retain only complete JSONL records when the trace child is stopped."""
    if cancel is not None and cancel.is_set():
        raise RuntimeError("Execution cancelled.")
    reason=None
    with (tempfile.NamedTemporaryFile(prefix="luare-output-") as out,
          open(out.name,"rb",buffering=0,opener=_open_reader) as reader,
          tempfile.TemporaryFile() as err):
        with subprocess.Popen(args, cwd=directory, stdin=stdin, stdout=out, stderr=err,
                              env=logger_environment(directory), close_fds=True,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as child:
            deadline=time.monotonic()+timeout
            next_sample=0
            preview=isinstance(cancel,TraceControl)
            while child.poll() is None:
                if cancel is not None and cancel.is_set():
                    reason="user stop"
                elif time.monotonic()>=deadline:
                    reason="time limit"
                elif os.fstat(out.fileno()).st_size>max_bytes or os.fstat(err.fileno()).st_size>1024*1024:
                    reason="output limit"
                if reason:
                    child.kill()
                    child.wait()
                    break
                try:
                    if preview and time.monotonic()>=next_sample:
                        now=time.monotonic()
                        next_sample=now+0.2
                        try:
                            cancel.sample(reader,now)
                        except OSError:
                            preview=False
                    child.wait(timeout=0.04)
                except subprocess.TimeoutExpired:
                    pass
        if os.fstat(err.fileno()).st_size>1024*1024:
            reason="output limit"
        out.seek(0)
        raw=out.read(max_bytes+1)
        if len(raw)>max_bytes:
            reason="output limit"
            raw=raw[:max_bytes]
        err.seek(0)
        error=err.read(1024).decode("utf-8","replace")
    if reason or child.returncode:
        raw=raw[:raw.rfind(b"\n")+1]
    rows,overflow=parse_records(raw)
    if overflow:
        reason="event limit"
    if not rows:
        if "Invalid option: --job-limits" in error:
            raise RuntimeError("Rebuild karity-logger with python logger/build.py for Windows job limits.")
        raise ValueError(reason or error or "No events received")
    if rows[-1]["event"] not in ("return","check","error","limit","suspended") or reason:
        reason=reason or "logger interrupted"
        rows=rows[:19999]
        stop=dict(seq=len(rows)+1,event="limit",thread=0,line=-1,reason=reason,
                  code="-- stopped: "+reason,host=True)
        # A killed process cannot report a precise stop PC. Only expose
        # complete step records that actually made it to the output file.
        keys=("thread","proto","pc","line")
        trail=[]
        for row in reversed(rows):
            if row["event"]=="step" and all(type(row.get(k)) is int for k in keys):
                trail.append({k:row[k] for k in keys})
                if len(trail)==16:
                    break
        if trail:
            stop["recent_steps"]=trail[::-1]
        rows.append(stop)
        return {"exit":3,"events":rows}
    return {"exit":child.returncode,"events":rows}


def identify(row, source, runtime, mode, started):
    from workbench import VERSION
    row.update(source_sha256=hashlib.sha256(source).hexdigest(),source_version=1,
               runtime=runtime,engine_version=VERSION,capture_mode=mode,
               run_id=uuid.uuid4().hex,elapsed_ms=round((time.monotonic()-started)*1000,2))


def collect(source: bytes, action: str, *, summary: bool = False, cancel=None, script_path=None, profile=None) -> dict:
    if action not in ("check", "trace"):
        raise ValueError("Unknown Luau action")
    if len(source) > MAX_SOURCE:
        raise ValueError("Luau input exceeds 10 MiB")
    binary = executable()
    if not binary.is_file():
        raise FileNotFoundError("Run python logger/build.py or set LUARE_LOGGER to a trusted executable.")
    if os.name=="nt" and binary.suffix.lower()!=".exe":
        raise ValueError("LUARE_LOGGER must point to a trusted .exe file.")
    with tempfile.TemporaryDirectory(prefix="luare-luau-") as directory:
        target = Path(directory) / "input.luau"
        target.write_bytes(source)
        args = [str(binary), action, target.name, "--json"]
        if os.name=="nt":
            args.append("--job-limits")
        if profile is not None:
            from logger.isolated import profile_args
            args.extend(profile_args(profile))
        if script_path is not None:
            args.extend(("--script-path",script_path))
        if action == "trace":
            args.append("--summary" if summary else "--flow")
            if summary:
                args.append("--static-plan")
        started=time.monotonic()
        result=capture(args,directory,cancel)
    rows=result["events"]
    # Only bind traces collected from this exact in-memory snapshot. Never
    # attach the current document's identity when re-exporting imported data.
    if action == "trace" and rows[0].get("event") == "start":
        identify(rows[0],source,'luau','summary' if summary else 'flow',started)
    return result


def _local_limit_plan(source, result, command, directory, cancel):
    """Keep the failing input's events and exit status. Never run the copy."""
    rows=result['events']
    if (result['exit']!=1 or len(rows)!=2 or rows[0]['event']!='start'
            or rows[-1]['event']!='error' or 'lua53_ir' in rows[-1] or 'lua53_ir_omitted' in rows[-1]
            or ': too many local variables (limit is 200) in ' not in rows[-1].get('code','')):
        return
    if cancel is not None and cancel.is_set():
        return
    try:
        from tools.compact_locals import compact
        # Prefer original binding names and lexical scopes. If the compiler
        # still runs out of registers, fall back to the compact slot layout.
        for preserve in (True,False):
            if cancel is not None and cancel.is_set():
                return
            diagnostics={}
            try:
                copy,blocks=compact(source,diagnostics=diagnostics,preserve=preserve)
            except ValueError:
                if preserve:
                    continue
                return
            with tempfile.TemporaryFile() as pipe:
                pipe.write(copy)
                pipe.seek(0)
                check=capture([*command,'--compile53-stdin'],directory,cancel,timeout=25,stdin=pipe)
            events=check['events']
            if (len(events)!=2 or events[0].get('compile_only') is not True
                    or events[0].get('isolation')!='linux-seccomp-v1' or events[0].get('event')!='start'):
                return
            if preserve and check['exit']==1 and events[-1].get('event')=='error':
                continue
            if (check['exit'] or events[-1].get('event')!='check'
                    or not isinstance(events[-1].get('lua53_ir'),dict)):
                return
            rows[-1]['local_limit_plan']=dict(blocks=blocks,ir=events[-1]['lua53_ir'],**diagnostics)
            return
    except (ValueError,ImportError,OSError,RuntimeError,RecursionError,StopIteration):
        # A diagnostic is optional. A missing compiler or unsupported block
        # must not replace the original parse error with a controller error.
        return


def collect_isolated(source: bytes, runtime: str, cancel=None, *, explore=False, clean=False, script_path=None, profile=None, replay_tick_us=None, retain_chunks=False, diagnose_locals=False) -> dict:
    """Only the WSL supervisor receives the snapshot. No native fallback."""
    legacy=runtime=='isolated-53-legacy'
    strict=runtime=='isolated-luau-strict'
    if strict:
        if explore or clean:
            raise ValueError("Strict service lookup requires a Luau trace")
        runtime='isolated-luau'
    lua53=legacy or runtime=='isolated-53'
    if (not lua53 and runtime!='isolated-luau') or len(source)>MAX_SOURCE:
        raise ValueError("Invalid isolated trace request")
    if legacy and (clean or retain_chunks or diagnose_locals):
        raise ValueError("Invalid legacy Lua 5.3 options")
    root=LOGGER_ROOT
    worker='logger53-linux' if lua53 else 'logger-linux'
    if not (root/'.build'/worker).is_file() or not (root/'isolated.py').is_file():
        raise RuntimeError("Run python install.py --isolated first. No code was run.")
    if os.name=='nt':
        wsl=Path(os.environ['SystemRoot'])/'System32'/'wsl.exe'
        command=[str(wsl),'--cd',str(root),'--exec','/usr/bin/python3','-I','isolated.py']
    else:
        command=['/usr/bin/python3','-I',str(root/'isolated.py')]
    args=[*command,'--legacy53-stdin' if legacy else '--stdin']
    if strict:
        args.append('--strict-services')
    if explore:
        if runtime!='isolated-luau':raise ValueError("Exploration requires isolated Luau")
        args.append('--explore')
    elif clean and runtime=='isolated-luau':
        args.append('--clean')
    if profile is not None:
        from logger.isolated import profile_args
        if runtime!='isolated-luau':raise ValueError("Profiles require Luau")
        profile_args(profile)
        args.extend(('--profile-json',json.dumps(profile)))
    if script_path is not None:
        if runtime!='isolated-luau':raise ValueError("Script paths require Luau")
        args.extend(('--script-path',script_path))
    if replay_tick_us is not None:
        if runtime!='isolated-luau' or explore or type(replay_tick_us) is not int or not 1<=replay_tick_us<=1000000:
            raise ValueError("Invalid replay clock")
        epoch=time.time_ns()//1000000
        args.extend(('--replay-epoch-ms',str(epoch),'--replay-tick-us',str(replay_tick_us)))
    if retain_chunks and runtime=='isolated-luau' and not explore:
        args.append('--retain-chunks')
    if runtime=='isolated-53':
        args.append('--lua53')
    with tempfile.TemporaryDirectory(prefix="luare-isolated-") as directory, tempfile.TemporaryFile() as pipe:
        pipe.write(source)
        pipe.seek(0)
        started=time.monotonic()
        result=capture(args,directory,cancel,timeout=62 if runtime=="isolated-luau" and not explore else 35,stdin=pipe)
        if (diagnose_locals and runtime=='isolated-53' and
                result['events'][0].get('isolation')=='linux-seccomp-v1'):
            _local_limit_plan(source,result,command,directory,cancel)
    rows=result['events']
    if strict and (rows[0]['event']!='start' or rows[0].get('strict_services') is not True):
        raise ValueError("Missing strict service lookup confirmation")
    if legacy:
        seed=rows[0].get('table_seed')
        if (rows[0]['event']!='start' or rows[0].get('legacy53') is not True or
                type(seed) is not int or not 0<=seed<2**32):
            raise ValueError("Missing legacy Lua 5.3 worker confirmation")
    elif rows[0].get('legacy53'):
        raise ValueError("Unexpected legacy Lua 5.3 worker")
    if rows[0]['event']=='start':
        if rows[0].get('isolation')!='linux-seccomp-v1':
            raise ValueError("Unexpected isolation worker")
        if replay_tick_us is not None and (rows[0].get('replay_epoch_ms')!=epoch or
                                           rows[0].get('replay_tick_us')!=replay_tick_us):
            raise ValueError("Unexpected isolated clock")
        if profile is not None and any(rows[0].get('profile',{}).get(k)!=v for k,v in profile.items()):
            raise ValueError("Unexpected isolated profile")
        identify(rows[0],source,'lua53' if lua53 else 'luau',
                 'explore' if explore else 'clean' if clean else 'summary',started)
    return result
