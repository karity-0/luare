"""Convert local Studio avatar validation and built-in family records to C++ data."""
import json
import math
from pathlib import Path
import re
import sys


def number(value):
    x=float(value)
    if not math.isfinite(x):
        raise ValueError("Non-finite catalog value")
    return repr(x)


def build(avatar,families):
    rows={}
    for line in avatar.splitlines():
        if not line.startswith("AR "):
            continue
        _,path,value=line.split(" ",2)
        if path in rows or not re.fullmatch(r'/(?:str:\w+|Enum\.AssetType\.\w+|num:\d+)(?:/(?:str:\w+|Enum\.AssetType\.\w+|num:\d+))*',path):
            raise ValueError(path)
        rows[path]=value
    if not rows or "QA count "+str(len(rows)) not in avatar.splitlines():
        raise ValueError("Incomplete avatar rules")
    out=["// Generated from Studio GetValidationRules and built-in GetFamilyInfoAsync.",
         "constexpr RuleEntry avatarRules[]={"]
    prior=[]
    for path,value in sorted(rows.items()):
        keys=path[1:].split("/")
        if len(keys)>16:
            raise ValueError(path)
        for depth,key in enumerate(keys):
            if depth<len(prior) and prior[:depth+1]==keys[:depth+1]:
                continue
            label=key.split(":",1)[1] if key.startswith("str:") else key
            if depth+1<len(keys) or value=="empty":
                data="RuleType::Table"
            else:
                typ,s=value.split(":",1)
                if typ=="str":
                    data="RuleType::Text,"+json.dumps(s)
                elif typ=="boolean" and s in ("true","false"):
                    data="RuleType::Boolean,nullptr,{"+("1"if s=="true"else"0")+"}"
                elif typ in ("vec","Vector2","Color3","num"):
                    kind,n={"vec":("Vector",3),"Vector2":("Point",2),"Color3":("Color",3),"num":("Number",1)}[typ]
                    values=[number(x)for x in s.split(",")]
                    if len(values)!=n:
                        raise ValueError(value)
                    data="RuleType::"+kind+",nullptr,{"+",".join(values)+"}"
                else:
                    raise ValueError(value)
            out.append("    {%d,%s,%s},"%(depth,json.dumps(label),data))
        prior=keys
    out+=["};","constexpr FaceEntry fontFaces[]={"]
    table={}
    for line in families.splitlines():
        if not line.startswith("QA ") or " true|rbxasset://fonts/families/" not in line:
            continue
        _,uri,text=line.split("|")
        if uri in table:
            raise ValueError(uri)
        name,*faces=text.split(";")
        table[uri]=(name,faces)
    if not table:
        raise ValueError("Missing built-in families")
    first=0
    indices=[]
    for uri,(name,faces) in sorted(table.items()):
        indices.append("    {%s,%s,%d,%d},"%(json.dumps(uri),json.dumps(name),first,len(faces)))
        for face in faces:
            label,weight,style=face.split(":")
            out.append("    {%s,%s,%s},"%(json.dumps(label),json.dumps(weight),json.dumps(style)))
        first+=len(faces)
    out+=["};","constexpr FamilyEntry fontFamilies[]={",*indices,"};"]
    return "\n".join(out)+"\n"


if __name__=="__main__":
    log=Path(sys.argv[1]).read_text(encoding="utf8")
    if "QA catalog complete" not in log.splitlines():
        raise ValueError("Expected complete studio_catalog_probe.luau output")
    (Path(__file__).resolve().parents[1] / "logger" / "studio_catalog.inc").write_text(build(log,log),encoding="utf8",newline="\n")
