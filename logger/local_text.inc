// Data-only localization tables. Translators follow later edits to the source table.
namespace localText {
bool handles(string_view cls,string_view key){
    if(cls=="LocalizationService")return key=="GetTranslatorForLocaleAsync" || key=="GetTranslatorForPlayer" ||
        key=="GetTranslatorForPlayerAsync" || key=="GetCountryRegionForPlayerAsync";
    if(cls=="Translator")return key=="Translate" || key=="FormatByKey";
    if(cls=="HumanoidDescription")return key=="GetAccessories" || key=="SetAccessories" || key=="GetEmotes" || key=="SetEmotes" ||
        key=="AddEmote" || key=="RemoveEmote" || key=="GetEquippedEmotes" || key=="SetEquippedEmotes";
    if(cls!="LocalizationTable")return false;
    for(auto name:{"GetEntries","SetEntries","GetContents","SetContents","GetString","GetTranslator",
        "RemoveKey","RemoveTargetLocale","SetEntry","SetEntryContext","SetEntryExample","SetEntryKey",
        "SetEntrySource","SetEntryValue","RemoveEntry","RemoveEntryValue"})if(key==name)return true;
    return false;
}
void charge(lua_State* L,size_t n,TextResource* resource=nullptr){
    auto& s=session(L);
    if(n>16*MiB-s.textWork)stop(s,"local text budget",L);
    s.textWork+=n;
    if(resource)resource->cost+=n;
}
string input(lua_State* L,int i,TextResource* target=nullptr){
    luaL_checktype(L,i,LUA_TSTRING);
    auto b=bytes(L,i);
    charge(L,b.size()+64,target);
    return string(b);
}
string locale(string id){
    for(char& c:id)if(c>='A' && c<='Z')c=char(c+32);
    return id;
}
int scalar(lua_State* L,const string& call,const string& value){
    lua_pushlstring(L,value.data(),value.size());
    emit(L,"call",call,-1,scalarMeta(L));rememberResult(L,call,true);
    return 1;
}
// Accessory descriptors store ids and transforms, not live assets.
constexpr const char* accessoryFields[]={"","HatAccessory","HairAccessory","FaceAccessory","NeckAccessory",
    "ShouldersAccessory","FrontAccessory","BackAccessory","WaistAccessory"};
int rigidIndex(string_view field){
    for(int i=1;i<=8;++i)if(field==accessoryFields[i])return i;
    return 0;
}
void sortGear(std::vector<AccessoryRecord>& a){
    std::stable_sort(a.begin(),a.end(),[](const auto& x,const auto& y){
        if(x.layered!=y.layered)return !x.layered;
        return x.layered?x.order<y.order:x.kind<y.kind;
    });
}
string rigidList(const TextResource& obj,int kind){
    string out;
    for(auto& item:obj.gear)if(!item.layered && item.kind==kind){
        if(!out.empty())out+=',';
        out+=std::to_string(item.asset);
    }
    return out;
}
void setRigid(lua_State* L,int id,int kind){
    auto& obj=session(L).textResources[id];
    auto text=input(L,3,&obj);
    charge(L,obj.gear.size()*sizeof(AccessoryRecord));
    std::vector<AccessoryRecord> next;
    std::set<long long> seen;
    for(auto& r:obj.gear)if(r.layered || r.kind!=kind){next.push_back(r);seen.insert(r.asset);}
    string_view rest=text;
    while(!rest.empty()){
        auto end=rest.find(',');
        auto piece=rest.substr(0,end);
        while(!piece.empty() && piece.front()==' ')piece.remove_prefix(1);
        while(!piece.empty() && piece.back()==' ')piece.remove_suffix(1);
        long long asset=0;
        auto result=std::from_chars(piece.data(),piece.data()+piece.size(),asset);
        if(result.ec==std::errc{} && result.ptr==piece.data()+piece.size() && asset>0 && seen.insert(asset).second){
            charge(L,sizeof(AccessoryRecord),&obj);
            AccessoryRecord record;
            record.asset=asset;record.kind=kind;
            next.push_back(record);
        }
        if(end==string_view::npos)break;
        rest.remove_prefix(end+1);
    }
    sortGear(next);obj.gear.swap(next);
    auto value=rigidList(obj,kind);
    lua_pushlstring(L,value.data(),value.size());lua_replace(L,3);
}
int accessories(lua_State* L,int id,bool write,const string& call,TextResource& obj){
    int index=write?3:2;
    if(lua_isnoneornil(L,index))engineError(L,"Argument %d missing or nil",index-1);
    bool include=lua_toboolean(L,index);
    int group=descriptorGroup("AccessoryType");
    auto& spec=typesDB[group];
    charge(L,obj.gear.size()*sizeof(AccessoryRecord));
    if(!write){
        int count=0;
        lua_newtable(L);
        for(auto& r:obj.gear){
            if(!include && !r.layered)continue;
            lua_newtable(L);
            lua_pushnumber(L,double(r.asset));lua_setfield(L,-2,"AssetId");
            lua_pushboolean(L,r.layered);lua_setfield(L,-2,"IsLayered");
            for(int i=spec.first;i<spec.first+spec.count;i++)if(itemsDB[i].value==r.kind){
                pushEnum(L,group,i);lua_setfield(L,-2,"AccessoryType");break;
            }
            if(r.layered){
                lua_pushinteger(L,r.order);lua_setfield(L,-2,"Order");
                lua_pushnumber(L,r.puff);lua_setfield(L,-2,"Puffiness");
            }
            pushVec(L,asVec(r.scale));lua_setfield(L,-2,"Scale");
            pushVec(L,asVec(r.rotation));lua_setfield(L,-2,"Rotation");
            pushVec(L,asVec(r.position));lua_setfield(L,-2,"Position");
            lua_rawseti(L,-2,++count);
        }
        resultTable(L,id,call,"accessories");return 1;
    }
    luaL_checktype(L,2,LUA_TTABLE);
    std::map<long long,const AccessoryRecord*> before;
    std::vector<AccessoryRecord> next;
    std::set<long long> seen;
    for(auto& r:obj.gear){
        before[r.asset]=&r;
        if(!include && !r.layered){next.push_back(r);seen.insert(r.asset);}
    }
    for(int i=1,n=lua_objlen(L,2);i<=n;i++){
        charge(L,sizeof(AccessoryRecord),&obj);
        lua_rawgeti(L,2,i);
        if(!lua_istable(L,-1)){lua_pop(L,1);continue;}
        int row=lua_gettop(L);
        lua_rawgetfield(L,row,"AssetId");double asset=lua_tonumber(L,-1);lua_pop(L,1);
        lua_rawgetfield(L,row,"AccessoryType");auto e=enumHandle(L,-1);
        int kind=e && e->group==group && e->item>=0?itemsDB[e->item].value:0;lua_pop(L,1);
        lua_rawgetfield(L,row,"Order");bool layered=lua_isnumber(L,-1);
        int order=lua_tointeger(L,-1);lua_pop(L,1);
        if(!(asset>=1 && asset<9223372036854775808.) || !kind || (!layered && (!include || kind>8)) ||
           !seen.insert(static_cast<long long>(asset)).second){lua_pop(L,1);continue;}
        AccessoryRecord r;
        r.asset=static_cast<long long>(asset);r.kind=kind;r.order=order;r.layered=layered;
        if(before.count(r.asset)){
            auto& prev=*before.at(r.asset);
            r.scale=prev.scale;r.rotation=prev.rotation;r.position=prev.position;
        }
        lua_rawgetfield(L,row,"Puffiness");if(lua_isnumber(L,-1))r.puff=float(lua_tonumber(L,-1));lua_pop(L,1);
        auto read=[&](const char* name,V3& v){
            lua_rawgetfield(L,row,name);
            if(!lua_isnil(L,-1))v=readV(L,-1);
            lua_pop(L,1);
        };
        read("Scale",r.scale);read("Position",r.position);read("Rotation",r.rotation);
        next.push_back(r);
        lua_pop(L,1);
    }
    sortGear(next);obj.gear.swap(next);
    if(include)for(int i=1;i<=8;i++){
        auto list=rigidList(obj,i);
        lua_pushlstring(L,list.data(),list.size());
        property(L,object(L,1),accessoryFields[i],-1);lua_pop(L,1);
    }
    return scene::done(L,call);
}
int emote(lua_State* L,int id,string_view op,const string& call,TextResource& obj){
    auto number=[&](int i){
        double x=luaL_checknumber(L,i);
        if(!std::isfinite(x))luaL_error(L,"expected finite emote id");
        charge(L,64,&obj);return std::round(x);
    };
    if(op=="AddEmote" || op=="RemoveEmote"){
        auto key=input(L,2,&obj);
        if(op=="RemoveEmote")obj.emotes.erase(key);
        else{double v=number(3);obj.emotes[key].insert(v);}
    }else if(op=="SetEmotes"){
        luaL_checktype(L,2,LUA_TTABLE);
        decltype(obj.emotes) pending;
        lua_pushnil(L);
        while(lua_next(L,2)){
            string key=input(L,-2,&obj);
            luaL_checktype(L,-1,LUA_TTABLE);
            auto n=lua_objlen(L,-1);
            for(int i=1;i<=n;i++){
                lua_rawgeti(L,-1,i);auto v=number(-1);pending[key].insert(v);lua_pop(L,1);
            }
            lua_pop(L,1);
        }
        obj.emotes.swap(pending);
    }else if(op=="SetEquippedEmotes"){
        luaL_checktype(L,2,LUA_TTABLE);
        decltype(obj.slots) pending;
        for(int i=1,n=lua_objlen(L,2);i<=n;i++){
            lua_rawgeti(L,2,i);
            if(lua_istable(L,-1)){
                lua_rawgetfield(L,-1,"Slot");int slot=luaL_checkinteger(L,-1);lua_pop(L,1);
                lua_rawgetfield(L,-1,"Name");pending[slot]=input(L,-1,&obj);lua_pop(L,1);
            }else pending[i]=input(L,-1,&obj);
            lua_pop(L,1);
        }
        obj.slots.swap(pending);
    }else{
        charge(L,obj.cost);
        lua_newtable(L);
        if(op=="GetEmotes"){
            for(auto& [name,list]:obj.emotes){
                lua_pushlstring(L,name.data(),name.size());lua_newtable(L);
                int index=0;
                for(double v:list){lua_pushnumber(L,v);lua_rawseti(L,-2,++index);}
                lua_rawset(L,-3);
            }
        }else{
            int index=0;
            for(auto& [slot,name]:obj.slots){
                lua_newtable(L);
                lua_pushinteger(L,slot);lua_setfield(L,-2,"Slot");
                lua_pushlstring(L,name.data(),name.size());lua_setfield(L,-2,"Name");
                lua_rawseti(L,-2,++index);
            }
        }
        resultTable(L,id,call,"emotes");return 1;
    }
    return scene::done(L,call);
}
string serialize(lua_State* L,const std::vector<LocaleRow>& rows){
    ServiceJson writer{L,{},{}};
    writer.add("[");
    bool first=true;
    for(auto& r:rows){
        if(!first)writer.add(",");
        first=false;
        writer.add("{");
        auto field=[&](const char* name,const string& value){
            if(value.empty())return;
            writer.quoted(name);writer.add(":");writer.quoted(value);writer.add(",");
        };
        field("key",r.key);field("context",r.context);field("examples",r.example);field("source",r.source);
        writer.add("\"values\":{");
        bool comma=false;
        for(auto& [key,val]:r.values){
            if(comma)writer.add(",");
            comma=true;
            writer.quoted(key);writer.add(":");writer.quoted(val);
        }
        writer.add("}}");
    }
    writer.add("]");return writer.out;
}
void readRows(lua_State* L,TextResource& obj,bool json){
    if(json){
        luaL_checktype(L,2,LUA_TSTRING);
        auto text=bytes(L,2);
        if(text.find_first_not_of(" \r\t\n")==string_view::npos || text[text.find_first_not_of(" \r\t\n")]!='[')
            engineError(L,"JSON parse error: Invalid value.");
        ServiceReader reader{L,text};reader.parse();
    }else lua_pushvalue(L,2);
    int array=lua_gettop(L);
    luaL_checktype(L,array,LUA_TTABLE);
    std::vector<LocaleRow> rows;
    std::set<std::pair<string,string>> tuples;
    std::set<string> keys;
    for(int i=1,n=lua_objlen(L,array);i<=n;++i){
        charge(L,256,&obj);
        lua_rawgeti(L,array,i);
        if(!lua_istable(L,-1))engineError(L,"Entry at index %d was not a table.",i);
        auto field=[&](const char* name,const char* raw){
            lua_rawgetfield(L,-1,json?raw:name);
            string v=lua_isnil(L,-1)?string():input(L,-1,&obj);
            lua_pop(L,1);return v;
        };
        LocaleRow r{field("Key","key"),field("Source","source"),field("Context","context"),field("Example","example"),{}};
        if(r.key.empty() && r.source.empty())engineError(L,"Entry at index %d had invalid Key/Source/Context: Cannot create entry with empty source text and no key.",i);
        if(!(r.key.empty()?tuples.emplace(r.source,r.context).second:keys.insert(r.key).second))
            engineError(L,"Entry at index %d has the same (key) or (key,source,context) tuple as another entry. key: \"%s\", source: \"%s\", context: \"%s\"",i,r.key.c_str(),r.source.c_str(),r.context.c_str());
        lua_rawgetfield(L,-1,json?"values":"Values");
        if(!lua_istable(L,-1))engineError(L,"Entry at index %d had was missing \"Values\".",i);
        lua_pushnil(L);
        while(lua_next(L,-2)){
            auto key=locale(input(L,-2,&obj));
            auto value=input(L,-1,&obj);
            if(!value.empty())r.values[key]=std::move(value);
            lua_pop(L,1);
        }
        lua_pop(L,2);
        rows.push_back(std::move(r));
    }
    lua_pop(L,1);
    obj.rows.swap(rows);
}
void pushEntries(lua_State* L,const TextResource& obj){
    lua_newtable(L);
    int i=0;
    for(auto& r:obj.rows){
        lua_newtable(L);
        auto put=[&](const char* field,const string& text){
            lua_pushlstring(L,text.data(),text.size());lua_setfield(L,-2,field);
        };
        put("Key",r.key);put("Source",r.source);put("Context",r.context);put("Example",r.example);
        lua_newtable(L);
        for(auto& [k,v]:r.values){
            lua_pushlstring(L,k.data(),k.size());lua_pushlstring(L,v.data(),v.size());lua_rawset(L,-3);
        }
        lua_setfield(L,-2,"Values");
        lua_rawseti(L,-2,++i);
    }
}
int entries(lua_State* L,int id,const string& call,const TextResource& obj){
    pushEntries(L,obj);
    resultTable(L,id,call,"entries");return 1;
}
int tables(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="GetCorescriptLocalizations")return scene::list(L,id,call,{});
    auto target=object(L,2);
    if(!target && !lua_isnoneornil(L,2))engineError(L,"Unable to cast value to Object");
    lua_newtable(L);
    const int out=lua_gettop(L);
    int n=0;
    auto append=[&](int k){
        charge(L,64+s.textResources[k].cost);
        pushEntries(L,s.textResources.at(k));
        lua_rawseti(L,out,++n);
    };
    if(target && s.tree.count(target->id)){
        int fields=worldMethods::fieldTable(L,target->id);
        lua_getfield(L,fields,"RootLocalizationTable");
        auto root=object(L,-1);
        if(root && s.tree.count(root->id) && s.classes.at(root->id)=="LocalizationTable"){
            append(root->id);
        }
        lua_pop(L,2);
    }
    for(int child:scene::matching(L,id,"LocalizationTable"))append(child);
    lua_newtable(L);lua_rawseti(L,-2,++n);
    resultTable(L,id,call,"translations");return 1;
}

