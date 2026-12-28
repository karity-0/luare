// Session-local settings. No values are read from the computer or the player account.
namespace offlineSettings {
struct Item {const char* cls;const char* name;bool user;};
constexpr Item children[]={
    {"DebugSettings","Diagnostics",false},{"GameSettings","Game Options",false},
    {"LuaSettings","Lua",false},{"NetworkSettings","Network",false},
    {"PhysicsSettings","Physics",false},{"RenderSettings","Rendering",false},
    {"Studio","Studio",false},{"TaskScheduler","Task Scheduler",false},
    {"UserGameSettings","GameSettings",true}
};
bool restricted(string_view cls){
    if(cls=="GlobalSettings" || cls=="UserSettings" || cls=="GenericSettings" || cls=="SlimDebugSettings")return true;
    for(auto& e:children)if(cls==e.cls)return true;
    return false;
}
void create(lua_State* L,const char* cls,const char* name,const string& expr,int parent=0){
    makeObject(L,expr);
    auto obj=object(L,-1);
    instance(L,obj,cls,parent);
    localInstance(L,obj);
    session(L).tree.at(obj->id).name=name;
    lua_pushstring(L,name);property(L,obj,"Name",-1);lua_pop(L,1);
}
int root(lua_State* L){
    auto& s=session(L);
    bool user=lua_toboolean(L,lua_upvalueindex(1));
    auto& r=s.settingsRoots[user];
    if(!r){
        string path=user?"UserSettings()":"settings()";
        create(L,user?"UserSettings":"GlobalSettings",user?"GlobalBasicSettings":"Global Settings",path);
        r=lua_ref(L,-1);
        int parent=lua_gettop(L);
        for(auto& e:children)if(user==e.user){
            create(L,e.cls,e.name,path+":GetService("+quote(e.cls)+")",parent);
            lua_pop(L,1);
        }
    }else lua_getref(L,r);
    emit(L,"call",user?"UserSettings()":"settings()");
    return 1;
}
void prepare(lua_State* L){
    for(auto name:{"UserSettings","settings"}){
        lua_pushboolean(L,name[0]=='U');
        lua_pushcclosure(L,root,name,1);
        session(L).builtinNames.emplace(lua_topointer(L,-1),name);
        lua_ref(L,-1);lua_setglobal(L,name);
    }
}
bool handles(string_view cls,string_view op){
    if(cls=="UserGameSettings")return op=="GetCameraYInvertValue" || op=="InStudioMode" ||
        op=="InFullScreen" || op=="SetCameraYInvertVisible" || op=="SetGamepadCameraSensitivityVisible" ||
        op=="GetOnboardingCompleted" || op=="SetOnboardingCompleted";
    if(cls=="UserSettings" && op=="IsUserFeatureEnabled")return true;
    if(cls=="GlobalSettings" && (op=="GetFFlag" || op=="GetFVariable"))return true;
    if(cls!="UserSettings" && cls!="GlobalSettings")return false;
    return op=="GetService" || op=="FindService" || op=="service" || op=="getService";
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    auto& s=session(L);
    if(cls=="UserGameSettings"){
        if(op=="InStudioMode")lua_pushboolean(L,!s.clientStartup);
        else if(op=="InFullScreen")lua_pushboolean(L,false);
        else if(op=="GetCameraYInvertValue")lua_pushnumber(L,1);
        else if(op=="SetCameraYInvertVisible" || op=="SetGamepadCameraSensitivityVisible"){
            s.settingControls.insert(string(op));return scene::done(L,call);
        }else{
            auto key=instanceStringArg(L,2);
            localEndpoints::charge(L,key.size());
            if(op=="SetOnboardingCompleted"){
                s.onboarding.insert(std::move(key));return scene::done(L,call);
            }
            lua_pushboolean(L,s.onboarding.count(key)!=0);
        }
        return scene::returned(L,call);
    }
    string key=instanceStringArg(L,2);
    localEndpoints::charge(L,key.size());
    if(op=="IsUserFeatureEnabled")engineError(L,"Flag %s does not exist",key.substr(0,255).c_str());
    if(op=="GetFFlag" || op=="GetFVariable")engineError(L,"Flag %s referenced from Lua isn't defined in C++ code",key.substr(0,255).c_str());
    bool user=cls=="UserSettings";
    for(auto& e:children)if(key==e.cls){
        if(user!=e.user && op!="FindService")
            engineError(L,"Invalid parent for Service. %s cannot be parented to %s .",e.cls,s.tree.at(id).name.c_str());
        for(auto child:s.children[id]){
            if(s.classes.at(child)!=key)continue;
            lua_getref(L,s.tree.at(child).ref);
            return scene::returned(L,call);
        }
        lua_pushnil(L);return scene::returned(L,call);
    }
    if(!catalog(classesDB,key) && !std::binary_search(std::begin(nonServiceTokens),std::end(nonServiceTokens),string_view(key)))
        engineError(L,"'%s' is not a valid Service name",key.substr(0,255).c_str());
    lua_pushnil(L);return scene::returned(L,call);
}
} // namespace offlineSettings
