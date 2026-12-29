"""Recover Prometheus dispatcher blocks and constants from the modeled loader environment."""
from __future__ import annotations

import re

from vm_eval import LuaTable as _LuaTable, LuaFunction as _LuaFunction
from vm_classify import Rec as _Rec, REC as _REC


def has_state_tree(ctx):
    """Constant folding alone does not recover a remaining state dispatcher."""
    for loop in ctx.walk():
        if loop.type != "while_statement" or loop.named_child_count != 2:
            continue
        state, body = loop.named_children
        if state.type != "identifier" or body.named_child_count != 1:
            continue
        stack = [body]
        tests = 0
        while stack:
            node = stack.pop()
            if node.type in ("block", "else_statement"):
                stack.extend(node.named_children)
            elif node.type in ("if_statement", "elseif_statement"):
                cond = node.named_children[0]
                if cond.type != "binary_expression" or cond.child_count != 3:
                    continue
                left, op, right = map(ctx.text, cond.children)
                if op in ("<", ">") and ctx.text(state) in (left, right):
                    tests += 1
                    if tests >= 4:
                        return True
                    stack.extend(node.named_children[1:])
    return False


def dispatcher(src):
    """Recognise the instruction fetch and the selector, independent of names."""
    from ts_utils import TSContext

    ctx = TSContext(src)
    if ctx.root.has_error:
        return
    for loop in ctx.walk():
        if loop.type != "while_statement" or loop.named_child_count != 2:
            continue
        cond, body = loop.named_children
        if loop.parent.type != "block" or loop.parent.parent.type not in (
            "function_definition",
            "function_declaration",
        ):
            continue
        params = ctx.first_child(loop.parent.parent, "parameters")
        if not params:
            continue
        args = list(map(ctx.text, params.named_children))
        statements = body.named_children
        branch = ctx.first_child(body, "if_statement")
        if not branch:
            continue
        if cond.type == "identifier" and len(args) == 4 and args[0] == ctx.text(cond):
            decl = loop.prev_named_sibling
            if not decl or decl.type != "variable_declaration":
                continue
            variables = ctx.first_child(decl, "variable_list")
            if variables and len(_comparisons(ctx, branch, args[0], "<")) >= 2:
                return dict(
                    pc=args[0],
                    args=args,
                    regs=list(map(ctx.text, variables.named_children)),
                    offset=loop.start_byte,
                )
        if cond.type != "true" or len(statements) < 4:
            continue
        fetch, advance, decode = map(_assignment, statements[:3])
        if not (fetch and advance and decode):
            continue
        row, load = fetch
        pc, step = advance
        opcode, field = decode
        if (
            load.type != "bracket_index_expression"
            or field.type != "bracket_index_expression"
            or step.type != "binary_expression"
        ):
            continue
        if list(map(ctx.text, step.children)) != [ctx.text(pc), "+", "1"]:
            continue
        if ctx.text(load.named_children[-1]) != ctx.text(pc) or list(
            map(ctx.text, field.named_children)
        ) != [ctx.text(row), "1"]:
            continue
        codes = _comparisons(ctx, branch, ctx.text(opcode), "==")
        if len(codes) >= 4:
            return dict(
                pc=ctx.text(pc),
                code=ctx.text(load.named_children[0]),
                opcode=ctx.text(opcode),
                opcodes=sorted(codes),
                offset=loop.start_byte,
            )


def _assignment(stmt):
    if stmt.type == "assignment_statement" and stmt.named_child_count == 2:
        left, right = stmt.named_children
        if (
            left.named_child_count == right.named_child_count == 1
            and left.named_children[0].type == "identifier"
        ):
            return left.named_children[0], right.named_children[0]


def _comparisons(ctx, root, name, operator):
    seen = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type not in (
            "if_statement",
            "elseif_statement",
            "else_statement",
            "block",
        ):
            continue
        stack.extend(node.named_children)
        expr = node.named_children[0] if node.named_child_count else None
        if not expr or expr.type != "binary_expression" or expr.child_count != 3:
            continue
        left, op, right = map(ctx.text, expr.children)
        if op == operator and left == name and right.isdecimal() and len(right) < 10:
            seen.add(int(right))
    return seen


# Luau 복합대입 `x op= y`(WeareDevs 가 Roblox/Luau 용으로 빌드하면 VM 코드에 등장)은
# 표준 tree-sitter-lua 가 못 파싱한다(ERROR 노드). `x op= y` → `x = x op y` 로 desugar.
# 연산자 = + - * / % ^ .. ( == <= >= ~= 는 제외 ). RHS 는 VM 코드상 단일 term 이라
# `\1=\1\2` 만으로 안전(RHS 는 그대로 뒤따름). 예: `u+=l` → `u=u+l`.
_COMPOUND = re.compile(r"(\b[A-Za-z_]\w*)\s*(\.\.|[+\-*/%^])=(?!=)")


