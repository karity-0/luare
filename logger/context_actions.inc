// Context actions in a local session without a touch UI or physical input.
namespace contextActions {
bool handles(string_view k){
    for(auto name:{"BindAction","BindActionToInputTypes","BindActionAtPriority","GetBoundActionInfo",
        "GetAllBoundActionInfo","GetButton","GetCurrentLocalToolIcon","SetImage","SetTitle",
        "SetDescription","SetPosition","UnbindAction","UnbindAllActions"})if(k==name)return true;
    return false;
}
void release(lua_State* L,Session::BoundAction& action){
    lua_unref(L,action.inputs);
    lua_unref(L,action.callback);
    if(action.position)lua_unref(L,action.position);
}
void pushInfo(lua_State* L,const Session::BoundAction& action,int index){
    lua_createtable(L,0,7);
    lua_pushinteger(L,action.priority);lua_setfield(L,-2,"priorityLevel");
    lua_pushinteger(L,index);lua_setfield(L,-2,"stackOrder");
    if(action.touch){lua_pushboolean(L,true);lua_setfield(L,-2,"createTouchButton");}
    auto text=[&](const char* key,const string& value){
        if(value.empty())return;
        lua_pushlstring(L,value.data(),value.size());lua_setfield(L,-2,key);
    };
    text("image",action.image);text("description",action.description);text("title",action.title);
    lua_getref(L,action.inputs);
    int n=lua_objlen(L,-1);
    if(n){
        lua_createtable(L,n,0);
        for(int i=1;i<=n;++i){lua_rawgeti(L,-2,i);lua_rawseti(L,-2,i);}
        lua_setfield(L,-3,"inputTypes");
    }
    lua_pop(L,1);
}
int invoke(lua_State* L,int owner,string_view k,const string& call){
    auto& actions=session(L).boundActions;
    if(k=="GetAllBoundActionInfo"){
        lua_createtable(L,0,int(actions.size()));
        int index=0;
        for(const auto& a:actions){
            lua_pushlstring(L,a.name.data(),a.name.size());
            pushInfo(L,a,++index);
            lua_rawset(L,-3);
        }
        resultTable(L,owner,call,"actions");return 1;
    }
    if(k=="UnbindAllActions"){
        for(auto& a:actions)release(L,a);
        actions.clear();return scene::done(L,call);
    }
    if(k=="GetCurrentLocalToolIcon"){lua_pushliteral(L,"");return scene::returned(L,call);}
    auto require=[&](int i){if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);};
    require(2);
    string name=instanceStringArg(L,2);
    auto it=std::find_if(actions.begin(),actions.end(),[&](const auto& x){return x.name==name;});
    if(k=="GetBoundActionInfo"){
        if(it==actions.end())lua_newtable(L);
        else pushInfo(L,*it,int(it-actions.begin())+1);
        resultTable(L,owner,call,"action");return 1;
    }
    if(k=="GetButton"){lua_pushnil(L);return scene::returned(L,call);}
    if(k=="UnbindAction"){
        if(it!=actions.end()){release(L,*it);actions.erase(it);}
        return scene::done(L,call);
    }
    require(3);
    if(k.substr(0,3)=="Set"){
        if(k=="SetPosition"){
            auto v=uiValue(L,3);
            if(!v || v->kind!=UiKind::Size)
                engineError(L,"Unable to cast %s to UDim2",lua_type(L,3)==LUA_TNUMBER?"double":luaL_typename(L,3));
            if(it!=actions.end()){
                if(it->position)lua_unref(L,it->position);
                it->position=lua_ref(L,3);
            }
        }else if(it!=actions.end()){
            auto v=instanceStringArg(L,3);
            studioValues::charge(L,v.size());
            (k=="SetDescription"?it->description:k=="SetTitle"?it->title:it->image)=std::move(v);
        }
        return scene::done(L,call);
    }
    if(!lua_isfunction(L,3))engineError(L,"Unable to cast %s to Function",lua_isboolean(L,3)?"bool":luaL_typename(L,3));
    require(4);
    if(name.empty())engineError(L,"ContextActionService:BindAction called with an empty actionName");
    int priority=2000,first=5;
    if(k=="BindActionAtPriority"){
        require(5);
        if(auto item=enumHandle(L,5);item && item->group>=0)
            engineError(L,"Unable to cast %s to int",typesDB[item->group].name.data());
        double value=std::round(luaL_checknumber(L,5));
        priority=(value>=-2147483648. && value<=2147483647.)?int(value):(-2147483647-1);
        ++first;
    }
    int n=lua_gettop(L)-first+1;
    if(n>2048 || (it==actions.end() && actions.size()>=2048))stop(session(L),"action binding budget",L);
    for(int i=0;i<n;i++){
        if(lua_type(L,first+i)==LUA_TSTRING)continue;
        auto e=enumHandle(L,first+i);
        if(!e || e->item<0 || (e->group!=descriptorGroup("KeyCode") && e->group!=descriptorGroup("UserInputType") &&
            e->group!=descriptorGroup("PlayerActions")))
            engineError(L,"ContextActionService:BindAction called with an invalid hotkey (should be either Enum.KeyCode, Enum.UserInputType or string)");
    }
    studioValues::charge(L,name.size()+256+size_t(n)*32);
    lua_createtable(L,n,0);
    for(int i=0;i<n;i++){lua_pushvalue(L,first+i);lua_rawseti(L,-2,i+1);}
    Session::BoundAction a;
    a.name=std::move(name);a.priority=priority;
    a.touch=lua_type(L,4)==LUA_TNUMBER?lua_tonumber(L,4)!=0:lua_toboolean(L,4)!=0;
    a.callback=lua_ref(L,3);a.inputs=lua_ref(L,-1);lua_pop(L,1);
    if(it!=actions.end()){release(L,*it);actions.erase(it);}
    auto pos=std::upper_bound(actions.begin(),actions.end(),priority,[](int p,const auto& x){return p<x.priority;});
    actions.insert(pos,std::move(a));
    return scene::done(L,call);
}
} // namespace contextActions
