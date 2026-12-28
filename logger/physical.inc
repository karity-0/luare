// Material defaults: https://create.roblox.com/docs/parts/materials
// Six float fields in engine order, including AcousticAbsorption.
// Values verified with Enum.Material:GetEnumItems() and PhysicalProperties.new.
struct PhysicsRow {string_view name;double fields[6];};
static constexpr PhysicsRow physicalDefaults[]={
    {"Air",{0.01,0.01,0.01,1,1,0.01}},
    {"Asphalt",{2.36,0.8,0.2,0.3,1,0.4}},
    {"Basalt",{2.691,0.7,0.15,0.3,1,0.2}},
    {"Brick",{1.922,0.8,0.15,0.3,1,0.35}},
    {"Cardboard",{0.7,0.5,0.05,1,2,0.55}},
    {"Carpet",{1.1,0.4,0.25,1,2,0.65}},
    {"CeramicTiles",{2.4,0.51,0.2,1,1,0.04}},
    {"ClayRoofTiles",{2,0.51,0.2,1,1,0.3}},
    {"Cobblestone",{2.691,0.5,0.17,1,1,0.45}},
    {"Concrete",{2.403,0.7,0.2,0.3,1,0.05}},
    {"CorrodedMetal",{7.85,0.7,0.2,1,1,0.15}},
    {"CrackedLava",{2.691,0.65,0.15,1,1,0.35}},
    {"DiamondPlate",{7.85,0.35,0.25,1,1,0.05}},
    {"Fabric",{0.7,0.35,0.05,1,1,0.65}},
    {"Foil",{2.7,0.4,0.25,1,1,0.1}},
    {"ForceField",{2.403,0.25,0.2,1,1,0}},
    {"Glacier",{0.919,0.05,0.15,2,1,0.7}},
    {"Glass",{2.403,0.25,0.2,1,1,0.1}},
    {"Granite",{2.691,0.4,0.2,1,1,0.2}},
    {"Grass",{0.9,0.4,0.1,1,1.5,0.7}},
    {"Ground",{0.9,0.45,0.1,1,1,0.6}},
    {"Ice",{0.919,0.02,0.15,3,1,0.2}},
    {"LeafyGrass",{0.9,0.4,0.1,2,2,0.75}},
    {"Leather",{0.86,0.35,0.25,1,1,0.65}},
    {"Limestone",{2.691,0.5,0.15,1,1,0.15}},
    {"Marble",{2.563,0.2,0.17,1,1,0.01}},
    {"Metal",{7.85,0.4,0.25,1,1,0.1}},
    {"Mud",{0.9,0.3,0.07,3,4,0.65}},
    {"Neon",{0.7,0.3,0.2,1,1,0.3}},
    {"Pavement",{2.691,0.5,0.17,0.3,1,0.6}},
    {"Pebble",{2.403,0.4,0.17,1,1.5,0.4}},
    {"Plaster",{0.75,0.6,0.2,0.3,1,0.3}},
    {"Plastic",{0.7,0.3,0.5,1,1,0.3}},
    {"Rock",{2.691,0.5,0.17,1,1,0.15}},
    {"RoofShingles",{2.36,0.8,0.2,0.3,1,0.3}},
    {"Rubber",{1.3,1.5,0.95,3,2,0.5}},
    {"Salt",{2.165,0.5,0.05,1,1,0.15}},
    {"Sand",{1.602,0.5,0.05,5,2.5,0.55}},
    {"Sandstone",{2.691,0.5,0.15,5,1,0.2}},
    {"Slate",{2.691,0.4,0.2,1,1,0.03}},
    {"SmoothPlastic",{0.7,0.2,0.5,1,1,0.2}},
    {"Snow",{0.9,0.3,0.03,3,4,0.8}},
    {"Water",{1,0.005,0.01,1,1,0.01}},
    {"Wood",{0.35,0.48,0.2,1,1,0.25}},
    {"WoodPlanks",{0.35,0.48,0.2,1,1,0.25}},
};
bool materialValue(lua_State* L,int i,UiValue& out){
    auto e=enumHandle(L,i);
    if(!e || e->item<0 || e->group<0 || typesDB[e->group].name!="Material")return false;
    for(auto& row:physicalDefaults)if(row.name==itemsDB[e->item].name){
        for(int j=0;j<6;++j)out.v[j]=float(row.fields[j]);
        return true;
    }
    return false;
}
int newPhysicalPropertiesWithClampedMsgClosure(lua_State* L){
    UiValue x{UiKind::Physical,{0,0,0,1,1,1}};
    int n=lua_gettop(L);
    if(n==1){
        if(!materialValue(L,1,x))luaL_error(L,"unsupported Material");
    }else{
        if(n!=3 && n!=5 && n!=6)luaL_error(L,"expected Material or 3, 5, 6 components");
        static constexpr float high[]={100,2,1,100,100,1};
        for(int i=0;i<n;i++){
            // Studio converts the input to float before the range comparison.
            const float low=i==0?.0001f:0.f;
            const double v=lua_tonumber(L,i+1);
            const float value=std::abs(v)>std::numeric_limits<float>::max()?
                (v<0?-INFINITY:INFINITY):float(v);
            x.v[i]=std::clamp(value,low,high[i]);
            if(value<low || value>high[i]){
                // Report the engine adjustment without invoking guest code.
                lua_rawgeti(L,lua_upvalueindex(1),i+1);
                char text[256];
                std::snprintf(text,sizeof text,"Clamped specified %s value of %g to %g. Acceptable range is %g to %g",
                    lua_tostring(L,-1),double(value),x.v[i],double(low),double(high[i]));
                lua_pop(L,1);
                emit(L,"warning",string("-- ")+text);
            }
        }
    }
    return pushUI(L,x,namedValue(L,"PhysicalProperties.new("+arguments(L,1)+")","physical"));
}
void preparePhysicalProperties(lua_State* L){
    lua_newtable(L);
    lua_createtable(L,6,0);
    int slot=0;
    for(auto name:physicalFields){
        lua_pushstring(L,name);
        lua_rawseti(L,-2,++slot);
    }
    lua_setreadonly(L,-1,true);
    lua_pushcclosure(L,newPhysicalPropertiesWithClampedMsgClosure,"newPhysicalPropertiesWithClampedMsgClosure",1);
    session(L).builtinNames.emplace(lua_topointer(L,-1),"PhysicalProperties.new");
    lua_setfield(L,-2,"new");
    lua_setreadonly(L,-1,true);
    lua_setglobal(L,"PhysicalProperties");
}
bool currentPhysical(lua_State* L,UiValue& x,bool* custom=nullptr){
    lua_getref(L,object(L,1)->fields);
    lua_getfield(L,-1,"CustomPhysicalProperties");
    if(auto u=uiValue(L,-1);u && u->kind==UiKind::Physical){
        x=*u;
        if(custom)*custom=true;
    }
    else{
        lua_getfield(L,-2,"Material");
        bool found=materialValue(L,-1,x);
        lua_pop(L,1);
        if(!found){lua_pop(L,2);return 0;}
    }
    lua_pop(L,2);
    return true;
}
int physicalRead(lua_State* L,const string& path){
    UiValue x{UiKind::Physical};
    if(!currentPhysical(L,x))return 0;
    return pushUI(L,x,namedValue(L,path,"physical",0,{"Material","CustomPhysicalProperties"}));
}
// Primitive bounds only. Mesh collision geometry requires asset data.
bool partGeometry(lua_State* L,int id,const string& path,bool call,bool extents=false){
    auto& s=session(L);
    auto& cls=s.classes.at(id);
    if(!s.solids.count(id) && !isClass(cls,"PartOperation") && cls!="Part" && cls!="WedgePart" && cls!="CornerWedgePart")return false;
    UiValue x{UiKind::Physical};
    bool custom=false;
    if(!extents && !currentPhysical(L,x,&custom))return false;
    lua_getref(L,object(L,1)->fields);
    lua_getfield(L,-1,"Size");
    auto size=vec(L,-1);
    if(!size || size->dims!=3){lua_pop(L,2);return false;}
    double a=std::max(.05f,size->v[0]),b=std::max(.05f,size->v[1]),c=std::max(.05f,size->v[2]);
    double volume=a*b*c;
    lua_pop(L,1);
    lua_getfield(L,-1,"Shape");
    auto e=enumHandle(L,-1);
    auto shape=e && e->item>=0?itemsDB[e->item].name:string_view{};
    lua_pop(L,2);
    if(s.solids.count(id)){
        a=size->v[0];b=size->v[1];c=size->v[2];
        volume=solid::volume(*s.solids.at(id),{a,b,c});
    }else if(isClass(cls,"PartOperation")){
        // New empty operations have box collision geometry.
    }else if(cls=="WedgePart" || shape=="Wedge")volume*=.5;
    else if(cls=="CornerWedgePart" || shape=="CornerWedge")volume/=3;
    else if(shape=="Ball"){
        // The reported Size may be non-uniform. Use the inscribed sphere.
        const double d=std::min({a,b,c});
        a=b=c=d;
        volume=d*d*d*(3.141592653589793/6);
    }else if(shape=="Cylinder"){
        const double d=std::min(b,c);
        b=c=d;
        volume=a*d*d*(3.141592653589793/4);
    }
    else if(shape!="Block" && shape!="Capsule")return false;
    if(extents){
        pushVec(L,asVec({a,b,c}),namedValue(L,path,"extents",0,{"Size","Shape"}));
        return true;
    }
    Sources inputs;
    addProducer(s,inputs,id);
    for(auto key:{"Size","Shape","Material","CustomPhysicalProperties"}){
        if(custom && string_view(key)=="Material")continue;
        auto it=s.lastPartWrite.find({id,key});
        if(it!=s.lastPartWrite.end())inputs.insert(it->second);
    }
    lua_pushnumber(L,float(volume*x.v[0]));
    emit(L,call?"call":"read",call?path:"do local _ = "+path+" end",-1,
         originMeta(inputs)+scalarMeta(L));
    rememberResult(L,path,call);
    return true;
}
