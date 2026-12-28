"""Follow linked PSU instructions and translate them into the common IR."""
from __future__ import annotations

import re


def _looks_psu(src: str) -> bool:
    return "PSU Obfuscator" in src or "psu.dev" in src


class _Halt(Exception):
    def __init__(self, env, node):
        self.env = env
        self.node = node


def _capture(src: str):
    """로더 정적실행 → 디스패치 진입에서 정지. (it, node, env, names) | None."""
    m = re.search(r"while\(true\)do local (\w+)=(\w+);local (\w+)=\1\[(\w+)\];"
                  r"\2=\1\[(\w+)\]", src)
    if not m:
        return None
    L, AVAR, O, OPF, NXF = m.groups()
    out = {}

    import vm_classify

    def impl():
        from vm_eval import Interp
        it = Interp(src, max_steps=400_000_000)
        ow = it.exec_while

        def tw(n, env):
            txt = it.txt(n).replace(" ", "")
            if f"local{O}={L}[{OPF}]" in txt and f"{AVAR}={L}[{NXF}]" in txt:
                raise _Halt(env, n)
            return ow(n, env)

        it.exec_while = tw
        h = vm_classify.exec_loader_root(it, _Halt)
        if h is not None:
            out["v"] = (it, h.node, h.env)

    vm_classify.big_stack_thread(impl)
    if "v" not in out:
        return None
    it, node, env = out["v"]
    return it, node, env, dict(L=L, AVAR=AVAR, O=O, OPF=OPF, NXF=NXF)


# ---- recording proxy 로 opcode 동작 분류 ----
def _table_classes():
    from vm_eval import LuaTable
    from vm_classify import Rec        # 불투명 레지스터 값(공용)

    class Tag(LuaTable):               # 명령어 필드별 테이블(변수명으로 태깅)
        pass
    return Tag, Rec


def _classify(it, node, base, names, maxop=64):
    """각 op 를 디스패치 정적 단일실행해 base 연산 관찰 → {op: descriptor}.

    descriptor = (kind, role_dict). role 값은 명령어 필드 변수명 또는 상수.
    또 (regtab, envtab, prototab) 변수명을 동작으로 식별."""
    import vm_eval
    import vm_classify
    from vm_eval import Interp, Env, _Return, LuaTable
    Tag, Rec = _table_classes()
    REC = Rec()
    L, AVAR, O, OPF, NXF = (names[k] for k in ("L", "AVAR", "O", "OPF", "NXF"))
    src_disp = it.txt(node)

    def g(name):
        e = base
        while e is not None:
            if name in e.vars:
                return e.vars[name]
            e = e.parent
        return None

    OPFv, NXFv = g(OPF), g(NXF)
    opf_vars = [v for v in set(re.findall(rf"{re.escape(L)}\[(\w+)\]", src_disp))
                if v not in (OPF, NXF)]
    opf_vals = {v: g(v) for v in opf_vars if g(v) is not None}
    tab_vars = {}
    for v in set(re.findall(r"(\w+)\[", src_disp)):
        val = g(v)
        if isinstance(val, LuaTable) and v != L:
            tab_vars[v] = val
    body = it.ctx.first_child(node, "block")
    log = []
    tagname = {}

    def run(op, force=False, concrete=False):
        log.clear()
        oi, os_, ocv = Interp._index, Interp._setindex, Interp.call_value

        def _ix(self, b, k):
            if isinstance(b, Tag):
                log.append(("rd", tagname[id(b)], k))
                if concrete:
                    return 1000 if not log[:-1] or log[-2][0] != "rd" else 1
                return REC
            if isinstance(b, Rec):
                log.append(("idx", k)); return REC
            return oi(self, b, k)

        def _si(self, b, k, v):
            if isinstance(b, Tag):
                log.append(("wr", tagname[id(b)], k,
                            "REC" if isinstance(v, Rec) else v)); return
            if isinstance(b, Rec):
                log.append(("six", k, "REC" if isinstance(v, Rec) else v)); return
            return os_(self, b, k, v)

        def _cv(self, fn, args):
            if isinstance(fn, Rec):
                log.append(("call", len(args))); return [REC]
            if isinstance(fn, Tag):
                log.append(("callt", tagname[id(fn)])); return [REC]
            # 실제 헬퍼(f=unpack 등) 호출 → 마지막 인자(=호출 arg-limit) 기록
            log.append(("fcall", args[-1] if args else None))
            return ocv(self, fn, args)

        _pn = vm_classify.rec_num(vm_eval._num)
        _pe = vm_classify.rec_eq(vm_eval._lua_eq, log, force)

        with vm_classify.proxy_patches(index=_ix, setindex=_si, call=_cv,
                                       num=_pn, eq=_pe):
            env = Env(base)
            mock = LuaTable()
            mock.set(OPFv, op)
            mock.set(NXFv, LuaTable())
            for v, fv in opf_vals.items():
                mock.set(fv, _SENT[v])
            env.declare(AVAR, mock)
            for v in tab_vars:
                p = Tag()
                tagname[id(p)] = v
                env.declare(v, p)
            term = False
            try:
                it.exec_block(body, env)
            except _Return:
                term = True
            except Exception:
                pass
            return term, list(log)

    _SENT = {v: 700000 + i * 1000 for i, v in enumerate(opf_vals)}  # 넓은 간격(o+1 충돌 방지)
    inv = {s: v for v, s in _SENT.items()}     # 센티넬→필드명

    # 1패스: 모든 op 실행 → 레지스터/환경/proto 테이블 식별
    raw = {}
    for op in range(maxop):
        term, lg = run(op)
        raw[op] = (term, lg)
    # 레지스터 테이블 = wr 목적지로 가장 많이 쓰인 테이블
    from collections import Counter
    wr_dest = Counter(e[1] for _t, lg in raw.values() for e in lg if e[0] == "wr")
    regtab = wr_dest.most_common(1)[0][0] if wr_dest else None
    # 환경 = reg 아닌 테이블 중 rd 후 reg 에 write 되는 것(GETGLOBAL); proto = CLOSURE 에서 rd
    envtab = prototab = None
    for op, (term, lg) in raw.items():
        for e in lg:
            if e[0] == "rd" and e[1] != regtab and envtab is None:
                # 같은 op 에서 reg 에 write 하면 환경(GETGLOBAL)
                if any(w[0] == "wr" and w[1] == regtab for w in lg):
                    envtab = e[1]
    return _build_descriptors(raw, regtab, envtab, inv, run), \
        dict(regtab=regtab, envtab=envtab, OPFv=OPFv, NXFv=NXFv, opf_vals=opf_vals)


