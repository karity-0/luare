// Validate a local event payload only. No transport, guest conversion
// hooks, remote callbacks, or engine-side effects are involved.
void checkEventArguments(lua_State* L,int first){
    const int top=lua_gettop(L);
    int remaining=65536;
    struct Frame { int slot,iter;bool array; };
    std::vector<Frame> path;
    std::unordered_set<const void*> open;
    auto enter=[&](int index){
        if(top>LUAI_MAXCSTACK-3)engineError(L,"Unable to make room on stack to bridge value");
        if(!open.insert(lua_topointer(L,index)).second)engineError(L,"tables cannot be cyclic");
        lua_rawgeti(L,index,1);bool array=!lua_isnil(L,-1);lua_pop(L,1);
        path.push_back({index,0,array});
    };
    for(int i=first;i<=top;++i){
        if(!lua_istable(L,i))continue;
        if(top<300)luaL_checkstack(L,306-top,"event data");
        enter(i);
        while(!path.empty()){
            auto& frame=path.back();
            frame.iter=lua_rawiter(L,frame.slot,frame.iter);
            if(frame.iter<0){
                open.erase(lua_topointer(L,frame.slot));
                path.pop_back();
                if(!path.empty())lua_pop(L,1);
                continue;
            }
            if(--remaining<0)luaL_error(L,"event data budget exceeded");
            const int key=lua_type(L,-2);
            if(!frame.array){
                if(key==LUA_TBOOLEAN)engineError(L,"Invalid table key type used");
                if(key!=LUA_TSTRING && key!=LUA_TNUMBER && top>LUAI_MAXCSTACK-4)
                    engineError(L,"Additional Luau stack reservation has failed");
            }
            if(top+int(path.size())>300)engineError(L,"Max lua stack size reached");
            if(lua_istable(L,-1)){
                lua_remove(L,-2);
                enter(lua_gettop(L));
            }else lua_pop(L,2);
        }
    }
}
