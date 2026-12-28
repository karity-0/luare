// One VM, shared by its coroutines. Weak-key handles point to private nodes.
// Nodes store other nodes, never handles, so self-references remain collectible.
// Slot 1 holds entries, slot 2 a revision for reentrant updates.
namespace sharedTables {
constexpr const char* storage="KaritySharedStorage";
int node(lua_State* L,int idx,bool writing=false){
    if(!sharedValue(L,idx))luaL_typeerror(L,idx,"SharedTable");
    idx=lua_absindex(L,idx);
    lua_getfield(L,LUA_REGISTRYINDEX,storage);
    lua_pushvalue(L,idx);lua_rawget(L,-2);lua_remove(L,-2);
    if(!lua_istable(L,-1))luaL_error(L,"missing SharedTable state");
    if(writing && lua_getreadonly(L,-1))engineError(L,"SharedTable is frozen");
    return lua_gettop(L);
}
int makeNode(lua_State* L){
    lua_createtable(L,2,0);
    lua_newtable(L);lua_rawseti(L,-2,1);
    lua_pushnumber(L,0);lua_rawseti(L,-2,2);
    return lua_gettop(L);
}
int handle(lua_State* L,int n,int name){
    *static_cast<SharedValue*>(lua_newuserdatatagged(L,sizeof(SharedValue),57))={name};
    luaL_getmetatable(L,"KarityShared");lua_setmetatable(L,-2);
    lua_getfield(L,LUA_REGISTRYINDEX,storage);
    lua_pushvalue(L,-2);lua_pushvalue(L,n);lua_rawset(L,-3);lua_pop(L,1);
    return 1;
}
void key(lua_State* L,int i){
    if(lua_type(L,i)==LUA_TSTRING)return;
    if(lua_type(L,i)!=LUA_TNUMBER)luaL_error(L,"SharedTable keys can only be strings or numbers.");
    double k=lua_tonumber(L,i);
    if(!(k>=0 && k<=4294967295. && k==std::floor(k)))luaL_error(L,"Numeric SharedTable keys must be nonnegative integers less than 2^32");
}
double revision(lua_State* L,int n){
    lua_rawgeti(L,n,2);double r=lua_tonumber(L,-1);lua_pop(L,1);return r;
}
void changed(lua_State* L,int n){
    lua_pushnumber(L,revision(L,n)+1);lua_rawseti(L,n,2);
}
void copyBuffer(lua_State* L,int i){
    size_t len=0;
    auto data=lua_tobuffer(L,i,&len);
    auto dst=lua_newbuffer(L,len);
    if(len)std::memcpy(dst,data,len);
}
void store(lua_State* L,int i,int& remaining,int depth=0){
    i=lua_absindex(L,i);
    if(--remaining<0 || depth>48)luaL_error(L,"SharedTable conversion limit exceeded");
    luaL_checkstack(L,12,"SharedTable conversion");
    if(lua_istable(L,i)){
        int n=makeNode(L);
        lua_rawgeti(L,n,1);
        for(int p=0;(p=lua_rawiter(L,i,p))>=0;){
            key(L,-2);
            lua_pushvalue(L,-2);store(L,-2,remaining,depth+1);
            lua_rawset(L,n+1);lua_pop(L,2);
        }
        lua_pop(L,1);
    }else if(sharedValue(L,i))node(L,i);
    else if(lua_isbuffer(L,i))copyBuffer(L,i);
    else if(auto d=descriptor(L,i);d && !d->tween)pushDescriptor(L,*d);
    else if(auto u=uiValue(L,i);u && u->kind==UiKind::PathPoint)pushUI(L,*u,u->nameIndex);
    else if(capabilityValue(L,i))lua_pushvalue(L,i);
    else if(lua_isfunction(L,i))engineError(L,"Functions can not be stored in a SharedTable");
    else if(lua_isthread(L,i))lua_pushnil(L);
    else if(auto e=enumHandle(L,i)){
        if(e->item>=0)lua_pushvalue(L,i);else lua_pushnil(L);
    }else if(object(L,i))engineError(L,"Instances can not be stored in a SharedTable");
    else if(lua_type(L,i)==LUA_TNUMBER || lua_type(L,i)==LUA_TSTRING || lua_isnil(L,i) ||
            lua_isboolean(L,i) || vec(L,i) || shortVector(L,i) || (engine(L,i) && engine(L,i)->kind!=Date) || geometryValue(L,i) ||
            descriptor(L,i) || sequenceValue(L,i) || uiValue(L,i))lua_pushvalue(L,i);
    else luaL_error(L,"unsupported SharedTable value");
}
int copy(lua_State* L,int src,int memo,bool deep,bool freeze,int& remaining,int depth=0){
    luaL_checkstack(L,14,"SharedTable clone");
    lua_pushvalue(L,src);lua_rawget(L,memo);
    if(lua_istable(L,-1))return lua_gettop(L);
    lua_pop(L,1);
    if(depth>48)luaL_error(L,"SharedTable clone depth exceeded");
    int n=makeNode(L);
    lua_pushvalue(L,src);lua_pushvalue(L,n);lua_rawset(L,memo);
    lua_rawgeti(L,n,1);lua_rawgeti(L,src,1);
    for(int p=0;(p=lua_rawiter(L,n+2,p))>=0;){
        if(--remaining<0)luaL_error(L,"SharedTable clone limit exceeded");
        if(deep && lua_istable(L,-1)){
            copy(L,n+4,memo,true,freeze,remaining,depth+1);
            lua_remove(L,-2);
        }
        lua_rawset(L,n+1);
    }
    lua_pop(L,2);
    if(freeze)lua_setreadonly(L,n,true);
    return n;
}
int create(lua_State* L){
    const bool init=lua_gettop(L)>0;
    if(init)luaL_checktype(L,1,LUA_TTABLE);
    string expr="SharedTable.new("+arguments(L,1)+")";
    int count=65536;
    if(init)store(L,1,count);else makeNode(L);
    return handle(L,lua_gettop(L),namedValue(L,expr,"sharedTable"));
}
template<bool freeze>int clone(lua_State* L){
    if(lua_gettop(L)>1)luaL_checktype(L,2,LUA_TBOOLEAN);
    bool deep=lua_toboolean(L,2);
    string expr=string("SharedTable.")+(freeze?"cloneAndFreeze(":"clone(")+arguments(L,1)+")";
    int src=node(L,1),remaining=65536;
    lua_newtable(L);
    int n=copy(L,src,lua_gettop(L),deep,freeze,remaining);
    return handle(L,n,namedValue(L,expr,"sharedTable"));
}
int size(lua_State* L){
    int n=node(L,1),count=0;
    lua_rawgeti(L,n,1);
    for(int p=0;(p=lua_rawiter(L,n+1,p))>=0;){
        lua_pop(L,2);++count;
    }
    lua_pushinteger(L,count);return 1;
}
int frozen(lua_State* L){
    int n=node(L,1);lua_pushboolean(L,lua_getreadonly(L,n));return 1;
}
int clear(lua_State* L){
    int n=node(L,1,true);
    lua_newtable(L);lua_rawseti(L,n,1);changed(L,n);
    emit(L,"call","SharedTable.clear("+show(L,1)+")");
    return 0;
}
int equal(lua_State* L){
    int a=node(L,1),b=node(L,2);
    lua_pushboolean(L,lua_rawequal(L,a,b));return 1;
}
bool privateCopy(lua_State* L,int i){
    auto u=uiValue(L,i);
    auto d=descriptor(L,i);
    return lua_istable(L,i) || lua_isbuffer(L,i) ||
        (u && u->kind==UiKind::PathPoint) || (d && !d->tween);
}
int expose(lua_State* L,const string& expr){
    if(lua_istable(L,-1))return handle(L,lua_gettop(L),namedValue(L,expr,"sharedEntry"));
    if(lua_isbuffer(L,-1))copyBuffer(L,-1);
    else if(auto d=descriptor(L,-1);d && !d->tween){
        auto copy=*d;
        copy.name=namedValue(L,expr,"font");
        pushDescriptor(L,copy);
    }else if(auto u=uiValue(L,-1);u && u->kind==UiKind::PathPoint){
        pushUI(L,*u,namedValue(L,expr,"point"));
    }
    return 1;
}
int read(lua_State* L){
    key(L,2);int n=node(L,1);
    string expr=show(L,1)+"["+show(L,2)+"]";
    lua_rawgeti(L,n,1);lua_pushvalue(L,2);lua_rawget(L,-2);
    if(!lua_istable(L,-1)){
        emit(L,"read","do local _ = "+expr+" end");
        rememberResult(L,expr);
    }
    return expose(L,expr);
}
int write(lua_State* L){
    key(L,2);int n=node(L,1,true),remaining=65536;
    lua_rawgeti(L,n,1);lua_pushvalue(L,2);store(L,3,remaining);
    lua_rawset(L,n+1);changed(L,n);
    emit(L,"write",show(L,1)+"["+show(L,2)+"] = "+show(L,3));return 0;
}
int iterateNext(lua_State* L){
    lua_settop(L,2);lua_pushvalue(L,lua_upvalueindex(1));lua_pushvalue(L,2);
    if(!lua_next(L,3))return 0;
    if(privateCopy(L,5)){
        lua_pushvalue(L,lua_upvalueindex(2));
        string expr=show(L,6)+"["+show(L,4)+"]";
        lua_pop(L,1);
        expose(L,expr);lua_remove(L,5);
    }
    return 2;
}
int iterate(lua_State* L){
    int n=node(L,1);lua_rawgeti(L,n,1);
    lua_clonetable(L,-1);lua_pushvalue(L,1);lua_pushcclosure(L,iterateNext,nullptr,2);
    return 1;
}
int increment(lua_State* L){
    if(lua_type(L,3)!=LUA_TNUMBER)engineError(L,"Variant cast failed");
    key(L,2);
    int n=node(L,1,true);lua_rawgeti(L,n,1);
    lua_pushvalue(L,2);lua_rawget(L,n+1);
    if(lua_type(L,-1)!=LUA_TNUMBER)
        engineError(L,"Unable to increment the value for key \"%s\" because it %s.",lua_tostring(L,2),
            lua_isnil(L,-1)?"does not exist in the SharedTable":"is not a number value");
    double old=lua_tonumber(L,-1);
    lua_pushvalue(L,2);lua_pushnumber(L,old+lua_tonumber(L,3));lua_rawset(L,n+1);
    changed(L,n);
    string expr="SharedTable.increment("+show(L,1)+", "+show(L,2)+", "+show(L,3)+")";
    emit(L,"call",expr);rememberResult(L,expr,true);return 1;
}
int update(lua_State* L){
    luaL_checktype(L,3,LUA_TFUNCTION);key(L,2);
    string expr="SharedTable.update("+arguments(L,1)+")";
    int n=node(L,1,true);
    for(int retry=0;retry<128;++retry){
        lua_settop(L,n);
        double before=revision(L,n);
        lua_rawgeti(L,n,1);lua_pushvalue(L,2);lua_rawget(L,n+1);
        lua_pushvalue(L,3);lua_pushvalue(L,n+2);
        if(privateCopy(L,-1)){
            expose(L,show(L,1)+"["+show(L,2)+"]");lua_remove(L,-2);
        }
        lua_call(L,1,1);
        if(revision(L,n)!=before)continue;
        int remaining=65536;
        lua_pushvalue(L,2);store(L,-2,remaining);
        lua_rawset(L,n+1);changed(L,n);
        emit(L,"call",expr);
        return 0;
    }
    luaL_error(L,"SharedTable update retry limit exceeded");
}
void prepare(lua_State* L){
    lua_newtable(L);lua_newtable(L);
    lua_pushliteral(L,"k");lua_setfield(L,-2,"__mode");
    lua_setmetatable(L,-2);lua_setfield(L,LUA_REGISTRYINDEX,storage);
    luaL_newmetatable(L,"KarityShared");
    for(auto [k,f]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",read},{"__newindex",write},{"__eq",equal},{"__iter",iterate}})bindValueSlot(L,k,f);
    lua_pushliteral(L,"SharedTable");lua_setfield(L,-2,"__type");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    lua_newtable(L);
    for(auto [k,f]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"new",create},{"clone",clone<false>},{"cloneAndFreeze",clone<true>},{"clear",clear},
        {"size",size},{"isFrozen",frozen},{"increment",increment},{"update",update}}){
        lua_pushcfunction(L,f,k);session(L).builtinNames.emplace(lua_topointer(L,-1),string("SharedTable.")+k);
        lua_setfield(L,-2,k);
    }
    lua_setreadonly(L,-1,true);lua_setglobal(L,"SharedTable");
}
} // namespace sharedTables