string numeric(double n,string_view mode,string_view language){
    char buf[380];
    auto r=std::to_chars(buf,buf+sizeof buf,n,std::chars_format::fixed,mode=="int"?0:2);
    if(r.ec!=std::errc{})return {};
    string s(buf,r.ptr);
    if(mode=="num"){
        auto dot=s.find('.');
        if(dot!=string::npos){
            bool decimalComma=language=="fr" || language=="de" || language=="es";
            if(decimalComma)s[dot]=',';
            for(int j=int(dot)-3;j>(s.front()=='-'?1:0);j-=3)
                s.insert(j,language=="fr"?" ":decimalComma?".":",");
        }
    }
    return s;
}
string format(lua_State* L,const string& pattern,string_view language){
    string out;
    size_t at=0;
    while(at<pattern.size()){
        auto pos=pattern.find('{',at);
        if(pos==string::npos){out.append(pattern,at);break;}
        auto end=pattern.find('}',pos+1);
        if(end==string::npos){out.append(pattern,at);break;}
        out.append(pattern,at,pos-at);
        at=end+1;
        string token=pattern.substr(pos+1,end-pos-1);
        auto sep=token.find(':');
        auto key=token.substr(0,sep);
        auto mode=sep==string::npos?string():token.substr(sep+1);
        if(!lua_istable(L,3))engineError(L,"Found parameter token, but had no parameters");
        int index=0;
        auto parsed=std::from_chars(key.data(),key.data()+key.size(),index);
        if(parsed.ec==std::errc{} && parsed.ptr==key.data()+key.size())lua_rawgeti(L,3,index);
        else{lua_pushlstring(L,key.data(),key.size());lua_rawget(L,3);}
        if(lua_isnil(L,-1))engineError(L,"Parameter name \"%s\" not found in table",key.c_str());
        if(lua_type(L,-1)==LUA_TNUMBER)out+=numeric(lua_tonumber(L,-1),mode,language);
        else if(lua_isboolean(L,-1))out+=lua_toboolean(L,-1)?"1":"0";
        else out+=input(L,-1);
        lua_pop(L,1);
        if(out.size()>MiB)luaL_error(L,"formatted string too large");
    }
    return out;
}
int serviceTranslator(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    string loc;
    if(op=="GetTranslatorForLocaleAsync"){
        loc=locale(instanceStringArg(L,2));
        charge(L,loc.size()+128);
    }else{
        if(lua_isnil(L,2) && op=="GetTranslatorForPlayer")engineError(L,"Player cannot be nil");
        if(lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
        auto arg=object(L,2);
        if(!arg || !s.tree.count(arg->id))engineError(L,"Unable to cast value to Object");
        int player=arg->id;
        if(op=="GetTranslatorForPlayerAsync")
            engineError(L,"Publishing the game is required to use GetTranslatorForPlayerAsync API.");
        if(s.classes.at(player)!="Player")engineError(L,"Instance was not a player");
        if(op=="GetCountryRegionForPlayerAsync")engineError(L,"Country or region is unavailable offline");
        int f=worldMethods::fieldTable(L,player);
        lua_getfield(L,f,"LocaleId");
        loc=lua_type(L,-1)==LUA_TSTRING?locale(string(bytes(L,-1))):"en-us";
        lua_pop(L,2);
    }
    auto label=makeObject(L,{},"translator");
    auto result=object(L,-1);
    instance(L,result,"Translator");localInstance(L,result);
    auto& tr=s.textResources[result->id];
    tr.tableId=id;tr.locale=loc;
    lua_pushlstring(L,loc.data(),loc.size());property(L,result,"LocaleId",-1);lua_pop(L,1);
    emit(L,"call","local "+label+" = "+call);
    s.producers[result->id]=s.events;return 1;
}
int translate(lua_State* L,const TextResource& tr,string_view op,const string& call){
    auto& s=session(L);
    std::vector<int> tables;
    if(s.classes.at(tr.tableId)=="LocalizationService"){
        if(op=="Translate" && object(L,2) && s.tree.count(object(L,2)->id)){
            int f=worldMethods::fieldTable(L,object(L,2)->id);
            lua_getfield(L,f,"RootLocalizationTable");
            auto root=object(L,-1);
            if(root && s.tree.count(root->id) && s.classes.at(root->id)=="LocalizationTable")tables.push_back(root->id);
            lua_pop(L,2);
        }
        for(int child:scene::matching(L,tr.tableId,"LocalizationTable"))tables.push_back(child);
    }else tables.push_back(tr.tableId);
    bool keyed=op=="FormatByKey";
    if(!keyed)scene::instanceArg(L,2,"Instance");
    auto key=input(L,keyed?2:3);
    const auto lang=tr.locale.substr(0,tr.locale.find('-'));
    for(int table:tables){
        auto& obj=s.textResources[table];
        charge(L,obj.cost+64);
        for(auto& r:obj.rows){
            if(key!=(keyed?r.key:r.source))continue;
            auto it=r.values.find(tr.locale);
            if(it==r.values.end())it=r.values.find(lang);
            string value=it==r.values.end()?string():it->second;
            if(value.empty() && obj.locale.substr(0,obj.locale.find('-'))==lang)value=r.source;
            if(!value.empty())return scalar(L,call,keyed?format(L,value,lang):value);
        }
    }
    if(keyed)engineError(L,"Key %s not found for locale %s",key.c_str(),tr.locale.c_str());
    return scalar(L,call,key);
}
int invoke(lua_State* L,int id,string_view cls,string_view op,const string& call){
    auto& s=session(L);
    auto& obj=s.textResources[id];
    if(cls=="LocalizationService")return serviceTranslator(L,id,op,call);
    if(op=="GetAccessories" || op=="SetAccessories")return accessories(L,id,op=="SetAccessories",call,obj);
    if(cls=="HumanoidDescription")return emote(L,id,op,call,obj);
    if(cls=="Translator"){
        if(!obj.tableId)engineError(L,"Translator has no source table");
        return translate(L,obj,op,call);
    }
    auto& rows=obj.rows;
    if(op=="GetTranslator"){
        auto loc=locale(input(L,2));
        auto label=makeObject(L,{},"translator");
        auto result=object(L,-1);
        instance(L,result,"Translator");localInstance(L,result);
        auto& tr=s.textResources[result->id];
        tr.tableId=id;tr.locale=loc;
        lua_pushlstring(L,loc.data(),loc.size());property(L,result,"LocaleId",-1);lua_pop(L,1);
        emit(L,"call","local "+label+" = "+call);
        s.producers[result->id]=s.events;return 1;
    }
    if(op=="SetContents" || op=="SetEntries"){
        readRows(L,obj,op=="SetContents");
        return scene::done(L,call);
    }
    charge(L,obj.cost);
    if(op=="GetEntries")return entries(L,id,call,obj);
    if(op=="GetContents")return scalar(L,call,serialize(L,rows));
    if(op=="GetString"){
        auto loc=locale(input(L,2)),key=input(L,3);
        for(auto& r:rows)if(r.key==key){
            auto value=r.values.find(loc);
            if(value==r.values.end())engineError(L,"LocalizationTable entry with key \"%s\" does not contain locale \"%s\"",key.c_str(),loc.c_str());
            return scalar(L,call,value->second);
        }
        engineError(L,"LocalizationTable does not contain key \"%s\"",key.c_str());
    }
    if(op=="RemoveTargetLocale"){
        auto loc=locale(input(L,2));
        for(auto& r:rows)r.values.erase(loc);
        return scene::done(L,call);
    }
    bool shortKey=op=="SetEntry" || op=="RemoveKey";
    auto key=input(L,2,&obj);
    string source,context;
    if(!shortKey){source=input(L,3,&obj);context=input(L,4,&obj);}
    auto match=[&](const LocaleRow& r){
        return r.key==key && (!key.empty() || (r.source==source && r.context==context));
    };
    auto it=std::find_if(rows.begin(),rows.end(),match);
    if(op=="RemoveKey" || op=="RemoveEntry"){
        if(it!=rows.end())rows.erase(it);
        return scene::done(L,call);
    }
    if(op=="RemoveEntryValue"){
        auto loc=locale(input(L,5));
        if(it!=rows.end())it->values.erase(loc);
        return scene::done(L,call);
    }
    bool add=it==rows.end();
    LocaleRow next=add?LocaleRow{key,source,context,{}, {}}:*it;
    if(op=="SetEntry" || op=="SetEntryValue"){
        auto loc=locale(input(L,shortKey?3:5,&obj));
        auto text=input(L,shortKey?4:6,&obj);
        if(add && shortKey && bytes(L,3)==obj.locale)next.source=text;
        if(text.empty())next.values.erase(loc);
        else next.values[loc]=std::move(text);
    }else{
        auto arg=input(L,5,&obj);
        if(op=="SetEntryContext")next.context=arg;
        if(op=="SetEntryExample")next.example=arg;
        if(op=="SetEntryKey"){
            for(auto other=rows.begin();other!=rows.end();++other)
                if(other!=it && !arg.empty() && other->key==arg)engineError(L,"Duplicate key");
            next.key=arg;
        }
        if(op=="SetEntrySource")next.source=arg;
    }
    if(next.key.empty() && next.source.empty())engineError(L,"Cannot create entry with empty source text and no key.");
    if(add){charge(L,256,&obj);rows.push_back(std::move(next));}
    else *it=std::move(next);
    return scene::done(L,call);
}
}
