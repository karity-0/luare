// A local, unspawned client. No account lookup, asset loading, or persistence.
namespace clientPlayer {
bool handles(string_view c,string_view k){
    if(c=="PlayerGui")return k=="GetTopbarTransparency" || k=="SetTopbarTransparency";
    if(c=="PlayerScripts"){
        for(auto type:{"ComputerCameraMovementMode","ComputerMovementMode","TouchCameraMovementMode","TouchMovementMode"})
            if(k==string("Register")+type || k==string("Clear")+type+"s")return true;
        return false;
    }
    if(c!="Player")return false;
    for(auto key:{"GetCameraState","DistanceFromCharacter","GetNetworkPing","GetJoinData","HasAppearanceLoaded","IsVerified",
        "LoadBoolean","LoadInstance","LoadNumber","LoadString","SaveBoolean","SaveInstance","SaveNumber","SaveString",
        "WaitForDataReady","Move","AddReplicationFocus","RemoveReplicationFocus","ClearCharacterAppearance",
        "LoadCharacterAppearance","ClearCachedAvatarAppearance"})
        if(k==key)return true;
    return false;
}
void init(lua_State* L,Object* o,int peer){
    auto put=[&](const char* k){property(L,o,k,-1);lua_pop(L,1);};
    auto num=[&](const char* k,double x){lua_pushnumber(L,x);put(k);};
    auto flag=[&](const char* k,bool x){lua_pushboolean(L,x);put(k);};
    for(auto k:{"Character","Team","RespawnLocation","ReplicationFocus"}){
        lua_pushlightuserdata(L,&nilMarker);put(k);
    }
    num("CameraMinZoomDistance",.5);num("CameraMaxZoomDistance",400);
    num("HealthDisplayDistance",100);num("NameDisplayDistance",100);
    // This virtual player has no linked account.
    lua_pushliteral(L,"en-us");put("LocaleId");
    lua_pushliteral(L,"");put("PartyId");
    auto& s=session(L);
    string name=peer?"Peer"+std::to_string(peer):s.profile.playerName;
    if(peer && name==s.profile.playerName)name+="_";
    double uid=peer?-double(peer):double(s.profile.userId);
    s.tree.at(o->id).name=name;
    lua_pushstring(L,name.c_str());put("Name");
    lua_pushstring(L,name.c_str());put("DisplayName");
    num("UserId",uid);num("userId",uid);
    num("AccountAge",0);num("FollowUserId",0);
    flag("Neutral",true);flag("DataReady",false);
    flag("AutoJumpEnabled",true);flag("DevEnableMouseLock",true);
    pushDefaultEnum(L,"MembershipType","None");put("MembershipType");
    pushDefaultEnum(L,"CameraMode","Classic");put("CameraMode");
    pushDefaultEnum(L,"DevComputerCameraMovementMode","UserChoice");put("DevComputerCameraMode");
    pushDefaultEnum(L,"DevTouchCameraMovementMode","UserChoice");put("DevTouchCameraMode");
    pushDefaultEnum(L,"DevComputerMovementMode","UserChoice");put("DevComputerMovementMode");
    pushDefaultEnum(L,"DevTouchMovementMode","UserChoice");put("DevTouchMovementMode");
    pushUI(L,{UiKind::Brick,{1.}});put("TeamColor");
}
int character(lua_State* L,int id){
    auto& s=session(L);
    auto f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,"Character");
    auto obj=object(L,-1);
    int model=obj && s.tree.count(obj->id) && isClass(s.classes.at(obj->id),"Model")?obj->id:0;
    lua_pop(L,2);
    return model;
}
int instanceArg(lua_State* L,int i){
    if(lua_isnone(L,i))engineError(L,"Argument %d missing or nil",i-1);
    if(lua_isnil(L,i))return 0;
    auto obj=object(L,i);
    if(!obj || !session(L).tree.count(obj->id))engineError(L,"Unable to cast value to Object");
    return obj->id;
}
bool clothing(const string& c){return isClass(c,"CharacterAppearance") || isClass(c,"Accoutrement");}
int appearance(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    int model=character(L,id);
    if(k=="LoadCharacterAppearance"){
        int child=instanceArg(L,2);
        if(child && model){
            auto& c=s.classes.at(child);
            if(clothing(c) || isClass(c,"BasePart"))return scene::reparent(L,child,model,call);
            if(c=="Tool"){
                int bag=namedChild(s,id,"StarterGear");
                if(bag)return scene::reparent(L,child,bag,call);
            }
        }
    }else if(k=="ClearCharacterAppearance" && model){
        auto nodes=childrenOf(s,model,false);
        if((s.boundsWork+=nodes.size()+1)>1000000)stop(s,"appearance budget",L);
        bool emitted=false;
        for(int v:nodes){
            if(s.tree.at(v).parent!=model || !clothing(s.classes.at(v)))continue;
            scene::reparent(L,v,0,emitted?"-- detached appearance item":call);
            emitted=true;
        }
        if(emitted)return 0;
    }
    return scene::done(L,call);
}
int legacy(lua_State* L,string_view op,const string& call){
    // Deprecated persistence methods in a fresh local play session return
    // type defaults even after a successful Save call.
    auto kind=op.substr(4);
    bool write=op.substr(0,4)=="Save";
    if(write){
        if(kind=="Instance")instanceArg(L,3);
        else deviceValues::require(L,3);
        if(kind=="Boolean" && !lua_isboolean(L,3) && lua_type(L,3)!=LUA_TNUMBER &&
            !(lua_type(L,3)==LUA_TSTRING && (bytes(L,3)=="true" || bytes(L,3)=="false")))
            engineError(L,"Unable to cast %s to bool",localData::castName(L,3));
        if(kind=="Number" && !lua_isboolean(L,3) && !lua_isnumber(L,3))
            engineError(L,"Unable to cast %s to double",localData::castName(L,3));
    }
    deviceValues::require(L,2);
    if(write)return scene::done(L,call);
    if(kind=="Boolean")lua_pushboolean(L,false);
    else if(kind=="String")lua_pushliteral(L,"");
    else if(kind=="Number")lua_pushnumber(L,0);
    else lua_pushnil(L);
    return scene::returned(L,call);
}
void assignment(lua_State* L,int id,string_view k){
    auto& s=session(L);
    if(k=="Character" && !lua_isnil(L,3)){
        auto v=object(L,3);
        if(!v || !s.tree.count(v->id))
            engineError(L,"Unable to assign property Character. Model expected, got %s",luaL_typename(L,3));
        if(!isClass(s.classes.at(v->id),"Model"))
            engineError(L,"Expected Model got %s for Player.Character.",s.classes.at(v->id).c_str());
    }
    if(k=="CameraMinZoomDistance" || k=="CameraMaxZoomDistance"){
        bool low=k=="CameraMinZoomDistance";
        int f=worldMethods::fieldTable(L,id);
        lua_getfield(L,f,low?"CameraMaxZoomDistance":"CameraMinZoomDistance");
        float limit=lua_isnumber(L,-1)?float(lua_tonumber(L,-1)):low?400.f:.5f;
        lua_pop(L,2);
        if(!std::isfinite(limit))limit=low?400.f:.5f;
        float x=float(luaL_checknumber(L,3));
        x=std::clamp(x,.5f,100000.f);
        lua_pushnumber(L,low?std::min(limit,x):std::max(limit,x));
        lua_replace(L,3);
    }
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    auto& s=session(L);
    if(cls=="PlayerScripts"){
        bool clear=op.substr(0,5)=="Clear";
        string type(clear?op.substr(5,op.size()-6):op.substr(8));
        auto& modes=s.playerModes[type];
        if(clear)modes.clear();
        else{
            deviceValues::require(L,2);
            if(lua_istable(L,2))engineError(L,"Unable to cast %s to %s",localData::castName(L,2),type.c_str());
            modes.insert(deviceValues::item(L,2,type));
        }
        return scene::done(L,call);
    }
    if(cls=="PlayerGui"){
        if(op=="GetTopbarTransparency"){
            lua_pushnumber(L,s.topbarTransparency);return scene::returned(L,call);
        }
        deviceValues::require(L,2);
        double x=displayEffects::number(L,false,.5);
        s.topbarTransparency=float(std::clamp(x,0.,1.));
        return scene::done(L,call);
    }
    if(op=="GetJoinData"){
        lua_newtable(L);resultTable(L,id,call,"joinData");return 1;
    }
    if(op=="IsVerified")engineError(L,"isVerified() can only be called by the backend server");
    if(op=="GetCameraState")engineError(L,"GetCameraState requires Server Authority to be enabled");
    if(op=="GetNetworkPing"){
        // No transport or RTT samples. Studio reports -1 before a sample exists.
        lua_pushnumber(L,-1);return scene::returned(L,call);
    }
    if(op=="WaitForDataReady" || op=="HasAppearanceLoaded"){
        lua_pushboolean(L,op=="WaitForDataReady");return scene::returned(L,call);
    }
    if(op=="AddReplicationFocus" || op=="RemoveReplicationFocus"){
        int target=instanceArg(L,2);
        if(!target || !isClass(s.classes.at(target),"BasePart"))engineError(L,"Invalid replication focus");
        engineError(L,"Workspace.StreamingEnabled is false, cannot %s",string(op).c_str());
    }
    if(op=="LoadCharacterAppearance" || op=="ClearCharacterAppearance" || op=="ClearCachedAvatarAppearance")
        return appearance(L,id,op,call);
    if(op=="Move" || op=="DistanceFromCharacter"){
        if(op=="Move" && !lua_isnoneornil(L,3) && !lua_isboolean(L,3) && lua_type(L,3)!=LUA_TNUMBER)
            engineError(L,"Unable to cast %s to bool",localData::castName(L,3));
        deviceValues::require(L,2);
        auto v=vec(L,2);
        if(!v || v->dims!=3)engineError(L,"Unable to cast %s to Vector3",localData::castName(L,2));
        int model=character(L,id);
        if(op=="Move"){
            if(model)for(int child:childrenOf(s,model,false)){
                if(s.classes.at(child)!="Humanoid")continue;
                lua_getref(L,s.tree.at(child).ref);lua_replace(L,1);
                return scene::humanoid(L,child,"Move",call);
            }
            return scene::done(L,call);
        }
        float dist=0;
        int head=model?namedChild(s,model,"Head"):0;
        if(head && localPart(s,head)){
            int f=worldMethods::fieldTable(L,head);
            auto delta=sub3(partFrame(L,f,"CFrame").p,readV(L,2));
            lua_pop(L,1);
            for(auto& x:delta)x=float(x);
            dist=std::sqrt(frameDot(delta,delta));
        }
        lua_pushnumber(L,dist);return scene::returned(L,call);
    }
    return legacy(L,op,call);
}
}
