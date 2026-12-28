"""Render normalized VM instructions as Lua expressions and control flow."""
from __future__ import annotations

import re


def _may_raise(rhs: str) -> bool:
    """RHS 가 런타임 에러를 낼 수 있나(산술/concat/비교/인덱싱/길이/단항).

    Lua 는 nil·잘못된 타입 피연산자에 대해 이들 연산에서 error 를 던지므로,
    결과가 미사용이어도 '부작용 있는' 문장으로 보고 죽은코드 제거에서 보존한다.
    순수 copy/리터럴/이름(연산자 없음)은 False → 그대로 정리되어 가독성 유지."""
    s = re.sub(r'"(?:[^"\\]|\\.)*"', '""', rhs)        # 문자열 리터럴 제거(오탐 방지)
    if "[" in s or ".." in s:                          # 인덱싱 / concat
        return True
    if re.search(r" [-+*/%^] | <=? | >=? ", s):        # 이항 산술/비교(공백 둘러쌈)
        return True
    if re.search(r"(?:^|[(,]\s*)[#-]\s*[A-Za-z_(]", s):  # 단항 #len / -neg
        return True
    return False


def _dce(body, pinned=None):
    """죽은-store 제거 + copy-prop: 어디서도 안 읽히는 레지스터 대입 삭제,
    결과 미사용 호출은 LHS 떼어 문장화(`print = print(...)` -> `print(...)`).

    보수적: 토큰(lhs)이 **다른 줄**에 한 번도 안 나오면만 처리(분기/클로저 안전).
    pinned: top-level 클로저가 upvalue 로 캡처하는 레지스터(다른 함수에서 읽히므로
    이 함수 내부에선 미사용처럼 보여도 제거하면 안 됨)."""
    pinned = pinned or set()
    lines = list(body)
    changed = True
    while changed:
        changed = False
        out = []
        for i, ln in enumerate(lines):
            m = re.match(r"^(\s*)([A-Za-z_]\w*) = (.+)$", ln)
            if not m:
                out.append(ln)
                continue
            indent, lhs, rhs = m.group(1), m.group(2), m.group(3)
            if lhs in pinned or ";" in rhs:   # 캡처 대상 / 결합문(부작용 포함) 보존
                out.append(ln)
                continue
            tok = re.compile(rf"\b{re.escape(lhs)}\b")
            # lhs 가 **읽히는** 줄만 참조로 침(평범한 재대입 `lhs = ...` 의 LHS 는 read 아님)
            # → write-only 스크래치(예: for bound 로 인라인 후 죽은 r4=1)도 제거 가능.
            asgn = re.compile(rf"^\s*{re.escape(lhs)} = (.*)$")
            ref_other = False
            for j in range(len(lines)):
                if j == i:
                    continue
                am = asgn.match(lines[j])
                if tok.search(am.group(1) if am else lines[j]):
                    ref_other = True
                    break
            if not ref_other:
                is_call = re.search(r"\w\(", rhs) is not None
                if is_call:                       # 결과 미사용 호출 -> 문장
                    out.append(indent + rhs)
                    changed = True
                    continue
                if re.fullmatch(r"[rt]\d+", lhs):  # 순수 스크래치 대입
                    if _may_raise(rhs):            # 에러 유발 가능 → 부작용, 보존
                        out.append(ln)
                        continue
                    changed = True                 # 진짜 죽은 store -> 삭제
                    continue
            out.append(ln)
        lines = out
    return lines


_ATOM = re.compile(r'^([rt]\d+|[A-Za-z_][\w.]*|"(?:[^"\\]|\\.)*"|-?\d+\.?\d*|true|false|nil|\.\.\.)$')
_CTRL = re.compile(r'^(if |elseif |while |for |else\b|end\b|::|goto |do$|repeat\b|until |return\b|local \w+ = function)')


def _copyprop(lines, pinned=None):
    """flow-sensitive copy-propagation. 분기/제어 경계에서 copies 를 비워 안전.

    직선 구간 안에서 `rX = <atom>`(레지스터/이름/리터럴) 를 추적해 이후 사용처를
    그 값으로 치환 → 죽은 copy 는 _dce 가 제거. astro 의 r14=r15;r13=r14 체인 정리.
    pinned 레지스터는 copy 로 기록하지 않아(=치환·삭제 금지) 정의를 보존한다.
    """
    pinned = pinned or set()
    out, copies = [], {}

    def resolve(tok):
        seen = set()
        while tok in copies and tok not in seen:
            seen.add(tok)
            tok = copies[tok]
        return tok

    def subst(text):
        return re.sub(r'\b[rt]\d+\b', lambda m: resolve(m.group(0)), text)

    for ln in lines:
        s = ln.strip()
        if _CTRL.match(s):                       # 제어 경계 → copies 무효화
            # 숫자 for 의 start/limit/step 은 루프 진입 전 1회 평가 → copies 비우기
            # 전에 그 표현식만 치환(`for r7=r4,r5,r6` → `for r7=1,10,1`).
            mf = re.match(r'^(\s*for\s+[\w,\s]+=)(.*?)(\s+do\s*)$', ln)
            out.append(mf.group(1) + subst(mf.group(2)) + mf.group(3)
                       if mf else ln)
            copies.clear()
            continue
        m = re.match(r'^(\s*)([rt]\d+) = (.+)$', ln)
        if m:
            indent, lhs, rhs = m.groups()
            rhs2 = subst(rhs)
            copies = {k: v for k, v in copies.items() if k != lhs and v != lhs}
            if lhs not in pinned and _ATOM.match(rhs2.strip()) \
                    and not re.search(r'\w\(', rhs2):
                copies[lhs] = rhs2.strip()       # 순수 atom 만 추적
            out.append(f'{indent}{lhs} = {rhs2}')
        else:                                    # 문장(호출/settable/...) — 읽기 치환
            mlhs = re.match(r'^\s*([rt]\d+)\[', ln)   # rX[..]=.. 는 rX 값 유지
            out.append(subst(ln))
            if mlhs is None:
                m2 = re.match(r'^\s*([rt]\d+)\b', ln)  # rX = call 류: rX 무효화
                if m2:
                    copies = {k: v for k, v in copies.items()
                              if k != m2.group(1) and v != m2.group(1)}
    return out


