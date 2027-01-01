// Methods which operate only on local values and the guest's instance tree.
namespace studioValues {
bool handles(string_view cls,string_view key){
    auto one=[&](std::initializer_list<string_view> names){
        return std::find(names.begin(),names.end(),key)!=names.end();
    };
    if(cls=="Workspace")return one({"PGSIsEnabled","GetNumAwakeParts","GetPhysicsThrottling","GetRealPhysicsFPS"});
    if(cls=="EncodingService")return one({"Base64Decode","Base64Encode"});
    if(cls=="MarkerCurve")return one({"InsertMarkerAtTime","GetMarkers","GetMarkerAtIndex","RemoveMarkerAtIndex"});
    if(cls=="StyleRule")return one({"GetDefaultPropertyTransition","GetProperties","GetProperty","GetPropertyTransitions",
        "SetDefaultPropertyTransition","SetProperties","SetProperty","SetPropertyTransition","SetPropertyTransitions"});
    if(cls=="CustomEvent")return one({"GetAttachedReceivers","SetValue"});
    if(cls=="CustomEventReceiver")return key=="GetCurrentValue";
    if(cls=="MaterialService")return one({"GetBaseMaterialOverride","GetMaterialVariant","SetBaseMaterialOverride","SetUse2022Materials"});
    if(cls=="ControlState")return one({"AddBoolField","AddCFrameField","AddInstanceField","AddIntField","AddNumberField",
        "AddUnitVector3Field","AddVector2Field","AddVector3Field","GetChangedState","GetState","GetReplicationWeight","HasField","SetField","UpdateFields"});
    if(cls=="GuiService")return one({"GetInspectMenuEnabled","SetInspectMenuEnabled","GetGameplayPausedNotificationEnabled",
        "SetGameplayPausedNotificationEnabled","GetEmotesMenuOpen","SetEmotesMenuOpen","IsTenFootInterface","GetInsetArea"});
    if(cls=="StarterGui")return one({"GetCore","SetCore","GetCoreGuiEnabled","SetCoreGuiEnabled"});
    return false;
}
void charge(lua_State* L,size_t n){
    auto& s=session(L);
    if(n>16*MiB-s.stateWork)stop(s,"local state budget",L);
    s.stateWork+=n;
}
void init(lua_State* L,Object* obj,string_view cls){
    auto set=[&](const char* field){property(L,obj,field,-1);lua_pop(L,1);};
    auto number=[&](const char* field,double v){lua_pushnumber(L,v);set(field);};
    auto none=[&](const char* field){lua_pushlightuserdata(L,&nilMarker);set(field);};
    auto blank=[&](const char* field){lua_pushliteral(L,"");set(field);};
    if(cls=="StyleLink" || cls=="StyleDerive"){
        none("StyleSheet");
        if(cls=="StyleDerive")number("Priority",0);
    }else if(cls=="StyleRule"){
        number("Priority",0);blank("Selector");blank("SelectorError");
    }else if(cls=="MaterialVariant"){
        pushDefaultEnum(L,"Material","Plastic");set("BaseMaterial");
        pushDefaultEnum(L,"MaterialPattern","Regular");set("MaterialPattern");
        pushDefaultEnum(L,"AlphaMode","Opaque");set("AlphaMode");
        for(auto name:{"ColorMap","MetalnessMap","RoughnessMap","NormalMap"})blank(name);
        number("StudsPerTile",10);number("EmissiveStrength",1);none("CustomPhysicalProperties");
        pushUI(L,{UiKind::Color,{1.,1.,1.}});set("EmissiveTint");
    }else if(cls=="CustomEventReceiver")none("Source");
    else if(cls=="ControlState")none("Owner");
    else if(cls=="MarkerCurve")number("Length",0);
}
int scalar(lua_State* L,const string& call,const Sources& inputs){
    emit(L,"call",call,-1,originMeta(inputs)+scalarMeta(L));rememberResult(L,call,true);return 1;
}
int marker(lua_State* L,int id,string_view op,const string& call,const Sources& inputs){
    auto& keys=session(L).markers[id];
    int n=int(keys.size());
    auto row=[&](int i){
        auto& [t,v]=keys[i];charge(L,64+v.size());
        lua_createtable(L,0,2);
        lua_pushnumber(L,t);lua_setfield(L,-2,"Time");
        lua_pushlstring(L,v.data(),v.size());lua_setfield(L,-2,"Value");
    };
    if(op=="GetMarkers" || op=="GetMarkerAtIndex"){
        if(op=="GetMarkers"){
            lua_createtable(L,n,0);
            for(int i=0;i<n;i++){row(i);lua_rawseti(L,-2,i+1);}
        }else{
            int i=luaL_checkinteger(L,2);
            if(i<1 || i>n)engineError(L,"MarkerCurve index is out of range");
            row(i-1);
        }
        resultTable(L,id,call,op=="GetMarkers"?"markers":"marker");return 1;
    }
    bool insert=op=="InsertMarkerAtTime";
    if(insert){
        auto t=storedCurveTime(curveNumber(L,2));
        if(lua_isnoneornil(L,3))engineError(L,"Argument 2 missing or nil");
        size_t size=0;
        const char* text=luaL_checklstring(L,3,&size);
        charge(L,size+64);
        auto it=std::lower_bound(keys.begin(),keys.end(),t,[](auto& entry,float v){return entry.first<v;});
        int index=int(it-keys.begin());
        bool add=it==keys.end() || it->first!=t;
        if(add){
            if(n>=4096)stop(session(L),"curve key budget",L);
            charge(L,(n-index)*sizeof(keys.front()));
            keys.insert(it,{t,string(text,size)});
        }else it->second.assign(text,size);
        lua_createtable(L,2,0);
        lua_pushboolean(L,add);lua_rawseti(L,-2,1);
        lua_pushinteger(L,index);lua_rawseti(L,-2,2);
    }else{
        int i=luaL_checkinteger(L,2),count=luaL_optinteger(L,3,1);
        if(i<1)engineError(L,"Invalid argument provided: startingIndex.");
        if(count<0)engineError(L,"Invalid argument provided: count.");
        int take=i<=n?std::min(n-i+1,count):0;
        if(take){
            charge(L,(n-i+1)*sizeof(keys.front()));
            keys.erase(keys.begin()+(i-1),keys.begin()+(i-1+take));
        }
        lua_pushinteger(L,take);
    }
    int result=lua_gettop(L);
    auto publish=[&](const string& meta){
        lua_pushvalue(L,result);
        if(insert)resultTable(L,id,call,"insertion",0,meta);
        else{emit(L,"call",call,-1,originMeta(inputs)+scalarMeta(L)+meta);rememberResult(L,call,true);}
        lua_pop(L,1);
    };
    if(int(keys.size())!=n){
        lua_pushinteger(L,int(keys.size()));property(L,object(L,1),"Length",-1);lua_pop(L,1);
        publishProperties(L,id,{"Length"},false,0,0,publish);
    }else publish({});
    return 1;
}
int enumIndex(lua_State* L,int i,string_view group){
    if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
    auto g=descriptorGroup(group);
    if(auto e=enumHandle(L,i);e && e->group==g && e->item>=0)return e->item;
    if(lua_type(L,i)==LUA_TSTRING){
        int item=itemIndex(g,bytes(L,i));
        if(item>=0)return item;
    }
    if(lua_type(L,i)==LUA_TNUMBER){
        auto& spec=typesDB[g];
        for(int j=spec.first;j<spec.first+spec.count;j++)if(itemsDB[j].value==lua_tonumber(L,i))return j;
    }
    luaL_error(L,"expected %s",string(group).c_str());
}
int materials(lua_State* L,int id,string_view op,const string& call,const Sources& inputs){
    if(op=="SetUse2022Materials")engineError(L,"MaterialService:SetUse2022Materials is not yet enabled");
    auto& s=session(L);
    auto index=enumIndex(L,2,"Material");
    auto name=itemsDB[index].name;
    if(op=="GetMaterialVariant"){
        luaL_checktype(L,3,LUA_TSTRING);
        auto wanted=bytes(L,3);
        std::vector<int> queue{id};
        int found=0;
        for(size_t i=0;i<queue.size() && !found;i++){
            auto& children=s.children[queue[i]];
            charge(L,16+16*children.size());
            for(auto it=children.rbegin();it!=children.rend();++it){
                int child=*it;
                queue.push_back(child);
                if(s.classes.at(child)!="MaterialVariant" || s.tree.at(child).name!=wanted)continue;
                lua_getref(L,s.tree.at(child).ref);
                lua_getref(L,object(L,-1)->fields);lua_rawgetfield(L,-1,"BaseMaterial");
                auto e=enumHandle(L,-1);
                if(e && e->item==index)found=child;
                lua_pop(L,3);
                if(found)break;
            }
        }
        if(found)lua_getref(L,s.tree.at(found).ref);else lua_pushnil(L);
        emit(L,"call",call+" -- modeled: "+show(L,-1));return 1;
    }
    if(name=="Neon" || name=="Air" || name=="Glass" || name=="ForceField" || name=="Water")
        engineError(L,"%s failed: Material '%s' is not supported.",string(op).c_str(),string(name).c_str());
    if(op=="SetBaseMaterialOverride"){
        luaL_checktype(L,3,LUA_TSTRING);auto text=bytes(L,3);
        charge(L,64+text.size());s.materialNames[index]=string(text);return scene::done(L,call);
    }
    if(s.materialNames.count(index))name=s.materialNames.at(index);
    lua_pushlstring(L,name.data(),name.size());return scalar(L,call,inputs);
}
// Keep the canonical dictionaries private. Never invoke guest __index or __iter.
int style(lua_State* L,int id,string_view op,const string& call,const Sources& inputs){
    bool transition=op.find("Transition")!=string_view::npos;
    bool fallback=op.find("Default")!=string_view::npos;
    bool many=op=="GetProperties" || op=="SetProperties" || op=="GetPropertyTransitions" || op=="SetPropertyTransitions";
    bool write=op.substr(0,3)=="Set";
    auto& ref=session(L).styles[id][transition?1:0];
    int argc=lua_gettop(L);
    if(!many && !fallback)luaL_checktype(L,2,LUA_TSTRING);
    if(write && many){
        luaL_checktype(L,2,LUA_TTABLE);
        if(lua_objlen(L,2)>0)engineError(L,"Unable to cast Array to Dictionary");
    }
    if(ref && !(write && many))lua_getref(L,ref);
    else lua_newtable(L);
    int table=lua_gettop(L);
    auto key=[&](){
        if(fallback)lua_pushliteral(L,"*");else lua_pushvalue(L,2);
    };
    if(!write){
        if(many){
            lua_clonetable(L,table);
            resultTable(L,id,call,transition?"transitions":"properties");
        }else{
            key();lua_rawget(L,table);scalar(L,call,inputs);
        }
        return 1;
    }
    auto accepted=[&](int i){
        if(lua_isnil(L,i))return true;
        if(transition){auto d=descriptor(L,i);return d && d->tween;}
        switch(lua_type(L,i)){
        case LUA_TBOOLEAN:case LUA_TNUMBER:case LUA_TSTRING:case LUA_TVECTOR:return true;
        default:return enumHandle(L,i) || descriptor(L,i) || vec(L,i) || uiValue(L,i) || engine(L,i) ||
            sequenceValue(L,i) || geometryValue(L,i) || shortVector(L,i);
        }
    };
    if(many){
        lua_pushnil(L);
        while(lua_next(L,2)){
            if(lua_type(L,-2)!=LUA_TSTRING)engineError(L,"Unable to cast Array to Dictionary");
            charge(L,96+lua_objlen(L,-2));
            if(accepted(-1)){lua_pushvalue(L,-2);lua_pushvalue(L,-2);lua_rawset(L,table);}
            lua_pop(L,1);
        }
    }else{
        int value=fallback?2:3;
        if(argc<value)engineError(L,"Argument %d missing or nil",value-1);
        charge(L,96+(fallback?1:lua_objlen(L,2)));
        if(accepted(value)){key();lua_pushvalue(L,value);lua_rawset(L,table);}
    }
    if(!ref || many){
        int old=ref;
        ref=lua_ref(L,table);
        if(old)lua_unref(L,old);
    }
    return scene::done(L,call);
}
void setSource(lua_State* L,int receiver){
    auto& s=session(L);
    int source=0;
    if(auto target=object(L,3);target && s.classes.count(target->id) && s.classes.at(target->id)=="CustomEvent")
        source=target->id;
    if(!source){lua_pushnil(L);lua_replace(L,3);}
    lua_getref(L,object(L,1)->fields);lua_rawgetfield(L,-1,"Source");
    auto previous=object(L,-1);
    int old=previous?previous->id:0;
    lua_pop(L,2);
    if(old==source)return;
    if(old){
        auto& list=s.receivers[old];
        charge(L,list.size()*sizeof(int));
        list.erase(std::remove(list.begin(),list.end(),receiver),list.end());
    }
    if(source)s.receivers[source].push_back(receiver);
}
int gui(lua_State* L,string_view cls,string_view op,const string& call,const Sources& inputs){
    auto& s=session(L);
    bool set=op.substr(0,3)=="Set";
    if(cls=="StarterGui"){
        if(op=="GetCore" || op=="SetCore"){
            luaL_checktype(L,2,LUA_TSTRING);
            if(set && bytes(L,2)=="SendNotification"){
                luaL_checktype(L,3,LUA_TTABLE);
                for(auto key:{"Title","Text"}){
                    lua_rawgetfield(L,3,key);
                    if(lua_type(L,-1)!=LUA_TSTRING)engineError(L,"SendNotification requires string %s",key);
                    lua_pop(L,1);
                }
                return scene::done(L,call+" -- simulated notification");
            }
            engineError(L,"%s: %s has not been registered by the CoreScripts",string(op).c_str(),lua_tostring(L,2));
        }
        int item=enumIndex(L,2,"CoreGuiType");
        bool all=itemsDB[item].name=="All";
        if(set){
            if(lua_isnoneornil(L,3))engineError(L,"Argument 2 missing or nil");
            auto& group=typesDB[descriptorGroup("CoreGuiType")];
            for(int j=group.first;j<group.first+group.count;j++){
                if((!all && j!=item) || itemsDB[j].name=="All")continue;
                if(lua_toboolean(L,3))s.hiddenGui.erase(j);else s.hiddenGui.insert(j);
            }
            return scene::done(L,call);
        }
        lua_pushboolean(L,all?s.hiddenGui.empty():!s.hiddenGui.count(item));
    }else if(op=="GetInsetArea"){
        auto kind=itemsDB[enumIndex(L,2,"ScreenInsets")].name;
        auto input=camera::currentInput(s);
        double w=s.clientStartup?1:1280,h=s.clientStartup?1:720,top=0,bottom=0;
        if(input){
            w=input->width;h=input->height;
            if(kind=="CoreUISafeInsets"){top=input->top;bottom=input->bottom;}
        }
        return pushUI(L,{UiKind::Rect,{0,top,w,h-bottom}},namedValue(L,call,"inset"));
    }else if(op=="IsTenFootInterface")lua_pushboolean(L,false);
    else{
        auto& v=op.substr(3)=="InspectMenuEnabled"?s.inspectMenu:
            op.substr(3)=="EmotesMenuOpen"?s.emotesMenu:s.pausedNotification;
        if(set){
            if(lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
            v=lua_toboolean(L,2);return scene::done(L,call);
        }
        lua_pushboolean(L,v);
    }
    return scalar(L,call,inputs);
}
int invoke(lua_State* L,int id,string_view cls,string_view op,const string& call,const Sources& inputs){
    auto& s=session(L);
    if(cls=="Workspace"){
        // Headless simulation has no physics frames or awake bodies.
        if(op=="PGSIsEnabled")lua_pushboolean(L,true);
        else lua_pushnumber(L,op=="GetPhysicsThrottling"?100:0);
        return scalar(L,call,inputs);
    }
    if(cls=="EncodingService")return base64::invoke(L,op=="Base64Encode",call,inputs);
    if(cls=="MarkerCurve")return marker(L,id,op,call,inputs);
    if(cls=="StyleRule")return style(L,id,op,call,inputs);
    if(cls=="MaterialService")return materials(L,id,op,call,inputs);
    if(cls=="GuiService" || cls=="StarterGui")return gui(L,cls,op,call,inputs);
    if(cls=="ControlState"){
        // Blank Studio places have this feature disabled. No replicated input.
        if(op=="GetReplicationWeight"){lua_pushnumber(L,0);return scalar(L,call,inputs);}
        if(op=="GetState" || op=="GetChangedState"){
            lua_newtable(L);resultTable(L,id,call,"state");return 1;
        }
        if(op=="HasField")engineError(L,"ControlState.HasField is not enabled");
        engineError(L,"ControlState is not enabled");
    }
    if(op=="GetAttachedReceivers")return scene::list(L,id,call,s.receivers[id]);
    if(op=="SetValue"){
        s.eventValues[id]=std::clamp(float(luaL_checknumber(L,2)),0.f,1.f);
        return scene::done(L,call);
    }
    lua_getref(L,object(L,1)->fields);lua_rawgetfield(L,-1,"Source");
    auto source=object(L,-1);
    lua_pushnumber(L,source?s.eventValues[source->id]:0.f);
    return scalar(L,call,inputs);
}
}
