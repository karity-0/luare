"""Compare complete outputs and median process times on trusted inline fixtures."""
from pathlib import Path
import argparse
import json
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1] / "logger"
CASES = {
    "calls": """local function add(n, ...) return n+1 end
local x=0
for i=1,350000 do x=add(x) end
return x""",
    "branches": """local x=0
for i=1,650000 do
    if i%2==0 then x+=i else x-=i end
end
return x""",
    "mixed": """local function sum(n)
    local x=0
    for i=1,n do
        if i%3==0 then x+=i end
    end
    return x
end
local r=0
for i=1,30000 do r+=sum(30) end
return r""",
    "deep-output": """local function log(depth,n)
    if depth>0 then return log(depth-1,n) end
    print("item",n)
end
for i=1,6000 do log(12,i) end""",
    "properties": """local x=Instance.new("NumberValue")
for i=1,4000 do
    x.Value=i
    print("value",x.Value)
end""",
    "protected": """local function inner(i)
    if i%2==0 then print("even",i) else warn("odd",i) end
end
for i=1,4000 do pcall(inner,i) end""",
    "output": """local function log(n)
    print("value", n)
end
for i=1,7500 do log(i) end""",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    executables = [ROOT / ".build/native/karity-logger"]
    if args.baseline:
        executables.insert(0, args.baseline.resolve())
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "bench.luau"
        for name, code in CASES.items():
            source.write_text(code, encoding="utf8")
            results = [[] for _ in executables]
            expected = None
            for iteration in range(args.runs+1):
                order = list(enumerate(executables))
                if iteration % 2:
                    order.reverse()
                for index, exe in order:
                    start = time.perf_counter()
                    data = subprocess.check_output([exe, "trace", source, "--json", "--summary",
                                                    "--limit", "10000000"], timeout=20)
                    elapsed = (time.perf_counter()-start)*1000
                    if expected is None:
                        expected = data
                        assert json.loads(data.splitlines()[-1])["event"] == "return"
                    if data != expected:
                        raise RuntimeError(f"{name} output differs for {exe}")
                    if iteration:
                        results[index].append(elapsed)
            times = [statistics.median(values) for values in results]
            print(name, " / ".join(f"{t:.1f} ms" for t in times),
                  f"({times[0]/times[-1]:.2f}x)" if args.baseline else "", flush=True)


if __name__ == "__main__":
    main()
