// A small shadow of the executing Lua frames. Only copy identifier text;
// never keep a guest object alive or call an accessor to inspect a value.
bool identifier(string_view);
struct NilOrigins {
    struct Lookup {
        string key;
        size_t read=0,write=0;
        bool global=false;
        string base;
    };
    using Path=std::vector<Lookup>;
    struct Frame {
        int proto=-1;
        std::map<int,Path> regs;
        int call=-1,continuation=-1,results=0;
        std::map<int,Path> arguments;
    };
    using Cells=std::map<string,Path>;
    std::map<uintptr_t,Cells> cells;
    lua_CFunction rawWrite=nullptr,clearFn=nullptr,moveFn=nullptr,removeFn=nullptr,insertFn=nullptr;
    void allocated(void* block){cells.erase(reinterpret_cast<uintptr_t>(block));}
    static string keyOf(const TValue* v){
        if(!v)return {};
        if(ttisstring(v)&&tsvalue(v)->len<=96)return "s"+string(svalue(v),tsvalue(v)->len);
        if(ttisnumber(v)&&std::abs(nvalue(v))<=2147483647.&&nvalue(v)==int(nvalue(v)))
            return "n"+std::to_string(int(nvalue(v)));
        return {};
    }
    void store(uintptr_t id,const string& key,const TValue* v,int r,const Frame& frame,size_t tick){
        if(key.empty())return;
        auto source=frame.regs.find(r);
        if(!v||!ttisnil(v)||source==frame.regs.end()||source->second.empty()){
            auto it=cells.find(id);
            if(it!=cells.end())it->second.erase(key);
            return;
        }
        if(!cells.count(id)&&cells.size()>=128)cells.erase(cells.begin());
        auto& table=cells[id];
        if(!table.count(key)&&table.size()>=32)table.erase(table.begin());
        auto& history=table[key];
        auto origin=source->second.back();
        origin.write=tick;
        if(history.size()==8)history.erase(history.begin());
        history.push_back(origin);
    }
    std::map<int,Frame> frames;
    std::map<uintptr_t,std::map<int,Frame>> paused;
    size_t until=49152,last=0,failed=0,focus=0;
    bool active(size_t step)const{return step<=until||(focus&&step>=focus&&step-focus<65536);}
    uintptr_t thread=0;
    Path attempt;
    void restart(size_t now){
        frames.clear();paused.clear();cells.clear();attempt.clear();failed=0;until=now+65536;
    }
    void visit(lua_State* L,size_t tick){
        auto f=L->ci;
        if(!isLua(f)||!f->p||!f->savedpc)return;
        auto p=f->p;
        const int depth=int(f-L->base_ci),pc=int(f->savedpc-p->code)-1;
        auto owner=reinterpret_cast<uintptr_t>(L->userdata);
        if(last+1!=tick||depth>96||pc<0||pc>=p->sizecode){
            frames.clear();paused.clear();cells.clear();
            if(depth>96||pc<0||pc>=p->sizecode)return;
        }else if(owner!=thread){
            if(paused.size()>=8)paused.clear();
            paused[thread]=std::move(frames);
            frames=std::move(paused[owner]);paused.erase(owner);
        }
        last=tick;thread=owner;
        frames.erase(frames.upper_bound(depth),frames.end());
        auto& frame=frames[depth];
        auto parent=frames.find(depth-1);
        const bool direct=parent!=frames.end()&&parent->second.call>=0&&f>L->base_ci+1&&
            isLua(f-1)&&(f-1)->p&&(f-1)->p->bytecodeid==parent->second.proto&&
            (f-1)->base+parent->second.call==f->func&&
            (f-1)->savedpc==(f-1)->p->code+parent->second.continuation;
        if(frame.proto!=p->bytecodeid||pc==0){
            frame=Frame{};frame.proto=p->bytecodeid;
            if(direct&&pc==0)frame.regs=std::move(parent->second.arguments);
        }
        frame.call=-1;
        frame.arguments.clear();
        auto& regs=frame.regs;
        auto word=p->code[pc];
        auto op=LuauOpcode(LUAU_INSN_OP(word));
        int a=LUAU_INSN_A(word),b=LUAU_INSN_B(word),c=LUAU_INSN_C(word);
        int live=int(L->top-f->base);
        auto erase=[&](int first,int end){
            regs.erase(regs.lower_bound(first),regs.lower_bound(end));
        };
        auto keyName=[](const TValue* v)->string{
            if(!v||!ttisstring(v)||tsvalue(v)->len>64)return {};
            string_view raw(svalue(v),tsvalue(v)->len);
            return identifier(raw)?string(raw):string();
        };
        auto constant=[&](unsigned k)->const TValue*{return k<unsigned(p->sizek)?p->k+k:nullptr;};
        auto aux=pc+1<p->sizecode?p->code[pc+1]:0;
        auto mutation=[&](bool raw,int table,int key,int value){
            if(table>=live||!ttistable(f->base+table))return;
            auto id=reinterpret_cast<uintptr_t>(hvalue(f->base+table));
            if(raw&&key<live&&value<live)
                store(id,keyOf(f->base+key),f->base+value,value,frame,tick);
            else cells.erase(id);
        };
        if(Luau::isFastCall(op)&&pc+1+c<p->sizecode){
            auto call=p->code[pc+1+c];
            int base=LUAU_INSN_A(call);
            if(ci_func(f)->env->safeenv){
                int table=op==LOP_FASTCALL?base+1:b;
                if(a==LBF_RAWSET&&op==LOP_FASTCALL3)
                    mutation(true,table,LUAU_INSN_AUX_A(aux),LUAU_INSN_AUX_B(aux));
                else if(a==LBF_RAWSET||a==LBF_TABLE_CLEAR||a==LBF_TABLE_INSERT)
                    mutation(a==LBF_RAWSET,table,base+2,base+3);
            }
            erase(base,base+1);
            return;
        }
        if(op==LOP_CALL||op==LOP_CALLFB){
            if(a<live&&isLfunction(f->base+a)){
                frame.call=a;frame.continuation=pc+Luau::getOpLength(op);
                frame.results=c?c-1:256-a;
                int n=std::min({b?b-1:live-a-1,live-a-1,int(clvalue(f->base+a)->l.p->numparams)});
                for(int j=0;j<n;++j)
                    if(ttisnil(f->base+a+1+j)&&regs.count(a+1+j))
                        frame.arguments[j]=regs.at(a+1+j);
            }
            if(a<live&&iscfunction(f->base+a)){
                auto fn=clvalue(f->base+a)->c.f;
                if(fn==rawWrite||fn==clearFn||fn==removeFn||fn==insertFn)
                    mutation(fn==rawWrite,a+1,a+2,a+3);
                if(fn==moveFn)mutation(false,(b==6||(!b&&live>a+5))?a+5:a+1,0,0);
            }
            if(a<live&&ttisnil(f->base+a)&&regs.count(a)){
                attempt=regs.at(a);failed=tick;
            }
            erase(a,256);
            // A nested call can replace an open upvalue in the caller.
            for(auto u=L->openupval;u&&u->v>=f->base;u=u->u.open.threadnext){
                int r=int(u->v-f->base);
                if(r<a)erase(r,r+1);
            }
            return;
        }
        if(op==LOP_RETURN){
            if(direct){
                auto& caller=parent->second;
                int n=std::min({b?b-1:live-a,live-a,caller.results});
                for(int j=0;j<n;++j)
                    if(ttisnil(f->base+a+j)&&regs.count(a+j))
                        caller.regs[caller.call+j]=regs.at(a+j);
            }
            frames.erase(depth);return;
        }
        if(op==LOP_SETLIST){
            if(a<live&&ttistable(f->base+a)){
                auto id=reinterpret_cast<uintptr_t>(hvalue(f->base+a));
                int n=std::min(c?c-1:live-b,live-b);
                if(n>64)cells.erase(id);
                else for(int j=0;j<n;++j)
                    store(id,"n"+std::to_string(aux+j),f->base+b+j,b+j,frame,tick);
            }
            return;
        }
        if(op==LOP_MOVE){
            if(a==b)return;
            erase(a,a+1);
            if(b<live&&ttisnil(f->base+b)&&regs.count(b))regs[a]=regs.at(b);
            return;
        }
        if(op==LOP_GETGLOBAL||op==LOP_GETIMPORT){
            erase(a,a+1);
            if(op==LOP_GETIMPORT&&aux>>30!=1)return;
            auto name=keyName(constant(op==LOP_GETGLOBAL?aux:(aux>>20)&1023));
            if(!name.empty())regs[a]={{name,tick,0,true}};
            return;
        }
        if(op>=LOP_GETTABLE&&op<=LOP_SETTABLEN){
            bool read=op==LOP_GETTABLE||op==LOP_GETTABLEKS||op==LOP_GETTABLEN;
            auto key=(op==LOP_GETTABLEKS||op==LOP_SETTABLEKS)?constant(aux):
                     (op==LOP_GETTABLE||op==LOP_SETTABLE)&&c<live?f->base+c:nullptr;
            Path result;
            if(b<live&&ttistable(f->base+b)){
                auto table=hvalue(f->base+b);
                auto name=keyName(key);
                auto id=reinterpret_cast<uintptr_t>(table);
                auto index=(op==LOP_GETTABLEN||op==LOP_SETTABLEN)?"n"+std::to_string(c+1):keyOf(key);
                if(!table->metatable){
                    if(!read&&a<live)store(id,index,f->base+a,a,frame,tick);
                    else if(read&&cells.count(id)&&cells.at(id).count(index))
                        result=cells.at(id).at(index);
                }else cells.erase(id);
                if(read&&result.empty()&&!name.empty()){
                    bool global=table==L->gt||table==ci_func(f)->env;
                    string base;
                    if(!global)for(int j=0;j<std::min(256,p->sizelocvars);++j){
                        const auto& l=p->locvars[j];
                        if(l.reg!=b||pc<l.startpc||pc>=l.endpc||!l.varname||l.varname->len>64)continue;
                        string_view text(getstr(l.varname),l.varname->len);
                        if(identifier(text))base=string(text);
                        break;
                    }
                    result={{name,tick,0,global,base}};
                }
            }
            if(read){
                erase(a,a+1);
                if(!result.empty())regs[a]=std::move(result);
            }
            return;
        }
        if((op>=LOP_JUMP&&op<=LOP_JUMPIFNOTLT)||op==LOP_JUMPX||
           (op>=LOP_JUMPXEQKNIL&&op<=LOP_JUMPXEQKS)||op==LOP_CLOSEUPVALS||
           op==LOP_NOP||op==LOP_COVERAGE||op==LOP_CAPTURE)return;
        if((op>=LOP_LOADNIL&&op<=LOP_LOADK)||op==LOP_GETUPVAL||
           (op>=LOP_ADD&&op<=LOP_DUPTABLE)||op==LOP_NEWCLOSURE||op==LOP_DUPCLOSURE||
           op==LOP_LOADKX||op==LOP_IDIV||op==LOP_IDIVK||op==LOP_SUBRK||op==LOP_DIVRK)
            erase(a,a+1);
        else if(op==LOP_GETVARARGS||op==LOP_NAMECALL)erase(a,256);
        else erase(0,256);
    }
    string report(size_t tick)const{
        if(!failed||failed!=tick||attempt.empty())return {};
        string out=",\"nil_origins\":[";
        for(const auto& x:attempt){
            if(&x!=&attempt.front())out+=",";
            out+="{\"key\":"+quote(x.key,true)+",\"read\":"+std::to_string(x.read)+
                 ",\"write\":"+std::to_string(x.write)+",\"global\":"+(x.global?"true":"false")+
                 (x.base.empty()?string():",\"base\":"+quote(x.base,true))+"}";
        }
        return out+"]";
    }
};
