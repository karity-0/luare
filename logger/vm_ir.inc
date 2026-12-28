// A bounded dynamic def-use tape. Session IDs never expose guest pointers.
// A value ID is a one-based index within this run, zero means unknown.
const char* fastMathName(unsigned id);
struct VmTape {
    struct Result {
        int frame=0,after=0,dest=0,pc=0,table=0,key=0,x=0,y=0;
        string op,inputs;
    } result;
    size_t start=0,last=0;
    int guards=0,bufferReads=0;
    // Only the most recent completed writer of every byte may feed a read.
    std::map<std::pair<int,unsigned>,int> byteStores;
    string formats,textOps;
    static constexpr unsigned maxText=160;
    struct TextResult {
        int frame=0,after=0,dest=0,pc=0;
        string op,args;
    } textResult;
    static int width(string_view type){
        if(type=="i8"||type=="u8")return 1;
        if(type=="i16"||type=="u16")return 2;
        if(type=="i32"||type=="u32"||type=="f32")return 4;
        return type=="f64"?8:0;
    }
    void format(int node,string_view type){
        if(!formats.empty())formats+=',';
        formats+="["+std::to_string(node)+",\""+string(type)+"\"]";
    }
    // A direct native CALL can consume several scalar definitions. Capture
    // before the VM reuses those registers. Bind only while that call is live.
    struct NativeCall {
        int id=0,depth=0,pc=0,dest=0,before=0,nargs=0;
        std::array<int,32> defs{};
        std::array<double,32> values{};
        std::array<string,32> strings{};
        std::array<bool,32> isString{};
    } native;
    struct Assignment {
        int id=0,depth=0,pc=0,owner=0,before=0,source=0;
        string scalar;
    } assignment;
    string effects;
    int linkedArgs=0;
    // A userdata assignment reaches the logger through __newindex. Require
    // the same logical instruction, receiver and committed scalar value.
    void linkWrite(lua_State* L,int seq,size_t step){
        using std::to_string;
        const auto& w=assignment;
        if(!w.id||step!=last||seq!=w.before+1||effects.size()>32768||
           thread!=reinterpret_cast<uintptr_t>(L->userdata)||L->ci-L->base_ci!=w.depth+1||
           isLua(L->ci)||lua_gettop(L)<3||!ttisuserdata(L->base))return;
        auto caller=L->ci-1;
        if(!isLua(caller)||!caller->p||w.pc>=caller->p->sizecode||w.owner>=caller->p->maxstacksize)return;
        auto dest=caller->base+w.owner;
        if(!ttisuserdata(dest)||uvalue(dest)!=uvalue(L->base))return;
        auto op=LuauOpcode(LUAU_INSN_OP(caller->p->code[w.pc]));
        if(caller->savedpc!=caller->p->code+w.pc+Luau::getOpLength(op))return;
        if(value(L->base+2)!=w.scalar)return;
        if(!effects.empty())effects+=',';
        effects+="["+to_string(seq)+","+to_string(w.id)+",[1,"+to_string(w.source)+","+w.scalar+"]]";
        ++linkedArgs;
        assignment.id=0;
    }
    void link(lua_State* L,int seq,size_t step){
        using std::to_string;
        if(!native.id||last!=step||native.before!=seq-1||effects.size()>32768||
           thread!=reinterpret_cast<uintptr_t>(L->userdata)||L->ci-L->base_ci!=native.depth+1||
           isLua(L->ci))return;
        auto caller=L->ci-1;
        if(!isLua(caller)||!caller->p||native.pc>=caller->p->sizecode||
           caller->base+native.dest!=L->ci->func)return;
        const auto insn=caller->p->code[native.pc];
        if(caller->savedpc!=caller->p->code+native.pc+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(insn))))return;
        if(!effects.empty())effects+=',';
        effects+="["+to_string(seq)+","+to_string(native.id);
        for(int i=0;i<native.nargs && i<lua_gettop(L);++i){
            if(!native.defs[i])continue;
            const auto v=L->base+i;
            if(native.isString[i]){
                if(!ttisstring(v)||tsvalue(v)->len>maxText||
                   string_view(getstr(tsvalue(v)),tsvalue(v)->len)!=native.strings[i])continue;
            }else if(!ttisnumber(v)||nvalue(v)!=native.values[i]||
                    std::signbit(nvalue(v))!=std::signbit(native.values[i]))continue;
            effects+=",["+to_string(i+1)+","+to_string(native.defs[i])+","+value(v)+"]";
            ++linkedArgs;
        }
        effects+="]";
        native.id=0;
    }
    std::unordered_map<const void*,int> buffers;
    struct Frame {
        int proto=-1, activation=0;
        int caller=0,dst=0,resume=0,results=0;
        std::array<int,256> defs{};
    };
    std::vector<Frame> frames;
    std::unordered_map<const LuaTable*,int> ids;
    std::map<std::pair<int,int>,std::pair<int,string>> stores;
    uintptr_t thread=0;
    int nextTable=0,activation=0,count=0,reads=0;
    int pending=-1,fall=-1,dest=-1;
    bool partial=false;
    string rows;
    int fresh=-1, owner=0, expected=-1;
    int parent=0,callBase=0,after=0,want=0,argCount=0;
    std::array<int,32> parameters{};
    int returned=0,resume=0,output=0,nret=0;
    std::array<int,32> returnedIds{};
    int object(const LuaTable* t){
        auto [it,inserted]=ids.try_emplace(t,0);
        if(inserted)it->second=++nextTable;
        return it->second;
    }
    string value(const TValue* v){
        if(ttisnumber(v)&&std::isfinite(nvalue(v))){
            char tmp[48];
            auto result=std::to_chars(tmp,tmp+sizeof(tmp),nvalue(v));
            if(result.ec==std::errc())return string(tmp,result.ptr);
        }
        if(ttisnil(v))return "null";
        if(ttisboolean(v))return bvalue(v)?"true":"false";
        if(ttistable(v))return "[\"table\","+std::to_string(object(hvalue(v)))+"]";
        if(isLfunction(v))return "[\"fn\","+std::to_string(clvalue(v)->l.p->bytecodeid)+"]";
        if(ttisstring(v)&&tsvalue(v)->len<=maxText){
            auto s=tsvalue(v);
            return quote(quote(string_view(getstr(s),s->len),false),true);
        }
        return "[]";
    }
    template<class State> void visit(const State& state,const CallInfo* frame,uintptr_t tid,int depth,int pc,int before,size_t step,int top){
        using std::to_string;
        native.id=assignment.id=0;
        if(!start)start=step;
        last=step;
        if(step-start>=600000 || count>=8192 || rows.size()+textOps.size()>512*1024 || depth<1 || depth>64){
            partial=true;return;
        }
        auto p=frame->p;
        auto w=p->code[pc];
        int op=LUAU_INSN_OP(w),a=LUAU_INSN_A(w),b=LUAU_INSN_B(w),c=LUAU_INSN_C(w);
        bool fast=Luau::isFastCall(LuauOpcode(op));
        // Even before the first fetch a register can be overwritten, or
        // an index can already be in the middle of a transformation.
        if(thread!=tid){
            thread=tid;textResult.frame=result.frame=returned=0;
            frames.clear();stores.clear();byteStores.clear();pending=fresh=expected=-1;
        }
        frames.resize(depth);
        auto& f=frames.back();
        if(f.proto!=p->bytecodeid){
            f={};f.proto=p->bytecodeid;f.activation=++activation;
        }
        if(pending>=0){
            if(f.activation==pending && dest!=fall && (pc==fall||pc==dest))
                rows[rows.size()-2]=pc==dest?'1':'0';
            pending=-1;
        }
        auto& r=f.defs;
        auto record=[&](const char* kind,int t,int key,const string& val,int x=0,int y=0,int z=0){
            if(count)rows+=',';
            rows+="["+to_string(f.proto)+","+to_string(pc)+","+to_string(f.activation)+","+to_string(before)+
                ",\""+kind+"\","+to_string(t)+","+to_string(key)+","+val+","+to_string(x)+","+
                to_string(y)+","+to_string(z)+",2]";
            return ++count;
        };
        auto base=frame->base;
        auto valid=[&](int n){return n>=0&&n<p->maxstacksize && base+n<frame->top;};
        // Only a successful return at the correct successor can define a
        // result. Never dereference a buffer or execute a guest function here.
        // Text operands are data only. Never invoke a conversion or a
        // metamethod here. A failed call has no matching successor/result.
        if(textResult.frame){
            const auto& t=textResult;
            if(t.frame==f.activation&&t.after==pc&&valid(t.dest)&&t.dest<top&&
               ttisstring(base+t.dest)&&tsvalue(base+t.dest)->len<=maxText){
                int saved=pc;pc=t.pc;
                int node=record("text",0,0,value(base+t.dest));
                pc=saved;
                r[t.dest]=node;
                if(!textOps.empty())textOps+=',';
                textOps+="["+to_string(node)+",\""+t.op+"\",["+t.args+"]]";
            }
            textResult.frame=0;
        }
        if(result.frame){
            auto& v=result;
            if(v.frame==f.activation&&v.after==pc&&v.table&&v.op.compare(0,12,"buffer.write")==0){
                int saved=pc;pc=v.pc;
                auto type=string_view(v.op).substr(12);
                int node=record("bufferStore",v.table,v.key,v.inputs,v.x,v.y);
                format(node,type);
                for(int i=0;i<width(type);++i)byteStores[{v.table,unsigned(v.key)+i}]=node;
                pc=saved;
            }else if(v.frame==f.activation&&v.after==pc&&valid(v.dest)&&ttisnumber(base+v.dest)){
                int saved=pc;pc=v.pc;
                if(v.table){
                    ++reads;++bufferReads;
                    auto type=string_view(v.op).substr(11);
                    int source=0;
                    for(int i=0;i<width(type);++i){
                        auto it=byteStores.find({v.table,unsigned(v.key)+i});
                        if(it==byteStores.end()||(i&&it->second!=source)){source=0;break;}
                        source=it->second;
                    }
                    r[v.dest]=record("buffer",v.table,v.key,value(base+v.dest),v.x,v.y,source);
                    if(width(type))format(r[v.dest],type);
                }else{
                    r[v.dest]=record(v.op.c_str(),0,0,v.inputs,v.x,v.y);
                }
                pc=saved;
            }
            result.frame=0;
        }
        if(fresh>=0&&owner==f.activation&&valid(fresh)){
            if(ttistable(base+fresh))ids.erase(hvalue(base+fresh));
            if(ttisbuffer(base+fresh))buffers.erase(bufvalue(base+fresh));
        }
        fresh=-1;
        if(op==LOP_NEWTABLE||op==LOP_DUPTABLE){owner=f.activation;fresh=a;}
        if(expected>=0&&expected==f.proto&&pc<=1&&depth>1&&frames[depth-2].activation==parent){
            f.caller=parent;f.dst=callBase;f.resume=after;f.results=want;
            std::copy_n(parameters.begin(),std::min<int>(p->numparams,argCount),r.begin());
            record("enter",parent,depth,"null");
        }
        expected=-1;
        if(returned==f.activation&&pc==resume){
            for(int j=0;j<nret&&valid(output+j);++j)r[output+j]=returnedIds[j];
        }
        returned=0;
        if(op==LOP_GETUPVAL||op==LOP_SETUPVAL){
            if(op==LOP_GETUPVAL)r[a]=0;
            if(!isLfunction(frame->func))return;
            auto cl=clvalue(frame->func);
            if(b>=cl->nupvalues||!ttisupval(cl->l.uprefs+b))return;
            auto uv=upvalue(cl->l.uprefs+b);
            if(!upisopen(uv))return;
            // Same live-owner rule as SourceFlow. Never retain stack pointers.
            for(int i=depth-2;i>=0;--i){
                const auto& child=frames[i+1];
                auto& outer=frames[i];
                if(!child.caller||outer.activation!=child.caller)break;
                auto ci=frame-(depth-i-1);
                if(!isLua(ci)||!ci->p||ci->p->bytecodeid!=outer.proto)break;
                for(int j=0;j<child.dst&&j<ci->p->maxstacksize;++j){
                    if(ci->base+j!=uv->v)continue;
                    if(op==LOP_GETUPVAL)r[a]=outer.defs[j];
                    else outer.defs[j]=r[a];
                    return;
                }
            }
            return;
        }
        auto stageText=[&](string_view name,int dest,int afterCall,int size,auto operand){
            if(size<1||size>16||textOps.size()>64*1024||!valid(dest))return;
            string args;
            for(int j=0;j<size;++j){
                auto item=operand(j);
                const TValue* v=item.first;
                if(!v||!((ttisstring(v)&&tsvalue(v)->len<=maxText)||
                         (ttisnumber(v)&&std::isfinite(nvalue(v)))))return;
                if(j)args+=',';
                args+="["+to_string(item.second)+","+value(v)+"]";
                if(args.size()>2048)return;
            }
            textResult={f.activation,afterCall,dest,pc,string(name),std::move(args)};
        };
        if(op==LOP_CONCAT){
            if(valid(b)&&valid(c)&&c>=b&&c<top){
                stageText("concat",a,pc+1,c-b+1,[&](int i){
                    return std::make_pair(base+b+i,r[b+i]);
                });
            }
            // The destination can overlap an operand.
            r[a]=0;
            return;
        }
        if(fast||op==LOP_CALL||op==LOP_CALLFB){
            int site=fast?pc+c+1:pc;
            if(site<p->sizecode){
                auto call=p->code[site];
                int dst=LUAU_INSN_A(call),nargs=LUAU_INSN_B(call)-1;
                int l=dst+1,h=dst+2;
                string_view name;
                const TValue* rhs=nullptr;
                if(fast){
                    if(auto nm=fastMathName(a))name=nm;
                    if(op!=LOP_FASTCALL){
                        l=b;
                        if(op==LOP_FASTCALL2K&&pc+1<p->sizecode){
                            unsigned k=p->code[pc+1];
                            if(k<unsigned(p->sizek))rhs=p->k+k;
                            h=-1;
                        }else if(op!=LOP_FASTCALL1&&pc+1<p->sizecode)
                            h=LUAU_INSN_AUX_A(p->code[pc+1]);
                    }
                }else if(valid(dst)&&iscfunction(base+dst)){
                    auto fn=clvalue(base+dst)->c.f;
#ifdef LOGGER_ISOLATED
                    auto known=state.nativeCounts.find(fn);
                    if(known!=state.nativeCounts.end())name=known->second.name;
#else
                    auto known=state.sources.stock.find(fn);
                    if(known!=state.sources.stock.end())name=known->second;
#endif
                }
                if(name=="buffer.create"||name=="buffer.fromstring"){owner=f.activation;fresh=dst;}
                if(LUAU_INSN_C(call)!=1&&(name=="string.char"||name=="string.sub"||
                   name=="string.reverse"||name=="string.lower"||name=="string.upper"||
                   name=="string.rep"||name=="string.format")){
                    int size=nargs<0?top-dst-1:nargs;
                    bool general=!fast||op==LOP_FASTCALL;
                    if(general||size==(op==LOP_FASTCALL1?1:op==LOP_FASTCALL3?3:2)){
                        stageText(name,dst,site+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call))),size,
                            [&](int j)->std::pair<const TValue*,int>{
                                if(j==1&&rhs)return {rhs,0};
                                int reg=general?dst+1+j:j==0?l:j==1?h:
                                    pc+1<p->sizecode?int(LUAU_INSN_AUX_B(p->code[pc+1])):-1;
                                if(!valid(reg)||reg>=top)return {nullptr,0};
                                return {base+reg,r[reg]};
                            });
                    }
                    if(!fast)for(int j=dst;j<256;++j)r[j]=0;
                    return;
                }
                if(!rhs&&valid(h))rhs=base+h;
                if(name=="buffer.copy"||name=="buffer.fill"||name.substr(0,12)=="buffer.write"){
                    int src=dst+3;
                    if(op==LOP_FASTCALL3&&pc+1<p->sizecode)src=LUAU_INSN_AUX_B(p->code[pc+1]);
                    if(name.size()>12&&width(name.substr(12))&&nargs==3&&valid(l)&&ttisbuffer(base+l)&&
                       rhs&&ttisnumber(rhs)&&valid(src)&&ttisnumber(base+src)&&std::isfinite(nvalue(base+src))){
                        const double off=nvalue(rhs);
                        if(off>=0&&off<=2147483647&&off==std::trunc(off)){
                            auto [it,created]=buffers.try_emplace(bufvalue(base+l),0);
                            if(created)it->second=++nextTable;
                            result={f.activation,site+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call))),dst,pc,
                                    it->second,int(off),r[src],h>=0?r[h]:0,string(name),value(base+src)};
                            if(!fast)for(int j=dst;j<256;++j)r[j]=0;
                            return;
                        }
                    }
                    // Unknown ranges or conversions are conservative barriers.
                    byteStores.clear();
                }
                if(nargs==2 && LUAU_INSN_C(call)!=1 && valid(l)&&rhs&&ttisnumber(rhs)){
                    int table=0,key=0;
                    string inputs;
                    if(name.substr(0,11)=="buffer.read"&&ttisbuffer(base+l)){
                        double offset=nvalue(rhs);
                        if(offset>=0&&offset<=2147483647&&offset==std::trunc(offset)){
                            auto [it,created]=buffers.try_emplace(bufvalue(base+l),0);
                            if(created)it->second=++nextTable;
                            table=it->second;key=int(offset);
                        }
                    }else if(ttisnumber(base+l)&&(name=="bit32.bxor"||name=="bit32.band"||name=="bit32.bor"||
                       name=="bit32.lshift"||name=="bit32.rshift"||name=="bit32.lrotate"||name=="bit32.rrotate")){
                        inputs="["+value(base+l)+","+value(rhs)+"]";
                    }
                    if(table||!inputs.empty()){
                        result={f.activation,site+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call))),dst,pc,
                                table,key,r[l],h>=0?r[h]:0,string(name),inputs};
                        if(!fast)for(int j=dst;j<256;++j)r[j]=0;
                        return;
                    }
                }
            }
            if(fast)return;
        }
        if((op==LOP_SETTABLEKS||op==LOP_SETUDATAKS||op==LOP_SETTABLE)&&
           valid(a)&&valid(b)&&ttisuserdata(base+b)&&r[a]){
            if((ttisnumber(base+a)&&std::isfinite(nvalue(base+a)))||
               (ttisstring(base+a)&&tsvalue(base+a)->len<=maxText)){
                auto scalar=value(base+a);
                auto id=record("assign",0,0,scalar,r[b],r[a]);
                assignment={id,depth,pc,b,before,r[a],std::move(scalar)};
            }
            return;
        }
        if(op==LOP_MOVE){r[a]=r[b];return;}
        if(op==LOP_GETTABLE || op==LOP_GETTABLEN || op==LOP_SETTABLE || op==LOP_SETTABLEN){
            bool load=op==LOP_GETTABLE||op==LOP_GETTABLEN;
            bool dynamic=op==LOP_GETTABLE||op==LOP_SETTABLE;
            double n=dynamic?(valid(c)&&ttisnumber(base+c)?nvalue(base+c):-1):c+1;
            if(!valid(a)||!valid(b)||!ttistable(base+b)||hvalue(base+b)->metatable||
               !(n>=0&&n<=2147483647&&n==std::trunc(n))){
                if(load)r[a]=0;
                return;
            }
            auto table=hvalue(base+b);
            int t=object(table),key=int(n);
            auto cell=std::make_pair(t,key);
            if(load){
                if(dynamic)++reads;
                auto v=value(luaH_getnum(table,key));
                auto it=stores.find(cell);
                int source=it!=stores.end() && v!="[]" && v==it->second.second?it->second.first:0;
                r[a]=record(dynamic?"fetch":"field",t,key,v,r[b],dynamic?r[c]:0,source);
            }else if(!table->readonly){
                auto v=value(base+a);
                int id=record("store",t,key,v,r[a],dynamic?r[c]:0,r[b]);
                stores[cell]={id,v};
            }
            return;
        }
        if(op>=LOP_JUMPIF && op<=LOP_JUMPIFNOTLT){
            int other=op>=LOP_JUMPIFEQ && pc+1<p->sizecode?int(p->code[pc+1]&255):-1;
            if(valid(a)&&(other<0||valid(other))){
                const char* kinds[]={"truth","false","eq","le","lt","ne","nle","nlt"};
                record(kinds[op-LOP_JUMPIF],0,0,"["+value(base+a)+","+(other<0?"null":value(base+other))+"]",
                       r[a],other<0?0:r[other]);
                if(r[a]||(other>=0&&r[other]))++guards;
                pending=f.activation;fall=pc+(other<0?1:2);dest=pc+1+LUAU_INSN_D(w);
            }
            return;
        }
        if((op>=LOP_ADDK&&op<=LOP_POWK)||op==LOP_IDIVK){
            const char* kinds[]={"+","-","*","/","%","^"};
            r[a]=(valid(b)&&c<p->sizek)?record(op==LOP_IDIVK?"//":kinds[op-LOP_ADDK],0,0,
                    "["+value(base+b)+","+value(p->k+c)+"]",r[b]):0;
            return;
        }
        if((op>=LOP_ADD && op<=LOP_POW)||op==LOP_IDIV){
            const char* kinds[]={"+","-","*","/","%","^"};
            r[a]=(valid(b)&&valid(c))?record(op==LOP_IDIV?"//":kinds[op-LOP_ADD],0,0,
                    "["+value(base+b)+","+value(base+c)+"]",r[b],r[c]):0;
            return;
        }
        if(op==LOP_CALL||op==LOP_CALLFB){
            // A final multi-return argument leaves B open. The live stack
            // boundary is authoritative; an empty result adds no slot.
            const int supplied=b?b-1:std::max(0,top-a-1);
            if(valid(a)&&isLfunction(base+a)){
                expected=clvalue(base+a)->l.p->bytecodeid;
                parent=f.activation;callBase=a;after=pc+Luau::getOpLength(LuauOpcode(op));
                want=c?c-1:32;
                argCount=std::max(0,std::min({32,supplied,255-a}));
                std::copy_n(r.begin()+a+1,argCount,parameters.begin());
            }
            if(valid(a)){
                int id=record("call",0,0,value(base+a),r[a],supplied>0&&valid(a+1)?r[a+1]:0);
                if(iscfunction(base+a)){
                    native.id=id;native.pc=pc;native.depth=depth;native.before=before;native.dest=a;
                    native.nargs=std::max(0,std::min({32,supplied,255-a}));
                    for(int i=0;i<native.nargs;++i){
                        int reg=a+1+i;
                        native.defs[i]=0;
                        if(reg>=top||!r[reg]||!valid(reg))continue;
                        native.isString[i]=ttisstring(base+reg);
                        if(native.isString[i]&&tsvalue(base+reg)->len<=maxText){
                            auto str=tsvalue(base+reg);
                            native.strings[i].assign(getstr(str),str->len);
                            native.defs[i]=r[reg];
                        }else if(ttisnumber(base+reg)&&std::isfinite(nvalue(base+reg))){
                            native.defs[i]=r[reg];
                            native.values[i]=nvalue(base+reg);
                        }
                    }
                }
            }
            for(int j=a;j<256;++j)r[j]=0;
            return;
        }
        if(op==LOP_RETURN){
            record("return",0,0,b>1&&valid(a)?value(base+a):"null",b>1?r[a]:0);
            if(f.caller&&b>1){
                returned=f.caller;resume=f.resume;output=f.dst;
                nret=std::min({32,b-1,f.results,256-a});
                std::copy_n(r.begin()+a,nret,returnedIds.begin());
            }
            f.proto=-1;return;
        }
        if(op==LOP_JUMP||op==LOP_JUMPBACK||op==LOP_CLOSEUPVALS||op==LOP_SETUPVAL||
           op==LOP_SETGLOBAL||op==LOP_SETTABLEKS||op==LOP_SETLIST)return;
        if(op==LOP_GETVARARGS||op==LOP_FORGLOOP||op==LOP_FORNLOOP||op==LOP_NAMECALL){
            for(int j=a;j<256;++j)r[j]=0;
        }else r[a]=0;
    }
    string report(bool sampled=false) const{
        if(reads<3&&!linkedArgs)return {};
        return "{\"version\":1,\"start\":"+std::to_string(start)+",\"last\":"+std::to_string(last)+
            ",\"buffer_reads\":"+std::to_string(bufferReads)+",\"partial\":"+((sampled||partial)?"true":"false")+
            ",\"effects\":["+effects+"],\"formats\":["+formats+"],\"text_ops\":["+textOps+"],\"nodes\":["+rows+"]}";
    }
};