def _desugar_compound(src: str) -> str:
    return _COMPOUND.sub(lambda m: f"{m.group(1)}={m.group(1)}{m.group(2)}", src)


def _looks_prometheus(src: str) -> bool:
    s = src.lower()
    return ("wearedevs.net/obfuscator" in s or "prometheus" in s
            or bool(dispatcher(_desugar_compound(src))))


class _Halt(BaseException):
    def __init__(self, env, node, pc):
        self.env, self.node, self.pc = env, node, pc


def _efind(env, name):
    e = env
    while e is not None:
        if name in e.vars:
            return e.vars[name]
        e = e.parent
    return None


# ---- 캡처: 로더 정적실행 → 디스패치 직전 halt → 인터프리터 env/구조 식별 ----

def _capture(src: str):
    """(it, while_env, body, entry_pc, names) | None.

    names = dict(PC,ARGS,UPV,regs[34],reg_idx{name->id},heap,Xget,helpers{ids})."""
    info = dispatcher(src)
    if not info or "regs" not in info:
        return None
    PC, ARGS, UPV, Q = info["args"]
    regs = info["regs"]

    from vm_eval import Interp, Env
    it = Interp(src, max_steps=400_000_000)
    ow = it.exec_while

    def tw(n, env):
        if (n.start_byte == info["offset"]
                and env.get(PC) is not None
                and isinstance(env.get(PC), (int, float))):
            raise _Halt(env, n, env.get(PC))
        return ow(n, env)

    it.exec_while = tw
    root = next(iter(it.ctx.walk()))
    env = Env()
    env.vars["_ENV"] = it.G
    env.declare("...", [])
    cap = None
    try:
        it.exec_block(root, env)
    except _Halt as h:
        cap = h
    except Exception:
        pass
    if cap is None:
        return None
    it.exec_while = ow
    while_env = cap.env
    body = it.ctx.first_child(cap.node, "block")
    # 헬퍼: 클로저 env 의 LuaFunction 들(상수 getter X + closure-maker + allocator/
    # refcount). 이들은 단일실행 때 '실제 실행'해도 안전(서브함수 발견·상수 복원).
    helper_ids = set()
    Xget = None
    e = while_env
    candidates = {}
    while e is not None:
        for k, v in e.vars.items():
            if isinstance(v, _LuaFunction) and k not in candidates:
                candidates[k] = v
        e = e.parent
    for k, v in candidates.items():
        helper_ids.add(id(v))
    # 상수 getter X = `function(X)return b[X-NUM]end` 형태(단일 param, b[param-off]).
    for k, v in candidates.items():
        if len(getattr(v, "params", [])) == 1:
            try:
                bt = it.txt(v.body)
            except Exception:
                bt = ""
            if re.search(r"return \w+\[\w+-", bt) or re.search(r"\w+\[\w+\+?-?\d", bt):
                Xget = v
                break
    # heap 변수(클로저 캡처 셀 테이블) = 디스패치 본문에서 `<v>[<reg>]=` 로 대입되는
    # 빈 테이블(클로저 env 의 빈 LuaTable). 이름만 잡아두면 분류에서 씀.
    heap = None
    e = while_env
    while e is not None and heap is None:
        for k, v in e.vars.items():
            if (isinstance(v, _LuaTable) and k not in (PC, ARGS, UPV, Q)
                    and k not in regs and re.search(rf"\b{k}\[", it.txt(body))):
                heap = k
                break
        e = e.parent
    names = dict(PC=PC, ARGS=ARGS, UPV=UPV, Q=Q, regs=regs,
                 reg_idx={r: i for i, r in enumerate(regs)},
                 heap=heap, Xget=Xget, helpers=helper_ids)
    return it, while_env, body, int(cap.pc), names


# ---- 리프 단일실행: 문장 경계로 프리미티브 기록 → base op 분류 ----

