"""Capture MoonSec V3 prototypes, nested functions and decoded operands before dispatch."""
from __future__ import annotations

import re


class _Grab(Exception):
    def __init__(self, proto):
        self.proto = proto


def _is_proto(t):
    from vm_eval import LuaTable
    return (isinstance(t, LuaTable) and isinstance(t.get(1), LuaTable)
            and isinstance(t.get(2), LuaTable) and isinstance(t.get(3), (int, float)))


def _looks_moonsec(src: str) -> bool:
    return "MoonSec" in src or "moonsec" in src.lower()


def _extract_impl(src, out):
    import vm_classify
    from vm_eval import Interp, LuaFunction, LuaTable
    it = Interp(src, max_steps=300_000_000)
    ocv = it.call_value
    cand = {}                       # 8-char 키가 들어가는 테이블(헬퍼/상수) 추적
    o_set = LuaTable.set

    def hooked_set(self, k, v):
        if isinstance(k, str) and len(k) == 8 and all(33 <= ord(c) < 127 for c in k):
            cand[id(self)] = self
        return o_set(self, k, v)

    def hooked(fn, args):
        # ee(mainproto, env, upvals) 호출 시점 — proto 가 완성된 직후, 실행 직전.
        if args and _is_proto(args[0]) and isinstance(fn, LuaFunction):
            raise _Grab(args[0])
        return ocv(fn, args)

    it.call_value = hooked
    LuaTable.set = hooked_set
    proto = None
    try:
        g = vm_classify.exec_loader_root(it, _Grab)
        if g is not None:
            proto = g.proto
    finally:
        LuaTable.set = o_set
    if proto is None:
        return
    # 상수 테이블 = 숫자 엔트리가 가장 많은 후보(난독화기가 dispatch 상수를 숨기는 곳)
    consts, best = {}, -1
    for t in cand.values():
        nums = {k: v for k, v in t.hash.items()
                if isinstance(v, (int, float)) and isinstance(k, str)}
        if len(nums) > best:
            best, consts = len(nums), nums
    out.append((proto, consts))


def extract_proto(src: str):
    """로더 정적실행로 (proto, consts) 캡처. 실패 시 (None, {}).

    consts = dispatch 상수가 숨겨진 헬퍼/상수 테이블의 숫자 엔트리(name->int).
    로더가 깊게 재귀하므로 큰 C-스택을 가진 별도 스레드에서 실행한다(메인 스레드의
    recursionlimit 을 무리하게 올리면 인터프리터가 하드 크래시함)."""
    import vm_classify
    out = []
    vm_classify.big_stack_thread(lambda: _extract_impl(src, out))
    return out[0] if out else (None, {})


def _proto_to_dict(p) -> dict:
    """캡처된 LuaTable proto -> JSON-able dict(중첩 proto 재귀)."""
    from vm_eval import LuaTable
    instr_t, protos_t = p.get(1), p.get(2)
    insns = []
    for i in range(1, instr_t.length() + 1):
        ins = instr_t.get(i)
        if isinstance(ins, LuaTable):
            insns.append([_jsonable(ins.get(j)) for j in range(1, 5)])
    children = []
    # 중첩 proto 는 0-based(`u[e-1]=m()`) → hash/arr 모두 훑는다
    idx = 0
    while True:
        c = protos_t.get(idx)
        if c is None and idx > protos_t.length():
            break
        if isinstance(c, LuaTable):
            children.append(_proto_to_dict(c))
        idx += 1
        if idx > protos_t.length() + 2:
            break
    return {"params": _jsonable(p.get(3)), "num_instructions": len(insns),
            "instructions": insns, "protos": children}


def _jsonable(v):
    from vm_eval import LuaTable, LuaFunction
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    if isinstance(v, LuaTable):
        return "<table>"
    if isinstance(v, LuaFunction) or callable(v):
        return "<function>"
    return str(v)


# ---- superinstruction unfuse: 디스패치 정적 단일실행 → base op → universal IR ----
from vm_eval import LuaTable as _LuaTable
from vm_classify import Rec as _Rec, REC as _REC    # 불투명 레지스터 값(공용)


class _RegT(_LuaTable):      # 레지스터 파일(읽기/쓰기 기록)
    pass


