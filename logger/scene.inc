// State of local scene objects. No asset loading, audio device or simulation thread.
namespace scene {
struct Relation { const char *owner,*child,*add,*remove,*list; };
constexpr Relation relations[]={
    {"KeyframeSequence","Keyframe","AddKeyframe","RemoveKeyframe","GetKeyframes"},
    {"Keyframe","KeyframeMarker","AddMarker","RemoveMarker","GetMarkers"},
    {"Keyframe","Pose","AddPose","RemovePose","GetPoses"},
    {"Pose","Pose","AddSubPose","RemoveSubPose","GetSubPoses"}
};
const Relation* relation(string_view cls,string_view op){
    for(auto& r:relations)if(cls==r.owner && (op==r.add || op==r.remove || op==r.list))return &r;
    return nullptr;
}
const char* family(Session& s,int id,const string& cls,string_view k){
    if(cls=="Debris" && (k=="AddItem" || k=="addItem"))return "Debris";
    if(cls=="SoundService" && (k=="SetListener" || k=="GetListener"))return "SoundService";
    if(!s.tree.count(id) || !s.tree.at(id).local)return nullptr;
    if(cls=="TextBox" && (k=="IsFocused" || k=="CaptureFocus" || k=="ReleaseFocus"))return "TextBox";
    if(cls=="ScrollingFrame" && (k=="GetScrollVelocity" || k=="ResetScrollVelocity"))return "ScrollingFrame";
    if(cls=="Humanoid" && (k=="GetStatuses" || k=="AddStatus" || k=="HasStatus" || k=="RemoveStatus" ||
       k=="AddCustomStatus" || k=="HasCustomStatus" || k=="RemoveCustomStatus"))return "Humanoid";
    if(auto r=relation(cls,k))return r->owner;
    if(cls=="Sound" && (k=="Play" || k=="play" || k=="Pause" || k=="pause" || k=="Resume" || k=="Stop" || k=="stop"))return "Sound";
    if(cls=="Humanoid" && (k=="GetState" || k=="GetStateEnabled" || k=="SetStateEnabled" ||
       k=="GetMoveVelocity" || k=="MoveTo" || k=="Move" || k=="TakeDamage" || k=="takeDamage" ||
       k=="GetBodyPartR15" || k=="GetLimb" || k=="GetAccessories" || k=="AddAccessory" || k=="RemoveAccessories"))return "Humanoid";
    if(isClass(cls,"Attachment") && (k=="GetAxis" || k=="GetSecondaryAxis" || k=="SetAxis" || k=="SetSecondaryAxis" || k=="GetConstraints"))return "Attachment";
    return nullptr;
}
void init(lua_State* L,Object* obj,const string& cls){
    auto set=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
    auto num=[&](const char* key,double n){lua_pushnumber(L,n);set(key);};
    auto flag=[&](const char* key,bool b){lua_pushboolean(L,b);set(key);};
    auto empty=[&](const char* key){lua_pushliteral(L,"");set(key);};
    auto none=[&](const char* key){lua_pushlightuserdata(L,&nilMarker);set(key);};
    auto vector=[&](const char* key,V3 v){pushVec(L,asVec(v));set(key);};
    if(cls=="TextBox"){
        empty("PlaceholderText");
        flag("ClearTextOnFocus",true);flag("TextEditable",true);flag("MultiLine",false);
        num("CursorPosition",1);num("SelectionStart",-1);
    }else if(isClass(cls,"AnimationClip")){
        flag("Loop",true);pushDefaultEnum(L,"AnimationPriority","Action");set("Priority");
        if(cls=="KeyframeSequence")num("AuthoredHipHeight",2);
    }else if(cls=="Keyframe")num("Time",0);
    else if(cls=="KeyframeMarker")empty("Value");
    else if(isClass(cls,"PoseBase")){
        num("Weight",1);
        pushDefaultEnum(L,"PoseEasingStyle","Linear");set("EasingStyle");
        pushDefaultEnum(L,"PoseEasingDirection","In");set("EasingDirection");
        if(cls=="Pose"){pushEngine(L,{},"");set("CFrame");}
        if(cls=="NumberPose")num("Value",0);
    }else if(cls=="Sound"){
        empty("SoundId");flag("Playing",false);flag("IsLoaded",false);flag("Looped",false);
        num("Volume",.5);num("PlaybackSpeed",1);num("TimeLength",0);num("TimePosition",0);
        num("RollOffMinDistance",10);num("RollOffMaxDistance",10000);num("PlaybackLoudness",0);
        none("SoundGroup");
    }else if(cls=="Humanoid"){
        num("WalkSpeed",16);num("JumpHeight",7.2f);num("JumpPower",50);num("HipHeight",0);
        num("MaxSlopeAngle",89);flag("AutoRotate",true);flag("UseJumpPower",true);
        flag("Jump",false);flag("Sit",false);flag("PlatformStand",false);flag("BreakJointsOnDeath",true);
        empty("DisplayName");pushDefaultEnum(L,"HumanoidRigType","R6");set("RigType");
        vector("MoveDirection",{});vector("WalkToPoint",{});none("WalkToPart");none("SeatPart");
    }else if(isClass(cls,"Attachment")){
        pushEngine(L,{},"");set("CFrame");flag("Visible",false);
    }
}
int done(lua_State* L,const string& call){
    emit(L,"call",call);return 0;
}
int returned(lua_State* L,const string& call,int count=1){
    emit(L,"call",call);rememberResult(L,call,true);return count;
}
int instanceArg(lua_State* L,int i,string_view kind){
    auto& s=session(L);
    auto a=object(L,i);
    if(!a || !s.tree.count(a->id) || !isClass(s.classes.at(a->id),kind))luaL_error(L,"expected %s",string(kind).c_str());
    return a->id;
}
std::vector<int> matching(lua_State* L,int owner,string_view cls){
    auto& s=session(L);
    std::vector<int> result;
    if(!owner)return result;
    auto& children=s.children[owner];
    if((s.boundsWork+=children.size()+1)>1000000)stop(s,"scene query budget",L);
    for(int i:children)if(isClass(s.classes.at(i),cls))result.push_back(i);
    return result;
}
int list(lua_State* L,int id,const string& call,const std::vector<int>& values){
    lua_createtable(L,int(values.size()),0);
    int index=0;
    for(int i:values){lua_getref(L,session(L).tree.at(i).ref);lua_rawseti(L,-2,++index);}
    resultTable(L,id,call,"children");return 1;
}
int reparent(lua_State* L,int child,int parent,const string& call){
    auto& s=session(L);
    int old=s.tree.at(child).parent;
    if(old==parent)return done(L,call);
    if(s.tree.at(child).locked)lockedParent(L,child,parent);
    lua_settop(L,0);
    lua_getref(L,s.tree.at(child).ref);lua_pushliteral(L,"Parent");
    if(parent)lua_getref(L,s.tree.at(parent).ref);else lua_pushnil(L);
    updateMetadata(L,child,"Parent");
    if(!parent)lua_pushlightuserdata(L,&nilMarker);
    property(L,object(L,1),"Parent",-1);
    lua_settop(L,3);
    recordChange(L,child,false,true,call,old,{},true);
    return 0;
}
int listener(lua_State* L,string_view k,const string& call){
    auto& s=session(L);
    if(k=="GetListener"){
        if(s.listenerType)lua_getref(L,s.listenerType);else pushDefaultEnum(L,"ListenerType","Camera");
        if(s.listenerValue)lua_getref(L,s.listenerValue);else lua_pushnil(L);
        return returned(L,call,2);
    }
    auto kind=itemsDB[descriptorEnum(L,2,"ListenerType","")].name;
    if(kind=="CFrame")requireEngine(L,3,Frame);
    else if(kind!="Camera"){
        int id=instanceArg(L,3,"Instance");
        if(!isClass(s.classes.at(id),"PVInstance") && !isClass(s.classes.at(id),"Attachment"))
            engineError(L,"SoundService:SetListener value given does not have a location");
    }
    if(s.listenerType)lua_unref(L,s.listenerType);
    if(s.listenerValue)lua_unref(L,s.listenerValue);
    s.listenerType=lua_ref(L,2);
    s.listenerValue=kind=="Camera"?0:lua_ref(L,3);
    return done(L,call);
}
int playback(lua_State* L,int id,string_view k,const string& call){
    auto f=worldMethods::fieldTable(L,id);
    bool play=k=="Play" || k=="play" || k=="Resume";
    std::vector<string> changed;
    lua_getfield(L,f,"Playing");
    bool wasPlaying=lua_toboolean(L,-1);
    if(wasPlaying!=play){
        lua_pushboolean(L,play);lua_setfield(L,f,"Playing");
        changed={"Playing","IsPlaying","IsPaused"};
    }
    lua_pop(L,1);
    if(wasPlaying && (k=="Stop" || k=="stop")){
        lua_getfield(L,f,"TimePosition");
        if(lua_tonumber(L,-1)!=0)changed.emplace_back("TimePosition");
        lua_pop(L,1);lua_pushnumber(L,0);lua_setfield(L,f,"TimePosition");
    }
    notifyProperties(L,id,call,changed,{},false,false,0,0,true);
    return 0;
}
int humanoid(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    int parent=s.tree.at(id).parent;
    bool active=parent && isClass(s.classes.at(parent),"Model") && worldMethods::root(s,parent);
    // Deprecated status methods in Studio have no backing Status container.
    if(k=="GetStatuses")return list(L,id,call,{});
    if(k=="AddStatus" || k=="HasStatus" || k=="RemoveStatus" ||
       k=="AddCustomStatus" || k=="HasCustomStatus" || k=="RemoveCustomStatus"){
        if(k.find("Custom")!=string_view::npos)luaL_checktype(L,2,LUA_TSTRING);
        else descriptorEnum(L,2,"Status","Poison");
        lua_pushboolean(L,false);return returned(L,call);
    }
    if(k=="GetState"){
        pushDefaultEnum(L,"HumanoidStateType",active?"Running":"None");
        return returned(L,call);
    }
    if(k=="GetStateEnabled" || k=="SetStateEnabled"){
        int which=descriptorEnum(L,2,"HumanoidStateType","");
        auto& disabled=s.disabledStates[id];
        if(k=="SetStateEnabled"){
            luaL_checkany(L,3);
            if(lua_toboolean(L,3))disabled.erase(which);else disabled.insert(which);
            return done(L,call);
        }
        lua_pushboolean(L,!disabled.count(which));
        emit(L,"call",call,-1,scalarMeta(L));rememberResult(L,call,true);return 1;
    }
    if(k=="TakeDamage" || k=="takeDamage"){
        luaL_checkany(L,2);lua_settop(L,2);lua_pushvalue(L,2);
        return assignHealth(L,id,"TakeDamage",call);
    }
    if(k=="MoveTo"){
        auto p=readV(L,2);
        bool target=!lua_isnoneornil(L,3);
        if(target)instanceArg(L,3,"BasePart");
        pushVec(L,asVec(p));property(L,object(L,1),"WalkToPoint",-1);lua_pop(L,1);
        if(target)property(L,object(L,1),"WalkToPart",3);
        else{lua_pushlightuserdata(L,&nilMarker);property(L,object(L,1),"WalkToPart",-1);lua_pop(L,1);}
        return done(L,call);
    }
    if(k=="Move"){
        auto v=readV(L,2);
        if(active){
            float n=std::sqrt(frameDot(v,v));
            auto dir=n>0?times3(v,1.f/n):V3{};
            s.walkStrength[id]=std::min(n,1.f);
            pushVec(L,asVec(dir));property(L,object(L,1),"MoveDirection",-1);lua_pop(L,1);
        }
        return done(L,call);
    }
    if(k=="GetMoveVelocity"){
        int f=worldMethods::fieldTable(L,id);
        lua_getfield(L,f,"WalkSpeed");float speed=float(luaL_checknumber(L,-1));
        lua_getfield(L,f,"MoveDirection");
        return vectorResult(L,times3(readV(L,-1),active?speed*s.walkStrength[id]:0),call);
    }
    if(k=="GetLimb" || k=="GetBodyPartR15"){
        int part=instanceArg(L,2,"BasePart");
        if(!parent || s.tree.at(part).parent!=parent)engineError(L,"Part is not a child of Humanoid");
        string_view name=s.tree.at(part).name;
        if(k=="GetBodyPartR15"){
            if(name=="HumanoidRootPart")name="RootPart";
            if(itemIndex(descriptorGroup("BodyPartR15"),name)<0)name="Unknown";
            pushDefaultEnum(L,"BodyPartR15",name);
        }else{
            string_view limb="Unknown";
            if(name=="Head")limb="Head";
            if(name=="UpperTorso" || name=="LowerTorso" || name=="Torso")limb="Torso";
            for(string_view side:{"Left","Right"})if(name.substr(0,side.size())==side){
                auto tail=name.substr(side.size());
                if(tail==" Arm" || tail=="Hand" || tail=="UpperArm" || tail=="LowerArm")limb=side=="Left"?"LeftArm":"RightArm";
                if(tail==" Leg" || tail=="Foot" || tail=="UpperLeg" || tail=="LowerLeg")limb=side=="Left"?"LeftLeg":"RightLeg";
            }
            pushDefaultEnum(L,"Limb",limb);
        }
        return returned(L,call);
    }
    if(k=="AddAccessory"){
        int child=instanceArg(L,2,"Accessory");
        return parent?reparent(L,child,parent,call):done(L,call);
    }
    auto items=matching(L,parent,"Accoutrement");
    if(k=="GetAccessories")return list(L,id,call,items);
    TagEvents pending;
    for(int item:items)destroyTree(L,item,true,pending);
    recordChildren(L,parent,false,items,call);
    deliverTags(L,pending);
    return 0;
}
Engine localFrame(lua_State* L,int id){
    int f=worldMethods::fieldTable(L,id);
    auto result=partFrame(L,f,"CFrame");lua_pop(L,1);return result;
}
Engine parentFrame(lua_State* L,int id){
    auto& s=session(L);
    Engine result;
    for(int p=s.tree.at(id).parent;p;p=s.tree.at(p).parent){
        if(++s.boundsWork>1000000)stop(s,"attachment budget",L);
        if(localPart(s,p))return compose(localFrame(L,p),result);
        if(!isClass(s.classes.at(p),"Attachment"))break;
        result=compose(localFrame(L,p),result);
    }
    return result;
}
bool writeAttachment(lua_State* L,int id,string_view k,const string& code,bool method=false){
    bool world=k.substr(0,5)=="World";
    if(world)k.remove_prefix(5);
    if(k!="Axis" && k!="SecondaryAxis" && k!="CFrame" && k!="Position" && k!="Orientation")return false;
    auto cf=localFrame(L,id);
    Engine parent;
    if(world){parent=parentFrame(L,id);cf=compose(parent,cf);}
    int arg=method?2:3;
    if(k=="CFrame")cf=requireEngine(L,arg,Frame);
    else if(k=="Position")cf.p=readV(L,arg);
    else if(k=="Orientation")cf.r=eulerBasis(times3(readV(L,arg),3.141592653589793/180),"YXZ");
    else{
        auto v=readV(L,arg);
        if(k=="Axis" && len3(v)>1e-8)cf.r[0]=frameUnit(v);
        auto z=frameCross(cf.r[0],k=="SecondaryAxis"?v:cf.r[1]);
        if(len3(z)<1e-8 && k=="Axis")z=frameCross(cf.r[0],frameCross(cf.r[2],cf.r[0]));
        if(len3(z)>1e-8)cf.r[2]=frameUnit(z);
        cf.r[1]=frameUnit(frameCross(cf.r[2],cf.r[0]),cf.r[1]);
        cf.r[2]=frameUnit(frameCross(cf.r[0],cf.r[1]),cf.r[2]);
    }
    if(world)cf=compose(inverse(parent),cf);
    pushEngine(L,cf,"");property(L,object(L,1),"CFrame",-1);lua_pop(L,1);
    std::vector<string> changes{"CFrame"};
    if(k!="CFrame")changes.emplace_back(k);
    notifyProperties(L,id,code,changes,{},false,false,0,0,method);
    return true;
}
int read(lua_State* L,int id,string_view k,const string& path){
    auto& s=session(L);
    if(!s.tree.count(id) || !s.tree.at(id).local)return 0;
    auto& cls=s.classes.at(id);
    if(cls=="Sound" && (k=="IsPlaying" || k=="IsPaused")){
        int f=worldMethods::fieldTable(L,id);lua_getfield(L,f,"Playing");
        lua_pushboolean(L,bool(lua_toboolean(L,-1))==(k=="IsPlaying"));
        emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));rememberResult(L,path);return 1;
    }
    if(cls=="Humanoid" && k=="RootPart"){
        int parent=s.tree.at(id).parent;
        lua_pushnil(L);
        if(parent && worldMethods::root(s,parent)){
            for(auto part:matching(L,parent,"BasePart"))if(s.tree.at(part).name=="HumanoidRootPart"){
                lua_getref(L,s.tree.at(part).ref);break;
            }
        }
        emit(L,"read","do local _ = "+path+" end");return 1;
    }
    if(!isClass(cls,"Attachment"))return 0;
    bool world=k.substr(0,5)=="World";
    if(world)k.remove_prefix(5);
    if(k!="Axis" && k!="SecondaryAxis" && k!="Position" && k!="Orientation" && !(world && k=="CFrame"))return 0;
    auto cf=localFrame(L,id);
    if(world)cf=compose(parentFrame(L,id),cf);
    if(k=="CFrame")return pushEngine(L,cf,path);
    if(k=="Position")return vectorResult(L,cf.p,path);
    if(k=="Orientation")return vectorResult(L,times3(extractEuler(cf.r,"YXZ"),180/3.141592653589793),path);
    return vectorResult(L,cf.r[k=="Axis"?0:1],path);
}
int attachment(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="GetConstraints"){
        if((s.boundsWork+=s.tree.size())>1000000)stop(s,"constraint query budget",L);
        std::vector<int> items;
        for(auto& [other,state]:s.tree){
            if(!state.parent || !isClass(s.classes.at(other),"Constraint"))continue;
            auto f=worldMethods::fieldTable(L,other);
            for(auto key:{"Attachment0","Attachment1"}){
                lua_getfield(L,f,key);
                auto ref=object(L,-1);bool found=ref && ref->id==id;
                lua_pop(L,1);
                if(found){items.push_back(other);break;}
            }
            lua_pop(L,1);
        }
        std::sort(items.begin(),items.end());
        return list(L,id,call,items);
    }
    if(op=="GetAxis" || op=="GetSecondaryAxis")return vectorResult(L,localFrame(L,id).r[op=="GetAxis"?0:1],call);
    writeAttachment(L,id,op.substr(3),call,true);return 0;
}
int expire(lua_State* L){
    auto& s=session(L);
    int id=lua_tointeger(L,lua_upvalueindex(1));
    if(s.tree.at(id).locked)return 0;
    int parent=s.tree.at(id).parent;
    TagEvents pending;
    destroyTree(L,id,true,pending);
    recordChildren(L,parent,false,{id},"-- Debris removed "+s.names.at(id));
    deliverTags(L,pending);
    return 0;
}
int invoke(lua_State* L,int id,string_view op,const string& call,string_view cls){
    if(cls=="Debris"){
        auto& s=session(L);
        int item=instanceArg(L,2,"Instance");
        if(!s.tree.at(item).local || serviceName(s.classes.at(item)))luaL_error(L,"expected a local instance");
        double due=taskDue(L,lua_isnoneornil(L,3)?10:luaL_checknumber(L,3));
        auto co=lua_newthread(L);
        lua_pushinteger(co,item);lua_pushcclosure(co,expire,"Debris.AddItem",1);
        enqueue(L,{co,lua_ref(L,-1),false,s.now,{}},due);
        lua_pop(L,1);
        return done(L,call);
    }
    // A headless Studio session can edit text but has no keyboard focus or scrolling input.
    if(cls=="ScrollingFrame"){
        if(op=="ResetScrollVelocity")return done(L,call);
        pushVec(L,Vec{2,{}});return returned(L,call);
    }
    if(cls=="TextBox"){
        if(op=="IsFocused"){lua_pushboolean(L,false);return returned(L,call);}
        if(op=="CaptureFocus"){
            int f=worldMethods::fieldTable(L,id);
            lua_getfield(L,f,"ClearTextOnFocus");
            if(lua_toboolean(L,-1)){lua_pushliteral(L,"");lua_setfield(L,f,"Text");}
            lua_getfield(L,f,"Text");
            int cursor=1;
            if(lua_type(L,-1)==LUA_TSTRING)for(unsigned char c:bytes(L,-1))if((c&192)!=128)++cursor;
            lua_pushinteger(L,cursor);lua_setfield(L,f,"CursorPosition");
            lua_pushinteger(L,-1);lua_setfield(L,f,"SelectionStart");
        }
        return done(L,call);
    }
    if(cls=="SoundService")return listener(L,op,call);
    if(cls=="Sound")return playback(L,id,op,call);
    if(cls=="Attachment")return attachment(L,id,op,call);
    if(cls=="Humanoid")return humanoid(L,id,op,call);
    const auto& r=*relation(cls,op);
    if(op==r.list)return list(L,id,call,matching(L,id,r.child));
    int child=instanceArg(L,2,"Instance");
    if(op==r.remove && session(L).tree.at(child).parent!=id)return done(L,call);
    return reparent(L,child,op==r.add?id:0,call);
}
} // namespace scene
