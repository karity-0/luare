"""Identify register VM handlers from the Lua syntax tree without running Lua."""
from __future__ import annotations

from ts_utils import parse
from vm_frontend_prometheus import dispatcher


def _fields(nodes, table):
    result = []
    for node in nodes:
        if node.type != "bracket_index_expression" or node.named_child_count != 2:
            return ()
        base, key = node.named_children
        if (
            base.text != table
            or key.type != "number"
            or not key.text.isdigit()
            or len(key.text) > 16
        ):
            return ()
        result.append(int(key.text))
    return tuple(result)


def _runtime(source):
    info = dispatcher(source)
    if not info or "opcode" not in info:
        return
    ctx = parse(source)
    loop = next(
        n
        for n in ctx.walk()
        if n.start_byte == info["offset"] and n.type == "while_statement"
    )
    params = loop.parent.parent.child_by_field_name("parameters").named_children
    if len(params) != 5:
        return
    statements = loop.child_by_field_name("body").named_children
    if len(statements) < 5 or statements[4].type != "if_statement":
        return
    fetch, _, _, operands, branch = statements[:5]
    if operands.type != "assignment_statement" or operands.named_child_count != 2:
        return
    lhs, rhs = operands.named_children
    row = fetch.named_children[0].named_children[0].text
    indices = _fields(rhs.named_children, row)
    if len(lhs.named_children) != 4 or sorted(indices) != [2, 3, 4, 5]:
        return
    # Parameters are prototype, captured cells, environment, registers, varargs.
    names = {n.text: role for n, role in zip(params, "PUERV")}
    names.update((n.text, role) for n, role in zip(lhs.named_children, "ABCD"))
    names[info["pc"].encode()] = "pc"
    for stmt in loop.parent.named_children:
        if stmt == loop:
            break
        if stmt.type != "variable_declaration":
            continue
        assignment = stmt.named_children[0]
        if assignment.type != "assignment_statement":
            continue
        variables, values = assignment.named_children
        pair = variables.named_children
        if len(pair) != 2 or pair[0].text != info["code"].encode():
            continue
        keys = _fields(values.named_children, params[0].text)
        if len(keys) == 2 and keys[0] != keys[1]:
            names[pair[1].text] = "K"
            return ((1, *indices), *keys), branch, names, info["opcode"].encode()


def layout(source: str) -> tuple[tuple[int, ...], int, int] | None:
    """Return one-based (opcode, A, B, C, D) fields and code/constant keys."""
    runtime = _runtime(source)
    return runtime[0] if runtime else None


# Canonicalize tokens only inside a selector leaf. Scratch locals and library
# aliases vary with the seed, while the operand and parameter roles are fixed.
def _shape(block, names):
    tokens = []
    stack = [(block, names)]
    while stack:
        node, scope = stack.pop()
        if node.type in ("comment", ";"):
            continue
        if node.type == "identifier":
            tokens.append(scope.get(node.text, "_"))
        elif node.type == "for_statement":
            clause = node.child_by_field_name("clause")
            if clause.type == "for_numeric_clause":
                scope = {**scope, clause.child_by_field_name("name").text: "_"}
            stack.extend((child, scope) for child in reversed(node.children))
        elif node.type == "string":
            tokens.append("str")
        elif node.type == "number" and node.text not in (b"0", b"1", b"2", b"3"):
            tokens.append("N")
        elif node.child_count:
            stack.extend((child, scope) for child in reversed(node.children))
        else:
            tokens.append(node.text.decode())
    return "".join(tokens)