def _dse(lines, pinned=None):
    """flow-sensitive dead-store 제거: 읽히기 전에 덮어쓰인 순수 대입 삭제.
    제어 경계에서 pending 비움(다른 분기서 읽힐 수 있어 보수적).
    pinned 레지스터는 추적/삭제 대상에서 제외(클로저가 캡처)."""
    pinned = pinned or set()
    out, pending = [], {}      # pending: reg -> out 안의 (아직 안 읽힌) 순수 def 인덱스
    for ln in lines:
        s = ln.strip()
        if _CTRL.match(s):
            pending.clear()
            out.append(ln)
            continue
        m = re.match(r'^(\s*)([rt]\d+) = (.+)$', ln)
        if m:
            lhs, rhs = m.group(2), m.group(3)
            for r in set(re.findall(r'\b[rt]\d+\b', rhs)):   # rhs 읽기 → 사용됨
                pending.pop(r, None)
            if lhs in pinned or ";" in rhs:                   # 캡처 대상/결합문 — 보존
                out.append(ln)
                pending.pop(lhs, None)
                continue
            if lhs in pending:                                # 이전 순수 def 미사용 → 삭제
                out[pending[lhs]] = None
            out.append(ln)
            if re.search(r'\w\(', rhs) or _may_raise(rhs):    # 호출/에러가능 — DSE 금지
                pending.pop(lhs, None)
            else:
                pending[lhs] = len(out) - 1
        else:
            for r in set(re.findall(r'\b[rt]\d+\b', ln)):     # 문장 읽기
                pending.pop(r, None)
            out.append(ln)
    return [x for x in out if x is not None]


def _lit(v) -> str:
    if isinstance(v, bool):                 # bool 은 int 의 하위형 → 문자열보다 먼저
        return "true" if v else "false"
    if v is None:
        return "nil"
    if isinstance(v, str):
        if v.startswith("#"):
            return f"K{v}"
        s = v.replace("\\", "\\\\").replace('"', '\\"')
        s = s.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
        # 그 외 제어문자(raw 개행/탭은 Lua "..." 안에서 문법오류) → 십진 이스케이프
        s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]",
                   lambda m: "\\" + str(ord(m.group())), s)
        return '"' + s + '"'
    if isinstance(v, float) and v.is_integer():   # 255.0 → 255 (Lua 수치 동일, 가독성)
        return str(int(v))
    return str(v)


_LUA_KW = {"and", "break", "do", "else", "elseif", "end", "false", "for",
           "function", "goto", "if", "in", "local", "nil", "not", "or",
           "repeat", "return", "then", "true", "until", "while"}


def _ident_key(v) -> bool:
    """const 키가 Lua 식별자(예약어 아님) → `t.key` dot 접근 가능한가."""
    return (isinstance(v, str) and re.fullmatch(r"[A-Za-z_]\w*", v) is not None
            and v not in _LUA_KW)


def _field(base: str, n: dict, idx: int) -> str:
    """테이블 const-키 접근을 식별자면 `base.key`, 아니면 `base[lit]` 로 렌더."""
    if "const" in n and _ident_key(n["const"]):
        return f"{base}.{n['const']}"
    key = _lit(n["const"]) if "const" in n else f"K[{idx}]"
    return f"{base}[{key}]"


def _dyn_index(base: str, key: str) -> str:
    """동적 키 인덱싱: 키 표현식이 식별자 문자열 리터럴이면 `base.name`, 아니면 `base[key]`.

    copyprop 으로 키 레지스터가 문자열 상수로 풀린 경우(`coroutine["wrap"]`)를
    dot 으로 sugar. 키는 인덱스 위치임이 확실하므로 문자열 본문 오염 위험 없음."""
    m = re.fullmatch(r'"([A-Za-z_]\w*)"', key)
    if m and m.group(1) not in _LUA_KW:
        return f"{base}.{m.group(1)}"
    return f"{base}[{key}]"


