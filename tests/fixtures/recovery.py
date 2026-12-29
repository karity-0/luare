"""Authored programs only. x=5 is used for discovery. All other inputs are replay only."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    name: str
    features: str
    program: str
    group: str = 'development'
    inputs: tuple = (5, 0, 13, -2)

    @property
    def source(self):
        return "local x = ...\n" + self.program + "\n"


def corpus():
    return [
        Case('affine','expression identity dependency','local b=x*3\nlocal c=b+2\nprint(c)\nreturn c'),
        Case('precedence','expression dependency','return -(x^2), (x+3)*(x-2), (x-1)-(x+1), 2^(x%3), x/2, x//3'),
        Case('logic','expression dependency','local t={x,x+1}\nreturn not (x>2),#t,"tag"..x,x~=0,x<=4'),
        Case('equal','expression identity dependency','local a=x+2\nlocal b=2*x-3\nlocal c=a+b\nreturn c,a-b'),
        Case('versions','expression identity dependency','local y=x+1\nlocal a=y*3\ny=y+4\nreturn y,a,a+y'),
        Case('conditional','expression branch','if x>10 then\n return x*2\nelse\n return x+3\nend',inputs=(5,-5,0,1,9,10,11,100)),
        Case('chain','branch expression','if x<0 then return -x elseif x==0 then return 8 else return x*3 end'),
        Case('guard','branch expression','if x<0 then return 2 end\nreturn x+5'),
        Case('empty','branch effect','if x>1 then else print(x) end\nreturn x'),
        Case('boolean','expression branch','local b=x<3 and x+2 or x-1\nreturn b'),
        Case('test','branch expression','local y=1\nif x>2 then y=x*3 else y=x+2 end\nreturn y'),
        Case('call-choice','expression function branch effect','local function f(n) print(n) return n end\nlocal y=x>0 and f(x*2) or f(3)\nreturn y'),
        Case('calls','expression function effect','local n=0\nlocal function hit(k) n=n+1 print(n,k) return k end\nreturn hit(x)+hit(x+1)*hit(3),n'),
        Case('swap','identity dependency expression','local a,b=x,x+1\na,b=b,a\nreturn a,b,a-b'),
        Case('assign-call','function effect identity','local a,b=1,2\nlocal function f(k) print(k) return k end\na,b=f(x),f(a)\nreturn a,b'),
        Case('parallel-return','multiple function effect','local function g(k) print(k) return k,k+1 end\nlocal a,b,c=x,g(x)\nreturn a,b,c'),
        Case('varargs','function multiple','local function f(a,...) return a,select("#",...),... end\nreturn f(x,nil,x+1,nil)'),
        Case('split','function multiple','local function f(k) return k,nil,k*2 end\nlocal a,b,c=f(x)\nreturn c,b,a'),
        Case('closured','function identity dependency','local function make(a)\n return function(b) a=a+b return a end\nend\nlocal f,g=make(x),make(2)\nreturn f(3),g(1),f(4)'),
        Case('capture-shadow','function identity dependency','local a=x\nlocal f\ndo\n local a=x+10\n f=function() a=a+1 return a end\nend\nreturn f(),a,f()'),
        Case('global-shadow','identity effect','g=x\ndo local g=12 print(g) end\nprint(g)\nreturn g'),
        Case('method','table function effect','local t={v=x}\nfunction t:add(a) self.v=self.v+a return self.v end\nprint(t:add(2))\nreturn t.v'),
        Case('alias','table identity','local a={}\nlocal b=a\nb.x=x\nreturn a.x,b==a'),
        Case('distinct','table identity','local a={}\nlocal b={}\nb.x=x\nreturn a.x,b==a'),
        Case('mutate','table identity effect','local a={n={v=x}}\nlocal b=a.n\na.n={v=0}\nb.v=b.v+1\nprint(a.n.v,b.v)\nreturn a.n==b'),
        Case('keys','table dependency','local k="k"..x\nlocal t={[k]=x, [x]=2, sub={x+1,x+2}}\nreturn t[k],t[x],t.sub[1]'),
        Case('meta','table effect function expression','local mt={__add=function(a,b) print("add",b) return a.x+b end}\nlocal a=setmetatable({x=x},mt)\nreturn a+3'),
        Case('numeric','loop expression','local s=0\nfor i=1,x do s=s+i end\nreturn s'),
        Case('while-break','loop branch expression','local i,s=0,0\nwhile i<x do\n i=i+1\n if i==4 then break end\n s=s+i\nend\nreturn s'),
        Case('infinite-shape','loop branch expression','local n=x\nwhile true do\n if n<=0 then break end\n n=n-1\nend\nreturn n'),
        Case('generic','loop table expression','local s=0\nfor i,v in ipairs({x,2,3}) do s=s+i*v end\nreturn s'),
        Case('repeat','loop expression','local n=0\nrepeat n=n+1 until n>=x\nreturn n'),
        Case('nested-for','loop branch expression','local sum=0\nfor i=1,x do for j=1,3 do if i==j then break end sum=sum+i end end\nreturn sum'),
        Case('early','loop function branch','local function f(n)\n for i=1,n do if i>2 then return i end end\n return 0\nend\nreturn f(x)'),
        Case('recur','function branch expression','local function f(n) if n<=1 then return 1 end return n*f(n-1) end\nreturn f(x)'),
        Case('failure','function effect branch','local function fail(n) print(n) if n<1 then error("small",0) end return n end\nreturn pcall(fail,x)'),
        Case('constant','expression dependency','local a=2\nlocal b=a+3\nlocal spare=13\nlocal k=b\nreturn x*k'),
        Case('bits','expression dependency','return bit32.bxor(x,3),bit32.lshift(x,2),bit32.band(x,15)'),
        Case('native-bits','expression dependency lua53','return (x&7) | (x<<3), ~x, x ~ 4, x>>1'),
        Case('rotated','expression dependency identity','local m,n=x-2,x+4\nm,n=n*2,m*3\nreturn m,n'),
        Case('copy-only','expression identity dependency','local original=x\nlocal a=original\nlocal b=a\nlocal unused=2\nreturn b-1'),
        Case('fold-only','expression dependency','local n=3*4+2\nlocal k=n\nreturn x*k'),
        Case('opaque','partial','local t={}\nprint(x)\nerror("stopped",0)'),
        Case('other-bindings','expression identity dependency','local p,q=x,2*x\np,q=q+1,p-1\nreturn p-q,p,q','holdout'),
        Case('coalesce','expression function effect branch','local function k(a) print(a) return a+2 end\nreturn x~=0 and k(x) or k(4)','holdout'),
        Case('factory','function identity','local i=x\nlocal function add(v) i=i+v return i end\ndo local i=x*2 print(i) end\nreturn add(2),add(4),i','holdout'),
        Case('twist','table function identity','local t={p=x}\nlocal u=t\nfunction u:step(s) self.p=self.p-s end\nu:step(3)\nreturn t.p','holdout'),
        Case('tails','multiple function effect','local function unpacker(n) print(n) return n,nil,n^2 end\nlocal s,t,u,v=8,unpacker(x)\nreturn s,v,u,t','holdout'),
        Case('alternate','loop branch expression','local s=x\nwhile true do if s>7 then break end s=s+2 end\nreturn s','holdout'),
        Case('pieces','loop branch','local n=0\nfor j=2,x,2 do if j>6 then break end n=n+j end\nreturn n','holdout'),
        Case('hidden','function branch expression','local function f(n) if n<=1 then return n*4 else return n-2 end end\nreturn f(x)','holdout'),
        Case('packet','expression dependency identity','local a,b=x+4,x*3\na,b=b-5,a+6\nreturn a-b,b,a','validation'),
        Case('pass-through','multiple function','local function f(n) return n,n-1,nil end\nlocal a,b,c,d=x+3,f(x)\nreturn b,d,a,c','validation'),
        Case('sum-of-products','expression loop','local n=1\nfor j=2,x do n=n*j end\nreturn n','validation'),
        Case('shadow-chain','function identity','local n=x\nlocal get\ndo local n=x*3\n get=function() return n end end\nreturn n,get()','validation'),
        Case('lookup','table identity effect','local a={}\nlocal b=a\nb[x]=x*2\nprint(a[x])\nreturn a[x]','validation'),
    ]


def machines():
    # Equivalent register machines with data-independent renaming and layout.
    result=[]
    for i in range(7):
        stream = '{13,21,35,49,63}' if i!=4 else '{[1]=13,[2]=21,[3]=35,[4]=49,[5]=63}'
        source = 'local stream='+stream+'\nlocal r={}\nlocal p=1\n'
        source += """while true do
 local op=stream[p]
 p=p+1
 if op==13 then r[1]=x
 elseif op==21 then r[2]=r[1]+2
 elseif op==35 then r[3]=r[2]*4
 elseif op==49 then print(r[3])
 elseif op==63 then break end
