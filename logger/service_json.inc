// Pure serialization only. Never invoke table metamethods or a transport.
struct ServiceJson {
    lua_State* L;
    string out;
    std::unordered_set<const void*> path;
    size_t remaining=65536;
    void add(string_view part){
        if(part.size()>MiB-out.size())luaL_error(L,"JSON output too large");
        out.append(part);
    }
    void quoted(string_view data){
        if(data.size()>MiB)luaL_error(L,"JSON string too large");
        add("\"");
        static constexpr char hex[]="0123456789ABCDEF";
        for(size_t i=0;i<data.size();){
            unsigned char ch=data[i++];
            if(ch>=128){
                int n=ch<0xc2?0:ch<0xe0?1:ch<0xf0?2:ch<0xf5?3:0;
                if(!n || i+n>data.size())luaL_error(L,"invalid UTF-8 in JSON");
                unsigned char next=data[i];
                if((ch==0xe0 && next<0xa0)||(ch==0xed && next>=0xa0)||
                   (ch==0xf0 && next<0x90)||(ch==0xf4 && next>=0x90))
                    luaL_error(L,"invalid UTF-8 in JSON");
                for(int j=0;j<n;j++)if((data[i+j]&0xc0)!=0x80)luaL_error(L,"invalid UTF-8 in JSON");
                add(data.substr(i-1,n+1));i+=n;
            }else if(ch=='"')add("\\\"");
            else if(ch=='\\')add("\\\\");
            else if(ch=='\n')add("\\n");
            else if(ch=='\r')add("\\r");
            else if(ch=='\t')add("\\t");
            else if(ch=='\b')add("\\b");
            else if(ch=='\f')add("\\f");
            else if(ch<32){
                char esc[]={'\\','u','0','0',hex[ch>>4],hex[ch&15]};
                add(string_view(esc,6));
            }else add(data.substr(i-1,1));
        }
        add("\"");
    }
    void number(double d){
        if(!std::isfinite(d)){
            add(R"({"m":null,"t":"numeric","v":")");
            add(std::isnan(d)?"nan":d<0?"-inf":"inf");
            add("\"}");
            return;
        }
        if(std::signbit(d)){add("-");d=-d;}
        if(!d){add("0");return;}
        char b[48];
        auto r=std::to_chars(b,b+sizeof b,d,std::chars_format::scientific);
        if(r.ec!=std::errc{})luaL_error(L,"invalid JSON number");
        auto e=std::find(b,r.ptr,'e');
        if(e==r.ptr)luaL_error(L,"invalid JSON exponent");
        int exp=0;
        for(auto c=e+2;c<r.ptr;++c)exp=exp*10+(*c-'0');
        if(e[1]=='-')exp=-exp;
        string digits(b,e);
        if(exp < -6 || exp >= 21){
            add(digits);add("e");add(std::to_string(exp));return;
        }
        if(digits.size()>1)digits.erase(1,1);
        int point=exp+1;
        if(point<=0){add("0.");add(string(-point,'0'));add(digits);}
        else if(point>=int(digits.size())){add(digits);add(string(point-digits.size(),'0'));}
        else {digits.insert(point,".");add(digits);}
    }
    void binary(int index){
        size_t n=0;
        auto p=static_cast<unsigned char*>(lua_tobuffer(L,index,&n));
        if(n>MiB/2)luaL_error(L,"JSON buffer too large");
        add(R"({"m":null,"t":"buffer","base64":")");
        add(base64::encode({reinterpret_cast<const char*>(p),n}));
        add("\"}");
    }
    void value(int index){
        if(!remaining || path.size()>64 || !lua_checkstack(L,5))luaL_error(L,"JSON structure too large");
        --remaining;
        switch(lua_type(L,index)){
        case LUA_TSTRING:quoted(bytes(L,index));return;
        case LUA_TNUMBER:number(lua_tonumber(L,index));return;
        case LUA_TBOOLEAN:add(lua_toboolean(L,index)?"true":"false");return;
        case LUA_TBUFFER:binary(index);return;
        case LUA_TTABLE:break;
        default:add("null");return;
        }
        auto ptr=lua_topointer(L,index);
        if(!path.insert(ptr).second)luaL_error(L,"cyclic table in JSON");
        int n=lua_objlen(L,index);
        if(n){
            add("[");
            for(int i=1;i<=n;++i){
                if(i>1)add(",");
                lua_rawgeti(L,index,i);
                value(lua_gettop(L));
                lua_pop(L,1);
            }
            add("]");
        }else{
            bool empty=true;
            lua_pushnil(L);
            while(lua_next(L,index)){
                add(empty?"{":",");empty=false;
                if(lua_type(L,-2)==LUA_TSTRING)quoted(bytes(L,-2));
                else if(lua_type(L,-2)==LUA_TNUMBER){
                    double key=lua_tonumber(L,-2);
                    if(!(key>=-2147483648. && key<=2147483647.))luaL_error(L,"JSON key out of range");
                    quoted(std::to_string(int(key)));
                }else luaL_error(L,"invalid JSON key");
                add(":");
                value(lua_gettop(L));
                lua_pop(L,1);
            }
            add(empty?"[]":"}");
        }
        path.erase(ptr);
    }
};