def decompile(ir: dict) -> str:
    consts = ir.get("constants", [])
    funcs = {f["id"]: f for f in ir["functions"]}
    # 클로저로 생성되는(=인라인될) 함수 id 수집. 단 생성 지점이 **도달가능**할
    # 때만 — JIT 로 끊긴 영역의 CLOSURE 는 인라인 못 하니 그 함수는 top-level 로.
    # 생성 지점이 도달가능하고 부모가 직선형일 때만 인라인(분기형 main 의 클로저는
    # 레지스터 추적을 안 하므로 top-level 로 둔다 - 함수 누락 방지).
    inlined = set()
    for f in ir["functions"]:
        reach = _reachable(f)
        if _branchy(f, reach):
            continue
        for n in f["instructions"]:
            if n["kind"] == "CLOSURE" and n["pc"] in reach:
                inlined.add(f"F{n['b']}")

    # 클로저 생성 지점(부모) 매핑: 인라인되지 못해 top-level 로 빠지는 클로저의
    # from-reg upvalue 를 부모 레지스터(언랩된 청크에선 전역으로 노출됨)에 직접
    # 바인딩하기 위함. site: child_id -> (parent_id, parent_params)
    site = {}
    for f in ir["functions"]:
        for n in f["instructions"]:
            if n["kind"] == "CLOSURE":
                site.setdefault(f"F{n['b']}", (f["id"], f["params"]))

    top = [f for f in ir["functions"] if f["id"] not in inlined]
    upnames = {}          # child_id -> {upval_idx: 부모 변수명}  (GETUPVAL 치환용)
    pinned = {}           # parent_id -> {레지스터 변수명}        (최적화 보존용)
    for f in top:
        s = site.get(f["id"])
        if not s:
            continue
        pid, pparams = s
        names = {}
        for i, desc in enumerate(f.get("upvals", [])):
            if desc["from"] == "reg":
                nm = f"a{desc['idx']}" if desc["idx"] < pparams else f"r{desc['idx']}"
                names[i] = nm
                pinned.setdefault(pid, set()).add(nm)
        if names:
            upnames[f["id"]] = names

    # entry(청크) = 어떤 클로저의 자식도 아닌 top-level 함수 → 래퍼 없이 최상위로.
    roots = {f["id"] for f in top if f["id"] not in site}

    out = [f"-- {ir.get('target','?')} static decompile (universal backend)"]
    if len(consts) > 1:
        out.append("-- constants:")
        for i, v in enumerate(consts[1:], start=1):
            out.append(f"--   K[{i}] = {v!r}")
        out.append("")

    ctx = {"funcs": funcs, "consts": consts, "fn_ctr": [0], "emitting": set()}
    for fn in top:
        un = upnames.get(fn["id"], {})
        pin = pinned.get(fn["id"], set())
        if fn["id"] in roots:                    # 최상위 청크: 래핑/end 없이 방출
            out.append(f"-- [entry] {fn.get('name', fn['id'])} chunk (top-level)")
            out += _emit_func(fn, ctx, un, 0, pinned=pin, wrap=False)
        else:
            out += _emit_func(fn, ctx, un, 0, header=True, pinned=pin)
        out.append("")
    return "\n".join(out)


# ---- 함수 방출 -----------------------------------------------------------

def _branchy(fn, reach) -> bool:
    return any(n.get("branch") or n["kind"] == "PATCHED"
               for n in fn["instructions"] if n["pc"] in reach)


def _reachable(fn) -> set[int]:
    insns = {n["pc"]: n for n in fn["instructions"]}
    seen, stack = set(), [fn["start"]]
    while stack:
        pc = stack.pop()
        if pc in seen or pc not in insns:
            continue
        seen.add(pc)
        for s in insns[pc].get("succ", []):
            if s >= 0:
                stack.append(s)
    return seen


def _emit_func(fn, ctx, upval_names, indent, header=True, name=None,
               pinned=None, wrap=True):
    """함수 하나를 Lua 로. upval_names: {upval_idx: 부모 스코프 변수명}.
    pinned: 클로저가 캡처해 보존해야 할 레지스터 변수명 집합.
    wrap=False 면 function/end 래퍼 없이 본문만(최상위 청크용)."""
    pinned = pinned or set()
    ind = "  " * indent
    params = ", ".join(f"a{i}" for i in range(fn["params"])) or "..."
    if wrap and header:
        nm = name or fn.get("name", fn["id"])
        head = f"{ind}function {nm}({params})"
    elif wrap:
        head = f"{ind}function({params})"
    reach = _reachable(fn)
    frame = {}                                                   # 콜프레임 합성 상태
    binner = indent + 1 if wrap else indent                     # 본문 들여쓰기 깊이
    if not _branchy(fn, reach):
        body = _linear(fn, reach, ctx, upval_names, binner, frame)
    else:
        body = _structured(fn, reach, upval_names, binner, frame)
        if body is None:                                          # 구조화 실패 -> goto
            body = _emit_blocks(fn, reach, ctx, upval_names, binner)
    for _ in range(6):                           # copy-prop + DSE + DCE 를 fixpoint 까지
        nb = _dce(_dse(_copyprop(body, pinned), pinned), pinned)
        if nb == body:
            break
        body = nb
    if not wrap:
        return body
    return [head] + body + [f"{ind}end"]


# ---- (c) 구조화 제어흐름 복원 -------------------------------------------

def _build_blocks(fn, reach):
    """기본블록 분할 -> (blocks{leader:[pc..]}, bsucc{leader:[leader..]}, last{leader:pc})."""
    insns = {n["pc"]: n for n in fn["instructions"]}
    succ = {pc: [s for s in insns[pc].get("succ", []) if s in reach]
            for pc in reach}
    preds = {pc: [] for pc in reach}
    for pc in reach:
        for s in succ[pc]:
            preds[s].append(pc)
    leaders = {fn["start"]}
    for pc in reach:
        if len(preds[pc]) != 1 or len(succ[preds[pc][0]]) != 1:
            leaders.add(pc)
    blocks, bsucc, last = {}, {}, {}
    for ld in leaders:
        seq, cur = [ld], ld
        while len(succ[cur]) == 1 and succ[cur][0] not in leaders \
                and succ[cur][0] in reach:
            cur = succ[cur][0]
            seq.append(cur)
        blocks[ld] = seq
        last[ld] = cur
        bsucc[ld] = succ[cur]
    return blocks, bsucc, last, insns


