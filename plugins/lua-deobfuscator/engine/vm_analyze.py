"""Identify VM dispatch structures and annotate recognizable opcode handlers."""
from __future__ import annotations

from ts_utils import parse

_BINOP_NAME = {
    "+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV", "//": "IDIV",
    "%": "MOD", "^": "POW", "..": "CONCAT",
    "==": "EQ", "~=": "NE", "<": "LT", "<=": "LE", ">": "GT", ">=": "GE",
    "&": "BAND", "|": "BOR", "~": "BXOR", "<<": "SHL", ">>": "SHR",
    "and": "AND", "or": "OR",
}


# ====================================================================
def annotate_vm(src: str) -> str:
    ctx = parse(src)
    if ctx.root.has_error:
        return src

    helpers = _resolve_helpers(ctx)       # name -> 연산 라벨(ADD 등)
    setters = _find_setters(ctx)          # 2-인자 register-set 함수 이름
    getters = _find_getters(ctx)          # 1-인자 register-get 함수 이름
    globals_tbls = _find_global_tables(ctx)

    dispatches = _find_dispatches(ctx)
    if not dispatches:
        return src

    inserts: dict[int, list[str]] = {}    # line_index -> 주석줄 리스트
    line_starts = _line_starts(src)

    def line_of(node):
        return _line_of_char(line_starts, ctx.cs(node))

    cls = _Classifier(ctx, helpers, setters, getters, globals_tbls)
    for opvar, branches, while_node, pcvar in dispatches:
        cls.pcvar = pcvar
        cls.state_vars = _state_vars(ctx, branches)
        wl = line_of(while_node)
        indent = _indent_at(src, line_starts, wl)
        sv = (" state=" + ",".join(sorted(cls.state_vars))) if cls.state_vars else ""
        inserts.setdefault(wl, []).append(
            f"{indent}-- ===== VM dispatch: pc-loop `{pcvar}` over opcode "
            f"`{opvar}`, {len(branches)} handlers{sv} =====")
        for anchor_block, opval, body in branches:
            # 핸들러 블록의 첫 문장 윗줄에 주석
            first = next((c for c in anchor_block.children if c.is_named), None)
            ln = line_of(first if first is not None else anchor_block)
            ind = _indent_at(src, line_starts, ln)
            label = cls.classify(body)
            inserts.setdefault(ln, []).append(
                f"{ind}-- [op {opval}] {label}")

    if not inserts:
        return src
    out = []
    for i, line in enumerate(src.split("\n")):
        for c in inserts.get(i, []):
            out.append(c)
        out.append(line)
    return "\n".join(out)


# --- 디스패처 탐지 --------------------------------------------------
_CMP = {"<", "<=", ">", ">=", "==", "~="}
_LO, _HI = -(1 << 62), (1 << 62)


def _find_dispatches(ctx):
    """[(opvar, [(anchor_node, opval_label, body_block)...], loop, pcvar), ...].

    equality 체인(`if op==A elseif op==B …`)과 이진탐색 트리
    (`if op<N then … else …` 중첩) 디스패치를 통합 처리한다.
    """
    out = []
    for node in ctx.walk():
        if node.type != "if_statement":
            continue
        opvar = _tested_var(ctx, node)
        if opvar is None:
            continue
        # 트리의 root 만 (부모가 같은 변수 if 이면 내부 노드)
        if _parent_tests(ctx, node, opvar):
            continue
        wh = _enclosing_loop(node)
        if wh is None:                     # 실행 루프 밖 → 디코더 함수 등 (오탐 방지)
            continue
        if not _opvar_in_loop(ctx, wh, opvar):
            continue
        leaves = []
        _extract(ctx, node, opvar, _LO, _HI, leaves, 0)
        if len(leaves) < 5:
            continue
        branches = []
        for lo, hi, block in leaves:
            branches.append((block, _fmt_range(lo, hi), block))
        pcvar = _loop_var(ctx, wh)
        out.append((opvar, branches, wh, pcvar))
    return out


def _fmt_range(lo, hi):
    if lo == _LO and hi == _HI:
        return "?"
    if lo == _LO:
        return f"<={hi}"
    if hi == _HI:
        return f">={lo}"
    if lo == hi:
        return str(lo)
    if lo > hi:
        return "?"
    return f"{lo}..{hi}"


def _tested_var(ctx, ifnode):
    """if 의 첫 조건이 `VAR <cmp> const` 면 VAR, 아니면 None."""
    cond = next((c for c in ifnode.children if c.is_named and c.type
                 not in ("block", "elseif_statement", "else_statement")), None)
    p = _parse_cmp(ctx, cond) if cond is not None else None
    return p[0] if p else None


