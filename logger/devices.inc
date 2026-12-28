// Local desktop profile without a physical VR or haptic device.
namespace deviceValues {
bool handles(string_view cls,string_view k){
    if(cls=="VRService" || cls=="UserInputService"){
        if(k=="GetUserCFrame" || k=="RecenterUserHeadCFrame")return true;
        return cls=="VRService" && (k=="GetUserCFrameEnabled" || k=="GetTouchpadMode" ||
            k=="SetTouchpadMode" || k=="RequestNavigation");
    }
    if(cls=="HapticService")return k=="GetMotor" || k=="SetMotor" ||
        k=="IsMotorSupported" || k=="IsVibrationSupported";
    if(cls=="DataModel")return k=="GetMessage" || k=="GetRemoteBuildMode" ||
        k=="IsGearTypeAllowed" || k=="BindToClose";
    if(cls=="Actor")return k=="BindToMessage" || k=="BindToMessageParallel" || k=="SendMessage";
    return cls=="InputObject" && k=="IsModifierKeyDown";
}
void require(lua_State* L,int i){
    if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
}
const char* typeName(lua_State* L,int i){
    if(auto e=enumHandle(L,i);e && e->group>=0)return typesDB[e->group].name.data();
    if(auto e=engineType(L,i))return e;
    if(auto v=vec(L,i))return v->dims==3?"Vector3":"Vector2";
    if(lua_isboolean(L,i))return "bool";
    if(lua_type(L,i)==LUA_TNUMBER)return "double";
    return luaL_typename(L,i);
}
int item(lua_State* L,int i,string_view name){
    require(L,i);
    int g=descriptorGroup(name);
    if(g<0)engineError(L,"Unknown enumeration");
    if(auto e=enumHandle(L,i);e && e->group==g && e->item>=0)return e->item;
    if(lua_type(L,i)==LUA_TSTRING){
        int j=itemIndex(g,bytes(L,i));
        if(j>=0)return j;
    }
    if(lua_type(L,i)==LUA_TNUMBER){
        auto value=std::trunc(lua_tonumber(L,i));
        const auto& t=typesDB[g];
        for(int j=t.first;j<t.first+t.count;++j)if(itemsDB[j].value==value)return j;
    }
    engineError(L,"Unable to cast %s to %s",typeName(L,i),name.data());
    return -1;
}
// Motor tuples round top-level numbers to float. Nested variant tables are
// copied both ways, with an array taking precedence over dictionary keys.
int motor(lua_State* L,string_view k,const string& call){
    int m=k=="IsVibrationSupported"?0:item(L,3,"VibrationMotor");
    int input=item(L,2,"UserInputType");
    if(k=="IsMotorSupported" || k=="IsVibrationSupported"){
        lua_pushboolean(L,false);return scene::returned(L,call);
    }
    auto& s=session(L);
    auto& slot=s.motorValues[{input,m}];
    BindCopy bridge;
    bridge.budget=8192;
    if(k=="SetMotor"){
        int n=lua_gettop(L)-3;
        if(n>512 || !lua_checkstack(L,10))stop(s,"motor argument budget",L);
        if(n){
            lua_createtable(L,n,0);
            int dst=lua_gettop(L);
            for(int j=1;j<=n;j++){
                int i=3+j;
                if(lua_isboolean(L,i))lua_pushnumber(L,lua_toboolean(L,i)?1:0);
                else if(lua_type(L,i)==LUA_TNUMBER)lua_pushnumber(L,float(lua_tonumber(L,i)));
                else bridge.push(L,i);
                lua_rawseti(L,dst,j);
            }
            int ref=lua_ref(L,dst);
            if(slot.first)lua_unref(L,slot.first);
            slot={ref,n};
            lua_pop(L,1);
        }
        return scene::done(L,call);
    }
    if(!slot.first)return scene::done(L,call);
    int n=slot.second;
    if(!lua_checkstack(L,n+10))stop(s,"motor return budget",L);
    lua_getref(L,slot.first);
    int src=lua_gettop(L);
    for(int j=1;j<=n;j++){
        lua_rawgeti(L,src,j);bridge.push(L,lua_gettop(L));lua_remove(L,-2);
    }
    lua_remove(L,src);
    emit(L,"call",call);
    if(n==1)rememberResult(L,call,true);
    return n;
}
int invoke(lua_State* L,int id,string_view cls,string_view k,const string& call){
    auto& s=session(L);
    if(cls=="HapticService")return motor(L,k,call);
    if(cls=="Actor"){
        // The trace entry script runs outside an Actor. Never attach a
        // cross-VM callback or deliver messages to the host.
        if(k=="SendMessage"){
            require(L,2);
            if(!inModel(s,id))engineError(L,"Actor:SendMessage may only be called on Actors attached to the DataModel.");
            return scene::done(L,call);
        }
        require(L,3);
        if(!lua_isfunction(L,3))engineError(L,"Unable to cast %s to Function",typeName(L,3));
        require(L,2);
        engineError(L,"Calling %s on an Actor is only allowed in scripts that are a descendent of that Actor",k.data());
    }
    if(k=="BindToClose"){
        require(L,2);
        if(!lua_isfunction(L,2))engineError(L,"Unable to cast %s to Function",typeName(L,2));
        // A completed trace is not a server shutdown.
        if(s.closeCallbacks.size()>=1024)stop(s,"close callback budget",L);
        s.closeCallbacks.push_back(lua_ref(L,2));
        return scene::done(L,call);
    }
    if(k=="GetMessage")lua_pushliteral(L,"");
    else if(k=="GetRemoteBuildMode")lua_pushboolean(L,false);
    else if(k=="IsGearTypeAllowed"){item(L,2,"GearType");lua_pushboolean(L,false);}
    else if(k=="IsModifierKeyDown"){item(L,2,"ModifierKey");lua_pushboolean(L,false);}
    else if(k=="GetUserCFrameEnabled"){item(L,2,"UserCFrame");lua_pushboolean(L,false);}
    else if(k=="GetUserCFrame"){item(L,2,"UserCFrame");pushEngine(L,{},"");}
    else if(k=="RecenterUserHeadCFrame")return scene::done(L,call);
    else if(k=="RequestNavigation"){
        int frame=item(L,3,"UserCFrame");
        require(L,2);
        auto t=engineType(L,2);
        if(!t || string_view(t)!="CFrame")engineError(L,"Unable to cast %s to CoordinateFrame",typeName(L,2));
        emit(L,"call",call);
        int f=worldMethods::fieldTable(L,id);
        lua_getfield(L,f,"NavigationRequested");
        auto obj=object(L,-1);
        int signal=obj && s.signals.count(obj->id)?obj->id:0;
        lua_pop(L,2);
        if(signal){
            lua_pushvalue(L,2);
            int first=lua_gettop(L);
            pushEnum(L,descriptorGroup("UserCFrame"),frame);
            int fire=++s.fires;
            auto ids=s.ownedConnections[id];
            deliverSignal(L,signal,fire,2,first);
            invokeListeners(L,fire,signal,2,first,ids);
            lua_pop(L,2);
        }
        return 0;
    }else{
        int mode=k=="SetTouchpadMode"?item(L,3,"VRTouchpadMode"):-1;
        int pad=item(L,2,"VRTouchpad");
        if(mode>=0){
            s.touchpadModes[pad]=mode;
            return scene::done(L,call);
        }
        auto found=s.touchpadModes.find(pad);
        if(found==s.touchpadModes.end())pushDefaultEnum(L,"VRTouchpadMode","VirtualThumbstick");
        else pushEnum(L,descriptorGroup("VRTouchpadMode"),found->second);
    }
    return scene::returned(L,call);
}
}
