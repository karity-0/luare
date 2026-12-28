"""Integer guard partitions for nested if statements, including partial excerpts."""
from static_dispatch import meaningful, peel
from static_pool import integer
from ts_utils import parse

REVERSE = {"<":">", ">":"<", ">=":"<=", "<=":">=", "==":"==", "~=":"~="}


def predicate(ctx, expr):
    expr = peel(expr)
    if expr.type!="binary_expression" or len(expr.children)!=3:
        return
    x, op, y = expr.children
    op = op.type
    if op not in REVERSE:
        return
    x, y = peel(x), peel(y)
    if y.type=="identifier":
        x, y, op = y, x, REVERSE[op]
    if x.type!="identifier":
        return
    try:
        return ctx.text(x), op, integer(ctx,y)
    except ValueError:
        return


def split(lo, hi, op, point):
    """Yield nonempty disjoint half-open integer intervals and test outcomes."""
    if op in ("==","~="):
        first, second = point, point+1
        left, middle = op=="~=", op=="=="
    else:
        first = second = point + int(op in ("<=",">"))
        left, middle = op in ("<","<="), False
    if lo is None or lo<first:
        yield lo, first if hi is None else min(hi,first), left
    if first<second and (lo is None or lo<=first) and (hi is None or hi>first):
        yield first, second, middle
    if hi is None or hi>second:
        yield second if lo is None else max(lo,second), hi, not left if first==second else left


def decision(ctx, node, name):
    if node.type!="if_statement":
        return
    parts = meaningful(node)
    if len(parts)<2 or parts[1].type!="block":
        return
    arms = []
    other = None
    for pair in [parts[:2]]+[meaningful(n) for n in parts[2:]]:
        if len(pair)==1 and pair[0].type=="block":
            other = pair[0]
            continue
        if len(pair)!=2 or pair[1].type!="block":
            return
        test = predicate(ctx,pair[0])
        if not test or test[0]!=name:
            return
        arms.append((*test[1:],pair[1]))
    return arms, other


def partition(ctx, root, name, visited, budget):
    stack = [(None,None,root)]
    leaves = []
    while stack:
        lo,hi,node = stack.pop()
        tests = decision(ctx,node,name) if node else None
        if not tests:
            leaves.append((lo,hi,node))
            continue
        visited.add(node.start_byte)
        arms,other = tests
        leftovers = [(lo,hi)]
        selected = []
        for op,n,body in arms:
            budget[0] -= len(leftovers)+1
            if budget[0]<0:
                return []
            remaining = []
            for lower,upper in leftovers:
                for a,b,hit in split(lower,upper,op,n):
                    if hit:
                        selected.append((a,b,body))
                    else:
                        remaining.append((a,b))
            leftovers = remaining
        selected.extend((a,b,other) for a,b in leftovers)
        for a,b,body in selected:
            items = meaningful(body) if body else []
            if len(items)==1 and items[0].type=="if_statement" and decision(ctx,items[0],name):
                stack.append((a,b,items[0]))
            else:
                leaves.append((a,b,body))
        if len(leaves)+len(stack)>2048:
            return []
    return sorted(leaves,key=lambda r:(r[0] is not None,r[0]))


def index(source, origin="Result", limit=1024):
    if source.count("if")<3:
        return []
    import re
    prefix="return " if re.match(r"function\s*\(",source) else ""
    ctx=parse(prefix+source)
    if ctx.root.has_error:
        return []
    visited=set()
    budget=[24000]
    result=[]
    for node in ctx.walk():
        if node.type!="if_statement" or node.start_byte in visited or not node.named_children:
            continue
        test=predicate(ctx,node.named_children[0])
        if not test:
            continue
        name=test[0]
        rows=partition(ctx,node,name,visited,budget)
        if budget[0]<0:
            break
        if sum(bool(body) for _,_,body in rows)<4:
            continue
        group=f"{origin} · L{node.start_point[0]+1} · {name}"
        if len(rows)+len(result)>limit:
            break
        for lo,hi,body in rows:
            guard=(f"{lo} ≤ " if lo is not None else "")+name+(f" < {hi}" if hi is not None else "")
            if lo is not None and hi==lo+1:
                guard=f"{name} == {lo}"
            result.append(dict(group=group,origin=origin,guard=guard,
                               span=[n-len(prefix) for n in ctx.span(body)] if body else None))
    return result


def attach(details,sources):
    rows=[]
    for origin,source in sources.items():
        rows.extend(index(source,origin,1024-len(rows)))
        if len(rows)>=1024:
            break
    if not rows:
        return
    details["cases"]=rows
    details["passes"].append("integer-guards")
    details["views"]["Integer guards"]="\n".join(
        row["group"]+"   "+row["guard"]+("   → fallthrough" if not row["span"] else "")
        for row in rows)
