"""Partially evaluate loader code in a Python model of Lua to collect constants and instruction tables."""
from __future__ import annotations

import math as _math

from ts_utils import parse


class LuaError(Exception):
    def __init__(self, value):
        self.value = value
        super().__init__(str(value))


class Halt(Exception):
    def __init__(self, env):
        self.env = env


class _Break(Exception):
    pass


class _Return(Exception):
    def __init__(self, vals):
        self.vals = vals


def _norm(k):
    if isinstance(k, float) and k.is_integer():
        return int(k)
    return k


class LuaTable:
    __slots__ = ("hash", "arr", "meta")

    def __init__(self):
        self.hash = {}
        self.arr = []          # arr[0] == t[1]
        self.meta = None

    def get(self, k):
        k = _norm(k)
        if isinstance(k, int) and 1 <= k <= len(self.arr):
            return self.arr[k - 1]
        return self.hash.get(k)

    def set(self, k, v):
        k = _norm(k)
        if isinstance(k, int):
            if 1 <= k <= len(self.arr):
                self.arr[k - 1] = v
                if v is None and k == len(self.arr):
                    while self.arr and self.arr[-1] is None:
                        self.arr.pop()
                return
            if k == len(self.arr) + 1 and v is not None:
                self.arr.append(v)
                nk = len(self.arr) + 1
                while nk in self.hash:
                    self.arr.append(self.hash.pop(nk))
                    nk += 1
                return
        if v is None:
            self.hash.pop(k, None)
        else:
            self.hash[k] = v

    def length(self):
        return len(self.arr)


class LuaFunction:
    __slots__ = ("params", "vararg", "body", "env", "interp", "name")

    def __init__(self, params, vararg, body, env, interp, name="?"):
        self.params = params
        self.vararg = vararg
        self.body = body
        self.env = env
        self.interp = interp
        self.name = name

    def __call__(self, *args):
        return self.interp.call_lua(self, list(args))


class Env:
    __slots__ = ("vars", "parent")

    def __init__(self, parent=None):
        self.vars = {}
        self.parent = parent

    def set_existing(self, name, val):
        e = self
        while e is not None:
            if name in e.vars:
                e.vars[name] = val
                return True
            e = e.parent
        return False

    def get(self, name):
        e = self
        while e is not None:
            if name in e.vars:
                return e.vars[name]
            e = e.parent
        return None

    def declare(self, name, val):
        self.vars[name] = val


def _truthy(v):
    return v is not None and v is not False


def _lua_typename(v):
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
    return "function"


def _num(v):
    if isinstance(v, bool):
        raise LuaError("arithmetic on boolean")
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            return int(v)
        except ValueError:
            return float(v)
    raise LuaError("?:1: attempt to perform arithmetic on a "
                   + _lua_typename(v) + " value")


def _named(node):
    return [c for c in node.children if c.is_named]


def _parse_number(s):
    s = s.strip()
    try:
        if s.lower().startswith("0x"):
            return int(s, 16)
        if any(c in s for c in ".eE") and not s.lower().startswith("0x"):
            return float(s)
        return int(s)
    except ValueError:
        return float(s)


