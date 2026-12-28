"""Differential checks on fixed, self-authored literals only. No input paths."""
import shutil
import subprocess
import unittest

from tests.test_plugin import transform


class SourceSemantics(unittest.TestCase):
    def test_unknown_numeric_operands(self):
        for expr in ["x+5-5","x-x","x*0","f()+0","0^-1","9223372036854775807+1"]:
            with self.subTest(expr=expr):
                out,_=transform("return "+expr,{})
                self.assertEqual("".join(out.split()),"return"+expr)

    def test_shadowing_and_reassignment(self):
        for src in [
            "return function(string) return string.char(65) end",
            "local c=string.char c=f return c(65)",
            "local string return string.char(65)",
            "do local c=string.char end return c(65)",
            "local x=c(65) local c=string.char return x",
            "local s=string s.char=f return string.char(65)",
            "local _ENV=e return string.char(65)",
            "for string=1,4 do print(string.char(65)) end",
            "function string.char(x) return x end return string.char(65)",
        ]:
            with self.subTest(src=src):
                self.assertIn("65",transform(src,{})[0])
        self.assertIn('"A"',transform("local s=string local c=s.char return c(65)",{})[0])

    @unittest.skipUnless(shutil.which("lua"),"requires Lua 5.3")
    def test_owned_lua53_examples(self):
        def execute(src):
            return subprocess.run(["lua","-E","-"],input=src.encode(),capture_output=True,
                                  timeout=3,check=True).stdout
        if execute("print(_VERSION)").strip()!=b"Lua 5.3":
            self.skipTest("requires Lua 5.3")
        cases=[
            "local x=3 print(x-(3-5),(0-2)^x,(0-2)^(x+1))",
            "print(9223372036854775807+1,math.type(9223372036854775807+1),0^-1)",
            "print(1.0//0.1,1.0%0.1,(3-5)..'!!')",
            r'print("\u{e9}".."x", "\u{1F680}".."\255")',
            'print([=[\nhello]=].."!",[=[\n\nxyz]=].."!")',
            'local function f(string) return string.char(65) end print(f({char=function(x) return x end}))',
            'local c=string.char c=function(x) return x end print(c(65))',
            'local x=setmetatable({},{__add=function() print("add") return 10 end}) print(x+5-5)',
            'local function f() return 4,8 end local function g() return f()+0 end print(g())',
            'local x=1.0 print(math.type(x-x),math.type(x*0),math.type(2^3))',
        ]
        for src in cases:
            with self.subTest(src=src):
                out,_=transform(src,{})
                self.assertEqual(execute(src),execute(out),out)

    @unittest.skipUnless(shutil.which("lua"),"requires Lua 5.3")
    def test_generated_numeric_expressions(self):
        import random
        rng=random.Random(42017)
        def generate(depth):
            if depth==0 or rng.random()<0.18:
                return rng.choice(["0", "1", "2", "3", "4", "11", "64", "0xff", "0.0", "0.125", "3.25", "(-1)", "(-0.0)", "x"])
            op=rng.choice(["+","-","*","/","//","%","^","&","|","~","<<",">>"])
            left=generate(depth-1)
            right=rng.choice(["2","0","(-1)","3"]) if op=="^" else generate(depth-1)
            return f"({left} {op} {right})"

        def run(source):
            proc=subprocess.run(["lua","-E","-"],input=source.encode("ascii"),capture_output=True,
                                timeout=5,check=False)
            self.assertEqual(proc.returncode,0,proc.stderr[:400])
            return proc.stdout.splitlines()

        if run("print(_VERSION)")!=[b"Lua 5.3"]:
            self.skipTest("requires Lua 5.3")
        # Each case is constructed from the literals and operators above.
        # Compare exact integer values, hexadecimal floats, and error status.
        head="""local x=5
local function check(f)
    local ok,n=pcall(f)
    if not ok then print("error")
    elseif math.type(n)=="integer" then print("int",n)
    elseif n~=n then print("nan")
    else print("float",string.format("%a",n)) end
end
"""
        for batch in range(8):
            expr=[generate(4) for _ in range(64)]
            code=head+"".join("check(function() return "+e+" end)\n" for e in expr)
            transformed,_=transform(code,{})
            before,after=run(code),run(transformed)
            self.assertEqual(len(before),len(expr))
            self.assertEqual(len(after),len(expr))
            for e,a,b in zip(expr,before,after):
                with self.subTest(batch=batch,expr=e):
                    self.assertEqual(a,b)