def _parse_cmp(ctx, node):
    """`VAR <cmp> NUMBER` (또는 NUMBER<cmp>VAR) → (var, relop_정규화, N)."""
    if node is None:
        return None
    if node.type == "parenthesized_expression":
        inner = ctx.named_children(node)
        return _parse_cmp(ctx, inner[0]) if inner else None
    if node.type != "binary_expression":
        return None
    named = ctx.named_children(node)
    if len(named) != 2:
        return None
    op = ctx.text(node.children[1])
    if op not in _CMP:
        return None
    a, b = named
    if a.type == "identifier" and b.type == "number":
        try:
            return (ctx.text(a), op, int(ctx.text(b)))
        except ValueError:
            return None
    if b.type == "identifier" and a.type == "number":
        flip = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "~=": "~="}
        try:
            return (ctx.text(b), flip[op], int(ctx.text(a)))
        except ValueError:
            return None
    return None


def _parent_tests(ctx, node, opvar):
    p = node.parent
    while p is not None and p.type in ("block", "elseif_statement",
                                       "else_statement"):
        p = p.parent
    return p is not None and p.type == "if_statement" \
        and _tested_var(ctx, p) == opvar


def _split_range(lo, hi, relop, n):
    """(then_lo, then_hi), (else_lo, else_hi)."""
    if relop == "<":
        return (lo, min(hi, n - 1)), (max(lo, n), hi)
    if relop == "<=":
        return (lo, min(hi, n)), (max(lo, n + 1), hi)
    if relop == ">":
        return (max(lo, n + 1), hi), (lo, min(hi, n))
    if relop == ">=":
        return (max(lo, n), hi), (lo, min(hi, n - 1))
    if relop == "==":
        return (n, n), (lo, hi)            # else: 구멍은 무시(다음 분기가 좁힘)
    if relop == "~=":
        return (lo, hi), (n, n)
    return (lo, hi), (lo, hi)


def _extract(ctx, ifnode, opvar, lo, hi, out, depth):
    if depth > 60:
        return
    remaining = (lo, hi)
    for cond, block in _if_branches(ctx, ifnode):
        if block is None:
            continue
        if cond is None:                   # else → 남은 범위
            _emit_or_recurse(ctx, block, opvar, remaining[0], remaining[1],
                             out, depth)
            continue
        p = _parse_cmp(ctx, cond)
        if p is None or p[0] != opvar:
            _emit_or_recurse(ctx, block, opvar, remaining[0], remaining[1],
                             out, depth)
            continue
        (tlo, thi), (elo, ehi) = _split_range(remaining[0], remaining[1],
                                              p[1], p[2])
        _emit_or_recurse(ctx, block, opvar, tlo, thi, out, depth)
        remaining = (elo, ehi)


def _emit_or_recurse(ctx, block, opvar, lo, hi, out, depth):
    stmts = [c for c in block.children if c.is_named]
    if len(stmts) == 1 and stmts[0].type == "if_statement" \
            and _tested_var(ctx, stmts[0]) == opvar:
        _extract(ctx, stmts[0], opvar, lo, hi, out, depth + 1)
    else:
        out.append((lo, hi, block))


def _opvar_in_loop(ctx, wh, opvar):
    """opvar 가 루프 안에서 대입/디코드되거나 루프변수면 True (외부/파라미터 배제)."""
    if _loop_var(ctx, wh) == opvar:
        return True
    block = ctx.first_child(wh, "block")
    if block is None:
        return False
    for n in _iter(block):
        if n.type in ("variable_declaration", "assignment_statement"):
            asn = (ctx.first_child(n, "assignment_statement")
                   if n.type == "variable_declaration" else n)
            vl = (ctx.first_child(asn, "variable_list") if asn
                  else ctx.first_child(n, "variable_list"))
            for nm in (ctx.named_children(vl) if vl else []):
                if nm.type == "identifier" and ctx.text(nm) == opvar:
                    return True
    return False


def _loop_var(ctx, wh):
    """while 조건에서 가장 자주 등장하는 식별자(=PC 변수 추정).

    `kl >= 0 and kl < kk` 처럼 PC 는 두 번(하한/상한), 길이는 한 번 나오므로
    빈도 최댓값이 PC 변수다.
    """
    cond = next((c for c in wh.children if c.is_named and c.type != "block"),
                None)
    if cond is None:
        return None
    from collections import Counter
    freq = Counter(ctx.text(n) for n in _iter(cond) if n.type == "identifier")
    return freq.most_common(1)[0][0] if freq else None


