// Local equivalents for APIs that depend on the session tree. Do not read
// host process metrics or dispatch audio, rendering, or network requests.
namespace localSystems {
bool handles(string_view c,string_view k){
    if(c=="Stats")return k=="GetMemoryUsageMbForTag" || k=="GetTotalMemoryUsageMb";
    if(c=="SoundService")return k=="PlayLocalSound";
    if(c=="RocketPropulsion")return k=="Fire" || k=="Abort";
    if(c=="JointsService")return k=="SetJoinAfterMoveInstance" || k=="SetJoinAfterMoveTarget" ||
        k=="ShowPermissibleJoints" || k=="CreateJoinAfterMoveJoints" || k=="ClearJoinAfterMoveJoints";
    if(c=="GuiService")return k=="SendNotification" || k=="Select" || k=="AddSelectionParent" || k=="AddSelectionTuple" ||
        k=="RemoveSelectionGroup" || k=="CloseInspectMenu";
    if(c=="Chat")return k=="Chat" || k=="SetBubbleChatSettings" || k=="RegisterChatCallback" || k=="InvokeChatCallback";
    if(c=="SocialService")return k=="GetPlayersByPartyId";
    if(c=="DebuggerManager")return k=="GetDebuggers";
    if(c=="PlayerViewService")return k=="GetDeviceCameraCFrame";
    if(c=="TextChannel")return k=="SetDirectChatRequester";
    if(c=="TextChatService")return k=="DisplayBubble";
    return c=="ReplicatedFirst" && k=="RemoveDefaultLoadingScreen";
}
void init(lua_State* L,Object* o,string_view c){
    auto set=[&](const char* k){property(L,o,k,-1);lua_pop(L,1);};
    auto num=[&](const char* k,float x){lua_pushnumber(L,x);set(k);};
    if(c=="RocketPropulsion"){
        lua_pushlightuserdata(L,&nilMarker);set("Target");
        pushVec(L,asVec({}));set("TargetOffset");
        pushVec(L,asVec({400000,400000,0}));set("MaxTorque");
        num("TargetRadius",4);num("MaxThrust",4000);num("ThrustP",5);num("ThrustD",.001f);
        num("MaxSpeed",30);num("CartoonFactor",.7f);num("TurnP",3000);num("TurnD",500);
    }else if(c=="TextChannel"){
        lua_pushlightuserdata(L,&nilMarker);set("DirectChatRequester");
    }
}
int stats(lua_State* L,string_view k,const string& path){
    auto& s=session(L);
    if(k=="MemoryTrackingEnabled")lua_pushboolean(L,true);
    else if(k=="InstanceCount" || k=="PrimitivesCount" || k=="MovingPrimitivesCount"){
        int n=0;
        auto& tree=s.tree;
        if((s.boundsWork+=tree.size())>1000000)stop(s,"instance statistics budget",L);
        for(auto& [key,state]:tree){
            if(!inModel(s,key))continue;
            if(k=="InstanceCount")++n;
            else if(localPart(s,key) && worldMethods::root(s,key) &&
                    (k!="MovingPrimitivesCount" || !worldMethods::flag(L,key,"Anchored")))++n;
        }
        lua_pushinteger(L,n);
    }else if(k=="FrameTime" || k=="HeartbeatTime" || k=="HeartbeatTimeMs")
        lua_pushnumber(L,(k=="HeartbeatTimeMs"?1000.:1.)/s.frameHz);
    else if(k=="DataReceiveKbps" || k=="DataSendKbps" || k=="ContactsCount" ||
            k=="PhysicsReceiveKbps" || k=="PhysicsSendKbps" || k=="PhysicsStepTime" ||
            k=="PhysicsStepTimeMs")lua_pushnumber(L,0);
    else return -1;
    emit(L,"read","do local _ = "+path+" end");return 1;
}
int memory(lua_State* L,string_view op,const string& call){
    auto& s=session(L);
    string_view tag;
    if(op=="GetMemoryUsageMbForTag"){
        deviceValues::require(L,2);
        if(lua_istable(L,2))engineError(L,"Unable to cast %s to DeveloperMemoryTag",localData::castName(L,2));
        tag=itemsDB[deviceValues::item(L,2,"DeveloperMemoryTag")].name;
    }
    // Approximate guest-only categories. Never sample the machine's memory.
    double heap=double(lua_gc(L,LUA_GCCOUNT,0))*1024;
    double tree=double(s.tree.size())*sizeof(InstanceState);
    double signals=double(s.connections.size())*sizeof(Connection);
    double usage=0;
    if(tag.empty())usage=heap+tree+signals;
    else if(tag=="LuaHeap")usage=heap;
    else if(tag=="Instances")usage=tree;
    else if(tag=="Signals")usage=signals;
    else if(tag=="Internal")usage=sizeof(Session);
    lua_pushnumber(L,usage/1048576.);
    return scene::returned(L,call);
}
int ancestor(Session& s,int id,string_view cls){
    for(int p=s.tree.at(id).parent;p;p=s.tree.at(p).parent)
        if(isClass(s.classes.at(p),cls))return p;
    return 0;
}
string path(lua_State* L,int id){
    auto& s=session(L);
    std::vector<int> parts;
    for(int p=id;p && s.classes.at(p)!="DataModel";p=s.tree.at(p).parent)parts.push_back(p);
    string name;
    for(auto i=parts.rbegin();i!=parts.rend();++i){
        if(i!=parts.rbegin())name+=".";
        name+=s.tree.at(*i).name;
        if(name.size()>MiB)luaL_error(L,"instance path too long");
    }
    return name;
}
void selected(lua_State* L){
    auto& s=session(L);
    if(lua_isnil(L,3))return;
    int item=clientPlayer::instanceArg(L,3);
    if(!isClass(s.classes.at(item),"GuiObject"))
        engineError(L,"Expected GuiObject got %s for GuiService.SelectedObject.",s.classes.at(item).c_str());
    if(!ancestor(s,item,"PlayerGui"))
        engineError(L,"Cannot set GuiService.SelectedObject to %s because it is not a descendant of a PlayerGui",path(L,item).c_str());
}
int gui(lua_State* L,string_view op,const string& call){
    auto& s=session(L);
    if(op=="SendNotification"){
        deviceValues::require(L,2);
        if(!lua_istable(L,2) || lua_objlen(L,2)>0)engineError(L,"Unable to cast %s to Dictionary",localData::castName(L,2));
        engineError(L,"GuiService:SendNotification is not yet enabled!");
    }
    if(op=="CloseInspectMenu"){s.inspectMenuOpen=false;return scene::done(L,call);}
    if(op=="Select"){
        int node=clientPlayer::instanceArg(L,2);
        if(!node)engineError(L,"GuiService:Select() called with a nil value");
        if(!isClass(s.classes.at(node),"BasePlayerGui") && !ancestor(s,node,"BasePlayerGui"))
            engineError(L,"Calling GuiService:Select() on an instance that is not a descendant of a BasePlayerGui");
        // No input navigation tick is generated by the call itself.
        s.selectionRoot=node;
        return scene::done(L,call);
    }
    int parent=op=="AddSelectionParent"?clientPlayer::instanceArg(L,3):0;
    string name=instanceStringArg(L,2);
    if(op=="RemoveSelectionGroup")s.selectionGroups.erase(name);
    else{
        std::vector<int> ids;
        if(parent)ids.push_back(parent);
        if(op=="AddSelectionTuple")for(int i=3;i<=lua_gettop(L);i++){
            auto obj=object(L,i);
            if(obj && s.tree.count(obj->id))ids.push_back(obj->id);
        }
        studioValues::charge(L,64+name.size()+ids.size()*sizeof(int));
        s.selectionGroups[std::move(name)]=std::move(ids);
    }
    return scene::done(L,call);
}
int bubble(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="RegisterChatCallback" || op=="InvokeChatCallback"){
        int key=deviceValues::item(L,2,"ChatCallbackType");
        if(op=="RegisterChatCallback"){
            deviceValues::require(L,3);
            if(!lua_isfunction(L,3))engineError(L,"Unable to cast value to function");
            int next=lua_ref(L,3);
            auto& prior=s.chatCallbacks[key];
            if(prior)lua_unref(L,prior);
            prior=next;
            return scene::done(L,call);
        }
        auto it=s.chatCallbacks.find(key);
        if(it==s.chatCallbacks.end())return scene::done(L,call);
        lua_remove(L,2);
        lua_getref(L,it->second);
        return invokeLocalCallback(L,call);
    }
    if(op=="SetDirectChatRequester"){
        int player=clientPlayer::instanceArg(L,2);
        if(s.chatRequesters.count(id))
            engineError(L,"TextChannel:SetDirectChatRequester: Cannot setDirectChatRequest when it is already present");
        if(!player || s.classes.at(player)!="Player")
            engineError(L,"TextChannel:SetDirectChatRequester: Player object must not be nil");
        s.chatRequesters[id]=player;
        return scene::done(L,call);
    }
    if(op=="SetBubbleChatSettings"){
        deviceValues::require(L,2);
        if(s.bubbleSettings)lua_unref(L,s.bubbleSettings);
        s.bubbleSettings=lua_ref(L,2);
        return scene::done(L,call);
    }
    if(op=="Chat" && !lua_isnoneornil(L,4))deviceValues::item(L,4,"ChatColor");
    auto message=instanceStringArg(L,3);
    int node=clientPlayer::instanceArg(L,2);
    if(!node)engineError(L,"partOrCharacter must be non-nil");
    auto& c=s.classes.at(node);
    if(!isClass(c,"BasePart") && !isClass(c,"Model"))engineError(L,"partOrCharacter must be a Part or a Character");
    if(!ancestor(s,node,"Workspace"))engineError(L,"partOrCharacter must be in the Workspace");
    if(isClass(c,"Model") && (!s.localPlayerId || clientPlayer::character(L,s.localPlayerId)!=node))
        engineError(L,"partOrCharacter is not a legal character");
    if(message.empty())engineError(L,"message must be non-empty");
    return scene::done(L,call);
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    auto& s=session(L);
    if(cls=="DebuggerManager")return scene::list(L,id,call,scene::matching(L,id,"ScriptDebugger"));
    if(cls=="SocialService"){
        auto party=instanceStringArg(L,2);
        std::vector<int> players;
        auto it=s.services.find("Players");
        if(!party.empty() && it!=s.services.end()){
            lua_getref(L,it->second);
            int owner=object(L,-1)->id;
            lua_pop(L,1);
            for(auto child:scene::matching(L,owner,"Player")){
                lua_getref(L,s.tree.at(child).ref);
                lua_getref(L,object(L,-1)->fields);
                lua_getfield(L,-1,"PartyId");
                if(lua_type(L,-1)==LUA_TSTRING && bytes(L,-1)==party)players.push_back(child);
                lua_pop(L,3);
            }
        }
        return scene::list(L,id,call,players);
    }
    if(cls=="PlayerViewService"){
        int player=lua_isnoneornil(L,2)?0:clientPlayer::instanceArg(L,2);
        if(!player || s.classes.at(player)!="Player")engineError(L,"No player specified");
        // Offline clients have no replicated device-camera samples.
        pushEngine(L,Engine{},"");
        return scene::returned(L,call);
    }
    if(cls=="Stats")return memory(L,op,call);
    if(cls=="GuiService")return gui(L,op,call);
    if(cls=="SoundService"){
        int sound=clientPlayer::instanceArg(L,2);
        if(!sound || s.classes.at(sound)!="Sound")engineError(L,"SoundService:PlayLocalSound expects a Sound object.");
    }else if(cls=="JointsService"){
        if(op=="SetJoinAfterMoveInstance")s.joinInstance=clientPlayer::instanceArg(L,2);
        if(op=="SetJoinAfterMoveTarget")s.joinTarget=clientPlayer::instanceArg(L,2);
        if(op=="ClearJoinAfterMoveJoints")s.joinTarget=s.joinInstance=0;
        if(op=="ShowPermissibleJoints")s.joinPreview=s.joinTarget && s.joinInstance;
        else s.joinPreview=false;
    }else if(cls=="RocketPropulsion")s.effectValues[id]=op=="Fire"?1:0;
    else if(cls=="ReplicatedFirst")s.loadingScreenRemoved=true;
    else return bubble(L,id,op,call);
    return scene::done(L,call);
}
}
