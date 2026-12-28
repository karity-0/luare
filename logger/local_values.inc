namespace localValues {
int waypointNew(lua_State* L){
    Waypoint p{};
    if(lua_gettop(L)){
        auto v=checked(L,1);
        if(v.dims!=3)luaL_error(L,"expected Vector3");
        std::copy_n(v.v,3,p.pos);
    }
    int group=descriptorGroup("PathWaypointAction");
    p.action=itemIndex(group,"Walk");
    if(auto e=enumHandle(L,2)){
        if(e->group!=group || e->item<0)luaL_error(L,"PathWaypoint.new second argument must be PathWaypointAction");
        p.action=e->item;
    }
    auto expr="PathWaypoint.new("+arguments(L,1)+")";
    const char* label=luaL_optlstring(L,3,"",&p.len);
    p.name=namedValue(L,expr,"waypoint");
    auto out=static_cast<Waypoint*>(lua_newuserdatatagged(L,sizeof p+p.len,61));
    *out=p;
    if(p.len)std::memcpy(out+1,label,p.len);
    luaL_getmetatable(L,"KarityWaypoint");lua_setmetatable(L,-2);
    return 1;
}
int waypointRead(lua_State* L){
    auto p=waypoint(L,1);
    auto k=bytes(L,2);
    if(k=="Action")pushEnum(L,descriptorGroup("PathWaypointAction"),p->action);
    else if(k=="Label")lua_pushlstring(L,p->label(),p->len);
    else if(k=="Position")return vectorResult(L,{p->pos[0],p->pos[1],p->pos[2]},show(L,1)+".Position");
    else luaL_error(L,"%s is not a valid member of PathWaypoint",luaL_checkstring(L,2));
    return 1;
}
int waypointWrite(lua_State* L){
    luaL_error(L,"%s member of PathWaypoint is read-only and cannot be assigned to",luaL_checkstring(L,2));
}
int waypointText(lua_State* L){
    auto p=waypoint(L,1);
    string out="{";
    char buf[LUAI_MAXNUM2STR];
    for(int i=0;i<3;i++){
        if(i)out+=", ";
        auto end=luai_num2str(buf,p->pos[i]);
        out.append(buf,end);
    }
    out+="}, "+string(itemsDB[p->action].name)+", ";
    out.append(p->label(),p->len);
    lua_pushlstring(L,out.data(),out.size());
    return 1;
}
int waypointEqual(lua_State* L){
    auto a=waypoint(L,1),b=waypoint(L,2);
    lua_pushboolean(L,a && b && a->action==b->action && std::equal(a->pos,a->pos+3,b->pos) &&
        a->len==b->len && !std::memcmp(a->label(),b->label(),a->len));
    return 1;
}
int webNew(lua_State* L){
    int name=namedValue(L,"WebViewParams.new("+arguments(L,1)+")","params");
    *static_cast<int*>(lua_newuserdatatagged(L,sizeof(int),62))=name;
    luaL_getmetatable(L,"KarityWebParams");lua_setmetatable(L,-2);
    return 1;
}
int webRead(lua_State* L){
    if(bytes(L,2)!="Title")luaL_error(L,"'%s' is not a valid member of WebViewParams",luaL_checkstring(L,2));
    lua_pushvalue(L,1);
    lua_rawget(L,lua_upvalueindex(1));
    return 1;
}
int webWrite(lua_State* L){
    if(bytes(L,2)!="Title")luaL_error(L,"%s is not a valid member of WebViewParams",luaL_checkstring(L,2));
    if(!lua_isnil(L,3))luaL_checkstring(L,3);
    lua_pushvalue(L,1);lua_pushvalue(L,3);
    lua_rawset(L,lua_upvalueindex(1));
    emit(L,"write",show(L,1)+".Title = "+show(L,3));
    return 0;
}
int webEqual(lua_State* L){
    for(int i=1;i<3;i++){lua_pushvalue(L,i);lua_rawget(L,lua_upvalueindex(1));}
    lua_pushboolean(L,lua_rawequal(L,-1,-2));return 1;
}
int webText(lua_State* L){lua_pushliteral(L,"WebViewParams");return 1;}
void prepare(lua_State* L){
    auto seal=[&](const char* lib,lua_CFunction create){
        lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
        lua_setreadonly(L,-1,true);lua_pop(L,1);
        lua_newtable(L);
        lua_pushcfunction(L,create,"new");
        session(L).builtinNames.emplace(lua_topointer(L,-1),string(lib)+".new");
        lua_setfield(L,-2,"new");
        lua_setreadonly(L,-1,true);lua_setglobal(L,lib);
    };
    luaL_newmetatable(L,"KarityWaypoint");
    bindValueSlot(L,"__index",waypointRead);
    bindValueSlot(L,"__newindex",waypointWrite);
    bindValueSlot(L,"__eq",waypointEqual);
    bindValueSlot(L,"__tostring",waypointText);
    seal("PathWaypoint",waypointNew);
    // Value storage only. A WebViewParams never opens a host view.
    lua_newtable(L);
    int values=lua_gettop(L);
    lua_newtable(L);
    lua_pushliteral(L,"k");lua_setfield(L,-2,"__mode");lua_setmetatable(L,values);
    luaL_newmetatable(L,"KarityWebParams");
    lua_pushvalue(L,values);bindValueSlot(L,"__index",webRead,1);
    lua_pushvalue(L,values);bindValueSlot(L,"__newindex",webWrite,1);
    lua_pushvalue(L,values);bindValueSlot(L,"__eq",webEqual,1);
    bindValueSlot(L,"__tostring",webText);
    seal("WebViewParams",webNew);
    lua_pop(L,1);
    lua_newtable(L);lua_setreadonly(L,-1,true);lua_setglobal(L,"AdReward");
}
}
