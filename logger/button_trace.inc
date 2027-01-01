// Discover visible signals afresh at each input boundary. Never reuse
// a menu snapshot after a callback has modified the instance tree.
bool buttonAvailable(lua_State* L,int owner,string& label,bool requireActive=true){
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
        bool blocked=off("Visible") || off("Enabled") || off("Interactable") || (requireActive && id==owner && off("Active"));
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
    if(!s.uiHost || s.uiOffered)return false;
    // A scheduled probe samples one existing scheduler boundary.
    // Do not advance the guest clock or synthesize a delayed callback.
    if(!s.uiIndex){
        if(s.inputAfterMs){
            if(s.now+1e-9 < double(s.inputAfterMs)/1000)return false;
            s.uiOffered=true;
        }else if(s.events>=19000)return false;
    }
    s.uiChoice=s.uiIndex<s.uiChoices.size()?s.uiChoices[s.uiIndex]:0;
    lua_State* host=s.uiHost;
    std::vector<int> candidates;
    const bool returned=!s.replay.enabled&&string_view(phase)=="returned";
    constexpr int closeId=2147483646;
    auto entry=s.uiEntry;
    auto hasClose=[&](){
        if(!returned||s.uiIndex||!entry||lua_gettop(entry)!=1||!lua_istable(entry,1)||!lua_checkstack(entry,2))return false;
        lua_rawgetfield(entry,1,"Close");
        bool ok=lua_isfunction(entry,-1)&&!lua_iscfunction(entry,-1);
        lua_pop(entry,1);
        return ok;
    };
    auto localChild=[&](int owner){
        auto children=s.children.find(owner);
        if(children!=s.children.end())for(int child:children->second)
            if(s.tree.at(child).local&&!s.tree.at(child).locked)return child;
        return 0;
    };
    for(const auto& item:s.signalLabels){
        int signal=item.first;
        bool idle=item.second=="Idled" && string_view(phase)=="returned" && !s.replay.enabled;
        bool hover=!s.replay.enabled&&(item.second=="MouseEnter"||item.second=="MouseLeave");
        bool pointer=hover||(!s.replay.enabled&&(item.second=="MouseButton1Down"||item.second=="MouseButton1Up"));
        const auto& event=item.second;
        bool input=returned&&(event=="InputBegan"||event=="InputChanged"||event=="InputEnded");
        bool focus=returned&&event=="FocusLost",frame=returned&&event=="RenderStepped";
        bool removed=returned&&event=="ChildRemoved";
        if(!idle&&!pointer&&!input&&!focus&&!frame&&!removed&&event!="Activated"&&event!="MouseButton1Click")continue;
        auto found=s.signals.find(signal);
        if(found==s.signals.end() || !s.tree.count(found->second))continue;
        int owner=found->second;
        const auto& cls=s.classes.at(owner);
        if(s.tree.at(owner).locked)continue;
        if(idle){if(owner!=s.localPlayerId)continue;}
        else if(input){if(cls!="UserInputService"&&!isClass(cls,"GuiObject"))continue;}
        else if(frame){if(cls!="RunService")continue;}
        else if(removed){if((cls!="CoreGui"&&cls!="PlayerGui")||!localChild(owner))continue;}
        else if(!isClass(cls,focus?"TextBox":hover?"GuiObject":"GuiButton"))continue;
        bool live=s.waitingSignals.count(signal)!=0;
        auto ids=s.ownedConnections.find(owner);
        if(ids!=s.ownedConnections.end())for(int id:ids->second){
            auto& c=s.connections.at(id);
            if(c.signal==signal && c.active && !c.cancelled){live=true;break;}
        }
        if(live)candidates.push_back(signal);
    }
    auto rank=[&](int id){
        auto& name=s.signalLabels.at(id);
        return name=="Activated"||name=="MouseButton1Click"||name=="Idled"?0:1;
    };
    std::sort(candidates.begin(),candidates.end(),[&](int a,int b){
        return std::make_pair(rank(a),a)<std::make_pair(rank(b),b);
    });
    string offers,ids;
    int selected=0,count=0;
    for(int signal:candidates){
        int owner=s.signals.at(signal);
        string label;
        if(s.signalLabels.at(signal)=="Idled")label="simulated idle · 120 s";
        else if(s.signalLabels.at(signal)=="RenderStepped")label="one simulated frame";
        else if(s.signalLabels.at(signal)=="ChildRemoved")label="notification only, child still attached";
        else if(s.classes.at(owner)=="UserInputService")label="simulated pointer";
        else if(!buttonAvailable(host,owner,label,s.signalLabels.at(signal).find("Input")!=0&&s.signalLabels.at(signal)!="FocusLost"))continue;
        if(count++){offers+=",";ids+=",";}
        ids+=std::to_string(signal);
        offers+=R"({"signal":)"+std::to_string(signal)+R"(,"owner":)"+std::to_string(owner)+
            R"(,"name":)"+quote(s.names.at(owner),true)+R"(,"event":)"+quote(s.signalLabels.at(signal),true)+
            R"(,"label":)"+quote(label,true)+"}";
        if(signal==s.uiChoice)selected=signal;
        if(count==16)break;
    }
    if(count<16&&hasClose()){
        if(count++)offers+=",";
        offers+=R"({"signal":2147483646,"owner":0,"name":"result","event":"Close","label":"returned table, no arguments"})";
        if(s.uiChoice==closeId)selected=closeId;
    }
    if(!count){
        // A follow-up is sampled once at the main return boundary. Never
        // poll every subsequent scheduler tick for a missing menu.
        if(s.uiIndex)s.uiOffered=true;
        return false;
    }
    if(s.replay.active){
        if(!s.uiMenus.empty())s.uiMenus+=",";
        s.uiMenus+="["+ids+"]";
    }
    s.uiOffered=true;
    if(!s.uiIndex)s.firstMenuTime=s.now;
    emit(host,"ui_choices","-- simulated input candidates",-1,
         R"(,"phase":)"+quote(phase,true)+
         (s.inputAfterMs?R"(,"virtual_time":)"+numberText(s.now):"")+
         R"(,"choices":[)"+offers+"]");
    if(!selected)return false;
    bool exported=selected==closeId;
    int owner=exported?0:s.signals.at(selected);
    string event=exported?"Close":s.signalLabels.at(selected);
    string action=exported?"result.Close":s.names.at(owner)+"."+event;
    // Keep all synthetic arguments off the suspended script's stack.
    // The entry and its compiler can have left a large amount of dead
    // guest data. Reclaim it at the scheduler boundary, never in allocate().
    const auto before=s.heap;
    if(before>=32*MiB)collectClientHeap(s);
    const auto after=s.heap;
    lua_State* sender=lua_newthread(host);
    lua_pushnil(sender);
    int args=0;
    if(event=="RenderStepped"){
        lua_pushnumber(sender,1./60);args=1;
    }else if(event=="ChildRemoved"){
        lua_getref(sender,s.tree.at(localChild(owner)).ref);args=1;
    }else if(event=="FocusLost"){
        lua_pushboolean(sender,true);
        virtualInput::inputObject(sender,"Keyboard","Return","End","uiReturn");args=2;
    }else if(event=="InputBegan"||event=="InputChanged"||event=="InputEnded"){
        virtualInput::inputObject(sender,event=="InputChanged"?"MouseMovement":"MouseButton1","Unknown",
            event=="InputBegan"?"Begin":event=="InputEnded"?"End":"Change",event);
        args=1;
        if(s.classes.at(owner)=="UserInputService"){lua_pushboolean(sender,false);args++;}
    }else if(event=="Idled"){
        lua_pushnumber(sender,120);
        args=1;
    }else if(event=="MouseEnter"||event=="MouseLeave"||event=="MouseButton1Down"||event=="MouseButton1Up"){
        lua_pushinteger(sender,0);
        lua_pushinteger(sender,0);
        args=2;
    }else if(event=="Activated"){
        virtualInput::inputObject(sender,"MouseButton1","Unknown","End","uiClick");
        lua_pushinteger(sender,1);
        args=2;
    }
    emit(sender,"ui_input","-- simulated "+action,-1,R"(,"signal":)"+std::to_string(selected)+
         R"(,"heap_before":)"+std::to_string(before)+R"(,"heap_after":)"+std::to_string(after));
    s.origins.restart(s.steps);
    s.boundary=s.steps;
    if(exported){
        // The returned table has not been serialized yet. Keep this trial's
        // synthetic connection separate from all real handles and signals.
        lua_rawgetfield(entry,1,"Close");
        s.connections.emplace(closeId,Connection{0,true,closeId,closeId,lua_ref(entry,-1),false});
        lua_pop(entry,1);
        int fire=++s.fires;
        emit(sender,"call","-- result.Close()",-1,",\"action\":\"Fire\",\"fire\":"+std::to_string(fire));
        invokeListeners(sender,fire,closeId,0,2,{closeId});
    }else fireOwnedSignal(sender,owner,"-- "+action,selected,args);
    lua_pop(host,1);
    ++s.uiIndex;
    if(s.uiIndex<s.uiChoices.size() || s.inspectNext)s.uiOffered=false;
    return true;
}
