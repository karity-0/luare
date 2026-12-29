"""Only the fixed, authored corpus runs in the isolated Lua worker."""
import json
import sys
import unittest

from logger import isolated
from tests.test_plugin import transform
from tools.generate_prometheus import FIXTURES, PRESETS


def source(name):
    return (FIXTURES / (name + ".lua")).read_text(encoding="utf8")


class CorpusTests(unittest.TestCase):
    def test_cff_recovery(self):
        for name in ("Weak", "Cff"):
            with self.subTest(name=name):
                raw = source(name)
                out, d = transform(raw, {"cff_unflatten": True, "decompile": True})
                self.assertIn("unflatten-cff", d["passes"])
                self.assertEqual(d["kind"], "transformed")
                self.assertIn("while true do", out)
                self.assertNotIn("10812451", out)

    @unittest.skipUnless(
        sys.platform == "linux" and (isolated.ROOT / ".build/logger53-linux").exists(),
        "requires isolated Lua 5.3 worker",
    )
    def test_fixture_effects(self):
        def effects(code, binary="logger53-linux"):
            # Compare numeric values before rendering to avoid Lua 5.1/5.3 float spelling differences.
            wrapped = (
                """local saved=print
function print(tag,n) assert(tag=="total" and n==12) saved(tag,math.floor(n)) end
local function run(...)
"""
                + code
                + """
end
local returned=run()
assert(returned==12 and result==12)
saved("effect",math.floor(returned),math.floor(result))"""
            )
            rc, data = isolated.capture(wrapped.encode(), binary=binary, limit=1000000)
            self.assertEqual(rc, 0, data[-500:])
            return [
                row["code"]
                for row in map(json.loads, data.splitlines())
                if row["event"] == "output"
            ]

        expected = effects(source("original"))
        self.assertEqual(expected, ['print("total", 12)', 'print("effect", 12, 12)'])
        for name in PRESETS:
            with self.subTest(preset=name):
                raw = source(name)
                self.assertEqual(effects(raw), expected)
                self.assertEqual(effects(raw, "logger-linux"), expected)
                result, d = transform(raw, {"decompile": True, "cff_unflatten": True})
                if d["kind"] == "unsupported":
                    self.assertEqual(result, raw)
                else:
                    self.assertEqual(effects(result), expected)
                    self.assertEqual(effects(result, "logger-linux"), expected)
