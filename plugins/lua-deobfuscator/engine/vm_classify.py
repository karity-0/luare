"""Classify VM handlers by recording their operations on symbolic operands."""
from __future__ import annotations

from contextlib import contextmanager


class Rec:
    """불투명 레지스터 값: 인덱싱/호출/산술/비교를 모두 견디는 센티넬.

    페이로드(레지스터 내용)는 실행하지 않으므로 모든 레지스터 read 는 이 값이 된다.
    proxy 의 _num 은 이걸 0 으로, _lua_eq 는 force 분기로 처리한다."""
    __slots__ = ()


REC = Rec()


def big_stack_thread(target):
    """target() 을 가능한 가장 큰 C-스택 스레드에서 실행(로더가 깊게 재귀).

    메인 스레드의 recursionlimit 을 무리하게 올리면 CPython 이 하드 크래시하므로
    별도 스레드 + 큰 stack_size 로 깊은 재귀를 흡수한다."""
    import sys
    import threading
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 60_000))
    for sz in (256, 128, 64, 32):                  # 큰 C-스택(가능한 최대) 시도
        try:
            threading.stack_size(sz * 1024 * 1024)
            break
        except (ValueError, OverflowError):
            continue
    t = threading.Thread(target=target)
    t.start()
    t.join()


def exec_loader_root(it, halt_types):
    """it 의 root function body 를 fresh env 로 실행, halt 예외를 잡아 돌려준다.

    halt_types: 디스패치 직전에 던지는 예외 타입(또는 튜플). 잡히면 그 예외 객체를,
    아니면(정상종료/_Return/기타 Exception) None 을 반환한다."""
    from vm_eval import Env, _Return
    root = next(iter(it.ctx.walk()))
    env = Env()
    env.vars["_ENV"] = it.G
    env.declare("...", [])
    try:
        it.exec_block(root, env)
    except halt_types as h:
        return h
    except (_Return, Exception):
        pass
    return None


@contextmanager
def proxy_patches(index=None, setindex=None, call=None, num=None, eq=None):
    """recording proxy 의 5개 가로채기 지점을 일괄 patch/restore.

    Interp._index/_setindex/call_value 와 vm_eval._num/_lua_eq 를 주어진 함수로
    교체하고 with 블록 종료 시 원래대로 복원. None 인 항목은 그대로 둔다.
    교체 함수는 원본 위임을 위해 patch **전에** 원본을 캡처해 클로저로 잡아둘 것."""
    import vm_eval
    from vm_eval import Interp
    saved = (Interp._index, Interp._setindex, Interp.call_value,
             vm_eval._num, vm_eval._lua_eq)
    if index is not None:
        Interp._index = index
    if setindex is not None:
        Interp._setindex = setindex
    if call is not None:
        Interp.call_value = call
    if num is not None:
        vm_eval._num = num
    if eq is not None:
        vm_eval._lua_eq = eq
    try:
        yield saved
    finally:
        (Interp._index, Interp._setindex, Interp.call_value,
         vm_eval._num, vm_eval._lua_eq) = saved


def rec_num(orig):
    """proxy 용 _num: Rec(불투명 레지스터)는 0, 나머지는 원본 _num 위임."""
    def _pn(v):
        return 0 if isinstance(v, Rec) else orig(v)
    return _pn


def rec_eq(orig, log, force):
    """proxy 용 _lua_eq: Rec 가 한쪽이면 상대(상수)를 cmp 로 기록하고 force 반환.

    force 가 True/False 두 번 실행으로 분기 taken/fall 두 successor 를 관찰한다."""
    def _pe(x, y):
        if isinstance(x, Rec) or isinstance(y, Rec):
            other = y if isinstance(x, Rec) else x
            if not isinstance(other, Rec):
                log.append(("cmp", other))
            return force
        return orig(x, y)
    return _pe
