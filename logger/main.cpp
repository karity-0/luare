#include "offline_http.h"
#include "environment_profile.h"
#ifdef LOGGER_ISOLATED
#include "isolation.h"
#endif
#include "Luau/BytecodeUtils.h"
// Native Luau observations for trusted local programs.
#include "Luau/Compiler.h"
#include "Luau/Parser.h"
#include "lua.h"
#include "lualib.h"
#include "lstate.h"
#include "lgc.h"
#include "ltable.h"
#include "lapi.h"
#include "lnumutils.h"
#include <optional>
#include <memory>
#include "ldebug.h"
#include <algorithm>
#if defined(__SSE2__) || defined(_M_X64)
#include <xmmintrin.h>
#endif
#include <random>
#include <chrono>
#include <ctime>
#include <array>
#include <charconv>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#include <deque>
#include <map>
#include <limits>
#include <set>
#include <tuple>

using std::string;
using std::string_view;

#ifdef _WIN32
bool installJobLimits();
bool systemDigest(std::string_view,const unsigned char*,unsigned long,unsigned char*,unsigned long);
#endif

LUAU_FASTFLAG(DebugLuauBufferVectorLibrary)
LUAU_FASTFLAG(LuauCoroutineFinally)
LUAU_FASTFLAG(LuauCompileReuseLocalRegs)
LUAU_FASTFLAG(LuauCompileReuseLowersLimit)

lua_CFunction loggerWrappedEntry();

