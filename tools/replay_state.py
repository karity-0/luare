"""Local checkpoints for completed paired Luau runs. No guest source or return text."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

from logger import isolated


def _digest(value):
    if not isinstance(value,bytes):
        value=json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    return hashlib.sha256(value).hexdigest()


def _stamp(path):
    s=path.stat()
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)


def _completed(t):
    # Compare return text and main exit by digest. No raw guest data, URLs,
    # argument lists, annotated trace or register dumps go into checkpoints.
    item={k:t[k] for k in ('event','thread','observed_steps','integer_writes',
        'replay_checkpoints','replay_events','replay_state','timer_thread',
        'consecutive_waits','timer_interval') if k in t}
    item['main_exit']=dict(partial=False,digest=_digest(t['main_exit']))
    item['code']=_digest(t['code'])
    item['urls_clipped']=bool(t.get('urls_clipped') or t.get('requested_urls'))
    item['recent_builtins']=[{k:v[k] for k in ('name','compared_writes','changed_writes',
        'last_changed_write','distinct_offsets') if k in v}
        for v in t.get('recent_builtins',()) if v.get('compared_writes')]
    return item


class ReplayState:
    """A session can reuse either side independently. Use a trusted local directory."""
    def __init__(self,directory=None):
        self.directory=Path(directory) if directory is not None else None
        self.worker=isolated.ROOT/'.build/logger-linux'
        self.stamp=_stamp(self.worker)
        self.version=_digest([_digest(p.read_bytes()) for p in
            (self.worker,Path(isolated.__file__),Path(__file__),Path(__file__).with_name('compare_replay.py'))])
        self.memory={}
        self.hits=0
        self.executions=0

    def _load(self,key):
        if key in self.memory:return self.memory[key]
        if not self.directory:return None
        path=self.directory/(key+'.json')
        try:
            if path.is_symlink() or not path.is_file():return None
            with path.open('rb') as stream:data=stream.read(524289)
            if len(data)>524288:return None
            entry=json.loads(data)
            t=entry['result']
            if (entry['key']==key and entry['digest']==_digest([key,t]) and t['event']=='return'
                    and t['main_exit']['partial'] is False and t['replay_events']['sha256']
                    and t['code']):return t
        except (ValueError,TypeError,KeyError,RecursionError,FileNotFoundError):
            pass
        return None

    def _save(self,key,t):
        if self.directory:
            data=json.dumps(dict(key=key,result=t,digest=_digest([key,t])),separators=(',',':')).encode()
            if len(data)<=524288:
                self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
                tmp=tempfile.NamedTemporaryFile(dir=self.directory,delete=False)
                try:
                    with tmp:tmp.write(data)
                    os.replace(tmp.name,self.directory/(key+'.json'))
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
        if len(self.memory)>=32:self.memory.pop(next(iter(self.memory)))
        self.memory[key]=t

    def run(self,observe,side,data,options):
        if self.stamp!=_stamp(self.worker):
            raise RuntimeError('Worker changed during replay. Start a new session.')
        # The CLI passes its inputs explicitly. Never cache captures affected
        # by implicit controller state or a mutable capture context.
        cacheable=(isolated._profile is None and isolated._script_path is None
                   and isolated._stubs is None and not isolated._strict_services.get()
                   and not isolated._retain_chunks.get() and isolated._replay_clock.get()==(None,None))
        key_options=dict(options)
        stubs=key_options.get('stubs')
        if stubs is not None:key_options['stubs']=_digest(isolated.stub_frame(stubs))
        key=_digest([self.version,side,_digest(data),key_options])
        if cacheable:
            hit=self._load(key)
            if hit is not None:
                self.hits+=1
                return 0,hit
        self.executions+=1
        rc,t=observe(data,**options)
        if rc==0 and t['event']=='return' and t.get('main_exit',{}).get('partial') is False:
            result=_completed(t)
            if t.get('replay_menus'):
                result['replay_menus']=t['replay_menus']
            elif cacheable and _stamp(self.worker)==self.stamp:self._save(key,result)
            return rc,result
        return rc,t