def _state_vars(ctx, branches):
    """핸들러 전반에서 **자기참조로 누적**되는 스칼라(체크섬/무결성 상태)들.

    `X = f(X, ...)` 가 X 의 거의 모든 대입(>=90%)이고 여러 핸들러(>=3)에서
    반복되면 VM 내부 상태변수로 보고, 핸들러 의미 분류 때 무시한다.
    특정 난독화기에 의존하지 않는 구조적 신호(특정 상수 `&255` 등 안 씀).
    """
    import re as _re
    from collections import Counter
    freq, selfref = Counter(), Counter()
    for _c, _v, body in branches:
        if body is None:
            continue
        seen = set()
        for n in _iter(body):
            if n.type != "assignment_statement":
                continue
            vl = ctx.first_child(n, "variable_list")
            tg = ctx.named_children(vl) if vl else []
            if not tg or tg[0].type != "identifier":
                continue
            nm = ctx.text(tg[0])
            if nm in seen:
                continue
            seen.add(nm)
            freq[nm] += 1
            el = ctx.first_child(n, "expression_list")
            rhs = ctx.text(el) if el else ""
            if _re.search(r"\b" + _re.escape(nm) + r"\b", rhs):
                selfref[nm] += 1
    return {nm for nm, c in freq.items() if c >= 3 and selfref[nm] / c >= 0.9}


