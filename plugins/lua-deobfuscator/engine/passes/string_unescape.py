"""Decode supported escape sequences in Lua string literals."""
from __future__ import annotations

from core import Pass, Replacement
from lua_eval import decode_escape

# 더블/싱글쿼트 어느 문자열에 들어가도 안전하도록 따옴표·백슬래시는 제외.
_UNSAFE_CHARS = set('"\'\\')


class StringUnescapePass(Pass):
    name = "string-unescape"

    def _escapes(self, node):
        """string 노드 서브트리의 escape_sequence 노드들(소스 순)."""
        out = []
        stack = list(node.children)
        while stack:
            n = stack.pop()
            if n.type == "escape_sequence":
                out.append(n)
            else:
                stack.extend(n.children)
        out.sort(key=lambda n: n.start_byte)
        return out

    def run(self, ctx) -> list[Replacement]:
        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type != "string":
                continue
            escs = self._escapes(node)
            if not escs:
                continue
            start, end = ctx.span(node)
            # 1) 문자열을 (raw 텍스트 | 디코드 글자 | 그대로 둘 escape) 조각으로 분해.
            segs: list[tuple] = []  # ("raw", s) | ("char", c) | ("esc", text, val)
            cur = start
            for e in escs:
                es, ee = ctx.span(e)
                if es > cur:
                    segs.append(("raw", ctx.script[cur:es]))
                et = ctx.text(e)
                val = decode_escape(et)
                if val is not None and 0x20 <= val <= 0x7E and chr(val) not in _UNSAFE_CHARS:
                    segs.append(("char", chr(val)))
                else:
                    segs.append(("esc", et, val))
                cur = ee
            if end > cur:
                segs.append(("raw", ctx.script[cur:end]))

            # 2) 조립. 디코드된 글자가 짧은 십진 escape 바로 뒤에 붙으면(`\39`+`1`)
            #    Lua 가 `\391` 로 잘못 읽으므로, 뒤에 숫자가 오는 짧은 십진 escape는
            #    3자리(`\039`)로 정규화해 흡수를 막는다.
            pieces: list[str] = []
            changed = False
            for i, seg in enumerate(segs):
                if seg[0] == "char":
                    pieces.append(seg[1])
                    changed = True
                elif seg[0] == "raw":
                    pieces.append(seg[1])
                else:  # esc
                    et, val = seg[1], seg[2]
                    is_decimal = len(et) >= 2 and et[1].isdigit()
                    if is_decimal and len(et) < 4 and val is not None and _next_char(segs, i).isdigit():
                        pieces.append("\\%03d" % val)
                        changed = True
                    else:
                        pieces.append(et)
            if not changed:
                continue
            reps.append(Replacement(start, end, "".join(pieces)))
        return reps


def _next_char(segs: list[tuple], i: int) -> str:
    """segs[i] 다음에 실제로 출력될 첫 글자(없으면 빈 문자)."""
    for index in range(i + 1, len(segs)):
        seg = segs[index]
        if seg[0] == "char":
            return seg[1]
        if seg[0] == "raw":
            if seg[1]:
                return seg[1][0]
        else:  # esc 는 항상 '\' 로 시작
            return "\\"
    return ""
