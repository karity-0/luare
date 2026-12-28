// Local value only. Private field tables follow their userdata via weak keys.
constexpr const char* catalogStorage="KarityCatalogStorage";
struct CatalogField {
    const char* key;
    const char* group=nullptr;
    const char* initial=nullptr;
};
constexpr CatalogField catalogFields[]={
    {"SearchKeyword"},{"MinPrice"},{"MaxPrice"},{"CategoryFilter","CatalogCategoryFilter","None"},
    {"SortType","CatalogSortType","Relevance"},{"SortAggregation","CatalogSortAggregation","AllTime"},
    {"SalesTypeFilter","SalesTypeFilter","All"},{"CreatorName"},{"Limit"},{"CreatorId"},
    {"CreatorType","CreatorTypeFilter","All"},{"BundleTypes","BundleType"},
    {"AssetTypes","AvatarAssetType"},{"IncludeOffSale"}
};
void catalogState(lua_State* L,int index){
    lua_getfield(L,LUA_REGISTRYINDEX,catalogStorage);
    lua_pushvalue(L,index);
    lua_rawget(L,-2);
    lua_remove(L,-2);
    if(!lua_istable(L,-1))luaL_error(L,"expected CatalogSearchParams");
}
int catalogNew(lua_State* L){
    int name=namedValue(L,"CatalogSearchParams.new("+arguments(L,1)+")","catalogParams");
    *static_cast<CatalogParams*>(lua_newuserdatatagged(L,sizeof(CatalogParams),54))={name};
    luaL_getmetatable(L,"KarityCatalogParams");
    lua_setmetatable(L,-2);
    lua_getfield(L,LUA_REGISTRYINDEX,catalogStorage);
    lua_pushvalue(L,-2);
    lua_createtable(L,0,int(std::size(catalogFields)));
    for(auto& f:catalogFields){
        string_view key=f.key;
        if(f.initial)pushDefaultEnum(L,f.group,f.initial);
        else if(f.group){lua_newtable(L);lua_setreadonly(L,-1,true);}
        else if(key=="SearchKeyword" || key=="CreatorName")lua_pushliteral(L,"");
        else if(key=="IncludeOffSale")lua_pushboolean(L,false);
        else lua_pushinteger(L,key=="Limit"?30:key=="MaxPrice"?INT32_MAX:0);
        lua_setfield(L,-2,f.key);
    }
    lua_rawset(L,-3);
    lua_pop(L,1);
    return 1;
}
const CatalogField& catalogMember(lua_State* L){
    luaL_checktype(L,2,LUA_TSTRING);
    auto key=bytes(L,2);
    for(auto& f:catalogFields)if(key==f.key)return f;
    luaL_error(L,"unknown CatalogSearchParams member");
}
// Both filter groups fit in a 64-bit set. Preserve the first occurrence
// for display and enumeration, but compare by membership.
uint64_t catalogBit(lua_State* L,int group){
    auto e=enumHandle(L,-1);
    if(!e || e->group!=group || e->item<0)luaL_error(L,"expected matching filter enum item");
    int bit=e->item-typesDB[group].first;
    if(bit<0 || bit>=64)luaL_error(L,"unsupported filter item");
    return uint64_t(1)<<bit;
}
void catalogList(lua_State* L,const CatalogField& f){
    luaL_checktype(L,3,LUA_TTABLE);
    int group=descriptorGroup(f.group),count=0;
    uint64_t seen=0;
    lua_newtable(L);
    for(int i=1;;i++){
        lua_rawgeti(L,3,i);
        if(lua_isnil(L,-1)){lua_pop(L,1);break;}
        if(i>4096)stop(session(L),"catalog filter budget",L);
        auto bit=catalogBit(L,group);
        if(seen&bit)lua_pop(L,1);
        else lua_rawseti(L,-2,++count);
        seen|=bit;
    }
}
int catalogRead(lua_State* L){
    auto& f=catalogMember(L);
    catalogState(L,1);
    lua_getfield(L,-1,f.key);
    if(lua_istable(L,-1)){
        int n=lua_objlen(L,-1);
        lua_createtable(L,n,0);
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,-2,i);
            lua_rawseti(L,-2,i);
        }
        lua_setreadonly(L,-1,true);
    }
    return 1;
}
int catalogEqual(lua_State* L){
    if(!catalogParams(L,1) || !catalogParams(L,2)){lua_pushboolean(L,false);return 1;}
    catalogState(L,1);
    catalogState(L,2);
    bool same=true;
    for(auto& f:catalogFields){
        lua_getfield(L,-2,f.key);
        lua_getfield(L,-2,f.key);
        if(f.group && !f.initial){
            int group=descriptorGroup(f.group);
            auto mask=[&](int index){
                uint64_t bits=0;
                int count=lua_objlen(L,index);
                for(int i=1;i<=count;i++){
                    lua_rawgeti(L,index,i);
                    bits|=catalogBit(L,group);
                    lua_pop(L,1);
                }
                return bits;
            };
            same=mask(-2)==mask(-1);
        }else same=lua_rawequal(L,-2,-1);
        lua_pop(L,2);
        if(!same)break;
    }
    lua_pushboolean(L,same);
    return 1;
}
int catalogString(lua_State* L){
    catalogState(L,1);
    string text="CatalogSearchParams{";
    for(auto& f:catalogFields){
        string_view key=f.key;
        lua_getfield(L,-1,f.key);
        if((key=="MinPrice" && lua_tonumber(L,-1)==0) ||
           (key=="CreatorId" && lua_tonumber(L,-1)<=0) ||
           (key=="MaxPrice" && lua_tonumber(L,-1)==INT32_MAX)){
            lua_pop(L,1);
            continue;
        }
        if(key!="SearchKeyword")text+=", ";
        text+=f.key;
        text+='=';
        if(f.initial)text+=itemsDB[enumHandle(L,-1)->item].name;
        else if(f.group){
            int n=lua_objlen(L,-1);
            for(int i=1;i<=n;i++){
                lua_rawgeti(L,-1,i);
                if(i>1)text+=',';
                text+=std::to_string(itemsDB[enumHandle(L,-1)->item].value);
                lua_pop(L,1);
            }
        }else if(lua_isboolean(L,-1))text+=lua_toboolean(L,-1)?"true":"false";
        else if(lua_type(L,-1)==LUA_TNUMBER)text+=std::to_string(int64_t(lua_tonumber(L,-1)));
        else text+=bytes(L,-1);
        lua_pop(L,1);
    }
    text+='}';
    lua_pushlstring(L,text.data(),text.size());
    return 1;
}
int catalogWrite(lua_State* L){
    auto& f=catalogMember(L);
    string_view key=f.key;
    catalogState(L,1);
    if(f.initial){
        descriptorEnum(L,3,f.group,f.initial);
        lua_pushvalue(L,3);
    }else if(f.group){
        catalogList(L,f);
    }else if(key=="SearchKeyword" || key=="CreatorName"){
        lua_pushvalue(L,3);
        if(!lua_isstring(L,-1))luaL_error(L,"expected string");
        (void)bytes(L,-1);
    }else if(key=="IncludeOffSale")lua_pushboolean(L,lua_toboolean(L,3));
    else{
        double value=std::trunc(luaL_checknumber(L,3));
        if(key=="CreatorId"){
            lua_pushnumber(L,value>=-0x1p63 && value<0x1p63?value:-0x1p63);
        }else lua_pushinteger(L,value>=INT32_MIN && value<=INT32_MAX?int(value):INT32_MIN);
    }
    lua_setfield(L,-2,f.key);
    emit(L,"write",show(L,1)+"."+f.key+" = "+show(L,3));
    return 0;
}
void prepareCatalogParams(lua_State* L){
    lua_newtable(L);
    lua_newtable(L);
    lua_pushliteral(L,"k");lua_setfield(L,-2,"__mode");
    lua_setmetatable(L,-2);
    lua_setfield(L,LUA_REGISTRYINDEX,catalogStorage);
    luaL_newmetatable(L,"KarityCatalogParams");
    for(auto [key,fn]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",catalogRead},{"__newindex",catalogWrite},{"__eq",catalogEqual},{"__tostring",catalogString}}){
        bindValueSlot(L,key,fn);
    }
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    lua_newtable(L);
    lua_pushcfunction(L,catalogNew,"new");
    session(L).builtinNames.emplace(lua_topointer(L,-1),"CatalogSearchParams.new");
    lua_setfield(L,-2,"new");
    lua_setreadonly(L,-1,true);
    lua_setglobal(L,"CatalogSearchParams");
}
