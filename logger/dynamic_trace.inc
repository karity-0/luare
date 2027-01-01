// Per-run observations. No allocation, stack changes or guest callbacks
// in visit(), including on the direct effects-only VM dispatch path.
struct DynamicTrace {
    struct Value {
        char kind=0;
        unsigned length=0;
        union { double number; char bytes[40]; };
        Value():number(0){}
        bool operator==(const Value& v) const {
            if(kind!=v.kind || length!=v.length)return false;
            if(kind=='s')return !memcmp(bytes,v.bytes,length);
            return !memcmp(&number,&v.number,sizeof(double));
        }
        string text() const {
            switch(kind){
            case 'n':return "nil";
            case 'b':return length?"true":"false";
            case 'd':{
                if(!std::isfinite(number))return "<nonfinite>";
                char buf[48];auto end=std::to_chars(buf,buf+sizeof buf,number);
                return string(buf,end.ptr);
            }
            case 's':return quote(string_view(bytes,length),false);
            case 'l':return "<string:"+std::to_string(length)+">";
            case 't':return length?"table#"+std::to_string(length):"<table>";
            case 'f':return "fn"+std::to_string(length);
            case 'c':return "<native>";
            default:return "<unknown>";
            }
        }
    };
    // Forget the old association when Luau recycles a block. This does
    // not root guest objects, expose pointers, or assume non-moving stacks.
    struct Identity {const void* address=nullptr; unsigned id=0;};
    std::array<Identity,32768> identities{};
    unsigned serial=0;
    size_t idDrops=0;
    size_t bucket(const void* p) const {
        return ((reinterpret_cast<uintptr_t>(p)>>4)*2654435761u>>20)&4095;
    }
    void allocated(const void* p) noexcept {
        auto first=bucket(p)*8;
        for(size_t i=first;i<first+8;i++)if(identities[i].address==p)identities[i]={};
    }
    unsigned identity(const void* p) noexcept {
        auto first=bucket(p)*8;
        Identity* empty=nullptr;
        for(size_t i=first;i<first+8;i++){
            auto& x=identities[i];
            if(x.address==p)return x.id;
            if(!x.address)empty=&x;
        }
        if(!empty || serial==UINT32_MAX){++idDrops;return 0;}
        *empty={p,++serial};
        return serial;
    }
    Value capture(const TValue* v) noexcept {
        Value x;
        if(ttisnil(v))x.kind='n';
        else if(ttisboolean(v)){x.kind='b';x.length=bvalue(v);}
        else if(ttisnumber(v)){x.kind='d';x.number=nvalue(v);}
        else if(ttisstring(v)){
            x.length=tsvalue(v)->len;
            x.kind=x.length<=sizeof(x.bytes)?'s':'l';
            if(x.kind=='s')memcpy(x.bytes,svalue(v),x.length);
        }else if(ttistable(v)){x.kind='t';x.length=identity(hvalue(v));}
        else if(ttisfunction(v)){
            auto f=clvalue(v);
            if(f->isC)x.kind='c';
            else{x.kind='f';x.length=f->l.p->bytecodeid;}
        }
        return x;
    }
    static constexpr int width=6;
    struct Tuple {
        int count=0;
        std::array<Value,width> values;
        bool operator==(const Tuple& other) const {
            return count==other.count && count<=width && values==other.values;
        }
    };
    Tuple tuple(const TValue* first,int count) noexcept {
        Tuple out;
        out.count=count;
        for(int i=0;i<count && i<width;i++)out.values[i]=capture(first+i);
        return out;
    }
    struct Call {
        size_t thread=0,start=0,finish=0,last=0,hits=0;
        int from=0,pc=0,to=0,ret=0;
        Tuple args,results;
    };
    struct Pending {
        size_t thread=0,epoch=0,start=0;
        int depth=0,from=0,pc=0,to=0,next=0;
        Tuple args;
    };
    std::array<Pending,512> stack{};
    std::array<Call,1024> calls{};
    std::array<unsigned,2048> recent{};
    size_t started=0,completed=0,merged=0,groups=0;
    size_t previous=0,epoch=0,visited=0;
    void record(const Pending& frame,int ret,Tuple values,size_t tick) noexcept {
        ++completed;
        auto& index=recent[(unsigned(frame.from)*31u+unsigned(frame.pc))%recent.size()];
        if(index){
            auto& old=calls[index-1];
            if(old.from==frame.from && old.pc==frame.pc && old.to==frame.to && old.ret==ret &&
               old.thread==frame.thread && old.args==frame.args && old.results==values){
                ++old.hits;old.last=tick;++merged;return;
            }
        }
        // Protect first visits and rotate the remaining slots for late calls.
        size_t pos=groups<512?groups:512+(groups%512);
        ++groups;index=unsigned(pos+1);
        calls[pos]={frame.thread,frame.start,tick,tick,1,frame.from,frame.pc,frame.to,ret,frame.args,values};
    }
    void invoke(const CallInfo* ci,int top,size_t thread,int depth,int pc,Instruction word,size_t tick) noexcept {
        int a=LUAU_INSN_A(word),b=LUAU_INSN_B(word);
        if(a>=top || !isLfunction(ci->base+a))return;
        int count=b?b-1:top-a-1;
        if(count>top-a-1)return;
        ++started;
        auto& frame=stack[(thread*137+depth)%stack.size()];
        frame={thread,epoch,tick,depth,ci->p->bytecodeid,pc,clvalue(ci->base+a)->l.p->bytecodeid,
            pc+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(word))),tuple(ci->base+a+1,count)};
    }
    void finish(const lua_State* L,int top,size_t thread,int depth,int pc,Instruction word,size_t tick) noexcept {
        auto ci=L->ci;
        if(depth<2 || !isLua(ci-1))return;
        auto& f=stack[(thread*137+depth-1)%stack.size()];
        if(!f.start || f.epoch!=epoch || f.thread!=thread || f.depth!=depth-1 ||
           f.to!=ci->p->bytecodeid || (ci-1)->p->bytecodeid!=f.from ||
           (ci-1)->savedpc!=(ci-1)->p->code+f.next)return;
        int a=LUAU_INSN_A(word),b=LUAU_INSN_B(word),count=b?b-1:top-a;
        if(count>=0 && (count==0 || count<=top-a))
            record(f,pc,count?tuple(ci->base+a,count):Tuple{},tick);
        f.start=0;
    }
    struct Access {
        size_t tick=0,thread=0;
        int proto=0,pc=0;
        char kind=0; // R/W: plain table, U/S: shared upvalue
        unsigned object=0;
        Value key,before,after;
    };
    struct Buffer {
        std::array<Access,1024> items{};
        size_t count=0;
        void append(const Access& x) noexcept {
            items[count<512?count:512+count%512]=x;
            ++count;
        }
    } reads,writes;
    std::array<Access,width> pending{};
    int pendingCount=0,nextPC=0,nextDepth=0,dest=-1;
    size_t skippedList=0,unconfirmed=0;
    void commit(const CallInfo* ci,int top,size_t thread,int depth,int pc,size_t tick) noexcept {
        // A failed store or a metamethod transfer is not a committed write.
        const auto& first=pending[0];
        if(first.tick+1==tick && first.thread==thread && depth==nextDepth &&
           ci->p->bytecodeid==first.proto && nextPC==pc && dest<top){
            if(dest>=0){
                pending[0].after=capture(ci->base+dest);
                reads.append(pending[0]);
            }else for(int j=0;j<pendingCount;++j)writes.append(pending[j]);
        }else unconfirmed+=pendingCount;
        pendingCount=0;
    }
    void access(const CallInfo* ci,int top,size_t thread,int depth,int pc,Instruction word,size_t tick) noexcept {
        const auto op=LuauOpcode(LUAU_INSN_OP(word));
        const int a=LUAU_INSN_A(word),b=LUAU_INSN_B(word),c=LUAU_INSN_C(word);
        auto proto=ci->p;
        auto base=ci->base;
        if(a>=top)return;
        nextPC=pc+Luau::getOpLength(op);
        nextDepth=depth;
        dest=-1;
        if(op==LOP_GETUPVAL || op==LOP_SETUPVAL){
            const auto cl=clvalue(ci->func);
            if(b>=cl->nupvalues || !ttisupval(cl->l.uprefs+b))return;
            auto uv=upvalue(cl->l.uprefs+b);
            unsigned id=identity(uv);
            if(!id)return;
            auto& x=pending[0];
            x={tick,thread,proto->bytecodeid,pc,op==LOP_GETUPVAL?'U':'S',id,{},{},{}};
            x.key.kind='d';x.key.number=b;
            if(op==LOP_GETUPVAL)dest=a;
            else{x.before=capture(uv->v);x.after=capture(base+a);}
            pendingCount=1;
            return;
        }
        const bool list=op==LOP_SETLIST;
        const bool read=op==LOP_GETTABLE || op==LOP_GETTABLEKS || op==LOP_GETTABLEN;
        const int receiver=list?a:b;
        if(receiver>=top || !ttistable(base+receiver))return;
        LuaTable* t=hvalue(base+receiver);
        if(t->metatable || (!read && t->readonly))return;
        unsigned id=identity(t);
        if(!id)return;
        const int count=list?(c?c-1:top-b):1;
        if(list && (count<=0 || count>top-b))return;
        if(count>width)skippedList+=count-width;
        for(int j=0;j<count && j<width;++j){
            auto& x=pending[j];
            x={tick,thread,proto->bytecodeid,pc,read?'R':'W',id,{},{},{}};
            const TValue* old=nullptr;
            if(list || op==LOP_GETTABLEN || op==LOP_SETTABLEN){
                int key=list?int(proto->code[pc+1])+j:c+1;
                x.key.kind='d';x.key.number=key;
                if(!read)old=luaH_getnum(t,key);
            }else{
                const TValue* key;
                if(op==LOP_GETTABLE || op==LOP_SETTABLE){
                    if(c>=top)return;
                    key=base+c;
                }else{
                    unsigned index=proto->code[pc+1];
                    if(index>=unsigned(proto->sizek))return;
                    key=proto->k+index;
                }
                if(!ttisstring(key) && !ttisnumber(key) && !ttisboolean(key))return;
                x.key=capture(key);
                if(!read)old=luaH_get(t,key);
            }
            if(read)dest=a;
            else{x.before=capture(old);x.after=capture(base+(list?b+j:a));}
            ++pendingCount;
        }
    }
    // A continuous prefix followed by periodic windows keeps the fast
    // meter cheap. Never join a call across an unobserved interval.
    static bool due(size_t tick) noexcept {return tick<=65536 || (tick&65535)<512;}
    void visit(const lua_State* L,Instruction word,int pc,size_t tick) noexcept {
        if(!due(tick))return;
        ++visited;
        if(previous+1!=tick)++epoch;
        previous=tick;
        const auto ci=L->ci;
        const int top=int(L->top-ci->base),depth=int(ci-L->base_ci);
        const size_t thread=reinterpret_cast<uintptr_t>(L->userdata);
        if(pendingCount)commit(ci,top,thread,depth,pc,tick);
        switch(LUAU_INSN_OP(word)){
        case LOP_CALL:case LOP_CALLFB:invoke(ci,top,thread,depth,pc,word,tick);break;
        case LOP_RETURN:finish(L,top,thread,depth,pc,word,tick);break;
        case LOP_GETUPVAL:case LOP_SETUPVAL:case LOP_SETLIST:
        case LOP_GETTABLE:case LOP_GETTABLEKS:case LOP_GETTABLEN:
        case LOP_SETTABLE:case LOP_SETTABLEKS:case LOP_SETTABLEN:
            access(ci,top,thread,depth,pc,word,tick);break;
        default:break;
        }
    }
    static string render(const Tuple& t) {
        string out="[";
        for(int i=0;i<t.count && i<width;++i){
            if(i)out+=',';
            out+=quote(t.values[i].text(),true);
        }
        return out+"]";
    }
    string report(size_t steps,size_t used) const {
        constexpr size_t limit=15*1024*1024;
        if(used+4096>=limit)return {};
        const size_t budget=std::min<size_t>(512*1024,limit-used-4096);
        using std::to_string;
        bool clipped=false;
        // Split the byte allowance between early and recent entries too.
        auto emit=[&](const auto& rows,size_t count,size_t bytes,auto format){
            string out;
            if(count>rows.size())clipped=true;
            size_t n=std::min(count,rows.size());
            for(size_t i=0;i<n;i++){
                size_t j=i%2==0?i/2:n-1-i/2;
                size_t pos=j<512?j:512+(j+count-n)%512;
                string item=format(rows[pos]);
                if(out.size()+item.size()+1>bytes){clipped=true;break;}
                if(!out.empty())out+=',';
                out+=item;
            }
            return out;
        };
        string pairs=emit(calls,groups,budget/2,[](const Call& c){
            return "["+to_string(c.start)+","+to_string(c.finish)+","+to_string(c.thread)+","+
                to_string(c.from)+","+to_string(c.pc)+","+to_string(c.to)+","+to_string(c.ret)+","+
                to_string(c.args.count)+","+to_string(c.results.count)+","+render(c.args)+","+
                render(c.results)+","+to_string(c.hits)+","+to_string(c.last)+"]";
        });
        auto format=[](const Access& x){
            return "["+to_string(x.tick)+","+to_string(x.thread)+","+to_string(x.proto)+","+
                to_string(x.pc)+",\""+x.kind+"\","+to_string(x.object)+","+quote(x.key.text(),true)+","+
                quote(x.before.text(),true)+","+quote(x.after.text(),true)+"]";
        };
        string changes=emit(writes.items,writes.count,budget/4,format);
        string uses=emit(reads.items,reads.count,budget/4,format);
        if(!changes.empty()&&!uses.empty())changes+=',';
        return ",\"dynamic_trace\":{\"version\":1,\"visited\":"+to_string(visited)+
            ",\"sampled\":"+(visited<steps?"true":"false")+",\"started\":"+to_string(started)+
            ",\"completed\":"+to_string(completed)+",\"merged\":"+to_string(merged)+
            ",\"reads\":"+to_string(reads.count)+",\"writes\":"+to_string(writes.count)+
            ",\"unconfirmed\":"+to_string(unconfirmed+pendingCount)+",\"idDrops\":"+to_string(idDrops)+
            ",\"skippedList\":"+to_string(skippedList)+",\"clipped\":"+(clipped?"true":"false")+
            ",\"calls\":["+pairs+"],\"accesses\":["+changes+uses+"]}";
    }
};