def _build_descriptors(raw, regtab, envtab, inv, run):
    """관찰 로그 → op 별 (kind, roles). roles 는 필드명(상수/레지스터 인덱스용)."""
    desc = {}

    def fld(key):                  # 센티넬 key → 필드명
        return inv.get(key)

    for op, (term, lg) in raw.items():
        d = _one(op, term, lg, regtab, envtab, fld, run)
        if d:
            desc[op] = d
    return desc


def _one(op, term, lg, reg, env, fld, run):
    kinds = [e[0] for e in lg]
    if term and not any(k in ("call", "callt") for k in kinds):
        return ("RETURN",)
    # LOADK: 단일 wr reg[nf] = 상수(센티넬=raw operand)
    if len(lg) == 1 and lg[0][0] == "wr" and lg[0][1] == reg:
        v = lg[0][3]
        nf = fld(lg[0][2])
        if isinstance(v, str) and v == "REC":
            return None
        kf = fld(v) if isinstance(v, (int, float)) and fld(v) else None
        if kf:                      # 값이 raw operand 필드 → LOADK R[nf]=const(kf)
            return ("LOADK", nf, kf)
        if _is_table(v):
            return ("NEWTABLE", nf)
        return ("LOADK", nf, None, v)   # 리터럴 값
    # NEWTABLE: wr reg = table object
    if len(lg) == 1 and lg[0][0] == "wr" and lg[0][1] == reg \
            and _is_table(lg[0][3]):
        return ("NEWTABLE", fld(lg[0][2]))
    # TABGET: rd T[tf], wr reg[nf]  (T≠reg). emit 가 키 타입으로 GETGLOBAL/테이블 구분.
    if (len(lg) == 2 and lg[0][0] == "rd" and lg[0][1] != reg
            and lg[1][0] == "wr" and lg[1][1] == reg):
        return ("TABGET", fld(lg[1][2]), fld(lg[0][2]), lg[0][1])
    # TABSET: rd reg[nf], wr T[tf]  (T≠reg) → SETGLOBAL(키 문자열)/테이블쓰기
    if (len(lg) == 2 and lg[0][0] == "rd" and lg[0][1] == reg
            and lg[1][0] == "wr" and lg[1][1] != reg):
        return ("TABSET", fld(lg[0][2]), fld(lg[1][2]), lg[1][1])
    # MOVE: rd reg[tf], wr reg[nf]=REC
    if (len(lg) == 2 and lg[0][0] == "rd" and lg[0][1] == reg
            and lg[1][0] == "wr" and lg[1][1] == reg and lg[1][3] == "REC"):
        return ("MOVE", fld(lg[1][2]), fld(lg[0][2]))
    # GETTABLE: rd reg[tf], idx(cf), wr reg[nf]
    if (len(lg) == 3 and lg[0][0] == "rd" and lg[0][1] == reg
            and lg[1][0] == "idx" and lg[2][0] == "wr" and lg[2][1] == reg):
        return ("GETTABLE", fld(lg[2][2]), fld(lg[0][2]), fld(lg[1][1]))
    # SELF: rd reg[tf], wr reg[bf]=REC, idx(cf), wr reg[nf]=REC
    if (len(lg) == 4 and lg[0][0] == "rd" and lg[1][0] == "wr"
            and lg[2][0] == "idx" and lg[3][0] == "wr"):
        return ("SELF", fld(lg[3][2]), fld(lg[0][2]), fld(lg[2][1]))
    # GETTABLE 동적 키: rd base, rd key, idx(Rec 키), wr dest → R[dest]=R[base][R[key]]
    # (평가순서 base→key→index. 상수키 GETTABLE 은 위 3-entry 규칙이 먼저 처리.)
    if (len(lg) == 4 and lg[0][0] == "rd" and lg[0][1] == reg
            and lg[1][0] == "rd" and lg[1][1] == reg
            and lg[2][0] == "idx" and lg[3][0] == "wr" and lg[3][1] == reg):
        return ("GETTABLE_R", fld(lg[3][2]), fld(lg[0][2]), fld(lg[1][2]))
    # SETTABLE: e[tab][key]=값. six(key,val). 인터프리터 평가순서 = 값→테이블→키 →
    # rds=[val, table(, key)]. (const-key 면 키 read 없음 → rds=[val, table].)
    if lg and lg[-1][0] == "six":
        sixs = [e for e in lg if e[0] == "six"]
        if len(sixs) > 1:                          # 루프 superinstruction(SETLIST 류)
            return ("SETLIST",)                    # 평탄분류 불가 → 백엔드 주석
        six = lg[-1]
        val = six[2]
        rds = [e for e in lg[:-1] if e[0] == "rd" and e[1] == reg]
        if not isinstance(six[1], (int, float)) or fld(six[1]) is None:
            # 동적 키(six 키가 레지스터값=Rec): R[table][R[key]] = R[val]
            if len(rds) >= 3 and val == "REC":
                return ("SETTABLE", fld(rds[1][2]), fld(rds[2][2]), fld(rds[0][2]))
            return None
        tf = fld(six[1])                           # const 키 필드
        nf = fld(rds[-1][2]) if rds else None       # 테이블 레지스터 = 마지막 rd
        if val == "REC":                            # 값이 레지스터 → 첫 rd
            cf = fld(rds[0][2]) if len(rds) >= 2 else None
            return ("SETTABLE_K", nf, tf, cf)
        cvf = fld(val) if isinstance(val, (int, float)) and fld(val) else None
        return ("SETTABLE_KV", nf, tf, cvf, None if cvf else val)
    # BINOP: rd reg, rd reg, wr reg  → concrete 실행으로 연산자 판별
    rds = [e for e in lg if e[0] == "rd" and e[1] == reg]
    wrs = [e for e in lg if e[0] == "wr" and e[1] == reg]
    if len(rds) == 2 and len(wrs) >= 1 and "call" not in kinds:
        _t, clg = run(op, concrete=True)
        val = None
        for e in clg:
            if e[0] == "wr" and e[1] == reg:
                val = e[3]
        opstr = {999: "-", 1001: "+", 1000: "*", 0: "%"}.get(
            int(val) if isinstance(val, (int, float)) else -1, "?")
        if isinstance(val, str):
            opstr = ".."
        return ("BINOP", fld(wrs[-1][2]), fld(rds[0][2]), fld(rds[1][2]), opstr)
    # CALL: rd reg[nf], (fcall=인자전개), call, (wr reg[nf])
    if "call" in kinds:
        nf = None
        for e in lg:
            if e[0] == "rd" and e[1] == reg:
                nf = fld(e[2]); break
        hasres = any(e[0] == "wr" and e[1] == reg for e in lg)
        # 인자수: fcall(f=unpack) 의 limit 가 operand 필드면 고정, 아니면(i=top) 가변.
        limit_field = None
        fixed_n = None
        for e in lg:
            if e[0] == "fcall":
                limit_field = fld(e[1]) if isinstance(e[1], (int, float)) else None
                break
        else:
            for e in lg:                  # fcall 없으면 Rec-call 인자수(직접 인자)
                if e[0] == "call":
                    fixed_n = e[1]
        return ("CALL", nf, hasres, limit_field, fixed_n)
    # 분기: rd reg[nf], cmp(const)  → force 두 번 실행으로 점프 여부 확인
    if any(e[0] == "cmp" for e in lg):
        nf = None
        for e in lg:
            if e[0] == "rd" and e[1] == reg:
                nf = fld(e[2]); break
        cmpv = next((e[1] for e in lg if e[0] == "cmp"), None)
        return ("COND", nf, fld(cmpv) if isinstance(cmpv, (int, float)) else None)
    # CLOSURE: 비-reg 테이블(proto) read + 빌더 호출 → reg write
    rd_other = [e for e in lg if e[0] == "rd" and e[1] != reg]
    if rd_other and wrs and ("fcall" in kinds or any(e[0] == "idx" for e in lg)):
        return ("CLOSURE", fld(wrs[-1][2]), fld(rd_other[0][2]))
    return None


