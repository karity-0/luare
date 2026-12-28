// Bounded, per-entry-chunk instruction coverage. Only visited instructions
// expose operands. Unvisited control edges delimit holes in the CFG.
string quote(string_view,bool);
struct TraceProgram {
    struct Site {
        int hits=0, before=0;
        string data;
        int end=0, target=-1;
        const char* edge="";
    };
    struct Function {
        const Proto* identity=nullptr;
        std::vector<Site> sites;
        string header;
        bool seen=false;
    };
    std::vector<Function> functions;
    int root=-1, words=0;
    size_t bytes=0;
    bool enabled=false;

    static string name(TString* t){
        return t && t->len<=64 ? quote(string_view(getstr(t),t->len),true) : "null";
    }
    bool add(const Proto* p,int depth){
        using std::to_string;
        if(depth>32 || unsigned(p->bytecodeid)>=functions.size() || p->sizelocvars>512 ||
           p->sizep>128 || p->sizecode>8192-words)return false;
        auto& f=functions[p->bytecodeid];
        if(f.identity)return f.identity==p;
        f.identity=p;words+=p->sizecode;
        f.sites.resize(p->sizecode);
        f.header="{\"id\":"+to_string(p->bytecodeid)+",\"params\":"+to_string(p->numparams)+
            ",\"vararg\":"+(p->is_vararg?"true":"false")+",\"locals\":[";
        for(int i=0;i<p->sizelocvars;i++){
            const auto& l=p->locvars[i];
            if(i)f.header+=",";
            f.header+="["+to_string(l.reg)+","+to_string(l.startpc)+","+to_string(l.endpc)+","+name(l.varname)+"]";
        }
        f.header+="],\"up\":[";
        for(int i=0;i<p->sizeupvalues;i++){
            if(i)f.header+=",";
            f.header+=name(p->upvalues[i]);
        }
        f.header+="],\"ops\":[";
        bytes+=f.header.size();
        if(bytes>131072)return false;
        for(int pc=0;pc<p->sizecode;){
            auto w=p->code[pc];
            auto op=LuauOpcode(LUAU_INSN_OP(w));
            auto& x=f.sites[pc];
            x.end=pc+Luau::getOpLength(op);
            if(x.end<=pc || x.end>p->sizecode)return false;
            if(op==LOP_JUMP || op==LOP_JUMPBACK || op==LOP_FORNLOOP || op==LOP_FORGLOOP){
                x.target=pc+1+LUAU_INSN_D(w);
                x.edge=op==LOP_JUMP?"jump":op==LOP_JUMPBACK?"back":"loop";
            }
            if(op==LOP_CAPTURE){x.target=0;x.edge="capture";}
            pc=x.end;
        }
        for(int i=0;i<p->sizep;i++)if(!add(p->p[i],depth+1))return false;
        return true;
    }
    void prepare(const Proto* p){
        root=p->bytecodeid;
        if(unsigned(root)>=128 || p->sizecode>8192)return;
        functions.resize(root+1);
        enabled=add(p,0);
        if(!enabled)functions.clear();
    }
    void append(const Proto* p,int end){
        if(end>128 || !enabled)return;
        size_t old=functions.size(),oldBytes=bytes;
        int oldWords=words;
        functions.resize(end);
        if(!add(p,0)){
            functions.resize(old);
            words=oldWords;bytes=oldBytes;
        }
    }
    void visit(const Proto* p,int pc,int before){
        using std::to_string;
        // A large nested chunk may not fit the optional IR. Preserve the
        // existing entry coverage and keep recording ordinary effects.
        if(unsigned(p->bytecodeid)>=functions.size())return;
        auto& f=functions[p->bytecodeid];
        if(f.identity!=p || unsigned(pc)>=f.sites.size()){enabled=false;return;}
        auto& x=f.sites[pc];
        if(x.hits++)return;
        f.seen=true;
        x.before=before;
        decode(p,pc,x);
    }
    // Separate pre-execution snapshot. Do not count a visit, read stack
    // values or retain prototype pointers after the guest starts.
    string staticPlan() {
        if(!enabled)return {};
        for(auto& f:functions){
            if(!f.identity)continue;
            for(size_t pc=0;pc<f.sites.size();){
                auto& x=f.sites[pc];
                int op=LUAU_INSN_OP(f.identity->code[pc]);
                if(op!=LOP_PREPVARARGS&&op!=LOP_CAPTURE)decode(f.identity,int(pc),x);
                if(!enabled)return {};
                pc=x.end;
            }
        }
        return report(true);
    }
    void decode(const Proto* p,int pc,Site& x){
        using std::to_string;
        auto w=p->code[pc];
        auto op=LuauOpcode(LUAU_INSN_OP(w));
        unsigned aux=x.end>pc+1?p->code[pc+1]:0;
        int d=LUAU_INSN_D(w), k=-1;
        const char* tag="?";
#define IR_OP(n) case LOP_##n: tag=#n; break
        switch(op){
            IR_OP(LOADNIL);IR_OP(LOADN);IR_OP(LOADB);IR_OP(MOVE);IR_OP(GETUPVAL);IR_OP(SETUPVAL);
            IR_OP(GETTABLE);IR_OP(SETTABLE);IR_OP(GETTABLEN);IR_OP(SETTABLEN);
            IR_OP(ADD);IR_OP(SUB);IR_OP(MUL);IR_OP(DIV);IR_OP(IDIV);IR_OP(POW);IR_OP(MOD);
            IR_OP(MINUS);IR_OP(LENGTH);IR_OP(NOT);IR_OP(CONCAT);IR_OP(AND);IR_OP(OR);
            IR_OP(CALL);IR_OP(CALLFB);IR_OP(RETURN);IR_OP(GETVARARGS);IR_OP(CAPTURE);IR_OP(CLOSEUPVALS);
            IR_OP(NEWTABLE);IR_OP(DUPTABLE);IR_OP(SETLIST);IR_OP(JUMP);IR_OP(JUMPBACK);IR_OP(JUMPIF);IR_OP(JUMPIFNOT);
            IR_OP(JUMPIFEQ);IR_OP(JUMPIFNOTEQ);IR_OP(JUMPIFLE);IR_OP(JUMPIFNOTLE);IR_OP(JUMPIFLT);IR_OP(JUMPIFNOTLT);
            IR_OP(FORNPREP);IR_OP(FORNLOOP);IR_OP(FORGLOOP);IR_OP(FORGPREP);IR_OP(FORGPREP_NEXT);IR_OP(FORGPREP_INEXT);
            case LOP_NEWCLOSURE: if(d>=0 && d<p->sizep)d=p->p[d]->bytecodeid;tag="CLOSURE";break;
#define IR_K(n,index) case LOP_##n: tag=#n;k=index;break
            IR_K(LOADK,d);IR_K(GETGLOBAL,aux);IR_K(SETGLOBAL,aux);IR_K(GETTABLEKS,aux);
            IR_K(SETTABLEKS,aux);IR_K(NAMECALL,aux);
            IR_K(ADDK,LUAU_INSN_C(w));IR_K(SUBK,LUAU_INSN_C(w));IR_K(MULK,LUAU_INSN_C(w));
            IR_K(DIVK,LUAU_INSN_C(w));IR_K(MODK,LUAU_INSN_C(w));IR_K(POWK,LUAU_INSN_C(w));IR_K(IDIVK,LUAU_INSN_C(w));
            default:break;
        }
#undef IR_K
#undef IR_OP
        string value="null";
        if(k>=0 && k<p->sizek){
            const auto* v=p->k+k;
            if(ttisnumber(v) && std::isfinite(nvalue(v))){
                char buf[64];auto r=std::to_chars(buf,buf+sizeof(buf),nvalue(v));
                if(r.ec==std::errc())value=string(buf,r.ptr);
            }else if(ttisstring(v) && tsvalue(v)->len<=2048){
                auto t=tsvalue(v);
                value=quote(quote(string_view(getstr(t),t->len),false),true);
            }
        }
        x.data=string(",\"")+tag+"\","+to_string(LUAU_INSN_A(w))+","+to_string(LUAU_INSN_B(w))+","+
            to_string(LUAU_INSN_C(w))+","+to_string(d)+","+to_string(aux)+","+value+","+to_string(luaG_getline(const_cast<Proto*>(p),pc));
        bytes+=x.data.size();
        if(bytes>262144)enabled=false;
    }
    string report(bool plan=false) const {
        using std::to_string;
        if(!enabled)return {};
        string out=string(plan?",\"static_ir\":":",\"trace_ir\":")+"{\"version\":1,\"root\":"+to_string(root)+",\"functions\":[";
        bool comma=false;
        for(auto& f:functions){
            if(plan?!f.identity:!f.seen)continue;
            if(comma)out+=",";
            comma=true;
            out+=f.header;
            for(size_t pc=0;pc<f.sites.size();){
                auto& x=f.sites[pc];
                if(pc)out+=",";
                out+="["+to_string(pc)+","+to_string(x.end)+","+to_string(x.hits)+","+to_string(x.before);
                if(x.hits||(plan&&!x.data.empty()))out+=x.data;
                else if(x.target>=0)out+=",\""+string(x.edge)+"\","+to_string(x.target);
                out+="]";
                pc=x.end;
            }
            out+="]}";
        }
        return out+"]}";
    }
};
