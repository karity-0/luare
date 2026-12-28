"""Evaluate pure Lua constant expressions and format the resulting literals."""
from __future__ import annotations

import math

Number = int | float

# 값을 직접 줄일 수 있는 복합 표현식 노드 타입.
FOLDABLE_TYPES = {
    "binary_expression",
    "unary_expression",
    "parenthesized_expression",
}


def parse_number(text: str) -> Number | None:
    """Lua 숫자 리터럴 → 파이썬 int/float."""
    t = text.strip()
    low = t.lower()
    try:
        if low.startswith("0x") or low.startswith("-0x"):
            # 16진 실수(0x1p4 등) 는 '.' 또는 'p' 포함
            if "." in low or "p" in low:
                return float.fromhex(t)
            return int(t, 16)
        if "." in low or "e" in low:
            return float(t)
        return int(t)
    except (ArithmeticError, ValueError):
        return None


# Lua 정수는 64-bit 부호 있는 2의 보수.
_U64 = (1 << 64) - 1


def _to_i64(x: int) -> int:
    """64-bit 부호 있는 정수로 wrap."""
    x &= _U64
    return x - (1 << 64) if x >= (1 << 63) else x


def _as_int(v: Number) -> int | None:
    """정수 또는 정수값 실수면 int, 아니면 None (Lua 비트연산은 정수만)."""
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _shift_left(u: int, n: int) -> int:
    """논리 left shift (Lua). n 음수면 반대로, |n|>=64 면 0."""
    if n <= -64 or n >= 64:
        return 0
    if n >= 0:
        return (u << n) & _U64
    return u >> (-n)


_BITWISE = {"&", "|", "~", "<<", ">>"}


def _apply_binop(op: str, a: Number, b: Number) -> Number | None:
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":                      # Lua: 항상 float
        if b == 0:
            return None
        return a / b
    if op == "//":                     # floor division
        if b == 0:
            return None
        return a // b if isinstance(a,int) and isinstance(b,int) else None
    if op == "%":
        if b == 0:
            return None
        return a % b if isinstance(a,int) and isinstance(b,int) else None
    if op == "^":                      # Lua: 항상 float
        try:
            r = float(a) ** float(b)
        except (ArithmeticError, ValueError):
            return None
        if isinstance(r, complex):
            return None
        return r

    if op in _BITWISE:                 # 비트연산: 64-bit 정수
        ia, ib = _as_int(a), _as_int(b)
        if ia is None or ib is None:
            return None
        ua, ub = ia & _U64, ib & _U64
        if op == "&":
            return _to_i64(ua & ub)
        if op == "|":
            return _to_i64(ua | ub)
        if op == "~":                  # 이항 xor
            return _to_i64(ua ^ ub)
        if op == "<<":
            return _to_i64(_shift_left(ua, ib))
        if op == ">>":
            return _to_i64(_shift_left(ua, -ib))

    return None


def eval_const(ctx, node, depth=0) -> Number | None:
    """Evaluate only literal subtrees. Preserve ambiguous widths and errors."""
    if depth>80:
        return None
    t=node.type
    if t=="number":
        value=parse_number(ctx.text(node))
    elif t in FOLDABLE_TYPES:
        kids=node.named_children
        if t=="parenthesized_expression" and len(kids)==1:
            return eval_const(ctx,kids[0],depth+1)
        if t=="unary_expression" and len(kids)==1:
            val=eval_const(ctx,kids[0],depth+1)
            if val is None:
                return None
            op=node.children[0].type
            if op=="-":
                value=-val
            elif op=="~" and _as_int(val) is not None:
                value=_to_i64(~int(val))
            else:
                return None
        elif t=="binary_expression" and len(kids)==2 and node.child_count==3:
            left=eval_const(ctx,kids[0],depth+1)
            if left is None:
                return None
            right=eval_const(ctx,kids[1],depth+1)
            if right is None:
                return None
            value=_apply_binop(node.children[1].type,left,right)
        else:
            return None
    else:
        return None
    # The same plugin accepts integer Lua and double-only runtimes. Keep
    # out-of-range intermediates intact instead of guessing wrap or rounding.
    if value is None or abs(value)>2**53-1 or not math.isfinite(value):
        return None
    return value


def format_number(v: Number) -> str:
    """평가된 값을 Lua 소스 텍스트로."""
    if isinstance(v, int):
        return str(v)
    if math.isinf(v) or math.isnan(v):
        # 정상적인 상수 폴딩에선 안 나오지만 방어적으로 원형 유지를 위해
        return repr(v)
    if v.is_integer() and abs(v) < 1e16:
        return f"{v:.1f}"        # Lua float 표기: 3.0
    return repr(v)


