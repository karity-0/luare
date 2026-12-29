"""Generate immutable class and enum lookups from a local Roblox API dump."""
import hashlib
import json
from pathlib import Path
import re
import sys


def name(s):
    if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*',s):
        raise ValueError(s)
    return s


def generate(source):
    raw=source.read_bytes()
    data=json.loads(raw)
    out=['// Generated from https://github.com/MaximumADHD/Roblox-Client-Tracker/blob/roblox/API-Dump.json',
         '// SHA256 '+hashlib.sha256(raw).hexdigest(), 'static constexpr ClassEntry classesDB[]={']
    for row in sorted(data["Classes"],key=lambda r:r["Name"]):
        parent=row["Superclass"]
        parent="" if parent=="<<<ROOT>>>" else name(parent)
        service="true" if "Service" in row.get("Tags",[]) else "false"
        not_creatable="true" if "NotCreatable" in row.get("Tags",[]) else "false"
        out.append('    {"%s","%s",%s,%s},'%(name(row["Name"]),parent,service,not_creatable))
    out+=['};','static constexpr EnumEntry itemsDB[]={']
    enums=[]
    offset=0
    sorted_enums=sorted(data["Enums"],key=lambda r:r["Name"])
    for enum in sorted_enums:
        enums.append((name(enum["Name"]),offset,len(enum["Items"])))
        for item in enum["Items"]:
            n=item["Value"]
            if type(n)!=int or not -2**31<=n<2**31:
                raise ValueError(n)
            out.append('    {"%s",%d},'%(name(item["Name"]),n))
            offset+=1
    out+=['};','static constexpr EnumType typesDB[]={']
    out+=['    {"%s",%d,%d},'%entry for entry in enums]
    out+=['};']
    # Legacy member spellings refer to the existing item. They do not
    # participate in GetEnumItems or change canonical indices.
    aliases=[]
    for group,(label,first,count) in enumerate(enums):
        for j,item in enumerate(sorted_enums[group]["Items"]):
            for old in item.get("LegacyNames",()):
                if not old.isascii() or not old.isprintable():
                    raise ValueError(old)
                aliases.append((group,old,first+j))
    out.append('static constexpr EnumAlias aliasesDB[]={')
    out.extend('    {%d,%s,%d},'%(g,json.dumps(old),i) for g,old,i in sorted(aliases))
    out.append('};')
    # Resolve overrides before selecting supported scalar, value and enum properties.
    classes={row["Name"]:row for row in data["Classes"]}
    # Store only declared names. Inherited members are checked along the class chain.
    members=sorted({name(cls)+"."+m["Name"] for cls,row in classes.items()
                    for m in row.get("Members",())})
    if any(not key.isascii() or not key.isprintable() for key in members):
        raise ValueError("invalid member name")
    out.append("static constexpr string_view instanceMembers[]={")
    out.extend("    "+json.dumps(key)+"," for key in members)
    out.append("};")
    events=sorted({name(cls)+"."+m["Name"] for cls,row in classes.items()
                   for m in row.get("Members",()) if m["MemberType"]=="Event"})
    out.append("static constexpr string_view instanceEvents[]={")
    out.extend("    "+json.dumps(key)+"," for key in events)
    out.append("};")
    properties=sorted({name(cls)+"."+m["Name"] for cls,row in classes.items()
                       for m in row.get("Members",()) if m["MemberType"]=="Property"})
    hidden=sorted({name(cls)+"."+m["Name"] for cls,row in classes.items()
                   for m in row.get("Members",()) if m["MemberType"]=="Property" and "NotScriptable" in m.get("Tags",())})
    out.append("static constexpr string_view nonScriptableProperties[]={")
    out.extend("    "+json.dumps(key)+"," for key in hidden)
    out.append("};")
    out.append("static constexpr string_view instanceProperties[]={")
    out.extend("    "+json.dumps(key)+"," for key in properties)
    out.append("};")
    for array,kind in [("instanceFunctions","Function")]:
        keys=sorted({name(cls)+"."+m["Name"] for cls,row in classes.items()
                    for m in row.get("Members",()) if m["MemberType"]==kind})
        out.append("static constexpr string_view "+array+"[]={")
        out.extend("    "+json.dumps(key)+"," for key in keys)
        out.append("};")
    voids=sorted(name(cls)+"."+m["Name"] for cls,row in classes.items()
                 for m in row.get("Members",()) if m["MemberType"]=="Function"
                 and isinstance(m.get("ReturnType"),dict) and m["ReturnType"].get("Name")=="null")
    out.append("static constexpr string_view voidMethods[]={")
    out.extend("    "+json.dumps(key)+"," for key in voids)
    out.append("};")
    rules=sorted((name(cls)+"."+m["Name"],name(m["ValueType"]["Name"]),"ReadOnly" in (m.get("Tags") or []))
                 for cls,row in classes.items() for m in row.get("Members",())
                 if m["MemberType"]=="Property" and ("ReadOnly" in (m.get("Tags") or []) or m["ValueType"]["Name"] in ("bool","string","ContentId","Content","int","int64","double","float")
                      or m["ValueType"]["Category"]=="Class"))
    out.append("static constexpr PropertyRule propertyRules[]={")
    out.extend('    {%s,%s,%s},'%(json.dumps(key),json.dumps(t),json.dumps(ro)) for key,t,ro in rules)
    out.append("};")
    restricted=sorted({name(cls)+"."+m["Name"] for cls,row in classes.items()
                       for m in row.get("Members",()) if m["MemberType"]=="Function"
                       and (m.get("Capabilities") or [])==["PluginOrOpenCloud"]})
    out.append("static constexpr string_view pluginMethods[]={")
    out.extend("    "+json.dumps(key)+"," for key in restricted)
    out.append("};")
    # Keep write-only checks separate from the permissions to observe a value.
    def gate(m, op):
        level=m["Security"][op]
        if level!="None":
            return {"PluginSecurity":"Plugin","RobloxScriptSecurity":"RobloxScript",
                    "RobloxSecurity":"RobloxEngine","LocalUserSecurity":"LocalUser",
                    "NotAccessibleSecurity":"NotAccessible"}[level]
        caps=m.get("Capabilities") or {}
        if isinstance(caps,dict) and "PluginOrOpenCloud" in caps.get(op,()):
            return "PluginOrOpenCloud"
        return None
    gates=[]
    for cls,row in classes.items():
        for m in row.get("Members",()):
            if m["MemberType"]!="Property" or "NotScriptable" in (m.get("Tags") or []):
                continue
            read,write=gate(m,"Read"),gate(m,"Write")
            if read or write:
                gates.append((m["Name"],name(cls),read,write))
    out.append("static constexpr PropertyGate propertyGates[]={")
    for field,cls,read,write in sorted(gates):
        out.append('    {%s,"%s",%s,%s},'%(json.dumps(field),cls,
                    json.dumps(read) if read else "nullptr",json.dumps(write) if write else "nullptr"))
    out.append("};")
    out.append("static constexpr MethodSecurity methodSecurity[]={")
    for cls,row in sorted(classes.items(),key=lambda pair:pair[0]+"."):
        for m in sorted(row.get("Members",()),key=lambda m:m["Name"]):
            if m["MemberType"]=="Function" and m.get("Security","None")=="None":
                for cap in ("InternalTest","RemoteCommand","Assistant"):
                    if cap in (m.get("Capabilities") or []):
                        out.append('    {%s,"%s"},'%(json.dumps(name(cls)+"."+m["Name"]),cap))
                        break
                continue
            if m["MemberType"]!="Function" or m.get("Security","None")=="None":
                continue
            capability={"PluginSecurity":"Plugin","RobloxScriptSecurity":"RobloxScript",
                        "RobloxSecurity":"Roblox","LocalUserSecurity":"LocalUser"}[m["Security"]]
            out.append('    {%s,"%s"},'%(json.dumps(name(cls)+"."+m["Name"]),capability))
    out.append("};")
    props=[]
    values={"Vector2","Vector3","UDim","UDim2","CFrame","Color3","BrickColor",
            "NumberRange","Rect","Ray","Region3","DateTime","Path2DControlPoint"}
    enum_names={e[0] for e in enums}
    for cls,row in classes.items():
        seen=set()
        lineage=set()
        while row:
            if row["Name"] in lineage:
                raise ValueError("cyclic superclass in "+cls)
            lineage.add(row["Name"])
            for member in row.get("Members",()):
                if member["MemberType"]!="Property" or member["Name"] in seen:
                    continue
                seen.add(member["Name"])
                kind=member["ValueType"]
                declared=kind["Name"]
                if kind["Category"]=="Enum":
                    if declared not in enum_names:
                        raise ValueError(declared)
                    declared="Enum."+declared
                elif declared not in values and kind["Category"]!="Primitive":
                    continue
                field=member["Name"]
                if not field or not field.isascii() or not field.isprintable() or "." in field:
                    raise ValueError(field)
                props.append((name(cls)+"."+field,declared))
            row=classes.get(row["Superclass"])
    out.append("static constexpr PropertyType propertyTypes[]={")
    out.extend('    {%s,"%s"},'%(json.dumps(key),kind) for key,kind in sorted(props))
    out.append("};")
    out.append("static constexpr size_t longestProperty=%d;"%max(len(key) for key,_ in props))
    return "\n".join(out)+"\n"


if __name__=="__main__":
    (Path(__file__).resolve().parents[1] / "logger" / "api_data.inc").write_text(generate(Path(sys.argv[1])),encoding="utf8")