class _GlobT(_LuaTable):     # 글로벌/upvalue 테이블(읽기/쓰기 기록)
    pass


def _subst_consts(src: str, consts: dict):
    """난독화기가 dispatch 상수를 숨긴 테이블 `<base>.FIELD` → 정수값으로 치환.

    상수 테이블 base 는 `\\w+.\\w+` 중 FIELD 가 consts 에 있는 경우의 지배적 변수.
    (V3 는 정수 리터럴이라 치환 없음; V3_2 는 e.X 형태 → 리터럴화)."""
    import re
    from collections import Counter
    bases = Counter(m.group(1) for m in re.finditer(r"(\w+)\.(\w+)", src)
                    if m.group(2) in consts)
    if not bases:
        return src
    base = bases.most_common(1)[0][0]

    def rep(m):
        if m.group(1) == base and m.group(2) in consts:
            v = consts[m.group(2)]
            return str(int(v)) if float(v).is_integer() else repr(v)
        return m.group(0)

    return re.sub(r"(\w+)\.(\w+)", rep, src)


def _extract_dispatch(src: str, consts: dict):
    """디스패치 IFCHAIN + 변수명/필드값 추출(빌드 무관). 실패 시 None.

    이름: E(현재명령) O(명령배열) N(pc) C(opcode) L(레지스터) R(글로벌)
          A(top) H(unpack) U(multiret) + 필드 인덱스명 OPF/Af/Bf/Cf(값=1/2/3/4)."""
    import re
    s = _subst_consts(src, consts)        # e.X → 정수 리터럴 (V3_2 대응)
    # 루프 헤더: E=O[N]; C=E[OPF]
    m = re.search(r"(\w+)=(\w+)\[(\w+)\];\s*(\w+)=\1\[(\w+)\]", s)
    if not m:
        return None
    E, O, N, C, OPF = m.groups()
    # SELF: local X=E[Af]; local Y=L[E[Bf]]; L[X+1]=Y; L[X]=Y[E[Cf]]
    ms = re.search(rf"local (\w+)={E}\[(\w+)\];local (\w+)=(\w+)\[{E}\[(\w+)\]\];"
                   rf"\4\[\1\+1\]=\3;\4\[\1\]=\3\[{E}\[(\w+)\]\]", s)
    if not ms:
        return None
    L, Af, Bf, Cf = ms.group(4), ms.group(2), ms.group(5), ms.group(6)
    # CALL: H(L, X+1, A)
    mc = re.search(rf"(\w+)\({L},\w+\+1,(\w+)\)", s)
    if not mc:
        return None
    H, A = mc.group(1), mc.group(2)
    # SETGLOBAL: R[E[?]]=L[E[?]]  (R != L)
    mr = re.search(rf"(\w+)\[{E}\[\w+\]\]={L}\[{E}\[\w+\]\]", s)
    if not mr:
        return None
    R = mr.group(1)
    mu = re.search(rf"\w+,\w+=(\w+)\({L}\[", s)
    U = mu.group(1) if mu else "_Uunused"
    # 필드 인덱스 값(op=1,A=2,B=3,C=4) — local <name>=<int> 정의에서
    fieldvals = {}
    for nm in (OPF, Af, Bf, Cf):
        md = re.search(rf"local {nm}=([0-9]+)\b", s)
        fieldvals[nm] = int(md.group(1)) if md else None
    # 프롤로그 로컬(디스패치 함수가 쓰는 보조 변수) — 더미 선언용.
    # `local function` 의 키워드 'function' 등 Lua 키워드는 제외(문법오류 방지).
    _kw = {"function", "true", "false", "nil", "and", "or", "not", "end",
           "do", "while", "for", "if", "then", "else", "elseif", "return",
           "local", "repeat", "until", "break", "in"}
    head = s[max(0, m.start() - 1200):m.start()]
    prologue = {x for x in re.findall(r"local (\w+)", head) if x not in _kw}
    # IFCHAIN: 'C=E[OPF];' 이후 ~ 'N=1+N' 이전
    i = s.find(f"{C}={E}[{OPF}];")
    if i < 0:
        return None
    i += len(f"{C}={E}[{OPF}];")
    j = s.find(f"{N}=1+{N};", i)
    if j < 0:
        return None
    names = dict(E=E, O=O, N=N, C=C, OPF=OPF, Af=Af, Bf=Bf, Cf=Cf,
                 L=L, R=R, A=A, H=H, U=U, fieldvals=fieldvals, prologue=prologue)
    return s[i:j], names


