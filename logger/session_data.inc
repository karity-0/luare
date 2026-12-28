// Per-trace values. No account, persistence or teleport requests.
namespace localData {
bool handles(string_view cls,string_view key){
    if(cls=="SharedTableRegistry")return key=="GetSharedTable" || key=="SetSharedTable";
    if(cls=="TeleportOptions")return key=="GetTeleportData" || key=="SetTeleportData";
    if(cls=="TeleportService")return key=="GetLocalPlayerTeleportData" || key=="GetTeleportSetting" ||
        key=="SetTeleportSetting" || key=="GetArrivingTeleportGui" || key=="SetTeleportGui";
    if(cls=="Teams")return key=="GetTeams" || key=="RebalanceTeams";
    if(cls=="Team")return key=="GetPlayers";
    if(cls=="Dialog")return key=="GetCurrentPlayers";
    if(cls=="Seat" || cls=="VehicleSeat")return key=="Sit";
    if(cls=="Model")return key=="GetPersistentPlayers" || key=="AddPersistentPlayer" || key=="RemovePersistentPlayer";
    if(cls=="BodyPosition" || cls=="BodyVelocity")return key=="GetLastForce" || key=="lastForce";
    if(cls=="InputAction")return key=="GetState" || key=="Fire";
    return cls=="InputBinding" && (key=="Fire" || key=="Recalibrate");
}
void init(lua_State* L,Object* o,string_view cls){
    auto put=[&](const char* k){property(L,o,k,-1);lua_pop(L,1);};
    if(cls=="Seat" || cls=="VehicleSeat"){
        lua_pushlightuserdata(L,&nilMarker);put("Occupant");
        lua_pushboolean(L,false);put("Disabled");
    }else if(cls=="Model"){
        pushDefaultEnum(L,"ModelStreamingMode","Default");put("ModelStreamingMode");
    }else if(cls=="Team"){
        pushUI(L,{UiKind::Brick,{1.}});put("TeamColor");
        lua_pushboolean(L,true);put("AutoAssignable");
        lua_pushinteger(L,0);put("Score");
    }else if(cls=="InputContext" || cls=="InputAction"){
        lua_pushboolean(L,true);put("Enabled");
        if(cls=="InputContext"){
            lua_pushinteger(L,1000);put("Priority");
            lua_pushboolean(L,false);put("Sink");
        }else{pushDefaultEnum(L,"InputActionType","Bool");put("Type");}
    }else if(cls=="InputBinding"){
        pushDefaultEnum(L,"InputBindingType","Automatic");put("Type");
        pushDefaultEnum(L,"KeyCode","None");put("KeyCode");
    }
}
void replace(lua_State* L,int& slot,int index){
    int ref=index?lua_ref(L,index):0;
    if(slot)lua_unref(L,slot);
    slot=ref;
}
const char* castName(lua_State* L,int i){
    if(lua_istable(L,i))return offlineAssets::dictionary(L,i)?"Dictionary":"Array";
    if(object(L,i))return "Instance";
    return deviceValues::typeName(L,i);
}
int shared(lua_State* L,bool set,const string& call){
    auto& s=session(L);
    if(set && !lua_isnoneornil(L,3) && !sharedValue(L,3))
        engineError(L,"Unable to cast %s to SharedTable",castName(L,3));
    string name=instanceStringArg(L,2);
    studioValues::charge(L,name.size()+64);
    auto& slot=s.sharedRegistry[name];
    if(set){
        if(lua_isnoneornil(L,3))replace(L,slot,0);
        else{sharedTables::node(L,3);replace(L,slot,-1);lua_pop(L,1);}
        return scene::done(L,call);
    }
    if(!slot){
        sharedTables::makeNode(L);
        slot=lua_ref(L,-1);
    }else lua_getref(L,slot);
    return sharedTables::handle(L,lua_gettop(L),namedValue(L,call,"sharedTable"));
}
int teleport(lua_State* L,int id,string_view cls,string_view op,const string& call){
    auto& s=session(L);
    if(op=="GetLocalPlayerTeleportData" || op=="GetArrivingTeleportGui"){
        lua_pushnil(L);return scene::returned(L,call);
    }
    if(op=="SetTeleportGui"){
        if(lua_isnone(L,2))engineError(L,"Argument 1 missing or nil");
        if(!lua_isnil(L,2) && !object(L,2))engineError(L,"Unable to cast value to Object");
        replace(L,s.teleportGui,lua_isnil(L,2)?0:2);
        return scene::done(L,call);
    }
    bool set=op.substr(0,3)=="Set",named=cls=="TeleportService";
    int index=named?3:2;
    if(set)deviceValues::require(L,index);
    string name=named?instanceStringArg(L,2):string();
    studioValues::charge(L,name.size()+64);
    auto& slot=s.teleportValues[{id,name}];
    BindCopy bridge;
    if(set){
        bridge.push(L,index);
        if(lua_isnil(L,-1))replace(L,slot,0);
        else replace(L,slot,-1);
        lua_pop(L,1);
        return scene::done(L,call);
    }
    if(slot){
        lua_getref(L,slot);bridge.push(L,lua_gettop(L));lua_remove(L,-2);
    }else lua_pushnil(L);
    if(lua_istable(L,-1)){resultTable(L,id,call,"teleportData");return 1;}
    return scene::returned(L,call);
}
int team(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="GetTeams")return scene::list(L,id,call,scene::matching(L,id,"Team"));
    if(op=="RebalanceTeams")return scene::done(L,call);
    int parent=s.tree.at(id).parent;
    if(!parent || s.classes.at(parent)!="Teams")
        engineError(L,"Team:GetPlayers() failed because team must be a child of the Teams service");
    std::vector<int> players;
    if(auto it=s.services.find("Players");it!=s.services.end()){
        lua_getref(L,it->second);
        int root=object(L,-1)->id;lua_pop(L,1);
        for(int p:scene::matching(L,root,"Player")){
            int f=worldMethods::fieldTable(L,p);
            lua_getfield(L,f,"Team");
            lua_getfield(L,f,"Neutral");
            if(auto o=object(L,-2);o && o->id==id && !lua_toboolean(L,-1))players.push_back(p);
            lua_pop(L,3);
        }
    }
    return scene::list(L,id,call,players);
}
bool enabled(lua_State* L,int id){
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,"Enabled");
    bool value=lua_toboolean(L,-1);lua_pop(L,2);return value;
}
string_view mode(lua_State* L,int id){
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,"Type");
    auto t=enumHandle(L,-1);
    string_view name=t && t->item>=0?itemsDB[t->item].name:"Bool";
    lua_pop(L,2);return name;
}
void initial(lua_State* L,string_view name){
    if(name=="Direction1D")lua_pushnumber(L,0);
    else if(name=="Direction2D")pushVec(L,{2,{0,0,0}});
    else if(name=="ViewportPosition")pushVec(L,{2,{-1,-1,0}});
    else if(name=="Direction3D")pushVec(L,asVec({}));
    else lua_pushboolean(L,false);
}
bool live(lua_State* L,int id){
    auto& s=session(L);
    int p=s.tree.at(id).parent;
    return p && s.classes.at(p)=="InputContext" && enabled(L,id) && enabled(L,p);
}
void notify(lua_State* L,int id,const char* event,int index){
    auto& s=session(L);
    if(s.tree.at(id).locked)return;
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,event);
    auto o=object(L,-1);
    int sig=o && s.signals.count(o->id)?o->id:0;
    lua_pop(L,2);
    if(!sig)return;
    int fire=++s.fires;
    auto connections=s.ownedConnections[id];
    deliverSignal(L,sig,fire,index?1:0,index);
    invokeListeners(L,fire,sig,index?1:0,index,connections);
}
void update(lua_State* L,int id,int index){
    auto& s=session(L);
    auto& slot=s.actionStates[id];
    if(slot)lua_getref(L,slot);
    else initial(L,mode(L,id));
    bool same=lua_rawequal(L,-1,index);
    if(auto a=vec(L,-1);a && vec(L,index)){
        auto b=vec(L,index);
        same=a->dims==b->dims && std::equal(a->v,a->v+a->dims,b->v);
    }
    lua_pop(L,1);
    if(same)return;
    replace(L,slot,index);
    if(lua_isboolean(L,index))notify(L,id,lua_toboolean(L,index)?"Pressed":"Released",0);
    notify(L,id,"StateChanged",index);
}
void changed(lua_State* L,int id,string_view field){
    auto& s=session(L);
    const auto cls=s.classes.at(id);
    if(cls=="InputAction"){
        if(field=="Type"){
            replace(L,s.actionStates[id],0);
            if(live(L,id)){
                initial(L,mode(L,id));
                notify(L,id,"StateChanged",lua_gettop(L));lua_pop(L,1);
            }
        }
        else if((field=="Enabled" || field=="Parent") && !live(L,id)){
            initial(L,mode(L,id));update(L,id,lua_gettop(L));lua_pop(L,1);
        }
    }else if(cls=="InputContext" && field=="Enabled" && !enabled(L,id)){
        for(int child:scene::matching(L,id,"InputAction")){
            initial(L,mode(L,child));update(L,child,lua_gettop(L));lua_pop(L,1);
        }
    }
}
int action(lua_State* L,int id,bool binding,string_view op,const string& call){
    auto& s=session(L);
    if(op=="Recalibrate")engineError(L,"InputBinding:Recalibrate() is not enabled");
    if(op=="GetState"){
        if(int slot=s.actionStates[id])lua_getref(L,slot);
        else initial(L,mode(L,id));
        return scene::returned(L,call);
    }
    deviceValues::require(L,2);
    if(binding){
        if(mode(L,id)!="Scriptable")engineError(L,"InputBinding:Fire() can only be called when Type is Scriptable");
        id=s.tree.at(id).parent;
        if(!id || s.classes.at(id)!="InputAction")return scene::done(L,call);
    }
    if(!live(L,id))return scene::done(L,call);
    auto type=mode(L,id);
    const char* expected=nullptr;
    if(type=="Bool"){
        if(!lua_isboolean(L,2))expected="bool";
    }else if(type=="Direction1D"){
        if(lua_type(L,2)!=LUA_TNUMBER)expected="number";
    }else{
        int n=type=="Direction3D"?3:2;
        auto v=vec(L,2);
        if(!v || v->dims!=n)expected=n==3?"Vector3":"Vector2";
    }
    if(expected)engineError(L,"%s:Fire() on InputActionType.%s should be called with a %s state",binding?"InputBinding":"Action",type.data(),expected);
    emit(L,"call",call);
    if(type=="Direction1D")lua_pushnumber(L,float(lua_tonumber(L,2)));
    else lua_pushvalue(L,2);
    update(L,id,lua_gettop(L));lua_pop(L,1);
    return 0;
}
int seat(lua_State* L,int id,const string& call){
    if(lua_isnone(L,2))engineError(L,"Argument 1 missing or nil");
    auto& s=session(L);
    auto other=object(L,2);
    if(!other && !lua_isnil(L,2))engineError(L,"Unable to cast value to Object");
    int fields=worldMethods::fieldTable(L,id);
    lua_getfield(L,fields,"Occupant");
    auto rider=object(L,-1);
    if(rider && lua_isnil(L,2)){
        lua_pushboolean(L,false);property(L,rider,"Sit",-1);lua_pop(L,1);
    }
    lua_pop(L,2);
    if(rider || !other || s.classes.find(other->id)==s.classes.end() ||
       s.classes.at(other->id)!="Humanoid" || !inModel(s,id) || !inModel(s,other->id))
        return scene::done(L,call);
    int who=other->id;
    int root=character::root(s,who);
    if(!root)return scene::done(L,call);
    int h=worldMethods::fieldTable(L,who);
    lua_getfield(L,h,"SeatPart");bool seated=object(L,-1)!=nullptr;lua_pop(L,2);
    if(seated)return scene::done(L,call);
    property(L,object(L,1),"Occupant",2);
    property(L,other,"SeatPart",1);
    lua_pushboolean(L,true);property(L,other,"Sit",-1);lua_pop(L,1);
    makeObject(L,s.names.at(id)+".SeatWeld");
    auto weld=object(L,-1);
    instance(L,weld,"Weld",1);localInstance(L,weld);
    s.tree.at(weld->id).name="SeatWeld";
    lua_pushliteral(L,"SeatWeld");property(L,weld,"Name",-1);lua_pop(L,1);
    property(L,weld,"Part0",1);
    lua_getref(L,s.tree.at(root).ref);property(L,weld,"Part1",-1);lua_pop(L,1);
    for(int j=0;j<2;j++){
        int f=worldMethods::fieldTable(L,j?root:id);
        lua_getfield(L,f,"Size");auto size=readV(L,-1);lua_pop(L,2);
        Engine relative;
        relative.p[1]=j?float(-.5*size[1]-.5):float(.5*size[1]);
        relative.r={{{1,0,0},{0,0,-1},{-0.,1,-0.}}};
        pushEngine(L,relative,"");property(L,weld,j?"C1":"C0",-1);lua_pop(L,1);
    }
    s.seatWelds[weld->id]=id;
    return scene::done(L,call);
}
int persistent(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    auto& players=s.persistentPlayers[id];
    if(op=="GetPersistentPlayers")return scene::list(L,id,call,players);
    auto obj=object(L,2);
    if(!obj && !lua_isnoneornil(L,2))engineError(L,"Unable to cast value to Object");
    if(!obj || !s.classes.count(obj->id) || s.classes.at(obj->id)!="Player")
        engineError(L,"PersistentPerPlayer player not specified.");
    auto it=std::find(players.begin(),players.end(),obj->id);
    if(op=="AddPersistentPlayer"){
        if(it==players.end())players.push_back(obj->id);
    }else if(it!=players.end())players.erase(it);
    return scene::done(L,call);
}
int invoke(lua_State* L,int id,string_view cls,string_view op,const string& call){
    if(cls=="SharedTableRegistry")return shared(L,op=="SetSharedTable",call);
    if(cls=="Teams" || cls=="Team")return team(L,id,op,call);
    if(cls=="TeleportOptions" || cls=="TeleportService")return teleport(L,id,cls,op,call);
    if(cls=="Dialog")return scene::list(L,id,call,{});
    if(cls=="InputAction" || cls=="InputBinding")return action(L,id,cls=="InputBinding",op,call);
    if(cls=="Model")return persistent(L,id,op,call);
    if(cls=="Seat" || cls=="VehicleSeat")return seat(L,id,call);
    return vectorResult(L,{},call);
}
}
