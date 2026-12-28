"""Register VM frontends and normalize their results for the decompiler."""
from __future__ import annotations

# (name, module path, function, input mode)
_REGISTRY = [
    ("astro", "vm_lift", "to_ir", "deobf"),
    ("moonsec", "vm_frontend_moonsec", "to_ir", "raw"),
    ("psu", "vm_frontend_psu", "to_ir", "raw"),
    ("ironbrew", "vm_frontend_ironbrew", "to_ir", "raw"),
    ("prometheus", "vm_frontend_prometheus", "to_ir", "raw"),
]


def _load(modname, fnname):
    try:
        mod = __import__(modname, fromlist=[fnname])
        return getattr(mod, fnname, None)
    except Exception:
        return None


def to_ir_any(raw: str, deobf: str | None = None) -> dict | None:
    """등록된 프론트엔드를 순서대로 시도해 첫 매칭의 IR 을 돌려준다.

    raw: 원본 소스. deobf: 파이프라인 결과(없으면 raw 로 대체)."""
    deobf = deobf if deobf is not None else raw
    for name, modname, fnname, mode in _REGISTRY:
        fn = _load(modname, fnname)
        if fn is None:
            continue
        try:
            ir = fn(deobf if mode == "deobf" else raw)
        except Exception:
            ir = None
        if ir:
            return ir
    return None


def to_ir_for(target: str, raw: str, deobf: str | None = None) -> dict | None:
    """특정 target 프론트엔드만 실행."""
    deobf = deobf if deobf is not None else raw
    for name, modname, fnname, mode in _REGISTRY:
        if name != target:
            continue
        fn = _load(modname, fnname)
        if fn is None:
            return None
        return fn(deobf if mode == "deobf" else raw)
    return None


def targets() -> list[str]:
    return [name for name, *_ in _REGISTRY]


def _mode_of(target: str) -> str:
    for name, _m, _f, mode in _REGISTRY:
        if name == target:
            return mode
    return "raw"


def cli_main(target: str, argv=None) -> int:
    """per-target 프론트엔드 스크립트 공통 엔트리: 난독화 소스 -> IR JSON.

        python frontend_<target>.py input.lua [-o out.json]

    deobf 모드 target 은 IR 추출 전에 파이프라인 디오브퍼스케이트를 먼저 적용한다.
    """
    import argparse
    import json

    ap = argparse.ArgumentParser(
        description=f"{target} VM 프론트엔드: 난독화 Lua -> 정규화 IR(JSON)")
    ap.add_argument("input")
    ap.add_argument("-o", "--output", help="JSON 출력 파일(없으면 stdout)")
    args = ap.parse_args(argv)

    with open(args.input, "r", encoding="utf-8") as f:
        src = f.read()

    deobf = src
    if _mode_of(target) == "deobf":
        from beautify import beautify as beautify_src
        from core import Pipeline
        from passes import build_passes
        deobf = beautify_src(Pipeline(build_passes()).run(src))

    ir = to_ir_for(target, src, deobf)
    if ir is None:
        import sys
        sys.stderr.write(f"[{target}] VM 구조를 찾지 못했습니다.\n")
        return 1
    out = json.dumps(ir, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(out)
    else:
        print(out)
    return 0