def _build_decoder(src: str, consts: dict):
    """IFCHAIN 을 한 step 함수로 컴파일. (interp, params, body, names) | None."""
    from vm_eval import Interp
    ex = _extract_dispatch(src, consts)
    if ex is None:
        return None
    ifchain, nm = ex
    fv = nm["fieldvals"]
    if any(fv.get(k) is None for k in (nm["OPF"], nm["Af"], nm["Bf"], nm["Cf"])):
        return None
    params = [nm["C"], nm["E"], nm["O"], nm["L"], nm["R"], nm["N"], nm["A"],
              nm["H"], nm["U"], nm["OPF"], nm["Af"], nm["Bf"], nm["Cf"]]
    dummies = [p for p in nm["prologue"] if p not in params]
    extra = ("local " + ",".join(dummies)) if dummies else ""
    lua = (f"return function({','.join(params)})\n{extra}\n{ifchain}\n"
           f"{nm['R']}[88888]=1\nreturn {nm['N']} end")
    it = Interp(lua, max_steps=5_000_000)
    root = None
    for n in it.ctx.walk():
        if n.type == "function_definition":
            root = n
            break
    if root is None:
        return None
    pn, _va = it._params(it.ctx.first_child(root, "parameters"))
    body = it.ctx.first_child(root, "block")
    nm["argv_field"] = [fv[nm["OPF"]], fv[nm["Af"]], fv[nm["Bf"]], fv[nm["Cf"]]]
    return it, pn, body, nm


def _run_node(decoder, proto_o, pc, force_eq=False):
    """pc 에서 한 superop 핸들러 정적 단일실행. (ok, final_n, log) 반환."""
    import vm_eval
    import vm_classify
    from vm_eval import Interp, Env, _Return, LuaTable
    it, pn, body, nm = decoder
    log = []
    o_index, o_set, o_cv = Interp._index, Interp._setindex, Interp.call_value

    def _v(val):
        return "REC" if isinstance(val, _Rec) else val

    def _index(self, base, key):
        if isinstance(base, _RegT):
            log.append(("rd_reg", key)); return _REC
        if isinstance(base, _GlobT):
            log.append(("rd_glob", key)); return _REC
        if isinstance(base, _Rec):
            log.append(("index", key)); return _REC
        return o_index(self, base, key)

    def _setindex(self, base, key, val):
        if isinstance(base, _RegT):
            log.append(("wr_reg", key, _v(val))); return
        if isinstance(base, _GlobT):
            log.append(("wr_glob", key, _v(val))); return
        if isinstance(base, _Rec):
            log.append(("setindex", key, _v(val))); return
        return o_set(self, base, key, val)

    def _cv(self, fn, args):
        if isinstance(fn, _RegT):
            log.append(("wr_reg", args[0], _v(args[1]) if len(args) > 1 else None))
            return []
        if isinstance(fn, _Rec):
            log.append(("call", _v(args[0]) if args else None)); return [_REC]
        return o_cv(self, fn, args)

    _pnum = vm_classify.rec_num(vm_eval._num)
    _peq = vm_classify.rec_eq(vm_eval._lua_eq, log, force_eq)

    with vm_classify.proxy_patches(index=_index, setindex=_setindex, call=_cv,
                                   num=_pnum, eq=_peq):
        l, r = _RegT(), _GlobT()

        def _unpack(t=None, i=None, j=None):
            log.append(("fcall", i, j))      # h(regs, start, limit) — 인자범위 기록
            return []

        def _multiret(*args):
            tt = LuaTable()
            for idx, v in enumerate(args):
                tt.set(idx + 1, v)
            return [tt, len(args)]

        env = Env()
        env.vars["_ENV"] = it.G
        e0 = proto_o.get(pc)
        # params 순서: C,E,O,L,R,N,A,H,U, OPF,Af,Bf,Cf(필드 인덱스 값)
        argvals = ([e0.get(1), e0, proto_o, l, r, pc, 0, _unpack, _multiret]
                   + nm["argv_field"])
        for name, val in zip(pn, argvals):
            env.declare(name, val)
        crashed = False
        try:
            it.exec_block(body, env)
            vals = []
        except _Return as rr:
            vals = rr.vals
        except Exception:
            vals = []
            crashed = True
        finn = vals[0] if vals else None
        fell = any(x[:2] == ("wr_glob", 88888) for x in log)
        clean = [x for x in log if x[:2] != ("wr_glob", 88888)]
        return (not fell and not crashed), finn, clean, crashed


