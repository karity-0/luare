"""Read the register fetch and selector edges in ordered, flattened programs."""
from lua_eval import parse_number
from ts_utils import TSContext
from passes.ordered_cff import walk


def numeric(node, d=0):
    if d > 60:
        raise ValueError
    t = node.type
    if t == "number":
        n = parse_number(node.text.decode())
    elif t == "parenthesized_expression":
        n = numeric(node.named_children[0], d + 1)
    elif t == "unary_expression" and node.children[0].type == "-":
        n = -numeric(node.named_children[0], d + 1)
    elif t == "binary_expression" and node.child_count == 3:
        l, op, r = node.children
        a, b = numeric(l, d + 1), numeric(r, d + 1)
        if op.type == "+":
            n = a + b
        elif op.type == "-":
            n = a - b
        elif op.type == "%" and b > 0:
            n = a % b
        else:
            raise ValueError
    else:
        raise ValueError
    if n is None or abs(n) >= 2**53 or int(n * 2) != n * 2:
        raise ValueError
    return int(n) if int(n) == n else n


def normalize(s):
    ctx = TSContext(s)
    out = []
    cursor = 0
    for n in ctx.walk():
        if (
            n.type
            not in (
                "parenthesized_expression",
                "unary_expression",
                "binary_expression",
                "number",
            )
            or ctx.cs(n) < cursor
        ):
            continue
        try:
            v = numeric(n)
        except ValueError:
            continue
        a, b = ctx.span(n)
        out.extend([s[cursor:a], " " + str(v) + " "])
        cursor = b
    out.append(s[cursor:])
    return "".join(out)


def assignments(block):
    values = {}
    for stmt in block.named_children:
        if stmt.type != "assignment_statement":
            continue
        lhs, rhs = stmt.named_children

        def val(n, depth=0):
            if depth > 32:
                raise ValueError("expression too deep")
            if n.type == "identifier":
                key = n.text.decode()
                return values.get(key, key)
            if n.type == "number":
                return numeric(n)
            if (
                n.type in ("bracket_index_expression", "binary_expression")
                and n.named_child_count == 2
            ):
                a, b = n.named_children
                return (
                    "get"
                    if n.type == "bracket_index_expression"
                    else n.children[1].type,
                    val(a, depth + 1),
                    val(b, depth + 1),
                )

        changes = {
            k.text.decode(): val(v)
            for k, v in zip(lhs.named_children, rhs.named_children)
            if k.type == "identifier"
        }
        values.update(changes)
        yield changes, values


def reads(value, table):
    return isinstance(value, tuple) and value[:2] == ("get", table)


def runtime(source):
    return inspect_runtime(TSContext(normalize(source)))


def inspect_runtime(ctx):
    if ctx.root.has_error:
        raise ValueError
    loop = max(
        (n for n in ctx.walk() if n.type == "while_statement"),
        key=lambda n: n.end_byte - n.start_byte,
    )
    pc = ctx.text(loop.named_children[0])
    leaves = [
        n
        for n in walk(loop)
        if n.type == "block" and n.named_children[0].type == "assignment_statement"
    ]
    if len(leaves) > 4096:
        raise ValueError

    def lookup(key):
        return choose(ctx, loop, pc, key)

    for block in leaves:
        if block.named_child_count < 10:
            continue
        steps = assignments(block)
        first, values = next(steps, ({}, {}))
        for value in first.values():
            if not isinstance(value, tuple) or value[0] != "get":
                continue
            _, array, counter = value
            if not isinstance(array, str) or not isinstance(counter, str):
                continue
            slots = []
            for changes, values in steps:
                for x in changes.values():
                    if reads(x, value) and x[2] not in slots:
                        slots.append(x[2])
            if (
                len(slots) != 5
                or sorted(slots) != [1, 2, 3, 4, 5]
                or values.get(counter) != ("+", counter, 1)
            ):
                continue
            names = {x[2]: k for k, x in values.items() if reads(x, value)}
            if len(names) != 5:
                continue
            roles = {names[i]: r for i, r in zip(slots, ("op", "A", "B", "C", "D"))}
            roles[pc] = "state"
            roles[counter] = "pc"
            selector = names[slots[0]]
            break
        else:
            continue
        break
    else:
        raise ValueError("missing fetch")
    for block in leaves:
        if block.named_child_count < 4:
            continue
        values = {}
        for _, values in assignments(block):
            pass
        code = values.get(array)
        if (
            not isinstance(code, tuple)
            or code[0] != "get"
            or not isinstance(code[1], tuple)
            or code[1][2] != 1
        ):
            continue
        params = code[1][1]
        bindings = {v[2]: k for k, v in values.items() if reads(v, params)}
        pools = [
            (k, v[2]) for k, v in values.items() if reads(v, code[1]) and k != array
        ]
        if len(pools) != 1 or not {3, 4} <= bindings.keys():
            continue
        name, pool = pools[0]
        roles.update({bindings[3]: "env", bindings[4]: "R", name: "K"})
        break
    else:
        raise ValueError("missing prototype")
    entries = {}
    for block in leaves:
        if block.named_child_count > 18:
            continue
        for changes, _ in assignments(block):
            edge = changes.get(pc)
            if not isinstance(edge, tuple) or edge[0] != "or":
                continue
            path = edge[1]
            if not isinstance(path, tuple) or path[0] != "and":
                continue
            cond = path[1]
            if (
                not isinstance(cond, tuple)
                or cond[:2] != ("==", selector)
                or type(cond[2]) != int
                or type(path[2]) != int
            ):
                continue
            if cond[2] in entries:
                raise ValueError("ambiguous opcode")
            entries[cond[2]] = lookup(path[2])
    return entries, lookup, roles, tuple(slots), code[2], pool


def choose(ctx, loop, pc, key):
    block = loop.named_children[1]
    while (
        block.named_child_count == 1 and block.named_children[0].type == "if_statement"
    ):
        test, yes, *rest = block.named_children[0].named_children
        if not rest or rest[-1].type != "else_statement":
            raise ValueError("incomplete state tree")
        for cond, branch in [(test, yes)] + [r.named_children for r in rest[:-1]]:
            x, op, y = cond.children

            def val(n):
                return (
                    key if n.type == "identifier" and ctx.text(n) == pc else numeric(n)
                )

            a, c = val(x), val(y)
            if op.type == "<" and a < c or op.type == ">" and a > c:
                block = branch
                break
        else:
            block = rest[-1].named_children[-1]
    return block