namespace {
// Keep original bytecode for every input that already compiles. On local
// exhaustion let Luau prove which slots are dead, including captured locals.
// Workers compile on one thread. Restore both flags before running guest code.
string compileSource(const string& source, Luau::CompileOptions options, bool& reused) {
    reused=false;
    auto code=Luau::compile(source,options);
    if(code.empty() || code.front()!=0 ||
       code.find("Out of local registers when trying to allocate ")==string::npos)
        return code;
    struct Restore {
        bool reuse=FFlag::LuauCompileReuseLocalRegs.value;
        bool active=FFlag::LuauCompileReuseLowersLimit.value;
        ~Restore(){
            FFlag::LuauCompileReuseLocalRegs.value=reuse;
            FFlag::LuauCompileReuseLowersLimit.value=active;
        }
    } restore;
    FFlag::LuauCompileReuseLocalRegs.value=true;
    FFlag::LuauCompileReuseLowersLimit.value=true;
    options.optimizationLevel=1;
    auto retry=Luau::compile(source,options);
    if(retry.empty() || retry.front()==0)return code;
    reused=true;
    return retry;
}
constexpr size_t MiB = 1024 * 1024;
constexpr int ProxyTag = 42;
struct Object { int id, fields, fallback=0; bool legacySignal=false; };
// Compare only in-scope numeric locals at repeated, witnessed back edges.
// A change is evidence of a different sampled state, never proof of termination.
struct LoopSample {
    std::array<double,256> previous{};
    std::array<bool,256> valid{};
    uintptr_t thread=0;
    size_t entry=0,lastSample=0,lastChange=0;
    int depth=0, samples=0, comparisons=0, changes=0, resets=0;
    std::vector<unsigned char> locals;
    // Compare the numeric projection only. No object identities, raw values
    // or addresses leave the worker. Never use a match to skip instructions.
    using Projection=std::vector<std::pair<unsigned char,uint64_t>>;
    std::array<Projection,32> history;
    Projection current;
    size_t recorded=0;
    int comparable=0,revisits=0,tailMatches=0,tailDistance=0;
    void record(lua_State* L,int pc,int currentDepth,size_t currentEntry,size_t step){
        auto id=reinterpret_cast<uintptr_t>(L->userdata);
        auto p=L->ci->p;
        if(!samples){
            // A given backwards edge always arrives at the same instruction.
            // Cache just its in-scope registers, never a guest stack address.
            std::array<bool,256> seen{};
            for(int i=0;i<p->sizelocvars;i++){
                const auto& loc=p->locvars[i];
                unsigned reg=loc.reg;
                if(pc>=loc.startpc && pc<loc.endpc && reg<p->maxstacksize && !seen[reg]){
                    locals.push_back(static_cast<unsigned char>(reg));
                    seen[reg]=true;
                }
            }
        }else if(thread!=id || depth!=currentDepth || entry!=currentEntry){
            // Don't compare two calls just because their stack slots coincide.
            valid.fill(false);
            recorded=0;
            tailMatches=tailDistance=0;
            ++resets;
        }
        thread=id;depth=currentDepth;entry=currentEntry;
        bool changed=false,compared=false;
        current.clear();
        for(auto reg:locals){
            auto v=L->ci->base+reg;
            if(!ttisnumber(v)||!std::isfinite(nvalue(v))){valid[reg]=false;continue;}
            if(valid[reg]){
                compared=true;
                changed|=previous[reg]!=nvalue(v);
            }
            previous[reg]=nvalue(v);
            uint64_t bits;
            static_assert(sizeof(bits)==sizeof(double));
            memcpy(&bits,&previous[reg],sizeof(bits));
            current.emplace_back(reg,bits);
            valid[reg]=true;
        }
        int distance=0;
        if(!current.empty() && recorded){
            ++comparable;
            for(size_t i=1;i<=std::min(recorded,history.size());++i)
                if(history[(recorded-i)%history.size()]==current){distance=int(i);break;}
        }
        if(distance)++revisits;
        tailMatches=distance?(distance==tailDistance?tailMatches+1:1):0;
        tailDistance=distance;
        history[recorded%history.size()].swap(current);
        ++recorded;
        ++samples;
        comparisons+=compared;
        changes+=changed;
        lastSample=step;
        if(changed)lastChange=step;
    }
    string meta() const{
        using std::to_string;
        string result=",\"loop_samples\":"+to_string(samples)+",\"loop_resets\":"+to_string(resets)+
            ",\"loop_locals\":"+to_string(locals.size())+",\"last_sample_step\":"+to_string(lastSample);
        result+=",\"numeric_windows\":"+to_string(comparable)+",\"numeric_revisits\":"+to_string(revisits)+
            ",\"tail_match_count\":"+to_string(tailMatches)+",\"tail_match_distance\":"+to_string(tailDistance);
        if(!comparisons)return result;
        if(lastChange)result+=",\"last_change_step\":"+to_string(lastChange);
        return result+",\"loop_comparisons\":"+to_string(comparisons)+",\"numeric_changes\":"+to_string(changes);
    }
};
struct EdgeCounts {
    int line, target, fall;
    int jumps = 0, passes = 0, unknown = 0;
    int jumpLine = 0, passLine = 0;
    int sample=-1;
    bool backward=false;
};
struct Pending {
    int proto, depth;
    EdgeCounts* site;
};
struct InstanceState { int ref; string name; int parent=0; bool locked=false, named=true; int attributes=0; bool local=false,archivable=true; std::vector<string> tags; int tagEvent=0; size_t sceneJoin=0; float modelScale=1; bool scriptOwned=false; int lastLayout=0; size_t layoutRank=0; };
struct Connection {
    int ref;
    bool active;
    int signal,callback,functionRef;
    bool once;
    int registration=0;
    bool cancelled=false;
};
struct DirectFrame { int depth, proto; size_t entry; };
struct CallSite { int proto,pc,line,depth; };
struct FlowPlan { std::vector<int> previous,back; };
struct FlowRegion {
    uintptr_t thread;
    int proto,depth,pc,test,first,last,begin,end,join;
    const char* kind="skip";
    int head=-1,index=0;
    bool closed=false;
};
struct Decision {
    size_t resolvedAt=0;
    bool active=false, inverted=false;
    int proto=0,pc=0,depth=0,line=0,target=0,fall=0;
    string predicate,values;
    std::set<int> inputs;
    string formulas;
    bool partial=false,shortened=false,lookup=false;
    bool deferred=false;
    int afterEvent=0,afterDistance=0;
};
struct ThreadTrace {
    int pendingRead=-1,readDepth=0,readProto=0;
    char pendingKey[61]{};
#ifdef LOGGER_ISOLATED
    string category="Script";
    int profileDepth=0;
#endif
    Decision decision;
    std::vector<size_t> openBlocks;
    std::map<std::pair<int,int>,std::pair<int,int>> loopStarts;
    Pending branch{};
    CallSite caller{};
    std::vector<DirectFrame> active;
};
// Maps own stable nodes for the entire session. Cache misses always check both keys.
template<class T> struct CounterSlot {
    int proto=-1, key=-1;
    T* value=nullptr;
};
struct TableSnapshot {
    int lastEvent=0;
    string name;
    std::map<string,string> entries;
    bool partial=false;
};
struct Job {
    lua_State* co;
    int ref;
    bool waiting;
    double start;
    std::vector<int> args;
    int signal=0,fire=0;
    int parent=0,child=0;
    string childName;
    bool pendingYield=false;
    int listener=0;
    int remote=0,remoteRef=0;
    int media=0;
    int experiencePrompt=0;
    uintptr_t replyFrom=0;
    bool toClient=false,replyError=false;
};
// This describes contiguous execution only. No edge is carried between
// threads, Lua frames, protected errors or explicit scheduler resumptions.
struct RecentStep {
    int opcode=-1;
    uintptr_t thread=0;
    int proto=-1, depth=0, pc=-1, line=-1, target=-1, fall=-1;
    int branch=-1, branchLine=-1, destination=-1;
    bool jumped=false;
};
struct StepLocation {
    uintptr_t thread;
    int proto,pc,line,depth;
    uint32_t word;
    unsigned char lhs=0,rhs=0;
    const string *lhsName=nullptr,*rhsName=nullptr;
    unsigned char firstType=0;
    int resultCount=-1;
    int callArgs=-1;
    bool tableMeta=false;
    template<class State> void operands(const CallInfo* frame,const State& state,int live){
        lhsName=rhsName=nullptr;
        lhs=rhs=0;
        auto op=LUAU_INSN_OP(word);
        firstType=0;resultCount=-1;tableMeta=false;
        if(op==LOP_RETURN || op==LOP_CALL || op==LOP_CALLFB){
            int a=LUAU_INSN_A(word);
            int b=LUAU_INSN_B(word);
            if(op==LOP_RETURN)resultCount=b?b-1:live-a;
            else callArgs=b?b-1:live-a-1;
            if(a>=live || (op==LOP_RETURN && resultCount<=0))return;
            auto v=frame->base+a;
            firstType=ttisfunction(v)?(clvalue(v)->isC?1:2):3+ttype(v);
            if(ttistable(v))tableMeta=hvalue(v)->metatable!=nullptr;
            return;
        }
        if((op<LOP_ADD || op>LOP_POW) && op!=LOP_IDIV)return;
        // Only keep type tags. Never retain a guest reference in the ring.
        auto tag=[&](int reg,const string*& name)->unsigned char{
            if(reg>=live)return 0;
            auto v=frame->base+reg;
            if(ttisfunction(v)){
                if(!clvalue(v)->isC)return 2;
#ifdef LOGGER_ISOLATED
                // Names are from the immutable pre-execution registry, never guest strings.
                auto found=state.nativeCounts.find(clvalue(v)->c.f);
                if(found!=state.nativeCounts.end())name=&found->second.name;
#endif
                return 1;
            }
            return 3+ttype(v);
        };
        lhs=tag(LUAU_INSN_B(word),lhsName);
        rhs=tag(LUAU_INSN_C(word),rhsName);
    }
};
struct RegisterSource {
    int reg=-1;
    std::set<int> inputs;
    string expression;
    bool partial=false,shortened=false,lookup=false;
    size_t packId=0;
    void merge(const RegisterSource& other,bool retain){
        packId=0;
        inputs.insert(other.inputs.begin(),other.inputs.end());
        partial|=other.partial;
        shortened|=other.shortened;
        lookup|=other.lookup;
        const size_t limit=retain?32:8;
        if(inputs.size()>limit){
            // A retained trace keeps the earliest producers as well as
            // the latest ones. Never present a truncated list as complete.
            auto start=inputs.begin();
            if(retain)std::advance(start,8);
            auto end=start;
            std::advance(end,inputs.size()-limit);
            inputs.erase(start,end);
            partial=true;
        }
    }
    void bound(){
        if(expression.size()>240){
            expression="<...>";
            shortened=true;
        }
    }
};
struct SavedCell {
    RegisterSource source;
    int type;
    double value=0;
    string bytes;
    SavedCell(const RegisterSource& src,const TValue* v):source(src),type(ttype(v)){
        if(ttisnumber(v))value=nvalue(v);
        else if(ttisboolean(v))value=bvalue(v);
        else bytes.assign(svalue(v),tsvalue(v)->len);
    }
    static bool supported(const TValue* v){
        return ttisnumber(v) || ttisboolean(v) || (ttisstring(v) && tsvalue(v)->len<=64);
    }
    bool matches(const TValue* v) const{
        if(ttype(v)!=type)return false;
        if(ttisnumber(v))return nvalue(v)==value && std::signbit(nvalue(v))==std::signbit(value);
        if(ttisboolean(v))return bvalue(v)==value;
        return ttisstring(v) && string_view(svalue(v),tsvalue(v)->len)==bytes;
    }
};
struct SavedInputs {
    int depth,caller,pc,callee,base,results;
    std::vector<RegisterSource> live,params;
    bool protectedCall=false;
    std::vector<SavedCell> varargs;
};
struct SourceFlow {
    struct Pause {
        int proto,depth,pc,dest,count;
        std::vector<SavedCell> locals;
        std::deque<SavedInputs> stack;
        bool wrapped=false;
        int entryDepth=-1;
        bool guarded=false;
    };
    struct Crossing {
        uintptr_t to=0;
        bool returning=false;
        std::vector<SavedCell> args;
    };
    lua_CFunction resumeFn=nullptr,yieldFn=nullptr,wrapEntry=loggerWrappedEntry();
    std::map<uintptr_t,Pause> paused;
    struct EntryArgs {
        int depth,proto;
        std::vector<SavedCell> values;
    };
    std::map<uintptr_t,EntryArgs> entryArgs;
    std::map<uintptr_t,std::pair<uintptr_t,int>> callers;
    Crossing crossing;
    lua_CFunction errorFn=nullptr,envFn=nullptr;
    std::optional<SavedCell> thrown;
    size_t recoveredCallers=0,recoveredErrors=0;
    int coIn=0,coOut=0;
    std::array<size_t,256> untrackedOps{};
    size_t logicResults=0,concatResults=0;
    std::deque<SavedInputs> frames;
    int indexDest=-1;
    std::optional<RegisterSource> selector;
    struct PendingRange {
        int after;
        uintptr_t id;
        unsigned offset,width;
        RegisterSource source;
    };
    std::optional<PendingRange> writeRange;
    std::optional<RegisterSource> bufferOrigin;
    struct PendingCopy {
        int after;
        uintptr_t id;
        std::map<unsigned,RegisterSource> bytes;
    };
    std::optional<PendingCopy> copyRange;
    std::map<uintptr_t,std::map<unsigned,RegisterSource>> ranges;
    int freshBuffer=-1,freshPC=-1,bufferReads=0,bufferWrites=0,rangeDrops=0;
    std::optional<SavedCell> indexKey,indexValue;
    size_t evictedFrames=0,evictedLiveFrames=0;
    void reserveFrame(){
        if(frames.size()<64)return;
        // A deep call with no tracked arguments must not displace a
        // caller holding a live source when an empty frame can be freed.
        auto available=std::find_if(frames.begin(),frames.end(),[](const SavedInputs& f){
            return f.live.empty() && f.params.empty() && f.varargs.empty();
        });
        if(available==frames.end()){
            ++evictedLiveFrames;
            frames.pop_front();
        }else frames.erase(available);
        ++evictedFrames;
    }
    std::unordered_map<uintptr_t,std::map<string,SavedCell>> cells;
    // Empty buckets are removed. The shared slot budget also bounds
    // table count, without penalizing large collections of small tables.
    static constexpr size_t perTable=4096,totalCells=16384;
    size_t usedCells=0,peakCells=0;
    void eraseTable(uintptr_t id){
        auto it=cells.find(id);
        if(it==cells.end())return;
        usedCells-=it->second.size();
        cells.erase(it);
    }
    void clearCells(){cells.clear();usedCells=0;}
    void added(size_t count=1){
        usedCells+=count;
        peakCells=std::max(peakCells,usedCells);
    }
    size_t room(uintptr_t id) const{
        auto it=cells.find(id);
        size_t used=it==cells.end()?0:it->second.size();
        if(used>=perTable || usedCells>=totalCells)return 0;
        return std::min(perTable-used,totalCells-usedCells);
    }
    int fresh=-1;
    int loads=0,writes=0,args=0,returns=0;
    size_t discarded=0,slotDrops=0,cellDrops=0,closureDrops=0,upvalueDrops=0;
    void dropCells(uintptr_t id,size_t n=1){
        discarded+=n;
        auto it=cells.find(id);
        size_t used=it==cells.end()?0:it->second.size();
        if(used+n>perTable)slotDrops+=n;
        else cellDrops+=n;
    }
    bool entering=false,leaving=false;
    size_t activeUntil=0,hardUntil=0,lastExpiry=0;
    void extend(size_t step){
        if(!activeUntil)return;
        // Give large live working sets more time between confirmed reads.
        size_t span=cells.size()>=64?1048576:262144;
        activeUntil=std::max(activeUntil,std::min(hardUntil,step+span));
    }
    struct Hop {
        size_t step;
        int input,proto,pc,op;
        const char* kind;
    };
    std::array<Hop,16> hops{};
    size_t hopCount=0,expiredTables=0,expiredRegisters=0;
    void note(const RegisterSource& src,size_t step,int proto,int pc,int op,const char* kind){
        if(src.inputs.empty())return;
        int input=*src.inputs.rbegin();
        if(hopCount){
            auto& prev=hops[(hopCount-1)%hops.size()];
            if(prev.input==input && prev.kind==kind && prev.pc==pc && prev.proto==proto){
                prev.step=step;
                return;
            }
        }
        hops[hopCount++%hops.size()]={step,input,proto,pc,op,kind};
    }
    string history() const{
        if(!hopCount && !expiredTables && !expiredRegisters && !evictedFrames)return {};
        string out=R"(,"evicted_frames":)"+std::to_string(evictedFrames)+
            R"(,"evicted_live_frames":)"+std::to_string(evictedLiveFrames)+R"(,"expired_tables":)"+std::to_string(expiredTables)+
            R"(,"expired_registers":)"+std::to_string(expiredRegisters)+R"(,"input_history":[)";
        size_t begin=hopCount>hops.size()?hopCount-hops.size():0;
        for(size_t n=begin;n<hopCount;n++){
            const auto& h=hops[n%hops.size()];
            if(n!=begin)out+=",";
            out+=R"({"step":)"+std::to_string(h.step)+R"(,"input":)"+std::to_string(h.input)+
              R"(,"proto":)"+std::to_string(h.proto)+R"(,"pc":)"+std::to_string(h.pc)+
              R"(,"op":)"+std::to_string(h.op)+R"(,"kind":")"+h.kind+R"("})";
        }
        return out+"]";
    }
    std::unordered_map<uintptr_t,std::map<int,SavedCell>> closures;
    std::unordered_map<uintptr_t,SavedCell> closed;
    unsigned closedReads=0,closedWrites=0;
    struct RawAccess {
        uintptr_t id;
        int after,dest;
        string key;
        bool write;
        std::optional<SavedCell> value;
        int shift=0,first=0,last=0;
    };
    lua_CFunction insertFn=nullptr,removeFn=nullptr,createFn=nullptr;
    struct ArrayInit {
        int after,dest;
        uintptr_t clear;
        std::optional<SavedCell> value;
    };
    std::optional<ArrayInit> arrayInit;
    std::optional<RawAccess> raw;
    lua_CFunction rawRead=nullptr,rawWrite=nullptr;
    std::optional<SavedCell> load;
    std::optional<RegisterSource> native;
    struct PackedFields {
        string format,data;
        RegisterSource formatSource;
        std::vector<RegisterSource> fields;
    };
    std::map<size_t,PackedFields> layouts;
    size_t nextLayout=0;
    std::vector<RegisterSource> unpackFields;
    int nativePC=-1,nativeNumbers=0;
    lua_CFunction selectFn=nullptr,packFn=nullptr,unpackFn=nullptr;
    lua_CFunction findFn=nullptr,concatFn=nullptr;
    struct ArraySearch {
        int after;
        RegisterSource result;
        std::vector<std::pair<int,RegisterSource>> entries;
    };
    std::optional<ArraySearch> search;
    lua_CFunction moveFn=nullptr,cloneFn=nullptr,pcallFn=nullptr,xpcallFn=nullptr;
    lua_CFunction freezeFn=nullptr,isFrozenFn=nullptr,clearFn=nullptr;
    int packDest=-1,unpackPC=-1;
    std::map<string,int> tableConsumers;
    std::map<string,SavedCell> packed;
    std::vector<SavedCell> unpacked;
    std::map<string,int> nativeUses;
#ifndef LOGGER_ISOLATED
    std::unordered_map<lua_CFunction,string> stock;
#endif
};
struct VariantCurveKey {
    int name=0,mode=0;
    bool rotation=false;
    std::optional<float> time,left,right;
    std::array<float,4> quaternion{0,0,0,1};
    const char* type() const {return rotation?"RotationCurveKey":"ValueCurveKey";}
};
VariantCurveKey* variantCurveKey(lua_State* L,int i){
    return static_cast<VariantCurveKey*>(lua_touserdatatagged(L,i,53));
}
struct CurveKey {
    float time,value;
    int mode;
    float left=0,right=0;
    bool hasLeft=false,hasRight=false;
    std::array<float,4> rotation{0,0,0,1};
    int name=0;
};
CurveKey* curveKey(lua_State* L,int i){return static_cast<CurveKey*>(lua_touserdatatagged(L,i,47));}
using PathData=std::array<double,12>;
struct GuiBox {double pos[2]{},size[2]{1280,720},scale=1,rotation=0,localSize[2]{1280,720};float cosine=1,sine=0;};
struct LocalPath {
    std::vector<PathData> points;
    int selected=1;
    bool closed=false;
    int geometryParent=0;
    GuiBox geometry;
    float length=-1;
    std::vector<float> segmentLengths;
};
// Short diagnostic window independent of the full trace's site budgets.
// Store scalar copies only. A guest call between test and successor cancels it.
struct BranchTail {
    struct Value {
        int kind= LUA_TNIL;
        double scalar=0;
        int reg=-1;
        static Value copy(const TValue* v,int index) noexcept {
            return {ttype(v),ttisnumber(v)?nvalue(v):ttisboolean(v)?double(bvalue(v)):0.,index};
        }
        string text() const;
    };
    struct Test {
        size_t step=0;
        uintptr_t thread=0;
        int proto=0,depth=0,pc=0,target=0,fall=0;
        const char* symbol=nullptr;
        bool inverted=false,result=false;
        Value left,right;
    };
    static constexpr size_t capacity=16;
    Test pending,rows[capacity]{};
#ifdef LOGGER_ISOLATED
    std::vector<Test> numbers,branches;
    bool keepBranches=false;
    // Metadata only. No VM storage is dereferenced after the hook.
    struct ByteAudit {
        struct Read {size_t step,birth; unsigned width; size_t writers[8];};
        struct Pending {int after; uintptr_t object; unsigned offset,width; bool write; size_t step; uintptr_t source=0;};
        struct Bulk {unsigned offset,width; size_t step,sourceBirth;};
        std::deque<Bulk> copies;
        std::optional<Pending> pending;
        std::vector<Read> reads;
        size_t count=0,invalidations=0,evictions=0;
        int allocationPC=-1,allocationReg=-1;
        struct Object {
            size_t birth=0;
            std::deque<Bulk> bulk;
            std::map<unsigned,std::array<size_t,256>> pages;
        };
        std::map<uintptr_t,Object> objects;
        size_t pages=0;
        Object& get(uintptr_t id){
            auto found=objects.find(id);
            if(found!=objects.end())return found->second;
            if(objects.size()>=1024){objects.clear();pages=0;++evictions;}
            return objects[id];
        }
        void allocate(uintptr_t id,size_t step){
            auto& obj=get(id);
            pages-=obj.pages.size();
            obj.pages.clear();
            obj.birth=step;obj.bulk.clear();
        }
        void commit(){
            auto p=*pending;
            if(!p.width)return;
            auto& obj=get(p.object);
            if(p.width==~0u){
                allocate(p.object,obj.birth);
                ++invalidations;
                return;
            }
            auto source=objects.find(p.source);
            Bulk range{p.offset,p.width,p.step,source==objects.end()?0:source->second.birth};
            if(p.source){
                if(copies.size()==256)copies.pop_front();
                copies.push_back(range);
            }
            if(p.width>256){
                // Large writes are intervals, independent of the payload size.
                if(obj.bulk.size()==32){
                    allocate(p.object,obj.birth);
                    ++evictions;
                }
                obj.bulk.push_back(range);
                return;
            }
            Read row{p.step,obj.birth,p.width,{}};
            for(unsigned i=0;i<p.width;){
                unsigned off=p.offset+i, page=off/256, at=off%256;
                unsigned span=std::min(256u-at,p.width-i);
                auto found=obj.pages.find(page);
                if(p.write){
                    if(found==obj.pages.end()){
                        if(pages>=4096){
                            for(auto& entry:objects){entry.second.pages.clear();entry.second.bulk.clear();}
                            pages=0;++evictions;
                        }
                        found=obj.pages.try_emplace(page).first;
                        ++pages;
                    }
                    std::fill_n(found->second.begin()+at,span,p.step);
                }else if(found!=obj.pages.end())
                    std::copy_n(found->second.begin()+at,span,row.writers+i);
                i+=span;
            }
            if(!p.write){
                for(auto& b:obj.bulk)
                    for(unsigned i=0;i<p.width;++i)
                        if(p.offset+i>=b.offset && p.offset+i-b.offset<b.width)
                            row.writers[i]=std::max(row.writers[i],b.step);
                reads[count++%reads.size()]=row;
            }
        }
        string json() const;
    } bytes;
    struct Access {
        uintptr_t thread,table;
        int proto,depth,pc,index;
        unsigned char op,a,b,c;
    };
    std::vector<Access> accesses;
    size_t firstStep=0,lastStep=0;
    void access(const CallInfo* f,uintptr_t thread,int depth,int pc,Instruction w,size_t step) noexcept {
        if(!firstStep)firstStep=step;
        lastStep=step;
        auto& r=accesses[(step-1)%accesses.size()];
        int op=LUAU_INSN_OP(w);
        r={thread,0,f->p->bytecodeid,depth,pc,-1,(unsigned char)op,
           (unsigned char)LUAU_INSN_A(w),(unsigned char)LUAU_INSN_B(w),(unsigned char)LUAU_INSN_C(w)};
        if(op!=LOP_GETTABLE && op!=LOP_SETTABLE && op!=LOP_GETTABLEN && op!=LOP_SETTABLEN)return;
        if(r.b>=f->p->maxstacksize || !ttistable(f->base+r.b))return;
        auto table=hvalue(f->base+r.b);
        if(table->metatable)return;
        if(op==LOP_GETTABLEN || op==LOP_SETTABLEN)r.index=r.c+1;
        else if(r.c<f->p->maxstacksize && ttisnumber(f->base+r.c)){
            double n=nvalue(f->base+r.c);
            if(n>=0 && n<1048576 && n==std::trunc(n))r.index=int(n);
        }
        if(r.index>=0)r.table=uintptr_t(table);
    }
    string branchWindow() const;
    size_t numericCount=0;
    string trends() const;
#endif
    size_t count=0;
    void observe(const CallInfo* frame,uintptr_t thread,int depth,int pc,Instruction word,size_t step) noexcept {
        auto p=frame->p;
#ifdef LOGGER_ISOLATED
        if(!accesses.empty())access(frame,thread,depth,pc,word,step);
#endif
        if(pending.step && pending.step+1==step && pending.thread==thread && pending.depth==depth &&
           pending.proto==p->bytecodeid && pending.target!=pending.fall &&
           (pc==pending.target || pc==pending.fall)){
            pending.result=(pc==pending.target)!=pending.inverted;
            rows[count++%capacity]=pending;
#ifdef LOGGER_ISOLATED
            if(!branches.empty())branches[(count-1)%branches.size()]=pending;
            if(!numbers.empty() && pending.left.kind==LUA_TNUMBER && pending.right.kind==LUA_TNUMBER &&
               std::isfinite(pending.left.scalar) && std::isfinite(pending.right.scalar))
                numbers[numericCount++%8192]=pending;
#endif
        }
        pending.step=0;
        auto op=LuauOpcode(LUAU_INSN_OP(word));
        bool constant=op>=LOP_JUMPXEQKNIL && op<=LOP_JUMPXEQKS;
        bool numeric=op==LOP_FORNPREP || op==LOP_FORNLOOP;
        if(!numeric && !constant && !(op>=LOP_JUMPIF && op<=LOP_JUMPIFNOTLT))return;
        int length=Luau::getOpLength(op),a=LUAU_INSN_A(word);
        if(pc+length>p->sizecode || a>=p->maxstacksize)return;
        auto aux=length>1?p->code[pc+1]:0;
        Test t;
        t.step=step;t.thread=thread;t.depth=depth;t.proto=p->bytecodeid;t.pc=pc;
        t.target=int(Luau::getJumpTarget(word,uint32_t(pc)));t.fall=pc+length;
        if(numeric){
            if(a+2>=p->maxstacksize)return;
            auto v=frame->base+a;
            if(!ttisnumber(v) || !ttisnumber(v+1) || !ttisnumber(v+2))return;
            t.left=Value::copy(v+2,a+2);
            t.right=Value::copy(v,a);
            if(op==LOP_FORNLOOP)t.left.scalar+=nvalue(v+1);
            if(!(nvalue(v+1)>0))std::swap(t.left,t.right);
            t.symbol=" <= ";
            t.inverted=op==LOP_FORNPREP;
            pending=t;
            return;
        }
        t.left=Value::copy(frame->base+a,a);
        t.inverted=op==LOP_JUMPIFNOT || op==LOP_JUMPIFNOTEQ || op==LOP_JUMPIFNOTLE || op==LOP_JUMPIFNOTLT;
        if(constant){
            t.inverted=LUAU_INSN_AUX_NOT(aux);
            t.symbol=" == ";
            if(op==LOP_JUMPXEQKB)t.right={LUA_TBOOLEAN,double(LUAU_INSN_AUX_KB(aux))};
            else if(op!=LOP_JUMPXEQKNIL){
                int k=LUAU_INSN_AUX_KV(aux);
                if(k>=p->sizek)return;
                t.right=Value::copy(p->k+k,-1);
            }
        }else if(op!=LOP_JUMPIF && op!=LOP_JUMPIFNOT){
            int b=LUAU_INSN_AUX_A(aux);
            if(b>=p->maxstacksize)return;
            t.right=Value::copy(frame->base+b,b);
            t.symbol=(op==LOP_JUMPIFLE || op==LOP_JUMPIFNOTLE)?" <= ":
                     (op==LOP_JUMPIFLT || op==LOP_JUMPIFNOTLT)?" < ":" == ";
        }
        pending=t;
    }
    string json() const;
};

struct QuerySettings {
    bool include=false,water=false,brute=false,respect=false;
    float radius=0,gradient=0;
    int32_t maxParts=0;
    string group="Default";
    std::array<bool,3> set{{true,false,false}};
    std::array<std::vector<int>,3> lists;
    bool operator==(const QuerySettings& b)const{
        return include==b.include && water==b.water && brute==b.brute && respect==b.respect &&
            radius==b.radius && gradient==b.gradient && maxParts==b.maxParts &&
            group==b.group && set==b.set && lists==b.lists;
    }
};
// Guest-generated input is private to one trace. Never read or inject host input.
struct GuestInput {
    struct Packet {
        string kind,key="None",state="Change";
        int touch=0;
        float x=0,y=0;
        bool relative=false;
    };
    std::vector<Packet> pending;
    std::map<string,int> keys,buttons,signals;
    std::map<int,std::pair<float,float>> touches;
    std::unordered_set<int> queuedTouches;
    std::unordered_set<string> queuedButtons;
    string last="MouseMovement";
    bool focused=false;
    int owner=0,primary=0;
    size_t delivered=0;
};
struct ViewInput {
    int width,height,x,y,top,bottom;
    float nearDepth;
};
#include "trace_ir.inc"
#include "vm_ir.inc"

#include "detail_trace.inc"
#include "nil_origins.inc"
#include "dynamic_trace.inc"
struct LocalTween {
    int target=0,goals=0,initial=0,signal=0,generation=0,style=0,direction=0,repeat=0,callback=0;
    double delay=0,duration=0,start=0,elapsed=0,last=-1;
    bool reverse=false,running=false,paused=false,castFailure=false;
    lua_State* timer=nullptr;
};
namespace editable {struct Mesh;struct Image;}
namespace solid {struct Shape;}
struct LocaleRow {
    string key,source,context,example;
    std::map<string,string> values;
};
struct AccessoryRecord {
    long long asset=0;
    int kind=0,order=0;
    bool layered=false;
    float puff=1;
    std::array<double,3> position{},rotation{},scale{1,1,1};
};
struct TextResource {
    std::vector<AccessoryRecord> gear;
    std::vector<LocaleRow> rows;
    std::map<string,std::set<double>> emotes;
    std::map<int,string> slots;
    string locale="en-us";
    int tableId=0;
    size_t cost=0;
};
namespace terrainGrid {
using Cell=std::array<int,3>;
// 0 means empty and 256 means full. A partially liquid voxel can also
// contain a solid. Material slots are shared with the legacy Terrain API.
struct Voxel {int solid=0,amount=0,water=0;};
struct Slot {int material=0;std::array<double,3> tint{};};
struct Bounds {Cell start{},size{};};
struct Snapshot {Bounds region;std::vector<Voxel> data;};
struct Grid {
    std::map<Cell,Voxel> cells;
    std::map<int,Snapshot> saved;
    std::map<int,Slot> slots;
    size_t work=0;
    std::map<Cell,int> volumes;
    int count=0;
};
}
#ifdef LOGGER_ISOLATED
#include "replay_events.inc"
#endif
struct Session {
    struct Track {
        struct Point {float time;bool marker;string name,value;};
        std::vector<Point> timeline;
        int animator=0,order=0,generation=0;
        float speed=1;
        bool loop=false;
        float length=0,fade=0;
        bool playing=false;
        string asset;
        std::map<string,float> keys;
        std::map<string,int> markers,parameters;
    };
    int animationOrder=0;
    std::map<int,Track> tracks;
    std::map<string,int> sequenceIds,clipIds,storedClips,sequenceCopies,clipCopies;
    std::map<string,string> snapshots;
    struct FrameBind {int phase,priority,connection,every;};
    std::vector<FrameBind> frameBinds;
    std::map<string,int> renderBinds;
    std::array<int,7> frameSignals{};
    int frameTicks=0;
    int frameHz=60;
    bool frameHzSet=false;
    bool longTimers=false;
    double frameTime() const {return 1.0/frameHz;}
    double frameUntil=0;
    bool framePending=false;
    std::unordered_map<string,int> propertyDefaults;
    size_t codecWork=0, stateWork=0, reflectionWork=0, endpointWork=0;
    std::map<int,std::vector<string>> nodePins;
    std::map<string,int> serverValues;
    std::map<string,std::pair<int,int>> storeRates;
    std::unordered_map<const void*,std::pair<string,int>> bufferNames;
    std::map<int,std::vector<std::pair<float,string>>> markers;
    std::map<int,std::array<int,2>> styles;
    std::map<int,string> materialNames;
    std::map<int,float> eventValues;
    std::map<int,std::vector<int>> receivers;
    std::set<int> hiddenGui;
    bool inspectMenu=true,pausedNotification=true,emotesMenu=false;
    size_t textWork=0;
    std::map<int,TextResource> textResources;
    struct Route {
        double spacing=4,radius=2,height=5;
        string_view material="Plastic";
        std::vector<std::array<double,3>> points;
    };
    std::map<int,Route> navRoutes;
    size_t navWork=0,navReads=0,navPoints=0;
    std::unordered_map<int,std::shared_ptr<solid::Shape>> solids;
    size_t solidWork=0,solidVertices=0;
    size_t editWork=0,editBytes=0;
    std::unordered_map<int,std::shared_ptr<editable::Mesh>> meshes;
    std::unordered_map<int,std::shared_ptr<editable::Image>> images;
    std::map<int,LocalTween> tweens;
    std::set<int> activeTweens;
    size_t boundsWork=0;
    std::unordered_map<int,std::array<std::pair<string,uint32_t>,32>> collisionGroups;
    std::unordered_map<int,int> legacyGroups;
    DetailTrace details;
    NilOrigins origins;
    std::unique_ptr<DynamicTrace> dynamic;
    TraceProgram ir;
    VmWindows vm;
    std::map<int,ViewInput> views;
    bool inferMembers=false,modelServicesReady=false,deferredSignals=false;
    bool strictServices=false;
    bool studioRestrictedGlobals=false;
    std::vector<QuerySettings> queries;
    size_t queryEntries=0,rayWork=0,sceneEpoch=1;
    double sceneTime=0;
    size_t syntaxBudget=MiB;
#ifdef LOGGER_ISOLATED
    replayEvents::Sink replay;
    bool tightHeap=false;
    string replayReport() const {
        size_t parked=0,repeating=0;
        double latest=now;
        for(const auto& [key,job]:jobs){
            if(!std::isfinite(key.first)){++parked;continue;}
            latest=std::max(latest,key.first);
            if(!job.waiting || job.signal || job.parent || job.remote || job.media || job.experiencePrompt)continue;
            auto sample=timerSamples.find(reinterpret_cast<uintptr_t>(lua_getthreaddata(job.co)));
            if(sample!=timerSamples.end() && sample->second.count>16)++repeating;
        }
        return replay.report()+R"(,"replay_menus":[)"+uiMenus+R"(],"replay_state":{"heap_bytes":)"+std::to_string(heap)+
            R"(,"virtual_time":)"+std::to_string(now)+R"(,"latest_due":)"+std::to_string(latest)+
            R"(,"frame_hz":)"+std::to_string(frameHz)+R"(,"parked":)"+std::to_string(parked)+
            R"(,"repeating_timers":)"+std::to_string(repeating)+
            R"(,"tight_heap":)"+(tightHeap?"true":"false")+
            R"(,"frames":)"+std::to_string(frameTicks)+
            R"(,"jobs":)"+std::to_string(jobs.size())+
            R"(,"background_ticks":)"+std::to_string(backgroundTicks)+
            (inputAfterMs && firstMenuTime>=0?R"(,"first_menu_time":)"+std::to_string(firstMenuTime):"")+
            (replay.timerPairs?R"(,"timer_only_pairs":)"+std::to_string(replay.timerPairs)+
              R"(,"timer_only_thread":)"+std::to_string(replay.timerThread)+
              R"(,"timer_only_since":)"+std::to_string(replay.timerSince):"")+"}";
    }
    bool localSource=false, pooledRetry=false, longCompute=false, retainChunks=false;
    size_t retainedChunkBytes=0;
    double cpuSeconds=10.0;
    lua_State* uiHost=nullptr;
    lua_State* uiEntry=nullptr;
    int uiChoice=0;
    bool uiOffered=false,inspectNext=false;
    unsigned inputAfterMs=0;
    double firstMenuTime=-1;
    std::vector<int> uiChoices;
    size_t uiIndex=0;
    string uiMenus;
    unsigned compiledChunks=0;
    size_t sourceRemaining=16*MiB;
    int nextPrototype=0;
    const Luau::CompileOptions* chunkOptions=nullptr;
#endif
    BranchTail terminal;
    std::unordered_map<int,GuiBox> layoutCache;
    std::unordered_map<int,LocalPath> paths;
    std::unordered_map<int,GuiBox> observedBoxes;
    int pathWork=0, pathSubdivisions=0;
    bool opaqueGeometry=false,usedApproximation=false;
    int lightSeconds=14*3600+1800;
    float lightLatitude=0;
    terrainGrid::Grid terrain;
    std::map<int,std::array<double,3>> terrainColors;
    int curveWork=0,shuffleWork=0,layoutWork=0;
    std::unordered_map<int,uint64_t> randoms;
    std::unordered_map<int,std::vector<CurveKey>> curves;
    std::set<string> missing;
    std::vector<LoopSample> loops;
    SourceFlow sources;
    std::array<RegisterSource,64> readSlots{};
    int peakRegisters=0;
    size_t registerDrops=0;
    void addSource(RegisterSource&& source){
        if(readCount>=int(readSlots.size())){
            ++registerDrops;
            ++sources.discarded;
            return;
        }
        readSlots[readCount++]=std::move(source);
        peakRegisters=std::max(peakRegisters,readCount);
    }
    std::array<string,16> linkedTail{};
    size_t linkedTotal=0;
    struct LookupStats {
        size_t first=0,last=0,yes=0,no=0,unknown=0,changes=0,changedAt=0;
        int lastKnown=-1;
        void observe(size_t step,bool known,bool result){
            if(!first)first=step;
            last=step;
            if(!known){++unknown;return;}
            if(lastKnown>=0 && lastKnown!=int(result)){++changes;changedAt=step;}
            lastKnown=int(result);
            if(result)++yes;else ++no;
        }
    };
    std::map<std::tuple<uintptr_t,int,int>,LookupStats> lookupSites;
    size_t ungroupedLookups=0,lookupSamples=0;
    string lookupSummary() const{
        if(lookupSites.empty())return {};
        string out=R"(,"ungrouped_lookups":)"+std::to_string(ungroupedLookups)+R"(,"lookup_sites":[)";
        bool first=true;
        for(const auto& [site,v]:lookupSites){
            auto [thread,proto,pc]=site;
            if(!first)out+=",";
            first=false;
            out+=R"({"thread":)"+std::to_string(thread)+R"(,"proto":)"+std::to_string(proto)+
                R"(,"pc":)"+std::to_string(pc)+R"(,"first":)"+std::to_string(v.first)+
                R"(,"last":)"+std::to_string(v.last)+R"(,"yes":)"+std::to_string(v.yes)+
                R"(,"no":)"+std::to_string(v.no)+R"(,"unknown":)"+std::to_string(v.unknown)+
                R"(,"changes":)"+std::to_string(v.changes)+R"(,"last_change":)"+std::to_string(v.changedAt)+"}";
        }
        return out+"]";
    }
    string comparisonTail() const{
        string out=terminal.json()+sources.history()+lookupSummary()+yieldTail();
        if(sources.closedReads || sources.closedWrites)
            out+=R"(,"closed_transfers":{"writes":)"+std::to_string(sources.closedWrites)+
                 R"(,"reads":)"+std::to_string(sources.closedReads)+"}";
        if(sources.logicResults || sources.concatResults)
            out+=R"(,"value_operations":{"logical":)"+std::to_string(sources.logicResults)+
                 R"(,"concat":)"+std::to_string(sources.concatResults)+"}";
        bool anyOp=false;
        for(size_t op=0;op<sources.untrackedOps.size();++op)if(auto count=sources.untrackedOps[op]){
            out+=anyOp?",":R"(,"unmodeled_register_resets":{)";
            out+="\""+std::to_string(op)+"\":"+std::to_string(count);
            anyOp=true;
        }
        if(anyOp)out+="}";
        if(sources.recoveredCallers || sources.recoveredErrors)
            out+=R"(,"protected_transfers":{"unwinds":)"+std::to_string(sources.recoveredCallers)+
                 R"(,"errors":)"+std::to_string(sources.recoveredErrors)+"}";
        if(sources.lastExpiry)out+=R"(,"last_input_expiry":)"+std::to_string(sources.lastExpiry);
        if(sources.bufferReads || sources.bufferWrites || sources.rangeDrops)
            out+=R"(,"buffer_transfers":{"writes":)"+std::to_string(sources.bufferWrites)+
                  R"(,"reads":)"+std::to_string(sources.bufferReads)+
                  R"(,"dropped":)"+std::to_string(sources.rangeDrops)+"}";
        if(sources.coIn || sources.coOut)
            out+=R"(,"coroutine_inputs":)"+std::to_string(sources.coIn)+
                 R"(,"coroutine_outputs":)"+std::to_string(sources.coOut);
        if(sources.writes || sources.loads || sources.args || sources.returns || sources.discarded)
            out+=R"(,"transfers":{"writes":)"+std::to_string(sources.writes)+
                R"(,"loads":)"+std::to_string(sources.loads)+R"(,"arguments":)"+std::to_string(sources.args)+
                R"(,"returns":)"+std::to_string(sources.returns)+R"(,"dropped":)"+std::to_string(sources.discarded)+"}";
        if(peakRegisters)
            out+=R"(,"tracked_registers":{"peak":)"+std::to_string(peakRegisters)+
                R"(,"limit":)"+std::to_string(readSlots.size())+"}";
        if(sources.peakCells)
            out+=R"(,"tracked_slots":{"used":)"+std::to_string(sources.usedCells)+
                R"(,"peak":)"+std::to_string(sources.peakCells)+
                R"(,"tables":)"+std::to_string(sources.cells.size())+"}";
        if(sources.discarded)
            out+=R"(,"transfer_drops":{"per_table":)"+std::to_string(sources.slotDrops)+
                R"(,"total_cells":)"+std::to_string(sources.cellDrops)+
                R"(,"closures":)"+std::to_string(sources.closureDrops)+
                R"(,"registers":)"+std::to_string(registerDrops)+
                R"(,"upvalues":)"+std::to_string(sources.upvalueDrops)+"}";
        auto appendUses=[&](const char* label,const auto& items){
            if(items.empty())return;
            out+=label;
            bool first=true;
            for(const auto& item:items){
                if(!first)out+=",";
                first=false;
                out+="\""+item.first+"\":"+std::to_string(item.second);
            }
            out+="}";
        };
        appendUses(R"(,"input_consumers":{)",sources.nativeUses);
        appendUses(R"(,"table_consumers":{)",sources.tableConsumers);
        if(!linkedTotal)return out;
        out+=",\"late_input_count\":"+std::to_string(linkedTotal)+",\"late_inputs\":[";
        size_t first=linkedTotal>linkedTail.size()?linkedTotal-linkedTail.size():0;
        for(size_t i=first;i<linkedTotal;++i){
            if(i!=first)out+=",";
            out+=linkedTail[i%linkedTail.size()];
        }
        return out+"]";
    }
    int readCount=0,nextReadPC=-1,readDest=-1;
    bool readCall=false;
    int readResults=1;
    static constexpr size_t trailSize=16;
    StepLocation trail[trailSize]{};
    // A single observed first result. No table pointer or guest values
    // survive the return. Check the exact continuation before using it.
    struct TableReturn {
        size_t step=0;
        uintptr_t thread=0;
        int depth=0,caller=-1,next=-1,dest=-1,proto=-1,pc=-1,count=0;
    } tableReturn;
    void noteTableReturn(const lua_State* L,const Instruction* pc,int count) noexcept {
        const auto* ci=L->ci;
        if(ci<=L->base_ci || (ci->flags & LUA_CALLINFO_RETURN) || !ci->p)return;
        const auto* caller=ci-1;
        if(!isLua(caller) || !caller->p || !caller->savedpc)return;
        tableReturn={steps,reinterpret_cast<uintptr_t>(L->userdata),int(caller-L->base_ci),
            caller->p->bytecodeid,int(caller->savedpc-caller->p->code),int(ci->func-caller->base),
            ci->p->bytecodeid,int(pc-ci->p->code),count};
    }
    bool flushingLimit=false;
    RecentStep recent;
    int signalSerial=INT_MIN;
    using JobKey=std::pair<double,int>;
    std::map<JobKey,Job> jobs;
    std::unordered_map<int,std::set<JobKey>> waitingSignals;
    std::map<std::pair<int,string>,std::set<JobKey>> waitingChildren;
    std::unordered_map<lua_State*,JobKey> scheduled;
    std::unordered_map<uintptr_t,JobKey> remoteReplies;
    std::unordered_map<uintptr_t,string> taskNames;
    double now=0;
    size_t coroutineOutcomes[3]{};
    // Preserve a bounded suffix even when the per-outcome event quota
    // has been exhausted. Only primitive type tags and counts survive.
    struct YieldRecord {
        size_t step;
        uintptr_t child;
        int count,requested;
        bool wrapped;
        std::array<int,4> types;
        int argumentCount=0;
        std::array<int,4> argumentTypes{};
    };
    std::array<YieldRecord,64> yields{};
    string yieldTail() const{
        size_t total=coroutineOutcomes[1];
        if(total<=32)return {};
        size_t start=std::max<size_t>(32,total>yields.size()?total-yields.size():0);
        string out=R"(,"late_yields":[)";
        for(auto i=start;i<total;++i){
            const auto& y=yields[i%yields.size()];
            if(i!=start)out+=",";
            out+=R"({"index":)"+std::to_string(i+1)+R"(,"step":)"+std::to_string(y.step)+
                 R"(,"thread":)"+std::to_string(y.child)+R"(,"wrapped":)"+(y.wrapped?"true":"false")+
                 R"(,"result_count":)"+std::to_string(y.count);
            if(y.requested>=-1)out+=R"(,"requested_results":)"+std::to_string(y.requested);
            out+=R"(,"argument_count":)"+std::to_string(y.argumentCount)+R"(,"argument_type_ids":[)";
            for(int j=0;j<std::min(4,y.argumentCount);++j){
                if(j)out+=",";
                out+=std::to_string(y.argumentTypes[j]);
            }
            out+=R"(],"type_ids":[)";
            for(int j=0;j<std::min(4,y.count);++j){
                if(j)out+=",";
                out+=std::to_string(y.types[j]);
            }
            out+="]}";
        }
        return out+"]";
    }
    int protectedPeak=0,protectedCount=0;
    size_t lastProtected=0;
#ifndef LOGGER_ISOLATED
    static constexpr bool retainInputs=false;
#else
    bool effectsOnly=false,compact=false,floatAngle=false,retainInputs=false;
    size_t angleDifferences=0;
    size_t boundary=0;
    // One bit per instruction word, keyed by the compiler's prototype ID.
    // Populate before entering guest code. The step hook must not allocate.
    struct Coverage {
        struct Span { unsigned base=0, size=0; };
        std::vector<Span> spans;
        std::vector<uint64_t> bits;
        unsigned sites=0,last=0,writes=0,tables=0;
        bool ready=false;
        // Track aggregate integer keys across plain tables. Never invoke
        // __index/__newindex. Only aggregate counts leave the worker.
        // The ring holds finite numeric transitions and bytecode sites,
        // never references into guest memory. Compare in linear time on stop.
        static constexpr unsigned window=8192,history=window*2;
        unsigned runStride=0,runIndex=0,runStep=0,priorStep=0;
        struct Transition {
            double before,after;
            unsigned site,index,step;
            bool operator==(const Transition& rhs) const{
                return site==rhs.site && index==rhs.index && before==rhs.before && after==rhs.after;
            }
        };
        std::vector<Transition> tail;
        const Transition& sample(unsigned i) const {return tail[(numberPairs-window+i)%history];}
        // A repeated write site/index stream is evidence about control flow only.
        // Locate the earliest matching suffix, including partial cycles, then
        // extend it with one comparison per store. Keep no guest references.
        struct Run {unsigned start,step,previous;};
        Run locate(unsigned stride) const noexcept {
            if(runStride==stride && stride)return {runIndex,runStep,priorStep};
            unsigned start=numberPairs-window;
            unsigned low=numberPairs>history?numberPairs-history:0;
            while(start>low){
                auto& a=tail[(start-1)%history];
                auto& b=tail[(start-1+stride)%history];
                if(a.site!=b.site || a.index!=b.index)break;
                --start;
            }
            return {start,tail[start%history].step,start>low?tail[(start-1)%history].step:0};
        }
        void extendPattern(unsigned site,unsigned index) noexcept {
            if(runStride){
                const auto& ref=tail[(numberPairs-1-runStride)%history];
                if(ref.site==site && ref.index==index)return;
                runStride=0;
            }
            // A second window covers the delay between periodicity checks.
            if(numberPairs>=window && numberPairs%(window/2)==0){
                unsigned stride=numericPeriod(true);
                if(stride){
                    auto r=locate(stride);
                    runIndex=r.start;runStep=r.step;priorStep=r.previous;runStride=stride;
                }
            }
        }
        unsigned numericPeriod(bool locationsOnly=false) const{
            if(numberPairs<window)return 0;
            std::array<unsigned short,window> prefix{};
            auto same=[&](unsigned i,unsigned j){
                const auto& a=sample(i);
                const auto& b=sample(j);
                return locationsOnly ? a.site==b.site && a.index==b.index : a==b;
            };
            for(unsigned i=1;i<window;i++){
                unsigned j=prefix[i-1];
                while(j && !same(i,j))j=prefix[j-1];
                prefix[i]=j+same(i,j);
            }
            unsigned period=window-prefix.back();
            return period<=window/4 ? period : 0;
        }
        // Compare the same position in successive repetitions of the
        // address pattern. Bytecode sites and integer indices do not
        // identify objects, so this is never used to terminate execution.
        string storePattern() const{
            const unsigned stride=numericPeriod(true);
            if(!stride)return {};
            unsigned fixed=0,linear=0;
            for(unsigned i=0;i<stride;++i){
                double prev=sample(i).after;
                double delta=sample(i+stride).after-prev;
                if(!std::isfinite(delta))continue;
                bool same=true;
                for(unsigned j=i+stride;j<window;j+=stride){
                    const double value=sample(j).after;
                    if(value-prev!=delta){same=false;break;}
                    prev=value;
                }
                if(same){
                    if(delta==0)++fixed;
                    else ++linear;
                }
            }
            auto r=locate(stride);
            return R"(,"store_site_period":)"+std::to_string(stride)+
                   R"(,"store_pattern_start":)"+std::to_string(r.step)+
                   R"(,"store_pattern_previous":)"+std::to_string(r.previous)+
                   R"(,"store_pattern_count":)"+std::to_string(numberPairs-r.start)+
                   R"(,"store_fixed_slots":)"+std::to_string(fixed)+
                   R"(,"store_linear_slots":)"+std::to_string(linear);
        }
        std::vector<uint64_t> indices;
        unsigned distinctKeys=0,lastKey=0,numberPairs=0,differentNumbers=0,lastDifference=0;
        void arrayStore(const CallInfo* frame,Instruction word,unsigned step,unsigned site) noexcept {
            if(indices.empty())return;
            unsigned a=LUAU_INSN_A(word),b=LUAU_INSN_B(word),c=LUAU_INSN_C(word);
            if(a>=frame->p->maxstacksize || b>=frame->p->maxstacksize || !ttistable(frame->base+b))return;
            auto table=hvalue(frame->base+b);
            if(table->metatable || table->readonly)return;
            unsigned index=c+1;
            if(LUAU_INSN_OP(word)==LOP_SETTABLE){
                if(c>=frame->p->maxstacksize || !ttisnumber(frame->base+c))return;
                double n=nvalue(frame->base+c);
                if(!(n>=0 && n<1048576) || n!=std::trunc(n))return;
                index=unsigned(n);
            }
            auto& bitsForIndex=indices[index>>6];
            uint64_t mask=uint64_t(1)<<(index&63);
            if(!(bitsForIndex&mask)){bitsForIndex|=mask;++distinctKeys;lastKey=step;}
            if(!index || index>unsigned(table->sizearray))return;
            const TValue* before=table->array+(index-1);
            const TValue* after=frame->base+a;
            if(!ttisnumber(before) || !ttisnumber(after))return;
            double x=nvalue(before),y=nvalue(after);
            if(!std::isfinite(x) || !std::isfinite(y))return;
            tail[numberPairs%history]={x,y,site,index,step};
            ++numberPairs;
            extendPattern(site,index);
            if(x!=y){++differentNumbers;lastDifference=step;}
        }
        void prepare(const Proto* root){
            std::vector<const Proto*> todo{root};
            // More chunks can be compiled during this same run. Allocate
            // their coverage after the existing bitset, never over old sites.
            unsigned words=unsigned(bits.size()*64);
            ready=false;
            while(!todo.empty()){
                auto p=todo.back();
                todo.pop_back();
                unsigned id=p->bytecodeid;
                if(id>=65536 || unsigned(p->sizecode)>4*MiB-words)return;
                if(id>=spans.size())spans.resize(id+1);
                if(spans[id].size)continue;
                spans[id]={words,unsigned(p->sizecode)};
                words+=unsigned(p->sizecode);
                if(unsigned(p->sizep)>65536-todo.size())return;
                for(int j=0;j<p->sizep;++j)todo.push_back(p->p[j]);
            }
            bits.resize((words+63)/64);
            indices.resize(1048576/64);
            tail.resize(history);
            ready=true;
        }
        void observe(unsigned id,unsigned pc,unsigned op,unsigned step,const CallInfo* frame,Instruction insn) noexcept {
            if(!ready)return;
            if(id>=spans.size() || pc>=spans[id].size){ready=false;return;}
            unsigned index=spans[id].base+pc;
            auto& word=bits[index>>6];
            uint64_t mask=uint64_t(1)<<(index&63);
            if(!(word&mask)){word|=mask;++sites;last=step;}
            if(op==LOP_SETTABLE || op==LOP_SETTABLEN || op==LOP_SETTABLEKS || op==LOP_SETLIST)++writes;
            if(op==LOP_NEWTABLE || op==LOP_DUPTABLE)++tables;
            if(op==LOP_SETTABLE || op==LOP_SETTABLEN)arrayStore(frame,insn,step,index);
        }
        string summary() const{
            if(!ready || !sites)return {};
            return R"(,"visited_sites":)"+std::to_string(sites)+R"(,"last_new_site":)"+std::to_string(last)+
                   R"(,"table_store_ops":)"+std::to_string(writes)+R"(,"table_create_ops":)"+std::to_string(tables)+
                   R"(,"distinct_table_indices":)"+std::to_string(distinctKeys)+R"(,"last_new_index":)"+std::to_string(lastKey)+
                   R"(,"numeric_store_pairs":)"+std::to_string(numberPairs)+R"(,"numeric_store_changes":)"+std::to_string(differentNumbers)+
                   R"(,"last_numeric_store_change":)"+std::to_string(lastDifference)+
                   R"(,"numeric_store_period":)"+std::to_string(numericPeriod())+storePattern();
        }
    } coverage;
    struct NativeCount {
        string name;
        size_t calls=0,last=0;
        unsigned width=0;
        bool integerWrite=false;
        size_t comparedWrites=0,changedWrites=0,lastChangedWrite=0;
        // Pool counts by operation. Only compare the in-bounds byte range
        // the witnessed call is about to overwrite.
        size_t seen=0,sequential=0,untracked=0;
        unsigned low=0,high=0,previous=0,largest=0;
        size_t lastExpansion=0,lastNewOffset=0;
        // A bounded set of starting offsets per operation, pooled over all
        // buffer objects. No bytes or VM pointers leave the worker.
        std::vector<uint64_t> offsets;
        unsigned distinct=0,blockNew=0;
        unsigned blockLow=0,blockHigh=0,blockAdjacent=0;
        void observeRange(const TValue* args,size_t step,bool hasValue) noexcept {
            if(!ttisbuffer(args) || !ttisnumber(args+1))return;
            unsigned length=bufvalue(args)->len;
            double pos=nvalue(args+1);
            if(!(pos>=0 && pos+width<=length) || pos!=std::trunc(pos))return;
            unsigned offset=unsigned(pos);
            if(integerWrite && hasValue && ttisnumber(args+2)){
                double value=nvalue(args+2);
                if(value>=INT32_MIN && value<=UINT32_MAX && value==std::trunc(value)){
                    // The isolated build is little-endian x86-64. Compare
                    // only the bytes that the direct call intends to write.
                    uint32_t next=uint32_t(int64_t(value));
                    ++comparedWrites;
                    if(std::memcmp(bufvalue(args)->data+offset,&next,width)!=0){
                        ++changedWrites;lastChangedWrite=step;
                    }
                }
            }
            if(seen%4096==0)blockNew=0;
            if((offset>>6)<offsets.size()){
                auto& word=offsets[offset>>6];
                uint64_t bit=uint64_t(1)<<(offset&63);
                if(!(word&bit)){
                    word|=bit;
                    ++distinct;
                    ++blockNew;
                    lastNewOffset=step;
                }
            }else ++untracked;
            if(!seen || offset<low || offset>high)lastExpansion=step;
            if(!seen || offset<low)low=offset;
            high=std::max(high,offset);
            largest=std::max(largest,length);
            if(seen && offset==previous+width)++sequential;
            if(seen%4096==0){
                blockLow=blockHigh=offset;
                blockAdjacent=0;
            }else{
                blockLow=std::min(blockLow,offset);
                blockHigh=std::max(blockHigh,offset);
                if(offset==previous+width)++blockAdjacent;
            }
            previous=offset;
            ++seen;
        }
    };
    std::unordered_map<lua_CFunction,NativeCount> nativeCounts;
    // The registry owns each counter for the session. Cache only hits and
    // compare the full function pointer before reusing the entry.
    struct NativeSlot { lua_CFunction function=nullptr; NativeCount* count=nullptr; };
    NativeSlot nativeCache[256]{};
    NativeCount* nativeCounter(lua_CFunction fn) noexcept {
        auto key=reinterpret_cast<uintptr_t>(fn);
        auto& cached=nativeCache[((key>>4)^(key>>12))&255];
        if(cached.function==fn)return cached.count;
        auto it=nativeCounts.find(fn);
        if(it==nativeCounts.end())return nullptr;
        cached={fn,&it->second};
        return cached.count;
    }
    // Only witnessed direct CALLs. No stack growth, guest code or allocation,
    // including on the metered lightweight path.
    void countBuiltin(const lua_State* L,Instruction instruction) noexcept {
        const auto* frame=L->ci;
        auto op=LUAU_INSN_OP(instruction);
        if(op!=LOP_CALL && op!=LOP_CALLFB)return;
        int reg=LUAU_INSN_A(instruction);
        if(reg>=frame->p->maxstacksize || !iscfunction(frame->base+reg))return;
        if(auto* counter=nativeCounter(clvalue(frame->base+reg)->c.f)){
            ++counter->calls;
            counter->last=steps;
            if(counter->width){
                // B==0 forwards a dynamic result list up to the current top.
                // In that form live arguments can extend past maxstacksize.
                int b=LUAU_INSN_B(instruction);
                bool pair=b ? b>=3 && reg+2<frame->p->maxstacksize : L->top-frame->base>reg+2;
                bool hasValue=b ? b>=4 && reg+3<frame->p->maxstacksize : L->top-frame->base>reg+3;
                if(pair)counter->observeRange(frame->base+reg+1,steps,hasValue);
            }
        }
    }
    string nativeSummary() const{
        std::vector<const NativeCount*> recent;
        for(auto& pair:nativeCounts)if(pair.second.calls)recent.push_back(&pair.second);
        if(recent.empty())return {};
        std::sort(recent.begin(),recent.end(),[](auto a,auto b){return a->last>b->last;});
        string out=R"(,"recent_builtins":[)";
        for(size_t i=0;i<std::min<size_t>(16,recent.size());++i){
            auto& item=*recent[i];
            if(i)out+=",";
            out+=R"({"name":")"+item.name+R"(","calls":)"+std::to_string(item.calls)+
                 R"(,"last_step":)"+std::to_string(item.last);
            if(item.seen){
                if(item.comparedWrites)
                    out+=R"(,"compared_writes":)"+std::to_string(item.comparedWrites)+
                         R"(,"changed_writes":)"+std::to_string(item.changedWrites)+
                         R"(,"last_changed_write":)"+std::to_string(item.lastChangedWrite);
                out+=R"(,"range_calls":)"+std::to_string(item.seen)+
                     R"(,"min_offset":)"+std::to_string(item.low)+
                     R"(,"max_offset":)"+std::to_string(item.high)+
                     R"(,"max_length":)"+std::to_string(item.largest)+
                     R"(,"sequential":)"+std::to_string(item.sequential)+
                     R"(,"last_expansion":)"+std::to_string(item.lastExpansion)+
                     R"(,"distinct_offsets":)"+std::to_string(item.distinct)+
                     R"(,"untracked_offsets":)"+std::to_string(item.untracked)+
                     R"(,"last_new_offset":)"+std::to_string(item.lastNewOffset)+
                     R"(,"block_new_offsets":)"+std::to_string(item.blockNew)+
                     R"(,"block_count":)"+std::to_string(1+(item.seen-1)%4096)+
                     R"(,"block_low":)"+std::to_string(item.blockLow)+
                     R"(,"block_high":)"+std::to_string(item.blockHigh)+
                     R"(,"block_adjacent":)"+std::to_string(item.blockAdjacent);
            }
            out+="}";
        }
        return out+"]";
    }
    long long epochMs=std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
    // Wall time advances during guest computation too. Scheduler deadlines
    // remain in virtual frame time; a skipped wait adds only its virtual span.
    std::chrono::steady_clock::time_point wallOrigin=std::chrono::steady_clock::now();
    size_t wallReads=0,lastWallRead=0,frameReads=0,lastFrameRead=0,clockReads=0,lastClockRead=0;
    // Optional guest clock for paired replays. Host deadlines and CPU
    // accounting always use the real clocks, independent of this setting.
    bool replayEpoch=false;
    // Optional logical time for polling loops. Count guest clock queries,
    // not VM instructions, since recovered code has a different step count.
    unsigned replayTickUs=0;
    double replayElapsed() const {
        return now+double(wallReads+clockReads-1)*replayTickUs/1000000.0;
    }
    double wallElapsed(){
        ++wallReads;lastWallRead=steps;
        if(replayEpoch)return replayElapsed();
        return now+std::chrono::duration<double>(std::chrono::steady_clock::now()-wallOrigin).count();
    }
    long long timestampMs(){return epochMs+static_cast<long long>(wallElapsed()*1000);}
#endif
    long long wallStart=0;
    std::unordered_map<int,int> enumRefs;
    std::unordered_map<int,int> valueOrigins;
    std::map<std::pair<int,string>,int> derivedFields;
    std::map<std::pair<int,string>,int> lastPartWrite;
    std::unordered_map<int,std::set<int>> derivedInputs;
    size_t expressionBytes=0;
    void collectValue(int n,std::set<int>& inputs) const {
        if(!n || inputs.size()>=128)return;
        auto it=valueOrigins.find(n);
        if(it!=valueOrigins.end())inputs.insert(it->second);
        auto derived=derivedInputs.find(n);
        if(derived!=derivedInputs.end())inputs.insert(derived->second.begin(),derived->second.end());
    }
    int serial=0;
    bool mainWaitPending=false,backgroundPending=false;
    unsigned pendingTimers=0;
    int backgroundTicks=0,skippedWaits=0;
    struct WaitSample { double delay; int count; bool omitted; };
    std::unordered_map<uintptr_t,WaitSample> timerSamples;
    std::unordered_map<int,int> producers;
    std::unordered_map<string,int> stackIds;
    string stackKey;
    size_t stackBytes=0,previewBytes=0;
    // Separate reproducible seed source for Random.new() across isolated retries.
    int settingsRoots[2]={};
    std::unordered_set<string> onboarding,settingControls;
    int layeredClothing=-1;
    std::unordered_map<int,double> effectValues;
    uint64_t siteState=0;
    uint64_t replaySeed=0x52414e444f4dULL;
    std::mt19937_64 automaticSeeds, guidRandom;
    std::mt19937 paletteRandom{0x524258};
    size_t resultBytes=0;
    std::unordered_map<const void*,TableSnapshot> tables;
    int vectorPool=0;
    const void* vectorPoolIdentity=nullptr;
    std::map<string,unsigned,std::less<>> scalarSamples;
    unsigned scalarTotal=0;
    std::vector<string> valueNames;
    std::vector<string> fontFamilies;
    size_t fontBytes=0;
    string jsonLine;
    int decisionCount=0,linkedCount=0,nearbyCount=0;
    std::map<std::pair<int,int>,unsigned> nearbySites;
    int lastEffect=0;
    uintptr_t effectThread=0;
    size_t effectStep=0;
    bool decisionLimit=false;
    std::map<std::pair<int,int>,unsigned> decisionSites;
    CounterSlot<unsigned> decisionCache[128];
    std::unordered_map<const Proto*,FlowPlan> flowPlans;
    std::vector<FlowRegion> regions;
    size_t flowWords=0,numericSamples=0;
    const Proto* flowProto=nullptr;
    FlowPlan* currentFlow=nullptr;
    ThreadTrace mainTrace;
    std::unordered_map<uintptr_t,ThreadTrace> traces;
    size_t activeCount=0, pendingCount=0, summarySkipped=0, jsonBytes=0;
    bool summaryFull() const {
        return branches.size()+lines.size()+pendingCount+callCounts.size()>=16000;
    }
    string summaryLoss() const {
        return summarySkipped?",\"summary_partial\":true,\"summary_skipped\":"+std::to_string(summarySkipped):"";
    }
    CounterSlot<int> lineCache[256];
    CounterSlot<EdgeCounts> edgeCache[256];
    std::map<std::tuple<int,int,int,int,int>,int> callCounts;
    int callbackDepth=0, fires=0;
    int localPlayerId=0, mouseRef=0;
    int replayPeers=0;
    int entryScript=0;
    std::unordered_map<string,string> guestFiles;
    size_t guestFileBytes=0;
    bool stubInput=false;
    OfflineHttp http;
    string urlReport() const;
    EnvironmentProfile profile;
    string scriptPath="Workspace.Script";
    size_t initialHeap=0;
    std::unordered_set<int> cageInputs;
    double nextAvatarValidation=0;
    float topbarTransparency=.5f;
    std::unordered_map<string,std::set<int>> playerModes;
    std::unordered_map<string,std::vector<int>> selectionGroups;
    std::unordered_map<int,int> chatRequesters,chatCallbacks;
    int joinTarget=0,joinInstance=0,selectionRoot=0,bubbleSettings=0;
    bool joinPreview=false,loadingScreenRemoved=false,inspectMenuOpen=false;
    int listenerType=0,listenerValue=0;
    std::unordered_map<int,std::array<int,2>> audioCurves;
    struct MixerFrame {double at;std::array<double,3> p,forward;};
    std::unordered_map<int,MixerFrame> mixerFrames;
    std::unordered_map<int,float> walkStrength;
    std::unordered_map<int,std::unordered_set<int>> disabledStates;
    GuestInput input;
    std::unordered_set<int> dragging;
    struct TestRecord {
        string suite="Default",name,key,skip;
        std::vector<string> tags;
        std::vector<int> items;
        double timeout=30;
        int callback=0,passed=0,actual=LUA_REFNIL,expected=LUA_REFNIL;
        bool skipped=false;
    };
    struct TestRegistry {
        std::map<int,TestRecord> records;
        std::map<string,int> suites,ids;
        std::vector<int> order;
        int active=0,context=0,result=0;
        size_t work=0;
        bool running=false;
    } tests;
    int checkCount=0,checkWarnings=0,checkErrors=0;
    int navigationPads=255;
    std::unordered_map<string,int> inputObjects;
    bool clientStartup=false,loaded=true;
    std::unordered_set<int> experiencePrompts;
    bool inventoryPrompt=false;
    int loadedSignal=0;
    size_t cloneCount=0,cloneFields=0;
    struct Collection {
        int ref=0,root=0;
        double observed=-1;
        bool enabled=true;
        string query;
        std::unordered_set<int> current;
    };
    std::map<int,Collection> collections;
    size_t collectionWork=0;
    struct BoundAction {
        string name,title,description,image;
        int priority=2000,callback=0,inputs=0,position=0;
        bool touch=false;
    };
    std::vector<BoundAction> boundActions;
    std::map<std::pair<int,int>,std::pair<int,int>> motorValues;
    std::set<std::pair<int,int>> controllerButtons;
    std::map<int,int> touchpadModes;
    std::vector<int> closeCallbacks;
    std::unordered_map<string,int> sharedRegistry;
    std::map<std::pair<int,string>,int> teleportValues;
    std::map<std::pair<int,int>,int> rigJoints,rigAdjustments;
    std::map<int,std::vector<int>> ikChains;
    std::map<int,int> optionTables;
    std::map<int,std::array<std::array<float,3>,5>> fingerControls;
    std::map<int,int> dragStyles,dragPolicies;
    std::set<int> unlistedRules;
    struct LogEntry {string text,type;double time,timestamp;};
    std::deque<LogEntry> history;
    std::map<int,string> loggerPaths;
    std::map<string,int> loggerIds;
    std::map<int,std::multimap<int,int>> dragConstraints;
    struct PageState {
        int page=0;
        double anchor=0;
        bool byName=false;
        std::vector<int> sorted;
        std::map<int,double> order;
    };
    std::map<int,PageState> pageStates;
    std::map<int,int> layoutCallbacks;
    std::unordered_map<int,GuiBox> pageBounds;
    std::map<int,int> actionStates;
    int teleportGui=0;
    std::map<int,int> seatWelds;
    std::map<int,std::vector<int>> persistentPlayers;
    std::map<int,float> cameraRolls;
    struct AssetState {int signal=0;bool failed=false;};
    std::unordered_map<string,AssetState> offlineAssets;
    std::map<std::pair<string,bool>,std::pair<int,int>> tagSignals;
    std::unordered_map<int,int> bindableSignals;
    std::unordered_map<int,Connection> connections;
    std::unordered_map<int,std::vector<int>> ownedConnections;
    std::unordered_map<int,int> signals;
    std::unordered_map<int,string> signalLabels;
    std::map<std::tuple<int,bool,string>,int> observers;
    std::map<std::pair<int,bool>,int> changeSignals,childSignals;
    std::unordered_map<int,int> healthSignals,pathSignals;
    std::unordered_set<int> waitable;
    std::unordered_map<int,InstanceState> tree;
    std::unordered_map<int,std::vector<int>> children;
    bool summary = false;
    std::map<std::pair<int,int>, EdgeCounts> branches;
    std::map<std::pair<int,int>, int> lines;
    size_t heap = 0, bytes = 0, steps = 0, limit = 2000000;
    bool json = false, flow = false;
    int events = 0, objects = 0, handles = 0, threads = 1;
    std::unordered_set<string> used{"print","warn","loadstring","error","pcall","math","table","string","task","type","typeof","Enum","CFrame","Ray","Region3","DateTime","BrickColor","NumberRange","Color3","UDim","UDim2","Vector2","Vector3","Rect","Path2DControlPoint"};
    std::unordered_map<string, int> suffix;
    std::unordered_map<string,int> methodRefs;
    std::unordered_map<int, string> names;
    std::unordered_map<int, string> classes;
    std::unordered_map<string, int> services;
    std::unordered_map<const void*, string> builtinNames;
    std::unordered_map<const void*, int> refs;
    std::vector<string> roots = {"game", "workspace", "script"};
};

Session& session(lua_State* L) { return *static_cast<Session*>(lua_callbacks(L)->userdata); }

// Charge resized blocks only after realloc succeeds.
void* allocate(void* context, void* ptr, size_t oldSize, size_t size) {
    auto& s = *static_cast<Session*>(context);
    size_t base = s.heap - (ptr ? oldSize : 0);
    if (!size) {
        std::free(ptr);
        s.heap = base;
        return nullptr;
    }
    if (size > 64 * MiB - base) return nullptr;
    void* next = std::realloc(ptr, size);
    if (next) s.heap = base + size;
    return next;
}

// Preserve printable UTF-8. Invalid sequences and invisible direction
// controls stay byte escapes in observed Luau strings.
size_t visibleUtf8(string_view text, size_t i) {
    unsigned lead=static_cast<unsigned char>(text[i]);
    if (lead<0xc2 || lead>0xf4) return 0;
    size_t size=lead<0xe0 ? 2 : lead<0xf0 ? 3 : 4;
    if (text.size()-i<size) return 0;
    unsigned cp=lead & (0x7f >> size);
    for (size_t n=1;n<size;n++) {
        unsigned b=static_cast<unsigned char>(text[i+n]);
        if ((b & 0xc0)!=0x80) return 0;
        cp=(cp<<6)|(b&63);
    }
    if (cp<0xa0 || (size==3 && cp<0x800) || (size==4 && cp<0x10000) ||
        (cp>=0xd800 && cp<=0xdfff) || cp>0x10ffff || cp==0xfeff ||
        cp==0x061c || cp==0x200e || cp==0x200f ||
        (cp>=0x2028 && cp<=0x202e) || (cp>=0x2066 && cp<=0x2069)) return 0;
    return size;
}

void appendQuoted(string& out,string_view value,bool json) {
    out.push_back('"');
    for (size_t i=0;i<value.size();i++) {
        unsigned char c=static_cast<unsigned char>(value[i]);
        if (c>=128) {
            if (size_t width=visibleUtf8(value,i)) {
                out.append(value.data()+i,width);
                i+=width-1;
                continue;
            }
        }
        if (c == '\\' || c == '"') { out += '\\'; out += char(c); }
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (c == '\t') out += "\\t";
        else if (c < 32 || c >= 127) {
            char escaped[8];
            std::snprintf(escaped, sizeof escaped, json ? "\\u%04x" : "\\%03u", unsigned(c));
            out += escaped;
        } else out += char(c);
    }
    out.push_back('"');
}

string quote(string_view value, bool json = false) {
    string out;
    out.reserve(value.size()+2);
    appendQuoted(out,value,json);
    return out;
}

string missingMeta(const Session& s);
bool identifier(string_view s) {
    constexpr auto letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_";
    constexpr auto chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789";
    if (s.empty() || s.size() > 64 || !std::strchr(letters, s.front()) || s.find_first_not_of(chars) != string_view::npos)
        return false;
    for (auto word : {"and","break","do","else","elseif","end","false","for","function","if","in",
                      "local","nil","not","or","repeat","return","then","true","until","while","continue"})
        if (s == word) return false;
    return true;
}

string observedStack(lua_State* L,string_view kind,int* eventLine=nullptr);
[[noreturn]] void stop(Session& s,const char* message,lua_State* L=nullptr) {
    using std::to_string;
    // Reporting a partial summary must not replace the original stop reason.
    bool partial=s.flushingLimit && string_view(message)!="instruction budget";
    if(s.flushingLimit) message="instruction budget";
    int line=-1;
    uintptr_t thread=0;
    string extra,code=string("-- stopped: ")+message;
    if(L) {
        thread=reinterpret_cast<uintptr_t>(lua_getthreaddata(L));
        lua_Debug ar{};
        for(int i=0;i<32 && lua_getinfo(L,i,"l",&ar);++i)
            if(ar.currentline>0) {line=ar.currentline;break;}
        extra=observedStack(L,"limit");
    }
    if(s.flushingLimit && L && isLua(L->ci) && L->ci->savedpc) {
        const auto* frame=L->ci;
        int pc=int(frame->savedpc-frame->p->code)-1;
        code+=" before ƒ"+to_string(frame->p->bytecodeid)+" pc "+to_string(pc);
        extra+=",\"before_instruction\":true,\"proto\":"+to_string(frame->p->bytecodeid)+",\"pc\":"+to_string(pc);
    }
    if(line>0) code+=" at L"+to_string(line);
    if(s.summarySkipped)extra+=s.summaryLoss();
    else if(partial) extra+=",\"summary_partial\":true";
    if(s.json) {
        extra+=missingMeta(s)+s.vm.report()+s.ir.report();
        extra+=s.comparisonTail()+s.details.report(s.steps);
        if(L)extra+=",\"vm_depth\":"+to_string(lua_stackdepth(L));
        extra+=",\"protected_count\":"+to_string(s.protectedCount)+
               ",\"protected_peak\":"+to_string(s.protectedPeak)+
               ",\"last_protected_step\":"+to_string(s.lastProtected);
        size_t ready=0,delayed=0,waiting=0;
        for(const auto& entry:s.jobs){
            auto due=entry.first.first;
            if(!std::isfinite(due))++waiting;
            else if(due>s.now)++delayed;
            else ++ready;
        }
        extra+=",\"scheduler\":{\"ready\":"+to_string(ready)+",\"delayed\":"+to_string(delayed)+
            ",\"waiting\":"+to_string(waiting)+",\"returned\":"+to_string(s.coroutineOutcomes[0])+
            ",\"yielded\":"+to_string(s.coroutineOutcomes[1])+",\"errors\":"+to_string(s.coroutineOutcomes[2])+"}";
#ifdef LOGGER_ISOLATED
        extra+=s.nativeSummary()+s.coverage.summary()+s.terminal.trends()+s.terminal.branchWindow();
        if(s.angleDifferences)extra+=R"(,"angle_differences":)"+std::to_string(s.angleDifferences);
        extra+=",\"wall_reads\":"+to_string(s.wallReads)+",\"last_wall_step\":"+to_string(s.lastWallRead)+
               ",\"clock_reads\":"+to_string(s.clockReads)+",\"last_clock_step\":"+to_string(s.lastClockRead)+
               ",\"frame_reads\":"+to_string(s.frameReads)+",\"last_frame_step\":"+to_string(s.lastFrameRead);
#endif
        extra+=s.urlReport();
        string trail="[";
        size_t first=s.steps>Session::trailSize?s.steps-Session::trailSize:0;
#ifdef LOGGER_ISOLATED
        if(s.compact)first=s.steps;
#endif
        for(size_t i=first;i<s.steps;++i) {
            const auto& loc=s.trail[i%Session::trailSize];
            if(i>first) trail+=",";
            trail+="{\"thread\":"+to_string(loc.thread)+",\"proto\":"+to_string(loc.proto)+
                   ",\"pc\":"+to_string(loc.pc)+",\"line\":"+to_string(loc.line)+"}";
        }
        extra+=s.ir.archive(s.jsonBytes+extra.size()+trail.size()+code.size());
        if(s.dynamic)extra+=s.dynamic->report(s.steps,s.jsonBytes+extra.size()+trail.size()+code.size());
        int seq=std::min(s.events+1,20000);
#ifdef LOGGER_ISOLATED
        if(s.replay.enabled){
            extra+=s.replayReport()+replayCycle(L,s.flushingLimit);
            seq=s.events?2:1;
        }
#endif
        std::cout << "{\"seq\":" << seq
            << ",\"event\":\"limit\",\"thread\":" << thread << ",\"line\":" << line
            << ",\"reason\":" << quote(message,true) << ",\"observed_steps\":" << s.steps
            << ",\"step_limit\":" << s.limit << ",\"recent_steps\":" << trail << "]" << extra
            << ",\"code\":" << quote(code,true) << "}\n";
    } else std::cout << code << '\n';
    std::cout.flush();
    std::_Exit(3);
}

// Intern frame locations, never guest arguments, local values or host addresses.
string observedStack(lua_State* L,string_view kind,int* eventLine) {
    auto& s=session(L);
    if (!s.json || kind=="start" || kind=="step" || kind=="check" || kind=="return" ||
        kind=="condition" || kind=="condition_limit" || kind=="line_summary" || kind=="call_summary" || kind=="branch_summary")
        return {};
    const int depth=lua_stackdepth(L);
    // Session-wide proto indexes identify immutable definition
    // metadata. Use exact binary location keys and serialize frames only on misses.
    struct Location { int proto,line,definition,pc; const char* name; };
    Location locations[32];
    auto& key=s.stackKey;
    key.clear();
    auto part=[&](int n){key.append(reinterpret_cast<const char*>(&n),sizeof(n));};
    string edge;
    // Dynamic identities stay outside the interned stack, which describes locations.
    auto threadId=reinterpret_cast<uintptr_t>(lua_getthreaddata(L));
    const auto* trace=threadId==1?&s.mainTrace:nullptr;
    if(!trace) {
        auto it=s.traces.find(threadId);
        if(it!=s.traces.end()) trace=&it->second;
    }
    size_t cursor=trace?trace->active.size():0;
    string entries;
    int count=0;
    lua_Debug ar{};
    for(int level=0;level<depth && level<32;++level) {
        // "s" would also construct a source label, which the log never uses.
        if (!lua_getinfo(L,level,"lpn",&ar)) break;
        if(eventLine && *eventLine<0 && level<8 && ar.currentline>0) *eventLine=ar.currentline;
        if (ar.bytecodeid<0) {
            // Include named protected boundaries between observed Lua frames.
            if (ar.name && (string_view(ar.name)=="pcall" || string_view(ar.name)=="xpcall")) {
                int host=string_view(ar.name)=="pcall"?-2:-3;
                part(host);
                locations[count++]={host,-1,-1,-1,ar.name};
            }
            continue;
        }
        while(cursor && trace->active[cursor-1].depth>depth-level) --cursor;
        if(cursor) {
            const auto& call=trace->active[cursor-1];
            if(call.depth==depth-level && call.proto==ar.bytecodeid) {
                if(!entries.empty()) entries+=",";
                entries+=std::to_string(count);
                entries+=',';
                entries+=std::to_string(call.entry);
            }
        }
        auto& loc=locations[count++];
        loc={ar.bytecodeid,ar.currentline,(L->ci-level)->p->linedefined,-1,ar.name};
        // Same saved program counter convention as Luau's lua_getinfo.
        const auto* ci=L->ci-level;
        if(isLua(ci) && ci->p && ci->savedpc && ci->savedpc!=ci->p->code) {
            int pc=int(ci->savedpc-ci->p->code)-1;
            if(pc>=0 && pc<ci->p->sizecode) {
                loc.pc=pc;
                const auto& last=s.recent;
                if(edge.empty() && last.branch>=0 && last.proto==ar.bytecodeid && last.depth==depth-level &&
                   last.pc==pc && last.thread==reinterpret_cast<uintptr_t>(lua_getthreaddata(L)) &&
                   (kind=="output" || kind=="read" || kind=="write" || kind=="call" || kind=="blocked")) {
                    edge=",\"recent_branch\":{\"proto\":"+std::to_string(last.proto)+
                         ",\"pc\":"+std::to_string(last.branch)+",\"line\":"+std::to_string(last.branchLine)+
                         ",\"destination\":"+std::to_string(last.destination)+
                         ",\"outcome\":\""+(last.jumped?"jump":"fallthrough")+"\"";
                    // Only report the actual successor of this frame's last test.
                    // A nearby test alone doesn't prove that it guards the call.
                    if(s.terminal.count && kind=="output"){
                        const auto& t=s.terminal.rows[(s.terminal.count-1)%BranchTail::capacity];
                        if(t.thread==last.thread && t.proto==last.proto && t.depth==last.depth &&
                           t.pc==last.branch && t.target>t.fall && t.target<ci->p->sizecode &&
                           (t.result!=t.inverted?t.target:t.fall)==last.destination){
                            int stop=t.target;
                            if(last.jumped){
                                stop=-1;
                                int pos=t.fall;
                                for(int n=0;n<128 && pos<t.target;++n){
                                    auto w=ci->p->code[pos];
                                    auto op=LuauOpcode(LUAU_INSN_OP(w));
                                    int next=pos+Luau::getOpLength(op);
                                    if(next==t.target && op==LOP_JUMP)stop=Luau::getJumpTarget(w,pos);
                                    if(next==t.target && op==LOP_RETURN)stop=ci->p->sizecode;
                                    pos=next;
                                }
                            }
                            if(pc>=last.destination && pc<stop && stop<=ci->p->sizecode){
                                edge+=",\"guard\":{\"step\":"+std::to_string(t.step)+
                                    ",\"result\":"+(t.result?"true":"false")+
                                    ",\"left\":"+std::to_string(t.left.reg)+
                                    ",\"right\":"+std::to_string(t.right.reg)+
                                    ",\"op\":"+quote(t.symbol?t.symbol:"truthy",true)+
                                    ",\"lhs\":"+quote(t.left.text(),true)+",\"rhs\":"+quote(t.right.text(),true)+"}";
                            }
                        }
                    }
                    edge+="}";
                }
            }
        }
        part(loc.proto);
        part(loc.line);
        part(loc.pc);
    }
    if(!count) return {};
    if(depth>32) part(-4);
    if(!entries.empty()) edge+=",\"frame_calls\":["+entries+"]";
    auto known=s.stackIds.find(key);
    if(known!=s.stackIds.end())
        return edge+",\"stack_id\":"+std::to_string(known->second);
    string frames="[";
    for(int i=0;i<count;++i) {
        const auto& f=locations[i];
        if(i) frames+=",";
        if(f.proto<0) {
            frames+="{\"host\":"+quote(f.name,true)+"}";
            continue;
        }
        frames+="{\"proto\":"+std::to_string(f.proto)+",\"line\":"+std::to_string(f.line)
                +",\"definition\":"+std::to_string(f.definition);
        if(f.pc>=0) frames+=",\"pc\":"+std::to_string(f.pc);
        if(f.name && identifier(f.name)) frames+=",\"name\":"+quote(f.name,true);
        frames+="}";
    }
    if(depth>32) frames+=",{\"truncated\":true}";
    frames+="]";
    if(s.stackBytes+frames.size()>MiB) return ",\"stack_omitted\":true";
    int id=int(s.stackIds.size())+1;
    s.stackBytes+=frames.size();
    s.stackIds.emplace(key,id);
    return edge+",\"stack_id\":"+std::to_string(id)+",\"frames\":"+frames;
}

void emit(lua_State* L, const char* kind, const string& code, int line = -1, const string& extra = {}) {
    auto& s = session(L);
#ifdef LOGGER_ISOLATED
    if(s.replay.active){
        if(!s.replay.record(kind,code))stop(s,"replay event budget",L);
        s.replay.noteTimer(kind,reinterpret_cast<uintptr_t>(lua_getthreaddata(L)),s.now);
        if(!strcmp(kind,"ui_choices"))s.replay.field(extra);
        if(!strcmp(kind,"task_wait") || !strcmp(kind,"task_resume"))s.replay.field(extra);
        // The UI input metadata also carries heap usage before/after
        // collection. Compare the selected signal, not allocator telemetry.
        if(!strcmp(kind,"ui_input"))s.replay.field(std::to_string(s.uiChoice));
        s.replay.checkpoint();
        ++s.events; // retain logical event ids for model bookkeeping
        return;
    }
#endif
    if (s.events >= 19999) stop(s,"event budget",L);
    if ((s.bytes += code.size()) > 4 * MiB) stop(s,"display budget",L);
    ++s.events;
    if(s.details.enabled && (!strcmp(kind,"output") || !strcmp(kind,"call") || !strcmp(kind,"write") ||
       !strcmp(kind,"protected_error"))){
        bool printed=!strcmp(kind,"output");
        if(printed)s.details.output(L,s.steps,s.events);
        s.details.extend(s.steps,printed);
#ifdef LOGGER_ISOLATED
        if(s.compact && s.details.active(s.steps+1))s.boundary=s.steps;
#endif
    }
    if(s.vm.enabled)s.vm.event(L,kind,s.events,s.steps);
    if(s.ir.reason&&(!strcmp(kind,"output")||!strcmp(kind,"write")||!strcmp(kind,"call")))
        s.ir.keepEffect();
#ifdef LOGGER_ISOLATED
    if(s.effectsOnly && !s.compact && (!strcmp(kind,"call") || !strcmp(kind,"read") ||
       !strcmp(kind,"calculation") || !strcmp(kind,"write")))
    {
        s.sources.activeUntil=s.retainInputs?s.limit:std::max(s.sources.activeUntil,size_t(s.steps)+32768);
        s.sources.hardUntil=s.steps+8388608;
    }
#endif
    string stack;
    if(s.json) stack=observedStack(L,kind,&line);
    if(s.json && (s.summary || s.flow) &&
       (!strcmp(kind,"call") || !strcmp(kind,"read") || !strcmp(kind,"write") || !strcmp(kind,"calculation"))){
        s.lastEffect=s.events;
        s.effectThread=reinterpret_cast<uintptr_t>(lua_getthreaddata(L));
        s.effectStep=s.steps;
    }
    // Keep the fallback for event kinds without a recorded stack.
    if (line < 0 && stack.empty()) {
        lua_Debug ar{};
        for (int level = 0; level < 8 && lua_getinfo(L, level, "l", &ar); ++level)
            if (ar.currentline > 0) { line = ar.currentline; break; }
    }
    if(s.json) {
        // Build a complete record before writing. Keep flush semantics for live readers.
        auto& row=s.jsonLine;
        row.clear();
        row.reserve(96+code.size()+extra.size()+stack.size());
        row+="{\"seq\":";
        row+=std::to_string(s.events);
        row+=",\"event\":\"";
        row+=kind;
        row+="\",\"line\":";
        row+=std::to_string(line);
        row+=",\"thread\":";
        row+=std::to_string(reinterpret_cast<uintptr_t>(lua_getthreaddata(L)));
#ifdef LOGGER_ISOLATED
        if(s.effectsOnly)row+=",\"observed_steps\":"+std::to_string(s.steps);
#endif
        // Report only direct calls with a matching Lua CALL destination.
        // Do not infer use from a metamethod frame, callback or pcall wrapper.
        if(!strcmp(kind,"call") && L->ci>L->base_ci+1 && !isLua(L->ci)){
            auto parent=L->ci-1;
            if(isLua(parent) && parent->p && parent->savedpc &&
               parent->savedpc>parent->p->code && parent->savedpc<=parent->p->code+parent->p->sizecode){
                auto call=parent->savedpc[-1];
                if(LUAU_INSN_OP(call)==LOP_CALL && parent->base+LUAU_INSN_A(call)==L->ci->func &&
                   int(LUAU_INSN_C(call))-1==L->ci->nresults)
                    row+=R"(,"requested_results":)"+std::to_string(L->ci->nresults);
            }
        }
        if(s.opaqueGeometry && !strcmp(kind,"start"))row+=",\"opaque_geometry\":true";
        if(s.usedApproximation && !strcmp(kind,"error"))row+=",\"used_approximation\":true";
        row+=extra;
#ifdef LOGGER_ISOLATED
        if(s.replay.enabled && strcmp(kind,"start"))row+=s.replayReport();
#endif
        if(!strcmp(kind,"return") || !strcmp(kind,"error") || !strcmp(kind,"suspended"))
            row+=s.urlReport()+s.summaryLoss()+s.comparisonTail()+s.details.report(s.steps);
        if(s.skippedWaits && (!strcmp(kind,"return") || !strcmp(kind,"suspended") || !strcmp(kind,"error")))
            row+=R"(,"omitted_waits":)"+std::to_string(s.skippedWaits);
        row+=stack;
        row+=",\"code\":";
        appendQuoted(row,code,true);
        if((s.ir.reason||s.ir.needsPool)&&(!strcmp(kind,"return")||!strcmp(kind,"error")||!strcmp(kind,"suspended")))
            row+=s.ir.archive(s.jsonBytes+row.size());
        if(s.dynamic&&(!strcmp(kind,"return")||!strcmp(kind,"error")||!strcmp(kind,"suspended")))
            row+=s.dynamic->report(s.steps,s.jsonBytes+row.size());
        row+="}\n";
        s.jsonBytes+=row.size();
        std::cout.write(row.data(),row.size());
    } else std::cout << code << '\n';
    // Preserve completed activity on host cancellation without flushing every VM step.
    if (s.json && (string_view(kind) != "step" || (s.events % 128)==0))
        std::cout.flush();
}

string_view bytes(lua_State* L, int index) {
    size_t len = 0;
    auto p = lua_tolstring(L, index, &len);
    if (len > 16384) stop(session(L), "string budget",L);
    return {p, len};
}

// Rendering must never substitute a prefix for a real key, name or value.
// Semantic helpers still use bytes(), with the original per-key bound.
string_view stringData(lua_State* L,int index) {
    size_t len=0;
    const char* p=lua_tolstring(L,index,&len);
    return {p,len};
}
string displayString(lua_State* L,int index,size_t limit=16384) {
    auto raw=stringData(L,index);
    if(raw.size()<=limit) {
        auto rendered=quote(raw);
        if(rendered.size()<=65536-66) return rendered;
    }
    size_t n=std::min<size_t>(limit,512);
    return quote(raw.substr(0,n))+" --[[preview "+std::to_string(n)+"/"+std::to_string(raw.size())+" bytes]]";
}

// Display only. Escape non-text bytes and directional controls. Never compile
// or evaluate this buffer, and never use it to drive guest execution.
string blockedPreview(lua_State* L) {
    auto& s=session(L);
    if(!s.json || lua_type(L,1)!=LUA_TSTRING) return {};
    auto raw=stringData(L,1);
    string info=",\"source_bytes\":"+std::to_string(raw.size());
    if(s.previewBytes>=MiB) return info+",\"preview_omitted\":true";
    auto part=raw.substr(0,8192);
    string text;
    bool escaped=false;
    for(size_t i=0;i<part.size();) {
        unsigned char c=static_cast<unsigned char>(part[i]);
        if(c=='\n'||c=='\t'||(c>=32 && c<127)) {
            text+=char(c);
            ++i;
        } else if(c=='\r' && i+1<part.size() && part[i+1]=='\n') {
            text+='\n';
            i+=2;
        } else if(size_t n=visibleUtf8(part,i)) {
            text.append(part.data()+i,n);
            i+=n;
        } else {
            char buf[6];
            std::snprintf(buf,sizeof buf,"\\%03u",unsigned(c));
            text+=buf;
            escaped=true;
            ++i;
        }
    }
    auto encoded=quote(text,true);
    if(encoded.size()>MiB-s.previewBytes) return info+",\"preview_omitted\":true";
    s.previewBytes+=encoded.size();
    return info+",\"preview_bytes\":"+std::to_string(part.size())+
        ",\"preview\":"+encoded+(escaped?",\"preview_escaped\":true":"");
}

Object* object(lua_State* L, int i) {
    return static_cast<Object*>(lua_touserdatatagged(L, i, ProxyTag));
}

string fresh(Session&,string);
const char* uiType(lua_State*,int);
const char* engineType(lua_State*,int);
const char* enumTypeName(lua_State*,int);
string showEngine(lua_State*,int,std::set<int>*);
void rememberResult(lua_State*,const string&,bool call=false,int count=1);
void observeCalculation(lua_State*,string_view,int count=1,bool library=false);
void observeVectorRead(lua_State* L,string_view key);

// Register value metatable slots separately from public API functions.
// Luau also registers vector_index as an anonymous native callback.
void bindValueSlot(lua_State* L,const char* slot,lua_CFunction fn,int captures=0){
    string_view key=slot;
    const char* name=(key=="__index" || key=="__namecall")?nullptr:slot;
    lua_pushcclosure(L,fn,name,captures);
    lua_setfield(L,-2,slot);
}

// Extracted value methods are fresh closures. Keep display names on
// the closure itself so a collected callback cannot leave a stale pointer.
static char methodLabelTag;
void labelMethod(lua_State* L,lua_CFunction fn,int n,const string& expr){
    lua_pushlightuserdata(L,&methodLabelTag);
    lua_pushlstring(L,expr.data(),expr.size());
    // debug.info reports the member name. Keep the qualified label for replay.
    auto dot=expr.rfind('.');
    const char* label=lua_tostring(L,-1);
    lua_pushcclosure(L,fn,dot==string::npos?label:label+dot+1,n+2);
}
int valueMethod(lua_State* L,const char* base,string_view method,lua_CFunction call,int family){
    lua_pushlstring(L,method.data(),method.size());
    lua_pushinteger(L,family);
    labelMethod(L,call,2,string(base)+"."+string(method));
    return 1;
}
constexpr int CollectionTag=63, AdRewardTag=64;
static_assert(AdRewardTag!=CollectionTag && AdRewardTag<LUA_UTAG_LIMIT);
const int* collectionId(lua_State* L,int index){
    return static_cast<const int*>(lua_touserdatatagged(L,index,CollectionTag));
}
struct CatalogParams { int name; };
const CatalogParams* catalogParams(lua_State* L,int index){
    return static_cast<const CatalogParams*>(lua_touserdatatagged(L,index,54));
}
struct UserValue { int64_t id,domainId; int domain,name; };
const UserValue* userData(lua_State* L,int index){
    return static_cast<const UserValue*>(lua_touserdatatagged(L,index,60));
}
struct Waypoint {
    int action,name;
    float pos[3];
    size_t len;
    const char* label() const {return reinterpret_cast<const char*>(this+1);}
};
const Waypoint* waypoint(lua_State* L,int i){return static_cast<const Waypoint*>(lua_touserdatatagged(L,i,61));}
const int* webParams(lua_State* L,int i){return static_cast<const int*>(lua_touserdatatagged(L,i,62));}
struct AdRewardValue {int64_t product;int name;};
const AdRewardValue* adReward(lua_State* L,int i){
    return static_cast<const AdRewardValue*>(lua_touserdatatagged(L,i,AdRewardTag));
}
struct ContentValue {
    int name;
    int resource;
    size_t length;
    string_view uri()const{return {reinterpret_cast<const char*>(this+1),length};}
};
const ContentValue* contentValue(lua_State* L,int index){
    return static_cast<const ContentValue*>(lua_touserdatatagged(L,index,55));
}
struct RayResult {
    int id,name,material,face;
    float distance;
    std::array<double,3> p,normal;
};
const RayResult* rayResult(lua_State* L,int index){
    return static_cast<const RayResult*>(lua_touserdatatagged(L,index,59));
}
struct QueryValue {
    int name;
    size_t slot;
    bool overlap;
    const char* type()const{return overlap?"OverlapParams":"RaycastParams";}
};
const QueryValue* queryValue(lua_State* L,int index){
    return static_cast<const QueryValue*>(lua_touserdatatagged(L,index,56));
}
struct CapabilityValue {uint64_t mask;int name;};
const CapabilityValue* capabilityValue(lua_State* L,int i){
    return static_cast<const CapabilityValue*>(lua_touserdatatagged(L,i,58));
}
// Engine exceptions carry the message itself. Argument validation in
// Luau's auxiliary library still supplies the calling source location.
template<class... Args>
[[noreturn]] void engineError(lua_State* L,const char* fmt,Args... args){
    if constexpr(sizeof...(Args)==0)lua_pushstring(L,fmt);
    else lua_pushfstringL(L,fmt,args...);
    lua_error(L);
}
struct SharedValue {int name;};
const SharedValue* sharedValue(lua_State* L,int i){
    return static_cast<const SharedValue*>(lua_touserdatatagged(L,i,57));
}
struct DockInfo {
    int name=0, state=0;
    bool enabled=false, overrideRestore=false;
    std::array<int32_t,4> size{};
};
const DockInfo* dockInfo(lua_State* L,int i){
    return static_cast<const DockInfo*>(lua_touserdatatagged(L,i,51));
}
struct Descriptor {
    bool tween=false;
    int name=0,family=0,first=0,second=0,cache=-1;
    float duration=1,delay=0;
    int repeat=0;
    bool reverse=false;
};
Descriptor* descriptor(lua_State* L,int i){
    return static_cast<Descriptor*>(lua_touserdatatagged(L,i,48));
}
// Value snapshots. One point denotes a keypoint, two or more a sequence.
struct SequencePoint {
    float time=0, x=0, y=0, z=0;
    bool operator==(const SequencePoint& b)const{
        return time==b.time && x==b.x && y==b.y && z==b.z;
    }
};
struct SequenceValue {
    bool color=false;
    int count=1,name=0,slot=0;
    SequencePoint points[20]{};
    const char* type()const{
        if(color)return count==1?"ColorSequenceKeypoint":"ColorSequence";
        return count==1?"NumberSequenceKeypoint":"NumberSequence";
    }
};
SequenceValue* sequenceValue(lua_State* L,int index){
    return static_cast<SequenceValue*>(lua_touserdatatagged(L,index,49));
}


bool testObject(string_view cls){
    return cls=="TestSuite" || cls=="TestCase" || cls=="TestExecutionContext" ||
           cls=="TestResult" || cls=="TestFailure" || cls=="TestRunResult";
}
#include "vectors.inc"

// Only link actual proxy identities and recorded table versions. Matching
// rendered variable names or equal scalar values is not evidence of a flow.
using Sources=std::set<int>;
void addProducer(Session& s,Sources& inputs,int id) {
    auto it=s.producers.find(id);
    if(it!=s.producers.end() && inputs.size()<=128) inputs.insert(it->second);
}
string originMeta(const Sources& inputs,bool partial=false) {
    if(inputs.empty()) return partial?",\"inputs_partial\":true":"";
    string out=",\"inputs\":[";
    int count=0;
    for(int seq:inputs) {
        if(count==128) break;
        if(count++) out+=",";
        out+=std::to_string(seq);
    }
    return out+(partial || inputs.size()>128?"],\"inputs_partial\":true":"]");
}
bool sampleCalculation(lua_State* L,string_view method){
    auto& s=session(L);
    if(!s.json || s.scalarTotal>=256 || s.events>=19000 || s.bytes>3*MiB)return false;
    auto& sampled=s.scalarSamples[string(method)];
    if(sampled>16)return false;
    if(sampled++==16){
        emit(L,"calculation","-- "+string(method)+" sample limit (16)",-1,",\"sample_limit\":true");
        return false;
    }
    return true;
}
#include "ui_values.inc"
#include "tables.inc"
#include "enum.inc"

string show(lua_State* L, int i, TableVisit* visit, int depth) {
    auto& s = session(L);
    if(auto co=lua_tothread(L,i)) {
        auto it=s.taskNames.find(reinterpret_cast<uintptr_t>(lua_getthreaddata(co)));
        if(it!=s.taskNames.end()) return it->second;
        if(co==L) return "coroutine.running()";
    }
    switch (lua_type(L, i)) {
    case LUA_TTABLE: {
        if (visit) {
            auto value=showTable(L,i,*visit,depth);
            if(visit->sources && visit->sources->size()<=128)
                visit->sources->insert(s.tables.at(lua_topointer(L,i)).lastEvent);
            return value;
        }
        TableVisit root;
        return showTable(L,i,root,0);
    }
    case LUA_TNIL: return "nil";
    case LUA_TBOOLEAN: return lua_toboolean(L, i) ? "true" : "false";
    case LUA_TNUMBER: return numberText(lua_tonumber(L,i));
    case LUA_TSTRING: return displayString(L,i);
    default:
        if(auto q=sequenceValue(L,i)){
            if(visit && visit->sources)s.collectValue(q->name,*visit->sources);
            if(!q->name)return q->color?"ColorSequence.new(Color3.new(1, 1, 1))":
                "NumberSequence.new("+numberText(q->points[0].x)+")";
            auto expr=s.valueNames.at(q->name-1);
            if(q->slot)expr+=".Keypoints["+std::to_string(q->slot)+"]";
            return expr;
        }
        if(auto g=geometryValue(L,i)){
            if(visit && visit->sources && visit->sources->size()<128)s.collectValue(g->name,*visit->sources);
            if(!g->name)return string(g->type())+".new("+geometryBits(*g,true)+")";
            return s.valueNames.at(g->name-1);
        }
        if(auto id=collectionId(L,i)){
            if(visit && visit->sources)s.collectValue(*id,*visit->sources);
            return s.valueNames.at(*id-1);
        }
        if(auto p=catalogParams(L,i)){
            if(visit && visit->sources)s.collectValue(p->name,*visit->sources);
            return s.valueNames.at(p->name-1);
        }
        if(auto p=waypoint(L,i)){
            if(visit && visit->sources)s.collectValue(p->name,*visit->sources);
            return s.valueNames.at(p->name-1);
        }
        if(auto ref=webParams(L,i)){
            if(visit && visit->sources)s.collectValue(*ref,*visit->sources);
            return s.valueNames.at(*ref-1);
        }
        if(auto d=userData(L,i)){
            if(visit && visit->sources)s.collectValue(d->name,*visit->sources);
            return s.valueNames.at(d->name-1);
        }
        if(auto d=adReward(L,i)){
            if(visit && visit->sources)s.collectValue(d->name,*visit->sources);
            return s.valueNames.at(d->name-1);
        }
        if(auto d=contentValue(L,i)){
            if(!d->name)return "Content.none";
            if(visit && visit->sources)s.collectValue(d->name,*visit->sources);
            return s.valueNames.at(d->name-1);
        }
        if(auto d=rayResult(L,i)){
            if(visit && visit->sources)s.collectValue(d->name,*visit->sources);
            return s.valueNames.at(d->name-1);
        }
        if(auto d=queryValue(L,i)){
            if(visit && visit->sources)s.collectValue(d->name,*visit->sources);
            return s.valueNames.at(d->name-1);
        }
        if(auto cap=capabilityValue(L,i)){
            if(visit && visit->sources)s.collectValue(cap->name,*visit->sources);
            return cap->name?s.valueNames.at(cap->name-1):"SecurityCapabilities.new()";
        }
        if(auto st=sharedValue(L,i)){
            if(visit && visit->sources)s.collectValue(st->name,*visit->sources);
            return s.valueNames.at(st->name-1);
        }
        if(auto dock=dockInfo(L,i)){
            if(visit && visit->sources)s.collectValue(dock->name,*visit->sources);
            return session(L).valueNames.at(dock->name-1);
        }
        if(auto d=descriptor(L,i)){
            if(visit && visit->sources && visit->sources->size()<128)s.collectValue(d->name,*visit->sources);
            return d->name?s.valueNames.at(d->name-1):"nil";
        }
        if(auto e=enumHandle(L,i))return enumLabel(*e);
        if(auto key=variantCurveKey(L,i)){
            if(visit && visit->sources)s.collectValue(key->name,*visit->sources);
            return s.valueNames.at(key->name-1);
        }
        if(auto key=curveKey(L,i))return session(L).valueNames.at(key->name-1);
        if(engineType(L,i))return showEngine(L,i,visit?visit->sources:nullptr);
        if(visit && visit->sources && visit->sources->size()<128){
            auto value=vec(L,i);auto ui=uiValue(L,i);
            int n=value?value->nameIndex:ui?ui->nameIndex:0;
            s.collectValue(n,*visit->sources);
        }
        if(auto v=shortVector(L,i)){
            if(visit && visit->sources && visit->sources->size()<128)s.collectValue(v->nameIndex,*visit->sources);
            return v->nameIndex?s.valueNames.at(v->nameIndex-1):v->literal();
        }
        if (auto v = uiValue(L,i)) return uiText(s,*v);
        if (auto v = vec(L, i)) return v->nameIndex ? s.valueNames.at(v->nameIndex-1) : vectorText(*v);
        if (auto obj = object(L, i)) {
            if(visit && visit->sources) addProducer(s,*visit->sources,obj->id);
            return s.names.at(obj->id);
        }
        const void* key = lua_topointer(L, i);
        if (!key) return "opaqueValue";
        if(lua_type(L,i)==LUA_TBUFFER){
            auto found=s.bufferNames.find(key);
            if(found!=s.bufferNames.end()){
                if(visit && visit->sources)visit->sources->insert(found->second.second);
                return found->second.first;
            }
        }
        if(lua_isfunction(L,i)){
            auto c=clvalue(luaA_toobject(L,i));
            if(c->isC && c->nupvalues>=2){
                auto label=c->c.upvals+c->nupvalues-1;
                if(ttislightuserdata(label-1) && pvalue(label-1)==&methodLabelTag && ttisstring(label))
                    return string(svalue(label),tsvalue(label)->len);
            }
            auto named=s.builtinNames.find(key);
            if(named!=s.builtinNames.end())return named->second;
        }
        if (!s.refs.count(key)) {
            lua_ref(L, i); // Keep opaque handles stable for this run.
            s.refs[key] = ++s.handles;
            if (lua_isfunction(L, i)) {
                lua_Debug ar{};
                int level = i < 0 ? i : i - lua_gettop(L) - 1;
                if (lua_getinfo(L, level, "sap", &ar))
                    emit(L, "callback", "-- callback" + std::to_string(s.handles)
                         + " defined at line " + std::to_string(ar.linedefined)
                         + " (" + std::to_string(ar.nparams) + (ar.isvararg ? " + varargs)" : " params)"),
                         ar.linedefined > 0 ? ar.linedefined : 0,
                         ",\"callback_id\":" + std::to_string(s.handles) +
                         ",\"proto\":" + std::to_string(ar.bytecodeid) +
                         ",\"params\":" + std::to_string(ar.nparams) +
                         ",\"vararg\":" + (ar.isvararg ? "true" : "false"));
            }
        }
        return string(lua_isfunction(L, i) ? "callback" : "opaque") + std::to_string(s.refs.at(key));
    }
}

string arguments(lua_State* L, int first,Sources* inputs=nullptr,bool* partial=nullptr) {
    string result;
    int last = lua_gettop(L);
    TableVisit visit;
    visit.sources=inputs;
    for (int i = first; i <= last; ++i) {
        string value=show(L,i,&visit);
        // Reserve room for a notice, never cut a quoted value in half.
        if(result.size()+value.size()+2>65536-64) {
            if(partial) *partial=true;
            result+=" --[["+std::to_string(last-i+1)+" arguments omitted]]";
            break;
        }
        if(i!=first) result+=", ";
        result+=value;
    }
    return result;
}

#include "spatial.inc"
string showEngine(lua_State* L,int i,Sources* sources){
    auto& s=session(L);
    auto value=engine(L,i);
    if(sources && sources->size()<128 && value->name) sources->insert(s.valueOrigins.at(value->name));
    return engineText(s,*value);
}

// Scalars have no stable object identity. Keep the captured result on its
// own call, never infer a dependency from another occurrence of that number.
string scalarResult(lua_State* L,int count=1){
    string result;
    for(int i=-count;i<0;++i){
        if(i!=-count)result+=", ";
        switch(lua_type(L,i)){
        case LUA_TNUMBER:result+=numberText(lua_tonumber(L,i));break;
        case LUA_TBOOLEAN:result+=lua_toboolean(L,i)?"true":"false";break;
        case LUA_TNIL:result+="nil";break;
        case LUA_TVECTOR:
        case LUA_TUSERDATA:{
            auto v=vec(L,i);
            if(!v || count!=2)return {};
            result+=vectorText(*v);
            break;
        }
        default:return {};
        }
    }
    return result;
}
string scalarMeta(lua_State* L){
    string value=scalarResult(L);
    return value.empty()?string():",\"scalar_result\":"+quote(value,true);
}
// __index keeps the field name in slot 2. Read the existing result only.
void observeVectorRead(lua_State* L,string_view key){
    if(!sampleCalculation(L,key))return;
    auto& s=session(L);
    auto integer=shortVector(L,1);
    auto x=integer?Vec{}:checked(L,1);
    int id=integer?integer->nameIndex:x.nameIndex;
    Sources inputs;
    s.collectValue(id,inputs);
    string base=id?s.valueNames.at(id-1):integer?integer->literal():vectorText(x);
    string expr=key=="tostring"?"tostring("+base+")":base+"."+string(key);
    string value=key=="tostring"?quote(bytes(L,-1)):key=="Unit"?vectorText(checked(L,-1)):scalarResult(L);
    ++s.scalarTotal;
    emit(L,"calculation",expr,-1,",\"scalar_result\":"+quote(value,true)+originMeta(inputs));
    if(key!="tostring")rememberResult(L,expr);
}
void observeCalculation(lua_State* L,string_view method,int count,bool library){
    auto& s=session(L);
    if(!s.json || s.scalarTotal>=256 || s.events>=19000 || s.bytes>3*MiB)return;
    const int args=lua_gettop(L)-count;
    if(args<1 || args>4 || method.size()>32)return;
    if(!sampleCalculation(L,method))return;
    Sources inputs;
    TableVisit visit;
    visit.sources=&inputs;
    string expr;
    for(int i=1;i<=args;++i){
        int k=lua_type(L,i);
        if(k!=LUA_TNUMBER && k!=LUA_TBOOLEAN && k!=LUA_TNIL &&
           !vec(L,i) && !engine(L,i) && !enumHandle(L,i))return;
        string arg=show(L,i,&visit);
        if(i==1)expr=library?"vector."+string(method)+"("+arg:arg+":"+string(method)+"(";
        else expr+=((i>2 || library)?", ":"")+arg;
    }
    auto result=count==1?vec(L,-1):std::nullopt;
    auto value=result?vectorText(*result):scalarResult(L,count);
    if(value.empty() || expr.size()>768)return;
    ++s.scalarTotal;
    string arity=R"(,"result_count":)"+std::to_string(count);
    if(L->ci>L->base_ci && !isLua(L->ci))
        arity+=R"(,"requested_results":)"+std::to_string(L->ci->nresults);
    emit(L,"calculation",expr+")",-1,",\"scalar_result\":"+quote(value,true)+arity+originMeta(inputs));
    rememberResult(L,expr+")",true,count);
}
string fresh(Session& s, string hint) {
    if (!identifier(hint)) hint = "value";
    if (hint[0] >= 'A' && hint[0] <= 'Z') hint[0] += 'a' - 'A';
    if (!identifier(hint) || hint.find("callback") == 0 || hint.find("opaque") == 0 || hint == "_") hint = "value";
    if(hint=="vector")hint="vec"; // Keep Luau's vector library visible.
    int& n = s.suffix[hint];
    string result;
    do { ++n; result = n == 1 ? hint : hint + std::to_string(n); }
    while (!s.used.insert(result).second);
    return result;
}

string makeObject(lua_State* L, string name = {}, string hint = {}) {
    auto& s = session(L);
    int id = ++s.objects;
    if (name.empty()) name = fresh(s, hint);
    s.used.insert(name);
    lua_newtable(L);
    int fields = lua_ref(L, -1);
    lua_pop(L, 1);
    auto obj = static_cast<Object*>(lua_newuserdatatagged(L, sizeof(Object), ProxyTag));
    *obj = {id, fields};
    luaL_getmetatable(L, "KarityObject");
    lua_setmetatable(L, -2);
    s.names.emplace(id, name);
    return name;
}

string access(lua_State* L) {
    if (lua_type(L, 2) == LUA_TSTRING && identifier(bytes(L, 2)))
        return show(L, 1) + "." + string(bytes(L, 2));
    return show(L, 1) + "[" + show(L, 2) + "]";
}

char nilMarker;
void disconnectOwner(lua_State* L,int owner);
// The old field is on top. Only native value types may run equality
// here. Never invoke a guest table's __eq while recording an assignment.
bool changedValue(lua_State* L) {
    if(lua_isnil(L,-1) || lua_tolightuserdata(L,-1)==&nilMarker) return !lua_isnil(L,3);
    // Property-change bookkeeping must not emit a guest comparison.
    if(auto a=contentValue(L,-1)){
        auto b=contentValue(L,3);
        return !b || a->resource!=b->resource || a->uri()!=b->uri();
    }
    if(auto x=uiValue(L,-1))return !sameUI(x,uiValue(L,3));
    if(auto x=sequenceValue(L,-1)){
        auto y=sequenceValue(L,3);
        return !y || x->color!=y->color || x->count!=y->count ||
            !std::equal(x->points,x->points+x->count,y->points);
    }
    if((engine(L,-1) && engine(L,3)) || (vec(L,-1) && vec(L,3)))
        return !lua_equal(L,-1,3);
    return !lua_rawequal(L,-1,3);
}
void recordChange(lua_State*,int,bool,bool,const string&,int oldParent=0,const Sources& inputs={},bool method=false);
void recordChildren(lua_State*,int,bool,const std::vector<int>&,const string&);
void childAvailable(lua_State*,int);
int pushSequence(lua_State*,const SequenceValue&);
#include "instance.inc"
#include "random.inc"
#include "layout.inc"
namespace solid { double volume(const Shape&,V3); }
#include "physical.inc"
// Resolve savedpc against this frame's own bytecode. It can point past
// an AUX word. A different optimization level has unrelated PC offsets.
string failureSite(lua_State* L){
    using std::to_string;
    const auto* frame=L->ci;
    if(!isLua(frame) || !frame->p || !frame->savedpc || frame->base!=L->base)return {};
    const auto* p=frame->p;
    if(p->sizecode<=0 || p->sizecode>262144)return {};
    const int end=int(frame->savedpc-p->code);
    if(end<=0 || end>p->sizecode)return {};
    int pc=-1,join=-1,n=0;
    std::array<int,16> recent{};
    for(int i=0;i<p->sizecode;){
        auto word=p->code[i];
        auto op=LuauOpcode(LUAU_INSN_OP(word));
        const int next=i+Luau::getOpLength(op);
        if(next>p->sizecode)return {};
        if(next==end)pc=i;
        if(next<end)recent[n++%16]=i;
        const int target=Luau::getJumpTarget(word,i);
        if(target<end)join=std::max(join,target);
        i=next;
    }
    if(pc<0)return {};
    const auto word=p->code[pc];
    auto op=LuauOpcode(LUAU_INSN_OP(word));
    const bool call=op==LOP_CALL || op==LOP_CALLFB;
    const bool read=op==LOP_GETTABLEKS || op==LOP_GETTABLE || op==LOP_GETTABLEN;
    const bool write=op==LOP_SETTABLEKS || op==LOP_SETTABLE || op==LOP_SETTABLEN;
    if(!call && !read && !write)return {};
    const int reg=call?LUAU_INSN_A(word):LUAU_INSN_B(word);
    if(reg>=p->maxstacksize || reg+1>=lua_gettop(L))return {};
    const auto* v=frame->base+reg;
    if(!ttisnil(v) && !(call && ttistable(v) && !hvalue(v)->metatable))return {};
    string out=R"(,"failure_site":{"proto":)"+to_string(p->bytecodeid)+
        R"(,"pc":)"+to_string(pc)+R"(,"register":)"+to_string(reg)+
        R"(,"operation":")"+(call?"call":read?"index":"assign")+
        R"(","operand":")"+(ttisnil(v)?"nil":"plain_table")+"\"";
    // Inspect raw slots only. Do not expose guest keys, invoke a metamethod
    // or scan an unbounded table while unwinding an error.
    auto describeTable=[&](const LuaTable* t){
        if(t->sizearray<=4096 && sizenode(t)<=4096-t->sizearray){
            int entries=0,functions=0,strings=0,numbers=0;
            auto visit=[&](const TValue* x,int keyType){
                if(ttisnil(x))return;
                ++entries;
                strings+=keyType==LUA_TSTRING;
                numbers+=keyType==LUA_TNUMBER;
                functions+=ttisfunction(x);
            };
            for(int i=0;i<t->sizearray;++i)visit(t->array+i,LUA_TNUMBER);
            for(int i=0;i<sizenode(t);++i)visit(&t->node[i].val,t->node[i].key.tt);
            out+=R"(,"table_entries":)"+to_string(entries)+R"(,"function_entries":)"+to_string(functions)+
                 R"(,"string_keys":)"+to_string(strings)+R"(,"number_keys":)"+to_string(numbers);
        }
    };
    if(ttistable(v))describeTable(hvalue(v));
    // The compiler can copy the first result through locals before a
    // subsequent call. Follow only straight-line moves and vararg loads
    // above the tracked slot, stopping at any control-flow join.
    if(ttistable(v)){
        const auto& s=session(L);
        const auto& r=s.tableReturn;
        int slot=reg,copies=0;
        for(int j=n-1;j>=0 && j>=n-16;--j){
            int at=recent[j%16];
            if(at<join)break;
            auto ins=p->code[at];
            auto kind=LuauOpcode(LUAU_INSN_OP(ins));
            int a=LUAU_INSN_A(ins);
            if(kind==LOP_GETVARARGS && a>slot)continue;
            if(kind==LOP_MOVE){
                if(a==slot){
                    slot=LUAU_INSN_B(ins);
                    ++copies;
                }
                continue;
            }
            if((kind==LOP_CALL || kind==LOP_CALLFB) && a==slot && LUAU_INSN_C(ins)>=2 &&
               r.step && r.step+size_t(n-j)==s.steps && r.thread==reinterpret_cast<uintptr_t>(L->userdata) &&
               r.depth==frame-L->base_ci && r.caller==p->bytecodeid && r.dest==slot &&
               r.next==at+Luau::getOpLength(kind)){
                out+=R"(,"returned_by":{"proto":)"+to_string(r.proto)+R"(,"pc":)"+to_string(r.pc)+
                     R"(,"count":)"+to_string(r.count)+R"(,"copies":)"+to_string(copies)+"}";
            }
            break;
        }
    }
    // Only describe a direct definition within the same basic block.
    // Don't cross a branch target, an unknown write or a dynamic call.
    for(int j=n-1;j>=0 && j>=n-16;--j){
        const int at=recent[j%16];
        if(at<join)break;
        auto ins=p->code[at];
        auto kind=LuauOpcode(LUAU_INSN_OP(ins));
        const int a=LUAU_INSN_A(ins);
        if(kind==LOP_GETVARARGS && a>reg)continue;
        const char* source=nullptr;
        switch(kind){
        case LOP_CALL:case LOP_CALLFB:
            if(LUAU_INSN_C(ins)>=2)source="call_result";
            break;
        case LOP_GETTABLE:case LOP_GETTABLEKS:case LOP_GETTABLEN:source="lookup";break;
        case LOP_GETGLOBAL:source="global";break;
        case LOP_GETUPVAL:source="upvalue";break;
        case LOP_NEWTABLE:case LOP_DUPTABLE:source="new_table";break;
        case LOP_LOADNIL:source="nil_literal";break;
        case LOP_MOVE:source="move";break;
        default:break;
        }
        if(!source)break;
        if(a==reg){
            out+=R"(,"definition":")"+string(source)+R"(","definition_pc":)"+to_string(at);
            // Only the immediately preceding read can still have a live,
            // unmodified receiver. A destination can alias that receiver.
            if(j==n-1 && (kind==LOP_GETTABLE || kind==LOP_GETTABLEKS || kind==LOP_GETTABLEN)){
                const int b=LUAU_INSN_B(ins);
                if(b!=reg && b<p->maxstacksize && b+1<lua_gettop(L) && ttistable(frame->base+b)){
                    const auto* t=hvalue(frame->base+b);
                    const char* role=(t==L->gt || t==ci_func(frame)->env)?"environment":
                        t->metatable?"metatable":"plain_table";
                    out+=R"(,"lookup_receiver":")"+string(role)+"\"";
                    if(!t->metatable && t!=L->gt && t!=ci_func(frame)->env){
                        describeTable(t);
                        int key=LUAU_INSN_C(ins);
                        if(kind==LOP_GETTABLEKS)out+=R"(,"lookup_key":"string")";
                        else if(kind==LOP_GETTABLEN)out+=R"(,"lookup_key":"number")";
                        else if(key!=reg && key<p->maxstacksize && key+1<lua_gettop(L))
                            out+=R"(,"lookup_key":)"+quote(lua_typename(L,ttype(frame->base+key)),true);
                    }
                }
            }
            break;
        }
        if(kind==LOP_CALL || kind==LOP_CALLFB)break;
    }
    return out+"}";
}

