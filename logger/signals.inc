// Distinct signal values refer to one subscription list and wait queue.
int invokeObject(lua_State*,const char*);
void setSignalType(lua_State* L,int index,const string& key){
    auto obj=object(L,index);
    session(L).signalLabels[obj->id]=key;
    int pos=lua_absindex(L,index);
    luaL_getmetatable(L,"KaritySignal");lua_setmetatable(L,pos);
}
void copySignal(lua_State* L,const Object& src,bool legacy=false){
    auto out=static_cast<Object*>(lua_newuserdatatagged(L,sizeof(Object),ProxyTag));
    *out=src;out->legacySignal=legacy || src.legacySignal;
    luaL_getmetatable(L,"KaritySignal");lua_setmetatable(L,-2);
}
int signalEqual(lua_State* L){
    auto a=object(L,1),b=object(L,2);
    lua_pushboolean(L,a && b && a->id==b->id && a->legacySignal==b->legacySignal);
    return 1;
}
int signalLabel(lua_State* L){
    auto o=object(L,1);
    if(!o)luaL_typeerror(L,1,"RBXScriptSignal");
    auto& labels=session(L).signalLabels;
    auto pos=labels.find(o->id);
    auto text=pos==labels.end()?string("Connection"):"Signal "+pos->second;
    lua_pushlstring(L,text.data(),text.size());return 1;
}
int invokeSignalMethod(lua_State* L){
    auto obj=object(L,1);
    bool connection=lua_tointeger(L,lua_upvalueindex(2))!=0;
    auto& s=session(L);
    if(!obj || !(connection?s.connections.count(obj->id):s.signals.count(obj->id)))
        luaL_typeerror(L,1,connection?"RBXScriptConnection":"RBXScriptSignal");
    return invokeObject(L,lua_tostring(L,lua_upvalueindex(1)));
}
template<bool connection>int signalMember(lua_State* L){
    auto obj=object(L,1);
    auto& s=session(L);
    const char* type=connection?"RBXScriptConnection":"RBXScriptSignal";
    if(!obj || !(connection?s.connections.count(obj->id):s.signals.count(obj->id)))luaL_typeerror(L,1,type);
    luaL_checktype(L,2,LUA_TSTRING);
    auto raw=bytes(L,2);
    string key(raw.substr(0,raw.find(char(0))));
    if(connection && (key=="Connected" || key=="connected")){
        lua_pushboolean(L,s.connections.at(obj->id).active);
        emit(L,"read","do local _ = "+access(L)+" end");return 1;
    }
    if(key=="connect" || key=="connectParallel" || key=="wait" || key=="disconnect")key[0]-='a'-'A';
    if(connection?(key=="Disconnect"):(key=="Wait" || key=="Once" || key=="Connect" || key=="ConnectParallel"))
        return valueMethod(L,type,key,invokeSignalMethod,connection);
    engineError(L,"%s is not a valid member of %s",key.c_str(),type);
}
void prepareSignalTypes(lua_State* L){
    for(bool conn:{false,true}){
        luaL_newmetatable(L,conn?"KarityConnection":"KaritySignal");
        bindValueSlot(L,"__index",conn?signalMember<true>:signalMember<false>);
        bindValueSlot(L,"__tostring",signalLabel);
        if(!conn)bindValueSlot(L,"__eq",signalEqual);
        lua_pushstring(L,conn?"RBXScriptConnection":"RBXScriptSignal");lua_setfield(L,-2,"__type");
        lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
        lua_setreadonly(L,-1,true);lua_pop(L,1);
    }
}


// Signal registrations are inert until an explicit modeled delivery.
bool eventField(string_view name) {
    for (auto key:{"Changed","AttributeChanged","AncestryChanged","ChildAdded","ChildRemoved","DescendantAdded",
        "DescendantRemoving","Destroying","Activated","MouseButton1Click","InputBegan","InputEnded",
        "InputChanged","PlayerAdded","PlayerRemoving","CharacterAdded","CharacterRemoving",
        "Heartbeat","RenderStepped","Stepped","OnClientEvent","Event"})
        if(name==key) return true;
    return false;
}