def _doms(entry, nodes, succ):
    """반복적 지배자(idom) 계산."""
    order, seen = [], set()
    st = [entry]
    while st:                                   # 역후위순서용 DFS
        x = st.pop()
        if x in seen:
            continue
        seen.add(x); order.append(x)
        st.extend(succ.get(x, []))
    rpo = order
    pos = {n: i for i, n in enumerate(rpo)}
    preds = {n: [] for n in nodes}
    for n in nodes:
        for s in succ.get(n, []):
            preds[s].append(n)
    idom = {entry: entry}

    def inter(a, b):
        while a != b:
            while pos[a] > pos[b]:
                a = idom[a]
            while pos[b] > pos[a]:
                b = idom[b]
        return a
    changed = True
    while changed:
        changed = False
        for n in rpo:
            if n == entry:
                continue
            new = None
            for p in preds[n]:
                if p in idom:
                    new = p if new is None else inter(p, new)
            if new is not None and idom.get(n) != new:
                idom[n] = new; changed = True
    return idom


def _structured(fn, reach, upval_names, indent, frame=None):
    """블록 CFG -> 중첩 if/while. 깔끔히 안 되면 None(goto 폴백)."""
    if frame is None:
        frame = {}
    blocks, bsucc, last, insns = _build_blocks(fn, reach)
    entry = fn["start"]
    nodes = list(blocks)
    idom = _doms(entry, nodes, bsucc)
    # 후위지배자 = 역CFG 의 지배자(가상 exit 로 종단블록 묶음)
    rsucc = {n: [] for n in nodes}
    exits = [n for n in nodes if not bsucc[n] or any(s < 0 for s in bsucc[n])
             or insns[last[n]]["kind"] == "RETURN"]
    for n in nodes:
        for s in bsucc[n]:
            if s in rsucc:
                rsucc[s].append(n)
    VEXIT = -99
    rsucc2 = {VEXIT: list(exits)}
    for n in nodes:
        rsucc2[n] = [p for p in nodes if n in bsucc.get(p, [])]
    for e in exits:
        rsucc2[e].append(VEXIT)
    ipdom = _doms(VEXIT, nodes + [VEXIT], rsucc2)

    def rd_for(i):
        return f"a{i}" if i < fn["params"] else f"r{i}"

    # 자연 루프: back-edge n->h (h 가 n 을 지배)
    loop_hdr = {}
    for n in nodes:
        for s in bsucc[n]:
            h = s
            d = n
            while d in idom and d != entry:
                if d == h:
                    loop_hdr.setdefault(h, set()).add(n)
                    break
                d = idom[d]
    ind = "  " * indent
    emitted = set()
    fail = [False]

    def block_stmts(ld):
        out = []
        for pc in blocks[ld]:
            s = _stmt(insns[pc], rd_for, upval_names, frame)
            if s and not s.startswith("return"):
                out.append(s)
        return out

    def region(n, stop, depth):
        out = []
        while n is not None and n != stop and n != VEXIT:
            if depth > 400:
                fail[0] = True
                return out
            if n in emitted:
                # 공유 return-tail(여러 분기가 합류하는 종단 return)은 early-return
                # 가드절 패턴 → 각 분기서 중복 방출 허용(구조화 실패시키지 않음).
                if not bsucc.get(n) and insns[last[n]]["kind"] == "RETURN":
                    ii = "  " * (indent + depth)
                    out += [ii + s for s in block_stmts(n)]
                    out.append(ii + (_stmt(insns[last[n]], rd_for, upval_names)
                                     or "return"))
                    return out
                fail[0] = True
                return out
            emitted.add(n)
            ii = "  " * (indent + depth)
            cnf = insns[last[n]]
            if cnf["kind"] == "FORPREP":            # 숫자 for 헤더
                a = cnf["a"]
                body_b, exit_b = (bsucc[n] + [None, None])[:2]
                out += [ii + s for s in block_stmts(n)]
                out.append(f"{ii}for {rd_for(a + 3)} = {rd_for(a)}, "
                           f"{rd_for(a + 1)}, {rd_for(a + 2)} do")
                out += region(body_b, exit_b, depth + 1)
                out.append(f"{ii}end")
                n = exit_b
                continue
            if cnf["kind"] == "FORLOOP":            # for latch — 바디만(for 가 back-edge 처리)
                out += [ii + s for s in block_stmts(n)]
                return out
            if n in loop_hdr:                       # while 루프 헤더
                cond_pc = last[n]
                cn = insns[cond_pc]
                out += [ii + s for s in block_stmts(n)]
                if not cn.get("branch") or len(bsucc[n]) != 2:
                    fail[0] = True; return out
                t, f = bsucc[n]                      # t=cond참, f=거짓
                # 루프 본문 = back-edge 로 헤더 도는 쪽; 탈출 = 나머지
                inb, outb = (t, f) if _reaches_back(t, n, bsucc, idom) else (f, t)
                cond = _cond_text(cn, rd_for)
                if inb == f:                         # 거짓일 때 본문 -> 조건 부정
                    cond = f"not ({cond})"
                out.append(f"{ii}while {cond} do")
                out += region(inb, n, depth + 1)
                out.append(f"{ii}end")
                n = outb
                continue
            cn = insns[last[n]]
            out += [ii + s for s in block_stmts(n)]
            if cn["kind"] == "RETURN":
                out.append(ii + (_stmt(cn, rd_for, upval_names) or "return"))
                return out
            sc = bsucc[n]
            if len(sc) == 2 and cn.get("branch"):    # if/else
                join = ipdom.get(n)
                t, f = sc
                cond = _cond_text(cn, rd_for)
                tb = region(t, join, depth + 1)
                fb = region(f, join, depth + 1)
                if fb:
                    out.append(f"{ii}if {cond} then")
                    out += tb
                    out.append(f"{ii}else")
                    out += fb
                    out.append(f"{ii}end")
                else:
                    out.append(f"{ii}if {cond} then")
                    out += tb
                    out.append(f"{ii}end")
                n = join
            elif len(sc) == 1:
                n = sc[0]
            else:
                return out
        return out

    lines = region(entry, None, 0)
    if fail[0] or len(emitted) < len(nodes):         # 불완전/비환원 -> goto 폴백
        return None
    return lines


