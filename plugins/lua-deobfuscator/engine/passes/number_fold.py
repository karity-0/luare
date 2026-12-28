"""Fold maximal literal expressions without reordering unknown operands."""
from core import Pass, Replacement
from lua_eval import FOLDABLE_TYPES, eval_const, format_number


class NumberFoldPass(Pass):
    name = "number-fold"

    def run(self, ctx):
        reps = []
        # Bound expression work on deep generated inputs. A later pass can
        # still fold a parent once the constant subtree has shrunk.
        stack = [ctx.root]
        while stack:
            node = stack.pop()
            if node.type in FOLDABLE_TYPES and node.end_byte-node.start_byte <= 2048:
                value = eval_const(ctx,node)
                if value is not None:
                    text = format_number(value)
                    start,end = ctx.span(node)
                    if text==ctx.script[start:end]:
                        continue
                    # Negative constants bind less tightly than exponentiation,
                    # and an adjacent minus would introduce a line comment.
                    if text.startswith("-") and (node.type=="parenthesized_expression" or
                            (node.parent and node.parent.type in FOLDABLE_TYPES)):
                        text = "("+text+")"
                    if ctx.script[start:end]!=text:
                        if ctx.script[end:end+2]=="..":
                            text += " "
                        if start>=2 and ctx.script[start-2:start]=="..":
                            text = " "+text
                        reps.append(Replacement(start,end,text))
                    continue
            stack.extend(reversed(node.named_children))
        return reps