def _run_leaf(it, while_env, body, names, pc, force=False):
    """pc 에서 한 리프 정적 단일실행. (final_h, crashed, stmts, subs).

    stmts = [(text, [prims])]  per-statement primitive 로그.
    subs = 이 리프가 만든 서브함수 funcid 리스트(closure-maker 호출에서 관찰)."""
    import vm_eval
    import vm_classify
    from vm_eval import Interp, Env, _Return
    PC, ARGS, UPV, Q = names["PC"], names["ARGS"], names["UPV"], names["Q"]
    regs, ridx = names["regs"], names["reg_idx"]
    rset = set(regs)
    Xget, helpers, heap = names["Xget"], names["helpers"], names["heap"]
    o_index, o_set, o_cv = Interp._index, Interp._setindex, Interp.call_value
    o_num, o_eval, o_assign, o_stmt = (vm_eval._num, Interp.eval, Interp.assign,
                                       Interp.exec_stmt)
    stmts = []
    cur = [None]
    subs = []
    mute = [0]            # 헬퍼 실행 중에는 기록 정지(헬퍼 내부문장 오염 방지)

    def prim(*p):
        if cur[0] is not None and not mute[0]:
            cur[0][1].append(p)

    class _RN(float):
        """_num(Rec) 결과: 산술은 binop 기록 후 또 _RN(0.0), 비교는 ncmp 기록+force."""
        __slots__ = ()

        def __new__(cls):
            return float.__new__(cls, 0.0)

        def _a(s, o, op):
            prim("binop", op, "REC" if isinstance(o, (_RN, _Rec)) else o)
            return _RN()

        def __add__(s, o): return s._a(o, "+")
        def __radd__(s, o): return s._a(o, "+")
        def __sub__(s, o): return s._a(o, "-")
        def __rsub__(s, o): return s._a(o, "-")
        def __mul__(s, o): return s._a(o, "*")
        def __rmul__(s, o): return s._a(o, "*")
        def __truediv__(s, o): return s._a(o, "/")
        def __rtruediv__(s, o): return s._a(o, "/")
        def __mod__(s, o): return s._a(o, "%")
        def __pow__(s, o): return s._a(o, "^")
        def __floordiv__(s, o): return s._a(o, "/")
        def __neg__(s):
            prim("unop", "-"); return _RN()

        def __lt__(s, o): prim("ncmp", "<"); return force
        def __le__(s, o): prim("ncmp", "<="); return force
        def __gt__(s, o): prim("ncmp", ">"); return force
        def __ge__(s, o): prim("ncmp", ">="); return force

    def _tag(v):
        if isinstance(v, (_Rec, _RN)):
            return "REC"
        if isinstance(v, bool):
            return ("bool", v)
        if isinstance(v, _LuaTable):
            return "TAB"
        if isinstance(v, _LuaFunction):
            return "FN"
        if isinstance(v, (int, float)):
            return ("num", v)
        if isinstance(v, str):
            return ("str", v)
        if v is None:
            return "NIL"
        return "?"

    def _stmt(self, n, env):
        if mute[0]:                      # 헬퍼 내부 문장은 리프 op 로 안 셈
            return o_stmt(self, n, env)
        if n.type in ("assignment_statement", "function_call",
                      "variable_declaration"):
            prev = cur[0]
            # 대입 타겟의 bracket base(heap store 식별용)
            tgt = None
            if n.type == "assignment_statement":
                vl = self.ctx.first_child(n, "variable_list")
                if vl is not None:
                    t0 = self.ctx.named_children(vl)[0]
                    if t0.type == "bracket_index_expression":
                        tgt = self.txt(self.ctx.named_children(t0)[0])
            cur[0] = (self.txt(n)[:120], [], tgt)
            try:
                return o_stmt(self, n, env)
            finally:
                if cur[0] is not None:
                    stmts.append(cur[0])
                cur[0] = prev
        return o_stmt(self, n, env)

    def _eval(self, n, env):
        if n.type == "identifier":
            nm = self.txt(n)
            if nm in rset:
                prim("rd_reg", ridx[nm])
            elif nm == PC:
                prim("rd_h",)
            elif nm == UPV:
                prim("rd_upv",)
            elif nm == ARGS:
                prim("rd_args",)
        return o_eval(self, n, env)

    def _assign(self, target, val, env):
        if target.type == "identifier":
            nm = self.txt(target)
            if nm in rset:
                prim("wr_reg", ridx[nm], _tag(val))
            elif nm == PC:
                prim("wr_h", _tag(val))
        return o_assign(self, target, val, env)

    def _index(self, base, key):
        if isinstance(base, _LuaTable) and base is it.G:
            # 동적 전역 접근(키가 불투명 레지스터)은 "REC" 로 정규화(JSON 안전).
            prim("rd_glob", key if isinstance(key, (str, int, float)) else "REC")
            return o_index(self, base, key)
        if isinstance(base, _Rec):
            prim("index", key if not isinstance(key, _Rec) else "REC")
            return _REC
        return o_index(self, base, key)

    def _setindex(self, base, key, val):
        if isinstance(base, _Rec):
            prim("setindex", key if not isinstance(key, _Rec) else "REC")
            return
        return o_set(self, base, key, val)

    def _cv(self, fn, args):
        if fn is Xget:                       # 상수 getter (상수 복원)
            return o_cv(self, fn, args)
        if id(fn) in helpers:
            # closure-maker/allocator/refcount 헬퍼: funcid 캡처 후 **실행**(pc 계산이
            # allocator 결과에 의존). 단 실행 중 기록은 mute(헬퍼 내부문장 오염 방지).
            if args and isinstance(args[0], (int, float)):
                subs.append(int(args[0]))
                prim("closure", int(args[0]))
            mute[0] += 1
            try:
                return o_cv(self, fn, args)
            except Exception:
                return [_REC]
            finally:
                mute[0] -= 1
        prim("call", len(args))
        return [_REC]

    def _pn(v):
        return _RN() if isinstance(v, _Rec) else o_num(v)

    Interp.eval = _eval
    Interp.assign = _assign
    Interp.exec_stmt = _stmt
    try:
        with vm_classify.proxy_patches(index=_index, setindex=_setindex, call=_cv,
                                       num=_pn,
                                       eq=vm_classify.rec_eq(vm_eval._lua_eq,
                                                             [], force)):
            env = Env(while_env)
            env.declare(PC, pc)
            env.declare(ARGS, _REC)
            env.declare(UPV, _REC)
            env.declare(Q, _REC)
            for r in regs:
                env.declare(r, _REC)
            crashed = False
            try:
                it.exec_block(body, env)
            except _Return:
                pass
            except Exception as ex:
                crashed = repr(ex)[:60]
            fh = env.get(PC)
    finally:
        Interp.eval = o_eval
        Interp.assign = o_assign
        Interp.exec_stmt = o_stmt
    return fh, crashed, stmts, subs


