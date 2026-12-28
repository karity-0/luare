// Only model local status and notifications. A requested external asset
// never reaches a network client, file reader, or a host cache.
namespace offlineAssets {
bool handles(string_view cls,string_view op){
    if(cls!="ContentProvider")return false;
    return op=="GetAssetFetchStatus" || op=="GetAssetFetchStatusChangedSignal" ||
        op=="ListEncryptedAssets" || op=="Preload" || op=="PreloadAsync";
}
bool dictionary(lua_State* L,int index){
    lua_rawgeti(L,index,1);
    bool sequence=!lua_isnil(L,-1);
    lua_pop(L,1);
    if(sequence)return false;
    lua_pushnil(L);
    if(!lua_next(L,index))return false;
    lua_pop(L,2);return true;
}
string contentId(lua_State* L,int i){
    deviceValues::require(L,i);
    if(lua_type(L,i)!=LUA_TSTRING){
        const char* type=lua_istable(L,i)?(dictionary(L,i)?"Dictionary":"Array"):
            object(L,i)?"Instance":deviceValues::typeName(L,i);
        engineError(L,"Unable to cast %s to ContentId",type);
    }
    auto value=bytes(L,i);
    studioValues::charge(L,value.size()+16);
    return string(value);
}
void callback(lua_State* L,const string& name){
    auto& s=session(L);
    auto co=lua_newthread(L);
    lua_singlestep(co,1);
    lua_xpush(L,co,3);
    Job job{co,lua_ref(L,-1),false,s.now,{}};
    lua_pop(L,1);
    lua_pushlstring(L,name.data(),name.size());
    job.args.push_back(lua_ref(L,-1));lua_pop(L,1);
    pushDefaultEnum(L,"AssetFetchStatus","Failure");
    job.args.push_back(lua_ref(L,-1));lua_pop(L,1);
    runJob(L,job,true);
    releaseJob(L,job);
}
void fail(lua_State* L,int owner,const string& name){
    auto& s=session(L);
    auto& entry=s.offlineAssets[name];
    if(entry.failed)return;
    entry.failed=true;
    if(!entry.signal)return;
    lua_getref(L,entry.signal);
    int signal=object(L,-1)->id;
    lua_pop(L,1);
    pushDefaultEnum(L,"AssetFetchStatus","Failure");
    int first=lua_gettop(L),fire=++s.fires;
    auto ids=s.ownedConnections[owner];
    deliverSignal(L,signal,fire,1,first);
    invokeListeners(L,fire,signal,1,first,ids);
    lua_pop(L,1);
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="ListEncryptedAssets"){
        lua_newtable(L);resultTable(L,id,call,"assets");return 1;
    }
    if(op=="GetAssetFetchStatus" || op=="GetAssetFetchStatusChangedSignal"){
        auto name=contentId(L,2);
        if(op=="GetAssetFetchStatus"){
            auto value=s.offlineAssets.find(name);
            bool failed=name.empty() || (value!=s.offlineAssets.end() && value->second.failed);
            pushDefaultEnum(L,"AssetFetchStatus",failed?"Failure":"None");
            return scene::returned(L,call);
        }
        auto& entry=s.offlineAssets[name];
        if(entry.signal){
            lua_getref(L,entry.signal);
            copySignal(L,*object(L,-1));lua_remove(L,-2);
            emit(L,"call",call);
        }else{
            auto label=makeObject(L,{},"assetStatus");
            setSignalType(L,-1,"AssetFetchStatusChanged");
            int signal=object(L,-1)->id;
            s.signals[signal]=id;s.waitable.insert(signal);
            entry.signal=lua_ref(L,-1);
            emit(L,"call","local "+label+" = "+call);
        }
        return 1;
    }
    std::vector<string> names;
    bool notify=false;
    if(op=="PreloadAsync"){
        notify=!lua_isnoneornil(L,3);
        if(notify && !lua_isfunction(L,3))engineError(L,"Unable to cast %s to Function",deviceValues::typeName(L,3));
        deviceValues::require(L,2);
        if(!lua_istable(L,2))engineError(L,"Unable to cast %s to Array",deviceValues::typeName(L,2));
        if(dictionary(L,2))engineError(L,"Unable to cast Dictionary to Array");
        std::unordered_set<string> seen;
        for(int i=1;;i++){
            lua_rawgeti(L,2,i);
            if(lua_isnil(L,-1)){lua_pop(L,1);break;}
            if(i>2048)stop(s,"preload item budget",L);
            auto o=object(L,-1);
            if(!o || !s.tree.count(o->id)){
                auto name=contentId(L,lua_gettop(L));
                if(!name.empty() && seen.insert(name).second)names.push_back(std::move(name));
            }
            lua_pop(L,1);
        }
    }else{
        auto name=contentId(L,2);
        if(!name.empty())names.push_back(std::move(name));
    }
    emit(L,"call",call);
    if(!names.empty())
        emit(L,"blocked","-- offline: asset loading disabled",-1,R"(,"operation":"asset_fetch")");
    for(const auto& name:names){
        fail(L,id,name);
        if(notify)callback(L,name);
    }
    return 0;
}
}