// Serialize only executed instructions, and only on an error boundary.
string operationTail(lua_State* L,const Session& s){
    if(!s.json || !s.steps)return {};
#ifdef LOGGER_ISOLATED
    if(s.compact)return {};
#endif
    using std::to_string;
    string out=",\"recent_ops\":[";
    const auto begin=s.steps>Session::trailSize?s.steps-Session::trailSize:0;
    for(size_t i=begin;i<s.steps;++i){
        const auto& loc=s.trail[i%Session::trailSize];
        auto word=loc.word;
        if(i>begin)out+=",";
        out+="{\"thread\":"+to_string(loc.thread)+",\"proto\":"+to_string(loc.proto)+
             ",\"depth\":"+to_string(loc.depth)+",\"pc\":"+to_string(loc.pc)+
             ",\"opcode\":"+to_string(LUAU_INSN_OP(word))+",\"a\":"+to_string(LUAU_INSN_A(word))+
             ",\"b\":"+to_string(LUAU_INSN_B(word))+",\"c\":"+to_string(LUAU_INSN_C(word));
        auto label=[&](int type){
            return type==1?"native function":type==2?"Luau function":lua_typename(L,type-3);
        };
        if(loc.resultCount>=0)out+=R"(,"return_count":)"+to_string(loc.resultCount);
        if(loc.firstType){
            out+=loc.resultCount>=0?R"(,"first_return":)":R"(,"callee_type":)";
            out+=quote(label(loc.firstType),true);
            if(loc.firstType==3+LUA_TTABLE)out+=loc.tableMeta?R"(,"table_metatable":true)":R"(,"table_metatable":false)";
        }
        if(loc.lhs && loc.rhs){
            out+=R"(,"lhs":)"+quote(label(loc.lhs),true)+R"(,"rhs":)"+quote(label(loc.rhs),true);
            if(loc.lhsName)out+=R"(,"lhs_builtin":)"+quote(*loc.lhsName,true);
            if(loc.rhsName)out+=R"(,"rhs_builtin":)"+quote(*loc.rhsName,true);
        }
        out+="}";
    }
    return out+"]";
}
#include "tasks.inc"
#include "event_arguments.inc"
#include "bind_function.inc"
#include "signals.inc"
#include "path.inc"
#include "clone.inc"
#include "part.inc"
namespace worldMethods { bool filterPart(lua_State*,int,int,const string&); }
#include "camera.inc"
#include "curve.inc"
void rememberResult(lua_State* L,const string& expression,bool call,int count){
    auto& s=session(L);
    if(expression.size()>160 || s.recent.thread!=reinterpret_cast<uintptr_t>(L->userdata))return;
    if(call && s.recent.opcode==LOP_FASTPCALL && L->ci-L->base_ci>=3){
        auto handler=L->ci-1;
        auto caller=handler-1;
        if(!(handler->flags & LUA_CALLINFO_PCALL) || !isLua(caller) || !caller->p ||
           caller-L->base_ci!=s.recent.depth || caller->p->bytecodeid!=s.recent.proto ||
           s.recent.pc<0 || s.recent.pc>=caller->p->sizecode)return;
        auto fast=caller->p->code[s.recent.pc];
        int fallback=s.recent.pc+1+LUAU_INSN_C(fast);
        if(fallback>=caller->p->sizecode)return;
        auto target=caller->p->code[fallback];
        if(LUAU_INSN_OP(target)!=LOP_CALL)return;
        // The fast handler inserts its status before returning to Lua.
        // Stage snapshots until the VM has copied its results back.
        int used=handler->nresults<0?count:std::min(count,handler->nresults-1);
        if(lua_gettop(L)<count)return;
        auto& f=s.sources;
        f.unpackPC=fallback+1;
        for(int i=0;i<used;++i){
            auto v=L->top-count+i;
            if(!SavedCell::supported(v))continue;
            string expr=count==1?expression:"select("+std::to_string(i+1)+", "+expression+")";
            RegisterSource src{int(LUAU_INSN_A(target))+1+i,{s.events},std::move(expr)};
            f.unpacked.emplace_back(src,v);
        }
        return;
    }
    if(s.readDest<0 || s.readCall!=call)return;
    // CALL C=0 consumes all actual results. Fixed-width calls may discard
    // a suffix or pad with nil; neither case produces extra source slots.
    int skip=0;
    if(call && L->ci>L->base_ci+1){
        auto parent=L->ci-1;
        if(!isLua(parent)){
            // A native pcall inserts a success flag before its results.
            // Other host wrappers may transform the result arbitrarily.
            if(!iscfunction(parent->func) || clvalue(parent->func)->c.f!=s.sources.pcallFn ||
               parent<=L->base_ci+1 || !isLua(parent-1))return;
            skip=1;
        }
    }
    int used=s.readResults<0?count:std::min(count,s.readResults-skip);
    for(int i=0;i<used;++i){
        string expr=count==1?expression:"select("+std::to_string(i+1)+", "+expression+")";
        s.addSource({s.readDest+skip+i,{s.events},std::move(expr)});
    }
    s.readDest=-1;
}
#include "encoding.inc"
#include "service_json.inc"
#include "descriptor.inc"
#include "capabilities.inc"
#include "shared_table.inc"
#include "catalog_params.inc"
#include "query_values.inc"
#include "sequence.inc"
// An externally provided instance can have unknown children. Only a local
// instance with a known class and no matching child has a closed member set.
void checkLocalMember(lua_State* L,int id,string_view key){
    auto& s=session(L);
    auto it=s.tree.find(id);
    if(it==s.tree.end())return;
    const auto& className=s.classes.at(id);
    bool missingChat=(className=="ChatWindowConfiguration" || className=="ChatWindowMessageProperties") && !declaresMember(className,key);
    bool localUnknown=(className=="PlayerGui" || className=="RocketPropulsion") &&
        !s.inferMembers && !declaresMember(className,key) && !namedChild(s,id,key);
    if(missingChat || localUnknown || nonScriptable(className,key)){
        string path=it->second.name;
        for(int p=it->second.parent;p && s.classes.at(p)!="DataModel";p=s.tree.at(p).parent){
            if(path.size()+s.tree.at(p).name.size()>4096)break;
            path=s.tree.at(p).name+"."+path;
        }
        engineError(L,"%s is not a valid member of %s \"%s\"",string(key).c_str(),s.classes.at(id).c_str(),path.c_str());
    }
    if(s.inferMembers)return;
    const auto& cls=s.classes.at(id);
    // The normal symbolic profile can stand in for unobserved replicated
    // children. A closed service tree has already resolved named children
    // before this lookup, so a missing field must raise just like a method.
    if(!it->second.local && cls!="DataModel" && cls!="Workspace" &&
       !(s.strictServices && serviceName(cls)))return;
    if(!catalog(classesDB,cls) || declaresMember(cls,key))return;
    engineError(L,"%s is not a valid member of %s \"%s\"",string(key.substr(0,256)).c_str(),
        cls.c_str(),it->second.name.c_str());
}
#include "service_values.inc"
#ifdef LOGGER_ISOLATED
#include "button_trace.inc"
#endif
#include "user_value.inc"
#include "local_values.inc"
#include "world_methods.inc"
#include "scene.inc"
#include "audio_graph.inc"
#include "observed_defaults.inc"
#include "tween.inc"
#include "editable.inc"
#include "environment_values.inc"
#include "local_text.inc"
#include "studio_values.inc"
#include "gui_text.inc"
#include "context_actions.inc"
#include "collections.inc"
#include "screen_hits.inc"
int readField(lua_State*);
int assignField(lua_State*,bool);
#include "property_values.inc"
#include "avatar_animation.inc"
namespace guestControls { void flush(lua_State*); }
#include "frame_clock.inc"
#include "rigid_values.inc"
#include "devices.inc"
#include "content_digest.inc"
#include "offline_assets.inc"
#include "camera_controls.inc"
#include "session_data.inc"
#include "sweep.inc"
#include "page_calls.inc"
#include "rig_queries.inc"
#include "option_values.inc"
#include "terrain_grid.inc"
#include "local_objects.inc"
#include "history.inc"
#include "text_metrics.inc"
#include "local_chat.inc"
#include "reflection.inc"
#include "value_codec.inc"
#include "test_registry.inc"
#include "local_endpoints.inc"
#include "geometry_queries.inc"
#include "offline_settings.inc"
#include "display_effects.inc"
#include "joint_ops.inc"
#include "navigation.inc"
#include "asset_copies.inc"
#include "image_projection.inc"
#include "solid_math.inc"
#include "solid_ops.inc"
#include "client_player.inc"
#include "local_systems.inc"
#include "local_catalog.inc"
#include "character_rig.inc"
#include "offline_calls.inc"
#include "avatar_editor.inc"
#include "account_calls.inc"
#include "client_services.inc"
#include "local_remote.inc"
#include "scene_analysis.inc"
#include "media_services.inc"
#include "guest_controls.inc"
#include "service_scope.inc"
int invokeObject(lua_State*,const char*);
const char* declaredOwner(string_view cls,string_view key){
    if(key.size()>255)return nullptr;
    for(int i=0;!cls.empty() && i<64;++i){
        auto entry=catalog(classesDB,cls);
        if(!entry)return nullptr;
        auto member=string(cls)+"."+string(key);
        if(std::binary_search(std::begin(instanceFunctions),std::end(instanceFunctions),string_view(member)))
            return entry->name.data();
        cls=entry->parent;
    }
    return nullptr;
}
const char* methodFamily(Session& s,int id,string_view key,bool* external=nullptr){
    if(s.randoms.count(id))return rngMethod(key)?"Random":nullptr;
    auto it=s.classes.find(id);
    if(it==s.classes.end())return nullptr;
    if(serviceValues::requiredCapability(it->second,key))return it->second.c_str();
    if(it->second=="StyleSheet" && (key=="GetDerives" || key=="SetDerives"))return "StyleSheet";
    if(it->second=="Camera" && orbit::handles(key))return "Camera";
    if(it->second=="EncodingService" && contentDigest::handles(key))return "EncodingService";
    if(sweep::handles(key) && isClass(it->second,"WorldRoot"))return "WorldRoot";
    if(it->second=="Terrain" && terrainGrid::handles(key))return "Terrain";
    if((it->second=="SoundService" && key=="GetMixerTime") || (it->second=="UserInputService" && key=="CreateVirtualInput"))return it->second.c_str();
    if(it->second=="LocalizationService" && (key=="GetTableEntries" || key=="GetCorescriptLocalizations"))return it->second.c_str();
    if(auto f=solid::family(it->second,key))return f;
    if(auto f=navigation::family(it->second,key))return f;
    if(auto family=jointOps::family(it->second,key))return family;
    if(serviceScope::handles(it->second,key))return it->second.c_str();
    if(guestControls::handles(it->second,key))return it->second.c_str();
    if(mediaServices::handles(it->second,key))return it->second.c_str();
    if(clientServices::handles(it->second,key))return it->second.c_str();
    if(it->second=="RemoteFunction" && (key=="InvokeServer" || key=="InvokeClient"))return "RemoteFunction";
    if(avatarEditor::handles(it->second,key) || accountCalls::handles(it->second,key))return it->second.c_str();
    if(offlineCalls::handles(it->second,key) || characterRig::handles(it->second,key) || clientPlayer::handles(it->second,key) || localSystems::handles(it->second,key) || localCatalog::handles(it->second,key))return it->second.c_str();
    if(displayEffects::handles(it->second,key))return it->second.c_str();
    if(offlineSettings::handles(it->second,key))return it->second.c_str();
    if(geometryQueries::handles(it->second,key))return it->second.c_str();
    if(localEndpoints::handles(it->second,key))return it->second.c_str();
    if(it->second=="SerializationService" && (key=="SerializeValue" || key=="DeserializeValue"))return it->second.c_str();
    if(it->second=="ReflectionService" && reflection::handles(key))return it->second.c_str();
    if((it->second=="TextService" && (key=="GetTextSize" || key=="GetTextBoundsAsync")) || localChat::handles(it->second,key))return it->second.c_str();
    if(localObjects::handles(it->second,key) || history::handles(it->second,key))return it->second.c_str();
    if(options::handles(it->second,key))return it->second.c_str();
    if(rigQuery::handles(it->second,key))return it->second.c_str();
    if(pages::handles(it->second,key))return it->second.c_str();
    if(localData::handles(it->second,key))return it->second.c_str();
    if(offlineAssets::handles(it->second,key))return it->second.c_str();
    if(deviceValues::handles(it->second,key))return it->second.c_str();
    if(animation::handles(it->second,key))return it->second.c_str();
    if(it->second=="Humanoid" && character::handles(key))return "Humanoid";
    if(it->second=="RunService" && virtualFrame::service(key))return "RunService";
    if(localPart(s,id) && rigidValues::handles(key))return "BasePart";
    if(studioValues::handles(it->second,key))return it->second.c_str();
    if(localText::handles(it->second,key))return it->second.c_str();
    if(environmentValues::handles(it->second,key))return it->second.c_str();
    if(auto f=editable::resourceFamily(it->second,key))return f;
    if(auto f=editable::family(it->second,key))return f;
    if(propertyValues::method(key) && isClass(it->second,"Instance"))return "Instance";
    if(instanceMethod(key))return "Instance";
    if(declaresMember(it->second,key,pluginMethods))return it->second.c_str();
    auto& cls=it->second;
#ifdef LOGGER_ISOLATED
    if(cls=="EncodingService" && codecMethod(key))return "EncodingService";
#endif
    if(cls=="Path2D" && pathMethod(key))return "Path2D";
    if((cls=="FloatCurve" || cls=="RotationCurve") && curveMethod(key))return cls.c_str();
    if(axesMethod(cls,key))return cls.c_str();
    if((cls=="RemoteEvent" || cls=="UnreliableRemoteEvent") &&
        (key=="FireServer" || key=="FireAllClients" || key=="FireClient"))return "RemoteEvent";
    if(cls=="BindableEvent" && key=="Fire")return "BindableEvent";
    if(cls=="BindableFunction" && key=="Invoke")return "BindableFunction";
    if(cls=="TweenService" && (key=="GetValue" || key=="SmoothDamp"))return "TweenService";
    if(cls=="RunService" && serviceValues::runQuery(key))return "RunService";
    if(cls=="ContextActionService" && contextActions::handles(key))return "ContextActionService";
    if(cls=="CollectionService" && (localCollections::handles(key) || key=="GetTagged" || key=="GetAllTags" || key=="GetInstanceAddedSignal" || key=="GetInstanceRemovedSignal"))return "CollectionService";
#ifdef LOGGER_ISOLATED
    // Nonstandard guest methods expose an observable denial, never host I/O.
    if(cls=="DataModel" && (key=="HttpGet" || key=="HttpGetAsync" || key=="HttpPost" || key=="HttpPostAsync"))
        return "DataModel";
#endif
    if(cls=="DataModel" && (key=="service" || key=="GetService" || key=="FindService" || key=="IsLoaded"))return "DataModel";
    if(cls=="Workspace" && key=="GetServerTimeNow")return "Workspace";
    if(cls=="HttpService" && (key=="JSONEncode" || key=="JSONDecode" || key=="GenerateGUID" || key=="UrlEncode"))return "HttpService";
    if(cls=="Players" && (key=="players" || key=="playerFromCharacter" || key=="GetPlayers" || key=="GetPlayerFromCharacter" || key=="GetPlayerByUserId"))return "Players";
    if(cls=="UserInputService" && virtualInput::handles(key))return "UserInputService";
    if(cls=="Camera" && camera::method(key))return "Camera";
    if(isClass(cls,"WorldRoot") && key=="Raycast")return "WorldRoot";
    if(cls=="GuiService" && key=="GetGuiInset")return "GuiService";
    if(cls=="Player" && key=="GetMouse")return "Player";
    if(localPart(s,id) && (key=="GetMass" || key=="GetPivot" || key=="PivotTo" || key=="GetVelocityAtPosition" || key=="GetRootPart" || key=="GetRenderCFrame" || key=="IsGrounded" || key=="GetClosestPointOnSurface"))return "BasePart";
    if(s.tree.count(id) && s.tree.at(id).local)if(auto f=audioGraph::family(cls,key))return f;
    if(auto f=screenHits::family(cls,key))return f;
    if(auto f=localTween::family(cls,key))return f;
    if(auto f=scene::family(s,id,cls,key))return f;
    if(auto f=worldMethods::family(s,id,cls,key))return f;
    if(external)*external=true;
    return declaredOwner(cls,key);
}
int extractedMethod(lua_State* L){
    auto obj=lua_gettop(L)?object(L,1):nullptr;
    auto key=lua_tostring(L,lua_upvalueindex(1));
    auto family=obj?methodFamily(session(L),obj->id,key):nullptr;
    if(string_view(lua_tostring(L,lua_upvalueindex(2)))=="Random" &&
       (!family || string_view(family)!="Random"))
        luaL_error(L,"invalid argument #1 to '%s' (Random expected, got %s)",key,
            obj && session(L).classes.count(obj->id)?"Instance":luaL_typename(L,1));
    if(!family || strcmp(family,lua_tostring(L,lua_upvalueindex(2))))
        engineError(L,"Expected ':' not '.' calling member function %s",key);
    return invokeObject(L,key);
}
int readMethod(lua_State* L,const char* family,const string& path,const string& legacy={},bool external=false){
    auto& s=session(L);
    string key=string(family)+"."+(legacy.empty()?string(bytes(L,2)):legacy);
    auto it=s.methodRefs.find(key);
    if(it!=s.methodRefs.end()){
        lua_getref(L,it->second);
    }else{
        lua_pushvalue(L,2);
        lua_pushstring(L,family);
        lua_pushcclosure(L,extractedMethod,lua_tostring(L,-2),2);
        s.methodRefs.emplace(key,lua_ref(L,-1));
        s.builtinNames.emplace(lua_topointer(L,-1),path);
    }
    emit(L,"read","do local _ = "+path+" end",-1,external?
         R"(,"cached_value":true,"external_binding":true)":R"(,"cached_value":true)");
    return 1;
}
int readField(lua_State* L) {
    if(!object(L,1))luaL_typeerror(L,1,"Instance");
    luaL_checkany(L,2);
    if(session(L).randoms.count(object(L,1)->id)){
        if(lua_type(L,2)!=LUA_TSTRING || !rngMethod(bytes(L,2)))
            engineError(L,"%s is not a valid member of Random",lua_type(L,2)==LUA_TSTRING?lua_tostring(L,2):"");
        return readMethod(L,"Random",access(L));
    }
    if(lua_type(L,2)==LUA_TSTRING && session(L).tree.count(object(L,1)->id)){
        auto key=bytes(L,2);
        size_t end=key.find(char(0));
        if(end!=string_view::npos && key.size()<=255){
            string field(key.substr(0,end));
            emit(L,"warning","-- Instance field ignored "+std::to_string(key.size()-end)+" bytes after NUL");
            lua_pushlstring(L,field.data(),field.size());lua_replace(L,2);
        }
    }
    if(session(L).tree.count(object(L,1)->id) && lua_type(L,2)==LUA_TSTRING){
        const auto& cls=session(L).classes.at(object(L,1)->id);
        if(cls=="AnimationPlayer"){
            auto k=bytes(L,2);
            if(k=="Parameters")engineError(L,"Parameters is not a valid member of AnimationPlayer \"%s\"",session(L).tree.at(object(L,1)->id).name.c_str());
            if(k=="Track" || k=="CurrentFrame" || k=="IsActive")
                engineError(L,"The current thread cannot read '%s' (lacking capability RobloxScript)",string(k).c_str());
        }
        if(cls=="StarterPlayer" && (bytes(L,2)=="LoadCharacterLayeredClothing" || bytes(L,2)=="LoadCharacterLayeredClothing "))
            engineError(L,"%s is not a valid member of StarterPlayer \"StarterPlayer\"",string(bytes(L,2)).c_str());
        if(cls=="TestRunResult" && (bytes(L,2)=="TimedOut" || bytes(L,2)=="Cancelled" || bytes(L,2)=="Unsupported"))
            engineError(L,"The current thread cannot read '%s' (lacking capability InternalTest)",string(bytes(L,2)).c_str());
        if(!isClass(cls,"Instance") && !declaresMember(cls,bytes(L,2)))
            engineError(L,"%s is not a valid member of %s",string(bytes(L,2).substr(0,150)).c_str(),cls.c_str());
    }
    localTween::refresh(L,object(L,1)->id);
    string path = access(L);
    if(lua_type(L,2)==LUA_TSTRING && session(L).tree.count(object(L,1)->id) &&
       session(L).classes.at(object(L,1)->id)=="TestService"){
        auto key=bytes(L,2);
        auto& s=session(L);
        if(key=="TestCount" || key=="WarnCount" || key=="ErrorCount"){
            lua_pushinteger(L,key=="TestCount"?s.checkCount:key=="WarnCount"?s.checkWarnings:s.checkErrors);
            emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));
            rememberResult(L,path);return 1;
        }
    }
    if(lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="CurrentPage"){
        int id=object(L,1)->id;
        if(session(L).tree.count(id) && session(L).classes.at(id)=="UIPageLayout")return pages::read(L,id,path);
    }
    string legacy;
    if(lua_type(L,2)==LUA_TSTRING && session(L).tree.count(object(L,1)->id)){
        auto key=bytes(L,2);
        if(!key.empty() && key[0]>='a' && key[0]<='z' &&
           declaresMember(session(L).classes.at(object(L,1)->id),key))legacy=string(key);
    }
    resolveInstanceKey(L);
    if(lua_type(L,2)==LUA_TSTRING && session(L).tree.count(object(L,1)->id))
        checkPropertyAccess(L,session(L).classes.at(object(L,1)->id),bytes(L,2));
    if(session(L).tree.count(object(L,1)->id) && session(L).classes.at(object(L,1)->id)=="BindableFunction" &&
       lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="OnInvoke")
        engineError(L,"OnInvoke is a callback member of BindableFunction; you can only set the callback value, get is not available");
    if(session(L).tree.count(object(L,1)->id) && session(L).classes.at(object(L,1)->id)=="RemoteFunction" &&
       lua_type(L,2)==LUA_TSTRING && (bytes(L,2)=="OnClientInvoke" || bytes(L,2)=="OnServerInvoke"))
        engineError(L,"%s is a callback member of RemoteFunction; you can only set the callback value, get is not available",lua_tostring(L,2));
    // A declared legacy event has a distinct identity, but connections
    // and waiters belong to the same signal regardless of the spelling.
    if(!legacy.empty() && legacy!=bytes(L,2) && eventField(bytes(L,2))){
        auto owner=object(L,1);
        lua_getref(L,owner->fields);
        lua_getfield(L,-1,legacy.c_str());
        if(!lua_isnil(L,-1)){
            if(auto cached=object(L,-1);cached && session(L).signals.count(cached->id))copySignal(L,*cached);
            return 1;
        }
        lua_pop(L,2);
        readField(L);
        auto signal=object(L,-1);
        if(!signal || !session(L).signals.count(signal->id))return 1;
        copySignal(L,*signal,true);
        property(L,owner,legacy.c_str(),-1);
        return 1;
    }
    if(lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="AbsoluteRotation"){
        auto& s=session(L);
        int current=object(L,1)->id;
        if(s.tree.count(current) && isClass(s.classes.at(current),"GuiBase2d")){
            float rotations[64];
            int count=0;
            for(int depth=0;current && s.tree.count(current) && isClass(s.classes.at(current),"GuiObject");++depth){
                if(depth>=64 || ++s.layoutWork>65536)stop(s,"layout budget",L);
                lua_getref(L,s.tree.at(current).ref);
                lua_getref(L,object(L,-1)->fields);
                lua_getfield(L,-1,"Rotation");
                if(!depth || s.tree.at(current).parent)rotations[count++]=float(lua_tonumber(L,-1));
                lua_pop(L,3);
                current=s.tree.at(current).parent;
            }
            float angle=0;
            while(count)angle+=rotations[--count];
            lua_pushnumber(L,angle);
            emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));
            rememberResult(L,path);
            return 1;
        }
    }
    auto id=object(L,1)->id;
    if(session(L).tree.count(id) && lua_type(L,2)==LUA_TSTRING &&
        (((bytes(L,2)=="AbsolutePosition" || bytes(L,2)=="AbsoluteSize") &&
          isClass(session(L).classes.at(id),"GuiBase2d")) ||
         (bytes(L,2)=="AbsoluteContentSize" && (session(L).classes.at(id)=="UIListLayout" || session(L).classes.at(id)=="UIPageLayout")))){
        auto box=resolveGui(L,id);
        session(L).observedBoxes[id]=box;
        auto v=bytes(L,2)=="AbsolutePosition"?box.pos:box.size;
        Vec pixels{2,{float(v[0]),float(v[1])}};
        pushVec(L,pixels,namedValue(L,path,"pixels",0,{},",\"scalar_result\":"+quote(vectorText(pixels),true)));
        return 1;
    }
    if(session(L).tree.count(id) && lua_type(L,2)==LUA_TSTRING){
        auto& state=session(L);
        auto field=bytes(L,2);
        if(state.classes.at(id)=="Stats"){
            int n=localSystems::stats(L,field,path);
            if(n>=0)return n;
        }
        if(state.classes.at(id)=="Humanoid" && field=="RootPart"){
            int part=character::root(state,id);
            if(part)lua_getref(L,state.tree.at(part).ref);else lua_pushnil(L);
            emit(L,"read","do local _ = "+path+" end");return 1;
        }
        if(localPart(state,id) && field=="AssemblyRootPart"){
            if(worldMethods::root(state,id))lua_pushvalue(L,1);else lua_pushnil(L);
            emit(L,"read","do local _ = "+path+" end");return 1;
        }
        if(localPart(state,id) && field=="AssemblyMass" && worldMethods::root(state,id) && worldMethods::flag(L,id,"Anchored")){
            lua_pushnumber(L,std::numeric_limits<double>::infinity());
            emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));rememberResult(L,path);return 1;
        }
    }
    if(lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="Connected" && session(L).tree.count(id) && session(L).classes.at(id)=="Wire"){
        lua_pushboolean(L,!audioGraph::connected(L,id,{},true).empty());
        emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));rememberResult(L,path);return 1;
    }
    if(lua_type(L,2)==LUA_TSTRING && session(L).classes.count(id) && session(L).classes.at(id)=="Lighting" &&
       environmentValues::readLight(L,bytes(L,2),path))return 1;
    if(lua_type(L,2)==LUA_TSTRING && session(L).classes.count(id) && session(L).classes.at(id)=="DragDetector" &&
       (bytes(L,2)=="WorldAxis" || bytes(L,2)=="WorldSecondaryAxis"))
        return localObjects::worldAxis(L,id,bytes(L,2),path);
    if(lua_type(L,2)==LUA_TSTRING && session(L).tree.count(id) && session(L).classes.at(id)=="HumanoidDescription")
        characterRig::sync(L,id,bytes(L,2),false);
    if(lua_type(L,2)==LUA_TSTRING && scene::read(L,id,bytes(L,2),path))return 1;
    if(lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="WorldPivot" && session(L).tree.count(id) && session(L).classes.at(id)=="Model")
        return worldMethods::model(L,id,"WorldPivot",path);
    if(localPart(session(L),id) && lua_type(L,2)==LUA_TSTRING){
        auto field=bytes(L,2);
        if(field=="CollisionGroupId"){
            auto& s=session(L);
            int i=s.legacyGroups.count(id)?s.legacyGroups.at(id):!worldMethods::root(s,id)?0:worldMethods::find(
                worldMethods::groups(s,worldMethods::root(s,id)),worldMethods::partName(L,id));
            lua_pushinteger(L,i);
            emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));rememberResult(L,path);return 1;
        }
        if(field=="SpecificGravity"){
            UiValue state{UiKind::Physical};
            if(currentPhysical(L,state)){
                lua_pushnumber(L,state.v[0]);emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));
                rememberResult(L,path);return 1;
            }
        }
        if(solid::read(L,id,field,path))return 1;
        if(field=="ExtentsCFrame")lua_pushliteral(L,"CFrame");
        else if(field=="AssemblyCenterOfMass")lua_pushliteral(L,"Position");
        else if(field=="Velocity")lua_pushliteral(L,"AssemblyLinearVelocity");
        else if(field=="RotVelocity")lua_pushliteral(L,"AssemblyAngularVelocity");
        else lua_pushnil(L);
        if(!lua_isnil(L,-1))lua_replace(L,2);else lua_pop(L,1);
        if((field=="Mass" || field=="AssemblyMass" || field=="ExtentsSize") && partGeometry(L,id,path,false,field=="ExtentsSize"))return 1;
    }
    if(localPart(session(L),id) && lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="CurrentPhysicalProperties" && physicalRead(L,path))return 1;
    if(session(L).paths.count(id) && lua_type(L,2)==LUA_TSTRING){
        auto& state=session(L).paths.at(id);
        auto key=bytes(L,2);
        if(key=="SelectedControlPointData"){
            auto point=state.points.empty()?PathData{}:state.points.at(state.selected-1);
            return pushUI(L,pathValue(point),namedValue(L,path,"point"));
        }
        if(key=="SelectedControlPoint" || key=="Closed"){
            if(key=="Closed")lua_pushboolean(L,state.closed);
            else lua_pushinteger(L,state.selected);
            emit(L,"read","do local _ = "+path+" end");
            return 1;
        }
    }
    if(session(L).classes.count(id) && lua_type(L,2)==LUA_TSTRING){
        auto& cls=session(L).classes.at(id);
        auto key=bytes(L,2);
        if(cls=="Players" && key=="NumPlayers"){
            auto& s=session(L);
            auto& ids=s.children[id];
            lua_pushinteger(L,int(std::count_if(ids.begin(),ids.end(),[&](int child){return s.classes.at(child)=="Player";})));
            emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));
            rememberResult(L,path);
            return 1;
        }
        if((cls=="Camera" || cls=="PlayerMouse") && !session(L).views.empty()){
            int n=camera::readInput(L,cls,key,path);
            if(n>=0)return n;
        }
        if(cls=="PlayerMouse"){
            int n=camera::mouse(L,key,path);
            if(n>=0)return n;
        }else if(cls=="Camera" && (key=="DiagonalFieldOfView" || key=="MaxAxisFieldOfView")){
            camera::View view(L,object(L,1));
            float aspect=view.w/view.h;
            // Studio uses the sum of squared half-angle tangents for the diagonal.
            float horizontal=view.slope*aspect;
            float angle=key=="DiagonalFieldOfView"
                ? std::atan(horizontal*horizontal+view.slope*view.slope)*360.f/camera::pi
                : aspect<=1 ? view.fov : std::atan(horizontal)*360.f/camera::pi;
            lua_pushnumber(L,angle);
            emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));
            rememberResult(L,path);
            return 1;
        }
    }
    if(session(L).curves.count(id) && lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="Length"){
        lua_pushinteger(L,int(session(L).curves.at(id).size()));
        emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));
        rememberResult(L,path);
        return 1;
    }
    if (show(L,1)=="game" && lua_type(L,2)==LUA_TSTRING && serviceName(bytes(L,2)) && !(session(L).clientStartup && editOnlyService(bytes(L,2)))) {
        serviceValue(L,string(bytes(L,2)),path,"read");
        return 1;
    }
    lua_getref(L, object(L, 1)->fields);
    lua_pushvalue(L, 2);
    lua_rawget(L, -2);
    bool modeled=false;
    if(lua_isnil(L,-1) && lua_type(L,2)==LUA_TSTRING && session(L).tree.count(id)){
        const auto& cls=session(L).classes.at(id);
        auto field=bytes(L,2);
        modeled=observedDefaults::fill(L,cls,field);
        if(!modeled && cls.size()+1+field.size()<=longestProperty && field.find('.')==string_view::npos){
            auto prop=catalog(propertyTypes,cls+"."+string(field));
            if(prop && !nonScriptable(cls,field)){
                auto type=prop->type;
                if(type=="bool")lua_pushboolean(L,false);
                else if(type=="string")lua_pushliteral(L,"");
                else if(type=="float" || type=="double" || type=="int" || type=="int64")lua_pushnumber(L,0);
                modeled=!lua_isnil(L,-1);
            }
        }
    }
    if (!lua_isnil(L, -1)) {
        if (lua_tolightuserdata(L, -1) == &nilMarker) lua_pushnil(L);
        auto& s=session(L);
        int id=object(L,1)->id;
        if(auto stored=sequenceValue(L,-1)){
            auto copy=*stored;
            copy.name=namedValue(L,path,copy.color?"colors":"sequence");
            return pushSequence(L,copy);
        }
        if(auto stored=descriptor(L,-1);stored && !stored->tween){
            auto copy=*stored;
            copy.name=namedValue(L,path,"font");
            pushDescriptor(L,copy);
            return 1;
        }
        if((localPart(s,id) || (s.classes.count(id) && s.classes.at(id)=="Camera")) && lua_type(L,2)==LUA_TSTRING){
            string key(bytes(L,2));
            auto pending=s.derivedFields.find({id,key});
            auto e=engine(L,-1);
            auto v=vec(L,-1);
            auto u=uiValue(L,-1);
            if((pending!=s.derivedFields.end() && (v || u || e)) ||
               (e && e->kind==Frame && !e->name && (e->p!=V3{} || e->r!=axes))){
                Sources inputs;
                if(pending!=s.derivedFields.end()){
                    inputs.insert(pending->second);
                    s.derivedFields.erase(pending);
                }
                addProducer(s,inputs,id);
                auto name=fresh(s,key=="CFrame"?"frame":key);
                emit(L,"read","local "+name+" = "+path,-1,originMeta(inputs));
                s.valueNames.push_back(name);
                int n=int(s.valueNames.size());
                s.valueOrigins[n]=s.events;
                if(e){
                    auto copy=*e;
                    pushEngine(L,copy,"");
                    engine(L,-1)->name=n;
                }else if(v) pushVec(L,*v,n);
                else pushUI(L,*u,n);
                property(L,object(L,1),key.c_str(),-1);
                return 1;
            }
        }
        // Property access materializes a value. Preserve the source label,
        // but never give the caller the mutable storage or its raw identity.
        if(auto stored=object(L,-1);stored && s.signals.count(stored->id))copySignal(L,*stored);
        else if(auto u=uiValue(L,-1))pushUI(L,*u,u->nameIndex);
        else if(auto e=engine(L,-1)){
            *static_cast<Engine*>(lua_newuserdatatagged(L,sizeof(Engine),EngineTag))=*e;
            luaL_getmetatable(L,"KarityEngineValue");lua_setmetatable(L,-2);
        }else if(auto g=geometryValue(L,-1)){
            *static_cast<GeometryValue*>(lua_newuserdatatagged(L,sizeof(GeometryValue),52))=*g;
            luaL_getmetatable(L,"KarityGeometry");lua_setmetatable(L,-2);
        }else if(auto c=capabilityValue(L,-1)){
            *static_cast<CapabilityValue*>(lua_newuserdatatagged(L,sizeof(CapabilityValue),58))=*c;
            luaL_getmetatable(L,"KarityCapabilities");lua_setmetatable(L,-2);
        }
        bool known=engine(L,-1) || vec(L,-1) || uiValue(L,-1) || enumHandle(L,-1);
        bool numeric=false;
        if(lua_type(L,-1)==LUA_TNUMBER && lua_type(L,2)==LUA_TSTRING && session(L).classes.count(id)){
            const auto& cls=session(L).classes.at(id);
            auto field=bytes(L,2);
            numeric=(cls=="Humanoid" && (field=="Health" || field=="MaxHealth")) ||
                (isClass(cls,"ValueBase") && (field=="Value" || field=="MinValue" || field=="MaxValue"));
        }
        string meta=known?",\"cached_value\":true":numeric?scalarMeta(L):"";
        // Tag actual receivers, not identifiers that happen to look like
        // profile fields. The supervisor follows the condition's read IDs.
        if(lua_type(L,2)==LUA_TSTRING && s.tree.count(id)){
            auto field=bytes(L,2);
            if(s.classes.at(id)=="DataModel" && (field=="PlaceId" || field=="GameId" || field=="JobId"))
                meta+=R"(,"profile_field":)"+quote(field,true);
            if(id==s.localPlayerId){
                if(field=="Name" || field=="DisplayName")meta+=R"(,"profile_field":"PlayerName")";
                if(field=="UserId" || field=="userId")meta+=R"(,"profile_field":"UserId")";
            }
        }
        if(modeled)meta+=R"(,"modeled":true)";
        emit(L,"read","do local _ = "+path+" end",-1,meta);
        rememberResult(L,path);
        return 1;
    }
    lua_pop(L, 1);
    if (lua_type(L,2)==LUA_TSTRING) {
        auto& s=session(L);
        bool external=false;
        if(auto family=methodFamily(s,object(L,1)->id,bytes(L,2),&external))
            return readMethod(L,family,path,legacy,external);
        if (int child=namedChild(s,object(L,1)->id,bytes(L,2))) {
            lua_getref(L,s.tree.at(child).ref);
            emit(L,"read","do local _ = "+path+" end");
            return 1;
        }
    }
    auto base=object(L,1);
    const bool declaredEvent=session(L).tree.count(base->id) && lua_type(L,2)==LUA_TSTRING &&
        declaresMember(session(L).classes.at(base->id),bytes(L,2),instanceEvents);
    if (!declaredEvent && session(L).tree.count(base->id) && lua_type(L,2)==LUA_TSTRING &&
        !instanceMethod(bytes(L,2)) && !eventField(bytes(L,2)) &&
        !(bytes(L,2)=="ControlPointChanged" && session(L).paths.count(base->id)) &&
        !(bytes(L,2)=="HealthChanged" && session(L).classes.at(base->id)=="Humanoid")) {
        checkLocalMember(L,base->id,bytes(L,2));
        // Inferred fields are weaker than explicit writes and actual children.
        lua_pop(L,1);
        if(!base->fallback) {
            lua_newtable(L);
            base->fallback=lua_ref(L,-1);
        } else {
            lua_getref(L,base->fallback);
            lua_pushvalue(L,2);
            lua_rawget(L,-2);
            if(!lua_isnil(L,-1)) {
                emit(L,"read","do local _ = "+path+" end");
                return 1;
            }
            lua_pop(L,1);
        }
    }
    lua_pushvalue(L, 2);
    string hint = lua_type(L, 2) == LUA_TSTRING ? string(bytes(L, 2)) : "field";
    if (hint == "new") hint = show(L, 1) + "New";
    string name = makeObject(L, {}, hint);
    auto& s=session(L);
    auto receiver=object(L,1)->id;
    auto proxy=object(L,-1);
    if (s.classes.count(receiver)) {
        const auto& cls=s.classes.at(receiver);
        if (cls=="Path2D" && hint=="ControlPointChanged") {
            s.signals[proxy->id]=receiver;
            s.pathSignals[receiver]=proxy->id;
            s.waitable.insert(proxy->id);
        } else if (cls=="Humanoid" && hint=="HealthChanged") {
            s.signals[proxy->id]=receiver;
            s.healthSignals[receiver]=proxy->id;
            s.waitable.insert(proxy->id);
        } else if (declaredEvent || eventField(hint)) {
            s.signals[proxy->id]=receiver;
            if(declaredEvent)s.waitable.insert(proxy->id);
            if(cls=="UserInputService")s.input.signals[hint]=proxy->id;
            if(cls=="Tween" && hint=="Completed" && s.tweens.count(receiver))s.tweens.at(receiver).signal=proxy->id;
            if(cls=="DataModel" && hint=="Loaded")s.loadedSignal=proxy->id;
            if(cls=="RunService"){
                int phase=virtualFrame::phase(hint);
                if(phase>=0){s.frameSignals[phase]=proxy->id;s.waitable.insert(proxy->id);}
            }
            if(cls=="BindableEvent" && hint=="Event") {
                s.bindableSignals[receiver]=proxy->id;
                s.waitable.insert(proxy->id);
            } else if(hint=="ChildAdded" || hint=="ChildRemoved") {
                s.childSignals[{receiver,hint=="ChildAdded"}]=proxy->id;
                s.waitable.insert(proxy->id);
            } else if(hint=="Changed" || hint=="AttributeChanged") {
                s.changeSignals[{receiver,hint=="AttributeChanged"}]=proxy->id;
                s.waitable.insert(proxy->id);
            }
        }
        else if (cls=="Players" && hint=="LocalPlayer"){
            instance(L,proxy,"Player",1);
            s.localPlayerId=proxy->id;
        }
        else if (cls=="Player" && (hint=="PlayerGui" || hint=="Backpack" || hint=="PlayerScripts"))
            instance(L,proxy,hint,1);
    }
    if(s.signals.count(proxy->id))setSignalType(L,-1,hint);
    lua_pushvalue(L, -1);
    lua_insert(L, -3);
    lua_rawset(L, -4);
    Sources inputs;
    addProducer(s,inputs,receiver);
    emit(L, "read", "local " + name + " = " + path,-1,originMeta(inputs));
    s.producers[proxy->id]=s.events;
    return 1;
}