def _reaches_back(start, header, bsucc, idom):
    """start 에서 header 로 돌아오는 back-edge 경로가 있나(루프 본문 판정)."""
    seen, st = set(), [start]
    while st:
        x = st.pop()
        if x == header:
            return True
        if x in seen:
            continue
        seen.add(x)
        for s in bsucc.get(x, []):
            if s != header and s >= 0:
                st.append(s)
            elif s == header:
                return True
    return False


def _linear(fn, reach, ctx, upval_names, indent, frame=None):
    """직선형 함수: 레지스터 심볼릭 실행으로 표현식 인라인."""
    if frame is None:
        frame = {}
    ind = "  " * indent
    insns = {n["pc"]: n for n in fn["instructions"]}
    consts = ctx["consts"]
    reg, lines, tmp, mbase = {}, [], [0], [None]
    held = {}            # reg -> 아직 안 읽힌 raise-가능 심볼릭 값(미사용 시 flush 대상)
    methodreg = set()    # SELF 로 `base:method` 참조를 담은 reg → 다음 CALL 에서 self 생략

    def regname(i):
        return f"a{i}" if i < fn["params"] else f"r{i}"

    def rd(i):
        held.pop(i, None)                    # 읽힘 → 인라인되어 소비됨
        return reg.get(i, regname(i))

    def setreg(a, val, track):
        # 직전 값이 안 읽힌 채 덮어써지면(track 무관) error 보존 위해 문장으로 방출.
        if a in held:
            lines.append(f"{ind}{regname(a)} = {held.pop(a)}")
        methodreg.discard(a)                 # 덮어쓰면 메서드-참조 무효
        reg[a] = val
        if track and _may_raise(val):        # 에러 유발 가능 값 → 소비 전까지 추적
            held[a] = val

    def flush_all():
        for a in list(held):                 # 미사용 raise-가능 값 → 문장화(에러 보존)
            lines.append(f"{ind}{regname(a)} = {held.pop(a)}")

    pc, seen = fn["start"], set()
    while pc in insns and pc not in seen:
        seen.add(pc)
        n = insns[pc]
        k, a, b, c = n["kind"], n["a"], n["b"], n["c"]
        if k == "MOVE":
            setreg(a, rd(b), True)             # raise-가능 값 전파 가능 → 추적
        elif k == "LOADK":
            setreg(a, _lit(n["const"]) if "const" in n else f"K[{b}]", False)
        elif k == "GETGLOBAL":
            setreg(a, n["const"] if ("const" in n and isinstance(n["const"], str)
                    and not n["const"].startswith("#")) else f"_G[K[{b}]]", False)
        elif k == "LOADIMM":
            setreg(a, str(b), False)
        elif k == "LOADNIL":
            setreg(a, "nil", False)
        elif k == "GETUPVAL":
            setreg(a, upval_names.get(b, f"U{b}"), False)
        elif k == "SETUPVAL":
            lines.append(f"{ind}{upval_names.get(b, f'U{b}')} = {rd(a)}")
        elif k == "BINOP":
            setreg(a, f"({rd(b)} {n.get('opstr','?')} {rd(c)})", True)
        elif k == "BINOP_KC":
            kv = _lit(n["const"]) if "const" in n else f"K[{c}]"
            setreg(a, f"({rd(b)} {n.get('opstr','?')} {kv})", True)
        elif k == "BINOP_KB":
            kv = _lit(n["const"]) if "const" in n else f"K[{b}]"
            setreg(a, f"({kv} {n.get('opstr','?')} {rd(c)})", True)
        elif k == "UNOP":
            setreg(a, f"({n.get('opstr','?')}{rd(b)})", True)
        elif k == "NEWTABLE":
            setreg(a, "{}", False)
        elif k == "GETTABLE":
            setreg(a, _dyn_index(rd(b), rd(c)), True)
        elif k == "GETTABLE_K":
            setreg(a, _field(rd(b), n, c), True)
        elif k == "GETTABLE_I":
            setreg(a, f"{rd(b)}[{c + 1}]", True)
        elif k == "SETGLOBAL":
            nm = n["const"] if ("const" in n and isinstance(n["const"], str)
                                and not n["const"].startswith("#")) else f"_G[K[{b}]]"
            lines.append(f"{ind}{nm} = {rd(a)}")
        elif k == "SETTABLE_K":
            lines.append(f"{ind}{_field(rd(b), n, c)} = {rd(a)}")
        elif k == "SETTABLE_I":
            lines.append(f"{ind}{rd(b)}[{c + 1}] = {rd(a)}")
        elif k == "SETTABLE":
            lines.append(f"{ind}{_dyn_index(rd(a), rd(b))} = {rd(c)}")
        elif k == "SELF":                     # R[A+1]=R[B]; R[A]=R[B][K] (메서드 준비)
            base = rd(b)
            setreg(a + 1, base, False)        # self 인자 = base
            if "const" in n and _ident_key(n["const"]):
                setreg(a, f"{base}:{n['const']}", False)   # 메서드 참조(CALL 에서 소비)
                methodreg.add(a)
            else:                             # 식별자 아닌 키 → 일반 인덱스 폴백
                key = _lit(n["const"]) if "const" in n else f"K[{c}]"
                setreg(a, f"{base}[{key}]", True)
        elif k == "JMP":
            pass                              # 제어 op - 다음 pc 만, 부작용 없음
        elif k == "VARARG":
            setreg(a, "...", False)
            if b == 0:
                mbase[0] = a
        elif k == "CLOSURE":
            lines += _emit_closure(n, a, reg, rd, ctx, upval_names, lines, indent)
        elif k == "CALL":
            is_method = a in methodreg
            if b == 0:
                args = ([rd(mbase[0])] if mbase[0] is not None and mbase[0] > a
                        else [rd(i) for i in sorted(reg) if i > a])
            else:
                args = [rd(a + 1 + i) for i in range(b - 1)]
            if is_method and args:            # self 는 `:` 가 암묵 전달 → 첫 인자 제거
                args = args[1:]
            call = f"{rd(a)}({', '.join(args)})"
            if c == 1:
                lines.append(f"{ind}{call}")
                reg.pop(a, None)
            elif c == 0:
                setreg(a, call, False)
                mbase[0] = a
            else:
                tmp[0] += 1
                lines.append(f"{ind}local t{tmp[0]} = {call}")
                setreg(a, f"t{tmp[0]}", False)
        elif k == "RETURN":
            if b == 1:
                flush_all()                       # 미사용 raise-가능 값을 return 전에 방출
                lines.append(f"{ind}return")
            elif b == 0:
                top = (mbase[0] if mbase[0] is not None and mbase[0] >= a
                       else max([i for i in reg if i >= a], default=a))
                ret = ", ".join(rd(i) for i in range(a, top + 1))
                flush_all()
                lines.append(f"{ind}return " + ret)
            else:
                ret = ", ".join(rd(a + i) for i in range(b - 1))
                flush_all()
                lines.append(f"{ind}return " + ret)
        elif k == "LOADBOOL":
            setreg(a, "true" if b == 1 else "false", False)
        elif k == "NOP":
            pass
        else:                                    # 나머지(LOADK_SETGLOBAL/METHCALL/콜프로토콜 등)
            s = _stmt(n, rd, upval_names, frame)
            if s:
                lines.append(f"{ind}{s}")
            if k in ("LOADK_SETGLOBAL", "METHCALL"):
                reg[a] = rd(a)                   # 이후 참조용으로 이름 고정
        if k == "RETURN":
            break                                # return 뒤는 dead — 따라가지 않음
        succ = n.get("succ", [])
        pc = succ[0] if succ else -1
    flush_all()                                  # 끝까지 미사용된 raise-가능 값 보존
    return lines


