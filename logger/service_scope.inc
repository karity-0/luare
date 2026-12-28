// Offline Studio client. Validate calls locally, then leave any real transport,
// prompt, recording or account-dependent result to the external trace path.
namespace serviceScope {
using deviceValues::require;
using offlineCalls::dict;
using offlineCalls::player;
using offlineCalls::user;
using offlineCalls::number;
using localData::castName;

bool handles(string_view c,string_view k){
    if(c=="DebuggerManager")return k=="Resume" || k=="StepIn" || k=="StepOut" || k=="StepOver";
    if(c=="Players")return k=="BanAsync" || k=="UnbanAsync";
    if(c=="StudioTestService")return k=="AddPlayers" || k=="EndTest";
    if(c=="AssetService")return k=="SavePlaceAsync";
    if(c=="DataModel")return k=="SavePlace";
    if(c=="InsertService")return k=="ApproveAssetId" || k=="ApproveAssetVersionId";
    if(c=="ContentProvider")return k=="UnregisterDefaultEncryptionKey" || k=="RegisterDefaultSessionKey" || k=="RegisterDefaultEncryptionKey" ||
        k=="RegisterEncryptedAsset" || k=="RegisterSessionEncryptedAsset" || k=="UnregisterEncryptedAsset";
    if(c=="MicroProfilerService")return k=="GetDataInRange" || k=="GetDataSize" || k=="ProcessCommand";
    if(c=="VoiceChatInternal"){
        for(auto op:{"GetMicDevices","Leave","GetParticipants","GetVoiceChatApiVersion","GetVoiceChatAvailable","IsPublishPaused",
            "IsSubscribePaused","GetAudioProcessingSettings","IsVoiceEnabledForUserIdAsync","PublishPause",
            "SubscribePause","SubscribePauseAll","JoinByGroupId","JoinByGroupIdToken","SetMicDevice"})
            if(k==op)return true;
    }
    if(c=="MarketplaceService"){
        for(auto op:{"GetDeveloperProductsAsync","PromptBulkPurchase","OpenShop","PromptPurchase","PromptProductPurchase","PromptGamePassPurchase",
            "PromptBundlePurchase","PromptRobuxTransferAsync","PromptPremiumPurchase","PromptCancelSubscription",
            "PromptSubscriptionPurchase","PromptVIPServerPurchase","PromptRobloxSubscriptionPurchase"})
            if(k==op)return true;
    }
    if(c=="CaptureService"){
        for(auto op:{"StopVideoCapture","ReadCapturesFromGalleryAsync","PromptCaptureGalleryPermissionAsync","CaptureScreenshot",
            "TakeScreenshotCaptureAsync","StartVideoCaptureAsync","UploadCaptureAsync","StartUploadCaptureAsync",
            "CheckUploadCaptureStatusAsync","PromptShareCapture","PromptSaveCapturesToGallery"})
            if(k==op)return true;
    }
    if(c=="RecommendationService"){
        for(auto op:{"GenerateItemListAsync","GetRecommendationItemAsync","RegisterItemAsync","UpdateItemAsync",
            "RemoveItemAsync","LogActionEvent","LogImpressionEvent","LogPreferenceEvent"})if(k==op)return true;
    }
    if(c=="AdService"){
        for(auto op:{"GetAdAvailabilityNowAsync","GetCampaignEligibilityAsync","ShowRewardedVideoAdAsync",
            "RegisterDisclosureButton","RegisterImpressionSource","RegisterAdOpportunityAsync","UnregisterAdOpportunity"})
            if(k==op)return true;
    }
    if(c=="AvatarEditorService"){
        for(auto op:{"PromptAllowInventoryReadAccess","PromptCreateOutfit","PromptSaveAvatar","PromptDeleteOutfit","PromptRenameOutfit",
            "PromptSetFavorite","PromptUpdateOutfit"})if(k==op)return true;
    }
    if(c=="SocialService"){
        for(auto op:{"HideSelfView","PromptRateExperienceAsync","GetUpcomingExperienceEventsAsync","PromptLinkSharingAsync","PromptLinkSharing",
            "PromptGameInvite","PromptPhoneBook","ShowSelfView","PromptFeedbackSubmissionAsync","PromptRsvpToEventAsync"})
            if(k==op)return true;
    }
    if(c=="CommerceService")return k=="GetCommerceProductInfoAsync" || k=="UserEligibleForRealWorldCommerceAsync" ||
        k=="PromptCommerceProductPurchase" || k=="PromptRealWorldCommerceBrowser";
    if(c=="OpenCloudService")return k=="GetApiV1" || k=="InvokeAsync";
    if(c=="AuthService")return k=="CanPromptAccountLinkAsync" || k=="PromptAccountLinkAsync";
    if(c=="TeleportService")return k=="PromptExperienceDetailsAsync" || k=="Teleport" ||
        k=="TeleportToPlaceInstance" || k=="TeleportToSpawnByName";
    if(c=="GroupService")return k=="PromptJoinAsync";
    if(c=="HttpRbxApiService")return k=="RequestLimitedAsync";
    if(c=="PolicyService")return k=="CanViewBrandProjectAsync";
    if(c=="GuiService")return k=="InspectPlayerFromUserId" || k=="InspectPlayerFromHumanoidDescription";
    return c=="ExperienceNotificationService" && (k=="CanPromptOptInAsync" || k=="PromptOptIn");
}

void flag(lua_State* L,int i){
    require(L,i);
    if(lua_isboolean(L,i) || lua_type(L,i)==LUA_TNUMBER)return;
    if(lua_type(L,i)==LUA_TSTRING){
        auto text=bytes(L,i);
        if(text.size()==4 || text.size()==5){
            string lower(text);
            for(char& ch:lower)if(ch>='A' && ch<='Z')ch=char(ch-'A'+'a');
            if(lower=="true" || lower=="false")return;
        }
    }
    engineError(L,"Unable to cast %s to bool",castName(L,i));
}
void item(lua_State* L,int i,const char* type){
    require(L,i);
    if(lua_istable(L,i) || object(L,i))engineError(L,"Unable to cast %s to %s",castName(L,i),type);
    deviceValues::item(L,i,type);
}
void callback(lua_State* L,int i){
    require(L,i);
    if(!lua_isfunction(L,i))engineError(L,"Unable to cast %s to Function",castName(L,i));
}
int instance(lua_State* L,int i){
    require(L,i);
    return clientPlayer::instanceArg(L,i);
}
void typed(lua_State* L,int i,const char* cls,const char* category="instance"){
    int id=instance(L,i);
    if(!isClass(session(L).classes.at(id),cls))
        engineError(L,"Argument %d is invalid: expected '%s' %s type",i-1,cls,category);
}

int profiler(lua_State* L,string_view k,const string& call){
    // The guest has no active profiler or capture buffers. Never expose
    // host samples, execute profiler commands, or write to guest buffers.
    if(k=="GetDataSize"){
        require(L,2);
        if(!lua_isboolean(L,2) && !lua_isnumber(L,2))
            engineError(L,"Unable to cast %s to int",castName(L,2));
    }else{
        bool command=k=="ProcessCommand";
        for(int i=2;i<=(command?7:6);++i){
            bool buf=i==5 || (command && i==2);
            const char* type=buf?"buffer":"number";
            if(lua_isnone(L,i))luaL_error(L,"missing argument #%d to '%s' (%s expected)",i,k.data(),type);
            if(buf?!lua_isbuffer(L,i):!lua_isnumber(L,i))
                luaL_error(L,"invalid argument #%d to '%s' (%s expected, got %s)",i,k.data(),type,luaL_typename(L,i));
        }
    }
    lua_pushinteger(L,0);
    emit(L,"call",call,-1,R"(,"modeled":"profiler inactive")");
    rememberResult(L,call,true);return 1;
}

int voice(lua_State* L,int id,string_view k,const string& call){
    // No voice session or attached device. No operation reaches host audio.
    if(k=="GetParticipants")return accountCalls::empty(L,id,call,"participants");
    if(k=="GetAudioProcessingSettings" || k=="GetMicDevices" || k=="Leave")return scene::done(L,call);
    if(k=="GetVoiceChatApiVersion")lua_pushinteger(L,0);
    else if(k=="GetVoiceChatAvailable")lua_pushinteger(L,-1);
    else if(k=="IsPublishPaused")lua_pushboolean(L,true);
    else if(k=="IsSubscribePaused" || k=="IsVoiceEnabledForUserIdAsync"){
        user(L,2,false);
        if(k=="IsVoiceEnabledForUserIdAsync" && number(L,2)>0)return -1;
        lua_pushboolean(L,false);
    }else if(k=="SubscribePause"){
        flag(L,3);user(L,2,false);lua_pushboolean(L,false);
    }else if(k=="PublishPause" || k=="SubscribePauseAll"){
        flag(L,2);lua_pushboolean(L,k=="SubscribePauseAll");
    }else{
        if(k=="SetMicDevice"){require(L,3);require(L,2);}
        else{
            bool token=k=="JoinByGroupIdToken";
            if(token && !lua_isnoneornil(L,4))flag(L,4);
            if(token || !lua_isnoneornil(L,3))flag(L,3);
            require(L,2);
        }
        return -1;
    }
    return scene::returned(L,call);
}

int captures(lua_State* L,string_view k,const string& call){
    if(k=="StopVideoCapture")return scene::done(L,call);
    if(k=="ReadCapturesFromGalleryAsync"){
        if(!lua_isnoneornil(L,3))flag(L,3);
        if(!lua_isnoneornil(L,2))offlineCalls::array(L,2);
        pushDefaultEnum(L,"ReadCapturesFromGalleryResult","NeedPermission");
        return scene::returned(L,call);
    }
    if(k=="PromptCaptureGalleryPermissionAsync")item(L,2,"CaptureGalleryPermission");
    else if(k=="CheckUploadCaptureStatusAsync"){
        require(L,2);
        if(lua_type(L,2)==LUA_TSTRING && bytes(L,2).find_first_not_of(" \r\n\t")==string_view::npos)
            engineError(L,"CheckUploadCaptureStatusAsync: Unexpected status code");
        pushDefaultEnum(L,"UploadCaptureResult","UploadPending");
        lua_pushinteger(L,0);
        return scene::returned(L,call,2);
    }
    else if(k=="StartUploadCaptureAsync" || k=="UploadCaptureAsync")typed(L,2,"Capture","object");
    else if(k=="PromptShareCapture"){
        callback(L,5);callback(L,4);require(L,3);require(L,2);
        if(!contentValue(L,2) && lua_type(L,2)!=LUA_TSTRING)engineError(L,"Unable to cast %s to Content",castName(L,2));
    }else if(k=="PromptSaveCapturesToGallery"){
        callback(L,3);offlineCalls::array(L,2);
    }else{
        if(k!="CaptureScreenshot" && !lua_isnoneornil(L,3))dict(L,3);
        callback(L,2);
    }
    return -1;
}

void recommendationRequest(lua_State* L){
    dict(L,2);
    lua_rawgetfield(L,2,"ConfigName");
    if(lua_type(L,-1)!=LUA_TSTRING)engineError(L,"generateItemListAsync: ConfigName must be provided");
    lua_pop(L,1);
    lua_rawgetfield(L,2,"LocationId");
    if(lua_isnil(L,-1))engineError(L,"generateItemListAsync: LocationId must be provided");
    if(lua_type(L,-1)!=LUA_TSTRING)engineError(L,"generateItemListAsync: LocationId must be a string");
    lua_pop(L,1);
    lua_pushnil(L);
    while(lua_next(L,2)){
        studioValues::charge(L,64);
        if(lua_type(L,-2)==LUA_TSTRING){
            auto key=bytes(L,-2);
            if(key=="CustomContexts"){
                if(!lua_istable(L,-1) || !offlineAssets::dictionary(L,lua_gettop(L)))engineError(L,"GenerateRecommendationItemListRequest: CustomContexts must be a table");
                int table=lua_gettop(L);
                lua_pushnil(L);
                while(lua_next(L,table)){
                    studioValues::charge(L,64);
                    if(lua_type(L,-1)!=LUA_TSTRING && lua_type(L,-2)==LUA_TSTRING)
                        engineError(L,"CustomContexts table values must be strings: error for key = %s",lua_tostring(L,-2));
                    lua_pop(L,1);
                }
            }else if(key=="BoostCustomTags"){
                if(!lua_istable(L,-1) || offlineAssets::dictionary(L,lua_gettop(L)))
                    engineError(L,"GenerateRecommendationItemListRequest: BoostCustomTags must be an array");
                int table=lua_gettop(L);
                lua_pushnil(L);
                while(lua_next(L,table)){
                    studioValues::charge(L,64);
                    if(lua_type(L,-1)!=LUA_TSTRING)engineError(L,"BoostCustomTags must be a string array");
                    lua_pop(L,1);
                }
            }else if(key!="ConfigName" && key!="LocationId" && key!="PageSize")
                engineError(L,"Unexpected key in GenerateRecommendationItemListRequest: %s. Allowed keys are: ConfigName, LocationId, PageSize, BoostCustomTags, CustomContexts",lua_tostring(L,-2));
        }
        lua_pop(L,1);
    }
    // No published recommendation configuration exists in this place.
    engineError(L,"Failed to fetch recommendation items - HTTP 400 (Bad Request)");
}
void recommendation(lua_State* L,string_view k){
    if(k=="RemoveItemAsync"){
        require(L,2);
        if(lua_type(L,2)==LUA_TSTRING && !lua_objlen(L,2))
            engineError(L,"Failed to remove item - HTTP 400 (Bad Request)");
        return;
    }
    if(k=="GenerateItemListAsync")return recommendationRequest(L);
    if(k=="LogPreferenceEvent"){
        require(L,4);
        item(L,3,"RecommendationPreferenceTargetType");item(L,2,"RecommendationPreferenceType");
        return;
    }
    if(k=="LogActionEvent" || k=="LogImpressionEvent"){
        if(!lua_isnoneornil(L,5))dict(L,5);
        require(L,4);require(L,3);
        item(L,2,k=="LogActionEvent"?"RecommendationActionType":"RecommendationImpressionType");
        return;
    }
    if(k=="RegisterItemAsync"){dict(L,3);player(L,2);}
    else if(k=="UpdateItemAsync")dict(L,2);
    else require(L,2);
    engineError(L,"%s must run as Server Script.",k.data());
}

void avatar(lua_State* L,string_view k){
    if(k=="PromptDeleteOutfit" || k=="PromptRenameOutfit"){user(L,2,false);return;}
    if(k=="PromptSetFavorite"){
        flag(L,4);item(L,3,"AvatarItemType");user(L,2,false);return;
    }
    if(k=="PromptCreateOutfit" && !lua_isnoneornil(L,4))dict(L,4);
    int i=k=="PromptUpdateOutfit"?3:2;
    item(L,i+1,"HumanoidRigType");
    int h=clientPlayer::instanceArg(L,i);
    if(i==3)user(L,2,false);
    if(!h || session(L).classes.at(h)!="HumanoidDescription")engineError(L,"HumanoidDescription must not be nil");
}

void market(lua_State* L,string_view k){
    if(k=="GetDeveloperProductsAsync")engineError(L,"HTTP 404 (Not Found)"); // unpublished place
    if(k=="PromptRobuxTransferAsync"){
        user(L,4,false);user(L,3,false);player(L,2);
        if(number(L,3)<=0)engineError(L,"receiverUserId must be a positive integer");
        if(number(L,4)<=0)engineError(L,"amount must be a positive integer");
        return;
    }
    if(k=="PromptBulkPurchase"){
        dict(L,4);offlineCalls::array(L,3);clientPlayer::instanceArg(L,2);return;
    }
    if(k=="OpenShop" || k=="PromptVIPServerPurchase" || k=="PromptRobloxSubscriptionPurchase" || k=="PromptPremiumPurchase"){
        clientPlayer::instanceArg(L,2);return;
    }
    if(k=="PromptPurchase" || k=="PromptProductPurchase"){
        if(!lua_isnoneornil(L,5))item(L,5,"CurrencyType");
        if(!lua_isnoneornil(L,4))flag(L,4);
    }
    bool sub=k=="PromptCancelSubscription" || k=="PromptSubscriptionPurchase";
    if(sub)require(L,3);else user(L,3,false);
    int p=clientPlayer::instanceArg(L,2);
    if(p && session(L).classes.at(p)=="Player")return;
    if(sub)engineError(L,"First argument to %s must be a player",k.data());
    if(k=="PromptBundlePurchase")engineError(L,"MarketplaceService:PromptBundlePurchase() player should be of type Player");
    engineError(L,"MarketplaceService:%s(): player should be of type Player.",k.data());
}

void advertising(lua_State* L,string_view k){
    if(k=="GetCampaignEligibilityAsync"){
        if(!lua_isnoneornil(L,3))player(L,3);
        require(L,2);
        engineError(L,"Request failed");
    }
    if(k=="ShowRewardedVideoAdAsync"){
        if(!lua_isnoneornil(L,4))user(L,4,false);
        require(L,3);
        if(!adReward(L,3))engineError(L,"Unable to cast %s to AdReward",castName(L,3));
        player(L,2);return;
    }
    if(k=="RegisterDisclosureButton" || k=="RegisterImpressionSource"){
        require(L,3);int obj=clientPlayer::instanceArg(L,2);
        if(k=="RegisterDisclosureButton"){
            if(!obj || !isClass(session(L).classes.at(obj),"GuiButton"))engineError(L,"Argument 1 must be a GuiButton");
        }else if(!obj || !isClass(session(L).classes.at(obj),"BasePart"))engineError(L,"Instance must be a Part");
        return;
    }
    if(k=="RegisterAdOpportunityAsync" && !lua_isnoneornil(L,3))user(L,3,false);
    clientPlayer::instanceArg(L,2);
}

void commerce(lua_State* L,string_view k){
    if(k=="UserEligibleForRealWorldCommerceAsync")
        engineError(L,"UserEligibleForRealWorldCommerceAsync is not enabled");
    bool prompt=k!="GetCommerceProductInfoAsync";
    int field=prompt?3:2;
    require(L,field);
    if(prompt){
        int p=clientPlayer::instanceArg(L,2);
        if(k=="PromptRealWorldCommerceBrowser")engineError(L,"PromptRealWorldCommerceBrowser endpoint is not enabled");
        if(!p || session(L).classes.at(p)!="Player")engineError(L,"PromptCommerceProductPurchase: player is null");
    }
    // Commerce validates a decimal text field, not a machine integer.
    // A 20-digit ID can exceed uint64 and leading zeroes count toward the limit.
    if(!lua_isstring(L,field))engineError(L,"Invalid commerceProductId");
    auto text=bytes(L,field);
    if(text.empty() || text.size()>20 || text.find_first_not_of("0123456789")!=string_view::npos)
        engineError(L,"Invalid commerceProductId");
    if(!prompt)engineError(L,"HTTP 400");
}

void social(lua_State* L,string_view k){
    if(k=="ShowSelfView"){
        if(!lua_isnoneornil(L,2))item(L,2,"SelfViewPosition");
    }else if(k=="PromptLinkSharing" || k=="PromptLinkSharingAsync"){
        if(!lua_isnoneornil(L,3))dict(L,3);
        player(L,2);
        engineError(L,"SocialService:PromptLinkSharing can only be called from script with Server RunContext");
    }else if(k=="PromptPhoneBook" || k=="PromptGameInvite"){
        if(k=="PromptPhoneBook")require(L,3);
        else if(!lua_isnoneornil(L,3))instance(L,3);
        int p=clientPlayer::instanceArg(L,2);
        if(!p || session(L).classes.at(p)!="Player")
            engineError(L,"SocialService:%s First argument should be a Player instance.",k.data());
    }else if(k=="PromptRsvpToEventAsync"){
        clientServices::eventId(L,"GetEventRsvpStatusAsync");
        engineError(L,"Error getting event details: HTTP 404 (Not Found)");
    }
    else if(!lua_isnoneornil(L,2))dict(L,2);
}

int details(lua_State* L,int id,const string& call){
    user(L,3,false);player(L,2);
    auto& s=session(L);
    int target=object(L,2)->id;
    if(s.experiencePrompts.count(target))
        engineError(L,"TeleportService::PromptExperienceDetailsAsync: already has prompt in progress for this Player");
    if(!lua_isyieldable(L) || s.scheduled.count(L))luaL_error(L,"cannot wait here");
    // Cancelling the caller does not dismiss the outstanding client prompt.
    // Only the coroutine is released. Nothing opens on the host.
    s.experiencePrompts.insert(target);
    lua_pushthread(L);
    Job job{L,lua_ref(L,-1),true,s.now,{}};
    lua_pop(L,1);
    job.experiencePrompt=id;
    emit(L,"call",call,-1,R"(,"external":true,"delivery":"not_sent","operation":"PromptExperienceDetailsAsync")");
    enqueue(L,std::move(job),std::numeric_limits<double>::infinity());
    return lua_yield(L,0);
}
void teleport(lua_State* L,string_view k){
    int loading=k=="Teleport"?5:k=="TeleportToPlaceInstance"?7:6;
    if(!lua_isnoneornil(L,loading))instance(L,loading);
    int p=k=="Teleport"?3:4;
    if(!lua_isnoneornil(L,p))instance(L,p);
    if(p==4)require(L,3);
    user(L,2,false);
    if(k=="TeleportToPlaceInstance" && lua_type(L,3)==LUA_TSTRING && !lua_objlen(L,3))
        engineError(L,"Cannot teleport to empty instance id. Aborting teleport.");
    if(number(L,2)<=0)engineError(L,"Cannot teleport to invalid place id. Aborting teleport.");
}

int invoke(lua_State* L,int id,const string& c,string_view k,const string& call){
    if(c=="DebuggerManager"){
        if(k!="Resume")engineError(L,"Can't step while running");
        return scene::done(L,call);
    }
    if(c=="StudioTestService" && k=="EndTest"){
        require(L,2);
        engineError(L,"EndTest: can only be called from the server DataModel of a running Studio play session");
    }
    if(c=="ContentProvider" && k=="UnregisterDefaultEncryptionKey")return scene::done(L,call);
    if(c=="TeleportService" && k=="PromptExperienceDetailsAsync")return details(L,id,call);
    if(c=="SocialService"){
        if(k=="PromptRateExperienceAsync")engineError(L,"SocialService:PromptRateExperienceAsync is not yet enabled.");
        if(k=="HideSelfView")return scene::done(L,call);
    }
    if(c=="AdService" && k=="GetAdAvailabilityNowAsync"){
        item(L,2,"AdFormat");
        lua_newtable(L);
        pushDefaultEnum(L,"AdAvailabilityResult","InternalError");
        lua_setfield(L,-2,"AdAvailabilityResult");
        resultTable(L,id,call,"availability");return 1;
    }
    if(c=="MicroProfilerService")return profiler(L,k,call);
    if(c=="VoiceChatInternal")return voice(L,id,k,call);
    if(c=="CaptureService")return captures(L,k,call);
    if(c=="AvatarEditorService" && k=="PromptAllowInventoryReadAccess"){
        auto& s=session(L);
        if(s.inventoryPrompt)
            engineError(L,"PromptAllowInventoryReadAccess can not be called again while currently in progress");
        s.inventoryPrompt=true;
        // No user decision is made. Existing inventory checks still deny access.
        emit(L,"call",call,-1,R"(,"external":true,"operation":"PromptAllowInventoryReadAccess","delivery":"not_sent","return_count":0)");
        return 0;
    }
    if(c=="ExperienceNotificationService"){
        if(k=="PromptOptIn"){
            emit(L,"call",call,-1,R"(,"external":true,"operation":"PromptOptIn","delivery":"not_sent","return_count":0)");
            return 0;
        }
        // Eligibility in an unpublished Studio client does not grant consent.
        lua_pushboolean(L,true);return scene::returned(L,call);
    }
    if(c=="SocialService" && k=="GetUpcomingExperienceEventsAsync")
        return accountCalls::empty(L,id,call,"events");
    if(c=="AuthService"){
        if(k=="PromptAccountLinkAsync")require(L,2);
        engineError(L,"AuthService:%s: API is not yet enabled.",k.data());
    }
    if(c=="OpenCloudService"){
        if(k=="GetApiV1")engineError(L,"API is not enabled");
        if(!lua_isnoneornil(L,5))dict(L,5);
        dict(L,4);require(L,3);require(L,2);
        engineError(L,"InvokeAsync should only be called from the server.");
    }
    if(c=="HttpRbxApiService"){
        if(!lua_isnoneornil(L,5))item(L,5,"HttpRequestType");
        if(!lua_isnoneornil(L,4))item(L,4,"HttpContentType");
        if(!lua_isnoneornil(L,3))item(L,3,"ThrottlingPriority");
        dict(L,2);
        engineError(L,"RequestLimitedAsync is disabled");
    }
    if(c=="PolicyService"){
        require(L,3);player(L,2);
        engineError(L,"PolicyService:CanViewBrandProjectAsync can only be called on the server");
    }
    if(c=="Players")dict(L,2);
    else if(c=="StudioTestService"){
        require(L,2);
        if(!lua_isboolean(L,2) && !lua_isnumber(L,2))engineError(L,"Unable to cast %s to int",castName(L,2));
    }else if(c=="AssetService"){
        if(!lua_isnoneornil(L,2))dict(L,2);
    }else if(c=="DataModel"){
        if(!lua_isnoneornil(L,2))item(L,2,"SaveFilter");
    }else if(c=="InsertService")user(L,2,false);
    else if(c=="ContentProvider"){
        if(k=="RegisterEncryptedAsset" || k=="RegisterSessionEncryptedAsset")require(L,3);
        if(k=="RegisterDefaultSessionKey" || k=="RegisterDefaultEncryptionKey")require(L,2);
        else offlineAssets::contentId(L,2);
    }else if(c=="GroupService"){
        user(L,2,false);
        if(number(L,2)<=0)engineError(L,"GroupService:PromptJoinAsync: argument is not a valid groupId");
    }else if(c=="GuiService"){
        if(k=="InspectPlayerFromUserId")user(L,2);
        else{
            require(L,3);int h=clientPlayer::instanceArg(L,2);
            if(!h || session(L).classes.at(h)!="HumanoidDescription")
                engineError(L,"GuiService:InspectPlayerFromHumanoidDescription - Expected a HumanoidDescription object.");
        }
    }else if(c=="MarketplaceService")market(L,k);
    else if(c=="AdService")advertising(L,k);
    else if(c=="RecommendationService")recommendation(L,k);
    else if(c=="SocialService")social(L,k);
    else if(c=="CommerceService")commerce(L,k);
    else if(c=="TeleportService")teleport(L,k);
    else if(c=="AvatarEditorService")avatar(L,k);
    // A validated call still needs an external operation. Preserve its arity
    // and operation metadata in invokeObject instead of inventing success.
    return -1;
}
} // namespace serviceScope
