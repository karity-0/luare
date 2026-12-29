import unittest
from lua_flow import SymbolicRuntime, normalize_source


class SymbolicRecovery(unittest.TestCase):
    def setUp(self):
        self.graph = SymbolicRuntime()

    def step(self, op, a=0, b=0, c=0, regs=None, **extra):
        event = dict(event='vm_instruction', pc=len(self.graph.nodes)+1, frame='test',
                     opcode=op, operands=dict(A=a,B=b,C=c,B_constant=b>=256,C_constant=c>=256),
                     registers=regs or {})
        return self.graph.enrich(dict(event, **extra))

    def test_same_number_distinct_versions(self):
        self.step('VARARG', b=2)
        self.step('MUL', 1, 0, 256, dict(B_value=5,C_value=3))
        self.step('ADD', 1, 1, 257, dict(B_value=15,C_value=2))
        e = self.step('RETURN', 1, 2, regs=dict(A_value=17))
        self.assertIn('select(1, ...)', e['symbolic_source'])
        nodes=self.graph.nodes
        out=nodes[e['observations'][0]['id']]
        self.assertEqual((out['observed'],out['op']),(17,'ADD'))
        self.assertEqual(nodes[out['deps'][0]]['observed'],15)
        self.assertEqual(nodes[0]['kind'],'input')
        self.assertNotEqual(self.step('LOADK',1,constant=17)['symbolic_id'],out['id'])

    def test_missing_conflict_nil_and_frame(self):
        self.assertEqual(self.step('LOADK')['symbolic_kind'],'unknown')
        self.assertEqual(self.step('ADD',1,0,256)['symbolic_kind'],'partial')
        self.assertIn('nil',self.step('LOADK',constant=None)['symbolic_source'])
        self.assertEqual(self.step('MOVE',1,0,regs={'B_value':0})['observations'][0]['kind'],'conflicting')
        self.assertIn('R0',self.step('RETURN',0,2,thread=2)['symbolic_source'])
        self.assertEqual(self.step('LOADBOOL',0,0)['symbolic_kind'],'constant')
        self.assertEqual(self.step('MOVE',1,0,regs={'B_value':0})['observations'][0]['kind'],'conflicting')

    def test_unknown_writes_calls_and_open_results(self):
        self.step('LOADK',2,constant='old')
        call=self.step('CALL',0,1,4,regs={'A_value':'<function>'},modeled=True)
        self.assertEqual(call['symbolic_kind'],'modeled')
        self.assertNotIn('old',self.step('RETURN',1,3)['symbolic_source'])
        self.step('CALL',0,1,0)
        self.assertIn('R2',self.step('RETURN',2,2)['symbolic_source'])
        self.step('LOADK',1,constant='old')
        self.assertEqual(self.step('UNKNOWN',1)['symbolic_kind'],'unknown')
        self.assertNotIn('old',self.step('RETURN',1,2)['symbolic_source'])

    def test_varargs_stop_but_concat_continues(self):
        src = 'local v = ...\nlocal z = "prefix" ..\n v\nreturn z'
        self.assertEqual([s.src_line for s in normalize_source(src)], [1, 2, 4])

    def test_growth_keeps_edges(self):
        self.step('VARARG',b=2)
        for _ in range(100):
            event=self.step('ADD',0,0,0)
        self.assertEqual(len(self.graph.nodes),101)
        self.assertEqual(self.graph.nodes[-1]['deps'],[99,99])
        self.assertLessEqual(len(event['symbolic_source']),self.graph.MAX_EXPRESSION)
        self.assertIn('truncated',event['symbolic_source'])
        for _ in range(8192):
            event=self.step('MOVE')
        self.assertEqual(len(self.graph.nodes),8192)
        self.assertTrue(event['symbolic_partial'])