void disconnect(lua_State* L,int id) {
    auto& state=session(L).connections.at(id);
    if (!state.active) return;
    state.active=false;
    lua_getref(L,state.ref);
    lua_pushboolean(L,false);
    property(L,object(L,-2),"Connected",-1);
    lua_pop(L,2);
}

void disconnectOwner(lua_State* L,int owner) {
    auto& s=session(L);
    auto it=s.ownedConnections.find(owner);
    if(it==s.ownedConnections.end()) return;
    for(int id:it->second) {
        if (!s.connections.at(id).active) continue;
        disconnect(L,id);
        emit(L,"disconnect","-- "+s.names.at(id)+" disconnected with owner",-1,
             ",\"action\":\"Destroy\",\"connection\":"+std::to_string(id));
    }
    s.ownedConnections.erase(it);
}

void resumeListener(lua_State* host,lua_State* child,int fire,int id,int count,bool queued){
    auto& s=session(host);
    auto connection=s.connections.at(id);
    lua_State* L=queued?child:host;
    auto thread=reinterpret_cast<uintptr_t>(lua_getthreaddata(child));
    const string name="callback"+std::to_string(connection.callback);
    const string meta=",\"fire\":"+std::to_string(fire)+",\"connection\":"+std::to_string(id)
        +",\"callback_id\":"+std::to_string(connection.callback)
        +",\"callback_thread\":"+std::to_string(thread);
    emit(L,"callback_begin","-- "+name+" begin",-1,meta+",\"action\":\"Invoke\",\"once\":"+
        (connection.once?"true":"false"));
    ++s.callbackDepth;
    s.recent={};
    int status=lua_resume(child,queued?nullptr:L,count);
    finishSchedulingSlice(s,child);
    --s.callbackDepth;
    if(status==LUA_YIELD) {
        emit(L,"callback_yield","-- "+name+(s.scheduled.count(child)?" waiting":" suspended"),-1,meta+(s.scheduled.count(child)?",\"waiting\":true":""));
    } else if(status!=LUA_OK) {
        string msg="non-string error";
        if(lua_gettop(child) && lua_type(child,-1)==LUA_TSTRING) msg=displayString(child,-1);
        emit(child,"callback_error","-- "+name+" error: "+msg,-1,meta);
    } else {
        emit(L,"callback_end","-- "+name+" finished",-1,meta);
    }
}

// Queue zero-argument notifications in reverse subscription order. A Wait
// shares that order with Connect and Once, but is claimed only once.
int queueNotification(lua_State* L,int owner,int signal,const string& code){
    auto& s=session(L);
    int fire=++s.fires;
    emit(L,"call",code,-1,",\"action\":\"Fire\",\"fire\":"+std::to_string(fire));
    if(s.tree.at(owner).locked)return 0;
    auto listeners=s.ownedConnections.find(owner);
    auto waiting=s.waitingSignals.find(signal);
    std::vector<std::pair<int,int>> order;
    if(listeners!=s.ownedConnections.end()){
        for(int id:listeners->second){
            auto& c=s.connections.at(id);
            if(c.signal==signal && c.active)order.emplace_back(c.registration,id);
        }
    }
    if(order.size()+s.jobs.size()>2048)stop(s,"pending task budget",L);
    if(waiting!=s.waitingSignals.end()){
        for(auto key:waiting->second)order.emplace_back(key.second,0);
        s.waitingSignals.erase(waiting);
    }
    std::sort(order.rbegin(),order.rend());
    for(auto [serial,id]:order){
        if(!id){
            Session::JobKey key{std::numeric_limits<double>::infinity(),serial};
            Job job=std::move(s.jobs.at(key));
            s.jobs.erase(key);
            s.scheduled.erase(job.co);
            if(lua_status(job.co)!=LUA_YIELD){releaseJob(L,job);continue;}
            job.fire=fire;
            enqueue(L,std::move(job),s.now);
            continue;
        }
        auto c=s.connections.at(id);
        if(c.once)disconnect(L,id);
        lua_State* child=lua_newthread(L);
        lua_singlestep(child,1);
        lua_getref(child,c.functionRef);
        Job job{child,lua_ref(L,-1),false,s.now,{},signal,fire};
        job.listener=id;
        lua_pop(L,1);
        enqueue(L,std::move(job),s.now);
    }
    return 0;
}

