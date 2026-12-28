"""Candidate transitions in numeric decision trees spanning multiple methods.

Only literal comparisons, constant assignments and explicit return slots are
considered. This module does not execute a method or reconstruct its data.
"""
from bisect import bisect_right
from textwrap import dedent

from static_dispatch import TRUTHY, integer, known, meaningful, peel
from ts_utils import parse


def comparison(ctx, expr, name):
    expr=peel(expr)
    if expr.type!="binary_expression" or len(expr.named_children)!=2:
        return None
    a,b=expr.named_children
    op=expr.children[1].type
    if op not in ("<","<=",">",">="):
        return None
    if ctx.text(b)==name:
        a,b=b,a
        op={"<":">",">":"<","<=":">=",">=":"<="}[op]
    if a.type!="identifier" or ctx.text(a)!=name:
        return None
    try:
        point=integer(ctx,b)
    except ValueError:
        return None
    return point+int(op in ("<=",">")),op in ("<","<=")


def decision(ctx,block,protected=()):
    statements=meaningful(block)
    for item in statements[:-1]:
        if item.type!="variable_declaration" or item.named_children[0].type!="variable_list":
            return None
        if any(ctx.text(n) in protected for n in item.named_children[0].named_children):
            return None
    if statements and statements[-1].type=="if_statement":
        return statements[-1]
    return None


def children(ctx,node,state,low,high):
    parts=node.named_children
    if len(parts)<3 or parts[-1].type!="else_statement":
        return None
    cases=[parts[:2]]+[p.named_children for p in parts[2:-1]]
    result=[]
    for case in cases:
        if len(case)!=2 or case[1].type!="block":
            return None
        test=comparison(ctx,case[0],state)
        if test is None:
            return None
        cut,less=test
        if (low is not None and cut<=low) or (high is not None and cut>=high):
            return None
        if less:
            result.append((low,cut,case[1]))
            low=cut
        else:
            result.append((cut,high,case[1]))
            high=cut
    otherwise=parts[-1].named_children
    if len(otherwise)!=1 or otherwise[0].type!="block":
        return None
    return result+[(low,high,otherwise[0])]


def leaves(ctx,body,state,receiver=None):
    stack=[(None,None,body)]
    result=[]
    while stack:
        low,high,block=stack.pop()
        test=decision(ctx,block,(state,receiver))
        split=children(ctx,test,state,low,high) if test else None
        if split:
            stack.extend(reversed(split))
        else:
            result.append((low,high,block))
        if len(stack)+len(result)>2048:
            return []
    return result


def parse_method(text):
    ctx=parse("return "+text)
    if ctx.root.has_error:
        return None
    fn=next((node for node in ctx.walk() if node.type=="function_definition"),None)
    if fn is None:
        return None
    params=fn.child_by_field_name("parameters")
    body=fn.child_by_field_name("body")
    if params is None or body is None:
        return None
    args=[ctx.text(x) for x in params.named_children]
    return ctx,args,body


def literal_values(ctx,expr):
    vals=known(ctx,expr,{})
    if vals is None or any(v is False or v is TRUTHY for v in vals):
        return []
    return list(dict.fromkeys(vals))


def shadows(ctx,statements,names):
    for stmt in statements:
        if stmt.type=="variable_declaration":
            decl=stmt.named_children[0]
            lhs=decl.named_children[0] if decl.type=="assignment_statement" else decl
            if any(ctx.text(n) in names for n in lhs.named_children):
                return True
    return False


