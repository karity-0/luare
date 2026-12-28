"""Format Lua using the concrete syntax tree while preserving token order."""
from __future__ import annotations

from ts_utils import parse

IND = "    "  # 들여쓰기 1단계 = 스페이스 4

# 단독으로 식별자/숫자와 붙으면 안 되는(=값이 아닌) 키워드.
_KEYWORDS = {
    "and", "or", "not", "return", "if", "then", "elseif", "else", "end",
    "for", "while", "do", "repeat", "until", "function", "local", "in",
    "break", "goto",
}
_VALUE_KEYWORDS = {"nil", "true", "false"}

_ATOMIC = {"string", "comment"}            # 통째로 출력 (내용 보존)


def _is_value_end(tok: str) -> bool:
    """tok 이 primary 식을 끝낼 수 있나 (뒤의 `(`/`[` 가 호출/인덱스인가)."""
    if not tok:
        return False
    if tok in (")", "]", "}"):
        return True
    last = tok[-1]
    if last.isalnum() or last in "_\"'":
        return not (tok in _KEYWORDS and tok not in _VALUE_KEYWORDS)
    return False


def _need_space(prev: str, cur: str) -> bool:
    if cur in (",", ";", ")", "]", "}", ".", ":", "::"):
        return False
    if prev in ("(", "[", "{", ".", ":", "::"):
        return False
    if cur in ("(", "["):
        return not _is_value_end(prev)
    return True


