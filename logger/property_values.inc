// Defaults are captured before the guest or a ChildAdded listener can write
// to an instance. They are shared by class, never copied from the clone source.
namespace propertyValues {
void remember(lua_State* L,Object* obj,const string& cls){
    auto& defaults=session(L).propertyDefaults;
    if(defaults.count(cls) || !catalog(classesDB,cls))return;
    lua_getref(L,obj->fields);
    lua_clonetable(L,-1);
    lua_pushlightuserdata(L,&nilMarker);lua_setfield(L,-2,"Parent");
    defaults.emplace(cls,lua_ref(L,-1));lua_pop(L,2);
}
bool method(string_view key){
    return key=="GetStyled" || key=="ResetPropertyToDefault" || key=="IsPropertyModified";
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call,const Sources& inputs){
    luaL_checktype(L,2,LUA_TSTRING);
    auto& s=session(L);
    auto field=bytes(L,2);
    bool styled=op=="GetStyled";
    auto spelling=string(field.substr(0,256));
    if(styled && !lua_isnoneornil(L,3)){
        luaL_checktype(L,3,LUA_TSTRING);
        if(!isClass(cls,"GuiObject") || bytes(L,3).empty())
            engineError(L,"GetStyled(): Selectors are not supported on class %s",cls.c_str());
        engineError(L,"GetStyled: Instance has no active styles, cannot resolve selector '%s'",lua_tostring(L,3));
    }
    auto gate=propertyGate(cls,field);
    if(!declaresMember(cls,field,instanceProperties) || nonScriptable(cls,field) ||
       (gate && gate->read && string_view(gate->read)=="RobloxEngine")){
        if(styled)engineError(L,"GetStyled(): No such property named `%s`",spelling.c_str());
        engineError(L,"Invalid argument to %s(): Class %s has no property named `%s`",string(op).c_str(),cls.c_str(),spelling.c_str());
    }
    auto rule=propertyRule(cls,field);
    const bool reset=op=="ResetPropertyToDefault";
    if(!styled && !reset && rule && rule->readOnly)
        engineError(L,"Invalid argument to %s(): %s.%s is read-only",string(op).c_str(),cls.c_str(),spelling.c_str());
    if(gate){
        const char* required=gate->read ? gate->read : (reset ? gate->write : nullptr);
        if(required){
            if(styled)engineError(L,"The current thread cannot call GetStyled() on '%s' (lacking capability %s)",spelling.c_str(),required);
            engineError(L,"The current thread cannot call %s() on %s.%s (lacking capability %s)",string(op).c_str(),cls.c_str(),spelling.c_str(),required);
        }
    }
    if(reset && rule && rule->readOnly)
        engineError(L,"Invalid argument to %s(): %s.%s is read-only",string(op).c_str(),cls.c_str(),spelling.c_str());
    lua_settop(L,2);
    if(styled){
        lua_getref(L,object(L,1)->fields);
        lua_pushvalue(L,2);lua_rawget(L,-2);
        if(lua_isnil(L,-1)){
            // Computed fields follow their regular read path in an unstyled tree.
            lua_settop(L,2);return readField(L);
        }
        if(lua_tolightuserdata(L,-1)==&nilMarker || object(L,-1))lua_pushnil(L);
        if(auto d=descriptor(L,-1);d && !d->tween){
            auto copy=*d;copy.name=namedValue(L,call,"font");pushDescriptor(L,copy);return 1;
        }
        return studioValues::scalar(L,call,inputs);
    }
    auto def=s.propertyDefaults.find(cls);
    if(def!=s.propertyDefaults.end()){
        lua_getref(L,def->second);
        lua_pushvalue(L,2);lua_rawget(L,-2);lua_remove(L,-2);
    }else lua_pushnil(L);
    bool observed=observedDefaults::fill(L,cls,field);
    if(lua_isnil(L,3)){
        // Only use a known class default. Do not change the receiver on
        // an unknown field. The generic external dispatch remains observable.
        lua_pop(L,1);
        return -1;
    }
    if(lua_tolightuserdata(L,3)==&nilMarker){lua_pushnil(L);lua_replace(L,3);}
    if(op=="ResetPropertyToDefault"){
        // Use the regular setter to update cached geometry, tree and listeners.
        return assignField(L,false);
    }
    lua_getref(L,object(L,1)->fields);
    lua_pushvalue(L,2);lua_rawget(L,-2);
    if(lua_isnil(L,-1) && !observed){lua_settop(L,2);return -1;}
    bool changed=!lua_isnil(L,-1) && changedValue(L);
    lua_settop(L,2);lua_pushboolean(L,changed);
    return studioValues::scalar(L,call,inputs);
}
int linkTarget(lua_State* L,int child,int& priority){
    auto& s=session(L);
    lua_getref(L,s.tree.at(child).ref);
    lua_getref(L,object(L,-1)->fields);
    lua_rawgetfield(L,-1,"Priority");priority=lua_tointeger(L,-1);lua_pop(L,1);
    lua_rawgetfield(L,-1,"StyleSheet");
    auto obj=object(L,-1);
    int id=obj && s.tree.count(obj->id) && s.classes.at(obj->id)=="StyleSheet"?obj->id:0;
    lua_pop(L,3);
    return id;
}
std::vector<int> bases(lua_State* L,int id){
    auto& s=session(L);
    auto& links=s.children[id];
    studioValues::charge(L,64+links.size()*32);
    std::vector<std::pair<int,int>> entries;
    for(int child:links){
        if(s.classes.at(child)!="StyleDerive")continue;
        int priority=0;
        if(int target=linkTarget(L,child,priority))entries.emplace_back(priority,target);
    }
    std::stable_sort(entries.begin(),entries.end(),[](auto& a,auto& b){return a.first<b.first;});
    std::vector<int> result;
    for(auto& entry:entries)result.push_back(entry.second);
    return result;
}
int sheets(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="GetDerives")return scene::list(L,id,call,bases(L,id));
    luaL_checktype(L,2,LUA_TTABLE);
    int count=lua_objlen(L,2);
    if(count>1024)stop(s,"style sheet budget",L);
    std::vector<int> targets;
    for(int i=1;i<=count;++i){
        lua_rawgeti(L,2,i);
        auto obj=object(L,-1);
        if(!obj || !s.tree.count(obj->id))luaL_error(L,"expected StyleSheet");
        if(s.classes.at(obj->id)!="StyleSheet")
            engineError(L,"Expected StyleSheet at index %d, got %s",i-1,s.classes.at(obj->id).c_str());
        targets.push_back(obj->id);lua_pop(L,1);
    }
    auto pending=targets;
    std::set<int> seen;
    while(!pending.empty()){
        int next=pending.back();pending.pop_back();
        if(next==id)engineError(L,"Call to SetDerives creates a circular derive loop. Ignoring");
        if(!seen.insert(next).second)continue;
        for(int target:bases(L,next))pending.push_back(target);
    }
    std::vector<int> old;
    for(int child:s.children[id])if(s.classes.at(child)=="StyleDerive")old.push_back(child);
    studioValues::charge(L,old.size()*(s.children[id].size()+1)+targets.size()*256);
    for(int child:old){
        attach(L,child,0);
        lua_getref(L,s.tree.at(child).ref);
        lua_pushlightuserdata(L,&nilMarker);property(L,object(L,-2),"Parent",-1);
        lua_pop(L,2);
    }
    int index=0;
    for(int target:targets){
        makeObject(L,{},"derive");
        auto obj=object(L,-1);
        instance(L,obj,"StyleDerive",1);localInstance(L,obj);
        string label="Derive from "+s.tree.at(target).name;
        studioValues::charge(L,label.size());
        s.tree.at(obj->id).name=label;
        lua_pushlstring(L,label.data(),label.size());property(L,obj,"Name",-1);lua_pop(L,1);
        lua_getref(L,s.tree.at(target).ref);property(L,obj,"StyleSheet",-1);lua_pop(L,1);
        lua_pushinteger(L,index++);property(L,obj,"Priority",-1);lua_pop(L,1);
        lua_pop(L,1);
    }
    return scene::done(L,call);
}
}
