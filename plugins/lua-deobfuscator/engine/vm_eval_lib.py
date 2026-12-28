"""Provide modeled library functions for the Lua partial evaluator."""
from __future__ import annotations

import math as _math
import re as _re

from vm_eval import LuaTable, LuaFunction, LuaError, _tostr, _num, _norm

_LUA_CLASS = {"a": "[A-Za-z]", "A": "[^A-Za-z]", "d": "[0-9]", "D": "[^0-9]",
              "s": r"[ \t\n\r\f\v]", "S": r"[^ \t\n\r\f\v]",
              "w": "[A-Za-z0-9]", "W": "[^A-Za-z0-9]", "l": "[a-z]", "L": "[^a-z]",
              "u": "[A-Z]", "U": "[^A-Z]", "p": "[\\!-/\\:-@\\[-`\\{-~]",
              "c": "[\\x00-\\x1f]", "x": "[0-9A-Fa-f]"}
_PAT_CACHE: dict[str, "_re.Pattern"] = {}


def _lua_pat(pat: str) -> "_re.Pattern":
    """Lua 패턴(서브셋)을 파이썬 regex 로 변환. %클래스/anchors/캡처/수량자 지원."""
    if not isinstance(pat, str):
        pat = _tostr(pat)
    if pat in _PAT_CACHE:
        return _PAT_CACHE[pat]
    out, i, n = [], 0, len(pat)
    if pat.startswith("^"):
        out.append(r"\A")
        i = 1
    while i < n:
        ch = pat[i]
        if ch == "%":
            i += 1
            if i >= n:
                break
            nx = pat[i]
            out.append(_LUA_CLASS.get(nx, _re.escape(nx)))
        elif ch == "$" and i == n - 1:
            out.append(r"\Z")
        elif ch in ".[]()*+?-":
            if ch == "-":
                out.append("*?")        # Lua '-' = 비탐욕 *
            elif ch == "[":
                j, cls = i + 1, ["["]
                if j < n and pat[j] == "^":
                    cls.append("^"); j += 1
                while j < n and pat[j] != "]":
                    if pat[j] == "%" and j + 1 < n:
                        cls.append(_LUA_CLASS.get(pat[j + 1], _re.escape(pat[j + 1]))
                                   .strip("[]"))
                        j += 2
                    else:
                        cls.append(pat[j]); j += 1
                cls.append("]")
                out.append("".join(cls))
                i = j
            else:
                out.append(ch)
        else:
            out.append(_re.escape(ch))
        i += 1
    rx = _re.compile("".join(out), _re.DOTALL)
    _PAT_CACHE[pat] = rx
    return rx


def _T(d=None):
    t = LuaTable()
    if d:
        for k, v in d.items():
            t.set(k, v)
    return t


def _lua_type(v):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, LuaTable):
        return "table"
    if isinstance(v, LuaFunction) or callable(v):
        return "function"
    return "userdata"


def _ipairs_iter(t):
    def it(tb, i):
        i = int(i) + 1
        v = tb.get(i) if isinstance(tb, LuaTable) else None
        return [None] if v is None else [i, v]
    return it


def _next(t, k=None):
    if not isinstance(t, LuaTable):
        return [None]
    keys = list(range(1, len(t.arr) + 1)) + list(t.hash.keys())
    if k is None:
        i = 0
    else:
        try:
            i = keys.index(_norm(k)) + 1
        except ValueError:
            return [None]
    if i >= len(keys):
        return [None]
    nk = keys[i]
    return [nk, t.get(nk)]


def _fmt(interp):
    def format_(fmt, *args):
        out = []
        ai = 0
        i = 0
        while i < len(fmt):
            ch = fmt[i]
            if ch != "%":
                out.append(ch); i += 1; continue
            j = i + 1
            while j < len(fmt) and fmt[j] in "-+ #0123456789.":
                j += 1
            if j >= len(fmt):
                out.append(fmt[i:]); break
            conv = fmt[j]
            spec = fmt[i:j + 1]
            if conv == "%":
                out.append("%"); i = j + 1; continue
            a = args[ai] if ai < len(args) else None
            ai += 1
            try:
                if conv in "dioxX":
                    out.append(spec % int(_num(a)))
                elif conv in "eEfgG":
                    out.append(spec % float(_num(a)))
                elif conv == "c":
                    out.append(chr(int(_num(a))))
                elif conv == "s":
                    out.append(spec % _tostr(a))
                elif conv == "q":
                    out.append('"' + _tostr(a).replace("\\", "\\\\").replace('"', '\\"') + '"')
                else:
                    out.append(spec)
            except Exception:
                out.append(spec)
            i = j + 1
        return "".join(out)
    return format_


