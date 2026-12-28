// Local lighting and terrain palette. Voxel data lives in terrain_grid.inc.
namespace environmentValues {
bool handles(string_view cls,string_view op){
    if(cls=="Lighting")return op=="GetMinutesAfterMidnight" || op=="getMinutesAfterMidnight" ||
        op=="SetMinutesAfterMidnight" || op=="setMinutesAfterMidnight" ||
        op=="GetSunDirection" || op=="GetMoonDirection" || op=="GetMoonPhase";
    if(cls=="Terrain")return op=="CellCenterToWorld" || op=="CellCornerToWorld" ||
        op=="WorldToCell" ||
        op=="GetMaterialColor" || op=="SetMaterialColor";
    if(cls=="ValueCurve")return curveMethod(op) || op=="InsertKeyValue";
    return false;
}
int timeSeconds(double input){
    if(!std::isfinite(input))return 0;
    return (int(std::fmod(input,86400.))+86400)%86400;
}
int parseClock(lua_State* L){
    auto text=bytes(L,3);
    auto invalid=[&](){engineError(L,"bad lexical cast: source type value could not be interpreted as target");};
    if(text.empty() || text.size()>64)invalid();
    int sign=text.front()=='-'?-1:1;
    if(text[0]=='-' || text[0]=='+')text.remove_prefix(1);
    int sec=0;
    for(int unit:{3600,60,1}){
        auto end=text.find(unit==1?'.':':');
        auto part=text.substr(0,end);
        if(part.empty())invalid();
        int value=0;
        for(char c:part){
            if(c<'0' || c>'9')invalid();
            value=(value*10+c-'0')%86400;
        }
        sec+=value*unit;
        if(end==string_view::npos)break;
        text.remove_prefix(end+1);
        if(unit==1 && text.find_first_not_of("0123456789")!=string_view::npos)invalid();
    }
    return timeSeconds(sign*sec);
}
bool writeLight(lua_State* L,int id,string_view field,const string& code,const Sources& inputs,bool method=false){
    auto& s=session(L);
    std::vector<string> changes;
    if(field=="GeographicLatitude"){
        float a=float(luaL_checknumber(L,3));
        if(!std::isfinite(a))luaL_error(L,"invalid latitude");
        if(a!=s.lightLatitude)changes.emplace_back(field);
        s.lightLatitude=a;
    }else{
        int t;
        if(method)t=timeSeconds(luaL_checknumber(L,2)*60.);
        else if(field=="ClockTime"){
            float h=float(luaL_checknumber(L,3));
            t=h>=0 && h<24?timeSeconds(h*3600.f):0;
        }else if(field=="TimeOfDay"){
            luaL_checktype(L,3,LUA_TSTRING);
            t=parseClock(L);
        }else return false;
        if(t!=s.lightSeconds)changes={"TimeOfDay","ClockTime"};
        s.lightSeconds=t;
    }
    notifyProperties(L,id,code,changes,inputs,false,false,0,0,method);
    return true;
}
bool readLight(lua_State* L,string_view key,const string& path){
    auto& s=session(L);
    int t=s.lightSeconds;
    if(key=="TimeOfDay"){
        char buf[16];
        std::snprintf(buf,sizeof buf,"%02d:%02d:%02d",t/3600,(t/60)%60,t%60);
        lua_pushstring(L,buf);
    }else if(key=="ClockTime")lua_pushnumber(L,float(t)/3600.f);
    else if(key=="GeographicLatitude")lua_pushnumber(L,s.lightLatitude);
    else return false;
    emit(L,"read","do local _ = "+path+" end",-1,scalarMeta(L));
    rememberResult(L,path);return true;
}
int light(lua_State* L,int id,string_view op,const string& call,const Sources& inputs){
    auto& s=session(L);
    if(op=="SetMinutesAfterMidnight" || op=="setMinutesAfterMidnight"){
        writeLight(L,id,{},call,inputs,true);return 0;
    }
    if(op=="GetSunDirection" || op=="GetMoonDirection"){
        constexpr float pi=3.14159265358979323846f;
        float day=s.lightSeconds/86400.f;
        float tilt=23.5f*std::cos(2*pi*day/365.25f);
        float latitude=(s.lightLatitude-tilt)*(pi/180.f);
        float angle=(2*pi/86400.f)*s.lightSeconds;
        if(op=="GetMoonDirection")angle+=pi;
        auto radius=std::cos(latitude);
        return vectorResult(L,{radius*std::sin(angle),-radius*std::cos(angle),std::sin(latitude)},call);
    }
    lua_pushnumber(L,op=="GetMoonPhase"?.75:s.lightSeconds/60.);
    return scene::returned(L,call);
}
void initTerrain(lua_State* L,Object* obj){
    auto set=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
    auto number=[&](const char* key,float v){lua_pushnumber(L,v);set(key);};
    pushVec(L,asVec({2044,252,2044}));set("Size");
    pushVec(L,asVec({2044,252,2044}));set("ExtentsSize");
    for(auto key:{"Position","Rotation","Orientation"}){pushVec(L,asVec({}));set(key);}
    for(auto key:{"Anchored","CanCollide"}){lua_pushboolean(L,true);set(key);}
    pushEngine(L,{},"");set("CFrame");
    number("WaterTransparency",.3f);number("WaterReflectance",1.f);
    number("WaterWaveSize",.15f);number("WaterWaveSpeed",10.f);number("GrassLength",.7f);
    bool play=session(L).clientStartup;
    lua_pushboolean(L,!play);set("Decoration");
    lua_pushboolean(L,true);set("IsSmooth");
    constexpr float unit=1.f/255;
    if(play)pushUI(L,{UiKind::Color,{.05f,.33f,.36f}});
    else pushUI(L,{UiKind::Color,{12*unit,84*unit,92*unit}});
    set("WaterColor");
    GeometryValue g{GeometryKind::Region};
    for(int i=0;i<3;i++){g.bounds[0].v[i]=-32000;g.bounds[1].v[i]=32000;}
    *static_cast<GeometryValue*>(lua_newuserdatatagged(L,sizeof(g),52))=g;
    luaL_getmetatable(L,"KarityGeometry");lua_setmetatable(L,-2);
    set("MaxExtents");
}
int cell(double v){
    if(!std::isfinite(v))return 0;
    int n=int(std::fmod(v,65536.));
    return (n+98304)%65536-32768;
}
struct Paint {string_view name;int r,g,b;};
static constexpr Paint palette[]={
    {"WoodPlanks",172,148,108},
    {"Basalt",75,74,74},
    {"Slate",88,89,86},
    {"CrackedLava",255,24,67},
    {"Concrete",152,152,152},
    {"Limestone",255,243,192},
    {"Pavement",143,144,135},
    {"Brick",138,97,73},
    {"Cobblestone",134,134,118},
    {"Rock",99,100,102},
    {"Sandstone",148,124,95},
    {"Grass",111,126,62},
    {"LeafyGrass",106,134,64},
    {"Sand",207,203,167},
    {"Snow",235,253,255},
    {"Mud",121,112,98},
    {"Ground",140,130,104},
    {"Asphalt",80,84,84},
    {"Salt",255,255,254},
    {"Ice",204,210,223},
    {"Glacier",221,228,229},
};
int terrain(lua_State* L,string_view op,const string& call){
    if(op=="SetMaterialColor" || op=="GetMaterialColor"){
        int item=serviceValues::easingArg(L,2,"Material");
        for(auto& p:palette){
            int idx=itemIndex(descriptorGroup("Material"),p.name);
            if(idx<0 || itemsDB[idx].value!=item)continue;
            auto& colors=session(L).terrainColors;
            if(op=="SetMaterialColor"){
                colors[item]=editable::rgb(L,3);
                emit(L,"call",call);return 0;
            }
            V3 c=colors.count(item)?colors.at(item):V3{p.r/255.f,p.g/255.f,p.b/255.f};
            return pushUI(L,{UiKind::Color,{c[0],c[1],c[2]}},namedValue(L,call,"color"));
        }
        int g=descriptorGroup("Material");
        if(item==itemsDB[itemIndex(g,"Air")].value || item==itemsDB[itemIndex(g,"Water")].value)
            engineError(L,"Unsupported terrain material");
        engineError(L,"Invalid terrain material");
    }
    V3 out{};
    if(op=="CellCenterToWorld" || op=="CellCornerToWorld"){
        for(int i=0;i<3;i++)out[i]=4*cell(std::round(luaL_checknumber(L,2+i)))+(op=="CellCenterToWorld"?2:0);
    }else{
        auto p=vec(L,2);
        if(!p || p->dims!=3)luaL_error(L,"expected Vector3");
        for(int i=0;i<3;i++)out[i]=cell(std::floor(p->v[i]/4.f));
    }
    return vectorResult(L,out,call);
}
// New, untyped ValueCurves have the literal ValueType "nil". In Studio
// insertions on these curves do not attach a type or change Length.
int emptyCurve(lua_State* L,int id,string_view op,const string& call){
    if(op=="GetKeys" || op=="GetKeyIndicesAtTime" || op=="InsertKey" || op=="InsertKeyValue"){
        if(op=="InsertKey"){
            auto k=variantCurveKey(L,2);
            if(!k || k->rotation)engineError(L,"Unable to cast %s to ValueCurveKey",lua_type(L,2)==LUA_TNUMBER?"double":luaL_typename(L,2));
        }else if(op!="GetKeys"){
            curveNumber(L,2);
            if(op=="InsertKeyValue"){
                if(lua_isnoneornil(L,3))engineError(L,"Argument 2 missing or nil");
                if(!lua_isnoneornil(L,4))interpolation(L,4);
            }
        }
        lua_newtable(L);resultTable(L,id,call,"keys");return 1;
    }
    if(op=="GetKeyAtIndex"){
        luaL_checkinteger(L,2);
        VariantCurveKey k;
        k.time=0;k.mode=itemIndex(descriptorGroup("KeyInterpolationMode"),"Constant");
        k.name=namedValue(L,call,"keyframe");
        *static_cast<VariantCurveKey*>(lua_newuserdatatagged(L,sizeof k,53))=k;
        luaL_getmetatable(L,"KarityVariantCurveKey");lua_setmetatable(L,-2);return 1;
    }
    if(op=="GetValueAtTime"){curveNumber(L,2);lua_pushnil(L);}
    else{
        if(op=="SetKeys")luaL_checktype(L,2,LUA_TTABLE);
        else{luaL_checkinteger(L,2);luaL_optinteger(L,3,1);}
        lua_pushinteger(L,0);
    }
    return scene::returned(L,call);
}
}
