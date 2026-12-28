"""Extract IronBrew instructions and map supported handlers to the common IR."""
from __future__ import annotations

import re

from vm_eval import LuaTable as _LuaTable


class _Halt(BaseException):     # pcall 이 잡지 못하게 BaseException (디스패치는 pcall 안)
    def __init__(self, env, node):
        self.env = env
        self.node = node


class _RegT(_LuaTable):         # 레지스터 파일(읽기/쓰기 기록)
    pass


class _GlobT(_LuaTable):        # 글로벌/환경 테이블(읽기/쓰기 기록)
    pass


class _UpvalT(_LuaTable):       # upvalue 테이블(클로저 캡처값; 읽기/쓰기 기록)
    pass


def _looks_ironbrew(src: str) -> bool:
    s = src.lower()
    return ("ironbrew" in s or "aztupbrew" in s
            or "error in ironbrew script" in s)


def _is_proto(t) -> bool:
    return (isinstance(t, _LuaTable) and isinstance(t.get(1), _LuaTable)
            and isinstance(t.get(3), (int, float)))


# ---- 캡처: 로더 정적실행 → 디스패치 직전 halt → proto/변수역할 식별 ----

def _capture(src: str):
    """로더 정적실행 → 디스패치 진입에서 정지. (it, node, env, names) | None.

    names = dict(A=현재명령, F=명령배열, C=pc, OP=opcode, reg=레지스터, glob=글로벌).
    호출자가 큰 C-스택 스레드 안에서 부른다(로더가 깊게 재귀)."""
    m = re.search(r"while true do (\w+)=(\w+)\[(\w+)\];(\w+)=\1\[#\(", src)
    if not m:
        return None
    A, F, C, OP = m.groups()

    from vm_eval import Interp, Env
    it = Interp(src, max_steps=400_000_000)
    ow = it.exec_while

    def tw(n, env):
        t = it.txt(n).replace(" ", "")
        if f"{A}={F}[{C}]" in t and f"{OP}={A}[#(" in t:
            raise _Halt(env, n)
        return ow(n, env)

    it.exec_while = tw
    root = next(iter(it.ctx.walk()))
    env = Env()
    env.vars["_ENV"] = it.G
    env.declare("...", [])
    henv = node = None
    try:
        it.exec_block(root, env)
    except _Halt as h:
        node, henv = h.node, h.env
    except Exception:
        pass
    if henv is None:
        return None
    # 레지스터 = 현재명령/명령배열 제외 가장 많이 인덱싱된 테이블
    from collections import Counter
    tgt = Counter(re.findall(r"(\w+)\[", it.txt(node)))
    reg = next((n for n, _ in tgt.most_common() if n not in (A, F)), None)
    # 글로벌 = 값이 인터프리터 전역 테이블(it.G)인 변수
    glob = None
    e = henv
    while e is not None and glob is None:
        for k, val in e.vars.items():
            if val is it.G:
                glob = k
                break
        e = e.parent
    if reg is None or glob is None:
        return None
    return it, node, henv, dict(A=A, F=F, C=C, OP=OP, reg=reg, glob=glob)


def _env_get(env, name):
    e = env
    while e is not None:
        if name in e.vars:
            return e.vars[name]
        e = e.parent
    return None


# ---- 디스패치 한 step 단일실행(실제 명령배열 위) → base-op 관찰 ----

