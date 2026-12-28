"""Static index for nested numeric dispatch trees. No guest evaluation."""
from bisect import bisect_right
import textwrap

from static_pool import integer, walk
from ts_utils import parse


def meaningful(block):
    return [node for node in block.named_children if node.type not in ("empty_statement","comment")]


def split(ctx, block, state):
    stmts=meaningful(block)
    if len(stmts)!=1 or stmts[0].type!="if_statement":
        return None
    nodes=stmts[0].named_children
    if len(nodes)!=3 or nodes[2].type!="else_statement" or nodes[1].type!="block":
        return None
    cond, yes, other=nodes
    no=other.child_by_field_name("body") or next((n for n in other.named_children if n.type=="block"),None)
    if not no or cond.type!="binary_expression" or len(cond.named_children)!=2:
        return None
    a,b=cond.named_children
    op=cond.children[1].type
    if op not in ("<","<=",">",">="):
        return None
    if b.type=="identifier" and ctx.text(b)==state:
        a,b=b,a
        op={"<":">",">":"<","<=":">=",">=":"<="}[op]
    if a.type!="identifier" or ctx.text(a)!=state:
        return None
    try:
        point=integer(ctx,b)
    except ValueError:
        return None
    # Left child is always the lower half of the integer domain.
    if op in ("<=",">"):
        point+=1
    return (point,yes,no) if op in ("<","<=") else (point,no,yes)


def partition(ctx, body, state):
    stack=[(None,None,body)]
    leaves=[]
    while stack:
        lo,hi,node=stack.pop()
        decision=split(ctx,node,state)
        if not decision:
            leaves.append((lo,hi,node))
            continue
        cut,left,right=decision
        if (lo is not None and cut<=lo) or (hi is not None and cut>=hi):
            return []
        stack.extend([(cut,hi,right),(lo,cut,left)])
        if len(stack)+len(leaves)>4096:
            return []
    return leaves


def peel(node):
    while node.type=="parenthesized_expression" and node.named_child_count==1:
        node=node.named_children[0]
    return node


TRUTHY = object()


def known(ctx, node, env, depth=0):
    """Possible integers, false-like or nonnumeric truthy markers. None means unknown."""
    if depth>24:
        return None
    node=peel(node)
    if node.type=="identifier":
        return env.get(ctx.text(node))
    if node.type in ("true","string","table_constructor","function_definition"):
        return (TRUTHY,)
    if node.type=="unary_expression" and node.children[0].type=="not" and node.named_child_count==1:
        operand=known(ctx,node.named_children[0],env,depth+1)
        if operand is None:
            return (TRUTHY,False)
        return tuple(TRUTHY if v is False else False for v in operand)
    if node.type in ("false","nil"):
        return (False,)
    if node.type=="binary_expression" and node.child_count==3 and node.children[1].type in ("and","or"):
        left,right=node.named_children
        a=known(ctx,left,env,depth+1)
        b=known(ctx,right,env,depth+1)
        if node.children[1].type=="and":
            if a is not None and all(v is not False for v in a):
                return b
            if a is not None and all(v is False for v in a):
                return a
            if b is None or len(b)>12:
                return None
            return b+(False,)
        if a is None:
            return None
        if not any(v is False for v in a):
            return a
        if b is None or len(a)+len(b)>12:
            return None
        return tuple(v for v in a if v is not False)+b
    try:
        return (integer(ctx,node),)
    except ValueError:
        return None


def private_registers(ctx, loop):
    """Stack locals of the enclosing function that cannot be captured in Lua.

    Assumes ordinary Lua execution without debugging APIs that edit another
    frame. If a nested function even mentions a name, discard it conservatively.
    """
    block=loop.parent
    if block.type!="block" or block.parent.type not in ("function_definition","function_declaration"):
        return set()
    fn=block.parent
    args=fn.child_by_field_name("parameters")
    names={ctx.text(n) for n in args.named_children if n.type=="identifier"} if args else set()
    for stmt in meaningful(block):
        if stmt==loop:
            break
        if stmt.type=="variable_declaration":
            decl=stmt.named_children[0]
            lhs=decl.named_children[0] if decl.type=="assignment_statement" else decl
            names.update(ctx.text(n) for n in lhs.named_children if n.type=="identifier")
    for node in walk(block):
        if node.type in ("function_definition","function_declaration"):
            names.difference_update(ctx.text(n) for n in walk(node) if n.type=="identifier")
            if not names:
                break
    return names


