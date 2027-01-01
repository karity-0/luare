// At a replay limit, follow at most one short cycle in a paused Luau frame.
// This says nothing about errors, cancellation or a caller that catches them.
// Never change execution or emit local values. Unknown operations fail closed.
string replayCycle(lua_State* L,bool beforeInstruction) {
    using std::to_string;
    if(!L)return {};
    int budget=65536;
    for(int depth=0;depth<32 && depth<lua_stackdepth(L);++depth){
        auto ci=L->ci-depth;
        if(!isLua(ci)||!ci->p||!ci->savedpc||(!depth&&!beforeInstruction))continue;
        const auto* p=ci->p;
        int start=int(ci->savedpc-p->code)-1;
        if(start<0||start>=p->sizecode)continue;
        // Only a real CALL suspends the parent at its instruction word.
        if(depth && (LUAU_INSN_OP(p->code[start])!=LOP_CALL ||
            LUAU_INSN_A(p->code[start])>=p->maxstacksize || (ci+1)->func!=ci->base+LUAU_INSN_A(p->code[start])))continue;
        // A saved PC can follow an auxiliary word on a metamethod call.
        int at=0;
        while(at<start && budget>0){
            at+=Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(p->code[at])));
            --budget;
        }
        if(at!=start)continue;
        int pc=start,back=-1,guard=-1,slot=-1,clobber=p->maxstacksize;
        std::array<bool,256> written{};
        for(int n=0;n<64 && pc>=0 && pc<p->sizecode;++n){
            auto word=p->code[pc];
            auto op=LuauOpcode(LUAU_INSN_OP(word));
            int a=LUAU_INSN_A(word),len=Luau::getOpLength(op);
            if(pc+len>p->sizecode)break;
            int next=pc+len;
            if(op==LOP_JUMPBACK){
                if(back>=0)break;
                back=pc;
                next=Luau::getJumpTarget(word,pc);
            }else if(op==LOP_JUMPIFNOTEQ){
                if(guard>=0||LUAU_INSN_AUX_A(p->code[pc+1])!=a)break;
                guard=pc;
                slot=a;
            }else if(op==LOP_CALL){
                clobber=std::min(clobber,a);
            }else if(op==LOP_ADDK||op==LOP_SUBK){
                // Adding a finite constant preserves a non-NaN number, even
                // on overflow. Never assume x == x for arbitrary Lua values.
                int k=LUAU_INSN_C(word);
                if(LUAU_INSN_B(word)!=a||k>=p->sizek||!ttisnumber(p->k+k)||
                   !std::isfinite(nvalue(p->k+k)))written[a]=true;
            }else if(op==LOP_MOVE||op==LOP_LOADK||op==LOP_LOADN||op==LOP_LOADNIL||
                     op==LOP_GETUPVAL||op==LOP_GETIMPORT||op==LOP_GETGLOBAL||op==LOP_GETTABLEKS){
                written[a]=true;
            }else break;
            pc=next;
            if(pc!=start)continue;
            if(back<0)break;
            if(slot>=0){
                if(slot>=clobber||written[slot]||ci->base+slot>=L->top)break;
                auto v=ci->base+slot;
                if(!ttisnumber(v)||std::isnan(nvalue(v)))break;
                auto up=L->openupval;
                while(up&&up->v>v&&budget>0){up=up->u.open.threadnext;--budget;}
                if(up&&up->v>=v)break;
            }
            return R"(,"frame_cycle":{"depth":)"+to_string(depth)+R"(,"proto":)"+to_string(p->bytecodeid)+
                R"(,"pc":)"+to_string(start)+R"(,"back":)"+to_string(back)+R"(,"instructions":)"+to_string(n+1)+
                (guard<0?"":R"(,"numeric_self_test":)"+to_string(guard))+"}";
        }
    }
    return {};
}

