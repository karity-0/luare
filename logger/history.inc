// Keep a bounded, per-session output history. Do not stringify guest
// tables by invoking their metamethods, and never read host logs.
namespace history {
bool handles(string_view cls,string_view k){
    if(cls!="Logger" && cls!="LogService")return false;
    if(k=="GetLogHistory" || k=="ClearOutput")return cls=="LogService";
    return k=="GetLogger" || k=="Info" || k=="Warn" || k=="Error" || k=="Output" || k=="Log";
}
void record(lua_State* L,string_view message,string_view type){
    auto& s=session(L);
    auto& buffered=s.history;
    if(buffered.size()==256)buffered.pop_front();
#ifdef LOGGER_ISOLATED
    double stamp=s.timestampMs()/1000.;
#else
    double stamp=std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count()+s.now;
#endif
    buffered.push_back({string(message.substr(0,4096)),string(type),s.now,stamp});
}
void printed(lua_State* L,bool warning){
    string msg;
    for(int i=1;i<=lua_gettop(L) && msg.size()<4096;i++){
        if(i>1)msg+=' ';
        if(lua_type(L,i)==LUA_TSTRING)msg.append(stringData(L,i).substr(0,4096-msg.size()));
        else if(lua_type(L,i)==LUA_TNUMBER){
            lua_pushvalue(L,i);msg+=lua_tostring(L,-1);lua_pop(L,1);
        }else if(lua_isnil(L,i))msg+="nil";
        else if(lua_isboolean(L,i))msg+=lua_toboolean(L,i)?"true":"false";
        else if(auto e=enumHandle(L,i))msg+=enumLabel(*e);
        else if(auto o=object(L,i);o && session(L).tree.count(o->id))
            msg+=session(L).tree.at(o->id).name.substr(0,4096-msg.size());
        else msg+=luaL_typename(L,i);
    }
    record(L,msg,warning?"MessageWarning":"MessageOutput");
}
int read(lua_State* L,int id,const string& call){
    auto& s=session(L);
    lua_newtable(L);
    int i=0;
    for(auto& message:s.history){
        if(message.time>=s.now)continue;
        studioValues::charge(L,128+message.text.size());
        lua_createtable(L,0,3);
        lua_pushlstring(L,message.text.data(),message.text.size());lua_setfield(L,-2,"message");
        lua_pushnumber(L,message.timestamp);lua_setfield(L,-2,"timestamp");
        pushDefaultEnum(L,"MessageType",message.type);lua_setfield(L,-2,"messageType");
        lua_rawseti(L,-2,++i);
    }
    resultTable(L,id,call,"messages");return 1;
}
int logger(lua_State* L,int id,const string& call){
    auto& s=session(L);
    luaL_checkstring(L,2);
    string name(bytes(L,2));
    if(name.empty())engineError(L,"Logger name cannot be empty");
    if(name.find('.')!=string::npos)engineError(L,"Logger name cannot contain '.'");
    auto parent=s.loggerPaths.find(id);
    string full=parent==s.loggerPaths.end()?name:parent->second+"."+name;
    studioValues::charge(L,full.size()+32);
    auto it=s.loggerIds.find(full);
    if(it!=s.loggerIds.end()){
        lua_getref(L,s.tree.at(it->second).ref);return scene::returned(L,call);
    }
    string var=makeObject(L,{},"logger");
    Object* obj=object(L,-1);
    instance(L,obj,"Logger");
    int created=obj->id;
    s.loggerIds.emplace(full,created);
    s.loggerPaths.emplace(created,full);
    lua_pushlstring(L,full.data(),full.size());property(L,obj,"FullPath",-1);
    lua_pop(L,1);
    property(L,obj,"Name",2);
    emit(L,"call","local "+var+" = "+call);s.producers[created]=s.events;
    return 1;
}
int invoke(lua_State* L,int id,const string& cls,string_view k,const string& call){
    auto& s=session(L);
    if(k=="ClearOutput"){s.history.clear();return scene::done(L,call);}
    if(k=="GetLogHistory")return read(L,id,call);
    if(k=="GetLogger")return logger(L,id,call);
    if(lua_isnoneornil(L,2))engineError(L,"Argument 2 missing or nil");
    if(k=="Log" && lua_isnoneornil(L,3))engineError(L,"Argument 3 missing or nil");
    string_view type=k=="Log"?itemsDB[deviceValues::item(L,2,"MessageType")].name:
        k=="Error"?"MessageError":k=="Warn"?"MessageWarning":k=="Info"?"MessageInfo":"MessageOutput";
    int argument=k=="Log"?3:2;
    string message=instanceStringArg(L,argument);
    if(type=="MessageError" && cls=="LogService"){
        bool context=lua_istable(L,argument+1);
        emit(L,"call",call);
        lua_createtable(L,0,3);
        lua_pushlstring(L,message.data(),message.size());lua_setfield(L,-2,"message");
        if(context){BindCopy copy;copy.push(L,argument+1);}else lua_newtable(L);
        lua_setfield(L,-2,"context");
        lua_pushstring(L,lua_debugtrace(L));lua_setfield(L,-2,"stack");
        lua_error(L);
    }
    record(L,message,type);return scene::done(L,call);
}
}