int assignField(lua_State* L,bool tweenUpdate) {
    if(!object(L,1))luaL_typeerror(L,1,"Instance");
    luaL_checkany(L,3);
    string spelling;
    if(session(L).tree.count(object(L,1)->id) && lua_type(L,2)==LUA_TSTRING){
        spelling=string(lua_tostring(L,2));
        if(spelling.size()!=bytes(L,2).size()){
            lua_pushlstring(L,spelling.data(),spelling.size());lua_replace(L,2);
        }
    }
    if(session(L).meshes.count(object(L,1)->id) || session(L).images.count(object(L,1)->id))
        luaL_error(L,"editable object properties are read-only");
    if(lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="Parent"){
        auto next=object(L,3);
        if(!next && !lua_isnil(L,3) && session(L).tree.count(object(L,1)->id))
            luaL_error(L,"invalid argument #3 (Instance expected, got %s)",propertyInputType(L,3));
        if(next && (session(L).meshes.count(next->id) || session(L).images.count(next->id)))luaL_error(L,"expected instance Parent or nil");
    }
    resolveInstanceKey(L,true);
    if (session(L).connections.count(object(L,1)->id) && lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="Connected")
        luaL_error(L,"Connected is read-only");
    auto& tree=session(L).tree;
    int receiver=object(L,1)->id;
    if(session(L).randoms.count(receiver))luaL_error(L,"Random is read-only");
    if(session(L).curves.count(receiver) && lua_type(L,2)==LUA_TSTRING && bytes(L,2)=="Length")luaL_error(L,"Length is read-only");
    if(tree.count(receiver) && lua_type(L,2)==LUA_TSTRING){
        auto field=bytes(L,2);
        auto& cls=session(L).classes.at(receiver);
        checkLocalMember(L,receiver,field);
        checkPropertyAccess(L,cls,field,true);
        if(!declaresMember(cls,field,instanceProperties) && (declaresMember(cls,field,instanceFunctions) || declaresMember(cls,field,instanceEvents)))
            engineError(L,"%s is not a valid member of %s \"%s\"",spelling.c_str(),cls.c_str(),tree.at(receiver).name.c_str());
        if(cls=="Player")clientPlayer::assignment(L,receiver,field);
        if(cls=="GuiService" && field=="SelectedObject")localSystems::selected(L);
        if(auto rule=propertyRule(cls,field)){
            if(rule->readOnly){
                const char* expected=nullptr;
                if(catalog(classesDB,rule->type) && !lua_isnil(L,3)){
                    auto value=object(L,3);
                    if(!value || (session(L).classes.count(value->id) && !isClass(session(L).classes.at(value->id),rule->type)))
                        expected=rule->type.data();
                }
                if(rule->type=="CFrame" && (!engine(L,3) || engine(L,3)->kind!=Frame))expected="CoordinateFrame";
                if(rule->type=="Ray" && (!engine(L,3) || engine(L,3)->kind!=Beam))expected="Ray";
                if(rule->type=="Vector2" && (!vec(L,3) || vec(L,3)->dims!=2))expected="Vector2";
                if(expected)engineError(L,"Unable to assign property %s. %s expected, got %s",spelling.c_str(),expected,propertyInputType(L,3));
                engineError(L,"Unable to assign property %s. Property is read only",spelling.c_str());
            }
            if(field=="Name")scalarProperty(L,cls,field,rule->type);
            if(rule->type=="bool" && (!object(L,3) || tree.count(object(L,3)->id))){
                lua_pushboolean(L,lua_toboolean(L,3));
                lua_replace(L,3);
            }
        }
        for(auto& item:rangeProperties)if(cls==item.owner && field==item.key){
            auto range=uiValue(L,3);
            if(!range || range->kind!=UiKind::Range)luaL_error(L,"expected NumberRange");
            break;
        }
        for(auto& item:sequenceFields)if(cls==item.owner && field==item.key){
            auto q=sequenceValue(L,3);
            if(!q || q->count==1 || q->color!=(field=="Color"))luaL_error(L,"expected matching sequence type");
            break;
        }
        if(cls=="Camera" && field=="ViewportSize")luaL_error(L,"ViewportSize is read-only");
        if(((field=="AbsoluteSize" || field=="AbsolutePosition" || field=="AbsoluteRotation") && isClass(cls,"GuiBase2d")) ||
           (field=="AbsoluteContentSize" && (cls=="UIListLayout" || cls=="UIPageLayout")))luaL_error(L,"computed layout property is read-only");
        if(!session(L).layoutCache.empty() && (isClass(cls,"GuiBase2d") || cls=="UIListLayout" || cls=="UIPageLayout" || cls=="UIScale" || cls=="UIPadding" || cls=="UISizeConstraint" || cls=="UIAspectRatioConstraint"))
            session(L).layoutCache.clear();
    }
    int oldParent=tree.count(receiver)?tree.at(receiver).parent:0;
    if (lua_type(L,2)==LUA_TSTRING) updateMetadata(L,object(L,1)->id,bytes(L,2));
    Sources writeInputs;
    TableVisit writeVisit;
    writeVisit.sources=&writeInputs;
    string code = access(L) + " = " + show(L,3,&writeVisit);
    if(tweenUpdate)code="-- tween update: "+code;
    auto& classes=session(L).classes;
    if(classes.count(receiver) && lua_type(L,2)==LUA_TSTRING){
        const auto& cls=classes.at(receiver);
        auto field=bytes(L,2);
        if(tree.count(receiver) && field!="Name"){
            if(auto rule=propertyRule(cls,field))scalarProperty(L,cls,field,rule->type);
        }
        if(cls=="HumanoidDescription"){
            characterRig::sync(L,receiver,field,true);
            int kind=localText::rigidIndex(field);
            if(kind)localText::setRigid(L,receiver,kind);
        }
        if(cls=="CustomEventReceiver" && field=="Source")studioValues::setSource(L,receiver);
        if(cls=="GetTextBoundsParams" && field=="Text" && lua_type(L,3)==LUA_TSTRING){
            auto v=bytes(L,3);
            auto end=v.find(char(0));
            if(end!=string_view::npos){lua_pushlstring(L,v.data(),end);lua_replace(L,3);}
        }
        if(cls=="TextGenerator"){
            if(field=="SystemPrompt"){
                if(!lua_isstring(L,3))
                    engineError(L,"Unable to assign property SystemPrompt. string expected, got %s",luaL_typename(L,3));
                string value(lua_tostring(L,3));
                lua_pushlstring(L,value.data(),value.size());lua_replace(L,3);
            }else if(field=="Seed" || field=="Temperature" || field=="TopP"){
                double value=lua_tonumber(L,3);
                if(field=="Seed"){
                    value=std::trunc(value);
                    if(!(value>=-2147483648. && value<=2147483647.))value=-2147483648.;
                }else value=float(std::max(field=="Temperature"?.4:.5,std::min(1.,value)));
                lua_pushnumber(L,value);lua_replace(L,3);
            }
        }
        if(cls=="AudioFilter" && (field=="Q" || field=="Gain" || field=="Frequency") && lua_isnumber(L,3)){
            double v=lua_tonumber(L,3);
            if(!std::isfinite(v))engineError(L,"Invalid filter setting");
            lua_pushnumber(L,float(field=="Q"?std::clamp(v,.1,10.):field=="Gain"?std::clamp(v,-30.,30.):std::clamp(v,20.,22000.)));lua_replace(L,3);
        }
        if(cls=="GetTextBoundsParams" && (field=="Size" || field=="Width") && lua_isnumber(L,3)){
            double number=lua_tonumber(L,3);
            if(!std::isfinite(number))engineError(L,"Nonfinite text measurement");
            lua_pushnumber(L,field=="Size"?std::clamp(std::trunc(number),1.,100.):double(float(number)));lua_replace(L,3);
        }
        if(cls=="FaceControls" && lua_isnumber(L,3)){
            if(auto rule=catalog(propertyTypes,"FaceControls."+string(field));rule && rule->type=="float"){
                lua_pushnumber(L,float(std::clamp(double(lua_tonumber(L,3)),0.,1.)));lua_replace(L,3);
            }
        }
        if((cls=="StyleRule" || cls=="StyleDerive") && field=="Priority"){
            lua_pushinteger(L,luaL_checkinteger(L,3));lua_replace(L,3);
        }
        if(cls=="LocalizationTable" && field=="SourceLocaleId"){
            auto& resource=session(L).textResources[receiver];
            resource.locale=localText::locale(localText::input(L,3,&resource));
            lua_pushlstring(L,resource.locale.data(),resource.locale.size());lua_replace(L,3);
        }
        if(cls=="Lighting" && environmentValues::writeLight(L,receiver,field,code,writeInputs))return 0;
        if(isClass(cls,"Attachment") && tree.count(receiver) && tree.at(receiver).local && scene::writeAttachment(L,receiver,field,code))return 0;
        if(cls=="Path2D" && session(L).paths.count(receiver)){
            auto& state=session(L).paths.at(receiver);
            if(field=="ControlPointChanged")luaL_error(L,"ControlPointChanged is read-only");
            if(field=="Closed"){
                luaL_checktype(L,3,LUA_TBOOLEAN);
                if(state.closed!=bool(lua_toboolean(L,3))){
                    state.length=-1;
                    state.geometryParent=0;
                }
                state.closed=lua_toboolean(L,3);
            }else if(field=="SelectedControlPoint")
                state.selected=std::clamp(luaL_checkinteger(L,3),1,std::max(1,int(state.points.size())));
            else if(field=="SelectedControlPointData"){
                luaL_error(L,"SelectedControlPointData is read-only");
            }else if(field=="Thickness"){
                double value=luaL_checknumber(L,3);
                if(std::isnan(value))luaL_error(L,"expected numeric thickness");
                lua_pushnumber(L,float(std::clamp(value,0.,100.)));
                lua_replace(L,3);
            }else if(field=="Visible"){
                luaL_checktype(L,3,LUA_TBOOLEAN);
            }else if(field=="Color3"){
                if(checkedUI(L,3).kind!=UiKind::Color)luaL_error(L,"expected Color3");
            }
        }
        if((field=="Enabled" || field=="Disabled") && isClass(cls,"BaseScript")){
            bool value=lua_toboolean(L,3);
            lua_pushboolean(L,value);
            lua_replace(L,3);
            lua_pushboolean(L,!value);
            property(L,object(L,1),field=="Enabled"?"Disabled":"Enabled",-1);
            lua_pop(L,1);
        }
        // Keep the original RHS in the trace, but compare and store the engine value.
        convertProperty(L,cls,field,tree.count(receiver) && tree.at(receiver).local);
        if(cls=="MeshPart"){
            // Empty local meshes have no geometry backend to regenerate.
            if(field=="CollisionFidelity" || field=="FluidFidelity")return 0;
        }
        jointOps::texture(L,cls,field);
        if(cls=="InputAction" && field=="Type"){
            auto item=enumHandle(L,3);
            if(item && item->item>=0 && itemsDB[item->item].name=="CFrame")return 0;
        }
        if(cls=="AnimationTrack" && field=="TimePosition")animation::setTime(L,receiver);
        if(cls=="AnimationTrack" && field=="Looped" && session(L).tracks.count(receiver))
            session(L).tracks.at(receiver).loop=lua_toboolean(L,3);
        if(tree.count(receiver) && tree.at(receiver).local)guiText::update(L,cls,field);
        if(cls=="Camera" && (field=="CFrame" || field=="Focus"))requireEngine(L,3,Frame);
        if(cls=="Camera" && field=="CameraType"){
            auto item=enumHandle(L,3);
            if(!item || item->item<0 || itemsDB[item->item].name!="Scriptable")session(L).cameraRolls.erase(receiver);
        }
        if(cls=="Camera" && field=="FieldOfView"){
            lua_pushnumber(L,std::clamp(float(luaL_checknumber(L,3)),1.f,120.f));
            lua_replace(L,3);
        }
        if(cls=="TextLabel" || cls=="TextButton" || cls=="TextBox"){
            if(field=="Font"){
                int font=descriptorEnum(L,3,"Font","Legacy");
                auto face=oldFont(L,itemsDB[font].name);
                pushDescriptor(L,face);
                property(L,object(L,1),"FontFace",-1);
                lua_pop(L,1);
            }else if(field=="FontFace"){
                auto face=descriptor(L,3);
                if(!face || face->tween)luaL_error(L,"expected Font");
                auto copy=*face;
                fontEnum(L,copy);
                property(L,object(L,1),"Font",-1);
                lua_pop(L,1);
                pushDescriptor(L,copy);
                lua_replace(L,3);
            }
        }
        if(cls=="UIAspectRatioConstraint" && field=="AspectRatio"){
            float ratio=float(luaL_checknumber(L,3));
            if(!(ratio>0))luaL_error(L,"AspectRatio must be positive");
            lua_pushnumber(L,ratio);
            lua_replace(L,3);
        }
        if(cls=="UIScale" && field=="Scale"){
            float scale=float(luaL_checknumber(L,3));
            lua_pushnumber(L,std::max(scale,1e-7f));
            lua_replace(L,3);
        }
        if(field=="AnchorPoint" && isClass(cls,"GuiObject")){
            auto v=checked(L,3);
            if(v.dims!=2)luaL_error(L,"expected Vector2");
            float x=std::clamp(v.v[0],0.f,1.f),y=std::clamp(v.v[1],0.f,1.f);
            if(x!=v.v[0] || y!=v.v[1]){
                pushVec(L,{2,{x,y}});
                lua_replace(L,3);
            }
        }
        if(cls=="UITextSizeConstraint" && (field=="MinTextSize" || field=="MaxTextSize")){
            // Each endpoint is independent. Studio permits MinTextSize > MaxTextSize.
            // Match integer conversion before clamping without casting out of range.
            double value=std::trunc(lua_tonumber(L,3));
            int size=value>=1 && value<=INT32_MAX ? int(std::min(value,100.)) : 1;
            lua_pushinteger(L,size);
            lua_replace(L,3);
        }
        if(cls=="UISizeConstraint" && (field=="MinSize" || field=="MaxSize")){
            bool lower=field=="MinSize";
            auto requested=vec(L,3);
            lua_getref(L,object(L,1)->fields);
            lua_getfield(L,-1,lower?"MaxSize":"MinSize");
            auto other=vec(L,-1);
            lua_pop(L,2);
            if(requested && other){
                for(int axis=0;axis<2;axis++){
                    float lo=lower?requested->v[axis]:other->v[axis];
                    float hi=lower?other->v[axis]:requested->v[axis];
                    if(!(lo<=hi))luaL_error(L,"MinSize exceeds MaxSize");
                }
            }
        }
        if(cls=="Humanoid" && tree.count(receiver) && tree.at(receiver).local){
            if(field=="HealthChanged")luaL_error(L,"HealthChanged is read-only");
            if(field=="Health" || field=="MaxHealth")return assignHealth(L,receiver,field,code);
        }
        if((cls=="IntConstrainedValue" || cls=="DoubleConstrainedValue") &&
           (field=="Value" || field=="MinValue" || field=="MaxValue") &&
           tree.count(receiver) && tree.at(receiver).local)
            return assignConstrained(L,receiver,cls=="IntConstrainedValue",field,code);
        if((cls=="AudioSearchParams" && (field=="MinDuration" || field=="MaxDuration" || field=="MaxPageSize")) ||
           (cls=="IntValue" && field=="Value") || (field=="LayoutOrder" && isClass(cls,"GuiObject"))){
            double n=luaL_checknumber(L,3);
            if(!std::isfinite(n))luaL_error(L,"expected finite number");
            n=field=="LayoutOrder"?std::trunc(n):std::round(n);
            lua_pushnumber(L,n==0?0.:n);lua_replace(L,3);
        }
    }
    if(localPart(session(L),receiver) && lua_type(L,2)==LUA_TSTRING){
        auto& state=session(L);
        if(bytes(L,2)=="CollisionGroupId"){
            int i=luaL_checkinteger(L,3);
            auto& g=worldMethods::groups(state,worldMethods::root(state,receiver));
            if(i>=0 && i<32 && !g[i].first.empty()){
                lua_pushlstring(L,g[i].first.data(),g[i].first.size());
                property(L,object(L,1),"CollisionGroup",-1);lua_pop(L,1);
                state.legacyGroups.erase(receiver);
            }else state.legacyGroups[receiver]=i;
        }else if(bytes(L,2)=="CollisionGroup"){
            if(lua_type(L,3)!=LUA_TSTRING)luaL_typeerror(L,3,"string");
            state.legacyGroups.erase(receiver);
        }
    }
    if(localPart(session(L),receiver) && lua_type(L,2)==LUA_TSTRING &&
       partAssign(L,receiver,string(bytes(L,2)),code))return 0;
    lua_getref(L, object(L, 1)->fields);
    lua_pushvalue(L, 2);
    lua_rawget(L,-2);
    if(lua_isnil(L,-1) && tree.count(receiver) && lua_type(L,2)==LUA_TSTRING)
        observedDefaults::fill(L,classes.at(receiver),bytes(L,2));
    const bool changed=changedValue(L);
    lua_pop(L,1);
    lua_pushvalue(L,2);
    if (lua_isnil(L, 3)) lua_pushlightuserdata(L, &nilMarker);
    else lua_pushvalue(L, 3);
    lua_rawset(L, -3);
    if(changed && (spelling=="AudioSubType" || spelling=="AudioSubtype") && tree.count(receiver) &&
       session(L).classes.at(receiver)=="AudioSearchParams")
        property(L,object(L,1),spelling=="AudioSubType"?"AudioSubtype":"AudioSubType",3);
    if(changed && (spelling=="AudioInteractionGroup" || spelling=="Parent"))session(L).mixerFrames.erase(receiver);
    if(changed && spelling=="Type" && tree.count(receiver) && session(L).classes.at(receiver)=="HapticEffect")
        session(L).curves.erase(receiver);
    if(changed && (spelling=="ChainRoot" || spelling=="EndEffector"))
        session(L).ikChains.erase(receiver);
    if(changed && (spelling=="Position" || spelling=="Size"))session(L).pageBounds.erase(receiver);
    recordChange(L,receiver,false,changed,code,oldParent,writeInputs);
    if(changed && !lua_isnil(L,3) && tree.count(receiver) && session(L).classes.at(receiver)=="RemoteFunction" &&
       (spelling=="OnClientInvoke" || spelling=="OnServerInvoke"))
        localRemote::assigned(L,receiver,spelling=="OnClientInvoke");
    if(changed && (spelling=="DragUDim2" || spelling=="DragRotation") && tree.count(receiver) &&
       session(L).classes.at(receiver)=="UIDragDetector")
        rigQuery::moveGui(L,receiver,spelling=="DragRotation");
    if(changed && (spelling=="Enabled" || spelling=="Type" || spelling=="Parent") && session(L).tree.count(receiver))
        localData::changed(L,receiver,spelling);
    return 0;
}

