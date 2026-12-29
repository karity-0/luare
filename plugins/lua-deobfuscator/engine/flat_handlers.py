"""Recognize register effects in flattened Lua handler blocks, without executing calls."""

_BINARY = {
    "+": "ADD",
    "-": "SUB",
    "*": "MUL",
    "/": "DIV",
    "%": "MOD",
    "^": "POW",
    "..": "CONCAT",
    "<": "LT",
    "<=": "LE",
    ">": "GT",
    ">=": "GE",
    "==": "EQ",
    "~=": "NE",
}
_UNARY = {"not": "NOT", "-": "UNM", "#": "LEN"}


def _expr(node, values, calls, depth=0):
    if depth > 30:
        raise ValueError

    def read(child):
        return _expr(child, values, calls, depth + 1)

    parts = node.named_children
    if node.type == "identifier":
        name = node.text.decode()
        return values.get(name, ("local", name))
    if node.type == "number" and len(node.text) < 16 and node.text.isdigit():
        return int(node.text)
    if node.type in ("nil", "true", "false"):
        return node.type
    if node.type == "parenthesized_expression":
        return read(parts[0])
    if node.type == "bracket_index_expression":
        return ("index", read(parts[0]), read(parts[1]))
    if node.type == "binary_expression":
        return (node.children[1].text.decode(), read(parts[0]), read(parts[1]))
    if node.type == "unary_expression":
        return (node.children[0].text.decode(), read(parts[0]))
    if node.type == "function_call":
        call = ("call", read(parts[0]), *(read(n) for n in parts[1].named_children))
        calls.append(call)
        return call
    raise ValueError


def _scan(block, roles, previous=None):
    values = dict(previous if previous is not None else roles)
    writes, calls = [], []
    state = None
    if block is None or block.has_error or block.named_child_count > 100:
        raise ValueError
    for stmt in block.named_children:
        if stmt.type in ("comment", "empty_statement"):
            continue
        if stmt.type == "function_call":
            _expr(stmt, values, calls)
            continue
        if stmt.type != "assignment_statement":
            raise ValueError
        lhs, rhs = stmt.named_children
        # Lua captures every RHS and indexed destination before any write.
        exprs = [_expr(n, values, calls) for n in rhs.named_children]
        targets = [
            n.text.decode() if n.type == "identifier" else _expr(n, values, calls)
            for n in lhs.named_children
        ]
        for dest, value in zip(targets, exprs, strict=True):
            if isinstance(dest, tuple):
                writes.append((dest, value))
                continue
            if roles.get(dest) == "state":
                state = value
            elif roles.get(dest) == "pc":
                writes.append(("pc", value))
            values[dest] = value
    return values, writes, calls, state


def _field(value):
    return isinstance(value, str) and value in ("A", "B", "C", "D")


def _effect(dest, value):
    match dest, value:
        case "pc", a if _field(a):
            return "JMP", a
        case ("index", "env", ("index", "K", a)), ("index", "R", b) if _field(
            a
        ) and _field(b):
            return "SETGLOBAL", a + b
        case ("index", "R", a), _ if _field(a):
            match value:
                case "nil":
                    return "LOADNIL", a
                case ("index", "R" | "K" as source, b) if _field(b):
                    return ("MOVE" if source == "R" else "LOADK"), a + b
                case ("index", "env", ("index", "K", b)) if _field(b):
                    return "GETGLOBAL", a + b
                case (
                    op,
                    ("index", "R", b),
                    ("index", "R", c),
                ) if op in _BINARY and _field(b) and _field(c):
                    return _BINARY[op], a + b + c
                case (op, ("index", "R", b)) if op in _UNARY and _field(b):
                    return _UNARY[op], a + b


def _branch(state):
    match state:
        case ("or", ("and", test, int(yes)), int(no)):
            return test, yes, no
    raise ValueError


def _clearlist(lookup, roles, head, calls):
    if not any(("#", "A") in call for call in calls):
        return
    _, writes, invokes, condition = _scan(lookup(head), roles)
    if writes or invokes:
        return
    _, body, _ = _branch(condition)
    _, writes, invokes, back = _scan(lookup(body), roles)
    if back == head and not invokes:
        match writes:
            case [(("index", "R", ("index", "A", _)), "nil")]:
                return "CLEARLIST", "A"


