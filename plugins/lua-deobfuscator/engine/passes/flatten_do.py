"""Remove redundant do blocks while preserving local scope."""
from __future__ import annotations

from core import Pass, Replacement


class FlattenDoPass(Pass):
    name = "flatten-do"

    def run(self, ctx) -> list[Replacement]:
        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type != "do_statement":
                continue
            rep = self._try(ctx, node)
            if rep is not None:
                reps.append(rep)
        return reps

    def _try(self, ctx, node) -> Replacement | None:
        block = ctx.first_child(node, "block")
        parent = node.parent
        if parent is None:
            return None

        siblings = [c for c in parent.children if c.is_named]
        try:
            idx = siblings.index(node)
        except ValueError:
            return None
        after = siblings[idx + 1:]

        body = [c for c in block.children if c.is_named] if block else []

        # ① return/break 로 끝나면 부모 마지막일 때만
        if body and body[-1].type in ("return_statement", "break_statement"):
            if after:
                return None

        # ② 블록의 최상위 지역변수가 이후 코드에 등장하면 스킵
        local_names = self._local_decls(ctx, body)
        if local_names:
            after_ids = set()
            for s in after:
                for n in _iter(s):
                    if n.type == "identifier":
                        after_ids.add(ctx.text(n))
            if local_names & after_ids:
                return None

        # 펼치기: do_statement 를 블록 내용으로 치환
        start, end = ctx.span(node)
        inner = ctx.text(block) if block else ""
        return Replacement(start, end, inner)

    def _local_decls(self, ctx, stmts) -> set[str]:
        names: set[str] = set()
        for s in stmts:
            if s.type == "variable_declaration":
                asn = ctx.first_child(s, "assignment_statement")
                vlist = ctx.first_child(asn, "variable_list") if asn else None
                if vlist is None:
                    # `local x` (대입 없음) — variable_list 가 바로 자식
                    vlist = ctx.first_child(s, "variable_list")
                if vlist is not None:
                    for n in ctx.named_children(vlist):
                        if n.type == "identifier":
                            names.add(ctx.text(n))
            elif s.type == "function_declaration":
                if ctx.first_child(s, "local") is not None:
                    nm = ctx.first_child(s, "identifier")
                    if nm is not None:
                        names.add(ctx.text(nm))
        return names


def _iter(node):
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(n.children)