def handler(ctx,stmt,state,receiver,forwarded=None):
    if stmt.type!="assignment_statement" or len(stmt.named_children)!=2:
        return None
    lhs,rhs=stmt.named_children
    targets=[ctx.text(n) for n in lhs.named_children]
    if targets.count(state)!=1:
        return None
    slot=targets.index(state)
    if slot>=rhs.named_child_count:
        return None
    val=peel(rhs.named_children[slot])
    if val.type!="function_call":
        return None
    if val.named_child_count!=2:
        return None
    fn,args=val.named_children
    if fn.type!="method_index_expression" or ctx.text(fn.named_children[0])!=receiver:
        return None
    actual=[ctx.text(a) for a in args.named_children]
    state=forwarded or state
    if actual.count(state)!=1:
        return None
    return ctx.text(fn.named_children[1]),actual.index(state)+1


def return_paths(block,depth=0):
    """Require an explicit return on every arm. Ignore nested function bodies."""
    statements=meaningful(block)
    if depth>16 or not statements:
        return []
    last=statements[-1]
    if any(s.type not in ("variable_declaration","assignment_statement","function_call")
           for s in statements[:-1]):
        return []
    if last.type=="return_statement" and last.named_children:
        return [last.named_children[0].named_children]
    if last.type!="if_statement" or last.named_children[-1].type!="else_statement":
        return []
    parts=last.named_children
    branches=[parts[1]]+[n.named_children[-1] for n in parts[2:] if n.named_child_count]
    if len(branches)!=len(parts)-1 or any(n.type!="block" for n in branches):
        return []
    result=[]
    for branch in branches:
        paths=return_paths(branch,depth+1)
        if not paths:
            return []
        result.extend(paths)
    return result


def tag_cases(ctx,stmt,state,outputs):
    """Map status tags to the returned value assigned to the dispatch variable."""
    parts=stmt.named_children
    if stmt.type!="if_statement" or len(parts)<2:
        return None
    cases={}
    for arm in [parts[:2]]+[p.named_children for p in parts[2:]]:
        if len(arm)!=2 or arm[0].type!="binary_expression" or arm[0].children[1].type!="==":
            return None
        left,right=arm[0].named_children
        if ctx.text(left)!=outputs[0]:
            return None
        try:
            tag=integer(ctx,right)
        except ValueError:
            return None
        actions=meaningful(arm[1])
        if len(actions)!=1 or tag in cases:
            return None
        action=actions[0]
        if action.type=="return_statement":
            cases[tag]=-1
        elif action.type=="assignment_statement":
            lhs,rhs=action.named_children
            keys=[ctx.text(n) for n in lhs.named_children]
            if keys.count(state)!=1 or keys.index(state)>=rhs.named_child_count:
                return None
            name=ctx.text(rhs.named_children[keys.index(state)])
            if outputs.count(name)!=1:
                return None
            cases[tag]=outputs.index(name)
        else:
            return None
    return cases


def returned_state(ctx,leaf,cases):
    values=[]
    terminal=False
    paths=return_paths(leaf)
    for path in paths:
        if not path:
            return [],False
        slot=0
        if cases is not None:
            tags=literal_values(ctx,path[0])
            if len(tags)!=1 or tags[0] not in cases:
                return [],False
            slot=cases[tags[0]]
            if slot<0:
                terminal=True
                continue
        if slot>=len(path):
            return [],False
        resolved=literal_values(ctx,path[slot])
        if not resolved:
            return [],False
        values.extend(resolved)
    if terminal and values:
        return [],False
    return list(dict.fromkeys(values)),terminal


def direct(ctx,node,state,depth=0):
    """Read a concrete final assignment, including a complete conditional split."""
    statements=meaningful(node)
    if not statements or depth>12 or shadows(ctx,statements,(state,)):
        return []
    last=statements[-1]
    if last.type=="assignment_statement" and last.named_child_count==2:
        lhs,rhs=last.named_children
        names=[ctx.text(n) for n in lhs.named_children]
        if names.count(state)!=1:
            return []
        slot=names.index(state)
        if slot<rhs.named_child_count:
            return literal_values(ctx,rhs.named_children[slot])
    if last.type=="if_statement":
        parts=last.named_children
        if parts[-1].type!="else_statement":
            return []
        branches=[parts[1]]+[n.named_children[-1] for n in parts[2:] if n.named_child_count]
        if len(branches)!=len(parts)-1 or any(n.type!="block" for n in branches):
            return []
        values=[]
        for branch in branches:
            targets=direct(ctx,branch,state,depth+1)
            if not targets:
                return []
            values.extend(targets)
        return list(dict.fromkeys(values))
    return []


