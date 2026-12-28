// Local editor objects and metadata. Paths remain uncomputed until a
// navigation backend can supply actual waypoints.
namespace localObjects {
bool handles(const string& cls,string_view k){
    if(cls=="AvatarEditorService")return k=="GetAccessoryType";
    if(cls=="AccessoryDescription" || cls=="MakeupDescription")return k=="GetAppliedInstance";
    if(cls=="StarterPlayer")return k=="GetLoadCharacterLayeredClothing" || k=="SetLoadCharacterLayeredClothing";
    if(cls=="PathfindingService")return k=="CreatePath";
    if(cls=="FaceControls")return k=="GetStaticFacialPose" || k=="SetStaticFacialPose";
    if(cls=="ControllerPartSensor")return k=="GetExtents";
    if(cls=="AnimationPlayer")return k=="GetParameter" || k=="SetParameter" || k=="Play" || k=="Pause" || k=="Stop";
    if(cls=="CompositeValueCurve")return k=="GetValueAtTime" || k=="GetComponentCurves";
    if(cls=="HapticEffect")return k=="Play" || k=="Stop" || k=="GetWaveformKeys" || k=="SetWaveformKeys";
    if(cls=="DragDetector")return k=="AddConstraintFunction" || k=="SetDragStyleFunction" ||
        k=="SetPermissionPolicyFunction" || k=="GetReferenceFrame" || k=="RestartDrag";
    return (k=="GetStyleRules" || k=="SetStyleRules" || k=="InsertStyleRule") && isClass(cls,"StyleBase");
}
void init(lua_State* L,Object* o,const string& cls){
    auto put=[&](const char* key){property(L,o,key,-1);lua_pop(L,1);};
    auto val=[&](const char* key,double v){lua_pushnumber(L,v);put(key);};
    auto flag=[&](const char* key,bool v){lua_pushboolean(L,v);put(key);};
    if(cls=="HapticEffect"){
        pushDefaultEnum(L,"HapticEffectType","UIClick");put("Type");
        flag("Looped",false);val("Radius",3);pushVec(L,asVec({}));put("Position");
    }else if(cls=="CompositeValueCurve"){
        pushDefaultEnum(L,"CompositeValueCurveType","NumberRange");put("CurveType");
    }else if(cls=="FaceControls"){
        constexpr string_view prefix="FaceControls.";
        auto rules=std::lower_bound(std::begin(propertyTypes),std::end(propertyTypes),prefix,
            [](const PropertyType& a,string_view n){return a.name<n;});
        for(;rules!=std::end(propertyTypes) && rules->name.substr(0,prefix.size())==prefix;++rules)
            if(rules->type=="float")val(rules->name.data()+prefix.size(),0);
    }else if(cls=="StyleRule"){
        val("Priority",0);
        lua_pushliteral(L,"");put("Selector");
        lua_pushliteral(L,"");put("SelectorError");
    }else if(cls=="AnimationPlayer"){
        flag("AutoPlay",true);flag("Enabled",true);flag("IsPlaying",false);flag("Loop",true);
        val("Speed",1);val("TimePosition",0);
    }else if(cls=="DragDetector"){
        flag("Enabled",true);flag("RunLocally",false);
        pushDefaultEnum(L,"DragDetectorDragStyle","TranslatePlane");put("DragStyle");
        pushDefaultEnum(L,"DragDetectorResponseStyle","Physical");put("ResponseStyle");
        pushDefaultEnum(L,"DragDetectorPermissionPolicy","Everybody");put("PermissionPolicy");
        pushEngine(L,{},"");put("DragFrame");
        lua_pushlightuserdata(L,&nilMarker);put("ReferenceInstance");
        for(auto key:{"MinDragTranslation","MaxDragTranslation"}){pushVec(L,asVec({}));put(key);}
        val("MinDragAngle",0);val("MaxDragAngle",0);
        val("MaxForce",10000000);val("MaxTorque",10000);val("Responsiveness",10);
        pushVec(L,asVec({0,1,0}));put("Axis");
        pushVec(L,asVec({1,0,0}));put("SecondaryAxis");
    }
}
void dictionary(lua_State* L,int i){
    if(lua_istable(L,i)){
        lua_rawgeti(L,i,1);bool dict=lua_isnil(L,-1);lua_pop(L,1);
        if(dict)return;
    }
    engineError(L,"Unable to cast %s to Dictionary",localData::castName(L,i));
}
int path(lua_State* L,const string& call){
    Session::Route route;
    auto& s=session(L);
    if(!lua_isnoneornil(L,2)){
        dictionary(L,2);
        for(auto name:{"AgentRadius","AgentHeight","WaypointSpacing","AgentCanJump","AgentCanClimb","Costs"}){
            lua_rawgetfield(L,2,name);
            if(!lua_isnil(L,-1)){
                if(string_view(name)=="Costs")dictionary(L,lua_gettop(L));
                else if(string_view(name).substr(0,8)=="AgentCan"){
                    if(!lua_isboolean(L,-1) && lua_type(L,-1)!=LUA_TNUMBER)
                        engineError(L,"Unable to cast %s to bool",localData::castName(L,lua_gettop(L)));
                }else{
                    double value=terrainGrid::number(L,lua_gettop(L));
                    if(value>0){
                        if(string_view(name)=="WaypointSpacing")route.spacing=value;
                        else if(string_view(name)=="AgentRadius")route.radius=value;
                        else route.height=value;
                    }
                }
            }
            lua_pop(L,1);
        }
    }
    auto label=makeObject(L,{},"path");
    auto o=object(L,-1);
    instance(L,o,"Path");
    s.navRoutes.emplace(o->id,std::move(route));
    localInstance(L,o);
    s.tree.at(o->id).name="Instance";
    lua_pushliteral(L,"Instance");property(L,o,"Name",-1);lua_pop(L,1);
    pushDefaultEnum(L,"PathStatus","NoPath");property(L,o,"Status",-1);lua_pop(L,1);
    emit(L,"call","local "+label+" = "+call);
    s.producers[o->id]=s.events;return 1;
}
Engine referenceFrame(lua_State* L,int target){
    if(!target)return {};
    auto& s=session(L);
    if(localPart(s,target)){
        int fields=worldMethods::fieldTable(L,target);
        auto out=compose(partFrame(L,fields,"CFrame"),partFrame(L,fields,"PivotOffset"));
        lua_pop(L,1);return out;
    }
    if(isClass(s.classes.at(target),"Attachment"))return compose(scene::parentFrame(L,target),scene::localFrame(L,target));
    return {};
}
int worldAxis(lua_State* L,int id,string_view key,const string& path){
    int ref=rigQuery::reference(L,id,"ReferenceInstance");
    auto pose=referenceFrame(L,ref);
    auto f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,key=="WorldAxis"?"Axis":"SecondaryAxis");
    auto v=readV(L,-1);lua_pop(L,2);
    return vectorResult(L,frameRotate(pose.r,v),path);
}
int haptic(lua_State* L,int id,string_view k,const string& call){
    if(k=="Stop" || k=="Play")return scene::done(L,call);
    bool set=k=="SetWaveformKeys";
    if(set){
        deviceValues::require(L,2);
        if(!lua_istable(L,2) || offlineAssets::dictionary(L,2))
            engineError(L,"Unable to cast %s to Array",localData::castName(L,2));
    }
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,"Type");
    auto e=enumHandle(L,-1);
    bool custom=e && e->item>=0 && itemsDB[e->item].name=="Custom";
    lua_pop(L,2);
    if(!custom)engineError(L,set?"Cannot modify non-custom haptic effect!":"HapticEffect.Type is not Custom");
    if(!set)return curveCall(L,id,"GetKeys",call);
    int count=lua_objlen(L,2);
    auto& s=session(L);
    if((s.curveWork+=count)>65536)stop(s,"curve key budget",L);
    std::vector<CurveKey> keys;
    for(int i=1;i<=count;i++){
        lua_rawgeti(L,2,i);
        auto key=curveKey(L,-1);
        if(!key)engineError(L,"Variant cast failed");
        keys.push_back(*key);lua_pop(L,1);
    }
    std::stable_sort(keys.begin(),keys.end(),[](const auto& a,const auto& b){return a.time<b.time;});
    keys.erase(std::unique(keys.begin(),keys.end(),[](const auto& a,const auto& b){return a.time==b.time;}),keys.end());
    s.curves[id]=std::move(keys);
    return scene::done(L,call);
}
// The style registry and the Instance children are distinct. Replacing
// the registry only registers rules that actually get reparented.
int styles(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    auto rules=scene::matching(L,id,"StyleRule");
    rules.erase(std::remove_if(rules.begin(),rules.end(),[&](int r){return s.unlistedRules.count(r)!=0;}),rules.end());
    if(k=="GetStyleRules"){
        std::map<int,double> rank;
        for(int r:rules){
            int f=worldMethods::fieldTable(L,r);
            lua_getfield(L,f,"Priority");rank[r]=lua_tonumber(L,-1);
            lua_pop(L,2);
        }
        std::stable_sort(rules.begin(),rules.end(),[&](int a,int b){return rank.at(a)<rank.at(b);});
        return scene::list(L,id,call,rules);
    }
    bool insert=k=="InsertStyleRule";
    if(lua_isnone(L,2))engineError(L,"Argument 1 missing or nil");
    if(!insert && !lua_istable(L,2))engineError(L,"Expected table argument, got %s",luaL_typename(L,2));
    int count=insert?1:lua_objlen(L,2);
    if(count>1024)stop(s,"style rules budget",L);
    int priority=insert && !lua_isnoneornil(L,3)?rigQuery::numberArg(L,3):0;
    std::vector<int> entries;
    std::set<int> membership;
    for(int i=0;i<count;i++){
        if(!insert)lua_rawgeti(L,2,i+1);
        auto obj=object(L,insert?2:-1);
        bool exists=obj && s.tree.count(obj->id);
        if(!exists || s.classes.at(obj->id)!="StyleRule"){
            if(insert)engineError(L,"InsertStyleRule(): Expected StyleRule, got nil");
            if(!exists)engineError(L,"Unable to cast value to Object");
            engineError(L,"Expected StyleRule at index %d, got %s",i,s.classes.at(obj->id).c_str());
        }
        int next=obj->id;
        if(next==id)engineError(L,"Attempt to set %s as its own parent",s.tree.at(id).name.c_str());
        for(int p=id;p;p=s.tree.at(p).parent){
            if(++s.boundsWork>1000000)stop(s,"style nesting budget",L);
            if(p==next)engineError(L,"cyclic parenting");
        }
        if(s.tree.at(next).locked)lockedParent(L,next,id);
        membership.insert(next);entries.push_back(next);
        if(!insert)lua_pop(L,1);
    }
    studioValues::charge(L,(rules.size()+1)*(entries.size()+rules.size()+1));
    auto parent=[&](int child,int target){
        attach(L,child,target);
        lua_getref(L,s.tree.at(child).ref);
        if(target)lua_getref(L,s.tree.at(target).ref);else lua_pushlightuserdata(L,&nilMarker);
        property(L,object(L,-2),"Parent",-1);lua_pop(L,2);
    };
    if(!insert)for(int old:rules){
        if(!membership.count(old))parent(old,0);
        else s.unlistedRules.insert(old);
    }
    for(int r:entries){
        if(s.tree.at(r).parent!=id)parent(r,id);
        if(!insert || !lua_isnoneornil(L,3)){
            lua_getref(L,s.tree.at(r).ref);
            lua_pushinteger(L,priority++);property(L,object(L,-2),"Priority",-1);
            lua_pop(L,2);
        }
    }
    return scene::done(L,call);
}
int invoke(lua_State* L,int id,const string& cls,string_view k,const string& call){
    auto& s=session(L);
    if(cls=="AvatarEditorService"){
        string_view label=itemsDB[deviceValues::item(L,2,"AvatarAssetType")].name;
        if(label.size()>9 && label.substr(label.size()-9)=="Accessory")label.remove_suffix(9);
        else if(label!="Hat")label="Unknown";
        pushDefaultEnum(L,"AccessoryType",label);return scene::returned(L,call);
    }
    if(cls=="StarterPlayer"){
        if(k=="SetLoadCharacterLayeredClothing"){
            s.layeredClothing=deviceValues::item(L,2,"LoadCharacterLayeredClothing");
            return scene::done(L,call);
        }
        if(s.layeredClothing>=0)pushDefaultEnum(L,"LoadCharacterLayeredClothing",itemsDB[s.layeredClothing].name);
        else pushDefaultEnum(L,"LoadCharacterLayeredClothing","Default");
        return scene::returned(L,call);
    }
    if(cls=="AccessoryDescription" || cls=="MakeupDescription"){
        int desc=s.tree.at(id).parent;
        if(!desc || s.classes.at(desc)!="HumanoidDescription")
            engineError(L,"%s is not parented to a HumanoidDescription. Did you call ApplyDescription()?",cls.c_str());
        int human=s.tree.at(desc).parent;
        if(!human || s.classes.at(human)!="Humanoid")
            engineError(L,"%s is not parented to a Humanoid. Did you call ApplyDescription()?",cls=="MakeupDescription"?"MakeupDescription":"HumanoidDescription");
        if(cls=="MakeupDescription"){
            bool head=false;
            if(s.tree.at(human).parent)for(int i:childrenOf(s,s.tree.at(human).parent,false))
                if(localPart(s,i) && s.tree.at(i).name=="Head")head=true;
            if(!head)engineError(L,"MakeupDescription's humanoid does not have a Head. Is this Makeup Descriptor parented correctly?");
        }
        engineError(L,"Instance not found in the Humanoid. Check if you called ApplyDescription() on the server or client.");
    }
    if(cls=="PathfindingService")return path(L,call);
    if(cls=="ControllerPartSensor")engineError(L,"ControllerPartSensor:GetExtents is not enabled");
    if(cls=="FaceControls")engineError(L,"FaceControls:%s is not yet enabled",k.data());
    if(cls=="AnimationPlayer"){
        if(k=="GetParameter" || k=="SetParameter"){
            deviceValues::require(L,2);
            engineError(L,"AnimationPlayer:%s is not available yet!",k.data());
        }
        return scene::done(L,call);
    }
    if(cls=="HapticEffect")return haptic(L,id,k,call);
    if(cls=="CompositeValueCurve"){
        if(k=="GetComponentCurves")return scene::list(L,id,call,{});
        terrainGrid::number(L,2);
        lua_pushnil(L);return scene::returned(L,call);
    }
    if(cls=="DragDetector"){
        if(k=="RestartDrag")return scene::done(L,call);
        if(k=="GetReferenceFrame"){
            int ref=rigQuery::reference(L,id,"ReferenceInstance");
            if(ref && s.classes.at(ref)=="Model")return worldMethods::model(L,ref,"GetPivot",call);
            return pushEngine(L,referenceFrame(L,ref),call);
        }
        return rigQuery::drag(L,id,k,call);
    }
    return styles(L,id,k,call);
}
}