int writeField(lua_State* L){return assignField(L,false);}
void initLocalInstance(lua_State* L,const string& klass){
    auto& s=session(L);
    int id=object(L,-1)->id;
    localInstance(L,object(L,-1));
    guestControls::init(L,object(L,-1),klass);
    mediaServices::init(L,object(L,-1),klass);
    initGui(L,object(L,-1),klass);
    initSequences(L,object(L,-1),klass);
    scene::init(L,object(L,-1),klass);
    animation::init(L,object(L,-1),klass);
    localData::init(L,object(L,-1),klass);
    rigQuery::init(L,object(L,-1),klass);
    localObjects::init(L,object(L,-1),klass);
    localEndpoints::init(L,object(L,-1),klass);
    displayEffects::init(L,object(L,-1),klass);
    jointOps::init(L,object(L,-1),klass);
    localSystems::init(L,object(L,-1),klass);
    if(klass=="BodyPartDescription"){
        auto o=object(L,-1);
        lua_pushnumber(L,0);property(L,o,"AssetId",-1);lua_pop(L,1);
        pushUI(L,{UiKind::Color,{}});property(L,o,"Color",-1);lua_pop(L,1);
        pushDefaultEnum(L,"BodyPart","Head");property(L,o,"BodyPart",-1);lua_pop(L,1);
        lua_pushlightuserdata(L,&nilMarker);property(L,o,"Instance",-1);lua_pop(L,1);
    }
    if(klass=="GetTextBoundsParams"){
        auto o=object(L,-1);
        auto put=[&](const char* field){property(L,o,field,-1);lua_pop(L,1);};
        pushDescriptor(L,oldFont(L,"SourceSans"));put("Font");
        lua_pushliteral(L,"");put("Text");
        lua_pushnumber(L,20);put("Size");lua_pushnumber(L,0);put("Width");
        lua_pushboolean(L,false);put("RichText");
    }
    if(klass=="AudioDeviceInput"){
        pushDefaultEnum(L,"AccessModifierType","Deny");
        property(L,object(L,-2),"AccessType",-1);lua_pop(L,1);
    }
    studioValues::init(L,object(L,-1),klass);
    guiText::init(L,object(L,-1),klass);
    if(klass=="HumanoidDescription"){
        for(int i=1;i<=8;i++){
            lua_pushliteral(L,"");property(L,object(L,-2),localText::accessoryFields[i],-1);lua_pop(L,1);
        }
    }
    if(klass=="LocalizationTable"){
        lua_pushliteral(L,"en-us");property(L,object(L,-2),"SourceLocaleId",-1);lua_pop(L,1);
    }
    if(klass=="ValueCurve"){
        lua_pushinteger(L,0);property(L,object(L,-2),"Length",-1);lua_pop(L,1);
        lua_pushliteral(L,"nil");property(L,object(L,-2),"ValueType",-1);lua_pop(L,1);
    }
    audioGraph::init(L,object(L,-1),klass);
    for(auto& item:rangeProperties)if(klass==item.owner){
        pushUI(L,{UiKind::Range,{item.low,item.high}});
        property(L,object(L,-2),item.key,-1);
        lua_pop(L,1);
    }
    if(klass=="TextLabel" || klass=="TextButton" || klass=="TextBox"){
        auto label=object(L,-1);
        pushDefaultEnum(L,"Font","Legacy");
        property(L,label,"Font",-1);
        lua_pop(L,1);
        pushDescriptor(L,oldFont(L,"Legacy"));
        property(L,label,"FontFace",-1);
        lua_pop(L,1);
    }
    if(klass=="Camera")camera::init(L,object(L,-1),false);
    if(klass=="Humanoid"){
        lua_pushnumber(L,100);
        for(auto key:{"Health","MaxHealth"})property(L,object(L,-2),key,-1);
        lua_pop(L,1);
    }
    if(isClass(klass,"GuiObject") || klass=="UIScale"){
        bool scale=klass=="UIScale";
        lua_pushinteger(L,scale?1:0);
        property(L,object(L,-2),scale?"Scale":"Rotation",-1);
        lua_pop(L,1);
    }
    if(klass=="Path2D"){
        s.paths.try_emplace(id);
        auto obj=object(L,-1);
        lua_pushboolean(L,true);property(L,obj,"Visible",-1);lua_pop(L,1);
        lua_pushinteger(L,1);
        for(auto key:{"Thickness","ZIndex"})property(L,obj,key,-1);
        lua_pop(L,1);
        pushUI(L,{UiKind::Color,{}});property(L,obj,"Color3",-1);lua_pop(L,1);
    }
    if(klass=="FloatCurve" || klass=="RotationCurve")s.curves.try_emplace(id);
    if(klass=="EulerRotationCurve"){
        pushDefaultEnum(L,"RotationOrder","XYZ");property(L,object(L,-2),"RotationOrder",-1);lua_pop(L,1);
    }
    if(isClass(klass,"BasePart"))initPart(L,object(L,-1));
    if(isClass(klass,"ValueBase")){
        auto obj=object(L,-1);
        if(klass=="DoubleConstrainedValue" || klass=="IntConstrainedValue"){
            lua_pushinteger(L,0);property(L,obj,"MinValue",-1);lua_pop(L,1);
            lua_pushinteger(L,klass=="DoubleConstrainedValue"?1:10);property(L,obj,"MaxValue",-1);lua_pop(L,1);
            lua_pushinteger(L,0);
        }
        else if(klass=="StringValue")lua_pushliteral(L,"");
        else if(klass=="BoolValue")lua_pushboolean(L,false);
        else if(klass=="Vector3Value")pushVec(L,asVec({}));
        else if(klass=="CFrameValue")pushEngine(L,{},"");
        else if(klass=="Color3Value")pushUI(L,{UiKind::Color,{}});
        else if(klass=="BrickColorValue")pushUI(L,{UiKind::Brick,{194}});
        else if(klass=="ObjectValue")lua_pushlightuserdata(L,&nilMarker);
        else if(klass=="NumberValue" || klass=="IntValue")lua_pushinteger(L,0);
        else lua_pushnil(L);
        property(L,obj,"Value",-1);
        lua_pop(L,1);
    }
    propertyValues::remember(L,object(L,-1),klass);
}

int newInstance(lua_State* L) {
    if (lua_type(L,1)!=LUA_TSTRING || bytes(L,1).empty())
        luaL_error(L,"expected a class name");
    auto& s=session(L);
    const int parent=lua_gettop(L)>=2 ? 2 : 0;
    if(parent && !lua_isnil(L,parent)) {
        auto owner=object(L,parent);
        if(owner && (s.meshes.count(owner->id) || s.images.count(owner->id)))luaL_error(L,"expected instance Parent or nil");
        if (!owner || !s.tree.count(owner->id)) luaL_error(L,"expected instance Parent or nil");
    }
    const string klass(bytes(L,1).substr(0,bytes(L,1).find(char(0))));
    if(klass.empty())luaL_error(L,"expected a class name");
    if(klass=="Player")engineError(L,"The current thread cannot create 'Player' (lacking capability WritePlayer)");
    const auto* type=catalog(classesDB,klass);
    if(!type || type->notCreatable)
        engineError(L,"Unable to create an Instance of type \"%s\"",klass.c_str());
    string args=quote(klass);
    if(parent) args+=", "+show(L,parent);
    const string name=makeObject(L,{},klass);
    instance(L,object(L,-1),klass,parent);
    int id=object(L,-1)->id;
    initLocalInstance(L,klass);
    s.tree.at(id).scriptOwned=true;
    s.producers[id]=s.events+1;
    recordChildren(L,s.tree.at(id).parent,true,{id},"local "+name+" = Instance.new("+args+")");
    return 1;
}

// Fixed pre-render input. Projection reads the current camera on demand.
int playerMouse(lua_State* L,int player,const string& call){
    auto& s=session(L);
    if(player!=s.localPlayerId)engineError(L,"GetMouse can only be called from the local player");
    if(s.mouseRef){
        lua_getref(L,s.mouseRef);
        emit(L,"call",call);
        return 1;
    }
    const string label=makeObject(L,{},"mouse");
    Object* mouse=object(L,-1);
    instance(L,mouse,"PlayerMouse");
    localInstance(L,mouse);
    s.mouseRef=lua_ref(L,-1);
    auto set=[&](const char* key){property(L,mouse,key,-1);lua_pop(L,1);};
    s.tree.at(mouse->id).name="Instance";
    lua_pushliteral(L,"Instance");set("Name");
    lua_pushliteral(L,"");set("Icon");
    for(auto key:{"Target","TargetFilter"}){lua_pushlightuserdata(L,&nilMarker);set(key);}
    constexpr int width=800,height=600,x=-1,y=-1;
    lua_pushinteger(L,x);set("X");
    lua_pushinteger(L,y);set("Y");
    lua_pushinteger(L,width);set("ViewSizeX");
    lua_pushinteger(L,height);set("ViewSizeY");
    emit(L,"call","local "+label+" = "+call);
    return 1;
}

string Session::urlReport() const {
    if(http.urls().empty() && !http.wasClipped())return {};
    string out=R"(,"requested_urls":[)";
    bool first=true;
    for(auto& url:http.urls()){
        if(!first)out+=",";
        first=false;
        appendQuoted(out,url,true);
    }
    out+="]";
    if(http.wasClipped())out+=R"(,"urls_clipped":true)";
    return out;
}

