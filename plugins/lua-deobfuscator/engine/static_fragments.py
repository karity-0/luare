"""Bounded lexical resynchronization for incomplete source files.

A valid function excerpt may be embedded in data, comments or a dead branch.
Never treat it as the program entry or substitute it into the host file.
"""
import re
from beautify import beautify
from ts_utils import parse


ANCHOR=re.compile(r"(?<!\w)(?:local\s+)?function\s*(?:[A-Za-z_]\w*(?:[.:]\w+)*)?\s*\(")
LIMIT=192*1024


def fragments(source):
    anchors=[m.start() for m in ANCHOR.finditer(source)]
    if not anchors:
        return {}
    # Sample both ends so a large invalid prefix cannot hide a well-formed suffix.
    starts=anchors[:5]+anchors[-7:]+anchors[::max(1,len(anchors)//8)]
    starts=sorted(set(starts))
    candidates={}
    used=0
    for start in starts:
        if used>=2*1024*1024:
            break
        if any(a<=start<b for a,b in candidates):
            continue
        text=source[start:start+LIMIT]
        used+=len(text)
        ctx=parse(text)
        for node in ctx.walk():
            if node.type not in ("function_definition","function_declaration") or node.has_error:
                continue
            a,b=ctx.span(node)
            if b-a<16 or b-a>LIMIT:
                continue
            if not text[a:b].rstrip().endswith("end"):
                continue
            candidates[(a+start,b+start)]=node.type
            if len(candidates)>=512:
                break
        if len(candidates)>=512:
            break

    result={}
    limit=0
    end=-1
    for a,b in sorted(candidates,key=lambda pair:(pair[0],-pair[1])):
        if a<end or limit+b-a>384*1024:
            continue
        raw=source[a:b]
        prefix="return " if candidates[(a,b)]=="function_definition" else ""
        try:
            isolated=parse(prefix+raw)
            if isolated.root.has_error or len(isolated.root.named_children)!=1:
                continue
            body=beautify(prefix+raw)
            if prefix and not body.startswith(prefix):
                continue
            body=body[len(prefix):].strip()
            if parse(prefix+body).root.has_error:
                continue
        except (RecursionError,IndexError,ValueError,StopIteration):
            continue
        key="F"+str(len(result)+1)
        result[key]={"start":a,"end":b,"text":body}
        limit+=b-a
        end=b
        if len(result)==64:
            break
    return result