# ---- 문장 → base op 분류 ----

_HEAP_ID = 1000      # heap-cell pseudo register base (충돌 회피)
_H_REG = 90          # PC 레지스터(h)가 스크래치로 쓰일 때의 가상 register id


def _classify_stmt(text, prims, tgt, heapname):
    """한 문장의 프리미티브 → base op 튜플 | None. (제어 h-write 는 None).

    h(PC)는 리프 안에서 범용 스크래치 레지스터로도 쓰인다(`h=b[i]`,`i=h(O)`).
    rd_h/wr_h 를 가상 register _H_REG 로 다뤄 callee/dataflow 를 정확히 잡는다."""
    reads = []
    for p in prims:
        if p[0] == "rd_reg":
            reads.append(p[1])
        elif p[0] == "rd_h":
            reads.append(_H_REG)
    glob = next((p[1] for p in prims if p[0] == "rd_glob"), None)
    binop = next((p for p in prims if p[0] == "binop"), None)
    unop = next((p for p in prims if p[0] == "unop"), None)
    callp = next((p for p in prims if p[0] == "call"), None)
    ncall = sum(1 for p in prims if p[0] == "call")
    closure = next((p[1] for p in prims if p[0] == "closure"), None)
    setidx = next((p for p in prims if p[0] == "setindex"), None)
    index = next((p for p in prims if p[0] == "index"), None)
    wr = next((p for p in prims if p[0] == "wr_reg"), None)
    wr_h = next((p for p in prims if p[0] == "wr_h"), None)
    dest = wr[1] if wr else (_H_REG if wr_h else None)
    tag = wr[2] if wr else (wr_h[1] if (wr_h and len(wr_h) > 1) else None)

    # heap-cell store: w[reg]=v  (setindex 안 잡힘 = 실제 테이블). reads=[v, key]
    if tgt == heapname and setidx is None and wr is None:
        if len(reads) >= 1:
            return ("SETHEAP", reads[-1], reads[0])    # cell key, value
        return None

    # 동적/레지스터 테이블 store: O[k]=v  (setidx 잡힘). reads=[v, table, key?]
    if setidx is not None:
        if len(reads) >= 3:
            return ("SETTABLE", reads[1], reads[2], reads[0])    # t, k, v
        if len(reads) == 2:
            key = setidx[1]
            if isinstance(key, str):
                return ("SETTABLE_K", reads[1], reads[0], key)   # t, v, const k
            return ("SETTABLE", reads[1], None, reads[0])
        return None

    # 호출: call prim 의 인자수(정확)로 args/callee 분리. reads = [...callee, args].
    if ncall:
        nargs = callp[1] if (callp and len(callp) > 1) else max(0, len(reads) - 1)
        nargs = min(nargs, max(0, len(reads) - 1))
        args = reads[len(reads) - nargs:] if nargs else []
        callee = reads[len(reads) - nargs - 1] if len(reads) > nargs else (
            reads[0] if reads else 0)
        return ("CALL", callee, args, dest)     # dest=None → 결과 미사용

    if dest is None:
        return None
    # 전역 읽기 (값이 실제 stdlib 함수면 tag=FN 이지만 CLOSURE 아님 — glob 우선)
    if isinstance(glob, str) and glob != "REC":
        return ("GETGLOBAL", dest, glob)
    if glob is not None:                      # 동적 전역(불투명 키) — opaque MOVE
        return ("MOVE", dest, reads[0]) if reads else None
    # closure (closure-maker 호출에서 관찰된 prim 으로만 판정)
    if closure is not None:
        return ("CLOSURE", dest, closure)
    # 산술
    if binop is not None:
        op, other = binop[1], binop[2]
        if other == "REC" and len(reads) >= 2:
            return ("BINOP", dest, reads[0], reads[1], op)
        if reads:
            return ("BINOP_KC", dest, reads[0], other, op)
        return None
    if unop is not None:
        return ("UNOP", dest, reads[0] if reads else None, unop[1])
    # 테이블 인덱스: reg[reg] 또는 reg[const]
    if index is not None:
        if isinstance(index[1], str) and len(reads) >= 1:
            return ("GETTABLE_K", dest, reads[0], index[1])
        if len(reads) >= 2:
            return ("GETTABLE", dest, reads[0], reads[1])
        return None
    if len(reads) >= 2 and not isinstance(tag, tuple):    # reg[reg] (real table)
        return ("GETTABLE", dest, reads[0], reads[1])
    # 상수 / move / nil / bool / table
    if tag == "REC" and len(reads) == 1:
        return ("MOVE", dest, reads[0])
    if isinstance(tag, tuple) and tag[0] == "str":
        return ("LOADK", dest, tag[1])
    if isinstance(tag, tuple) and tag[0] == "num":
        return ("LOADK", dest, tag[1])
    if isinstance(tag, tuple) and tag[0] == "bool":
        return ("LOADBOOL", dest, tag[1])
    if tag == "TAB":
        return ("NEWTABLE", dest)
    if tag == "NIL":
        return ("LOADNIL", dest)
    if tag == "REC":
        return None        # 소스불명 REC store
    return None