def _forprep(lookup, roles, values, calls, state):
    # Each successful conversion writes back to the source register.
    for field in "ABC":
        test, _, success = _branch(state)
        reg = ("index", "R", field)
        if len(calls) != 1 or calls[0][-1] != reg or test != ("==", calls[0], "nil"):
            return
        current = calls[0]
        values, writes, calls, state = _scan(lookup(success), roles, values)
        if writes != [(reg, current)]:
            return
    if not calls and isinstance(state, int):
        return "FORPREP", "ABC"


def _fortest(lookup, roles, yes, no):
    _, writes, calls, join = _scan(lookup(yes), roles)
    if calls or len(writes) != 1 or writes[0][0] != ("index", "R", "A"):
        return
    # The unordered (NaN) branch must always store false.
    match writes[0][1]:
        case "false":
            pass
        case (op, int(left), int(right)) if op in _BINARY:
            if {
                "<": left < right,
                ">": left > right,
                ">=": left >= right,
                "<=": left <= right,
                "==": left == right,
                "~=": left != right,
            }.get(op, True):
                return
        case _:
            return
    _, writes, calls, state = _scan(lookup(no), roles)
    test, positive, negative = _branch(state)
    if writes or calls or test != (">", ("index", "R", "D"), 0):
        return
    for target, operation in ((positive, "LE"), (negative, "GE")):
        _, writes, calls, end = _scan(lookup(target), roles)
        if (
            calls
            or end != join
            or len(writes) != 1
            or _effect(*writes[0]) != (operation, "ABC")
        ):
            return
    return "FORTEST", "ABCD"


def _call(lookup, roles, values, target):
    # Follow the ordinary function path through both result-count checks.
    for expected in (None, ("-", 1), 1):
        values, writes, calls, state = _scan(lookup(target), roles, values)
        test, yes, target = _branch(state)
        if writes or calls or (expected is not None and test != ("==", "D", expected)):
            return
    _, writes, calls, end = _scan(lookup(target), roles, values)
    if writes or len(calls) != 1:
        return
    call = calls[0]
    if len(call) < 4 or call[2] != ("index", "R", "B"):
        return
    args = call[4:]
    if len(args) > 3 or any(
        arg != ("index", "R", ("index", "C", i)) for i, arg in enumerate(args, 1)
    ):
        return
    _, writes, calls, join = _scan(lookup(yes), roles, values)
    if join == end and calls == [call] and writes == [(("index", "R", "A"), call)]:
        return f"CALL{len(args)}", "ABCD"


def _classify(block, lookup, roles):
    values, writes, calls, state = _scan(block, roles)
    if (
        state == "nil"
        and not writes
        and len(calls) == 1
        and calls[0] in values.values()
    ):
        match calls:
            case [("call", _)]:
                return "RETURN0", ""
            case [("call", _, ("index", "R", a))] if _field(a):
                return "RETURN1", a
    if isinstance(state, int) and len(writes) == 1 and not calls:
        return _effect(*writes[0])
    if isinstance(state, int) and calls and not writes:
        return _clearlist(lookup, roles, state, calls)
    test, yes, no = _branch(state)
    if not writes:
        if calls:
            return _forprep(lookup, roles, values, calls, state)
        if test == ("~=", ("index", "R", "D"), ("index", "R", "D")):
            return _fortest(lookup, roles, yes, no)
        if ("index", "R", "B") in values.values():
            return _call(lookup, roles, values, no)
    if writes == [(("index", "R", "A"), "nil")] and not calls:
        _, branch, invokes, _ = _scan(lookup(yes), roles, values)
        if branch == [("pc", "B")] and not invokes:
            if test == ("not", ("index", "R", "A")):
                return "JMPIFNOT", "AB"
            if test == ("index", "R", "A"):
                return "JMPIF", "AB"


def classify(block, lookup, roles):
    """Return (operation, logical operands), declining unknown effects."""
    try:
        return _classify(block, lookup, roles)
    except (ValueError, KeyError, IndexError, TypeError):
        return None