def _emit_closure(n, a, reg, rd, ctx, upval_names, lines, indent):
    """(a) 클로저 인라인 네스팅 + upvalue 바인딩."""
    ind = "  " * indent
    child = ctx["funcs"].get(f"F{n['b']}")
    if child is None:
        reg[a] = f"F{n['b']}"
        return []
    pre, child_upvals = [], {}
    for i, desc in enumerate(child.get("upvals", [])):
        if desc["from"] == "reg":           # 부모 레지스터 by-ref 캡처
            r = desc["idx"]
            cur = rd(r)
            if not (cur.isidentifier()):     # 표현식이면 공유 지역변수로 승격
                cur = f"up{r}_{ctx['fn_ctr'][0]}"
                pre.append(f"{ind}local {cur} = {rd(r)}")
                reg[r] = cur
            child_upvals[i] = reg.get(r, cur)
        else:                                # 부모의 upvalue 재캡처
            child_upvals[i] = upval_names.get(desc["idx"], f"U{desc['idx']}")
    cid = child["id"]
    if cid in ctx.get("emitting", ()):       # 클로저 사이클(자식이 조상 참조) → 인라인
        reg[a] = cid                         # 안 하고 top-level 함수명으로 참조(무한재귀 방지)
        return pre
    ctx["fn_ctr"][0] += 1
    fname = f"fn{ctx['fn_ctr'][0]}"
    ctx.setdefault("emitting", set()).add(cid)
    try:
        body = _emit_func(child, ctx, child_upvals, indent, header=False)
    finally:
        ctx["emitting"].discard(cid)
    body[0] = f"{ind}local {fname} = " + body[0].lstrip()
    reg[a] = fname
    return pre + body


