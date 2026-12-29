"""Recover ordered decision trees with literal, single-entry state transitions."""
from math import inf
from core import Replacement
from .unflatten_cff import Structurer, _Node, _Bail, END


def recover(ctx, loop):
    if loop.parent.type != "block" or loop.parent.parent.type != "function_definition":
        return
    condition, body = loop.named_children
    if condition.type != "identifier" or len(body.named_children) != 1:
        return
    state = ctx.text(condition)
    function = loop.parent.parent
    args = ctx.first_child(function, "parameters")
    if not args or not args.named_children or ctx.text(args.named_children[0]) != state:
        return
    # Resolve the outer factory call, not arbitrary numeric literals in leaf code.
    expressions = function.parent
    if (
        expressions.type != "expression_list"
        or expressions.parent.type != "assignment_statement"
    ):
        return
    outer = expressions.parent.parent
    if outer.type != "block" or len(outer.named_children) != 2:
        return
    tail = outer.named_children[-1]
    if tail.type != "return_statement":
        return
    wrapper = outer.parent
    if (
        wrapper.type != "function_definition"
        or wrapper.parent.type != "parenthesized_expression"
        or wrapper.parent.parent.type != "function_call"
    ):
        return
    variables = expressions.parent.named_children[0].named_children
    definitions = expressions.named_children
    if len(variables) != len(definitions) or any(
        v.type != "identifier" for v in variables
    ):
        return
    names = list(map(ctx.text, variables))
    if len(set(names)) != len(names):
        return
    machine = names[definitions.index(function)]
    calls = [
        n
        for n in walk(tail)
        if n.type == "function_call"
        and n.named_children[0].type == "identifier"
        and ctx.text(n.named_children[0]) in names
    ]
    entries = [
        n
        for n in calls
        if n.named_children[-1].named_children
        and integer(ctx, n.named_children[-1].named_children[0]) is not None
    ]
    if len(entries) != 1:
        return
    call = entries[0]
    init = integer(ctx, call.named_children[-1].named_children[0])
    factory_name = ctx.text(call.named_children[0])
    factory = definitions[names.index(factory_name)]
    if factory.type != "function_definition":
        return
    params = ctx.first_child(factory, "parameters")
    if not params or not params.named_children:
        return
    # The entry argument must be forwarded unchanged to the unique dispatcher call.
    arg = ctx.text(params.named_children[0])

    def uses(root, name):
        return [n for n in walk(root) if n.type == "identifier" and ctx.text(n) == name]

    # The register declaration can shadow the outer machine binding.
    first = loop.parent.named_children[0]
    if first.type != "variable_declaration":
        return
    shadowed = bool(uses(first, machine))
    refs = [ref for definition in definitions
            if definition != function or not shadowed
            for ref in uses(definition, machine)]
    if (
        len(refs) != 1
        or uses(expressions, factory_name)
        or len(uses(factory, arg)) != 2
    ):
        return
    forward = refs[0].parent
    if (
        forward.type != "function_call"
        or forward.named_children[0] != refs[0]
        or not factory.start_byte <= forward.start_byte < factory.end_byte
    ):
        return
    if (
        not forward.named_children[-1].named_children
        or ctx.text(forward.named_children[-1].named_children[0]) != arg
    ):
        return
    leaves = []
    split(ctx, body, state, -inf, inf, leaves)
    if not 3 <= len(leaves) <= 128:
        return

    def destination(k):
        if k is None:
            return END
        if type(k) is not int:
            raise _Bail()
        for i, (low, high, _) in enumerate(leaves):
            if low <= k < high:
                return i
        raise _Bail()

    graph = {}
    for i, (_, _, block) in enumerate(leaves):
        target = transition(ctx, block, state)
        if type(target) is tuple:
            yes, no = target
            if no is None:
                raise _Bail()
            edge = ("br", state + " == " + str(yes), destination(yes), destination(no))
        else:
            edge = ("seq", destination(target))
        graph[i] = _Node([ctx.text(s) for s in block.named_children], edge)
    builder = Structurer(graph, destination(init))
    if len(builder.nodes) != len(graph) + 1:
        return
    text = builder.emit_all()
    if len(text) > 4 * len(ctx.text(loop)):
        return
    return Replacement(*ctx.span(loop), "do\n" + text + "\nend")


def walk(node):
    stack = [node]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(node.named_children)


def integer(ctx, node):
    if node.type == "number":
        value = float(ctx.text(node))
        if value.is_integer() and abs(value) < 2**53:
            return int(value)


def split(ctx, body, state, low, high, leaves):
    if len(leaves) >= 128 or low >= high:
        raise _Bail()
    statements = body.named_children
    if len(statements) != 1 or statements[0].type != "if_statement":
        leaves.append((low, high, body))
        return
    test, then, *alternatives = statements[0].named_children
    if not alternatives or alternatives[-1].type != "else_statement":
        raise _Bail()
    for pair in [(test, then)] + [b.named_children for b in alternatives[:-1]]:
        expr, branch = pair
        if expr.type != "binary_expression":
            raise _Bail()
        left, op, right = expr.children
        if ctx.text(op) == ">":
            left, right = right, left
        elif ctx.text(op) != "<":
            raise _Bail()
        if ctx.text(left) != state or right.type != "number":
            raise _Bail()
        bound = float(ctx.text(right))
        if not low < bound < high:
            raise _Bail()
        split(ctx, branch, state, low, bound, leaves)
        low = bound
    split(ctx, alternatives[-1].named_children[0], state, low, high, leaves)


def transition(ctx, block, state):
    unknown = object()
    values = {}

    def value(node):
        if node.type == "identifier":
            return values.get(ctx.text(node), unknown)
        if node.type == "nil":
            return None
        if node.type == "number":
            k = integer(ctx, node)
            return k if k is not None else unknown
        if node.type == "binary_expression":
            left, op, right = node.children
            if ctx.text(op) == "and":
                k = value(right)
                if type(k) is int:
                    return (k, None)
            if ctx.text(op) == "or":
                cond, k = value(left), value(right)
                if type(cond) is tuple and cond[1] is None and type(k) is int:
                    return (cond[0], k)
        return unknown

    for stmt in block.named_children:
        if stmt.type == "function_call":
            continue
        if stmt.type != "assignment_statement":
            raise _Bail()
        names, exprs = stmt.named_children
        # Evaluate every RHS before updating any register.
        rhs = [value(n) for n in exprs.named_children]
        for i, name in enumerate(names.named_children):
            if name.type == "identifier":
                values[ctx.text(name)] = rhs[i] if i < len(rhs) else unknown
    return values.get(state, unknown)
