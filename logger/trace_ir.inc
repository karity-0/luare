// Snapshot immutable instruction operands before execution (including local
// chunks). Coverage is indexed by function and original word offset. A
// snapshot never retains a VM pointer, a guest stack or an execution list.
struct InstructionIndex {
    struct Count { uint32_t hits=0, first=0; };
    struct Entry { unsigned offset=0, words=0; };
    std::vector<Entry> functions;
    std::vector<Count> counts;
    string body;
    unsigned sites=0,words=0,protos=0;
    const char* failure=nullptr;
    static constexpr unsigned maxWords=4*MiB, maxBytes=24*MiB;

    static void put(string& out,unsigned n){
        while(n>=128){out+=char(n|128);n>>=7;}
        out+=char(n);
    }
    static void word(string& out,uint32_t w){
        for(int i=0;i<4;i++,w>>=8)out+=char(w);
    }
    void number(unsigned n){put(body,n);}
    void name(TString* t){
        if(!t){number(0);return;}
        if(t->len>maxBytes||body.size()+t->len>maxBytes){failure="metadata";return;}
        number(unsigned(t->len)+1);
        body.append(getstr(t),t->len);
    }
    void capture(const Proto* p){
        if(failure)return;
        unsigned id=p->bytecodeid;
        if(id>=1048576||unsigned(p->sizecode)>maxWords-words||body.size()>maxBytes){
            failure="index capacity";return;
        }
        if(functions.size()<=id)functions.resize(id+1);
        if(functions[id].words)return;
        ++protos;
        functions[id]={words,unsigned(p->sizecode)};
        words+=p->sizecode;
        number(id);number(p->sizecode);number(p->numparams);number(p->is_vararg);
        number(p->maxstacksize);number(p->linedefined);name(p->debugname);
        number(p->sizep);
        for(int i=0;i<p->sizep;i++)number(p->p[i]->bytecodeid);
        number(p->sizeupvalues);
        for(int i=0;i<p->sizeupvalues&&!failure;i++)name(p->upvalues[i]);
        number(p->sizelocvars);
        for(int i=0;i<p->sizelocvars&&!failure;i++){
            auto& l=p->locvars[i];
            number(l.reg);number(l.startpc);number(l.endpc);name(l.varname);
        }
        number(p->sizek);
        for(int i=0;i<p->sizek&&!failure;i++){
            auto k=p->k+i;
            if(ttisnil(k))number(0);
            else if(ttisboolean(k))number(bvalue(k)?2:1);
            else if(ttisnumber(k)){
                number(3);double value=nvalue(k);uint64_t bits;
                std::memcpy(&bits,&value,sizeof(bits));
                word(body,uint32_t(bits));word(body,uint32_t(bits>>32));
            }else if(ttisstring(k)){number(4);name(tsvalue(k));}
            else if(isLfunction(k)){number(5);number(clvalue(k)->l.p->bytecodeid);}
            else {number(6);number(ttype(k));} // opaque runtime objects
            if(body.size()>maxBytes)failure="constant pool";
        }
        if(failure)return;
        unsigned line=0;
        for(int pc=0;pc<p->sizecode;){
            auto w=p->code[pc];
            auto op=LuauOpcode(LUAU_INSN_OP(w));
            const int n=Luau::getOpLength(op);
            if(n<1||n>2||pc+n>p->sizecode||body.size()+14>maxBytes){failure="instruction capacity";return;}
            unsigned at=luaG_getline(const_cast<Proto*>(p),pc);
            unsigned diff=at-line;
            number((diff<<1)^(0u-(diff>>31)));
            line=at;
            word(body,w);
            if(n==2)word(body,p->code[pc+1]);
            pc+=n;++sites;
        }
        for(int i=0;i<p->sizep&&!failure;i++)capture(p->p[i]);
    }
    void add(const Proto* root){
        if(failure)return;
        capture(root);
        if(!failure)counts.resize(words);
        else {string().swap(body);std::vector<Count>().swap(counts);}
    }
    void visit(int id,int pc,int before,unsigned hits=1){
        if(failure)return;
        if(unsigned(id)>=functions.size()||unsigned(pc)>=functions[id].words){
            failure="site mismatch";return;
        }
        auto& value=counts[functions[id].offset+pc];
        if(!value.hits)value.first=before;
        value.hits+=hits;
    }
    // Byte runs and back references are confined to the data stream. The
    // decoder checks both the expanded length and each reference distance.
    static string compress(const string& src,size_t limit){
        string out;
        std::vector<unsigned> last(65536);
        size_t base=0,i=0;
        auto flush=[&](){
            while(base<i){
                size_t n=std::min<size_t>(128,i-base);
                out+=char(n-1);out.append(src,base,n);base+=n;
            }
        };
        while(i+4<=src.size()){
            if(out.size()>limit)return {};
            uint32_t key;
            std::memcpy(&key,src.data()+i,4);
            auto& slot=last[(key*2654435761u)>>16];
            unsigned prev=slot;slot=unsigned(i+1);
            if(!prev||i-(prev-1)>65535||std::memcmp(src.data()+prev-1,src.data()+i,4)){
                if(++i-base>=128)flush();
                continue;
            }
            flush();
            size_t length=4,dist=i-(prev-1);
            while(i+length<src.size()&&src[i+length]==src[i+length-dist])++length;
            out+=char(128+std::min<size_t>(127,length-4));
            if(length>=131)put(out,unsigned(length-131));
            out+=char(dist);out+=char(dist>>8);
            i+=length;base=i;
        }
        i=src.size();flush();
        return out.size()<=limit?out:string{};
    }
    static void base64(string& out,const string& in){
        static constexpr char tab[]="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        unsigned bits=0,count=0;
        for(unsigned char c:in){
            bits=(bits<<8)|c;count+=8;
            while(count>=6){count-=6;out+=tab[(bits>>count)&63];}
        }
        if(count)out+=tab[(bits<<(6-count))&63];
    }
    static const char* opcode(int op){
        switch(op){
#define OP(n) case LOP_##n:return #n;

            OP(NOP) OP(BREAK) OP(LOADNIL) OP(LOADB) OP(LOADN) OP(LOADK)
            OP(MOVE) OP(GETGLOBAL) OP(SETGLOBAL) OP(GETUPVAL) OP(SETUPVAL) OP(CLOSEUPVALS)
            OP(GETIMPORT) OP(GETTABLE) OP(SETTABLE) OP(GETTABLEKS) OP(SETTABLEKS) OP(GETTABLEN)
            OP(SETTABLEN) OP(NEWCLOSURE) OP(NAMECALL) OP(CALL) OP(RETURN) OP(JUMP)
            OP(JUMPBACK) OP(JUMPIF) OP(JUMPIFNOT) OP(JUMPIFEQ) OP(JUMPIFLE) OP(JUMPIFLT)
            OP(JUMPIFNOTEQ) OP(JUMPIFNOTLE) OP(JUMPIFNOTLT) OP(ADD) OP(SUB) OP(MUL)
            OP(DIV) OP(MOD) OP(POW) OP(ADDK) OP(SUBK) OP(MULK)
            OP(DIVK) OP(MODK) OP(POWK) OP(AND) OP(OR) OP(ANDK)
            OP(ORK) OP(CONCAT) OP(NOT) OP(MINUS) OP(LENGTH) OP(NEWTABLE)
            OP(DUPTABLE) OP(SETLIST) OP(FORNPREP) OP(FORNLOOP) OP(FORGLOOP) OP(FORGPREP_INEXT)
            OP(FASTCALL3) OP(FORGPREP_NEXT) OP(NATIVECALL) OP(GETVARARGS) OP(DUPCLOSURE) OP(PREPVARARGS)
            OP(LOADKX) OP(JUMPX) OP(FASTCALL) OP(COVERAGE) OP(CAPTURE) OP(SUBRK)
            OP(DIVRK) OP(FASTCALL1) OP(FASTCALL2) OP(FASTCALL2K) OP(FORGPREP) OP(JUMPXEQKNIL)
            OP(JUMPXEQKB) OP(JUMPXEQKN) OP(JUMPXEQKS) OP(IDIV) OP(IDIVK) OP(GETUDATAKS)
            OP(SETUDATAKS) OP(NAMECALLUDATA) OP(NEWCLASSMEMBER) OP(CALLFB) OP(CMPPROTO) OP(FASTPCALL)
            OP(NEWCLASS) OP(CONSTRUCT) OP(FINCONSTRUCT) OP(GETPRIVATEFIELD) OP(SETPRIVATEFIELD)
#undef OP
            default:return "?";
        }
    }
    string report(int root,size_t budget) const {
        using std::to_string;
        auto omitted=[](const char* why){return string(",\"ir_index_omitted\":\"")+why+"\"";};
        if(failure)return omitted(failure);
        if(!sites||budget<8192)return omitted("report capacity");
        size_t maxPacked=(budget-8192)*3/4;
        auto packed=compress(body,maxPacked);
        if(packed.empty())return omitted("report capacity");
        string coverage;
        for(size_t i=0;i<counts.size();){
            const auto& v=counts[i];size_t end=i+1;
            while(end<counts.size()&&counts[end].hits==v.hits&&counts[end].first==v.first)++end;
            put(coverage,unsigned(end-i));put(coverage,v.hits);
            if(v.hits)put(coverage,v.first);
            i=end;
            if(coverage.size()>maxBytes)return omitted("coverage capacity");
        }
        auto visits=compress(coverage,maxPacked-packed.size());
        if(visits.empty())return omitted("report capacity");
        string out=",\"ir_index\":{\"version\":1,\"root\":"+to_string(root)+
            ",\"functions\":"+to_string(protos)+",\"words\":"+to_string(words)+
            ",\"sites\":"+to_string(sites)+",\"bytes\":"+to_string(body.size())+
            ",\"coverageBytes\":"+to_string(coverage.size())+",\"ops\":[";
        for(int i=0;i<LOP__COUNT;i++){
            if(i)out+=',';
            out+="[\"";out+=opcode(i);out+="\","+to_string(Luau::getOpLength(LuauOpcode(i)))+"]";
        }
        out+="],\"code\":\"";base64(out,packed);
        out+="\",\"visits\":\"";base64(out,visits);
        return out+"\"}";
    }
};