// Responses are exact local snapshots. No URL is ever resolved by the worker.
int httpResponse(lua_State* L,string_view op,int index,const string& call,const string& meta){
    auto& s=session(L);
    string url;
    if(lua_type(L,index)==LUA_TSTRING){
        auto value=stringData(L,index);
        if(value.size()<=2048)url=string(value);
        else s.http.markClipped();
    }
    const auto* response=s.http.lookup(op,url);
    string info=R"(,"operation":)"+quote(op,true)+R"(,"http_url":)"+quote(url,true)+meta;
    if(!response){
        emit(L,"blocked","-- blocked: "+call,-1,info);
        engineError(L,"Network access is disabled");
    }
    const auto& body=*response;
    emit(L,"call",call+" -- local HTTP stub",-1,info+R"(,"stubbed":true,"response_bytes":)"+std::to_string(body.size()));
    if(op=="request"){
        lua_createtable(L,0,4);
        lua_pushboolean(L,true);lua_setfield(L,-2,"Success");
        lua_pushinteger(L,200);lua_setfield(L,-2,"StatusCode");
        lua_newtable(L);lua_setfield(L,-2,"Headers");
        lua_pushlstring(L,body.data(),body.size());lua_setfield(L,-2,"Body");
    }else lua_pushlstring(L,body.data(),body.size());
    return 1;
}

int invokeObject(lua_State* L, const char* method) {
    if(!object(L,1))luaL_typeerror(L,1,"Instance");
    auto& s = session(L);
    const bool random=s.randoms.count(object(L,1)->id)!=0;
    if(random && !method)luaL_error(L,"attempt to call a Random value");
    if(random && !rngMethod(method))luaL_error(L,"unknown Random method");
    string base = show(L, 1);
    Sources inputs;
    bool partial=false;
    string call = base + (method ? ":" + string(method) : "") + "(" + arguments(L, 2,&inputs,&partial) + ")";
    string canonical;
    if(method && s.tree.count(object(L,1)->id)){
        canonical=instanceAlias(s.classes.at(object(L,1)->id),method);
        if(!canonical.empty())method=canonical.c_str();
    }
    bool service = method && base == "game" &&
        (!std::strcmp(method,"GetService") || !std::strcmp(method,"service"))
        && lua_gettop(L) == 2 && lua_type(L, 2) == LUA_TSTRING;
    auto id=object(L,1)->id;
    if (method) {
        if(s.tree.count(id)){
            const string& cls=s.classes.at(id);
            string_view op(method);
#ifdef LOGGER_ISOLATED
            if(cls=="DataModel" && (op=="HttpGet" || op=="HttpGetAsync" || op=="HttpPost" || op=="HttpPostAsync")){
                return httpResponse(L,op,2,call,originMeta(inputs,partial));
            }
            // An isolated idle trial can record attempted input as an inert
            // observation. Never dispatch it to a device or the host.
            if(cls=="VirtualUser" && s.uiChoice && s.callbackDepth &&
               s.signalLabels.count(s.uiChoice) && s.signalLabels.at(s.uiChoice)=="Idled" &&
               (op=="CaptureController" || op=="ClickButton1" || op=="ClickButton2" ||
                op=="Button1Down" || op=="Button1Up" || op=="Button2Down" || op=="Button2Up")){
                emit(L,"call",call+" -- simulated, no host input",-1,R"(,"simulated":true)");
                return 0;
            }
#endif
            if(auto capability=serviceValues::requiredCapability(cls,op))
                engineError(L,"The current thread cannot call '%s' (lacking capability %s)",method,capability);
            if(!isClass(cls,"Instance") && !declaresMember(cls,op))
                engineError(L,"%s is not a valid member of %s",method,cls.c_str());
            if(propertyValues::method(op) && isClass(cls,"Instance")){
                int result=propertyValues::invoke(L,id,cls,op,call,inputs);
                if(result>=0)return result;
            }
            if(cls=="StyleSheet" && (op=="GetDerives" || op=="SetDerives"))return propertyValues::sheets(L,id,op,call);
            if(cls=="CollectionService" && localCollections::handles(op))return localCollections::invoke(L,id,op,call);
            if(cls=="ContextActionService" && contextActions::handles(op))return contextActions::invoke(L,id,op,call);
            if(cls=="Camera" && orbit::handles(op))return orbit::invoke(L,id,op,call);
            if(cls=="EncodingService" && contentDigest::handles(op))return contentDigest::invoke(L,op,call,inputs);
            if(sweep::handles(op) && isClass(cls,"WorldRoot")){
                if(op=="BulkMoveTo")return sweep::bulk(L,call);
                return sweep::cast(L,id,op,call);
            }
            if(cls=="Terrain" && terrainGrid::handles(op))return terrainGrid::invoke(L,id,op,call);
            if(cls=="SoundService" && op=="GetMixerTime"){
                // The offline mixer advances in scheduler time, with no audio device.
                lua_pushnumber(L,s.now);
                return scene::returned(L,call);
            }
            if(cls=="UserInputService" && op=="CreateVirtualInput"){
                s.input.owner=id;
                string label=makeObject(L,{},"virtualInput");
                auto handle=object(L,-1);
                instance(L,handle,"VirtualInput");
                localInstance(L,handle);
                emit(L,"call","local "+label+" = "+call);s.producers[handle->id]=s.events;
                return 1;
            }
            if(cls=="TextService" && op=="GetTextBoundsAsync")return textMetrics::bounds(L,call);
            if(cls=="LocalizationService" && (op=="GetTableEntries" || op=="GetCorescriptLocalizations"))return localText::tables(L,id,op,call);
            if(solid::family(cls,op))return solid::invoke(L,id,cls,op,call);
            if(navigation::family(cls,op))return navigation::invoke(L,id,cls,op,call);
            if(jointOps::family(cls,op))return jointOps::invoke(L,id,cls,op,call);
            if(avatarEditor::handles(cls,op)){
                int count=avatarEditor::invoke(L,id,op,call);
                if(count>=0)return count;
            }
            if(cls=="RemoteFunction" && (op=="InvokeClient" || op=="InvokeServer"))
                return localRemote::invoke(L,id,op=="InvokeClient",call);
            if(serviceScope::handles(cls,op)){
                int count=serviceScope::invoke(L,id,cls,op,call);
                if(count>=0 || (cls=="TeleportService" && op=="PromptExperienceDetailsAsync"))return count;
            }
            if(guestControls::handles(cls,op)){
                int count=guestControls::invoke(L,id,cls,op,call);
                if(count>=0)return count;
            }
            if(mediaServices::handles(cls,op)){
                int count=mediaServices::invoke(L,id,cls,op,call);
                if(count>=0 || (cls=="AudioTextToSpeech" && op=="LoadAsync"))return count;
            }
            if(clientServices::handles(cls,op)){
                int count=clientServices::invoke(L,id,cls,op,call);
                if(count>=0)return count;
            }
            if(accountCalls::handles(cls,op)){
                int count=accountCalls::invoke(L,id,cls,op,call);
                if(count>=0)return count;
            }
            if(offlineCalls::handles(cls,op)){
                int count=offlineCalls::invoke(L,id,cls,op,call);
                if(count>=0)return count;
            }
            if(characterRig::handles(cls,op))return characterRig::build(L,call);
            if(localCatalog::handles(cls,op))return localCatalog::invoke(L,id,op,call);
            if(clientPlayer::handles(cls,op))return clientPlayer::invoke(L,id,cls,op,call);
            if(localSystems::handles(cls,op))return localSystems::invoke(L,id,cls,op,call);
            if(displayEffects::handles(cls,op))return displayEffects::invoke(L,id,cls,op,call,inputs);
            if(offlineSettings::handles(cls,op))return offlineSettings::invoke(L,id,cls,op,call);
            if(geometryQueries::handles(cls,op))return geometryQueries::invoke(L,id,cls,op,call);
            if(localEndpoints::handles(cls,op))return localEndpoints::invoke(L,id,cls,op,call);
            if(cls=="SerializationService" && (op=="SerializeValue" || op=="DeserializeValue"))return valueCodec::invoke(L,id,op,call,inputs);
            if(cls=="ReflectionService" && reflection::handles(op))return reflection::invoke(L,id,op,call);
            if(cls=="TextService" && op=="GetTextSize")return textMetrics::measure(L,call);
            if(localChat::handles(cls,op))return localChat::invoke(L,id,cls,call);
            if(history::handles(cls,op))return history::invoke(L,id,cls,op,call);
            if(localObjects::handles(cls,op))return localObjects::invoke(L,id,cls,op,call);
            if(options::handles(cls,op))return options::invoke(L,id,cls,op,call);
            if(rigQuery::handles(cls,op))return rigQuery::invoke(L,id,cls,op,call);
            if(pages::handles(cls,op))return pages::invoke(L,id,op,call);
            if(localData::handles(cls,op))return localData::invoke(L,id,cls,op,call);
            if(offlineAssets::handles(cls,op))return offlineAssets::invoke(L,id,op,call);
            if(deviceValues::handles(cls,op))return deviceValues::invoke(L,id,cls,op,call);
            if(animation::handles(cls,op))return animation::invoke(L,id,cls,op,call);
            if(cls=="Humanoid" && character::handles(op))return character::invoke(L,id,op,call);
            if(cls=="RunService" && virtualFrame::service(op))return virtualFrame::binding(L,id,op,call);
            if(localPart(s,id) && rigidValues::handles(op))return rigidValues::invoke(L,id,op,call);
            if(cls=="AnimationTrack" && op=="Clone")engineError(L,"%s cannot be cloned",s.tree.at(id).name.c_str());
            if(studioValues::handles(cls,op))return studioValues::invoke(L,id,cls,op,call,inputs);
            if(localText::handles(cls,op))return localText::invoke(L,id,cls,op,call);
            if(environmentValues::handles(cls,op)){
                if(cls=="Lighting")return environmentValues::light(L,id,op,call,inputs);
                if(cls=="Terrain")return environmentValues::terrain(L,op,call);
                return environmentValues::emptyCurve(L,id,op,call);
            }
            if(editable::resourceFamily(cls,op))return editable::resourceCall(L,id,cls,op,call);
            if(editable::family(cls,op))return editable::invoke(L,id,cls,op,call);
            if(s.tree.at(id).local && audioGraph::family(cls,op))return audioGraph::invoke(L,id,cls,op,call);
            if(screenHits::family(cls,op))return screenHits::query(L,id,call);
            if(localTween::family(cls,op))return localTween::invoke(L,id,op,call);
            if(auto f=scene::family(s,id,cls,op))return scene::invoke(L,id,op,call,f);
            if(auto f=worldMethods::family(s,id,cls,op))return worldMethods::invoke(L,id,op,call,f);
            if(axesMethod(cls,op))return axesCall(L,id,op,call);
            if(cls=="UserInputService" && virtualInput::handles(op))return virtualInput::invoke(L,id,op,call);
            if(cls=="Camera" && camera::method(op))return camera::project(L,op,call);
            if(op=="Raycast" && isClass(cls,"WorldRoot"))return camera::raycast(L,id,call);
            if(cls=="GuiService" && op=="GetGuiInset"){
                auto input=camera::currentInput(s);
                pushVec(L,Vec{2,{0,input?float(input->top):0.f,0}});
                pushVec(L,Vec{2,{0,input?float(input->bottom):0.f,0}});
                emit(L,"call",call);
                return 2;
            }

            auto scalarCall=[&](){
                emit(L,"call",call,-1,originMeta(inputs,partial)+scalarMeta(L));
                rememberResult(L,call,true);
                return 1;
            };
            if(cls=="RunService" && serviceValues::runQuery(op)){
                // The simulated guest is a running client, including during startup.
                lua_pushboolean(L,op=="IsClient" || op=="IsRunning");
                return scalarCall();
            }
            if(cls=="TweenService" && op=="SmoothDamp")return damping::call(L,call,inputs);
            if(cls=="TweenService" && op=="GetValue"){serviceValues::tween(L);return scalarCall();}
            if(cls=="HttpService" && op=="UrlEncode"){serviceValues::urlEncode(L);return scalarCall();}
            if(cls=="Players" && op=="players"){method="GetPlayers";op=method;}
            if(cls=="Players" && op=="playerFromCharacter"){method="GetPlayerFromCharacter";op=method;}
            if(op=="children"){method="GetChildren";op=method;}
            if(declaresMember(cls,op,pluginMethods))
                engineError(L,"The current thread cannot call '%s' (lacking capability PluginOrOpenCloud)",method);
            if(lua_isnoneornil(L,2)){
                const bool relation=op=="IsAncestorOf" || op=="IsDescendantOf";
                if(op=="IsA" || op=="WaitForChild" || (op.find("FindFirst")==0 && instanceMethod(op)) ||
                    op=="GetPropertyChangedSignal" || op=="GetAttributeChangedSignal" || (relation && lua_isnone(L,2)))
                    engineError(L,"Argument 1 missing or nil");
            }
            if(serviceName(cls)){
                if(!s.inferMembers && !declaresMember(cls,op) && !methodFamily(s,id,op))
                    engineError(L,"%s is not a valid member of %s \"%s\"",method,cls.c_str(),s.tree.at(id).name.c_str());
                if(op=="Destroy")engineError(L,"The Parent property of %s is locked",s.tree.at(id).name.c_str());
                if(op=="Remove")lockedParent(L,id,0);
                if(op=="Clone" && !s.inferMembers){
                    if(s.tree.at(id).archivable && cls!="RunService")engineError(L,"%s cannot be cloned",cls.c_str());
                    lua_pushnil(L);
                    emit(L,"call",call+" -- nil");
                    return 1;
                }
            }
        }
        if(s.classes.count(id) && s.classes.at(id)=="Player" && !std::strcmp(method,"GetMouse"))
            return playerMouse(L,id,call);
        if(s.classes.count(id) && s.classes.at(id)=="BindableFunction" && !std::strcmp(method,"Invoke"))
            return invokeBindableFunction(L,call);
        if(s.classes.count(id) && (s.classes.at(id)=="RemoteEvent" || s.classes.at(id)=="UnreliableRemoteEvent") &&
           (!std::strcmp(method,"FireServer") || !std::strcmp(method,"FireClient") || !std::strcmp(method,"FireAllClients"))){
            if(!std::strcmp(method,"FireClient")){
                auto player=object(L,2);
                if(!player || !s.classes.count(player->id) || s.classes.at(player->id)!="Player")
                    luaL_typeerror(L,2,"Player");
            }
            checkEventArguments(L,!std::strcmp(method,"FireClient")?3:2);
            addProducer(s,inputs,id);
            emit(L,"call",call,-1,",\"external\":true,\"operation\":"+quote(method,true)+
                ",\"delivery\":\"not_sent\""+originMeta(inputs,partial));
            return 0;
        }
#ifdef LOGGER_ISOLATED
        if(codecMethod(method) && s.classes.count(id) && s.classes.at(id)=="EncodingService")
            return codecCall(L,method,call);
#endif
        if(s.classes.count(id) && s.classes.at(id)=="Workspace" && !std::strcmp(method,"GetServerTimeNow")){
#ifdef LOGGER_ISOLATED
            lua_pushnumber(L,s.epochMs/1000.0+s.wallElapsed());
#else
            lua_pushnumber(L,std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count()+s.now);
#endif
            emit(L,"call",call,-1,scalarMeta(L));
            rememberResult(L,call,true);
            return 1;
        }
        if(s.classes.count(id) && s.classes.at(id)=="HttpService" && !std::strcmp(method,"GenerateGUID")){
            bool braces=true;
            if(lua_isboolean(L,2))braces=lua_toboolean(L,2);
            else if(lua_type(L,2)==LUA_TNUMBER)braces=lua_tonumber(L,2)!=0;
            else if(!lua_isnoneornil(L,2))
                luaL_error(L,"Unable to cast %s to bool",lua_istable(L,2)?"Array":luaL_typename(L,2));
            char guid[]="{00000000-0000-0000-0000-000000000000}";
            constexpr char hex[]="0123456789abcdef";
            uint64_t bits=0;
            for(int pos=1,n=0;pos<=36;++pos){
                if(guid[pos]=='-')continue;
                if(n%16==0)bits=s.guidRandom();
                unsigned digit=unsigned(bits & 15);
                bits>>=4;
                if(n==12)digit=4;
                if(n==16)digit=8|(digit&3);
                guid[pos]=hex[digit];
                ++n;
            }
            lua_pushlstring(L,guid+(braces?0:1),braces?38:36);
            emit(L,"call",call,-1,originMeta(inputs));
            rememberResult(L,call,true);
            return 1;
        }
        if(s.classes.count(id) && s.classes.at(id)=="HttpService" && !std::strcmp(method,"JSONDecode")){
            if(lua_gettop(L)<2)luaL_error(L,"JSONDecode expects a string");
            if(auto source=object(L,2);source && !s.classes.count(source->id)){
                // Do not fabricate a response body for an external request.
                addProducer(s,inputs,source->id);
                partial=true;
            }else{
                switch(lua_type(L,2)){
                case LUA_TSTRING:{
                    size_t len=0;
                    auto data=lua_tolstring(L,2,&len);
                    ServiceReader reader{L,string_view(data,len)};
                    reader.parse();
                    break;
                }
                case LUA_TBOOLEAN:case LUA_TNUMBER:lua_pushvalue(L,2);break;
                case LUA_TTABLE:lua_newtable(L);break;
                default:luaL_error(L,"JSONDecode expects a string");
                }
                emit(L,"call",call,-1,originMeta(inputs,partial));
                rememberResult(L,call,true);
                return 1;
            }
        }
        if(s.classes.count(id) && s.classes.at(id)=="HttpService" && !std::strcmp(method,"JSONEncode")){
            if(lua_gettop(L)<2)luaL_error(L,"JSONEncode expects a value");
            ServiceJson encoder{L,{},{}};
            encoder.value(2);
            lua_pushlstring(L,encoder.out.data(),encoder.out.size());
            emit(L,"call",call,-1,originMeta(inputs));
            rememberResult(L,call,true);
            return 1;
        }
        if(random)return rngCall(L,id,method,call);
        if(s.paths.count(id) && pathMethod(method)){
            bool approximate=sampledPathMethod(method);
            if(!approximate || !s.opaqueGeometry){
                s.usedApproximation|=approximate;
                return pathCall(L,id,method,call);
            }
            // Use the same unmodeled-result handling as other external calls.
        }
        if(s.curves.count(id) && s.classes.at(id)!="HapticEffect" && curveMethod(method))return curveCall(L,id,method,call);
        if(localPart(s,id)){
            int returned=partCall(L,id,method,call);
            if(returned>=0)return returned;
        }
        // lua_yield returns -1, which signalCall also uses for an unknown method.
        if (!std::strcmp(method,"Clone") && s.tree.count(id) && s.tree.at(id).local)
            return cloneInstance(L,id,call);
        if (!std::strcmp(method,"WaitForChild") && s.tree.count(id))
            return waitForChild(L,id,call);
        if (!std::strcmp(method,"Wait") && s.waitable.count(id))
            return waitForSignal(L,id,call);
        int returned=signalCall(L,id,method,call);
        if(returned>=0) return returned;
        returned=hierarchy(L,id,method,call);
        if(returned==1 && (!std::strcmp(method,"GetFullName") || !std::strcmp(method,"HasTag") || !std::strcmp(method,"GetAttribute") ||
            !std::strcmp(method,"IsDescendantOf") || !std::strcmp(method,"IsAncestorOf") ||
            !std::strncmp(method,"FindFirst",9)))rememberResult(L,call,true);
        if (returned>=0) return returned;
    }
    const bool finding=method && base=="game" && !std::strcmp(method,"FindService");
    if(service || finding){
        luaL_checktype(L,2,LUA_TSTRING);
        string key(lua_tostring(L,2));
        const auto* type=catalog(classesDB,key);
        // Studio recognises a few additional class names outside the public
        // dump. Only GetService attempts creation, never FindService.
        bool knownOnly=key=="AuroraScript" || key=="InternalSyncItem" || key=="SlimDebugSettings";
        if(!finding && !s.services.count(key)){
            if(key=="AuroraScript")engineError(L,"This type can not be instantiated");
            if(key=="Player" || key=="NetworkServer")
                engineError(L,"The current thread cannot create '%s' (lacking capability %s)",key.c_str(),
                            key=="Player"?"WritePlayer":"RobloxEngine");
            if(key=="DebugSettings" || key=="GameSettings" || key=="PhysicsSettings" || key=="RenderSettings")
                knownOnly=true;
            if(key=="LuaSettings" || key=="NetworkSettings" || key=="TaskScheduler" || key=="UserGameSettings")
                engineError(L,"Invalid parent for Service. %s cannot be parented to %s .",key.c_str(),s.tree.at(id).name.c_str());
        }
        if(!type && !knownOnly && !std::binary_search(std::begin(nonServiceTokens),std::end(nonServiceTokens),string_view(key)))
            engineError(L,"'%s' is not a valid Service name",key.c_str());
        if(knownOnly || unavailableService(key) || (s.clientStartup && editOnlyService(key)) || !type || !type->service || (finding && !s.services.count(key) && !initialService(key))){
            lua_pushnil(L);
            emit(L,"call",call);
        }else serviceValue(L,key,call,"call");
    } else if (method && !std::strcmp(method,"IsA") && s.classes.count(id) && lua_type(L,2)==LUA_TSTRING
               && lua_gettop(L)==2) {
        auto query=bytes(L,2);
        const auto& cls=s.classes.at(id);
        bool result=isClass(cls,query);
        emit(L,"call",call + (result ? " -- true" : " -- false (modeled hierarchy)"));
        rememberResult(L,call,true);
        lua_pushboolean(L,result);
    } else {
        if(method && s.tree.count(id) && s.tree.at(id).local)checkLocalMember(L,id,method);
        if(method && s.tree.count(id)){
            if(auto owner=declaredOwner(s.classes.at(id),method)){
                auto member=string(owner)+"."+method;
                if(std::binary_search(std::begin(voidMethods),std::end(voidMethods),string_view(member))){
                    addProducer(s,inputs,id);
                    emit(L,"call",call,-1,R"(,"external":true,"return_count":0,"operation":)"+
                         quote(method,true)+originMeta(inputs,partial));
                    return 0;
                }
            }
        }
        string hint = method ? string(method) + "Result" : base + "Result";
        string name=makeObject(L,{},hint);
        addProducer(s,inputs,id);
        emit(L,"call","local "+name+" = "+call,-1,
             ",\"external\":true,\"operation\":"+quote(method?method:base,true)+originMeta(inputs,partial));
        s.producers[object(L,-1)->id]=s.events;
    }
    return 1;
}
int call(lua_State* L) {return invokeObject(L,nullptr);}
int randomMethod(lua_State* L){
    const char* method=lua_namecallatom(L,nullptr);
    if(!method || !rngMethod(method))engineError(L,"%s is not a valid member of Random",method?method:"");
    auto obj=object(L,1);
    if(!obj || !session(L).randoms.count(obj->id))luaL_typeerror(L,1,"Random");
    return invokeObject(L,method);
}
int method(lua_State* L) {
    const char* name = lua_namecallatom(L, nullptr);
    if (!name || !identifier(name)) luaL_error(L, "unsupported method name");
    return invokeObject(L, name);
}
int output(lua_State* L) {
    Sources inputs;
    bool partial=false;
    string args=arguments(L,1,&inputs,&partial);
    history::printed(L,string_view(lua_tostring(L,lua_upvalueindex(1)))=="warn");
    emit(L,"output",string(lua_tostring(L,lua_upvalueindex(1)))+"("+args+")",-1,originMeta(inputs,partial));
    return 0;
}
#ifdef LOGGER_ISOLATED
// Match Studio's errors at the call site. Removing these globals changes
// the branch taken by scripts that check for their presence first.
int restrictedEnvironment(lua_State* L) {
    engineError(L,"The current thread cannot call '%s' - the target uses APIs not available in the current sandbox",
                lua_tostring(L,lua_upvalueindex(1)));
}
int restrictedLoadstring(lua_State* L) {
    engineError(L,"loadstring() is not available");
}
#endif
int blocked(lua_State* L) {
    Sources inputs;
    bool partial=false;
    string args;
    if(lua_type(L,1)==LUA_TSTRING) {
        args=displayString(L,1,512);
        if(lua_gettop(L)>1) args+=", "+arguments(L,2,&inputs,&partial);
    } else args=arguments(L,1,&inputs,&partial);
    emit(L, "blocked", "-- blocked: loadstring(" + args + ")",-1,
         ",\"operation\":\"loadstring\""+originMeta(inputs,partial)+blockedPreview(L));
    // Parse bounded text only. Never compile guest strings into bytecode.
    size_t n=0;
    const char* source=luaL_checklstring(L,1,&n);
    const char* label=luaL_optstring(L,2,"loadstring");
    auto& budget=session(L).syntaxBudget;
    if(n<=65536 && budget>=n+256){
        budget-=n+256;
        Luau::Allocator arena;
        Luau::AstNameTable names(arena);
        auto tree=Luau::Parser::parse(source,n,names,arena);
        if(tree.errors.empty() && tree.root && tree.root->body.size==0 && !std::memchr(source,0,n)){
            // Comments and whitespace have no executable statements.
            lua_pushcfunction(L,[](lua_State*) -> int {return 0;},"empty chunk");
            return 1;
        }
        if(!tree.errors.empty()){
            const auto& error=tree.errors.front();
            string message=string(label, std::min<size_t>(strlen(label),128))+":"+
                std::to_string(error.getLocation().begin.line+1)+": "+error.getMessage();
            lua_pushnil(L);
            lua_pushlstring(L,message.data(),message.size());
            return 2;
        }
    }
    luaL_error(L, "dynamic loading disabled");
}

#ifdef LOGGER_ISOLATED
// Only the isolated trace worker installs this entry point. It has no
// resolver for URLs, files or opaque handles. Feed only our own compiler's
// output to the VM, including when the input looks like serialized bytecode.
int compileLocalSource(lua_State* L){
    auto& s=session(L);
    if(!s.localSource || !s.chunkOptions || lua_isuserdata(L,1))return blocked(L);
    size_t n=0;
    const char* data=luaL_checklstring(L,1,&n);
    if(s.compiledChunks>=128 || n>10*MiB || n>s.sourceRemaining)
        stop(s,"loadstring compile budget",L);
    unsigned chunk=++s.compiledChunks;
    s.sourceRemaining-=n;
    if(s.replay.active){
        s.replay.field("chunk");
        s.replay.field(string_view(data,n));
    }
    if(double(std::clock())/CLOCKS_PER_SEC>=s.cpuSeconds)stop(s,"CPU budget",L);
    string meta=R"(,"operation":"loadstring","chunk":)"+std::to_string(chunk)+blockedPreview(L);
    if(n && (static_cast<unsigned char>(*data)==27 || *data==0 || std::memchr(data,0,n))){
        emit(L,"blocked","-- blocked: binary loadstring",-1,meta+R"(,"reason":"binary input")");
        lua_pushnil(L);
        lua_pushliteral(L,"binary input disabled");
        return 2;
    }
    size_t length=0;
    const char* label=luaL_optlstring(L,2,"=loadstring",&length);
    string name(label,std::min<size_t>(128,length));
    // Compiling returns a closure. The guest decides whether and when to
    // call it. Keep the same VM, globals, threads, allocator and step meter.
    bool reused=false;
    auto code=compileSource(string(data,n),*s.chunkOptions,reused);
    if(reused)meta+=R"(,"local_register_reuse":true)";
    if(double(std::clock())/CLOCKS_PER_SEC>=s.cpuSeconds)stop(s,"CPU budget",L);
    // The caller may have installed global metamethods. Avoid resolving
    // imports eagerly or treating mutable global bindings as constant.
    lua_setsafeenv(L,LUA_GLOBALSINDEX,false);
    if(luau_load(L,name.c_str(),code.data(),code.size(),0)!=0){
        emit(L,"source_load","-- loadstring: compile error",-1,meta+R"(,"compiled":false)");
        lua_pushnil(L);
        lua_insert(L,-2);
        return 2;
    }
    // A Clean retry can spend two retry slots in ONE process. This
    // ceiling is absolute process CPU time, never a new clock per load.
    if(s.pooledRetry && !s.replay.enabled)s.cpuSeconds=20.0;
    auto entry=clvalue(L->top-1)->l.p;
    // Eager chunks each start prototype numbering at zero. Give them a
    // disjoint range so that stack/branch records never alias the parent.
    const int base=s.nextPrototype;
    std::vector<Proto*> work{entry};
    while(!work.empty()){
        auto p=work.back();
        work.pop_back();
        if(s.nextPrototype>=1048576)stop(s,"loadstring prototype budget",L);
        p->bytecodeid=s.nextPrototype++;
        for(int j=0;j<p->sizep;++j)work.push_back(p->p[j]);
    }
    if(s.coverage.ready)s.coverage.prepare(entry);
    if(s.ir.enabled)s.ir.append(entry,s.nextPrototype);
    // Desktop-only recovery. Keep the normal event preview small, and
    // retain complete text only if JSON encoding preserves every byte.
    if(s.retainChunks && n<=256*1024 && n<=MiB-s.retainedChunkBytes &&
       (n>8192 || meta.find("\"preview_omitted\":true")!=string::npos || std::memchr(data,'\r',n))){
        const string_view text(data,n);
        size_t i=0;
        while(i<n){
            const unsigned char c=text[i];
            if(c=='\n'||c=='\r'||c=='\t'||(c>=32&&c<127)){++i;continue;}
            const auto width=visibleUtf8(text,i);
            if(!width)break;
            i+=width;
        }
        if(i==n){
            auto encoded=quote(text,true);
            if(encoded.size()<=MiB-s.retainedChunkBytes){
                s.retainedChunkBytes+=encoded.size();
                meta+=",\"chunk_source\":"+encoded;
            }
        }
    }
    emit(L,"source_load","-- loadstring: "+std::to_string(n)+" bytes",-1,meta+
         R"(,"compiled":true,"entry_proto":)"+std::to_string(base)+
         R"(,"prototype_count":)"+std::to_string(s.nextPrototype-base));
    return 1;
}
#endif

// Inspect only the failing frame. Never invoke __len, __index or __tostring
// while reporting the original VM error.
string failedLengthInput(lua_State* L){
    auto frame=L->ci;
    if(!isLua(frame) || !frame->p || !frame->savedpc || frame->base!=L->base)return {};
    auto pc=frame->savedpc-frame->p->code;
    if(pc<=0 || pc>frame->p->sizecode)return {};
    auto instr=frame->p->code[pc-1];
    if(LUAU_INSN_OP(instr)!=LOP_LENGTH)return {};
    int reg=LUAU_INSN_B(instr);
    if(reg>=frame->p->maxstacksize || reg+1>=lua_gettop(L))return {};
    auto obj=object(L,reg+1);
    if(!obj)return {};
    auto& s=session(L);
    Sources ids;
    addProducer(s,ids,obj->id);
    if(ids.empty())return {};
    return R"(,"failed_operation":"length")"+originMeta(ids);
}
// Read only a witnessed failed CALL before the protected frame unwinds.
// Never invoke guest code or re-read a global to reconstruct its value.
string caughtLiteral(lua_State* L,const TValue* v,int depth,int& budget,std::set<const LuaTable*>& seen){
    if(--budget<0)return {};
    if(ttisnumber(v)&&std::isfinite(nvalue(v)))return numberText(nvalue(v));
    if(ttisboolean(v))return bvalue(v)?"true":"false";
    if(ttisstring(v)&&tsvalue(v)->len<=96)return quote(string_view(svalue(v),tsvalue(v)->len));
    if(!ttistable(v)||depth>=3)return {};
    auto t=hvalue(v);
    if(t->metatable||t->sizearray>64||sizenode(t)>64||!seen.insert(t).second)return {};
    std::vector<string> fields;
    auto append=[&](string key,const TValue* value){
        if(key.empty()||fields.size()>=12)return false;
        auto text=caughtLiteral(L,value,depth+1,budget,seen);
        if(text.empty())return false;
        fields.push_back("["+key+"] = "+text);
        return true;
    };
    for(int i=0;i<t->sizearray;++i)
        if(!ttisnil(t->array+i)&&!append(std::to_string(i+1),t->array+i))return {};
    for(int i=0;i<sizenode(t);++i){
        auto node=t->node+i;
        if(ttisnil(&node->val))continue;
        TValue key;
        getnodekey(L,&key,node);
        if(ttistable(&key)||!append(caughtLiteral(L,&key,depth+1,budget,seen),&node->val))return {};
    }
    std::sort(fields.begin(),fields.end());
    string out="{";
    for(auto& field:fields){if(out.size()>1)out+=", ";out+=field;}
    return out.size()<512?out+"}":string();
}
string caughtArgs(lua_State* L,int base,int argc){
    string args;
    int budget=40;
    std::set<const LuaTable*> seen;
    for(int j=0;j<std::min(argc,6);++j){
        if(j)args+=", ";
        int idx=base+j;
        int type=lua_type(L,idx);
        if(type==LUA_TSTRING)args+=displayString(L,idx,96);
        else if(type==LUA_TNUMBER)args+=numberText(lua_tonumber(L,idx));
        else if(type==LUA_TBOOLEAN)args+=lua_toboolean(L,idx)?"true":"false";
        else if(type==LUA_TNIL)args+="nil";
        else if(type==LUA_TTABLE){
            auto text=caughtLiteral(L,L->base+idx-1,0,budget,seen);
            args+=text.empty()?"<table>":text;
        }
        else args+="<"+string(lua_typename(L,type))+">";
    }
    if(argc>6)args+=", ...";
    return args;
}
// Resolve a definition within a single basic block. A nested argument call
// may consume the trail but cannot overwrite lower, uncaptured slots.
string caughtName(lua_State* L,const CallInfo* f,int pc,int target,int live){
    using std::to_string;
    auto p=f->p;
    auto id=[](const TString* t)->string{
        if(!t||t->len>64)return {};
        string_view n(getstr(t),t->len);
        return identifier(n)?string(n):string();
    };
    auto local=[&](int r,int pos)->string{
        for(int j=0;j<std::min(p->sizelocvars,512);++j){
            const auto& x=p->locvars[j];
            if(x.reg==r&&x.startpc<=pos&&pos<x.endpc)return id(x.varname);
        }
        return {};
    };
    string fallback=local(target,pc);
    if(p->sizecode>32768)return fallback;
    std::array<int,32> history{};
    int n=0,join=-1;
    for(int j=0;j<p->sizecode;){
        auto ins=p->code[j];
        int dest=Luau::getJumpTarget(ins,j);
        if(dest<=pc)join=std::max(join,dest);
        if(j<pc)history[n++%32]=j;
        j+=Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(ins)));
    }
    auto key=[&](unsigned k)->string{
        return k<unsigned(p->sizek)&&ttisstring(p->k+k)?id(tsvalue(p->k+k)):string();
    };
    int floor=live;
    std::array<bool,256> changed{};
    for(int i=n-1;i>=0&&i>=n-32;--i){
        int at=history[i%32];
        if(at<join)break;
        auto ins=p->code[at];
        int a=LUAU_INSN_A(ins),b=LUAU_INSN_B(ins),c=LUAU_INSN_C(ins);
        auto op=LuauOpcode(LUAU_INSN_OP(ins));
        if(op==LOP_CALL||op==LOP_CALLFB||op==LOP_GETVARARGS){
            if(a<=target)break;
            floor=std::min(floor,a);
            continue;
        }
        if(op!=LOP_MOVE&&op!=LOP_GETGLOBAL&&op!=LOP_GETIMPORT&&op!=LOP_GETUPVAL&&
           op!=LOP_GETTABLE&&op!=LOP_GETTABLEKS&&op!=LOP_GETTABLEN&&op!=LOP_LOADK&&
           op!=LOP_LOADN&&op!=LOP_LOADNIL&&op!=LOP_LOADB&&!(op>=LOP_ADD&&op<=LOP_POWK))break;
        changed[a]=true;
        if(a!=target)continue;
        if(op==LOP_MOVE){
            target=b;
            auto label=local(b,at);
            if(!label.empty())fallback=label;
            continue;
        }
        if(op==LOP_GETGLOBAL)return key(p->code[at+1]);
        if(op==LOP_GETUPVAL&&b<p->sizeupvalues)return id(p->upvalues[b]);
        if(op==LOP_GETIMPORT){
            unsigned aux=p->code[at+1];
            string name;
            for(unsigned j=0;j<aux>>30;++j){
                auto part=key((aux>>(20-10*j))&1023);
                if(part.empty())return fallback;
                if(j)name+=".";
                name+=part;
            }
            return name;
        }
        if(op==LOP_GETTABLE||op==LOP_GETTABLEKS||op==LOP_GETTABLEN){
            auto base=local(b,at);
            if(base.empty())base="r"+to_string(b);
            if(op==LOP_GETTABLEN)return base+"["+to_string(c+1)+"]";
            if(op==LOP_GETTABLEKS){
                auto field=key(p->code[at+1]);
                if(!field.empty())return base+"."+field;
            }else if(c<floor&&!changed[c]){
                auto v=f->base+c;
                for(auto u=L->openupval;u&&u->v>=v;u=u->u.open.threadnext)
                    if(u->v==v)return fallback;
                if(ttisnumber(v)&&std::abs(nvalue(v))<=9007199254740991.0)return base+"["+numberText(nvalue(v))+"]";
                if(ttisstring(v)){
                    auto field=id(tsvalue(v));
                    if(!field.empty())return base+"."+field;
                }
            }
        }
        break;
    }
    return fallback;
}
string caughtCall(lua_State* L,string& extra){
    using std::to_string;
    auto& s=session(L);
    auto f=L->ci;
    if(!s.json||!s.steps||L->base!=f->base)return {};
    auto failure=[&](string op,string expr,int count){
        extra=R"(,"failed_operation":)"+quote(op,true)+R"(,"failed_call":)"+quote(expr,true)+
              R"(,"argument_count":)"+to_string(count);
        return " | attempted "+expr;
    };
    auto instanceName=[&](int index)->string{
        auto o=object(L,index);
        return o&&s.tree.count(o->id)&&s.names.count(o->id)?s.names.at(o->id):string();
    };
    if(!isLua(f)){
        if(!iscfunction(f->func))return {};
        const auto host=clvalue(f->func)->c.f;
        int top=lua_gettop(L);
        if(top>=2&&(host==method||host==extractedMethod||host==readField)){
            auto base=instanceName(1);
            if(!base.empty()){
                if(host==method||host==extractedMethod){
                    auto key=host==method?lua_namecallatom(L,nullptr):lua_tostring(L,lua_upvalueindex(1));
                    if(key&&identifier(key))return failure("method",base+":"+key+"("+caughtArgs(L,2,top-2)+")",top-2);
                }else if(top==3&&lua_type(L,2)==LUA_TSTRING&&identifier(bytes(L,2)))
                    return failure("read",base+"."+string(bytes(L,2)),0);
            }
        }
        // A rejected C function leaves the copied function and environment
        // above the two original arguments before luaL_error pushes its message.
        if(host==s.sources.envFn&&top>=3&&lua_istable(L,2)){
            auto target=lua_isfunction(L,1)?"targetFunction":caughtArgs(L,1,1);
            auto known=s.builtinNames.find(lua_topointer(L,1));
            if(lua_isfunction(L,1)&&known!=s.builtinNames.end())target=known->second;
            return failure("environment","setfenv("+target+", environment)",2);
        }
        if(host==s.sources.errorFn){
            extra=R"(,"error_host":"error")";
            return {};
        }
        if(host!=s.sources.pcallFn||lua_gettop(L)<2||!lua_isnil(L,1))return {};
        int argc=lua_gettop(L)-2;
        string call="pcall(nil"+(argc?", "+caughtArgs(L,2,argc):string())+")";
        extra=R"(,"failed_operation":"call","failed_call":)"+quote(call,true)+
            R"(,"argument_count":)"+to_string(argc);
        return " | attempted "+call;
    }
    if(!f->p||!f->savedpc)return {};
    auto p=f->p;
    const auto& site=s.trail[(s.steps-1)%Session::trailSize];
    auto same=[&](const StepLocation& x){
        return x.thread==reinterpret_cast<uintptr_t>(L->userdata)&&x.depth==f-L->base_ci&&
            x.proto==p->bytecodeid&&x.pc>=0&&x.pc<p->sizecode;
    };
    auto op=LuauOpcode(LUAU_INSN_OP(site.word));
    if(same(site)&&op==LOP_SETTABLE&&site.pc+1==f->savedpc-p->code){
        int a=LUAU_INSN_A(site.word),b=LUAU_INSN_B(site.word),c=LUAU_INSN_C(site.word);
        if(std::max({a,b,c})<lua_gettop(L)-1&&lua_isnil(L,b+1)&&lua_isnil(L,c+1)&&lua_isnil(L,a+1))
            return failure("write","(nil)[nil] = nil",0);
    }
    if(same(site)&&op==LOP_GETTABLE&&site.pc+1==f->savedpc-p->code){
        int b=LUAU_INSN_B(site.word),c=LUAU_INSN_C(site.word);
        if(std::max(b,c)<lua_gettop(L)-1&&lua_isnil(L,b+1)&&lua_isnil(L,c+1))
            return failure("read","(nil)[nil]",0);
    }
    if(!same(site)||(op!=LOP_CALL&&op!=LOP_CALLFB)||
       site.pc+Luau::getOpLength(op)!=f->savedpc-p->code)return {};
    int a=LUAU_INSN_A(site.word),argc=site.callArgs;
    if(argc<0||a>=p->maxstacksize||a+1+argc>=lua_gettop(L))return {};
    if(site.firstType==3+LUA_TUSERDATA){
        auto base=instanceName(a+1);
        if(!base.empty())return failure("instance",base+"("+caughtArgs(L,a+2,argc)+")",argc);
    }
    if(site.firstType!=3+LUA_TNIL||!ttisnil(f->base+a))return {};
    auto key=[&](unsigned k)->string{
        if(k>=unsigned(p->sizek)||!ttisstring(p->k+k))return {};
        auto t=tsvalue(p->k+k);
        string_view name(getstr(t),t->len);
        return name.size()<=64&&identifier(name)?string(name):string();
    };
    string name;
    int slot=a,next=site.pc;
#ifdef LOGGER_ISOLATED
    if(s.compact)goto done;
#endif
    for(size_t d=2;d<=Session::trailSize&&d<=s.steps;++d){
        const auto& prev=s.trail[(s.steps-d)%Session::trailSize];
        auto k=LuauOpcode(LUAU_INSN_OP(prev.word));
        if(!same(prev)||prev.pc+Luau::getOpLength(k)!=next)break;
        next=prev.pc;
        int dest=LUAU_INSN_A(prev.word);
        if(k==LOP_GETVARARGS&&dest>slot)continue;
        switch(k){
        case LOP_LOADK:case LOP_LOADN:case LOP_LOADNIL:case LOP_LOADB:case LOP_GETUPVAL:
        case LOP_MOVE:case LOP_GETGLOBAL:case LOP_GETTABLEKS:case LOP_GETIMPORT:case LOP_GETTABLE:
            break;
        default:goto done;
        }
        if(dest!=slot)continue;
        if(k==LOP_MOVE){slot=LUAU_INSN_B(prev.word);continue;}
        if(k==LOP_GETGLOBAL||k==LOP_GETTABLEKS){
            name=key(p->code[next+1]);
            if(!name.empty()&&k==LOP_GETTABLEKS)name="r"+to_string(LUAU_INSN_B(prev.word))+"."+name;
        }else if(k==LOP_GETIMPORT){
            unsigned aux=p->code[next+1];
            for(unsigned j=0;j<(aux>>30);++j){
                auto part=key((aux>>(20-10*j))&1023);
                if(part.empty()){name.clear();break;}
                if(j)name+=".";
                name+=part;
            }
        }
        break;
    }
done:
    if(name.empty()||name.find('.')!=string::npos){
        auto resolved=caughtName(L,f,site.pc,a,lua_gettop(L)-1);
        if(!resolved.empty())name=resolved;
    }
    if(name.empty()&&site.pc>0){
        auto prev=p->code[site.pc-1];
        auto& loc=s.trail[(s.steps+Session::trailSize-2)%Session::trailSize];
        if(s.steps>1&&same(loc)&&loc.pc==site.pc-1&&LUAU_INSN_A(prev)==a&&
           LUAU_INSN_OP(prev)==LOP_GETVARARGS&&LUAU_INSN_B(prev)==2&&p->is_vararg)
            return failure("vararg","(...)("+caughtArgs(L,a+2,argc)+")",argc);
        if(s.steps>1&&same(loc)&&loc.pc==site.pc-1&&LUAU_INSN_A(prev)==a&&LUAU_INSN_OP(prev)==LOP_LOADNIL)
            return failure("literal","(nil)("+caughtArgs(L,a+2,argc)+")",argc);
    }
    if(name.empty())name="r"+to_string(a);
    string call=name+"("+caughtArgs(L,a+2,argc)+")";
    extra=R"(,"failed_operation":"call","failed_call":)"+quote(call,true)+
        R"(,"call_proto":)"+to_string(site.proto)+R"(,"call_pc":)"+to_string(site.pc)+
        R"(,"argument_count":)"+to_string(argc)+s.origins.report(s.steps);
    return " | attempted "+call+" [nil, proto "+to_string(site.proto)+" pc "+to_string(site.pc)+"]";
}
void protectedError(lua_State* L) {
    auto& s=session(L);
    // A protected unwind breaks instruction continuity, but remains on
    // the same thread. Keep the depth solely for matching caller frames.
    auto thread=reinterpret_cast<uintptr_t>(L->userdata);
    int priorDepth=s.recent.thread==thread?s.recent.depth:-1;
    s.recent={};
    if(priorDepth>=0){
        s.recent.thread=thread;
        s.recent.depth=priorDepth;
    }
    int depth=lua_stackdepth(L);
    s.protectedPeak=std::max(s.protectedPeak,depth);
    ++s.protectedCount;
    s.lastProtected=s.steps;
    // Do not invoke an error object's __tostring while the VM is unwinding.
    int type=lua_gettop(L)>0?lua_type(L,-1):LUA_TNONE;
    string label=type==LUA_TNONE?"unavailable":lua_typename(L,type);
    string detail;
    switch(type){
    case LUA_TSTRING: detail=displayString(L,-1);break;
    case LUA_TNUMBER: detail=numberText(lua_tonumber(L,-1));break;
    case LUA_TBOOLEAN: detail=lua_toboolean(L,-1)?"true":"false";break;
    case LUA_TNIL: detail="nil";break;
    default: detail="<"+label+">";break;
    }
    string extra;
    detail+=caughtCall(L,extra);
    for(auto ci=L->ci;ci>L->base_ci;--ci){
        if(!iscfunction(ci->func))continue;
        if(clvalue(ci->func)->c.f==s.sources.pcallFn){
            extra+=R"(,"protected_by":"pcall")";
            break;
        }
        if(clvalue(ci->func)->c.f==s.sources.xpcallFn||ci->flags&(LUA_CALLINFO_HANDLE|LUA_CALLINFO_PCALL))break;
    }
    emit(L,"protected_error","-- protected error: "+detail,-1,extra+",\"error_type\":"+quote(label)+
        ",\"vm_depth\":"+std::to_string(depth)+",\"error_step\":"+std::to_string(s.steps)+failedLengthInput(L));
}