// Separate windows: register and object IDs must never cross a gap.
// Keep the first, the strongest dispatch evidence, and the two latest.
struct VmWindows {
    bool enabled=false;
    size_t next=1;
    struct Sample { int score; string data; };
    std::vector<Sample> past;
    VmTape current;
    // Short additional captures follow clusters of API activity, without
    // shifting the normal sampling schedule or joining disjoint register IDs.
    std::vector<Sample> bursts;
    bool burst=false;
    size_t cooldown=0;
    int starts=0;
    bool due(size_t step) const noexcept {return enabled&&(burst||step>=next);}
    void event(lua_State* L,string_view kind,int seq,size_t step){
        if(kind!="call"&&kind!="output"&&kind!="write"&&kind!="read")return;
        if(kind=="call"||kind=="output")current.link(L,seq,step);
        if(kind=="write")current.linkWrite(L,seq,step);
        if(burst||current.start||starts>=24||step<cooldown||next<=step+16384)return;
        ++starts;burst=true;cooldown=step+32768;
    }
    template<class State> void visit(const State& s,const CallInfo* f,uintptr_t tid,int depth,int pc,int before,size_t step,int top){
        current.visit(s,f,tid,depth,pc,before,step,top);
        if(!current.partial)return;
        if(burst){
            if(current.linkedArgs){
                bursts.push_back({current.linkedArgs,current.report(true)});
                if(bursts.size()>5){
                    // Keep the first and latest bursts plus the strongest links.
                    auto drop=std::min_element(bursts.begin()+1,bursts.end()-1,
                        [](const Sample& a,const Sample& b){return a.score<b.score;});
                    bursts.erase(drop);
                }
            }
            current=VmTape{};burst=false;
            return;
        }
        if(current.reads>=3||current.linkedArgs){
            past.push_back({current.guards+std::min(current.bufferReads,128),current.report()});
            if(past.size()>4)past.erase(past.begin()+(past[1].score>past[2].score?2:1));
        }
        current=VmTape{};
        next=step+std::max<size_t>(150000,step/2);
    }
    string report() const{
        string out;
        auto append=[&](const string& data){
            if(data.empty())return;
            if(out.empty()){
                out=",\"vm_ir\":"+data;
                out.pop_back();
                out+=",\"windows\":[";
            }else{
                if(out.back()!='[')out+=',';
                out+=data;
            }
        };
        for(const auto& x:past)append(x.data);
        if(!burst)append(current.report());
        if(!out.empty()){
            out+="],\"activity_windows\":[";
            for(const auto& sample:bursts)append(sample.data);
            if(burst&&current.linkedArgs&&bursts.size()<5)append(current.report(true));
            out+="]}";
        }else{
            for(const auto& sample:bursts)append(sample.data);
            if(burst&&current.linkedArgs)append(current.report(true));
            if(!out.empty())out+="]}";
        }
        return out;
    }
};