_SIMPLE_ESCAPES = {
    "a": 7, "b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11,
    "\\": 92, '"': 34, "'": 39,
}


def decode_escape(esc: str) -> int | None:
    """단일 Lua escape_sequence 텍스트(예: `\\98`, `\\x41`, `\\u{48}`) →
    코드포인트/바이트 값. 해석 불가하면 None.
    """
    if not esc.startswith("\\") or len(esc) < 2:
        return None
    c = esc[1]
    if c in _SIMPLE_ESCAPES:
        return _SIMPLE_ESCAPES[c]
    if c == "x":                       # \xHH
        try:
            return int(esc[2:4], 16)
        except ValueError:
            return None
    if c.isdigit():                    # \d, \dd, \ddd (십진, 0..255)
        try:
            v = int(esc[1:], 10)
        except ValueError:
            return None
        return v if v <= 255 else None
    if c == "u":                       # \u{XXXX} (유니코드 코드포인트)
        if esc[2:3] != "{" or not esc.endswith("}"):
            return None
        try:
            return int(esc[3:-1], 16)
        except ValueError:
            return None
    return None


# ====================================================================
#  상수 boolean / value 평가 (dead-code 패스용)
# ====================================================================

class _Nil:
    def __repr__(self):
        return "nil"


NIL = _Nil()              # Lua nil 상수
NOTCONST = object()       # "상수가 아님 / 평가 불가"


def decode_lua_string(ctx, node) -> str | None:
    """단순 문자열 리터럴의 내용. 이스케이프가 섞이면 None(보수적)."""
    content = None
    for c in node.children:
        if c.type == "string_content":
            content = c
            break
    if content is None:
        return ""             # 빈 문자열 "" / ''
    if any(c.type == "escape_sequence" for c in content.children):
        return None
    return ctx.text(content)


def eval_value(ctx, node):
    """상수 값(int/float/str/bool/NIL) 또는 NOTCONST."""
    t = node.type
    if t == "parenthesized_expression":
        inner = ctx.named_children(node)
        return eval_value(ctx, inner[0]) if inner else NOTCONST
    if t == "number":
        v = parse_number(ctx.text(node))
        return v if v is not None else NOTCONST
    if t == "string":
        s = decode_lua_string(ctx, node)
        return s if s is not None else NOTCONST
    if t == "true":
        return True
    if t == "false":
        return False
    if t == "nil":
        return NIL
    if t in ("unary_expression", "binary_expression"):
        v = eval_const(ctx, node)        # 숫자 연산만
        return v if v is not None else NOTCONST
    return NOTCONST


def _lua_eq(a, b) -> bool:
    if a is NIL or b is NIL:
        return a is NIL and b is NIL
    if isinstance(a, bool) or isinstance(b, bool):      # bool 은 bool 끼리만
        return type(a) is bool and type(b) is bool and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    return False                                        # 타입 다르면 false


# 부작용 없고 NaN 이 될 수 없는(/, ^, %, //, 호출, 인덱스 제외) 이항 연산.
_NAN_SAFE_BIN = {"+", "-", "*", "&", "|", "~", "<<", ">>"}


def _pure_nonnan(ctx, node) -> bool:
    t = node.type
    if t in ("number", "identifier"):
        return True
    if t == "parenthesized_expression":
        inner = ctx.named_children(node)
        return bool(inner) and _pure_nonnan(ctx, inner[0])
    if t == "unary_expression":
        if ctx.text(node.children[0]) not in ("-", "~"):
            return False
        operand = ctx.named_children(node)
        return bool(operand) and _pure_nonnan(ctx, operand[0])
    if t == "binary_expression":
        if ctx.text(node.children[1]) not in _NAN_SAFE_BIN:
            return False
        return all(_pure_nonnan(ctx, c) for c in ctx.named_children(node))
    return False


def _same(ctx, a, b) -> bool:
    """두 식이 구문적으로 동일한가 (공백 무시)."""
    return "".join(ctx.text(a).split()) == "".join(ctx.text(b).split())


def _split_const(ctx, node):
    """node 를 (core, 가산상수) 로 분해.  `core ± c` → (core, ±c)."""
    if node.type == "parenthesized_expression":
        inner = ctx.named_children(node)
        if inner:
            return _split_const(ctx, inner[0])
    if node.type == "binary_expression":
        named = ctx.named_children(node)
        op = ctx.text(node.children[1])
        if op in ("+", "-") and len(named) == 2:
            rv = eval_const(ctx, named[1])
            if isinstance(rv, int):
                core, c = _split_const(ctx, named[0])
                return core, c + (rv if op == "+" else -rv)
            lv = eval_const(ctx, named[0])
            if op == "+" and isinstance(lv, int):
                core, c = _split_const(ctx, named[1])
                return core, c + lv
    return node, 0


