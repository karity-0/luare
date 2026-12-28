// A single assignment can change several public properties. Commit them all
// before waking waiters, then dispatch from one listener snapshot.
bool localPart(Session& s,int id){
    auto it=s.tree.find(id);
    return it!=s.tree.end() && it->second.local && isClass(s.classes.at(id),"BasePart");
}
void initPart(lua_State* L,Object* obj){
    auto put=[&](const char* name){property(L,obj,name,-1);lua_pop(L,1);};
    for(auto name:{"CFrame","PivotOffset"}){pushEngine(L,{},"");put(name);}
    for(auto name:{"Position","Orientation","Rotation","AssemblyLinearVelocity","AssemblyAngularVelocity"}){
        pushVec(L,asVec({}));put(name);
    }
    const bool block=session(L).classes.at(obj->id)=="Part";
    const auto& initialClass=session(L).classes.at(obj->id);
    bool operation=isClass(initialClass,"PartOperation");
    if(operation){
        auto& node=session(L).tree.at(obj->id);
        node.name=initialClass=="UnionOperation"?"Union":initialClass=="NegateOperation"?"NegativePart":"Intersection";
        lua_pushstring(L,node.name.c_str());put("Name");
        pushDefaultEnum(L,"CollisionFidelity","Box");put("CollisionFidelity");
        pushDefaultEnum(L,"RenderFidelity","Automatic");put("RenderFidelity");
        pushDefaultEnum(L,"FluidFidelity","Automatic");put("FluidFidelity");
        lua_pushboolean(L,false);put("UsePartColor");
        pushVec(L,asVec({}));put("CenterOfMass");
    }
    bool tall=block || operation || initialClass=="MeshPart" || initialClass=="Seat" || initialClass=="VehicleSeat";
    pushVec(L,asVec({4,tall?1.2:1.,2}));put("Size");
    lua_pushliteral(L,"Default");put("CollisionGroup");
    if(block){
        pushDefaultEnum(L,"FormFactor","Brick");put("FormFactor");
        for(string face:{"Back","Bottom","Front","Left","Right","Top"}){
            pushDefaultEnum(L,"SurfaceType",face=="Bottom"?"Inlet":face=="Top"?"Studs":"Smooth");
            put((face+"Surface").c_str());
            pushDefaultEnum(L,"InputType","NoInput");put((face+"SurfaceInput").c_str());
            lua_pushnumber(L,-.5);put((face+"ParamA").c_str());
            lua_pushnumber(L,.5);put((face+"ParamB").c_str());
        }
        for(auto key:{"AudioCanCollide","EnableFluidForces"}){lua_pushboolean(L,true);put(key);}
        for(auto key:{"Massless","Locked","Sandboxed"}){lua_pushboolean(L,false);put(key);}
        for(auto key:{"ReceiveAge","RootPriority","CollisionGroupId"}){lua_pushnumber(L,0);put(key);}
        lua_pushinteger(L,1);put("ResizeIncrement");

        lua_pushliteral(L,"");put("MaterialVariant");
        lua_pushlightuserdata(L,&nilMarker);put("AssemblyRootPart");
        pushVec(L,asVec({}));put("CenterOfMass");
        lua_pushnumber(L,0.5);put("Elasticity");
        lua_pushnumber(L,0.3f);put("Friction");
        *static_cast<GeometryValue*>(lua_newuserdatatagged(L,sizeof(GeometryValue),52))={GeometryKind::Faces,63};
        luaL_getmetatable(L,"KarityGeometry");lua_setmetatable(L,-2);put("ResizeableFaces");
        *static_cast<CapabilityValue*>(lua_newuserdatatagged(L,sizeof(CapabilityValue),58))={0,0};
        luaL_getmetatable(L,"KarityCapabilities");lua_setmetatable(L,-2);put("Capabilities");
    }
    lua_pushlightuserdata(L,&nilMarker);put("CustomPhysicalProperties");
    pushDefaultEnum(L,"Material","Plastic");put("Material");
    if(session(L).classes.at(obj->id)=="Part"){pushDefaultEnum(L,"PartType","Block");put("Shape");}
    for(auto key:{"Anchored","CanCollide","CanTouch","CanQuery","CastShadow"}){
        lua_pushboolean(L,string_view(key)!="Anchored");put(key);
    }
    for(auto key:{"Transparency","Reflectance","LocalTransparencyModifier"}){
        lua_pushnumber(L,0);put(key);
    }
    pushUI(L,{UiKind::Brick,{194}});put("BrickColor");
    pushUI(L,{UiKind::Color,{163/255.,162/255.,165/255.}});put("Color");
}
Engine partFrame(lua_State* L,int fields,const char* key){
    lua_getfield(L,fields,key);
    Engine value=requireEngine(L,-1,Frame);
    lua_pop(L,1);
    return value;
}
// The initiating event must be recorded before listeners run. The caller
// supplies its representation (property write, scalar or table return).
template<class Publish>
void publishProperties(lua_State* L,int id,const std::vector<string>& keys,
                       bool pivot,int special,int argument,Publish publish){
    const int top=lua_gettop(L);
    auto& s=session(L);
    struct Change { int named, styled, keyIndex; };
    std::vector<Change> changes;
    int general=0;
    if(!s.tree.at(id).locked){
        auto found=s.changeSignals.find({id,false});
        if(found!=s.changeSignals.end() && !isClass(s.classes.at(id),"ValueBase")) general=found->second;
        for(auto& key:keys){
            if(pivot && key!="CFrame")continue;
            int named=0;
            auto signal=s.observers.find({id,false,key});
            if(signal!=s.observers.end()){
                lua_getref(L,signal->second);
                named=object(L,-1)->id;
                lua_pop(L,1);
            }
            int styled=0;
            auto it=s.observers.find({id,false,"styled:"+key});
            if(it!=s.observers.end()){
                lua_getref(L,it->second);styled=object(L,-1)->id;lua_pop(L,1);
            }
            if(!styled && !named && !general)continue;
            lua_pushlstring(L,key.data(),key.size());
            changes.push_back({named,styled,lua_gettop(L)});
        }
    }
    int fire=changes.empty() && !special?0:++s.fires;
    string meta;
    if(fire)meta+=",\"action\":\"Change\",\"attribute\":false,\"fire\":"+std::to_string(fire);
    publish(meta);
    if(!fire)return;
    const auto ids=s.ownedConnections[id];
    for(auto change:changes){
        if(change.styled)deliverSignal(L,change.styled,fire,0);
        if(change.named)deliverSignal(L,change.named,fire,0);
        if(general)deliverSignal(L,general,fire,1,change.keyIndex);
    }
    if(special)deliverSignal(L,special,fire,1,argument);
    for(auto change:changes){
        if(change.styled)invokeListeners(L,fire,change.styled,0,2,ids);
        if(change.named)invokeListeners(L,fire,change.named,0,2,ids);
        if(general)invokeListeners(L,fire,general,1,change.keyIndex,ids);
    }
    if(special)invokeListeners(L,fire,special,1,argument,ids);
    lua_settop(L,top);
}
void notifyProperties(lua_State* L,int id,const string& code,const std::vector<string>& keys,
                 const Sources& inputs,bool pivot,bool part,int special=0,int argument=0,bool method=false){
    publishProperties(L,id,keys,pivot,special,argument,[&](const string& meta){
        emit(L,(pivot || method)?"call":"write",code,-1,originMeta(inputs)+meta);
        auto& s=session(L);
        if(part)for(const auto& key:keys)s.lastPartWrite[{id,key}]=s.events;
    });
}

