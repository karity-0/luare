// Argument conversion and local replies in the offline client profile.
// No server messages, teleports, purchases or analytics are sent.
namespace clientServices {
using offlineCalls::user;
using offlineCalls::number;
using deviceValues::require;
// Service identifiers are decimal strings. Unlike Lua numeric coercion,
// exponents, signs and whitespace are not accepted by these endpoints.
bool decimalId(lua_State* L,int i,uint64_t& value){
    if(!lua_isstring(L,i))return false;
    auto text=bytes(L,i);
    if(text.empty())return false;
    studioValues::charge(L,text.size()+8);
    auto result=std::from_chars(text.data(),text.data()+text.size(),value);
    return result.ec==std::errc{} && result.ptr==text.data()+text.size();
}
void eventId(lua_State* L,const char* op){
    require(L,2);
    uint64_t n=0;
    if(!decimalId(L,2,n) || n==0 || n>uint64_t(INT64_MAX))
        engineError(L,"SocialService:%s Received invalid event id.",op);
}
struct AnalyticsMethod {
    const char* name;
    // Reverse conversion order follows Studio. Lower case denotes optional arguments.
    const char* args;
};
constexpr AnalyticsMethod events[]={
    {"LogCustomEvent","OSnd"}, {"LogEconomyEvent","OFSNNSsd"},
    {"LogFunnelStepEvent","OSsisd"}, {"LogJourneyEvent","OSSsd"},
    {"LogOnboardingFunnelStepEvent","OIsd"}, {"LogProgressionEvent","OSTIsd"},
    {"LogProgressionStartEvent","OSIsd"}, {"LogProgressionFailEvent","OSIsd"},
    {"LogProgressionCompleteEvent","OSIsd"}, {"FireCustomEvent","OSv"},
    {"FireEvent","SV"}, {"FireInGameEconomyEvent","OSASISvv"},
    {"FireLogEvent","OLSvv"}, {"FirePlayerProgressionEvent","OSPvvv"}
};
const char* signature(string_view op){
    for(auto& e:events)if(op==e.name)return e.args;
    return nullptr;
}
bool handles(string_view cls,string_view op){
    if(cls=="AnalyticsService")return op=="GetPlayerSegmentsAsync" || signature(op);
    if(cls=="MessagingService")return op=="SubscribeAsync" || op=="PublishAsync";
    if(cls=="MarketplaceService")return op=="BindReceiptHandler" || op=="GetProductInfo" ||
        op=="GetProductInfoAsync" || op=="RankProductsAsync" || op=="RecommendTopProductsAsync" ||
        op=="UserOwnsGamePassAsync";
    if(cls=="ModerationService")return op=="BindViolationProcessor" || op=="MockViolationCallbackAsync" ||
        op=="BindReviewableContentEventProcessor" || op=="CreateReviewableContentAsync" || op=="CreateReviewableContentKey";
    if(cls=="SocialService")return op=="GetExperienceEventAsync" || op=="GetEventRsvpStatusAsync" || op=="GetPartyAsync";
    if(cls=="TeleportService")return op=="ReserveServer" || op=="ReserveServerAsync" || op=="TeleportAsync" ||
        op=="GetPlayerPlaceInstanceAsync" || op=="TeleportPartyAsync" || op=="TeleportToPrivateServer";
    if(cls=="GroupService")return op=="GetRolesInGroupAsync" || op=="GetGroupsAsync" ||
        op=="GetAlliesAsync" || op=="GetEnemiesAsync" || op=="GetGroupInfoAsync";
    if(cls=="PointsService")return op=="AwardPoints" || op=="GetPointBalance" || op=="GetGamePointBalance";
    if(cls=="BadgeService")return op=="AwardBadge" || op=="AwardBadgeAsync";
    return cls=="GamePassService" && op=="PlayerHasPass";
}
void numeric(lua_State* L,int i,const char* type){
    require(L,i);
    if(!lua_isnumber(L,i) && !lua_isboolean(L,i))engineError(L,"Unable to cast %s to %s",localData::castName(L,i),type);
}
void callback(lua_State* L,int i){
    require(L,i);
    if(!lua_isfunction(L,i))engineError(L,"Unable to cast %s to Function",localData::castName(L,i));
}
int analytics(lua_State* L,string_view op,const string& call){
    if(op=="GetPlayerSegmentsAsync"){
        offlineCalls::player(L,2);
        engineError(L,"AnalyticsService:GetPlayerSegmentsAsync can only be called on the server");
    }
    const char* args=signature(op);
    for(int i=int(std::strlen(args))+1;i>=2;--i){
        char kind=args[i-2];
        if((kind>='a' && lua_isnoneornil(L,i)) || (kind=='O' && lua_isnil(L,i)))continue;
        require(L,i);
        switch(kind){
        case 'O':clientPlayer::instanceArg(L,i);break;
        case 'd':offlineCalls::dict(L,i);break;
        case 'I':case 'i':numeric(L,i,"int");break;
        case 'N':numeric(L,i,"float");break;
        case 'n':numeric(L,i,"double");break;
        case 'T':avatarEditor::choice(L,i,"AnalyticsProgressionType");break;
        case 'A':avatarEditor::choice(L,i,"AnalyticsEconomyAction");break;
        case 'L':avatarEditor::choice(L,i,"AnalyticsLogLevel");break;
        case 'P':avatarEditor::choice(L,i,"AnalyticsProgressionStatus");break;
        case 'F':avatarEditor::choice(L,i,"AnalyticsEconomyFlowType");break;
        }
    }
    emit(L,"call",call,-1,R"(,"delivery":"not_sent")");
    return 0;
}
int marketplace(lua_State* L,string_view op,const string& call){
    if(op=="BindReceiptHandler"){
        if(!lua_isnoneornil(L,4))offlineCalls::array(L,4);
        callback(L,3);avatarEditor::choice(L,2,"ReceiptType");
        engineError(L,"BindReceiptHandler can only be called from the server");
    }
    if(op=="GetProductInfo" || op=="GetProductInfoAsync"){
        if(!lua_isnoneornil(L,3))avatarEditor::choice(L,3,"InfoType");
        user(L,2,false);
        auto id=std::round(lua_isboolean(L,2)?double(lua_toboolean(L,2)):lua_tonumber(L,2));
        if(!(id>0 && id<0x1p63)){
            string text=std::to_string(id>=-0x1p63 && id<0x1p63?int64_t(id):INT64_MIN);
            engineError(L,"MarketplaceService:GetProductInfo() %s is not a valid assetId",text.c_str());
        }
        return -1;
    }
    if(op=="UserOwnsGamePassAsync"){
        user(L,3,false);user(L,2);
        if(number(L,2)!=accountCalls::localId(L))engineError(L,"MarketPlace:UserOwnsGamePassAsync() can only query local player");
        if(number(L,3)>0)return -1;
        lua_pushboolean(L,false);return scene::returned(L,call);
    }
    int n=offlineCalls::array(L,2);
    bool rank=op=="RankProductsAsync";
    if(rank && !n)engineError(L,"MarketplaceService:RankProductsAsync() must have at least one ProductIdentifier.");
    if(rank && n>50)engineError(L,"MarketplaceService:RankProductsAsync() must have fewer than 50 ProductIdentifiers in the input.");
    if(!n)engineError(L,"MarketplaceService:RecommendTopProductsAsync() must specify at least InfoType");
    std::set<std::pair<int64_t,int>> unique;
    bool pass=false,product=false;
    for(int i=1;i<=n;i++){
        lua_rawgeti(L,2,i);
        if(rank){
            int slot=lua_gettop(L);
            if(!lua_istable(L,slot) || !offlineAssets::dictionary(L,slot))
                engineError(L,"MarketplaceService:RankProductsAsync(): Invalid ProductIdentifier at index %d",i);
            lua_pushliteral(L,"Id");lua_rawget(L,slot);
            if(lua_isnil(L,-1))engineError(L,"MarketplaceService:RankProductsAsync(): ProductIdentifier at index %d does not contain 'Id'",i);
            lua_pushliteral(L,"InfoType");lua_rawget(L,slot);
            if(lua_isnil(L,-1))engineError(L,"MarketplaceService:RankProductsAsync(): ProductIdentifier at index %d does not contain 'InfoType'",i);
            if(lua_type(L,-2)!=LUA_TNUMBER && !lua_isboolean(L,-2))
                engineError(L,"MarketplaceService:RankProductsAsync(): ProductIdentifier at index %d does not contain valid Id",i);
            auto e=enumHandle(L,-1);
            if(!e || e->group!=descriptorGroup("InfoType") || e->item<0)
                engineError(L,"MarketplaceService:RankProductsAsync(): ProductIdentifier at index %d does not contain valid InfoType",i);
            auto type=itemsDB[e->item].name;
            if(type!="Product" && type!="GamePass")
                engineError(L,"MarketplaceService:RankProductsAsync(): Found Unsupported InfoType at index %d. Only GamePass and Product are currently supported.",i);
            auto value=std::round(lua_isboolean(L,-2)?double(lua_toboolean(L,-2)):lua_tonumber(L,-2));
            if(!(value>0 && value<0x1p63))
                engineError(L,"MarketplaceService:RankProductsAsync() Unable to parse at ProductIdentifdier %d",i-1);
            int64_t key=int64_t(value);
            if(!unique.emplace(key,e->item).second)
                engineError(L,"Duplicate [Id: %s, InfoType: %s] found at index: %d",std::to_string(key).c_str(),string(type).c_str(),i);
            lua_pop(L,2);
        }else{
            auto e=enumHandle(L,-1);
            if(!e || e->group!=descriptorGroup("InfoType") || e->item<0)
                engineError(L,"MarketplaceService:RecommendTopProductsAsync(): Invalid InfoType at index %d",i-1);
            auto kind=itemsDB[e->item].name;
            if(kind!="GamePass" && kind!="Product")
                engineError(L,"MarketplaceService:RecommendTopProductsAsync(): Found Unsupported InfoType at index %d. Only GamePass and Product are currently supported.",i-1);
            bool& seen=kind=="GamePass"?pass:product;
            if(seen)engineError(L,"MarketplaceService:RecommendTopProductsAsync(): InfoType at index %d is a duplicate. Specify the required infoTypes only once.",i-1);
            seen=true;
        }
        lua_pop(L,1);
    }
    return -1;
}
int teleport(lua_State* L,string_view op){
    if(op=="GetPlayerPlaceInstanceAsync"){
        user(L,2);
        engineError(L,"TeleportService::GetPlayerPlaceInstanceAsync can only be called from the server.");
    }
    if(op=="ReserveServer" || op=="ReserveServerAsync"){
        user(L,2,false);
        engineError(L,"TeleportService:ReserveServer can only be called by the server.");
    }
    bool priv=op=="TeleportToPrivateServer";
    int option=priv?7:op=="TeleportPartyAsync"?5:4;
    if(!lua_isnoneornil(L,option))clientPlayer::instanceArg(L,option);
    if(priv){
        if(lua_isnone(L,4))require(L,4);
        if(!lua_istable(L,4))engineError(L,"Expected table argument, got %s",luaL_typename(L,4));
        int n=lua_objlen(L,4);
        if(n>65536)stop(session(L),"service argument budget",L);
        studioValues::charge(L,size_t(n)*16);
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,4,i);clientPlayer::instanceArg(L,-1);lua_pop(L,1);
        }
        require(L,3);
    }else offlineCalls::array(L,3,true);
    user(L,2,false);
    if(priv)engineError(L,"TeleportToPrivateServer can only be called from the server");
    if(op=="TeleportPartyAsync")engineError(L,"TeleportPartyAsync must be called from a Server");
    engineError(L,"TeleportUnknown must be called from a Server");
}
int moderation(lua_State* L,string_view op){
    if(op=="CreateReviewableContentKey"){
        require(L,2);
        if(!contentValue(L,2) && !lua_isstring(L,2))
            engineError(L,"Unable to cast %s to Content",localData::castName(L,2));
        if(auto v=contentValue(L,2);v && v->resource)return -1;
        engineError(L,"Unsupported content format");
    }
    if(op=="BindViolationProcessor" || op=="BindReviewableContentEventProcessor"){
        callback(L,3);numeric(L,2,"int");
        if(op=="BindReviewableContentEventProcessor")engineError(L,"BindReviewableContentEventProcessor() may only be called on the server");
    }else{
        offlineCalls::dict(L,2);
        if(op=="CreateReviewableContentAsync")engineError(L,"CreateReviewableContentAsync() can only be called on the server");
    }
    engineError(L,"Safety callback API is not enabled");
}
int groups(lua_State* L,int id,string_view op,const string& call){
    if(op=="GetRolesInGroupAsync")user(L,3,false);
    user(L,2,op=="GetGroupsAsync" || op=="GetRolesInGroupAsync");
    if(number(L,2)>0 && (op!="GetRolesInGroupAsync" || number(L,3)>0))return -1;
    if(op=="GetGroupsAsync")return accountCalls::empty(L,id,call,"groups");
    if(op=="GetRolesInGroupAsync")engineError(L,"GroupService:GetRolesInGroupAsync() requires positive userId and groupId");
    if(op=="GetGroupInfoAsync")engineError(L,"GroupService:GetGroupInfoAsync() argument is not a valid groupId");
    engineError(L,"StandardPages: Request Failed because HTTP 404");
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(cls=="AnalyticsService")return analytics(L,op,call);
    if(cls=="MarketplaceService")return marketplace(L,op,call);
    if(cls=="TeleportService")return teleport(L,op);
    if(cls=="ModerationService")return moderation(L,op);
    if(cls=="GroupService")return groups(L,id,op,call);
    if(cls=="MessagingService"){
        if(op=="SubscribeAsync")callback(L,3);
        else if(lua_istable(L,3)){lua_settop(L,3);checkEventArguments(L,3);}
        require(L,2);
        engineError(L,"MessagingService can only be executed by game server");
    }
    if(cls=="SocialService"){
        require(L,2);
        if(op=="GetPartyAsync")engineError(L,"SocialService:GetPartyAsync Must be called from a server script.");
        eventId(L,op.data());
        // This unpublished place has no event records.
        if(op=="GetExperienceEventAsync"){lua_pushnil(L);return scene::returned(L,call);}
        engineError(L,"Error getting event details: HTTP 404 (Not Found)");
    }
    if(cls=="PointsService"){
        // The deprecated points service echoes the request with no persistent balance.
        if(op=="AwardPoints"){
            numeric(L,3,"int");user(L,2,false);
            auto rounded=[&](int i,double bound){
                double x=std::round(lua_isboolean(L,i)?double(lua_toboolean(L,i)):lua_tonumber(L,i));
                return x>=-bound && x<bound?x:-bound;
            };
            lua_pushnumber(L,rounded(2,0x1p63));lua_pushnumber(L,0);lua_pushnumber(L,rounded(3,0x1p31));
            return scene::returned(L,call,3);
        }
        user(L,2,false);lua_pushnumber(L,0);return scene::returned(L,call);
    }
    user(L,3,false);
    if(cls=="BadgeService")user(L,2);
    else {
        offlineCalls::player(L,2);
        if(number(L,3)>0)return -1;
    }
    lua_pushboolean(L,false);return scene::returned(L,call);
}
} // namespace clientServices
