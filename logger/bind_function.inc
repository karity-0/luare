// In-process BindableFunction value bridge. Walk raw keys only. Aliases in
// separate argument slots become independent values, cycles are invalid.
struct BindCopy {
    int budget=65536;
    size_t bytesLeft=16*1024*1024;
    std::unordered_set<const void*> path;
    void push(lua_State* L,int slot,unsigned depth=0){
        if(--budget<0 || depth>=96)luaL_error(L,"BindableFunction payload budget exceeded");
        luaL_checkstack(L,7,"BindableFunction bridge");
        switch(lua_type(L,slot)){
        case LUA_TTHREAD: lua_pushnil(L);return;
        case LUA_TBUFFER:{
            size_t size=0;
            const void* data=lua_tobuffer(L,slot,&size);
            if(size>bytesLeft)luaL_error(L,"BindableFunction buffer budget exceeded");
            bytesLeft-=size;
            auto out=lua_newbuffer(L,size);
            if(size)std::memcpy(out,data,size);
            return;
        }
        case LUA_TTABLE:break;
        default:lua_pushvalue(L,slot);return;
        }
        const void* identity=lua_topointer(L,slot);
        if(!path.insert(identity).second)engineError(L,"tables cannot be cyclic");
        int dest=lua_gettop(L)+1;
        lua_newtable(L);
        lua_rawgeti(L,slot,1);
        bool array=!lua_isnil(L,-1);
        lua_pop(L,1);
        if(array){
            for(int i=1;;++i){
                lua_rawgeti(L,slot,i);
                if(lua_isnil(L,-1)){lua_pop(L,1);break;}
                push(L,lua_gettop(L),depth+1);
                lua_rawseti(L,dest,i);
                lua_pop(L,1);
            }
        }else{
            for(int it=0;(it=lua_rawiter(L,slot,it))>=0;){
                const int value=lua_gettop(L);
                lua_pushvalue(L,-2);
                if(!lua_tostring(L,-1))engineError(L,"Invalid table key type used");
                push(L,value,depth+1);
                lua_rawset(L,dest);
                lua_pop(L,2);
            }
        }
        path.erase(identity);
    }
};
// The callable is on top, after receiver and arguments.
int invokeLocalCallback(lua_State* L,const string& code){
    auto& s=session(L);
    int count=lua_gettop(L)-2;
    constexpr int maxValues=LUAI_MAXCSTACK/2-2;
    if(count>maxValues)engineError(L,"Cannot create enough space in lua stack for bridging value");
    if(s.callbackDepth>=24)stop(s,"callback nesting budget",L);
    emit(L,"call",code);
    lua_State* child=lua_newthread(L);
    lua_singlestep(child,1);
    if(!lua_checkstack(child,count+4))stop(s,"callback stack budget",L);
    lua_xpush(L,child,count+2);
    BindCopy copy;
    for(int i=2;i<=count+1;++i){
        copy.push(L,i);
        lua_xpush(L,child,-1);
        lua_pop(L,1);
    }
    ++s.callbackDepth;
    s.recent={};
    int status=lua_resume(child,L,count);
    --s.callbackDepth;
    finishSchedulingSlice(s,child);
    if(status==LUA_YIELD){
        auto it=s.scheduled.find(child);
        if(it!=s.scheduled.end())removePending(L,it->second);
        luaL_error(L,"yielding BindableFunction callback is not supported");
    }
    if(status!=LUA_OK){
        if(!lua_gettop(child))luaL_error(L,"BindableFunction callback failed");
        lua_xpush(child,L,-1);
        lua_error(L);
    }
    const int results=lua_gettop(child);
    if(results>maxValues)engineError(L,"Cannot create enough space in lua stack for bridging value");
    lua_replace(L,1); // retain the thread until the last result has been copied
    lua_settop(L,1);
    luaL_checkstack(L,results+4,"BindableFunction results");
    for(int i=1;i<=results;++i){
        lua_xpush(child,L,i);
        copy.push(L,i+1);
        lua_replace(L,i+1);
    }
    return results;
}
int invokeBindableFunction(lua_State* L,const string& code){
    lua_getref(L,object(L,1)->fields);
    lua_getfield(L,-1,"OnInvoke");
    lua_remove(L,-2);
    if(!lua_isfunction(L,-1))luaL_error(L,"BindableFunction has no active callback");
    return invokeLocalCallback(L,code);
}
