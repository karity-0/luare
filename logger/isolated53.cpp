// Isolated text-only Lua 5.3 batch observer. No package or IO library.
#include "isolation.h"
#include <iostream>
#include <string>
#include <cstring>
#include <cstdio>
#include <set>
#include <ctime>
#include <clocale>
#include <charconv>
#include <cmath>
#include <cstdlib>
extern "C" {
extern unsigned logger_total53,logger_unindexed53;
int logger_site53(unsigned,int*);
int observer_dump_width=sizeof(size_t);
const void* logger_env53=nullptr;
#include "lua.h"
#include "lauxlib.h"
#include "lualib.h"
#include "luare_env.h"
#include "lstate.h"
}

// Keep valid UTF-8 byte sequences together across the JSONL boundary.
static size_t utf8Width(const char* p,size_t available){
    auto s=reinterpret_cast<const unsigned char*>(p);
    if(s[0]<0xc2 || s[0]>0xf4)return 0;
    size_t n=s[0]<0xe0?2:s[0]<0xf0?3:4;
    if(n>available)return 0;
    for(size_t i=1;i<n;++i)if((s[i]&0xc0)!=0x80)return 0;
    if((s[0]==0xe0&&s[1]<0xa0)||(s[0]==0xed&&s[1]>=0xa0)||
       (s[0]==0xf0&&s[1]<0x90)||(s[0]==0xf4&&s[1]>=0x90))return 0;
    return n;
}
// Keep aggregates separate from sampled events. Never synthesize an order.
static std::string comparisonReport(){
    using std::to_string;
    std::string out=",\"comparison_total\":"+to_string(logger_total53)+
        ",\"comparison_unindexed\":"+to_string(logger_unindexed53)+",\"comparison_sites\":[";
    bool comma=false;
    for(unsigned i=0;logger_total53 && i<4096;i++){
        int v[7];
        if(!logger_site53(i,v))continue;
        if(comma)out+=",";
        comma=true;
        out+="[";
        for(int j=0;j<7;j++){
            if(j)out+=",";
            out+=to_string(v[j]);
        }
        out+="]";
    }
    return out+"]";
}

#include "replay53.inc"

