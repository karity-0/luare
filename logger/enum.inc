// Data-only catalog. No service implementation or network access is loaded.
struct ClassEntry { string_view name,parent; bool service,notCreatable; };
struct EnumAlias {int group; string_view name; int item;};
struct EnumEntry { string_view name; int value; };
struct EnumType { string_view name; int first,count; };
struct PropertyType { string_view name,type; };
struct PropertyRule { string_view name,type; bool readOnly; };
struct MethodSecurity {string_view name; const char* capability;};
struct PropertyGate {string_view name,owner;const char* read;const char* write;};
#include "api_data.inc"

template<class T,size_t N> const T* catalog(const T (&entries)[N],string_view key){
    auto it=std::lower_bound(entries,entries+N,key,[](const T& a,string_view n){return a.name<n;});
    return it!=entries+N && it->name==key?it:nullptr;
}
bool isClass(const string& cls,string_view query){
    if(query=="Instance")return !testObject(cls) && cls!="EditableMesh" && cls!="EditableImage" && cls!="Logger" && cls!="VirtualInput";
    if(query==cls)return true;
    string_view next=cls;
    for(int depth=0;depth<64;depth++){
        const auto* e=catalog(classesDB,next);
        if(!e || e->parent.empty())return false;
        if(e->parent==query)return true;
        next=e->parent;
    }
    return false;
}
const PropertyGate* propertyGate(const string& cls,string_view key){
    auto it=std::lower_bound(std::begin(propertyGates),std::end(propertyGates),key,
        [](const PropertyGate& rule,string_view name){return rule.name<name;});
    for(;it!=std::end(propertyGates) && it->name==key;++it)
        if(isClass(cls,it->owner))return it;
    return nullptr;
}
void checkPropertyAccess(lua_State* L,const string& cls,string_view key,bool writing=false){
    auto gate=propertyGate(cls,key);
    if(!gate)return;
    const char* required=gate->read ? gate->read : (writing ? gate->write : nullptr);
    if(required)engineError(L,"The current thread cannot %s '%s' (lacking capability %s)",
                            writing?"write":"read",gate->name.data(),required);
}
// Present in the catalog, unavailable via the local DataModel.
bool unavailableService(string_view name){
    return name=="LiveSyncService" || name=="ExplorerServiceVisibilityService" || name=="PluginService" ||
        name=="WebSocketService" || name=="LanguageService" || name=="RomarkService";
}
bool editOnlyService(string_view name){
    return name=="BranchService" || name=="DebuggerManager" || name=="PluginDebugService" || name=="StudioDeviceSimulatorService";
}
bool serviceName(string_view name){
    if(unavailableService(name))return false;
    auto type=catalog(classesDB,name);
    return type && type->service;
}
constexpr int EnumTag=46;
struct EnumHandle {int group,item;};
EnumHandle* enumHandle(lua_State* L,int i){
    return static_cast<EnumHandle*>(lua_touserdatatagged(L,i,EnumTag));
}
string enumLabel(EnumHandle value){
    if(value.group<0)return "Enum";
    string result="Enum."+string(typesDB[value.group].name);
    if(value.item>=0){
        auto name=itemsDB[value.item].name;
        result+=identifier(name)?"."+string(name):"["+quote(name)+"]";
    }
    return result;
}
int pushEnum(lua_State* L,int group=-1,int item=-1){
    auto& refs=session(L).enumRefs;
    int index=item>=0?item+1:-group-2;
    auto it=refs.find(index);
    if(it!=refs.end())lua_getref(L,it->second);
    else{
        *static_cast<EnumHandle*>(lua_newuserdatatagged(L,sizeof(EnumHandle),EnumTag))={group,item};
        luaL_getmetatable(L,"KarityEnum");
        lua_setmetatable(L,-2);
        refs.emplace(index,lua_ref(L,-1));
    }
    return 1;
}
int itemIndex(int group,string_view name){
    auto& t=typesDB[group];
    for(int i=t.first;i<t.first+t.count;i++)if(itemsDB[i].name==name)return i;
    for(auto& alias:aliasesDB)if(alias.group==group && alias.name==name)return alias.item;
    return -1;
}
void pushDefaultEnum(lua_State* L,string_view group,string_view name){
    auto type=catalog(typesDB,group);
    if(!type)luaL_error(L,"unknown enum");
    int g=int(type-typesDB),i=itemIndex(g,name);
    if(i<0)luaL_error(L,"unknown enum item");
    pushEnum(L,g,i);
}
struct GuiTransparency {
    const char* name;
    float initial;
    bool clamp;
};
constexpr GuiTransparency guiTransparency[]={
    {"BackgroundTransparency",0,false},
    {"TextTransparency",0,false},
    {"TextStrokeTransparency",1,false},
    {"ImageTransparency",0,true},
    {"ScrollBarImageTransparency",0,true},
    {"GroupTransparency",0,true},
    {"Transparency",0,false},
};
bool appliesToGui(const string& cls,const GuiTransparency& item){
    if(string_view(item.name)=="Transparency")return cls=="UIStroke";
    return catalog(propertyTypes,cls+"."+item.name)!=nullptr;
}
const char* propertyInputType(lua_State* L,int index){
    if(auto item=enumHandle(L,index))return item->item>=0?"EnumItem":"Enum";
    if(auto name=uiType(L,index))return name;
    if(auto name=engineType(L,index))return name;
    if(auto v=vec(L,index))return v->dims==2?"Vector2":"Vector3";
    if(auto obj=object(L,index);obj && session(L).tree.count(obj->id))return "Instance";
    return luaL_typename(L,index);
}
// Convert only concrete values. A simulated call result may still have the
// declared type at runtime. Never invoke a guest tostring metamethod.
void scalarProperty(lua_State* L,const string& cls,string_view field,string_view type){
    if(auto obj=object(L,3);obj && !session(L).classes.count(obj->id) &&
       !session(L).randoms.count(obj->id) && !session(L).signals.count(obj->id) &&
       !session(L).connections.count(obj->id))return;
    if(type=="string" || type=="ContentId"){
        if(!lua_isstring(L,3))
            engineError(L,"Unable to assign property %s. %s expected, got %s",
                        string(field).c_str(),type.data(),propertyInputType(L,3));
        size_t len=0;
        const char* s=lua_tolstring(L,3,&len);
        auto end=string_view(s,len).find(char(0));
        if(end!=string_view::npos){lua_pushlstring(L,s,end);lua_replace(L,3);}
    }else if(type=="float" || type=="double" || type=="int" || type=="int64"){
        double n=lua_tonumber(L,3);
        if(field=="Volume" && (cls=="AudioPlayer" || cls=="Sound" || cls=="SoundGroup" || cls=="AudioFader"))
            n=std::clamp(n,0.,10.);
        lua_pushnumber(L,n);lua_replace(L,3);
    }
}
// Convert before storing, comparing or notifying observers. Keep the
// original assignment in the trace and never call guest conversion methods.
void convertProperty(lua_State* L,const string& cls,string_view field,bool local){
    if(cls.size()+1+field.size()>longestProperty || cls.find('.')!=string::npos ||
       field.find('.')!=string_view::npos)return;
    auto prop=catalog(propertyTypes,cls+"."+string(field));
    if(!prop)return;
    auto type=prop->type;
    if(type=="float"){
        if(local){
            for(auto& item:guiTransparency){
                if(field!=item.name || !appliesToGui(cls,item))continue;
                if(auto obj=object(L,3);obj && !session(L).classes.count(obj->id))return;
                double n=lua_tonumber(L,3);
                if(item.clamp)n=std::clamp(n,0.,1.);
                if(std::abs(n)>std::numeric_limits<float>::max())n=std::copysign(std::numeric_limits<double>::infinity(),n);
                lua_pushnumber(L,float(n));
                lua_replace(L,3);
                return;
            }
        }
        if(lua_type(L,3)==LUA_TNUMBER){
            double n=lua_tonumber(L,3);
            if(std::abs(n)>std::numeric_limits<float>::max())n=std::copysign(std::numeric_limits<double>::infinity(),n);
            lua_pushnumber(L,float(n));
            lua_replace(L,3);
        }
        return;
    }
    // Other primitives already went through scalarProperty in the setter.
    if(!local || type=="string" || type=="bool" || type=="double" || type=="int" || type=="int64")return;
    // A simulated external result may still be a valid value at runtime.
    if(auto obj=object(L,3);obj && !session(L).classes.count(obj->id) &&
       !session(L).randoms.count(obj->id) && !session(L).signals.count(obj->id) &&
       !session(L).connections.count(obj->id))return;
    if(type.substr(0,5)=="Enum."){
        auto group=catalog(typesDB,type.substr(5));
        if(!group)luaL_error(L,"unknown property enum");
        int g=int(group-typesDB);
        if(auto e=enumHandle(L,3);e && e->group==g && e->item>=0)return;
        int item=-1;
        if(lua_type(L,3)==LUA_TSTRING)item=itemIndex(g,bytes(L,3));
        if(lua_type(L,3)==LUA_TNUMBER){
            double value=lua_tonumber(L,3);
            for(int i=group->first;i<group->first+group->count;i++)
                if(value==itemsDB[i].value){item=i;break;}
        }
        if(item<0)luaL_error(L,"expected %s",type.data());
        pushEnum(L,g,item);
        lua_replace(L,3);
        return;
    }
    const char* actual=uiType(L,3);
    if(!actual)actual=engineType(L,3);
    if(!actual)if(auto v=vec(L,3))actual=v->dims==2?"Vector2":"Vector3";
    if(!actual || type!=actual)
        engineError(L,"Unable to assign property %s. %s expected, got %s",string(field).c_str(),
                    type=="CFrame"?"CoordinateFrame":type.data(),actual?actual:luaL_typename(L,3));
}
bool supportsEnumMethod(EnumHandle e,string_view key){
    if(e.group<0)return key=="GetEnums";
    if(e.item>=0)return key=="IsA";
    return key=="GetEnumItems" || key=="FromValue" || key=="FromName";
}
int invokeEnum(lua_State* L,EnumHandle e,string_view fn);
int extractedEnum(lua_State* L){
    auto receiver=lua_gettop(L)?enumHandle(L,1):nullptr;
    auto name=bytes(L,lua_upvalueindex(1));
    if(!receiver || !supportsEnumMethod(*receiver,name))luaL_error(L,"invalid enum receiver");
    return invokeEnum(L,*receiver,name);
}
EnumHandle checkedEnum(lua_State* L){
    auto value=lua_gettop(L)?enumHandle(L,1):nullptr;
    if(!value)luaL_error(L,"expected enum receiver");
    return *value;
}
int enumIndex(lua_State* L){
    auto e=checkedEnum(L);
    if(lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected enum name");
    string_view key(lua_tostring(L,2));
    if(e.group<0){
        auto type=catalog(typesDB,key);
        if(type)return pushEnum(L,int(type-typesDB));
    }else if(e.item<0){
        int i=itemIndex(e.group,key);
        if(i>=0)return pushEnum(L,e.group,i);
    }else{
        auto& item=itemsDB[e.item];
        if(key=="EnumType")return pushEnum(L,e.group);
        if(key=="Name"){lua_pushlstring(L,item.name.data(),item.name.size());return 1;}
        if(key=="Value"){lua_pushinteger(L,item.value);return 1;}
    }
    if(supportsEnumMethod(e,key)){
        lua_pushlstring(L,key.data(),key.size());
        labelMethod(L,extractedEnum,1,enumLabel(e)+"."+string(key));
        return 1;
    }
    string label=enumLabel(e)+"["+displayString(L,2,96)+"]";
    luaL_error(L,"unknown enum member %s",label.c_str());
}
int invokeEnum(lua_State* L,EnumHandle e,string_view fn){
    if(e.group<0 && fn=="GetEnums"){
        lua_createtable(L,int(std::size(typesDB)),0);
        for(int i=0;i<int(std::size(typesDB));i++){pushEnum(L,i);lua_rawseti(L,-2,i+1);}
        resultTable(L,0,"Enum:GetEnums()","enums");
        return 1;
    }
    if(e.group>=0 && e.item<0){
        auto& t=typesDB[e.group];
        if(fn=="GetEnumItems"){
            lua_createtable(L,t.count,0);
            for(int i=0;i<t.count;i++){pushEnum(L,e.group,t.first+i);lua_rawseti(L,-2,i+1);}
            resultTable(L,0,enumLabel(e)+":GetEnumItems()","items");
            return 1;
        }
        if(fn=="FromName" || fn=="FromValue"){
            int index=-1;
            if(fn=="FromName"){
                if(lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected name");
                index=itemIndex(e.group,lua_tostring(L,2));
            }else{
                luaL_checktype(L,2,LUA_TNUMBER);
                int value=luaL_checkinteger(L,2);
                for(int i=t.first;i<t.first+t.count;i++)if(itemsDB[i].value==value){index=i;break;}
            }
            if(index<0){lua_pushnil(L);return 1;}
            return pushEnum(L,e.group,index);
        }
    }
    if(e.item>=0 && fn=="IsA"){
        luaL_checktype(L,2,LUA_TSTRING);
        lua_pushboolean(L,typesDB[e.group].name==lua_tostring(L,2));
        return 1;
    }
    luaL_error(L,"unknown enum method");
}
int enumString(lua_State* L){
    auto e=checkedEnum(L);
    string name=e.item>=0?enumLabel(e):e.group<0?"Enums":string(typesDB[e.group].name);
    lua_pushlstring(L,name.data(),name.size());return 1;
}

// NormalId pairs 0/3, 1/4 and 2/5 are the two directions of X, Y and Z.
// Store one bit per axis or face, independent of argument order and duplicates.
constexpr const char* geometryFaces[]={"Right","Top","Back","Left","Bottom","Front"};
constexpr const char* geometryAxes[]={"X","Y","Z"};
string geometryBits(const GeometryValue& g,bool expression){
    bool axes=g.kind==GeometryKind::Axes;
    string text;
    for(int i=0;i<(axes?3:6);++i){
        if(!(g.mask&(1<<i)))continue;
        if(!text.empty())text+=", ";
        if(expression)text+=axes?"Enum.Axis.":"Enum.NormalId.";
        text+=axes?geometryAxes[i]:geometryFaces[i];
    }
    return text;
}
int createGeometry(lua_State* L){
    GeometryValue g{GeometryKind(lua_tointeger(L,lua_upvalueindex(1)))};
    auto& s=session(L);
    Sources inputs;
    string arguments;
    if(g.kind==GeometryKind::Region){
        for(int i=0;i<2;++i){
            if(i<lua_gettop(L)){
                auto v=shortVector(L,i+1);
                if(!v || v->dims!=3)luaL_error(L,"expected Vector3int16");
                g.bounds[i]=*v;
            }
            auto& v=g.bounds[i];
            s.collectValue(v.nameIndex,inputs);
            if(i)arguments+=", ";
            arguments+=v.nameIndex?s.valueNames.at(v.nameIndex-1):v.literal();
        }
    }else{
        for(int i=1;i<=lua_gettop(L);++i){
            auto e=enumHandle(L,i);
            if(!e || e->item<0)continue;
            bool axes=g.kind==GeometryKind::Axes;
            auto group=typesDB[e->group].name;
            if(group!="NormalId" && !(axes && group=="Axis"))
                luaL_error(L,"invalid enum item for %s",g.type());
            int id=itemsDB[e->item].value;
            g.mask|=1<<(axes?id%3:id);
        }
        arguments=geometryBits(g,true);
    }
    auto name=fresh(s,g.kind==GeometryKind::Region?"region":g.kind==GeometryKind::Axes?"axes":"faces");
    emit(L,"call","local "+name+" = "+g.type()+".new("+arguments+")",-1,originMeta(inputs));
    s.valueNames.push_back(name);
    g.name=int(s.valueNames.size());
    s.valueOrigins[g.name]=s.events;
    *static_cast<GeometryValue*>(lua_newuserdatatagged(L,sizeof(g),52))=g;
    luaL_getmetatable(L,"KarityGeometry");
    lua_setmetatable(L,-2);
    return 1;
}
int geometryIndex(lua_State* L){
    auto g=geometryValue(L,1);
    if(!g || lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected geometry field");
    auto key=bytes(L,2);
    if(g->kind==GeometryKind::Region){
        if(key!="Min" && key!="Max")luaL_error(L,"unsupported Region3int16 field");
        return pushShortVector(L,g->bounds[key=="Max"]);
    }
    bool axes=g->kind==GeometryKind::Axes;
    for(int i=0;i<6;++i){
        if(key==geometryFaces[i] || (axes && i<3 && key==geometryAxes[i])){
            lua_pushboolean(L,(g->mask&(1<<(axes?i%3:i)))!=0);
            return 1;
        }
    }
    luaL_error(L,"unsupported %s field",g->type());
}
int geometryEqual(lua_State* L){
    auto a=geometryValue(L,1),b=geometryValue(L,2);
    bool equal=a && b && a->kind==b->kind && a->mask==b->mask;
    if(equal && a->kind==GeometryKind::Region){
        for(int i=0;i<2;++i){
            auto first=a->bounds[i].v;
            equal=equal && std::equal(first,first+3,b->bounds[i].v);
        }
    }
    lua_pushboolean(L,equal);
    return 1;
}
int geometryString(lua_State* L){
    auto g=geometryValue(L,1);
    if(!g)luaL_error(L,"expected geometry value");
    string text=g->kind==GeometryKind::Region?
        g->bounds[0].components()+"; "+g->bounds[1].components():geometryBits(*g,false);
    lua_pushlstring(L,text.data(),text.size());
    return 1;
}
void prepareGeometry(lua_State* L){
    luaL_newmetatable(L,"KarityGeometry");
    bindValueSlot(L,"__index",geometryIndex);
    lua_pushcfunction(L,geometryEqual,"__eq");lua_setfield(L,-2,"__eq");
    lua_pushcfunction(L,geometryString,"__tostring");lua_setfield(L,-2,"__tostring");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);
    lua_pop(L,1);
    for(auto kind:{GeometryKind::Faces,GeometryKind::Axes,GeometryKind::Region}){
        lua_newtable(L);
        lua_pushinteger(L,int(kind));
        lua_pushcclosure(L,createGeometry,"new",1);
        lua_setfield(L,-2,"new");
        lua_setreadonly(L,-1,true);
        lua_setglobal(L,GeometryValue{kind}.type());
    }
}
void prepareEnums(lua_State* L){
    luaL_newmetatable(L,"KarityEnum");
    bindValueSlot(L,"__index",enumIndex);
    lua_pushcfunction(L,enumString,"__tostring");lua_setfield(L,-2,"__tostring");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    pushEnum(L);lua_setglobal(L,"Enum");
}

const char* enumTypeName(lua_State* L,int i){
    auto e=enumHandle(L,i);
    return !e?nullptr:e->group<0?"Enums":e->item<0?"Enum":"EnumItem";
}
template<bool axis> int vectorFromEnum(lua_State* L){
    auto e=enumHandle(L,1);
    const char* group=axis?"Axis":"NormalId";
    if(!e || e->item<0 || typesDB[e->group].name!=group)luaL_error(L,"expected Enum.%s",group);
    auto key=itemsDB[e->item].name;
    Vec v{3,{}};
    int i=(key=="X" || key=="Right" || key=="Left")?0:
          (key=="Y" || key=="Top" || key=="Bottom")?1:2;
    v.v[i]=(key=="Left" || key=="Bottom" || key=="Front")?-1:1;
    auto& s=session(L);
    auto name=fresh(s,"vector");
    emit(L,"call","local "+name+" = Vector3.From"+group+"("+enumLabel(*e)+")");
    s.valueNames.push_back(name);
    s.valueOrigins[int(s.valueNames.size())]=s.events;
    pushVec(L,v,int(s.valueNames.size()));
    return 1;
}
