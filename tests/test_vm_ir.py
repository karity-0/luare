"""End-to-end Luau IR tests using only fixed examples and isolated workers."""
import json
from pathlib import Path
import subprocess
import unittest
import luau_backend

ROOT=Path(__file__).resolve().parents[1]
FIXTURES={
    "helper":"""local bytes=buffer.create(12)
for i,v in ipairs({31,42,53,64,75}) do buffer.writeu8(bytes,2*i,v) end
local pc=1
local function nextValue()
    local op=buffer.readu8(bytes,pc*2)
    pc+=1
    return op
end
local parts={{},{}}
while true do
    local op=nextValue()
    if op==31 then parts[1][1]=2
    elseif op==42 then parts[2][1]=parts[1][1]+2
    elseif op==53 then parts[1][1]=parts[2][1]*7
    elseif op==64 then print(parts[1][1])
    elseif op==75 then break end
end
""",
    "buffer": """local stream=buffer.create(32)
local a,b={},{}
local function off(i)
    return i*4-4
end
for i,v in ipairs({10,20,30,40,50}) do buffer.writeu16(stream,off(i),v) end
local pc=1
while true do
    local opcode=buffer.readu16(stream,pc*4-4)
    pc+=1
    if opcode==10 then a[1]=3
    elseif opcode==20 then b[1]=a[1]+2
    elseif opcode==30 then a[1]=b[1]*4
    elseif opcode==40 then print(a[1])
    elseif opcode==50 then break end
end
""",
    "transformed": """local code={}
for i,v in ipairs({11,21,31,41,51}) do code[bit32.bxor(i,7)]=v end
local cells={{},{}}
local i=1
while true do
 local op=code[bit32.bxor(i,7)]
 i+=1
 if op==11 then cells[1][1]=9
 elseif op==21 then cells[2][1]=cells[1][1]-2
 elseif op==31 then cells[1][1]=cells[2][1]*3
 elseif op==41 then print(cells[1][1])
 elseif op==51 then break end
end
""",

    'indexed': '''local code={{1,3},{2,7},{3,5},{4},{5,2},{6},{1,99}}
local slots,stack={},{}
local pc,sp=1,0
while true do
 local ins=code[pc]
 pc+=1
 local op=ins[1]
 if op==1 then slots[1]=ins[2]
 elseif op==2 then
  if slots[1]<0 then pc=ins[2] end
 elseif op==3 then
  sp+=1
  stack[sp]=pc
  pc=ins[2]
 elseif op==4 then print(slots[1]) break
 elseif op==5 then slots[1]=slots[1]+ins[2]
 elseif op==6 then pc=stack[sp] sp-=1 end
end''',
    'handlers': '''local data={11,21,31,21,41}
local ip=1
local t={}
local ops={}
ops[11]=function() t[1]=3 return 2 end
ops[21]=function() t[1]=t[1]*2 return ip+1 end
ops[31]=function() print(t[1]) return 4 end
ops[41]=function() print(t[1]) return nil end
while ip do ip=ops[data[ip]]() end''',
    'loop': '''local code={11,12,13,14,15}
local pc=1
local t={}
while true do
    local op=code[pc]
    pc+=1
    if op==11 then t[1]=1
    elseif op==12 then print(t[1])
    elseif op==13 then t[1]+=1
    elseif op==14 then if t[1]<=3 then pc=2 end
    elseif op==15 then break end
end''',
    'jump': '''local n=...
local code={10,20,30,40,50}
local pc=1
local slots={}
while true do
    local tag=code[pc]
    pc=pc+1
    if tag==10 then slots[1]=2
    elseif tag==20 then
        if n==37 then pc=4 end
    elseif tag==30 then slots[1]=slots[1]+1
    elseif tag==40 then slots[1]=slots[1]*3
    elseif tag==50 then print(slots[1]) break end
end''',
    'branch': '''local n=...
if n==37 then print("hit")
elseif n==true then print("yes")
else print("other") end''',
    'constant': '''local function inspect(n)
    if n == 1 then print("visible") else print("static only") end
end
inspect(1)''',

    "scan":"""local t={1,2,3,4,5}
for i=1,#t do if t[i]>2 then print(t[i]) end end""",
}
LIFT=r"""
const fs=require('node:fs'),vm=require('node:vm');
const source=['trace_ir','vm_flow'].map(n=>fs.readFileSync('ui/'+n+'.js','utf8')).join('\n');
const api=vm.runInNewContext(source+'\n;({vmOutputFlow,vmFragments,renderVMFlow,projectVM,staticPaths,exploredTrace,decompileTrace})');
const rows=JSON.parse(fs.readFileSync(0,'utf8'));
const flow=api.renderVMFlow(rows),fragments=api.vmFragments(flow,rows);
const text=v=>v?.blocks.map(x=>x.text).join('\n')||'';
process.stdout.write(JSON.stringify({outputFlow:text(api.vmOutputFlow(rows)),fragments:text(fragments),items:fragments?.items||[],flow:text(flow),code:text(api.projectVM(flow,rows)),
    primary:text(api.decompileTrace(rows)),merged:text(api.exploredTrace(rows)),static:text(api.staticPaths(rows))}));
"""