def LuaTableType():
    from vm_eval import LuaTable
    return LuaTable


def _is_table(v):
    from vm_eval import LuaTable
    return isinstance(v, LuaTable)


def _walk_and_emit(it, node, base, names, desc, meta):
    from vm_eval import LuaTable
    OPFv, NXFv = meta["OPFv"], meta["NXFv"]
    fieldval = meta["opf_vals"]            # 필드명 -> 키값

    def g(name):
        e = base
        while e is not None:
            if name in e.vars:
                return e.vars[name]
            e = e.parent
        return None

    # 시작 명령어 = AVAR
    start = g(names["AVAR"])
    order, pcof, seen = [], {}, set()
    stack = [start]
    # 분기 타깃 필드값들(COND/JMP 의 t)
    while stack:
        ins = stack.pop()
        if not isinstance(ins, LuaTable) or id(ins) in seen:
            continue
        seen.add(id(ins))
        pcof[id(ins)] = len(order)
        order.append(ins)
        nxts = [ins.get(NXFv)]
        for fv in fieldval.values():       # 분기 타깃일 수 있는 테이블 필드
            v = ins.get(fv)
            if isinstance(v, LuaTable):
                nxts.append(v)
        for s in reversed(nxts):
            if isinstance(s, LuaTable):
                stack.append(s)

    def pcn(ins):
        return pcof[id(ins)] if isinstance(ins, LuaTable) and id(ins) in pcof else -1

    def opd(ins, fieldname):
        return ins.get(fieldval[fieldname]) if fieldname in fieldval else None

    def reg(v):
        if isinstance(v, float) and v.is_integer():
            return int(v)
        return v if isinstance(v, int) else 0

    insns = []
    for pc, ins in enumerate(order):
        op = ins.get(OPFv)
        nxt = pcn(ins.get(NXFv))
        node_d = {"pc": pc, "op": op if isinstance(op, int) else -1,
                  "a": 0, "b": 0, "c": 0, "kind": "NOP", "succ": [nxt]}
        d = desc.get(op)
        if d:
            _emit_node(node_d, d, ins, opd, reg, pcn, fieldval)
        insns.append(node_d)
    return {"target": "psu", "constants": [None],
            "functions": [{"id": "main", "name": "main", "params": 0,
                           "start": 0, "upvals": [], "instructions": insns}]}