def _stmt(n, rd, upval_names, frame=None):
    """명령어 노드 -> Lua 문장(문자열) 또는 None(제어 전용/콜프레임 누적)."""
    k, a, b, c = n["kind"], n["a"], n["b"], n["c"]
    # 쪼개진 호출 프로토콜(CALLPREP/CALLRET=set-args/CALLEXEC) 합성: frame 에 누적 후 실행시 방출
    if frame is not None and k in ("CALLPREP", "CALLRET", "CALLEXEC"):
        if k == "CALLPREP":              # jU = {fr=A, fn=R[A]}
            frame.clear()
            frame["base"], frame["fn"] = a, rd(a)
            return None
        if k == "CALLRET":               # jU.args = R[fr+1 .. fr+B-1] (B=0이면 가변)
            if "base" in frame:
                frame["nargs"] = (b - 1) if b > 0 else None
            return None
        if k == "CALLEXEC":              # R[base] = R[base](args)
            if "base" in frame:
                base, fn, na = frame["base"], frame["fn"], frame.get("nargs")
                args = "..." if na is None else ", ".join(
                    rd(base + 1 + i) for i in range(max(na, 0)))
                frame.clear()
                return f"{rd(base)} = {fn}({args})"
            return "-- invoke pending call"

    def K(idx):
        return _lit(n["const"]) if "const" in n else f"K[{idx}]"

    if k == "MOVE":
        return f"{rd(a)} = {rd(b)}"
    if k == "LOADK":
        return f"{rd(a)} = {K(b)}"
    if k == "LOADIMM":
        return f"{rd(a)} = {b}"
    if k == "LOADNIL":
        return f"{rd(a)} = nil"
    if k == "GETGLOBAL":
        return f"{rd(a)} = {n['const'] if 'const' in n else f'_G[K[{b}]]'}"
    if k == "GETUPVAL":
        return f"{rd(a)} = {upval_names.get(b, f'U{b}')}"
    if k == "SETUPVAL":
        return f"{upval_names.get(b, f'U{b}')} = {rd(a)}"
    if k == "NEWTABLE":
        return f"{rd(a)} = {{}}"
    if k == "BINOP":
        return f"{rd(a)} = {rd(b)} {n.get('opstr','?')} {rd(c)}"
    if k == "BINOP_KC":
        return f"{rd(a)} = {rd(b)} {n.get('opstr','?')} {K(c)}"
    if k == "BINOP_KB":
        return f"{rd(a)} = {K(b)} {n.get('opstr','?')} {rd(c)}"
    if k == "UNOP":
        return f"{rd(a)} = {n.get('opstr','?')}{rd(b)}"
    if k == "GETTABLE":
        return f"{rd(a)} = {_dyn_index(rd(b), rd(c))}"
    if k == "GETTABLE_K":
        return f"{rd(a)} = {_field(rd(b), n, c)}"
    if k == "GETTABLE_I":
        return f"{rd(a)} = {rd(b)}[{c + 1}]"
    if k == "SETGLOBAL":
        return f"{n['const'] if 'const' in n else f'_G[K[{b}]]'} = {rd(a)}"
    if k == "SETTABLE_K":
        return f"{_field(rd(b), n, c)} = {rd(a)}"
    if k == "SETTABLE":                  # R[a][R[b]] = R[c] (동적 키)
        return f"{_dyn_index(rd(a), rd(b))} = {rd(c)}"
    if k == "SETTABLE_I":
        return f"{rd(b)}[{c + 1}] = {rd(a)}"
    if k == "SETTABLE_KV":               # R[A][const] = const (둘 다 상수 인라인)
        vv = _lit(n["constC"]) if "constC" in n else f"K[{c}]"
        return f"{_field(rd(a), n, b)} = {vv}"
    if k == "SELF":                      # R[A+1]=R[B]; R[A]=R[B][const]  (메서드 준비)
        return f"{rd(a + 1)} = {rd(b)}; {rd(a)} = {_field(rd(b), n, c)}"
    if k == "CLOSURE":
        return f"{rd(a)} = F{b}  -- closure"
    if k == "VARARG":
        return f"{rd(a)} = ..."
    if k == "LOADBOOL":
        return f"{rd(a)} = {'true' if b == 1 else 'false'}"
    if k == "NOP":
        return None                                  # 자가패치 — 출력 없음
    if k == "COND":
        return None                                  # 분기 전용 — 조건은 _cond_text 로 렌더
    if k == "LOADK_SETGLOBAL":
        kb = _lit(n["const"]) if "const" in n else f"K[{b}]"
        kc = n["constC"] if "constC" in n and isinstance(n["constC"], str) \
            and not n["constC"].startswith("#") else f"_G[K[{c}]]"
        # R[a]=K[b]; global=R[a] → 양쪽 모두 상수를 직접 대입(레지스터 상호참조
        # 제거)해 라인기반 copyprop 이 두 번째 절을 망가뜨리지 않게 한다.
        return f"{rd(a)} = {kb}; {kc} = {kb}"
    if k == "LOADK_CALL":                            # R[A]=K[B]; CALL R[C](R[C+1..])
        nargs = max(n.get("nargs", 1), 0)
        kb = _lit(n["const"]) if "const" in n else f"K[{b}]"
        args = [kb if (c + 1 + i) == a else rd(c + 1 + i) for i in range(nargs)]
        call = f"{rd(c)}({', '.join(args)})"
        nres = n.get("nres", 0)
        return call if nres <= 0 else f"{rd(c)} = {call}"
    if k in ("CALLPREP", "CALLRET", "CALLEXEC"):
        return None                      # frame 없을 때(없으면 무시)
    if k == "CALL":
        args = ", ".join(rd(a + 1 + i) for i in range(b - 1)) if b else "..."
        return f"{rd(a)}({args})" if c == 1 else f"{rd(a)} = {rd(a)}({args})"
    if k == "RETURN":
        if b == 1:
            return "return"
        return ("return " + ", ".join(rd(a + i) for i in range(b - 1))) if b > 1 \
            else "return ..."
    if k in ("JMP", "JMP_A", "FORPREP", "FORLOOP"):
        return None                      # for 헤더/latch — 구조화기가 `for`로 렌더
    if k == "PATCHED":
        return "-- <runtime-patched opcode>"
    if k == "SETLIST":               # 루프 table-populate superop(미unfuse) — 투명 주석
        return "-- SETLIST: table populate (loop superop, not unfused)"
    return f"-- op{n['op']} ({k}) A={a} B={b} C={c}"


