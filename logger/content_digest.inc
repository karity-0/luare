namespace contentDigest {
#ifdef LOGGER_ISOLATED
extern "C" {
const char* gcry_check_version(const char*);
int gcry_md_map_name(const char*);
unsigned int gcry_md_get_algo_dlen(int);
void gcry_md_hash_buffer(int,void*,const void*,size_t);
}
struct Provider {string_view label; const char* name; unsigned size; int id;};
Provider algorithms[]={{"Md5","MD5",16,0},{"Sha1","SHA1",20,0},{"Sha256","SHA256",32,0},
    {"Blake2b","BLAKE2B_256",32,0},{"Blake3","BLAKE3",32,0}};
// Resolve only the fixed digest names at startup, before reading guest bytes.
void prepare(){
    if(!gcry_check_version(nullptr))return;
    for(auto& a:algorithms){
        int id=gcry_md_map_name(a.name);
        if(id && gcry_md_get_algo_dlen(id)==a.size)a.id=id;
    }
}
#endif
bool handles(string_view op){return op=="ComputeStringHash" || op=="ComputeBufferHash";}
int invoke(lua_State* L,string_view op,const string& call,const Sources& inputs){
    int hash=deviceValues::item(L,3,"HashAlgorithm");
    auto name=itemsDB[hash].name;
    bool buffer=op=="ComputeBufferHash";
    auto& s=session(L);
    size_t n=0;
    const void* data=nullptr;
    string text;
    deviceValues::require(L,2);
    if(buffer){
        data=lua_tobuffer(L,2,&n);
        if(!data)engineError(L,"Argument 1 missing or nil");
    }else if(lua_type(L,2)==LUA_TSTRING){
        data=lua_tolstring(L,2,&n);
    }else{
        text=instanceStringArg(L,2);data=text.data();n=text.size();
    }
    if(n>8*MiB || (s.codecWork+=n+256)>32*MiB)stop(s,"encoding byte budget",L);
    unsigned char result[32]{};
    unsigned count=name=="Md5"?16:name=="Sha1"?20:32;
    bool ok=false;
#ifdef LOGGER_ISOLATED
    for(const auto& a:algorithms)if(a.label==name && a.id && a.size==count){
        gcry_md_hash_buffer(a.id,result,data,n);ok=true;break;
    }
#elif defined(_WIN32)
    ok=systemDigest(name,static_cast<const unsigned char*>(data),static_cast<unsigned long>(n),result,count);
#endif
    if(!ok)engineError(L,"Hash algorithm %s is unavailable in this logger build",name.data());
    string meta=originMeta(inputs)+",\"input_bytes\":"+std::to_string(n)+",\"output_bytes\":"+std::to_string(count);
    if(buffer){
        auto dst=lua_newbuffer(L,count);
        std::memcpy(dst,result,count);
        auto key=fresh(s,"digest");
        emit(L,"call","local "+key+" = "+call,-1,meta);
        s.bufferNames[lua_topointer(L,-1)]={key,s.events};
        lua_ref(L,-1);
    }else{
        lua_pushlstring(L,reinterpret_cast<const char*>(result),count);
        emit(L,"call",call,-1,meta);
        rememberResult(L,call,true);
    }
    return 1;
}
}