def _leaf_branch(stmts):
    """분기 리프의 조건 기술자 추출. ('cmp',reg|None,const) | ('ncmp',op) |
    ('truthy', reg) | None. 마지막 제어 h-write 문장에서 cond 레지스터를 본다."""
    # 비교 프리미티브가 있으면 그걸로
    for text, prims, _t in stmts:
        for p in prims:
            if p[0] == "ncmp":
                return ("ncmp", p[1])
    # 제어 h-write(`h = cond and L1 or L2`) → cond = 그 문장의 첫 rd_reg
    for text, prims, _t in reversed(stmts):
        if any(p[0] == "wr_h" for p in prims):
            rr = [p[1] for p in prims if p[0] == "rd_reg"]
            if rr and ("and" in text or "or" in text):
                return ("truthy", rr[0])
    return None


# ---- CFG walk ----

def _walk(it, while_env, body, names, entry):
    leaders, stack = {}, [entry]
    subs_all = set()
    while stack:
        pc = stack.pop()
        if pc in leaders:
            continue
        fh0, c0, st0, subs0 = _run_leaf(it, while_env, body, names, pc, False)
        for s in subs0:
            subs_all.add(s)
        if c0:
            leaders[pc] = ("crash", [], st0)
            continue
        if fh0 is None:
            leaders[pc] = ("ret", [], st0)
            continue
        if not isinstance(fh0, (int, float)):
            leaders[pc] = ("comp", [], st0)
            continue
        fh1, _c1, _s1, _u1 = _run_leaf(it, while_env, body, names, pc, True)
        succ = [int(fh0)]
        if isinstance(fh1, (int, float)) and int(fh1) != int(fh0):
            succ.append(int(fh1))
        leaders[pc] = ("ok", succ, st0)
        for s in succ:
            stack.append(s)
        if len(leaders) > 60000:
            break
    return leaders, subs_all


# ---- IR 빌드 ----

def _reg(v):
    return int(v) if isinstance(v, (int, float)) else 0