def _cond_text(n, rd):
    """COND 템플릿 -> 실제 조건식. {A}/{C}->레지스터, {KC}->상수, {BOOLC}->bool."""
    t = n.get("cond", f"<op{n['op']}>")
    t = t.replace("{A}", rd(n["a"])).replace("{C}", rd(n["c"]))
    t = t.replace("{KC}", _lit(n["constC"]) if "constC" in n else f"K[{n['c']}]")
    t = t.replace("{BOOLC}", "true" if n["c"] == 1 else "false")
    return t


def _emit_blocks(fn, reach, ctx, upval_names, indent):
    """(b) 분기 함수: 명시적 레지스터 대입(블록 간 정확) + 실제 조건 + 라벨/goto.

    완전 if/while 구조화는 후속; 정확한 CFG 를 실제 조건/데이터흐름으로 표현한다.
    """
    ind = "  " * indent
    insns = {n["pc"]: n for n in fn["instructions"]}

    def rd(i):
        return f"a{i}" if i < fn["params"] else f"r{i}"

    def K(n, idx):
        return _lit(n["const"]) if "const" in n else f"K[{idx}]"

    lines = []
    for pc in sorted(reach):
        n = insns.get(pc)
        if n is None:
            continue
        lines.append(f"{ind}::L{pc}::")
        k, a, b, c = n["kind"], n["a"], n["b"], n["c"]
        st = None
        if k == "MOVE":
            st = f"{rd(a)} = {rd(b)}"
        elif k == "LOADK":
            st = f"{rd(a)} = {K(n, b)}"
        elif k == "LOADIMM":
            st = f"{rd(a)} = {b}"
        elif k == "LOADNIL":
            st = f"{rd(a)} = nil"
        elif k == "GETGLOBAL":
            st = f"{rd(a)} = {n['const'] if 'const' in n else f'_G[K[{b}]]'}"
        elif k == "GETUPVAL":
            st = f"{rd(a)} = {upval_names.get(b, f'U{b}')}"
        elif k == "SETUPVAL":
            st = f"{upval_names.get(b, f'U{b}')} = {rd(a)}"
        elif k == "NEWTABLE":
            st = f"{rd(a)} = {{}}"
        elif k == "BINOP":
            st = f"{rd(a)} = {rd(b)} {n.get('opstr','?')} {rd(c)}"
        elif k == "BINOP_KC":
            st = f"{rd(a)} = {rd(b)} {n.get('opstr','?')} {K(n, c)}"
        elif k == "BINOP_KB":
            st = f"{rd(a)} = {K(n, b)} {n.get('opstr','?')} {rd(c)}"
        elif k == "UNOP":
            st = f"{rd(a)} = {n.get('opstr','?')}{rd(b)}"
        elif k == "GETTABLE":
            st = f"{rd(a)} = {_dyn_index(rd(b), rd(c))}"
        elif k == "GETTABLE_K":
            st = f"{rd(a)} = {_field(rd(b), n, c)}"
        elif k == "GETTABLE_I":
            st = f"{rd(a)} = {rd(b)}[{c + 1}]"
        elif k == "SETGLOBAL":
            st = f"{n['const'] if 'const' in n else f'_G[K[{b}]]'} = {rd(a)}"
        elif k == "SETTABLE_K":
            st = f"{_field(rd(b), n, c)} = {rd(a)}"
        elif k == "SETTABLE":
            st = f"{_dyn_index(rd(a), rd(b))} = {rd(c)}"
        elif k == "SETTABLE_I":
            st = f"{rd(b)}[{c + 1}] = {rd(a)}"
        elif k == "CLOSURE":
            st = f"{rd(a)} = F{b}  -- closure"
        elif k == "VARARG":
            st = f"{rd(a)} = ..."
        elif k == "CALL":
            args = ", ".join(rd(a + 1 + i) for i in range(b - 1)) if b else "..."
            st = (f"{rd(a)} = {rd(a)}({args})" if c != 1 else f"{rd(a)}({args})")
        elif k in ("RETURN",):
            st = "return" if b == 1 else "return " + ", ".join(
                rd(a + i) for i in range(b - 1)) if b > 1 else "return ..."
        elif k in ("JMP", "JMP_A", "COND", "NOP"):
            st = None                                # 제어/무연산 전용 — 아래 분기로 렌더
        elif k == "FORLOOP":                         # R[a]+=R[a+2]; loopvar=R[a]
            st = f"{rd(a)} = {rd(a)} + {rd(a + 2)}; {rd(a + 3)} = {rd(a)}"
        elif k == "FORPREP":                         # loopvar(R[a+3]) = R[a]
            st = f"{rd(a + 3)} = {rd(a)}"
        elif k == "PATCHED":
            st = "-- <runtime-patched opcode>"
        else:
            st = f"-- op{n['op']} ({k}) A={a} B={b} C={c}"
        if st:
            lines.append(f"{ind}  {st}")
        succ = n.get("succ", [])
        if n.get("branch") and len(succ) == 2:
            lines.append(f"{ind}  if {_cond_text(n, rd)} then goto L{succ[0]} "
                         f"else goto L{succ[1]} end")
        elif k != "RETURN" and succ and succ[0] >= 0:
            lines.append(f"{ind}  goto L{succ[0]}")
        elif k != "RETURN":
            lines.append(f"{ind}  return")
    return lines
