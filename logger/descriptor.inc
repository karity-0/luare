// Value-only descriptors. Family names are strings; no font or asset is loaded.
struct FontEntry { string_view legacy,family,weight,style,cached; };
constexpr FontEntry fontCatalog[]={
    {"Legacy","rbxasset://fonts/families/LegacyArial.json","Regular","Normal","rbxasset://fonts/Arimo-Regular.ttf"},
    {"Arial","rbxasset://fonts/families/Arial.json","Regular","Normal","rbxasset://fonts/Arimo-Regular.ttf"},
    {"ArialBold","rbxasset://fonts/families/Arial.json","Bold","Normal","rbxasset://fonts/Arimo-Bold.ttf"},
    {"SourceSans","rbxasset://fonts/families/SourceSansPro.json","Regular","Normal","rbxasset://fonts/SourceSansPro-Regular.ttf"},
    {"SourceSansBold","rbxasset://fonts/families/SourceSansPro.json","Bold","Normal","rbxasset://fonts/SourceSansPro-Bold.ttf"},
    {"SourceSansLight","rbxasset://fonts/families/SourceSansPro.json","Light","Normal","rbxasset://fonts/SourceSansPro-Light.ttf"},
    {"SourceSansItalic","rbxasset://fonts/families/SourceSansPro.json","Regular","Italic","rbxasset://fonts/SourceSansPro-It.ttf"},
    {"Bodoni","rbxasset://fonts/families/AccanthisADFStd.json","Regular","Normal","rbxasset://fonts/AccanthisADFStd-Regular.otf"},
    {"Garamond","rbxasset://fonts/families/Guru.json","Regular","Normal","rbxasset://fonts/Guru-Regular.otf"},
    {"Cartoon","rbxasset://fonts/families/ComicNeueAngular.json","Regular","Normal","rbxasset://fonts/ComicNeue-Angular-Bold.ttf"},
    {"Code","rbxasset://fonts/families/Inconsolata.json","Regular","Normal","rbxasset://fonts/Inconsolata-Regular.ttf"},
    {"Highway","rbxasset://fonts/families/HighwayGothic.json","Regular","Normal","rbxasset://fonts/HWYGOTH.ttf"},
    {"SciFi","rbxasset://fonts/families/Zekton.json","Regular","Normal","rbxasset://fonts/zekton_rg.ttf"},
    {"Arcade","rbxasset://fonts/families/PressStart2P.json","Regular","Normal","rbxasset://fonts/PressStart2P-Regular.ttf"},
    {"Fantasy","rbxasset://fonts/families/Balthazar.json","Regular","Normal","rbxasset://fonts/Balthazar-Regular.ttf"},
    {"Antique","rbxasset://fonts/families/RomanAntique.json","Regular","Normal","rbxasset://fonts/RomanAntique.otf"},
    {"SourceSansSemibold","rbxasset://fonts/families/SourceSansPro.json","SemiBold","Normal","rbxasset://fonts/SourceSansPro-Semibold.ttf"},
    {"Gotham","rbxasset://fonts/families/GothamSSm.json","Regular","Normal","rbxasset://fonts/Montserrat-Regular.ttf"},
    {"GothamMedium","rbxasset://fonts/families/GothamSSm.json","Medium","Normal","rbxasset://fonts/Montserrat-Medium.ttf"},
    {"GothamBold","rbxasset://fonts/families/GothamSSm.json","Bold","Normal","rbxasset://fonts/Montserrat-Bold.ttf"},
    {"GothamBlack","rbxasset://fonts/families/GothamSSm.json","Heavy","Normal","rbxasset://fonts/Montserrat-Black.ttf"},
    {"AmaticSC","rbxasset://fonts/families/AmaticSC.json","Regular","Normal","rbxasset://fonts/AmaticSC-Regular.ttf"},
    {"Bangers","rbxasset://fonts/families/Bangers.json","Regular","Normal","rbxasset://fonts/Bangers-Regular.ttf"},
    {"Creepster","rbxasset://fonts/families/Creepster.json","Regular","Normal","rbxasset://fonts/Creepster-Regular.ttf"},
    {"DenkOne","rbxasset://fonts/families/DenkOne.json","Regular","Normal","rbxasset://fonts/DenkOne-Regular.ttf"},
    {"Fondamento","rbxasset://fonts/families/Fondamento.json","Regular","Normal","rbxasset://fonts/Fondamento-Regular.ttf"},
    {"FredokaOne","rbxasset://fonts/families/FredokaOne.json","Regular","Normal","rbxasset://fonts/FredokaOne-Regular.ttf"},
    {"GrenzeGotisch","rbxasset://fonts/families/GrenzeGotisch.json","Regular","Normal","rbxasset://fonts/GrenzeGotisch-Regular.ttf"},
    {"IndieFlower","rbxasset://fonts/families/IndieFlower.json","Regular","Normal","rbxasset://fonts/IndieFlower-Regular.ttf"},
    {"JosefinSans","rbxasset://fonts/families/JosefinSans.json","Regular","Normal","rbxasset://fonts/JosefinSans-Regular.ttf"},
    {"Jura","rbxasset://fonts/families/Jura.json","Regular","Normal","rbxasset://fonts/Jura-Regular.ttf"},
    {"Kalam","rbxasset://fonts/families/Kalam.json","Regular","Normal","rbxasset://fonts/Kalam-Regular.ttf"},
    {"LuckiestGuy","rbxasset://fonts/families/LuckiestGuy.json","Regular","Normal","rbxasset://fonts/LuckiestGuy-Regular.ttf"},
    {"Merriweather","rbxasset://fonts/families/Merriweather.json","Regular","Normal","rbxasset://fonts/Merriweather-Regular.ttf"},
    {"Michroma","rbxasset://fonts/families/Michroma.json","Regular","Normal","rbxasset://fonts/Michroma-Regular.ttf"},
    {"Nunito","rbxasset://fonts/families/Nunito.json","Regular","Normal","rbxasset://fonts/Nunito-Regular.ttf"},
    {"Oswald","rbxasset://fonts/families/Oswald.json","Regular","Normal","rbxasset://fonts/Oswald-Regular.ttf"},
    {"PatrickHand","rbxasset://fonts/families/PatrickHand.json","Regular","Normal","rbxasset://fonts/PatrickHand-Regular.ttf"},
    {"PermanentMarker","rbxasset://fonts/families/PermanentMarker.json","Regular","Normal","rbxasset://fonts/PermanentMarker-Regular.ttf"},
    {"Roboto","rbxasset://fonts/families/Roboto.json","Regular","Normal","rbxasset://fonts/Roboto-Regular.ttf"},
    {"RobotoCondensed","rbxasset://fonts/families/RobotoCondensed.json","Regular","Normal","rbxasset://fonts/RobotoCondensed-Regular.ttf"},
    {"RobotoMono","rbxasset://fonts/families/RobotoMono.json","Regular","Normal","rbxasset://fonts/RobotoMono-Regular.ttf"},
    {"Sarpanch","rbxasset://fonts/families/Sarpanch.json","Regular","Normal","rbxasset://fonts/Sarpanch-Regular.ttf"},
    {"SpecialElite","rbxasset://fonts/families/SpecialElite.json","Regular","Normal","rbxasset://fonts/SpecialElite-Regular.ttf"},
    {"TitilliumWeb","rbxasset://fonts/families/TitilliumWeb.json","Regular","Normal","rbxasset://fonts/TitilliumWeb-Regular.ttf"},
    {"Ubuntu","rbxasset://fonts/families/Ubuntu.json","Regular","Normal","rbxasset://fonts/Ubuntu-Regular.ttf"},
    {"BuilderSans","rbxasset://fonts/families/BuilderSans.json","Regular","Normal","rbxasset://fonts/BuilderSans-Regular.otf"},
    {"BuilderSansMedium","rbxasset://fonts/families/BuilderSans.json","Medium","Normal","rbxasset://fonts/BuilderSans-Medium.otf"},
    {"BuilderSansBold","rbxasset://fonts/families/BuilderSans.json","Bold","Normal","rbxasset://fonts/BuilderSans-Bold.otf"},
    {"BuilderSansExtraBold","rbxasset://fonts/families/BuilderSans.json","ExtraBold","Normal","rbxasset://fonts/BuilderSans-ExtraBold.otf"},
    {"Arimo","rbxasset://fonts/families/Arimo.json","Regular","Normal","rbxasset://fonts/Arimo-Regular.ttf"},
    {"ArimoBold","rbxasset://fonts/families/Arimo.json","Bold","Normal","rbxasset://fonts/Arimo-Bold.ttf"},
};
void pushDescriptor(lua_State* L,Descriptor d){
    *static_cast<Descriptor*>(lua_newuserdatatagged(L,sizeof d,48))=d;
    luaL_getmetatable(L,"KarityDescriptor");
    lua_setmetatable(L,-2);
}
int descriptorGroup(string_view group){
    auto info=catalog(typesDB,group);
    return info?int(info-typesDB):-1;
}
int descriptorEnum(lua_State* L,int index,string_view group,string_view fallback){
    int g=descriptorGroup(group);
    if(index>lua_gettop(L)){
        int item=itemIndex(g,fallback);
        if(item<0)luaL_error(L,"invalid enum default");
        return item;
    }
    auto e=enumHandle(L,index);
    if(!e || e->group!=g || e->item<0)luaL_error(L,"invalid enum argument");
    return e->item;
}
int fontFamily(lua_State* L,string_view text){
    auto& s=session(L);
    if(text.size()>4096 || (s.fontBytes+=text.size()+32)>MiB)stop(s,"font family budget",L);
    s.fontFamilies.emplace_back(text);
    return int(s.fontFamilies.size()-1);
}
Descriptor oldFont(lua_State* L,string_view key){
    for(auto& f:fontCatalog)if(f.legacy==key){
        Descriptor d;
        d.family=fontFamily(L,f.family);
        if(!f.cached.empty())d.cache=fontFamily(L,f.cached);
        d.first=itemIndex(descriptorGroup("FontWeight"),f.weight);
        d.second=itemIndex(descriptorGroup("FontStyle"),f.style);
        if(d.first<0 || d.second<0)luaL_error(L,"unsupported font enumeration");
        return d;
    }
    if(key=="Unknown")luaL_error(L,"Enum.Font.Unknown can't be passed to Font.fromEnum");
    luaL_error(L,"unknown font");
}
void fontEnum(lua_State* L,Descriptor d){
    auto& family=session(L).fontFamilies.at(d.family);
    for(auto& f:fontCatalog)if(f.family==family && f.weight==itemsDB[d.first].name && f.style==itemsDB[d.second].name){
        pushDefaultEnum(L,"Font",f.legacy);
        return;
    }
    pushDefaultEnum(L,"Font","Unknown");
}
int descriptorNew(lua_State* L){
    string fn(lua_tostring(L,lua_upvalueindex(1)));
    Descriptor d;
    int n=lua_gettop(L);
    auto expr=fn+"("+arguments(L,1)+")";
    if(fn=="TweenInfo.new"){
        d.tween=true;
        auto num=[&](int i,double def){
            if(i>n)return def;
            luaL_checktype(L,i,LUA_TNUMBER);
            return lua_tonumber(L,i);
        };
        d.duration=float(num(1,1));
        d.first=descriptorEnum(L,2,"EasingStyle","Quad");
        d.second=descriptorEnum(L,3,"EasingDirection","Out");
        double repeat=std::trunc(num(4,0));
        if(!(repeat>=INT32_MIN && repeat<=INT32_MAX))luaL_error(L,"invalid repeat count");
        d.repeat=int(repeat);
        if(n>=5){luaL_checktype(L,5,LUA_TBOOLEAN);d.reverse=lua_toboolean(L,5);}
        d.delay=float(num(6,0));
    }else if(fn=="Font.fromEnum"){
        luaL_checkany(L,1);
        d=oldFont(L,itemsDB[descriptorEnum(L,1,"Font","Unknown")].name);
    }else{
        string family;
        if(fn=="Font.fromId"){
            double id=std::trunc(luaL_checknumber(L,1));
            if(!(id>0 && id<=9007199254740991.))luaL_error(L,"invalid font id");
            family="rbxassetid://"+std::to_string(static_cast<long long>(id));
        }else{
            if(!lua_isstring(L,1))luaL_error(L,"expected family");
            family=string(bytes(L,1));
            if(fn=="Font.fromName")family="rbxasset://fonts/families/"+family+".json";
        }
        d.first=descriptorEnum(L,2,"FontWeight","Regular");
        d.second=descriptorEnum(L,3,"FontStyle","Normal");
        d.family=fontFamily(L,family);
    }
    d.name=namedValue(L,expr,d.tween?"tweenInfo":"font");
    pushDescriptor(L,d);
    return 1;
}
int descriptorRead(lua_State* L){
    auto d=*descriptor(L,1);
    auto k=bytes(L,2);
    if(d.tween){
        if(k=="Time")lua_pushnumber(L,d.duration);
        else if(k=="DelayTime")lua_pushnumber(L,d.delay);
        else if(k=="RepeatCount")lua_pushinteger(L,d.repeat);
        else if(k=="Reverses")lua_pushboolean(L,d.reverse);
        else if(k=="EasingStyle")pushEnum(L,descriptorGroup("EasingStyle"),d.first);
        else if(k=="EasingDirection")pushEnum(L,descriptorGroup("EasingDirection"),d.second);
        else luaL_error(L,"unknown TweenInfo member");
    }else{
        if(k=="Family"){
            auto& f=session(L).fontFamilies.at(d.family);
            lua_pushlstring(L,f.data(),f.size());
        }else if(k=="Weight")pushEnum(L,descriptorGroup("FontWeight"),d.first);
        else if(k=="Style")pushEnum(L,descriptorGroup("FontStyle"),d.second);
        else if(k=="Bold")lua_pushboolean(L,itemsDB[d.first].value>=600);
        else luaL_error(L,"unknown Font member");
    }
    return 1;
}
int descriptorWrite(lua_State* L){
    auto d=descriptor(L,1);
    if(d->tween)luaL_error(L,"TweenInfo is read-only");
    auto k=bytes(L,2);
    if(k=="Family"){
        luaL_checktype(L,3,LUA_TSTRING);
        d->family=fontFamily(L,bytes(L,3));
    }else if(k=="Weight")d->first=descriptorEnum(L,3,"FontWeight","Regular");
    else if(k=="Style")d->second=descriptorEnum(L,3,"FontStyle","Normal");
    else if(k=="Bold"){
        luaL_checktype(L,3,LUA_TBOOLEAN);
        bool bold=lua_toboolean(L,3);
        if(bold || itemsDB[d->first].value>=600)
            d->first=itemIndex(descriptorGroup("FontWeight"),bold?"Bold":"Regular");
    }else luaL_error(L,"unknown Font member");
    d->cache=-1;
    emit(L,"write",show(L,1)+"."+string(k)+" = "+show(L,3));
    return 0;
}
int descriptorEqual(lua_State* L){
    auto a=descriptor(L,1),b=descriptor(L,2);
    bool same=a && b && a->tween==b->tween && a->first==b->first && a->second==b->second;
    if(same){
        if(a->tween)same=a->duration==b->duration && a->delay==b->delay && a->repeat==b->repeat && a->reverse==b->reverse;
        else same=session(L).fontFamilies.at(a->family)==session(L).fontFamilies.at(b->family);
    }
    lua_pushboolean(L,same);
    return 1;
}
int descriptorString(lua_State* L){
    auto d=descriptor(L,1);
    string first(itemsDB[d->first].name),second(itemsDB[d->second].name);
    if(d->tween){
        char text[240];
        std::snprintf(text,sizeof text,"Time:%g DelayTime:%g RepeatCount:%d Reverses:%s EasingDirection:%s EasingStyle:%s",
            d->duration,d->delay,d->repeat,d->reverse?"True":"False",second.c_str(),first.c_str());
        lua_pushstring(L,text);
    }else{
        auto text="Font { Family = "+session(L).fontFamilies.at(d->family)+", Weight = "+first+", Style = "+second+" }";
        lua_pushlstring(L,text.data(),text.size());
    }
    return 1;
}
// A value descriptor only. No plugins or windows are created.
int dockNew(lua_State* L){
    DockInfo d;
    const int n=lua_gettop(L), group=descriptorGroup("InitialDockState");
    d.state=itemIndex(group,"Right");
    if(n){
        d.state=-1;
        if(auto e=enumHandle(L,1);e && e->group==group)d.state=e->item;
        if(lua_type(L,1)==LUA_TNUMBER){
            double v=std::trunc(lua_tonumber(L,1));
            const auto& t=typesDB[group];
            for(int j=t.first;j<t.first+t.count;++j)
                if(itemsDB[j].value==v){d.state=j;break;}
        }
        if(d.state<0)luaL_error(L,"DockWidgetPluginGuiInfo.new first argument expects InitialDockState input");
    }
    if(n>=2 && !lua_isboolean(L,2))
        luaL_error(L,"DockWidgetPluginGuiInfo.new second arg should be a boolean for InitialEnabled.");
    if(n>=3 && !lua_isboolean(L,3))
        luaL_error(L,"DockWidgetPluginGuiInfo.new third arg should be a boolean for InitialEnabledShouldOverrideRestore.");
    d.enabled=n>=2 && lua_toboolean(L,2);
    d.overrideRestore=n>=3 && lua_toboolean(L,3);
    constexpr const char* ord[]={"fourth","fifth","sixth","seventh"};
    constexpr const char* key[]={"FloatingXSize","FloatingYSize","MinWidth","MinHeight"};
    for(int i=0;i<4 && i+4<=n;++i){
        if(lua_type(L,i+4)!=LUA_TNUMBER)
            luaL_error(L,"DockWidgetPluginGuiInfo.new %s argument expects an int for %s.",ord[i],key[i]);
        double v=std::trunc(lua_tonumber(L,i+4));
        d.size[i]=v>=INT32_MIN && v<=INT32_MAX?static_cast<int32_t>(v):INT32_MIN;
    }
    d.name=namedValue(L,"DockWidgetPluginGuiInfo.new("+arguments(L,1)+")","dockInfo");
    *static_cast<DockInfo*>(lua_newuserdatatagged(L,sizeof d,51))=d;
    luaL_getmetatable(L,"KarityDockInfo");
    lua_setmetatable(L,-2);
    return 1;
}
int dockEqual(lua_State* L){
    auto a=dockInfo(L,1),b=dockInfo(L,2);
    lua_pushboolean(L,a && b && a->state==b->state && a->enabled==b->enabled &&
        a->overrideRestore==b->overrideRestore && a->size==b->size);
    return 1;
}
int dockString(lua_State* L){
    auto d=dockInfo(L,1);
    if(!d)luaL_error(L,"expected DockWidgetPluginGuiInfo");
    auto text="InitialDockState:"+string(itemsDB[d->state].name)+
        " InitialEnabled:"+std::to_string(d->enabled)+
        " InitialEnabledShouldOverrideRestore:"+std::to_string(d->overrideRestore)+
        " FloatingXSize:"+std::to_string(d->size[0])+" FloatingYSize:"+std::to_string(d->size[1])+
        " MinWidth:"+std::to_string(d->size[2])+" MinHeight:"+std::to_string(d->size[3]);
    lua_pushlstring(L,text.data(),text.size());
    return 1;
}
int dockMember(lua_State* L){
    auto key=luaL_checkstring(L,2);
    if(lua_gettop(L)==2)luaL_error(L,"'%s' is not a valid member of DockWidgetPluginGuiInfo",key);
    luaL_error(L,"%s is not a valid member of DockWidgetPluginGuiInfo",key);
}
void prepareDescriptors(lua_State* L){
    luaL_newmetatable(L,"KarityDockInfo");
    lua_pushcfunction(L,dockString,"__tostring");lua_setfield(L,-2,"__tostring");
    bindValueSlot(L,"__index",dockMember);
    lua_pushcfunction(L,dockMember,"__newindex");lua_setfield(L,-2,"__newindex");
    lua_pushcfunction(L,dockEqual,"__eq");lua_setfield(L,-2,"__eq");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    lua_newtable(L);
    lua_pushcfunction(L,dockNew,"new");
    session(L).builtinNames.emplace(lua_topointer(L,-1),"DockWidgetPluginGuiInfo.new");
    lua_setfield(L,-2,"new");
    lua_setreadonly(L,-1,true);
    lua_setglobal(L,"DockWidgetPluginGuiInfo");
    luaL_newmetatable(L,"KarityDescriptor");
    for(auto [key,fn]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",descriptorRead},{"__newindex",descriptorWrite},{"__eq",descriptorEqual},{"__tostring",descriptorString}}){
        bindValueSlot(L,key,fn);
    }
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    for(string lib:{"Font","TweenInfo"}){
        lua_newtable(L);
        for(auto key:{"new","fromName","fromEnum","fromId"}){
            string fn=lib+"."+key;
            lua_pushlstring(L,fn.data(),fn.size());
            lua_pushcclosure(L,descriptorNew,key,1);
            session(L).builtinNames.emplace(lua_topointer(L,-1),fn);
            lua_setfield(L,-2,key);
            if(lib=="TweenInfo")break;
        }
        lua_setreadonly(L,-1,true);
        lua_setglobal(L,lib.c_str());
    }
}
