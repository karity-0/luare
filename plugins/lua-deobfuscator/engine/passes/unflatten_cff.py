"""Recover structured statements from supported dispatcher loops."""
from __future__ import annotations

from core import Pass, Replacement
from lua_eval import eval_const

END = "@END"          # 루프/머신을 빠져나가는 싱크 노드


class UnflattenCFFPass(Pass):
    name = "unflatten-cff"

    def run(self, ctx) -> list[Replacement]:
        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type != "while_statement":
                continue
            rep = self._try_unflatten(ctx, node)
            if rep is None:
                from .ordered_cff import recover
                try:
                    rep = recover(ctx, node)
                except (_Bail, ValueError, IndexError, RecursionError):
                    continue
            if rep is not None:
                reps.append(rep)
        # 겹치는(중첩) 디스패치는 바깥 우선 — apply_replacements 가 처리,
        # 안쪽은 다음 파이프라인 반복에서.
        return reps

    # ================================================================
    def _try_unflatten(self, ctx, wh) -> Replacement | None:
        info = self._detect(ctx, wh)
        if info is None:
            return None
        state, term, cases, init, region_start = info

        cfg = self._build_cfg(ctx, cases, state, term)
        if cfg is None:
            return None

        if init not in cfg:
            return None
        try:
            text = Structurer(cfg, init).emit_all()
        except _Bail:
            return None
        if text is None:
            return None

        # do...end 로 감싼다: 머신의 return 이 블록 마지막이 되도록(Lua 문법),
        # 그리고 case 내부 지역변수 스코프 격리.
        text = "do\n" + text + "\nend"

        # 파싱 검증
        probe = "local function _t(...)\n" + text + "\nend\n"
        if ctx_has_error(probe):
            return None

        start = ctx.cs(region_start)
        end = ctx.span(wh)[1]
        return Replacement(start, end, text)

    # --- 패턴 감지 --------------------------------------------------
    def _detect(self, ctx, wh):
        cond = next((c for c in wh.children if c.is_named and c.type != "block"),
                    None)
        block = ctx.first_child(wh, "block")
        if cond is None or block is None:
            return None
        stmts = [c for c in block.children if c.is_named]
        if len(stmts) != 1 or stmts[0].type != "if_statement":
            return None
        dispatch = stmts[0]

        # 디스패치 분기 수집 (else 디폴트 있으면 bail)
        cases = {}        # K(int) -> body block
        state_name = None
        for branch in self._if_branches(ctx, dispatch):
            ccond, body = branch
            if ccond is None:           # else 디폴트
                return None
            parsed = self._parse_eq(ctx, ccond)
            if parsed is None:
                return None
            sn, k = parsed
            if state_name is None:
                state_name = sn
            elif sn != state_name:
                return None
            if k in cases:
                return None
            cases[k] = body
        if not cases:
            return None

        # while 조건: STATE ~= TERM  (또는 true)
        term = self._parse_term(ctx, cond, state_name)
        if term is _BADTERM:
            return None

        # INIT: while 직전 형제 statement (STATE = const / local STATE = const)
        prev = self._prev_named_sibling(wh)
        if prev is None:
            return None
        init = self._parse_init(ctx, prev, state_name)
        if init is None:
            return None

        return state_name, term, cases, init, prev

    def _if_branches(self, ctx, ifnode):
        """[(cond_node|None, block), ...] — if / elseif / else 순서."""
        out = []
        cond = next((c for c in ifnode.children if c.is_named and c.type
                     not in ("block", "elseif_statement", "else_statement")),
                    None)
        blk = ctx.first_child(ifnode, "block")
        out.append((cond, blk))
        for c in ifnode.children:
            if c.type == "elseif_statement":
                ec = next((x for x in c.children if x.is_named
                           and x.type != "block"), None)
                eb = ctx.first_child(c, "block")
                out.append((ec, eb))
            elif c.type == "else_statement":
                out.append((None, ctx.first_child(c, "block")))
        return out

    def _parse_eq(self, ctx, node):
        """`STATE == K` → (name, K).  순서 무관."""
        if node.type == "parenthesized_expression":
            inner = ctx.named_children(node)
            return self._parse_eq(ctx, inner[0]) if inner else None
        if node.type != "binary_expression":
            return None
        named = ctx.named_children(node)
        if len(named) != 2 or ctx.text(node.children[1]) != "==":
            return None
        a, b = named
        if a.type == "identifier" and b.type == "number":
            k = eval_const(ctx, b)
            return (ctx.text(a), k) if isinstance(k, int) else None
        if b.type == "identifier" and a.type == "number":
            k = eval_const(ctx, a)
            return (ctx.text(b), k) if isinstance(k, int) else None
        return None

    def _parse_term(self, ctx, cond, state):
        t = cond.type
        if t == "parenthesized_expression":
            inner = ctx.named_children(cond)
            return self._parse_term(ctx, inner[0], state) if inner else _BADTERM
        if t == "true":
            return None                 # while true → exit 는 break/return 만
        if t == "binary_expression":
            named = ctx.named_children(cond)
            if len(named) != 2 or ctx.text(cond.children[1]) != "~=":
                return _BADTERM
            a, b = named
            if a.type == "identifier" and ctx.text(a) == state and b.type == "number":
                k = eval_const(ctx, b)
                return k if isinstance(k, int) else _BADTERM
            if b.type == "identifier" and ctx.text(b) == state and a.type == "number":
                k = eval_const(ctx, a)
                return k if isinstance(k, int) else _BADTERM
        return _BADTERM

    def _parse_init(self, ctx, stmt, state):
        if stmt.type == "variable_declaration":
            asn = ctx.first_child(stmt, "assignment_statement")
        elif stmt.type == "assignment_statement":
            asn = stmt
        else:
            return None
        if asn is None:
            return None
        vlist = ctx.first_child(asn, "variable_list")
        elist = ctx.first_child(asn, "expression_list")
        if vlist is None or elist is None:
            return None
        names = ctx.named_children(vlist)
        vals = ctx.named_children(elist)
        if len(names) != 1 or len(vals) != 1:
            return None
        if names[0].type != "identifier" or ctx.text(names[0]) != state:
            return None
        k = eval_const(ctx, vals[0])
        return k if isinstance(k, int) else None

    def _prev_named_sibling(self, node):
        parent = node.parent
        if parent is None:
            return None
        prev = None
        for c in parent.children:
            if c == node:
                return prev
            if c.is_named:
                prev = c
        return None

    # --- CFG 구성 (각 case 분류) ------------------------------------
    def _build_cfg(self, ctx, cases, state, term):
        cfg = {}      # K -> Node(work_texts, trans)
        for k, block in cases.items():
            node = self._classify(ctx, block, state, term)
            if node is None:
                return None
            cfg[k] = node
        return cfg

    def _classify(self, ctx, block, state, term):
        stmts = [c for c in block.children if c.is_named]

        def maps(v):
            return END if (term is not None and v == term) else v

        # tail 형태 분류
        # (a) 마지막이 STATE = const
        # (b) [STATE = d] + if cond then STATE=c [else STATE=c2] end
        # (c) if cond then STATE=c1 else STATE=c2 end
        # (d) 마지막이 return  → halt
        # (e) 마지막이 break   → exit(END)
        work = stmts
        trans = None

        if stmts:
            last = stmts[-1]
            if last.type == "return_statement":
                trans = ("halt",)
                work = stmts
            elif last.type == "break_statement":
                trans = ("seq", END)
                work = stmts[:-1]
            else:
                sv = self._state_assign(ctx, last, state)
                if sv is not None:                       # (a)
                    # 앞에 if-조건부가 있나? (default + override = 흔함)
                    trans = ("seq", maps(sv))
                    work = stmts[:-1]
                else:
                    cb = self._cond_state_if(ctx, last, state)
                    if cb is not None:                   # (b)/(c)
                        cond_node, tval, fval = cb
                        default = None
                        body = stmts[:-1]
                        if fval is None:                 # else 없음 → default 필요
                            if not body:
                                return None
                            d = self._state_assign(ctx, body[-1], state)
                            if d is None:
                                return None
                            default = d
                            body = body[:-1]
                            fval = default
                        if self._refs(ctx, cond_node, state):
                            return None
                        trans = ("br", ctx.text(cond_node),
                                 maps(tval), maps(fval))
                        work = body
                    else:
                        return None

        if trans is None:
            return None

        # work 안에서 STATE 참조 금지
        for w in work:
            if self._refs(ctx, w, state):
                return None
        return _Node([ctx.text(w) for w in work], trans)

    def _state_assign(self, ctx, stmt, state):
        """`STATE = const` 이면 const, 아니면 None."""
        if stmt.type != "assignment_statement":
            return None
        vlist = ctx.first_child(stmt, "variable_list")
        elist = ctx.first_child(stmt, "expression_list")
        if vlist is None or elist is None:
            return None
        names = ctx.named_children(vlist)
        vals = ctx.named_children(elist)
        if len(names) != 1 or len(vals) != 1:
            return None
        if names[0].type != "identifier" or ctx.text(names[0]) != state:
            return None
        k = eval_const(ctx, vals[0])
        return k if isinstance(k, int) else None

    def _cond_state_if(self, ctx, stmt, state):
        """`if cond then STATE=t [else STATE=f] end` → (cond, t, f|None)."""
        if stmt.type != "if_statement":
            return None
        # elseif 있으면 bail
        if any(c.type == "elseif_statement" for c in stmt.children):
            return None
        cond = next((c for c in stmt.children if c.is_named and c.type
                     not in ("block", "elseif_statement", "else_statement")),
                    None)
        then_blk = ctx.first_child(stmt, "block")
        else_node = next((c for c in stmt.children
                          if c.type == "else_statement"), None)
        if cond is None or then_blk is None:
            return None
        t = self._only_state_assign(ctx, then_blk, state)
        if t is None:
            return None
        f = None
        if else_node is not None:
            else_blk = ctx.first_child(else_node, "block")
            f = self._only_state_assign(ctx, else_blk, state)
            if f is None:
                return None
        return cond, t, f

    def _only_state_assign(self, ctx, block, state):
        stmts = [c for c in block.children if c.is_named]
        if len(stmts) != 1:
            return None
        return self._state_assign(ctx, stmts[0], state)

    def _refs(self, ctx, node, name):
        for n in _iter(node):
            if n.type == "identifier" and ctx.text(n) == name:
                return True
        return False