def install(interp):
    G = interp.G

    def reg(name, fn):
        G.set(name, fn)

    # ---- 기본 전역 ----
    reg("type", lambda v=None: _lua_type(v))
    reg("tostring", lambda v=None: _tostr(v))

    def tonumber(v=None, base=None):
        if base is not None:
            try:
                return int(str(v).strip(), int(base))
            except Exception:
                return None
        if isinstance(v, (int, float)):
            return v
        if isinstance(v, str):
            try:
                s = v.strip()
                return int(s, 16) if s.lower().startswith("0x") else (
                    float(s) if any(c in s for c in ".eE") else int(s))
            except Exception:
                return None
        return None
    reg("tonumber", tonumber)

    def error(msg=None, level=None):
        raise LuaError(msg)
    reg("error", error)

    def assert_(v=None, msg=None, *rest):
        if not (v is not None and v is not False):
            raise LuaError(msg if msg is not None else "assertion failed!")
        return [v, msg] + list(rest)
    reg("assert", assert_)

    def pcall(f=None, *args):
        try:
            res = interp.call_value(f, list(args))
            return [True] + res
        except LuaError as e:
            return [False, e.value]
        except (ZeroDivisionError, _RecursionStop):
            raise
        except Exception as e:
            return [False, str(e)]
    reg("pcall", pcall)

    def xpcall(f=None, h=None, *args):
        try:
            return [True] + interp.call_value(f, list(args))
        except LuaError as e:
            hr = interp.call_value(h, [e.value]) if h is not None else []
            return [False] + (hr or [None])
    reg("xpcall", xpcall)

    def select(n=None, *args):
        if n == "#":
            return len(args)
        n = int(_num(n))
        return list(args[n - 1:])
    reg("select", select)

    def rawget(t=None, k=None):
        return t.get(k) if isinstance(t, LuaTable) else None
    reg("rawget", rawget)

    def rawset(t=None, k=None, v=None):
        if isinstance(t, LuaTable):
            t.set(k, v)
        return t
    reg("rawset", rawset)

    def rawequal(a=None, b=None):
        return a is b if isinstance(a, LuaTable) else a == b
    reg("rawequal", rawequal)

    def rawlen(t=None):
        if isinstance(t, LuaTable):
            return t.length()
        if isinstance(t, str):
            return len(t)
        return 0
    reg("rawlen", rawlen)

    def setmetatable(t=None, mt=None):
        if isinstance(t, LuaTable):
            t.meta = mt
        return t
    reg("setmetatable", setmetatable)

    def getmetatable(t=None):
        if isinstance(t, LuaTable) and t.meta is not None:
            mtmt = t.meta.get("__metatable")
            return mtmt if mtmt is not None else t.meta
        return None
    reg("getmetatable", getmetatable)

    reg("next", lambda t=None, k=None: _next(t, k))
    reg("pairs", lambda t=None: [G.get("next"), t, None])
    reg("ipairs", lambda t=None: [_ipairs_iter(t), t, 0])
    reg("print", lambda *a: None)
    reg("rawequal", rawequal)
    reg("getfenv", lambda f=None: G)
    reg("setfenv", lambda f=None, t=None: f)
    reg("collectgarbage", lambda *a: 0)

    def lua_unpack(t=None, i=None, j=None):
        if not isinstance(t, LuaTable):
            return []
        i = 1 if i is None else int(_num(i))
        j = t.length() if j is None else int(_num(j))
        return [t.get(k) for k in range(i, j + 1)]
    reg("unpack", lua_unpack)

    G.set("_G", G)
    G.set("_VERSION", "Lua 5.1")

    # ---- Roblox 전역 스텁(callable no-op) : 로더가 환경 함수를 helper 로 매핑해
    #      호출(예: MoonSec 가 wait 로 위치 카운터를 1 로 올림)하므로 nil 이면 안 됨.
    #      실행 부작용은 없고(시간/난수 0), 단지 "존재·호출 가능" 만 보장한다.
    for _gname in ("wait", "tick", "Wait", "spawn", "delay", "settings",
                   "require", "warn", "elapsedTime", "DebuggerManager"):
        G.set(_gname, lambda *a: 0)
    _v3 = _T()
    _v3.set("new", lambda *a: _T())
    G.set("Vector3", _v3)
    _task = _T()
    for _tk in ("wait", "spawn", "delay", "defer", "synchronize", "desynchronize"):
        _task.set(_tk, lambda *a: 0)
    G.set("task", _task)

    # ---- string ----
    s = _T()

    def s_char(*a):
        return "".join(chr(int(_num(x)) & 0xFF) for x in a)

    def s_byte(st="", i=None, j=None):
        if not isinstance(st, str):
            st = _tostr(st)
        i = 1 if i is None else int(_num(i))
        j = i if j is None else int(_num(j))
        if i < 0:
            i = len(st) + i + 1
        if j < 0:
            j = len(st) + j + 1
        return [ord(st[k - 1]) for k in range(i, j + 1) if 1 <= k <= len(st)]

    def s_sub(st="", i=None, j=None):
        if not isinstance(st, str):
            st = _tostr(st)
        n = len(st)
        i = 1 if i is None else int(_num(i))
        j = -1 if j is None else int(_num(j))
        if i < 0:
            i = max(n + i + 1, 1)
        elif i == 0:
            i = 1
        if j < 0:
            j = n + j + 1
        elif j > n:
            j = n
        return st[i - 1:j] if i <= j else ""

    s.set("char", s_char)
    s.set("byte", s_byte)
    s.set("sub", s_sub)
    s.set("len", lambda st="": len(st if isinstance(st, str) else _tostr(st)))
    s.set("rep", lambda st="", n=0, sep=None:
          (sep.join([st] * int(_num(n))) if sep else st * int(_num(n))) if int(_num(n)) > 0 else "")
    s.set("upper", lambda st="": st.upper())
    s.set("lower", lambda st="": st.lower())
    s.set("reverse", lambda st="": st[::-1])
    s.set("format", _fmt(interp))

    # ---- Lua 패턴(서브셋) → 파이썬 regex. find/match/gmatch/gsub ----
    def s_find(st="", pat="", init=None, plain=None):
        st = st if isinstance(st, str) else _tostr(st)
        start = (int(_num(init)) - 1) if init is not None else 0
        if start < 0:
            start = max(len(st) + start + 1, 0)
        if plain:
            idx = st.find(pat, start)
            return [None] if idx < 0 else [idx + 1, idx + len(pat)]
        rx = _lua_pat(pat)
        m = rx.search(st, start)
        if not m:
            return [None]
        return [m.start() + 1, m.end()] + list(m.groups())

    def s_match(st="", pat="", init=None):
        st = st if isinstance(st, str) else _tostr(st)
        start = (int(_num(init)) - 1) if init is not None else 0
        m = _lua_pat(pat).search(st, max(start, 0))
        if not m:
            return [None]
        return list(m.groups()) if m.groups() else [m.group(0)]

    def s_gmatch(st="", pat=""):
        st = st if isinstance(st, str) else _tostr(st)
        rx = _lua_pat(pat)
        it = rx.finditer(st)

        def step(*_a):
            for m in it:
                return list(m.groups()) if m.groups() else [m.group(0)]
            return [None]
        return step

    def s_gsub(st="", pat="", repl=None, n=None):
        st = st if isinstance(st, str) else _tostr(st)
        rx = _lua_pat(pat)
        limit = int(_num(n)) if n is not None else -1
        out, pos, count = [], 0, 0
        for m in rx.finditer(st):
            if limit >= 0 and count >= limit:
                break
            out.append(st[pos:m.start()])
            whole = m.group(0)
            caps = list(m.groups()) or [whole]
            if isinstance(repl, str):
                def sub_cap(mm):
                    d = mm.group(1)
                    if d == "0":
                        return whole
                    return _tostr(caps[int(d) - 1])
                out.append(re.sub(r"%%(%d)", sub_cap, repl).replace("%%", "%"))
            elif isinstance(repl, LuaTable):
                v = repl.get(caps[0])
                out.append(_tostr(v) if v not in (None, False) else whole)
            elif isinstance(repl, LuaFunction) or callable(repl):
                r = interp.call_value(repl, caps)
                v = r[0] if r else None
                out.append(_tostr(v) if v not in (None, False) else whole)
            else:
                out.append(whole)
            pos = m.end()
            count += 1
            if m.start() == m.end():        # 빈 매치 무한루프 방지
                if pos < len(st):
                    out.append(st[pos])
                pos += 1
        out.append(st[pos:])
        return ["".join(out), count]

    s.set("find", s_find)
    s.set("match", s_match)
    s.set("gmatch", s_gmatch)
    s.set("gsub", s_gsub)
    G.set("string", s)

    # ---- math ----
    m = _T()
    m.set("floor", lambda x: int(_math.floor(_num(x))))
    m.set("ceil", lambda x: int(_math.ceil(_num(x))))
    m.set("abs", lambda x: abs(_num(x)))
    m.set("max", lambda *a: max(_num(x) for x in a))
    m.set("min", lambda *a: min(_num(x) for x in a))
    m.set("huge", _math.inf)
    m.set("pi", _math.pi)
    m.set("sqrt", lambda x: _math.sqrt(_num(x)))
    m.set("ldexp", lambda mant, e: _math.ldexp(_num(mant), int(_num(e))))
    m.set("frexp", lambda x: list(_math.frexp(_num(x))))
    m.set("fmod", lambda a, b: _math.fmod(_num(a), _num(b)))
    m.set("modf", lambda x: [float(int(_num(x))), _num(x) - int(_num(x))])
    m.set("pow", lambda a, b: float(_num(a)) ** float(_num(b)))
    m.set("random", lambda a=None, b=None: 0 if a is None else int(_num(a)))
    m.set("randomseed", lambda *a: None)
    G.set("math", m)

    # ---- table ----
    tb = _T()

    def t_insert(t=None, a=None, b=None):
        if b is None:
            t.set(t.length() + 1, a)
        else:
            pos = int(_num(a))
            t.arr.insert(pos - 1, b)
        return None

    def t_remove(t=None, pos=None):
        n = t.length()
        if n == 0:
            return None
        pos = n if pos is None else int(_num(pos))
        if 1 <= pos <= len(t.arr):
            return t.arr.pop(pos - 1)
        return None

    def t_concat(t=None, sep=None, i=None, j=None):
        sep = sep or ""
        i = 1 if i is None else int(_num(i))
        j = t.length() if j is None else int(_num(j))
        return sep.join(_tostr(t.get(k)) for k in range(i, j + 1))

    tb.set("insert", t_insert)
    tb.set("remove", t_remove)
    tb.set("concat", t_concat)
    tb.set("unpack", lua_unpack)
    tb.set("getn", lambda t=None: t.length() if isinstance(t, LuaTable) else 0)
    G.set("table", tb)

    # ---- os ----
    ost = _T()
    ost.set("time", lambda *a: 0)
    ost.set("clock", lambda *a: 0)
    ost.set("date", lambda *a: "")
    G.set("os", ost)

    # ---- bit (네이티브) : 로더가 rawget(_G,'bit') 로 빠른 경로 사용 → 32x 루프 회피.
    #      결과는 unsigned 32-bit(로더가 %2^32 로 정규화하므로 동일).
    M32 = 0xFFFFFFFF

    def _i(x):
        return int(_num(x)) & M32

    bit = _T()
    def b_bxor(*a):
        r = 0
        for x in a:
            r ^= _i(x)
        return r & M32
    def b_band(*a):
        r = M32
        for x in a:
            r &= _i(x)
        return r & M32
    def b_bor(*a):
        r = 0
        for x in a:
            r |= _i(x)
        return r & M32
    bit.set("bxor", b_bxor)
    bit.set("band", b_band)
    bit.set("bor", b_bor)
    bit.set("bnot", lambda x: (~_i(x)) & M32)
    bit.set("lshift", lambda x, n: (_i(x) << (int(_num(n)) & 31)) & M32)
    bit.set("rshift", lambda x, n: (_i(x) >> (int(_num(n)) & 31)) & M32)
    bit.set("arshift", lambda x, n: ((_i(x) - (1 << 32) if _i(x) & 0x80000000 else _i(x))
                                     >> (int(_num(n)) & 31)) & M32)
    bit.set("rol", lambda x, n: (((_i(x) << (int(_num(n)) & 31)) |
                                  (_i(x) >> (32 - (int(_num(n)) & 31)))) & M32))
    bit.set("ror", lambda x, n: (((_i(x) >> (int(_num(n)) & 31)) |
                                  (_i(x) << (32 - (int(_num(n)) & 31)))) & M32))
    bit.set("lrotate", bit.get("rol"))
    bit.set("rrotate", bit.get("ror"))
    bit.set("btest", lambda a, b: b_band(a, b) != 0)
    bit.set("tobit", lambda x: _i(x))
    bit.set("bswap", lambda x: int.from_bytes(_i(x).to_bytes(4, "little"), "big"))
    G.set("bit", bit)


class _RecursionStop(Exception):
    pass
