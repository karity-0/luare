"""Fold concatenations of constant Lua strings."""
from __future__ import annotations

from core import Pass, Replacement
from lua_eval import decode_escape, lua_string_literal


def _string_bytes(ctx, node) -> list[int] | None:
    """string 리터럴 노드의 실제 바이트 값 목록(이스케이프 디코드). 불가하면 None."""
    kids = node.children
    if not kids:
        return None
    opent = ctx.text(kids[0])
    if opent.startswith("["):                      # 롱 스트링 [[...]] : 원문 그대로
        body = "".join(ctx.text(c) for c in kids if c.type == "string_content")
        body = body.replace("\r\n","\n").replace("\n\r","\n").replace("\r","\n")
        return list(body.removeprefix("\n").encode("utf-8"))
    out: list[int] = []
    for c in kids:
        if c.type != "string_content":
            continue
        s, e = ctx.span(c)
        cur = s
        escs = sorted((k for k in c.children if k.type == "escape_sequence"),
                      key=lambda n: n.start_byte)
        for esc in escs:
            es, ee = ctx.span(esc)
            if es > cur:
                out.extend(ctx.script[cur:es].encode("utf-8"))
            val = decode_escape(ctx.text(esc))
            if val is None:
                return None
            if ctx.text(esc).startswith("\\u"):
                if val>0x10FFFF or 0xD800<=val<=0xDFFF:
                    return None
                out.extend(chr(val).encode("utf-8"))
            elif 0<=val<=255:
                out.append(val)
            else:
                return None
            cur = ee
        if e > cur:
            out.extend(ctx.script[cur:e].encode("utf-8"))
    return out


def _is_concat(ctx, node) -> bool:
    return (node.type == "binary_expression"
            and ctx.first_child(node, "..") is not None)


def _concat_value(ctx, node) -> list[int] | None:
    """node 가 상수 문자열(또는 그들의 `..` 체인)이면 합친 바이트 목록, 아니면 None."""
    if node.type == "string":
        return _string_bytes(ctx, node)
    if _is_concat(ctx, node):
        kids = ctx.named_children(node)
        if len(kids) != 2:
            return None
        left = _concat_value(ctx, kids[0])
        right = _concat_value(ctx, kids[1])
        if left is None or right is None:
            return None
        return left + right
    return None


class ConcatFoldPass(Pass):
    name = "concat-fold"

    def run(self, ctx) -> list[Replacement]:
        reps: list[Replacement] = []
        for node in ctx.walk():
            if not _is_concat(ctx, node):
                continue
            parent = node.parent
            if parent is not None and _is_concat(ctx, parent):
                continue                            # 체인 중간 — 최상위에서 처리
            val = _concat_value(ctx, node)
            if val is None:
                continue
            lit = lua_string_literal(val)
            start, end = ctx.span(node)
            if ctx.script[start:end] == lit:
                continue
            reps.append(Replacement(start, end, lit))
        return reps