void threadCreated(lua_State* parent, lua_State* thread) {
    if (parent) lua_setthreaddata(thread, reinterpret_cast<void*>(uintptr_t(++session(parent).threads)));
    else {
        auto& s=session(thread);
        auto id=reinterpret_cast<uintptr_t>(lua_getthreaddata(thread));
        s.sources.entryArgs.erase(id);
        s.sources.paused.erase(id);
        s.sources.callers.erase(id);
        auto it=s.traces.find(id);
        if(it!=s.traces.end()) {
            const auto& t=it->second;
            s.activeCount-=t.active.size();
            if(t.branch.site) { ++t.branch.site->unknown; --s.pendingCount; }
            if(t.caller.depth) --s.pendingCount;
            s.traces.erase(it);
        }
    }
}

// Aggregate at the VM boundary. Never guess the destination across a frame change.
void observe(lua_State* L, Session& s, ThreadTrace& trace, int depth, int line, int proto, int pc, uint32_t word) {
    auto& last=trace.branch;
    if (last.site) {
        auto& site = *last.site;
        if (last.proto != proto || last.depth != depth || site.target == site.fall)
            ++site.unknown;
        else if (pc == site.target) {
            ++site.jumps;
            site.jumpLine = line;
            if(site.backward && (site.jumps&1023)==0){
                if(site.sample<0 && s.loops.size()<64){
                    site.sample=int(s.loops.size());
                    s.loops.emplace_back();
                }
                if(site.sample>=0){
                    size_t entry=!trace.active.empty() && trace.active.back().depth==depth
                        ?trace.active.back().entry:0;
                    s.loops[site.sample].record(L,pc,depth,entry,s.steps);
                }
            }
        }
        else if (pc == site.fall) { ++site.passes; site.passLine = line; }
        else ++site.unknown;
        last.site=nullptr;
        --s.pendingCount;
    }
    if (line > 0) {
        auto& slot=s.lineCache[(unsigned(proto)*71u+unsigned(line))&255u];
        if(slot.proto!=proto || slot.key!=line) {
            // Keep stable pointers for existing counts. Exhaustion affects
            // attribution only, not the guest or the instruction recorder.
            if(s.summaryFull()){
                auto it=s.lines.find({proto,line});
                slot={proto,line,it==s.lines.end()?nullptr:&it->second};
            }else slot={proto,line,&s.lines[{proto,line}]};
        }
        if(slot.value)++*slot.value;
        else ++s.summarySkipped;
    }
    auto op = LuauOpcode(LUAU_INSN_OP(word));
    if (Luau::isJumpD(op) || op == LOP_JUMPX) {
        auto& slot=s.edgeCache[(unsigned(proto)*71u+unsigned(pc))&255u];
        if(slot.proto!=proto || slot.key!=pc || !slot.value) {
            if(s.summaryFull()&&s.branches.find({proto,pc})==s.branches.end()){
                ++s.summarySkipped;
                return;
            }
            int target = int(Luau::getJumpTarget(word, uint32_t(pc)));
            int fall = Luau::isFallthrough(op) ? pc + Luau::getOpLength(op) : -1;
            auto it = s.branches.try_emplace(std::make_pair(proto,pc), EdgeCounts{line,target,fall}).first;
            it->second.backward=target<pc;
            slot={proto,pc,&it->second};
        }
        last={proto,depth,slot.value};
        ++s.pendingCount;
    }
    if (s.pendingCount>16000) stop(s,"summary budget",L);
}

void report(lua_State* L) {
    auto& s = session(L);
    using std::to_string;
    if(s.mainTrace.branch.site) ++s.mainTrace.branch.site->unknown;
    for (const auto& entry : s.traces)
        if(entry.second.branch.site) ++entry.second.branch.site->unknown;
    // Reserve the terminal event and IR even when activity filled the log.
    size_t remaining=s.branches.size()+s.callCounts.size()+s.lines.size();
    auto room=[&](){
        if(s.events>=19998||s.bytes+512>=4*MiB){
            s.summarySkipped+=remaining;
            return false;
        }
        --remaining;
        return true;
    };
    for (auto& [key, e] : s.branches) {
        if(!room())return;
        string head = "proto " + to_string(key.first) + " pc " + to_string(key.second);
        emit(L, "branch_summary", "-- " + head + " -> " + to_string(e.target) +
             "  jumps " + to_string(e.jumps) + "  fallthrough " + to_string(e.passes) +
             "  unknown " + to_string(e.unknown), e.line,
             ",\"proto\":" + to_string(key.first) + ",\"pc\":" + to_string(key.second) +
             ",\"target\":" + to_string(e.target) + ",\"jumps\":" + to_string(e.jumps) +
             ",\"passes\":" + to_string(e.passes) + ",\"unknown\":" + to_string(e.unknown) +
             (e.sample>=0?s.loops[e.sample].meta():"")+
             (e.jumpLine > 0 ? ",\"jump_line\":" + to_string(e.jumpLine) : "") +
             (e.passLine > 0 ? ",\"pass_line\":" + to_string(e.passLine) : "") +
             (e.fall < 0 ? "" : ",\"fallthrough\":" + to_string(e.fall)));
    }
    for (const auto& [site,count] : s.callCounts) {
        if(!room())return;
        auto [caller,pc,line,callee,definition]=site;
        emit(L,"call_summary","-- proto "+to_string(caller)+" pc "+to_string(pc)+
             " -> proto "+to_string(callee)+" defined L"+to_string(definition)+" x"+to_string(count),line,
             ",\"caller\":"+to_string(caller)+",\"pc\":"+to_string(pc)+",\"callee\":"+to_string(callee)+
             ",\"definition\":"+to_string(definition)+",\"count\":"+to_string(count));
    }
    for (auto& [key, count] : s.lines){
        if(!room())return;
        emit(L, "line_summary", "-- proto " + to_string(key.first) + "  line " +
             to_string(key.second) + "  steps " + to_string(count), key.second,
             ",\"proto\":" + to_string(key.first) + ",\"steps\":" + to_string(count));
    }
}

void unscheduleManualResume(lua_State* L);

void rememberStep(RecentStep& last,uintptr_t thread,int proto,int depth,int pc,int line,uint32_t word) {
    auto op=LuauOpcode(LUAU_INSN_OP(word));
    if(last.thread!=thread || last.proto!=proto || last.depth!=depth || op==LOP_RETURN) {
        last={};
    } else if(last.fall>=0) {
        if(last.target!=last.fall && (pc==last.target || pc==last.fall)){
            last.branch=last.pc;
            last.branchLine=last.line;
            last.jumped=pc==last.target;
            last.destination=pc;
        } else last.branch=-1;
    }
    last.opcode=int(op);
    last.thread=thread;
    last.proto=proto;
    last.depth=depth;
    last.pc=pc;
    last.line=line;
    last.fall=-1;
    if(Luau::isJumpD(op) && Luau::isFallthrough(op)) {
        last.target=int(Luau::getJumpTarget(word,uint32_t(pc)));
        last.fall=pc+Luau::getOpLength(op);
    }
}

// Keep JSON formatting and string lifetimes off the summary-mode hot path.
void emitStep(lua_State* L, const Proto* p, const Instruction* pc, int depth, int line, CallSite caller) {
    auto opcode=LUAU_INSN_OP(*pc);
    string entered;
    if(caller.depth) entered=",\"caller\":"+std::to_string(caller.proto)+",\"call_pc\":"+std::to_string(caller.pc)+
                         ",\"call_line\":"+std::to_string(caller.line)+",\"definition\":"+std::to_string(p->linedefined);
    const string id = std::to_string(p->bytecodeid), offset = std::to_string(pc - p->code);
    const string op = std::to_string(opcode);
    const auto instruction = LuauOpcode(opcode);
    string edge;
    if (Luau::isJumpD(instruction) || instruction == LOP_JUMPX) {
        edge = ",\"target\":" + std::to_string(Luau::getJumpTarget(*pc, uint32_t(pc - p->code)));
        if (Luau::isFallthrough(instruction))
            edge += ",\"fallthrough\":" + std::to_string(pc - p->code + Luau::getOpLength(instruction));
    }
    emit(L, "step", "-- proto " + id + " pc " + offset + " opcode " + op, line,
         ",\"proto\":" + id + ",\"pc\":" + offset + ",\"opcode\":" + op
         + ",\"depth\":" + std::to_string(depth) + edge + entered);
}

// Observe completed string-key reads only. Never call a guest getter.
void observeMissing(Session& s,ThreadTrace& trace,const Proto* p,const Instruction* pc,int depth,lua_State* L){
    if(trace.pendingRead>=0){
        int pos=trace.pendingRead;
        trace.pendingRead=-1;
        if(pos<p->sizecode && trace.readProto==p->bytecodeid && trace.readDepth==depth && pc-p->code==pos+(LUAU_INSN_OP(p->code[pos])==LOP_GETTABLE?1:2)){
            int reg=LUAU_INSN_A(p->code[pos]);
            if(reg<p->maxstacksize && ttisnil(L->ci->base+reg)){
                if(LUAU_INSN_OP(p->code[pos])==LOP_GETTABLE){
                    if(trace.pendingKey[0] && identifier(trace.pendingKey))
                        s.missing.insert(string("[")+trace.pendingKey+"]");
                }else if(pos+1<p->sizecode){
                    unsigned k=p->code[pos+1];
                    if(k<unsigned(p->sizek) && ttisstring(p->k+k)){
                        auto key=tsvalue(p->k+k);
                        if(key->len<=60 && identifier(string_view(getstr(key),key->len))){
                            bool global=LUAU_INSN_OP(p->code[pos])==LOP_GETGLOBAL;
                            string name=(global?"":".")+string(getstr(key),key->len);
                            if(s.missing.size()<48)s.missing.insert(name);
                        }
                    }
                }
            }
        }
    }
    auto op=LUAU_INSN_OP(*pc);
    if(op==LOP_GETTABLE && s.missing.size()<48){
        int index=LUAU_INSN_C(*pc);
        if(index<p->maxstacksize && ttisstring(L->ci->base+index)){
            auto k=tsvalue(L->ci->base+index);
            if(k->len>0 && k->len<=60 && !memchr(getstr(k),0,k->len)){
                memcpy(trace.pendingKey,getstr(k),k->len);
                trace.pendingKey[k->len]=0;
                trace.pendingRead=int(pc-p->code);
                trace.readDepth=depth;trace.readProto=p->bytecodeid;
            }
        }
    }
    if((op==LOP_GETGLOBAL || op==LOP_GETTABLEKS) && pc-p->code+1<p->sizecode && s.missing.size()<48){
        trace.pendingRead=int(pc-p->code);
        trace.readDepth=depth;trace.readProto=p->bytecodeid;
    }
}
string missingMeta(const Session& s){
    string keys;
    for(auto& name:s.missing)keys+=(keys.empty()?"":",")+quote(name,true);
    return keys.empty()?"":",\"nil_reads\":["+keys+"]";
}
#include "regions.inc"
#include "conditions.inc"

void step(lua_State* L, lua_Debug* ar) {
    // This hook runs once per witnessed instruction. Read the same fields as
    // lua_callbacks, lua_getthreaddata and lua_stackdepth in our pinned VM.
    auto& s = *static_cast<Session*>(L->global->cb.userdata);
    if (!s.scheduled.empty() && s.scheduled.count(L)) unscheduleManualResume(L);
#ifdef LOGGER_ISOLATED
    // Leave room to serialize the terminal evidence before the hard CPU limit.
    if((s.steps&65535)==0 && double(std::clock())/CLOCKS_PER_SEC>=s.cpuSeconds)
        stop(s,"CPU budget",L);
#endif
    if (s.steps>=s.limit) {
        s.flushingLimit=true;
        if (s.summary) report(L);
        stop(s,"instruction budget",L);
    }
#ifdef LOGGER_ISOLATED
    if(s.compact){
        ++s.steps;
        if(s.json&&s.origins.active(s.steps)){
            // Compact dispatch normally omits the trail. Keep evidence only
            // while the bounded origin window already visits each opcode.
            const auto* f=L->ci;
            const auto pc=f->savedpc-1;
            auto& slot=s.trail[(s.steps-1)%Session::trailSize];
            slot={reinterpret_cast<uintptr_t>(L->userdata),f->p->bytecodeid,int(pc-f->p->code),
                  ar->currentline,int(f-L->base_ci),*pc};
            slot.operands(f,s,int(L->top-f->base));
            s.origins.visit(L,s.steps);
        }
        if(s.details.active(s.steps))s.details.visit(L,ar->currentline,s.steps,s.events);
        if(s.dynamic){
            auto frame=L->ci;
            const auto pc=frame->savedpc-1;
            s.dynamic->visit(L,*pc,int(pc-frame->p->code),s.steps);
        }
        s.boundary=(s.json&&s.origins.active(s.steps+1))||s.details.active(s.steps+1)?s.steps:std::min(s.limit,(s.steps+65535)&~size_t(65535));
        if(s.origins.focus>s.steps)s.boundary=std::min(s.boundary,s.origins.focus-1);
        if(s.details.focus>s.steps)s.boundary=std::min(s.boundary,s.details.focus-1);
        if(s.details.enabled && !s.details.focus && !s.details.clipped)
            s.boundary=std::min(s.boundary,s.details.nextWindow-1);
        return;
    }
#endif
    const auto* frame = L->ci;
    const auto* p = frame->p;
    auto pc = frame->savedpc - 1;
    // A direct CALL immediately followed by a new frame on the same
    // thread witnesses an edge. A host frame or a resume never counts.
    auto thread=reinterpret_cast<uintptr_t>(L->userdata);
    if(s.json){
        auto& slot=s.trail[s.steps%Session::trailSize];
        slot={thread,p->bytecodeid,int(pc-p->code),ar->currentline,int(frame-L->base_ci),*pc};
        slot.operands(frame,s,int(L->top-frame->base));
    }
    ++s.steps;
    if(s.json&&s.origins.active(s.steps))s.origins.visit(L,s.steps);
    if(s.details.active(s.steps))s.details.visit(L,ar->currentline,s.steps,s.events);
    if(s.dynamic)s.dynamic->visit(L,*pc,int(pc-p->code),s.steps);
    if(s.vm.due(s.steps))s.vm.visit(s,frame,thread,int(frame-L->base_ci),int(pc-p->code),s.events,s.steps,int(L->top-frame->base));
    if(s.ir.enabled) s.ir.visit(p,int(pc-p->code),s.events);
    if(s.json)s.terminal.observe(frame,thread,int(frame-L->base_ci),int(pc-p->code),*pc,s.steps);
#ifdef LOGGER_ISOLATED
    s.coverage.observe(p->bytecodeid,unsigned(pc-p->code),LUAU_INSN_OP(*pc),s.steps,frame,*pc);
    if(s.summary || s.effectsOnly)s.countBuiltin(L,*pc);
    // Limit the cost of following inputs in long compute-only regions.
    // Outside the window retain no table or register state from an earlier slice.
    if(s.effectsOnly){
        auto& f=s.sources;
        int depth=int(frame-L->base_ci),index=int(pc-p->code);
        if(s.steps>f.activeUntil){
            if(f.activeUntil){
                f.thrown.reset();f.entryArgs.clear();f.paused.clear();f.callers.clear();f.crossing={};
                f.lastExpiry=s.steps;
                f.expiredTables+=f.cells.size();
                f.expiredRegisters+=s.readCount;
                f.ranges.clear();f.bufferOrigin.reset();f.writeRange.reset();f.copyRange.reset();f.freshBuffer=-1;
                f.selector.reset();
                f.indexDest=-1;
                f.indexKey.reset();f.indexValue.reset();
                f.activeUntil=0;
                f.arrayInit.reset();f.raw.reset();f.closed.clear();f.closures.clear();f.clearCells();f.frames.clear();f.load.reset();f.native.reset();f.search.reset();f.nativeNumbers=0;f.layouts.clear();f.unpackFields.clear();
                f.packed.clear();f.unpacked.clear();f.packDest=f.unpackPC=-1;
                f.fresh=-1;f.entering=f.leaving=false;
                s.readCount=0;s.nextReadPC=-1;s.recent={};
                s.mainTrace.decision.active=false;
                for(auto& t:s.traces)t.second.decision.active=false;
            }
            auto op=LuauOpcode(LUAU_INSN_OP(*pc));
            s.readDest=-1;
            bool invoke=op==LOP_CALL || op==LOP_CALLFB;
            int results=LUAU_INSN_C(*pc);
            if(op==LOP_FASTPCALL)
                rememberStep(s.recent,thread,p->bytecodeid,depth,index,ar->currentline,*pc);
            if((invoke && results!=1) || op==LOP_GETTABLEKS ||
               op==LOP_GETUDATAKS || op==LOP_GETTABLE || op==LOP_GETTABLEN){
                rememberStep(s.recent,thread,p->bytecodeid,depth,index,ar->currentline,*pc);
                s.readCall=invoke;s.readDest=LUAU_INSN_A(*pc);
                s.readResults=invoke?results-1:1;
                s.nextReadPC=index+Luau::getOpLength(op);
            }
            return;
        }
        resumeInputs(s,frame,int(L->top-frame->base),thread,depth,index);
        rememberStep(s.recent,thread,p->bytecodeid,depth,index,ar->currentline,*pc);
        auto& t=thread==1?s.mainTrace:s.traces[thread];
        if(s.readCount || t.decision.active)
            observeDecision(L,s,t,p,index,depth,ar->currentline,true);
        advanceSources(L,s,int(L->top-frame->base),frame,index,*pc);
        return;
    }
#endif
    if(!s.flow && !s.summary && !s.json) return;
    const int depth=int(frame-L->base_ci);
    if(s.json && (s.summary || s.flow)){
        resumeInputs(s,frame,int(L->top-frame->base),thread,depth,int(pc-p->code));
    }
    if(s.json) rememberStep(s.recent,thread,p->bytecodeid,depth,int(pc-p->code),ar->currentline,*pc);
    auto& trace=thread==1?s.mainTrace:s.traces[thread];
    if(s.json && (s.summary || s.flow)){
        observeMissing(s,trace,p,pc,depth,L);
        observeDecision(L,s,trace,p,int(pc-p->code),depth,ar->currentline);
        advanceSources(L,s,int(L->top-frame->base),frame,int(pc-p->code),*pc);
    }
    auto& calls=trace.active;
    while(!calls.empty() && (calls.back().depth>depth ||
          (calls.back().depth==depth && calls.back().proto!=p->bytecodeid))) {
        calls.pop_back();
        --s.activeCount;
    }
    CallSite entered{};
    if(trace.caller.depth) {
        auto caller=trace.caller;
        // Luau deliberately skips PREPVARARGS when dispatching debugstep.
        const auto* first=p->code+(LUAU_INSN_OP(p->code[0])==LOP_PREPVARARGS ? 1 : 0);
        const auto* parent=frame-1;
        if (depth==caller.depth+1 && pc==first && isLua(parent) && parent->p &&
            parent->p->bytecodeid==caller.proto && caller.pc<parent->p->sizecode &&
            parent->savedpc==parent->p->code+caller.pc+
                Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(parent->p->code[caller.pc])))) {
            if(s.json && s.activeCount<32768) {
                calls.push_back({depth,p->bytecodeid,s.steps});
                ++s.activeCount;
            }
            if(s.summary){
                auto key=std::make_tuple(caller.proto,caller.pc,caller.line,p->bytecodeid,p->linedefined);
                if(s.summaryFull()&&s.callCounts.find(key)==s.callCounts.end())++s.summarySkipped;
                else ++s.callCounts[key];
            }
            else if(s.flow) entered=caller;
        }
        trace.caller.depth=0;
        --s.pendingCount;
    }
    auto opcode = LUAU_INSN_OP(*pc);
    if(opcode==LOP_CALL || opcode==LOP_CALLFB) {
        trace.caller={p->bytecodeid,int(pc-p->code),ar->currentline,depth};
        ++s.pendingCount;
    }
    if (s.summary) return observe(L,s,trace,depth,ar->currentline,p->bytecodeid,int(pc-p->code),*pc);
    if(!s.flow) return;
    emitStep(L,p,pc,depth,ar->currentline,entered);
}


#if defined(LOGGER_ISOLATED) || defined(_WIN32)
#include "unicode.inc"
#endif
// Guest globals only. No controller environment exists in this worker.
int guestGlobals(lua_State* L){
    lua_pushvalue(L,LUA_GLOBALSINDEX);
    lua_setsafeenv(L,-1,false);
    emit(L,"call","getgenv() -- guest environment");
    return 1;
}
int guestIdentity(lua_State* L){
    emit(L,"call","identifyexecutor() -- simulated luaRE profile");
    lua_pushliteral(L,"luaRE");
    lua_pushliteral(L,"simulated");
    return 2;
}
int guestFile(lua_State* L){
    auto& s=session(L);
    bool write=lua_toboolean(L,lua_upvalueindex(1));
    luaL_checktype(L,1,LUA_TSTRING);
    auto key=bytes(L,1);
    if(key.empty() || key.size()>256 || key.find(char(0))!=string_view::npos)
        engineError(L,"Invalid virtual filename");
    auto it=s.guestFiles.find(string(key));
    if(write){
        luaL_checktype(L,2,LUA_TSTRING);
        auto value=stringData(L,2);
        size_t prior=it==s.guestFiles.end()?0:it->second.size();
        if(value.size()>MiB || s.guestFileBytes-prior+value.size()>4*MiB ||
           (it==s.guestFiles.end() && s.guestFiles.size()>=128))
            engineError(L,"Virtual file budget exceeded");
        s.guestFiles[string(key)]=string(value);
        s.guestFileBytes=s.guestFileBytes-prior+value.size();
        emit(L,"call","writefile("+quote(key)+", ...) -- memory only",-1,
             R"(,"virtual_file":true,"input_bytes":)"+std::to_string(value.size()));
        return 0;
    }
    if(it==s.guestFiles.end())engineError(L,"Virtual file not found");
    lua_pushlstring(L,it->second.data(),it->second.size());
    emit(L,"call","readfile("+quote(key)+") -- memory only",-1,R"(,"virtual_file":true)");
    return 1;
}
int guestRequest(lua_State* L){
    luaL_checktype(L,1,LUA_TTABLE);
    lua_rawgetfield(L,1,"Url");
    luaL_checktype(L,-1,LUA_TSTRING);
    return httpResponse(L,"request",-1,"request("+displayString(L,-1,512)+")",{});
}
#ifdef LOGGER_ISOLATED
int virtualElapsed(lua_State* L){
    auto& s=session(L);
    ++s.frameReads;s.lastFrameRead=s.steps;
    lua_pushnumber(L,s.now);
    return 1;
}
int virtualUptime(lua_State* L){
    lua_pushnumber(L,session(L).wallElapsed());
    return 1;
}
int virtualTimestamp(lua_State* L){lua_pushnumber(L,session(L).epochMs/1000.0+session(L).wallElapsed());return 1;}
int virtualClock(lua_State* L){
    auto& s=session(L);
    ++s.clockReads;s.lastClockRead=s.steps;
    lua_pushnumber(L,s.replayTickUs?s.replayElapsed():lua_clock()+s.now);
    return 1;
}
int virtualTime(lua_State* L){
    if(!lua_isnoneornil(L,1))return lua_tocfunction(L,lua_upvalueindex(1))(L);
    lua_pushnumber(L,double(session(L).timestampMs()/1000));
    return 1;
}
int virtualDate(lua_State* L){
    if(lua_isnoneornil(L,2)){
        lua_settop(L,1);
        lua_pushnumber(L,double(session(L).timestampMs()/1000));
    }
    return lua_tocfunction(L,lua_upvalueindex(1))(L);
}
void prepareTime(lua_State* L){
    // Preserve Luau's own date formatting and explicit timestamp conversions.
    lua_getglobal(L,"os");
    lua_getfield(L,-1,"time");
    lua_pushcclosure(L,virtualTime,"time",1);lua_setfield(L,-2,"time");
    lua_getfield(L,-1,"date");
    lua_pushcclosure(L,virtualDate,"date",1);lua_setfield(L,-2,"date");
    lua_pushcfunction(L,virtualClock,"clock");lua_setfield(L,-2,"clock");
    lua_pop(L,1);
}
#endif
// Stable source label for the in-memory entry chunk. Changing Instance.Name
// or Parent later must not rewrite the source of existing closures.
void placeScript(lua_State* L,Session& s){
    lua_getglobal(L,"game");
    auto path=string_view(s.scriptPath);
    bool first=true;
    while(path.find('.')!=string_view::npos){
        auto end=path.find('.');
        string part(path.substr(0,end));
        path.remove_prefix(end+1);
        int parent=lua_gettop(L);
        if(first && s.services.count(part))lua_getref(L,s.services.at(part));
        else if(first && (part=="ServerScriptService" || part=="ReplicatedStorage" || part=="StarterGui")){
            makeObject(L,"game."+part);
            initializeService(L,part,parent);
        }else{
            makeObject(L,"script.Parent");
            instance(L,object(L,-1),"Folder",parent);
            auto folder=object(L,-1);
            s.tree.at(folder->id).name=part;
            lua_pushstring(L,part.c_str());property(L,folder,"Name",-1);lua_pop(L,1);
        }
        lua_remove(L,parent);
        first=false;
    }
    lua_getglobal(L,"script");
    auto entry=object(L,-1);
    s.tree.at(entry->id).name=string(path);
    lua_pushlstring(L,path.data(),path.size());property(L,entry,"Name",-1);lua_pop(L,1);
    if(!first){
        attach(L,entry->id,object(L,-2)->id);
        property(L,entry,"Parent",-2);
    }
    lua_pop(L,2);
}
void prepare(lua_State* L, Session& s) {
    FFlag::DebugLuauBufferVectorLibrary.value=true;
    FFlag::LuauCoroutineFinally.value=true;
    luaL_openlibs(L);
    // Protect the shared string metatable while keeping method lookup intact.
    lua_pushliteral(L,"");
    if(lua_getmetatable(L,-1)){
        lua_pushliteral(L,"The metatable is locked");
        lua_setfield(L,-2,"__metatable");
        lua_pop(L,1);
    }
    lua_pop(L,1);
    // Use independent streams, initialized once before any guest code.
    // Explicit math.randomseed and Random.new(seed) retain their own behavior.
    s.automaticSeeds.seed(s.replaySeed);
    // Reproducible identifiers for simulation, independent of Random.new().
    s.guidRandom.seed(s.replaySeed ^ 0x47554944ULL);
    s.siteState=s.replaySeed ^ 0x7369746573ULL;
    lua_getglobal(L,"math");
    lua_getfield(L,-1,"randomseed");
    lua_pushinteger(L,int((s.replaySeed^(s.replaySeed>>31))&0x7fffffffULL));
    lua_call(L,1,0);
    lua_pop(L,1);
#ifdef LOGGER_ISOLATED
    // Luau's own debug module contains only info and traceback. The VM
    // holds no controller closures and no host file or package library.
    for (auto name : {"io","load","dofile","loadfile","require"})
#else
    for (auto name : {"os","io","debug","load","dofile","loadfile","require","getfenv","setfenv"})
#endif
        { lua_pushnil(L); lua_setglobal(L, name); }
    for (auto name : {"print","warn"}) {
        lua_pushstring(L, name);
        lua_pushcclosure(L, output, name, 1);
        s.builtinNames.emplace(lua_topointer(L,-1),name);
        lua_ref(L,-1);
        lua_setglobal(L, name);
    }
#ifdef LOGGER_ISOLATED
    if(s.studioRestrictedGlobals){
        for(auto name:{"getfenv","setfenv"}){
            lua_pushstring(L,name);
            lua_pushcclosure(L,restrictedEnvironment,name,1);
            lua_setglobal(L,name);
        }
        lua_pushcfunction(L,restrictedLoadstring,"loadstring");
    }
    else if(s.localSource)lua_pushcfunction(L, compileLocalSource, "loadstring");
    else
#endif
    lua_pushcfunction(L, blocked, "loadstring");
    lua_setglobal(L, "loadstring");
    auto prepareObject=[&](const char* metatable,bool isInstance){
        luaL_newmetatable(L, metatable);
        if(isInstance){
            lua_pushliteral(L,"Instance");lua_setfield(L,-2,"__type");
            lua_pushcfunction(L,instanceText,"__tostring");
            lua_setfield(L,-2,"__tostring");
        }
        for (auto [name, fn] : std::initializer_list<std::pair<const char*, lua_CFunction>>{
                {"__index", readField}, {"__newindex", writeField}, {"__namecall", method}, {"__call", call}}) {
            // Known Instances are userdata, not callable placeholder handles.
            if(isInstance && !std::strcmp(name,"__call"))continue;
            if(isInstance)bindValueSlot(L,name,fn);
            else{
                lua_pushcfunction(L,fn,name);
                lua_setfield(L,-2,name);
            }
        }
        if(isInstance)lua_pushliteral(L,"The metatable is locked");
        else lua_pushboolean(L,false);
        lua_setfield(L, -2, "__metatable");
        lua_setreadonly(L, -1, true);
        lua_pop(L, 1);
    };
    localCollections::setup(L);
    prepareSignalTypes(L);
    prepareObject("KarityObject",false);
    prepareObject("KarityInstance",true);
    luaL_newmetatable(L,"KarityRandom");
    lua_pushliteral(L,"Random");lua_setfield(L,-2,"__type");
    bindValueSlot(L,"__index",readField);
    bindValueSlot(L,"__newindex",writeField);
    bindValueSlot(L,"__namecall",randomMethod);
    lua_pushliteral(L,"The metatable is locked");
    lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);
    lua_pop(L,1);
    prepareEnums(L);
    prepareGeometry(L);
    for (auto& name : s.roots) {
        makeObject(L, name);
        if (name=="game") instance(L,object(L,-1),"DataModel");
        if (name=="script") {
            auto entry=object(L,-1);
            instance(L,entry,"Script");
            s.entryScript=entry->id;
            localInstance(L,entry);
        }
        if (name=="workspace") {
            lua_getglobal(L,"game");
            instance(L,object(L,-2),"Workspace",lua_gettop(L),-2);
            lua_pop(L,1);
            lua_pushboolean(L,false);property(L,object(L,-2),"StreamingEnabled",-1);lua_pop(L,1);
            lua_pushnumber(L,.0012f);property(L,object(L,-2),"AirDensity",-1);lua_pop(L,1);
            s.services["Workspace"]=lua_ref(L,-1);
        }
        lua_setglobal(L, name.c_str());
    }
    lua_newtable(L);
    lua_pushcfunction(L,fromExisting,"fromExisting");
    lua_setfield(L,-2,"fromExisting");
    lua_pushcfunction(L,newInstance,"new");
    lua_setfield(L,-2,"new");
    lua_setreadonly(L,-1,true);
    lua_setglobal(L,"Instance");
    prepareVectors(L);
    prepareBufferVectors(L);
    prepareEngine(L);
    camera::prepare(L);
    if(s.services.count("Workspace")){
        // Fixed headless viewport, independent of the host monitor.
        lua_getref(L,s.services.at("Workspace"));
        int world=lua_gettop(L);
        pushVec(L,asVec({}));property(L,object(L,world),"GlobalWind",-1);lua_pop(L,1);
        makeObject(L,"workspace.CurrentCamera");
        instance(L,object(L,-1),"Camera",world);
        property(L,object(L,world),"CurrentCamera",-1);
        camera::init(L,object(L,-1),true);
        lua_pop(L,2);
    }
    prepareUI(L);
    if(s.services.count("Workspace")){
        lua_getref(L,s.services.at("Workspace"));
        int world=lua_gettop(L);
        makeObject(L,"workspace.Terrain");
        instance(L,object(L,-1),"Terrain",world);
        property(L,object(L,world),"Terrain",-1);
        environmentValues::initTerrain(L,object(L,-1));
        lua_pop(L,2);
    }
    lua_getglobal(L,"game");
    if(auto model=object(L,-1)){
        // Defaults of an unpublished blank Studio project.
        auto& name=s.tree.at(model->id).name;
        if(s.clientStartup){
            int parent=lua_gettop(L);
            makeObject(L,"game:GetService(\"NetworkClient\")");
            initializeService(L,"NetworkClient",parent);
            lua_pop(L,1);
        }
        name=s.clientStartup?"Game":"Place1";
        lua_pushstring(L,name.c_str());
        property(L,model,"Name",-1);
        lua_pop(L,1);
        auto put=[&](const char* key){property(L,model,key,-1);lua_pop(L,1);};
        lua_pushnumber(L,double(s.profile.placeId));put("PlaceId");
        lua_pushnumber(L,double(s.profile.gameId));put("GameId");
        lua_pushinteger(L,0);put("PlaceVersion");
        lua_pushstring(L,s.profile.jobId.c_str());put("JobId");
        lua_pushliteral(L,"");put("PrivateServerId");
        pushDefaultEnum(L,"CreatorType","User");
        property(L,model,"CreatorType",-1);
        lua_pop(L,1);
    }
    lua_pop(L,1);
    placeScript(L,s);
    prepareQueryValues(L);
    localEndpoints::prepare(L);
    offlineSettings::prepare(L);
    capabilitySets::prepare(L);
    sharedTables::prepare(L);
    prepareCatalogParams(L);
    prepareDescriptors(L);
    userValue::prepare(L);
    localValues::prepare(L);
    prepareSequences(L);
    prepareCurve(L);
    preparePhysicalProperties(L);
    lua_newtable(L);
    lua_pushcfunction(L,randomNew,"new");lua_setfield(L,-2,"new");
    lua_setreadonly(L,-1,true);lua_setglobal(L,"Random");
    prepareTasks(L);
    // Studio permits observation in KiB, never control of the collector.
    lua_pushcfunction(L,[](lua_State* state)->int{
        const char* option=luaL_checkstring(state,1);
        if(std::strcmp(option,"count"))
            engineError(state,"collectgarbage must be called with 'count'; use gcinfo() instead");
        lua_pushinteger(state,lua_gc(state,LUA_GCCOUNT,0));
        return 1;
    },"collectgarbage");
    lua_setglobal(L,"collectgarbage");
    for(auto [key,alias]:{std::pair{"game","Game"},{"workspace","Workspace"},{"pcall","ypcall"}}){
        lua_getglobal(L,key);
        lua_setglobal(L,alias);
    }
