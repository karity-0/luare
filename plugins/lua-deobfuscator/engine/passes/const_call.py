"""Fold supported pure library calls with constant arguments."""
from __future__ import annotations

import math as _m

from aliases import build_bindings, resolve_path
from core import Pass, Replacement
from lua_eval import NIL, NOTCONST, eval_value, format_number, lua_string_literal

SKIP = object()        # 이 호출은 접지 않음


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _u32(x):
    return int(x) & 0xFFFFFFFF


# --- 순수 함수 구현 (인자: 상수 값 리스트) -------------------------
def _f_type(a):
    if len(a) != 1:
        return SKIP
    v = a[0]
    if v is NIL:
        return "nil"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    return SKIP


def _f_tostring(a):
    if len(a) != 1:
        return SKIP
    v = a[0]
    if v is NIL:
        return "nil"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return v
    return SKIP                          # float 은 Lua 표기 차이로 보류


def _f_tonumber(a):
    if len(a) == 1 and isinstance(a[0], (int, float)) and not isinstance(a[0], bool):
        return a[0]
    if len(a) == 2 and isinstance(a[0], str) and isinstance(a[1], int):
        try:
            return int(a[0], a[1])
        except ValueError:
            return NIL
    if len(a) == 1 and isinstance(a[0], str):
        try:
            return int(a[0])
        except ValueError:
            try:
                return float(a[0])
            except ValueError:
                return NIL
    return SKIP


def _f_strlen(a):
    return len(a[0].encode("utf-8")) if len(a) == 1 and isinstance(a[0], str) else SKIP


def _unary_num(fn):
    def g(a):
        return fn(a[0]) if len(a) == 1 and _num(a[0]) else SKIP
    return g


def _vararg_num(fn):
    def g(a):
        if a and all(_num(x) for x in a):
            return fn(a)
        return SKIP
    return g


def _bit(fn):
    def g(a):
        if a and all(isinstance(x, int) for x in a):
            return _u32(fn([_u32(x) for x in a]))
        return SKIP
    return g


from functools import reduce as _reduce

_FUNCS = {
    ("type",): _f_type,
    ("tostring",): _f_tostring,
    ("tonumber",): _f_tonumber,
    ("string", "len"): _f_strlen,
    ("math", "abs"): _unary_num(abs),
    ("math", "floor"): _unary_num(lambda x: _m.floor(x)),
    ("math", "ceil"): _unary_num(lambda x: _m.ceil(x)),
    ("math", "sqrt"): _unary_num(lambda x: _m.sqrt(x)),
    ("math", "max"): _vararg_num(max),
    ("math", "min"): _vararg_num(min),
    ("bit32", "bxor"): _bit(lambda xs: _reduce(lambda p, q: p ^ q, xs, 0)),
    ("bit32", "band"): _bit(lambda xs: _reduce(lambda p, q: p & q, xs, 0xFFFFFFFF)),
    ("bit32", "bor"): _bit(lambda xs: _reduce(lambda p, q: p | q, xs, 0)),
    ("bit32", "bnot"): _bit(lambda xs: ~xs[0]),
    ("bit32", "lshift"): _bit(lambda xs: xs[0] << (xs[1] & 31)),
    ("bit32", "rshift"): _bit(lambda xs: (xs[0] & 0xFFFFFFFF) >> (xs[1] & 31)),
}


def _to_literal(v):
    if v is NIL:
        return "nil"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return format_number(v)
    if isinstance(v, str):
        return lua_string_literal(list(v.encode("utf-8")))
    return None


class ConstCallFoldPass(Pass):
    name = "const-call"

    def run(self, ctx) -> list[Replacement]:
        binding, decl_count = build_bindings(ctx)
        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type != "function_call":
                continue
            named = ctx.named_children(node)          # [fn, arguments]
            if len(named) < 2 or named[-1].type != "arguments":
                continue
            path = resolve_path(ctx, named[0], binding, decl_count)
            fn = _FUNCS.get(path)
            if fn is None:
                continue

            argvals = []
            ok = True
            for arg in ctx.named_children(named[-1]):
                v = eval_value(ctx, arg)
                if v is NOTCONST:
                    ok = False
                    break
                argvals.append(v)
            if not ok:
                continue

            try:
                result = fn(argvals)
            except Exception:
                continue
            if result is SKIP:
                continue
            lit = _to_literal(result)
            if lit is None:
                continue
            start, end = ctx.span(node)
            reps.append(Replacement(start, end, lit))
        return reps