// A bound can change Value too. Publish both before taking the listener
// snapshot. ValueBase.Changed receives the final number, never a field name.
int assignConstrained(lua_State* L,int id,bool integer,string_view key,const string& code){
    double requested=luaL_checknumber(L,3);
    if(!std::isfinite(requested))luaL_error(L,"expected finite number");
    if(integer)requested=std::round(requested);
    auto& s=session(L);
    lua_getref(L,object(L,1)->fields);
    int fields=lua_gettop(L);
    auto read=[&](const char* name){
        lua_getfield(L,fields,name);
        double n=luaL_checknumber(L,-1);
        lua_pop(L,1);
        return n;
    };
    double minimum=read("MinValue"),maximum=read("MaxValue"),old=read("Value");
    std::vector<string> changed;
    auto store=[&](const char* name,double value){
        lua_pushnumber(L,value);
        lua_setfield(L,fields,name);
        changed.emplace_back(name);
    };
    if(key=="MinValue" && requested!=minimum){minimum=requested;store("MinValue",minimum);}
    if(key=="MaxValue" && requested!=maximum){maximum=requested;store("MaxValue",maximum);}
    // Bounds affect subsequent assignments, not the current stored value.
    double value=key=="Value"?std::max(minimum,std::min(maximum,requested)):old;
    int signal=0;
    if(old!=value){
        store("Value",value);
        auto found=s.changeSignals.find({id,false});
        if(!s.tree.at(id).locked && found!=s.changeSignals.end()){
            signal=found->second;
            lua_pushnumber(L,value);
        }
    }
    Sources inputs;
    addProducer(s,inputs,id);
    notifyProperties(L,id,code,changed,inputs,false,false,signal,lua_gettop(L));
    return 0;
}