def _tostr(v):
    if v is None:
        return "nil"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return repr(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return v
    return "table"


def _lua_eq(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return a is b if isinstance(a, LuaTable) else a == b


# escape decode 재사용
from lua_eval import decode_escape as _decode_escape


def _parse_string(interp, node):
    kids = node.children
    if not kids:
        return ""
    opent = interp.txt(kids[0])
    if opent.startswith("["):              # long string
        body = "".join(interp.txt(c) for c in kids if c.type == "string_content")
        return body
    out = []
    for c in kids:
        if c.type != "string_content":
            continue
        s, e = interp.ctx.span(c)
        cur = s
        escs = sorted((k for k in c.children if k.type == "escape_sequence"),
                      key=lambda n: n.start_byte)
        for esc in escs:
            es, ee = interp.ctx.span(esc)
            if es > cur:
                out.append(interp.src[cur:es])
            val = _decode_escape(interp.txt(esc))
            out.append(chr(val) if val is not None else interp.txt(esc))
            cur = ee
        if e > cur:
            out.append(interp.src[cur:e])
    return "".join(out)


class Interp:
    def __init__(self, src, halt_var=None, max_steps=80_000_000):
        self.ctx = parse(src)
        self.src = src
        self.halt_var = halt_var
        self.steps = 0
        self.max_steps = max_steps
        self.G = LuaTable()
        self._install_stdlib()

    def txt(self, n):
        return self.ctx.text(n)

    def run(self):
        fn = None
        for n in self.ctx.walk():
            if n.type == "function_definition":
                fn = n
                break
        if fn is None:
            return None
        pnames, _ = self._params(self.ctx.first_child(fn, "parameters"))
        body = self.ctx.first_child(fn, "block")
        env = Env()
        env.vars["_ENV"] = self.G
        for p in pnames:
            env.declare(p, None)
        env.declare("...", [])
        try:
            self.exec_block(body, env)
        except Halt as h:
            return h.env
        except _Return:
            pass
        return env

    def _params(self, pnode):
        names, vararg = [], False
        if pnode is None:
            return names, vararg
        for c in pnode.children:
            if c.type == "identifier":
                names.append(self.txt(c))
            elif c.type == "vararg_expression":
                vararg = True
        return names, vararg

    def exec_block(self, block, env):
        if block is None:
            return
        cur = env
        for st in _named(block):
            # Lua `local x` 는 항상 새 바인딩 — 같은 이름이 현재/상위(캡처된) 스코프에
            # 보이면 child 스코프를 만들어 가린다. 그래야 먼저 정의된 클로저가 캡처한
            # 옛 바인딩을 재선언이 덮어쓰지 않는다(MoonSec reader/카운터 패턴).
            shadow = self._decl_local_names(st)
            if shadow and any(self._local_visible(cur, nm) for nm in shadow):
                cur = Env(cur)
            self.exec_stmt(st, cur)

    @staticmethod
    def _local_visible(env, name):
        e = env
        while e is not None:
            if name in e.vars:
                return True
            e = e.parent
        return False

    def _decl_local_names(self, n):
        """문장이 선언하는 local 이름들(없으면 빈 리스트). shadow 판정용."""
        t = n.type
        if t == "variable_declaration":
            asn = self.ctx.first_child(n, "assignment_statement")
            vlist = self.ctx.first_child(asn if asn is not None else n,
                                         "variable_list")
            if vlist is not None:
                return [self.txt(v) for v in _named(vlist)
                        if v.type == "identifier"]
        elif t == "function_declaration" and any(c.type == "local"
                                                 for c in n.children):
            for c in _named(n):
                if c.type == "identifier":
                    return [self.txt(c)]
        return []

    def exec_stmt(self, n, env):
        self.steps += 1
        if self.steps > self.max_steps:
            raise LuaError("step limit")
        t = n.type
        if t == "variable_declaration":
            asn = self.ctx.first_child(n, "assignment_statement")
            if asn is None:
                for c in _named(n):
                    if c.type == "variable_list":
                        for v in _named(c):
                            env.declare(self.txt(v), None)
                return
            names = [self.txt(v) for v in _named(self.ctx.first_child(asn, "variable_list"))]
            exprs = self.ctx.first_child(asn, "expression_list")
            vals = self.eval_explist(_named(exprs), env) if exprs else []
            for i, nm in enumerate(names):
                env.declare(nm, vals[i] if i < len(vals) else None)
        elif t == "assignment_statement":
            targets = _named(self.ctx.first_child(n, "variable_list"))
            exprs = self.ctx.first_child(n, "expression_list")
            vals = self.eval_explist(_named(exprs), env) if exprs else []
            for i, tg in enumerate(targets):
                self.assign(tg, vals[i] if i < len(vals) else None, env)
        elif t == "function_declaration":
            self._func_decl(n, env)
        elif t == "function_call":
            self.eval_call(n, env)
        elif t == "if_statement":
            self.exec_if(n, env)
        elif t == "for_statement":
            self.exec_for(n, env)
        elif t == "while_statement":
            self.exec_while(n, env)
        elif t == "repeat_statement":
            self.exec_repeat(n, env)
        elif t == "do_statement":
            self.exec_block(self.ctx.first_child(n, "block"), Env(env))
        elif t == "return_statement":
            exprs = self.ctx.first_child(n, "expression_list")
            raise _Return(self.eval_explist(_named(exprs), env) if exprs else [])
        elif t == "break_statement":
            raise _Break()

    def _func_decl(self, n, env):
        is_local = any(c.type == "local" for c in n.children)
        pnames, vararg = self._params(self.ctx.first_child(n, "parameters"))
        body = self.ctx.first_child(n, "block")
        name_node = None
        for c in _named(n):
            if c.type in ("identifier", "dot_index_expression", "method_index_expression"):
                name_node = c
                break
        fn = LuaFunction(pnames, vararg, body, env, self,
                         self.txt(name_node) if name_node else "?")
        if is_local and name_node is not None and name_node.type == "identifier":
            env.declare(self.txt(name_node), fn)
        elif name_node is not None:
            self.assign(name_node, fn, env)

    def exec_if(self, n, env):
        if _truthy(self.eval(_named(n)[0], env)):
            self.exec_block(self.ctx.first_child(n, "block"), Env(env))
            return
        for c in n.children:
            if c.type == "elseif_statement":
                if _truthy(self.eval(_named(c)[0], env)):
                    self.exec_block(self.ctx.first_child(c, "block"), Env(env))
                    return
            elif c.type == "else_statement":
                self.exec_block(self.ctx.first_child(c, "block"), Env(env))
                return

    def exec_for(self, n, env):
        num = self.ctx.first_child(n, "for_numeric_clause")
        gen = self.ctx.first_child(n, "for_generic_clause")
        body = self.ctx.first_child(n, "block")
        if num is not None:
            parts = _named(num)
            var = self.txt(parts[0])
            start = _num(self.eval(parts[1], env))
            stop = _num(self.eval(parts[2], env))
            step = _num(self.eval(parts[3], env)) if len(parts) > 3 else 1
            i = start
            while (step > 0 and i <= stop) or (step < 0 and i >= stop):
                le = Env(env)
                le.declare(var, i)
                try:
                    self.exec_block(body, le)
                except _Break:
                    break
                i += step
        else:
            names = [self.txt(v) for v in _named(self.ctx.first_child(gen, "variable_list"))]
            exprs = self.ctx.first_child(gen, "expression_list")
            ctrl = self.eval_explist(_named(exprs), env)
            f = ctrl[0] if ctrl else None
            s = ctrl[1] if len(ctrl) > 1 else None
            var = ctrl[2] if len(ctrl) > 2 else None
            while True:
                res = self.call_value(f, [s, var])
                if not res or res[0] is None:
                    break
                var = res[0]
                le = Env(env)
                for i, nm in enumerate(names):
                    le.declare(nm, res[i] if i < len(res) else None)
                try:
                    self.exec_block(body, le)
                except _Break:
                    break

    def exec_while(self, n, env):
        if self.halt_var and (self.halt_var + "[") in self.txt(n):
            raise Halt(env)
        cond = _named(n)[0]
        body = self.ctx.first_child(n, "block")
        while _truthy(self.eval(cond, env)):
            try:
                self.exec_block(body, Env(env))
            except _Break:
                break

    def exec_repeat(self, n, env):
        body = self.ctx.first_child(n, "block")
        cond = _named(n)[-1]
        while True:
            le = Env(env)
            try:
                self.exec_block(body, le)
            except _Break:
                break
            if _truthy(self.eval(cond, le)):
                break

    def assign(self, target, val, env):
        if target.type == "identifier":
            nm = self.txt(target)
            if not env.set_existing(nm, val):
                self.G.set(nm, val)
        elif target.type == "bracket_index_expression":
            base = self.eval(_named(target)[0], env)
            self._setindex(base, self.eval(_named(target)[1], env), val)
        elif target.type == "dot_index_expression":
            base = self.eval(_named(target)[0], env)
            self._setindex(base, self.txt(_named(target)[1]), val)

    def _setindex(self, base, key, val):
        if isinstance(base, LuaTable):
            if base.meta is not None and base.get(key) is None:
                ni = base.meta.get("__newindex")
                if isinstance(ni, LuaTable):
                    self._setindex(ni, key, val); return
                if callable(ni) or isinstance(ni, LuaFunction):
                    self.call_value(ni, [base, key, val]); return
            base.set(key, val)
        else:
            raise LuaError("index assign on " + type(base).__name__)

    def eval_explist(self, nodes, env):
        out = []
        for i, nd in enumerate(nodes):
            if i == len(nodes) - 1:
                out.extend(self.eval_multi(nd, env))
            else:
                out.append(self.eval(nd, env))
        return out

    def eval_multi(self, n, env):
        if n.type == "function_call":
            return self.eval_call(n, env)
        if n.type == "vararg_expression":
            return list(env.get("...") or [])
        return [self.eval(n, env)]

    def eval(self, n, env):
        t = n.type
        if t == "number":
            return _parse_number(self.txt(n))
        if t == "string":
            return _parse_string(self, n)
        if t == "true":
            return True
        if t == "false":
            return False
        if t == "nil":
            return None
        if t == "identifier":
            nm = self.txt(n)
            e = env
            while e is not None:
                if nm in e.vars:
                    return e.vars[nm]
                e = e.parent
            return self.G.get(nm)
        if t == "vararg_expression":
            va = env.get("...") or []
            return va[0] if va else None
        if t == "parenthesized_expression":
            return self.eval(_named(n)[0], env)
        if t == "binary_expression":
            return self.eval_binop(n, env)
        if t == "unary_expression":
            return self.eval_unop(n, env)
        if t == "function_definition":
            pn, va = self._params(self.ctx.first_child(n, "parameters"))
            return LuaFunction(pn, va, self.ctx.first_child(n, "block"), env, self)
        if t == "table_constructor":
            return self.eval_table(n, env)
        if t == "function_call":
            r = self.eval_call(n, env)
            return r[0] if r else None
        if t == "bracket_index_expression":
            base = self.eval(_named(n)[0], env)
            return self._index(base, self.eval(_named(n)[1], env))
        if t == "dot_index_expression":
            base = self.eval(_named(n)[0], env)
            return self._index(base, self.txt(_named(n)[1]))
        raise LuaError("eval: unhandled " + t)

    def _index(self, base, key):
        if isinstance(base, LuaTable):
            v = base.get(key)
            if v is None and base.meta is not None:
                idx = base.meta.get("__index")
                if isinstance(idx, LuaTable):
                    return self._index(idx, key)
                if callable(idx) or isinstance(idx, LuaFunction):
                    r = self.call_value(idx, [base, key])
                    return r[0] if r else None
            return v
        if isinstance(base, str):
            sl = self.G.get("string")
            return sl.get(key) if isinstance(sl, LuaTable) else None
        if base is None:
            raise LuaError("?:1: attempt to index a nil value")
        return None

    def eval_table(self, n, env):
        t = LuaTable()
        fields = [c for c in n.children if c.type == "field"]
        nf = len(fields)
        for i, f in enumerate(fields):
            kids = _named(f)
            has_eq = any(c.type == "=" for c in f.children)
            has_bracket = any(c.type == "[" for c in f.children)
            if has_bracket:
                t.set(self.eval(kids[0], env), self.eval(kids[1], env))
            elif has_eq:
                t.set(self.txt(kids[0]), self.eval(kids[1], env))
            else:
                if i == nf - 1:
                    for v in self.eval_multi(kids[0], env):
                        t.arr.append(v)
                else:
                    t.arr.append(self.eval(kids[0], env))
        return t

    def eval_binop(self, n, env):
        kids = _named(n)
        op = self._binop_tok(n, kids)
        if op == "and":
            l = self.eval(kids[0], env)
            return self.eval(kids[1], env) if _truthy(l) else l
        if op == "or":
            l = self.eval(kids[0], env)
            return l if _truthy(l) else self.eval(kids[1], env)
        a = self.eval(kids[0], env)
        b = self.eval(kids[1], env)
        if op == "+":
            return _num(a) + _num(b)
        if op == "-":
            return _num(a) - _num(b)
        if op == "*":
            return _num(a) * _num(b)
        if op == "/":
            return _num(a) / _num(b)
        if op == "%":
            x, y = _num(a), _num(b)
            return x - _math.floor(x / y) * y
        if op == "^":
            return float(_num(a)) ** float(_num(b))
        if op == "..":
            return _tostr(a) + _tostr(b)
        if op == "==":
            return _lua_eq(a, b)
        if op == "~=":
            return not _lua_eq(a, b)
        if op in ("<", "<=", ">", ">="):
            if isinstance(a, str) and isinstance(b, str):
                pass
            else:
                a, b = _num(a), _num(b)
            if op == "<":              # 필요한 비교 하나만 계산(불필요한 3개 회피;
                return a < b           # recording proxy 에서 가짜 비교 로그 방지)
            if op == "<=":
                return a <= b
            if op == ">":
                return a > b
            return a >= b
        raise LuaError("binop " + op)

    def _binop_tok(self, n, kids):
        seen = False
        for c in n.children:
            if c is kids[0]:
                seen = True
                continue
            if c is kids[1]:
                break
            if seen:
                tx = self.txt(c).strip()
                if tx:
                    return tx
        return "?"

    def eval_unop(self, n, env):
        kids = _named(n)
        op = None
        for c in n.children:
            if c is kids[0]:
                break
            tx = self.txt(c).strip()
            if tx:
                op = tx
        v = self.eval(kids[0], env)
        if op == "-":
            return -_num(v)
        if op == "#":
            if isinstance(v, str):
                return len(v)
            if isinstance(v, LuaTable):
                return v.length()
            raise LuaError("# on " + type(v).__name__)
        if op == "not":
            return not _truthy(v)
        raise LuaError("unop " + str(op))

    def eval_call(self, n, env):
        kids = _named(n)
        callee = kids[0]
        args_node = self.ctx.first_child(n, "arguments")
        if callee.type == "method_index_expression":
            obj = self.eval(_named(callee)[0], env)
            fn = self._index(obj, self.txt(_named(callee)[1]))
            return self.call_value(fn, [obj] + self._args(args_node, env))
        fn = self.eval(callee, env)
        return self.call_value(fn, self._args(args_node, env))

    def _args(self, args_node, env):
        if args_node is None:
            return []
        named = _named(args_node)
        if len(named) == 1 and named[0].type in ("string", "table_constructor"):
            return [self.eval(named[0], env)]
        return self.eval_explist(named, env)

    def call_value(self, fn, args):
        if isinstance(fn, LuaFunction):
            return self.call_lua(fn, args)
        if callable(fn):
            r = fn(*args)
            if r is None:
                return []
            return r if isinstance(r, list) else [r]
        if isinstance(fn, LuaTable) and fn.meta is not None:   # __call 메타메서드
            cm = fn.meta.get("__call")
            if cm is not None:
                return self.call_value(cm, [fn] + args)
        # Lua 표준 에러 형식(`chunk:line: msg`). 일부 로더(MoonSec)는 일부러
        # 실패시킨 호출의 에러 메시지에서 줄번호를 추출해 분기하므로, 단일 라인
        # 청크 가정에 맞춰 줄번호를 항상 1 로 고정한다(추출값 일관 → 차이 0).
        raise LuaError("?:1: attempt to call a " + _lua_typename(fn) + " value")

    def call_lua(self, fn, args):
        le = Env(fn.env)
        for i, p in enumerate(fn.params):
            le.declare(p, args[i] if i < len(args) else None)
        if fn.vararg:
            le.declare("...", args[len(fn.params):])
        try:
            self.exec_block(fn.body, le)
        except _Return as r:
            return r.vals
        return []

    # ---- 표준 라이브러리(서브셋) ------------------------------------
    def _install_stdlib(self):
        from vm_eval_lib import install
        install(self)
