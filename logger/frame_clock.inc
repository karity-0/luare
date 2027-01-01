// Frame delivery follows virtual time while guest code is waiting. A permanent
// subscription on its own must not keep an otherwise finished trace alive.
namespace virtualFrame {
bool service(string_view op){
    for(auto k:{"GetPredictionStatus","SetPredictionMode","BindToRenderStep","UnbindFromRenderStep",
        "BindToAnimation","BindToSimulation","BindToAnimationParallel","BindToSimulationParallel"})if(op==k)return true;
    return false;
}
int phase(string_view label){
    int i=0;
    for(auto key:{"PreRender","RenderStepped","PreAnimation","PreSimulation","Stepped","PostSimulation","Heartbeat"}){
        if(label==key)return i;
        ++i;
    }
    return -1;
}
int binding(lua_State* L,int id,string_view k,const string& code){
    auto& s=session(L);
    bool render=k=="BindToRenderStep";
    int fn=render?4:2;
    if(k=="UnbindFromRenderStep"){
        auto name=instanceStringArg(L,2);
        auto it=s.renderBinds.find(name);
        if(it!=s.renderBinds.end()){disconnect(L,it->second);s.renderBinds.erase(it);}
        return scene::done(L,code);
    }
    if(k=="SetPredictionMode" || k=="GetPredictionStatus"){
        if(lua_isnone(L,2))animation::require(L,2);
        auto target=object(L,2);
        if(!lua_isnil(L,2) && (!target || !s.tree.count(target->id)))engineError(L,"Unable to cast value to Object");
        if(k=="GetPredictionStatus"){
            pushDefaultEnum(L,"PredictionStatus",target?"Authoritative":"None");return scene::returned(L,code);
        }
        animation::require(L,3);descriptorEnum(L,3,"PredictionMode","");
        return scene::done(L,code);
    }
    if(k.find("Parallel")!=string_view::npos)
        engineError(L,"Function RunService:%s can only be used inside scripts",string(k).c_str());
    animation::require(L,fn);
    if(!lua_isfunction(L,fn))
        engineError(L,"Unable to cast %s to Function",lua_isboolean(L,fn)?"bool":luaL_typename(L,fn));
    int every=1,priority=2000;
    string name;
    if(render)name=instanceStringArg(L,2);
    if(render || !lua_isnoneornil(L,4)){
        double n=std::round(luaL_checknumber(L,render?3:4));
        priority=n>=-2147483648. && n<=2147483647.?int(n):INT_MIN;
    }
    if(!render && !lua_isnoneornil(L,3)){
        auto index=descriptorEnum(L,3,"StepFrequency","");
        auto label=itemsDB[index].name;
        every=label=="Hz30"?2:label=="Hz15"?4:label=="Hz10"?6:label=="Hz5"?12:label=="Hz1"?60:1;
    }
    // StepFrequency is expressed in Hz. Recompute its frame stride on
    // slower replay clients, clamped to one delivery per virtual frame.
    every=std::max(1,every*s.frameHz/60);
    if(s.frameBinds.size()>=2048)stop(s,"frame callback budget",L);
    auto known=s.refs.find(lua_topointer(L,fn));
    int callback=known==s.refs.end()?0:known->second;
    auto label=makeObject(L,{},"connection");auto obj=object(L,-1);
    int connection=obj->id;
    luaL_getmetatable(L,"KarityConnection");lua_setmetatable(L,-2);
    lua_pushboolean(L,true);property(L,obj,"Connected",-1);lua_pop(L,1);
    // A private subscription key shares normal connection cancellation and callback metering.
    s.connections.emplace(connection,Connection{lua_ref(L,-1),true,-connection,callback,lua_ref(L,fn),false,++s.serial});
    s.ownedConnections[id].push_back(connection);
    s.frameBinds.push_back({render?0:k=="BindToAnimation"?2:3,priority,connection,every});
    if(render){
        auto found=s.renderBinds.find(name);
        if(found!=s.renderBinds.end())disconnect(L,found->second);
        s.renderBinds[name]=connection;
    }
    emit(L,"call",render?code:"local "+label+" = "+code,-1,
        ",\"action\":\"Connect\",\"callback_id\":"+std::to_string(callback)+",\"connection\":"+std::to_string(connection)+",\"active\":true");
    return render?0:1;
}
int tick(lua_State* L);
void request(lua_State* L,double until){
    auto& s=session(L);
    bool waiting=animation::waiting(s);
    if(waiting)until=std::max(until,s.now+s.frameTime());
    bool active=waiting || !s.input.pending.empty();
    if(!active)for(const auto& pair:s.tracks){
        if(pair.second.order && !s.tree.at(pair.first).locked){active=true;break;}
    }
    for(auto& entry:s.frameBinds)if(s.connections.at(entry.connection).active){active=true;break;}
    if(!active)for(int signal:s.frameSignals)if(signal){
        int owner=s.signals.at(signal);
        if(s.waitingSignals.count(signal)){active=true;break;}
        for(int listener:s.ownedConnections[owner]){
            const auto& conn=s.connections.at(listener);
            if(conn.signal==signal && conn.active){active=true;break;}
        }
        if(active)break;
    }
    if(!active)return;
    s.frameUntil=std::max(s.frameUntil,until);
    if(s.framePending || s.now+s.frameTime()>s.frameUntil+1e-9)return;
    if(s.frameTicks>=(s.longTimers?32768:8192))stop(s,"virtual frame budget",L);
    auto co=lua_newthread(L);
    lua_pushcfunction(co,tick,"RunService.Frame");
    enqueue(L,{co,lua_ref(L,-1),false,s.now,{}},s.now+s.frameTime(),true);
    lua_pop(L,1);
    s.framePending=true;
}
int tick(lua_State* L){
    auto& s=session(L);
    s.framePending=false;
    ++s.frameTicks;
    guestControls::flush(L);
    auto bindings=s.frameBinds;
    std::stable_sort(bindings.begin(),bindings.end(),[](const auto& a,const auto& b){return a.priority<b.priority;});
    for(int phase=0;phase<7;phase++){
        for(auto& b:bindings)if(b.phase==phase && s.frameTicks%b.every==0 && s.connections.at(b.connection).active){
            lua_pushnumber(L,s.frameTime()*b.every);
            invokeListeners(L,++s.fires,-b.connection,1,lua_gettop(L),{b.connection});
            lua_pop(L,1);
        }
        if(phase==3)animation::advance(L);
        int id=s.frameSignals[phase];if(!id)continue;
        auto owner=s.signals.at(id);
        int fire=++s.fires;
        int first=lua_gettop(L)+1;
        if(phase==4)lua_pushnumber(L,s.now);
        lua_pushnumber(L,s.frameTime());
        int count=phase==4?2:1;
        const auto listeners=s.ownedConnections[owner];
        deliverSignal(L,id,fire,count,first);
        invokeListeners(L,fire,id,count,first,listeners);
        lua_pop(L,count);
    }
    request(L,s.frameUntil);return 0;
}
}
