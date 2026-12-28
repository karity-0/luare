// ICU's versioned C interface. Resolve at link time, never from a guest path.
#define ICU_NAME0(f,v) f##_##v
#define ICU_NAME1(f,v) ICU_NAME0(f,v)
#ifdef _WIN32
#define ICU(f) f
#else
#define ICU(f) ICU_NAME1(f,ICU_MAJOR)
#endif
extern "C" {
const void* ICU(unorm2_getNFCInstance)(int*);
const void* ICU(unorm2_getNFDInstance)(int*);
int ICU(unorm2_normalize)(const void*,const char16_t*,int,char16_t*,int,int*);
char16_t* ICU(u_strFromUTF8)(char16_t*,int,int*,const char*,int,int*);
char* ICU(u_strToUTF8)(char*,int,int*,const char16_t*,int,int*);
void* ICU(ubrk_open)(int,const char*,const char16_t*,int,int*);
int ICU(ubrk_next)(void*);
void ICU(ubrk_close)(void*);
}
// Initialize ICU's process-wide tables with fixed input before lockdown.
// Guest data is read only after the filter and pipe checks succeed.
bool prepareUnicode(){
    int err=0;
    auto nfc=ICU(unorm2_getNFCInstance)(&err);
    auto nfd=ICU(unorm2_getNFDInstance)(&err);
    auto it=ICU(ubrk_open)(0,"root",u"a",1,&err);
    if(err>0 || !it || !nfc || !nfd)return false;
    ICU(ubrk_next)(it);
    ICU(ubrk_close)(it);
    return true;
}
std::u16string utf16Text(lua_State* L,const char* data,size_t n){
    if(n>MiB)luaL_error(L,"UTF-8 input exceeds 1 MiB");
    std::u16string u(n+1,0);
    int len=0,err=0;
    ICU(u_strFromUTF8)(u.data(),int(u.size()),&len,data,int(n),&err);
    if(err>0)luaL_error(L,"String contains invalid UTF-8");
    u.resize(len);
    return u;
}
template<bool compose> int normalizeText(lua_State* L){
    size_t size=0;
    auto p=luaL_checklstring(L,1,&size);
    auto u=utf16Text(L,p,size);
    int err=0;
    auto form=compose?ICU(unorm2_getNFCInstance)(&err):ICU(unorm2_getNFDInstance)(&err);
    if(err>0||!form)luaL_error(L,"Unicode normalization unavailable");
    std::u16string normal(u.size()*4+1,0);
    int count=ICU(unorm2_normalize)(form,u.data(),int(u.size()),normal.data(),int(normal.size()),&err);
    if(err>0)luaL_error(L,"normalization failed");
    string result(size_t(count)*3+1,0);
    int written=0;
    ICU(u_strToUTF8)(result.data(),int(result.size()),&written,normal.data(),count,&err);
    if(err>0)luaL_error(L,"UTF-8 conversion failed");
    lua_pushlstring(L,result.data(),written);
    return 1;
}
int nextCluster(lua_State* L){
    size_t n=0;
    auto data=static_cast<unsigned char*>(lua_tobuffer(L,lua_upvalueindex(1),&n));
    int i=0;
    if(!data || n<sizeof(int)*2)return 0;
    memcpy(&i,data,sizeof(i));
    if(i<1 || size_t(i+1)>=n/sizeof(int))return 0;
    int range[2];
    memcpy(range,data+sizeof(int)*i,sizeof(range));
    ++i;memcpy(data,&i,sizeof(i));
    lua_pushinteger(L,range[0]);lua_pushinteger(L,range[1]-1);
    return 2;
}
int graphemes(lua_State* L){
    size_t n=0;
    auto data=luaL_checklstring(L,1,&n);
    if(n>MiB)luaL_error(L,"UTF-8 input exceeds 1 MiB");
    int first=luaL_optinteger(L,2,1),last=luaL_optinteger(L,3,-1);
    if(first<0)first+=int(n)+1;
    if(last<0)last+=int(n)+1;
    if(first<1 || first>int(n)+1 || last>int(n))luaL_error(L,"invalid UTF-8 range");
    auto u=utf16Text(L,data+first-1,last<first?0:last-first+1);
    std::vector<int> ends{1,first};
    ends.reserve(u.size()+2);
    int err=0;
    void* it=ICU(ubrk_open)(0,"root",u.data(),int(u.size()),&err);
    if(!it||err>0){if(it)ICU(ubrk_close)(it);luaL_error(L,"grapheme iterator unavailable");}
    int pos=0,byte=first;
    for(int end;(end=ICU(ubrk_next)(it))>=0;){
        while(pos<end){
            unsigned c=u[pos++];
            if(c>=0xd800&&c<=0xdbff){pos++;byte+=4;}
            else byte+=c<128?1:c<2048?2:3;
        }
        ends.push_back(byte);
    }
    ICU(ubrk_close)(it);
    size_t count=ends.size()*sizeof(int);
    memcpy(lua_newbuffer(L,count),ends.data(),count);
    lua_pushcclosure(L,nextCluster,"graphemes",1);
    return 1;
}
#undef ICU
#undef ICU_NAME0
#undef ICU_NAME1
#ifdef LOGGER_ISOLATED
ThreadTrace& runtimeTrace(lua_State* L){
    auto& s=session(L);
    auto tid=taskId(L);
    return tid==1?s.mainTrace:s.traces[tid];
}
template<int action> int category(lua_State* L){
    auto& trace=runtimeTrace(L);
    if(action==2){trace.category="Script";return 0;}
    size_t len=0;
    auto label=action==1?luaL_checklstring(L,1,&len):nullptr;
    if(len>256)luaL_error(L,"category too long");
    lua_pushlstring(L,trace.category.data(),trace.category.size());
    if(label)trace.category.assign(label,len);
    return 1;
}
template<bool start> int profile(lua_State* L){
    auto& trace=runtimeTrace(L);
    if(start){
        size_t n=0;
        auto name=luaL_checklstring(L,1,&n);
        if(n>256||trace.profileDepth>=128)luaL_error(L,"profile limit");
        ++trace.profileDepth;
        emit(L,"profile","debug.profilebegin("+quote(string(name,n))+")");
    }else{
        if(trace.profileDepth)--trace.profileDepth;
        emit(L,"profile","debug.profileend()");
    }
    return 0;
}
#endif
void prepareExtensions(lua_State* L){
    auto add=[&](const char* name,lua_CFunction function){
        lua_pushcfunction(L,function,name);lua_setfield(L,-2,name);
    };
#ifdef LOGGER_ISOLATED
    lua_getglobal(L,"debug");
    add("getmemorycategory",category<0>);
    add("setmemorycategory",category<1>);
    add("resetmemorycategory",category<2>);
    add("profilebegin",profile<true>);
    add("profileend",profile<false>);
    lua_pop(L,1);
#endif
    lua_getglobal(L,"utf8");
    add("nfcnormalize",normalizeText<true>);
    add("nfdnormalize",normalizeText<false>);
    add("graphemes",graphemes);
    lua_pop(L,1);
}