def _emit_node(node, d, ins, opd, reg, pcn, fieldval):
    from vm_eval import LuaTable
    kind = d[0]
    if kind == "RETURN":
        node.update(kind="RETURN", a=0, b=1, succ=[])
    elif kind == "LOADK":
        nf = d[1]
        const = opd(ins, d[2]) if d[2] else (d[3] if len(d) > 3 else None)
        node.update(kind="LOADK", a=reg(opd(ins, nf)), const=const)
    elif kind == "NEWTABLE":
        node.update(kind="NEWTABLE", a=reg(opd(ins, d[1])))
    elif kind == "TABGET":         # R[nf] = T[key]. 키 문자열이면 전역으로 렌더.
        node.update(kind="GETGLOBAL", a=reg(opd(ins, d[1])), const=opd(ins, d[2]))
    elif kind == "TABSET":         # T[key] = R[nf]
        node.update(kind="SETGLOBAL", a=reg(opd(ins, d[1])), const=opd(ins, d[2]))
    elif kind == "MOVE":
        node.update(kind="MOVE", a=reg(opd(ins, d[1])), b=reg(opd(ins, d[2])))
    elif kind == "GETTABLE":
        node.update(kind="GETTABLE_K", a=reg(opd(ins, d[1])),
                    b=reg(opd(ins, d[2])), c=0, const=opd(ins, d[3]))
    elif kind == "SELF":
        node.update(kind="SELF", a=reg(opd(ins, d[1])), b=reg(opd(ins, d[2])),
                    c=0, const=opd(ins, d[3]))
    elif kind == "SETTABLE_K":     # R[nf][key] = R[cf]
        node.update(kind="SETTABLE_K", a=reg(opd(ins, d[3])),
                    b=reg(opd(ins, d[1])), c=0, const=opd(ins, d[2]))
    elif kind == "SETTABLE_KV":    # R[nf][key] = const
        cv = opd(ins, d[3]) if d[3] else d[4]
        node.update(kind="SETTABLE_KV", a=reg(opd(ins, d[1])),
                    const=opd(ins, d[2]), constC=cv)
    elif kind == "BINOP":
        node.update(kind="BINOP", a=reg(opd(ins, d[1])), b=reg(opd(ins, d[2])),
                    c=reg(opd(ins, d[3])), opstr=d[4])
    elif kind == "CALL":
        a = reg(opd(ins, d[1]))
        limit_field, fixed_n = (d[3], d[4]) if len(d) > 4 else (None, None)
        if limit_field is not None:           # args R[a+1 .. R[limit]] → nargs
            b = max(reg(opd(ins, limit_field)) - a, 0) + 1
        elif fixed_n is not None:             # 직접 인자 N개
            b = fixed_n + 1
        else:
            b = 0                             # 가변(top 까지)
        node.update(kind="CALL", a=a, b=b, c=(2 if d[2] else 1))
    elif kind == "COND":
        a = reg(opd(ins, d[1]))
        # 분기 타깃: 명령어 필드 중 LuaTable 인 것(점프 대상)
        tgt = -1
        for fv in fieldval.values():
            v = ins.get(fv)
            if isinstance(v, LuaTable):
                tgt = pcn(v); break
        cmp_const = opd(ins, d[2]) if d[2] else None
        node.update(kind="COND", a=a, c=0, cond="{A} == {KC}",
                    constC=cmp_const, branch=True, succ=[tgt, node["succ"][0]])
    elif kind == "GETTABLE_R":     # R[a] = R[b][R[c]] (동적 키)
        node.update(kind="GETTABLE", a=reg(opd(ins, d[1])),
                    b=reg(opd(ins, d[2])), c=reg(opd(ins, d[3])))
    elif kind == "SETTABLE":       # R[table][R[key]] = R[val] (동적 키)
        node.update(kind="SETTABLE", a=reg(opd(ins, d[1])),
                    b=reg(opd(ins, d[2])), c=reg(opd(ins, d[3])))
    elif kind == "SETLIST":        # 루프 table populate(superop unfuse 미구현) → 주석
        node.update(kind="SETLIST")
    elif kind == "CLOSURE":        # R[nf] = 중첩 proto 클로저(콜백 등)
        node.update(kind="CLOSURE", a=reg(opd(ins, d[1])), b=0)
    else:
        node.update(kind="NOP")


def to_ir(src: str) -> dict | None:
    if not _looks_psu(src):
        return None
    cap = _capture(src)
    if cap is None:
        return None
    it, node, env, names = cap
    try:
        desc, meta = _classify(it, node, env, names)
        if not meta.get("regtab"):
            return None
        return _walk_and_emit(it, node, env, names, desc, meta)
    except Exception:
        return None


if __name__ == "__main__":
    import vm_frontends
    raise SystemExit(vm_frontends.cli_main("psu"))