class VMTests(unittest.TestCase):
    def trace(self,source,explore=False):
        result=luau_backend.collect_isolated(source.encode(),'isolated-luau',explore=explore)
        self.assertEqual(result['exit'],0)
        rows=result['events']
        self.assertEqual(rows[-1]['event'],'return')
        return rows

    def test_isolated_guest_clock_and_profile(self):
        code=b'local t=os.clock() local g=getgenv() task.wait(1) return g==getgenv(),os.clock()-t'
        out=luau_backend.collect_isolated(code,'isolated-luau',profile={'executor':'executor'},replay_tick_us=1000)
        first=out['events'][0]
        self.assertEqual(first['profile']['executor'],'executor')
        self.assertEqual(first['replay_tick_us'],1000)
        self.assertGreater(first['replay_epoch_ms'],0)
        self.assertEqual(out['events'][-1]['code'],'return true, 1.001')
        for invalid in (0,True,-1,1000001):
            with self.assertRaises(ValueError):
                luau_backend.collect_isolated(code,'isolated-luau',replay_tick_us=invalid)

    def lift(self,name):
        rows=self.trace(FIXTURES[name],name in ('branch','jump','constant'))
        return rows,self.render(rows)

    def render(self,rows):
        result=subprocess.run(['node','-e',LIFT],input=json.dumps(rows).encode(),cwd=ROOT,
                              capture_output=True,check=True,timeout=10)
        return json.loads(result.stdout)

    def test_segments(self):
        rows,view=self.lift('buffer')
        self.assertTrue(view['code'])
        tape=rows[-1]['vm_ir']
        tape['start']=12345
        self.assertFalse(self.render(rows)['code'])
        rows[-1]['vm_evidence']={'tape':dict(tape,start=76543)}
        view=self.render(rows)
        self.assertIn('capture 12345',view['flow'])
        self.assertIn('capture 76543',view['flow'])
        self.assertIn('Separate worker',view['flow'])
        self.assertNotIn('print(',view['flow'])
        self.assertFalse(view['code'])

    def test_native_fragments(self):
        # Keep the source slots outside the traced dispatcher.
        source=FIXTURES['buffer'].replace('local a,b={},{}','local a,b,src={},{},{3,7}')
        source=source.replace('a[1]=3','a[1]=src[1]+src[2]')
        rows=self.trace(source)
        self.assertEqual(self.output(rows),['print(48)'])
        rows[-1]['vm_ir']['partial']=True
        view=self.render(rows)
        self.assertFalse(view['code'])
        self.assertTrue(view['items'])
        self.assertIn('local function compute_',view['fragments'])
        # Round trip the helper(s) from this fixed fixture only.
        for item in view['items']:
            sample=item['sample']
            call=item['name']+'('+','.join(map(str,sample['values']))+')'
            result=self.trace(view['fragments']+'\nprint('+call+')')
            expected=', '.join(map(str,sample['results']))
            self.assertEqual(self.output(result),['print('+expected+')'])
        self.assertTrue(any(item['operations']>=2 for item in view['items']))

    def test_scalar_slices(self):
        def trace(stale=False,barrier=False):
            ops=[]
            def op(kind,v,table=0,key=0,x=0,y=0,z=0,j=2):
                ops.append([1,9,1,0,kind,table,key,v,x,y,z,j])
                return len(ops)
            for i in range(1,5):
                idx=op('+',[i-1,1])
                code=op('fetch',i,1,i,y=idx)
                op('eq',[i,1],x=code,j=int(i==1))
                ops[-1][1]=15+i
                if i==1:
                    src=op('field',4,2,1)
                    a=op('+',[4,3],x=src)
                    w=op('store',7,3,1,x=a)
                    if barrier:op('call',[])
                if i==2:
                    b=op('field',7,3,1,z=0 if stale else w)
                    m=op('*',[7,2],x=b)
                    op('store',14,4,1,x=m)
                if i==3:
                    # Irrelevant input in another bank, same slot number.
                    v=op('field',4,5,1)
                    op('store',12,6,1,x=op('*',[4,3],x=v))
            return [{'event':'start'},{'event':'limit','vm_ir':{'version':1,'partial':True,'nodes':ops}}]

        rows=trace()
        view=self.render(rows)
        self.assertEqual(len(view['items']),2)
        first=view['items'][0]
        self.assertEqual(first['sample']['values'],[4])
        self.assertEqual(first['sample']['results'],[7,14])
        self.assertEqual(first['sample']['outputs'],['t3[1]','t4[1]'])
        self.assertEqual(first['operations'],2)
        for variant in [trace(stale=True),trace(barrier=True)]:
            self.assertFalse(any(i['operations']>1 for i in self.render(variant)['items']))
        # A forged operand or an opaque value cannot contribute to the helper.
        store=next(n for n in rows[-1]['vm_ir']['nodes'] if n[4]=='store')
        store[7]=8
        self.assertNotIn(' + 3',self.render(rows)['fragments'])

    def test_branch_fragment(self):
        rows=self.trace(FIXTURES['loop'])
        view=self.render(rows)
        for item in view['items']:
            if item['condition']:
                self.assertIn('condition',item['sample']['outputs'])
                self.assertIsInstance(item['sample']['results'][-1],bool)
        self.assertTrue(any(i['condition'] for i in view['items']))



    def test_observed_successors(self):
        def select_rows(outcomes):
            ops=[]
            for pos,pc in enumerate([1,2,3,1,2,4,1,2,3]):
                ops.append([1,10,1,0,'+',0,0,[pc-1,1],0,0,0,2])
                ops.append([1,11,1,0,'fetch',1,pc,pc*10,0,len(ops),0,2])
                ops.append([1,12+pc,1,0,'eq',0,0,[pc*10,10],len(ops),0,0,int(pc==1)])
                if pc==2:
                    flag=outcomes[pos//3]
                    ops.append([1,20,1,0,'ne',0,0,[flag,False],0,0,0,int(flag)])
            return [{'event':'start'},{'event':'limit','vm_ir':{'version':1,'partial':True,'nodes':ops}}]
        view=self.render(select_rows([True,False,True]))
        self.assertFalse(view['code'])
        self.assertEqual(view['items'][0]['count'],3)
        self.assertIn('if left ~= right then',view['fragments'])
        self.assertIn('return 3',view['fragments'])
        self.assertIn('return 4',view['fragments'])
        code=view['fragments']+'\nprint(nextPc_1(true, false), nextPc_1(false, false))'
        self.assertEqual(self.output(self.trace(code)),['print(3, 4)'])
        ambiguous=self.render(select_rows([True,False,False]))
        self.assertNotIn('nextPc_',ambiguous['fragments'])
        split=select_rows([True,True,True])
        split[-1]['vm_ir']['windows']=[select_rows([False,False,False])[-1]['vm_ir']]
        self.assertNotIn('nextPc_',self.render(split)['fragments'])



    def test_output_slice(self):
        rows=self.trace(FIXTURES['buffer'])
        text=self.render(rows)['outputFlow']
        self.assertIn('print(((3 + 2) * 4))',text)
        self.assertIn('#1 = 20',text)
        self.assertNotIn('buffer1',text)
        # The same rendered number cannot supply a missing definition.
        tape=rows[-1]['vm_ir']
        output=next(r for r in rows if r['event']=='output')
        effect=next(e for e in tape['effects'] if e[0]==output['seq'])
        effect[2][2]+=1
        self.assertFalse(self.render(rows)['outputFlow'])
        effect[2][2]-=1
        original=effect[0]
        effect[0]=1
        self.assertFalse(self.render(rows)['outputFlow'])
        effect[0]=original
        rows[-1]['vm_evidence']={'tape':rows[-1].pop('vm_ir')}
        self.assertFalse(self.render(rows)['outputFlow'])

    def test_numeric_arguments(self):
        rows=self.trace('''local t={3,7}
local x=t[1]+t[2]
local unused=t[2]*101
warn("ok",x,t[2]-t[1])
local v=Vector3.new(x,t[1]*5,t[2])
print(v)''')
        text=self.render(rows)['outputFlow']
        self.assertIn('warn("ok", (3 + 7), (7 - 3))',text)
        self.assertIn('Vector3.new((3 + 7), (3 * 5), 7)',text)
        self.assertNotIn('101',text)
        self.assertIn('print(vec)',text)

    def test_reused_cells_and_effect_barriers(self):
        rows=self.trace('''local a={3,2}
local t={}
t[1]=a[1]*5
t[1]=a[1]+a[2]
print(t[1])
print(5)''')
        text=self.render(rows)['outputFlow']
        self.assertEqual(text.count('print('),1)
        self.assertIn('print((3 + 2))',text)
        self.assertNotIn('* 5',text)
        # Even a prior store of the same value cannot replace the latest.
        nodes=rows[-1]['vm_ir']['nodes']
        stores=[i for i,n in enumerate(nodes,1) if n[4]=='store']
        nodes[stores[-2]-1][7]=5
        read=next(n for n in nodes if n[4] in ('field','fetch') and n[10]==stores[-1])
        read[10]=stores[-2]
        self.assertFalse(self.render(rows)['outputFlow'])


    def test_typed_buffer_outputs(self):
        rows=self.trace('''local data=buffer.create(12)
local t={4,5}
buffer.writeu16(data,0,t[1]*t[2])
print(buffer.readu16(data,0))
buffer.writeu8(data,1,0)
print(buffer.readu16(data,0))
buffer.writef32(data,4,0.1)
print(buffer.readf32(data,4))''')
        tape=rows[-1]['vm_ir']
        self.assertTrue(tape['effects'])
        self.assertTrue(tape['formats'])
        loads=[op for op in tape['nodes'] if op[4]=='buffer']
        self.assertGreater(loads[0][10],0)
        self.assertEqual(loads[1][10],0)
        text=self.render(rows)['outputFlow']
        self.assertIn('print((4 * 5))',text)
        self.assertEqual(text.count('4 * 5'),1)
        self.assertIn('print(20)',text)
        self.assertIn('0.10000000149011612',text)

    def test_reader_snapshots(self):
        rows=self.trace('''local data=buffer.create(8) local src={5,6,7}
for i=1,3 do
    buffer.writef32(data,0,i)
    buffer.writef32(data,4,src[i])
    print(buffer.readf32(data,0),buffer.readf32(data,4))
end''')
        text=self.render(rows)['outputFlow']
        self.assertEqual(text.count('local function readArgs'),1)
        self.assertIn('return buffer.readf32(data, 0), buffer.readf32(data, 4)',text)
        self.assertEqual(text.count('print(readArgs1('),3)
        self.assertIn('#1 = 3, #2 = 7',text)
        for entry in rows[-1]['vm_ir']['formats']:
            entry[1]='bad()'
        text=self.render(rows)['outputFlow']
        self.assertNotIn('bad()',text)
        self.assertNotIn('readArgs',text)

    def test_output_burst(self):
        rows=self.trace('''local t={1,2,3}
local sum=0
for i=1,20000 do sum+=t[1+i%3] end
print("start")
print(t[1]+t[3])''')
        self.assertTrue(rows[-1]['vm_ir']['activity_windows'])
        self.assertIn('print((1 + 3))',self.render(rows)['outputFlow'])


    def test_open_call_arguments(self):
        rows=self.trace('''local t={4,5}
local function nothing() return end
local function one() return nil end
print(t[1]+t[2],nothing())
print(t[1]+t[2],one())
print(nothing())
print(one())''')
        self.assertEqual(self.output(rows),['print(9)','print(9, nil)','print()','print(nil)'])
        text=self.render(rows)['outputFlow']
        self.assertIn('print((4 + 5))',text)
        self.assertIn('print((4 + 5), nil)',text)
        self.assertEqual(text.count('print('),2)




    def test_text_slices(self):
        source=r'''local t={"HELLO","xy",64}
local a=string.lower(t[1])
local b=string.sub(a,1,3)
local q="hi, "..b..string.char(t[3]+1)..",!"
local box={}
box[1]=q
print(box[1])
warn(string.reverse(t[2]), string.rep(b,2), string.format("%s:%d",a,t[3]))
print(string.char(0,1,65,255))
print(string.upper(t[2]),string.sub(a,-2))
print(string.sub("한글", 1, 3).."!")
print(string.reverse(""))
'''
        rows=self.trace(source)
        text=self.render(rows)['outputFlow']
        self.assertIn('string.sub(string.lower("HELLO"), 1, 3)',text)
        self.assertIn('string.char((64 + 1))',text)
        self.assertIn('string.format("%s:%d", string.lower("HELLO"), 64)',text)
        self.assertIn('string.char(0, 1, 65, 255)',text)
        self.assertIn('string.sub("한글", 1, 3)',text)
        self.assertEqual(self.output(self.trace(text)),self.output(rows))

    def test_text_rejects_uncertain_links(self):
        rows=self.trace('local t={"abc"} print(string.reverse(t[1]))')
        ops=rows[-1]['vm_ir']['text_ops']
        self.assertIn('string.reverse',self.render(rows)['outputFlow'])
        ops[0][2][0][1]='"bad"'
        self.assertFalse(self.render(rows)['outputFlow'])
        ops[0][2][0][1]='"abc"'
        ops[0][1]='string.reverse()'
        self.assertFalse(self.render(rows)['outputFlow'])
        ops[0][1]='string.reverse'
        ops[0][2][0][0]=ops[0][0]
        self.assertFalse(self.render(rows)['outputFlow'])
        rows=self.trace('local t={"a"} print(string.format("%02d", #t))')
        self.assertNotIn('string.format',self.render(rows)['outputFlow'])

    def test_proxy_state_and_assignment(self):
        source='''local root=Instance.new("Folder")
local a=Instance.new("Folder",root)
local b=Instance.new("Folder",root)
local t={"ok"}
a.Name="left-"..string.upper(t[1])
b.Name="right"
print(a)'''
        rows=self.trace(source)
        view=self.render(rows)['outputFlow']
        self.assertIn('Instance.new("Folder", folder)',view)
        self.assertIn('Name = ("left-" .. string.upper("ok"))',view)
        out=next(r for r in rows if r['event']=='output')
        write=next(r for r in rows if r['event']=='write')
        self.assertIn(write['seq'],out['inputs'])
        self.assertTrue(set(out['inputs']).isdisjoint({r['seq'] for r in rows if 'right' in r['code']}))
        self.assertEqual(self.output(self.trace(view)),self.output(rows))

    def test_input_graph(self):
        rows=[{'event':'start','seq':1,'code':'-- start'},
              {'event':'call','seq':2,'code':'local a = create()'},
              {'event':'call','seq':3,'code':'unrelated()'},
              {'event':'write','seq':4,'code':'a.x = 7','inputs':[2]},
              {'event':'output','seq':5,'code':'print(a)','inputs':[4]},
              {'event':'return','seq':6,'code':'return'}]
        text=self.render(rows)['outputFlow']
        self.assertIn('local a = create()\na.x = 7\nprint(a)',text)
        self.assertNotIn('unrelated',text)
        rows[2]['seq']=2
        text=self.render(rows)['outputFlow']
        self.assertNotIn('create()',text)
        self.assertIn('Incomplete input history',text)
        rows[3]['inputs']=[5]
        rows[4]['inputs']=[5]
        self.assertFalse(self.render(rows)['outputFlow'])

    def test_text_coercion(self):
        rows=self.trace(r'''local f=Instance.new("Folder")
local t={"before","after"}
f.Name=t[1].."\000"..t[2]
print(f)''')
        text=self.render(rows)['outputFlow']
        self.assertIn('.Name = "before"',text)
        self.assertNotIn('after',text)


    def test_table_construction(self):
        rows=self.trace('''local t={alpha=7,beta="hi"}
print(t)
t.alpha=8
print(t)''')
        text=self.render(rows)['outputFlow']
        self.assertIn('{ alpha = 7, beta = "hi" }',text)
        self.assertIn('.alpha = 8',text)
        self.assertEqual(self.output(self.trace(text)),self.output(rows))



    def test_period(self):
        # Three identical reads per lap, but the writes differ.
        ops=[]
        for i in range(12):
            addr=i%3+1
            ops.append([1,10,1,0,'+',0,0,[addr-1,1],0,0,0,2])
            ops.append([1,11,1,0,'fetch',1,addr,addr*10,0,len(ops),0,2])
            ops.append([1,12+addr,1,0,'eq',0,0,[addr*10,10],len(ops),0,0,int(addr==1)])
            ops.append([1,20,1,0,'store',2,1,i,0,0,0,2])
        tape={'version':1,'partial':True,'nodes':ops}
        rows=[{'event':'start'},{'event':'limit','vm_ir':tape}]
        text=self.render(rows)['flow']
        self.assertIn('period 3 × 4',text)
        self.assertIn('1/1 · t2[1]',text)
        ops[-3][7]=80
        self.assertNotIn('period',self.render(rows)['flow'])


    def output(self,rows):
        return [r['code'] for r in rows if r['event']=='output']

    def test_programs(self):
        for name,part in [('indexed','local function sub_5()'),('handlers',' * 2'),
                          ('loop','until not ('),('jump','if not (n == 37) then')]:
            with self.subTest(name=name):
                original,view=self.lift(name)
                self.assertIn(part,view['code'])
                self.assertEqual(self.output(self.trace(view['code'])),self.output(original))
                if name=='handlers':
                    self.assertEqual(view['flow'].count('print('),2)
                    self.assertIn('handler',view['flow'])
                if name=='indexed':
                    self.assertIn('possible return → pc 4',view['flow'])
                if name=='jump':
                    self.assertIn('pc 2 → {3, 4}',view['flow'])
                    def called(code):
                        return self.trace('local function run(...)\n'+code+'\nend\nrun(37)')
                    self.assertEqual(self.output(called(view['code'])),self.output(called(FIXTURES[name])))

    def test_bit_operand(self):
        source=FIXTURES['buffer'].replace('b[1]=a[1]+2','b[1]=bit32.bxor(a[1],2)')
        rows=self.trace(source)
        code=self.render(rows)['code']
        self.assertIn('bit32.bxor(t',code)
        self.assertEqual(self.output(self.trace(code)),['print(4)'])
        # A stale producer must never make it into the executable projection.
        node=next(n for n in rows[-1]['vm_ir']['nodes'] if n[4]=='bit32.bxor')
        node[7][0]+=1
        self.assertFalse(self.render(rows)['code'])

    def test_storage(self):
        for name,expected in [('buffer','print(20)'),('transformed','print(21)'),('helper','print(28)')]:
            with self.subTest(program=name):
                rows,view=self.lift(name)
                self.assertIn('linked storage',view['flow'])
                self.assertEqual(self.output(rows),[expected])
                self.assertIn('print(t',view['code'])
                self.assertEqual(self.output(self.trace(view['code'])),[expected])
                if name=='helper':
                    self.assertIn('via helper function',view['flow'])
                elif name=='buffer':
                    self.assertEqual(rows[-1]['vm_ir']['buffer_reads'],5)
                    self.assertIn('buffer1[4]',view['flow'])
                    self.assertIn('* 4) - 4)',view['flow'])
                else:
                    self.assertIn('bit32.bxor(1, 7) → 6',view['flow'])
                    self.assertNotIn('bit32.bxor(1, bit32.',view['flow'])

    def test_windows(self):
        # A late stream must not borrow IDs from initialization.
        rows=self.trace('local t={2,3,4} local x=0 for i=1,100000 do x+=t[(i%3)+1] end')
        tape=rows[-1]['vm_ir']
        self.assertTrue(tape['partial'])
        windows=[tape,*tape['windows']]
        self.assertGreater(len(windows),1)
        self.assertLessEqual(len(windows),5)
        end=0
        for w in windows:
            self.assertGreater(w['start'],end)
            end=w['last']
            for i,op in enumerate(w['nodes']):
                self.assertTrue(all(0<=v<=i for v in op[8:11]))

    def test_provenance(self):
        rows,view=self.lift('branch')
        self.assertNotIn('"hit"',view['primary'])
        self.assertIn('"hit"',view['merged'])
        self.assertIn('"yes"',view['merged'])
        self.assertEqual(self.output(rows),['print("other")'])
        rows,view=self.lift('constant')
        self.assertIn('"static only"',view['static'])
        self.assertNotIn('"static only"',view['primary'])
        self.assertFalse(view['merged'])
        self.assertEqual(self.output(rows),['print("visible")'])

    def test_not_a_vm(self):
        self.assertFalse(self.lift('scan')[1]['flow'])

if __name__=='__main__':
    unittest.main()
