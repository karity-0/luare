"""Candidate dispatch inputs inferred from nearby calls, without guest evaluation."""
from bisect import bisect_right

from static_pool import integer, walk

FUNCTIONS={"function_definition","function_declaration"}


def content(node):
    return [n for n in node.named_children if n.type not in ("empty_statement","comment")]


def unwrap(node):
    while node.type=="parenthesized_expression" and node.named_child_count==1:
        node=node.named_children[0]
    return node


def parameters(ctx,fn):
    args=fn.child_by_field_name("parameters")
    return [ctx.text(x) for x in content(args)] if args else []


def assignment(ctx,stmt):
    if stmt.type=="function_declaration":
        name=stmt.child_by_field_name("name")
        if name and name.type=="identifier":
            yield ctx.text(name),stmt
        return
    if stmt.type=="variable_declaration":
        stmt=stmt.named_children[0]
    if stmt.type!="assignment_statement" or stmt.named_child_count!=2:
        return
    lhs,rhs=stmt.named_children
    values=content(rhs)
    for i,var in enumerate(content(lhs)):
        if var.type=="identifier":
            value=values[i] if i<len(values) else None
            yield ctx.text(var),unwrap(value) if value else None


def returned(ctx,fn):
    body=fn.child_by_field_name("body")
    statements=content(body) if body else []
    if not statements or statements[-1].type!="return_statement":
        return
    items=content(statements[-1])
    if len(items)==1 and items[0].named_child_count==1:
        return unwrap(items[0].named_children[0])


def forwarded(ctx,fn,callee,slot):
    """Find a function returning a closure that forwards a factory parameter."""
    ret=returned(ctx,fn)
    params=parameters(ctx,fn)
    if not ret or callee in params:
        return
    body=content(fn.child_by_field_name("body"))
    candidate=ret
    bindings={}
    for stmt in body[:-1]:
        if stmt.type not in ("variable_declaration","assignment_statement","function_declaration"):
            return
        for k,v in assignment(ctx,stmt):
            if k==callee or k in params:
                return
            bindings[k]=v if k not in bindings else None
    if ret.type=="identifier":
        candidate=bindings.get(ctx.text(ret))
    if not candidate or candidate.type not in FUNCTIONS:
        return
    nested=candidate.child_by_field_name("body")
    if not nested or len(content(nested))!=1:
        return
    call=returned(ctx,candidate)
    if not call or call.type!="function_call":
        return
    target=call.child_by_field_name("name")
    args=call.child_by_field_name("arguments")
    if not target or ctx.text(target)!=callee or not args or args.named_child_count<=slot:
        return
    arg=unwrap(args.named_children[slot])
    name=ctx.text(arg)
    inner=parameters(ctx,candidate)
    if name in inner or callee in inner or arg.type!="identifier" or params.count(name)!=1:
        return
    return params.index(name)


def direct_calls(stmt):
    stack=[stmt]
    while stack:
        node=stack.pop()
        if node.type in FUNCTIONS:
            continue
        if node.type=="function_call":
            yield node
        stack.extend(reversed(node.named_children))


def invoked_result(call):
    while call.parent and call.parent.type=="parenthesized_expression":
        call=call.parent
    return call.parent and call.parent.type=="function_call" and call.parent.child_by_field_name("name")==call


def neighborhood(ctx,loop,state,factories):
    fn=loop.parent.parent
    if not fn or fn.type not in FUNCTIONS:
        return
    params=parameters(ctx,fn)
    if params.count(state)!=1:
        return
    for stmt in content(loop.parent):
        if stmt==loop:
            break
        if stmt.type!="variable_declaration" or any(ctx.text(n)==state for n in walk(stmt) if n.type=="identifier"):
            return
    decl=fn
    while decl.parent and decl.parent.type not in ("chunk","block"):
        if decl.parent.type in FUNCTIONS:
            return
        decl=decl.parent
    if not decl.parent:
        return
    bindings=list(assignment(ctx,decl))
    names=[k for k,v in bindings if v==fn]
    if len(names)!=1:
        return
    name=names[0]
    if sum(k==name for k,_ in bindings)!=1:
        return
    slot=params.index(state)
    forms={name:(slot,False)}
    # Lua simultaneous local initializers cannot capture the siblings they
    # introduce. A helper can only refer to a previously declared dispatcher.
    for key,helper in bindings:
        if decl.type=="variable_declaration":
            break
        if helper and helper.type in FUNCTIONS and helper!=fn and sum(k==key for k,_ in bindings)==1:
            pos=forwarded(ctx,helper,name,slot)
            if pos is not None:
                forms[key]=(pos,True)
    # Keep closure construction separate from ordinary flow. A function
    # value can escape and never actually be invoked.
    for key,(position,is_factory) in forms.items():
        if is_factory and key not in params:
            factories[key]=position
    for stmt in content(decl.parent):
        if stmt.start_byte<decl.end_byte:
            continue
        if stmt.type not in ("return_statement","function_call","variable_declaration","assignment_statement"):
            break
        for call in direct_calls(stmt):
            target=call.child_by_field_name("name")
            args=call.child_by_field_name("arguments")
            if not target or not args:
                continue
            key=ctx.text(unwrap(target))
            if key not in forms:
                continue
            pos,factory=forms[key]
            values=content(args)
            if len(values)<=pos or (factory and not invoked_result(call)):
                continue
            try:
                seed=integer(ctx,values[pos])
            except ValueError:
                continue
            yield dict(value=seed,callee=key,dispatcher=name,line=call.start_point[0]+1)
        reassigned={k for k,_ in assignment(ctx,stmt) if k in forms}
        if stmt.type=="variable_declaration":
            child=stmt.named_children[0]
            if child.type=="variable_list":
                reassigned.update(ctx.text(v) for v in child.named_children if ctx.text(v) in forms)
        if reassigned:
            if name in reassigned:
                factories.clear()
            for k in reassigned:
                factories.pop(k,None)
            break


