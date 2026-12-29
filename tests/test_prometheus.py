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
    def test_strong_layout(self):
        raw = source("Strong")
        out, details = transform(raw, {"decompile": True})
        self.assertTrue(out == raw)
        self.assertIn("VM function", details["views"].keys())
        self.assertEqual(
            details["views"]["VM function"],
            transform(source("Medium"), {"decompile": True})[1]["views"]["VM function"],
        )
        from flat_program import runtime

        entries, lookup, roles, fields, code, pool = runtime(source("Strong"))
        self.assertEqual(len(entries), 56)
        self.assertEqual(fields, (1, 2, 4, 5, 3))
        self.assertEqual((code, pool), (11508709, 6044269))
        self.assertTrue(set("ABCD") <= set(roles.values()))

    def test_build_symbols(self):
        from tools.register_symbols import export

        for preset in ("Medium", "Strong"):
            raw = source(preset)
            symbols = export(source("Vmify"), raw)
            self.assertEqual(
                symbols["strings"], {"6": "result", "8": "print", "9": "total"}
            )
            self.assertEqual(set(symbols), {"sha256", "strings"})
            options = {"decompile": True, "register_symbols": symbols}
            out, details = transform(raw, options)
            self.assertEqual(details["kind"], "VM candidate")
            self.assertTrue(details["decompiled"])
            self.assertIn("build-symbols", details["passes"])
            self.assertIn('print("total", result)', out)
            self.assertNotIn("pool[", out)
            for bad in (
                raw + " ",
                source("Medium" if preset == "Strong" else "Strong"),
            ):
                result, info = transform(bad, options)
                self.assertEqual(info["kind"], "unsupported")
                self.assertTrue(result == bad)
            with self.assertRaises(ValueError):
                export(source("Vmify").replace("{53,2;0}", "{53;2;10}"), raw)

    def test_medium_program(self):
        raw = source("Medium")
        out, details = transform(raw, {"decompile": True})
        self.assertTrue(out == raw)
        self.assertEqual(details["kind"], "unsupported")
        self.assertIn("VM program", details["views"].keys())
        program = json.loads(details["views"]["VM program"])
        self.assertEqual(program["unresolved"], [6, 8, 9])
        self.assertEqual(len(program["instructions"]), 41)
        self.assertIn(["FORPREP", 1, 4, 5], program["instructions"])
        self.assertIn(["RETURN1", 4], program["instructions"])
        template = details["views"]["VM function"]
        self.assertIn("for ", template)
        self.assertIn("env[pool[6]]", template)
        self.assertIn("pool[9]", template)
        self.assertNotIn("while true", template)

    def test_unresolved_dispatch(self):
        for name in ("Medium", "Strong"):
            raw = source(name)
            for options in ({}, {"decompile": True}):
                with self.subTest(name=name, options=options):
                    result, details = transform(raw, options)
                    self.assertEqual(details["kind"], "unsupported")
                    self.assertTrue(result == raw)

    def test_vmify_recovery(self):
        raw = source("Vmify")
        out, d = transform(raw, {"decompile": True})
        self.assertTrue(d["decompiled"])
        self.assertEqual(d["kind"], "VM candidate")
        self.assertIn("VM dispatcher", d["views"])
        self.assertIn("for ", out)
        self.assertIn("if ", out)
        self.assertIn("total", out)
        self.assertNotIn("while true", out)
        self.assertLess(len(out), len(raw) // 4)
        # Replacing a program literal must propagate through the actual lift.
        updated, info = transform(
            raw.replace('"total"', '"changed"'), {"decompile": True}
        )
        self.assertTrue(info["decompiled"])
        self.assertIn("changed", updated)
        self.assertNotIn("total", updated)
        for malformed in (raw.replace("B=B+1", "B=B-1"), "print(42) " + raw):
            self.assertFalse(transform(malformed, {"decompile": True})[1]["decompiled"])

    def test_dispatcher(self):
        raw = source("Vmify")
        # Keep unsupported behavior for an ambiguous loader with a duplicated record.
        invalid = raw.replace('{53,8;"print"}', '{53,8;"print"},{53,8;"other"}')
        self.assertNotEqual(invalid, raw)
        out, d = transform(invalid, {"decompile": True})
        self.assertEqual(d["kind"], "unsupported")
        self.assertTrue(out == invalid)
        self.assertIn("VM dispatcher", d["views"])
        from vm_frontend_prometheus import dispatcher

        info = dispatcher(raw)
        self.assertGreater(len(info["opcodes"]), 30)
        self.assertIsNone(dispatcher("--[[" + raw + "]]"))
        self.assertIsNone(dispatcher(source("Cff")))
        self.assertIsNone(dispatcher(raw.replace("B=B+1", "B=B-1")))
        legacy = """return function(counter, args, up, env)
        local foo, bar
        while counter do
          if counter < 40 then if counter < 20 then counter=nil else counter=1 end
          else counter = 2 end
        end end"""
        self.assertEqual(dispatcher(legacy)["pc"], "counter")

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
        # Supply the authored symbols explicitly to the partial view. This does
        # not count as automatic recovery and must never replace the input.
        for name in ("Medium", "Strong"):
            _, details = transform(source(name), {"decompile": True})
            view = details["views"]["VM function"]
            wrapped = (
                "local fn=(function()\n" + view + "\nend)()\n"
                'return fn(getfenv and getfenv() or _ENV, {[6]="result",[8]="print",[9]="total"})'
            )
            for binary in ("logger-linux", "logger53-linux"):
                self.assertEqual(effects(wrapped, binary), expected)
            from tools.register_symbols import export

            symbols = export(source("Vmify"), source(name))
            candidate, info = transform(
                source(name), {"decompile": True, "register_symbols": symbols}
            )
            self.assertIn("build-symbols", info["passes"])
            for binary in ("logger-linux", "logger53-linux"):
                self.assertEqual(effects(candidate, binary), expected)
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
