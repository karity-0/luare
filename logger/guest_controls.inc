// Local virtual input, delivered on the trace scheduler. No OS device access.
namespace guestControls {
using Packet=GuestInput::Packet;
void notify(lua_State* L,const string& name,int n){
    auto& s=session(L);
    auto i=s.input.signals.find(name);
    if(i==s.input.signals.end())return;
    int id=i->second,fire=++s.fires,first=lua_gettop(L)-n+1;
    auto listeners=s.ownedConnections[s.signals.at(id)];
    deliverSignal(L,id,fire,n,first);
    invokeListeners(L,fire,id,n,first,listeners);
}
void signal(lua_State* L,const string& name){
    lua_pushboolean(L,false);
    notify(L,name,2);
    lua_pop(L,1);
}
void dispatch(lua_State* L,const Packet& p,float dx=0,float dy=0){
    auto& s=session(L);
    auto& state=s.input;
    bool key=p.kind=="Keyboard",touch=p.kind=="Touch";
    bool button=p.kind.compare(0,11,"MouseButton")==0;
    bool down=p.state=="Begin",up=p.state=="End";
    if(key && (state.keys.count(p.key)!=0)==down)return;
    string cache=key?"key:"+p.key:touch?"touch:"+std::to_string(p.touch):"input:"+p.kind;
    virtualInput::inputObject(L,p.kind,p.key,p.state,cache);
    auto obj=object(L,-1);
    int ref=s.inputObjects.at(cache);
    auto put=[&](const char* name){property(L,obj,name,-1);lua_pop(L,1);};
    pushDefaultEnum(L,"UserInputState",p.state);put("UserInputState");
    if(!key && p.kind!="Focus"){
        auto viewport=camera::currentInput(s);
        pushVec(L,asVec({p.x,p.y-(viewport?viewport->top:0),0}));put("Position");
        pushVec(L,asVec({dx,dy,0}));put("Delta");
    }
    if(key || button){
        auto& map=key?state.keys:state.buttons;
        const string& index=key?p.key:p.kind;
        if(down)map[index]=ref;else if(up)map.erase(index);
    }
    if(state.last!=p.kind){
        state.last=p.kind;
        pushDefaultEnum(L,"UserInputType",p.kind);
        notify(L,"LastInputTypeChanged",1);
        lua_pop(L,1);
    }
    signal(L,down?"InputBegan":up?"InputEnded":"InputChanged");
    if(touch)signal(L,down?"TouchStarted":up?"TouchEnded":"TouchMoved");
    lua_pop(L,1);
}
void pointer(Session& s,const Packet& p){
    // A later explicit --view-at event supersedes the synthetic position.
    auto view=camera::currentInput(s);
    ViewInput next=view?*view:ViewInput{1280,720,-1,-1,0,0,.5f};
    auto pixel=[](double n){return int(std::clamp(n,-1e8,1e8));};
    next.x=pixel(p.x);next.y=pixel(p.y);
    int frame=int(std::clamp(std::floor(s.now/s.frameTime()+1e-7),0.,2147483647.));
    s.views[frame]=next;
}
void flush(lua_State* L){
    auto& s=session(L);
    auto& a=s.input;
    if(a.pending.empty())return;
    luaL_checkstack(L,24,"input events");
    std::vector<Packet> batch;
    batch.swap(a.pending);
    // Movement is flushed after discrete events in the same frame.
    std::stable_partition(batch.begin(),batch.end(),[](const Packet& p){return p.kind!="MouseMovement";});
    for(auto p:batch){
        if(!a.focused){
            a.focused=true;
            dispatch(L,Packet{"Focus","None","Begin"});
        }
        if(p.kind=="Keyboard"){dispatch(L,p);continue;}
        auto v=camera::currentInput(s);
        float x=v?v->x:-1,y=v?v->y:-1;
        if(p.relative){p.x+=x;p.y+=y;}
        if(p.kind=="Touch"){
            bool first=p.state=="Begin",last=p.state=="End";
            auto& prev=a.touches[p.touch];
            float dx=first?0:p.x-prev.first,dy=first?0:p.y-prev.second;
            prev={p.x,p.y};
            if(first && !a.primary)a.primary=p.touch;
            if(a.primary==p.touch){
                pointer(s,p);
                // The primary touch also drives the emulated mouse button.
                const string button="MouseButton1";
                if(first){
                    virtualInput::inputObject(L,button,"None","Begin","touchMouse");
                    auto handle=object(L,-1);
                    pushDefaultEnum(L,"UserInputState","Begin");property(L,handle,"UserInputState",-1);lua_pop(L,1);
                    auto view=camera::currentInput(s);
                    pushVec(L,asVec({p.x,p.y-(view?view->top:0),0}));property(L,handle,"Position",-1);lua_pop(L,1);
                    a.buttons[button]=s.inputObjects.at("touchMouse");
                    lua_pop(L,1);
                }
                if(!first){
                    lua_getref(L,s.inputObjects.at("touchMouse"));
                    auto handle=object(L,-1);
                    auto view=camera::currentInput(s);
                    pushVec(L,asVec({p.x,p.y-(view?view->top:0),0}));property(L,handle,"Position",-1);lua_pop(L,1);
                    if(last){
                        pushDefaultEnum(L,"UserInputState","End");property(L,handle,"UserInputState",-1);lua_pop(L,1);
                        a.primary=0;a.buttons.erase(button);
                    }
                    lua_pop(L,1);
                }
            }
            if(last && (dx!=0 || dy!=0)){
                p.state="Change";dispatch(L,p,dx,dy);p.state="End";
            }
            dispatch(L,p,dx,dy);
            if(last)a.touches.erase(p.touch);
        }else{
            pointer(s,p);
            dispatch(L,p,p.x-x,p.y-y);
        }
    }
}

using deviceValues::require;
bool flag(lua_State* L,int slot){
    require(L,slot);
    if(lua_isboolean(L,slot))return lua_toboolean(L,slot);
    if(lua_type(L,slot)==LUA_TNUMBER)return lua_tonumber(L,slot)!=0;
    engineError(L,"Unable to cast %s to bool",localData::castName(L,slot));
}
string item(lua_State* L,int i,const char* group){
    if(lua_istable(L,i))engineError(L,"Unable to cast %s to %s",localData::castName(L,i),group);
    return string(itemsDB[deviceValues::item(L,i,group)].name);
}
void point(lua_State* L,int slot,Packet& p){
    require(L,slot);
    auto v=vec(L,slot);
    if(!v || v->dims!=2)engineError(L,"Unable to cast %s to Vector2",localData::castName(L,slot));
    if(!std::isfinite(v->v[0]) || !std::isfinite(v->v[1]))engineError(L,"Expected finite position");
    p.x=v->v[0];p.y=v->v[1];
}
int send(lua_State* L,string_view op,const string& call){
    auto& s=session(L);
    auto& input=s.input;
    Packet p;
    if(op=="SendKey"){
        bool repeat=!lua_isnoneornil(L,4) && flag(L,4);
        p.kind="Keyboard";p.key=item(L,3,"KeyCode");p.state=flag(L,2)?"Begin":"End";
        if(p.key=="Escape" || p.key=="Tab" || p.key=="F7" || p.key=="F9")
            engineError(L,"VirtualInput::SendKey: key is permanently bound to a CoreGUI core action. VirtualInput cannot process this key.");
        if(repeat && p.key!="Backspace" && p.key!="Delete" && p.key!="Left" && p.key!="Right" &&
           p.key!="Up" && p.key!="Down" && p.key!="Return")
            engineError(L,"VirtualInput::SendKey: isRepeatedKey is only valid for text manipulation keys.");
    }else if(op=="SendTextInput"){
        require(L,2); // No OS text sink, IME, or host window.
        return scene::done(L,call);
    }else if(op=="SendTouch"){
        point(L,4,p);p.kind="Touch";p.state=item(L,3,"UserInputState");
        clientServices::numeric(L,2,"int");
        double n=std::round(lua_isboolean(L,2)?double(lua_toboolean(L,2)):lua_tonumber(L,2));
        if(!(n>0 && n<=2147483647))engineError(L,"VirtualInput::SendTouch: touchId must be a positive integer.");
        p.touch=int(n);
        if(p.state!="Begin" && p.state!="Change" && p.state!="End")
            engineError(L,"VirtualInput::SendTouch: state must be Begin, Change or End.");
        if(input.queuedTouches.count(p.touch)){
            if(p.state=="Begin")engineError(L,"VirtualInput::SendTouch: touchId %d is already down.",p.touch);
            if(p.state=="End")input.queuedTouches.erase(p.touch);
        }else{
            if(p.state!="Begin")engineError(L,"VirtualInput::SendTouch: touchId %d is not down.",p.touch);
            input.queuedTouches.insert(p.touch);
        }
    }else if(op=="SendMouseButton"){
        if(!lua_isnoneornil(L,5))clientServices::numeric(L,5,"int");
        bool down=flag(L,4);p.kind=item(L,3,"UserInputType");point(L,2,p);
        if(p.kind!="MouseButton1" && p.kind!="MouseButton2" && p.kind!="MouseButton3")
            engineError(L,"VirtualInput::SendMouseButton: unsupported button type.");
        if(bool(input.queuedButtons.count(p.kind))==down)engineError(L,"VirtualInput::SendMouseButton: duplicate button state.");
        if(down)input.queuedButtons.insert(p.kind);else input.queuedButtons.erase(p.kind);
        p.state=down?"Begin":"End";
    }else if(op=="SendPointerAction"){
        offlineCalls::dict(L,3);point(L,2,p);
        lua_rawgetfield(L,3,"Pan");
        auto pan=vec(L,-1);
        if(!lua_isnil(L,-1) && (!pan || pan->dims!=2))engineError(L,"Variant cast failed");
        lua_pop(L,1);
        return scene::done(L,call);
    }else{
        point(L,2,p);p.kind="MouseMovement";p.relative=op=="SendMouseDelta";
        if(p.relative){
            int table=worldMethods::fieldTable(L,input.owner);
            lua_getfield(L,table,"MouseBehavior");
            auto behavior=enumHandle(L,-1);
            bool unlocked=!behavior || behavior->item<0 || itemsDB[behavior->item].name=="Default";
            lua_pop(L,2);
            if(unlocked)engineError(L,"VirtualInput::SendMouseDelta: cursor is not locked.");
        }
    }
    if(input.pending.size()>=1024 || ++input.delivered>8192)stop(s,"virtual input budget",L);
    input.pending.push_back(p);
    virtualFrame::request(L,s.now+s.frameTime());
    return scene::done(L,call);
}
int activate(lua_State* L,string_view op,const string& call){
    bool bind=op=="BindActivate";
    if(!bind && !lua_isnoneornil(L,3))item(L,3,"KeyCode");
    auto type=item(L,2,"UserInputType");
    if(type=="None")engineError(L,"ContextActionService:%s called with Enum.UserInputType.None, must be some other input type.",string(op).c_str());
    if(bind)for(int i=3;i<=lua_gettop(L);++i){
        auto key=enumHandle(L,i);
        if(!key || key->group!=descriptorGroup("KeyCode") || key->item<0)
            engineError(L,"ContextActionService:BindActivate called with an invalid keyCode (should be Enum.KeyCode)");
    }
    return scene::done(L,call);
}

bool handles(const string& c,string_view op){
    if(c=="VirtualInput")return op=="SendKey" || op=="SendMouseButton" || op=="SendMouseDelta" || op=="SendMousePosition" ||
        op=="SendTextInput" || op=="SendTouch" || op=="SendPointerAction";
    if(c=="ContextActionService")return op=="BindActivate" || op=="UnbindActivate";
    if(c=="GamepadService")return op=="EnableGamepadCursor" || op=="DisableGamepadCursor";
    if(c=="TestService")return op=="Check" || op=="Fail" || op=="Require" || op=="Warn" || op=="Message" ||
        op=="Done" || op=="Error" || op=="Checkpoint";
    if(c=="FunctionalTest")return op=="Pass" || op=="Passed" || op=="Failed" || op=="Warn" || op=="Error";
    if(c=="Dragger")return op=="MouseDown" || op=="MouseUp" || op=="MouseMove" || op=="AxisRotate";
    if(c=="GenerationService")return op=="GenerateModelAsync" || op=="GenerateMeshAsync" ||
        op=="LoadGeneratedMeshAsync" || op=="SegmentMeshAsync";
    if(c=="TextGenerator")return op=="GenerateTextAsync";
    if(c=="MLService")return op=="CreateSessionAsync";
    if(c=="GeneratedFolder")return op=="SetPrimaryPart";
    if(c=="ProceduralModel")return op=="WaitForGenerationAsync";
    if(c=="FluidForceSensor" && op=="EvaluateAsync")return true;
    if(op=="Sense")return isClass(c,"SensorBase");
    if(c=="DebuggerManager")return op=="AddDebugger";
    return c=="SkateboardPlatform" && op=="ApplySpecificImpulse";
}
void init(lua_State* L,Object* obj,const string& c){
    auto put=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
    if(c=="FunctionalTest" || c=="GeneratedFolder"){
        auto name=c=="FunctionalTest"?"Instance":"Folder";
        session(L).tree.at(obj->id).name=name;
        lua_pushstring(L,name);put("Name");
    }
    if(c=="TextGenerator"){
        lua_pushnumber(L,0);put("Seed");
        lua_pushnumber(L,.7f);put("Temperature");
        lua_pushnumber(L,.9f);put("TopP");
        lua_pushliteral(L,"");put("SystemPrompt");
    }
    if(!isClass(c,"SensorBase"))return;
    pushDefaultEnum(L,"SensorUpdateType","OnRead");put("UpdateType");
    if(c=="BuoyancySensor"){
        for(auto key:{"TouchingSurface","FullySubmerged"}){lua_pushboolean(L,false);put(key);}
    }else if(c=="AtmosphereSensor"){
        lua_pushnumber(L,0);put("AirDensity");pushVec(L,asVec({}));put("RelativeWindVelocity");
    }else if(c=="ControllerPartSensor"){
        lua_pushlightuserdata(L,&nilMarker);put("SensedPart");
        pushVec(L,asVec({0,1,0}));put("HitNormal");
        pushEngine(L,{},"");put("HitFrame");lua_pushnumber(L,0);put("SearchDistance");
        pushDefaultEnum(L,"SensorMode","Floor");put("SensorMode");
    }else if(c=="FluidForceSensor"){
        for(auto key:{"Force","Torque","CenterOfPressure","BuoyancyForce","BuoyancyTorque"}){pushVec(L,asVec({}));put(key);}
    }
}
void vector3(lua_State* L,int i){
    require(L,i);
    auto v=vec(L,i);
    if(!v || v->dims!=3)engineError(L,"Unable to cast %s to Vector3",localData::castName(L,i));
}
int drag(lua_State* L,int id,string_view op,const string& call){
    auto& active=session(L).dragging;
    if(op=="AxisRotate"){
        if(!lua_isnoneornil(L,2))item(L,2,"Axis");
    }else if(op=="MouseDown"){
        require(L,4);
        if(!lua_istable(L,4))engineError(L,"Expected table argument, got %s",luaL_typename(L,4));
        int n=offlineCalls::array(L,4,true);
        vector3(L,3);
        int hit=clientPlayer::instanceArg(L,2);
        if(active.count(id))engineError(L,"Call to LuaDragger::mouseDown when already dragging");
        bool found=false;
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,4,i);
            auto obj=object(L,-1);
            found=found || (obj && hit==obj->id);
            lua_pop(L,1);
        }
        if(!found)engineError(L,"Mouse part needs to be in the list of drag parts when you call Dragger::MouseDown");
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,4,i);
            auto obj=object(L,-1);
            if(!obj || !isClass(session(L).classes.at(obj->id),"BasePart"))
                engineError(L,"Only Part objects should be passed to a Dragger:MouseDown function");
            lua_pop(L,1);
        }
        active.insert(id);
    }else if(op=="MouseMove"){
        require(L,2);
        if(!engineType(L,2) || string_view(engineType(L,2))!="Ray")
            engineError(L,"Unable to cast %s to Ray",localData::castName(L,2));
        if(!active.count(id))engineError(L,"Call to LuaDragger::mouseMove without mouseDown");
    }else if(!active.erase(id))engineError(L,"Call to LuaDragger::mouseUp without mouseDown");
    // No physical constraints are solved by the offline trace.
    return scene::done(L,call);
}
int generation(lua_State* L,int id,const string& c,string_view op,const string& call){
    using offlineCalls::dict;
    if(c=="TextGenerator"){
        dict(L,2);
        if(!inModel(session(L),id))engineError(L,"TextGenerator must be parented into the DataModel.");
        lua_rawgetfield(L,2,"UserPrompt");
        if(!lua_isnil(L,-1) && lua_type(L,-1)!=LUA_TSTRING)engineError(L,"UserPrompt should be a string.");
        lua_pop(L,1);
        lua_rawgetfield(L,2,"ContextToken");
        if(!lua_isnil(L,-1) && lua_type(L,-1)!=LUA_TSTRING)engineError(L,"ContextToken should be a string.");
        lua_pop(L,1);
        // Preserve the response schema without sending the prompt or inventing generated text.
        lua_createtable(L,0,3);
        for(auto field:{"GeneratedText","Model","ContextToken"}){
            lua_pushliteral(L,"");lua_rawsetfield(L,-2,field);
        }
        resultTable(L,id,call,"textResponse",0,R"(,"external":true,"operation":"GenerateTextAsync","delivery":"not_sent","modeled":"offline schema","placeholder":true)");
        return 1;
    }else if(c=="MLService"){
        require(L,2);
        engineError(L,"MLService is not enabled");
    }else if(op=="LoadGeneratedMeshAsync"){
        require(L,2);
        if(lua_type(L,2)!=LUA_TSTRING || !lua_objlen(L,2))engineError(L,"Unable to replicate mesh");
    }else if(op=="GenerateMeshAsync"){
        if(!lua_isnoneornil(L,5))clientServices::callback(L,5);
        dict(L,4);offlineCalls::player(L,3);dict(L,2);
    }else{
        if(!lua_isnoneornil(L,4))dict(L,4);
        dict(L,3);
        if(op=="SegmentMeshAsync")mediaServices::asInstance(L,2,"MeshPart");
        else dict(L,2);
    }
    return -1;
}

