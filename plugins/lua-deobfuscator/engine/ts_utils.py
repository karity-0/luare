"""Map tree-sitter byte offsets to source positions for rewriting."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

import tree_sitter as ts
import tree_sitter_lua as tsl

_LANG = ts.Language(tsl.language())
_PARSER = ts.Parser(_LANG)


def _build_b2c(script: str, nbytes: int) -> list[int]:
    """byte offset → char offset 매핑."""
    b2c = [0] * (nbytes + 1)
    b = 0
    for ci, ch in enumerate(script):
        nb = b + len(ch.encode("utf-8"))
        while b < nb:
            b2c[b] = ci
            b += 1
    b2c[nbytes] = len(script)
    return b2c


class TSContext:
    """파싱된 tree-sitter 트리 + byte/char 변환 + 순회 헬퍼."""

    def __init__(self, script: str):
        self.script = script
        data = script.encode("utf-8")
        self.tree = _PARSER.parse(data)
        self.root = self.tree.root_node
        self.b2c = range(len(data)+1) if script.isascii() else _build_b2c(script, len(data))

    # --- offset 변환 -------------------------------------------------
    def cs(self, node) -> int:
        """char 기준 start (inclusive)."""
        return self.b2c[node.start_byte]

    def ce(self, node) -> int:
        """char 기준 end (inclusive)."""
        return self.b2c[node.end_byte] - 1

    def span(self, node) -> tuple[int, int]:
        """(start, end) char 기준, end 는 exclusive — Replacement 용."""
        return self.b2c[node.start_byte], self.b2c[node.end_byte]

    def text(self, node) -> str:
        return self.script[self.b2c[node.start_byte]:self.b2c[node.end_byte]]

    # --- 순회 --------------------------------------------------------
    def walk(self):
        """모든 노드를 DFS 로 순회."""
        stack = [self.root]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(reversed(n.children))

    def named_children(self, node) -> list:
        return [c for c in node.children if c.is_named]

    def first_child(self, node, typ):
        for c in node.children:
            if c.type == typ:
                return c
        return None

    # --- 디버그 ------------------------------------------------------
    def dump(self) -> str:
        lines: list[str] = []

        def visit(node, depth=0):
            indent = "  " * depth
            if node.child_count == 0:
                lines.append(f"{indent}{node.type} {self.text(node)!r}")
            else:
                lines.append(f"{indent}{node.type}")
            for child in node.children:
                visit(child, depth + 1)

        visit(self.root)
        return "\n".join(lines)


_current = ContextVar("lua_parse_cache", default=None)


@contextmanager
def analysis_scope():
    """Share one read-only syntax tree between adjacent passes of a job."""
    token = _current.set([])
    try:
        yield
    finally:
        _current.reset(token)


def parse(script: str) -> TSContext:
    cache = _current.get()
    if cache is None:
        return TSContext(script)
    if not cache or cache[0].script != script:
        cache[:] = [TSContext(script)]
    return cache[0]