// Capture only compiler-owned instructions and scalar constants. Never
// serialize closure addresses, stacks or a loadable binary chunk.
struct Plan53 {
    std::string data,locals;
    int functions=0,sites=0,constants=0;
    bool symbols=true;
    // Preserve register lifetimes separately so oversize debug information
    // never displaces the compiler plan. Non-source names (loop slots) still
    // occupy a register, even when they cannot be emitted as identifiers.
    void recordLocals(const Proto* p){
        if(!symbols)return;
        if(functions)locals+=',';
        locals+='[';
        for(int i=0;i<p->sizelocvars;i++){
            const auto& v=p->locvars[i];
            const auto n=tsslen(v.varname);
            const char* s=getstr(v.varname);
            const bool valid=n<=96&&strspn(s,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789")==n;
            if(i)locals+=',';
            locals+="[\"";
            if(valid)locals.append(s,n);
            locals+="\","+std::to_string(v.startpc)+","+std::to_string(v.endpc)+"]";
            if(locals.size()>512*1024){symbols=false;locals.clear();return;}
        }
        locals+=']';
    }
    static constexpr size_t capacity=3*1024*1024;
    bool append(const Proto* p,int depth){
        using std::to_string;
        if(depth>=32||functions>=1024||(sites+=p->sizecode)>120000||
           (constants+=p->sizek)>100000||p->sizelineinfo!=p->sizecode)return false;
        recordLocals(p);
        if(functions++)data+=',';
        data+="["+to_string(p->numparams)+","+to_string(p->is_vararg)+","+
            to_string(p->maxstacksize)+","+to_string(p->linedefined)+","+to_string(p->sizep)+",[";
        for(int i=0;i<p->sizeupvalues;i++){
            if(i)data+=',';
            data+=to_string(p->upvalues[i].instack*256+p->upvalues[i].idx);
        }
        data+="],[";
        for(int i=0;i<p->sizek;i++){
            if(i)data+=',';
            const TValue* k=p->k+i;
            if(ttisnil(k))data+="null";
            else if(ttisboolean(k))data+=bvalue(k)?"true":"false";
            else if(ttisinteger(k))data+="\"i"+to_string(ivalue(k))+"\"";
            else if(ttisfloat(k)){
                char num[48];
                if(!std::isfinite(fltvalue(k)))return false;
                std::snprintf(num,sizeof(num),"%.17g",fltvalue(k));
                data+="\"f";data+=num;data+='"';
            }else if(ttisstring(k)){
                const auto* s=tsvalue(k);
                if(data.size()>capacity||tsslen(s)>(capacity-data.size())/2)return false;
                constexpr char hex[]="0123456789abcdef";
                data+="\"s";
                for(size_t j=0;j<tsslen(s);j++){
                    auto c=static_cast<unsigned char>(getstr(s)[j]);
                    data+=hex[c>>4];data+=hex[c&15];
                }
                data+='"';
            }else return false;
            if(data.size()>capacity)return false;
        }
        data+="],[";
        for(int i=0;i<p->sizecode;i++){
            if(i)data+=',';
            data+=to_string(p->code[i])+","+to_string(p->lineinfo[i]);
            if(data.size()>capacity)return false;
        }
        data+="]]";
        for(int i=0;i<p->sizep;i++)if(!append(p->p[i],depth+1))return false;
        return true;
    }
    std::string capture(lua_State* L){
        if(!append(clLvalue(L->top-1)->p,0))return ",\"lua53_ir_omitted\":true";
        if(symbols&&data.size()+locals.size()+32<=capacity){
            data+="],\"locals\":["+locals;
            syntax53.prepare(L);
        }
        return ",\"lua53_ir\":{\"version\":1,\"functions\":["+data+"]}";
    }
};

static unsigned seq=0;
static_assert(LUA_EXTRASPACE>=sizeof(unsigned),"thread identifier");
extern "C" void logger_thread(lua_State* L){
    static unsigned serial=0;
    ++serial;
    std::memcpy(lua_getextraspace(L),&serial,sizeof serial);
}
static unsigned threadId(lua_State* L){
    unsigned id;
    std::memcpy(&id,lua_getextraspace(L),sizeof id);
    return id;
}
static void event(lua_State* L,const char* kind,const char* text,size_t n,int line=-1,const std::string& extra={}){
    if(++seq>19000){
        std::cout<<"{\"seq\":19001,\"event\":\"limit\",\"line\":-1,\"code\":\"-- event limit\"}\n"<<std::flush;
        std::_Exit(3);
    }
    std::cout<<"{\"seq\":"<<seq<<",\"thread\":"<<threadId(L)<<",\"line\":"<<line
             <<extra<<",\"event\":\""<<kind<<"\",\"isolation\":\"linux-seccomp-v1\",\"code\":\"";
    for(size_t i=0;i<n && i<4096;i++){
        unsigned char c=text[i];
        if(c>=128){
            size_t width=utf8Width(text+i,n-i);
            if(width){
                if(i+width>4096)break;
                std::cout.write(text+i,width);
                i+=width-1;
            }else{
                char esc[8];snprintf(esc,sizeof(esc),"\\\\%03u",unsigned(c));
                std::cout<<esc;
            }
            continue;
        }
        if(c<32||c>=127||c=='"'||c=='\\'){
            char buf[8];snprintf(buf,sizeof(buf),"\\u%04x",unsigned(c));std::cout<<buf;
        }else std::cout<<c;
    }
    std::cout<<"\"}\n"<<std::flush;
}
extern "C" void logger_comparison_limit(lua_State* L){
    const char* text="-- Further comparisons sampled by site";
    event(L,"condition_limit",text,strlen(text));
}
extern "C" void logger_comparison(lua_State* L,unsigned proto,int line,int definition,int pc,int destination,
                                  int jumpWhenTrue,int result,const char* expr){
    using std::to_string;
    std::string escaped;
    for(const char* p=expr;*p;++p){
        if(*p=='"'||*p=='\\')escaped+='\\';
        escaped+=*p;
    }
    std::string text="-- L"+to_string(line)+"  "+expr+(result?" -> true":" -> false");
    std::string meta=",\"proto\":"+to_string(proto)+",\"definition\":"+to_string(definition)+",\"pc\":"+to_string(pc)+
        ",\"predicate\":\""+escaped+"\",\"result\":"+(result?"true":"false")+
        ",\"jump_when_true\":"+(jumpWhenTrue?"true":"false")+
        ",\"destination\":"+to_string(destination)+
        ",\"outcome\":\""+(result==jumpWhenTrue?"jump":"fallthrough")+"\"";
    event(L,"condition",text.c_str(),text.size(),line,meta);
}
static int longWidth=sizeof(long);
extern "C" int logger_pack_width(lua_State* L,int isLong){
    static bool seen[2]={};
    int width=isLong?longWidth:observer_dump_width;
    if(!seen[isLong]){
        seen[isLong]=true;
        const char* field=isLong?"long":"size_t";
        std::string text=std::string("-- binary format ")+field+" = "+std::to_string(width)+" bytes";
        event(L,isLong?"pack_long":"pack_size",text.c_str(),text.size());
    }
    return width;
}
extern "C" void logger_dump(lua_State* L){
    if(syntax53.dumped)return;
    syntax53.dumped=true;
    const char* msg=observer_dump_width==4?"-- string.dump (32-bit)":"-- string.dump (64-bit)";
    event(L,"dump",msg,strlen(msg));
}
static const char* libraries[]={"_G","table","math","debug","string","utf8","coroutine","bit32","os"};
static const void* observed[sizeof(libraries)/sizeof(*libraries)]{};
static std::set<std::string> missing;
extern "C" void logger_store53(lua_State* L,int line,const char* key,const char* value,int complete){
    std::string code=complete?"":"-- partial: ";
    code+="_ENV[";
    code+=key;
    code+="] = ";
    code+=value;
    event(L,"write",code.c_str(),code.size(),line,",\"global_write\":true");
}
extern "C" void logger_miss(lua_State* L,const void* table,const char* key,size_t n){
    if(!n||n>64||missing.size()>=48)return;
    for(size_t i=0;i<sizeof(libraries)/sizeof(*libraries);i++){
        if(observed[i]!=table)continue;
        for(size_t j=0;j<n;j++){
            unsigned char c=key[j];
            if(!(c=='_'||(c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')))return;
        }
        std::string path=std::string(libraries[i])+"."+std::string(key,n);
        if(missing.insert(path).second){
            std::string text="-- nil read: "+path;
            event(L,"nil_read",text.c_str(),text.size());
        }
        break;
    }
}
extern "C" void logger_error(lua_State* L){
    static int observed=0;
    if(observed>=64 || !lua_gettop(L))return;
    ++observed;
    lua_Debug ar{};
    int line=-1;
    if(lua_getstack(L,0,&ar) && lua_getinfo(L,"l",&ar))line=ar.currentline;
    size_t size=0;
    const char* text=lua_type(L,-1)==LUA_TSTRING?lua_tolstring(L,-1,&size):nullptr;
    if(!text){text=luaL_typename(L,-1);size=strlen(text);}
    char code[220];
    snprintf(code,sizeof(code),"-- raised: %.*s",int(size<200?size:200),text);
    for(char* c=code;*c;c++)if((unsigned char)*c<32)*c=' ';
    event(L,"raised",code,strlen(code),line);
}
static int sink(lua_State* L){
    size_t n;
    const char* text=luaL_checklstring(L,1,&n);
    const char* kind=luaL_checkstring(L,2);
    if(!std::strcmp(kind,"global_write"))
        event(L,"write",text,n,int(lua_tointeger(L,3)),",\"global_write\":true,\"raw\":true");
    else event(L,kind,text,n,int(lua_tointeger(L,3)));
    return 0;
}
// Bounded plain-text inspection. Never call an input reader or compile a chunk.
static bool retainLegacyChunks=false;
static std::string preview53(const char* p,size_t size,bool compiled=false){
    static size_t budget=1048576;
    const bool full=retainLegacyChunks && compiled && size<=256*1024 && size<=budget;
    const size_t n=full || size<=8192 ? size : 8192;
    std::string info=",\"source_bytes\":"+std::to_string(size);
    if(budget<2)return info+",\"preview_omitted\":true";
    std::string text="\"";
    bool escaped=false;
    for(size_t i=0;i<n;){
        unsigned char c=p[i];
        if(!full && c=='\r' && i+1<n && p[i+1]=='\n'){++i;c='\n';}
        if(full && c=='\r')text+="\\r";
        else if(c=='\n')text+="\\n";
        else if(c=='\t')text+="\\t";
        else if(c=='"' || c=='\\'){text+='\\';text+=char(c);}
        else if(c>=32 && c<127)text+=char(c);
        else if(size_t width=utf8Width(p+i,n-i)){
            text.append(p+i,width);
            i+=width;
            continue;
        }else{
            char buf[8];snprintf(buf,sizeof(buf),"\\\\%03u",unsigned(c));
            text+=buf;escaped=true;
        }
        ++i;
    }
    text+='"';
    if(full && (escaped || text.size()>budget))return preview53(p,size);
    if(text.size()>budget)return info+",\"preview_omitted\":true";
    budget-=text.size();
    if(full)return info+",\"chunk_source\":"+text;
    return info+",\"preview_bytes\":"+std::to_string(n)+",\"preview\":"+text+
           (escaped?",\"preview_escaped\":true":"");
}
#include "legacy53.inc"

static int blocked(lua_State* L){
    const char* op=lua_tostring(L,lua_upvalueindex(1));
    bool isLoad=!strcmp(op,"load");
    if(isLoad)luaL_optstring(L,3,"bt");
    luaL_optstring(L,2,"");
    bool reader=isLoad && !lua_isstring(L,1);
    if(reader)luaL_checktype(L,1,LUA_TFUNCTION);
    size_t n=0;
    const char* data=reader?nullptr:luaL_checklstring(L,1,&n);
    lua_Debug ar{};
    int line=-1;
    if(lua_getstack(L,1,&ar) && lua_getinfo(L,"l",&ar))line=ar.currentline;
    std::string meta=std::string(",\"operation\":\"")+op+"\""+
        (reader?",\"reader\":true":preview53(data,n));
    std::string code=std::string("-- blocked: ")+op+(reader?"(reader)":"("+std::to_string(n)+" bytes)");
    event(L,"blocked",code.c_str(),code.size(),line,meta);
    lua_pushnil(L);lua_pushliteral(L,"dynamic load disabled");
    return 2;
}
// Locale queries are local to this worker. No locale loading or mutations.
static int localeQuery(lua_State* L){
    static const char* const names[]={"all","collate","ctype","monetary","numeric","time",nullptr};
    static const int categories[]={LC_ALL,LC_COLLATE,LC_CTYPE,LC_MONETARY,LC_NUMERIC,LC_TIME};
    const char* requested=luaL_optstring(L,1,nullptr);
    int which=luaL_checkoption(L,2,"all",names);
    const char* current=std::setlocale(categories[which],nullptr);
    if(requested && (!current || std::strcmp(requested,current)))lua_pushnil(L);
    else lua_pushstring(L,current);
    return 1;
}
static int safeClock(lua_State* L){
    lua_pushnumber(L,double(clock())/CLOCKS_PER_SEC);
    return 1;
}
// Capture the actual call stack before pcall unwinds it. Never invoke
// tostring on an arbitrary error object.
static int onFailure(lua_State* L){
    lua_Debug ar{};
    for(int frame=1;frame<=12 && lua_getstack(L,frame,&ar);++frame){
        if(!lua_getinfo(L,"nSl",&ar))break;
        char text[200];
        snprintf(text,sizeof(text),"-- %s %s (defined at %d)",ar.what,ar.name?ar.name:"?",ar.linedefined);
        event(L,"error_frame",text,strlen(text),ar.currentline);
    }
    lua_settop(L,1);
    return 1;
}
static int returnCode(lua_State* L){
    int count=lua_gettop(L);
    // Do not invent a nil result or call the returned function to inspect it.
    if(count==1 && lua_isfunction(L,1)){
        lua_Debug info{};
        lua_pushvalue(L,1);
        if(lua_iscfunction(L,1) || !lua_getinfo(L,">Su",&info))
            lua_pushliteral(L,"-- returned function (not invoked)");
        else
            lua_pushfstring(L,"-- returned Lua function (line %d, parameters %d%s, not invoked)",
                info.linedefined,int(info.nparams),info.isvararg?" + varargs":"");
        return 1;
    }
    luaL_Buffer buf;
    luaL_buffinit(L,&buf);
    luaL_addstring(&buf,"return ");
    for(int i=1;i<=count && i<=12;i++){
        if(i!=1)luaL_addstring(&buf,", ");
        env_value(L,&buf,i);
    }
    if(count>12)luaL_addstring(&buf," -- further results omitted");
    luaL_pushresult(&buf);
    return 1;
}
static int silent(lua_State*){return 0;}
// One non-resettable counter shared by every coroutine in this worker.
static unsigned remaining=50000000;
extern "C" void logger_step(lua_State* L){
    if(!remaining--){event(L,"limit","-- instruction limit",20,-1,comparisonReport());std::_Exit(3);}
}

static bool fixedTableSeed=false;
static unsigned tableSeed=0;
extern "C" int logger_table_seed53(unsigned* out){
    if(!fixedTableSeed)return 0;
    *out=tableSeed;
    return 1;
}

int main(int argc,char** argv){
    if(argc>=9 && std::strcmp(argv[argc-2],"--table-seed")==0){
        const char* value=argv[argc-1];
        const char* end=value+std::strlen(value);
        auto parsed=std::from_chars(value,end,tableSeed);
        if(parsed.ec!=std::errc()||parsed.ptr!=end)return 2;
        fixedTableSeed=true;
        argc-=2;
    }
    const bool compileOnly=argc==8 && std::strcmp(argv[7],"--compile-only")==0;
    retainLegacyChunks=argc==8 && std::strcmp(argv[7],"--legacy53-retain")==0;
    const bool legacy=retainLegacyChunks || (argc==8 && std::strcmp(argv[7],"--legacy53")==0);
    if(compileOnly||legacy){
        --argc;
    }else if(argc==8 && std::strcmp(argv[7],"--dump32")==0){
        observer_dump_width=longWidth=4;
        --argc;
    }else if(argc==8 && std::strcmp(argv[7],"--llp64")==0){
        longWidth=4;
        --argc;
    }
    if(argc==7 && std::strcmp(argv[5],"--limit")==0){
        char* end=nullptr;
        unsigned long n=std::strtoul(argv[6],&end,10);
        if(!n || n>remaining || *end)return 2;
        remaining=unsigned(n);
    }else return 2;
    if(legacy && !prepareGuest53())return 125;
    if(!isolateLogger())return 125;
    constexpr size_t maxSource = 10 * 1024 * 1024;
    std::string data(maxSource+1,'\0');
    std::cin.read(data.data(),data.size());
    if(std::cin.bad()||std::cin.gcount()>maxSource)return 2;
    data.resize(std::cin.gcount());
    auto L=luaL_newstate();
    if(!L)return 3;
    logger_thread(L);
    for(const luaL_Reg* p=[](){
        static const luaL_Reg libs[]={{"_G",luaopen_base},{"table",luaopen_table},{"string",luaopen_string},
            {"math",luaopen_math},{"utf8",luaopen_utf8},{"coroutine",luaopen_coroutine},{nullptr,nullptr}};
        return libs;
    }();p->name;p++){luaL_requiref(L,p->name,p->func,1);lua_pop(L,1);}
    luaL_requiref(L,"bit32",luaopen_bit32,1);lua_pop(L,1);
    luaopen_os(L);
    lua_newtable(L);
    for(auto k:{"time","date","difftime"}){
        lua_getfield(L,-2,k);lua_setfield(L,-2,k);
    }
    lua_pushcfunction(L,localeQuery);lua_setfield(L,-2,"setlocale");
    lua_pushcfunction(L,safeClock);lua_setfield(L,-2,"clock");
    lua_setglobal(L,"os");lua_pop(L,1);
    luaopen_debug(L);
    lua_newtable(L);
    // Guest hooks cannot replace the independent vmfetch counter.
    for(auto k:{"traceback","getinfo","getmetatable","gethook","sethook"}){
        lua_getfield(L,-2,k);lua_setfield(L,-2,k);
    }
    lua_setglobal(L,"debug");lua_pop(L,1);
    for(auto k:{"load","loadstring"}){lua_pushstring(L,k);lua_pushcclosure(L,blocked,1);lua_setglobal(L,k);}
    for(auto k:{"loadfile","dofile"}){lua_pushnil(L);lua_setglobal(L,k);}
    lua_pushcfunction(L,silent);lua_setglobal(L,"print");
    lua_pushcfunction(L,env_open);lua_pushcfunction(L,sink);lua_pushboolean(L,0);lua_call(L,2,4);
    // env, bindings, nil sentinel, activation
    lua_pushglobaltable(L);lua_pushnil(L);
    while(lua_next(L,5)){
        const char* k=lua_tostring(L,6);
        if(strcmp(k,"_G")&&strcmp(k,"print")){lua_pushvalue(L,6);lua_pushvalue(L,7);lua_rawset(L,1);}
        lua_pop(L,1);
    }
    lua_pop(L,1);
    for(auto k:{"_G","print"}){lua_pushstring(L,k);lua_getfield(L,2,k);lua_rawset(L,1);}
    lua_pushvalue(L,1);lua_call(L,1,0);
    lua_settop(L,1);
    // Standalone globals are an ordinary table. The observer lives in
    // the VM and is independent of guest metatable changes.
    lua_pushnil(L);lua_setmetatable(L,1);
    if(legacy)installGuest53(L);
    logger_env53=lua_topointer(L,1);
    const char* header=observer_dump_width==4?"-- Lua 5.3 (32-bit dump)":"-- Lua 5.3 (64-bit dump)";
    std::string options=compileOnly?",\"compile_only\":true":legacy?",\"legacy53\":true":"";
    if(retainLegacyChunks)options+=",\"retain_chunks\":true";
    if(fixedTableSeed)options+=",\"table_seed\":"+std::to_string(tableSeed);
    event(L,"start",header,strlen(header),-1,options);
    for(size_t i=0;i<sizeof(libraries)/sizeof(*libraries);i++){
        lua_getfield(L,1,libraries[i]);
        observed[i]=lua_topointer(L,-1);
        luaL_ref(L,LUA_REGISTRYINDEX);
    }
    syntax53.recording=true;
    if(compileOnly)syntax53.textLimit=maxSource;
    int rc=luaL_loadbufferx(L,data.data(),data.size(),"=input","t");
    std::string plan;
    if(!rc){
        plan=Plan53{}.capture(L);
        syntax53.finish();
        if(compileOnly){
            // A rewritten diagnostic copy must never reach lua_pcall.
            syntax53.attach(plan,true);
            const char* message="-- compiled without execution";
            event(L,"check",message,strlen(message),-1,plan);
            return 0;
        }
        lua_pushvalue(L,1);lua_setupvalue(L,2,1);
        lua_pushcfunction(L,onFailure);
        lua_insert(L,2);
        rc=lua_pcall(L,0,LUA_MULTRET,2);
        // The guest has completed. Formatting must not dispatch a guest hook.
        lua_sethook(L,nullptr,0,0);
        lua_remove(L,2);
        syntax53.attach(plan);
    }
    if(rc){
        size_t n=0;
        auto msg=lua_tolstring(L,-1,&n);
        auto type=luaL_typename(L,-1);
        event(L,"error",msg?msg:type,msg?n:strlen(type),-1,comparisonReport()+plan);
    }else{
        int n=lua_gettop(L)-1;
        auto extra=comparisonReport()+",\"return_count\":"+std::to_string(n)+",\"return_types\":[";
        for(int i=0;i<n && i<64;i++){
            if(i)extra+=",";
            const char* type=lua_type(L,i+2)==LUA_TNUMBER?
                (lua_isinteger(L,i+2)?"integer":"float"):luaL_typename(L,i+2);
            extra+="\"";extra+=type;extra+="\"";
        }
        extra+="]";
        const char* end="-- finished";
        size_t size=strlen(end);
        if(n>0 && lua_checkstack(L,4)){
            lua_pushcfunction(L,returnCode);
            lua_insert(L,2);
            if(lua_pcall(L,n,1,0)==LUA_OK){
                end=lua_tolstring(L,-1,&size);
                if(size>4096){end="-- large return omitted";size=strlen(end);}
            }else{end="-- result unavailable";size=strlen(end);}
        }
        event(L,"return",end,size,-1,extra+plan);
    }
    return rc?1:0;
}
