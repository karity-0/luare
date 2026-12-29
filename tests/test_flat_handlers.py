"""Static effects of authored flattened register handlers."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins/lua-deobfuscator/engine"))
from flat_handlers import classify
from ts_utils import parse


def block(text):
    return parse("do " + text + " end").root.named_children[0].named_children[0]


class FlatTests(unittest.TestCase):
    roles = dict(
        reg="R",
        pool="K",
        dst="A",
        left="B",
        right="C",
        extra="D",
        ip="pc",
        dispatch="state",
        globals="env",
    )

    def check(self, text, expected, branches=None):
        blocks = {k: block(src) for k, src in (branches or {}).items()}
        self.assertEqual(classify(block(text), blocks.get, self.roles), expected)

    def test_assignments(self):
        self.check(
            "t,i=reg,dst x=pool[left] t[i]=x t,i,x=nil,nil,nil dispatch=88",
            ("LOADK", "AB"),
        )
        self.check("i=dst x=reg[left] t=reg t[i]=x dispatch=88", ("MOVE", "AB"))
        self.check("x,t,i=nil,reg,dst t[i]=x dispatch=88", ("LOADNIL", "A"))
        self.check(
            "t=globals i=pool[dst] x=reg[left] t[i]=x dispatch=88", ("SETGLOBAL", "AB")
        )
        self.check(
            "t,i=reg,dst k=pool[left] x=globals[k] t[i]=x dispatch=88",
            ("GETGLOBAL", "AB"),
        )

    def test_math(self):
        self.check(
            "t,i=reg,dst x=reg[left] y=reg[right] v=x*y x,y=nil,nil t[i]=v dispatch=88",
            ("MUL", "ABC"),
        )
        self.check("x=reg[right] y=reg[left] reg[dst]=x-y dispatch=88", ("SUB", "ACB"))
        self.check("reg[dst]=reg[left]+reg[right] reg[left]=nil dispatch=88", None)

    def test_control(self):
        self.check("t=dst ip=t t=nil dispatch=88", ("JMP", "A"))
        self.check("v=reg[dst] result=pack(v) v=nil dispatch=nil", ("RETURN1", "A"))
        self.check("result=pack() dispatch=nil", ("RETURN0", ""))
        self.check(
            "v=reg[dst] reg[dst]=nil t=not v dispatch=t and 71 or 89 t=nil",
            ("JMPIFNOT", "AB"),
            {71: "t=left ip=t dispatch=89"},
        )
        self.check("v=reg[dst] reg[dst]=nil dispatch=v and 71 or 89", None)

    def test_strong_dispatch(self):
        from flat_program import runtime

        src = (ROOT / "tests/fixtures/prometheus/Strong.lua").read_text(encoding="utf8")
        entries, lookup, roles, *_ = runtime(src)
        for key, op, fields in [
            (9, "FORPREP", "ABC"),
            (33, "CLEARLIST", "A"),
            (46, "FORTEST", "ABCD"),
            (44, "CALL2", "ABCD"),
            (15, "JMPIFNOT", "AB"),
            (22, "ADD", "ABC"),
            (45, "GT", "ABC"),
            (28, "MUL", "ABC"),
        ]:
            with self.subTest(key=key):
                self.assertEqual(classify(entries[key], lookup, roles), (op, fields))