def _run_step(it, node, henv, names, cur_proto, pc, force=False, skip_ids=()):
    """pc 에서 한 (super)handler 정적 단일실행. (log, finalpc, crash, ret, protos).

    skip_ids: CLOSURE proto 캡처에서 제외할 proto id 집합(조상 proto — 자기참조/사이클
    방지). IB2 의 closure 빌더는 부모 proto 를 upvalue 로 끌고 다녀 단일실행 중 부모가
    builder 인자로 다시 보일 수 있으므로 조상은 무시해야 진짜 자식 proto 만 잡힌다."""
    import vm_eval
    import vm_classify
    from vm_eval import Interp, Env, _Return
    from vm_classify import Rec as _Rec, REC as _REC
    body = it.ctx.first_child(node, "block")
    log = []
    protos = []                 # CLOSURE 빌더에 넘어간 sub-proto 테이블(순서대로)
    o_index, o_set, o_cv = Interp._index, Interp._setindex, Interp.call_value

    class _RecNum(float):
        """_num(Rec) 결과. 산술은 ("binop",연산자,상대,반사) 기록 후 또 _RecNum,
        비교(<,<=,>,>=)는 cmp 기록 후 force 반환(숫자분기 양 successor 관찰).
        값은 0.0 이라 로더 산술에 무해. ==/~= 는 _num 안 거치고 rec_eq 가 처리."""
        __slots__ = ()

        def __new__(cls):
            return float.__new__(cls, 0.0)

        def _ar(self, o, op, refl=False):
            log.append(("binop", op, "REC" if isinstance(o, _RecNum) else o, refl))
            return _RecNum()

        def __add__(s, o): return s._ar(o, "+")
        def __radd__(s, o): return s._ar(o, "+", True)
        def __sub__(s, o): return s._ar(o, "-")
        def __rsub__(s, o): return s._ar(o, "-", True)
        def __mul__(s, o): return s._ar(o, "*")
        def __rmul__(s, o): return s._ar(o, "*", True)
        def __truediv__(s, o): return s._ar(o, "/")
        def __rtruediv__(s, o): return s._ar(o, "/", True)
        def __mod__(s, o): return s._ar(o, "%")
        def __rmod__(s, o): return s._ar(o, "%", True)
        def __pow__(s, o): return s._ar(o, "^")
        def __rpow__(s, o): return s._ar(o, "^", True)
        def __floordiv__(s, o): return s._ar(o, "/")
        def __neg__(s):
            log.append(("unop", "-")); return _RecNum()

        def _cmp(s, o, op):
            log.append(("ncmp", op, "REC" if isinstance(o, _RecNum) else o))
            return force

        def __lt__(s, o): return s._cmp(o, "<")
        def __le__(s, o): return s._cmp(o, "<=")
        def __gt__(s, o): return s._cmp(o, ">")
        def __ge__(s, o): return s._cmp(o, ">=")

    def _v(val):
        return "REC" if isinstance(val, (_Rec, _RecNum)) else val

    def _index(self, base, key):
        if isinstance(base, _RegT):
            log.append(("rd_reg", key)); return _REC
        if isinstance(base, _GlobT):
            log.append(("rd_glob", key)); return _REC
        if isinstance(base, _UpvalT):
            log.append(("rd_upval", key)); return _REC
        if isinstance(base, _Rec):
            log.append(("index", key)); return _REC
        return o_index(self, base, key)

    def _setindex(self, base, key, val):
        if isinstance(base, _RegT):
            log.append(("wr_reg", key, _v(val))); return
        if isinstance(base, _GlobT):
            log.append(("wr_glob", key, _v(val))); return
        if isinstance(base, _UpvalT):
            log.append(("wr_upval", key, _v(val))); return
        if isinstance(base, _Rec):
            log.append(("setindex", key, _v(val))); return
        return o_set(self, base, key, val)

    def _cv(self, fn, args):
        if isinstance(fn, _RegT):
            log.append(("wr_reg", args[0], _v(args[1]) if len(args) > 1 else None))
            return []
        if isinstance(fn, _Rec):
            log.append(("call", [_v(a) for a in args])); return [_REC]
        if (args and _is_proto(args[0]) and id(args[0]) not in skip_ids
                and args[0] is not cur_proto):        # 클로저 빌더 — 자식 proto 캡처
            from vm_eval import LuaFunction
            if "upval" not in names and isinstance(fn, LuaFunction) \
                    and len(fn.params) >= 2:          # 러너 2번째 param = upvalue 변수
                names["upval"] = fn.params[1]
            # upvalue 바인딩 복원: 클로저의 upvalue 테이블(args[1], setmetatable __index
            # 가 부모 reg/upval 로 위임)을 인덱싱해보면 부모의 recording proxy 가 반응 →
            # 자식 upvalue k 가 부모의 reg[idx]/upval[idx] 중 무엇인지 관찰.
            upbind = []
            ct = args[1] if len(args) > 1 else None
            if isinstance(ct, _LuaTable) and ct.meta is not None:
                for k in range(0, 64):        # upvalue 인덱스 0-based(UPV[I-1])
                    mark = len(log)
                    try:
                        self._index(ct, k)    # __index → 부모 reg[idx]/upval[idx] proxy
                    except Exception:
                        del log[mark:]; break
                    b = next((e for e in log[mark:]
                              if e[0] in ("rd_reg", "rd_upval")), None)
                    del log[mark:]                # 프로브 로그 제거(실제 로그 오염 방지)
                    if b is None:
                        break
                    upbind.append(("reg" if b[0] == "rd_reg" else "upval",
                                   _reg(b[1])))
            protos.append((args[0], upbind))
        try:
            return o_cv(self, fn, args)              # 실제 stdlib 호출은 그대로
        except Exception:                            # table.insert(Rec) 등 불투명값
            log.append(("fcall", fn))                # 연산은 크래시 → 불투명 결과로 흡수
            return [_REC]                            # (블록 전체 유실 방지)

    _orig_num = vm_eval._num

    def _pn(v):                          # _num(Rec)=_RecNum(산술/비교 관찰), 나머지는 원본
        return _RecNum() if isinstance(v, _Rec) else _orig_num(v)

    _pe = vm_classify.rec_eq(vm_eval._lua_eq, log, force)
    with vm_classify.proxy_patches(index=_index, setindex=_setindex, call=_cv,
                                   num=_pn, eq=_pe):
        env = Env(henv)
        env.declare(names["C"], pc)
        env.declare(names["F"], cur_proto.get(1))     # 명령배열 = 이 proto 의 것
        env.declare(names["reg"], _RegT())
        env.declare(names["glob"], _GlobT())
        if names.get("protos"):                       # sub-proto 의 자식 proto 테이블
            env.declare(names["protos"], cur_proto.get(2))
        if names.get("numparams"):                    # VARARG/top 계산용 파라미터수
            env.declare(names["numparams"], cur_proto.get(3))
        if names.get("upval"):                        # 클로저 upvalue 테이블(GETUPVAL 관찰)
            env.declare(names["upval"], _UpvalT())
        crash = ret = False
        try:
            it.exec_block(body, env)
        except _Return:
            ret = True
        except Exception:
            crash = True
        finalpc = env.get(names["C"])
    return log, finalpc, crash, ret, protos