// Snapshot connections and claim suspended waiters before invoking guest code.
void invokeListeners(lua_State* L,int fire,int signalId,int count,int first,
                     const std::vector<int>& ids) {
    auto& s=session(L);
    for(int id:ids) {
        const auto connection=s.connections.at(id);
        if(!connection.active || connection.signal!=signalId) continue;
        if(s.callbackDepth>=24) stop(s,"callback nesting budget",L);
        if(connection.once) disconnect(L,id);
        lua_State* child=lua_newthread(L);
        lua_singlestep(child,1);
        if(!lua_checkstack(child,count+4)) stop(s,"callback stack budget",L);
        lua_getref(child,connection.functionRef);
        for(int i=0;i<count;++i) lua_xpush(L,child,i+first);
        if(s.deferredSignals){
            Job job{child,lua_ref(L,-1),false,s.now,{},signalId,fire};
            job.listener=id;
            enqueue(L,std::move(job),s.now);
        }else resumeListener(L,child,fire,id,count,false);
        lua_pop(L,1);
    }
}

void deliverTags(lua_State* L,const TagEvents& events){
    auto& s=session(L);
    for(auto [signal,item]:events){
        auto owner=s.signals.at(signal);
        const auto ids=s.ownedConnections[owner];
        if(ids.empty() && !s.waitingSignals.count(signal))continue;
        int fire=++s.fires;
        lua_getref(L,s.tree.at(item).ref);
        int index=lua_gettop(L);
        deliverSignal(L,signal,fire,1,index);
        invokeListeners(L,fire,signal,1,index,ids);
        lua_pop(L,1);
    }
}
int fireOwnedSignal(lua_State* L,int owner,const string& code,int signalId,int count) {
    auto& s=session(L);
    if (s.callbackDepth>=24) stop(s,"callback nesting budget",L);
    if (count>512) stop(s,"callback argument budget",L);
    const int fire=++s.fires;
    emit(L,"call",code,-1,",\"action\":\"Fire\",\"fire\":"+std::to_string(fire));
    if(!signalId || s.tree.at(owner).locked)return 0;
    deliverSignal(L,signalId,fire,count);
    const auto ids=s.ownedConnections[owner];
    invokeListeners(L,fire,signalId,count,2,ids);
    return 0;
}

int fireBindable(lua_State* L,int owner,const string& code) {
    auto& signals=session(L).bindableSignals;
    auto it=signals.find(owner);
    return fireOwnedSignal(L,owner,code,it==signals.end()?0:it->second,lua_gettop(L)-1);
}

int childSignal(Session& s,int parent,bool added) {
    auto it=s.childSignals.find({parent,added});
    return it==s.childSignals.end() || s.tree.at(parent).locked?0:it->second;
}

// For ClearAllChildren, snapshot listeners once. Only the first removal
// releases preexisting waiters. A listener may disconnect itself or its peers.
void recordChildren(lua_State* L,int parent,bool added,const std::vector<int>& children,const string& code) {
    auto& s=session(L);
    Sources inputs;
    if(parent)addProducer(s,inputs,parent);
    if(!added)for(int child:children)addProducer(s,inputs,child);
    int signal=childSignal(s,parent,added);
    if(!signal || children.empty()) {
        emit(L,"call",code,-1,originMeta(inputs));
        return;
    }
    int fire=++s.fires;
    const auto ids=s.ownedConnections[parent];
    emit(L,"call",code,-1,originMeta(inputs)+",\"action\":\"Change\",\"fire\":"+std::to_string(fire)+
         ",\"change\":"+(added?"\"ChildAdded\"":"\"ChildRemoved\""));
    bool first=true;
    for(int child:children) {
        lua_getref(L,s.tree.at(child).ref);
        int index=lua_gettop(L);
        if(first) deliverSignal(L,signal,fire,1,index);
        first=false;
        invokeListeners(L,fire,signal,1,index,ids);
        lua_pop(L,1);
    }
}

