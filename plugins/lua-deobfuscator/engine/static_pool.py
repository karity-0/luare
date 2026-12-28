"""Read literal pools and affine accessors without interpreting the input."""
import base64
import re

from core import Replacement, apply_replacements
from lua_eval import lua_string_literal
from ts_utils import parse


def walk(node):
    stack = [node]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(reversed(item.named_children))


def integer(ctx, node, depth=0):
    if depth > 48 or node is None:
        raise ValueError("nonconstant index")
    kids = node.named_children
    if node.type == "number" and re.fullmatch(r"[0-9]{1,15}", ctx.text(node)):
        return int(ctx.text(node))
    if node.type == "parenthesized_expression" and len(kids) == 1:
        return integer(ctx, kids[0], depth+1)
    if node.type == "unary_expression" and node.children[0].type == "-":
        return -integer(ctx, kids[0], depth+1)
    if node.type == "binary_expression" and len(kids) == 2:
        op = node.children[1].type
        a, b = (integer(ctx, k, depth+1) for k in kids)
        if op in ("+", "-", "*"):
            n = {"+": a+b, "-": a-b, "*": a*b}[op]
            if abs(n) <= 2**53-1:
                return n
    raise ValueError("nonconstant index")


def literal(ctx, node):
    if node.type == "identifier":
        return ctx.text(node)
    s = ctx.text(node)
    if node.type != "string" or s[0] not in "'\"" or not re.fullmatch(r"(?:[^\\]|\\[0-9]{1,3})*", s[1:-1]):
        raise ValueError("unsupported literal")
    return re.sub(r"\\(\d{1,3})", lambda m: chr(int(m[1])), s[1:-1])


def values(table):
    if table.type != "table_constructor":
        raise ValueError("expected constructor")
    for field in table.named_children:
        if field.type != "field" or len(field.named_children) != 1:
            raise ValueError("non-sequential field")
        yield field.named_children[0]


def rotate(ctx, stmt, name, strings):
    """Recognize a literal ipairs range list and the four-target reversal assignment."""
    clause, body = stmt.named_children
    vars_, exprs = clause.named_children
    call, = exprs.named_children
    fn, args = call.named_children
    if ctx.text(fn) != "ipairs" or len(vars_.named_children) != 2:
        raise ValueError("unexpected rotation")
    key = ctx.text(vars_.named_children[1])
    table, = args.named_children
    ranges = list(values(table))
    if not 1 <= len(ranges) <= 12:
        raise ValueError("unbounded reversals")
    loop, = [n for n in body.named_children if n.type != "empty_statement"]
    if loop.type != "while_statement":
        raise ValueError("expected while")
    cond, inner = loop.named_children
    assign, = [n for n in inner.named_children if n.type != "empty_statement"]
    if assign.type != "assignment_statement" or name == key:
        raise ValueError("unexpected swap")
    def canonical(node, depth=0):
        if depth > 12:
            raise ValueError("depth")
        try:
            return str(integer(ctx, node))
        except ValueError:
            pass
        parts = [canonical(n, depth+1) for n in node.named_children]
        if node.type == "identifier":
            return ctx.text(node)
        if node.type == "bracket_index_expression" and len(parts) == 2:
            return parts[0]+"["+parts[1]+"]"
        if node.type == "binary_expression" and len(parts) == 2:
            return parts[0]+node.children[1].type+parts[1]
        raise ValueError("unexpected expression")
    left, right = assign.named_children
    lo, hi = key+"[1]", key+"[2]"
    a, b = name+"["+lo+"]", name+"["+hi+"]"
    if (canonical(cond) != lo+"<"+hi or [canonical(n) for n in left.named_children] != [a,b,lo,hi]
            or [canonical(n) for n in right.named_children] != [b,a,lo+"+1",hi+"-1"]):
        raise ValueError("unexpected swap")
    for pair in ranges:
        start, end = [integer(ctx,n) for n in values(pair)]
        if not 1 <= start <= end <= len(strings):
            raise ValueError("range")
        strings[start-1:end] = reversed(strings[start-1:end])
    return len(ranges)


def alphabet(ctx, stmt, pool):
    text = ctx.text(stmt)
    if not all(part in text for part in ("string.char","string.sub","table.concat","math.floor")) or not any(
            n.type=="for_statement" for n in walk(stmt)):
        raise ValueError("no string codec")
    if not re.search(r"\blocal\s+\w+\s*=\s*"+re.escape(pool)+r"\b",text):
        raise ValueError("unrelated codec")
    candidates = [n for n in walk(stmt) if n.type == "table_constructor" and n.named_child_count == 64]
    table, = candidates
    slots = {}
    for item in table.named_children:
        key, value = item.named_children
        ch = literal(ctx,key)
        if len(ch)!=1 or not ch.isascii() or ch=="=":
            raise ValueError("alphabet")
        slots[integer(ctx,value)] = ch
    if set(slots)!=set(range(64)) or len(set(slots.values()))!=64:
        raise ValueError("not a permutation")
    return "".join(slots[i] for i in range(64))