// Comparison-only sink. Hash length-delimited logical events in order;
// never feed this stream to consumers that expect a complete JSON trace.
namespace replayEvents {
extern "C" {
struct gcry_md_context;
int gcry_md_open(gcry_md_context**,int,unsigned);
unsigned gcry_md_copy(gcry_md_context**,gcry_md_context*);
void gcry_md_write(gcry_md_context*,const void*,size_t);
void gcry_md_reset(gcry_md_context*);
unsigned char* gcry_md_read(gcry_md_context*,int);
void gcry_md_close(gcry_md_context*);
}
struct Sink {
    bool enabled=false,active=false;
    string mainExit,checkpoints;
    int algorithm=0;
    gcry_md_context* stream=nullptr;
    // Separate evidence for compute-heavy traces, independent of the
    // number of VM instructions the two compilers need for the same work.
    // Fixed storage: never retain raw bytes, guest IDs or a write list.
    static constexpr size_t blockSize=16384;
    using Hash=std::array<unsigned char,32>;
    std::vector<Hash> writeBlocks;
    gcry_md_context* writes=nullptr;
    size_t writeCount=0;
    bool clipped=false;
    size_t count=0,effects=0,errors=0,loads=0,bytes=0,inputs=0,waits=0;
    // Count a trailing sequence of resume/wait pairs from one thread.
    // A thread can still compute or mutate internal state between events.
    size_t timerPairs=0;
    uintptr_t timerThread=0;
    bool resumed=false;
    double timerSince=0;
    void noteTimer(string_view kind,uintptr_t thread,double now){
        if(kind=="task_resume"){
            if(resumed || timerThread!=thread)timerPairs=0;
            if(!timerPairs)timerSince=now;
            resumed=true;
            timerThread=thread;
            return;
        }
        if(resumed && thread==timerThread && kind=="task_wait")++timerPairs;
        else timerPairs=0;
        resumed=false;
    }
    ~Sink(){
        if(stream)gcry_md_close(stream);
        if(writes)gcry_md_close(writes);
    }
    bool open(int id,bool longCompute){
        writeBlocks.resize(longCompute ? 2048 : 512);
        algorithm=id;
        return id && gcry_md_open(&stream,id,0)==0 && gcry_md_open(&writes,id,0)==0;
    }
    void integerWrite(uint32_t length,uint32_t offset,uint32_t width,uint32_t value) noexcept {
        if(!active||clipped)return;
        if(writeCount==writeBlocks.size()*blockSize){clipped=true;return;}
        // Fixed-width little-endian record on the isolated x86-64 worker.
        // Signed and unsigned calls writing the same bytes are equivalent.
        uint32_t record[]={length,offset,width,value & (UINT32_MAX>>(32-8*width))};
        gcry_md_write(writes,record,sizeof(record));
        if(++writeCount%blockSize==0){
            const auto* bytes=gcry_md_read(writes,algorithm);
            if(!bytes){clipped=true;writeCount-=blockSize;return;}
            std::memcpy(writeBlocks[writeCount/blockSize-1].data(),bytes,32);
            gcry_md_reset(writes);
        }
    }
    void field(string_view s){
        unsigned char length[4];
        for(int i=0;i<4;++i)length[i]=static_cast<unsigned char>(s.size()>>(8*i));
        gcry_md_write(stream,length,4);
        if(!s.empty())gcry_md_write(stream,s.data(),s.size());
    }
    bool record(string_view kind,string_view code){
        if(count>=1000000 || code.size()>64*MiB-bytes)return false;
        ++count;
        bytes+=code.size();
        effects+=kind=="output" || kind=="read" || kind=="write" || kind=="call" || kind=="blocked";
        errors+=kind=="protected_error";
        loads+=kind=="source_load";
        inputs+=kind=="ui_input";
        waits+=kind=="task_wait";
        field(kind);
        field(code);
        return true;
    }
    static string hex(const unsigned char* data) {
        if(!data)return {};
        constexpr char digits[]="0123456789abcdef";
        string hash;
        for(int i=0;i<32;++i){
            hash+=digits[data[i]>>4];
            hash+=digits[data[i]&15];
        }
        return hash;
    }
    string digest(gcry_md_context* context) const {
        return hex(gcry_md_read(context,algorithm));
    }
    string writeReport() const {
        if(!writeCount&&!clipped)return {};
        string out=R"(,"integer_writes":{"count":)"+std::to_string(writeCount)+
            R"(,"block_size":)"+std::to_string(blockSize)+
            R"(,"clipped":)"+(clipped?"true":"false")+R"(,"blocks":[)";
        for(size_t i=0;i<writeCount/blockSize;++i){
            if(i)out+=',';
            out+="\""+hex(writeBlocks[i].data())+"\"";
        }
        out+="]";
        if(writeCount%blockSize)out+=",\"tail\":\""+digest(writes)+"\"";
        return out+"}";
    }
    // Sample only complete events. Reading a digest finalizes the context,
    // so snapshot a copy and keep the original stream intact. Save early
    // checkpoints for runs that spend most of their time before event 17.
    void checkpoint(){
        if(count>16 && count%16384 && (count>=16384 || (count&(count-1))))return;
        gcry_md_context* copy=nullptr;
        if(gcry_md_copy(&copy,stream)!=0)return;
        string hash=digest(copy);
        gcry_md_close(copy);
        if(hash.empty())return;
        if(!checkpoints.empty())checkpoints+=",";
        checkpoints+="\""+std::to_string(count)+"\":\""+hash+"\"";
    }
    string report() const {
        if(!stream)return {};
        string hash=digest(stream);
        if(hash.empty())return R"(,"replay_incomplete":true)";
        return mainExit+writeReport()+R"(,"replay_checkpoints":{)"+checkpoints+
            R"(},"replay_events":{"count":)"+std::to_string(count)+
            R"(,"effects":)"+std::to_string(effects)+R"(,"protected_errors":)"+std::to_string(errors)+
            R"(,"loads":)"+std::to_string(loads)+R"(,"inputs":)"+std::to_string(inputs)+
            R"(,"waits":)"+std::to_string(waits)+
            R"(,"sha256":")"+hash+R"("})";
    }
};
}