def _walk(it, node, henv, names, cur_proto, skip_ids=()):
    """entry(pc 1)부터 CFG walk. {pc: (term, succ, log, protos)}."""
    N = cur_proto.get(1).length()
    leaders, stack = {}, [1]
    while stack:
        pc = stack.pop()
        if pc in leaders or not (1 <= pc <= N):
            continue
        log0, fpc0, crash0, ret0, protos = _run_step(
            it, node, henv, names, cur_proto, pc, False, skip_ids)
        if ret0:
            leaders[pc] = (True, [], log0, protos); continue
        if crash0 or fpc0 is None:
            leaders[pc] = (False, [], log0, protos); continue
        _l1, fpc1, _c1, _r1, _p1 = _run_step(
            it, node, henv, names, cur_proto, pc, True, skip_ids)
        if fpc1 is not None and int(fpc1) != int(fpc0):    # 조건 분기 → 2 successor
            succ = [int(fpc0), int(fpc1)]
        else:
            succ = [int(fpc0)]
        leaders[pc] = (False, succ, log0, protos)
        for s in succ:
            if 1 <= s <= N:
                stack.append(s)
    return leaders


# ---- base-op 그룹핑: 프리미티브 로그 → base op 리스트 + 분기상수 ----

def _detect_for(log):
    """숫자 for 블록 탐지 → ("FORLOOP"|"FORPREP", base) | None.

    IB2 숫자 for 의 제어 레지스터는 연속배치(R[A]=index, R[A+1]=limit, R[A+2]=step,
    R[A+3]=body 에 보이는 루프변수). 두 핸들러 모두 step 부호검사 `step>0`(=ncmp vs 0)을
    가지며, FORLOOP 은 자기증분 `R[A]=R[A]+R[A+2]`(binop+ 후 같은 레지스터 wr) 가 있고
    FORPREP 은 없다. recording proxy 로그의 이 시그니처로 base 레지스터 A 를 복원한다."""
    if not any(t[0] == "ncmp" and t[2] == 0 for t in log):   # step 부호검사 없으면 아님
        return None
    reads = {_reg(t[1]) for t in log if t[0] == "rd_reg"}
    writes = [_reg(t[1]) for t in log if t[0] == "wr_reg"]

    def is_for(a):                               # 제어레지스터 연속배치 확인(오탐방지)
        return a >= 0 and a in reads and a + 1 in reads and a + 2 in reads

    for i, t in enumerate(log):                  # FORLOOP: 자기증분 R[A]=R[A]+R[A+2]
        if (t[0] == "binop" and t[1] == "+" and i + 1 < len(log)
                and log[i + 1][0] == "wr_reg" and is_for(_reg(log[i + 1][1]))):
            return ("FORLOOP", _reg(log[i + 1][1]))
    for w in writes:                             # FORPREP: loopvar=R[A+3], 증분 없음
        if is_for(w - 3):
            return ("FORPREP", w - 3)
    return None


