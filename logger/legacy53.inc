// Opt-in legacy API subset for text-only Lua 5.3. Never expose registry,
// native upvalues, host APIs or a VM-wide environment setter.
extern "C" {
const char* gcry_check_version(const char*);
int gcry_md_map_name(const char*);
unsigned gcry_md_get_algo_dlen(int);
void gcry_md_hash_buffer(int,void*,const void*,size_t);
}

static int sha53;
static bool prepareGuest53(){
    if(!gcry_check_version(nullptr))return false;
    sha53=gcry_md_map_name("SHA256");
    return sha53 && gcry_md_get_algo_dlen(sha53)==32;
}
static std::string sourceDigest53(const char* data,size_t n){
    unsigned char digest[32];
    gcry_md_hash_buffer(sha53,digest,data,n);
    const char* digits="0123456789abcdef";
    std::string out;
    for(unsigned char b:digest){
        out+=digits[b>>4];
        out+=digits[b&15];
    }
    return out;
}

// Leave the requested guest function at the top for both callers. An
// absent _ENV means there is no global access in this function.

static int envIndex53(lua_State* L){
    if(lua_isfunction(L,1))lua_pushvalue(L,1);
    else{
        lua_Integer depth=luaL_optinteger(L,1,1);
        if(depth<0||depth>INT_MAX)return luaL_argerror(L,1,"invalid level");
        if(!depth)return -1;
        lua_Debug ar{};
        if(!lua_getstack(L,int(depth),&ar)||!lua_getinfo(L,"f",&ar))return luaL_argerror(L,1,"invalid level");
    }
    if(lua_iscfunction(L,-1))return -1;
    for(int i=1;;i++){
        const char* key=lua_getupvalue(L,-1,i);
        if(!key)return 0;
        lua_pop(L,1);
        if(!strcmp(key,"_ENV"))return i;
    }
}
static int guestEnv53(lua_State* L){
    int i=envIndex53(L);
    if(i>0){lua_getupvalue(L,-1,i);return 1;}
    if(!i){
        lua_rawget(L,lua_upvalueindex(2));
        if(!lua_isnil(L,-1))return 1;
    }
    lua_pushvalue(L,lua_upvalueindex(1));
    return 1;
}
static int guestSetEnv53(lua_State* L){
    luaL_checktype(L,2,LUA_TTABLE);
    int i=envIndex53(L);
    if(i<0)return luaL_error(L,"cannot change environment of given object");
    if(!i){
        lua_pushvalue(L,-1);lua_pushvalue(L,2);lua_rawset(L,lua_upvalueindex(2));return 1;
    }
    // Siblings may share the old cell. Rebind only this closure.
    constexpr char cell[]="return _ENV";
    if(luaL_loadbufferx(L,cell,sizeof(cell)-1,"=env","t"))return lua_error(L);
    lua_pushvalue(L,2);
    lua_setupvalue(L,-2,1);
    lua_upvaluejoin(L,-2,i,-1,1);
    lua_pop(L,1);
    return 1;
}
static int guestMeta53(lua_State* L){
    if(lua_type(L,1)!=LUA_TSTRING && !lua_istable(L,1))return luaL_argerror(L,1,"string or table expected");
    if(!lua_isnil(L,2))luaL_checktype(L,2,LUA_TTABLE);
    lua_settop(L,2);
    lua_setmetatable(L,1);
    return 1;
}
static int guestLoad53(lua_State* L){
    static size_t bytes=2*1024*1024;
    static int calls=128;
    size_t n;
    const char* src=luaL_checklstring(L,1,&n);
    const char* label=luaL_optstring(L,2,"=loadstring");
    if(!calls || n>bytes || n>524288){
        event(L,"limit","-- text chunk budget",20);
        std::_Exit(3);
    }
    bytes-=n;
    --calls;
    int rc=luaL_loadbufferx(L,src,n,label,"t");
    event(L,"source_load","-- loadstring",13,-1,
          preview53(src,n,rc==0)+",\"operation\":\"loadstring\",\"source_sha256\":\""+sourceDigest53(src,n)+"\""+(rc?",\"compiled\":false":",\"compiled\":true"));
    if(rc){lua_pushnil(L);lua_insert(L,-2);return 2;}
    // The initial chunk and its descendants use the same guest table.
    lua_pushvalue(L,lua_upvalueindex(1));lua_setupvalue(L,-2,1);
    return 1;
}
static void installGuest53(lua_State* L){
    // Weak keys retain a set environment only while its function lives.
    lua_newtable(L);lua_newtable(L);lua_pushliteral(L,"k");lua_setfield(L,-2,"__mode");lua_setmetatable(L,-2);
    lua_pushvalue(L,1);lua_pushvalue(L,-2);lua_pushcclosure(L,guestEnv53,2);lua_setfield(L,1,"getfenv");
    lua_pushvalue(L,1);lua_pushvalue(L,-2);lua_pushcclosure(L,guestSetEnv53,2);lua_setfield(L,1,"setfenv");
    lua_pop(L,1);
    lua_getfield(L,1,"table");lua_getfield(L,-1,"unpack");lua_setfield(L,1,"unpack");lua_pop(L,1);
    lua_pushvalue(L,1);lua_pushcclosure(L,guestLoad53,1);lua_setfield(L,1,"loadstring");
    lua_getfield(L,1,"debug");
    lua_pushcfunction(L,guestMeta53);lua_setfield(L,-2,"setmetatable");
    lua_pop(L,1);
}