end
return r[3]"""
        if i==1:source=source.replace('stream','tape').replace('r[','slots[').replace('local r=','local slots=')
        if i==2:source=source.replace('\n','  ')
        if i==3:source=source.replace('local r={}\nlocal p=1','local p=1\nlocal r={}')
        if i==5:source=source.replace('while true','local function read(k) return stream[k] end\nwhile true').replace('stream[p]','read(p)').replace('r[1]+2','2+r[1]')
        if i==6:source=source.replace('p=p+1','p+=1').replace('r[2]*4','4*r[2]')
        result.append(Case('machine-'+str(i),'vm loop expression'+(' luau' if i==6 else ''),source,'holdout' if i>3 else 'development'))
    return result


def negatives():
    cases={
      'array':'local s=0 for _,v in ipairs({1,2,3,4}) do s=s+v end return s',
      'search':'local t={4,9,12,1} for i=1,#t do if t[i]==x then return i end end return 0',
      'sort':'local t={2,x,3,8,4} table.sort(t) return t[1]',
      'numeric-sum':'local n=0 for i=1,20 do n=n+x*i end return n',
      'state':'local state=1 for i=1,10 do if state==1 then state=2 elseif state==2 then state=3 else state=1 end end return state',
      'events':'local queue={1,2,3,2,1} local log={} local i=1 while i<=#queue do local k=queue[i] i=i+1 if k==1 then log[1]=x elseif k==2 then log[2]=x elseif k==3 then log[3]=x end end return log[2]',
      'callbacks':'local function tick(n) return n+1 end for i=1,9 do x=tick(x) end return x',
      'text':'local s="abcabc" local t={} for i=1,#s do t[i]=string.sub(s,i,i) end return table.concat(t)',
      'parser':'local chars={48,49,44,48,50} local n=0 for _,c in ipairs(chars) do if c>=48 and c<=57 then n=n*10+c-48 elseif c==44 then print(n) n=0 end end return n'
    }
    return [Case(k,'negative',v,'negative') for k,v in cases.items()]