def _call_ahead(log, i, N):
    """log[i]=callee read 로 시작하는 CALL 인지: 인자 read(rd_reg) 들을 건너뛰고
    'call' 토큰이 나오면 그 인덱스 반환, 아니면 None."""
    j = i + 1
    while j < N and log[j][0] == "rd_reg":
        j += 1
    return j if j < N and log[j][0] == "call" else None


def _binop_ahead(log, i, N):
    """log[i]=rd_reg 로 시작하는 산술(BINOP) 인지: 피연산자 read 들 뒤 'binop' 토큰이
    나오고 그 다음(여러 binop 후) wr_reg 면 (binop_idx, wr_idx) 반환, 아니면 None."""
    j = i
    while j < N and log[j][0] == "rd_reg":
        j += 1
    if j >= N or log[j][0] != "binop":
        return None
    bi = j
    while j < N and log[j][0] == "binop":     # %,^ 는 분해되어 여러 binop → 첫번째 사용
        j += 1
    return (bi, j) if j < N and log[j][0] == "wr_reg" else None


def _cmp_ahead(log, i, N):
    """log[i]=rd_reg 로 시작하는 비교(분기) 인지: 피연산자 read 들 뒤 cmp(==)/ncmp(<,>)
    토큰이 나오면 그 인덱스 반환, 아니면 None."""
    j = i
    while j < N and log[j][0] == "rd_reg":
        j += 1
    return j if j < N and log[j][0] in ("cmp", "ncmp") else None


