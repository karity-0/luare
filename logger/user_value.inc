// User is a local value, independent of Players or any account service.
namespace userValue {
constexpr string_view alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
int64_t number(lua_State* L,int index){
    double n=luaL_checknumber(L,index);
    return n>=-0x1p63 && n<0x1p63 ? int64_t(n) : INT64_MIN;
}
string format(const UserValue& u){
    unsigned bits=0,count=0;
    string out="U1.";
    auto put=[&](unsigned byte){
        bits=(bits<<8)|byte;
        count+=8;
        while(count>=6){
            count-=6;
            out+=alphabet[(bits>>count)&63];
        }
    };
    put(u.domain);
    for(uint64_t n:{uint64_t(u.domainId),uint64_t(u.id)})
        for(int shift=56;shift>=0;shift-=8)put((n>>shift)&255);
    if(count)out+=alphabet[(bits<<(6-count))&63];
    return out;
}
UserValue parse(lua_State* L){
    const char* str=lua_tostring(L,1);
    string_view s=str?str:"";
    if(s.size()<=3 || s.substr(0,3)!="U1.")luaL_error(L,"User string is missing required prefix");
    s.remove_prefix(3);
    s=s.substr(0,s.find('='));
    if(s.size()!=23)luaL_error(L,"User string has invalid payload length");
    unsigned char data[17]{};
    unsigned bits=0,count=0,index=0;
    for(char c:s){
        auto digit=alphabet.find(c=='+'?'-':c=='/'?'_':c);
        if(digit==string_view::npos)luaL_error(L,"User string has invalid payload length");
        bits=(bits<<6)|unsigned(digit);
        count+=6;
        if(count>=8){count-=8;data[index++]=static_cast<unsigned char>(bits>>count);}
    }
    if(data[0]!=1 && data[0]!=3)luaL_error(L,"User string has invalid domain type");
    auto read=[&](int offset){
        uint64_t value=0;
        for(int i=0;i<8;i++)value=(value<<8)|data[offset+i];
        return int64_t(value);
    };
    return {read(9),read(1),data[0],0};
}
int make(lua_State* L){
    bool fromId=lua_toboolean(L,lua_upvalueindex(1));
    auto expr=string(fromId?"User.fromId(":"User.fromString(")+arguments(L,1)+")";
    UserValue u{};
    if(fromId){
        int n=lua_gettop(L);
        if(n!=1 && n!=3)luaL_error(L,"Invalid number of arguments. Expected either (domainUserId) or (domainUserId, domainType, domainId).");
        u.id=number(L,1);
        u.domain=1;
        if(n==3){
            auto e=enumHandle(L,2);
            if(!e || e->item<0)luaL_error(L,"Invalid value for enum 'DomainType'");
            if(e->group!=descriptorGroup("DomainType"))
                luaL_error(L,"Invalid type '%s' for enum 'DomainType'",typesDB[e->group].name.data());
            u.domain=itemsDB[e->item].value;
            if(u.domain!=1 && u.domain!=3)luaL_error(L,"Enum.DomainType.%s is not supported yet.",itemsDB[e->item].name.data());
            u.domainId=number(L,3);
        }
    }else u=parse(L);
    u.name=namedValue(L,expr,"user");
    *static_cast<UserValue*>(lua_newuserdatatagged(L,sizeof u,60))=u;
    luaL_getmetatable(L,"KarityUser");lua_setmetatable(L,-2);
    return 1;
}
int text(lua_State* L){
    auto u=userData(L,1);
    if(!u)luaL_error(L,"expected User");
    auto str=format(*u);
    lua_pushlstring(L,str.data(),str.size());
    return 1;
}
int read(lua_State* L){
    auto u=userData(L,1);
    auto key=bytes(L,2);
    if(key=="Id")lua_pushnumber(L,double(u->id));
    else if(key=="DomainId")lua_pushnumber(L,double(u->domainId));
    else if(key=="DomainType")pushDefaultEnum(L,"DomainType",u->domain==1?"Experience":"OAuth");
    else if(key=="ToString")labelMethod(L,text,0,show(L,1)+".ToString");
    else luaL_error(L,"%s is not a valid member of User",luaL_checkstring(L,2));
    return 1;
}
int write(lua_State* L){
    luaL_error(L,"%s member of User is read-only and cannot be assigned to",luaL_checkstring(L,2));
}
int equal(lua_State* L){
    auto a=userData(L,1),b=userData(L,2);
    lua_pushboolean(L,a && b && a->id==b->id && a->domainId==b->domainId && a->domain==b->domain);
    return 1;
}
void prepare(lua_State* L){
    luaL_newmetatable(L,"KarityUser");
    bindValueSlot(L,"__index",read);
    bindValueSlot(L,"__newindex",write);
    bindValueSlot(L,"__eq",equal);
    bindValueSlot(L,"__tostring",text);
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    lua_newtable(L);
    for(auto key:{"fromId","fromString"}){
        lua_pushboolean(L,string_view(key)=="fromId");
        lua_pushcclosure(L,make,key,1);
        session(L).builtinNames.emplace(lua_topointer(L,-1),string("User.")+key);
        lua_setfield(L,-2,key);
    }
    lua_setreadonly(L,-1,true);lua_setglobal(L,"User");
}
}