def candidates(ctx,loop,state,prefix,cuts):
    result=[]
    factories={}
    for row in neighborhood(ctx,loop,state,factories):
        row["key"]=prefix+str(bisect_right(cuts,row["value"])+1)
        result.append(row)
        if len(result)>=64:
            break
    return result,factories


def closure_sites(ctx,loop,leaves,prefix,cuts,factories):
    if not factories:
        return []
    blocked=set()
    for node in walk(loop.parent):
        if node.type in ("variable_list","parameters","for_numeric_clause","function_declaration"):
            if node.type in ("for_numeric_clause","function_declaration"):
                names=node.named_children[:1]
            else:
                names=node.named_children
            blocked.update(ctx.text(x) for x in names if x.type=="identifier")
    helpers={k:v for k,v in factories.items() if k not in blocked}
    if not helpers:
        return []
    sites=[]
    for pos,(_,_,node) in enumerate(leaves,1):
        for call in direct_calls(node):
            target=call.child_by_field_name("name")
            args=call.child_by_field_name("arguments")
            if not args or not target or target.type!="identifier":
                continue
            helper=ctx.text(target)
            slot=helpers.get(helper)
            if slot is None or args.named_child_count<=slot:
                continue
            try:
                value=integer(ctx,args.named_children[slot])
            except ValueError:
                continue
            sites.append({"from":prefix+str(pos),"callee":helper,"value":value,
                          "key":prefix+str(bisect_right(cuts,value)+1),"line":call.start_point[0]+1})
            if len(sites)>=4096:
                return sites
    return sites


def reach(entries,links):
    pending=[row["key"] for row in entries]
    seen=set()
    while pending:
        key=pending.pop()
        if key in seen:
            continue
        seen.add(key)
        pending.extend(links[key] or ())
    return [key for key in links if key in seen]


def outer_arguments(ctx,loop):
    """Initial arguments of the immediately enclosing anonymous invocation.

    Reject reassigned locals and names shadowed in the dispatch function.
    No assumption is made about the current contents of a table argument.
    """
    fn=loop.parent.parent
    if not fn or fn.type not in FUNCTIONS:
        return {}
    outer=fn.parent
    while outer and outer.type not in FUNCTIONS:
        outer=outer.parent
    if not outer or outer.type!="function_definition":
        return {}
    call=outer.parent
    while call and call.type=="parenthesized_expression":
        call=call.parent
    if not call or call.type!="function_call":
        return {}
    called=call.child_by_field_name("name")
    args=call.child_by_field_name("arguments")
    if not called or unwrap(called)!=outer or not args:
        return {}
    params=parameters(ctx,outer)
    banned=set(parameters(ctx,fn))
    # Do not confuse identically named parameters of unrelated closures.
    stack=[outer.child_by_field_name("body")]
    while stack:
        node=stack.pop()
        if node.type in FUNCTIONS and node!=fn:
            if node.type=="function_declaration":
                name=node.child_by_field_name("name")
                if name:
                    banned.add(ctx.text(name))
            continue
        if node.type in ("variable_list","for_numeric_clause"):
            names=node.named_children if node.type=="variable_list" else node.named_children[:1]
            banned.update(ctx.text(n) for n in names if n.type=="identifier")
        stack.extend(reversed(node.named_children))
    return {k:ctx.text(v)[:180] for k,v in zip(params,content(args))
            if k not in banned and params.count(k)==1 and k!="..."}