class _Builder:
    def __init__(self, it, while_env, body, names):
        self.it, self.while_env, self.body, self.names = (it, while_env, body,
                                                          names)
        self.funcs = []
        self.fn_ctr = [0]
        self.seen = {}        # entry_pc -> fid

    def build_func(self, entry, fid, params=0):
        if entry in self.seen:
            return self.seen[entry]
        self.seen[entry] = fid
        rec = {"id": fid, "name": fid, "params": params, "start": 0,
               "upvals": [], "instructions": []}
        self.funcs.append(rec)
        leaders, subs = _walk(self.it, self.while_env, self.body, self.names,
                              entry)
        # 발견된 서브함수 빌드
        for sub in sorted(subs):
            if sub not in self.seen:
                self.fn_ctr[0] += 1
                self.build_func(sub, f"F{self.fn_ctr[0]}")
        rec["instructions"] = self._emit(leaders)
        rec["start"] = entry * 100          # entry pc 가 최소가 아님(Prometheus)
        return fid

    def _emit(self, leaders):
        order = sorted(leaders)
        pcmap = {pc: pc * 100 for pc in order}
        insns = []
        heap = self.names["heap"]

        def nd(kind, a=0, b=0, c=0, **kw):
            d = {"pc": 0, "op": 0, "kind": kind, "a": a, "b": b, "c": c}
            d.update(kw)
            return d

        for lpc in order:
            status, succ, stmts = leaders[lpc]
            term = (status == "ret")     # status 는 "ok"/"ret"/"crash"/"comp"
            base = pcmap[lpc]
            seq = []
            scratch = [600]    # per-leaf consecutive-arg slots for CALL lowering
            for text, prims, tgt in stmts:
                if all(p[0] in ("wr_h", "rd_h", "rd_reg") for p in prims):
                    continue    # 순수 제어 h-write (분기/점프) — CFG 가 처리
                op = _classify_stmt(text, prims, tgt, heap)
                if op is None:
                    continue
                for n in self._lower(nd, op, scratch):
                    seq.append(n)
            if len(succ) == 2:
                br = _leaf_branch(stmts)
                seq.append(self._cond(nd, br))
            if term:
                seq.append(nd("RETURN", a=0, b=1))
            if not seq:
                seq.append(nd("NOP"))
            self._wire(seq, base, pcmap, succ, term)
            insns.extend(seq)
        return insns

    def _lower(self, nd, op, scratch):
        """base op → IR 노드 리스트. (대부분 단일 노드; CALL 은 인자정렬 MOVE 동반)."""
        k = op[0]
        if k == "LOADK":
            return [nd("LOADK", a=_reg(op[1]), const=op[2])]
        if k == "LOADBOOL":
            return [nd("LOADBOOL", a=_reg(op[1]), b=1 if op[2] else 0)]
        if k == "LOADNIL":
            return [nd("LOADNIL", a=_reg(op[1]))]
        if k == "MOVE":
            return [nd("MOVE", a=_reg(op[1]), b=_reg(op[2]))]
        if k == "NEWTABLE":
            return [nd("NEWTABLE", a=_reg(op[1]))]
        if k == "GETGLOBAL":
            return [nd("GETGLOBAL", a=_reg(op[1]), const=op[2])]
        if k == "GETTABLE":
            return [nd("GETTABLE", a=_reg(op[1]), b=_reg(op[2]), c=_reg(op[3]))]
        if k == "GETTABLE_K":
            return [nd("GETTABLE_K", a=_reg(op[1]), b=_reg(op[2]), c=0,
                       const=op[3])]
        if k == "SETTABLE":
            if op[2] is None:
                return [nd("SETTABLE", a=_reg(op[1]), b=0, c=_reg(op[3]))]
            return [nd("SETTABLE", a=_reg(op[1]), b=_reg(op[2]), c=_reg(op[3]))]
        if k == "SETTABLE_K":
            return [nd("SETTABLE_K", a=_reg(op[1]), b=_reg(op[2]), c=0,
                       const=op[3])]
        if k == "SETHEAP":
            return [nd("SETTABLE", a=_HEAP_ID, b=_reg(op[1]), c=_reg(op[2]))]
        if k == "BINOP":
            return [nd("BINOP", a=_reg(op[1]), b=_reg(op[2]), c=_reg(op[3]),
                       opstr=op[4])]
        if k == "BINOP_KC":
            return [nd("BINOP_KC", a=_reg(op[1]), b=_reg(op[2]), c=0,
                       const=op[3], opstr=op[4])]
        if k == "UNOP":
            return [nd("UNOP", a=_reg(op[1]),
                       b=_reg(op[2]) if op[2] is not None else 0, opstr=op[3])]
        if k == "CALL":
            # ("CALL", callee, args_list, dest). Prometheus 레지스터는 비연속이라
            # callee/args 를 연속 스크래치 슬롯으로 MOVE 후 표준 CALL(R[A](R[A+1..])).
            # 백엔드 copyprop 이 MOVE 를 인라인 → 깔끔한 호출식으로 복원.
            _ck, callee, args, dest = op
            base = scratch[0]
            scratch[0] += len(args) + 2
            seq = [nd("MOVE", a=base, b=_reg(callee))]
            for i, ar in enumerate(args):
                seq.append(nd("MOVE", a=base + 1 + i, b=_reg(ar)))
            hasres = dest is not None
            seq.append(nd("CALL", a=base, b=len(args) + 1,
                          c=(2 if hasres else 1)))
            if hasres:
                seq.append(nd("MOVE", a=_reg(dest), b=base))
            return seq
        if k == "CLOSURE":
            fb = 0
            if op[2] is not None and op[2] in self.seen:
                fid = self.seen[op[2]]
                fb = int(fid[1:]) if fid.startswith("F") else 0
            return [nd("CLOSURE", a=_reg(op[1]), b=fb)]
        return []

    def _cond(self, nd, br):
        if br and br[0] == "cmp":
            return nd("COND", a=_reg(br[1]), c=0, branch=True,
                      cond="{A} == {KC}", constC=br[2])
        if br and br[0] == "ncmp":
            return nd("COND", a=0, c=0, branch=True, cond="{A} %s 0" % br[1])
        if br and br[0] == "truthy":
            return nd("COND", a=_reg(br[1]), c=0, branch=True, cond="{A}")
        return nd("COND", a=0, c=0, branch=True, cond="{A} ~= nil")

    def _wire(self, seq, base, pcmap, succ, term):
        for idx, n in enumerate(seq):
            n["pc"] = base + idx
        for idx, n in enumerate(seq):
            if idx < len(seq) - 1:
                n["succ"] = [base + idx + 1]
            elif n["kind"] == "RETURN":
                n["succ"] = []
            elif n.get("branch") and len(succ) == 2:
                n["succ"] = [pcmap.get(succ[1], -1), pcmap.get(succ[0], -1)]
            else:
                n["succ"] = [pcmap.get(succ[0], -1)] if succ else []


