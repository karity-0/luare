// A detached RemoteFunction uses a local callback in Studio. An attached
// remote has no peer here: preserve the wait, never issue a network request.
namespace localRemote {
constexpr int maxValues=LUAI_MAXCSTACK/2-8;
int finish(lua_State* L,int){
    int n=lua_gettop(L);
    if(n>maxValues)engineError(L,"Cannot create enough space in lua stack for bridging value");
    BindCopy copy;
    for(int i=1;i<=n;++i){
        copy.push(L,i);
        lua_replace(L,i);
    }
    return n;
}
int enter(lua_State* L){
    return lua_callyieldable(L,lua_gettop(L)-1,LUA_MULTRET);
}
int start(lua_State* L,lua_State* child,int fn){
    auto& s=session(L);
    if(s.callbackDepth>=24)stop(s,"callback nesting budget",L);
    int count=lua_gettop(child);
    lua_xpush(L,child,fn);
    lua_insert(child,1);
    lua_pushcclosurek(child,enter,"remoteCallback",0,finish);
    lua_insert(child,1);
    ++s.callbackDepth;
    s.recent={};
    int status=lua_resume(child,L,count+1);
    --s.callbackDepth;
    finishSchedulingSlice(s,child);
    return status;
}
int invoke(lua_State* L,int id,bool client,const string& call){
    auto& s=session(L);
    if(client)offlineCalls::player(L,2);
    int first=client?3:2,top=lua_gettop(L);
    checkEventArguments(L,first);
    bool attached=inModel(s,id);
    if(attached && client)engineError(L,"InvokeClient can only be called from the server");
    if(!lua_isyieldable(L) || s.scheduled.count(L))luaL_error(L,"cannot wait here");
    emit(L,"call",call,-1,attached?R"(,"external":true,"operation":"InvokeServer","delivery":"not_sent")":R"(,"delivery":"local")");
    lua_State* child=nullptr;
    bool bound=false;
    if(!attached){
        if(top>maxValues)engineError(L,"Cannot create enough space in lua stack for bridging value");
        luaL_checkstack(L,10,"remote invocation");
        child=lua_newthread(L);
        lua_singlestep(child,1);
        if(!lua_checkstack(child,top+6))stop(s,"callback stack budget",L);
        // A detached object has no network player. InvokeClient consumes
        // the destination, while InvokeServer supplies a nil sender.
        if(!client)lua_pushnil(child);
        BindCopy copy;
        for(int i=first;i<=top;++i){
            copy.push(L,i);lua_xpush(L,child,-1);lua_pop(L,1);
        }
        lua_getref(L,object(L,1)->fields);
        lua_getfield(L,-1,client?"OnClientInvoke":"OnServerInvoke");
        bound=!lua_isnil(L,-1) && lua_tolightuserdata(L,-1)!=&nilMarker;
        if(bound){
            int status=start(L,child,-1);
            if(status!=LUA_YIELD){
                if(status!=LUA_OK){
                    if(!lua_gettop(child))engineError(L,"RemoteFunction callback failed");
                    lua_xpush(child,L,-1);lua_error(L);
                }
                int n=lua_gettop(child);
                luaL_checkstack(L,n+2,"remote reply");
                for(int i=1;i<=n;i++)lua_xpush(child,L,i);
                return n;
            }
        }
        lua_pop(L,2);
    }
    lua_pushthread(L);
    Job job{L,lua_ref(L,-1),true,s.now,{}};
    lua_pop(L,1);
    job.remote=id;
    job.toClient=client;
    if(child){
        job.remoteRef=lua_ref(L,-1);
        if(bound)job.replyFrom=taskId(child);
        lua_pop(L,1);
    }
    enqueue(L,std::move(job),std::numeric_limits<double>::infinity());
    if(bound)s.remoteReplies.emplace(taskId(child),s.scheduled.at(L));
    return lua_yield(L,0);
}
// Snapshot before starting any callbacks. A callback can cancel another
// waiter, install a replacement, or start nested calls.
void assigned(lua_State* L,int id,bool client){
    auto& s=session(L);
    std::vector<Session::JobKey> pending;
    for(auto& [key,job]:s.jobs)
        if(!std::isfinite(key.first) && job.remote==id && job.toClient==client && job.remoteRef && !job.replyFrom)
            pending.push_back(key);
    for(auto key:pending){
        auto it=s.jobs.find(key);
        if(it==s.jobs.end() || it->second.replyFrom)continue;
        lua_getref(L,it->second.remoteRef);
        auto child=lua_tothread(L,-1);
        it->second.replyFrom=taskId(child);
        s.remoteReplies.emplace(taskId(child),key);
        int status=start(L,child,3);
        if(status!=LUA_YIELD)deliverRemote(child,status);
        lua_pop(L,1);
    }
}
} // namespace localRemote