def _successors(decoder, o, pc):
    # reached_return=True → 핸들러가 `do return end` 실행 = 종단 op(RETURN).
    # False → sentinel 까지 흘러 n 만 갱신(직선/점프/분기).
    reached_return, finn, log, crash = _run_node(decoder, o, pc)
    if crash:
        return None, [], log
    if reached_return:
        return True, [], log
    if finn is None:
        return None, [], log
    finn = int(finn)
    _r2, finn2, _l2, _c2 = _run_node(decoder, o, pc, force_eq=True)
    if finn2 is not None and int(finn2) != finn:    # 조건 분기 → 2 successor
        return False, [finn + 1, int(finn2) + 1], log
    return False, [finn + 1], log


def _walk(decoder, o):
    leaders, stack = {}, [1]
    while stack:
        pc = stack.pop()
        if pc in leaders or not (1 <= pc <= o.length()):
            continue
        term, succ, log = _successors(decoder, o, pc)
        leaders[pc] = (term, succ, log)
        for s in succ:
            if 1 <= s <= o.length():
                stack.append(s)
    return leaders


def _group_ops(log):
    """프리미티브 로그 → base-op 리스트 + 분기 조건상수."""
    ops, cmp_const, i, N = [], None, 0, len(log)
    while i < N:
        tk = log[i]
        nx = log[i + 1] if i + 1 < N else None
        nx2 = log[i + 2] if i + 2 < N else None
        nx3 = log[i + 3] if i + 3 < N else None
        if tk[0] == "cmp":
            cmp_const = tk[1]; i += 1
        elif tk[0] == "rd_glob" and nx and nx[0] == "wr_reg" and nx[2] == "REC":
            ops.append(("GETGLOBAL", nx[1], tk[1])); i += 2
        elif tk[0] == "rd_reg" and nx and nx[0] == "wr_glob":
            ops.append(("SETGLOBAL", tk[1], nx[1])); i += 2
        elif tk[0] == "rd_reg" and nx and nx[0] == "setindex":
            ops.append(("SETTABLE", tk[1], nx[1], nx[2])); i += 2
        elif (tk[0] == "rd_reg" and nx and nx[0] == "wr_reg" and nx2
              and nx2[0] == "index" and nx3 and nx3[0] == "wr_reg"):
            ops.append(("SELF", nx3[1], tk[1], nx2[1])); i += 4
        elif (tk[0] == "rd_reg" and nx and nx[0] == "fcall"
              and nx2 and nx2[0] == "call"):       # rd, fcall(limit), call, [wr]
            hasret = bool(nx3 and nx3[0] == "wr_reg")
            ops.append(("CALL", tk[1], hasret, nx[2]))   # nx[2]=인자 limit reg
            i += 4 if hasret else 3
        elif tk[0] == "rd_reg" and nx and nx[0] == "call":
            hasret = bool(nx2 and nx2[0] == "wr_reg")
            ops.append(("CALL", tk[1], hasret, None))
            i += 3 if hasret else 2
        elif tk[0] == "fcall":
            i += 1                                  # 단독 unpack 호출 — 무시
        elif tk[0] == "wr_reg":
            v = tk[2]
            ops.append(("LOADBOOL" if isinstance(v, bool) else "LOADK", tk[1], v))
            i += 1
        elif tk[0] == "rd_reg":
            ops.append(("TEST", tk[1])); i += 1
        else:
            i += 1
    return ops, cmp_const