int tests(lua_State* L,int id,const string& c,string_view op,const string& call){
    auto& s=session(L);
    bool failed=false;
    if(c=="FunctionalTest"){
        if(!inModel(s,id))engineError(L,"Can't find TestService");
        failed=op!="Pass" && op!="Passed";
    }else{
        if(op=="Done")return scene::done(L,call);
        bool conditional=op=="Check" || op=="Warn" || op=="Require";
        int msg=conditional?3:2;
        if(!lua_isnoneornil(L,msg+2))clientServices::numeric(L,msg+2,"int");
        if(!lua_isnoneornil(L,msg+1))clientPlayer::instanceArg(L,msg+1);
        require(L,msg);
        if(op=="Message" || op=="Checkpoint")return scene::done(L,call);
        failed=!conditional || !flag(L,2);
    }
    ++s.checkCount;
    if(failed)++(op=="Warn"?s.checkWarnings:s.checkErrors);
    return scene::done(L,call);
}
// Integrate normal drag in the supplied part frame. This estimates surface
// loads, not buoyancy or an engine mesh. The trace marks this approximation.
int evaluateFluid(lua_State* L,int id,const string& call){
    auto& s=session(L);
    int part=s.tree.at(id).parent;
    int world=worldMethods::root(s,part);
    auto empty=[&](){
        for(int i=0;i<3;i++)pushVec(L,asVec({}));
        return scene::returned(L,call,3);
    };
    if(!world || s.classes.at(world)!="Workspace" || !isClass(s.classes.at(part),"BasePart"))return empty();
    int fields=worldMethods::fieldTable(L,part);
    lua_getfield(L,fields,"EnableFluidForces");
    bool enabled=lua_toboolean(L,-1);lua_pop(L,1);
    if(!enabled){lua_pop(L,1);return empty();}
    lua_getfield(L,fields,"Size");
    if(!vec(L,-1)){lua_pop(L,2);return -1;}
    auto size=readV(L,-1);lua_pop(L,1);
    lua_getfield(L,fields,"Shape");
    auto item=enumHandle(L,-1);
    bool ball=item && item->item>=0 && string_view(itemsDB[item->item].name)=="Ball";
    lua_pop(L,2);
    fields=worldMethods::fieldTable(L,world);
    lua_getfield(L,fields,"AirDensity");double density=lua_tonumber(L,-1);lua_pop(L,2);
    auto frame=*engine(L,4);
    density*=std::pow(.05,std::clamp(frame.p[1]/100000.,0.,1.));
    auto inverse=transposed(frame.r);
    V3 velocity=rotate3(inverse,readV(L,2)),spin=rotate3(inverse,readV(L,3));
    V3 force{},torque{};
    if(ball){
        // Projected drag for a smooth sphere, integrated over the surface.
        double diameter=*std::min_element(size.begin(),size.end());
        force=times3(velocity,-density*len3(velocity)*diameter*diameter*std::acos(-1.)/6);
    }else{
        // Approximate the observed changes in surface tessellation with
        // symmetric samples at one and two sixths of each edge. Integrate
        // at most 72 points, regardless of object dimensions or velocity.
        auto [lo,hi]=std::minmax_element(size.begin(),size.end());
        bool thinPlate=*hi>=5*(*lo) && size[0]+size[1]+size[2]-*hi-*lo>=5*(*lo);
        for(int i=0;i<3;++i){
            int j=(i+1)%3,k=(i+2)%3;
            double area=size[j]*size[k];
            double shortEdge=std::min(size[j],size[k]),longEdge=std::max(size[j],size[k]);
            bool broad=size[i]<4*(*lo)/3 && longEdge>=4*size[i]/3 && longEdge<8*shortEdge;
            int samples=broad?3:thinPlate?2:1;
            for(int sample=0;sample<samples;sample++)
            for(int side:{-1,1})for(int u:{-1,1})for(int v:{-1,1}){
                V3 pos{},df{};
                pos[i]=side*size[i]*.5;
                pos[j]=u*size[j]*(sample==0?1.:2.)/6;
                pos[k]=v*size[k]*(sample==samples-1?1.:2.)/6;
                V3 flow=plus3(velocity,cross3(spin,pos));
                df[i]=-density*area*flow[i]*len3(flow)/(8*samples);
                force=plus3(force,df);
                torque=plus3(torque,cross3(pos,df));
            }
        }
    }
    double square=inner3(force,force);
    auto center=frame.p;
    if(square>0)center=plus3(center,rotate3(frame.r,times3(cross3(force,torque),1/square)));
    pushVec(L,asVec(rotate3(frame.r,force)));
    pushVec(L,asVec(rotate3(frame.r,torque)));
    pushVec(L,asVec(center));
    emit(L,"call",call,-1,R"(,"modeled":"approximate surface drag","approximate":true)");
    rememberResult(L,call,true,3);
    return 3;
}
int invoke(lua_State* L,int id,const string& c,string_view op,const string& call){
    auto& s=session(L);
    if(c=="VirtualInput")return send(L,op,call);
    if(c=="ContextActionService")return activate(L,op,call);
    if(c=="TestService" || c=="FunctionalTest")return tests(L,id,c,op,call);
    if(c=="Dragger")return drag(L,id,op,call);
    if(c=="MLService" || c=="GenerationService" || c=="TextGenerator")return generation(L,id,c,op,call);
    if(c=="DebuggerManager"){
        int target=clientPlayer::instanceArg(L,2);
        if(!target || !isClass(s.classes.at(target),"LuaSourceContainer"))engineError(L,"Can only add debugger for a Script");
        return -1;
    }
    if(c=="GamepadService"){
        if(op=="EnableGamepadCursor" && !lua_isnoneornil(L,2))clientPlayer::instanceArg(L,2);
        // This profile has no attached gamepad.
        return scene::done(L,call);
    }
    if(c=="ProceduralModel"){
        if(!inModel(s,id))engineError(L,"ProceduralModel outside the DataModel will not generate, can't wait for generation.");
        int f=worldMethods::fieldTable(L,id);lua_getfield(L,f,"Generator");
        bool empty=lua_isnil(L,-1) || lua_touserdata(L,-1)==&nilMarker;
        lua_pop(L,2);
        if(!empty)return -1;
        lua_pushboolean(L,true);return scene::returned(L,call);
    }
    if(c=="GeneratedFolder"){
        clientPlayer::instanceArg(L,2);
        return scene::done(L,call);
    }
    if(op=="EvaluateAsync"){
        require(L,4);
        if(!engine(L,4) || engine(L,4)->kind!=Frame)engineError(L,"Unable to cast %s to CoordinateFrame",localData::castName(L,4));
        vector3(L,3);vector3(L,2);
        return evaluateFluid(L,id,call);
    }
    if(op=="ApplySpecificImpulse")vector3(L,2);
    return scene::done(L,call);
}
} // namespace guestControls
