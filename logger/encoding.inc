// Shared by EncodingService and the JSON buffer representation.
namespace base64 {
constexpr string_view alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
string encode(string_view src){
    string out;
    out.reserve((src.size()+2)/3*4);
    auto p=reinterpret_cast<const unsigned char*>(src.data());
    for(size_t i=0;i<src.size();i+=3){
        unsigned v=(p[i]<<16)|(i+1<src.size()?p[i+1]<<8:0)|(i+2<src.size()?p[i+2]:0);
        out+=alphabet[v>>18];
        out+=alphabet[v>>12&63];
        out+=i+1<src.size()?alphabet[v>>6&63]:'=';
        out+=i+2<src.size()?alphabet[v&63]:'=';
    }
    return out;
}
bool decode(string_view data,string& out){
    if(data.size()%4)return false;
    out.reserve(data.size()/4*3);
    for(size_t i=0;i<data.size();i+=4){
        unsigned n=0,pad=0;
        for(int j=0;j<4;j++){
            n<<=6;
            if(data[i+j]=='='){
                if(i+4!=data.size() || j<2)return false;
                ++pad;
            }else{
                auto index=alphabet.find(data[i+j]);
                if(pad || index==string_view::npos)return false;
                n|=unsigned(index);
            }
        }
        out+=char(n>>16);
        if(pad<2)out+=char(n>>8);
        if(!pad)out+=char(n);
    }
    return true;
}
int invoke(lua_State* L,bool encoding,const string& call,const Sources& inputs){
    size_t n=0;
    auto ptr=static_cast<const char*>(lua_tobuffer(L,2,&n));
    if(!ptr)engineError(L,"Argument 1 missing or nil");
    auto& s=session(L);
    if(n>8*MiB || (s.codecWork+=n+64)>32*MiB)stop(s,"encoding byte budget",L);
    string raw;
    if(encoding)raw=encode({ptr,n});
    else if(!decode({ptr,n},raw))engineError(L,"Base64Decode: input is not a base64 string");
    auto result=lua_newbuffer(L,raw.size());
    if(!raw.empty())std::memcpy(result,raw.data(),raw.size());
    auto name=fresh(s,encoding?"encoded":"decoded");
    emit(L,"call","local "+name+" = "+call,-1,originMeta(inputs)+
        ",\"input_bytes\":"+std::to_string(n)+",\"output_bytes\":"+std::to_string(raw.size()));
    s.bufferNames[lua_topointer(L,-1)]={name,s.events};
    lua_ref(L,-1);
    return 1;
}
}
// The stable libzstd C ABI is resolved before the seccomp filter is installed.
#ifdef LOGGER_ISOLATED
extern "C" {
unsigned long long ZSTD_getFrameContentSize(const void*,size_t);
size_t ZSTD_findFrameCompressedSize(const void*,size_t);
size_t ZSTD_compressBound(size_t);
size_t ZSTD_compress(void*,size_t,const void*,size_t,int);
size_t ZSTD_decompress(void*,size_t,const void*,size_t);
unsigned ZSTD_isError(size_t);
}
bool codecMethod(string_view key){
    return key=="DecompressBuffer" || key=="CompressBuffer" || key=="GetDecompressedBufferSize";
}
int codecCall(lua_State* L,string_view key,const string& call){
    constexpr size_t cap=8*MiB;
    size_t n=0;
    auto input=lua_tobuffer(L,2,&n);
    if(!input || n>cap)luaL_error(L,"expected a buffer up to 8 MiB");
    auto e=enumHandle(L,3);
    if(!e || e->item<0 || enumLabel(*e)!="Enum.CompressionAlgorithm.Zstd")
        luaL_error(L,"expected Enum.CompressionAlgorithm.Zstd");
    bool compress=key=="CompressBuffer";
    int level=0;
    size_t capacity=cap;
    if(compress){
        level=luaL_optinteger(L,4,1);
        if(level<1 || level>22)luaL_error(L,"invalid compression level");
        capacity=ZSTD_compressBound(n);
    }else{
        auto size=ZSTD_getFrameContentSize(input,n);
        if(size==~0ULL-1 || ZSTD_findFrameCompressedSize(input,n)!=n)
            luaL_error(L,"invalid Zstd frame");
        if(key=="GetDecompressedBufferSize"){
            if(size==~0ULL)lua_pushnil(L);else lua_pushnumber(L,double(size));
            emit(L,"call",call+" -- "+show(L,-1));
            return 1;
        }
        if(size!=~0ULL){
            if(size>cap)luaL_error(L,"decoded buffer exceeds 8 MiB");
            capacity=size;
        }
    }
    std::vector<unsigned char> bytes(std::max<size_t>(1,capacity));
    size_t actual=compress?ZSTD_compress(bytes.data(),capacity,input,n,level)
                          :ZSTD_decompress(bytes.data(),capacity,input,n);
    if(ZSTD_isError(actual)||actual>cap)luaL_error(L,"invalid or oversized Zstd buffer");
    auto out=lua_newbuffer(L,actual);
    if(actual)std::memcpy(out,bytes.data(),actual);
    emit(L,"call",call+" -- "+std::to_string(actual)+" bytes",-1,
         ",\"input_bytes\":"+std::to_string(n)+",\"output_bytes\":"+std::to_string(actual));
    return 1;
}
#endif
