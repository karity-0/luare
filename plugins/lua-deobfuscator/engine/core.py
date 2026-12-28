"""Apply source edits and rerun transformation passes until the output stabilizes."""
from __future__ import annotations

from dataclasses import dataclass

from ts_utils import TSContext, parse


@dataclass(frozen=True)
class Replacement:
    """소스의 [start, end) char 구간을 `text` 로 치환."""
    start: int   # inclusive
    end: int     # exclusive
    text: str


def apply_replacements(src: str, reps: list[Replacement]) -> str:
    """겹치지 않는 Replacement 들을 한 번에 적용.

    겹치는 구간이 있으면 앞선(바깥) 것을 우선하고 뒤엣것은 버린다.

    치환/삭제로 단어문자끼리 맞붙어 토큰이 합쳐지는 것을 막기 위해, 인접한
    두 조각의 경계가 모두 단어문자([A-Za-z0-9_])면 공백 하나를 끼운다.
    (예: `return(a~b)end` 에서 `(a~b)`→`689749` 치환 시 `return689749end`
     로 붙는 사고 방지. 공백은 토큰을 가를 뿐 의미를 바꾸지 않아 안전.)
    """
    out: list[str] = []
    last = [""]                  # 지금까지 출력된 마지막 문자

    def emit(piece: str):
        if not piece:
            return
        if last[0] and _is_word(last[0]) and _is_word(piece[0]):
            out.append(" ")
        out.append(piece)
        last[0] = piece[-1]

    pos = 0
    for r in sorted(reps, key=lambda r: r.start):
        if r.start < pos:        # 이전 치환과 겹침 → skip
            continue
        emit(src[pos:r.start])
        emit(r.text)
        pos = r.end
    emit(src[pos:])
    return "".join(out)


def _is_word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


class Pass:
    """디오브퍼스케이션 패스 베이스."""

    name: str = "pass"

    def run(self, ctx: TSContext) -> list[Replacement]:
        raise NotImplementedError


class Pipeline:
    """패스들을 fixpoint 까지 반복 적용."""

    def __init__(self, passes: list[Pass], max_iters: int = 50):
        self.passes = passes
        self.max_iters = max_iters

    def run(self, src: str) -> str:
        self.metrics = []
        ctx = None
        for iteration in range(self.max_iters):
            changed = False
            for p in self.passes:
                if ctx is None:
                    ctx = parse(src)
                reps = p.run(ctx)
                if not reps:
                    continue
                new = apply_replacements(src, reps)
                if new != src:
                    self.metrics.append({"pass":p.name, "iteration":iteration+1, "proposed":len(reps), "delta":len(new)-len(src)})
                    ctx = None
                    src = new
                    changed = True
            if not changed:
                break
        return src