def exit_lookup(ctx,block,state):
    """Only use a direct final state definition with a simple fixed key.

    The state must also be a private register. Later calls may affect the
    table, but cannot replace the value already held by this register.
    """
    import re
    for stmt in reversed(meaningful(block)):
        if stmt.type=="function_call":
            continue
        if stmt.type=="variable_declaration":
            stmt=stmt.named_children[0]
            if stmt.type=="variable_list":
                if any(ctx.text(n)==state for n in meaningful(stmt)):
                    return
                continue
        if stmt.type!="assignment_statement" or len(meaningful(stmt))!=2:
            return
        lhs,rhs=meaningful(stmt)
        slots=[i for i,n in enumerate(meaningful(lhs)) if ctx.text(n)==state]
        if not slots:
            continue
        if len(slots)!=1 or slots[0]>=len(meaningful(rhs)):
            return
        expr=peel(meaningful(rhs)[slots[0]])
        if expr.type not in ("dot_index_expression","bracket_index_expression") or len(meaningful(expr))!=2:
            return
        base,key=map(peel,meaningful(expr))
        if base.type!="identifier":
            return
        label=ctx.text(key)
        if expr.type=="bracket_index_expression":
            if key.type!="string" or label[:1] not in ('"',"'"):
                return
            label=label[1:-1]
        if re.fullmatch(r"[a-zA-Z0-9_]{1,128}",label):
            return label
        return


def unresolved_reason(ctx,block,state,origins):
    """Explain the last write without interpreting a missing field as nil."""
    for stmt in reversed(meaningful(block)):
        if stmt.type!="assignment_statement":
            continue
        lhs,rhs=stmt.named_children
        for j,target in enumerate(lhs.named_children):
            if ctx.text(target)!=state or j>=rhs.named_child_count:
                continue
            expr=peel(rhs.named_children[j])
            kind=expr.type
            if kind in ("bracket_index_expression","dot_index_expression"):
                base=ctx.text(peel(expr.named_children[0]))
                if base in origins:
                    return {"reason":"field lookup","expression":ctx.text(expr)[:160],
                            "line":stmt.start_point[0]+1,"binding":base,"initial":origins[base]}
                kind="field lookup"
            elif kind=="function_call":
                kind="call result"
            elif kind=="number":
                kind="possible clobber"
            return {"reason":kind,"expression":ctx.text(expr)[:160],"line":stmt.start_point[0]+1}
    return {"reason":"no direct state write","expression":"","line":block.start_point[0]+1}


def destinations(ctx,block,state,private=frozenset()):
    """Follow lexical register assignments including parallel moves and and/or selects."""
    env={}
    for stmt in meaningful(block):
        if stmt.type=="variable_declaration":
            declared=stmt.named_children[0]
            lhs=declared.named_children[0] if declared.type=="assignment_statement" else declared
            if any(ctx.text(n)==state for n in lhs.named_children):
                return None,False
            if declared.type!="assignment_statement":
                for var in lhs.named_children:
                    env.pop(ctx.text(var),None)
                continue
            stmt=declared
        if stmt.type=="return_statement":
            return [],False
        if stmt.type=="assignment_statement":
            lhs,rhs=stmt.named_children
            values=[known(ctx,n,env) for n in rhs.named_children]
            changes={}
            for i,n in enumerate(lhs.named_children):
                if n.type=="identifier":
                    key=ctx.text(n)
                    changes[key]=values[i] if key not in changes and i<len(values) else None
            if any(n.type=="function_call" for n in walk(stmt)):
                env={k:v for k,v in env.items() if k in private}
            env.update(changes)
        elif stmt.type=="function_call":
            env={k:v for k,v in env.items() if k in private}
        else:
            env.clear()
    values=env.get(state)
    if values is None or any(v is TRUTHY for v in values):
        return None,False
    # Python considers False == 0. Split by identity before deduplication.
    targets=list(dict.fromkeys(v for v in values if v is not False))
    return targets,bool(targets) and any(v is False for v in values)


