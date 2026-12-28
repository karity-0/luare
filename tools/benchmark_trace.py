"""Measure guest process, JSONL decoding, and complete desktop collection separately."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import luau_backend as backend

SOURCE = b'''local function log(n)
    print("score", n, 2*n, true)
end
for i=1,15000 do log(i) end
return 42'''


def measure(func, count=5):
    values=[]
    for i in range(count+1):
        start=time.perf_counter()
        value=func()
        values.append(1000*(time.perf_counter()-start))
        if i==0:
            first=value
        elif first!=value:
            raise ValueError("Output changed between runs")
        del value
    return first, statistics.median(values[1:])


def legacy(data):
    return [json.loads(line) for line in data.splitlines() if line.strip()]


def main():
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/"input.luau"
        path.write_bytes(SOURCE)
        args=[backend.executable(),"trace",path.name,"--json","--summary"]
        if os.name=="nt":
            args.append("--job-limits")
        def run():
            with tempfile.TemporaryFile() as f:
                subprocess.run(args,cwd=folder,env=backend.logger_environment(folder),stdin=subprocess.DEVNULL,
                               stdout=f,check=True,timeout=12)
                f.seek(0)
                return f.read()
        raw,proc=measure(run)
        print(len(raw),"bytes, native + file read",round(proc,1),"ms",flush=True)
        rows,before=measure(lambda:legacy(raw))
        print(len(rows),"records, original parser",round(before,1),"ms",flush=True)
        if hasattr(backend,"parse_records"):
            updated,after=measure(lambda:backend.parse_records(raw))
            assert updated==(rows,False)
            print("new parser",round(after,1),"ms",flush=True)
        result,total=measure(lambda:backend.collect(SOURCE,"trace",summary=True,cancel=backend.TraceControl()))
        result["events"][0].pop("source_sha256")
        assert result["events"]==rows
        print("full collection",round(total,1),"ms",flush=True)


if __name__=="__main__":
    main()
