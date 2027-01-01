// One execution only. Keep bounded stretches of instructions and reopen
// capture around observable effects even on the compact interpreter.
const char* fastMathName(unsigned id);
struct DetailTrace {
    struct Op {
        size_t tick,thread;
        int before,depth,proto,pc,line;
        string kind,name,args,results;
        int dest=-1,want=0,next=-1,target=-1,edge=-1,source=0,output=0;
        bool inverted=false;
    };
    std::vector<Op> ops;
    std::optional<Op> fast;
    // A focused replay has its own instruction numbers. Never splice these
    // references into the ordinary sampled trace.
    size_t focus=0;
    std::unordered_map<uintptr_t,int> tables;
    std::map<size_t,string> slots;
    // Only attribute a fast call after witnessing its success edge.
    static const char* builtin(unsigned id){
        switch(id){
        case LBF_ASSERT:return "assert";
        case LBF_TYPE:return "type";
        case LBF_TYPEOF:return "typeof";
        case LBF_RAWSET:return "rawset";
        case LBF_RAWGET:return "rawget";
        case LBF_RAWEQUAL:return "rawequal";
        case LBF_TABLE_INSERT:return "table.insert";
        case LBF_TABLE_UNPACK:return "table.unpack";
        case LBF_RAWLEN:return "rawlen";
        case LBF_GETMETATABLE:return "getmetatable";
        case LBF_SETMETATABLE:return "setmetatable";
        case LBF_TONUMBER:return "tonumber";
        case LBF_TOSTRING:return "tostring";
        case LBF_VECTOR_MAGNITUDE:return "vector.magnitude";
        case LBF_VECTOR_NORMALIZE:return "vector.normalize";
        case LBF_VECTOR_CROSS:return "vector.cross";
        case LBF_VECTOR_DOT:return "vector.dot";
        case LBF_VECTOR_FLOOR:return "vector.floor";
        case LBF_VECTOR_CEIL:return "vector.ceil";
        case LBF_VECTOR_ABS:return "vector.abs";
        case LBF_VECTOR_SIGN:return "vector.sign";
        case LBF_VECTOR_CLAMP:return "vector.clamp";
        case LBF_VECTOR_MIN:return "vector.min";
        case LBF_VECTOR_MAX:return "vector.max";
        case LBF_VECTOR_LERP:return "vector.lerp";
        case LBF_TABLE_CREATE:return "table.create";
        case LBF_TABLE_CLEAR:return "table.clear";
        case LBF_BUFFER_READVECTORF32X2:return "buffer.readvectorf32x2";
        case LBF_BUFFER_READVECTORF32X3:return "buffer.readvectorf32x3";
        case LBF_BUFFER_READVECTORF32X4:return "buffer.readvectorf32x4";
        case LBF_BUFFER_WRITEVECTORF32X2:return "buffer.writevectorf32x2";
        case LBF_BUFFER_WRITEVECTORF32X3:return "buffer.writevectorf32x3";
        case LBF_BUFFER_WRITEVECTORF32X4:return "buffer.writevectorf32x4";
        default:return fastMathName(id);
        }
    }
    std::array<int,128> callers{};

