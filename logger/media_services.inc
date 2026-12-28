// Asset and media queries in an offline client. No microphone, media
// decoder, catalog download, asset upload or real account prompt.
namespace mediaServices {
using deviceValues::require;
using clientServices::numeric;
using offlineCalls::array;
using offlineCalls::dict;
using offlineCalls::user;
bool handles(string_view cls,string_view op){
    auto has=[&](std::initializer_list<string_view> names){
        return std::find(names.begin(),names.end(),op)!=names.end();
    };
    if(cls=="SceneAnalysisService")return sceneAnalysis::handles(op);
    if(cls=="AnimationClipProvider")return has({"GetAnimatedImageClipsAsync","GetAnimatedImageClipFramesAsync",
        "GetAnimatedImageFrameIndexAtTimeAsync","AddAnimatedImageClipAsync","GetAnimations","GetAnimationsAsync","GetClipEvaluatorAsync"});
    if(cls=="KeyframeSequenceProvider")return has({"GetAnimations","GetAnimationsAsync"});
    if(cls=="AudioRecorder")return has({"CanRecordAsync","GetUnrecordableInstancesAsync","RecordAsync"});
    if(cls=="AudioPlayer")return op=="GetWaveformAsync";
    if(cls=="AudioTextToSpeech")return op=="GetWaveformAsync" || op=="LoadAsync";
    if(cls=="VideoPlayer")return op=="LoadAsync";
    if(cls=="VideoService")return op=="CreateVideoSamplerAsync";
    if(cls=="InsertService")return has({"Insert","LoadAsset","loadAsset","LoadAssetVersion","GetBaseCategories",
        "GetBaseSets","GetUserSets","GetUserCategories","GetCollection","GetLatestAssetVersionAsync","CreateMeshPartAsync",
        "GetFreeModels","GetFreeModelsAsync","GetFreeDecals","GetFreeDecalsAsync"});
    if(cls=="AssetService")return has({"GetAudioMetadataAsync","GetLatestVersionUriAsync","GetGamePlacesAsync","SearchAudio",
        "SearchAudioAsync","LoadAssetAsync","GetAssetIdsForPackage","GetAssetIdsForPackageAsync","GetBundleDetailsAsync",
        "GetCreatorAssetID","ComposeDecalAsync","CreateAssetAsync","CreateAssetVersionAsync","CreatePlaceAsync",
        "CreatePlaceInPlayerInventoryAsync","CreatePlatformContentAsync","PromptCreatePlatformContentAsync",
        "PromptImportAnimationClipFromVideoAsync"});
    if(cls=="StandardPages" || cls=="FriendPages")return has({"GetCurrentPage","AdvanceToNextPageAsync"});
    if(cls=="WrapDeformer")return has({"GetDeformedCFrameAsync","CreateEditableMeshAsync","SetCageMeshContent"});
    if(cls=="WrapTarget")return has({"CreateTextureInCageSpaceAsync","CreateTextureInTargetSpaceAsync"});
    if(cls=="WrapTextureTransfer")return op=="PrepareProjectionMeshDataAsync";
    if(cls=="AvatarCreationService")return has({"GetBatchTokenDetailsAsync","LoadAvatar2DPreviewAsync","LoadGeneratedAvatarAsync",
        "PrepareAvatarForPreviewAsync","AutoSetupAvatarAsync","GenerateAvatar2DPreviewAsync","GenerateAvatarAsync",
        "PromptCreateAvatarAssetAsync","PromptCreateAvatarAsync","PromptCreateMakeupAsync","PromptSelectAvatarGenerationImageAsync",
        "RequestAvatarGenerationSessionAsync","ValidateUGCAccessoryAsync","ValidateUGCBodyPartAsync","ValidateUGCFullBodyAsync"});
    return false;
}
void init(lua_State* L,Object* o,const string& cls){
    auto put=[&](const char* k){property(L,o,k,-1);lua_pop(L,1);};
    if(cls=="Model"){
        lua_pushlightuserdata(L,&nilMarker);put("PrimaryPart");
    }else if(cls=="Humanoid"){
        pushDefaultEnum(L,"HumanoidDisplayDistanceType","Viewer");put("DisplayDistanceType");
    }else if(cls=="AudioSearchParams"){
        session(L).tree.at(o->id).name="Instance";
        lua_pushliteral(L,"Instance");put("Name");
        for(auto key:{"Album","Artist","SearchKeyword","Tag","Title"}){lua_pushliteral(L,"");put(key);}
        for(auto key:{"MaxPageSize","MinDuration"}){lua_pushinteger(L,0);put(key);}
        lua_pushinteger(L,2147483647);put("MaxDuration");
        pushDefaultEnum(L,"AudioSubType","Music");put("AudioSubType");
        pushDefaultEnum(L,"AudioSubType","Music");put("AudioSubtype");
        pushDefaultEnum(L,"AudioSortType","Relevance");put("SortType");
    }else if(cls=="WrapTextureTransfer"){
        float inf=std::numeric_limits<float>::infinity();
        pushVec(L,{2,{inf,inf,0}});put("UVMinBound");
        pushVec(L,{2,{-inf,-inf,0}});put("UVMaxBound");
        pushContent(L,{},0);put("ReferenceCageMeshContent");
    }
}
int asInstance(lua_State* L,int slot,const char* type){
    require(L,slot);
    int id=clientPlayer::instanceArg(L,slot);
    if(!id || !isClass(session(L).classes.at(id),type))
        engineError(L,"Argument %d is invalid: expected '%s' instance type",slot-1,type);
    return id;
}
string_view uri(lua_State* L,int i,bool id=false){
    require(L,i);
    if(lua_type(L,i)==LUA_TSTRING)return bytes(L,i);
    if(!id)if(auto v=contentValue(L,i))return v->uri();
    engineError(L,"Unable to cast %s to %s",editable::variantName(L,i),id?"ContentId":"Content");
}
int animations(lua_State* L,const string& cls,string_view op){
    if(op=="GetAnimationsAsync" || op=="GetAnimations"){
        user(L,2);
        if(offlineCalls::number(L,2)<=0)engineError(L,"%s:GetAnimations userId is not a positive number!",cls.c_str());
        return -1;
    }
    if(op=="GetClipEvaluatorAsync"){
        uri(L,2,true);
        engineError(L,"AnimationClipProvider:GetClipEvaluatorAsync is not currently enabled");
    }
    if(op=="AddAnimatedImageClipAsync")array(L,4);
    if(op=="GetAnimatedImageFrameIndexAtTimeAsync")numeric(L,4,"double");
    if(op!="GetAnimatedImageClipsAsync")require(L,3);
    uri(L,2);
    engineError(L,"AnimatedImage is not enabled");
}
int media(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(cls=="VideoPlayer")engineError(L,"VideoPlayer:loadAsync is not enabled");
    if(cls=="VideoService"){
        if(!lua_isnoneornil(L,3))dict(L,3);
        auto url=uri(L,2);
        if(url.empty() && (!contentValue(L,2) || !contentValue(L,2)->resource))
            engineError(L,"Unable to create VideoSampler: Failed to construct AssetDelivery v3 batch request entry");
        return -1;
    }
    if(cls=="AudioRecorder")engineError(L,"AudioRecorder is not enabled yet");
    if(op=="LoadAsync"){
        auto& s=session(L);
        if(!lua_isyieldable(L) || s.scheduled.count(L))luaL_error(L,"cannot wait here");
        lua_pushthread(L);
        Job job{L,lua_ref(L,-1),true,s.now,{}};
        lua_pop(L,1);
        job.media=id;
        emit(L,"call",call,-1,R"(,"delivery":"not_sent","operation":"LoadAsync")");
        enqueue(L,std::move(job),std::numeric_limits<double>::infinity());
        return lua_yield(L,0);
    }
    numeric(L,3,"int");require(L,2);
    auto range=uiValue(L,2);
    if(!range || range->kind!=UiKind::Range)
        engineError(L,"Unable to cast %s to NumberRange",localData::castName(L,2));
    if(!inModel(session(L),id))engineError(L,"GetWaveformAsync cannot be called on %ss that are not in a DataModel",cls.c_str());
    // The silent profile has no decoded data, regardless of sample count.
    return accountCalls::empty(L,id,call,"waveform");
}
int insert(lua_State* L,int id,string_view op,const string& call){
    if(op=="Insert"){
        int item=clientPlayer::instanceArg(L,2);
        if(!item)engineError(L,"instance must be non-nil");
        auto& s=session(L);
        auto& cls=s.classes.at(item);
        if(cls=="DataModel" || serviceName(cls))engineError(L,"Parent is locked");
        lua_getref(L,s.services.at("Workspace"));int world=object(L,-1)->id;lua_pop(L,1);
        return scene::reparent(L,item,world,call);
    }
    if(op=="GetBaseCategories" || op=="GetBaseSets")engineError(L,"LuaWebService error");
    if(op=="CreateMeshPartAsync"){
        avatarEditor::choice(L,4,"RenderFidelity");avatarEditor::choice(L,3,"CollisionFidelity");
        auto asset=uri(L,2,true);
        if(asset.empty() || asset=="rbxassetid://0" || asset.find("://")==string_view::npos)
            engineError(L,"CreateMeshPartAsync invalid mesh asset");
        return -1;
    }
    if(op.substr(0,7)=="GetFree"){
        numeric(L,3,"int");require(L,2);
        // One page descriptor, zero items in this offline catalog.
        double page=std::round(lua_tonumber(L,3));
        auto start=std::to_string(page>=0 && page<0x1p31?int64_t(page)*21:0);
        lua_createtable(L,1,0);lua_createtable(L,0,3);
        lua_pushstring(L,start.c_str());lua_setfield(L,-2,"CurrentStartIndex");
        lua_pushliteral(L,"0");lua_setfield(L,-2,"TotalCount");
        lua_newtable(L);lua_setfield(L,-2,"Results");lua_rawseti(L,-2,1);
        resultTable(L,id,call,"catalog");return 1;
    }
    user(L,2,op=="GetUserSets" || op=="GetUserCategories");
    if(op=="LoadAsset" || op=="loadAsset" || op=="LoadAssetVersion")
        engineError(L,"InsertService cannot be used to load assets from the client");
    if(offlineCalls::number(L,2)>0)return -1;
    if(op=="GetLatestAssetVersionAsync")engineError(L,"InsertService getLatestAssetVersion : Request Failed because HTTP 404");
    engineError(L,"LuaWebService error");
}
int metadata(lua_State* L,int id,const string& call){
    int n=array(L,2);
    if(n>30)engineError(L,"GetAudioMetadataAsync received %d assets which is over the maximum limit of 30.",n);
    lua_createtable(L,n,0);
    for(int i=1;i<=n;++i){
        lua_rawgeti(L,2,i);
        double x=lua_isboolean(L,-1)?lua_toboolean(L,-1):lua_type(L,-1)==LUA_TNUMBER?std::round(lua_tonumber(L,-1)):0;
        lua_pop(L,1);
        auto key=std::to_string(x>=-0x1p63 && x<0x1p63?int64_t(x):INT64_MIN);
        lua_createtable(L,0,1);lua_pushstring(L,key.c_str());lua_setfield(L,-2,"AssetId");
        lua_rawseti(L,-2,i);
    }
    resultTable(L,id,call,"metadata");return 1;
}
int latest(lua_State* L,const string& call){
    auto asset=uri(L,2);
    constexpr string_view prefix="rbxassetid://";
    if(asset.substr(0,prefix.size())==prefix){
        int64_t value=0;
        auto digits=asset.substr(prefix.size());
        auto p=std::from_chars(digits.data(),digits.data()+digits.size(),value);
        if(p.ec!=std::errc{} || value<=0)engineError(L,"AssetService:GetLatestVersionUriAsync requires a positive numeric asset ID");
        return -1;
    }
    if(contentValue(L,2))lua_pushvalue(L,2);
    else pushContent(L,asset,0);
    return scene::returned(L,call);
}
int asset(lua_State* L,int id,string_view op,const string& call){
    if(op=="GetAudioMetadataAsync")return metadata(L,id,call);
    if(op=="GetLatestVersionUriAsync")return latest(L,call);
    if(op=="SearchAudio" || op=="SearchAudioAsync"){
        asInstance(L,2,"AudioSearchParams");
        return -1;
    }
    if(op=="GetGamePlacesAsync"){
        auto name=makeObject(L,{},"places");
        auto page=object(L,-1);
        instance(L,page,"StandardPages");localInstance(L,page);
        auto& s=session(L);
        s.tree.at(page->id).name="Instance";
        lua_pushliteral(L,"Instance");property(L,page,"Name",-1);lua_pop(L,1);
        lua_pushboolean(L,true);property(L,page,"IsFinished",-1);lua_pop(L,1);
        emit(L,"call","local "+name+" = "+call);
        s.producers[page->id]=s.events;
        return 1;
    }
    if(op=="ComposeDecalAsync"){
        int n=array(L,3);
        asInstance(L,2,"Decal");
        bool mapped=false;
        for(int i=1;i<=n;++i){
            lua_rawgeti(L,3,i);
            int slot=lua_gettop(L);
            if(!lua_istable(L,slot) || !offlineAssets::dictionary(L,slot))
                engineError(L,"AssetService:ComposeDecalAsync Layer must be of type Table");
            lua_pushnil(L);
            while(lua_next(L,slot)){
                studioValues::charge(L,24);
                if(lua_type(L,-2)!=LUA_TSTRING)engineError(L,"AssetService:ComposeDecalAsync Unexpected key");
                auto key=bytes(L,-2);
                if(key.size()>128)engineError(L,"AssetService:ComposeDecalAsync Unexpected key");
                if(key=="UVOffset" || key=="UVScale"){lua_pop(L,1);continue;}
                if(key!="ColorMap" && key!="NormalMap" && key!="RoughnessMap" && key!="MetalnessMap")
                    engineError(L,"AssetService:ComposeDecalAsync Unexpected key '%s'",lua_tostring(L,-2));
                auto value=contentValue(L,-1);
                if(!value)engineError(L,"AssetService:ComposeDecalAsync Key '%s' should be of type Content",lua_tostring(L,-2));
                if(value->uri().empty())engineError(L,"AssetService:ComposeDecalAsync Key '%s' should be a Content URI",lua_tostring(L,-2));
                mapped=true;
                lua_pop(L,1);
            }
            lua_pop(L,1);
        }
        if(mapped)return -1;
        engineError(L,"AssetService:ComposeDecalAsync AssetService:ComposeDecalAsync layer stack does not contain any textures.");
    }
    if(op=="CreatePlaceAsync" || op=="CreatePlaceInPlayerInventoryAsync"){
        bool player=op=="CreatePlaceInPlayerInventoryAsync";
        user(L,player?4:3,false);require(L,player?3:2);
        if(player){require(L,2);clientPlayer::instanceArg(L,2);return -1;}
        engineError(L,"CreatePlaceAsync can only be called from a server script, aborting create function");
    }
    if(op=="PromptImportAnimationClipFromVideoAsync"){
        clientServices::callback(L,3);offlineCalls::player(L,2);return -1;
    }
    if(op=="PromptCreatePlatformContentAsync"){
        avatarEditor::choice(L,4,"AssetType");require(L,3);clientPlayer::instanceArg(L,3);offlineCalls::player(L,2);return -1;
    }
    if(op=="CreateAssetAsync" || op=="CreateAssetVersionAsync" || op=="CreatePlatformContentAsync"){
        int opts=op=="CreateAssetVersionAsync"?5:4;
        if(!lua_isnoneornil(L,opts))dict(L,opts);
        if(opts==5)user(L,4,false);
        avatarEditor::choice(L,3,"AssetType");require(L,2);clientPlayer::instanceArg(L,2);
        return -1;
    }
    user(L,2,false);
    if(op=="LoadAssetAsync")engineError(L,"LoadAssetAsync cannot be used to load assets from the client");
    if(offlineCalls::number(L,2)>0)return -1;
    if(op=="GetCreatorAssetID")engineError(L,"creationID is not a valid number (should be a positive integer)");
    if(op=="GetBundleDetailsAsync")engineError(L,"HTTP 400");
    engineError(L,"HTTP 404");
}
int avatar(lua_State* L,const string& op,const string& call){
    if(op=="GetBatchTokenDetailsAsync"){
        int n=array(L,2);
        if(!n)engineError(L,"AvatarCreationService:getTokenDetailsAsync - tokenIds must not be empty");
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,2,i);
            if(lua_type(L,-1)!=LUA_TSTRING)engineError(L,"Unexpected value in tokenIds, must be a string");
            lua_pop(L,1);
        }
    }else if(op=="LoadAvatar2DPreviewAsync" || op=="LoadGeneratedAvatarAsync"){
        auto key=instanceStringArg(L,2);
        if(key.empty()){
            if(op=="LoadAvatar2DPreviewAsync")engineError(L,"Preview ID is empty");
            engineError(L,"AvatarCreationService:LoadAvatarModelAsync expects Id to be non empty.");
        }
        if(lua_type(L,2)!=LUA_TSTRING)engineError(L,"Unexpected Error.");
    }else if(op=="PrepareAvatarForPreviewAsync"){
        int model=asInstance(L,2,"Model");
        if(scene::matching(L,model,"Humanoid").empty())
            engineError(L,"AvatarCreationService:PrepareAvatarForPreviewAsync - Humanoid not found in model.");
        auto root=namedChild(session(L),model,"HumanoidRootPart");
        if(!root || !isClass(session(L).classes.at(root),"BasePart"))engineError(L,"Humanoid has no HumanoidRootPart.");
        return scene::done(L,call);
    }else if(op=="AutoSetupAvatarAsync" || op=="GenerateAvatarAsync" || op=="GenerateAvatar2DPreviewAsync"){
        int i=op=="AutoSetupAvatarAsync"?3:2;
        if(!lua_isnoneornil(L,i+1))clientServices::callback(L,i+1);
        dict(L,i);if(i==3)offlineCalls::player(L,2);
    }else if(op=="PromptCreateAvatarAsync" || op=="PromptCreateAvatarAssetAsync"){
        if(op=="PromptCreateAvatarAssetAsync"){
            avatarEditor::choice(L,5,"AvatarAssetType");require(L,4);clientPlayer::instanceArg(L,4);
        }else asInstance(L,4,"HumanoidDescription");
        offlineCalls::player(L,3);require(L,2);
    }else if(op=="PromptCreateMakeupAsync"){
        if(!lua_isnoneornil(L,4) && (!uiValue(L,4) || uiValue(L,4)->kind!=UiKind::Color))
            engineError(L,"Unable to cast %s to Color3",localData::castName(L,4));
        array(L,3);offlineCalls::player(L,2);
    }else if(op=="PromptSelectAvatarGenerationImageAsync" || op=="RequestAvatarGenerationSessionAsync"){
        if(op=="RequestAvatarGenerationSessionAsync")clientServices::callback(L,3);
        offlineCalls::player(L,2);
    }else{
        bool full=op=="ValidateUGCFullBodyAsync";
        int choice=itemIndex(descriptorGroup("BodyPart"),"Head");
        if(!full && !lua_isnoneornil(L,4))choice=avatarEditor::choice(L,4,op=="ValidateUGCAccessoryAsync"?"AccessoryType":"BodyPart");
        if(!lua_isnoneornil(L,3)){
            if(full)asInstance(L,3,"HumanoidDescription");else clientPlayer::instanceArg(L,3);
        }
        if(!lua_isnoneornil(L,2))offlineCalls::player(L,2);
        require(L,3);offlineCalls::player(L,2);
        if(op=="ValidateUGCAccessoryAsync")require(L,4);
        auto& s=session(L);
        if(s.now<s.nextAvatarValidation)
            engineError(L,"AvatarCreationService:validateUGCBodyPartAsync request limit of 1 events per 2 seconds reached. Please wait and try again.");
        s.nextAvatarValidation=s.now+2;
        int target=clientPlayer::instanceArg(L,3);
        if(target && op=="ValidateUGCBodyPartAsync" && choice==itemIndex(descriptorGroup("BodyPart"),"Head") &&
           !isClass(s.classes.at(target),"MeshPart")){
            auto& instance=s.tree.at(target);
            studioValues::charge(L,instance.name.size()+200);
            lua_pushboolean(L,false);
            lua_createtable(L,3,0);
            lua_pushstring(L,("Uploaded asset should be a MeshPart but is a "+s.classes.at(target)+".").c_str());
            lua_rawseti(L,-2,1);
            auto issue="Body part '"+instance.name+"' does not follow R15 schema. The specific issues are: ";
            lua_pushlstring(L,issue.data(),issue.size());lua_rawseti(L,-2,2);
            lua_pushliteral(L,"Expected top-level instance to be a MeshPart named Head");lua_rawseti(L,-2,3);
            resultTable(L,object(L,1)->id,"select(2, "+call+")","issues");
            return 2;
        }
    }
    return -1;
}
int wrap(lua_State* L,int id,const string& cls,const string& op,const string& call){
    auto& s=session(L);
    int parent=s.tree.at(id).parent;
    if(cls=="WrapTextureTransfer"){
        if(!inModel(s,id) || !parent || !isClass(s.classes.at(parent),"Decal"))
            engineError(L,"PrepareProjectionMeshDataAsync: Expected a Decal on a MeshPart with mesh content and a valid WrapTarget in a DataModel.");
        return -1;
    }
    if(cls=="WrapTarget"){
        bool cage=op=="CreateTextureInCageSpaceAsync";
        if(!cage)asInstance(L,3,"WrapTextureTransfer");
        else if(!lua_isnoneornil(L,3))dict(L,3);
        require(L,2);
        auto img=object(L,2);
        if(!img || !s.images.count(img->id))engineError(L,"Argument 1 is invalid: expected 'EditableImage' object type");
        if(!inModel(s,id))engineError(L,"%s: DataModel is null.",op.c_str());
        bool mesh=false;
        if(parent && s.classes.at(parent)=="MeshPart"){
            lua_getref(L,s.tree.at(parent).ref);
            lua_getref(L,object(L,-1)->fields);
            lua_getfield(L,-1,"MeshContent");
            if(auto v=contentValue(L,-1))mesh=v->resource || !v->uri().empty();
            lua_pop(L,1);lua_getfield(L,-1,"MeshId");
            mesh=mesh || (lua_type(L,-1)==LUA_TSTRING && lua_objlen(L,-1)>0);
            lua_pop(L,3);
        }
        if(!mesh){
            if(cage)engineError(L,"CreateTextureInCageSpaceAsync: Failed to get mesh data for reference mesh part or cage.");
            engineError(L,"CreateTextureInTargetSpaceAsync failed: Failed to fetch required mesh data.");
        }
        return -1;
    }
    if(op=="SetCageMeshContent"){
        if(!lua_isnoneornil(L,3) && (!engine(L,3) || engine(L,3)->kind!=Frame))
            engineError(L,"Unable to cast %s to CoordinateFrame",localData::castName(L,3));
        auto asset=uri(L,2);
        if(asset.empty() && (!contentValue(L,2) || !contentValue(L,2)->resource))s.cageInputs.erase(id);
        else s.cageInputs.insert(id);
        return scene::done(L,call);
    }
    if(op=="GetDeformedCFrameAsync"){
        require(L,2);
        if(!engine(L,2) || engine(L,2)->kind!=Frame)engineError(L,"Unable to cast %s to CoordinateFrame",localData::castName(L,2));
    }
    if(!parent || s.classes.at(parent)!="MeshPart" || (scene::matching(L,parent,"WrapTarget").empty() && scene::matching(L,parent,"WrapLayer").empty()))
        engineError(L,"WrapDeformer:%s(): WrapDeformer has no WrapTarget. Must be parented to a MeshPart with a WrapTarget or WrapLayer.",op.c_str());
    if(!s.cageInputs.count(id))engineError(L,"WrapDeformer:%s(): WrapDeformer has no cage mesh set.",op.c_str());
    return -1;
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(cls=="SceneAnalysisService")return sceneAnalysis::invoke(L,id,op,call);
    if(cls=="AnimationClipProvider" || cls=="KeyframeSequenceProvider")return animations(L,cls,op);
    if(cls=="InsertService")return insert(L,id,op,call);
    if(cls=="AssetService")return asset(L,id,op,call);
    if(cls=="StandardPages" || cls=="FriendPages"){
        if(op=="AdvanceToNextPageAsync")engineError(L,"No pages to advance to");
        return accountCalls::empty(L,id,call,cls=="FriendPages"?"friends":"places");
    }
    if(cls=="AvatarCreationService")return avatar(L,string(op),call);
    if(cls.substr(0,4)=="Wrap")return wrap(L,id,cls,string(op),call);
    return media(L,id,cls,op,call);
}
} // namespace mediaServices
