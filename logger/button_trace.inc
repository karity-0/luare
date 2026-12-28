// Discovery is read-only. A replay chooses one signal in a fresh VM.
bool buttonAvailable(lua_State* L,int owner,string& label){
    auto& s=session(L);
    bool attached=false;
    int id=owner;
    for(int depth=0;id && depth<96;++depth){
        auto pos=s.tree.find(id);
        if(pos==s.tree.end() || pos->second.locked)return false;
        const auto& cls=s.classes.at(id);
        if(cls=="PlayerGui" || cls=="CoreGui" || cls=="Workspace")attached=true;
        lua_getref(L,pos->second.ref);
        lua_getref(L,object(L,-1)->fields);
        auto off=[&](const char* name){
            lua_rawgetfield(L,-1,name);
            bool disabled=lua_isboolean(L,-1) && !lua_toboolean(L,-1);
            lua_pop(L,1);
            return disabled;
        };
        bool blocked=off("Visible") || off("Enabled") || off("Interactable") || (id==owner && off("Active"));
        if(id==owner){
            lua_rawgetfield(L,-1,"Text");
            if(lua_type(L,-1)==LUA_TSTRING)label=string(bytes(L,-1).substr(0,160));
            lua_pop(L,1);
            if(label.empty())label=pos->second.name.substr(0,160);
        }
        lua_pop(L,2);
        if(blocked)return false;
        id=pos->second.parent;
    }
    return !id && attached;
}

bool offerButtonInput(Session& s,const char* phase){
    if(!s.uiHost || s.uiOffered || s.events>=19000)return false;
    lua_State* host=s.uiHost;
    std::vector<int> candidates;
    for(const auto& item:s.signalLabels){
        int signal=item.first;
        if(item.second!="Activated" && item.second!="MouseButton1Click")continue;
        auto found=s.signals.find(signal);
        if(found==s.signals.end() || !s.tree.count(found->second))continue;
        int owner=found->second;
        if(!isClass(s.classes.at(owner),"GuiButton"))continue;
        bool live=s.waitingSignals.count(signal)!=0;
        auto ids=s.ownedConnections.find(owner);
        if(ids!=s.ownedConnections.end())for(int id:ids->second){
            auto& c=s.connections.at(id);
            if(c.signal==signal && c.active && !c.cancelled){live=true;break;}
        }
        if(live)candidates.push_back(signal);
    }
    std::sort(candidates.begin(),candidates.end());
    string offers;
    int selected=0,count=0;
    for(int signal:candidates){
        int owner=s.signals.at(signal);
        string label;
        if(!buttonAvailable(host,owner,label))continue;
        if(count++)offers+=",";
        offers+=R"({"signal":)"+std::to_string(signal)+R"(,"owner":)"+std::to_string(owner)+
            R"(,"name":)"+quote(s.names.at(owner),true)+R"(,"event":)"+quote(s.signalLabels.at(signal),true)+
            R"(,"label":)"+quote(label,true)+"}";
        if(signal==s.uiChoice)selected=signal;
        if(count==16)break;
    }
    if(!count)return false;
    s.uiOffered=true;
    emit(host,"ui_choices","-- simulated input candidates",-1,
         R"(,"phase":)"+quote(phase,true)+R"(,"choices":[)"+offers+"]");
    if(!selected)return false;
    int owner=s.signals.at(selected);
    string event=s.signalLabels.at(selected);
    string action=s.names.at(owner)+"."+event;
    // Keep all synthetic arguments off the suspended script's stack.
    // The entry and its compiler can have left a large amount of dead
    // guest data. Reclaim it at the scheduler boundary, never in allocate().
    const auto before=s.heap;
    if(before>=32*MiB){
        lua_gc(host,LUA_GCCOLLECT,0);
        lua_gc(host,LUA_GCSETGOAL,125);
        lua_gc(host,LUA_GCSETSTEPMUL,400);
    }
    const auto after=s.heap;
    lua_State* sender=lua_newthread(host);
    lua_pushnil(sender);
    int args=0;
    if(event=="Activated"){
        virtualInput::inputObject(sender,"MouseButton1","Unknown","End","uiClick");
        lua_pushinteger(sender,1);
        args=2;
    }
    emit(sender,"ui_input","-- simulated "+action,-1,R"(,"signal":)"+std::to_string(selected)+
         R"(,"heap_before":)"+std::to_string(before)+R"(,"heap_after":)"+std::to_string(after));
    fireOwnedSignal(sender,owner,"-- "+action,selected,args);
    lua_pop(host,1);
    return true;
}
