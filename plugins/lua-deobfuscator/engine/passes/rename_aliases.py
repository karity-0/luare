"""Name local aliases after the library members they reference."""
from __future__ import annotations

import re

from core import Pass, Replacement

_IDENT_RE = re.compile(r"^[A-Za-z_]\w*$")


class RenameAliasPass(Pass):
    name = "rename-alias"

    def run(self, ctx) -> list[Replacement]:
        decls: list[tuple] = []         # (name_node, value_node) — 단일 대입만
        decl_count: dict[str, int] = {}
        used: set[str] = set()

        for node in ctx.walk():
            if node.type == "identifier":
                used.add(ctx.text(node))
                continue
            if node.type != "variable_declaration":
                continue
            asn = ctx.first_child(node, "assignment_statement")
            if asn is None:
                continue
            vlist = ctx.first_child(asn, "variable_list")
            elist = ctx.first_child(asn, "expression_list")
            if vlist is None:
                continue
            names = ctx.named_children(vlist)
            for n in names:
                if n.type == "identifier":
                    t = ctx.text(n)
                    decl_count[t] = decl_count.get(t, 0) + 1
            vals = ctx.named_children(elist) if elist is not None else []
            if len(names) == 1 and len(vals) == 1:
                decls.append((names[0], vals[0]))

        rename: dict[str, str] = {}
        semantic: dict[str, str] = {}   # old name -> 의미 base
        for name_node, val_node in decls:
            old = ctx.text(name_node)
            if not old.startswith("_v") or decl_count.get(old) != 1:
                continue
            base, obj_old = self._transparent(ctx, val_node)
            if base is None or base.startswith("_v"):
                # 필드명이 또 난독화돼 보이면(_v…) 리네임해도 의미 없고,
                # 결과가 다시 후보가 되어 무한 churn 을 유발 → 스킵.
                continue
            new = self._unique(base, obj_old, semantic, used)
            if new == old or new.startswith("_v"):
                continue
            rename[old] = new
            semantic[old] = base

        if not rename:
            return []

        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type != "identifier":
                continue
            new = rename.get(ctx.text(node))
            if new is None:
                continue
            start, end = ctx.span(node)
            reps.append(Replacement(start, end, new))
        return reps

    # --- 헬퍼 -------------------------------------------------------
    def _transparent(self, ctx, val) -> tuple[str | None, str | None]:
        """(의미 base, 상위객체 old-name) 또는 (None, None)."""
        t = val.type
        if t == "identifier" and ctx.text(val) == "_ENV":
            return "env", None
        if t == "bracket_index_expression":
            named = ctx.named_children(val)        # [object, key]
            if len(named) == 2 and named[0].type == "identifier" \
                    and named[1].type == "string":
                field = self._string_key(ctx, named[1])
                if field and _IDENT_RE.match(field):
                    return field, ctx.text(named[0])
        if t == "dot_index_expression":
            named = ctx.named_children(val)        # [object, field]
            if len(named) == 2 and named[0].type == "identifier" \
                    and named[1].type == "identifier":
                return ctx.text(named[1]), ctx.text(named[0])
        return None, None

    def _string_key(self, ctx, string_node) -> str | None:
        content = ctx.first_child(string_node, "string_content")
        if content is None:
            return None
        # 이스케이프가 섞이면 식별자명으로 부적합 → 패스
        if any(c.type == "escape_sequence" for c in content.children):
            return None
        return ctx.text(content)

    def _unique(self, base, obj_old, semantic, used) -> str:
        candidates = [base]
        if obj_old and obj_old in semantic:
            candidates.append(f"{semantic[obj_old]}_{base}")
        for c in candidates:
            if c not in used:
                used.add(c)
                return c
        i = 2
        while f"{base}_{i}" in used:
            i += 1
        name = f"{base}_{i}"
        used.add(name)
        return name