def _group_ops(log):
    """프리미티브 로그 → (ops, branch). branch = 블록 종단 비교 기술자 | None:
       ("eq", reg, const)              : R[reg] == const  (같으면 taken)
       ("num", regA, opnd, op, b_reg)  : R[regA] op (R[opnd] | const)."""
    from vm_eval import LuaFunction
    ops, branch, i, N = [], None, 0, len(log)

    def tk(j):
        return log[j] if 0 <= j < N else (None,)

    while i < N:
        t0, t1, t2, t3 = tk(i), tk(i + 1), tk(i + 2), tk(i + 3)
        k0 = t0[0]
        if k0 == "cmp":                        # 단독 eq 비교(앞에 rd_reg 없음)
            branch = ("eq", None, t0[1]); i += 1
        elif k0 == "ncmp":                      # 단독 숫자 비교
            branch = ("num", None, t0[2], t0[1], t0[2] == "REC"); i += 1
        elif k0 == "rd_reg" and _cmp_ahead(log, i, N) is not None:
            j = _cmp_ahead(log, i, N)
            regs = [log[k][1] for k in range(i, j)]
            if log[j][0] == "cmp":              # R[A] == const (같으면 분기)
                branch = ("eq", regs[-1] if regs else None, log[j][1])
            elif regs:                           # ncmp: R[A] op R[B] | R[A] op const
                op, other = log[j][1], log[j][2]
                if other == "REC":               # 양쪽 레지스터(둘째 operand=R[B])
                    rb = regs[1] if len(regs) >= 2 else regs[0]
                    branch = ("num", regs[0], rb, op, True)
                else:                            # R[A] op const
                    branch = ("num", regs[0], other, op, False)
            i = j + 1
        elif k0 == "rd_glob" and t1[0] == "wr_reg":
            ops.append(("GETGLOBAL", t1[1], t0[1])); i += 2
        elif k0 == "rd_reg" and t1[0] == "wr_glob":
            ops.append(("SETGLOBAL", t0[1], t1[1])); i += 2
        elif k0 == "rd_upval" and t1[0] == "wr_reg":   # R[A] = upval[B]
            ops.append(("GETUPVAL", t1[1], t0[1])); i += 2
        elif k0 == "rd_reg" and t1[0] == "wr_upval":   # upval[B] = R[A]
            ops.append(("SETUPVAL", t0[1], t1[1])); i += 2
        elif (k0 == "rd_reg" and t1[0] == "wr_reg" and t1[2] == "REC"
              and t2[0] == "index" and t3[0] == "wr_reg"):
            ops.append(("SELF", t3[1], t0[1], t2[1])); i += 4    # R[A]=R[B]:K
        elif (k0 == "rd_reg" and t1[0] == "rd_reg" and t2[0] == "index"
              and t3[0] == "wr_reg"):
            ops.append(("GETTABLE", t3[1], t0[1], t1[1])); i += 4  # R[A]=R[B][R[C]]
        elif k0 == "rd_reg" and t1[0] == "index" and t2[0] == "wr_reg":
            ops.append(("GETTABLE_K", t2[1], t0[1], t1[1])); i += 3  # R[A]=R[B][K]
        elif k0 == "rd_reg" and _binop_ahead(log, i, N) is not None:
            bi, wi = _binop_ahead(log, i, N)
            regs = [log[k][1] for k in range(i, bi) if log[k][0] == "rd_reg"]
            op, other, refl = log[bi][1], log[bi][2], log[bi][3]
            dest = log[wi][1]
            if other == "REC" and len(regs) >= 2:        # R[a]=R[b] op R[c]
                ops.append(("BINOP", dest, regs[0], regs[1], op))
            elif regs and refl:                          # R[a]=K op R[b]
                ops.append(("BINOP_KB", dest, regs[0], other, op))
            elif regs:                                   # R[a]=R[b] op K
                ops.append(("BINOP_KC", dest, regs[0], other, op))
            i = wi + 1
        elif k0 == "unop" and t1[0] == "wr_reg":         # R[a] = -R[b] (단항)
            ops.append(("UNOP", t1[1], None, t0[1])); i += 2
        elif k0 == "rd_reg" and t1[0] == "unop" and t2[0] == "wr_reg":
            ops.append(("UNOP", t2[1], t0[1], t1[1])); i += 3
        elif k0 == "rd_reg" and _call_ahead(log, i, N) is not None:
            # R[A](args): callee read, 그 뒤 인자 read(unpack 인자는 안 보임), call.
            j = _call_ahead(log, i, N)
            nargs = len(log[j][1])             # call args 길이 = 실제 인자수
            hasres = j + 1 < N and log[j + 1][0] == "wr_reg"
            ops.append(("CALL", t0[1], nargs, hasres))
            i = j + (2 if hasres else 1)
        elif (k0 == "rd_reg" and t1[0] == "rd_reg" and t2[0] == "setindex"
              and not (isinstance(t2[1], str) and t2[1] == "")):
            # R[T][K]=R[V]: RHS(값 R[V]) 먼저 평가 → rd V, 그 다음 테이블 rd T, setindex.
            key = t2[1]
            if isinstance(key, str):                   # 상수 키 → SETTABLE_K
                ops.append(("SETTABLE_K", t0[1], t1[1], key)); i += 3
            else:                                      # 동적 키는 키 read 가 더 있음
                ops.append(("SETTABLE", t1[1], None, t0[1])); i += 3
        elif k0 == "setindex":                         # 짝 못맞춘 setindex — 주석
            ops.append(("SETLIST",)); i += 1
        elif k0 == "rd_reg" and t1[0] == "wr_reg" and t1[2] == "REC":
            ops.append(("MOVE", t1[1], t0[1])); i += 2     # R[A]=R[B]
        elif k0 == "wr_reg":
            v = t0[2]
            if isinstance(v, bool):
                ops.append(("LOADBOOL", t0[1], v))
            elif isinstance(v, LuaFunction):
                ops.append(("CLOSURE", t0[1]))
            elif isinstance(v, _LuaTable):
                ops.append(("NEWTABLE", t0[1]))         # R[A]={}
            elif v == "REC":
                pass                                    # 소스없는 REC store — 무시
            else:
                ops.append(("LOADK", t0[1], v))
            i += 1
        else:
            i += 1                                       # 단독 rd_reg/fcall 등 — 무시
    return ops, branch


