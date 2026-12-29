"""Read a literal register program without evaluating its Lua loader."""
from dataclasses import dataclass

from lua_eval import eval_const, decode_lua_string
from ts_utils import TSContext


@dataclass(frozen=True)
class Reference:
    table: int


def index(n):
    if type(n) not in (int, float) or int(n) != n or not 1 <= n < 2**53:
        raise ValueError("invalid table index")
    return int(n)


def items(node):
    if node.type != "table_constructor":
        raise ValueError("expected literal array")
    for field in node.named_children:
        if field.type != "field" or field.named_child_count != 1:
            raise ValueError("expected positional entry")
        yield field.named_children[0]


def scalar(ctx, node):
    if node.type in ("true", "false"):
        return node.type == "true"
    if node.type == "string":
        value = decode_lua_string(ctx, node)
    else:
        value = eval_const(ctx, node)
    if value is None:
        raise ValueError("dynamic field")
    return value


UNRESOLVED = object()


def read_tables(ctx, shards, count, root=None):
    # Allocate only tables actually present in the AST. References are shallow,
    # including malformed cycles, and never recursively expanded.
    if count > 65536 or (root is not None and root > count):
        raise ValueError("invalid graph size")
    tables = {}
    for shard in items(shards):
        for record in items(shard):
            table, key, value, *flags = list(items(record))
            number = index(scalar(ctx, table))
            key = index(scalar(ctx, key))
            row = tables.setdefault(number, {})
            if number > count or key in row:
                raise ValueError("invalid record")
            if root is None and value.type == "bracket_index_expression" and not flags:
                v = UNRESOLVED
            else:
                v = scalar(ctx, value)
            if flags:
                if len(flags) != 1 or scalar(ctx, flags[0]) != 1 or index(v) > count:
                    raise ValueError("invalid reference")
                v = Reference(index(v))
            row[key] = v
    if root is None:
        return tables
    if set(tables[root]) != {1}:
        raise ValueError("invalid root")
    return tables, tables[root][1]


def dense(table):
    return [table[i] for i in range(1, len(table) + 1)]


def unpack(tables, top, layout, handlers):
    def follow(ref):
        if not isinstance(ref, Reference):
            raise ValueError("expected reference")
        return tables.get(ref.table, {})

    fields, code_key, pool_key = layout
    proto = follow(top)
    constants = follow(proto[pool_key])
    if any(isinstance(v, Reference) for v in constants.values()):
        raise ValueError("nonliteral constants")
    code = dense(follow(proto[code_key]))
    if not code or len(code) > 4096:
        raise ValueError("invalid program length")
    instructions = []
    for ref in code:
        row = follow(ref)
        opcode = index(row[fields[0]])
        name, positions = handlers[opcode]
        if set(row) != {fields[0], *positions}:
            raise ValueError("unmatched instruction operands")
        args = []
        for slot in positions:
            value = row[slot]
            if isinstance(value, Reference):
                value = dense(follow(value))
                if len(value) > 256 or any(type(v) != int for v in value):
                    raise ValueError("invalid register list")
            elif type(value) != int:
                raise ValueError("invalid operand")
            args.append(value)
        instructions.append((name, *args))
    return instructions, constants


def literal_graph(ctx):
    # Only accept the standalone loader. Discarding sibling statements could
    # silently lose effects even if the inner dispatcher is well formed.
    loader, ret = ctx.root.named_children
    if loader.type != "function_declaration" or ret.type != "return_statement":
        raise ValueError("unknown wrapper")
    (exprs,) = ret.named_children
    (outer,) = exprs.named_children
    if outer.type != "function_call":
        raise ValueError("missing wrapper call")
    wrapper, arguments = outer.named_children
    while wrapper.type == "parenthesized_expression":
        (wrapper,) = wrapper.named_children
    if wrapper.type != "function_definition":
        raise ValueError("missing interpreter")
    call, rest = arguments.named_children
    if call.type != "function_call" or rest.type != "vararg_expression":
        raise ValueError("unknown invocation")
    name, arguments = call.named_children
    if ctx.text(name) != ctx.text(loader.named_children[0]):
        raise ValueError("unknown builder")
    shards, count, root = arguments.named_children
    return read_tables(ctx, shards, index(scalar(ctx, count)), index(scalar(ctx, root)))