// Both assignment forms leave the field name at 2 and new value at 3.
// A named signal has no arguments. General Changed carries the name,
// except on modeled ValueBase objects where it carries the new Value.
void recordChange(lua_State* L,int owner,bool attribute,bool changed,const string& code,int oldParent,const Sources& inputs,bool method) {
    auto& s=session(L);
    const char* kind=(attribute || method)?"call":"write";
    // Record the committed mutation before any listener runs. Later uses
    // of the same proxy see its history, even across a callback boundary.
    Sources sources=inputs;
    addProducer(s,sources,owner);
    if(auto rhs=object(L,3))addProducer(s,sources,rhs->id);
    auto publish=[&](const string& meta){
        emit(L,kind,code,-1,originMeta(sources)+meta);
        if(changed)s.producers[owner]=s.events;
    };
    if(!changed || !s.tree.count(owner) || s.tree.at(owner).locked ||
       lua_type(L,2)!=LUA_TSTRING || (s.observers.empty() && s.changeSignals.empty() && s.childSignals.empty() && s.tagSignals.empty())) {
        publish({});
        return;
    }
    string key(bytes(L,2));
    int named=0,general=0;
    auto found=s.observers.find({owner,attribute,key});
    if(found!=s.observers.end()) {
        lua_getref(L,found->second);
        named=object(L,-1)->id;
        lua_pop(L,1);
    }
    int styled=0;
    if(!attribute){
        auto it=s.observers.find({owner,false,"styled:"+key});
        if(it!=s.observers.end()){
            lua_getref(L,it->second);styled=object(L,-1)->id;lua_pop(L,1);
        }
    }
    bool value=!attribute && isClass(s.classes.at(owner),"ValueBase");
    auto any=s.changeSignals.find({owner,attribute});
    if(any!=s.changeSignals.end() && (!value || key=="Value")) general=any->second;
    int parent=s.tree.at(owner).parent;
    bool moved=!attribute && key=="Parent" && oldParent!=parent;
    int removed=moved?childSignal(s,oldParent,false):0;
    int added=moved?childSignal(s,parent,true):0;
    TagEvents pending;
    if(moved && !s.tagSignals.empty() && inModel(s,oldParent)!=inModel(s,parent))
        collectTags(s,pending,owner,inModel(s,parent));
    if(!styled && !named && !general && !removed && !added && pending.empty()) {
        publish({});
        return;
    }
    int fire=++s.fires;
    publish(",\"action\":\"Change\",\"fire\":"+std::to_string(fire)+
         ",\"attribute\":"+(attribute?"true":"false"));
    const auto ids=s.ownedConnections[owner];
    const auto before=removed?s.ownedConnections[oldParent]:std::vector<int>{};
    const auto after=added?s.ownedConnections[parent]:std::vector<int>{};
    if(removed) deliverSignal(L,removed,fire,1,1);
    if(added) deliverSignal(L,added,fire,1,1);
    if(named) deliverSignal(L,named,fire,0);
    if(styled) deliverSignal(L,styled,fire,0);
    if(general) deliverSignal(L,general,fire,1,value?3:2);
    if(removed) invokeListeners(L,fire,removed,1,1,before);
    if(added) invokeListeners(L,fire,added,1,1,after);
    if(named) invokeListeners(L,fire,named,0,2,ids);
    if(styled) invokeListeners(L,fire,styled,0,2,ids);
    if(general) invokeListeners(L,fire,general,1,value?3:2,ids);
    deliverTags(L,pending);
}

