// One virtual clock per trace. Nothing here sleeps or calls an OS scheduler.

uintptr_t taskId(lua_State* L) {
    return reinterpret_cast<uintptr_t>(lua_getthreaddata(L));
}
string taskMeta(Session& s,lua_State* co) {
    return ",\"task_thread\":"+std::to_string(taskId(co))+",\"virtual_time\":"+numberText(s.now);
}
double taskDue(lua_State* L,double dt) {
    double now=session(L).now;
    if(!std::isfinite(dt) || dt>1e9 || now>1e12)
        luaL_error(L,"unsupported task duration");
    return now+std::max(session(L).frameTime(),dt);
}
void enqueue(lua_State* L,Job job,double due,bool immediateSignal=false) {
    auto& s=session(L);
    if(s.jobs.size()>=2048) stop(s,"pending task budget",L);
    // Wake already waiting threads in the current signal batch before
    // starting new defers at the same timestamp. Keep FIFO within the batch.
    bool wake=immediateSignal && !s.deferredSignals;
    auto key=std::make_pair(due,wake?++s.signalSerial:++s.serial);
    if(job.signal && !job.fire) s.waitingSignals[job.signal].insert(key);
    if(job.parent && !job.child) s.waitingChildren[{job.parent,job.childName}].insert(key);
    s.scheduled.emplace(job.co,key);
    s.jobs.emplace(key,std::move(job));
}
void releaseJob(lua_State* L,const Job& job) {
    for(int ref:job.args) if(ref) lua_unref(L,ref);
    if(job.remoteRef)lua_unref(L,job.remoteRef);
    lua_unref(L,job.ref);
}
void unlinkChildWait(Session& s,const Job& job,Session::JobKey key) {
    if(!job.parent || job.child) return;
    auto it=s.waitingChildren.find({job.parent,job.childName});
    it->second.erase(key);
    if(it->second.empty()) s.waitingChildren.erase(it);
}
void removePending(lua_State* L,Session::JobKey key) {
    auto& s=session(L);
    auto& job=s.jobs.at(key);
    unlinkChildWait(s,job,key);
    if(job.signal && !job.fire) {
        auto& pending=s.waitingSignals.at(job.signal);
        pending.erase(key);
        if(pending.empty()) s.waitingSignals.erase(job.signal);
    }
    if(job.replyFrom)s.remoteReplies.erase(job.replyFrom);
    s.scheduled.erase(job.co);
    releaseJob(L,job);
    s.jobs.erase(key);
}
// A guest coroutine.resume may take over before the pending deadline.
// Normal scheduler dispatch removes its entry before the first instruction.
void finishSchedulingSlice(Session& s,lua_State* co){
    auto it=s.scheduled.find(co);
    if(it!=s.scheduled.end())s.jobs.at(it->second).pendingYield=false;
}
void unscheduleManualResume(lua_State* L) {
    auto& s=session(L);
    auto it=s.scheduled.find(L);
    if(it==s.scheduled.end() || s.jobs.at(it->second).pendingYield) return;
    removePending(L,it->second);
    emit(L,"task_manual","-- resumed explicitly, pending wake removed",-1,taskMeta(s,L));
}
string childInfo(const Job& job) {
    return ",\"parent_id\":"+std::to_string(job.parent)+",\"child_name\":"+quote(job.childName,true);
}
int waitForChild(lua_State* L,int parent,const string& code) {
    auto& s=session(L);
    if(lua_type(L,2)!=LUA_TSTRING || lua_gettop(L)>3)
        luaL_error(L,"expected child name and optional timeout");
    bool timed=!lua_isnoneornil(L,3);
    double dt=timed?luaL_checknumber(L,3):0;
    // Positive infinity waits for a child, with no finite scheduler deadline.
    if(dt==std::numeric_limits<double>::infinity()){timed=false;dt=0;}
    if(!std::isfinite(dt) || dt>1e9) luaL_error(L,"unsupported child timeout");
    auto name=bytes(L,2);
    int id=namedChild(s,parent,name);
    if(id || (timed && dt<=0)) {
        if(id) lua_getref(L,s.tree.at(id).ref);
        else lua_pushnil(L);
        emit(L,"call",code+" -- modeled: "+(id?s.names.at(id):"nil"));
        return 1;
    }
    if(!lua_isyieldable(L) || s.scheduled.count(L)) luaL_error(L,"cannot wait here");
    lua_pushthread(L);
    Job job{L,lua_ref(L,-1),true,s.now,{LUA_REFNIL}};
    lua_pop(L,1);
    job.parent=parent;
    job.childName=string(name);
    double due=timed?s.now+dt:std::numeric_limits<double>::infinity();
    emit(L,"task_wait",code,-1,taskMeta(s,L)+childInfo(job)+(timed?",\"due\":"+numberText(due):""));
    enqueue(L,std::move(job),due);
    return lua_yield(L,0);
}
// A matched child is held by its own reference until dispatch. The job may
// still be cancelled, but it can no longer time out or match another child.
void childAvailable(lua_State* L,int id) {
    auto& s=session(L);
    if(s.waitingChildren.empty()) return;
    const auto& child=s.tree.at(id);
    if(!child.named || !child.parent || child.locked) return;
    auto it=s.waitingChildren.find({child.parent,child.name});
    if(it==s.waitingChildren.end()) return;
    auto keys=std::move(it->second);
    s.waitingChildren.erase(it);
    // Deadlines affect timeout order only. Preserve waiter registration order.
    std::vector<Session::JobKey> fifo(keys.begin(),keys.end());
    std::sort(fifo.begin(),fifo.end(),[](auto a,auto b){return a.second<b.second;});
    for(auto key:fifo) {
        Job job=std::move(s.jobs.at(key));
        s.jobs.erase(key);
        s.scheduled.erase(job.co);
        if(lua_status(job.co)!=LUA_YIELD) {
            releaseJob(L,job);
            continue;
        }
        job.child=id;
        lua_getref(L,child.ref);
        job.args[0]=lua_ref(L,-1);
        lua_pop(L,1);
        enqueue(L,std::move(job),s.now);
    }
}
namespace virtualFrame {void request(lua_State*,double);}
namespace animation {bool waiting(Session&);}
int waitForSignal(lua_State* L,int id,const string& code) {
    auto& s=session(L);
    if(lua_gettop(L)!=1) luaL_error(L,"Wait expects no arguments");
    if(!lua_isyieldable(L) || s.scheduled.count(L)) luaL_error(L,"cannot wait here");
    lua_pushthread(L);
    int ref=lua_ref(L,-1);
    lua_pop(L,1);
    // Infinite deadlines are parked, never advanced to by the virtual clock.
    enqueue(L,{L,ref,true,s.now,{},id},std::numeric_limits<double>::infinity());
    if(animation::waiting(s) || std::find(s.frameSignals.begin(),s.frameSignals.end(),id)!=s.frameSignals.end())virtualFrame::request(L,s.now+s.frameTime());
    emit(L,"task_wait",code,-1,taskMeta(s,L)+",\"signal\":"+std::to_string(id));
    return lua_yield(L,0);
}
void deliverSignal(lua_State* L,int id,int fire,int count,int first=2) {
    auto& s=session(L);
    auto it=s.waitingSignals.find(id);
    if(it==s.waitingSignals.end()) return;
    // Claim the entire current group before any listener can recursively Fire.
    auto keys=std::move(it->second);
    s.waitingSignals.erase(it);
    for(auto key:keys) {
        Job job=std::move(s.jobs.at(key));
        s.jobs.erase(key);
        s.scheduled.erase(job.co);
        if(lua_status(job.co)!=LUA_YIELD) {
            releaseJob(L,job);
            continue;
        }
        job.fire=fire;
        for(int i=0;i<count;++i) job.args.push_back(lua_ref(L,i+first));
        enqueue(L,std::move(job),s.now,true);
    }
}
int taskWait(lua_State* L) {
    auto& s=session(L);
    double duration=luaL_optnumber(L,1,0);
    if(duration<0)duration=0;
    double due=taskDue(L,duration);
    if(!lua_isyieldable(L) || s.scheduled.count(L)) luaL_error(L,"cannot wait here");
    lua_pushthread(L);
    int ref=lua_ref(L,-1);
    lua_pop(L,1);
    virtualFrame::request(L,due);
    enqueue(L,{L,ref,true,s.now,{}},due);
    // Only thin repeated timer events. Each wake still runs normally.
    bool omitted=false;
#ifdef LOGGER_ISOLATED
    if((s.compact || s.localSource) && taskId(L)==1){
        auto& sample=s.timerSamples[1];
        if(sample.delay!=duration)sample={duration,0,false};
        ++sample.count;
    }
#endif
    if(s.json && taskId(L)!=1 && (s.timerSamples.size()<256 || s.timerSamples.count(taskId(L)))){
        auto& sample=s.timerSamples[taskId(L)];
        if(sample.delay!=duration)sample={duration,0,false};
        ++sample.count;
        // A display trace thins repeated waits. Differential replay must
        // distinguish a 17-frame coroutine from an 18-frame one.
        omitted=sample.count>16 && (sample.count&(sample.count-1))!=0;
#ifdef LOGGER_ISOLATED
        if(s.replay.active)omitted=false;
#endif
        sample.omitted=omitted;
        if(omitted)++s.skippedWaits;
    }
    if(!omitted)emit(L,"task_wait","task.wait("+arguments(L,1)+")",-1,taskMeta(s,L)+",\"due\":"+numberText(due));
    return lua_yield(L,0);
}
// Move a completed callback's results to its caller without re-entering
// the caller from a field assignment. A cancelled waiter has no mapping.
bool deliverRemote(lua_State* child,int status){
    auto& s=session(child);
    auto it=s.remoteReplies.find(taskId(child));
    if(it==s.remoteReplies.end())return false;
    auto pos=s.jobs.find(it->second);
    s.remoteReplies.erase(it);
    if(pos==s.jobs.end())return false;
    Job job=std::move(pos->second);
    s.jobs.erase(pos);
    s.scheduled.erase(job.co);
    job.replyFrom=0;
    job.replyError=status!=LUA_OK;
    if(job.replyError)job.args.push_back(lua_gettop(child)?lua_ref(child,-1):LUA_REFNIL);
    else for(int i=1;i<=lua_gettop(child);i++)job.args.push_back(lua_ref(child,i));
    enqueue(child,std::move(job),s.now);
    return true;
}
int runJob(lua_State* host,const Job& job,bool immediate,bool protectedJob=false) {
    auto& s=session(host);
    lua_State* co=job.co;
    if(s.callbackDepth>=24) stop(s,"task nesting budget",host);
    if(!lua_checkstack(co,int(job.args.size())+8)) stop(s,"task stack budget",host);
    const bool timer=job.waiting && !job.signal && !job.parent && !job.remote && !job.media && !job.experiencePrompt;
    if(timer) lua_pushnumber(co,s.now-job.start);
    else for(int ref:job.args) {
        if(ref) lua_getref(co,ref);
        else lua_pushnil(co);
    }
    string label="-- thread "+std::to_string(taskId(co));
    string meta=taskMeta(s,co);
    int argc=timer?1:int(job.args.size());
    string counts=R"(,"argument_count":)"+std::to_string(argc);
    if(job.signal) meta+=",\"signal\":"+std::to_string(job.signal)+",\"fire\":"+std::to_string(job.fire);
    string result;
    if(job.parent) {
        meta+=childInfo(job)+(job.child?",\"child_id\":"+std::to_string(job.child):",\"timed_out\":true");
        result=job.child?" with "+s.names.at(job.child):" with nil (child timeout)";
    }
    auto sample=s.timerSamples.find(taskId(co));
    bool skipped=timer && sample!=s.timerSamples.end() && sample->second.omitted;
    if(!skipped)emit(co,job.waiting?"task_resume":"task_begin",label+(job.waiting?" resumed":" started")+result,-1,meta+counts);
    ++s.callbackDepth;
    s.recent={};
    int status=job.replyError?lua_resumeerror(co,nullptr):lua_resume(co,immediate?host:nullptr,argc);
    --s.callbackDepth;
    finishSchedulingSlice(s,co);
    if(status!=LUA_YIELD && !s.remoteReplies.empty() && deliverRemote(co,status))return status;
    if(status==LUA_YIELD) {
        if(!s.scheduled.count(co)) emit(co,"task_yield",label+" suspended",-1,meta);
    } else if(status!=LUA_OK) {
        string msg="non-string error";
        if(lua_gettop(co) && lua_type(co,-1)==LUA_TSTRING) msg=displayString(co,-1);
        if(co!=host && !protectedJob) emit(co,"task_error",label+" error: "+msg,-1,meta);
    } else {
        emit(co,"task_end",label+" finished",-1,meta);
        if(co!=host) lua_settop(co,0);
    }
    return status;
}
string taskArgument(lua_State* L,lua_State* co,int index) {
    if(!session(L).taskNames.count(taskId(co)) && lua_costatus(L,co)==LUA_COSUS &&
       lua_status(co)==LUA_OK && lua_gettop(co)==1 && lua_isfunction(co,1)){
        // Fresh coroutine. Its entry closure is still on the stack.
        lua_xpush(co,L,1);
        string code="coroutine.create("+show(L,-1)+")";
        lua_pop(L,1);
        return code;
    }
    return show(L,index);
}
int scheduleTask(lua_State* L) {
    auto& s=session(L);
    const char* action=lua_tostring(L,lua_upvalueindex(1));
    bool spawn=string_view(action)=="spawn",delay=string_view(action)=="delay";
    double due=delay?taskDue(L,luaL_checknumber(L,1)):s.now;
    int first=delay?2:1,top=lua_gettop(L);
    if(top-first>512) stop(s,"task argument budget",L);
    lua_State* co=lua_tothread(L,first);
    if(co) {
        bool self=co==L && !spawn && lua_isyieldable(L);
        if(s.scheduled.count(co)){
            auto& queued=s.jobs.at(s.scheduled.at(co));
            if(queued.waiting)
                engineError(L,"Cannot call task.%s on a thread that is already 'waiting' in the task library",action);
            luaL_error(L,"thread unavailable");
        }
        int state=lua_costatus(L,co);
        // A completed thread without resume arguments can be returned as
        // a handle. Do not re-enter its VM stack or discard its error.
        if(top==first && (state==LUA_COFIN || (state==LUA_COERR && !spawn))){
            string args=delay?show(L,1)+", ":"";
            args+=taskArgument(L,co,first);
            emit(L,"task_inactive","task."+string(action)+"("+args+")",-1,
                taskMeta(s,co)+R"(,"state":"dead","action":)"+quote(action,true));
            lua_pushvalue(L,first);
            return 1;
        }
        if(!self && state!=LUA_COSUS)luaL_error(L,"thread unavailable");
        lua_pushvalue(L,first);
    } else {
        if(lua_type(L,first)!=LUA_TFUNCTION){
            emit(L,"task_rejected","-- task."+string(action)+"("+arguments(L,1)+") rejected",-1,operationTail(L,s));
            luaL_checktype(L,first,LUA_TFUNCTION);
        }
        co=lua_newthread(L);
        lua_xpush(L,co,first);
    }
    lua_singlestep(co,1);
    Job job{co,lua_ref(L,-1),false,s.now,{}};
    lua_pop(L,1);
    job.pendingYield=co==L;
    for(int i=first+1;i<=top;++i) job.args.push_back(lua_ref(L,i));
    string args;
    const bool known=s.taskNames.count(taskId(co))!=0;
    if(lua_isthread(L,first)){
        if(delay)args=show(L,1)+", ";
        if(co==L)args+="coroutine.running()";
        else args+=taskArgument(L,co,first);
        if(top>first)args+=", "+arguments(L,first+1);
    }else args=arguments(L,1);
    lua_getref(L,job.ref);
    string prefix;
    if(!known){
        auto name=fresh(s,"worker");
        s.taskNames.emplace(taskId(co),name);
        prefix="local "+name+" = ";
    }
    emit(L,"task_schedule",prefix+"task."+action+"("+args+")",-1,
        taskMeta(s,co)+",\"action\":\""+action+"\",\"due\":"+numberText(due)+
        R"(,"argument_count":)"+std::to_string(top-first));
    if(spawn) {
        runJob(L,job,true);
        releaseJob(L,job);
    } else enqueue(L,std::move(job),due);
    return 1;
}
int cancelTask(lua_State* L) {
    auto& s=session(L);
    lua_State* co=lua_tothread(L,1);
    if(!co || taskId(co)<=1)luaL_error(L,"expected a child thread");
    int state=lua_costatus(L,co);
    if(state!=LUA_COSUS && state!=LUA_COFIN && state!=LUA_COERR)
        luaL_error(L,"expected a suspended child thread");
    // Studio accepts repeated cancellation. Reset also discards the
    // pending error of a failed coroutine before a subsequent close.
    emit(L,"task_cancel","task.cancel("+taskArgument(L,co,1)+")",-1,taskMeta(s,co));
    lua_resetthread(co);
    auto it=s.scheduled.find(co);
    if(it!=s.scheduled.end()) removePending(L,it->second);
    return 0;
}
void resumeListener(lua_State* host,lua_State* child,int fire,int id,int count,bool queued);
int fireOwnedSignal(lua_State*,int,const string&,int,int);
// A nested test run waits for its callback only. Leave later jobs and
// unrelated indefinite waits for the enclosing trace.
#ifdef LOGGER_ISOLATED
bool offerButtonInput(Session&,const char*);
#endif
#ifdef LOGGER_ISOLATED
// Luau computes the next allocation threshold during a full collection.
// Configure it first so a large live set cannot defer the next cycle
// past the 64 MiB allocator limit. Only collect at a scheduler boundary.
void collectClientHeap(Session& s){
    s.tightHeap=s.tightHeap || s.heap>=48*MiB;
    lua_gc(s.uiHost,LUA_GCSETGOAL,s.tightHeap?110:125);
    lua_gc(s.uiHost,LUA_GCSETSTEPMUL,s.tightHeap?1000:400);
    lua_gc(s.uiHost,LUA_GCCOLLECT,0);
}

