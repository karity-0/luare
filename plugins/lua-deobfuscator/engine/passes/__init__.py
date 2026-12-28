"""Register the default transformation passes in execution order."""
from .concat_fold import ConcatFoldPass
from .const_call import ConstCallFoldPass
from .dead_code import DeadCodePass
from .flatten_do import FlattenDoPass
from .number_fold import NumberFoldPass
from .rename_aliases import RenameAliasPass
from .rename_vars import RenameVarsPass
from .string_char import StringCharPass
from .string_unescape import StringUnescapePass
from .unflatten_cff import UnflattenCFFPass

DEFAULT_PASSES = [
    NumberFoldPass(),
    ConstCallFoldPass(),
    StringCharPass(),
    StringUnescapePass(),
    ConcatFoldPass(),
    DeadCodePass(),
    FlattenDoPass(),
    RenameAliasPass(),
]

# CFF 해제/변수 리네임은 공격적이라 기본 OFF (--unflatten / --rename 으로 켬).
def build_passes(unflatten: bool = False, rename: bool = False):
    passes = list(DEFAULT_PASSES)
    if unflatten:
        passes = [UnflattenCFFPass()] + passes
    if rename:
        passes = passes + [RenameVarsPass()]
    return passes


__all__ = [
    "NumberFoldPass",
    "ConstCallFoldPass",
    "ConcatFoldPass",
    "StringCharPass",
    "StringUnescapePass",
    "DeadCodePass",
    "FlattenDoPass",
    "RenameAliasPass",
    "RenameVarsPass",
    "UnflattenCFFPass",
    "DEFAULT_PASSES",
    "build_passes",
]
