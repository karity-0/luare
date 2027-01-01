// Local tweens use virtual task time. No render loop or host timer is created.
int assignField(lua_State*,bool);
namespace localTween {
int apply(lua_State* L){return assignField(L,true);}
const char* family(const string& cls,string_view op){
    if((op=="TweenPosition" || op=="TweenSize" || op=="TweenSizeAndPosition") && isClass(cls,"GuiObject"))return "GuiObject";
    if(cls=="TweenService" && op=="Create")return "TweenService";
    if((cls=="Tween" || cls=="TweenBase") && (op=="Pause" || op=="Play" || op=="Cancel"))return "TweenBase";
    return nullptr;
}
void state(lua_State* L,int id,string_view name){
    lua_getref(L,session(L).tree.at(id).ref);
    pushDefaultEnum(L,"PlaybackState",name);
    property(L,object(L,-2),"PlaybackState",-1);lua_pop(L,2);
}
// Use the engine's variant names in Create diagnostics. Never call guest
// conversion or iterator metamethods while checking the goal table.
string_view variant(lua_State* L,int index){
    if(lua_type(L,index)==LUA_TNUMBER)return "double";
    if(lua_isboolean(L,index))return "bool";
    if(lua_istable(L,index)){
        if(index<0)index+=lua_gettop(L)+1;
        lua_pushnil(L);
        if(!lua_next(L,index))return "Array";
        bool dictionary=lua_type(L,-2)!=LUA_TNUMBER;
        lua_pop(L,2);
        return dictionary?"Dictionary":"Array";
    }
    if(enumHandle(L,index))return "token";
    if(auto u=uiValue(L,index);u && u->kind==UiKind::Brick)return "int";
    if(contentValue(L,index))return "Content";
    auto name=propertyInputType(L,index);
    return string_view(name)=="CFrame"?"CoordinateFrame":name;
}
bool numberType(string_view type){
    return type=="double" || type=="float" || type=="int" || type=="int64";
}
void validateGoal(lua_State* L,LocalTween& tw,const string& cls,string_view key){
    string field(key);
    if(auto gate=propertyGate(cls,key))
        engineError(L,"The current thread cannot tween '%s' (lacking capability %s)",
                    field.c_str(),gate->read?gate->read:gate->write);
    auto rule=propertyRule(cls,key);
    auto& name=session(L).tree.at(tw.target).name;
    if(rule && rule->readOnly)
        engineError(L,"TweenService:Create property named '%s' on object '%s' is read only",field.c_str(),name.c_str());
    auto prop=catalog(propertyTypes,cls+"."+field);
    string_view type=prop?prop->type:rule?rule->type:string_view{};
    if(catalog(classesDB,type))type="DescribedBase";
    if(type.substr(0,5)=="Enum."){
        // The engine exposes enum-backed integers and token properties as
        // different variant kinds to TweenService.
        type=(isClass(cls,"BasePart") || cls=="Humanoid")?"int":"token";
    }
    if(type=="CFrame")type="CoordinateFrame";
    auto actual=variant(L,-1);
    bool numeric=numberType(type);
    bool scalar=numeric || type=="bool";
    bool compatible=scalar?(actual=="double" || actual=="bool"):type==actual;
    if(type.empty()){
        // Keep support for value types not declared in this catalog.
        if(actual=="double" || actual=="bool" || vec(L,-1) || uiValue(L,-1) || actual=="CoordinateFrame")return;
        luaL_error(L,"TweenService:Create property type mismatch");
    }
    if(type=="BrickColor"){compatible=actual=="int";type="int";scalar=false;}
    if(type=="ContentId"){compatible=false;type="Content";}
    if(!compatible)
        engineError(L,"TweenService:Create property named '%s' cannot be tweened due to type mismatch (property is a '%s', but given type is '%s')",
                    field.c_str(),type.data(),actual.data());
    if(!scalar && type!="CoordinateFrame" && type!="Vector2" && type!="Vector3" &&
       type!="Color3" && type!="UDim" && type!="UDim2" && type!="Rect")
        engineError(L,"TweenService:Create property named '%s' on object '%s' is not a data type that can be tweened",
                    field.c_str(),name.c_str());
    if(scalar && (numeric!=(actual=="double")))tw.castFailure=true;
    if((type=="int" || type=="int64") && actual=="double"){
        double n=std::trunc(lua_tonumber(L,-1));
        lua_pop(L,1);lua_pushnumber(L,n==0?0.:n);
    }
}
int create(lua_State* L,const string& call){
    auto& s=session(L);
    int target=scene::instanceArg(L,2,"Instance");
    auto info=descriptor(L,3);
    if(!info || !info->tween)luaL_error(L,"expected TweenInfo");
    luaL_checktype(L,4,LUA_TTABLE);
    const auto& cls=s.classes.at(target);
    LocalTween tw;
    tw.target=target;tw.delay=std::max(0.f,info->delay);tw.duration=std::max(0.f,info->duration);
    tw.reverse=info->reverse;tw.repeat=info->repeat;
    tw.style=itemsDB[info->first].value;tw.direction=itemsDB[info->second].value;
    if(tw.style>10 || !std::isfinite(info->duration) || !std::isfinite(info->delay))
        luaL_error(L,"unsupported tween parameters");
    lua_newtable(L);
    int goals=lua_gettop(L);
    int n=0;
    lua_pushnil(L);
    while(lua_next(L,4)){
        if(++n>128)stop(s,"tween property budget",L);
        luaL_checktype(L,-2,LUA_TSTRING);
        auto k=bytes(L,-2);
        if(k.size()>255 || k.find(char(0))!=string_view::npos || !declaresMember(cls,k,instanceProperties) || nonScriptable(cls,k))
            engineError(L,"TweenService:Create no property named '%s' for object '%s'",string(k.substr(0,255)).c_str(),cls.c_str());
        validateGoal(L,tw,cls,k);
        lua_pushvalue(L,-2);lua_pushvalue(L,-2);lua_rawset(L,goals);lua_pop(L,1);
    }
    tw.goals=lua_ref(L,goals);
    auto label=makeObject(L,{},"tween");
    auto obj=object(L,-1);
    instance(L,obj,"Tween");localInstance(L,obj);
    property(L,obj,"Instance",2);property(L,obj,"TweenInfo",3);
    s.tweens.emplace(obj->id,tw);
    state(L,obj->id,"Begin");
    emit(L,"call","local "+label+" = "+call);
    s.producers[obj->id]=s.events;
    return 1;
}
void blend(lua_State* L,int start,int goal,float x){
    if(x==1 || lua_isnil(L,start)){lua_pushvalue(L,goal);return;}
    if(x==0){lua_pushvalue(L,start);return;}
    if(lua_type(L,start)==LUA_TNUMBER && lua_type(L,goal)==LUA_TNUMBER){
        double a=lua_tonumber(L,start),b=lua_tonumber(L,goal);
        lua_pushnumber(L,a+(b-a)*x);return;
    }
    if(auto a=vec(L,start)){
        auto b=vec(L,goal);
        if(b && a->dims==b->dims){
            Vec out{a->dims,{}};
            for(int i=0;i<a->dims;i++)out.v[i]=a->v[i]+(b->v[i]-a->v[i])*x;
            pushVec(L,out);return;
        }
    }
    if(auto a=engine(L,start)){
        auto b=engine(L,goal);
        if(b && a->kind==Frame && b->kind==Frame){
            Engine out;out.p=plus3(a->p,times3(sub3(b->p,a->p),x));
            out.r=interpolateBasis(a->r,b->r,x);pushEngine(L,out,"");return;
        }
    }
    if(auto a=uiValue(L,start)){
        auto b=uiValue(L,goal);
        if(b && a->kind==b->kind){
            UiValue out{a->kind};
            for(int i=0;i<components(out);i++){
                out.v[i]=a->v[i]+(b->v[i]-a->v[i])*x;
                if((a->kind==UiKind::Size || a->kind==UiKind::Dimension) && i%2)out.v[i]=std::round(out.v[i]);
            }
            pushUI(L,out);return;
        }
    }
    lua_pushvalue(L,x<.5f?start:goal);
}
double period(const LocalTween& t){return t.delay+t.duration*(t.reverse?2:1);}
void sample(lua_State* L,int id,bool final){
    auto& s=session(L);
    auto& t=s.tweens.at(id);
    if(t.castFailure || !t.running || (!final && t.last==s.now) || (id>0 && s.tree.at(id).locked) || s.tree.at(t.target).locked)return;
    t.last=s.now;
    double elapsed=std::max(0.,s.now-t.start),cycle=period(t);
    double time=cycle>0?std::fmod(elapsed,cycle):0;
    bool finished=final || (t.repeat>=0 && elapsed>=cycle*(1.+t.repeat));
    if(!finished && time<t.delay){state(L,id,"Delayed");return;}
    if(!final && id>0)state(L,id,"Playing");
    float x=t.duration>0?float((time-t.delay)/t.duration):1.f;
    if(t.reverse && x>1)x=2-x;
    if(finished)x=t.reverse?0.f:1.f;
    x=std::clamp(x,0.f,1.f);
    auto ease=[&](float v){return serviceValues::easeIn(v,t.style);};
    x=t.direction==0?ease(x):t.direction==1?1-ease(1-x):
        x<.5f?.5f*ease(2*x):1-.5f*ease(2*(1-x));
    if(!lua_checkstack(L,14))stop(s,"tween stack budget",L);
    int generation=t.generation,top=lua_gettop(L);
    lua_getref(L,s.tree.at(t.target).ref);int target=lua_gettop(L);
    lua_getref(L,t.initial);int initial=lua_gettop(L);
    lua_getref(L,t.goals);int goals=lua_gettop(L);
    lua_pushnil(L);
    while(lua_next(L,goals)){
        if(t.generation!=generation || !t.running)break;
        if(++s.boundsWork>1000000)stop(s,"tween update budget",L);
        int goal=lua_gettop(L);
        lua_pushvalue(L,goal-1);lua_rawget(L,initial);
        if(!lua_isnil(L,-1) || finished){
            lua_pushcfunction(L,apply,"Tween.Update");
            lua_pushvalue(L,target);
            lua_pushvalue(L,goal-1);
            blend(L,goal+1,goal,x);
            lua_call(L,3,0);
        }
        lua_pop(L,2);
    }
    lua_settop(L,top);
}
void refresh(lua_State* L,int owner){
    auto& s=session(L);
    if(s.activeTweens.empty())return;
    if((s.boundsWork+=s.activeTweens.size())>1000000)stop(s,"tween sampling budget",L);
    std::vector<int> pending;
    for(int id:s.activeTweens)if(id==owner || s.tweens.at(id).target==owner)pending.push_back(id);
    for(int id:pending)sample(L,id,false);
}
void finish(lua_State* L,int id,const string& code,bool cancel){
    auto& s=session(L);
    auto& t=s.tweens.at(id);
    s.activeTweens.erase(id);
    t.running=t.paused=false;t.elapsed=0;
    state(L,id,cancel?"Cancelled":"Completed");
    if(!t.signal){emit(L,"call",code);return;}
    lua_settop(L,0);lua_getref(L,s.tree.at(id).ref);
    pushDefaultEnum(L,"PlaybackState",cancel?"Cancelled":"Completed");
    fireOwnedSignal(L,id,code,t.signal,1);
}
// Legacy GuiObject tweens use two independent property slots. A combined
// call owns both slots, with the completion callback on the Size slot.
void finishGui(lua_State* L,int id,bool cancel){
    auto& s=session(L);
    auto& tw=s.tweens.at(id);
    s.activeTweens.erase(id);
    tw.running=false;++tw.generation;
    if(tw.timer){
        auto scheduled=s.scheduled.find(tw.timer);
        if(scheduled!=s.scheduled.end())removePending(L,scheduled->second);
        tw.timer=nullptr;
    }
    if(tw.callback){
        if(!s.tree.at(tw.target).locked){
            auto co=lua_newthread(L);
            lua_singlestep(co,1);
            lua_getref(co,tw.callback);
            Job job{co,lua_ref(L,-1),false,s.now,{}};
            lua_pop(L,1);
            pushDefaultEnum(L,"TweenStatus",cancel?"Canceled":"Completed");
            job.args.push_back(lua_ref(L,-1));lua_pop(L,1);
            enqueue(L,std::move(job),s.now);
        }
        lua_unref(L,tw.callback);tw.callback=0;
    }
    if(tw.initial)lua_unref(L,tw.initial);
    if(tw.goals)lua_unref(L,tw.goals);
    tw.initial=tw.goals=0;
}
int complete(lua_State* L){
    auto& s=session(L);
    int id=lua_tointeger(L,lua_upvalueindex(1));
    auto& t=s.tweens.at(id);
    if(t.timer!=L)return 0;
    t.timer=nullptr;
    if(id<0){
        int generation=t.generation;
        sample(L,id,true);
        if(generation==t.generation)finishGui(L,id,false);
        return 0;
    }
    if(s.tree.at(id).locked || s.tree.at(t.target).locked){
        s.activeTweens.erase(id);t.running=false;return 0;
    }
    if(t.castFailure){
        finish(L,id,"-- "+s.names.at(id)+" cancelled: Variant cast failed",true);
        return 0;
    }
    auto generation=t.generation;
    sample(L,id,true);
    if(generation==t.generation)finish(L,id,"-- "+s.names.at(id)+" completed",false);
    return 0;
}
int gui(lua_State* L,int target,string_view op,const string& call){
    auto& s=session(L);
    bool size=op!="TweenPosition",position=op!="TweenSize";
    int first=size && position?4:3;
    for(int i=2;i<first;i++){
        if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
        auto v=uiValue(L,i);
        if(!v || v->kind!=UiKind::Size)engineError(L,"Unable to cast %s to UDim2",lua_type(L,i)==LUA_TNUMBER?"double":luaL_typename(L,i));
    }
    auto value=[&](int i,string_view group,string_view fallback){
        int item=-1;
        if(lua_isnoneornil(L,i))item=itemIndex(descriptorGroup(group),fallback);
        else if(lua_type(L,i)==LUA_TSTRING)item=itemIndex(descriptorGroup(group),bytes(L,i));
        else item=descriptorEnum(L,i,group,fallback);
        if(item<0)engineError(L,"Invalid %s",string(group).c_str());
        return itemsDB[item].value;
    };
    int direction=value(first,"EasingDirection","Out"),style=value(first+1,"EasingStyle","Quad");
    double duration=lua_isnoneornil(L,first+2)?1:luaL_checknumber(L,first+2);
    double due=taskDue(L,duration);
    bool replace=lua_toboolean(L,first+3)!=0;
    int cb=first+4;
    if(!lua_isnoneornil(L,cb) && !lua_isfunction(L,cb))
        engineError(L,"Unable to cast %s to Function",lua_isboolean(L,cb)?"bool":luaL_typename(L,cb));
    if(!inModel(s,target))engineError(L,"Can only tween objects in the workspace");
    int sizeId=-2*target,posId=sizeId-1;
    if(!replace && ((size && s.activeTweens.count(sizeId)) || (position && s.activeTweens.count(posId)))){
        lua_pushboolean(L,false);return scene::returned(L,call);
    }
    if(s.jobs.size()>2044)stop(s,"pending task budget",L);
    auto start=[&](int id,const char* field,int arg,bool callback){
        if(s.activeTweens.count(id))finishGui(L,id,true);
        auto& tw=s.tweens[id];
        ++tw.generation;
        tw.target=target;tw.duration=std::max(0.,duration);
        tw.style=style;tw.direction=direction;
        tw.start=tw.last=s.now;tw.running=true;
        if(callback && lua_isfunction(L,cb))tw.callback=lua_ref(L,cb);
        int fields=worldMethods::fieldTable(L,target);
        lua_newtable(L);
        lua_getfield(L,fields,field);lua_setfield(L,-2,field);
        tw.initial=lua_ref(L,-1);lua_pop(L,2);
        lua_newtable(L);
        lua_pushvalue(L,arg);lua_setfield(L,-2,field);
        tw.goals=lua_ref(L,-1);lua_pop(L,1);
        auto co=lua_newthread(L);
        lua_pushinteger(co,id);lua_pushcclosure(co,complete,"GuiObject.Tween",1);
        enqueue(L,{co,lua_ref(L,-1),false,s.now,{}},due);
        tw.timer=co;lua_pop(L,1);
        s.activeTweens.insert(id);
    };
    if(size)start(sizeId,"Size",2,true);
    if(position)start(posId,"Position",size?3:2,!size);
    lua_pushboolean(L,true);return scene::returned(L,call);
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="Create")return create(L,call);
    if(op.substr(0,5)=="Tween")return gui(L,id,op,call);
    if(!s.tweens.count(id))luaL_error(L,"expected TweenService tween");
    auto& t=s.tweens.at(id);
    if(op=="Play"){
        if(t.running)return scene::done(L,call);
        if(!t.paused){
            if(t.initial){lua_unref(L,t.initial);t.initial=0;}
            int fields=worldMethods::fieldTable(L,t.target);
            lua_newtable(L);int initial=lua_gettop(L);
            lua_getref(L,t.goals);int goals=lua_gettop(L);
            lua_pushnil(L);
            while(lua_next(L,goals)){
                lua_pushvalue(L,-2);lua_pushvalue(L,-1);lua_rawget(L,fields);
                // Capture the value at Play, even if the property was never read.
                observedDefaults::fill(L,s.classes.at(t.target),bytes(L,-2));
                if(lua_tolightuserdata(L,-1)==&nilMarker){lua_pop(L,1);lua_pushnil(L);}
                lua_rawset(L,initial);lua_pop(L,1);
            }
            t.initial=lua_ref(L,initial);
            lua_pop(L,3);
        }
        if(t.castFailure || t.repeat>=0){
            double duration=t.castFailure?t.delay+s.frameTime():period(t)*(1.+t.repeat);
            double due=taskDue(L,std::max(0.,duration-t.elapsed));
            auto co=lua_newthread(L);
            lua_pushinteger(co,id);lua_pushcclosure(co,complete,"Tween.Completed",1);
            enqueue(L,{co,lua_ref(L,-1),false,s.now,{}},due);
            t.timer=co;lua_pop(L,1);
        }
        t.start=s.now-t.elapsed;t.last=s.now;t.running=true;t.paused=false;++t.generation;
        state(L,id,t.elapsed<t.delay?"Delayed":"Playing");
        s.activeTweens.insert(id);
        return scene::done(L,call);
    }
    if(!t.running && !(op=="Cancel" && t.paused))return scene::done(L,call);
    if(op=="Pause" && s.now-t.start<t.delay)return scene::done(L,call);
    int generation=t.generation;
    sample(L,id,false);
    if(t.generation!=generation)return scene::done(L,call);
    ++t.generation;
    if(t.timer){
        auto key=s.scheduled.at(t.timer);
        removePending(L,key);t.timer=nullptr;
    }
    s.activeTweens.erase(id);
    if(op=="Cancel"){finish(L,id,call,true);return 0;}
    t.elapsed=s.now-t.start;t.running=false;t.paused=true;
    state(L,id,"Paused");return scene::done(L,call);
}
} // namespace localTween