def analyze(source):
    if "while" not in source:
        return None
    ctx=parse(source)
    if ctx.root.has_error:
        return None
    trees=[]
    for n in ctx.walk():
        if n.type!="while_statement" or n.named_child_count!=2:
            continue
        cond,body=n.named_children
        if cond.type!="identifier" or body.type!="block":
            continue
        state=ctx.text(cond)
        leaves=partition(ctx,body,state)
        if len(leaves)>=3:
            trees.append((leaves,state,n.start_point[0]+1,private_registers(ctx,n),n))
    if not trees:
        return None
    result={}
    reasons={}
    may_exit={}
    calls=[]
    join_calls=[]
    skipped=0
    deep_skipped=0
    from dispatch_calls import trace_segments,trace_joins,trace_multiple_joins
    domains={}
    spans={}
    links={}
    index=[]
    total=unknown=0
    from dispatch_context import candidates,reach,closure_sites,outer_arguments
    closures=[]
    entries=[]
    for number,(leaves,state,line,private,loop) in enumerate(trees,1):
        prefix="D"+str(number)+"."
        cuts=[lo for lo,_,_ in leaves[1:]]
        origins=outer_arguments(ctx,loop)
        inputs,factories=candidates(ctx,loop,state,prefix,cuts)
        entries.extend(inputs)
        closures.extend(closure_sites(ctx,loop,leaves,prefix,cuts,factories))
        domains[prefix]={"state":state,"cuts":cuts,"line":line}
        following=[n for n in meaningful(loop.parent) if n.start_byte>=loop.end_byte]
        if following:
            start=ctx.cs(following[0])
            end=ctx.span(following[-1])[1]
            domains[prefix]["after"]=[start,end]
        index.append(f"Dispatch {number}   ·   {state}   ·   transformed line {line}")
        nodes={}
        for pos,(lo,hi,node) in enumerate(leaves):
            key=prefix+str(pos+1)
            spans[key]=list(ctx.span(node))
            nodes[key]=node
            total+=1
            interval=(f"{lo} ≤ " if lo is not None else "")+state+(f" < {hi}" if hi is not None else "")
            dest,mixed=destinations(ctx,node,state,private)
            if dest is None:
                unknown+=1
                reason=unresolved_reason(ctx,node,state,origins)
                reasons[key]=reason
                route="unresolved · "+reason["reason"]
                if reason["reason"]=="field lookup" and state in private:
                    if "binding" in reason:
                        route+=" · "+reason["binding"]+" ← "+reason["initial"].replace("\n"," ").replace("\r"," ")
                    reason["domain"]=prefix
                    literal=exit_lookup(ctx,node,state)
                    if literal and "binding" in reason and "after" in domains[prefix]:
                        reason["literal"]=literal
                    route+=" · nil/false → exit · integer → "+prefix+"*"
            elif not dest:
                route="exit"
            else:
                route=" / ".join(f"{v} → {prefix}{bisect_right(cuts,v)+1}" for v in dest)
            if mixed:
                may_exit[key]=prefix
                route+=" / exit"
            links[key]=[prefix+str(bisect_right(cuts,v)+1) for v in dest] if dest is not None else None
            title=f"{key}   ·   {interval}   ·   {route}"
            index.append(title)
            snippet=textwrap.dedent(" "*min(160,node.start_point[1])+ctx.text(node))
            result[key]="-- "+title+"\n"+snippet
        roots={r["key"] for r in inputs+closures}
        if len(calls)<4096:
            calls.extend(trace_segments(ctx,nodes,links,roots,private,4096-len(calls)))
        variants,omitted=trace_joins(ctx,nodes,links,roots,private,2048-len(join_calls))
        join_calls.extend(variants)
        skipped+=omitted
        if len(join_calls)<2048:
            variants,omitted=trace_multiple_joins(ctx,nodes,links,roots,private,2048-len(join_calls))
            join_calls.extend(variants)
            deep_skipped+=omitted
        index.append("")
    extended={k:list(v or ()) for k,v in links.items()}
    for site in closures:
        extended[site["from"]].append(site["key"])
    return {"deep_skipped":deep_skipped,"join_calls":join_calls,"skipped":skipped,"field_calls":calls,"may_exit":may_exit,"block_spans":spans,"closures":closures,"possible":reach(entries,extended),"inputs":entries,"reached":reach(entries,links),"domains":domains,"reasons":reasons,"links":links,"blocks":result,"count":total,"unknown":unknown,"index":"\n".join(index)}