// JSON input is data. Use fresh tables, raw writes and no Lua callbacks.
struct ServiceReader {
    lua_State* L;
    string_view text;
    size_t pos=0,remaining=65536;
    void require(bool ok){
        if(!ok)luaL_error(L,"invalid JSON at byte %d",int(pos));
    }
    char peek()const{return pos<text.size()?text[pos]:0;}
    bool take(char c){if(peek()!=c)return false;++pos;return true;}
    void spaces(){while(take(' ')||take('\t')||take('\n')||take('\r')){}}
    bool digit()const{return peek()>='0' && peek()<='9';}
    unsigned hex4(){
        unsigned v=0;
        for(int i=0;i<4;i++){
            char c=peek();
            if(digit())v=v*16+c-'0';
            else if(c>='a' && c<='f')v=v*16+c-'a'+10;
            else if(c>='A' && c<='F')v=v*16+c-'A'+10;
            else require(false);
            ++pos;
        }
        return v;
    }
    void str(){
        require(take('"'));
        string s;
        while(!take('"')){
            require(static_cast<unsigned char>(peek())>=32);
            if(!take('\\')){s+=text[pos++];continue;}
            require(pos<text.size());
            char c=text[pos++];
            switch(c){
            case '"':case '/':case '\\':s+=c;break;
            case 't':s+='\t';break;
            case 'b':s+='\b';break;
            case 'r':s+='\r';break;
            case 'f':s+='\f';break;
            case 'n':s+='\n';break;
            case 'u':{
                unsigned v=hex4();
                if(v>=0xd800 && v<0xdc00){
                    require(take('\\') && take('u'));
                    unsigned lo=hex4();
                    require(lo>=0xdc00 && lo<=0xdfff);
                    v=0x10000+((v-0xd800)<<10)+(lo-0xdc00);
                }else require(v<0xdc00 || v>0xdfff);
                if(v<128)s+=char(v);
                else{
                    if(v>=65536){
                        s+=char(240|(v>>18));s+=char(128|((v>>12)&63));
                    }else if(v>=2048)s+=char(224|(v>>12));
                    if(v>=2048)s+=char(128|((v>>6)&63));
                    else s+=char(192|(v>>6));
                    s+=char(128|(v&63));
                }
                break;
            }
            default:require(false);
            }
        }
        lua_pushlstring(L,s.data(),s.size());
    }
    void number(){
        size_t begin=pos;
        take('-');
        require(digit());
        if(!take('0'))while(digit())++pos;
        if(take('.')){require(digit());while(digit())++pos;}
        if(take('e')||take('E')){
            if(!take('-'))take('+');
            require(digit());while(digit())++pos;
        }
        require(pos-begin<=1024);
        string token(text.substr(begin,pos-begin));
        char* end=nullptr;
        double d=std::strtod(token.c_str(),&end);
        require(end==token.c_str()+token.size() && std::isfinite(d));
        lua_pushnumber(L,token=="-0"?0:d);
    }
    void binary(string_view data){
        string raw;
        require(base64::decode(data,raw));
        auto dataOut=lua_newbuffer(L,raw.size());
        if(!raw.empty())std::memcpy(dataOut,raw.data(),raw.size());
    }
    void tagged(int table){
        lua_getfield(L,table,"t");
        if(lua_isnil(L,-1)){lua_pop(L,1);return;}
        require(lua_type(L,-1)==LUA_TSTRING && lua_objlen(L,-1)<=7);
        auto kind=bytes(L,-1);
        require(kind=="numeric" || kind=="buffer");
        lua_getfield(L,table,kind=="numeric"?"v":"base64");
        require(lua_type(L,-1)==LUA_TSTRING);
        size_t size=0;
        auto raw=lua_tolstring(L,-1,&size);
        string_view value(raw,size);
        if(kind=="buffer")binary(value);
        else{
            require(value=="inf" || value=="-inf" || value=="nan");
            lua_pushnumber(L,value=="nan"?std::numeric_limits<double>::quiet_NaN():
                (value=="inf"?1.:-1.)*std::numeric_limits<double>::infinity());
        }
        lua_replace(L,table);
        lua_settop(L,table);
    }
    void value(int depth){
        require(depth<=64 && remaining>0 && lua_checkstack(L,6));
        --remaining;
        spaces();
        if(peek()=='"'){str();return;}
        if(peek()=='[' || peek()=='{'){
            bool array=text[pos++]=='[';
            char close=array?']':'}';
            lua_newtable(L);
            int table=lua_gettop(L),n=0;
            bool marked=false;
            spaces();
            if(take(close))return;
            do{
                bool marker=false;
                if(!array){
                    spaces();str();
                    marker=lua_objlen(L,-1)==1 && bytes(L,-1)=="m";
                    spaces();require(take(':'));
                }
                value(depth+1);
                if(array)lua_rawseti(L,table,++n);
                else{
                    if(marker)marked=lua_isnil(L,-1);
                    lua_rawset(L,table);
                }
                spaces();
            }while(take(','));
            require(take(close));
            if(marked)tagged(table);
            return;
        }
        if(text.substr(pos,4)=="true"){pos+=4;lua_pushboolean(L,true);}
        else if(text.substr(pos,5)=="false"){pos+=5;lua_pushboolean(L,false);}
        else if(text.substr(pos,4)=="null"){pos+=4;lua_pushnil(L);}
        else number();
    }
    void parse(){
        require(text.size()<=MiB);
        text=text.substr(0,text.find('\0'));
        if(text.substr(0,3)=="\xef\xbb\xbf")pos=3;
        value(0);spaces();require(pos==text.size());
    }
};
