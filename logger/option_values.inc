// Local configuration objects. No DataStore request or hardware access.
namespace options {
bool handles(string_view cls,string_view op){
    if(cls=="DataStoreSetOptions" || cls=="DataStoreIncrementOptions")
        return op=="SetMetadata" || op=="GetMetadata";
    if(cls=="StyleQuery")return op=="GetCondition" || op=="GetConditions" || op=="SetCondition" || op=="SetConditions";
    if(cls=="DigitsRigDescription")return op=="GetFingerControl" || op=="SetFingerControl" ||
        op=="GetFingerTip" || op=="SetFingerTip" || op=="SetJoint";
    return cls=="AudioDeviceInput" && (op=="GetUserIdAccessList" || op=="SetUserIdAccessList");
}
bool condition(lua_State* L,int i){
    return lua_isboolean(L,i) || lua_isstring(L,i) || enumHandle(L,i) || vec(L,i) || uiValue(L,i) || engine(L,i);
}
int conditions(lua_State* L,int id,string_view k,const string& call){
    auto& slot=session(L).optionTables[id];
    BindCopy copy;
    if(k=="SetMetadata" || k=="SetConditions"){
        deviceValues::require(L,2);
        if(!lua_istable(L,2))engineError(L,"Unable to cast %s to Dictionary",localData::castName(L,2));
        lua_rawgeti(L,2,1);
        if(!lua_isnil(L,-1))engineError(L,"Unable to cast Array to Dictionary");
        lua_pop(L,1);
        copy.push(L,2);
        if(k=="SetConditions"){
            int src=lua_gettop(L);
            lua_newtable(L);
            int dest=lua_gettop(L);
            for(int it=0;(it=lua_rawiter(L,src,it))>=0;){
                if(condition(L,-1))lua_rawset(L,dest);
                else lua_pop(L,2);
            }
        }
        localData::replace(L,slot,-1);
        return scene::done(L,call);
    }
    bool single=k=="SetCondition" || k=="GetCondition";
    if(single){
        string name=instanceStringArg(L,2);
        bool unset=lua_isnoneornil(L,3);
        if(k=="SetCondition" && !unset && !condition(L,3))return scene::done(L,call);
        if(!slot){lua_newtable(L);slot=lua_ref(L,-1);}else lua_getref(L,slot);
        lua_pushlstring(L,name.data(),name.size());
        if(k=="GetCondition"){
            lua_rawget(L,-2);return scene::returned(L,call);
        }
        if(unset)lua_pushnil(L);
        else lua_pushvalue(L,3);
        lua_rawset(L,-3);return scene::done(L,call);
    }
    if(slot){
        lua_getref(L,slot);copy.push(L,lua_gettop(L));lua_remove(L,-2);
    }else lua_newtable(L);
    resultTable(L,id,call,k=="GetMetadata"?"metadata":"conditions");return 1;
}
int accessList(lua_State* L,int id,string_view k,const string& call){
    auto& slot=session(L).optionTables[id];
    if(k=="SetUserIdAccessList"){
        deviceValues::require(L,2);
        if(!lua_istable(L,2) || offlineAssets::dictionary(L,2))
            engineError(L,"Unable to cast %s to Array",localData::castName(L,2));
        std::set<double> ids;
        for(int i=1;;i++){
            if(i>65536)stop(session(L),"audio list budget",L);
            lua_rawgeti(L,2,i);
            if(lua_isnil(L,-1)){lua_pop(L,1);break;}
            if(lua_isboolean(L,-1))ids.insert(lua_toboolean(L,-1));
            if(lua_type(L,-1)==LUA_TNUMBER){
                double v=std::round(lua_tonumber(L,-1));
                if(std::isfinite(v) && v>=-0x1p63 && v<0x1p63)ids.insert(v);
            }
            lua_pop(L,1);
        }
        // The internal set has no guaranteed iteration order. Keep output
        // deterministic on both native platforms.
        studioValues::charge(L,ids.size()*32);
        lua_createtable(L,int(ids.size()),0);
        int i=0;
        for(double v:ids){lua_pushnumber(L,v);lua_rawseti(L,-2,++i);}
        localData::replace(L,slot,-1);
        return scene::done(L,call);
    }
    if(slot){lua_getref(L,slot);lua_clonetable(L,-1);lua_remove(L,-2);}
    else lua_newtable(L);
    resultTable(L,id,call,"userIds");return 1;
}
int fingers(lua_State* L,int id,string_view k,const string& call){
    if(k=="SetJoint")return rigQuery::description(L,id,k,call);
    bool set=k.substr(0,3)=="Set",tip=k.substr(3)=="FingerTip";
    auto input=set?vec(L,3):std::optional<Vec>{};
    if(set){
        deviceValues::require(L,3);
        if(!input || input->dims!=3)engineError(L,"Unable to cast %s to Vector3",localData::castName(L,3));
    }
    int index=rigQuery::numberArg(L,2);
    auto& state=session(L).fingerControls[id];
    bool valid=index>=1 && index<=5;
    // Studio's detached rig has no solver for fingertip constraints.
    if(set){
        if(!tip && valid)
            for(int j=0;j<3;j++)state[index-1][j]=std::clamp(input->v[j],-1.f,1.f);
        return scene::done(L,call);
    }
    Vec v{3,{}};
    if(!tip && valid)std::copy_n(state[index-1].begin(),3,v.v);
    pushVec(L,v,namedValue(L,call,tip?"tip":"control"));return 1;
}
int invoke(lua_State* L,int id,string_view cls,string_view k,const string& call){
    if(cls=="DigitsRigDescription")return fingers(L,id,k,call);
    if(cls=="AudioDeviceInput")return accessList(L,id,k,call);
    return conditions(L,id,k,call);
}
}
