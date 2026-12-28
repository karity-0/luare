"""Choose local names from observed roles and avoid scope collisions."""
from __future__ import annotations

import re

from core import Pass, Replacement

_BUILTINS = {
    "print", "pairs", "ipairs", "next", "type", "tostring", "tonumber",
    "select", "error", "assert", "pcall", "xpcall", "setmetatable",
    "getmetatable", "rawget", "rawset", "rawequal", "rawlen", "require",
    "loadstring", "load", "dofile", "loadfile", "collectgarbage", "unpack",
    "string", "table", "math", "os", "io", "coroutine", "debug", "bit32",
    "utf8", "_G", "_ENV", "_VERSION", "true", "false", "nil",
}


def _is_gibberish(name: str) -> bool:
    if name in _BUILTINS:
        return False
    if re.match(r"^_v\d", name):
        return True
    has_digit = any(c.isdigit() for c in name)
    has_lower = any(c.islower() for c in name)
    has_upper = any(c.isupper() for c in name)
    if has_digit and len(name) >= 6:
        return True
    if has_lower and has_upper and len(name) >= 8:   # mixedCase 긴 이름
        return True
    return False


class RenameVarsPass(Pass):
    name = "rename-vars"

    def run(self, ctx) -> list[Replacement]:
        roles: dict[str, str] = {}       # name -> role (첫 선언 기준)
        field_names: set[str] = set()
        used: set[str] = set()

        for node in ctx.walk():
            if node.type == "identifier":
                used.add(ctx.text(node))
                if self._is_field(node):
                    field_names.add(ctx.text(node))
            self._collect_roles(ctx, node, roles)

        # 리네임 대상: gibberish + 필드로 안 쓰임
        targets = {n: r for n, r in roles.items()
                   if _is_gibberish(n) and n not in field_names}
        if not targets:
            return []

        rename = self._assign_names(targets, used)

        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type != "identifier":
                continue
            new = rename.get(ctx.text(node))
            if new is None or self._is_field(node) or self._is_table_key(node):
                continue
            start, end = ctx.span(node)
            reps.append(Replacement(start, end, new))
        return reps

    # --- 역할 수집 -------------------------------------------------
    def _collect_roles(self, ctx, node, roles):
        def put(name_node, role):
            if name_node.type != "identifier":
                return
            nm = ctx.text(name_node)
            roles.setdefault(nm, role)        # 첫 선언 역할 유지

        t = node.type
        if t == "for_numeric_clause":
            named = ctx.named_children(node)
            if named:
                put(named[0], "loop")
        elif t == "for_generic_clause":
            vl = ctx.first_child(node, "variable_list")
            for n in ctx.named_children(vl) if vl else []:
                put(n, "loop")
        elif t == "parameters":
            for n in ctx.named_children(node):
                put(n, "param")
        elif t == "function_declaration":
            nm = ctx.first_child(node, "identifier")
            if nm is not None:
                put(nm, "func")
        elif t == "variable_declaration":
            asn = ctx.first_child(node, "assignment_statement")
            vlist = (ctx.first_child(asn, "variable_list") if asn
                     else ctx.first_child(node, "variable_list"))
            elist = ctx.first_child(asn, "expression_list") if asn else None
            names = ctx.named_children(vlist) if vlist else []
            vals = ctx.named_children(elist) if elist else []
            role = "var"
            if len(names) == 1 and len(vals) == 1:
                if vals[0].type == "function_definition":
                    role = "func"
                elif vals[0].type == "table_constructor":
                    role = "table"
            for n in names:
                put(n, role)

    # --- 새 이름 배정 ----------------------------------------------
    def _assign_names(self, targets, used) -> dict[str, str]:
        counters = {"loop": 0, "func": 0, "table": 0, "param": 0, "var": 0}
        loop_pool = list("ijklmnpqrs")
        rename: dict[str, str] = {}
        for name in targets:                 # dict 는 삽입(=소스) 순서 유지
            role = targets[name]
            while True:
                counters[role] += 1
                c = counters[role]
                if role == "loop":
                    cand = loop_pool[c - 1] if c <= len(loop_pool) else f"i{c}"
                elif role == "func":
                    cand = f"fn{c}"
                elif role == "table":
                    cand = f"t{c}"
                elif role == "param":
                    cand = f"a{c}"
                else:
                    cand = f"v{c}"
                if cand not in used:
                    break
            used.add(cand)
            rename[name] = cand
        return rename

    # --- 위치 판별 -------------------------------------------------
    def _is_field(self, node) -> bool:
        p = node.parent
        if p is not None and p.type in ("dot_index_expression",
                                        "method_index_expression"):
            named = [c for c in p.children if c.is_named]
            return bool(named) and node is named[-1]
        return False

    def _is_table_key(self, node) -> bool:
        p = node.parent
        if p is not None and p.type == "field":
            named = [c for c in p.children if c.is_named]
            has_eq = any(c.type == "=" for c in p.children)
            return has_eq and bool(named) and node is named[0]
        return False
