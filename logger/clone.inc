// Only objects created by the guest have a locally known subtree.
// Allocate the entire copy before fixing references, including forward links.
void localInstance(lua_State* L,Object* obj) {
    session(L).tree.at(obj->id).local=true;
    lua_pushboolean(L,true);
    property(L,obj,"Archivable",-1);
    lua_pop(L,1);
}

int cloneInstance(lua_State* L,int root,const string& code,bool shallow=false,bool internal=false) {
    auto& s=session(L);
    if(!internal && lua_gettop(L)!=1) luaL_error(L,"Clone expects no arguments");
    if(!shallow && !s.tree.at(root).archivable) {
        lua_pushnil(L);
        emit(L,"call",code+" -- nil (Archivable = false)",-1,
             ",\"action\":\"Clone\",\"cloned\":0");
        return 1;
    }
    std::vector<int> order{root};
    bool partial=false;
    int excluded=0;
    for(size_t i=0;!shallow && i<order.size();++i) {
        auto children=s.children.find(order[i]);
        if(children==s.children.end()) continue;
        for(int id:children->second) {
            const auto& state=s.tree.at(id);
            if(!state.local) {partial=true;continue;}
            if(!state.archivable) {++excluded;continue;}
            order.push_back(id);
        }
    }
    if(order.size()>4096-s.cloneCount) stop(s,"clone object budget",L);
    s.cloneCount+=order.size();
    if(!lua_checkstack(L,16)) stop(s,"clone stack budget",L);
    std::unordered_map<int,int> copies;
    for(int old:order) {
        int parent=old==root?0:copies.at(s.tree.at(old).parent);
        if(parent) lua_getref(L,s.tree.at(parent).ref);
        const auto klass=s.classes.at(old);
        makeObject(L,{},s.names.at(old)+"Copy");
        auto copy=object(L,-1);
        instance(L,copy,klass,parent?lua_gettop(L)-1:0);
        if(s.solids.count(old)){
            auto shape=s.solids.at(old);
            s.solids.emplace(copy->id,std::move(shape));
        }
        if(s.paths.count(old)){
            pathBudget(L,int(s.paths.at(old).points.size())+1);
            auto& cloned=s.paths[copy->id];
            cloned=s.paths.at(old);
            cloned.geometryParent=0;
            cloned.length=-1;
        }
        if(s.textResources.count(old)){
            auto& resource=s.textResources.at(old);
            size_t cost=resource.cost+resource.locale.size();
            if(cost>16*MiB-s.textWork)stop(s,"local text budget",L);
            s.textWork+=cost;
            auto& duplicate=s.textResources.emplace(copy->id,resource).first->second;
            // Studio drops id 0 on copy, retaining even an emptied emote name.
            for(auto& entry:duplicate.emotes)entry.second.erase(0);
        }
        if(s.markers.count(old)){
            auto& markers=s.markers.at(old);
            bool valid=true;
            for(auto& entry:markers){
                size_t cost=entry.second.size()+64;
                if(cost>16*MiB-s.stateWork)stop(s,"marker clone budget",L);
                s.stateWork+=cost;
                if(entry.second.find(char(0))!=string::npos)valid=false;
            }
            if(valid)s.markers[copy->id]=markers;
            else s.markers.try_emplace(copy->id);
        }
        if(s.styles.count(old)){
            for(int i=0;i<2;i++)if(int ref=s.styles.at(old)[i]){
                lua_getref(L,ref);lua_clonetable(L,-1);
                s.styles[copy->id][i]=lua_ref(L,-1);
                lua_pop(L,2);
            }
        }
        if(s.eventValues.count(old))s.eventValues[copy->id]=s.eventValues.at(old);
        if(s.curves.count(old)){
            if((s.curveWork+=int(s.curves.at(old).size()))>65536)stop(s,"curve key budget",L);
            s.curves[copy->id]=s.curves.at(old);
        }
        localInstance(L,copy);
        copies.emplace(old,copy->id);
        auto& dest=s.tree.at(copy->id);
        dest.scriptOwned=!internal && old==root;
        const auto& src=s.tree.at(old);
        if(shallow && !src.archivable){
            dest.archivable=false;
            lua_pushboolean(L,false);property(L,copy,"Archivable",-1);lua_pop(L,1);
        }
        dest.modelScale=src.modelScale;
        if(s.audioCurves.count(old)){
            auto refs=s.audioCurves.at(old);
            for(int i=0;i<2;i++)if(refs[i]){
                lua_getref(L,refs[i]);
                s.audioCurves[copy->id][i]=lua_ref(L,-1);
                lua_pop(L,1);
            }
        }
        dest.named=src.named;
        dest.name=src.name;
        dest.tags=src.tags;
        if(src.attributes) {
            lua_getref(L,src.attributes);
            lua_clonetable(L,-1);
            dest.attributes=lua_ref(L,-1);
            lua_pop(L,2);
        }
        lua_pop(L,parent?2:1);
    }
    for(int old:order) {
        lua_getref(L,s.tree.at(old).ref);
        auto original=object(L,-1);
        lua_getref(L,s.tree.at(copies.at(old)).ref);
        auto copy=object(L,-1);
        lua_getref(L,original->fields);
        int fields=lua_gettop(L);
        lua_pushnil(L);
        while(lua_next(L,fields)) {
            if(++s.cloneFields>65536) stop(s,"clone field budget",L);
            if(lua_type(L,-2)!=LUA_TSTRING) {partial=true;lua_pop(L,1);continue;}
            auto key=bytes(L,-2);
            auto ref=object(L,-1);
            if(key=="Parent" || key=="ClassName" || key=="Archivable" ||
               (ref && s.signals.count(ref->id))) {
                lua_pop(L,1);
                continue;
            }
            int type=lua_type(L,-1);
            if(type==LUA_TFUNCTION || type==LUA_TTABLE || type==LUA_TTHREAD ||
               (ref && !s.tree.count(ref->id))) {
                partial=true;
                lua_pop(L,1);
                continue;
            }
            lua_getref(L,copy->fields);
            lua_pushvalue(L,-3);
            // Motion inputs belong to the original humanoid, unlike persistent properties.
            if(s.classes.at(old)=="Humanoid" && (key=="Jump" || key=="Sit" || key=="PlatformStand"))
                lua_pushboolean(L,false);
            else if(s.classes.at(old)=="Humanoid" && (key=="CameraOffset" || key=="WalkToPoint"))
                pushVec(L,asVec({}));
            else if(s.classes.at(old)=="CustomEventReceiver" && key=="Source")lua_pushlightuserdata(L,&nilMarker);
            else if(s.classes.at(old)=="MarkerCurve" && key=="Length")lua_pushinteger(L,int(s.markers[copy->id].size()));
            else if(ref && copies.count(ref->id))
                lua_getref(L,s.tree.at(copies.at(ref->id)).ref);
            else lua_pushvalue(L,-3);
            lua_rawset(L,-3);
            lua_pop(L,2);
        }
        lua_pop(L,3);
    }
    int id=copies.at(root);
    lua_getref(L,s.tree.at(id).ref);
    if(internal)return 1;
    Sources sources;
    addProducer(s,sources,root);
    emit(L,"call","local "+s.names.at(id)+" = "+code+(partial?" -- partial clone":""),-1,
         ",\"action\":"+quote(shallow?"fromExisting":"Clone",true)+",\"cloned\":"+std::to_string(order.size())+
         ",\"excluded_subtrees\":"+std::to_string(excluded)+
         (partial?",\"clone_partial\":true":"")+originMeta(sources));
    const int origin=s.events;
    for(int old:order) {
        int current=copies.at(old);
        if(old==root) {
            s.producers[current]=origin;
            continue;
        }
        int parent=s.tree.at(current).parent;
        Sources inputs{origin};
        addProducer(s,inputs,parent);
        addProducer(s,inputs,old);
        emit(L,"clone_member","-- "+s.names.at(current)+" copies "+s.names.at(old)+
             " inside "+s.names.at(parent),-1,
             ",\"clone_seq\":"+std::to_string(origin)+originMeta(inputs));
        s.producers[current]=s.events;
    }
    return 1;
}

int fromExisting(lua_State* L){
    auto src=object(L,1);
    if(!src || !session(L).tree.count(src->id))luaL_typeerror(L,1,"Instance");
    int id=src->id;
    if(session(L).meshes.count(id) || session(L).images.count(id))luaL_typeerror(L,1,"Instance");
    if(!session(L).tree.at(id).local)luaL_error(L,"cannot copy external instance state");
    lua_settop(L,1);
    return cloneInstance(L,id,"Instance.fromExisting("+show(L,1)+")",true);
}
