// Active clip IDs are scoped to the provider and the current trace.
// Unavailable asset IDs never cause a fetch or execution of other code.
namespace animation {
bool handles(string_view cls,string_view k){
    auto one=[&](std::initializer_list<string_view> methods){return std::find(methods.begin(),methods.end(),k)!=methods.end();};
    if(cls=="AnimationClipProvider")return one({"RegisterAnimationClip","RegisterActiveAnimationClip","GetAnimationClipAsync"});
    if(cls=="KeyframeSequenceProvider")return one({"RegisterKeyframeSequence","RegisterActiveKeyframeSequence","GetKeyframeSequenceAsync"});
    if(cls=="Animator")return one({"GetPlayingAnimationTracks","GetTrackByAnimationId","LoadAnimation","StepAnimations",
        "ApplyJointVelocities","RegisterEvaluationParallelCallback"});
    if(cls=="AnimationController" || cls=="Humanoid")return k=="GetPlayingAnimationTracks" || k=="LoadAnimation" || (cls=="Humanoid" && k=="loadAnimation");
    if(cls=="AnimationTrack")return one({"Play","Stop","AdjustSpeed","AdjustWeight","GetTimeOfKeyframe","GetMarkerReachedSignal",
        "GetParameter","SetParameter","GetParameterDefaults","GetTargetNames","GetTargetInstance","SetTargetInstance"});
    return false;
}
void init(lua_State* L,Object* o,const string& cls){
    auto set=[&](const char* field){property(L,o,field,-1);lua_pop(L,1);};
    if(cls=="Animation"){lua_pushliteral(L,"");set("AnimationId");}
    if(cls=="Animator"){
        pushEngine(L,{},"");set("RootMotion");
        lua_pushnumber(L,0);set("RootMotionWeight");
        lua_pushboolean(L,false);set("EvaluationThrottled");
        lua_pushboolean(L,true);set("PreferLodEnabled");
    }
    if(cls=="Humanoid"){
        pushDefaultEnum(L,"Material","Air");set("FloorMaterial");
    }
    if(cls=="HumanoidDescription"){
        for(auto key:{"HeadColor","LeftArmColor","LeftLegColor","RightArmColor","RightLegColor","TorsoColor"}){
            pushUI(L,{UiKind::Color,{0.,0.,0.}});set(key);
        }
        for(auto key:{"ClimbAnimation","Face","FallAnimation","GraphicTShirt","Head","IdleAnimation","JumpAnimation",
            "LeftArm","LeftLeg","MoodAnimation","Pants","RightArm","RightLeg","RunAnimation","Shirt","SwimAnimation","Torso","WalkAnimation"}){
            lua_pushnumber(L,0);set(key);
        }
        for(auto key:{"DepthScale","HeadScale","HeightScale","ProportionScale","WidthScale"}){lua_pushnumber(L,1);set(key);}
        lua_pushnumber(L,.3f);set("BodyTypeScale");
    }
}
int ensureChild(lua_State* L,int parent,const string& cls){
    auto& s=session(L);
    auto kids=scene::matching(L,parent,cls);
    if(!kids.empty())return kids.front();
    if(s.tree.at(parent).locked)engineError(L,"Cannot add child to a destroyed instance");
    lua_getref(L,s.tree.at(parent).ref);
    int index=lua_gettop(L);
    makeObject(L,s.names.at(parent)+":FindFirstChildOfClass("+quote(cls)+")");
    auto child=object(L,-1);
    instance(L,child,cls,index);localInstance(L,child);
    init(L,child,cls);
    if(cls=="HumanoidDescription"){
        for(int i=1;i<=8;i++){
            lua_pushliteral(L,"");property(L,child,localText::accessoryFields[i],-1);lua_pop(L,1);
        }
    }
    propertyValues::remember(L,child,cls);
    int id=child->id;
    lua_pop(L,2);
    return id;
}
void notify(lua_State* L,int owner,const string& name,int arg=0){
    auto& s=session(L);
    if(s.tree.at(owner).locked)return;
    int f=worldMethods::fieldTable(L,owner);
    lua_getfield(L,f,name.c_str());
    auto obj=object(L,-1);
    if(!obj || !s.signals.count(obj->id)){lua_pop(L,2);return;}
    int signal=obj->id;
    lua_pop(L,2);
    if(arg)lua_getref(L,s.tree.at(arg).ref);
    int first=lua_gettop(L);
    int fire=++s.fires;
    const auto ids=s.ownedConnections[owner];
    deliverSignal(L,signal,fire,arg?1:0,first);
    invokeListeners(L,fire,signal,arg?1:0,first,ids);
    if(arg)lua_pop(L,1);
}
void require(lua_State* L,int i){
    if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
}
string fieldText(lua_State* L,int id,const char* key){
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,key);
    string out=lua_type(L,-1)==LUA_TSTRING?string(bytes(L,-1)):string{};
    lua_pop(L,2);return out;
}
// A local immutable copy backs registrations. The 32-digit key is session
// local, not a published Roblox asset ID. Active clip IDs stay separate.
string snapshotKey(lua_State* L,int root){
    auto& s=session(L);
    std::vector<int> nodes{root};
    string key;
    auto append=[&](string_view str){
        if(str.size()+key.size()>MiB)stop(s,"clip snapshot budget",L);
        key+=std::to_string(str.size());key+=':';key+=str;
    };
    for(size_t index=0;index<nodes.size();++index){
        int id=nodes[index];
        auto children=childrenOf(s,id,false);
        if(nodes.size()+children.size()>4096)stop(s,"clip tree budget",L);
        nodes.insert(nodes.end(),children.begin(),children.end());
        append(s.classes.at(id));append(s.tree.at(id).name);append(std::to_string(children.size()));
        int f=worldMethods::fieldTable(L,id);
        for(auto field:{"Time","Loop","Priority","EasingStyle","EasingDirection","Weight","CFrame","Value","AuthoredHipHeight"}){
            lua_getfield(L,f,field);
            if(auto cf=engine(L,-1);cf && cf->kind==Frame){
                for(double v:cf->p)append(numberText(v));
                for(auto row:cf->r)for(double v:row)append(numberText(v));
            }else if(lua_type(L,-1)==LUA_TSTRING)append(bytes(L,-1));
            else if(lua_isnumber(L,-1))append(numberText(lua_tonumber(L,-1)));
            else if(auto e=enumHandle(L,-1))append(enumLabel(*e));
            else if(lua_isboolean(L,-1))append(lua_toboolean(L,-1)?"true":"false");
            else append("");
            lua_pop(L,1);
        }
        lua_pop(L,1);
    }
    return key;
}
int snapshot(lua_State* L,int src){
    lua_settop(L,0);lua_getref(L,session(L).tree.at(src).ref);
    cloneInstance(L,src,"",false,true);
    auto copy=object(L,-1);
    if(!copy)engineError(L,"Animation clip cannot be copied");
    return copy->id;
}
int registerSnapshot(lua_State* L,bool legacy,const string& code){
    auto& s=session(L);
    if(lua_isnone(L,2))require(L,2);
    auto o=object(L,2);
    int src=o && s.tree.count(o->id)?o->id:0;
    if(!legacy && (!src || !isClass(s.classes.at(src),"AnimationClip")))
        engineError(L,"Invalid AnimationClip instance passed to registerAnimationClip");
    if(legacy && src && !isClass(s.classes.at(src),"KeyframeSequence"))src=0;
    auto key=src?snapshotKey(L,src):"empty";
    auto found=s.snapshots.find(key);
    string uri;
    if(found!=s.snapshots.end())uri=found->second;
    else{
        studioValues::charge(L,128+key.size());
        char buf[33];std::snprintf(buf,sizeof buf,"%032x",unsigned(s.snapshots.size()+1));uri=buf;
        int copy=src?snapshot(L,src):0;
        s.storedClips.emplace(uri,copy);
        s.snapshots.emplace(std::move(key),uri);
    }
    lua_pushlstring(L,uri.data(),uri.size());return scene::returned(L,code);
}
int activeClip(lua_State* L,const string& uri,bool legacy){
    auto& s=session(L);
    auto& catalog=legacy?s.sequenceIds:s.clipIds;
    if(s.storedClips.count(uri) && s.storedClips.at(uri)){
        auto& copies=legacy?s.sequenceCopies:s.clipCopies;
        if(!copies.count(uri)){
            int top=lua_gettop(L);
            cloneInstance(L,s.storedClips.at(uri),"",false,true);
            if(!object(L,-1))engineError(L,"Animation clip cannot be copied");
            int id=object(L,-1)->id;
            copies.emplace(uri,id);
            lua_settop(L,top);
        }
        return copies.at(uri);
    }
    auto it=catalog.find(uri);
    if(it!=catalog.end())return it->second;
    if(uri.substr(0,9)=="active://")engineError(L,"Unknown 'active' animation: '%s'",uri.c_str());
    return 0;
}
int provider(lua_State* L,bool legacy,string_view method,const string& code){
    auto& s=session(L);
    if(method=="RegisterKeyframeSequence" || method=="RegisterAnimationClip")return registerSnapshot(L,legacy,code);
    require(L,2);
    if(method.substr(0,8)=="Register"){
        auto o=object(L,2);
        if(!o || !s.tree.count(o->id) || !isClass(s.classes.at(o->id),legacy?"KeyframeSequence":"AnimationClip")){
            if(legacy)engineError(L,"Argument must be a 'KeyframeSequence' object");
            engineError(L,"Argument must be an 'AnimationClip' object");
        }
        auto& catalog=legacy?s.sequenceIds:s.clipIds;
        if(catalog.size()>=4096)stop(s,"active clip budget",L);
        auto uri="active://"+std::to_string(catalog.size());
        catalog.emplace(uri,o->id);
        lua_pushlstring(L,uri.data(),uri.size());return scene::returned(L,code);
    }
    auto uri=instanceStringArg(L,2);
    if(uri.empty())engineError(L,"Invalid animation id '<error: null id>': ");
    int clip=activeClip(L,uri,legacy);
    if(!clip)engineError(L,"Animation content unavailable offline");
    lua_getref(L,s.tree.at(clip).ref);return scene::returned(L,code);
}
int load(lua_State* L,int animator,const string& code){
    auto& s=session(L);
    if(lua_isnone(L,2))require(L,2);
    auto src=object(L,2);
    if(!lua_isnil(L,2) && (!src || !s.tree.count(src->id)))engineError(L,"Unable to cast value to Object");
    if(!src || s.classes.at(src->id)!="Animation")engineError(L,"LoadAnimation requires an Animation object");
    string uri=fieldText(L,src->id,"AnimationId");
    if(uri.empty())engineError(L,"LoadAnimation requires the asset id to not be empty");
    bool attached=inModel(s,animator);
    int clip=attached?activeClip(L,uri,false):0;
    if(s.tracks.size()>=4096)stop(s,"animation track budget",L);
    studioValues::charge(L,uri.size()+512);
    auto label=makeObject(L,{},"track");
    auto obj=object(L,-1);
    int id=obj->id;
    instance(L,obj,"AnimationTrack");localInstance(L,obj);
    auto& track=s.tracks[id];track.animator=animator;track.asset=std::move(uri);
    auto set=[&](const char* k){property(L,obj,k,-1);lua_pop(L,1);};
    auto num=[&](const char* k,float n){lua_pushnumber(L,n);set(k);};
    auto name=s.tree.at(src->id).name;
    s.tree.at(id).name=name;
    lua_pushlstring(L,name.data(),name.size());set("Name");
    property(L,obj,"Animation",2);
    lua_pushboolean(L,false);set("IsPlaying");
    if(clip){
        int fields=worldMethods::fieldTable(L,clip);
        lua_getfield(L,fields,"Priority");set("Priority");
        lua_getfield(L,fields,"Loop");track.loop=lua_toboolean(L,-1);set("Looped");lua_pop(L,1);
        for(int key:scene::matching(L,clip,"Keyframe")){
            int f=worldMethods::fieldTable(L,key);
            lua_getfield(L,f,"Time");
            float time=float(lua_tonumber(L,-1));lua_pop(L,2);
            const auto& title=s.tree.at(key).name;
            studioValues::charge(L,title.size()+64);
            track.keys.emplace(title,time);
            if(title!="Keyframe")track.timeline.push_back({time,false,title,{}});
            for(int marker:scene::matching(L,key,"KeyframeMarker")){
                auto payload=fieldText(L,marker,"Value");
                auto& name=s.tree.at(marker).name;
                studioValues::charge(L,payload.size()+name.size()+96);
                track.timeline.push_back({time,true,name,payload});
            }
            track.length=std::max(track.length,time);
        }
    }else{
        pushDefaultEnum(L,"AnimationPriority","Action");set("Priority");
        lua_pushboolean(L,false);set("Looped");
    }
    std::stable_sort(track.timeline.begin(),track.timeline.end(),[](const auto& a,const auto& b){return a.time<b.time;});
    num("Length",track.length);num("Speed",1);num("TimePosition",0);num("WeightCurrent",0);num("WeightTarget",0);
    emit(L,"call","local "+label+" = "+code);
    s.producers[id]=s.events;
    return 1;
}
float position(float v,float length,bool loop){
    if(!(length>0))return 0;
    if(!loop)return std::clamp(v,0.f,length);
    v=std::fmod(v,length);
    return v<0?v+length:v;
}
void textSignal(lua_State* L,int id,const string& event,const string& text,bool marker){
    auto& s=session(L);
    if(s.tree.at(id).locked)return;
    if(marker){
        const auto& markers=s.tracks.at(id).markers;
        auto it=markers.find(event);
        if(it==markers.end())return;
        lua_getref(L,it->second);
    }else{
        int fields=worldMethods::fieldTable(L,id);lua_getfield(L,fields,event.c_str());lua_remove(L,fields);
    }
    auto obj=object(L,-1);
    if(!obj || !s.signals.count(obj->id)){lua_pop(L,1);return;}
    int signal=obj->id;lua_pop(L,1);
    lua_pushlstring(L,text.data(),text.size());
    int index=lua_gettop(L),fire=++s.fires;
    auto listeners=s.ownedConnections[id];
    deliverSignal(L,signal,fire,1,index);invokeListeners(L,fire,signal,1,index,listeners);
    lua_pop(L,1);
}
bool waiting(Session& s){
    for(const auto& wait:s.waitingSignals){
        auto owner=s.signals.find(wait.first);
        if(owner==s.signals.end())continue;
        auto it=s.tracks.find(owner->second);
        if(it==s.tracks.end() || !it->second.order || s.tree.at(it->first).locked)continue;
        const auto& t=it->second;
        if(!t.playing || (t.length>0 && t.speed!=0 && !t.loop))return true;
        if(t.playing && t.length>0 && t.speed!=0){
            auto& label=s.signalLabels[wait.first];
            if(label=="DidLoop" || label=="KeyframeReached")return true;
            for(auto& m:t.timeline)if(m.marker && label==m.name+"Reached")return true;
        }
    }
    return false;
}
void advance(lua_State* L){
    auto& s=session(L);
    if((s.boundsWork+=s.tracks.size())>1000000)stop(s,"animation step budget",L);
    std::vector<int> pending;
    for(auto& [id,t]:s.tracks)if(t.order && !s.tree.at(id).locked)pending.push_back(id);
    for(int id:pending){
        auto& t=s.tracks.at(id);
        int f=worldMethods::fieldTable(L,id);
        auto get=[&](const char* field){lua_getfield(L,f,field);double v=lua_tonumber(L,-1);lua_pop(L,1);return v;};
        auto set=[&](const char* field,double v){lua_pushnumber(L,float(v));lua_setfield(L,f,field);};
        double dt=s.frameTime();
        double weight=get("WeightCurrent"),target=get("WeightTarget");
        if(t.fade>dt){
            set("WeightCurrent",weight+(target-weight)*dt/t.fade);t.fade-=float(dt);
        }else{set("WeightCurrent",target);t.fade=0;}
        bool ended=!t.playing && !t.fade;
        if(!t.playing || t.length<=0){
            lua_pop(L,1);
            if(ended){t.order=0;notify(L,id,"Ended");}
            continue;
        }
        lua_getfield(L,f,"Looped");t.loop=lua_toboolean(L,-1);lua_pop(L,1);
        double from=get("TimePosition"),to=from+dt*get("Speed");
        if(!std::isfinite(to) || !std::isfinite(from) || to==from){lua_pop(L,1);continue;}
        bool forward=to>from,passed=forward?to>=t.length:to<=0;
        set("TimePosition",position(float(to),t.length,t.loop));
        lua_pop(L,1);
        int generation=t.generation;
        auto emitRange=[&](double a,double b){
            if((s.boundsWork+=t.timeline.size())>1000000)stop(s,"animation event budget",L);
            for(size_t i=0;i<t.timeline.size() && t.generation==generation && t.playing;i++){
                const auto& m=t.timeline[forward?i:t.timeline.size()-1-i];
                if(forward?(a<m.time && m.time<=b):(b<=m.time && m.time<a))
                    textSignal(L,id,m.marker?m.name:"KeyframeReached",m.marker?m.value:m.name,m.marker);
            }
        };
        emitRange(from,to);
        if(!passed || generation!=t.generation || !t.playing)continue;
        if(t.loop){
            notify(L,id,"DidLoop");
            if(generation==t.generation)emitRange(forward?-1.:double(t.length)+1,position(float(to),t.length,true));
        }else{
            t.order=0;t.playing=false;
            int fields=worldMethods::fieldTable(L,id);
            lua_pushboolean(L,false);lua_setfield(L,fields,"IsPlaying");
            for(auto name:{"WeightCurrent","WeightTarget"}){lua_pushnumber(L,0);lua_setfield(L,fields,name);}
            lua_pop(L,1);
            notify(L,id,"Stopped");
            if(generation==t.generation)notify(L,id,"Ended");
        }
    }
}
void setTime(lua_State* L,int id){
    auto& s=session(L);
    auto it=s.tracks.find(id);if(it==s.tracks.end())return;
    float v=float(luaL_checknumber(L,3));
    auto f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,"Looped");bool loop=lua_toboolean(L,-1);lua_pop(L,2);
    lua_pushnumber(L,position(v,it->second.length,loop));lua_replace(L,3);
}
int marker(lua_State* L,int id,Session::Track& t,const string& code){
    string tag=instanceStringArg(L,2);
    auto& s=session(L);
    auto it=t.markers.find(tag);
    if(it!=t.markers.end()){
        lua_getref(L,it->second);
        copySignal(L,*object(L,-1));lua_remove(L,-2);emit(L,"call",code);
    }else{
        studioValues::charge(L,tag.size()+128);
        auto label=makeObject(L,{},"markerReached");
        setSignalType(L,-1,tag+"Reached");
        int signal=object(L,-1)->id;
        s.signals[signal]=id;s.waitable.insert(signal);
        t.markers.emplace(tag,lua_ref(L,-1));
        emit(L,"call","local "+label+" = "+code);
    }
    return 1;
}
int trackCall(lua_State* L,int id,string_view k,const string& code){
    auto& s=session(L);
    if(!s.tracks.count(id))engineError(L,"Invalid AnimationTrack");
    auto& t=s.tracks.at(id);
    if(k=="GetMarkerReachedSignal")return marker(L,id,t,code);
    if(k=="GetTimeOfKeyframe"){
        auto key=instanceStringArg(L,2);
        auto it=t.keys.find(key);
        if(it==t.keys.end())engineError(L,"Could not find a keyframe by that name!");
        lua_pushnumber(L,it->second);return scene::returned(L,code);
    }
    if(k=="GetParameterDefaults"){
        lua_newtable(L);resultTable(L,id,code,"parameterDefaults");return 1;
    }
    if(k=="SetParameter" || k=="GetParameter"){
        string key=instanceStringArg(L,2);
        auto it=t.parameters.find(key);
        if(k=="GetParameter"){
            if(it==t.parameters.end())lua_pushnil(L);else lua_getref(L,it->second);
            return scene::returned(L,code);
        }
        if(lua_isnone(L,3))require(L,3);
        if(it!=t.parameters.end()){lua_unref(L,it->second);t.parameters.erase(it);}
        if(lua_isboolean(L,3) || lua_isstring(L,3) || vec(L,3) || engine(L,3)){
            studioValues::charge(L,key.size()+64);t.parameters.emplace(key,lua_ref(L,3));
        }
        return scene::done(L,code);
    }
    if(k=="GetTargetNames" || k=="GetTargetInstance" || k=="SetTargetInstance")
        engineError(L,"AnimationTrack:%s is not available yet!",string(k).c_str());
    auto number=[&](int i,float def){return lua_isnoneornil(L,i)?def:float(luaL_checknumber(L,i));};
    auto put=[&](const char* key,float value){lua_pushnumber(L,value);property(L,object(L,1),key,-1);lua_pop(L,1);};
    auto playing=[&](bool b){lua_pushboolean(L,b);property(L,object(L,1),"IsPlaying",-1);lua_pop(L,1);t.playing=b;};
    if(k=="Play"){
        float fade=number(2,.1f);
        float weight=number(3,1),speed=number(4,1);
        put("WeightTarget",weight);put("Speed",speed);put("TimePosition",speed<0?t.length:0);
        playing(true);t.fade=std::max(0.f,fade);t.speed=speed;++t.generation;
        if(!t.order)t.order=++s.animationOrder;
        scene::done(L,code);
        notify(L,t.animator,"AnimationPlayed",id);
        if(waiting(s))virtualFrame::request(L,s.now+s.frameTime());
        return 0;
    }
    if(k=="Stop"){
        float fade=number(2,.1f);
        if(!t.playing)return scene::done(L,code);
        ++t.generation;t.fade=std::max(0.f,fade);playing(false);put("WeightTarget",0);
        scene::done(L,code);notify(L,id,"Stopped");return 0;
    }
    if(k=="AdjustWeight"){
        float weight=number(2,1),fade=number(3,.1f);
        if(t.playing){put("WeightTarget",weight);t.fade=std::max(0.f,fade);}
    }else if(k=="AdjustSpeed"){t.speed=number(2,1);put("Speed",t.speed);}
    return scene::done(L,code);
}
int invoke(lua_State* L,int id,const string& cls,string_view k,const string& code){
    auto& s=session(L);
    if(cls=="AnimationClipProvider" || cls=="KeyframeSequenceProvider")return provider(L,cls=="KeyframeSequenceProvider",k,code);
    if(cls=="AnimationTrack")return trackCall(L,id,k,code);
    int animator=cls=="Animator"?id:ensureChild(L,id,"Animator");
    if(k=="LoadAnimation" || k=="loadAnimation")return load(L,animator,code);
    if(k=="RegisterEvaluationParallelCallback")engineError(L,"RegisterEvaluationParallelCallback is not enabled!");
    if(k=="ApplyJointVelocities"){
        require(L,2);
        if(!lua_istable(L,2))engineError(L,"motors must be an array.");
        int len=lua_objlen(L,2);
        if(len>4096)stop(s,"motor array budget",L);
        for(int i=1;i<=len;i++){
            lua_rawgeti(L,2,i);auto joint=object(L,-1);
            if(!joint || !s.tree.count(joint->id))engineError(L,"Value at index %d was not an instance.",i);
            if(!isClass(s.classes.at(joint->id),"Motor6D"))engineError(L,"Value at index %d was not a Motor6D.",i);
            lua_pop(L,1);
        }
        return scene::done(L,code);
    }
    std::vector<int> ids;
    if((s.boundsWork+=s.tracks.size()+1)>1000000)stop(s,"track iteration budget",L);
    for(auto& pair:s.tracks)if(pair.second.animator==animator && pair.second.order && !s.tree.at(pair.first).locked)ids.push_back(pair.first);
    std::sort(ids.begin(),ids.end(),[&](int a,int b){return s.tracks.at(a).order<s.tracks.at(b).order;});
    if(k=="GetPlayingAnimationTracks")return scene::list(L,id,code,ids);
    if(k=="GetTrackByAnimationId"){
        auto uri=instanceStringArg(L,2);
        for(int track:ids)if(s.tracks.at(track).asset==uri){
            lua_getref(L,s.tree.at(track).ref);return scene::returned(L,code);
        }
        lua_pushnil(L);return scene::returned(L,code);
    }
    require(L,2);luaL_checknumber(L,2);
    // Without a rendered rig, stepping doesn't advance the pose clock.
    scene::done(L,code);
    for(int current:ids){
        auto& t=s.tracks.at(current);
        if(t.order && !t.playing && !t.fade){t.order=0;notify(L,current,"Ended");}
    }
    return 0;
}
}
namespace character {
bool handles(string_view key){
    for(auto k:{"BuildRigFromAttachments","ReplaceBodyPartR15","GetAppliedDescription","GetRelativeVelocityAtFloor","GetCanCollideOnDeath","ChangeState",
        "PlayEmote","PlayEmoteAsync","EquipTool","UnequipTools"})if(key==k)return true;
    return false;
}
int root(Session& s,int id){
    int model=s.tree.at(id).parent;
    if(!model || !isClass(s.classes.at(model),"Model"))return 0;
    for(auto name:{"HumanoidRootPart","Torso","UpperTorso"}){
        int p=namedChild(s,model,name);
        if(p && localPart(s,p))return p;
    }
    return 0;
}
int invoke(lua_State* L,int id,string_view k,const string& code){
    auto& s=session(L);
    int model=s.tree.at(id).parent;
    if(k=="GetRelativeVelocityAtFloor"){
        int p=root(s,id);V3 v{};
        if(p && worldMethods::root(s,p)){
            int f=worldMethods::fieldTable(L,p);lua_getfield(L,f,"AssemblyLinearVelocity");
            v=readV(L,-1);lua_pop(L,2);
        }
        return vectorResult(L,v,code);
    }
    if(k=="BuildRigFromAttachments" || k=="ReplaceBodyPartR15"){
        int part=root(s,id);
        if(!part)engineError(L,"Humanoid has no HumanoidRootPart.");
        if(k=="ReplaceBodyPartR15"){
            animation::require(L,2);
            auto type=descriptorEnum(L,2,"BodyPartR15","");
            if(lua_isnoneornil(L,3))engineError(L,"ReplaceBodyPartR15 must be passed a non-nil BasePart.");
            int replacement=scene::instanceArg(L,3,"BasePart");
            int f=worldMethods::fieldTable(L,id);lua_getfield(L,f,"RigType");auto rig=enumHandle(L,-1);
            bool r15=rig && rig->item>=0 && itemsDB[rig->item].name=="R15";lua_pop(L,2);
            string name(itemsDB[type].name);if(name=="RootPart")name="HumanoidRootPart";
            int old=namedChild(s,model,name);
            if(!r15 || !old || !localPart(s,old)){lua_pushboolean(L,false);return scene::returned(L,code);}
            if(old!=replacement){
                s.tree.at(replacement).name=name;
                lua_getref(L,s.tree.at(replacement).ref);lua_pushstring(L,name.c_str());
                property(L,object(L,-2),"Name",-1);lua_pop(L,2);
                scene::reparent(L,old,0,code);scene::reparent(L,replacement,model,"-- replacement attached");
            }else scene::done(L,code);
            lua_pushboolean(L,true);return 1;
        }
        return scene::done(L,code);
    }
    if(k=="GetAppliedDescription"){
        int desc=animation::ensureChild(L,id,"HumanoidDescription");
        lua_settop(L,0);lua_getref(L,s.tree.at(desc).ref);
        return cloneInstance(L,desc,code);
    }
    if(k=="GetCanCollideOnDeath"){
        animation::require(L,3);
        auto o=object(L,2);
        if(lua_isnil(L,2))engineError(L,"GetCanCollideOnDeath must be passed a non-nil part.");
        if(!o || !s.tree.count(o->id) || !isClass(s.classes.at(o->id),"BasePart"))engineError(L,"Unable to cast value to Object");
        lua_pushboolean(L,lua_toboolean(L,3));return scene::returned(L,code);
    }
    if(k=="PlayEmote" || k=="PlayEmoteAsync"){
        auto name=instanceStringArg(L,2);
        auto descriptions=scene::matching(L,id,"HumanoidDescription");
        if(!descriptions.empty() && s.textResources.count(descriptions.front()) &&
            s.textResources.at(descriptions.front()).emotes.count(name))engineError(L,"Animation content unavailable offline");
        engineError(L,"No emote exists with name %s",name.c_str());
    }
    // Without a running humanoid solver, ChangeState does not advance a simulation step.
    if(k=="ChangeState")return scene::done(L,code);
    int selected=0;
    if(k=="EquipTool"){
        if(lua_isnone(L,2))animation::require(L,2);
        auto item=object(L,2);
        if(!item || !s.tree.count(item->id) || !isClass(s.classes.at(item->id),"Tool"))return scene::done(L,code);
        selected=item->id;
    }
    if(!model || !isClass(s.classes.at(model),"Model"))return scene::done(L,code);
    int backpack=0;
    if(s.localPlayerId){
        int f=worldMethods::fieldTable(L,s.localPlayerId);
        lua_getfield(L,f,"Character");
        if(auto c=object(L,-1);c && c->id==model)backpack=namedChild(s,s.localPlayerId,"Backpack");
        lua_pop(L,2);
    }
    auto tools=scene::matching(L,model,"Tool");
    bool logged=false;
    auto move=[&](int item,int target){
        scene::reparent(L,item,target,logged?"-- tool parent updated":code);logged=true;
    };
    for(int item:tools)if(item!=selected && !s.tree.at(item).locked)move(item,backpack);
    if(selected)move(selected,model);
    return logged?0:scene::done(L,code);
}
}
