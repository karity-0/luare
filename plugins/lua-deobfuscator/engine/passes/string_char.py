"""Convert constant string.char calls and their aliases to string literals."""
from __future__ import annotations

from aliases import build_bindings, resolve_path
from core import Pass, Replacement
from lua_eval import eval_const, lua_string_literal

_TARGET = ("string", "char")


class StringCharPass(Pass):
    name = "string-char"

    def run(self, ctx) -> list[Replacement]:
        binding, decl_count = build_bindings(ctx)

        for target in binding.writes:
            if target.type not in ("bracket_index_expression","dot_index_expression","method_index_expression"):
                continue
            base=resolve_path(ctx,target.named_children[0],binding,decl_count)
            if base in ((),("string",),("_G",),("_G","string")):
                return []
        reps: list[Replacement] = []
        for node in ctx.walk():
            if node.type != "function_call":
                continue
            if node.parent.type in ("chunk","block","function_call","dot_index_expression","bracket_index_expression","method_index_expression"):
                continue
            named = ctx.named_children(node)          # [fn, arguments]
            if len(named) < 2 or named[-1].type != "arguments":
                continue
            if resolve_path(ctx, named[0], binding, decl_count) != _TARGET:
                continue

            args = ctx.named_children(named[-1])
            if not args:
                continue
            byte_values: list[int] = []
            ok = True
            for arg in args:
                val = eval_const(ctx, arg)
                if isinstance(val, float) and val.is_integer():
                    val = int(val)
                if not isinstance(val, int) or not (0 <= val <= 255):
                    ok = False
                    break
                byte_values.append(val)
            if not ok:
                continue

            start, end = ctx.span(node)
            reps.append(Replacement(start, end, lua_string_literal(byte_values)))
        return reps
