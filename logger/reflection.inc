// Public ReflectionService values, isolated from the actual permission gates.
namespace reflection {
struct MetaNode {unsigned short type,count;unsigned offset;};
struct Span {unsigned offset,count;};
struct Member {unsigned short id,permit;bool direct;};
struct ClassInfo {const char* name;unsigned short id,permit;Span kinds[3];};
#include "reflection_data.inc"

bool handles(string_view op){
    return op=="GetClasses" || op=="GetClass" || op=="GetPropertiesOfClass" ||
           op=="GetMethodsOfClass" || op=="GetEventsOfClass";
}
bool allowed(unsigned permit,uint64_t mask){
    const auto range=permissions[permit];
    if(!range.count || mask==~uint64_t(0))return true;
    for(unsigned i=0;i<range.count;i++){
        uint64_t need=masks[range.offset+i];
        if((need&mask)==need)return true;
    }
    return false;
}
int expression(lua_State* L,string text){
    auto& s=session(L);
    s.valueNames.push_back(std::move(text));
    return int(s.valueNames.size());
}
void typed(lua_State* L,int type,string_view text){
    if(type==6){
        auto dot=text.rfind('.');
        if(dot!=text.npos && dot>5){
            int g=descriptorGroup(text.substr(5,dot-5));
            if(g>=0){
                int item=itemIndex(g,text.substr(dot+1));
                if(item>=0){pushEnum(L,g,item);return;}
            }
        }
        lua_pushnil(L);
    }else if(type==7){
        int group=descriptorGroup("SecurityCapability");
        uint64_t mask=0;
        string expr="SecurityCapabilities.new(";
        while(!text.empty()){
            auto end=text.find(" | ");
            auto part=text.substr(0,end);
            int item=itemIndex(group,part);
            if(item>=0 && item-typesDB[group].first<64){
                if(mask)expr+=", ";
                expr+="Enum.SecurityCapability."+string(part);
                mask|=uint64_t(1)<<(item-typesDB[group].first);
            }
            if(end==text.npos)break;
            text.remove_prefix(end+3);
        }
        int name=mask?expression(L,expr+")"):0;
        *static_cast<CapabilityValue*>(lua_newuserdatatagged(L,sizeof(CapabilityValue),58))={mask,name};
        luaL_getmetatable(L,"KarityCapabilities");lua_setmetatable(L,-2);
    }else if(type==8 || type==9)pushVec(L,{type==8?2:3,{}});
    else if(type==10)pushEngine(L,Engine{},{});
    else if(type==11 || type==12){
        auto& queries=session(L).queries;
        if(queries.size()>=4096)stop(session(L),"query settings budget",L);
        size_t slot=queries.size();queries.emplace_back();
        int name=expression(L,type==11?"RaycastParams.new()":"OverlapParams.new()");
        *static_cast<QueryValue*>(lua_newuserdatatagged(L,sizeof(QueryValue),56))={name,slot,type==12};
        luaL_getmetatable(L,"KarityQuery");lua_setmetatable(L,-2);
    }else{
        int name=expression(L,"User.fromString("+quote(text)+")");
        *static_cast<UserValue*>(lua_newuserdatatagged(L,sizeof(UserValue),60))={0,0,1,name};
        luaL_getmetatable(L,"KarityUser");lua_setmetatable(L,-2);
    }
}
// Each lookup materializes a fresh, recursively frozen snapshot. Only
// immutable, generated indices can reach this decoder.
void push(lua_State* L,unsigned index){
    auto n=nodes[index];
    if(n.type<=2){
        if(!lua_checkstack(L,5))luaL_error(L,"reflection stack limit");
        bool map=n.type==1;
        // Large catalog walks have many short-lived snapshots. Bound total
        // table operations separately from the local translation string pool.
        auto& s=session(L);
        if((s.reflectionWork+=n.count+1)>8*MiB)stop(s,"reflection budget",L);
        lua_createtable(L,map?0:n.count,map?n.count/2:0);
        for(unsigned i=0;i<n.count;){
            if(map)push(L,edges[n.offset+i++]);
            push(L,edges[n.offset+i++]);
            if(map)lua_rawset(L,-3);else lua_rawseti(L,-2,int(i));
        }
        lua_setreadonly(L,-1,true);
    }else if(n.type==3)lua_pushboolean(L,n.offset!=0);
    else if(n.type==4)lua_pushstring(L,words[n.offset]);
    else if(n.type==5)lua_pushnumber(L,std::strtod(words[n.offset],nullptr));
    else typed(L,n.type,words[n.offset]);
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    bool list=op=="GetClasses",member=!list && op!="GetClass";
    int opts=list?2:3;
    uint64_t mask=~uint64_t(0);
    bool direct=false;
    if(!lua_isnoneornil(L,opts)){
        if(!lua_istable(L,opts) || lua_objlen(L,opts)>0)
            engineError(L,"Unable to cast %s to Dictionary",lua_istable(L,opts)?"Array":deviceValues::typeName(L,opts));
        lua_rawgetfield(L,opts,"Security");
        if(!lua_isnil(L,-1)){
            auto sec=capabilityValue(L,-1);
            if(!sec)engineError(L,"%s's Security field is expected to be type SecurityCapabilities",
                                member?"ReflectionMemberFilter":"ReflectionClassFilter");
            mask=0;
            int g=descriptorGroup("SecurityCapability");
            for(size_t j=0;j<std::size(capNames) && j<64;j++){
                int v=itemIndex(g,capNames[j]);
                if(v>=0 && v-typesDB[g].first<64 && ((sec->mask>>(v-typesDB[g].first))&1))mask|=uint64_t(1)<<j;
            }
        }
        lua_pop(L,1);
        if(member){
            lua_rawgetfield(L,opts,"ExcludeInherited");
            if(!lua_isnil(L,-1) && !lua_isboolean(L,-1))
                engineError(L,"ReflectionMemberFilter's ExcludeInherited field is expected to be type bool");
            direct=lua_toboolean(L,-1);
            lua_pop(L,1);
        }
    }
    if(list){
        lua_newtable(L);int n=0;
        for(const auto& cls:classes)if(allowed(cls.permit,mask)){
            push(L,cls.id);lua_rawseti(L,-2,++n);
        }
        lua_setreadonly(L,-1,true);
    }else{
        if(lua_isnoneornil(L,2))engineError(L,"Argument 2 missing or nil");
        string name=instanceStringArg(L,2);
        auto cls=std::find_if(std::begin(classes),std::end(classes),[&](auto& v){return name==v.name;});
        if(cls==std::end(classes) || !allowed(cls->permit,mask)){
            lua_pushnil(L);return scene::returned(L,call);
        }
        if(!member)push(L,cls->id);
        else{
            auto range=cls->kinds[op=="GetPropertiesOfClass"?0:op=="GetMethodsOfClass"?1:2];
            lua_newtable(L);int n=0;
            for(unsigned i=0;i<range.count;i++){
                auto& m=members[range.offset+i];
                if((!direct || m.direct) && (op=="GetMethodsOfClass" || allowed(m.permit,mask))){
                    push(L,m.id);lua_rawseti(L,-2,++n);
                }
            }
            lua_setreadonly(L,-1,true);
        }
    }
    resultTable(L,id,call,"metadata");return 1;
}
}