int connectListener(lua_State* L,int owner,int id,string_view method,const string& code){
    auto& s=session(L);
    const int callback=s.refs.at(lua_topointer(L,2));
    auto label=makeObject(L,{},"connection");
    luaL_getmetatable(L,"KarityConnection");lua_setmetatable(L,-2);
    auto obj=object(L,-1);
    bool active=!s.tree.at(owner).locked;
    s.connections.emplace(obj->id,Connection{lua_ref(L,-1),active,id,callback,lua_ref(L,2),method=="Once",++s.serial});
    if (active) s.ownedConnections[owner].push_back(obj->id);
    lua_pushboolean(L,active);
    property(L,obj,"Connected",-1);
    lua_pop(L,1);
    emit(L,"call","local "+label+" = "+code,-1,
         ",\"action\":"+quote(method,true)+",\"callback_id\":"+std::to_string(callback)+
         ",\"connection\":"+std::to_string(obj->id)+",\"active\":"+(active?"true":"false"));
    return 1;
}
int signalCall(lua_State* L,int id,string_view method,const string& code) {
    auto& s=session(L);
    if(s.tree.count(id) && s.classes.at(id)=="CollectionService" &&
       (method=="GetInstanceAddedSignal" || method=="GetInstanceRemovedSignal")){
        bool added=method=="GetInstanceAddedSignal";
        auto tag=instanceStringArg(L,2);
        if(tag.empty())engineError(L,"Empty tag string provided to %s",string(method).c_str());
        auto key=std::make_pair(tag,added);
        auto it=s.tagSignals.find(key);
        if(it!=s.tagSignals.end()){
            lua_getref(L,it->second.second);
            copySignal(L,*object(L,-1));
            lua_remove(L,-2);
            emit(L,"call",code);
        }else{
            if(tag.size()>65536 || tag.size()+128>16*MiB-s.stateWork)stop(s,"tag signal budget",L);
            s.stateWork+=tag.size()+128;
            auto label=makeObject(L,{},added?"tagAdded":"tagRemoved");
            setSignalType(L,-1,tag+(added?"InstanceAdded":"InstanceRemoved"));
            int signal=object(L,-1)->id;
            s.signals[signal]=id;
            s.waitable.insert(signal);
            s.tagSignals.emplace(std::move(key),std::make_pair(signal,lua_ref(L,-1)));
            emit(L,"call","local "+label+" = "+code);
        }
        return 1;
    }
    if(method=="Fire" && s.classes.count(id) && s.classes.at(id)=="BindableEvent")
        return fireBindable(L,id,code);
    if (s.tree.count(id) && (method=="GetPropertyChangedSignal" || method=="GetStyledPropertyChangedSignal" || method=="GetAttributeChangedSignal")) {
        if(lua_type(L,2)!=LUA_TSTRING || lua_gettop(L)!=2) luaL_error(L,"expected a single name");
        const bool attribute=method=="GetAttributeChangedSignal";
        string name(lua_tostring(L,2));
        if(!attribute){
            const auto& cls=s.classes.at(id);
            if(catalog(classesDB,cls) && !declaresMember(cls,name,instanceProperties))
                engineError(L,"%s is not a valid property name.",name.c_str());
            auto alias=instanceAlias(cls,name);
            if(!alias.empty() && declaresMember(cls,alias,instanceProperties))name=alias;
            if(nonScriptable(cls,name))engineError(L,"%s is not a scriptable property.",name.c_str());
            checkPropertyAccess(L,cls,name);
        }
        if(method=="GetStyledPropertyChangedSignal")name="styled:"+name;
        auto key=std::make_tuple(id,attribute,name);
        auto it=s.observers.find(key);
        if(it!=s.observers.end()) {
            lua_getref(L,it->second);
            copySignal(L,*object(L,-1));
            emit(L,"call",code);
        } else {
            auto label=makeObject(L,{},"changedSignal");
            setSignalType(L,-1,name+"Changed");
            s.signals[object(L,-1)->id]=id;
            s.waitable.insert(object(L,-1)->id);
            s.observers.emplace(std::move(key),lua_ref(L,-1));
            emit(L,"call","local "+label+" = "+code);
        }
        return 1;
    }
    if (s.signals.count(id) && (method=="Connect" || method=="ConnectParallel" || method=="Once")) {
        if (!lua_isfunction(L,2)) luaL_error(L,"expected callback");
        return connectListener(L,s.signals.at(id),id,method,code);
    }
    if (s.connections.count(id) && method=="Disconnect") {
        // Destroy stops new notifications but does not retract queued ones.
        s.connections.at(id).cancelled=true;
        disconnect(L,id);
        emit(L,"call",code,-1,",\"action\":\"Disconnect\",\"connection\":"+std::to_string(id));
        return 0;
    }
    return -1;
}
