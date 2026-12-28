// The trace has no live account, moderation backend or network.
// Keep local validation separate from requests that require an external response.
namespace offlineCalls {
bool market(string_view op);
bool handles(string_view c,string_view op){
    if(c=="MarketplaceService")return market(op);
    if(c=="PolicyService")return op=="GetPolicyInfoForPlayerAsync";
    if(c=="SocialService")return op=="CanSendGameInviteAsync" || op=="CanSendCallInviteAsync";
    if(c=="Chat")return op=="CanUserChatAsync" || op=="CanUsersChatAsync" ||
        op=="FilterStringAsync" || op=="FilterStringForBroadcast" || op=="FilterStringForPlayerAsync";
    if(c=="TextChatService")return op=="CanUserChatAsync" || op=="CanUsersChatAsync" ||
        op=="CanUsersDirectChatAsync" || op=="GetChatGroupsAsync";
    if(c=="TextChannel")return op=="AddUserAsync" || op=="SendAsync";
    if(c=="TextService")return op=="FilterStringAsync" || op=="FilterAndTranslateStringAsync";
    if(c=="VoiceChatService")return op=="GetChatGroupsAsync" || op=="IsVoiceEnabledForUserIdAsync";
    if(c=="LogService")return op=="GetLogHistoryAsync";
    if(c=="UserService")return op=="GetUserFromGlobalUserIdAsync" || op=="GetUserInfosByUserIdsAsync";
    if(c=="Players")return op=="GetFriendsAsync" || op=="GetCharacterAppearanceInfoAsync" ||
        op=="GetProfileConfigurationFromUserIdAsync" || op=="GetBanHistoryAsync" || op=="GetNameFromUserIdAsync" || op=="GetUserIdFromNameAsync";
    if(c=="HttpService")return op=="GetSecret" || op=="GetAsync" || op=="PostAsync" ||
        op=="RequestAsync" || op=="CreateWebStreamClient";
    return c=="DataStoreOptions" && op=="SetExperimentalFeatures";
}
void user(lua_State* L,int i,bool typed=true){
    deviceValues::require(L,i);
    if(typed && userData(L,i))return;
    if(lua_isboolean(L,i) || lua_isnumber(L,i))return;
    engineError(L,"Unable to cast %s to %s",localData::castName(L,i),typed?"User":"int64");
}
void player(lua_State* L,int i){
    deviceValues::require(L,i);
    if(session(L).classes.at(clientPlayer::instanceArg(L,i))!="Player")
        engineError(L,"Argument %d is invalid: expected 'Player' instance type",i-1);
}
void dict(lua_State* L,int i){
    deviceValues::require(L,i);
    if(!lua_istable(L,i))engineError(L,"Unable to cast %s to Dictionary",localData::castName(L,i));
    if(lua_objlen(L,i))engineError(L,"Unable to cast Array to Dictionary");
}
int array(lua_State* L,int i,bool objects=false){
    deviceValues::require(L,i);
    if(!lua_istable(L,i) || offlineAssets::dictionary(L,i)){
        if(objects)engineError(L,"Unable to cast value to Objects");
        engineError(L,"Unable to cast %s to Array",localData::castName(L,i));
    }
    int n=lua_objlen(L,i);
    if(n>65536)stop(session(L),"service argument budget",L);
    studioValues::charge(L,size_t(n)*16);
    if(objects)for(int j=1;j<=n;j++){
        lua_rawgeti(L,i,j);solid::objectId(L,-1);lua_pop(L,1);
    }
    return n;
}
void url(lua_State* L,int i){
    if(lua_type(L,i)!=LUA_TSTRING)engineError(L,"Invalid URL type, URL should be a string or secret.");
    if(bytes(L,i).empty())engineError(L,"Empty URL");
}
int http(lua_State* L,string_view op){
    if(op=="GetSecret"){
        deviceValues::require(L,2);
        engineError(L,"Can't find secret with given key");
    }
    if(op=="RequestAsync" || op=="CreateWebStreamClient"){
        bool stream=op=="CreateWebStreamClient";
        int arg=stream?3:2;
        dict(L,arg);
        if(stream)deviceValues::item(L,2,"WebStreamClientType");
        lua_pushliteral(L,"Url");lua_rawget(L,arg);
        if(lua_isnil(L,-1))engineError(L,"Invalid request options");
        url(L,-1);lua_pop(L,1);
    }else{
        if(op=="PostAsync"){
            if(!lua_isnoneornil(L,4))deviceValues::item(L,4,"HttpContentType");
            deviceValues::require(L,3);
        }
        deviceValues::require(L,2);url(L,2);
    }
    // A valid request keeps the existing external-result handle, never sent.
    return -1;
}
double number(lua_State* L,int i){
    if(auto u=userData(L,i))return double(u->id);
    return lua_isboolean(L,i)?lua_toboolean(L,i):std::trunc(lua_tonumber(L,i));
}
bool market(string_view op){
    return op=="GetUsersPriceLevelsAsync" || op=="CanUsersTransferRobuxAsync" ||
        op=="GetUserSubscriptionDetailsAsync" || op=="GetUserSubscriptionStatusAsync" ||
        op=="GetUserSubscriptionPaymentHistoryAsync" || op=="GetPassOwnershipAsync" ||
        op=="GetSubscriptionProductInfoAsync" || op=="GetRobloxSubscriptionDetailsAsync" ||
        op=="PlayerOwnsAsset" || op=="PlayerOwnsAssetAsync" ||
        op=="PlayerOwnsBundle" || op=="PlayerOwnsBundleAsync";
}
// Reject invalid local arguments. Never grant a purchase, an entitlement,
// permission to contact another user, or a positive policy decision.
int commerce(lua_State* L,string_view op){
    if(op=="GetUsersPriceLevelsAsync"){
        if(!array(L,2))engineError(L,"MarketplaceService:GetUsersPriceLevelsAsync() must have at least one user ID");
    }else if(op=="GetSubscriptionProductInfoAsync"){
        deviceValues::require(L,2);
        if(lua_type(L,2)!=LUA_TSTRING)engineError(L,"Invalid SubscriptionId");
        if(bytes(L,2).empty())engineError(L,"Missing SubscriptionId");
    }else if(op=="PlayerOwnsAsset" || op=="PlayerOwnsAssetAsync"){
        user(L,3,false);
        deviceValues::require(L,2);clientPlayer::instanceArg(L,2);
        if(number(L,3)<=0)engineError(L,"MarketplaceService:PlayerOwnsAsset() second argument is not a valid assetId (supplied assetId was less than 0)");
        player(L,2);
    }else{
        if(op=="CanUsersTransferRobuxAsync")user(L,3);
        else if(op=="GetPassOwnershipAsync" || op=="PlayerOwnsBundle" || op=="PlayerOwnsBundleAsync")user(L,3,false);
        else if(op!="GetRobloxSubscriptionDetailsAsync")deviceValues::require(L,3);
        player(L,2);
    }
    return -1;
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(cls=="MarketplaceService")return commerce(L,op);
    if(cls=="SocialService" || cls=="PolicyService"){
        if(op=="CanSendGameInviteAsync" && !lua_isnoneornil(L,3))user(L,3);
        deviceValues::require(L,2);
        int p=clientPlayer::instanceArg(L,2);
        if(cls=="PolicyService"){
            if(session(L).classes.at(p)!="Player")engineError(L,"Instance was not a player");
        }else if(p!=session(L).localPlayerId){
            engineError(L,"SocialService:%s Must prompt the LocalPlayer when called from a local script.",string(op).c_str());
        }
        return -1;
    }
    if(op=="IsVoiceEnabledForUserIdAsync" || op=="GetFriendsAsync" ||
       op=="GetCharacterAppearanceInfoAsync" || op=="GetProfileConfigurationFromUserIdAsync"){
        user(L,2);
        if(number(L,2)>0 && op=="GetFriendsAsync"){
            auto name=makeObject(L,{},"friends");
            auto page=object(L,-1);
            instance(L,page,"FriendPages");localInstance(L,page);
            auto& s=session(L);
            s.tree.at(page->id).name="Instance";
            lua_pushliteral(L,"Instance");property(L,page,"Name",-1);lua_pop(L,1);
            lua_pushboolean(L,true);property(L,page,"IsFinished",-1);lua_pop(L,1);
            emit(L,"call","local "+name+" = "+call,-1,
                R"(,"external":true,"operation":"GetFriendsAsync","delivery":"not_sent","modeled":"offline pages","placeholder":true)");
            s.producers[page->id]=s.events;
            return 1;
        }
        if(number(L,2)>0)return -1;
        if(op=="IsVoiceEnabledForUserIdAsync"){lua_pushboolean(L,false);return scene::returned(L,call);}
        if(op=="GetFriendsAsync")engineError(L,"FriendPages: Request Failed because HTTP 400");
        if(op=="GetCharacterAppearanceInfoAsync")
            engineError(L,"Players:GetCharacterAppearanceInfoAsync() must be called with a positive userId");
        engineError(L,"Players:GetProfileConfigurationFromUserIdAsync() got invalid userId");
    }
    if(cls=="HttpService")return http(L,op);
    if(cls=="DataStoreOptions"){
        dict(L,2);
        // There is no live data store. The setting cannot affect requests here.
        return scene::done(L,call);
    }
    if(op=="GetUserFromGlobalUserIdAsync"){
        user(L,2,false);engineError(L,"UserService: GetUserFromGlobalUserIdAsync can only be called from the server");
    }
    if(op=="GetBanHistoryAsync"){
        user(L,2);engineError(L,"GetBanHistoryAsync() can only be called on the server");
    }
    if(op=="GetLogHistoryAsync"){
        user(L,2);engineError(L,"RemoteLogsUnavailable");
    }
    if(op=="GetUserInfosByUserIdsAsync"){
        int n=array(L,2);
        bool knownEmpty=true;
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,2,i);
            if(lua_type(L,-1)!=LUA_TNUMBER && !userData(L,-1))
                engineError(L,"UserService: invalid userId(s) given. Please make sure they are of number type");
            knownEmpty=knownEmpty && number(L,-1)<=0;
            lua_pop(L,1);
        }
        if(n>200)engineError(L,"UserService: Request Failed because HTTP 400 (Bad Request)");
        if(knownEmpty){lua_newtable(L);resultTable(L,id,call,"users");return 1;}
        return -1;
    }
    if(cls=="Players"){
        deviceValues::require(L,2);
        bool byId=op=="GetNameFromUserIdAsync";
        if(byId)user(L,2);
        // User ID 0 is a local placeholder, never a real account identity.
        double uid=byId?number(L,2):0;
        string name=byId?"":instanceStringArg(L,2);
        if(byId?uid<=0:name.empty())engineError(L,"Players:GetUserIdFromNameAsync() failed: Unknown user");
        for(int p:scene::matching(L,id,"Player")){
            int f=worldMethods::fieldTable(L,p);
            lua_getfield(L,f,"UserId");
            double value=lua_tonumber(L,-1);lua_pop(L,2);
            const auto& current=session(L).tree.at(p).name;
            if(value<=0 || (byId?uid!=value:name!=current))continue;
            if(byId)lua_pushlstring(L,current.data(),current.size());else lua_pushnumber(L,value);
            return scene::returned(L,call);
        }
        return -1;
    }
    if(cls=="TextChannel"){
        deviceValues::require(L,2);
        bool adding=op=="AddUserAsync";
        if(adding)user(L,2);
        if(!localSystems::ancestor(session(L),id,"TextChatService"))
            engineError(L,"%s error: TextChannel not a descendant of TextChatService",adding?"AddUserAsync":"SendAsync");
        if(adding){
            lua_pushnil(L);lua_pushboolean(L,false);return scene::returned(L,call,2);
        }
        return localChat::invoke(L,id,cls,call,true);
    }
    if(op=="GetChatGroupsAsync"){
        array(L,2,true);
        engineError(L,"%s:GetChatGroupsAsync is disabled.",cls.c_str());
    }
    if(op=="CanUsersDirectChatAsync"){
        int n=array(L,3);user(L,2);
        if(!n)engineError(L,"At least one user ID must be provided");
        engineError(L,"Requester must be in the server");
    }
    if(op=="CanUsersChatAsync" || op=="CanUserChatAsync"){
        bool both=op=="CanUsersChatAsync";
        if(both)user(L,3,cls!="Chat");
        user(L,2,cls!="Chat");
        engineError(L,both?"Both users must be connected to the current server":"The user must be connected to the current server");
    }
    if(cls=="TextService"){
        bool translate=op=="FilterAndTranslateStringAsync";
        int i=translate?5:4;
        if(!lua_isnoneornil(L,i))deviceValues::item(L,i,"TextFilterContext");
        if(translate)array(L,4);
        user(L,3,false);deviceValues::require(L,2);
        engineError(L,"The sender must be connected to the current server");
    }
    if(op=="FilterStringAsync")player(L,4);
    player(L,3);deviceValues::require(L,2);
    engineError(L,"Chat filtering is unavailable offline");
    return 0;
}
} // namespace offlineCalls