// Local property model only. No world simulation or automatic regeneration.
int assignHealth(lua_State* L,int id,string_view key,const string& code){
    auto& s=session(L);
    luaL_checktype(L,3,LUA_TNUMBER);
    double requested=lua_tonumber(L,3);
    if(std::isnan(requested))luaL_error(L,"invalid health");
    lua_getref(L,object(L,1)->fields);
    int fields=lua_gettop(L);
    auto read=[&](const char* name){
        lua_getfield(L,fields,name);
        double result=luaL_checknumber(L,-1);
        lua_pop(L,1);
        return result;
    };
    double oldMax=read("MaxHealth"),old=read("Health");
    double limit=key=="MaxHealth"?std::max(0.,requested):oldMax;
    bool damage=key=="TakeDamage";
    double current=damage?float(old)-float(requested):key=="Health"?std::max(0.,std::min(limit,requested)):old;
    std::vector<string> changed;
    auto store=[&](const char* name,double value){
        lua_pushnumber(L,value);
        lua_setfield(L,fields,name);
        changed.emplace_back(name);
    };
    if(limit!=oldMax)store("MaxHealth",limit);
    if(current!=old)store("Health",current);
    int signal=0;
    if(current!=old && !s.tree.at(id).locked && s.healthSignals.count(id)){
        signal=s.healthSignals.at(id);
        lua_pushnumber(L,current);
    }
    Sources inputs;
    addProducer(s,inputs,id);
    notifyProperties(L,id,code,changed,inputs,false,false,signal,lua_gettop(L),damage);
    return 0;
}
bool partAssign(lua_State* L,int id,const string& key,const string& code,bool pivot=false){
    if(key=="Mass" || key=="AssemblyMass" || key=="AssemblyCenterOfMass" || key=="ExtentsCFrame" || key=="CurrentPhysicalProperties")luaL_error(L,"read-only part property");
    if(key!="Size" && key!="ExtentsSize" && key!="Material" && key!="CustomPhysicalProperties" &&
       !(key=="Shape" && session(L).classes.at(id)=="Part") &&
       key!="CFrame" && key!="Position" && key!="Rotation" && key!="Orientation" &&
       key!="Color" && key!="BrickColor" && key!="PivotOffset" &&
       key!="AssemblyLinearVelocity" && key!="AssemblyAngularVelocity")return false;
    auto& s=session(L);
    auto obj=object(L,1);
    lua_getref(L,obj->fields);
    int fields=lua_gettop(L);
    std::vector<string> keys;
    Sources inputs;
    addProducer(s,inputs,id);
    if(auto e=engine(L,3))s.collectValue(e->name,inputs);
    if(auto u=uiValue(L,3))s.collectValue(u->nameIndex,inputs);
    if(auto v=vec(L,3))s.collectValue(v->nameIndex,inputs);
    if(key=="Orientation" || key=="Rotation" || key=="Position" || pivot){
        auto prior=s.lastPartWrite.find({id,pivot?"PivotOffset":"CFrame"});
        if(prior!=s.lastPartWrite.end())inputs.insert(prior->second);
    }
    auto store=[&](const char* name){
        lua_getfield(L,fields,name);
        bool changed=!lua_equal(L,-1,-2);
        lua_pop(L,1);
        if(!changed){lua_pop(L,1);return;}
        keys.emplace_back(name);
        if(key!=name || pivot)s.derivedFields[{id,name}]=s.events+1;
        else s.derivedFields.erase({id,name});
        lua_setfield(L,fields,name);
    };
    if(key=="Size" || key=="ExtentsSize"){
        auto size=readV(L,3);
        bool adjusted=key=="ExtentsSize";
        for(auto& n:size){
            if(!std::isfinite(n))luaL_error(L,"expected finite part dimensions");
            double value=std::clamp(n,key=="Size"?double(.001f):double(.05f),2048.);
            adjusted|=value!=n;
            n=value;
        }
        if(adjusted)pushVec(L,asVec(size));
        else lua_pushvalue(L,3);
        store("Size");
        if(adjusted && !keys.empty())s.derivedFields[{id,"Size"}]=s.events+1;
    }else if(key=="Shape" || key=="Material"){
        auto e=enumHandle(L,3);
        if(!e || e->group<0 || e->item<0 || typesDB[e->group].name!=(key=="Shape"?"PartType":"Material"))
            luaL_error(L,"wrong enum for part property");
        lua_pushvalue(L,3);
        store(key.c_str());
    }else if(key=="CustomPhysicalProperties"){
        if(lua_isnil(L,3))lua_pushlightuserdata(L,&nilMarker);
        else{
            auto u=uiValue(L,3);
            if(!u || u->kind!=UiKind::Physical)luaL_error(L,"expected PhysicalProperties");
            lua_pushvalue(L,3);
        }
        store("CustomPhysicalProperties");
    }else if(key=="AssemblyAngularVelocity" || key=="AssemblyLinearVelocity"){
        readV(L,3);
        lua_pushvalue(L,3);store(key.c_str());
    }else if(key=="Color" || key=="BrickColor"){
        auto x=checkedUI(L,3);
        if(key=="Color"){
            if(x.kind!=UiKind::Color)luaL_error(L,"expected Color3");
            auto c=nearestBrick(x.v);
            if(!c)luaL_error(L,"expected finite color");
            lua_pushvalue(L,3);store("Color");
            pushUI(L,{UiKind::Brick,{double(c->number)}});store("BrickColor");
        }else{
            if(x.kind!=UiKind::Brick)luaL_error(L,"expected BrickColor");
            auto& c=swatch(L,x.v[0]);
            lua_pushvalue(L,3);store("BrickColor");
            pushUI(L,{UiKind::Color,{c.r/255.,c.g/255.,c.b/255.}});store("Color");
        }
    }else if(key=="PivotOffset"){
        requireEngine(L,3,Frame);
        lua_pushvalue(L,3);store("PivotOffset");
    }else{
        constexpr double radians=3.14159265358979323846/180;
        Engine a=partFrame(L,fields,"CFrame");
        if(key=="CFrame"){
            a=requireEngine(L,3,Frame);
            if(pivot)a=compose(a,inverse(partFrame(L,fields,"PivotOffset")));
        }else if(key=="Position")a.p=readV(L,3);
        else{
            auto angles=times3(readV(L,3),radians);
            a.r=eulerBasis(angles,key=="Orientation"?"YXZ":"XYZ");
        }
        if(key=="CFrame" && !pivot)lua_pushvalue(L,3);
        else pushEngine(L,a,"");
        store("CFrame");
        if(key=="Position")lua_pushvalue(L,3);
        else pushVec(L,asVec(a.p));
        store("Position");
        for(auto name:{"Orientation","Rotation"}){
            if(key==name)lua_pushvalue(L,3);
            else pushVec(L,asVec(times3(extractEuler(a.r,name[0]=='O'?"YXZ":"XYZ"),1/radians)));
            store(name);
        }
    }
    auto first=std::find(keys.begin(),keys.end(),key);
    if(first!=keys.end())std::rotate(keys.begin(),first,first+1);
    notifyProperties(L,id,code,keys,inputs,pivot,true);
    return true;
}
int partCall(lua_State* L,int id,string_view method,const string& code){
    if(method=="GetMass" && partGeometry(L,id,code,true))return 1;
    if(method=="GetRenderCFrame"){
        lua_getref(L,object(L,1)->fields);
        auto value=partFrame(L,-1,"CFrame");
        lua_pop(L,1);
        return pushEngine(L,value,code,0,{"CFrame"});
    }
    if(method=="GetClosestPointOnSurface"){
        auto point=readV(L,2);
        lua_getref(L,object(L,1)->fields);
        auto cf=partFrame(L,-1,"CFrame");
        lua_getfield(L,-1,"Size");
        auto half=times3(readV(L,-1),.5);
        lua_pop(L,1);
        lua_getfield(L,-1,"Shape");
        auto item=enumHandle(L,-1);
        auto shape=item && item->item>=0?itemsDB[item->item].name:string_view{};
        lua_pop(L,2);
        if(shape=="Capsule")shape="Block";
        if(shape!="Ball" && shape!="Block" && shape!="Cylinder")return -1;
        auto q=frameRotate(transposed(cf.r),sub3(point,cf.p));
        if(shape=="Block"){
            for(int i=0;i<3;i++)q[i]=std::clamp(q[i],-half[i],half[i]);
        }else{
            bool cylinder=shape=="Cylinder";
            if(cylinder)q[0]=std::clamp(q[0],-half[0],half[0]);
            double radius=half[1],len=std::hypot(cylinder?0.:q[0],q[1],q[2]);
            if(len>radius)for(int i=cylinder?1:0;i<3;i++)q[i]*=radius/len;
        }
        return vectorResult(L,plus3(cf.p,frameRotate(cf.r,q)),code,0,{"CFrame","Size","Shape"});
    }
    if(method=="GetRootPart" || method=="IsGrounded"){
        auto& s=session(L);
        int parent=s.tree.at(id).parent;
        while(parent && !isClass(s.classes.at(parent),"WorldRoot"))parent=s.tree.at(parent).parent;
        if(method=="GetRootPart"){
            if(parent)lua_pushvalue(L,1);else lua_pushnil(L);
        }else{
            lua_getref(L,object(L,1)->fields);
            lua_getfield(L,-1,"Anchored");
            bool grounded=parent && lua_toboolean(L,-1);
            lua_pop(L,2);
            lua_pushboolean(L,grounded);
        }
        emit(L,"call",code,-1,scalarMeta(L));rememberResult(L,code,true);return 1;
    }
    if(method=="GetVelocityAtPosition"){
        auto point=readV(L,2);
        lua_getref(L,object(L,1)->fields);
        auto get=[&](const char* key){
            lua_getfield(L,-1,key);
            auto v=readV(L,-1);
            lua_pop(L,1);
            return v;
        };
        // Isolated part only. Its center of mass is its local shape center.
        auto linear=get("AssemblyLinearVelocity"),angular=get("AssemblyAngularVelocity");
        auto arm=sub3(point,get("Position"));
        lua_pop(L,1);
        return vectorResult(L,plus3(linear,cross3(angular,arm)),code,0,{"Position","AssemblyLinearVelocity","AssemblyAngularVelocity"});
    }
    if(method=="PivotTo"){
        requireEngine(L,2,Frame);
        lua_settop(L,2);lua_pushliteral(L,"CFrame");lua_insert(L,2);
        partAssign(L,id,"CFrame",code,true);
        return 0;
    }
    if(method=="GetPivot"){
        lua_getref(L,object(L,1)->fields);
        auto a=compose(partFrame(L,-1,"CFrame"),partFrame(L,-1,"PivotOffset"));
        lua_pop(L,1);
        return pushEngine(L,a,code,0,{"CFrame","PivotOffset"});
    }
    return -1;
}
