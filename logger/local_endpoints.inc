// Unpublished place, local data only. No access to remote storage, audio or test sessions.
namespace localEndpoints {
bool unavailable(string_view c){
    for(auto name:{"TerrainIterateOperation","TerrainWriteOperation","TerrainModifyOperation","TerrainReadOperation",
        "ExecutedRemoteCommand","MemoryStoreDistributedCounter","MLSession","NetworkReplicator","OpenCloudApiV1",
        "ClientReplicator","ServerReplicator","NetworkClient","NetworkServer",
        "Capture","ScreenshotCapture","VideoCapture","AdReward",
        "PluginGui","QueueMessage","SensorBase","StandardQueue","TestExecutionContext","TextFilterResult",
        "VideoSampler","WebSocketClient","WebStreamClient",
        "DebuggerManager","ScriptDebugger","TextFilterTranslatedResult","ExplorerServiceVisibilityService",
        "VoxelBuffer","Controller","DataStore","GlobalDataStore","OrderedDataStore","DataStoreKeyInfo","DataStorePages",
        "Pages","MemoryStoreQueue","MemoryStoreHashMap","MemoryStoreSortedMap","Logger","TestCase","TestSuite",
        "TestFailure","TestResult","TestRunResult"})if(c==name)return true;
    return false;
}
bool controller(string_view c){
    return c=="HumanoidController" || c=="SkateboardController" || c=="VehicleController";
}
bool handles(string_view c,string_view k){
    if(c=="ClientReplicator")return k=="GetPlayer";
    if(testObject(c))return localTests::handles(c,k);
    if(controller(c))return k=="BindButton" || k=="bindButton" || k=="UnbindButton" ||
        k=="GetButton" || k=="getButton";
    if(c=="AnimationNodeDefinition")return k=="GetOrderedInputPinNames" || k=="SetOrderedInputPinNames" || k=="AddInputPin" || k=="RemoveInputPin";
    if(c=="AdService")return k=="CreateAdRewardFromDevProductId";
    if(c=="AnimationRigData")return k=="Inspect" || k=="LoadFromModel";
    if(c=="AnimationClipProvider")return k=="GetAnimatedImageClipsChangedSignal";
    if(c=="AudioPlayer")return k=="Cancel";
    if(c=="AudioStreamReader")return k=="Read" || k=="Peek";
    if(c=="AudioStreamWriter")return k=="Write" || k=="Space";
    if(c=="AudioRecorder")return k=="GetTemporaryContent" || k=="Clear" || k=="Stop";
    if(c=="Terrain")return k=="ReadVoxelsAsync_beta" || k=="WriteVoxelsAsync_beta" || k=="IterateVoxelsAsync_beta" ||
        k=="ModifyVoxelsAsync_beta" || k=="ClearVoxelsAsync_beta";
    if(c=="DataStoreService")return k=="GetDataStore" || k=="GetOrderedDataStore" || k=="GetGlobalDataStore" ||
        k=="ListDataStoresAsync" || k=="GetRequestBudgetForRequestType" || k=="SetRateLimitForRequestType";
    if(c=="MemoryStoreService")return k=="GetQueue" || k=="GetHashMap" || k=="GetSortedMap" || k=="GetDistributedCounter";
    if(c=="MatchmakingService")return k=="GetServerAttribute" || k=="InitializeServerAttributesForStudio" || k=="SetServerAttribute";
    if(c=="QueueService")return k=="GetStandardQueue";
    if(c=="TestService")return k=="ListTests" || k=="RegisterTest" || k=="RegisterSuite" || k=="RunTestsAsync" || k=="ResetTestRegistry" || k=="ScopeTime" || k=="isFeatureEnabled";
    if(c=="StudioTestService")return k=="CanLeaveTest" || k=="LeaveTest" || k=="GetTestArgs";
    if(c=="ScriptService")return k=="ResolveModulePath";
    return c=="GuiService" && k=="DismissNotification";
}
void init(lua_State* L,Object* o,const string& cls){
    auto set=[&](const char* key){property(L,o,key,-1);lua_pop(L,1);};
    if(cls=="AnimationNodeDefinition"){
        session(L).tree.at(o->id).name="Instance";lua_pushliteral(L,"Instance");set("Name");
        lua_pushliteral(L,"");set("NodeId");
        pushDefaultEnum(L,"AnimationNodeType","InvalidNode");set("NodeType");
    }else if(cls=="AudioStreamReader" || cls=="AudioStreamWriter"){
        pushDefaultEnum(L,"AudioChannelLayout","Mono");set("Layout");
        pushDefaultEnum(L,"AudioSampleFormat","Float32");set("SampleFormat");
        pushDefaultEnum(L,"AudioWindowSize","Medium");set("WindowSize");
        lua_pushnumber(L,48000);set("SampleRate");
    }else if(cls=="AudioRecorder"){
        pushDefaultEnum(L,"AudioChannelLayout","Stereo");set("Layout");
        lua_pushboolean(L,false);set("IsRecording");lua_pushnumber(L,0);set("TimeLength");
    }
}
void charge(lua_State* L,size_t n){
    auto& s=session(L);
    if((s.endpointWork+=n+32)>16*MiB)stop(s,"local service budget",L);
}
int pins(lua_State* L,int id,string_view op,const string& call){
    auto& list=session(L).nodePins[id];
    charge(L,list.size()*sizeof(string));
    if(op=="GetOrderedInputPinNames"){
        lua_createtable(L,int(list.size()),0);
        int i=0;
        for(auto& k:list){charge(L,k.size());lua_pushlstring(L,k.data(),k.size());lua_rawseti(L,-2,++i);}
        resultTable(L,id,call,"pinNames");return 1;
    }
    if(op=="SetOrderedInputPinNames"){
        deviceValues::require(L,2);
        if(!lua_istable(L,2))engineError(L,"Unable to cast %s to Array",deviceValues::typeName(L,2));
        std::vector<string> next;
        lua_pushnil(L);
        while(lua_next(L,2)){
            charge(L,32);
            if(lua_type(L,-2)!=LUA_TNUMBER)engineError(L,"Unable to cast Dictionary to Array");
            lua_pop(L,1);
        }
        int n=lua_objlen(L,2);
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,2,i);
            bool ok=lua_type(L,-1)==LUA_TSTRING;
            if(ok){auto name=stringData(L,-1);charge(L,name.size());next.emplace_back(name);}
            lua_pop(L,1);
            if(!ok)return scene::done(L,call);
        }
        list=std::move(next);
    }else{
        auto key=instanceStringArg(L,2);charge(L,key.size());
        if(op=="AddInputPin")list.push_back(std::move(key));
        else{
            auto it=std::find(list.begin(),list.end(),key);
            if(it!=list.end())list.erase(it);
        }
    }
    return scene::done(L,call);
}
// Studio starts with a full local request budget. Changing refill limits does
// not consume that balance; no request can be submitted in this profile.
int store(lua_State* L,string_view op,const string& call){
    if(op=="GetRequestBudgetForRequestType" || op=="SetRateLimitForRequestType"){
        bool read=op=="GetRequestBudgetForRequestType";
        if(!read)deviceValues::require(L,4);
        auto kind=itemsDB[deviceValues::item(L,2,"DataStoreRequestType")].name;
        bool small=kind=="ListAsync" || kind=="GetVersionAsync" || kind=="RemoveVersionAsync" ||
            kind=="GetSortedAsync" || kind=="OrderedList" || kind=="StandardList";
        bool ordered=kind=="SetIncrementSortedAsync" || kind=="OrderedWrite" || kind=="OrderedRemove";
        if(read){
            lua_pushnumber(L,small?34:ordered?110:kind=="OnUpdate"?15:580);
            return scene::returned(L,call);
        }
        if(kind=="UpdateAsync" || kind=="OnUpdate")
            engineError(L,"SetRateLimitForRequestType: Does not apply to DataStoreRequestType.%s.",kind.data());
        bool modern=kind.substr(0,8)=="Standard" || kind.substr(0,7)=="Ordered";
        auto limit=[&](int idx,int max){
            deviceValues::require(L,idx);
            double n=std::trunc(lua_tonumber(L,idx));
            if(!(n>=INT32_MIN && n<=INT32_MAX))engineError(L,"Invalid rate limit");
            if(n<0 || n>max)engineError(L,"SetRateLimitForRequestType: proposed %s limit %d for DataStoreRequestType.%s is out of range [0, %d].",
                idx==3?"base":"per-player",int(n),kind.data(),max);
            return int(n);
        };
        int base=limit(3,modern?10000:small?5:ordered?30:60);
        int per=limit(4,modern?200:small?2:ordered?5:40);
        session(L).storeRates[string(kind)]={base,per};
        return scene::done(L,call);
    }
    if(op=="GetDataStore" || op=="GetOrderedDataStore"){
        auto validate=[&](int i,const char* key){
            auto value=instanceStringArg(L,i);
            if(value.empty())engineError(L,"DataStore %s can't be empty string",key);
            if(value.size()>50)engineError(L,"DataStore %s is too long",key);
        };
        validate(2,"name");if(!lua_isnoneornil(L,3))validate(3,"scope");
        if(op=="GetDataStore" && !lua_isnoneornil(L,4)){
            auto o=object(L,4);
            if(!o || !session(L).tree.count(o->id))engineError(L,"Unable to cast value to Object");
            if(session(L).classes.at(o->id)!="DataStoreOptions")engineError(L,"510: Options instance not of type DataStoreOptions");
        }
    }
    engineError(L,"You must publish this place to the web to access DataStore.");
    return 0;
}
int attributes(lua_State* L,string_view op,const string& call){
    auto& s=session(L);
    auto& current=s.serverValues;
    auto reply=[&](bool ok,const string& message){
        lua_pushboolean(L,ok);
        if(message.empty())lua_pushnil(L);else lua_pushlstring(L,message.data(),message.size());
        return scene::returned(L,call,2);
    };
    deviceValues::require(L,2);
    if(op=="InitializeServerAttributesForStudio"){
        if(!lua_istable(L,2))engineError(L,"Unable to cast %s to Dictionary",deviceValues::typeName(L,2));
        std::map<string,int> next;
        lua_pushnil(L);
        while(lua_next(L,2)){
            if(lua_type(L,-2)!=LUA_TSTRING)engineError(L,"Unable to cast Array to Dictionary");
            auto key=stringData(L,-2);charge(L,key.size());
            int kind=lua_type(L,-1);
            if(kind!=LUA_TSTRING && kind!=LUA_TNUMBER && kind!=LUA_TBOOLEAN)
                return reply(false,"Invalid type for server attribute: '"+string(key)+"'");
            next.emplace(string(key),kind);
            lua_pop(L,1);
        }
        for(auto& [key,kind]:next){
            lua_pushlstring(L,key.data(),key.size());lua_rawget(L,2);
            kind=lua_ref(L,-1);lua_pop(L,1);
        }
        for(auto& [key,ref]:current)lua_unref(L,ref);
        current=std::move(next);
        return reply(true,{});
    }
    auto key=instanceStringArg(L,2);charge(L,key.size());
    bool set=op=="SetServerAttribute";
    if(set)deviceValues::require(L,3);
    auto it=current.find(key);
    if(it==current.end()){
        if(set)lua_pushboolean(L,false);else lua_pushnil(L);
        auto text="Server attribute '"+key+"' not found";
        lua_pushlstring(L,text.data(),text.size());
        return scene::returned(L,call,2);
    }
    lua_getref(L,it->second);
    if(!set){lua_pushnil(L);return scene::returned(L,call,2);}
    int kind=lua_type(L,-1);lua_pop(L,1);
    if(kind!=lua_type(L,3))return reply(false,"Value for attribute '"+key+"' must be "+
        (kind==LUA_TNUMBER?"a number":kind==LUA_TSTRING?"a string":"boolean"));
    lua_unref(L,it->second);it->second=lua_ref(L,3);
    return reply(true,{});
}
// A value descriptor only. It cannot display an ad or grant a purchase.
int rewardText(lua_State* L){
    auto value=adReward(L,1);
    if(!value)luaL_error(L,"expected AdReward");
    auto text="AdReward { type = DevProduct, productId = "+std::to_string(value->product)+" }";
    lua_pushlstring(L,text.data(),text.size());return 1;
}
int rewardEqual(lua_State* L){
    auto a=adReward(L,1),b=adReward(L,2);
    lua_pushboolean(L,a && b && a->product==b->product);return 1;
}
int rewardMember(lua_State* L){
    const char* k=lua_isstring(L,2)?lua_tostring(L,2):"";
    engineError(L,lua_gettop(L)>2?"%s is not a valid member of AdReward":"'%s' is not a valid member of AdReward",k);
    return 0;
}
void prepare(lua_State* L){
    luaL_newmetatable(L,"KarityAdReward");
    bindValueSlot(L,"__index",rewardMember);
    bindValueSlot(L,"__newindex",rewardMember);
    lua_pushcfunction(L,rewardText,"__tostring");lua_setfield(L,-2,"__tostring");
    lua_pushcfunction(L,rewardEqual,"__eq");lua_setfield(L,-2,"__eq");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
}
int reward(lua_State* L,const string& call){
    deviceValues::require(L,2);
    double v=lua_isboolean(L,2)?lua_toboolean(L,2):lua_tonumber(L,2);
    if((!lua_isboolean(L,2) && !lua_isnumber(L,2)) || !(v>=-0x1p63 && v<0x1p63))
        engineError(L,"Unable to cast %s to int64",deviceValues::typeName(L,2));
    int name=namedValue(L,call,"adReward");
    auto data=static_cast<AdRewardValue*>(lua_newuserdatatagged(L,sizeof(AdRewardValue),AdRewardTag));
    *data={int64_t(v),name};
    luaL_getmetatable(L,"KarityAdReward");lua_setmetatable(L,-2);return 1;
}
// Binding is an instance-local input subscription. It does not survive a
// clone and does not itself press a button on the virtual desktop.
int button(lua_State* L,int id,string_view op,const string& call){
    bool bind=op=="BindButton" || op=="bindButton";
    if(bind)deviceValues::require(L,3);
    deviceValues::require(L,2);
    int item;
    if(lua_type(L,2)==LUA_TSTRING){
        int g=descriptorGroup("Button");
        item=itemIndex(g,bytes(L,2));
        if(item<0)item=itemIndex(g,"Jump");
    }else if(lua_type(L,2)==LUA_TNUMBER || enumHandle(L,2)){
        item=deviceValues::item(L,2,"Button");
    }else{
        const char* type=deviceValues::typeName(L,2);
        if(lua_istable(L,2)){
            lua_pushnil(L);
            type="Array";
            if(lua_next(L,2)){
                if(lua_type(L,-2)!=LUA_TNUMBER)type="Dictionary";
                lua_pop(L,2);
            }
        }else if(lua_isfunction(L,2))type="Function";
        else if(auto obj=object(L,2);obj && session(L).tree.count(obj->id))type="Instance";
        else if(auto ui=uiType(L,2))type=ui;
        else if(string_view(type)=="CFrame")type="CoordinateFrame";
        engineError(L,"Unable to cast %s to Button",type);
    }
    auto key=std::make_pair(id,item);
    auto& buttons=session(L).controllerButtons;
    if(bind)buttons.insert(key);
    else if(op=="UnbindButton")buttons.erase(key);
    else{
        if(!buttons.count(key))engineError(L,"Button has not been bound. Call BindButton first.");
        lua_pushboolean(L,false);
        return scene::returned(L,call);
    }
    return scene::done(L,call);
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(cls=="ClientReplicator" && op=="GetPlayer"){
        auto& s=session(L);
        if(!s.services.count("Players")){
            int parent=s.tree.at(id).parent;
            int model=s.tree.count(parent)?s.tree.at(parent).parent:0;
            if(!model || !s.tree.count(model))engineError(L,"ClientReplicator is detached");
            lua_getref(L,s.tree.at(model).ref);
            int root=lua_gettop(L);
            makeObject(L,"game:GetService(\"Players\")");
            initializeService(L,"Players",root);
            lua_pop(L,2);
        }
        if(s.localPlayerId && s.tree.count(s.localPlayerId))lua_getref(L,s.tree.at(s.localPlayerId).ref);
        else lua_pushnil(L);
        return scene::returned(L,call);
    }
    if(testObject(cls))return localTests::invoke(L,id,cls,op,call);
    if(controller(cls))return button(L,id,op,call);
    if(cls=="AdService")return reward(L,call);
    if(cls=="AnimationNodeDefinition")return pins(L,id,op,call);
    if(cls=="MatchmakingService")return attributes(L,op,call);
    if(cls=="DataStoreService")return store(L,op,call);
    if(cls=="MemoryStoreService"){
        deviceValues::require(L,2);
        if(op=="GetDistributedCounter")engineError(L,"MemoryStoreDistributedCounter is not enabled.");
        engineError(L,"You must publish this place to use MemoryStoreService.");
    }
    if(cls=="QueueService"){
        deviceValues::require(L,2);
        lua_createtable(L,0,3);
        lua_pushliteral(L,"AccessDenied");lua_setfield(L,-2,"Code");
        lua_pushliteral(L,"QueueService is not enabled.");lua_setfield(L,-2,"Message");
        lua_pushboolean(L,false);lua_setfield(L,-2,"Retryable");
        lua_error(L);
    }
    if(cls=="Terrain")engineError(L,"Beta is not enabled");
    if(cls=="AnimationRigData"){
        if(op=="Inspect")engineError(L,"AnimationRigData:Inspect is not yet enabled");
        if(lua_isnone(L,2))engineError(L,"Argument 1 missing or nil");
        auto obj=object(L,2);
        if(!lua_isnil(L,2) && (!obj || !session(L).tree.count(obj->id)))engineError(L,"Unable to cast value to Object");
        lua_pushboolean(L,obj && isClass(session(L).classes.at(obj->id),"Model"));
        return scene::returned(L,call);
    }
    if(cls=="AnimationClipProvider"){
        deviceValues::require(L,2);engineError(L,"AnimatedImage is not enabled");
    }
    if(cls=="AudioPlayer"){lua_pushboolean(L,false);return scene::returned(L,call);}
    if(cls=="AudioRecorder"){
        if(op=="GetTemporaryContent"){pushContent(L,{},0);return scene::returned(L,call);}
        return scene::done(L,call);
    }
    if(cls=="AudioStreamWriter" || cls=="AudioStreamReader")engineError(L,"%s is not enabled",cls.c_str());
    if(cls=="StudioTestService"){
        if(op=="GetTestArgs"){lua_pushnil(L);return scene::returned(L,call);}
        if(op=="CanLeaveTest" && session(L).clientStartup){lua_pushboolean(L,false);return scene::returned(L,call);}
        engineError(L,"CanLeaveTest/LeaveTest: can only be called from the client DataModel of a running Studio test session");
    }
    if(cls=="TestService"){
        if(op=="ScopeTime")engineError(L,"ScopeTime is not a valid member of TestService");
        if(op=="isFeatureEnabled")engineError(L,"Flag %s referenced from Lua isn't defined in C++ code",instanceStringArg(L,2).c_str());
        if(session(L).clientStartup)return localTests::invoke(L,id,cls,op,call);
        string prefix=op=="RegisterTest"?"TestService test registration":"TestService:"+string(op);
        engineError(L,"%s only works while playtesting (press Play/Run in Studio) or on a Team Test server -- not in Edit mode or the command bar. (TestService.Enabled is false here.)",prefix.c_str());
    }
    if(cls=="ScriptService")luaL_error(L,"ScriptService:ResolveModulePath is not enabled");
    engineError(L,"GuiService:DismissNotification is not yet enabled!");
    return 0;
}
} // namespace localEndpoints
