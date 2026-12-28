"""Luau method-table inspection, isolated from the execution interface."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def format_method(data, row):
    """Only break at native AST statement boundaries. Offsets are UTF-8 bytes."""
    pos=row["start"]
    end=row["end"]
    depth=0
    chunks=[]
    for boundary,change in row.get("layout",[]):
        if not pos<=boundary<end:
            continue
        chunks.append(data[pos:boundary].decode("utf-8").rstrip())
        depth=max(0,depth+change)
        chunks.append("\n"+"    "*min(18,depth))
        pos=boundary
    chunks.append(data[pos:end].decode("utf-8"))
    return "".join(chunks)


def inspect_structure(source):
    header=re.search(r"\bLuraph\s+(?:Obfuscator\s+)?v(15(?:\.\d+)*)\b",source[:512],re.I)
    if not header and not re.search(
        r"\bsetmetatable\s*\(\s*\{|(?:\blocal\s+\w+\s*=\s*|\breturn\s*\(\s*)\{\s*\w+\s*=\s*function\b",
        source[:2048]):
        return None
    if not header and source.count("function")<3:
        return None
    binary=Path(__file__).resolve().parents[3]/"logger"/".build"/"native"/(
        "karity-logger.exe" if os.name=="nt" else "karity-logger")
    binary=Path(os.environ.get("LUARE_LOGGER",binary)).expanduser().resolve()
    data=source.encode("utf-8")
    try:
        if len(data)>10*1024*1024:
            raise ValueError("Native inspection limit is 10 MiB")
        with tempfile.TemporaryDirectory(prefix="luare-map-") as tmp:
            (Path(tmp)/"input.luau").write_bytes(data)
            args=[str(binary),"inspect","input.luau"]
            env=dict(TEMP=tmp,TMP=tmp,TMPDIR=tmp)
            if os.name=="nt":
                if binary.suffix.lower()!=".exe":
                    raise ValueError("LUARE_LOGGER must point to a trusted .exe file.")
                args.append("--job-limits")
                env.update({k:os.environ[k] for k in ("SystemRoot","WINDIR") if k in os.environ})
            proc=subprocess.run(args,cwd=tmp,env=env,close_fds=True,stdin=subprocess.DEVNULL,
                                capture_output=True,timeout=10,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if proc.returncode:
            raise ValueError(proc.stderr[:240].decode("utf-8","replace") or "Native parser failed")
        report=json.loads(proc.stdout)
    except (ValueError,OSError,subprocess.TimeoutExpired) as exc:
        return {"kind":"unparsed","notes":["Luau structure unavailable: "+str(exc)]} if header else None

    fields=report.get("fields",[])
    entry=report.get("entry")
    functions={f["key"]:f for f in fields if "calls" in f}
    aliases={f["key"]:f["alias"] for f in fields if f.get("alias")}
    if not entry or entry not in functions or len({f["key"] for f in fields})!=len(fields):
        return None
    if not header and len(functions)<3:
        return None
    family="Luraph v"+header[1] if header else "Luau method table"
    order=[entry]+sorted(set(functions)-{entry})
    views={}
    edges=[]
    counts=0
    via_alias={}
    writes={}
    references={}
    for key,row in functions.items():
        if row.get("indirect"):
            via_alias[key]=row["indirect"]
        if row.get("writes"):
            writes[key]=row["writes"]
        references[key]=list(dict.fromkeys([*row["calls"],*via_alias.get(key,{})]))
    modified={name for fields in writes.values() for name in fields}
    for key in order:
        row=functions[key]
        refs=[]
        for name,n in row["calls"].items():
            refs.append(aliases.get(name,name)+" ×"+str(n))
            counts+=n
        for name,n in via_alias.get(key,{}).items():
            refs.append(aliases.get(name,name)+" ×"+str(n)+" (local)")
            counts+=n
        edges.append(f'{key}  →  {", ".join(refs) or "—"}')
    views["Method map"]="Entry  "+entry+"\n\n"+"\n".join(edges)
    views["Bindings"]="\n".join(f"{k}  =  {v}" for k,v in sorted(aliases.items()))
    if writes:
        views["Field writes"]="\n".join(f"{key}  →  {name} ×{n}" for key in order for name,n in writes.get(key,{}).items())
    if via_alias:
        views["Local calls"]="\n".join(f"{key}  →  {name} ×{n}" for key in order for name,n in via_alias.get(key,{}).items())
    inbound={k:[] for k in functions}
    for key in order:
        for name in references[key]:
            if name in inbound:
                inbound[name].append(key)
    views["Callers"]="\n".join(f"{k}  ←  {', '.join(inbound[k]) or '—'}" for k in order)
    links={key:[n for n in references[key] if n in functions] for key in order}
    methods={}
    for key in order:
        row=functions[key]
        bindings=[f"-- {k} → {aliases[k]}" + (" (initial)" if k in modified else "") for k in references[key] if k in aliases]
        if key in writes:
            bindings.append("-- Writes: "+", ".join(writes[key]))
        methods[key]="\n".join(bindings+[format_method(data,row)])
    from method_routes import build
    routes=build(methods,entry) or []
    if routes:
        lines=[]
        for route in routes:
            targets=", ".join(str(x) for x in route["values"]) or ("return" if route["terminal"] else "?")
            lines.append(f'{route["guard"]}   ·   {route["method"]}  →  {targets}')
        views["State routes"]="\n".join(lines)
    return {"writes":writes,"indirect":via_alias,"routes":routes,"kind":"structure only","family":family,"entry":entry,"views":views,
            "links":links,"methods":methods,"passes":["luau-ast"],"calls":counts,"aliases":len(aliases),
            "notes":[f"{len(functions)} methods · {len(aliases)} bindings · {counts} receiver calls",
                     "Static receiver references only. Payload not recovered."]}