    std::unordered_map<const void*,string> names;
    size_t until=4096,visited=0,bytes=0,last=0,owner=0;
    int level=-1,fn=-1,outputs=0,effects=0;
    // Space diagnostic windows across long preludes. Keep room for effects
    // within the same operation and byte caps, including compact execution.
    size_t nextWindow=8192;
    bool enabled=false,clipped=false;
    std::array<int,256> links{};
    static constexpr size_t cap=850000;
    void prepare(lua_State* L){
        enabled=true;
        auto add=[&](string name){
            if(lua_iscfunction(L,-1)){
                auto id=lua_topointer(L,-1);
                // Retain the closure for the lifetime of the run. Guest
                // replacements must never inherit its name through GC reuse.
                if(names.emplace(id,std::move(name)).second)lua_ref(L,-1);
            }
        };
        for(auto lib:{"table","math","string","bit32","buffer","utf8","coroutine","debug","os","task","vector"}){
            lua_getglobal(L,lib);
            if(lua_istable(L,-1)){
                lua_pushnil(L);
                while(lua_next(L,-2)){
                    if(lua_type(L,-2)==LUA_TSTRING){
                        size_t n=0; const char* key=lua_tolstring(L,-2,&n);
                        if(n && n<=48 && std::strspn(key,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")==n)
                            add(string(lib)+"."+string(key,n));
                    }
                    lua_pop(L,1);
                }
            }
            lua_pop(L,1);
        }
        for(auto name:{"print","warn","assert","error","type","typeof","tostring","tonumber","pcall","xpcall","select","pairs","ipairs","next","unpack","getmetatable","setmetatable","rawget","rawset","rawequal","rawlen","getfenv","setfenv","newproxy","collectgarbage","loadstring"}){
            lua_getglobal(L,name); add(name); lua_pop(L,1);
        }
    }
    bool active(size_t tick) const {
        return enabled && !clipped && (focus ? tick>=focus && tick-focus<49152 : tick<=until || tick>=nextWindow);
    }
    void extend(size_t tick,bool output){
        if(!enabled || clipped)return;
        if(output && ++outputs<=128)until=std::max(until,tick+96);
        if(!output && tick>until && tick<nextWindow && effects<8){
            ++effects;
            until=tick+32;
        }
        if(tick>=nextWindow){
            until=std::max(until,tick+47);
            nextWindow=nextWindow<=SIZE_MAX/2?nextWindow*2:SIZE_MAX;
        }
    }
    string value(const TValue* v) const{
        if(ttisnil(v))return "nil";
        if(ttisboolean(v))return bvalue(v)?"true":"false";
        if(ttisnumber(v)){
            double d=nvalue(v);
            if(!std::isfinite(d))return std::isnan(d)?"(0/0)":d<0?"(-1/0)":"(1/0)";
            char buf[48];auto result=std::to_chars(buf,buf+sizeof buf,d);
            return string(buf,result.ptr);
        }
        if(ttisstring(v)){
            size_t n=tsvalue(v)->len;
            if(n>96)return "<string:"+std::to_string(n)+">";
            return quote(string_view(svalue(v),n),false);
        }
        if(ttisfunction(v)){
            const auto* f=clvalue(v);
            if(!f->isC)return "fn"+std::to_string(f->l.p->bytecodeid);
            auto it=names.find(f);
            return it==names.end()?"<native>":it->second;
        }
        if(ttistable(v))return "<table>";
        if(ttisbuffer(v))return "<buffer>";
        if(ttisthread(v))return "<thread>";
        if(ttisvector(v))return "<vector>";
        return "<object>";
    }
    void visit(lua_State* L,int line,size_t tick,int before){
        using std::to_string;
        if(ops.size()>=(focus?49152u:5500u) || bytes>=(focus?8u*1024*1024:cap)){clipped=true;return;}
        const auto* f=L->ci;
        auto p=f->p;
        int pc=int(f->savedpc-p->code)-1, depth=int(f-L->base_ci);
        auto thread=reinterpret_cast<uintptr_t>(L->userdata);
        int top=int(L->top-f->base);
        if(pc<0 || pc>=p->sizecode || top<0)return;
        if(!focus && tick>=nextWindow)extend(tick,false);
        ++visited;
        auto word=p->code[pc];
        auto op=LuauOpcode(LUAU_INSN_OP(word));
        int a=LUAU_INSN_A(word),b=LUAU_INSN_B(word),c=LUAU_INSN_C(word),d=LUAU_INSN_D(word);
        int next=pc+Luau::getOpLength(op);
        unsigned aux=next==pc+2 && pc+1<p->sizecode?p->code[pc+1]:0;
        auto args=[&](int start,int count,bool refs){
            string list="[";
            if(count<0 || start<0 || start>top || count>top-start)return string("null");
            for(int i=0;i<std::min(count,12);++i){
                if(i)list+=",";
                int r=start+i;
                list+=refs && r<256 && links[r]?to_string(links[r]):quote(value(f->base+r),true);
            }
            if(count>12)list+=",\"<more:"+to_string(count-12)+">\"";
            return list+"]";
        };
        bool contiguous=last+1==tick && owner==thread;
        if(!contiguous)callers.fill(0);
        if(fast){
            if(contiguous && level==depth && fn==p->bytecodeid && pc==fast->next){
                links.fill(0);
                bytes+=fast->args.size()+fast->name.size()+110;
                ops.push_back(std::move(*fast));
            }
            fast.reset();
        }
        // Crossing a direct Lua call is safe only if both frame transitions
        // and the exact return PC were seen, without thread or sample gaps.
        int resumed=0;
        if(contiguous && !ops.empty() && ops.back().tick+1==tick && depth>=0 && depth<int(callers.size())){
            auto& prev=ops.back();
            if(depth==level+1 && level>=0){
                callers[level]=prev.kind=="call" && prev.name=="fn"+to_string(p->bytecodeid) ? int(ops.size()) : 0;
            }else if(depth+1==level && prev.kind=="return" && callers[depth]){
                auto& call=ops[callers[depth]-1];
                if(call.proto==p->bytecodeid && call.next==pc && call.thread==thread && call.depth==depth)
                    resumed=callers[depth];
                callers[depth]=0;
            }else if(depth!=level)callers.fill(0);
        }else if(depth!=level)callers.fill(0);
        bool same=last+1==tick && owner==thread && level==depth && fn==p->bytecodeid;
        last=tick;owner=thread;level=depth;fn=p->bytecodeid;
        if(!same)links.fill(0);
        int forwarded=0;
        if(resumed || (same && !ops.empty() && ops.back().tick+1==tick)){
            auto& prev=resumed?ops[resumed-1]:ops.back();
            if(prev.target>=0 && prev.target!=prev.next && (pc==prev.target || pc==prev.next)){
                prev.edge=pc;
                prev.results=(pc==prev.target)!=prev.inverted?"true":"false";
            }else if(prev.dest>=0 && pc==prev.next){
                int n=prev.want<0?top-prev.dest:prev.want;
                prev.results=args(prev.dest,n,false);
                bytes+=prev.results.size();
                if(!resumed && prev.want<0 && prev.dest==a+1 && !b && (op==LOP_CALL||op==LOP_CALLFB))
                    forwarded=int(ops.size());
                if(n==1 && prev.dest<256 && prev.results!="null")links[prev.dest]=resumed?resumed:int(ops.size());
            }
        }
        auto arg=[&](int r)->string{
            if(r<0 || r>=top)return "\"<unknown>\"";
            return r<256 && links[r]?to_string(links[r]):quote(value(f->base+r),true);
        };
        auto constant=[&](int i){return i>=0&&i<p->sizek?quote(value(p->k+i),true):string("\"<unknown>\"");};
        if(focus){
            bool indexed=op==LOP_GETTABLE||op==LOP_GETTABLEKS||op==LOP_GETTABLEN||
                         op==LOP_SETTABLE||op==LOP_SETTABLEKS||op==LOP_SETTABLEN;
            int reg=indexed?b:a,table=0;
            if(indexed && b<top && ttistable(f->base+b))
                table=tables.emplace(reinterpret_cast<uintptr_t>(hvalue(f->base+b)),int(tables.size()+1)).first->second;
            string local;
            int scope=indexed?pc:next;
            for(int j=0;j<std::min(p->sizelocvars,256);++j){
                const auto& l=p->locvars[j];
                if(l.reg==reg && l.startpc<=scope && scope<l.endpc && l.varname && l.varname->len<=48){
                    local=getstr(l.varname);break;
                }
            }
            slots[tick]="["+to_string(reg)+","+quote(local,true)+","+to_string(table)+","+
                to_string((op==LOP_CALL||op==LOP_CALLFB)?links[a]:0)+"]";
            if(op==LOP_GETVARARGS){
                std::fill(links.begin()+a,links.end(),0);
                return;
            }
            if(op==LOP_MOVE||op==LOP_LOADNIL||op==LOP_LOADN||op==LOP_LOADK||op==LOP_LOADB||
               op==LOP_GETGLOBAL||op==LOP_GETUPVAL||op==LOP_NEWTABLE||op==LOP_DUPTABLE){
                Op x{tick,thread,before,depth,p->bytecodeid,pc,line,"bind",
                    op==LOP_MOVE?"move":op==LOP_GETGLOBAL?"global":op==LOP_GETUPVAL?"upvalue":
                    op==LOP_NEWTABLE||op==LOP_DUPTABLE?"table":"literal",
                    op==LOP_MOVE?"["+arg(b)+"]":op==LOP_GETGLOBAL?"["+constant(aux)+"]":"[]",""};
                x.dest=a;x.want=1;x.next=next;links[a]=0;
                bytes+=x.args.size()+110;ops.push_back(std::move(x));return;
            }
        }
        if(op==LOP_MOVE){links[a]=links[b];return;}
        if(op==LOP_LOADK||op==LOP_LOADKX||op==LOP_LOADN||op==LOP_LOADNIL||op==LOP_LOADB||
           op==LOP_GETGLOBAL||op==LOP_GETIMPORT||op==LOP_GETUPVAL||op==LOP_NEWTABLE||op==LOP_DUPTABLE||
           op==LOP_NEWCLOSURE||op==LOP_DUPCLOSURE){links[a]=0;return;}
        Op x{tick,thread,before,depth,p->bytecodeid,pc,line,"calc","","",""};
        x.next=next;
        if(Luau::isFastCall(op) && op!=LOP_FINCONSTRUCT && pc+1+c<p->sizecode){
            const char* label=op==LOP_FASTPCALL?(a==0?"pcall":"xpcall"):builtin(a);
            auto call=p->code[pc+c+1];
            if(label && LUAU_INSN_OP(call)==LOP_CALL){
                x.kind="call";x.name=label;x.dest=LUAU_INSN_A(call);x.want=LUAU_INSN_C(call)-1;
                x.next=pc+c+2;
                int n=LUAU_INSN_B(call)-1;
                if(op==LOP_FASTCALL || op==LOP_FASTPCALL)
                    x.args=args(x.dest+1,n<0?top-x.dest-1:n,true);
                else{
                    x.args="["+arg(b);
                    if(op==LOP_FASTCALL2K)x.args+=","+constant(aux);
                    else if(op!=LOP_FASTCALL1)x.args+=","+arg(LUAU_INSN_AUX_A(aux));
                    if(op==LOP_FASTCALL3)x.args+=","+arg(LUAU_INSN_AUX_B(aux));
                    x.args+="]";
                }
                fast=std::move(x);
                if(focus)return;
            }
            links.fill(0);return;
        }
        if(op==LOP_CALL||op==LOP_CALLFB){
            if(a>=top){links.fill(0);return;}
            x.kind="call";x.name=value(f->base+a);
            x.args=args(a+1,b?b-1:top-a-1,true);x.source=forwarded;
            x.dest=a;x.want=c-1;
            // A call may modify captured locals.
            links.fill(0);
        }else if(op==LOP_RETURN){
            x.kind="return";x.args=args(a,b?b-1:top-a,true);links.fill(0);
        }else if((op>=LOP_JUMPIF && op<=LOP_JUMPIFNOTLT)||(op>=LOP_JUMPXEQKNIL && op<=LOP_JUMPXEQKS)){
            x.kind="if";x.target=pc+1+d;
            x.inverted=op==LOP_JUMPIFNOT||op==LOP_JUMPIFNOTEQ||op==LOP_JUMPIFNOTLT||op==LOP_JUMPIFNOTLE;
            x.args="["+arg(a);
            if(op!=LOP_JUMPIF && op!=LOP_JUMPIFNOT){
                x.name=op==LOP_JUMPIFLE||op==LOP_JUMPIFNOTLE?"<=":op==LOP_JUMPIFLT||op==LOP_JUMPIFNOTLT?"<":"==";
                if(op>=LOP_JUMPXEQKNIL && op<=LOP_JUMPXEQKS){
                    x.inverted=LUAU_INSN_AUX_NOT(aux);
                    x.args+=",";
                    x.args+=op==LOP_JUMPXEQKNIL?"\"nil\"":op==LOP_JUMPXEQKB?(LUAU_INSN_AUX_KB(aux)?"\"true\"":"\"false\""):constant(LUAU_INSN_AUX_KV(aux));
                }else x.args+=","+arg(LUAU_INSN_AUX_A(aux));
            }
            x.args+="]";
        }else if(op==LOP_FORNLOOP||op==LOP_FORNPREP){
            x.kind="loop";x.name=op==LOP_FORNLOOP?"next":"first";
            x.args=args(a,3,true);x.target=pc+1+d;x.inverted=op==LOP_FORNPREP;links.fill(0);
        }else if(op==LOP_GETTABLE||op==LOP_GETTABLEN||op==LOP_GETTABLEKS||
                 op==LOP_SETTABLE||op==LOP_SETTABLEN||op==LOP_SETTABLEKS){
            bool read=op==LOP_GETTABLE||op==LOP_GETTABLEN||op==LOP_GETTABLEKS;
            x.kind=read?"read":"write";
            string index=op==LOP_GETTABLE||op==LOP_SETTABLE?arg(c):
                op==LOP_GETTABLEN||op==LOP_SETTABLEN?quote(to_string(c+1),true):constant(aux);
            x.args="["+arg(b)+","+index+(read?"":","+arg(a))+"]";
            if(read){x.dest=a;x.want=1;links[a]=0;}
        }else{
            static const char* symbols[]={"+","-","*","/","%","^"};
            if((op>=LOP_ADD&&op<=LOP_POWK)||op==LOP_IDIV||op==LOP_IDIVK){
                bool k=op==LOP_IDIVK||(op>=LOP_ADDK&&op<=LOP_POWK);
                x.name=op==LOP_IDIV||op==LOP_IDIVK?"//":symbols[op-(k?LOP_ADDK:LOP_ADD)];
                x.args="["+arg(b)+","+(k?constant(c):arg(c))+"]";
            }else if(op==LOP_AND||op==LOP_OR||op==LOP_ANDK||op==LOP_ORK){
                x.name=op==LOP_AND||op==LOP_ANDK?"and":"or";
                x.args="["+arg(b)+","+((op==LOP_ANDK||op==LOP_ORK)?constant(c):arg(c))+"]";
            }else if(op==LOP_SUBRK||op==LOP_DIVRK){
                x.name=op==LOP_SUBRK?"-":"/";x.args="["+constant(b)+","+arg(c)+"]";
            }else if(op==LOP_MINUS||op==LOP_LENGTH||op==LOP_NOT){
                x.name=op==LOP_MINUS?"-":op==LOP_LENGTH?"#":"not";x.args="["+arg(b)+"]";
            }else if(op==LOP_CONCAT){
                x.name="..";x.args=args(b,c-b+1,true);
            }else{links.fill(0);return;}
            x.dest=a;x.want=1;links[a]=0;
        }
        if(focus && (x.kind=="if" || x.kind=="loop"))return;
        bytes+=x.args.size()+x.name.size()+110;
        ops.push_back(std::move(x));
    }
    void output(lua_State* L,size_t tick,int seq){
        if(focus)return;
        if(!enabled || clipped || ops.size()>=5500 || bytes>=cap || L->ci<=L->base_ci+1)return;
        auto caller=L->ci-1;
        if(!isLua(caller) || !caller->p || !caller->savedpc || isLua(L->ci))return;
        auto p=caller->p;
        int next=int(caller->savedpc-p->code);
        if(next<1 || next>p->sizecode)return;
        int pc=next-1;
        if(next>=2 && LUAU_INSN_OP(p->code[next-2])==LOP_CALLFB &&
            int(LUAU_INSN_A(p->code[next-2]))==L->ci->func-caller->base)pc=next-2;
        auto word=p->code[pc];
        int a=LUAU_INSN_A(word);
        if((LUAU_INSN_OP(word)!=LOP_CALL && LUAU_INSN_OP(word)!=LOP_CALLFB) ||
           a>=p->maxstacksize || caller->base+a!=L->ci->func ||
           int(LUAU_INSN_C(word))-1!=L->ci->nresults)return;
        auto thread=reinterpret_cast<uintptr_t>(L->userdata);
        int depth=int(caller-L->base_ci);
        if(ops.empty() || ops.back().tick!=tick){
            // The fast meter may have skipped the call instruction itself.
            // Require a direct invocation of this exact output closure.
            auto it=names.find(clvalue(L->ci->func));
            if(it==names.end() || (it->second!="print" && it->second!="warn"))return;
            Op x{tick,thread,seq-1,depth,p->bytecodeid,pc,luaG_getline(p,pc),"call",it->second,"null",""};
            x.dest=a;x.want=L->ci->nresults;x.next=next;
            ops.push_back(std::move(x));bytes+=128;
            callers.fill(0);fast.reset();owner=thread;level=depth;fn=p->bytecodeid;last=tick;links.fill(0);
        }
        auto& x=ops.back();
        if(x.thread==thread && x.depth==depth && x.pc==pc && x.kind=="call" &&
           (x.name=="print" || x.name=="warn"))x.output=seq;
    }
    string report(size_t steps)const{
        using std::to_string;
        if(!enabled)return {};
        string out=R"(,"detail_trace":{"version":1,"steps":)"+to_string(steps)+
            R"(,"covered":)"+to_string(visited)+R"(,"sampled":)"+(visited<steps?"true":"false")+
            R"(,"clipped":)"+(clipped?"true":"false")+R"(,"ops":[)";
        for(size_t i=0;i<ops.size();++i){
            auto& x=ops[i];
            if(i)out+=",";
            out+="["+to_string(x.tick)+","+to_string(x.before)+","+to_string(x.thread)+","+to_string(x.depth)+
                ","+to_string(x.proto)+","+to_string(x.pc)+","+to_string(x.line)+","+quote(x.kind,true)+","+
                quote(x.name,true)+","+x.args+","+to_string(x.want)+","+(x.results.empty()?"null":x.results)+
                ","+to_string(x.edge)+","+to_string(x.source)+","+to_string(x.output)+"]";
        }
        out+="]";
        if(focus){
            out+=",\"slots\":{";
            bool first=true;
            for(auto& x:ops){
                auto it=slots.find(x.tick);
                if(it==slots.end())continue;
                if(!first)out+=",";
                first=false;out+="\""+to_string(x.tick)+"\":"+it->second;
            }
            out+="}";
        }
        return out+"}";
    }
};
