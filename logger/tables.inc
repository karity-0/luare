// A bounded view of raw entries at the time a table crosses the logging boundary.
// No guest tostring, index or iterator callbacks are invoked.
struct TableVisit {
    Sources* sources=nullptr;
    std::unordered_set<const void*> visited;
    int entries=128;
    size_t bytes=65536;
};

string show(lua_State* L, int i, TableVisit* visit=nullptr, int depth=0);

string showTable(lua_State* L,int index,TableVisit& visit,int depth) {
    auto& s=session(L);
    const int i=lua_absindex(L,index);
    const auto* id=lua_topointer(L,i);
    auto& snapshot=s.tables[id];
    auto record=[&](const char* kind,const string& code) {
        string link=snapshot.lastEvent?",\"inputs\":["+std::to_string(snapshot.lastEvent)+"]":"";
        emit(L,kind,code,-1,link);
        snapshot.lastEvent=s.events;
    };
    if (snapshot.name.empty()) {
        lua_ref(L,i);
        snapshot.name=fresh(s,"data");
        record("table_new","local "+snapshot.name+" = {}");
    }
    const string name=snapshot.name;
    if (visit.visited.count(id)) return name;
    const auto incomplete=[&]() {
        if (!snapshot.partial)
            record("table_partial","-- "+name+" contents incomplete (snapshot limit)");
        snapshot.partial=true;
        return name;
    };
    if (depth>=4 || !visit.entries || !lua_checkstack(L,6)) return incomplete();
    visit.visited.insert(id);
    std::map<string,string> current;
    bool partial=false;
    const int top=lua_gettop(L);
    lua_pushnil(L);
    while (lua_next(L,i)) {
        if (visit.entries==0) { partial=true; break; }
        --visit.entries;
        if ((lua_type(L,-2)==LUA_TSTRING && lua_objlen(L,-2)>4096) ||
            (lua_type(L,-1)==LUA_TSTRING && lua_objlen(L,-1)>4096)) {
            partial=true;
            lua_pop(L,1);
            continue;
        }
        string key;
        if (lua_type(L,-2)==LUA_TSTRING && identifier(bytes(L,-2)))
            key="."+string(bytes(L,-2));
        else
            key="["+show(L,-2,&visit,depth+1)+"]";
        const string value=show(L,-1,&visit,depth+1);
        if (key.size()+value.size()>visit.bytes) { partial=true; break; }
        visit.bytes-=key.size()+value.size();
        current[key]=value;
        lua_pop(L,1);
    }
    lua_settop(L,top);
    for (const auto& [key,value]:current) {
        auto old=snapshot.entries.find(key);
        if (old==snapshot.entries.end() || old->second!=value) {
            record("table_write",name+key+" = "+value);
            snapshot.entries[key]=value;
        }
    }
    if (partial) return incomplete();
    for (const auto& [key,value]:snapshot.entries)
        if (!current.count(key)) record("table_write",name+key+" = nil");
    if (snapshot.partial) record("table_resume","-- "+name+" raw entries observed");
    snapshot.partial=false;
    snapshot.entries=std::move(current);
    return name;
}


// Preserve the origin of flat engine-owned result arrays and dictionaries.
// Seed the same snapshot used for ordinary tables, so subsequent edits still
// appear as changes. Fall back to regular observation for large results.
void resultTable(lua_State* L,int owner,const string& code,const string& hint,int prior=0,const string& extra={}) {
    auto& s=session(L);
    const int top=lua_gettop(L);
    TableSnapshot initial;
    size_t cost=128;
    bool bounded=s.tables.size()<512 && s.resultBytes<MiB;
    lua_pushnil(L);
    while(bounded && lua_next(L,top)){
        if(initial.entries.size()>=128 || lua_istable(L,-1) ||
           (lua_type(L,-2)==LUA_TSTRING && lua_objlen(L,-2)>4096) ||
           (lua_type(L,-1)==LUA_TSTRING && lua_objlen(L,-1)>4096)){
            bounded=false;
            break;
        }
        auto key=lua_type(L,-2)==LUA_TSTRING && identifier(bytes(L,-2))
            ?"."+string(bytes(L,-2)):"["+show(L,-2)+"]";
        auto value=show(L,-1);
        cost+=key.size()+value.size()+96;
        initial.entries.emplace(key,value);
        bounded=cost<=65536 && cost+s.resultBytes<=MiB;
        lua_pop(L,1);
    }
    lua_settop(L,top);
    if(!bounded){
        emit(L,"call",code+" -- result snapshot omitted",-1,extra);
        return;
    }
    Sources inputs;
    addProducer(s,inputs,owner);
    if(prior) inputs.insert(prior);
    initial.name=fresh(s,hint);
    emit(L,"call","local "+initial.name+" = "+code,-1,originMeta(inputs)+extra);
    initial.lastEvent=s.events;
    lua_ref(L,top);
    s.resultBytes+=cost;
    s.tables.emplace(lua_topointer(L,top),std::move(initial));
}
