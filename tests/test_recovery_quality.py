import unittest
from unittest.mock import patch

from tools import recovery_quality as quality


class StructureTests(unittest.TestCase):
    def test_syntax_not_strings(self):
        src = '''local function f(n)
            local r1 = 0
            for i=1,n do if i%2==0 then r1+=i end end
            print("r2 while true do if --") -- function g() end
            return r1
        end'''
        shape = quality.source_shape(src)
        for key in ('loops', 'branches', 'functions', 'calls', 'operator +', 'operator %'):
            self.assertEqual(shape[key], 1, key)
        self.assertEqual(shape['register_tokens'], 3)
        self.assertIsNone(quality.source_shape('while true do'))

    def test_missing_outputs_not_scored_as_empty(self):
        with patch.object(quality, 'fixtures', return_value=[('a', 'return 0', [1, 2])]):
            row = dict(code='if true then return 0 end', ms=1, syntax=True,
                       match=True, partial=False)
            report = quality.structure_report({'a': row})
        self.assertEqual(report['totals']['readable']['branches_absolute_error'], 1)
        self.assertEqual(report['totals']['readable']['verified'], 1)
        self.assertEqual(report['totals']['program']['unscored'], 1)
        self.assertIsNone(report['cases']['a']['program']['shape'])
