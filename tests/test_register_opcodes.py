"""Static handler recognition against the authored Vmify corpus."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins/lua-deobfuscator/engine"))
from register_opcodes import decode_handlers, layout

SOURCE = (ROOT / "tests/fixtures/prometheus/Vmify.lua").read_text(encoding="utf8")


class HandlerTests(unittest.TestCase):
    def test_corpus(self):
        handlers = decode_handlers(SOURCE)
        self.assertEqual(handlers[22], ("ADD", (2, 4, 5)))
        self.assertEqual(handlers[34], ("GETGLOBAL", (2, 4)))
        self.assertEqual(handlers[15], ("JMPIFNOT", (2, 4)))
        self.assertEqual(handlers[44], ("CALL2", (2, 4, 5, 3)))
        self.assertEqual(handlers[6], ("RETURN0", ()))
        self.assertEqual(len(handlers), 56)

    def test_renaming_and_field_permutation(self):
        import re

        src = re.sub(
            r"\b([TueJon])\b",
            r"name_\1",
            SOURCE.replace("n[2],n[4],n[5],n[3]", "n[3],n[5],n[2],n[4]").replace(
                "e==22", "e==112"
            ),
        )
        self.assertEqual(decode_handlers(src)[112], ("ADD", (3, 5, 2)))

    def test_layout(self):
        src = SOURCE.replace("11508709", "98765").replace("6044269", "45678")
        self.assertEqual(layout(src), ((1, 2, 4, 5, 3), 98765, 45678))
        self.assertIsNone(layout(src.replace("n[5]", "n[4]")))
        self.assertEqual(decode_handlers(src.replace("e==22", "e==23")), {})

    def test_unknown_handler(self):
        self.assertNotIn(22, decode_handlers(SOURCE.replace("T[J]+T[o]", "foo()")))
        self.assertEqual(decode_handlers("--[[" + SOURCE + "]]"), {})
        self.assertEqual(decode_handlers(SOURCE.replace("B=B+1", "B=B-1")), {})
