"""Remove unreachable branches and unused bindings when their effects are known."""
from __future__ import annotations

from collections import Counter

from core import Pass, Replacement
from lua_eval import eval_bool, is_pure


class DeadCodePass(Pass):
    name = "dead-code"

    def run(self, ctx) -> list[Replacement]:
        decl, reads, declared = self._analyze(ctx)
        dead = {n for n in declared if decl[n] == 1 and reads[n] == 0}
        removable = self._dead_assign_stmts(ctx, dead)

        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type == "if_statement":
                rep = self._resolve_if(ctx, node)
            elif node.type in ("variable_declaration", "assignment_statement"):
                rep = (Replacement(*ctx.span(node), "")
                       if id(node) in removable else None)
            elif node.type == "for_statement":
                rep = self._remove_empty_for(ctx, node)
            elif node.type == "do_statement":
                rep = self._remove_dead_do(ctx, node)
            elif node.type == "while_statement":
                rep = self._remove_dead_while(ctx, node)
            else:
                rep = None
            if rep is not None:
                reps.append(rep)
        return reps

    # --- 식별자 분석: 선언 횟수 / 읽기 횟수 / 선언된 local 집합 ----
    def _analyze(self, ctx):
        decl: Counter = Counter()
        reads: Counter = Counter()
        declared: set[str] = set()
        for node in ctx.walk():
            if node.type == "identifier":
                if not self._is_assign_target(node):     # 쓰기/선언 대상 아니면 읽기
                    reads[ctx.text(node)] += 1
            elif node.type == "variable_declaration":
                for nm in self._target_idents(ctx, node):
                    decl[ctx.text(nm)] += 1
                    declared.add(ctx.text(nm))
        return decl, reads, declared

    def _is_assign_target(self, node) -> bool:
        """variable_list 의 직속 identifier( `a = ` / `local a = ` 의 a )인가."""
        p = node.parent
        return p is not None and p.type == "variable_list"

    def _target_idents(self, ctx, stmt):
        """선언/대입문의 단순 이름 대상 식별자 노드들 (없으면 빈 리스트)."""
        asn = (ctx.first_child(stmt, "assignment_statement")
               if stmt.type == "variable_declaration" else stmt)
        if asn is None:
            vlist = ctx.first_child(stmt, "variable_list")   # `local a` (대입 없음)
            return ctx.named_children(vlist) if vlist else []
        vlist = ctx.first_child(asn, "variable_list")
        return ctx.named_children(vlist) if vlist else []

    # --- 죽은 이름의 선언/대입문 모으기 (이름 전체가 제거 가능할 때만) ---
    def _dead_assign_stmts(self, ctx, dead) -> set:
        if not dead:
            return set()
        # 각 dead 이름이 등장하는 모든 (선언/대입)문 + 그 문장의 clean 여부
        name_stmts: dict[str, list] = {n: [] for n in dead}
        clean: dict[int, bool] = {}
        stmt_nodes: dict[int, object] = {}
        for node in ctx.walk():
            if node.type not in ("variable_declaration", "assignment_statement"):
                continue
            tgts = self._target_idents(ctx, node)
            simple = [t for t in tgts if t.type == "identifier"]
            has_complex = len(simple) != len(tgts)   # a[i]=, a.b= 등
            vals = self._values(ctx, node)
            ok = (not has_complex
                  and all(ctx.text(t) in dead for t in simple)
                  and all(is_pure(ctx, v) for v in vals))
            clean[id(node)] = ok
            stmt_nodes[id(node)] = node
            for t in simple:
                nm = ctx.text(t)
                if nm in name_stmts:
                    name_stmts[nm].append(node)

        # 이름의 모든 문장이 clean 일 때만 그 이름 제거 가능
        removable_names = {n for n in dead
                           if name_stmts[n]
                           and all(clean[id(s)] for s in name_stmts[n])}
        # clean 이고 모든 대상이 제거가능 이름인 문장만 삭제
        out = set()
        for sid, node in stmt_nodes.items():
            if not clean[sid]:
                continue
            tgts = [t for t in self._target_idents(ctx, node)
                    if t.type == "identifier"]
            if tgts and all(ctx.text(t) in removable_names for t in tgts):
                out.add(sid)
        return out

    def _values(self, ctx, stmt):
        asn = (ctx.first_child(stmt, "assignment_statement")
               if stmt.type == "variable_declaration" else stmt)
        if asn is None:
            return []
        elist = ctx.first_child(asn, "expression_list")
        return ctx.named_children(elist) if elist else []

    # --- (1) opaque predicate / if 부분 단순화 --------------------
    def _resolve_if(self, ctx, node) -> Replacement | None:
        """상수로 결정되는 가지를 정리. 체인 중간의 죽은 가지도 제거.

        조건이 상수 False 인 가지는 버리고, 상수 True 면 그 가지에서 확정
        (이후는 죽음). 모르는 조건은 그대로 둔다. 빈 본문(`then end`)도 처리.
        """
        branches = self._if_branches(ctx, node)
        if not branches:
            return None

        kept: list[tuple] = []          # (cond_node | None, body_block | None)
        changed = False
        for cond, body in branches:
            if cond is None:            # else
                kept.append((None, body))
                break
            b = eval_bool(ctx, cond)
            if b is False:
                changed = True          # 죽은 가지 제거
                continue
            if b is True:
                changed = True
                kept.append((None, body))   # 확정 → else 취급(이후는 죽음)
                break
            kept.append((cond, body))   # 모름 → 유지

        if not changed:
            return None
        start, end = ctx.span(node)
        return Replacement(start, end, self._build_if(ctx, kept))

    def _if_branches(self, ctx, node):
        out = []
        cond = next((c for c in node.children if c.is_named and c.type
                     not in ("block", "elseif_statement", "else_statement")),
                    None)
        if cond is None:
            return []
        out.append((cond, ctx.first_child(node, "block")))
        for c in node.children:
            if c.type == "elseif_statement":
                ec = next((x for x in c.children
                           if x.is_named and x.type != "block"), None)
                out.append((ec, ctx.first_child(c, "block")))
            elif c.type == "else_statement":
                out.append((None, ctx.first_child(c, "block")))
        return out

    def _build_if(self, ctx, kept) -> str:
        if not kept:
            return ""
        # 유일하게 남은 게 무조건 실행되는 본문 → if 껍데기 제거(unwrap)
        if len(kept) == 1 and kept[0][0] is None:
            body = kept[0][1]
            return ctx.text(body) if body is not None else ""
        out = []
        first = True
        for cond, body in kept:
            if cond is None:
                out.append("else")
            else:
                out.append(("if " if first else "elseif ")
                           + ctx.text(cond) + " then")
            if body is not None:
                bt = ctx.text(body).strip()
                if bt:
                    out.append(bt)
            first = False
        out.append("end")
        return "\n".join(out)

    # --- 빈 무동작 numeric for 제거 ------------------------------
    def _remove_empty_for(self, ctx, node) -> Replacement | None:
        clause = ctx.first_child(node, "for_numeric_clause")
        if clause is None:
            return None
        block = ctx.first_child(node, "block")
        if block is not None and [c for c in block.children if c.is_named]:
            return None                                 # 본문 있으면 보존
        # 경계식이 부작용 없어야(상수 등) 안전하게 제거
        if not all(is_pure(ctx, c) for c in ctx.named_children(clause)):
            return None
        start, end = ctx.span(node)
        return Replacement(start, end, "")

    # --- 절대 실행 안 되는 while 제거 ----------------------------
    def _remove_dead_while(self, ctx, node) -> Replacement | None:
        cond = next((c for c in node.children
                     if c.is_named and c.type != "block"), None)
        if cond is None:
            return None
        if eval_bool(ctx, cond) is False:   # while false → 본문 절대 실행 안 됨
            start, end = ctx.span(node)
            return Replacement(start, end, "")
        return None

    # --- 부작용 없는 do 블록 제거 --------------------------------
    def _remove_dead_do(self, ctx, node) -> Replacement | None:
        block = ctx.first_child(node, "block")
        stmts = [c for c in block.children if c.is_named] if block else []
        # 모든 문장이 (do-스코프 한정) 순수 지역선언이면 외부 효과 없음 → 제거
        for s in stmts:
            if s.type != "variable_declaration":
                return None
            asn = ctx.first_child(s, "assignment_statement")
            if asn is not None:
                elist = ctx.first_child(asn, "expression_list")
                vals = ctx.named_children(elist) if elist else []
                if not all(is_pure(ctx, v) for v in vals):
                    return None
        start, end = ctx.span(node)
        return Replacement(start, end, "")