# Record modeled calls separately from the library operations used to decode constants.
_MACHINERY = {
    "setmetatable", "getmetatable", "newproxy", "select", "pcall", "xpcall",
    "rawget", "rawset", "rawequal", "rawlen", "type", "next", "pairs", "ipairs",
    "unpack", "tonumber", "tostring", "error", "assert", "string", "table",
    "math", "os", "io", "coroutine", "bit", "bit32", "getfenv", "setfenv",
    "_G", "_ENV", "collectgarbage", "require", "loadstring", "load", "print",
}


# Roblox/executor 루트 전역(샌드박스에 없음) — recording proxy 로 제공해 메서드 체인
# (`game:GetService("X"):Method()`)이 진행되며 호출이 기록되게 한다. VM 머신러리는
# 이 이름들을 안 쓰므로 nil 체크에 영향 없음(curated set 만 proxy 화 = 안전).
_RBX_GLOBALS = [
    "game", "Game", "workspace", "Workspace", "script", "shared", "plugin",
    "Enum", "Instance", "Vector3", "Vector2", "CFrame", "Color3", "UDim", "UDim2",
    "BrickColor", "Ray", "Region3", "TweenInfo", "NumberSequence", "ColorSequence",
    "getgenv", "getrenv", "getfenv", "getreg", "getgc", "hookfunction",
    "hookmetamethod", "getrawmetatable", "setreadonly", "make_writeable",
    "syn", "fluxus", "identifyexecutor", "request", "http_request", "readfile",
    "writefile", "isfile", "listfiles", "queue_on_teleport", "firetouchinterest",
    "fireclickdetector", "getconnections", "getnilinstances", "getsenv",
    "cloneref", "gethui", "setclipboard", "task", "Drawing", "debug",
]


def _harvest(src: str):
    """샌드박스 forward 실행 → 페이로드의 output 성/외부 전역호출을 concrete 인자와
    함께 순서대로 기록. [(name, [args])] | None.

    - VM 머신러리/순수디코드는 실제 실행(상수 materialize).
    - print 및 machinery 아닌 전역 호출을 기록(페이로드 행위).
    - Roblox 루트 전역은 recording proxy → 메서드 체인/서비스 호출을 경로째 기록.
    부작용(파일/네트워크/화면)은 샌드박스라 실제로 일어나지 않는다."""
    out = {"calls": []}

    def go():
        from vm_eval import Interp, Env, _Return, LuaTable, LuaFunction
        it = Interp(src, max_steps=200_000_000)

        def conv(x):
            if isinstance(x, _RbxProxy):
                return x.rbx_path
            if isinstance(x, float) and float(x).is_integer():
                return int(x)
            if isinstance(x, (int, float, str, bool)) or x is None:
                return x
            if isinstance(x, LuaTable):
                return "<table>"
            if isinstance(x, LuaFunction) or callable(x):
                return "<function>"
            return "<%s>" % type(x).__name__

        def make_proxy(path):
            t = _RbxProxy()
            t.rbx_path = path
            m = LuaTable()

            def _idx(base, key):
                return make_proxy("%s.%s" % (path, key))

            def _call(*a):
                real = list(a[1:])          # a[0]=self(proxy=콜 대상)
                method = False
                if (real and isinstance(real[0], _RbxProxy)
                        and path.startswith(real[0].rbx_path + ".")):
                    real = real[1:]         # 메서드 self(game:GetService) 드롭
                    method = True
                out["calls"].append((path, [conv(x) for x in real], method))
                return make_proxy(path + "()")

            m.set("__index", _idx)
            m.set("__call", _call)
            t.meta = m
            return t

        for g in _RBX_GLOBALS:
            if it.G.get(g) is None:
                it.G.set(g, make_proxy(g))

        gmap = {}                       # id(global fn) -> name (역참조)
        for k, v in list(it.G.hash.items()):
            if isinstance(v, LuaFunction) or callable(v):
                gmap[id(v)] = k
        ocv = it.call_value

        def hook(fn, args):
            nm = gmap.get(id(fn))
            if nm == "print" or (nm and nm not in _MACHINERY):
                out["calls"].append((nm, [conv(a) for a in args], False))
            return ocv(fn, args)

        it.call_value = hook
        root = next(iter(it.ctx.walk()))
        env = Env()
        env.vars["_ENV"] = it.G
        env.declare("...", [])
        try:
            it.exec_block(root, env)
        except (_Return, Exception):
            pass                        # 부분 harvest 도 유용

    import vm_classify
    vm_classify.big_stack_thread(go)
    return out["calls"] or None