// Snapshot the actual main return before draining any remaining jobs.
// A background limit remains a limit, even if the entry point returned.
void recordMainExit(lua_State* L,int status){
    auto& s=session(L);
    if(!s.replay.active || status!=LUA_OK || !s.replay.mainExit.empty())return;
    bool partial=false;
    const int count=lua_gettop(L);
    for(int i=1;i<=count;++i){
        int type=lua_type(L,i);
        if(type==LUA_TSTRING)partial|=lua_objlen(L,i)>16384;
        else if(type!=LUA_TNUMBER && type!=LUA_TBOOLEAN && type!=LUA_TNIL)partial=true;
    }
    string values=arguments(L,1,nullptr,&partial);
    s.replay.mainExit=R"(,"main_exit":{"arity":)"+std::to_string(count)+
        R"(,"values":)"+quote(values,true)+R"(,"partial":)"+(partial?"true":"false")+
        R"(,"pending":)"+std::to_string(s.jobs.size())+
        R"(,"events":)"+std::to_string(s.replay.count)+"}";
}
#endif
int drainJobs(lua_State* L,int status,lua_State* target=nullptr,
              double deadline=std::numeric_limits<double>::infinity()) {
    auto& s=session(L);
    while(!s.jobs.empty() || (!s.loaded && s.loadedSignal)) {
        if(target){
            if(lua_status(target)!=LUA_YIELD)return lua_status(target);
            double due=s.jobs.empty()?std::numeric_limits<double>::infinity():s.jobs.begin()->first.first;
            if(!s.loaded && s.loadedSignal)due=std::min(due,s.frameTime());
            if(!std::isfinite(due) || due>deadline)break;
        }
        // In the optional startup model, process same-turn defers first.
        // A virtual frame is a deterministic boundary, not a wall clock delay.
        if(!s.loaded && (s.jobs.empty() || s.jobs.begin()->first.first>=s.frameTime())){
            s.loaded=true;
            s.now=s.frameTime();
            if(s.loadedSignal){
                int owner=s.signals.at(s.loadedSignal);
                fireOwnedSignal(L,owner,"-- game.Loaded (virtual frame)",s.loadedSignal,0);
            }
            continue;
        }
        auto it=s.jobs.begin();
#ifdef LOGGER_ISOLATED
        if(!target && s.uiHost && s.compact && !s.tightHeap && s.heap>=48*MiB)
            collectClientHeap(s);
        if(!target && s.uiHost && !s.uiOffered && (status==LUA_OK || status==LUA_YIELD)){
            bool parked=!std::isfinite(it->first.first);
            auto timer=s.timerSamples.find(taskId(it->second.co));
            bool polling=it->second.waiting && timer!=s.timerSamples.end() && timer->second.count>=16 && timer->second.count<=1024 &&
                (timer->second.count & (timer->second.count-1))==0;
            // Delivery may enqueue a waiter or destroy an owner. Always
            // reacquire the front iterator after a simulated input.
            if(s.uiIndex){
                if(status==LUA_OK && offerButtonInput(s,"returned"))continue;
            }else if(s.inputAfterMs){
                if(offerButtonInput(s,"scheduled"))continue;
            }else if((parked || polling) && offerButtonInput(s,parked?"signal":"timer"))continue;
        }
#endif
        if(!std::isfinite(it->first.first)) {
            auto& wait=it->second;
            if(lua_status(wait.co)==LUA_YIELD) {
                if(wait.co==L) s.mainWaitPending=true;
                if(wait.experiencePrompt)
                    emit(wait.co,"task_pending","-- waiting for "+s.names.at(wait.experiencePrompt)+":PromptExperienceDetailsAsync()",-1,
                         taskMeta(s,wait.co)+R"(,"operation":"PromptExperienceDetailsAsync","delivery":"not_sent")");
                else if(wait.media)
                    emit(wait.co,"task_pending","-- waiting for "+s.names.at(wait.media)+":LoadAsync()",-1,taskMeta(s,wait.co));
                else if(wait.remote)
                    emit(wait.co,"task_pending","-- waiting for "+s.names.at(wait.remote)+(wait.toClient?":InvokeClient()":":InvokeServer()"),-1,taskMeta(s,wait.co));
                else if(wait.parent)
                    emit(wait.co,"task_pending","-- still waiting for "+s.names.at(wait.parent)+":WaitForChild("+quote(wait.childName)+")",-1,
                         taskMeta(s,wait.co)+childInfo(wait));
                else emit(wait.co,"task_pending","-- waiting for "+s.names.at(wait.signal)+":Wait() (no remaining delivery)",-1,
                     taskMeta(s,wait.co)+",\"signal\":"+std::to_string(wait.signal));
            }
            removePending(L,it->first);
            continue;
        }
#ifdef LOGGER_ISOLATED
        // At the event ceiling, preserve a real pending timer rather than
        // resuming the main thread without room to log its next effects.
        size_t reserved=s.summary?s.branches.size()+s.callCounts.size()+s.lines.size():0;
        if(!s.replay.active && (s.compact || s.uiOffered) && !target && status==LUA_YIELD && s.events+reserved>=19995 &&
           it->second.co==L && it->second.waiting && !it->second.signal &&
           !it->second.parent && !it->second.remote && !it->second.media &&
           !it->second.experiencePrompt && s.timerSamples.count(1) && s.timerSamples.at(1).count>16){
            s.pendingTimers=s.timerSamples.at(1).count;
            s.mainWaitPending=true;
            break;
        }
#endif
        // Bound background-only observation, never present pending jobs as complete.
        if(status==LUA_OK && s.backgroundTicks>=(s.longTimers?65536:16384)){
            // A previous timer may have completed exactly at the boundary.
            // Do not suspend an unrelated one-shot job on its account.
            const Job& next=it->second;
            auto sample=s.timerSamples.find(taskId(next.co));
            if(next.waiting && !next.remote && !next.media && !next.experiencePrompt && !next.parent && !next.signal && lua_status(next.co)==LUA_YIELD &&
               sample!=s.timerSamples.end() && sample->second.count>16){
                s.backgroundPending=true;
                break;
            }
        }
        Job job=std::move(it->second);
        double due=it->first.first;
        unlinkChildWait(s,job,it->first);
        s.jobs.erase(it);
        s.scheduled.erase(job.co);
        if((job.co==L?!target && status==LUA_YIELD:lua_costatus(L,job.co)==LUA_COSUS) &&
            (!job.waiting || lua_status(job.co)==LUA_YIELD)) {
            s.now=due;
            if(status==LUA_OK)++s.backgroundTicks;
            if(job.listener){
                if(!s.connections.at(job.listener).cancelled)
                    resumeListener(L,job.co,job.fire,job.listener,lua_gettop(job.co)-1,true);
            }else{
                int result=runJob(L,job,false,job.co==target);
                if(job.co==target && result!=LUA_YIELD){
                    releaseJob(L,job);
                    return result;
                }
                if(job.co==L){
                    status=result;
#ifdef LOGGER_ISOLATED
                    if(!target)recordMainExit(L,status);
#endif
                }
            }
        }
        releaseJob(L,job);
    }
    if(target){
        if(lua_status(target)!=LUA_YIELD)return lua_status(target);
        if(std::isfinite(deadline))s.now=std::max(s.now,deadline);
    }
    return status;
}
// Delegate validation and all return values (including error objects) to
// Luau. A rejected close must leave outstanding wakes untouched.
int closeTask(lua_State* L) {
    lua_State* co=lua_tothread(L,1);
    auto& s=session(L);
    bool tracked=co && lua_costatus(L,co)==LUA_COSUS &&
        (s.scheduled.count(co) || s.taskNames.count(taskId(co)));
    // The pinned native close has no upvalues. Run it in this frame so
    // xpcall handlers see exactly one close, including on invalid arguments.
    int results=lua_tocfunction(L,lua_upvalueindex(1))(L);
    auto it=s.scheduled.find(co);
    if(it!=s.scheduled.end()) removePending(L,it->second);
    if(tracked)
        emit(L,"task_cancel","coroutine.close("+show(L,1)+")",-1,taskMeta(s,co));
    return results;
}
void prepareTasks(lua_State* L) {
    lua_getglobal(L,"coroutine");
    lua_getfield(L,-1,"close");
    lua_pushcclosure(L,closeTask,"close",1);
    lua_setfield(L,-2,"close");
    lua_pop(L,1);
    lua_newtable(L);
    for(auto name:{"spawn","defer","delay"}) {
        lua_pushstring(L,name);
        lua_pushcclosure(L,scheduleTask,name,1);
        lua_setfield(L,-2,name);
    }
    for(auto name:{"synchronize","desynchronize"}){
        lua_pushstring(L,name);
        lua_pushcclosure(L,[](lua_State* state)->int{
            luaL_error(state,"task.%s() may only be called from a script that is a descendant of an Actor",
                       lua_tostring(state,lua_upvalueindex(1)));
        },name,1);
        lua_setfield(L,-2,name);
    }
    lua_pushcfunction(L,taskWait,"wait");
    lua_setfield(L,-2,"wait");
    lua_pushcfunction(L,cancelTask,"cancel");
    lua_setfield(L,-2,"cancel");
    lua_setreadonly(L,-1,true);
    lua_setglobal(L,"task");
}