def _compare(ctx, left, right, op) -> bool | None:
    lv, rv = eval_value(ctx, left), eval_value(ctx, right)
    if lv is NOTCONST or rv is NOTCONST:
        # 가산상수만 다른 동일식:  (E+c1) cmp (E+c2)  <=>  c1 cmp c2
        ca, va = _split_const(ctx, left)
        cb, vb = _split_const(ctx, right)
        if _pure_nonnan(ctx, ca) and _pure_nonnan(ctx, cb) and _same(ctx, ca, cb):
            if op == "==":
                return va == vb            # mod 2^64 안전
            if op == "~=":
                return va != vb
            # 순서 비교는 오버플로우 때문에 완전 동일(차이 0)일 때만 안전
            if va == vb:
                return {"<": False, "<=": True, ">": False, ">=": True}[op]
        return None
    if op == "==":
        return _lua_eq(lv, rv)
    if op == "~=":
        return not _lua_eq(lv, rv)
    # 순서 비교: 숫자끼리 또는 문자열끼리만 (타입 섞이면 Lua 에러 → 보류)
    num = (isinstance(lv, (int, float)) and not isinstance(lv, bool)
           and isinstance(rv, (int, float)) and not isinstance(rv, bool))
    if num or (isinstance(lv, str) and isinstance(rv, str)):
        return {"<": lv < rv, "<=": lv <= rv,
                ">": lv > rv, ">=": lv >= rv}[op]
    return None


def eval_bool(ctx, node) -> bool | None:
    """조건식의 상수 truthiness. True/False, 모르면 None."""
    t = node.type
    if t == "parenthesized_expression":
        inner = ctx.named_children(node)
        return eval_bool(ctx, inner[0]) if inner else None
    if t == "true":
        return True
    if t in ("false", "nil"):
        return False
    if t in ("number", "string"):
        return True                       # 상수는 truthy (false/nil 제외)
    if t == "unary_expression":
        op = ctx.text(node.children[0])
        operand = ctx.named_children(node)
        if not operand:
            return None
        if op == "not":
            v = eval_bool(ctx, operand[0])
            return None if v is None else (not v)
        return True if eval_const(ctx, node) is not None else None
    if t == "binary_expression":
        named = ctx.named_children(node)
        if len(named) != 2:
            return None
        op = ctx.text(node.children[1])
        if op in ("==", "~=", "<", "<=", ">", ">="):
            return _compare(ctx, named[0], named[1], op)
        if op == "and":
            l = eval_bool(ctx, named[0])
            if l is None or l is False:
                return l
            return eval_bool(ctx, named[1])
        if op == "or":
            l = eval_bool(ctx, named[0])
            if l is None or l is True:
                return l
            return eval_bool(ctx, named[1])
        return True if eval_const(ctx, node) is not None else None
    return None


_PURE_LEAF = {"number", "string", "true", "false", "nil",
              "identifier", "vararg_expression"}


def is_pure(ctx, node) -> bool:
    """부작용 없는 식인가 (미사용 local 제거 안전성 판단).

    함수호출·인덱스식(__index 메타메서드 가능) 은 보수적으로 제외.
    """
    t = node.type
    if t in _PURE_LEAF:
        return True
    if t == "function_definition":
        return True                       # 정의 자체는 부작용 없음
    if t in ("parenthesized_expression", "unary_expression",
             "binary_expression"):
        return all(is_pure(ctx, c) for c in ctx.named_children(node))
    if t == "table_constructor":
        for field in ctx.named_children(node):
            if not all(is_pure(ctx, c) for c in ctx.named_children(field)):
                return False
        return True
    return False


def lua_string_literal(byte_values: list[int]) -> str:
    """바이트 값 목록 → 안전한 Lua 더블쿼트 문자열 리터럴."""
    out = ['"']
    for b in byte_values:
        if b == 0x22:
            out.append('\\"')
        elif b == 0x5C:
            out.append("\\\\")
        elif b == 0x0A:
            out.append("\\n")
        elif b == 0x09:
            out.append("\\t")
        elif b == 0x0D:
            out.append("\\r")
        elif 0x20 <= b <= 0x7E:
            out.append(chr(b))
        else:
            out.append("\\%03d" % b)   # 비출력 문자는 3자리 십진 이스케이프
    out.append('"')
    return "".join(out)
