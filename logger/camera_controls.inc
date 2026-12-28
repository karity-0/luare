// Legacy camera controls and local scene queries. No renderer is involved.
namespace orbit {
bool handles(string_view op){
    return op=="Interpolate" || op=="GetPartsObscuringTarget" || op=="GetLargestCutoffDistance" || op=="ZoomToExtents" ||
        op=="SetRoll" || op=="GetRoll" || op=="GetRenderCFrame" || op=="SetCameraPanMode" ||
        op=="TiltUnits" || op=="PanUnits";
}
int visible(lua_State* L,int id,bool cutoff,const Engine& cf,const Engine& focus,const string& call){
    auto& s=session(L);
    int exclude=cutoff?2:3;
    deviceValues::require(L,exclude);
    if(!lua_istable(L,exclude))engineError(L,"Expected table argument, got %s",luaL_typename(L,exclude));
    QuerySettings q;
    q.respect=cutoff;
    for(int i=1;;i++){
        lua_rawgeti(L,exclude,i);
        if(lua_isnil(L,-1)){lua_pop(L,1);break;}
        auto o=object(L,-1);
        if(!o || !s.tree.count(o->id))engineError(L,"Unable to cast value to Object");
        if(i>4096)stop(s,"camera exclusion budget",L);
        q.lists[0].push_back(o->id);lua_pop(L,1);
    }
    std::vector<V3> points;
    if(cutoff)points.push_back(cf.p);
    else{
        deviceValues::require(L,2);
        if(!lua_istable(L,2))engineError(L,"Unable to cast %s to Array",deviceValues::typeName(L,2));
        for(int i=1;;i++){
            lua_rawgeti(L,2,i);
            if(lua_isnil(L,-1)){lua_pop(L,1);break;}
            if(i>4096)stop(s,"camera target budget",L);
            if(auto v=vec(L,-1);v && v->dims==3)points.push_back(readV(L,-1));
            lua_pop(L,1);
        }
    }
    int root=id;
    while(root && s.tree.count(root) && s.classes.at(root)!="Workspace")root=s.tree.at(root).parent;
    std::vector<int> results;
    std::unordered_set<int> seen;
    double maximum=0;
    if(root)for(const auto& target:points){
        V3 origin=cutoff?focus.p:cf.p;
        V3 delta=sub3(target,origin);
        double length=len3(delta);
        if(!(length>0 && std::isfinite(length)))continue;
        V3 direction=frameUnit(delta);
        std::vector<std::pair<double,int>> hits;
        camera::visitParts(L,root,q,false,[&](int part,const Engine& pose,V3 half,string_view shape){
            double distance=length;
            auto inverse=transposed(pose.r);
            V3 normal{};
            if(!camera::intersect(frameRotate(inverse,sub3(origin,pose.p)),frameRotate(inverse,direction),
                                  half,shape,distance,normal))return false;
            if(cutoff){
                lua_getfield(L,-1,"Transparency");
                float transparency=float(lua_tonumber(L,-1));lua_pop(L,1);
                if(transparency<.95f)maximum=std::max(maximum,length-distance-.5);
            }else hits.emplace_back(distance,part);
            return false;
        });
        std::sort(hits.begin(),hits.end());
        for(auto& hit:hits)if(seen.insert(hit.second).second)results.push_back(hit.second);
    }
    if(cutoff){lua_pushnumber(L,float(maximum));return scene::returned(L,call);}
    return scene::list(L,id,call,results);
}
int interpolate(lua_State* L,int target,const string& call,bool scriptable){
    auto& s=session(L);
    deviceValues::require(L,4);
    if(!lua_isnumber(L,4))engineError(L,"Unable to cast %s to float",deviceValues::typeName(L,4));
    double duration=float(lua_tonumber(L,4));
    for(int i=3;i>=2;--i){
        deviceValues::require(L,i);
        auto p=engine(L,i);
        if(!p || p->kind!=Frame)engineError(L,"Unable to cast %s to CoordinateFrame",deviceValues::typeName(L,i));
    }
    if(!(duration>0))engineError(L,"Interpolation time must be positive.");
    if(!scriptable)engineError(L,"Attempted to use interpolation with a camera mode other than scriptable.");
    double due=taskDue(L,duration);
    // Camera and GuiObject targets are disjoint. Reuse one local tween
    // slot for both frame fields so replacement cancels the same timer.
    int slot=-2*target;
    if(s.activeTweens.count(slot))localTween::finishGui(L,slot,true);
    auto& tw=s.tweens[slot];
    ++tw.generation;
    tw.target=target;tw.duration=duration;tw.style=0;tw.direction=0;
    tw.start=tw.last=s.now;tw.running=true;
    int fields=worldMethods::fieldTable(L,target);
    lua_newtable(L);
    for(auto k:{"CFrame","Focus"}){lua_getfield(L,fields,k);lua_setfield(L,-2,k);}
    tw.initial=lua_ref(L,-1);lua_pop(L,2);
    lua_newtable(L);
    lua_pushvalue(L,2);lua_setfield(L,-2,"CFrame");
    lua_pushvalue(L,3);lua_setfield(L,-2,"Focus");
    tw.goals=lua_ref(L,-1);lua_pop(L,1);
    auto co=lua_newthread(L);
    lua_pushinteger(co,slot);
    lua_pushcclosure(co,[](lua_State* state){
        int key=lua_tointeger(state,lua_upvalueindex(1));
        auto& t=session(state).tweens.at(key);
        int generation=t.generation;
        if(t.timer!=state)return 0;
        localTween::complete(state);
        if(t.generation==generation+1 && !t.running)
            animation::notify(state,t.target,"InterpolationFinished");
        return 0;
    },"Camera.Interpolate",1);
    enqueue(L,{co,lua_ref(L,-1),false,s.now,{}},due);
    tw.timer=co;lua_pop(L,1);
    s.activeTweens.insert(slot);
    return scene::done(L,call);
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    int f=worldMethods::fieldTable(L,id);
    auto cf=partFrame(L,f,"CFrame"),focus=partFrame(L,f,"Focus");
    lua_getfield(L,f,"CameraType");
    auto kind=enumHandle(L,-1);
    bool scriptable=kind && kind->item>=0 && itemsDB[kind->item].name=="Scriptable";
    lua_pop(L,1);
    lua_getfield(L,f,"FieldOfView");
    float vfov=float(lua_tonumber(L,-1));
    lua_pop(L,2);
    if(op=="GetPartsObscuringTarget" || op=="GetLargestCutoffDistance")
        return visible(L,id,op=="GetLargestCutoffDistance",cf,focus,call);
    if(op=="Interpolate")return interpolate(L,id,call,scriptable);
    if(op=="GetRenderCFrame" || op=="GetRoll"){
        float roll=scriptable?s.cameraRolls[id]:0;
        if(op=="GetRoll"){lua_pushnumber(L,roll);return scene::returned(L,call);}
        if(roll)cf.r=storedBasis(product3(cf.r,axisFrame(axes[2],-roll)));
        return pushEngine(L,cf,call);
    }
    if(op=="SetCameraPanMode"){
        deviceValues::item(L,2,"CameraPanMode");
        return scene::done(L,call);
    }
    if(op=="SetRoll"){
        deviceValues::require(L,2);
        if(!lua_isnumber(L,2))engineError(L,"Unable to cast %s to float",deviceValues::typeName(L,2));
        if(scriptable)s.cameraRolls[id]=float(lua_tonumber(L,2));
        return scene::done(L,call);
    }
    bool tilt=op=="TiltUnits",zoom=op=="ZoomToExtents";
    if(zoom){
        deviceValues::require(L,3);
        V3 size=readV(L,3);
        deviceValues::require(L,2);
        Engine bounds=requireEngine(L,2,Frame);
        float radius=.5f*std::max(1.f,float(len3(size)));
        float distance=radius/std::sin(vfov*camera::pi/360.f);
        focus.p=bounds.p;
        cf.p=camera::advance(focus.p,cf.r[2],distance);
        pushEngine(L,focus,"");property(L,object(L,1),"Focus",-1);lua_pop(L,1);
    }else{
        deviceValues::require(L,2);
        if(!lua_isnumber(L,2))engineError(L,"Unable to cast %s to int",deviceValues::typeName(L,2));
        double units=std::round(lua_tonumber(L,2));
        if(!std::isfinite(units) || std::abs(units)>2147483647.)units=-2147483648.;
        V3 look=times3(cf.r[2],-1);
        double pitch=std::asin(std::clamp(look[1],-1.,1.));
        double yaw=std::atan2(look[0],-look[2]);
        constexpr double rad=3.14159265358979323846/180.;
        if(tilt){
            double target=std::clamp((std::round(double(float(pitch))/(10*rad))+units)*10*rad,-81*rad,81*rad);
            if(target==pitch){lua_pushboolean(L,false);return scene::returned(L,call);}
            pitch=target;
        }else{
            if(!units)return scene::done(L,call);
            yaw=(std::round(yaw/(45*rad))+std::fmod(units,8.))*45*rad;
        }
        float y=float(yaw),p=float(pitch);
        V3 aim={std::sin(y)*std::cos(p),std::sin(p),-std::cos(y)*std::cos(p)};
        float distance=float(len3(sub3(cf.p,focus.p)));
        if(distance==0)distance=1;
        // Form the look point in world space before normalizing, preserving
        // single-precision cancellation away from the origin.
        auto dir=sub3(camera::advance(cf.p,aim,1),cf.p);
        cf.r=facing(dir,axes[1]);
        cf.p=camera::advance(focus.p,cf.r[2],distance);
    }
    pushEngine(L,cf,"");property(L,object(L,1),"CFrame",-1);lua_pop(L,1);
    std::vector<string> keys={"CFrame"};
    if(zoom)keys.push_back("Focus");
    publishProperties(L,id,keys,false,0,0,[&](const string& meta){emit(L,"call",call,-1,meta);});
    if(tilt){lua_pushboolean(L,true);return 1;}
    return 0;
}
}
