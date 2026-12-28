// Local client profile. Unknown account and group records remain external.
namespace accountCalls {
using offlineCalls::number;
using offlineCalls::user;
bool handles(string_view cls,string_view op){
    auto k=avatarEditor::base(op);
    if(cls=="Player"){
        for(auto n:{"LoadCharacter","LoadCharacterWithHumanoidDescription","LoadCharacterWithAvatarRules",
            "RequestStreamAround","GetFriendsOnline","GetFriendsInServer","GetFriendsInUniverse",
            "GetFriendsWhoPlayed","IsFriendsWith","isFriendsWith","IsBestFriendsWith","GetRankInGroup",
            "GetRoleInGroup","IsInGroup"})if(k==n)return declaresMember(cls,op);
    }
    if(cls=="Players"){
        for(auto n:{"CreateHumanoidModelFromUserId","GetHumanoidDescriptionFromUserId",
            "GetHumanoidDescriptionFromOutfitId","GetUserThumbnail","GetCharacterAppearance"})
            if(k==n)return declaresMember(cls,op);
    }
    if(cls=="BadgeService"){
        for(auto n:{"CheckUserBadges","GetUserBadges","UserHasBadge","GetBadgeInfo","IsDisabled","IsLegal"})
            if(k==n)return declaresMember(cls,op);
    }
    return false;
}
double localId(lua_State* L){
    auto& s=session(L);
    if(!s.localPlayerId)return 0;
    int f=worldMethods::fieldTable(L,s.localPlayerId);
    lua_getfield(L,f,"UserId");double result=lua_tonumber(L,-1);lua_pop(L,2);
    return result;
}
int empty(lua_State* L,int id,const string& call,const char* hint){
    lua_newtable(L);resultTable(L,id,call,hint);return 1;
}
int player(lua_State* L,int id,string_view op,const string& call){
    auto k=avatarEditor::base(op);
    if(k=="RequestStreamAround"){
        if(!lua_isnoneornil(L,3) && !lua_isboolean(L,3) && !lua_isnumber(L,3)){
            auto type=userData(L,3)?"User":localData::castName(L,3);
            engineError(L,"Unable to cast %s to double",type);
        }
        deviceValues::require(L,2);
        if(!vec(L,2) || vec(L,2)->dims!=3)engineError(L,"Unable to cast %s to Vector3",localData::castName(L,2));
        auto& s=session(L);
        bool enabled=false;
        if(s.services.count("Workspace")){
            lua_getref(L,s.services.at("Workspace"));
            lua_getref(L,object(L,-1)->fields);
            lua_getfield(L,-1,"StreamingEnabled");
            enabled=lua_isboolean(L,-1) && lua_toboolean(L,-1);
            lua_pop(L,3);
        }
        if(!enabled)engineError(L,"Workspace.StreamingEnabled is false, cannot RequestStreamAroundAsync");
        return -1;
    }
    if(k=="LoadCharacter" || k=="LoadCharacterWithHumanoidDescription" || k=="LoadCharacterWithAvatarRules"){
        if(k=="LoadCharacterWithHumanoidDescription"){
            if(!lua_isnoneornil(L,3))avatarEditor::choice(L,3,"AssetTypeVerification");
            deviceValues::require(L,2);
            int input=clientPlayer::instanceArg(L,2);
            if(session(L).classes.at(input)!="HumanoidDescription")
                engineError(L,"Argument 1 is invalid: expected 'HumanoidDescription' instance type");
        }else if(k=="LoadCharacterWithAvatarRules"){
            deviceValues::require(L,2);
            localCatalog::validateRules(L,true,true);
        }
        engineError(L,"LoadCharacter can only be called by the backend server");
    }
    if(k=="GetFriendsOnline" || k=="GetFriendsInUniverse" || k=="GetFriendsInServer"){
        if(k=="GetFriendsOnline" && !lua_isnoneornil(L,2) && !lua_isnumber(L,2) && !lua_isboolean(L,2))
            engineError(L,"Unable to cast %s to int",localData::castName(L,2));
        // A single offline user has no connected friends.
        return empty(L,id,call,"friends");
    }
    if(k=="GetFriendsWhoPlayed")engineError(L,"GetFriendsWhoPlayedAsync request failed");
    bool group=k=="GetRoleInGroup" || k=="GetRankInGroup" || k=="IsInGroup";
    user(L,2,!group);
    if(number(L,2)>0 && (group || number(L,2)!=localId(L)))return -1;
    if(k=="GetRoleInGroup")lua_pushliteral(L,"Guest");
    else if(k=="GetRankInGroup")lua_pushinteger(L,0);
    else lua_pushboolean(L,false);
    return scene::returned(L,call);
}
int thumbnail(lua_State* L,const string& call){
    auto size=itemsDB[avatarEditor::choice(L,4,"ThumbnailSize")].name;
    auto kind=itemsDB[avatarEditor::choice(L,3,"ThumbnailType")].name;
    user(L,2);
    auto u=userData(L,2);
    double x=number(L,2);
    int64_t uid=u?u->id:x>=-0x1p63 && x<0x1p63?int64_t(x):INT64_MIN;
    string type=kind=="AvatarThumbnail"?"Avatar":kind=="HeadShot"?"AvatarHeadShot":"AvatarBust";
    size_t sep=size.find('x');
    if(sep==string_view::npos || sep<=4)engineError(L,"Invalid thumbnail size");
    string uri="rbxthumb://type="+type+"&id="+std::to_string(uid)+"&w="+
        string(size.substr(4,sep-4))+"&h="+string(size.substr(sep+1));
    lua_pushlstring(L,uri.data(),uri.size());
    // The URI can be constructed offline. No image was fetched or resolved.
    lua_pushboolean(L,false);lua_pushboolean(L,false);
    return scene::returned(L,call,3);
}
int badge(lua_State* L,int id,string_view op,const string& call){
    auto k=avatarEditor::base(op);
    if(k=="CheckUserBadges" || k=="GetUserBadges"){
        int n=offlineCalls::array(L,3);
        user(L,2);
        if(number(L,2)!=localId(L))engineError(L,"%s: Can only query local player from client.",string(op).c_str());
        int maximum=k=="CheckUserBadges"?10:100;
        if(n>maximum)engineError(L,"%s: Cannot query more than %d badges.",string(op).c_str(),maximum);
        bool remote=false;
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,3,i);
            if(lua_type(L,-1)!=LUA_TNUMBER && !lua_isboolean(L,-1))
                engineError(L,"%s: badgeIds must be numeric.",string(op).c_str());
            remote|=number(L,-1)>0;
            lua_pop(L,1);
        }
        if(remote)return -1;
        return empty(L,id,call,"badges");
    }
    if(k=="UserHasBadge"){
        user(L,3,false);user(L,2);
        if(number(L,2)!=localId(L))engineError(L,"UserHasBadgeAsync: can only query local player");
        if(number(L,3)>0)return -1;
        lua_pushboolean(L,false);
    }else{
        user(L,2,false);
        if(k=="GetBadgeInfo"){
            if(number(L,2)<=0)engineError(L,"Invalid badgeId");
            return -1;
        }
        // Both deprecated queries return true in the tested Studio client.
        lua_pushboolean(L,true);
    }
    return scene::returned(L,call);
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(cls=="Player")return player(L,id,op,call);
    if(cls=="BadgeService")return badge(L,id,op,call);
    auto k=avatarEditor::base(op);
    if(k=="GetUserThumbnail")return thumbnail(L,call);
    user(L,2,k!="GetHumanoidDescriptionFromOutfitId");
    if(number(L,2)>0)return -1;
    if(k=="GetHumanoidDescriptionFromOutfitId")
        engineError(L,"Players:GetHumanoidDescriptionFromOutfitId() got negative outfitId");
    if(k=="GetCharacterAppearance")engineError(L,"Players:GetCharacterAppearanceAsync() got negative userId");
    if(k=="GetHumanoidDescriptionFromUserId")engineError(L,"Players:GetHumanoidDescriptionFromUserId() got invalid userId");
    engineError(L,"Players:CreateHumanoidFromUserId() got invalid userId");
    return 0;
}
} // namespace accountCalls
