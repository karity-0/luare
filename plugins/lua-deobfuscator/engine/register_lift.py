"""Lift a structured subset of the Prometheus register machine to Lua."""
import math
import re

from lua_eval import lua_string_literal


_BINARY = dict(ADD="+", SUB="-", MUL="*", DIV="/", MOD="%", POW="^",
               CONCAT="..", LT="<", LE="<=", GT=">", GE=">=", EQ="==", NE="~=")
_UNARY = dict(NOT="not ", UNM="-", LEN="#")
_RESERVED = set("and break do else elseif end false for function goto if in local nil "
                "not or repeat return then true until while _ENV".split())


def _check(condition):
    if not condition:
        raise ValueError


def _literal(value):
    if isinstance(value, str):
        return lua_string_literal(value.encode("utf-8"))
    if isinstance(value, bool):
        return str(value).lower()
    _check(type(value) in (float, int) and math.isfinite(value))
    return str(value)


def lift(instructions, constants) -> str | None:
    """Return a complete chunk or decline on unsupported control flow or operands."""
    try:
        return _Program(instructions, constants).render()
    except (ValueError, TypeError, KeyError, IndexError, OverflowError):
        return None


class _Program:
    def __init__(self, instructions, constants, unresolved=()):
        self.unresolved = set(unresolved)
        self.code = [None, *instructions]  # jump destinations use one-based PCs
        self.constants = constants
        self.names = set()
        self.lines = []
        self.prefix = "v"
        while any(isinstance(k, str) and k.startswith(self.prefix) for k in constants.values()):
            self.prefix += "_"

    def name(self, reg):
        _check(type(reg) is int and 0 < reg <= 2**31)
        return f"{self.prefix}{reg}"

    def global_name(self, key):
        if self.unresolved:
            if key in self.unresolved:
                return f"env[pool[{key}]]"
            _check(isinstance(self.constants[key], str))
            return f"env[{_literal(self.constants[key])}]"
        name = self.constants[key]
        _check(isinstance(name, str) and re.fullmatch(r"[a-zA-Z_]\w*", name, re.ASCII))
        _check(name not in _RESERVED)
        return name

    def render(self):
        self.block(1, len(self.code), set(), set(), 0)
        _check(len(self.names) <= 120)
        if self.names:
            self.lines.insert(0, "local " + ", ".join(map(self.name, sorted(self.names))))
        return "\n".join(self.lines) + "\n"

    def block(self, pc, end, live, protected, depth):
        _check(depth <= 24)
        indent = "    " * depth
        # Pending assignments can be consumed in reverse order when a temporary
        # dies immediately after its single use. Never move across a statement.
        pending = []

        def flush():
            for reg, expr in pending:
                self.names.add(reg)
                self.lines.append(f"{indent}{self.name(reg)} = {expr}")
            pending.clear()

        def emit(line):
            flush()
            self.lines.append(indent + line)

        def read(*regs):
            _check(all(r in live for r in regs))
            result = list(map(self.name, regs))
            dead = set()
            if self.code[pc][0].startswith(("RETURN","TAILCALL")) or self.code[pc][0] in ("JMPIF", "JMPIFNOT"):
                dead.add(regs[0])
            else:
                for i in range(pc + 1, min(end, pc + 9)):
                    op, *args = self.code[i]
                    if op == "CLEARLIST":
                        dead.update(args[0])
                    elif op == "LOADNIL":
                        dead.add(args[0])
                    else:
                        break
            for i in reversed(range(len(regs))):
                r = regs[i]
                if pending and pending[-1][0] == r and r in dead and regs.count(r) == 1:
                    result[i] = pending.pop()[1]
                elif pending:
                    # Earlier writes may change a register referenced by this expression.
                    break
            return result

        def check_write(r):
            self.name(r)
            _check(r not in protected)

        def assign(r, expr):
            check_write(r)
            live.add(r)
            pending.append((r, expr))

        while pc < end:
            op, *args = self.code[pc]
            _check(isinstance(op, str))
            if op == "LOADK":
                a, b = args
                assign(a, f"pool[{b}]" if b in self.unresolved else _literal(self.constants[b]))
            elif op == "NEWTABLE":
                a, = args
                assign(a, "{}")
            elif op in ("GETTABLE","SETTABLE"):
                flush()
                if op == "GETTABLE":
                    a,b,c = args
                    obj,key = read(b,c)
                    assign(a, f"{obj}[{key}]")
                else:
                    obj,key,val = read(*args)
                    emit(f"{obj}[{key}] = {val}")
            elif op == "GETGLOBAL":
                a, b = args
                assign(a, self.global_name(b))
            elif op == "SETGLOBAL":
                a, b = args
                emit(f"{self.global_name(a)} = {read(b)[0]}")
            elif op == "MOVE":
                a, b = args
                assign(a, read(b)[0])
            elif op in _BINARY:
                a, b, c = args
                x, y = read(b, c)
                assign(a, f"({x} {_BINARY[op]} {y})")
            elif op in _UNARY:
                a, b = args
                assign(a, f"({_UNARY[op]}({read(b)[0]}))")
            elif op in ("LOADNIL", "CLEARLIST"):
                a, = args
                for reg in ([a] if op == "LOADNIL" else a):
                    check_write(reg)
                    live.discard(reg)
            elif op in ("CALL0", "CALL1", "CALL2", "CALL3"):
                a, b, registers, d = args
                _check(d in (0,1) and len(registers) == int(op[-1]))
                fn, *values = read(b, *registers)
                _check(re.fullmatch(r"[a-zA-Z_]\w*", fn, re.ASCII) or
                       (self.unresolved and fn.startswith("env[")))
                call = f"{fn}({', '.join(values)})"
                if d == 1:
                    # Assign first so Lua collapses multiple return values.
                    assign(a, call)
                    flush()
                else:
                    emit(call)
            elif op == "FORPREP":
                start, limit, step = args
                test, flag, *controls = self.code[pc + 1]
                jump, cond, exit_pc = self.code[pc + 2]
                _check(test == "FORTEST" and controls == args and len(set([flag, *args])) == 4)
                _check(jump == "JMPIFNOT" and cond == flag and pc + 5 <= exit_pc <= end)
                _check(self.code[exit_pc - 2] == ("ADD", start, start, step))
                _check(self.code[exit_pc - 1] == ("JMP", pc + 1))
                for reg in [flag, *args]:
                    check_write(reg)
                first, last, stride = read(*args)
                emit(f"for {first} = {first}, {last}, {stride} do")
                live.discard(flag)
                body = self.block(pc + 3, exit_pc - 2, live.copy(), protected | {flag, *args}, depth + 1)
                # All inputs must also be initialized on the next iteration.
                _check(live <= body)
                live.difference_update(args)
                emit("end")
                pc = exit_pc
                continue
            elif op in ("JMPIFNOT", "JMPIF"):
                reg, target = args
                check_write(reg)
                _check(pc < target <= end)
                expr, = read(reg)
                live.remove(reg)
                if op == "JMPIF":
                    expr = f"not ({expr})"
                emit(f"if {expr} then")
                has_else = self.code[target - 1][0] == "JMP"
                join = target
                if has_else:
                    _, join = self.code[target - 1]
                    _check(target <= join <= end)
                yes = self.block(pc + 1, target - has_else, live.copy(), protected, depth + 1)
                if has_else:
                    emit("else")
                    live = self.block(target, join, live, protected, depth + 1)
                live.intersection_update(yes)
                emit("end")
                pc = join
                continue
            elif op in ("RETURN0", "RETURN1", "RETURN2", "RETURN3",
                        "TAILCALL0", "TAILCALL1", "TAILCALL2", "TAILCALL3"):
                _check(depth == 0)
                if op.startswith("TAILCALL"):
                    fn, registers = args
                    _check(len(registers) == int(op[-1]))
                    name, *values = read(fn,*registers)
                    _check(re.fullmatch(r"[a-zA-Z_]\w*", name, re.ASCII))
                    emit(f"return {name}({', '.join(values)})")
                else:
                    _check(len(args) == int(op[-1]))
                    emit("return " + ", ".join(read(*args)) if args else "return")
                # The compiler appends scope cleanup and an implicit return.
                for inst in self.code[pc + 1:end]:
                    _check(inst[0] in ("LOADNIL", "CLEARLIST", "RETURN0"))
                return live
            else:
                raise ValueError
            pc += 1
        flush()
        _check(depth > 0)
        return live


def template(program):
    """Expose a partial function with explicit inputs, never a runnable candidate."""
    try:
        body = _Program(program["instructions"], program["constants"], program["unresolved"]).render()
    except (ValueError, TypeError, KeyError, IndexError, OverflowError):
        return
    lines = ["return function(env, pool)"]
    lines.extend("    " + line for line in body.splitlines())
    return "\n".join([*lines, "end", ""])