# ---- universal IR 빌드 ----

def _reg(v):
    if isinstance(v, float) and float(v).is_integer():
        return int(v)
    return int(v) if isinstance(v, (int, float)) else 0


def _cond_node(nd, branch):
    """branch 기술자 → 백엔드 COND 노드(분기 블록 종단). succ 는 호출자가 채움."""
    if branch and branch[0] == "eq":           # R[A] == const  (같으면 taken)
        return nd("COND", a=_reg(branch[1]), c=0, branch=True,
                  cond="{A} == {KC}", constC=branch[2])
    if branch and branch[0] == "num":
        _, ra, opnd, op, b_reg = branch
        if b_reg:                              # R[A] op R[B]
            return nd("COND", a=_reg(ra), c=_reg(opnd), branch=True,
                      cond="{A} %s {C}" % op)
        return nd("COND", a=_reg(ra), c=0, cond="{A} %s {KC}" % op,  # R[A] op const
                  branch=True, constC=opnd)
    return nd("COND", a=0, c=0, cond="{A} ~= nil", branch=True)   # 미포착 플레이스홀더


class _Builder:
    def __init__(self, it, node, henv, names):
        self.it, self.node, self.henv, self.names = it, node, henv, names
        self.funcs = []
        self.fn_ctr = [0]
        self.seen = {}              # id(proto) -> fid (사이클/중복 proto 차단)
        self.ancestors = set()      # 현재 빌드 스택의 proto id(조상 캡처 제외용)

    def add_proto(self, proto, fid, params, upbind=None):
        """proto 를 fid 함수로 walk+emit. 이미 본 proto 면 기존 fid 재사용.
        upbind: [(src, idx)] 자식 upvalue 바인딩(부모 reg/upval) → 백엔드 upvals 기술자."""
        key = id(proto)
        if key in self.seen:
            return self.seen[key]
        self.seen[key] = fid
        upvals = [{"from": src, "idx": idx} for src, idx in (upbind or [])]
        rec = {"id": fid, "name": fid, "params": int(params or 0),
               "start": 0, "upvals": upvals, "instructions": []}
        self.funcs.append(rec)      # 먼저 등록(자기참조 closure 가 fid 재사용하도록)
        self.ancestors.add(key)
        leaders = _walk(self.it, self.node, self.henv, self.names,
                        proto, frozenset(self.ancestors))
        rec["instructions"] = self._emit(leaders)
        self.ancestors.discard(key)
        order = sorted(leaders)
        rec["start"] = order[0] * 100 if order else 0
        return fid

    def _emit(self, leaders):
        order = sorted(leaders)
        pcmap = {pc: pc * 100 for pc in order}
        insns = []

        def nd(kind, a=0, b=0, c=0, **kw):
            d = {"pc": 0, "op": 0, "kind": kind, "a": a, "b": b, "c": c}
            d.update(kw); return d

        for lpc in order:
            term, succ, log, protos = leaders[lpc]
            base = pcmap[lpc]
            forf = _detect_for(log) if len(succ) == 2 else None
            if forf:                          # 숫자 for — base 레지스터로 정밀 재구성
                seq = self._for_seq(nd, forf)
                self._wire(seq, base, pcmap, succ, term)
                insns.extend(seq)
                continue
            ops, branch = _group_ops(log)
            seq, clo_i = [], 0
            for bop in ops:
                kind = bop[0]
                if kind == "GETGLOBAL":
                    seq.append(nd("GETGLOBAL", a=_reg(bop[1]), const=bop[2]))
                elif kind == "SETGLOBAL":
                    seq.append(nd("SETGLOBAL", a=_reg(bop[1]), const=bop[2]))
                elif kind == "LOADK":
                    seq.append(nd("LOADK", a=_reg(bop[1]), const=bop[2]))
                elif kind == "LOADBOOL":
                    seq.append(nd("LOADBOOL", a=_reg(bop[1]),
                                  b=1 if bop[2] else 0))
                elif kind == "MOVE":
                    seq.append(nd("MOVE", a=_reg(bop[1]), b=_reg(bop[2])))
                elif kind == "GETUPVAL":           # R[A] = upvalue[B]
                    seq.append(nd("GETUPVAL", a=_reg(bop[1]), b=_reg(bop[2])))
                elif kind == "SETUPVAL":           # upvalue[B] = R[A]
                    seq.append(nd("SETUPVAL", a=_reg(bop[1]), b=_reg(bop[2])))
                elif kind == "NEWTABLE":
                    seq.append(nd("NEWTABLE", a=_reg(bop[1])))
                elif kind == "BINOP":              # R[a]=R[b] op R[c]
                    seq.append(nd("BINOP", a=_reg(bop[1]), b=_reg(bop[2]),
                                  c=_reg(bop[3]), opstr=bop[4]))
                elif kind == "BINOP_KC":           # R[a]=R[b] op K
                    seq.append(nd("BINOP_KC", a=_reg(bop[1]), b=_reg(bop[2]),
                                  c=0, const=bop[3], opstr=bop[4]))
                elif kind == "BINOP_KB":           # R[a]=K op R[c]
                    seq.append(nd("BINOP_KB", a=_reg(bop[1]), b=0,
                                  c=_reg(bop[2]), const=bop[3], opstr=bop[4]))
                elif kind == "UNOP":               # R[a]=op R[b]
                    seq.append(nd("UNOP", a=_reg(bop[1]),
                                  b=_reg(bop[2]) if bop[2] is not None else 0,
                                  opstr=bop[3]))
                elif kind == "GETTABLE_K":
                    seq.append(nd("GETTABLE_K", a=_reg(bop[1]), b=_reg(bop[2]),
                                  c=0, const=bop[3]))
                elif kind == "GETTABLE":
                    seq.append(nd("GETTABLE", a=_reg(bop[1]), b=_reg(bop[2]),
                                  c=_reg(bop[3])))
                elif kind == "SELF":
                    seq.append(nd("SELF", a=_reg(bop[1]), b=_reg(bop[2]), c=0,
                                  const=bop[3]))
                elif kind == "SETTABLE_K":         # R[T][K]=R[V]  (상수 키)
                    seq.append(nd("SETTABLE_K", a=_reg(bop[1]), b=_reg(bop[2]),
                                  c=0, const=bop[3]))
                elif kind == "SETTABLE":           # R[T][R[K]]=R[V]  (동적 키)
                    seq.append(nd("SETTABLE", a=_reg(bop[1]), b=0,
                                  c=_reg(bop[2])))
                elif kind == "SETLIST":
                    seq.append(nd("SETLIST"))
                elif kind == "CALL":
                    a = _reg(bop[1])
                    nargs = bop[2]
                    seq.append(nd("CALL", a=a, b=nargs + 1,
                                  c=(2 if bop[3] else 1)))
                elif kind == "CLOSURE":
                    fb = self.fn_ctr[0]
                    self.fn_ctr[0] += 1
                    if clo_i < len(protos):
                        sp, upbind = protos[clo_i]
                        # 이미 본 proto 면 그 fid 의 번호를 b 로(중복 함수 생성 방지)
                        fid = self.add_proto(sp, f"F{fb}", sp.get(3), upbind)
                        fb = int(fid[1:]) if fid.startswith("F") else fb
                    clo_i += 1
                    seq.append(nd("CLOSURE", a=_reg(bop[1]), b=fb))
            if len(succ) == 2:                  # 분기 블록 → 종단 COND 추가
                seq.append(_cond_node(nd, branch))
            if term:
                seq.append(nd("RETURN", a=0, b=1))
            if not seq:
                seq.append(nd("NOP"))
            self._wire(seq, base, pcmap, succ, term)
            insns.extend(seq)
        return insns

    def _for_seq(self, nd, forf):
        """숫자 for 블록 → 단일 FORPREP/FORLOOP 노드(branch). base=index 레지스터.
        a=index,c=limit 로 COND `{A}<={C}` 렌더. step/loopvar 는 a±k 로 백엔드가 계산."""
        kind, a = forf
        return [nd(kind, a=a, b=a + 2, c=a + 1, cond="{A} <= {C}", branch=True)]

    def _wire(self, seq, base, pcmap, succ, term):
        """블록 노드들 pc/succ 배선. 마지막이 분기면 [taken, fall]=[succ[1],succ[0]]."""
        for idx, n in enumerate(seq):
            n["pc"] = base + idx
        for idx, n in enumerate(seq):
            if idx < len(seq) - 1:
                n["succ"] = [base + idx + 1]
            elif n["kind"] == "RETURN":
                n["succ"] = []
            elif n["kind"] in ("FORPREP", "FORLOOP") and len(succ) == 2:
                # 루프 바디는 항상 exit 보다 pc 가 작다 → continue(taken)=작은 successor.
                m = sorted(pcmap.get(s, -1) for s in succ)
                n["succ"] = [m[0], m[1]]
            elif n.get("branch") and len(succ) == 2:
                n["succ"] = [pcmap.get(succ[1], -1), pcmap.get(succ[0], -1)]
            else:
                n["succ"] = [pcmap.get(succ[0], -1)] if succ else []


