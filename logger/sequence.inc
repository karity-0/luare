// Studio sequence values are immutable. Keypoints returns a fresh array.
int pushSequence(lua_State* L,const SequenceValue& q){
    *static_cast<SequenceValue*>(lua_newuserdatatagged(L,sizeof q,49))=q;
    luaL_getmetatable(L,"KaritySequence");
    lua_setmetatable(L,-2);
    return 1;
}
int sequenceNew(lua_State* L){
    int kind=lua_tointeger(L,lua_upvalueindex(1));
    SequenceValue q;
    q.color=kind>=2;
    auto color=[&](int i,SequencePoint& p,bool clamp){
        auto c=uiValue(L,i);
        if(!c || c->kind!=UiKind::Color)return false;
        auto channel=[&](float v){return clamp?std::clamp(v,0.f,1.f):v;};
        p.x=channel(float(c->v[0]));
        p.y=channel(float(c->v[1]));
        p.z=channel(float(c->v[2]));
        return true;
    };
    auto& p=q.points[0];
    if(kind%2){
        p.time=float(luaL_checknumber(L,1));
        if(q.color){
            if(!color(2,p,false))luaL_error(L,"expected Color3");
        }else{
            p.x=float(luaL_checknumber(L,2));
            if(lua_isnumber(L,3))p.y=float(lua_tonumber(L,3));
        }
    }else if(lua_istable(L,1)){
        q.count=lua_objlen(L,1);
        if(q.count<2 || q.count>20)luaL_error(L,"expected 2 to 20 keypoints");
        for(int i=0;i<q.count;i++){
            lua_rawgeti(L,1,i+1);
            auto v=sequenceValue(L,-1);
            if(!v || v->count!=1 || v->color!=q.color)luaL_error(L,"expected matching keypoint");
            auto& pt=q.points[i];
            pt=v->points[0];
            lua_pop(L,1);
            if(i && pt.time<q.points[i-1].time)luaL_error(L,"keypoints must be ordered");
            if(q.color){
                for(float x:{pt.x,pt.y,pt.z})if(x<0 || x>1)luaL_error(L,"color out of range");
            }else if(pt.y<0)luaL_error(L,"negative envelope");
        }
        auto& last=q.points[q.count-1];
        if(std::abs(p.time)>1e-4f || std::abs(last.time-1.f)>1e-4f)
            luaL_error(L,"expected endpoints at 0 and 1");
        p.time=0;
        last.time=1;
    }else{
        q.count=2;
        auto& end=q.points[1];
        if(q.color){
            if(!color(1,p,true))luaL_error(L,"expected Color3 or keypoint array");
            if(!color(2,end,true))end=p;
        }else{
            p.x=std::clamp(float(luaL_checknumber(L,1)),-1e22f,1e22f);
            if(!lua_isnoneornil(L,2) && lua_type(L,2)!=LUA_TNUMBER)luaL_error(L,"expected number");
            end.x=lua_isnoneornil(L,2)?p.x:std::clamp(float(lua_tonumber(L,2)),-1e22f,1e22f);
        }
        end.time=1;
    }
    Sources inputs;
    string expr=string(q.type())+".new("+arguments(L,1,&inputs)+")";
    auto& s=session(L);
    auto id=fresh(s,q.count==1?"keypoint":q.color?"colors":"sequence");
    emit(L,"call","local "+id+" = "+expr,-1,originMeta(inputs));
    s.valueNames.push_back(id);
    q.name=int(s.valueNames.size());
    s.valueOrigins[q.name]=s.events;
    return pushSequence(L,q);
}
int sequenceRead(lua_State* L){
    auto q=sequenceValue(L,1);
    auto key=bytes(L,2);
    if(q->count>1){
        if(key!="Keypoints")luaL_error(L,"unknown sequence member");
        lua_createtable(L,q->count,0);
        SequenceValue v;
        v.name=q->name;
        v.color=q->color;
        for(int i=0;i<q->count;i++){
            v.slot=i+1;
            v.points[0]=q->points[i];
            pushSequence(L,v);
            lua_rawseti(L,-2,i+1);
        }
        return 1;
    }
    auto p=q->points[0];
    if(key=="Time")lua_pushnumber(L,p.time);
    else if(key=="Envelope" && !q->color)lua_pushnumber(L,p.y);
    else if(key=="Value"){
        if(q->color)return pushUI(L,{UiKind::Color,{p.x,p.y,p.z}});
        lua_pushnumber(L,p.x);
    }else luaL_error(L,"unknown keypoint member");
    if(sampleCalculation(L,key)){
        auto& s=session(L);
        Sources inputs;
        s.collectValue(q->name,inputs);
        string expr=show(L,1)+"."+string(key);
        ++s.scalarTotal;
        emit(L,"calculation",expr,-1,scalarMeta(L)+originMeta(inputs));
        rememberResult(L,expr);
    }
    return 1;
}
int sequenceEqual(lua_State* L){
    auto a=sequenceValue(L,1),b=sequenceValue(L,2);
    lua_pushboolean(L,a && b && a->count==b->count && a->color==b->color &&
        std::equal(a->points,a->points+a->count,b->points));
    return 1;
}
int sequenceString(lua_State* L){
    auto q=sequenceValue(L,1);
    string out;
    auto append=[&](float v){
        out+=uiDisplayFloat(v);
        out+=' ';
    };
    for(int i=0;i<q->count;i++){
        auto p=q->points[i];
        append(p.time);append(p.x);append(p.y);
        if(q->color){append(p.z);append(0);}
    }
    lua_pushlstring(L,out.data(),out.size());
    return 1;
}
void prepareSequences(lua_State* L){
    luaL_newmetatable(L,"KaritySequence");
    for(auto [key,fn]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",sequenceRead},{"__eq",sequenceEqual},{"__tostring",sequenceString}}){
        bindValueSlot(L,key,fn);
    }
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    int kind=0;
    for(auto key:{"NumberSequence","NumberSequenceKeypoint","ColorSequence","ColorSequenceKeypoint"}){
        lua_newtable(L);
        lua_pushinteger(L,kind++);
        lua_pushcclosure(L,sequenceNew,"new",1);
        session(L).builtinNames.emplace(lua_topointer(L,-1),string(key)+".new");
        lua_setfield(L,-2,"new");
        lua_setreadonly(L,-1,true);
        lua_setglobal(L,key);
    }
}

struct SequenceField {
    const char* owner;
    const char* key;
    float initial;
};
constexpr SequenceField sequenceFields[]={
    {"UIGradient","Color",1},{"UIGradient","Transparency",0},
    {"ParticleEmitter","Color",1},{"ParticleEmitter","Transparency",0},
    {"ParticleEmitter","Size",1},{"ParticleEmitter","Squash",0},
    {"Beam","Color",1},{"Beam","Transparency",0.5f},
    {"Trail","Color",1},{"Trail","Transparency",0.5f},{"Trail","WidthScale",1}
};
void initSequences(lua_State* L,Object* object,string_view owner){
    for(auto& field:sequenceFields)if(owner==field.owner){
        SequenceValue q;
        q.count=2;
        q.color=string_view(field.key)=="Color";
        q.points[0].x=field.initial;
        if(q.color)q.points[0].y=q.points[0].z=field.initial;
        q.points[1]=q.points[0];
        q.points[1].time=1;
        pushSequence(L,q);
        property(L,object,field.key,-1);
        lua_pop(L,1);
    }
}
