"""Static checks for structured register programs. No fixture execution."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins/lua-deobfuscator/engine"))
from register_lift import lift


class RegisterLiftTests(unittest.TestCase):
    def test_loop_and_branch(self):
        code = [
            ("LOADK", 9, 1), ("LOADK", 3, 2), ("LOADK", 7, 3), ("LOADK", 8, 4),
            ("FORPREP", 3, 7, 8), ("FORTEST", 4, 3, 7, 8), ("JMPIFNOT", 4, 11),
            ("ADD", 9, 9, 3), ("ADD", 3, 3, 8), ("JMP", 6),
            ("NOT", 2, 9), ("JMPIFNOT", 2, 15), ("SETGLOBAL", 5, 9),
            ("JMP", 16), ("SETGLOBAL", 6, 9), ("RETURN1", 9),
        ]
        constants = {1: 0, 2: 9, 3: 1, 4: -2, 5: "answer", 6: "fallback"}
        out = lift(code, constants)
        self.assertIn("for ", out)
        self.assertIn("if ", out)
        self.assertIn("else", out)
        self.assertIn("answer = ", out)
        self.assertIn("fallback = ", out)
        self.assertIn("return ", out)
        for index, invalid in [(8, ("ADD", 3, 3, 7)), (9, ("JMP", 5)),
                               (7, ("MOVE", 7, 9)), (7, ("LOADNIL", 9)), (11, ("JMPIFNOT", 2, 55))]:
            with self.subTest(index=index):
                bad = code.copy()
                bad[index] = invalid
                self.assertIsNone(lift(bad, constants))

    def test_call_and_escaping(self):
        code = [("GETGLOBAL", 2, 1), ("LOADK", 1, 2), ("CALL1", 0, 2, [1], 0),
                ("CLEARLIST", [1, 2]), ("RETURN0",)]
        self.assertIn(r'log("a\n\"b")', lift(code, {1: "log", 2: 'a\n"b'}))
        self.assertIsNone(lift(code, {1: "log() --", 2: 1}))
        self.assertIsNone(lift(code, {1: "log"}))

    def test_table_and_call_results(self):
        code = [("NEWTABLE", 1), ("LOADK", 2, 1), ("LOADK", 3, 2),
                ("SETTABLE", 1, 2, 3), ("GETTABLE", 4, 1, 2),
                ("GETGLOBAL", 5, 3), ("CALL1", 6, 5, [4], 1),
                ("RETURN2", 4, 6)]
        out = lift(code, {1: "answer", 2: 10, 3: "tostring"})
        self.assertIsNotNone(out)
        self.assertIn("return v4, v6", out)
        self.assertIn("v1[v2] = v3", out)
        self.assertIn("v6 = v5(v4)", out)
        self.assertIn("return tostring()", lift(
            [("GETGLOBAL",1,1), ("TAILCALL0",1,[])], {1:"tostring"}))

    def test_incomplete_programs(self):
        for code in [[], [("JMP", 1)], [("LOADK", 2, 1)], [("UNKNOWN",), ("RETURN0",)],
                     [("RETURN0",), ("SETGLOBAL", 1, 2)], [("RETURN1", 3)]]:
            self.assertIsNone(lift(code, {1: 1}))