def _build_ir(leaders):
    """leaders → universal IR(dict). base-op 을 표준 kind 로 lowering."""
    order = sorted(leaders)
    pcmap = {pc: pc * 100 for pc in order}
    insns = []
    scratch = [900]

    def node(pc, kind, a=0, b=0, c=0, **kw):
        d = {"pc": pc, "op": 0, "kind": kind, "a": a, "b": b, "c": c}
        d.update(kw)
        return d

    for lpc in order:
        term, succ, log = leaders[lpc]
        ops, cmp_const = _group_ops(log)
        base = pcmap[lpc]
        seq = []
        for bop in ops:
            kind = bop[0]
            if kind in ("GETGLOBAL", "SETGLOBAL", "LOADK"):
                seq.append(node(0, kind, a=int(bop[1]), const=bop[2]))
            elif kind == "LOADBOOL":
                seq.append(node(0, "LOADBOOL", a=int(bop[1]), b=1 if bop[2] else 0))
            elif kind == "SETTABLE":          # R[A][K]=V : V 를 scratch LOADK 후 store
                scratch[0] += 1
                sr = scratch[0]
                seq.append(node(0, "LOADK", a=sr, const=bop[3]))
                seq.append(node(0, "SETTABLE_K", a=sr, b=int(bop[1]), c=0,
                                const=bop[2]))
            elif kind == "SELF":
                a, bb = int(bop[1]), int(bop[2])
                seq.append(node(0, "MOVE", a=a + 1, b=bb))
                seq.append(node(0, "GETTABLE_K", a=a, b=bb, c=0, const=bop[3]))
            elif kind == "CALL":
                a = int(bop[1])
                limit = bop[3] if len(bop) > 3 else None
                # 인자 R[a+1..limit] → nargs. limit 없거나(top 가변) <=a 면 가변(b=0).
                if isinstance(limit, (int, float)) and int(limit) > a:
                    b = int(limit) - a + 1
                else:
                    b = 0
                seq.append(node(0, "CALL", a=a, b=b, c=(2 if bop[2] else 1)))
            elif kind == "TEST":
                seq.append(node(0, "COND", a=int(bop[1]), c=0,
                                cond="{A} == {KC}", constC=cmp_const))
        if term:
            seq.append(node(0, "RETURN", a=0, b=1))
        if not seq:
            seq.append(node(0, "NOP"))
        for idx, nd in enumerate(seq):
            nd["pc"] = base + idx
        for idx, nd in enumerate(seq):
            if idx < len(seq) - 1:
                nd["succ"] = [base + idx + 1]
            elif nd["kind"] == "RETURN":
                nd["succ"] = []
            elif nd["kind"] == "COND" and len(succ) == 2:
                nd["branch"] = True
                nd["succ"] = [pcmap.get(succ[1], -1), pcmap.get(succ[0], -1)]
            else:
                nd["succ"] = [pcmap.get(succ[0], -1)] if succ else []
        insns.extend(seq)
    return {"target": "moonsec", "constants": [None],
            "functions": [{"id": "main", "name": "main", "params": 0,
                           "start": pcmap[order[0]], "upvals": [],
                           "instructions": insns}]}


def _raw_ir(proto) -> dict:
    return {"target": "moonsec-raw",
            "note": "extracted bytecode; superinstruction unfuse unavailable "
                    "for this build (dispatch shape not matched)",
            "main": _proto_to_dict(proto)}


def to_ir(src: str) -> dict | None:
    """MoonSec V3 -> universal IR(디컴파일 가능). 실패 시 raw proto 로 fallback.

    파이프라인: 로더 정적실행로 proto 캡처 → 디스패치 정적 단일실행로 superop unfuse
    + CFG walk → 표준 IR. 디스패치 형태를 못 맞추면 raw 추출만 돌려준다.
    """
    if not _looks_moonsec(src):
        return None
    proto, consts = extract_proto(src)
    if proto is None:
        return None
    try:
        decoder = _build_decoder(src, consts)
        if decoder is not None:
            o = proto.get(1)
            leaders = _walk(decoder, o)
            if leaders and any(t for t, _s, _l in leaders.values()):  # 종단 있으면 유효
                return _build_ir(leaders)
    except Exception:
        pass
    return _raw_ir(proto)


if __name__ == "__main__":
    import vm_frontends
    raise SystemExit(vm_frontends.cli_main("moonsec"))