// Dense reports for small chunks. Large reports include a compact index and a bounded preview.
// Static operands never count as visits.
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
        int params=0;
        bool seen=false, vararg=false;
    };
    InstructionIndex index;
    std::vector<Function> functions;
    int root=-1, words=0;
    size_t bytes=0;
    bool enabled=false,needsPool=false;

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
        f.params=p->numparams;f.vararg=p->is_vararg;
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
            // CAPTURE is consumed by NEWCLOSURE and has no separate hit.
            // Zero denotes an older report without a binding descriptor.
            if(op==LOP_CAPTURE){
                x.target=1+256*LUAU_INSN_A(w)+LUAU_INSN_B(w);
                x.edge="capture";
            }
            pc=x.end;
        }
        for(int i=0;i<p->sizep;i++)if(!add(p->p[i],depth+1))return false;
        return true;
    }
    // A fault in an oversized chunk admits a bounded page of bytecode.
    // Pages own their decoded data. No Proto is dereferenced at report time.
    static constexpr int width=64, capacity=48;
    // Copy operands, never guest pointers. Formatting a page that is later
    // evicted can cost more than the guest loop itself.
    struct Operands {
        const char* tag=nullptr;
        unsigned word=0,aux=0;
        int d=0,line=0;
        double number=0;
        bool numeric=false,quoted=false;
        string format(const string& raw,bool include=true) const {
            using std::to_string;
            if(!tag)return raw;
            string value="null";
            if(include&&numeric){
                char buf[64];auto r=std::to_chars(buf,buf+sizeof(buf),number);
                if(r.ec==std::errc())value.assign(buf,r.ptr);
            }else if(include&&quoted)value=quote(quote(raw,false),true);
            return string(",\"")+tag+"\","+to_string(LUAU_INSN_A(word))+","+to_string(LUAU_INSN_B(word))+","+
                to_string(LUAU_INSN_C(word))+","+to_string(d)+","+to_string(aux)+","+value+","+to_string(line);
        }
    };
    struct Page {
        int proto=-1, base=0, size=0, params=0;
        bool vararg=false;
        unsigned heat=0, peak=0;
        bool retained=false;
        size_t payload=0;
        std::array<Site,width> sites;
        std::array<Operands,width> operands;
    };
    std::vector<Page> pages;
    std::unordered_map<uint64_t,int> directory;
    int last=-1, hand=4;
    // Separate queues prevent a one-pass tail from expelling every loop
    // or effect, without pinning the entire working set of an interpreter.
    std::array<int,8> hot{{-1,-1,-1,-1,-1,-1,-1,-1}};
    std::array<int,4> effects{{-1,-1,-1,-1}};
    unsigned effectCursor=0;
    void keepLoop(Page& w,unsigned hits){
        if(hits<=w.peak)return;
        w.peak=hits;
        if(hits<4||last<4||w.retained||(hits&(hits-1)))return;
        int* target=&hot[0];
        for(int& i:hot){
            if(i<0){target=&i;break;}
            if(pages[i].peak<pages[*target].peak)target=&i;
        }
        if(*target>=0){
            if(pages[*target].peak>=hits)return;
            pages[*target].retained=false;
        }
        *target=last;w.retained=true;
    }
    void keepEffect(){
        if(last<4||pages[last].retained)return;
        int& slot=effects[effectCursor++%effects.size()];
        if(slot>=0)pages[slot].retained=false;
        pages[last].retained=true;slot=last;
    }
    size_t evictions=0, omitted=0;
    bool planned=false;
    const char* reason=nullptr;

    static uint64_t pageKey(int id,int base){
        return (uint64_t(unsigned(id))<<32)|unsigned(base);
    }
    Page& page(int id,int pc,int size){
        const int base=pc-pc%width;
        if(last>=0 && pages[last].proto==id && pages[last].base==base)return pages[last];
        auto it=directory.find(pageKey(id,base));
        if(it!=directory.end())return pages[last=it->second];
        if(pages.size()<capacity){
            last=int(pages.size());
            pages.emplace_back();
        }else{
            // Keep entry pages. Give frequently visited pages a second
            // chance, while always admitting the current execution frontier.
            for(;;){
                last=hand;
                if(++hand==capacity)hand=4;
                if(pages[last].retained)continue;
                if(!pages[last].heat)break;
                pages[last].heat>>=2;
            }
            auto& old=pages[last];
            directory.erase(pageKey(old.proto,old.base));
            old=Page{};
            ++evictions;
        }
        auto& result=pages[last];
        result.proto=id;result.base=base;result.size=size;
        directory.emplace(pageKey(id,base),last);
        return result;
    }
    void windowed(const char* why){
        reason=why;
        enabled=true;
        pages.reserve(capacity);
        // Transitioning after a late payload overflow must not erase all
        // earlier visits. Move owned strings, including hits on older frames.
        for(size_t id=0;id<functions.size();++id){
            auto& sites=functions[id].sites;
            for(size_t i=0;i<sites.size();++i)if(sites[i].hits && !sites[i].data.empty()){
                index.visit(int(id),int(i),sites[i].before,sites[i].hits);
                auto& w=page(int(id),int(i),int(sites.size()));
                w.params=functions[id].params;w.vararg=functions[id].vararg;
                if(w.payload+sites[i].data.size()>3072){++omitted;continue;}
                w.payload+=sites[i].data.size();
                w.sites[i%width]=std::move(sites[i]);
            }
        }
        functions.clear();
    }
    void recordPage(const Proto* p,int pc,int before){
        if(unsigned(pc)>=unsigned(p->sizecode))return;
        auto& w=page(p->bytecodeid,pc,p->sizecode);
        w.params=p->numparams;w.vararg=p->is_vararg;
        w.heat=std::min(w.heat+1,255u);
        auto& current=w.sites[pc-w.base];
        if(current.hits++){
            keepLoop(w,unsigned(current.hits));
            return;
        }
        current.before=before;
        // Start at a known instruction boundary. The first word of an
        // aligned page might be AUX, so never scan backwards from a miss.
        const int stop=std::min(w.base+width,w.size);
        for(int i=pc;i<stop;){
            auto& x=w.sites[i-w.base];
            if(x.end)break;
            auto code=p->code[i];
            auto op=LuauOpcode(LUAU_INSN_OP(code));
            x.end=i+Luau::getOpLength(op);
            if(x.end<=i||x.end>w.size){x.end=0;++omitted;break;}
            if(op==LOP_CAPTURE){
                x.data=",\"capture\","+std::to_string(1+256*LUAU_INSN_A(code)+LUAU_INSN_B(code));
            }else if(op!=LOP_PREPVARARGS){
                auto& args=w.operands[i-w.base];
                decode(p,i,x,&args);
                if(args.quoted){
                    if(w.payload+x.data.size()>3072){
                        x.data.clear();args.quoted=false;++omitted;
                    }else w.payload+=x.data.size();
                }
            }
            if(!planned)break;
            i=x.end;
        }
    }
    string pageReport() const {
        using std::to_string;
        if(!reason||pages.empty())return {};
        size_t dropped=omitted;
        string out=",\"ir_windows\":{\"version\":1,\"partial\":true,\"root\":"+to_string(root)+
          ",\"reason\":\""+reason+"\",\"evictions\":"+to_string(evictions)+
          ",\"pages\":[";
        bool comma=false;
        for(const auto& w:pages){
            string ops;
            size_t payload=0;
            for(int i=0;i<width;++i){
                const auto& x=w.sites[i];
                const auto& args=w.operands[i];
                if(!x.end||(!args.tag&&x.data.empty()))continue;
                auto encoded=args.format(x.data);
                if(args.quoted&&(encoded.size()>512||payload+encoded.size()>3072)){
                    encoded=args.format(x.data,false);++dropped;
                }
                if(payload+encoded.size()>3072){++dropped;continue;}
                payload+=encoded.size();
                if(!ops.empty())ops+=",";
                ops+="["+to_string(w.base+i)+","+to_string(x.end)+","+to_string(x.hits)+","+
                    to_string(x.hits?x.before:-1)+encoded+"]";
            }
            if(ops.empty())continue;
            if(comma)out+=",";
            comma=true;
            out+="{\"proto\":"+to_string(w.proto)+",\"base\":"+to_string(w.base)+
                ",\"words\":"+to_string(w.size)+",\"params\":"+to_string(w.params)+
                ",\"vararg\":"+(w.vararg?"true":"false")+",\"ops\":["+ops+"]}";
        }
        return out+"],\"omitted\":"+to_string(dropped)+"}";
    }
    void prepare(const Proto* p,bool plan){
        planned=plan;
        root=p->bytecodeid;
        index.add(p);
        if(unsigned(root)>=128 || p->sizecode>8192){
            windowed(unsigned(root)>=128?"prototype budget":"word budget");return;
        }
        functions.resize(root+1);
        enabled=add(p,0);
        if(!enabled)windowed("aggregate budget");
    }
    void append(const Proto* p,int end){
        if(!enabled)return;
        index.add(p);
        if(reason)return;
        if(end>128){windowed("prototype budget");return;}
        size_t old=functions.size(),oldBytes=bytes;
        int oldWords=words;
        functions.resize(end);
        if(!add(p,0)){
            functions.resize(old);
            words=oldWords;bytes=oldBytes;
            windowed("nested budget");
        }
    }
    void visit(const Proto* p,int pc,int before){
        using std::to_string;
        if(reason){
            index.visit(p->bytecodeid,pc,before);
            recordPage(p,pc,before);
            return;
        }
        if(unsigned(p->bytecodeid)>=functions.size())return;
        auto& f=functions[p->bytecodeid];
        if(f.identity!=p || unsigned(pc)>=f.sites.size()){enabled=false;return;}
        auto& x=f.sites[pc];
        if(x.hits++)return;
        f.seen=true;
        x.before=before;
        decode(p,pc,x);
        if(!enabled)windowed("operand budget");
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
    void decode(const Proto* p,int pc,Site& x,Operands* pending=nullptr){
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
        Operands local;
        auto& args=pending?*pending:local;
        args.tag=tag;args.word=w;args.aux=aux;args.d=d;
        args.line=luaG_getline(const_cast<Proto*>(p),pc);
        if(k>=0 && k<p->sizek){
            const auto* v=p->k+k;
            if(ttisnumber(v) && std::isfinite(nvalue(v))){
                args.numeric=true;args.number=nvalue(v);
            }else if(ttisstring(v)){
                auto t=tsvalue(v);
                if(t->len<=(pending?512u:2048u)){
                    x.data.assign(getstr(t),t->len);args.quoted=true;
                }else if(pending)++omitted;
                else needsPool=true;
            }
        }
        if(pending)return;
        x.data=args.format(x.data);
        bytes+=x.data.size();
        if(bytes>262144)enabled=false;
    }
    string archive(size_t used) {
        if(!reason){
            if(!needsPool)return {};
            // Long strings are absent from the inline preview. Preserve the
            // original pool and the dense visit counts at terminal export.
            std::fill(index.counts.begin(),index.counts.end(),InstructionIndex::Count{});
            for(size_t id=0;id<functions.size();++id){
                const auto& sites=functions[id].sites;
                for(size_t i=0;i<sites.size();++i)if(sites[i].hits)
                    index.visit(int(id),int(i),sites[i].before,sites[i].hits);
            }
        }
        constexpr size_t budget=16*MiB-128*1024;
        return index.report(root,used<budget?budget-used:0);
    }
    string report(bool plan=false) const {
        using std::to_string;
        if(reason)return pageReport();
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
