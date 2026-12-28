// Data only. Neither content identifiers nor spatial filters trigger host operations.
void pushContent(lua_State* L,string_view uri,int name,int resource=0) {
    if(uri.size()>MiB)luaL_error(L,"content URI too long");
    auto d=static_cast<ContentValue*>(lua_newuserdatatagged(L,sizeof(ContentValue)+uri.size(),55));
    *d={name,resource,uri.size()};
    if(!uri.empty())std::memcpy(d+1,uri.data(),uri.size());
    luaL_getmetatable(L,"KarityContent");lua_setmetatable(L,-2);
}
int makeContent(lua_State* L){
    string method=lua_tostring(L,lua_upvalueindex(1));
    auto expr="Content."+method+"("+arguments(L,1)+")";
    string uri;
    if(method=="fromUri"){
        uri=luaL_checkstring(L,1);
    }else if(method=="fromAssetId"){
        double n=std::round(luaL_checknumber(L,1));
        if(!std::isfinite(n))luaL_error(L,"Invalid id. Expected a finite value.");
        auto id=n>=-0x1p63 && n<0x1p63?static_cast<int64_t>(n):int64_t(0);
        uri="rbxassetid://"+std::to_string(id);
    }else{
        if(lua_gettop(L)!=1)engineError(L,"Invalid number of arguments.");
        if(lua_isnil(L,1))engineError(L,"Expected Object, got nil.");
        auto obj=object(L,1);
        auto& s=session(L);
        if(!obj || (!s.images.count(obj->id) && !s.meshes.count(obj->id)))
            luaL_typeerror(L,1,"Object");
        pushContent(L,{},namedValue(L,expr,"content"),obj->id);
        return 1;
    }
    pushContent(L,uri,namedValue(L,expr,"content"));
    return 1;
}
int contentRead(lua_State* L){
    auto d=contentValue(L,1);
    if(!d || lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected Content member");
    auto key=bytes(L,2);
    if(key=="Uri" && d->length)lua_pushlstring(L,d->uri().data(),d->length);
    else if(key=="Object" && d->resource>0)lua_getref(L,session(L).tree.at(d->resource).ref);
    else if(key=="Uri" || key=="Object")lua_pushnil(L);
    else if(key=="SourceType")pushDefaultEnum(L,"ContentSourceType",d->resource<0?"Opaque":d->resource?"Object":d->length?"Uri":"None");
    else luaL_error(L,"%s is not a valid member of Content",lua_tostring(L,2));
    return 1;
}
// Content exposes properties and static constructors only. A method call
// must reject the member before a property such as Uri is read as a function.
int contentMethod(lua_State* L){
    const char* member=lua_namecallatom(L,nullptr);
    luaL_error(L,"%s is not a valid member of Content",member?member:"");
}
int contentEqual(lua_State* L){
    auto a=contentValue(L,1),b=contentValue(L,2);
    lua_pushboolean(L,a && b && a->resource==b->resource && a->uri()==b->uri());
    return 1;
}
int contentText(lua_State* L){
    auto d=contentValue(L,1);
    if(!d)luaL_error(L,"expected Content");
    string s=d->resource<0?"Content{SourceType=Opaque}":d->resource?"Content{SourceType=Object, Object="+session(L).classes.at(d->resource)+"}":
        d->length?"Content{SourceType=Uri, Uri="+string(d->uri())+"}":"Content{SourceType=None}";
    lua_pushlstring(L,s.data(),s.size());
    return 1;
}

int queryNew(lua_State* L){
    bool overlap=lua_toboolean(L,lua_upvalueindex(1));
    auto& list=session(L).queries;
    if(list.size()>=4096)stop(session(L),"query settings budget",L);
    int name=namedValue(L,string(overlap?"OverlapParams":"RaycastParams")+".new("+arguments(L,1)+")",
        overlap?"overlapParams":"raycastParams");
    auto slot=list.size();
    list.emplace_back();
    *static_cast<QueryValue*>(lua_newuserdatatagged(L,sizeof(QueryValue),56))={name,slot,overlap};
    luaL_getmetatable(L,"KarityQuery");lua_setmetatable(L,-2);
    return 1;
}
int filterSlot(string_view key){
    if(key=="FilterDescendantsInstances")return 0;
    if(key=="ExcludeInstances")return 1;
    if(key=="IncludeInstances")return 2;
    return -1;
}
void appendFilter(lua_State* L,std::vector<int>& ids,int index){
    auto& s=session(L);
    auto append=[&](int at){
        auto obj=object(L,at);
        if(!obj || !s.tree.count(obj->id))luaL_error(L,"expected Instance in filter");
        if(ids.size()>=16384 || ++s.queryEntries>262144)stop(s,"query filter budget",L);
        ids.push_back(obj->id);
    };
    if(index==2 && !lua_istable(L,index)){append(index);return;}
    luaL_checktype(L,index,LUA_TTABLE);
    for(int i=1;;++i){
        lua_rawgeti(L,index,i);
        if(lua_isnil(L,-1)){lua_pop(L,1);break;}
        append(-1);lua_pop(L,1);
    }
}
int queryAdd(lua_State* L){
    auto d=queryValue(L,1);
    if(!d || lua_gettop(L)<2)luaL_error(L,"expected query and filter");
    appendFilter(L,session(L).queries.at(d->slot).lists[0],2);
    emit(L,"call",show(L,1)+":AddToFilter("+arguments(L,2)+")");
    return 0;
}
int queryMethod(lua_State* L){
    auto key=lua_namecallatom(L,nullptr);
    if(!key || string_view(key)!="AddToFilter")luaL_error(L,"unknown query method");
    return queryAdd(L);
}
int queryRead(lua_State* L){
    auto d=queryValue(L,1);
    if(!d || lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected query field");
    auto& s=session(L);
    auto& q=s.queries.at(d->slot);
    auto k=bytes(L,2);
    if(int slot=filterSlot(k);slot>=0){
        if(slot && !q.set[slot])lua_pushnil(L);
        else{
            const auto& list=q.lists[slot];
            lua_createtable(L,int(list.size()),0);
            int at=0;
            for(int id:list){
                lua_getref(L,s.tree.at(id).ref);
                lua_rawseti(L,-2,++at);
            }
        }
    }else if(k=="FilterType")pushDefaultEnum(L,"RaycastFilterType",q.include?"Include":"Exclude");
    else if(k=="BruteForceAllSlow")lua_pushboolean(L,q.brute);
    else if(k=="RespectCanCollide")lua_pushboolean(L,q.respect);
    else if(k=="CollisionGroup")lua_pushlstring(L,q.group.data(),q.group.size());
    else if(!d->overlap && k=="IgnoreWater")lua_pushboolean(L,q.water);
    else if(!d->overlap && k=="Margin")lua_pushnumber(L,q.radius);
    else if(!d->overlap && k=="SizeGradient")lua_pushnumber(L,q.gradient);
    else if(d->overlap && k=="MaxParts")lua_pushinteger(L,q.maxParts);
    else if(d->overlap && k=="Tolerance")lua_pushnumber(L,q.radius);
    else if(k=="AddToFilter")lua_pushcfunction(L,queryAdd,"AddToFilter");
    else luaL_error(L,"%s is not a valid member of %s",lua_tostring(L,2),d->type());
    return 1;
}
int queryWrite(lua_State* L){
    auto d=queryValue(L,1);
    if(!d || lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected query field");
    auto& q=session(L).queries.at(d->slot);
    auto k=bytes(L,2);
    string code=show(L,1)+"."+string(k)+" = "+show(L,3);
    if(int slot=filterSlot(k);slot>=0){
        q.lists[slot].clear();
        q.set[slot]=slot==0 || !lua_isnil(L,3);
        if(q.set[slot])appendFilter(L,q.lists[slot],3);
    }else if(k=="FilterType"){
        auto item=descriptorEnum(L,3,"RaycastFilterType","Exclude");
        q.include=itemsDB[item].name=="Include";
    }else if(k=="RespectCanCollide")q.respect=lua_toboolean(L,3);
    else if(k=="BruteForceAllSlow")q.brute=lua_toboolean(L,3);
    else if(k=="CollisionGroup"){
        size_t n=0;
        auto value=luaL_checklstring(L,3,&n);
        if(n>4096)luaL_error(L,"collision group too long");
        q.group.assign(value,n);
    }else if(!d->overlap && k=="IgnoreWater")q.water=lua_toboolean(L,3);
    else if(!d->overlap && k=="SizeGradient")q.gradient=float(luaL_checknumber(L,3));
    else if((!d->overlap && k=="Margin") || (d->overlap && k=="Tolerance")){
        float n=float(luaL_checknumber(L,3));
        if(!(n>=0) || (d->overlap && n>0.05f))luaL_error(L,"query distance out of range");
        q.radius=n;
    }else if(d->overlap && k=="MaxParts"){
        double n=std::trunc(lua_tonumber(L,3));
        q.maxParts=n>=INT32_MIN && n<=INT32_MAX?int32_t(n):INT32_MIN;
    }else luaL_error(L,"%s is not a valid member of %s",lua_tostring(L,2),d->type());
    emit(L,"write",code);
    return 0;
}
int queryEqual(lua_State* L){
    auto a=queryValue(L,1),b=queryValue(L,2);
    lua_pushboolean(L,a && b && a->overlap==b->overlap &&
        session(L).queries.at(a->slot)==session(L).queries.at(b->slot));
    return 1;
}
int queryText(lua_State* L){
    auto d=queryValue(L,1);
    if(!d)luaL_error(L,"expected query");
    auto& s=session(L);
    auto& q=s.queries.at(d->slot);
    auto boolean=[](bool x){return string(x?"true":"false");};
    auto real=[](float v){char t[48];std::snprintf(t,sizeof t,"%.9g",double(v));return string(t);};
    string text=d->overlap?"OverlapParams{MaxParts="+std::to_string(q.maxParts)+", Tolerance="+real(q.radius):
        "RaycastParams{IgnoreWater="+boolean(q.water)+", Margin="+real(q.radius)+", SizeGradient="+real(q.gradient);
    text+=", BruteForceAllSlow="+boolean(q.brute)+", RespectCanCollide="+boolean(q.respect)+
        ", CollisionGroup="+q.group+", FilterDescendantsInstances={";
    auto& list=q.lists[0];
    if(list.size()==1)text+=s.tree.at(list.front()).name;
    else if(!list.empty())text+=std::to_string(list.size())+" instances...";
    text+="}}";
    lua_pushlstring(L,text.data(),text.size());
    return 1;
}
void prepareQueryValues(lua_State* L){
    luaL_newmetatable(L,"KarityContent");
    lua_pushliteral(L,"Content");lua_setfield(L,-2,"__type");
    bindValueSlot(L,"__index",contentRead);
    bindValueSlot(L,"__namecall",contentMethod);
    lua_pushcfunction(L,contentText,"__tostring");lua_setfield(L,-2,"__tostring");
    lua_pushcfunction(L,contentEqual,"__eq");lua_setfield(L,-2,"__eq");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    lua_newtable(L);
    pushContent(L,{},0);lua_setfield(L,-2,"none");
    for(auto method:{"fromUri","fromAssetId","fromObject"}){
        lua_pushstring(L,method);lua_pushcclosure(L,makeContent,method,1);
        lua_setfield(L,-2,method);
    }
    lua_setreadonly(L,-1,true);lua_setglobal(L,"Content");
    luaL_newmetatable(L,"KarityQuery");
    for(auto [key,fn]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",queryRead},{"__newindex",queryWrite},{"__eq",queryEqual},{"__tostring",queryText},{"__namecall",queryMethod}}){
        bindValueSlot(L,key,fn);
    }
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    for(auto name:{"RaycastParams","OverlapParams"}){
        lua_newtable(L);
        lua_pushboolean(L,*name=='O');lua_pushcclosure(L,queryNew,"new",1);
        lua_setfield(L,-2,"new");
        lua_setreadonly(L,-1,true);lua_setglobal(L,name);
    }
}