_SIMPLE = {
    "R[A]=nil": ("LOADNIL", 1),
    "R[A]={}": ("NEWTABLE", 1),
    "R[A]=V": ("VARARG", 1),
    "pc=A": ("JMP", 1),
    "R[A]=K[B]": ("LOADK", 2),
    "R[A]=E[K[B]]": ("GETGLOBAL", 2),
    "E[K[A]]=R[B]": ("SETGLOBAL", 2),
    "R[A]=U[B][1]": ("GETUPVAL", 2),
    "U[A][1]=R[B]": ("SETUPVAL", 2),
    "R[A]=R[B][1]": ("GETCELL", 2),
    "R[A][1]=R[B]": ("SETCELL", 2),
    "_=R[B]R[A]={_}": ("NEWCELL", 2),
    "R[A]=R[B]": ("MOVE", 2),
    "R[A]=#R[B]": ("LEN", 2),
    "R[A]=-R[B]": ("UNM", 2),
    "R[A]=notR[B]": ("NOT", 2),
    "_=R[A]R[A]=nilif_thenpc=Bend": ("JMPIF", 2),
    "_=R[A]R[A]=nilifnot_thenpc=Bend": ("JMPIFNOT", 2),
    "R[A]=R[B][C]": ("GETINDEX", 3),
    "R[A]=R[B][R[C]]": ("GETTABLE", 3),
    "R[A][R[B]]=R[C]": ("SETTABLE", 3),
    "return": ("RETURN0", 0),
    "returnR[A]": ("RETURN1", 1),
    "returnR[A],R[B]": ("RETURN2", 2),
    "returnR[A],R[B],R[C]": ("RETURN3", 3),
    "for_=1,#A,1doR[A[_]]=nilend": ("CLEARLIST", 1),
    "ifR[D]~=R[D]thenR[A]=falseelseifR[D]>0thenR[A]=R[B]<=R[C]elseR[A]=R[B]>=R[C]end": (
        "FORTEST",
        4,
    ),
}
for _symbol, _name in {
    "+": "ADD",
    "-": "SUB",
    "*": "MUL",
    "/": "DIV",
    "%": "MOD",
    "^": "POW",
    "<": "LT",
    "<=": "LE",
    "==": "EQ",
    "~=": "NE",
    ">": "GT",
    ">=": "GE",
    "..": "CONCAT",
}.items():
    _SIMPLE[f"R[A]=R[B]{_symbol}R[C]"] = (_name, 3)


def _identify(shape):
    if shape in _SIMPLE:
        return _SIMPLE[shape]
    if shape.startswith("_=P[N][B]_={}for") and shape.endswith("R[A]=_(_,_,E)"):
        return "CLOSURE", 2
    if (
        shape.startswith("_={[")
        and "in_(B)do" in shape
        and "ifC~=0then_=R[C]" in shape
        and shape.endswith("R[A]=_")
    ):
        return "PACK", 3
    if any(shape == "".join(
        f"_=_(R[{arg}])if_==nilthen_({message},0)endR[{arg}]=_" for arg in "ABC"
    ) for message in ("str", "_")):
        return "FORPREP", 3
    # Packed arrays carry a randomized length key.
    for key in ("N", "-N"):
        if shape == f"_=R[A]return_(_,1,_[{key}])":
            return "RETURNPACK", 1
        if shape == f"_=R[C]for_=1,_[{key}],1doR[A][(B+_)-1]=_[_]end":
            return "SETLIST", 3
    for tail in (False, True):
        fn, args = ("A", "B") if tail else ("B", "C")
        for count in range(4):
            params = ",".join(f"R[{args}[{i+1}]]" for i in range(count))
            if (
                tail
                and shape.startswith("_=R[A]if")
                and shape.endswith(f"return_({params})")
            ):
                return f"TAILCALL{count}", 2
            if (
                not tail
                and shape.startswith("_=R[B]if")
                and shape.endswith(f"elseifD==1thenR[A]=_({params})else_({params})end")
            ):
                return f"CALL{count}", 4
        if shape.startswith(f"_,_=R[{fn}],R[{args}]if") and "_(_(_,1,_[" in shape:
            if tail and "return_(_(_,1,_[" in shape:
                return "TAILCALLPACK", 2
            if not tail and "elseifD==1thenR[A]=_(_(_,1,_[" in shape:
                return "CALLPACK", 4


def decode_handlers(source: str) -> dict[int, tuple[str, tuple[int, ...]]]:
    """Map selector values to canonical operation and one-based operand fields."""
    runtime = _runtime(source)
    if not runtime:
        return {}
    (fields, _, _), branch, names, selector = runtime
    result = {}
    stack = [branch]
    while stack:
        node = stack.pop()
        if node.type in ("block", "else_statement"):
            stack.extend(node.named_children)
            continue
        if node.type not in ("if_statement", "elseif_statement"):
            continue
        test = node.child_by_field_name("condition")
        if test.type != "binary_expression" or test.child_count != 3:
            continue
        left, op, right = test.children
        if left.text != selector or not right.text.isdigit() or len(right.text) > 9:
            continue
        if op.text == b"<=":
            stack.extend(node.named_children[1:])
        elif op.text == b"==":
            code = int(right.text)
            if code in result:
                return {}
            match = _identify(_shape(node.child_by_field_name("consequence"), names))
            if match:
                name, arity = match
                result[code] = name, fields[1 : arity + 1]
    return result
