"""Resolve library paths through local aliases and string keys."""
from __future__ import annotations

from collections import Counter


class Bindings(dict):
    """Candidates must be visible throughout the path from declaration to use."""
    def __init__(self):
        super().__init__()
        self.spans = {}
        self.writes = []


def build_bindings(ctx):
    decl_count = Counter()
    binding = Bindings()
    for node in ctx.walk():
        if node.type=="variable_list":
            parent=node.parent
            local=(parent.type=="assignment_statement" and parent.parent.type=="variable_declaration")
            for n in node.named_children:
                if n.type=="identifier":
                    decl_count[ctx.text(n)] += 1 if local else 2
                else:
                    binding.writes.append(n)
        elif node.type in ("parameters","for_numeric_clause","function_declaration"):
            names=node.named_children
            if node.type!="parameters":
                names=names[:1]
            for n in names:
                if n.type=="identifier":
                    decl_count[ctx.text(n)] += 2
                elif node.type=="function_declaration":
                    binding.writes.append(n)
    if "_ENV" in decl_count:
        decl_count["string"] += 2

    for node in ctx.walk():                       # 소스 순서(pre-order)
        if node.type != "variable_declaration":
            continue
        asn = ctx.first_child(node, "assignment_statement")
        vlist = ctx.first_child(asn, "variable_list") if asn else None
        elist = ctx.first_child(asn, "expression_list") if asn else None
        if vlist is None or elist is None:
            continue
        names = ctx.named_children(vlist)
        vals = ctx.named_children(elist)
        if len(names) != 1 or len(vals) != 1:
            continue
        name = ctx.text(names[0])
        if decl_count[name] != 1:                 # 유일 선언만(섀도잉 회피)
            continue
        path = resolve_path(ctx, vals[0], binding, decl_count)
        if path is not None:
            binding[name] = path
            binding.spans[name] = (node.end_byte,node.parent.end_byte)
    return binding, decl_count


def resolve_path(ctx, node, binding, decl_count) -> tuple | None:
    t = node.type
    if t == "parenthesized_expression":
        inner = ctx.named_children(node)
        return resolve_path(ctx, inner[0], binding, decl_count) if inner else None
    if t == "identifier":
        x = ctx.text(node)
        if x == "_ENV":
            return None if x in decl_count else ()
        if x in binding:
            if hasattr(binding,"spans"):
                start,end=binding.spans[x]
                if not start<=node.start_byte<end:
                    return None
            return binding[x]
        if x in decl_count:        # 로컬인데 해석 안 됨 → 미상(안전 포기)
            return None
        return (x,)                # 자유 전역
    if t == "bracket_index_expression":
        named = ctx.named_children(node)          # [base, key]
        if len(named) != 2 or named[1].type != "string":
            return None
        base = resolve_path(ctx, named[0], binding, decl_count)
        field = _str_field(ctx, named[1])
        if base is None or field is None:
            return None
        return base + (field,)
    if t == "dot_index_expression":
        named = ctx.named_children(node)          # [base, field]
        if len(named) != 2 or named[1].type != "identifier":
            return None
        base = resolve_path(ctx, named[0], binding, decl_count)
        if base is None:
            return None
        return base + (ctx.text(named[1]),)
    return None


def _str_field(ctx, string_node) -> str | None:
    content = ctx.first_child(string_node, "string_content")
    if content is None:
        return None
    if any(c.type == "escape_sequence" for c in content.children):
        return None
    return ctx.text(content)