def _analyze(src: str, out: dict):
    """캡처 + CFG walk + IR 빌드. 로더가 깊게 재귀하므로 큰 C-스택 스레드에서 호출.
    중첩 클로저까지 재귀 unfuse 하므로 빌드 전체를 같은 스레드에서 수행한다."""
    cap = _capture(src)
    if cap is None:
        return
    it, node, henv, names = cap
    proto = None
    Fval = _env_get(henv, names["F"])
    if isinstance(Fval, _LuaTable):
        e = henv
        while e is not None and proto is None:
            for v in e.vars.values():
                if isinstance(v, _LuaTable) and v.get(1) is Fval:
                    proto = v; break
            e = e.parent
    if proto is None and isinstance(Fval, _LuaTable):       # proto 못찾으면 합성
        proto = _LuaTable(); proto.set(1, Fval); proto.set(2, _LuaTable())
        proto.set(3, 0)
    if proto is None:
        return
    # sub-proto 단일실행 때 덮어쓸 런타임 로컬(자식 proto 테이블/파라미터수) 식별:
    # 디스패치 본문이 참조하는 변수 중 값이 main proto[2]/[3] 인 것(이름은 빌드마다 랜덤).
    dvars = set(re.findall(r"\w+", it.txt(node)))
    names["protos"] = next(
        (n for n in dvars if _env_get(henv, n) is proto.get(2)), None)
    np_val = proto.get(3)
    names["numparams"] = next(
        (n for n in dvars if n not in (names["C"], names["F"], names["reg"],
         names["glob"], names.get("protos"))
         and isinstance(_env_get(henv, n), (int, float))
         and _env_get(henv, n) == np_val and re.search(
             rf"\+{n}-1|{n}-1\b|-{n}\b", it.txt(node))), None)
    try:
        b = _Builder(it, node, henv, names)
        b.add_proto(proto, "main", proto.get(3))
        if b.funcs and b.funcs[0]["instructions"]:
            out["ir"] = {"target": "ironbrew", "constants": [None],
                         "functions": b.funcs}
    except Exception:
        pass


def to_ir(src: str) -> dict | None:
    """IronBrew2/AztupBrew -> universal IR(디컴파일 가능). 실패 시 None."""
    if not _looks_ironbrew(src):
        return None
    import vm_classify
    out = {}
    vm_classify.big_stack_thread(lambda: _analyze(src, out))
    return out.get("ir")


if __name__ == "__main__":
    import vm_frontends
    raise SystemExit(vm_frontends.cli_main("ironbrew"))