class _RbxProxy(_LuaTable):          # Roblox 전역 recording proxy(경로 태깅)
    __slots__ = ("rbx_path",)


def _trace_ir(calls) -> dict:
    """harvest 한 (name,args) 호출열 → 깨끗한 선형 IR(공용 백엔드가 그대로 렌더).
    각 호출 = GETGLOBAL name + LOADK args + CALL. 스칼라 인자는 리터럴, 그 외는 nil."""
    insns = []
    pc = [0]

    def nd(kind, **kw):
        d = {"pc": pc[0], "op": 0, "kind": kind, "a": 0, "b": 0, "c": 0}
        d.update(kw)
        d["succ"] = [pc[0] + 1]
        pc[0] += 1
        return d

    for entry in calls:
        name, args = entry[0], entry[1]
        base = 700
        # callee: 점(.) 있는 경로(Roblox 메서드/필드 체인)든 단순 전역이든 GETGLOBAL
        # const 가 verbatim 렌더되어 `game.GetService(...)`/`print(...)` 로 나온다.
        insns.append(nd("GETGLOBAL", a=base, const=name))
        for i, ar in enumerate(args):
            slot = base + 1 + i
            if isinstance(ar, str) and ar.startswith("<") and ar.endswith(">"):
                insns.append(nd("LOADNIL", a=slot))      # 불투명(테이블/함수 등)
            else:
                insns.append(nd("LOADK", a=slot, const=ar))
        insns.append(nd("CALL", a=base, b=len(args) + 1, c=1))
    if insns:
        insns[-1]["succ"] = []
        insns.append({"pc": pc[0], "op": 0, "kind": "RETURN", "a": 0, "b": 1,
                      "c": 0, "succ": []})
    return {"target": "prometheus", "constants": [None],
            "functions": [{"id": "main", "name": "main", "params": 0,
                           "start": 0, "upvals": [], "instructions": insns}]}


def _analyze(src, out):
    src = _desugar_compound(src)         # Luau `+=` 등 → 표준 Lua (파서 호환)
    # approach B: 먼저 샌드박스 harvest 로 실제 페이로드 행위(복호된 상수 포함) 복원.
    try:
        calls = _harvest(src)
    except Exception:
        calls = None
    if calls:
        out["ir"] = _trace_ir(calls)
        out["ir"]["observed_only"] = True
        out["harvested"] = True
        return
    cap = _capture(src)
    if cap is None:
        return
    it, while_env, body, entry, names = cap
    try:
        b = _Builder(it, while_env, body, names)
        b.build_func(entry, "main")
        if b.funcs and any(f["instructions"] for f in b.funcs):
            out["ir"] = {"target": "prometheus", "constants": [None],
                         "functions": b.funcs}
    except Exception:
        import traceback
        traceback.print_exc()


def to_ir(src: str) -> dict | None:
    """Prometheus / WeareDevs -> universal IR(디컴파일 가능). 실패 시 None."""
    info = dispatcher(src)
    if info and "opcodes" in info:
        return {"target": "prometheus", "dispatcher": info}
    if not _looks_prometheus(src):
        return None
    import vm_classify
    out = {}
    vm_classify.big_stack_thread(lambda: _analyze(src, out))
    return out.get("ir")


if __name__ == "__main__":
    import vm_frontends
    raise SystemExit(vm_frontends.cli_main("prometheus"))