def recover(source):
    from register_opcodes import decode_handlers, layout
    from register_lift import lift

    try:
        ctx = TSContext(source)
        if ctx.root.has_error:
            return
        tables, top = literal_graph(ctx)
        fields = layout(source)
        if not fields:
            return
        instructions, pool = unpack(tables, top, fields, decode_handlers(source))
        result = lift(instructions, pool)
        if result and not TSContext(result).root.has_error:
            return result
    except (
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        RecursionError,
        ArithmeticError,
    ):
        return


def embedded_graph(ctx):
    # Only inspect literal arrays. The enclosing setup code remains untrusted.
    found = None
    for node in ctx.walk():
        if node.type != "table_constructor" or not 3 <= node.named_child_count <= 5:
            continue
        field = node.named_children[0]
        if (
            not field.named_child_count
            or field.named_children[0].type != "table_constructor"
        ):
            continue
        group = field.named_children[0]
        if not group.named_child_count or not group.named_children[0].named_child_count:
            continue
        if group.named_children[0].named_children[0].type != "table_constructor":
            continue
        if found is not None:
            raise ValueError("ambiguous graph")
        found = node
    if found is None:
        raise ValueError("no shards")
    return read_tables(ctx, found, 65536)


def inspect_embedded(source):
    from register_opcodes import decode_handlers, layout
    from vm_frontend_prometheus import dispatcher

    if "while" not in source or len(source) > 2_000_000:
        return
    try:
        from flat_program import normalize, inspect_runtime

        folded = normalize(source)
        ctx = TSContext(folded)
        tables = embedded_graph(ctx)
        fields = layout(folded)
        if fields:
            metadata = dispatcher(folded)
            handlers = decode_handlers(folded)
        else:
            from flat_handlers import classify

            entries, lookup, roles, positions, code, pool = inspect_runtime(ctx)
            if not 4 <= len(entries) <= 256:
                return
            fields = positions, code, pool
            handlers = {}
            for key, block in entries.items():
                match = classify(block, lookup, roles)
                if match:
                    op, args = match
                    handlers[key] = op, tuple(
                        positions[1 + "ABCD".index(a)] for a in args
                    )
            metadata = dict(flattened=True, opcodes=sorted(entries), fields=positions)
        _, code, pool = fields
        (top,) = [Reference(k) for k, t in tables.items() if code in t and pool in t]
        instructions, constants = unpack(tables, top, fields, handlers)
        unknown = sorted(k for k, v in constants.items() if v is UNRESOLVED)
        return dict(
            dispatcher=metadata,
            instructions=instructions,
            constants={k: v for k, v in constants.items() if v is not UNRESOLVED},
            unresolved=unknown,
        )
    except (
        ValueError,
        TypeError,
        IndexError,
        KeyError,
        RecursionError,
        ArithmeticError,
    ):
        return


def with_symbols(source, program, symbols):
    """Use explicitly supplied constants only for their exact source."""
    import hashlib
    from register_lift import lift

    if (
        not isinstance(symbols, dict)
        or symbols.get("sha256") != hashlib.sha256(source.encode()).hexdigest()
    ):
        return
    values = symbols.get("strings")
    slots = program["unresolved"]
    if (
        not slots
        or not isinstance(values, dict)
        or set(values) != {str(k) for k in slots}
    ):
        return
    if any(not isinstance(v, str) or len(v) > 16384 for v in values.values()):
        return
    pool = {**program["constants"], **{key: values[str(key)] for key in slots}}
    candidate = lift(program["instructions"], pool)
    if candidate and not TSContext(candidate).root.has_error:
        return candidate
