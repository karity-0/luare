// Public, offline metadata. Each invocation creates new Luau tables.
namespace localCatalog {
enum class RuleType { Table,Boolean,Number,Text,Point,Vector,Color };
struct RuleEntry {
    int depth;const char* key;RuleType type;
    const char* text=nullptr;V3 v{};
};
struct FaceEntry {const char *name,*weight,*style;};
struct FamilyEntry {const char *uri,*name;int first,count;};
#include "studio_catalog.inc"

// Apply a detached copy of a description to a local humanoid. Appearance
// assets are never fetched. The copied descriptor owns its accessories.
bool appearanceMethod(string_view op){
    return op=="ApplyDescription" || op=="ApplyDescriptionAsync" ||
        op=="ApplyDescriptionReset" || op=="ApplyDescriptionResetAsync";
}
void setName(lua_State* L,int id,const char* name){
    auto& s=session(L);
    s.tree.at(id).name=name;
    lua_getref(L,s.tree.at(id).ref);
    lua_pushstring(L,name);property(L,object(L,-2),"Name",-1);
    lua_pop(L,2);
}
int apply(lua_State* L,int id,const string& call){
    auto& s=session(L);
    if(!lua_isnoneornil(L,3))deviceValues::item(L,3,"AssetTypeVerification");
    deviceValues::require(L,2);
    int input=clientPlayer::instanceArg(L,2);
    if(s.classes.at(input)!="HumanoidDescription")
        engineError(L,"Argument 1 is invalid: expected 'HumanoidDescription' instance type");
    if(!localSystems::ancestor(s,id,"DataModel"))engineError(L,"Humanoid::ApplyDescription() DataModel was not available");
    int model=s.tree.at(id).parent;
    auto old=scene::matching(L,id,"HumanoidDescription");
    cloneInstance(L,input,"",!s.tree.at(input).archivable,true);
    int next=object(L,-1)->id;
    lua_pop(L,1);
    setName(L,next,"HumanoidDescription");
    if(s.classes.at(model)=="Model"){
        bool create=scene::matching(L,model,"BodyColors").empty();
        int colors=animation::ensureChild(L,model,"BodyColors");
        if(create)setName(L,colors,"Body Colors");
        int src=worldMethods::fieldTable(L,next);
        int dst=worldMethods::fieldTable(L,colors);
        for(auto key:{"HeadColor","LeftArmColor","LeftLegColor","RightArmColor","RightLegColor","TorsoColor"}){
            lua_getfield(L,src,key);
            lua_setfield(L,dst,(string(key)+"3").c_str());
        }
        lua_pop(L,2);
    }
    if(!old.empty())solid::parent(L,old.front(),0);
    solid::parent(L,next,id);
    return scene::done(L,call);
}
int substitute(lua_State* L,int id,const string& call){
    auto& s=session(L);
    int source=clientPlayer::instanceArg(L,2);
    if(!source || id==source || !isClass(s.classes.at(source),"PartOperation"))return scene::done(L,call);
    // Geometry carries its own unscaled dimensions and operand history.
    // The destination keeps its transform and material properties.
    auto it=s.solids.find(source);
    V3 size{1,1,1};
    if(it!=s.solids.end()){
        auto shared=it->second;
        size=shared->size;
        s.solids[id]=std::move(shared);
    }else s.solids.erase(id);
    int f=worldMethods::fieldTable(L,id);
    pushVec(L,asVec(size));lua_setfield(L,f,"Size");
    int sourceFields=worldMethods::fieldTable(L,source);
    for(auto key:{"CollisionFidelity","RenderFidelity","FluidFidelity"}){
        lua_getfield(L,sourceFields,key);
        if(lua_isnil(L,-1)){
            lua_pop(L,1);
            pushDefaultEnum(L,key,key[0]=='C'?"Box":"Automatic");
        }
        lua_setfield(L,f,key);
    }
    lua_pop(L,2);
    return scene::done(L,call);
}
bool category(string_view key){
    return key=="AvatarAbilityRules" || key=="AvatarAccessoryRules" || key=="AvatarAnimationRules" ||
        key=="AvatarBodyRules" || key=="AvatarClothingRules" || key=="AvatarCollisionRules";
}
// Validate the local, runtime-editable subset. Asset-backed appearance
// effects and full avatar generation are unavailable in this client.
void validateRules(lua_State* L,bool live,bool player){
    auto& s=session(L);
    const char* prefix=player?"Player::LoadCharacterWithAvatarRulesAsync(): avatarRules table":
        "Humanoid::ApplyAvatarRulesAsync(): avatarRules table";
    if(lua_istable(L,2)){
        lua_pushliteral(L,"AvatarRules");lua_rawget(L,2);
        if(lua_isnil(L,-1))engineError(L,"%s expected a table with an 'AvatarRules' key naming at least one rules category",prefix);
        int categories=lua_gettop(L);
        if(!lua_istable(L,categories) || lua_rawiter(L,categories,0)<0)
            engineError(L,"%s 'AvatarRules' must be a table naming at least one rules category",prefix);
        lua_settop(L,categories);
        for(int index=0;(index=lua_rawiter(L,categories,index))>=0;lua_pop(L,2)){
            auto key=localText::input(L,-2);
            if(!category(key))engineError(L,"%s '%s' is not a rules category; AvatarRules accepts only AvatarAbilityRules, AvatarAccessoryRules, AvatarAnimationRules, AvatarBodyRules, AvatarClothingRules, AvatarCollisionRules",prefix,key.c_str());
            if(key=="AvatarAbilityRules")engineError(L,"%s AvatarAbilityRules cannot be used from this script context",prefix);
            int fields=lua_gettop(L);
            if(!lua_istable(L,fields))engineError(L,"%s %s must be a table of properties",prefix,key.c_str());
            for(int it=0;(it=lua_rawiter(L,fields,it))>=0;lua_pop(L,2)){
                auto field=localText::input(L,-2);
                if(!declaresMember(key,field))engineError(L,"%s %s.%s is not a property of %s",prefix,key.c_str(),field.c_str(),key.c_str());
                if(key=="AvatarCollisionRules" && field=="BodyPartsCollidableOnDeath" && !lua_isboolean(L,-1))
                    engineError(L,"%s %s.%s expects a boolean, got a %s",prefix,key.c_str(),field.c_str(),luaL_typename(L,-1));
            }
        }
    }else if(!lua_isnoneornil(L,2)){
        auto obj=object(L,2);
        if(!obj || !s.tree.count(obj->id) || s.classes.at(obj->id)!="AvatarRules")
            engineError(L,"Argument 1 is invalid: expected an 'AvatarRules' instance or a table describing one");
        bool any=false;
        auto& children=s.children[obj->id];
        if((s.boundsWork+=children.size()+1)>1000000)stop(s,"avatar rule budget",L);
        for(int child:children)any|=category(s.classes.at(child));
        if(live && !any)engineError(L,"%s got invalid avatarRules: AvatarRules carries no sub-rules children, so it would apply nothing",
            player?"Player::LoadCharacterWithAvatarRulesAsync()":"Humanoid::ApplyAvatarRulesAsync()");
    }
}
int rules(lua_State* L,int id,const string& call){
    bool live=localSystems::ancestor(session(L),id,"DataModel")!=0;
    validateRules(L,live,false);
    if(!live)engineError(L,"AvatarSettings service not found");
    emit(L,"call",call+" -- validation only");
    return 0;
}
bool handles(string_view cls,string_view op){
    if(cls=="Humanoid")return appearanceMethod(op) || op=="ApplyAvatarRulesAsync";
    if(cls=="Model")return op=="SetIdentityOrientation" || op=="ResetOrientationToIdentity";
    if(op=="SubstituteGeometry")return isClass(string(cls),"PartOperation");
    if(cls=="AvatarCreationService")return op=="GetValidationRules";
    if(cls=="TextService")return op=="GetFamilyInfoAsync" || op=="GetTextSizeOffsetAsync";
    if(cls=="ConfigService")return op=="SetTestingValue" || op=="ClearTestingValue" ||
        op=="GetConfigAsync" || op=="GetConfigForPlayerAsync";
    return false;
}
template<size_t N>
int metadata(lua_State* L,int id,const string& call,const RuleEntry (&rows)[N],const char* label){
    localText::charge(L,sizeof(rows)*2);
    luaL_checkstack(L,24,"avatar rules");
    lua_newtable(L);
    int root=lua_gettop(L);
    for(auto& row:rows){
        int parent=root+row.depth;
        lua_settop(L,parent);
        string_view key=row.key;
        if(key.substr(0,15)=="Enum.AssetType.")pushDefaultEnum(L,"AssetType",key.substr(15));
        else if(key.substr(0,4)=="num:"){
            int value=0;
            std::from_chars(key.data()+4,key.data()+key.size(),value);
            lua_pushinteger(L,value);
        }else lua_pushstring(L,row.key);
        auto v=row.v;
        switch(row.type){
        case RuleType::Table:lua_newtable(L);break;
        case RuleType::Boolean:lua_pushboolean(L,v[0]!=0);break;
        case RuleType::Number:lua_pushnumber(L,v[0]);break;
        case RuleType::Text:lua_pushstring(L,row.text);break;
        case RuleType::Point:pushVec(L,{2,{float(v[0]),float(v[1]),0}});break;
        case RuleType::Vector:pushVec(L,asVec(v));break;
        case RuleType::Color:pushUI(L,{UiKind::Color,{v[0],v[1],v[2]}});break;
        }
        if(row.type==RuleType::Table){
            lua_pushvalue(L,-2);lua_pushvalue(L,-2);
            lua_rawset(L,parent);lua_remove(L,-2);
        }else lua_rawset(L,parent);
    }
    lua_settop(L,root);
    resultTable(L,id,call,label);
    return 1;
}
int fontInfo(lua_State* L,int id,const string& call){
    auto uri=instanceStringArg(L,2);
    localText::charge(L,uri.size()+64);
    for(auto& family:fontFamilies)if(uri==family.uri){
        localText::charge(L,512+256*family.count);
        lua_createtable(L,0,2);
        lua_pushstring(L,family.name);lua_setfield(L,-2,"Name");
        lua_createtable(L,family.count,0);
        for(int i=0;i<family.count;i++){
            auto& face=fontFaces[family.first+i];
            lua_createtable(L,0,3);
            lua_pushstring(L,face.name);lua_setfield(L,-2,"Name");
            pushDefaultEnum(L,"FontWeight",face.weight);lua_setfield(L,-2,"Weight");
            pushDefaultEnum(L,"FontStyle",face.style);lua_setfield(L,-2,"Style");
            lua_rawseti(L,-2,i+1);
        }
        lua_setfield(L,-2,"Faces");
        resultTable(L,id,call,"family");
        return 1;
    }
    engineError(L,"Font family is unavailable offline");
    return 0;
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    if(op=="ApplyAvatarRulesAsync")return rules(L,id,call);
    if(appearanceMethod(op))return apply(L,id,call);
    if(op=="SubstituteGeometry")return substitute(L,id,call);
    // Legacy model orientation methods leave the current part frames unchanged.
    if(op=="SetIdentityOrientation" || op=="ResetOrientationToIdentity")return scene::done(L,call);
    if(op=="GetValidationRules")return metadata(L,id,call,avatarRules,"rules");
    if(op=="GetFamilyInfoAsync")return fontInfo(L,id,call);
    if(op=="GetTextSizeOffsetAsync"){
        deviceValues::require(L,3);
        auto font=descriptor(L,3);
        if(!font || font->tween)engineError(L,"Unable to cast %s to Font",localData::castName(L,3));
        deviceValues::require(L,2);
        if(!lua_isnumber(L,2) && !lua_isboolean(L,2))engineError(L,"Unable to cast %s to int",localData::castName(L,2));
        // Default text preference has no additional offset.
        lua_pushnumber(L,0);
        return scene::returned(L,call);
    }
    if(op=="GetConfigForPlayerAsync"){
        deviceValues::require(L,2);
        int player=clientPlayer::instanceArg(L,2);
        if(session(L).classes.at(player)!="Player")
            engineError(L,"Argument 1 is invalid: expected 'Player' instance type");
    }
    if(op=="GetConfigAsync" || op=="GetConfigForPlayerAsync")
        engineError(L,"ConfigService is only available in the game server.");
    bool setting=op=="SetTestingValue";
    if(setting)deviceValues::require(L,3);
    deviceValues::require(L,2);
    emit(L,"call",call);
    emit(L,"warning",setting?"-- ConfigService: Set testing value can only be called from the server.":
                             "-- ConfigService: Clear testing value can only be called from the server.");
    return 0;
}
} // namespace localCatalog
