// Each collection is owned by the trace. Membership queries never execute guest predicates.
namespace localCollections {
using Handle=Session::Collection;
bool handles(string_view key){
    return key=="CreateCollection" || key=="GetCollections" || key=="GetCollection";
}
Handle& checked(lua_State* L){
    auto value=collectionId(L,1);
    if(!value)luaL_typeerror(L,1,"CollectionHandle");
    auto& item=session(L).collections.at(*value);
    if(!item.ref)engineError(L,"Collection does not exist");
    return item;
}
std::vector<int> members(lua_State* L,Handle& item,bool live=false,bool reset=false){
    auto& s=session(L);
    if(!item.enabled)return {};
    auto matches=selectors::evaluate(L,item.root,item.query);
    if(s.collectionWork+matches.size()>1000000)stop(s,"collection membership budget",L);
    s.collectionWork+=matches.size();
    std::unordered_set<int> seen;
    matches.erase(std::remove_if(matches.begin(),matches.end(),[&](int id){return !seen.insert(id).second;}),matches.end());
    if(reset || (item.observed!=s.now && inModel(s,item.root))){
        item.current=seen;
        item.observed=s.now;
    }else{
        for(auto it=item.current.begin();it!=item.current.end();){
            if(seen.count(*it))++it;else it=item.current.erase(it);
        }
    }
    if(!live || !inModel(s,item.root))
        matches.erase(std::remove_if(matches.begin(),matches.end(),[&](int id){return !item.current.count(id);}),matches.end());
    return matches;
}
int invoke(lua_State* L,int id,string_view method,const string& call){
    auto& s=session(L);
    if(method=="CreateCollection"){
        auto query=instanceStringArg(L,2);
        if(query.find_first_not_of(" \t\n\r")==string::npos)engineError(L,"Expected at least one combinator or a filter");
        if(query.front()=='(')engineError(L,"Expected at least one filter");
        int root=0;
        if(lua_isnoneornil(L,3)){
            lua_getref(L,s.services.at("Workspace"));root=object(L,-1)->id;lua_pop(L,1);
        }else root=scene::instanceArg(L,3,"Instance");
        if(s.collections.size()>=256)stop(s,"collection limit",L);
        Handle item;
        item.root=root;
        item.query=std::move(query);
        members(L,item,false,true);
        int name=namedValue(L,call,"collection");
        *static_cast<int*>(lua_newuserdatatagged(L,sizeof(int),CollectionTag))=name;
        luaL_getmetatable(L,"KarityCollection");lua_setmetatable(L,-2);
        item.ref=lua_ref(L,-1);
        s.collections.emplace(name,std::move(item));
        return 1;
    }
    if(method=="GetCollection"){
        // Deprecated collection registry is distinct from query handles and tags.
        instanceStringArg(L,2);
        lua_newtable(L);resultTable(L,id,call,"legacyCollection");return 1;
    }
    if(lua_isnone(L,2))engineError(L,"Argument 1 missing or nil");
    auto target=object(L,2);
    if(!lua_isnil(L,2) && (!target || !s.tree.count(target->id)))engineError(L,"Unable to cast value to Object");
    lua_newtable(L);int pos=0;
    if(target)for(auto& pair:s.collections){
        auto& item=pair.second;
        if(!item.ref || !item.enabled)continue;
        auto ids=members(L,item,true);
        if(std::find(ids.begin(),ids.end(),target->id)==ids.end())continue;
        lua_getref(L,item.ref);lua_rawseti(L,-2,++pos);
    }
    resultTable(L,id,call,"collections");return 1;
}
int method(lua_State* L){
    auto& s=session(L);
    auto& item=checked(L);
    string name=lua_tostring(L,lua_upvalueindex(1));
    auto code=show(L,1)+":"+name+"("+arguments(L,2)+")";
    if(name=="Destroy"){
        lua_unref(L,item.ref);item.ref=0;item.current.clear();
        return scene::done(L,code);
    }
    auto ids=members(L,item);
    if(name=="GetCount"){lua_pushinteger(L,int(ids.size()));return scene::returned(L,code);}
    luaL_checktype(L,2,LUA_TFUNCTION);
    emit(L,"call",code);
    for(int id:ids){
        if(!item.ref || !item.enabled)break;
        if(s.tree.at(id).locked)continue;
        lua_pushvalue(L,2);lua_getref(L,s.tree.at(id).ref);
        lua_call(L,1,0);
    }
    return 0;
}
int read(lua_State* L){
    auto& item=checked(L);luaL_checktype(L,2,LUA_TSTRING);
    auto key=bytes(L,2);
    if(key=="Root")lua_getref(L,session(L).tree.at(item.root).ref);
    else if(key=="Query")lua_pushlstring(L,item.query.data(),item.query.size());
    else if(key=="Enabled")lua_pushboolean(L,item.enabled);
    else if(key=="Destroy" || key=="GetCount" || key=="ForEach")return valueMethod(L,"Collection",key,method,0);
    else engineError(L,"%s is not a valid member of CollectionHandle",lua_tostring(L,2));
    emit(L,"read","do local _ = "+access(L)+" end");return 1;
}
int write(lua_State* L){
    auto& item=checked(L);luaL_checktype(L,2,LUA_TSTRING);
    if(bytes(L,2)!="Enabled")engineError(L,"Collection.%s is read-only and cannot be written to",lua_tostring(L,2));
    luaL_checktype(L,3,LUA_TBOOLEAN);
    bool enabled=lua_toboolean(L,3);
    if(enabled!=item.enabled){
        item.enabled=enabled;
        if(enabled)members(L,item,false,true);else item.current.clear();
    }
    emit(L,"write",access(L)+" = "+show(L,3));return 0;
}
int text(lua_State* L){lua_pushliteral(L,"Collection");return 1;}
void setup(lua_State* L){
    luaL_newmetatable(L,"KarityCollection");
    bindValueSlot(L,"__index",read);bindValueSlot(L,"__newindex",write);bindValueSlot(L,"__tostring",text);
    lua_pushliteral(L,"CollectionHandle");lua_setfield(L,-2,"__type");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
}
}
