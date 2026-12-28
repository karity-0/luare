// Capability sets are immutable data. They never change host permissions.
// No Roblox script capabilities are granted to a standalone logger thread.
namespace capabilitySets {
uint64_t collect(lua_State* L,int first,bool allowSet){
    int group=descriptorGroup("SecurityCapability");
    const auto& type=typesDB[group];
    if(type.count>64)luaL_error(L,"unsupported capability catalog size");
    if(allowSet && first<=lua_gettop(L))
        if(auto v=capabilityValue(L,first))return v->mask;
    uint64_t mask=0;
    for(int i=first;i<=lua_gettop(L);++i){
        auto item=enumHandle(L,i);
        if(!item || item->item<0)engineError(L,"Invalid value for enum 'SecurityCapability'");
        if(item->group!=group)
            engineError(L,"Invalid type '%s' for enum 'SecurityCapability'",typesDB[item->group].name.data());
        mask|=uint64_t(1)<<(item->item-type.first);
    }
    return mask;
}
int push(lua_State* L,uint64_t bits,const string& expr){
    int id=namedValue(L,expr,"capabilities");
    *static_cast<CapabilityValue*>(lua_newuserdatatagged(L,sizeof(CapabilityValue),58))={bits,id};
    luaL_getmetatable(L,"KarityCapabilities");lua_setmetatable(L,-2);return 1;
}
int create(lua_State* L){return push(L,collect(L,1,false),"SecurityCapabilities.new("+arguments(L,1)+")");}
int current(lua_State* L){return push(L,0,"SecurityCapabilities.fromCurrent()");}
int apply(lua_State* L,string_view op){
    auto self=capabilityValue(L,1);
    if(!self)luaL_typeerror(L,1,"SecurityCapabilities");
    if(op!="Add" && op!="Remove" && op!="Contains")luaL_error(L,"unknown SecurityCapabilities method");
    auto bits=collect(L,2,true);
    string expr=show(L,1)+":"+string(op)+"("+arguments(L,2)+")";
    if(op=="Contains"){
        lua_pushboolean(L,(self->mask&bits)==bits);
        emit(L,"call",expr);rememberResult(L,expr,true);return 1;
    }
    return push(L,op=="Add"?self->mask|bits:self->mask&~bits,expr);
}
int extracted(lua_State* L){return apply(L,lua_tostring(L,lua_upvalueindex(1)));}
int call(lua_State* L){
    const char* key=lua_namecallatom(L,nullptr);return apply(L,key?key:"");
}
int read(lua_State* L){
    luaL_checktype(L,2,LUA_TSTRING);
    auto k=bytes(L,2);
    if(k=="Add" || k=="Remove" || k=="Contains")return valueMethod(L,"SecurityCapabilities",k,extracted,0);
    luaL_error(L,"unknown SecurityCapabilities member");
}
int equal(lua_State* L){
    auto a=capabilityValue(L,1),b=capabilityValue(L,2);
    lua_pushboolean(L,a && b && a->mask==b->mask);return 1;
}
int display(lua_State* L){
    const auto& type=typesDB[descriptorGroup("SecurityCapability")];
    auto mask=capabilityValue(L,1)->mask;
    string text;
    for(int i=0;i<type.count && i<64;++i)if((mask>>i)&1){
        if(!text.empty())text+=" | ";
        text+=itemsDB[type.first+i].name;
    }
    lua_pushlstring(L,text.data(),text.size());return 1;
}
void prepare(lua_State* L){
    luaL_newmetatable(L,"KarityCapabilities");
    bindValueSlot(L,"__index",read);bindValueSlot(L,"__namecall",call);
    bindValueSlot(L,"__eq",equal);bindValueSlot(L,"__tostring",display);
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    lua_newtable(L);
    for(auto [key,f]:std::initializer_list<std::pair<const char*,lua_CFunction>>{{"new",create},{"fromCurrent",current}}){
        lua_pushcfunction(L,f,key);session(L).builtinNames.emplace(lua_topointer(L,-1),string("SecurityCapabilities.")+key);
        lua_setfield(L,-2,key);
    }
    lua_setreadonly(L,-1,true);lua_setglobal(L,"SecurityCapabilities");
}
} // namespace capabilitySets