# ====================================================================
#  구조화 (CFG → 구조적 Lua)
# ====================================================================
class _Bail(Exception):
    pass


class _Node:
    __slots__ = ("work", "trans")

    def __init__(self, work, trans):
        self.work = work          # list[str]
        self.trans = trans        # ('seq',n) | ('br',cond,t,f) | ('halt',)


class Structurer:
    def __init__(self, cfg, init):
        self.cfg = cfg
        self.init = init
        self.nodes = self._reachable()
        self.succ = {n: self._succ(n) for n in self.nodes}
        self.preds = {n: set() for n in self.nodes}
        for n in self.nodes:
            for s in self.succ[n]:
                self.preds[s].add(n)
        self.dom = self._dominators(self.init, self.succ)
        self.loops = self._find_loops()        # header -> (cond_stay, entry, follow)
        self.pdom = self._post_dominators()
        self.done_loops = set()

    # --- 그래프 기본 ----------------------------------------------
    def _succ(self, n):
        if n == END:
            return []
        t = self.cfg[n].trans
        if t[0] == "seq":
            return [t[1]]
        if t[0] == "br":
            return [t[2], t[3]]
        return []                  # halt

    def _reachable(self):
        seen = set()
        stack = [self.init]
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            if x == END:
                continue
            t = self.cfg[x].trans
            for s in (t[1:] if t[0] == "seq" else
                      (t[2], t[3]) if t[0] == "br" else ()):
                stack.append(s)
        seen.add(END)
        return seen

    def _dominators(self, entry, succ):
        preds = {n: set() for n in self.nodes}
        for n in self.nodes:
            for s in succ[n]:
                preds[s].add(n)
        dom = {n: set(self.nodes) for n in self.nodes}
        dom[entry] = {entry}
        changed = True
        while changed:
            changed = False
            for n in self.nodes:
                if n == entry:
                    continue
                ps = preds[n]
                new = set(self.nodes)
                if ps:
                    for p in ps:
                        new &= dom[p]
                else:
                    new = set()
                new |= {n}
                if new != dom[n]:
                    dom[n] = new
                    changed = True
        return dom

    def _post_dominators(self):
        # 역그래프 dominators = post-dominators. 역그래프의 선행자 = 정방향 후행자.
        dom = {n: set(self.nodes) for n in self.nodes}
        dom[END] = {END}
        changed = True
        while changed:
            changed = False
            for n in self.nodes:
                if n == END:
                    continue
                ps = self.succ[n]          # 역그래프 선행자 = 정방향 successor
                new = set(self.nodes)
                if ps:
                    for p in ps:
                        new &= dom[p]
                else:
                    new = set()
                new |= {n}
                if new != dom[n]:
                    dom[n] = new
                    changed = True
        return dom

    def _ipdom(self, n):
        # 즉시 후지배자: 다른 모든 후지배자가 후지배하는(=가장 가까운) 노드.
        cands = self.pdom[n] - {n}
        for c in cands:
            if all(o in self.pdom[c] for o in cands if o != c):
                return c
        return END

    def _find_loops(self):
        loops = {}
        for n in self.nodes:
            if n == END:
                continue
            for s in self.succ[n]:
                if s in self.dom[n]:        # back-edge n->s, header s
                    header = s
                    body = self._natural_loop(header, n)
                    info = self._loop_info(header, body)
                    if info is None:
                        raise _Bail()
                    loops[header] = info
        return loops

    def _natural_loop(self, header, tail):
        body = {header}
        stack = [tail]
        while stack:
            x = stack.pop()
            if x not in body:
                body.add(x)
                stack.extend(self.preds[x])
        return body

    def _loop_info(self, header, body):
        # header 는 br 이어야(선검사 루프), 한 쪽 in-loop / 한 쪽 follow
        if header == END:
            return None
        t = self.cfg[header].trans
        if t[0] != "br":
            return None
        cond, a, b = t[1], t[2], t[3]
        a_in, b_in = a in body, b in body
        if a_in == b_in:                    # 둘 다 또는 둘 다 아님 → bail
            return None
        if a_in:
            stay_cond, entry, follow = cond, a, b
        else:
            stay_cond, entry, follow = "not (" + cond + ")", b, a
        # 단일 exit 만 (follow 외 다른 탈출 없음) — body 노드의 successor 중
        # body 밖이면서 follow 가 아닌 게 있으면 bail
        for x in body:
            for s in self.succ[x]:
                if s not in body and s != follow:
                    return None
        return (stay_cond, entry, follow)

    # --- emit ------------------------------------------------------
    def emit_all(self):
        self.fuel = 4 * len(self.cfg)
        return "\n".join(self._emit(self.init, END))

    def _emit(self, n, stop):
        out = []
        while n != stop and n != END:
            self.fuel -= 1
            if self.fuel < 0:
                raise _Bail()
            if n in self.loops and n not in self.done_loops:
                self.done_loops.add(n)
                stay, entry, follow = self.loops[n]
                body = self._emit(entry, n)
                if self.cfg[n].work:
                    out.append("while true do")
                    out.extend(self.cfg[n].work)
                    out.append("if not (" + stay + ") then break end")
                else:
                    out.append("while " + stay + " do")
                out.extend(body)
                out.append("end")
                n = follow
                continue
            node = self.cfg[n]
            out.extend(node.work)
            t = node.trans
            if t[0] == "halt":
                n = END
            elif t[0] == "seq":
                n = t[1]
            elif t[0] == "br":
                j = self._ipdom(n)
                then_l = self._emit(t[2], j)
                else_l = self._emit(t[3], j)
                out.extend(self._render_if(t[1], then_l, else_l))
                n = j
            else:
                raise _Bail()
        return out

    def _render_if(self, cond, then_l, else_l):
        if then_l and else_l:
            return (["if " + cond + " then"] + then_l + ["else"]
                    + else_l + ["end"])
        if then_l:
            return ["if " + cond + " then"] + then_l + ["end"]
        if else_l:
            return ["if not (" + cond + ") then"] + else_l + ["end"]
        return ["if " + cond + " then end"]


# --- 보조 ----------------------------------------------------------
class _BadTerm:
    pass


_BADTERM = _BadTerm()


def _iter(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(n.children)


# ctx 헬퍼 보강 (cs_of, ctx_has_error) — 모듈 함수로 제공
def ctx_has_error(src: str) -> bool:
    from ts_utils import parse
    return parse(src).root.has_error