def snippet(ctx,node):
    return dedent(" "*min(node.start_point[1],128)+ctx.text(node)).strip()


def range_text(name,lo,hi):
    return (f"{lo} ≤ " if lo is not None else "")+name+(f" < {hi}" if hi is not None else "")


def build(methods,entry):
    """Project the entry loop's dispatch state onto callee parameters."""
    root=parse_method(methods[entry])
    if not root:
        return None
    ctx,args,body=root
    if not args:
        return None
    loops=[s for s in meaningful(body) if s.type=="while_statement"]
    for loop in loops:
        block=loop.child_by_field_name("body")
        top=decision(ctx,block) if block else None
        if top is None:
            continue
        cond=top.named_children[0]
        states=[ctx.text(v) for v in cond.named_children if v.type=="identifier"]
        if len(states)!=1:
            continue
        state=states[0]
        outer=leaves(ctx,block,state,args[0])
        if len(outer)<3:
            continue
        routes=[]
        parsed={}
        for lo,hi,node in outer:
            statements=meaningful(node)
            call=handler(ctx,statements[-1],state,args[0]) if statements else None
            cases=None
            if not call and len(statements)>=2 and statements[-2].type=="assignment_statement":
                outputs=[ctx.text(n) for n in statements[-2].named_children[0].named_children]
                if outputs:
                    cases=tag_cases(ctx,statements[-1],state,outputs)
                    if cases:
                        call=handler(ctx,statements[-2],outputs[0],args[0],state)
            if call:
                before=statements[:-2] if cases else statements[:-1]
                for stmt in before:
                    if stmt.type=="variable_declaration":
                        if shadows(ctx,[stmt],(state,args[0])):
                            call=None
                    elif stmt.type=="assignment_statement":
                        if any(ctx.text(v) in (state,args[0]) for v in stmt.named_children[0].named_children):
                            call=None
                    else:
                        call=None
            if call and call[0] in methods and call[0]!=entry:
                name,index=call
                if name not in parsed:
                    parsed[name]=parse_method(methods[name])
                sub=parsed[name]
                if sub and index<len(sub[1]) and sub[1][index] not in sub[1][index+1:] and sub[1][index]!="...":
                    inner,params,innerbody=sub
                    for a,b,leaf in leaves(inner,innerbody,params[index]):
                        start=a if lo is None else lo if a is None else max(lo,a)
                        end=b if hi is None else hi if b is None else min(hi,b)
                        if start is not None and end is not None and start>=end:
                            continue
                        dest,exits=returned_state(inner,leaf,cases)
                        routes.append((start,end,name,dest,exits,snippet(inner,leaf)))
                    continue
            values=direct(ctx,node,state)
            terminal=bool(statements and statements[-1].type=="return_statement")
            routes.append((lo,hi,entry,values,terminal,snippet(ctx,node)))
        if not routes or len(routes)>2048:
            return None
        routes.sort(key=lambda r:(r[0] is not None,r[0]))
        report=[]
        if routes[0][0] is not None or routes[-1][1] is not None:
            return None
        if any(a[1]!=b[0] for a,b in zip(routes,routes[1:])):
            return None
        cuts=[r[0] for r in routes[1:]]
        for lo,hi,name,values,terminal,text in routes:
            report.append({"source":text,"targets":[bisect_right(cuts,v) for v in values],"low":lo,"high":hi,"method":name,"state":state,
                           "guard":range_text(state,lo,hi),"values":values,"terminal":terminal})
        return report
    return None