def _iter(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(n.children)


def _if_branches(ctx, ifnode):
    """if/elseif/else → [(cond_node | None, block), ...]."""
    out = []
    cond = next((c for c in ifnode.children if c.is_named and c.type
                 not in ("block", "elseif_statement", "else_statement")), None)
    out.append((cond, ctx.first_child(ifnode, "block")))
    for c in ifnode.children:
        if c.type == "elseif_statement":
            ec = next((x for x in c.children if x.is_named and x.type != "block"),
                      None)
            out.append((ec, ctx.first_child(c, "block")))
        elif c.type == "else_statement":
            out.append((None, ctx.first_child(c, "block")))
    return out


def _enclosing_loop(node):
    p = node.parent
    while p is not None:
        if p.type in ("while_statement", "repeat_statement", "for_statement"):
            return p
        p = p.parent
    return None


# --- 헬퍼/레지스터 함수 해석 ---------------------------------------
def _resolve_helpers(ctx):
    """`local function F(a,b) return a OP b end` → {F: 'ADD'} 등."""
    out = {}
    for node in ctx.walk():
        if node.type != "function_declaration":
            continue
        name = ctx.first_child(node, "identifier")
        block = ctx.first_child(node, "block")
        if name is None or block is None:
            continue
        stmts = [c for c in block.children if c.is_named]
        if len(stmts) != 1 or stmts[0].type != "return_statement":
            continue
        el = ctx.first_child(stmts[0], "expression_list")
        vals = ctx.named_children(el) if el else []
        if len(vals) != 1:
            continue
        v = vals[0]
        if v.type == "binary_expression":
            op = ctx.text(v.children[1])
            if op in _BINOP_NAME:
                out[ctx.text(name)] = _BINOP_NAME[op]
        elif v.type == "unary_expression":
            op = ctx.text(v.children[0])
            out[ctx.text(name)] = {"not": "NOT", "-": "UNM", "#": "LEN",
                                   "~": "BNOT"}.get(op, "UNOP")
    return out


def _find_setters(ctx):
    """2-인자, 본문이 `TBL[...] = arg2` 인 local function 이름들."""
    out = set()
    for node in ctx.walk():
        if node.type != "function_declaration":
            continue
        params = ctx.first_child(node, "parameters")
        block = ctx.first_child(node, "block")
        if params is None or block is None:
            continue
        pnames = [ctx.text(p) for p in ctx.named_children(params)
                  if p.type == "identifier"]
        stmts = [c for c in block.children if c.is_named]
        if len(pnames) == 2 and len(stmts) == 1 \
                and stmts[0].type == "assignment_statement":
            vl = ctx.first_child(stmts[0], "variable_list")
            tgts = ctx.named_children(vl) if vl else []
            if tgts and tgts[0].type in ("bracket_index_expression",
                                         "dot_index_expression"):
                out.add(ctx.text(ctx.first_child(node, "identifier")))
    return out


def _find_getters(ctx):
    """1-인자 local function 이름들 (register-get 후보)."""
    out = set()
    for node in ctx.walk():
        if node.type != "function_declaration":
            continue
        params = ctx.first_child(node, "parameters")
        nm = ctx.first_child(node, "identifier")
        if params is None or nm is None:
            continue
        pn = [p for p in ctx.named_children(params) if p.type == "identifier"]
        if len(pn) == 1:
            out.add(ctx.text(nm))
    return out


def _find_global_tables(ctx):
    """`local G = _ENV`/`getfenv()`/`_G` 류로 보이는 이름들 (GETGLOBAL 판별용)."""
    out = {"_G", "_ENV"}
    for node in ctx.walk():
        if node.type != "variable_declaration":
            continue
        asn = ctx.first_child(node, "assignment_statement")
        vl = ctx.first_child(asn, "variable_list") if asn else None
        el = ctx.first_child(asn, "expression_list") if asn else None
        names = ctx.named_children(vl) if vl else []
        vals = ctx.named_children(el) if el else []
        if len(names) == 1 and len(vals) == 1:
            t = ctx.text(vals[0])
            if t in ("_ENV", "_G", "getfenv()", "getfenv(0)"):
                out.add(ctx.text(names[0]))
    return out


# --- 핸들러 분류 ----------------------------------------------------
class _Classifier:
    pcvar = None
    state_vars = frozenset()

    def __init__(self, ctx, helpers, setters, getters, gtbls):
        self.ctx = ctx
        self.helpers = helpers
        self.setters = setters
        self.getters = getters
        self.gtbls = gtbls

    def classify(self, body) -> str:
        ctx = self.ctx
        stmts = [c for c in body.children if c.is_named] if body else []
        if not stmts:
            return "NOP / empty handler"

        # 주(主) 저장 문장 (VM 상태변수=체크섬 누적 라인은 건너뜀)
        for st in stmts:
            sv = self._store_value(st)
            if sv is not None:
                return self._value_label(sv)
            if st.type == "assignment_statement":
                tgt = self._assign_index_target(st)
                if tgt is not None:
                    base, key = tgt
                    if ctx.text(base) in self.gtbls or key.type == "function_call":
                        return "SETGLOBAL  glob[name] = R[A]"
                    return "SETTABLE  R[A][k] = R[C]"
                rhs = self._scalar_store_value(st)   # ACC = EXPR (상태변수 제외)
                if rhs is not None:
                    return self._value_label(rhs)

        # 조건부 점프(비교/TEST + pc) → FORLOOP > 비교점프
        br = self._branch_label(body)
        if br is not None:
            return br
        if self._has_return(body):
            return "RETURN"
        if self._writes_pc(stmts):
            return "JMP / branch"
        if self._looks_like_call(stmts):
            return "CALL"
        return "?  custom/uncertain"

    def _branch_label(self, body):
        """pc 를 조건부로 쓰는 핸들러 → 비교/TEST 종류로 라벨."""
        if not self._writes_pc([body]):
            return None
        ctx = self.ctx
        # FORLOOP: 레지스터 산술 갱신(R = R +/- ..) + 조건부 pc
        for n in _iter(body):
            if n.type == "assignment_statement":
                el = ctx.first_child(n, "expression_list")
                vals = ctx.named_children(el) if el else []
                if vals and vals[0].type == "binary_expression" \
                        and ctx.text(vals[0].children[1]) in ("+", "-"):
                    vl = ctx.first_child(n, "variable_list")
                    tg = ctx.named_children(vl) if vl else []
                    if tg and tg[0].type in ("bracket_index_expression",
                                             "dot_index_expression"):
                        return "FORLOOP / numeric-for step+test"
        # 비교/테스트 조건의 if
        ifn = next((n for n in _iter(body) if n.type == "if_statement"), None)
        if ifn is None:
            return "JMP / branch"
        cond = next((c for c in ifn.children if c.is_named and c.type
                     not in ("block", "elseif_statement", "else_statement")),
                    None)
        return self._cmp_label(cond)

    def _cmp_label(self, cond):
        ctx = self.ctx
        if cond is None:
            return "JMP / branch"
        neg = ""
        c = cond
        if c.type == "parenthesized_expression":
            inner = ctx.named_children(c)
            c = inner[0] if inner else c
        if c.type == "unary_expression" and ctx.text(c.children[0]) == "not":
            neg = "not "
            inner = ctx.named_children(c)
            c = inner[0] if inner else c
            if c.type == "parenthesized_expression":
                ii = ctx.named_children(c)
                c = ii[0] if ii else c
        if c.type == "binary_expression":
            op = ctx.text(c.children[1])
            nm = _BINOP_NAME.get(op, op)
            return f"{neg}{nm}+JMP  (if {neg}R[A] {op} R[B/k] then pc=target)"
        return f"TEST{'(not)' if neg else ''}+JMP  (if {neg}R[A] then pc=target)"

    def _scalar_store_value(self, st):
        """`SCALAR = EXPR` (단순 식별자 대상, VM 상태변수 제외) → EXPR."""
        ctx = self.ctx
        vl = ctx.first_child(st, "variable_list")
        el = ctx.first_child(st, "expression_list")
        tg = ctx.named_children(vl) if vl else []
        vals = ctx.named_children(el) if el else []
        if len(tg) == 1 and tg[0].type == "identifier" and len(vals) == 1:
            if ctx.text(tg[0]) in self.state_vars:    # 체크섬 등 → 무시
                return None
            return vals[0]
        return None

    def _assign_index_target(self, st):
        ctx = self.ctx
        vl = ctx.first_child(st, "variable_list")
        tg = ctx.named_children(vl) if vl else []
        if tg and tg[0].type in ("bracket_index_expression",
                                 "dot_index_expression"):
            named = ctx.named_children(tg[0])
            return named[0], named[-1]
        return None

    def _has_return(self, node):
        for n in _iter(node):
            if n.type == "return_statement":
                return True
        return False

    def _writes_pc(self, stmts):
        if not self.pcvar:
            return False
        for s in stmts:
            for n in _iter(s):
                if n.type == "assignment_statement":
                    vl = self.ctx.first_child(n, "variable_list")
                    tg = self.ctx.named_children(vl) if vl else []
                    if tg and tg[0].type == "identifier" \
                            and self.ctx.text(tg[0]) == self.pcvar:
                        return True
        return False

    def _store_value(self, st):
        """SET(idx, EXPR) 형태면 EXPR 노드, 아니면 None."""
        ctx = self.ctx
        node = st
        if st.type == "function_call":
            named = ctx.named_children(st)
            if len(named) == 2 and named[0].type == "identifier" \
                    and named[1].type == "arguments":
                args = ctx.named_children(named[1])
                if ctx.text(named[0]) in self.setters and len(args) == 2:
                    return args[1]
                # setter 미확정이어도 2-인자 + 첫 인자가 짧은 식별자면 추정
                if len(args) == 2 and args[0].type == "identifier":
                    return args[1]
        return None

    def _value_label(self, v) -> str:
        ctx = self.ctx
        t = v.type
        if t == "nil":
            return "LOADNIL  R[A] = nil"
        if t in ("true", "false"):
            return f"LOADBOOL  R[A] = {ctx.text(v)}"
        if t == "number" or t == "string":
            return "LOADK  R[A] = const"
        if t == "table_constructor":
            return "NEWTABLE  R[A] = {}"
        if t == "unary_expression":
            op = ctx.text(v.children[0])
            nm = {"not": "NOT", "-": "UNM", "#": "LEN", "~": "BNOT"}.get(op, "UNOP")
            return f"{nm}  R[A] = {op} R[B]"
        if t == "binary_expression":
            op = ctx.text(v.children[1])
            nm = _BINOP_NAME.get(op, "BINOP")
            return f"{nm}  R[A] = R[B] {op} R[C]"
        if t == "function_call":
            named = ctx.named_children(v)
            if named and named[0].type == "identifier":
                fn = ctx.text(named[0])
                if fn in self.helpers:
                    h = self.helpers[fn]
                    return f"{h}  R[A] = R[B] {h.lower()} R[C]"
                if fn in self.getters:
                    return "MOVE  R[A] = R[B]"
        if t in ("bracket_index_expression", "dot_index_expression"):
            named = ctx.named_children(v)
            base, key = named[0], named[-1]
            if ctx.text(base) in self.gtbls or key.type == "function_call":
                return "GETGLOBAL  R[A] = glob[name]"
            return "GETTABLE  R[A] = R[B][k]"
        if t == "identifier":
            return "LOADK/MOVE  R[A] = operand"
        return f"LOAD  R[A] = {ctx.text(v)[:30]}"

    def _looks_like_call(self, stmts):
        ctx = self.ctx
        txt = " ".join(ctx.text(s) for s in stmts)
        return ("for " in txt and "(" in txt and "[" in txt
                and len(stmts) >= 3)


# --- 줄/들여쓰기 유틸 ----------------------------------------------
def _line_starts(src):
    starts = [0]
    for i, ch in enumerate(src):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def _line_of_char(line_starts, ch):
    import bisect
    return bisect.bisect_right(line_starts, ch) - 1


def _indent_at(src, line_starts, line_idx):
    if line_idx >= len(line_starts):
        return ""
    s = line_starts[line_idx]
    i = s
    while i < len(src) and src[i] in " \t":
        i += 1
    return src[s:i]
