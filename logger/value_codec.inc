// Value-only serialization for the local Luau runtime. Decoding never
// loads functions, creates Instances or resolves assets.
namespace valueCodec {
constexpr size_t maxBytes=MiB;
void check(lua_State* L,size_t n){
    auto& s=session(L);
    if(n>maxBytes || (s.codecWork+=n+32)>32*MiB)stop(s,"serialization budget",L);
}
void problem(lua_State* L){
    engineError(L,"SerializationService:SerializeValue: value contains a type that cannot be serialized");
}
V3 direction(int axis){
    V3 d{};d[axis%3]=axis<3?1:-1;return d;
}
int normal(V3 a){
    for(int i=0;i<6;i++)if(a==direction(i))return i;
    return -1;
}
int orientation(const Basis& r){
    const auto& cols=r;
    int x=normal(cols[0]),y=normal(cols[1]);
    return x>=0 && y>=0 && x%3!=y%3 && cross3(cols[0],cols[1])==cols[2]?x*6+y+1:0;
}
struct Writer{
    lua_State* L;
    string bytes;
    std::unordered_set<const void*> path;
    unsigned nodes=0;
    template<typename T> void put(T v){
        if(bytes.size()+sizeof v>maxBytes)stop(session(L),"serialization budget",L);
        bytes.append(reinterpret_cast<const char*>(&v),sizeof v);
    }
    void byte(int i){put(uint8_t(i));}
    void integer(int i){put(int32_t(i));}
    void real(double x){put(float(x));}
    void blob(string_view text){
        if(text.size()>maxBytes || bytes.size()+4+text.size()>maxBytes)stop(session(L),"serialization budget",L);
        integer(int(text.size()));bytes.append(text);
    }
    void table(int index){
        auto ptr=lua_topointer(L,index);
        if(!path.insert(ptr).second)problem(L);
        lua_rawgeti(L,index,1);bool array=!lua_isnil(L,-1);lua_pop(L,1);
        lua_pushnil(L);bool empty=!lua_next(L,index);
        if(!empty)lua_pop(L,2);
        byte(array||empty?7:8);
        size_t at=bytes.size();
        integer(0);int32_t count=0;
        if(array){
            while(true){
                lua_rawgeti(L,index,count+1);
                if(lua_isnil(L,-1)){lua_pop(L,1);break;}
                value(lua_gettop(L));lua_pop(L,1);count++;
            }
        }else if(!empty){
            std::map<string,int> sorted;
            // Sort names without converting the key used by lua_next.
            lua_newtable(L);int tmp=lua_gettop(L);
            lua_pushnil(L);
            while(lua_next(L,index)){
                if(sorted.size()>=65536)stop(session(L),"serialization entries",L);
                if(!lua_isstring(L,-2))problem(L);
                lua_pushvalue(L,-2);
                auto key=stringData(L,-1);
                check(L,key.size());
                auto it=sorted.emplace(string(key),int(sorted.size()+1)).first;
                lua_pop(L,1);
                lua_rawseti(L,tmp,it->second);
            }
            for(auto& [key,slot]:sorted){
                blob(key);lua_rawgeti(L,tmp,slot);
                value(lua_gettop(L));lua_pop(L,1);count++;
            }
            lua_pop(L,1);
        }
        std::memcpy(bytes.data()+at,&count,sizeof count);
        path.erase(ptr);
    }
    void value(int i){
        if(++nodes>65536 || path.size()>48 || !lua_checkstack(L,8))stop(session(L),"serialization entries",L);
        switch(lua_type(L,i)){
        case LUA_TBOOLEAN:byte(3);byte(lua_toboolean(L,i));return;
        case LUA_TNUMBER:byte(6);put(double(lua_tonumber(L,i)));return;
        case LUA_TSTRING:byte(2);blob(stringData(L,i));return;
        case LUA_TBUFFER:{
            size_t n=0;auto p=static_cast<const char*>(lua_tobuffer(L,i,&n));
            byte(40);blob({p,n});return;
        }
        case LUA_TTABLE:table(i);return;
        default:break;
        }
        if(auto v=vec(L,i)){
            byte(v->dims==2?16:17);
            for(int j=0;j<v->dims;j++)real(v->v[j]);
        }else if(auto v=shortVector(L,i)){
            byte(v->dims==2?18:19);
            for(int j=0;j<v->dims;j++)put(int16_t(v->v[j]));
        }else if(auto g=geometryValue(L,i)){
            if(g->kind==GeometryKind::Region){
                byte(32);
                for(auto& v:g->bounds)for(int n:v.v)put(int16_t(n));
            }else{byte(g->kind==GeometryKind::Faces?12:13);integer(g->mask);}
        }else if(auto u=uiValue(L,i)){
            auto v=u->v;
            switch(u->kind){
            case UiKind::Dimension:case UiKind::Size:
                byte(u->kind==UiKind::Dimension?9:10);
                real(v[0]);integer(int32_t(v[1]));
                if(u->kind==UiKind::Size){real(v[2]);integer(int32_t(v[3]));}break;
            case UiKind::Color:byte(15);for(int j=0;j<3;j++)real(v[j]);break;
            case UiKind::Range:byte(27);real(v[0]);real(v[1]);break;
            case UiKind::Rect:byte(28);for(int j=0;j<4;j++)real(v[j]);break;
            case UiKind::Physical:byte(29);byte(1);for(int j=0;j<6;j++)real(v[j]);break;
            case UiKind::Brick:byte(14);integer(int(v[0]));break;
            default:problem(L);
            }
        }else if(auto e=engine(L,i);e && e->kind!=Date){
            byte(e->kind==Frame?20:e->kind==Beam?11:31);
            for(double v:e->p)real(v);
            if(e->kind==Frame){
                int tag=orientation(e->r);byte(tag);
                if(!tag)for(auto& row:transposed(e->r))for(double v:row)real(v);
            }else for(double v:e->d)real(v);
        }else if(auto h=enumHandle(L,i);h && h->item>=0){
            byte(21);blob(typesDB[h->group].name);integer(itemsDB[h->item].value);
        }else if(auto f=descriptor(L,i);f && !f->tween){
            byte(33);put(uint16_t(itemsDB[f->first].value));byte(itemsDB[f->second].value);
            auto& names=session(L).fontFamilies;
            blob(names.at(f->family));
            if(f->cache>=0)blob(names.at(f->cache));else integer(0);
        }else if(auto v=sequenceValue(L,i)){
            byte((v->color?25:23)+(v->count==1));
            if(v->count>1)integer(v->count);
            for(int i=0;i<v->count;i++){
                const auto& p=v->points[i];real(v->color?0:p.y);real(p.time);real(p.x);
                if(v->color){real(p.y);real(p.z);}
            }
        }else problem(L);
    }
};
struct Reader{
    lua_State* L;
    string_view data;
    size_t at=0;
    unsigned nodes=0;
    string_view take(size_t n){
        if(n>data.size()-at)engineError(L,"Unexpected end of file while reading bytes");
        auto b=data.substr(at,n);at+=n;return b;
    }
    template<typename T>T get(){
        T value;auto v=take(sizeof(T));std::memcpy(&value,v.data(),sizeof(T));return value;
    }
    int byte(){return get<uint8_t>();}
    unsigned count(){return get<uint32_t>();}
    string_view blob(){return take(count());}
    double real(){return get<float>();}
    void bad(){engineError(L,"SerializationService:DeserializeValue: invalid serialized value");}
    void value(unsigned depth=0){
        if(++nodes>65536 || depth>48 || !lua_checkstack(L,6))stop(session(L),"serialization entries",L);
        int tag=byte();
        if(tag==2){auto s=blob();lua_pushlstring(L,s.data(),s.size());}
        else if(tag==3)lua_pushboolean(L,byte()!=0);
        else if(tag==6)lua_pushnumber(L,get<double>());
        else if(tag==7 || tag==8){
            unsigned n=count();
            if(n>65536-nodes || n>data.size()-at)bad();
            lua_createtable(L,tag==7?n:0,tag==8?n:0);
            int table=lua_gettop(L);
            for(unsigned i=0;i<n;i++){
                if(tag==8){auto key=blob();lua_pushlstring(L,key.data(),key.size());}
                value(depth+1);
                if(tag==8)lua_rawset(L,table);else lua_rawseti(L,table,int(i+1));
            }
        }else if(tag==40){
            auto raw=blob();auto b=lua_newbuffer(L,raw.size());
            if(!raw.empty())std::memcpy(b,raw.data(),raw.size());
        }else if(tag==9 || tag==10){
            UiValue v{tag==9?UiKind::Dimension:UiKind::Size};
            for(int j=0;j<(tag==9?2:4);j+=2){v.v[j]=real();v.v[j+1]=get<int32_t>();}
            pushUI(L,v);
        }else if(tag==15 || tag==27 || tag==28 || tag==29){
            UiValue v{tag==15?UiKind::Color:tag==27?UiKind::Range:tag==28?UiKind::Rect:UiKind::Physical};
            if(tag==29 && byte()!=1)bad();
            int n=tag==15?3:tag==27?2:tag==28?4:6;
            for(int j=0;j<n;j++)v.v[j]=real();
            pushUI(L,v);
        }else if(tag==14)pushUI(L,{UiKind::Brick,{double(get<int32_t>())}});
        else if(tag==16 || tag==17){
            Vec v{tag-14,{}};
            for(int i=0;i<v.dims;i++)v.v[i]=get<float>();
            pushVec(L,v);
        }else if(tag==18 || tag==19){
            ShortVector v{tag-16};
            for(int i=0;i<v.dims;i++)v.v[i]=get<int16_t>();
            pushShortVector(L,v);
        }else if(tag==11 || tag==20 || tag==31){
            Engine e{tag==11?Beam:tag==20?Frame:Box};
            for(double& x:e.p)x=real();
            if(tag==20){
                int rot=byte();
                if(!rot){for(auto& row:e.r)for(double& v:row)v=real();e.r=transposed(e.r);}
                else{
                    int x=(rot-1)/6,y=(rot-1)%6;
                    if(x>5 || x%3==y%3)bad();
                    auto a=direction(x),b=direction(y);
                    e.r={a,b,cross3(a,b)};
                }
            }else for(double& x:e.d)x=real();
            pushEngine(L,e,{});
        }else if(tag==12 || tag==13 || tag==32){
            GeometryValue g{tag==12?GeometryKind::Faces:tag==13?GeometryKind::Axes:GeometryKind::Region};
            if(tag==32){for(auto& v:g.bounds)for(int& n:v.v)n=get<int16_t>();}
            else g.mask=get<int32_t>()&(tag==12?63:7);
            *static_cast<GeometryValue*>(lua_newuserdatatagged(L,sizeof(g),52))=g;
            luaL_getmetatable(L,"KarityGeometry");lua_setmetatable(L,-2);
        }else if(tag==33){
            auto lookup=[&](string_view name,int code){
                auto& type=typesDB[descriptorGroup(name)];
                for(int i=type.first;i<type.first+type.count;i++)if(itemsDB[i].value==code)return i;
                bad();return -1;
            };
            Descriptor f;f.first=lookup("FontWeight",get<uint16_t>());f.second=lookup("FontStyle",byte());
            f.family=fontFamily(L,blob());
            auto cache=blob();if(!cache.empty())f.cache=fontFamily(L,cache);
            pushDescriptor(L,f);
        }else if(tag==21){
            int group=descriptorGroup(blob());int val=get<int32_t>();
            if(group<0)bad();
            const auto& info=typesDB[group];
            for(int i=info.first;i<info.first+info.count;i++)if(itemsDB[i].value==val){pushEnum(L,group,i);return;}
            bad();
        }else if(tag>=23 && tag<=26){
            SequenceValue seq;seq.color=tag>=25;
            if(tag%2){
                unsigned n=count();
                if(n<2 || n>std::size(seq.points))bad();
                seq.count=int(n);
            }
            for(int i=0;i<seq.count;i++){
                auto& p=seq.points[i];
                float envelope=get<float>();p.time=get<float>();p.x=get<float>();
                if(seq.color){p.y=get<float>();p.z=get<float>();}
                else p.y=envelope;
            }
            pushSequence(L,seq);
        }else bad();
    }
};
int invoke(lua_State* L,int id,string_view op,const string& call,const Sources& inputs){
    static_assert(sizeof(double)==8 && sizeof(float)==4);
    deviceValues::require(L,2);
    if(!lua_isnoneornil(L,3)){
        auto mode=itemsDB[deviceValues::item(L,3,"SerializationFormat")].name;
        if(mode!="Binary")engineError(L,"SerializationService:%s: SerializationFormat.%s is not yet implemented",op.data(),mode.data());
    }
    auto& s=session(L);
    if(op=="SerializeValue"){
        Writer writer{L};
        writer.value(2);
        check(L,writer.bytes.size());
        auto p=lua_newbuffer(L,writer.bytes.size());
        std::memcpy(p,writer.bytes.data(),writer.bytes.size());
        auto name=fresh(s,"serialized");
        emit(L,"call","local "+name+" = "+call,-1,originMeta(inputs));
        s.bufferNames[lua_topointer(L,-1)]={name,s.events};
        lua_ref(L,-1);return 1;
    }
    size_t n=0;
    auto ptr=static_cast<const char*>(lua_tobuffer(L,2,&n));
    if(!ptr)engineError(L,"Unable to cast %s to buffer",deviceValues::typeName(L,2));
    check(L,n);
    Reader reader{L,{ptr,n}};
    reader.value();
    if(reader.at!=n)engineError(L,"SerializationService:DeserializeValue: buffer has data after the serialized value");
    if(lua_istable(L,-1)){resultTable(L,id,call,"deserialized");return 1;}
    return scene::returned(L,call);
}
}
