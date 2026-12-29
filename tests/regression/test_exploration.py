"""Deterministic replay policy checks, without invoking workers."""
import json
import unittest
from unittest.mock import patch
from logger import isolated


def record(*, paths=(1,2), output='A', jumps=1, destinations=(1,2), full=False):
    ops = [[0,1,1,1,"GETVARARGS",0,2,0,0,0,None,1],[1,2,int(full),1,"RETURN",0,1,0,1,0,None,1]]
    ir = dict(root=0, version=1, functions=[dict(id=0,ops=ops,locals=[],up=[],params=0,vararg=True)])
    rows = [dict(event='start')]
    rows.extend(dict(event='condition',proto=0,pc=0,destination=i) for i in destinations)
    rows.extend(dict(event='step',proto=0,pc=i) for i in paths)
    rows.extend([dict(event='branch_summary',proto=0,pc=0,jumps=jumps,passes=1,target=2,fallthrough=1,unknown=0),
                 dict(event='output',code=output),dict(event='return',trace_ir=ir,static_ir=ir)])
    return 0,b''.join(json.dumps(r).encode()+b'\n' for r in rows)


class ExplorationTests(unittest.TestCase):
    def replay(self,a,b):
        with patch.object(isolated,'capture',side_effect=[a]+[b]*7) as call:
            _,data=isolated.explore(b'')
        return json.loads(data.splitlines()[-1])['exploration'],call.call_count

    def test_profile_budget(self):
        _,raw=record()
        rows=list(map(json.loads,raw.splitlines()))
        rows[0]["profile"]={"PlaceId":0}
        rows[1:1]=[dict(event="read",seq=20,profile_field="PlaceId",code="do local _ = game.PlaceId end"),
                   dict(event="condition",proto=0,pc=1,seq=21,inputs=[20],input_expression="game.PlaceId",
                        values="game.PlaceId = 0",predicate="game.PlaceId == 123",result=False)]
        fixture=0,b"".join(json.dumps(r).encode()+b"\n" for r in rows)
        with patch.object(isolated,"capture",return_value=fixture) as call, \
             patch.object(isolated.time,"monotonic",side_effect=[100,122.9]):
            _,data=isolated.explore(b"")
        self.assertEqual(call.call_count,1)
        self.assertEqual(call.call_args.kwargs["deadline_cap"],123)
        self.assertEqual(json.loads(data.splitlines()[-1])["exploration"]["stop"],"deadline")

    def test_independent_reasons(self):
        for key,other in [('destination',record(destinations=(3,))),('summary',record(jumps=2)),
                          ('order',record(paths=(2,1))),('outputs',record(output='B'))]:
            with self.subTest(key):
                data,_=self.replay(record(),other)
                self.assertIn(key,data['attempts'][0]['changes'])
                self.assertEqual(data['added'][0]['trial'],1)
                self.assertEqual(data['attempts'][1]['reason'],'duplicate')
                self.assertEqual(len(data['added']),1)

    def test_full_does_not_prove_paths_complete(self):
        data,calls=self.replay(record(full=True),record(full=True,output='B'))
        self.assertGreater(calls,1)
        self.assertTrue(data['static_sites_covered'])
        self.assertEqual(data['added'][0]['observations']['outputs'],['B'])
        self.assertIn(data['stop'],('inputs exhausted','trial limit'))

    def test_budget_and_partial_are_visible(self):
        for pair,reason in [((3,b'{}'),'incomplete'),((0,b'x'*(4*isolated.MIB+1)),'size limit')]:
            data,_=self.replay(record(),pair)
            self.assertEqual(data['attempts'][0]['reason'],reason)
            self.assertEqual(data['added'],[])