def wrapper(ctx, decl, pool):
    name, params, body = decl.named_children
    param, = params.named_children
    ret, = body.named_children
    exprs, = ret.named_children
    lookup, = exprs.named_children
    if (not ctx.text(decl).startswith("local ") or ret.type != "return_statement" or
            lookup.type != "bracket_index_expression" or ctx.text(lookup.named_children[0]) != pool):
        raise ValueError("not a lookup")
    expr = lookup.named_children[1]
    offset = 0
    if expr.type == "binary_expression":
        var, delta = expr.named_children
        op = expr.children[1].type
        if op not in ("+","-"):
            raise ValueError("non-affine wrapper")
        offset = integer(ctx,delta) * (1 if op=="+" else -1)
        expr = var
    if ctx.text(expr) != ctx.text(param) or ctx.text(param)==pool:
        raise ValueError("different binding")
    return ctx.text(name), offset


def extract(ctx, table):
    data = list(values(table))
    if not data or len(data)>8192 or any(n.type!="string" for n in data):
        return None
    exprs = table.parent
    if exprs.type!="expression_list" or len(exprs.named_children)!=1:
        return None
    stmt = exprs.parent.parent
    if stmt.type!="variable_declaration":
        return None
    name_node, = exprs.parent.named_children[0].named_children
    name = ctx.text(name_node)
    if name_node.type!="identifier":
        return None
    siblings = [s for s in stmt.parent.named_children if s.start_byte>=stmt.end_byte and s.type not in ("empty_statement","comment")]
    pool = [literal(ctx,n) for n in data]
    getter = None
    offset = swaps = 0
    codec = None
    last = stmt
    for item in siblings[:3]:
        if item.type=="function_declaration" and not getter:
            getter,offset = wrapper(ctx,item,name)
        elif item.type=="for_statement" and not swaps and not codec:
            swaps = rotate(ctx,item,name,pool)
        elif item.type=="do_statement" and not codec:
            codec = alphabet(ctx,item,name)
        else:
            break
        last = item
    if not getter or getter == name or not siblings:
        return None
    if codec:
        translation = str.maketrans(codec,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")
        decoded = []
        for raw in pool:
            if not set(raw).issubset(codec+"="):
                raise ValueError("invalid alphabet")
            bs = base64.b64decode(raw.translate(translation),validate=True)
            decoded.append(lua_string_literal(list(bs)))
    else:
        if any(not s.isascii() for s in pool):
            return None
        decoded = [lua_string_literal(list(s.encode("ascii"))) for s in pool]
    edits, skipped, examples = [], 0, []
    limit = 0
    # Track declarations through the rest of their lexical block, including later siblings.
    intervals={getter:[],name:[]}
    for item in siblings:
        if item.start_byte < last.end_byte:
            continue
        for n in walk(item):
            if n.type=="variable_declaration":
                decl=n.named_children[0]
                lhs=decl.named_children[0] if decl.type=="assignment_statement" else decl
                for var in lhs.named_children:
                    key=ctx.text(var)
                    if key in intervals:
                        intervals[key].extend([(var.start_byte,var.end_byte),(n.end_byte,n.parent.end_byte)])
            elif n.type=="function_declaration" and ctx.text(n).startswith("local "):
                key=ctx.text(n.named_children[0])
                if key in intervals:
                    intervals[key].append((n.start_byte,n.parent.end_byte))
            elif n.type in ("for_generic_clause","for_numeric_clause"):
                lhs=n.named_children[0]
                for var in (lhs.named_children if lhs.type=="variable_list" else [lhs]):
                    key=ctx.text(var)
                    if key in intervals:
                        intervals[key].extend([(var.start_byte,var.end_byte),(n.end_byte,n.parent.end_byte)])
            if n.type!="identifier":
                continue
            ident = ctx.text(n)
            if ident not in (getter,name):
                continue
            if any(start<=n.start_byte<end for start,end in intervals[ident]):
                continue
            parent = n.parent
            if parent.type in ("dot_index_expression","method_index_expression") and n==parent.named_children[-1]:
                continue
            if parent.type=="parameters":
                continue
            scope=parent
            shadowed=False
            while scope and scope!=stmt.parent:
                if scope.type in ("function_definition","function_declaration"):
                    params=scope.child_by_field_name("parameters")
                    if params and any(ctx.text(x)==ident for x in params.named_children):
                        shadowed=True
                        break
                scope=scope.parent
            if shadowed:
                continue
            if ident == name:
                return None
            if parent.type!="function_call" or parent.named_children[0]!=n:
                # Shadowed names cannot safely be substituted.
                return None
            args = parent.named_children[-1].named_children
            try:
                arg, = args
                index = integer(ctx,arg)+offset
                if not 1<=index<=len(decoded):
                    raise ValueError("outside array")
            except ValueError:
                skipped+=1
                continue
            value=decoded[index-1]
            limit+=len(value)
            if limit>4*1024*1024:
                raise ValueError("expanded pool too large")
            edits.append(Replacement(*ctx.span(parent),"("+value+")"))
            if len(examples)<12:
                examples.append(ctx.text(parent)[:80]+" → "+value[:80])
    if not edits and not codec:
        return None
    report={"pool": name,"getter":getter,"offset":offset,"reversals":swaps,
            "encoding":"base64" if codec else "literal","entries":len(decoded),
            "lookups":len(edits),"unresolved":skipped,"values":decoded,"examples":examples}
    return report,edits


def recover(source):
    ctx=parse(source)
    if ctx.root.has_error:
        return source,None
    for node in ctx.walk():
        if node.type!="table_constructor" or node.named_child_count>8192:
            continue
        try:
            found=extract(ctx,node)
        except (ValueError,IndexError,OverflowError,RecursionError):
            continue
        if found:
            report,edits=found
            return apply_replacements(source,edits),report
    return source,None