#ifndef LOGGER_ISOLATED
    for(auto lib:{"string","math","bit32","buffer"}){
        lua_getglobal(L,lib);
        lua_pushnil(L);
        while(lua_next(L,-2)){
            if(lua_type(L,-2)==LUA_TSTRING && identifier(bytes(L,-2))){
                if(auto fn=lua_tocfunction(L,-1))s.sources.stock.emplace(fn,string(lib)+"."+string(bytes(L,-2)));
            }
            lua_pop(L,1);
        }
        lua_pop(L,1);
    }
#endif
    lua_getglobal(L,"select");s.sources.selectFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getglobal(L,"table");
    lua_getglobal(L,"coroutine");
    lua_getfield(L,-1,"resume");s.sources.resumeFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"yield");s.sources.yieldFn=lua_tocfunction(L,-1);lua_pop(L,2);
    lua_getfield(L,-1,"create");s.sources.createFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"insert");s.sources.insertFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"remove");s.sources.removeFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"pack");s.sources.packFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"move");s.sources.moveFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"find");s.sources.findFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"concat");s.sources.concatFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"freeze");s.sources.freezeFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"isfrozen");s.sources.isFrozenFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"clear");s.sources.clearFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"clone");s.sources.cloneFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getglobal(L,"rawset");s.sources.rawWrite=lua_tocfunction(L,-1);lua_pop(L,1);
    s.origins.rawWrite=s.sources.rawWrite;s.origins.clearFn=s.sources.clearFn;
    s.origins.moveFn=s.sources.moveFn;s.origins.insertFn=s.sources.insertFn;s.origins.removeFn=s.sources.removeFn;
#ifndef LOGGER_ISOLATED
    s.origins.until=s.limit;
#endif
    lua_getglobal(L,"rawget");s.sources.rawRead=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getglobal(L,"setfenv");s.sources.envFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getglobal(L,"error");s.sources.errorFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getglobal(L,"pcall");s.sources.pcallFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getglobal(L,"xpcall");s.sources.xpcallFn=lua_tocfunction(L,-1);lua_pop(L,1);
    lua_getfield(L,-1,"unpack");s.sources.unpackFn=lua_tocfunction(L,-1);lua_pop(L,2);
#if defined(LOGGER_ISOLATED) || defined(_WIN32)
    prepareExtensions(L);
#endif
#ifdef LOGGER_ISOLATED
    prepareTime(L);
    // Collect only stock functions before guest execution. Group aliases
    // by native implementation and choose a stable representative name.
    auto registerBuiltin=[&](string name){
        if(auto f=lua_tocfunction(L,-1)){
            auto& entry=s.nativeCounts[f];
            if(name.rfind("buffer.read",0)==0 || name.rfind("buffer.write",0)==0){
                auto suffix=name.substr(name[7]=='r'?11:12);
                if(suffix=="u8" || suffix=="i8")entry.width=1;
                if(suffix=="u16" || suffix=="i16")entry.width=2;
                if(suffix=="u32" || suffix=="i32" || suffix=="f32")entry.width=4;
                if(suffix=="f64")entry.width=8;
                entry.integerWrite=name[7]=='w' && entry.width && suffix[0]!='f';
                if(entry.width && (s.summary || s.effectsOnly))entry.offsets.resize(MiB/64);
            }
            if(entry.name.empty() || name<entry.name)entry.name=std::move(name);
        }
    };
    for(auto name:{"type","typeof","tostring","tonumber","select","unpack","pairs","ipairs","next","pcall","xpcall","rawget","rawset","rawequal","getmetatable","setmetatable"}){
        lua_getglobal(L,name);
        registerBuiltin(name);
        lua_pop(L,1);
    }
    for(auto lib:{"string","math","bit32","table","buffer","utf8","coroutine","debug"}){
        lua_getglobal(L,lib);
        if(lua_istable(L,-1)){
            lua_pushnil(L);
            while(lua_next(L,-2)){
                if(lua_type(L,-2)==LUA_TSTRING && identifier(bytes(L,-2)))
                    registerBuiltin(string(lib)+"."+string(bytes(L,-2)));
                lua_pop(L,1);
            }
        }
        lua_pop(L,1);
    }
    lua_pushcfunction(L,virtualElapsed,"time");
    lua_setglobal(L,"time");
    lua_pushcfunction(L,virtualTimestamp,"tick");
    lua_setglobal(L,"tick");
    for(auto name:{"elapsedTime","ElapsedTime"}){
        lua_pushcfunction(L,virtualUptime,name);
        lua_setglobal(L,name);
    }
    for(auto name:{"wait","Wait"}){
        lua_pushcfunction(L,taskWait,name);
        lua_setglobal(L,name);
    }
    for(auto name:{"spawn","Spawn","delay","Delay"}){
        lua_pushstring(L,(*name=='s' || *name=='S')?"defer":"delay");
        lua_pushcclosure(L,scheduleTask,name,1);
        lua_setglobal(L,name);
    }
#endif
    if(s.profile.executor){
        lua_pushcfunction(L,guestIdentity,"identifyexecutor");lua_setglobal(L,"identifyexecutor");
        lua_pushcfunction(L,guestGlobals,"getgenv");lua_setglobal(L,"getgenv");
        lua_pushcfunction(L,guestRequest,"request");lua_setglobal(L,"request");
        for(bool write:{false,true}){
            auto name=write?"writefile":"readfile";
            lua_pushboolean(L,write);
            lua_pushcclosure(L,guestFile,name,1);lua_setglobal(L,name);
        }
    }
    if(s.json && (s.summary || s.flow
#ifdef LOGGER_ISOLATED
        || s.effectsOnly
#endif
    ))s.details.prepare(L);
    if(s.details.enabled && !s.details.focus
#ifdef LOGGER_ISOLATED
       && !s.replay.enabled
#endif
    ){
        s.dynamic=std::make_unique<DynamicTrace>();
    }
    if(s.json){
        lua_callbacks(L)->onallocate=[](lua_State* thread,void* block,size_t,size_t,uint8_t,int type,int){
            auto& state=*static_cast<Session*>(thread->global->cb.userdata);
            if(type==LUA_TTABLE)state.origins.allocated(block);
            if(state.dynamic&&(type==LUA_TTABLE || type==LUA_TUPVAL))
                state.dynamic->allocated(block);
        };
    }
    luaL_sandbox(L);
    luaL_sandboxthread(L);
    // Roblox shared globals are per run. Never unfreeze library tables.
    lua_newtable(L);
    lua_setglobal(L,"_G");
    lua_newtable(L);
    lua_setglobal(L,"shared");
}

#include "inspect.inc"

int mainImpl(int argc, char** argv) {
    Session s;
    if (argc < 3 || (string_view(argv[1]) != "inspect" && string_view(argv[1]) != "trace" && string_view(argv[1]) != "check")) {
        std::cerr << "Usage: karity-logger inspect|check|trace FILE [--json] [--flow|--summary] [--external NAME] [--infer-members] [--deferred-signals] [--client-startup] [--script-path PATH] [--view-at frame,w,h,x,y,top,bottom,nearMM] [--limit N]\n";
        return 2;
    }
    bool check = string_view(argv[1]) == "check";
    int optimization=0;
    string probe,staticIR;
    bool plan=false;
    for (int i = 3; i < argc; ++i) {
        string_view arg = argv[i];
#ifdef _WIN32
        // Explicit capability check for launchers requiring this build.
        if (arg == "--job-limits") continue;
#endif
        if((arg=="--place-id" || arg=="--game-id" || arg=="--user-id" ||
            arg=="--player-name" || arg=="--job-id" || arg=="--executor") && i+1<argc){
            if(!s.profile.set(arg,argv[++i]))return 2;
            continue;
        }
        if(arg=="--script-path" && i+1<argc){
            s.scriptPath=argv[++i];
            const auto& p=s.scriptPath;
            if(p.empty() || p.size()>128 || p.front()=='.' || p.back()=='.' || p.find("..")!=string::npos ||
               std::count(p.begin(),p.end(),'.')>15 || p.find_first_of(":/\\")!=string::npos ||
               std::any_of(p.begin(),p.end(),[](unsigned char c){return c<32 || c==127;}))return 2;
            continue;
        }
        if(arg=="--static-plan"){plan=true;continue;}
#ifdef LOGGER_ISOLATED
        if(arg=="--stub-input"){s.stubInput=true;continue;}
        if(arg=="--ui-choice" && i+1<argc){
            string_view value=argv[++i];
            int choice=0;
            auto n=std::from_chars(value.data(),value.data()+value.size(),choice);
            if(n.ec!=std::errc() || n.ptr!=value.data()+value.size() || choice<=0 || s.uiChoices.size()>=4)return 2;
            s.uiChoices.push_back(choice);
            continue;
        }
        if(arg=="--inspect-next-menu"){s.inspectNext=true;continue;}
        if(arg=="--input-after-ms" && i+1<argc){
            if(s.inputAfterMs)return 2;
            string_view value=argv[++i];
            auto end=value.data()+value.size();
            auto n=std::from_chars(value.data(),end,s.inputAfterMs);
            if(n.ec!=std::errc()||n.ptr!=end||!s.inputAfterMs||s.inputAfterMs>3600000)return 2;
            continue;
        }
        if(arg=="--replay-peers" && i+1<argc){
            if(s.replayPeers)return 2;
            string_view value=argv[++i];
            auto end=value.data()+value.size();
            auto parsed=std::from_chars(value.data(),end,s.replayPeers);
            if(parsed.ec!=std::errc() || parsed.ptr!=end || s.replayPeers<1 || s.replayPeers>11)return 2;
            continue;
        }
        if(arg=="--replay-frame-hz" && i+1<argc){
            string_view value=argv[++i];
            if(s.frameHzSet || (value!="30" && value!="60"))return 2;
            s.frameHzSet=true;
            s.frameHz=value=="30"?30:60;
            continue;
        }
        if(arg=="--replay-tick-us"&&i+1<argc){
            string_view value=argv[++i];
            auto end=value.data()+value.size();
            if(s.replayTickUs)return 2;
            auto parsed=std::from_chars(value.data(),end,s.replayTickUs);
            if(parsed.ec!=std::errc()||parsed.ptr!=end||!s.replayTickUs||s.replayTickUs>1000000)return 2;
            continue;
        }
        if(arg=="--replay-epoch-ms"&&i+1<argc){
            string_view value=argv[++i];
            auto end=value.data()+value.size();
            auto parsed=std::from_chars(value.data(),end,s.epochMs);
            if(s.replayEpoch||parsed.ec!=std::errc()||parsed.ptr!=end||
               s.epochMs<0||s.epochMs>253402300799999LL)return 2;
            s.replayEpoch=true;
            continue;
        }
        if(arg=="--replay-events"){s.replay.enabled=true;continue;}
        if(arg=="--long-timers"){s.longTimers=true;continue;}
        if(arg=="--long-compute"){s.longCompute=true;continue;}
        if(arg=="--pooled-retry"){s.pooledRetry=true;continue;}
        if(arg=="--local-source"){s.localSource=true;continue;}
        if(arg=="--retain-chunks"){s.retainChunks=true;continue;}
        if(arg=="--probe-arg"&&i+1<argc){
            probe=argv[++i];
            if(probe!="true"&&probe!="false"){
                int n=0;
                auto parsed=std::from_chars(probe.data(),probe.data()+probe.size(),n);
                if(parsed.ec!=std::errc()||parsed.ptr!=probe.data()+probe.size())return 2;
            }
            continue;
        }
        if(arg=="--opaque-geometry"){s.opaqueGeometry=true;continue;}
        if(arg=="--float-angle"){s.floatAngle=true;continue;}
        if(arg=="--compact"){s.compact=true;continue;}
        if(arg=="--origin-from" && i+1<argc){
            string_view v=argv[++i];
            auto n=std::from_chars(v.data(),v.data()+v.size(),s.origins.focus);
            if(n.ec!=std::errc()||n.ptr!=v.data()+v.size()||!s.origins.focus)return 2;
            continue;
        }
        if(arg=="--detail-from" && i+1<argc){
            string_view v=argv[++i];
            auto end=v.data()+v.size();
            auto n=std::from_chars(v.data(),end,s.details.focus);
            if(n.ec!=std::errc() || n.ptr!=end || !s.details.focus)return 2;
            continue;
        }
        if(arg=="--effects-only"){s.effectsOnly=true;continue;}
        if(arg=="--branch-window"){s.terminal.keepBranches=true;continue;}
        if(arg=="--retain-inputs"){s.retainInputs=true;continue;}
        if(arg=="--optimize"){optimization=1;continue;}
        if(arg=="--strict-services"){s.strictServices=true;continue;}
        if(arg=="--studio-restricted-globals"){s.studioRestrictedGlobals=true;continue;}
#endif
        if(arg=="--deferred-signals"){s.deferredSignals=true;continue;}
        if(arg=="--view-at" && i+1<argc){
            if(!camera::addView(s,argv[++i]))return 2;
            continue;
        }
        if(arg=="--client-startup"){s.clientStartup=true;s.loaded=false;continue;}
        if(arg=="--infer-members"){s.inferMembers=true;continue;}
        if (arg == "--json") s.json = true;
        else if (arg == "--flow" && !s.summary) s.flow = true;
        else if (arg == "--summary" && !s.flow) s.summary = true;
        else if (arg == "--external" && i+1 < argc && s.roots.size() < 64 && identifier(argv[i+1]))
            s.roots.push_back(argv[++i]);
        else if (arg == "--replay-seed" && i+1 < argc) {
            string_view value=argv[++i];
            auto end=value.data()+value.size();
            auto parsed=std::from_chars(value.data(),end,s.replaySeed);
            if(parsed.ec!=std::errc() || parsed.ptr!=end || s.replaySeed>9007199254740991ULL)return 2;
        }
        else if (arg == "--limit" && i+1 < argc) {
            string_view value = argv[++i];
            auto end = value.data() + value.size();
            auto r = std::from_chars(value.data(), end, s.limit);
            if (r.ec != std::errc() || r.ptr != end || !s.limit) return 2;
        } else { std::cerr << "Invalid option: " << arg << '\n'; return 2; }
    }
#ifdef LOGGER_ISOLATED
    if(s.terminal.keepBranches && (!s.effectsOnly || s.compact))return 2;
    if(s.retainInputs && (!s.effectsOnly || s.compact))return 2;
    if(s.replay.enabled && (!s.compact || !s.localSource || !s.replayEpoch))return 2;
    if(s.longTimers && !s.replay.enabled)return 2;
    if(s.strictServices && (s.inferMembers || !s.localSource))return 2;
    if(s.studioRestrictedGlobals && s.localSource)return 2;
    if(s.inputAfterMs && !s.replay.enabled)return 2;
    if((s.replayTickUs || s.frameHzSet) && !s.replayEpoch)return 2;
    if(s.replayPeers && (!s.replayEpoch || !s.localSource))return 2;
    if(!s.uiChoices.empty() && !s.localSource)return 2;
    if((s.uiChoices.size()>1 || s.inspectNext) && !s.localSource)return 2;
    if(s.pooledRetry && (!s.compact || !s.localSource))return 2;
    if(s.retainChunks && (!s.localSource || s.replay.enabled))return 2;
    // A paired replay already reserves the pooled deadline for each worker.
    // Pure Lua computation can consume it without a nested compilation.
    if(s.longCompute && !(s.pooledRetry && s.replay.enabled))return 2;
    if(s.pooledRetry && s.replay.enabled)s.cpuSeconds=s.longCompute?90.0:20.0;
    if(s.floatAngle && !s.compact)return 2;
    if(s.compact && (!s.effectsOnly || optimization!=1))return 2;
    const auto maxSteps=s.longCompute ? 24000000000ULL : s.pooledRetry && s.replay.enabled ? 8000000000ULL :
        s.compact ? 4000000000u : s.effectsOnly ? 500000000u : 50000000u;
    if(s.limit>maxSteps)return 2;
    if(s.effectsOnly){
        if(s.flow || string_view(argv[1])!="trace")return 2;
        s.summary=false;
    }
#else
    if(s.limit>50000000u)return 2;
#endif
#ifdef __linux__
    contentDigest::prepare();
#ifdef LOGGER_ISOLATED
    if(s.replay.enabled && !s.replay.open(contentDigest::gcry_md_map_name("SHA256"),s.longCompute))return 125;
#endif
#endif
#ifdef _WIN32
    if (!installJobLimits()) return 3;
    const string hostInfo=R"(,"windows_job":{"processes":1,"commit_mib":256,"user_cpu_seconds":15})";
#elif defined(LOGGER_ISOLATED)
    // Cache the system time zone while /etc/localtime is still readable.
    // No guest input has been read. seccomp continues to deny file access.
    tzset();
    if(string_view(argv[2])!="-" || !s.json || !prepareUnicode() || !isolateLogger(s.pooledRetry,s.longCompute))return 125;
    string hostInfo=string(R"(,"isolation":"linux-seccomp-v1")")+
        (s.replay.enabled?string(R"(,"replay_summary":true)"):"")+
        (s.replay.enabled?R"(,"replay_cpu_seconds":)"+std::to_string(int(s.cpuSeconds)):"")+
        (s.longTimers?string(R"(,"long_timers":true)"):"")+
        (s.strictServices?string(R"(,"strict_services":true)"):"")+
        (s.studioRestrictedGlobals?string(R"(,"studio_restricted_globals":true)"):"")+
        (s.inputAfterMs?R"(,"input_after_ms":)"+std::to_string(s.inputAfterMs):"")+
        (s.replayPeers?R"(,"replay_peers":)"+std::to_string(s.replayPeers):"")+
        (s.frameHzSet?R"(,"replay_frame_hz":)"+std::to_string(s.frameHz):"")+
        (s.replayTickUs?R"(,"replay_tick_us":)"+std::to_string(s.replayTickUs):"")+
        (s.replayEpoch?R"(,"replay_epoch_ms":)"+std::to_string(s.epochMs):"")+
        (s.pooledRetry?string(R"(,"pooled_retry":true)"):"")+
        (s.localSource?string(R"(,"local_source":true)"):"")+
        (s.retainChunks?string(R"(,"retain_chunks":true)"):"")+
        (s.compact?string(R"(,"compact":true)"):"")+
        (s.floatAngle?string(R"(,"angle_sqrt":"float32")"):"")+
        (s.effectsOnly?",\"effects_only\":true,\"step_limit\":"+std::to_string(s.limit):"");
    auto& in=std::cin;
#else
    const string hostInfo;
#endif
#ifndef LOGGER_ISOLATED
    std::ifstream in(argv[2], std::ios::binary);
    if (!in) { std::cerr << "Cannot open input\n"; return 2; }
#endif
#ifdef LOGGER_ISOLATED
    if(s.stubInput && !s.http.readFrame(in))return 2;
#endif
    constexpr size_t maxSource = 10 * MiB;
    string source(maxSource+1, '\0');
    in.read(source.data(), source.size());
    if (in.bad() || in.gcount() > maxSource) { std::cerr << "Input exceeds 10 MiB or read failed\n"; return 2; }
    source.resize(in.gcount());
    if (string_view(argv[1]) == "inspect") return inspect::run(source);
#if defined(__SSE2__) || defined(_M_X64)
    // Studio flushes underflowed arithmetic results, but widening a
    // subnormal float read directly from a buffer preserves its value.
    // Restrict this to the trace worker thread, leaving inspect unchanged.
    struct TraceFloatMode {
        unsigned saved=_mm_getcsr();
        TraceFloatMode(){_mm_setcsr((saved | _MM_FLUSH_ZERO_ON) & ~0x40u);}
        ~TraceFloatMode(){_mm_setcsr(saved);}
    } floatMode;
#endif
    Luau::CompileOptions options;
#ifdef LOGGER_ISOLATED
    // Import resolution may invoke a proxy's __index during luau_load,
    // even in unreachable code. Compile these as runtime global reads.
    std::vector<const char*> runtimeGlobals;
    for(const auto& root:s.roots)runtimeGlobals.push_back(root.c_str());
    // GETIMPORT/FASTCALL must not bypass the Vector3 conversion boundary.
    runtimeGlobals.push_back("vector");
    // The stock typeof fastcall sees the storage type of modeled objects.
    // Keep the installed Roblox type resolver in both execution modes.
    runtimeGlobals.push_back("type");
    runtimeGlobals.push_back("typeof");
    // Resolving CFrame.identity.Position during load would emit a read
    // before the trace starts, even if the caller never takes that branch.
    runtimeGlobals.push_back("CFrame");
    runtimeGlobals.push_back("Enum");
    runtimeGlobals.push_back("shared");
    runtimeGlobals.push_back("Game");
    runtimeGlobals.push_back("Workspace");
    runtimeGlobals.push_back(nullptr);
    options.mutableGlobals=runtimeGlobals.data();
#endif
    options.optimizationLevel = optimization;
    options.debugLevel = 2;
    bool reused=false;
    auto code=compileSource(source,options,reused);
    if(reused)optimization=1;
#ifdef LOGGER_ISOLATED
    hostInfo+=R"(,"optimization":)"+std::to_string(optimization);
    if(reused)hostInfo+=R"(,"local_register_reuse":true)";
    s.chunkOptions=&options;
    string().swap(source);
#endif
    lua_State* L = lua_newstate(allocate, &s);
    if (!L) return 3;
    lua_callbacks(L)->userdata = &s;
    // Empty play sessions and the default Studio edit template have
    // different initial lighting. Explicit property writes still take priority.
    if(s.clientStartup){s.lightSeconds=14*3600;s.lightLatitude=41.7333f;}
    prepare(L, s);
    auto root=L;
#ifdef LOGGER_ISOLATED
    if(s.localSource)s.uiHost=root;
#endif
    // Keep the VM owner idle. Script entry points are resumable threads.
    L=lua_newthread(root);
#ifdef LOGGER_ISOLATED
    s.uiEntry=L;
#endif
    s.initialHeap=s.heap;
    int status = luau_load(L, ("="+s.scriptPath).c_str(), code.data(), code.size(), 0);
    const bool loadFailed = status != 0;
#ifdef LOGGER_ISOLATED
    string().swap(code);
    if(!loadFailed)s.nextPrototype=clvalue(L->top-1)->l.p->bytecodeid+1;
#endif
    if (!loadFailed && !check) {
        s.vm.enabled=s.json && (s.summary || s.flow) && optimization==0;
        bool instructionIR=s.vm.enabled;
#ifdef LOGGER_ISOLATED
        if(s.json&&s.effectsOnly&&!s.compact)s.vm.enabled=true;
#endif
        if(instructionIR)
            s.ir.prepare(clvalue(L->top-1)->l.p,plan);
        if(plan&&s.ir.enabled&&!s.ir.reason){
            TraceProgram snapshot=s.ir;
            staticIR=snapshot.staticPlan();
            s.ir.needsPool=snapshot.needsPool;
            if(!snapshot.enabled)s.ir.windowed("static operand budget");
        }
#ifdef LOGGER_ISOLATED
        if(s.terminal.keepBranches){s.terminal.branches.resize(8192);s.terminal.accesses.resize(16384);
            if(s.retainInputs){
                s.sources.activeUntil=s.limit;
                s.terminal.bytes.reads.resize(1024);
            }}
        if(!s.compact && s.json && (s.summary || s.effectsOnly))s.terminal.numbers.resize(8192);
        if(!s.compact && (s.summary || s.effectsOnly))s.coverage.prepare(clvalue(L->top-1)->l.p);
#endif
        lua_setthreaddata(L, reinterpret_cast<void*>(uintptr_t(1)));
        lua_callbacks(L)->userthread = threadCreated;
        lua_callbacks(L)->debugstep = step;
        lua_callbacks(L)->debugprotectederror = protectedError;
        lua_singlestep(L, 1);
        const auto& profile=s.profile;
        string profileMeta=R"(,"profile":{"PlaceId":)"+std::to_string(profile.placeId)+
            R"(,"GameId":)"+std::to_string(profile.gameId)+R"(,"UserId":)"+std::to_string(profile.userId)+
            R"(,"PlayerName":)"+quote(profile.playerName,true)+R"(,"JobId":)"+quote(profile.jobId,true)+
            R"(,"executor":)"+quote(profile.executor?"executor":"plain",true)+"}";
        emit(L, "start", "-- Observed path. External calls are simulated. Opaque handles are placeholders.",-1,
             hostInfo+profileMeta+",\"script_path\":"+quote(s.scriptPath,true)+(s.clientStartup?",\"client_startup\":true":"")+",\"replay_seed\":"+std::to_string(s.replaySeed));
        if(!probe.empty()){
            if(probe=="true"||probe=="false")lua_pushboolean(L,probe=="true");
            else lua_pushinteger(L,std::atoi(probe.c_str()));
        }
#ifdef LOGGER_ISOLATED
        s.replay.active=s.replay.enabled;
#endif
        status=lua_resume(L,nullptr,probe.empty()?0:1);
        finishSchedulingSlice(s,L);
#ifdef LOGGER_ISOLATED
        recordMainExit(L,status);
#endif
        status=drainJobs(L,status);
#ifdef LOGGER_ISOLATED
        while(status==LUA_OK && !s.backgroundPending && offerButtonInput(s,"returned"))
            status=drainJobs(L,status);
#endif
        if (s.summary) report(L);
    }
#ifdef LOGGER_ISOLATED
    if(s.replay.active){
        s.replay.active=false;
        s.events=1; // only the start record has been serialized
    }
#endif
    if(!status && s.backgroundPending){
        const auto& next=*s.jobs.begin();
        auto id=taskId(next.second.co);
        auto& sample=s.timerSamples.at(id);
        emit(L,"suspended","-- main returned, background timers still pending",-1,
             s.vm.report()+s.ir.report()+R"(,"main_returned":true,"pending_jobs":)"+std::to_string(s.jobs.size())+
             R"(,"background_resumes":)"+std::to_string(s.backgroundTicks)+
             R"(,"timer_thread":)"+std::to_string(id)+
             R"(,"consecutive_waits":)"+std::to_string(sample.count)+
             R"(,"timer_due":)"+numberText(next.first.first)+
             R"(,"timer_interval":)"+numberText(next.first.first-next.second.start)+
             R"(,"virtual_time":)"+numberText(s.now)+
             R"(,"main_result":)"+quote(lua_gettop(L)?arguments(L,1):"",true));
    } else if (!status) {
        if (check) emit(L, "check", "-- compile OK",-1,hostInfo);
        else emit(L, "return", lua_gettop(L) ? "return " + arguments(L, 1) : "-- finished",-1,regionReport(s)+s.ir.report()+s.vm.report()+staticIR);
    } else if (!loadFailed && status==LUA_YIELD && s.mainWaitPending) {
        if(s.pendingTimers)
            emit(L,"suspended","-- main thread waiting (event budget)",-1,
                 R"(,"main_returned":false,"reason":"event budget","consecutive_waits":)"+
                 std::to_string(s.pendingTimers)+R"(,"virtual_time":)"+numberText(s.now)+s.ir.report());
        else emit(L,"suspended","-- main thread still waiting",-1,s.ir.report());
    } else {
        string msg = lua_gettop(L) ? show(L, -1) : "nil";
        const string site=!loadFailed && status==LUA_ERRRUN ? failureSite(L) : string();
        emit(L, "error", !loadFailed && status == LUA_YIELD ? "-- execution yielded" : "-- error: " + msg,-1,missingMeta(s)+site+operationTail(L,s)+s.vm.report()+s.ir.report());
    }
    lua_close(root);
    return status ? 1 : 0;
}
} // namespace

// Called only for live GC objects. These hooks do not allocate or enter Luau.
const float* loggerVectorComponents(const GCObject* obj) noexcept {
    if(obj->gch.tt!=LUA_TUSERDATA || obj->u.tag!=VectorTag || obj->u.len!=sizeof(Vec))return nullptr;
    const auto* v=reinterpret_cast<const Vec*>(obj->u.data);
    return v->dims==3?v->v:nullptr;
}
bool loggerVectorPool(const global_State* g,const LuaTable* table) noexcept {
    const auto* s=static_cast<const Session*>(g->cb.userdata);
    return s && s->vectorPoolIdentity==table;
}

// Only coroutine.resume and coroutine.wrap pass here. The task scheduler
// already finishes its own slices. Do not move results or call guest code.
void loggerResume(lua_State* parent,lua_State* co,int status,bool wrap,int nargs,const int* tags){
    auto& s=session(parent);
    if(status==LUA_BREAK || parent==co)return;
    auto& flow=s.sources;
    auto childId=reinterpret_cast<uintptr_t>(co->userdata);
    if(status!=LUA_YIELD)flow.entryArgs.erase(childId);
    auto caller=flow.callers.find(childId);
    int requested=-2;
    auto waiting=flow.paused.find(reinterpret_cast<uintptr_t>(parent->userdata));
    if(waiting!=flow.paused.end() && caller!=flow.callers.end() &&
       caller->second.first==waiting->first)requested=waiting->second.count;
    if(caller!=flow.callers.end() && caller->second.first==reinterpret_cast<uintptr_t>(parent->userdata)){
        if(status!=LUA_OK && status!=LUA_YIELD){
            // resume returns false and an error object to an intact caller.
            // A wrapped error instead unwinds the call.
            if(waiting!=flow.paused.end() && (!wrap || waiting->second.guarded))
                flow.crossing={caller->second.first,true,{}};
            else{
                flow.crossing={};
                flow.paused.erase(caller->second.first);
            }
        }
        if(status!=LUA_YIELD)flow.paused.erase(childId);
        flow.callers.erase(caller);
    }
    finishSchedulingSlice(s,co);
    int index=status==LUA_OK?0:status==LUA_YIELD?1:2;
    auto n=++s.coroutineOutcomes[index];
    if(s.json && index==1 && n>32){
        auto& y=s.yields[(n-1)%s.yields.size()];
        y={s.steps,childId,lua_gettop(co),requested,wrap,{},nargs,{}};
        std::copy_n(tags,std::min(4,nargs),y.argumentTypes.begin());
        for(int i=0;i<std::min(4,y.count);++i)y.types[i]=lua_type(co,i+1);
    }
    if(!s.json || n>32 || s.events>=19000 || s.bytes>3*MiB)return;
    string outcome=index==0?"returned":index==1?"yielded":"error";
    auto child=std::to_string(taskId(co));
    string code=string("-- coroutine.")+(wrap?"wrap":"resume")+" T"+child+" "+outcome;
    if(index==2 && lua_gettop(co)>0){
        int type=lua_type(co,-1);
        if(type==LUA_TSTRING)code+=" "+displayString(co,-1,384);
        else if(type==LUA_TNUMBER)code+=" "+numberText(lua_tonumber(co,-1));
        else code+=" <"+string(lua_typename(co,type))+">";
    }
    // Observe the guest result slots before Luau moves them to the parent.
    // No status flag, object address, value or metamethod is exposed here.
    string meta=R"(,"argument_count":)"+std::to_string(nargs)+R"(,"argument_types":[)";
    for(int i=0;i<std::min(nargs,8);++i){
        if(i)meta+=",";
        meta+=quote(lua_typename(co,tags[i]),true);
    }
    meta+="]";
    if(index!=2){
        int count=lua_gettop(co);
        meta+=R"(,"result_count":)"+std::to_string(count)+R"(,"result_types":[)";
        for(int i=1;i<=std::min(count,8);++i){
            if(i>1)meta+=",";
            meta+=quote(lua_typename(co,lua_type(co,i)),true);
        }
        meta+="]";
        if(requested>=-1)meta+=R"(,"requested_results":)"+std::to_string(requested);
    }
    emit(parent,index==2?"coroutine_error":"coroutine_resume",code,-1,meta+
        ",\"resumed_thread\":"+child+",\"outcome\":"+quote(outcome,true)+
        ",\"wrapped\":"+(wrap?"true":"false")+",\"scheduled\":"+(s.scheduled.count(co)?"true":"false"));
}

#ifdef LOGGER_ISOLATED
void loggerBufferWrite(lua_State* L,unsigned length,unsigned offset,unsigned width,unsigned value) noexcept {
    auto* s=static_cast<Session*>(L->global->cb.userdata);
    if(s&&s->replay.active)s->replay.integerWrite(length,offset,width,value);
}

// Called only by the pinned, staged interpreter. This path may not allocate,
// advance the VM, change savedpc or invoke a guest. Returning false delegates
// the same instruction to step() with the VM's normal protected debug frame.
size_t* loggerCompactMeter(lua_State* L,const size_t** boundary) noexcept {
    auto* s=static_cast<Session*>(L->global->cb.userdata);
    if(!s || !s->compact || s->scheduled.count(L))return nullptr;
    *boundary=&s->boundary;
    return &s->steps;
}
void loggerCompactCall(const lua_State* L,Instruction instruction) noexcept {
    auto* s=static_cast<Session*>(L->global->cb.userdata);
    if(s && s->compact)s->countBuiltin(L,instruction);
}
void loggerCompactNilCall(lua_State* L,const Instruction* pc) noexcept {
    auto* s=static_cast<Session*>(L->global->cb.userdata);
    if(!s||!s->steps||!s->compact)return;
    auto f=L->ci;
    auto& slot=s->trail[(s->steps-1)%Session::trailSize];
    slot={reinterpret_cast<uintptr_t>(L->userdata),f->p->bytecodeid,int(pc-f->p->code),
          0,int(f-L->base_ci),*pc};
    slot.operands(f,*s,int(L->top-f->base));
}
void loggerTableReturn(const lua_State* L,const Instruction* pc,int count) noexcept {
    auto* s=static_cast<Session*>(L->global->cb.userdata);
    if(s)s->noteTableReturn(L,pc,count);
}
bool loggerMeterStep(lua_State* L,const Instruction* pc) noexcept {
    auto* s=static_cast<Session*>(L->global->cb.userdata);
    if(s&&s->json&&s->origins.active(s->steps+1))return false;
    if(!s || s->compact || !s->effectsOnly || s->details.active(s->steps+1) || s->vm.due(s->steps+1) || s->sources.activeUntil || s->steps>=s->limit || (s->steps&65535)==0 ||
       (!s->scheduled.empty() && s->scheduled.count(L)))return false;
    auto frame=L->ci;
    auto p=frame->p;
    int offset=int(pc-p->code);
    // Same lookup as luaG_getline in the pinned VM. Resolve it here:
    // prototypes may be collected before a later stop reads the trail.
    int line=p->lineinfo ? p->abslineinfo[offset>>p->linegaplog2]+p->lineinfo[offset] : 0;
    auto word=*pc;
    auto& slot=s->trail[s->steps%Session::trailSize];
    slot.thread=reinterpret_cast<uintptr_t>(L->userdata);
    slot.proto=p->bytecodeid;
    slot.pc=offset;
    slot.line=line;
    slot.depth=int(frame-L->base_ci);
    slot.word=word;
    slot.operands(frame,*s,int(L->top-frame->base));
    ++s->steps;
    if(s->json)s->terminal.observe(frame,slot.thread,slot.depth,offset,word,s->steps);
    if(s->dynamic)s->dynamic->visit(L,word,offset,s->steps);
    auto op=LUAU_INSN_OP(word);
    s->coverage.observe(p->bytecodeid,offset,op,s->steps,frame,word);
    bool call=op==LOP_CALL || op==LOP_CALLFB;
    if(call)s->countBuiltin(L,word);
    // Prime the destination for the first host result after a quiet interval.
    // Any allocating work runs only inside the VM's protected hook.
    s->readDest=-1;
    if(op==LOP_FASTPCALL)
        rememberStep(s->recent,slot.thread,p->bytecodeid,slot.depth,offset,line,word);
    if((call && LUAU_INSN_C(word)!=1) ||
       op==LOP_GETTABLE || op==LOP_GETTABLEN || op==LOP_GETTABLEKS || op==LOP_GETUDATAKS){
        rememberStep(s->recent,slot.thread,p->bytecodeid,slot.depth,offset,line,word);
        s->readCall=call;
        s->readResults=call?int(LUAU_INSN_C(word))-1:1;
        s->readDest=LUAU_INSN_A(word);
        s->nextReadPC=offset+Luau::getOpLength(LuauOpcode(op));
    }
    return true;
}
#endif

int main(int argc, char** argv) {
    try { return mainImpl(argc, argv); }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 3; }
}