class _Printer:
    def __init__(self, ctx):
        self.ctx = ctx

    # --- inline (한 줄, 단 function_definition 은 블록으로 펼침) --------
    def inline(self, nodes, indent: int) -> str:
        if not isinstance(nodes, list):
            nodes = [nodes]
        out: list[str] = []
        prev = [None]      # 마지막 토큰 텍스트
        suppress = [False]  # 다음 토큰 앞 공백 강제 생략 (단항 연산자용)

        def add(piece: str, key: str):
            if prev[0] is not None and not suppress[0] and _need_space(prev[0], key):
                out.append(" ")
            suppress[0] = False
            out.append(piece)
            prev[0] = key

        def walk(n):
            t = n.type
            if t in _ATOMIC:
                txt = self.ctx.text(n)
                add(txt, txt)
                return
            if t == "function_definition":
                add(self.render_funcdef(n, indent), "function")
                prev[0] = "end"
                return
            if t == "unary_expression":
                op_node = n.children[0]
                op = self.ctx.text(op_node)
                add(op, op)
                if op != "not":          # - ~ # 은 피연산자에 붙임
                    suppress[0] = True
                for c in n.children[1:]:
                    walk(c)
                return
            if n.child_count == 0:
                txt = self.ctx.text(n)
                add(txt, txt)
                return
            for c in n.children:
                walk(c)

        for n in nodes:
            walk(n)
        return "".join(out)

    # --- 블록 ------------------------------------------------------
    def render_block(self, block, indent: int) -> str:
        if block is None:
            return ""
        lines: list[str] = []
        for c in block.children:
            if not c.is_named or c.type == "empty_statement":
                continue                          # 노이즈 `;` 는 출력 안 함
            lines.append(IND * indent + self.render(c, indent))
        return "\n".join(lines)

    # --- 디스패치 --------------------------------------------------
    def render(self, node, indent: int) -> str:
        h = _HANDLERS.get(node.type)
        if h:
            return h(self, node, indent)
        return self.inline(node, indent)

    # --- 구문별 핸들러 ---------------------------------------------
    def _children_before(self, node, stop_type):
        out = []
        for c in node.children:
            if c.type == stop_type:
                break
            out.append(c)
        return out

    def _first(self, node, typ):
        for c in node.children:
            if c.type == typ:
                return c
        return None

    def render_if(self, node, indent: int) -> str:
        named = [c for c in node.children]
        cond = next(c for c in node.children
                    if c.is_named and c.type not in
                    ("block", "elseif_statement", "else_statement"))
        then_block = self._first(node, "block")
        out = ["if " + self.inline(cond, indent) + " then"]
        body = self.render_block(then_block, indent + 1)
        if body:
            out.append(body)
        for c in node.children:
            if c.type == "elseif_statement":
                ec = next(x for x in c.children if x.is_named and x.type != "block")
                eb = self._first(c, "block")
                out.append(IND * indent + "elseif "
                           + self.inline(ec, indent) + " then")
                b = self.render_block(eb, indent + 1)
                if b:
                    out.append(b)
            elif c.type == "else_statement":
                eb = self._first(c, "block")
                out.append(IND * indent + "else")
                b = self.render_block(eb, indent + 1)
                if b:
                    out.append(b)
        out.append(IND * indent + "end")
        return "\n".join(out)

    def render_for(self, node, indent: int) -> str:
        clause = next(c for c in node.children
                      if c.type in ("for_numeric_clause", "for_generic_clause"))
        block = self._first(node, "block")
        out = ["for " + self.inline(clause, indent) + " do"]
        body = self.render_block(block, indent + 1)
        if body:
            out.append(body)
        out.append(IND * indent + "end")
        return "\n".join(out)

    def render_while(self, node, indent: int) -> str:
        cond = next(c for c in node.children if c.is_named and c.type != "block")
        block = self._first(node, "block")
        out = ["while " + self.inline(cond, indent) + " do"]
        body = self.render_block(block, indent + 1)
        if body:
            out.append(body)
        out.append(IND * indent + "end")
        return "\n".join(out)

    def render_repeat(self, node, indent: int) -> str:
        block = self._first(node, "block")
        cond = [c for c in node.children if c.is_named and c.type != "block"][-1]
        out = ["repeat"]
        body = self.render_block(block, indent + 1)
        if body:
            out.append(body)
        out.append(IND * indent + "until " + self.inline(cond, indent))
        return "\n".join(out)

    def render_do(self, node, indent: int) -> str:
        block = self._first(node, "block")
        out = ["do"]
        body = self.render_block(block, indent + 1)
        if body:
            out.append(body)
        out.append(IND * indent + "end")
        return "\n".join(out)

    def render_funcdecl(self, node, indent: int) -> str:
        params = self._first(node, "parameters")
        head_nodes = self._children_before(node, "block")
        header = self.inline(head_nodes, indent)
        block = self._first(node, "block")
        out = [header]
        body = self.render_block(block, indent + 1)
        if body:
            out.append(body)
        out.append(IND * indent + "end")
        return "\n".join(out)

    def render_funcdef(self, node, indent: int) -> str:
        params = self._first(node, "parameters")
        block = self._first(node, "block")
        header = "function" + self.inline(params, indent)
        out = [header]
        body = self.render_block(block, indent + 1)
        if body:
            out.append(body)
        out.append(IND * indent + "end")
        return "\n".join(out)


_HANDLERS = {
    "if_statement": _Printer.render_if,
    "for_statement": _Printer.render_for,
    "while_statement": _Printer.render_while,
    "repeat_statement": _Printer.render_repeat,
    "do_statement": _Printer.render_do,
    "function_declaration": _Printer.render_funcdecl,
    "function_definition": _Printer.render_funcdef,
}


def _sig_tokens(ctx, node, acc: list[str]):
    """공백 무시 토큰열 (문자열/주석은 atomic). 노이즈 `;` 는 무시."""
    if node.type == "empty_statement":
        return
    if node.type in _ATOMIC or node.child_count == 0:
        acc.append(ctx.text(node))
        return
    for c in node.children:
        _sig_tokens(ctx, c, acc)


def beautify(src: str) -> str:
    ctx = parse(src)
    if ctx.root.has_error:           # 파싱 불가 → 손대지 않음
        return src

    printer = _Printer(ctx)
    out = printer.render_block(ctx.root, 0)
    if not out.endswith("\n"):
        out += "\n"

    # 안전 검증: 재파싱 후 토큰열이 동일해야 함
    ctx2 = parse(out)
    if ctx2.root.has_error:
        return src
    a: list[str] = []
    b: list[str] = []
    _sig_tokens(ctx, ctx.root, a)
    _sig_tokens(ctx2, ctx2.root, b)
    if a != b:
        return src

    return out
