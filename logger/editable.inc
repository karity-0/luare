// Editable resources are per-trace, in-memory Objects. These APIs do not load assets.
namespace editable {
using Id=uint64_t;
using Ids=std::vector<Id>;
constexpr Id stride=Id(1)<<32;
enum Channel {Vertex=1,Normal,Color,UV,Face,Bone};
constexpr const char* types[]={"","Vertex","Normal","Color","UV","Face","Bone",""};
using Corner=std::array<Id,4>;
struct Item {
    V3 p{};
    size_t changed=0,slot=0;
    float alpha=1;
    bool automatic=false;
    std::vector<Corner> corners;
    Ids bones;
    std::vector<float> weights;
};
struct Joint {string name;Engine pose;bool virt=false;Id parent=0;};
struct Pool {
    Id next=1;
    Ids freed,order;
    std::map<Id,Item> items;
};
struct Mesh {
    Pool pools[7];
    size_t sequence=0;
    std::map<Id,Joint> joints;
    std::map<std::vector<int>,std::vector<std::pair<Id,Engine>>> poses;
};
struct Image {int width=0,height=0;std::vector<unsigned char> pixels;};

void work(lua_State* L,size_t n=1){
    auto& s=session(L);
    if(n>16000000 || (s.editWork+=n)>16000000)stop(s,"editable work budget",L);
}
void reserve(lua_State* L,size_t n){
    auto& s=session(L);
    if(n>32*MiB || (s.editBytes+=n)>32*MiB)stop(s,"editable memory budget",L);
}
int kind(Id id){return int(id/stride%8);}
Id rawId(lua_State* L,int i){
    double n=luaL_checknumber(L,i);
    if(!(n>=0 && n<=9007199254740991. && std::floor(n)==n))luaL_error(L,"Invalid id");
    return Id(n);
}
Item& checked(lua_State* L,Mesh& m,Id id,int type=0){
    int k=kind(id);
    if(type && k!=type){
        if(k==0 || k>Bone)engineError(L,"Unexpected EditableMesh id type. Expected %s id, received value that doesn't appear to be an id",types[type]);
        engineError(L,"Unexpected EditableMesh id type. Expected %s id, received %s id",types[type],types[k]);
    }
    if(!k || k>Bone || !m.pools[k].items.count(id))engineError(L,"Invalid id");
    return m.pools[k].items.at(id);
}
Id arg(lua_State* L,Mesh& m,int i,int type=0){
    if(lua_isnil(L,i))engineError(L,"Variant cast failed");
    Id id=rawId(L,i);checked(L,m,id,type);return id;
}
Id add(lua_State* L,Mesh& m,int k,Item value={}){
    auto& pool=m.pools[k];
    reserve(L,sizeof(Item)+96+value.corners.size()*sizeof(Corner));
    Id id;
    if(pool.freed.empty())id=k*stride+pool.next++;
    else{id=pool.freed.back()+8*stride;pool.freed.pop_back();}
    value.slot=pool.order.size();value.changed=++m.sequence;
    pool.order.push_back(id);
    pool.items.emplace(id,std::move(value));
    return id;
}
void erase(Mesh& m,Id id){
    auto& p=m.pools[kind(id)];
    auto it=p.items.find(id);
    if(it==p.items.end())return;
    auto slot=it->second.slot;
    p.order[slot]=p.order.back();
    p.items.at(p.order[slot]).slot=slot;
    p.order.pop_back();p.items.erase(it);p.freed.push_back(id);
}
Ids all(lua_State* L,Mesh& m,int k){
    auto& pool=m.pools[k].items;work(L,pool.size());
    Ids out=m.pools[k].order;
    if(k==Face)std::stable_partition(out.begin(),out.end(),[&](Id id){return pool.at(id).corners.size()==4;});
    return out;
}
int count(lua_State* L,int i){
    luaL_checktype(L,i,LUA_TTABLE);
    int n=lua_objlen(L,i);
    if(n<0 || n>65536)stop(session(L),"editable array budget",L);
    work(L,n);return n;
}
Ids readIds(lua_State* L,Mesh& m,int i,int type=0){
    int n=count(L,i);Ids result;result.reserve(n);
    for(int j=1;j<=n;j++){lua_rawgeti(L,i,j);result.push_back(arg(L,m,-1,type));lua_pop(L,1);}
    return result;
}
template<class T> void pushNumbers(lua_State* L,const std::vector<T>& data){
    lua_createtable(L,int(data.size()),0);int i=0;
    for(auto x:data){lua_pushnumber(L,double(x));lua_rawseti(L,-2,++i);}
}
int result(lua_State* L,const string& call,int n=1){
    bool scalar=n==1 && (lua_isboolean(L,-1) || lua_type(L,-1)==LUA_TNUMBER || lua_type(L,-1)==LUA_TSTRING);
    emit(L,"call",call,-1,scalar?scalarMeta(L):string{});
    if(n)rememberResult(L,call,true,n);
    return n;
}
int array(lua_State* L,int id,const string& call,const Ids& values){
    pushNumbers(L,values);resultTable(L,id,call,"ids");return 1;
}
int number(lua_State* L,const string& call,double value){
    lua_pushnumber(L,value);return result(L,call);
}
std::array<float,2> v2(lua_State* L,int i){
    auto v=vec(L,i);if(!v || v->dims!=2)luaL_error(L,"expected Vector2");
    return {v->v[0],v->v[1]};
}
float quant(double x){
    float c=float(x);
    if(!std::isfinite(c))return 0;
    if(c<0)c-=std::floor(c);
    return std::min(255.f,std::floor(c*256.f))*(1.f/255.f);
}
V3 rgb(lua_State* L,int i){
    auto v=uiValue(L,i);
    if(!v || v->kind!=UiKind::Color)luaL_error(L,"expected Color3");
    return {quant(v->v[0]),quant(v->v[1]),quant(v->v[2])};
}
void color(lua_State* L,V3 p){pushUI(L,{UiKind::Color,{p[0],p[1],p[2]}});}
void setValue(lua_State* L,Item& x,int k,int i,int alpha=0){
    if(k==Color){
        if(alpha && lua_isnoneornil(L,alpha))engineError(L,"Argument 2 missing or nil");
        x.p=rgb(L,i);
        if(alpha)x.alpha=quant(luaL_checknumber(L,alpha));
    }else if(k==UV){
        auto q=v2(L,i);x.p={q[0],q[1],0};
    }else if(k==Normal && lua_isnoneornil(L,i))x.automatic=true;
    else if(k==Normal || k==Vertex){x.p=readV(L,i);x.automatic=false;}
    else luaL_error(L,"expected attribute id");
}
V3 normal(lua_State* L,Mesh& m,Id id){
    auto& item=m.pools[Normal].items.at(id);
    if(!item.automatic)return item.p;
    V3 total{};
    for(auto& [fid,face]:m.pools[Face].items){
        auto& a=face.corners;
        work(L,a.size());
        auto pos=[&](size_t i){return m.pools[Vertex].items.at(a[i][0]).p;};
        for(size_t i=0;i<a.size();i++)if(a[i][1]==id){
            auto p=pos(i),v=sub3(pos((i+1)%a.size()),p),u=sub3(pos((i+a.size()-1)%a.size()),p);
            auto cross=cross3(v,u);
            double scale=inner3(v,v)*inner3(u,u);
            if(scale>0)total=plus3(total,times3(normalized(cross),inner3(cross,cross)/scale));
        }
    }
    return normalized(total);
}
void value(lua_State* L,Mesh& m,Id id){
    auto& x=checked(L,m,id);
    switch(kind(id)){
        case Normal:pushVec(L,asVec(normal(L,m,id)));break;
        case Vertex:pushVec(L,asVec(x.p));break;
        case UV:pushVec(L,Vec{2,{float(x.p[0]),float(x.p[1]),0}});break;
        case Color:color(L,x.p);break;
        default:luaL_error(L,"expected attribute id");
    }
}
Corner newCorner(lua_State* L,Mesh& m,Id vertex){
    auto& faces=m.pools[Face].items;
    size_t newest=0;
    Corner inherited{};
    for(auto& [id,face]:faces){
        work(L,face.corners.size());
        if(face.changed<=newest)continue;
        for(auto& slot:face.corners)if(slot[0]==vertex){
            inherited=slot;newest=face.changed;break;
        }
    }
    if(newest)return inherited;
    Item n,c;n.automatic=true;c.p={1,1,1};
    return {vertex,add(L,m,Normal,n),add(L,m,Color,c),add(L,m,UV)};
}
Id addFace(lua_State* L,Mesh& m,const Ids& ids){
    if(ids.size()<3 || ids.size()>4)engineError(L,"AddFace called with %d vertices, currently only supports 3 or 4 vertices",int(ids.size()));
    Item face;face.corners.reserve(ids.size());
    for(auto id:ids)face.corners.push_back(newCorner(L,m,id));
    return add(L,m,Face,std::move(face));
}
Corner& atVertex(lua_State* L,Mesh& m,Id face,Id vertex){
    auto& slots=checked(L,m,face,Face).corners;work(L,slots.size());
    for(auto& slot:slots)if(slot[0]==vertex)return slot;
    engineError(L,"vertexId not found on requested face");
}
Ids faceValues(lua_State* L,Mesh& m,Id face,int k){
    if(k<Vertex || k>UV)luaL_error(L,"invalid face attribute");
    Ids out;
    auto& slots=checked(L,m,face,Face).corners;work(L,slots.size());
    for(auto& slot:slots)out.push_back(slot[k-1]);
    return out;
}
void setFace(lua_State* L,Mesh& m,Id face,const Ids& ids,int k){
    auto& slots=checked(L,m,face,Face).corners;
    if(k<Vertex || k>UV)luaL_error(L,"invalid face attribute");
    for(auto id:ids)checked(L,m,id,k);
    if(k==Vertex){
        if(ids.size()<3 || ids.size()>4)luaL_error(L,"expected 3 or 4 vertex ids");
        // Replacing the topology preserves the public face id and corner
        // channels, but the temporary replacement consumes a generation.
        while(slots.size()<ids.size())slots.push_back(newCorner(L,m,ids[slots.size()]));
        slots.resize(ids.size());
        auto scratch=add(L,m,Face);
        erase(m,scratch);
    }else if(slots.size()!=ids.size())engineError(L,"Number of attributes provided does not match face");
    for(size_t i=0;i<ids.size();++i)slots[i][k-1]=ids[i];
    m.pools[Face].items.at(face).changed=++m.sequence;
}

Ids recentFaces(lua_State* L,Mesh& m){
    auto ids=all(L,m,Face);
    auto& faces=m.pools[Face].items;
    std::sort(ids.begin(),ids.end(),[&](Id a,Id b){return faces.at(a).changed>faces.at(b).changed;});
    return ids;
}
// A vertex can appear in several face corners, including several with the same attribute.
Ids related(lua_State* L,Mesh& m,Id attribute,int output,bool generic=false){
    int k=kind(attribute);
    if(k==Vertex && output==Vertex)return {attribute};
    if(k==Face && output==Vertex)return faceValues(L,m,attribute,Vertex);
    if(k<Vertex || k>UV)engineError(L,"Invalid attribute type index used");
    Ids out;
    auto& faces=m.pools[Face].items;
    for(auto face:recentFaces(L,m)){
        auto& slots=faces.at(face).corners;
        work(L,slots.size());
        for(auto j=slots.rbegin();j!=slots.rend();++j)if((*j)[k-1]==attribute)
            out.push_back(output==Face?face:(*j)[output-1]);
    }
    if(generic && k!=Vertex){
        std::sort(out.begin(),out.end());out.erase(std::unique(out.begin(),out.end()),out.end());
    }
    return out;
}
Ids adjacent(lua_State* L,Mesh& m,Id id){
    auto& faces=m.pools[Face].items;
    Ids out;
    if(kind(id)==Face){
        auto& current=faces.at(id).corners;
        std::set<std::pair<Id,Id>> edges;
        for(size_t i=0;i<current.size();i++)edges.emplace(current[i][0],current[(i+1)%current.size()][0]);
        for(auto& [other,f]:faces)if(other!=id){
            auto& slots=f.corners;work(L,slots.size());
            for(size_t i=0;i<slots.size();i++)
                if(edges.count({slots[(i+1)%slots.size()][0],slots[i][0]})){out.push_back(other);break;}
        }
    }else{
        std::vector<std::pair<Id,Id>> links;
        std::unordered_set<Id> before;
        for(auto f:recentFaces(L,m)){
            auto& slots=faces.at(f).corners;size_t n=slots.size();work(L,n);
            for(size_t i=0;i<n;i++)if(slots[i][0]==id){
                links.emplace_back(slots[(i+n-1)%n][0],slots[(i+1)%n][0]);
                before.insert(links.back().first);
            }
        }
        for(auto [prev,next]:links){
            out.push_back(prev);
            if(!before.count(next))out.push_back(next);
        }
    }
    return out;
}
Ids unused(lua_State* L,Mesh& m){
    std::unordered_set<Id> used;
    for(auto& [id,f]:m.pools[Face].items){
        work(L,f.corners.size());
        for(auto& slot:f.corners)used.insert(slot.begin(),slot.end());
    }
    Ids removed;
    for(int k=Vertex;k<=UV;k++)for(auto id:all(L,m,k))if(!used.count(id)){
        removed.push_back(id);erase(m,id);
    }
    return removed;
}
void triangulate(lua_State* L,Mesh& m){
    for(auto id:all(L,m,Face)){
        auto slots=m.pools[Face].items.at(id).corners;
        if(slots.size()<=3)continue;
        auto diagonal=[&](int i){
            auto& vertices=m.pools[Vertex].items;
            return len3(sub3(vertices.at(slots[i][0]).p,vertices.at(slots[i+2][0]).p));
        };
        if(diagonal(1)<diagonal(0))std::rotate(slots.begin(),slots.begin()+1,slots.end());
        for(size_t i=1;i+1<slots.size();i++){
            if(i+2==slots.size())erase(m,id);
            Item face;face.corners={slots[0],slots[i],slots[i+1]};
            if(i+2==slots.size())std::rotate(face.corners.begin(),face.corners.begin()+1,face.corners.end());
            add(L,m,Face,std::move(face));
        }
    }
}
V3 baryPoint(V3 a,V3 b,V3 c,V3 w){return plus3(times3(a,w[0]),plus3(times3(b,w[1]),times3(c,w[2])));}
V3 closestWeights(V3 a,V3 b,V3 c,V3 p){
    auto ab=sub3(b,a),ac=sub3(c,a),ap=sub3(p,a);
    double d1=inner3(ab,ap),d2=inner3(ac,ap);
    if(d1<=0 && d2<=0)return {1,0,0};
    auto bp=sub3(p,b);
    double d3=inner3(ab,bp),d4=inner3(ac,bp);
    if(d3>=0 && d4<=d3)return {0,1,0};
    double vc=d1*d4-d3*d2;
    if(vc<=0 && d1>=0 && d3<=0 && d1>d3){double v=d1/(d1-d3);return {1-v,v,0};}
    auto cp=sub3(p,c);
    double d5=inner3(ab,cp),d6=inner3(ac,cp);
    if(d6>=0 && d5<=d6)return {0,0,1};
    double vb=d5*d2-d1*d6;
    if(vb<=0 && d2>=0 && d6<=0 && d2>d6){double w=d2/(d2-d6);return {1-w,0,w};}
    double va=d3*d6-d5*d4;
    if(va<=0 && d4>=d3 && d5>=d6 && d4-d3+d5-d6>0){
        double w=(d4-d3)/(d4-d3+d5-d6);return {0,1-w,w};
    }
    double sum=va+vb+vc;
    return sum==0?V3{1,0,0}:V3{va/sum,vb/sum,vc/sum};
}
int surface(lua_State* L,Mesh& m,const string& call,bool ray){
    V3 p=readV(L,2),dir=ray?readV(L,3):V3{},point{},weights{};
    double best=std::numeric_limits<double>::infinity();
    Id face=0;std::array<Id,3> vs{};
    for(auto& [id,item]:m.pools[Face].items){
        auto& slots=item.corners;work(L,slots.size());
        for(size_t i=1;i+1<slots.size();i++){
            std::array<Id,3> ids{slots[0][0],slots[i][0],slots[i+1][0]};
            auto value=[&](size_t j){return m.pools[Vertex].items.at(ids[j]).p;};
            auto a=value(0),b=value(1),c=value(2);
            V3 w,pos;double distance;
            if(ray){
                auto e=sub3(b,a),f=sub3(c,a),r=cross3(dir,f),o=sub3(p,a),q=cross3(o,e);
                double det=inner3(e,r);
                if(std::abs(det)<1e-15)continue;
                double u=inner3(o,r)/det,v=inner3(dir,q)/det,t=inner3(f,q)/det;
                if(u<0 || v<0 || u+v>1 || t<0 || t>1)continue;
                w={1-u-v,u,v};pos=plus3(p,times3(dir,t));distance=t;
            }else{
                w=closestWeights(a,b,c,p);pos=baryPoint(a,b,c,w);distance=len3(sub3(pos,p));
            }
            if(distance<best){best=distance;face=id;vs=ids;point=pos;weights=w;}
        }
    }
    if(!face){
        if(!ray)engineError(L,"EditableMesh Error: Empty Result");
        return result(L,call,0);
    }
    for(auto& weight:weights)if(weight==0)weight=0;
    lua_pushnumber(L,double(face));pushVec(L,asVec(point));pushVec(L,asVec(weights));
    for(auto v:vs)lua_pushnumber(L,double(v));
    return result(L,call,6);
}
int geometry(lua_State* L,Mesh& m,int owner,string_view k,const string& call){
    if(k=="FindClosestPointOnSurface" || k=="RaycastLocal")return surface(L,m,call,k=="RaycastLocal");
    auto& vertices=m.pools[Vertex].items;work(L,vertices.size());
    double inf=std::numeric_limits<double>::infinity();
    if(k=="GetCenter" || k=="GetSize"){
        V3 lo{inf,inf,inf},hi{-inf,-inf,-inf};
        for(auto& [id,v]:vertices)for(int j=0;j<3;j++){
            lo[j]=std::min(lo[j],v.p[j]);hi[j]=std::max(hi[j],v.p[j]);
        }
        return vectorResult(L,k=="GetSize"?sub3(hi,lo):vertices.empty()?V3{}:times3(plus3(lo,hi),.5),call);
    }
    auto p=readV(L,2);bool sphere=k=="FindVerticesWithinSphere";
    double radius=sphere?std::abs(luaL_checknumber(L,3)):0;
    Id closest=0;Ids found;
    for(auto& [id,v]:vertices){
        double dist=len3(sub3(v.p,p));
        if(dist<inf){inf=dist;closest=id;}
        if(dist<=radius)found.push_back(id);
    }
    if(sphere)return array(L,owner,call,found);

    return number(L,call,double(closest));
}

int batch(lua_State* L,Mesh& m,int owner,string_view k,const string& call){
    auto channel=[&]{return 1+itemsDB[descriptorEnum(L,2,"MeshAttribute","")].value;};
    if(k=="BatchAdd"){
        int type=channel(),n=count(L,3);
        if(type==Color && (lua_gettop(L)!=4 || count(L,4)!=n))engineError(L,"BatchAdd(Enum.MeshAttribute.Color, ...): expects 2 arguments (colors, alphas)");
        Ids ids;
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,3,i);
            if(type==Face)ids.push_back(addFace(L,m,readIds(L,m,-1,Vertex)));
            else{
                Item x;
                if(type==Color)lua_rawgeti(L,4,i);
                setValue(L,x,type,type==Color?-2:-1,type==Color?-1:0);
                if(type==Color)lua_pop(L,1);
                ids.push_back(add(L,m,type,x));
            }
            lua_pop(L,1);
        }
        return array(L,owner,call,ids);
    }
    if(k=="BatchRemove"){
        auto ids=readIds(L,m,2,Face);
        for(auto id:ids)erase(m,id);
        return result(L,call,0);
    }
    if(k=="BatchGetValues" || k=="BatchSetValues"){
        auto ids=readIds(L,m,2);
        int type=ids.empty()?0:kind(ids.front());
        if(type>UV)engineError(L,"BatchGetValues: unsupported ID type %d",type);
        for(auto id:ids)checked(L,m,id,type);
        if(k=="BatchSetValues"){
            if(lua_gettop(L)!=3)engineError(L,"BatchSetValues: expects 2 arguments (ids, values)");
            if(count(L,3)!=int(ids.size()))luaL_error(L,"expected ids and values of equal length");
            for(size_t i=0;i<ids.size();i++){
                lua_rawgeti(L,3,int(i+1));setValue(L,checked(L,m,ids[i]),type,-1);lua_pop(L,1);
            }
            return result(L,call,0);
        }
        lua_newtable(L);int i=0;
        for(auto id:ids){value(L,m,id);lua_rawseti(L,-2,++i);}
        if(type==Color || !type){
            lua_newtable(L);i=0;
            for(auto id:ids){lua_pushnumber(L,checked(L,m,id).alpha);lua_rawseti(L,-2,++i);}
            return result(L,call,2);
        }
        resultTable(L,owner,call,"values");return 1;
    }
    if(k=="BatchSetFaceAttributes"){
        auto faces=readIds(L,m,2,Face);
        if(int(faces.size())!=count(L,3))luaL_error(L,"expected equal length arrays");
        int i=0;
        for(auto f:faces){
            lua_rawgeti(L,3,++i);auto ids=readIds(L,m,-1);lua_pop(L,1);
            if(ids.empty())luaL_error(L,"expected face attributes");
            setFace(L,m,f,ids,kind(ids.front()));
        }
        return result(L,call,0);
    }
    if(k=="BatchSetVertexFaceAttributes"){
        auto vs=readIds(L,m,2,Vertex),fs=readIds(L,m,3,Face),ids=readIds(L,m,4);
        if(vs.size()!=fs.size() || fs.size()!=ids.size())luaL_error(L,"expected equal length arrays");
        for(size_t i=0;i<ids.size();i++){
            int type=kind(ids[i]);if(type<Normal || type>UV)luaL_error(L,"invalid corner attribute");
            atVertex(L,m,fs[i],vs[i])[type-1]=ids[i];
        }
        return result(L,call,0);
    }
    int type=channel();
    bool face=k=="BatchGetFaceAttributes",corners=k=="BatchGetVertexFaceAttributes";
    if((face && type==Face) || (!face && type==Vertex) || (corners && type==Face))engineError(L,"%s: Enum.MeshAttribute.%s is not supported",string(k).c_str(),types[type]);
    auto ids=readIds(L,m,3,face?Face:Vertex);
    Ids fs;
    if(corners){fs=readIds(L,m,4,Face);if(fs.size()!=ids.size())luaL_error(L,"expected equal length arrays");}
    lua_newtable(L);
    for(size_t i=0;i<ids.size();i++){
        if(corners)lua_pushnumber(L,double(atVertex(L,m,fs[i],ids[i])[type-1]));
        else pushNumbers(L,face?faceValues(L,m,ids[i],type):related(L,m,ids[i],type));
        lua_rawseti(L,-2,int(i+1));
    }
    resultTable(L,owner,call,"attributes");return 1;
}

int bone(lua_State* L,Mesh& m,int owner,string_view k,const string& call){
    auto byName=[&](string_view name)->Id{
        work(L,m.joints.size());
        for(auto& [id,b]:m.joints)if(b.name==name)return id;
        return 0;
    };
    auto name=[&](int i){
        luaL_checktype(L,i,LUA_TSTRING);auto n=bytes(L,i);
        if(n.size()>4096)luaL_error(L,"bone name too long");
        reserve(L,n.size());return string(n);
    };
    auto parent=[&](int i,Id self){
        Id p=rawId(L,i);
        if(p)checked(L,m,p,Bone);
        for(Id j=p;j;j=m.joints.at(j).parent){
            work(L);if(j==self)luaL_error(L,"cyclic bone parent");
        }
        return p;
    };
    if(k=="GetBones")return array(L,owner,call,all(L,m,Bone));
    if(k=="GetBoneByName"){
        auto n=name(2);Id id=byName(n);
        if(!id)engineError(L,"No bone named \"%s\"",n.c_str());
        return number(L,call,double(id));
    }
    if(k=="AddBone"){
        if(lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
        luaL_checktype(L,2,LUA_TTABLE);
        auto field=[&](const char* key){lua_pushstring(L,key);lua_rawget(L,2);};
        Joint b;
        field("Name");b.name=name(-1);
        if(byName(b.name))engineError(L,"EditableMesh Error: Bone name already exists in the mesh");
        field("CFrame");if(lua_isnil(L,-1))engineError(L,"Missing bone CFrame value");
        b.pose=requireEngine(L,-1,Frame);b.pose.name=0;
        field("Virtual");if(lua_isnil(L,-1))engineError(L,"Missing bone Virtual value");
        b.virt=lua_toboolean(L,-1);
        field("ParentId");if(!lua_isnil(L,-1))b.parent=parent(-1,0);
        Id id=add(L,m,Bone);m.joints.emplace(id,std::move(b));
        return number(L,call,double(id));
    }
    if(k.find("Vertex")!=string_view::npos){
        auto& v=checked(L,m,rawId(L,2),Vertex);
        if(k=="GetVertexBones")return array(L,owner,call,v.bones);
        if(k=="GetVertexBoneWeights"){pushNumbers(L,v.weights);resultTable(L,owner,call,"weights");return 1;}
        if(k=="SetVertexBones"){
            auto ids=readIds(L,m,3,Bone);
            if(ids.size()>4)engineError(L,"Too many bone ids provided");
            reserve(L,ids.size()*12);
            v.bones=std::move(ids);v.weights.resize(v.bones.size());
        }else{
            if(count(L,3)!=int(v.bones.size()))engineError(L,"Number of bone weights provided does not match number of bone ids");
            std::vector<float> weights;
            for(int i=1;i<=int(v.bones.size());i++){
                lua_rawgeti(L,3,i);
                float v=std::clamp(float(luaL_checknumber(L,-1)),0.f,1.f);
                weights.push_back(std::min(255.f,std::floor(256*v))/255.f);
                lua_pop(L,1);
            }
            v.weights=std::move(weights);
        }
        return result(L,call,0);
    }
    Id id=arg(L,m,2,Bone);
    auto& b=m.joints.at(id);
    if(k=="GetBoneCFrame")return pushEngine(L,b.pose,call);
    if(k=="GetBoneName"){lua_pushlstring(L,b.name.data(),b.name.size());return result(L,call);}
    if(k=="GetBoneParent")return number(L,call,double(b.parent));
    if(k=="GetBoneIsVirtual"){lua_pushboolean(L,b.virt);return result(L,call);}
    if(k=="SetBoneParent")b.parent=parent(3,id);
    if(k=="SetBoneCFrame"){b.pose=requireEngine(L,3,Frame);b.pose.name=0;}
    if(k=="SetBoneName"){
        auto next=name(3);
        if(next!=b.name && byName(next))engineError(L,"EditableMesh Error: Bone name already exists in the mesh");
        b.name=next;
    }
    if(k=="SetBoneIsVirtual"){luaL_checktype(L,3,LUA_TBOOLEAN);b.virt=lua_toboolean(L,3);}
    if(k=="RemoveBone"){
        for(auto& [child,x]:m.joints)if(x.parent==id)x.parent=b.parent;
        for(auto& [key,v]:m.pools[Vertex].items){
            work(L,v.bones.size()+1);
            for(size_t i=v.bones.size();i-->0;)if(v.bones[i]==id){
                v.bones.erase(v.bones.begin()+i);v.weights.erase(v.weights.begin()+i);
            }
        }
        for(auto& [key,poses]:m.poses){
            work(L,poses.size()+1);
            poses.erase(std::remove_if(poses.begin(),poses.end(),[&](auto& p){return p.first==id;}),poses.end());
        }
        m.joints.erase(id);erase(m,id);
    }
    return result(L,call,0);
}
int facs(lua_State* L,Mesh& m,int owner,string_view k,const string& call){
    bool corrective=k.find("Corrective")!=string_view::npos;
    int g=descriptorGroup("FacsActionUnit");
    if(k=="GetFacsPoses" || k=="GetFacsCorrectivePoses"){
        lua_newtable(L);int n=0;
        for(auto& [actions,pose]:m.poses){
            work(L,actions.size());
            if((actions.size()>1)!=corrective || pose.empty())continue;
            if(corrective){
                lua_newtable(L);int j=0;
                for(int a:actions){pushEnum(L,g,a);lua_rawseti(L,-2,++j);}
            }else pushEnum(L,g,actions.front());
            lua_rawseti(L,-2,++n);
        }
        resultTable(L,owner,call,"poses");return 1;
    }
    std::vector<int> actions;
    if(corrective){
        int n=count(L,2);
        if(n<2 || n>64)luaL_error(L,"invalid corrective actions");
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,2,i);actions.push_back(descriptorEnum(L,-1,"FacsActionUnit",""));lua_pop(L,1);
        }
        std::sort(actions.begin(),actions.end());
    }else actions.push_back(descriptorEnum(L,2,"FacsActionUnit",""));
    if(k.substr(0,3)=="Get"){
        lua_newtable(L);lua_newtable(L);int i=0;
        auto it=m.poses.find(actions);
        if(it!=m.poses.end())for(auto& [id,pose]:it->second){
            work(L);lua_pushnumber(L,double(id));lua_rawseti(L,-3,++i);
            pushEngine(L,pose,"");lua_rawseti(L,-2,i);
        }
        return result(L,call,2);
    }
    bool single=k=="SetFacsBonePose";
    auto ids=single?Ids{arg(L,m,3,Bone)}:readIds(L,m,3,Bone);
    if(!single && count(L,4)!=int(ids.size()))luaL_error(L,"expected matching pose arrays");
    reserve(L,256+ids.size()*sizeof(Engine)+actions.size()*sizeof(int));
    std::vector<std::pair<Id,Engine>> values;
    for(size_t i=0;i<ids.size();i++){
        if(!m.joints.at(ids[i]).virt)engineError(L,"Only virtual bones can be used in Facs Poses, unable to use bone \"%s\", id %s",
            m.joints.at(ids[i]).name.c_str(),std::to_string(ids[i]).c_str());
        if(!single)lua_rawgeti(L,4,int(i+1));
        auto cf=requireEngine(L,single?4:-1,Frame);cf.name=0;
        if(!single)lua_pop(L,1);
        if(cf.p!=V3{} || cf.r!=axes)values.emplace_back(ids[i],cf);
    }
    auto& pose=m.poses[actions];
    if(!single)pose=std::move(values);
    else{
        work(L,pose.size());
        pose.erase(std::remove_if(pose.begin(),pose.end(),[&](auto& x){return x.first==ids[0];}),pose.end());
        if(!values.empty())pose.push_back(values.front());
    }
    return result(L,call,0);
}

int mesh(lua_State* L,Mesh& m,int owner,string_view k,const string& call){
    if(k=="MergeVertices"){
        float tolerance=float(luaL_checknumber(L,2));
        if(!std::isfinite(tolerance) || tolerance<0)luaL_error(L,"invalid tolerance");
        auto& vertices=m.pools[Vertex].items;
        std::map<Id,Id> merged;
        std::map<Id,int> counts;
        for(auto& [id,v]:vertices){
            if(merged.count(id))continue;
            for(auto it=vertices.upper_bound(id);it!=vertices.end();++it){
                work(L);
                if(!merged.count(it->first) && len3(sub3(v.p,it->second.p))<=tolerance){
                    merged[it->first]=id;++counts[id];
                }
            }
        }
        for(auto& [id,f]:m.pools[Face].items){
            work(L,f.corners.size());
            for(auto& c:f.corners)if(merged.count(c[0]))c[0]=merged.at(c[0]);
        }
        lua_newtable(L);
        for(auto [from,to]:merged)if(counts[to]>1){
            lua_pushnumber(L,double(from));lua_pushnumber(L,double(to));lua_rawset(L,-3);
        }
        resultTable(L,owner,call,"merged");return 1;
    }
    if(k=="Clear" || k=="Destroy"){m=Mesh{};return result(L,call,0);}
    if(k=="IdDebugString"){
        auto id=rawId(L,2);
        auto gen=id/(8*stride);
        auto s=string(1,"?vncufb?"[kind(id)])+std::to_string(id%stride);
        if(gen)s+=","+std::to_string(gen+1);
        lua_pushstring(L,s.c_str());return result(L,call);
    }
    if(k.substr(0,5)=="Batch")return batch(L,m,owner,k,call);
    if(k.find("Facs")!=string_view::npos)return facs(L,m,owner,k,call);
    if(k.find("Bone")!=string_view::npos)return bone(L,m,owner,k,call);
    if(k=="GetSize" || k=="GetCenter" || k=="RaycastLocal" || k.substr(0,4)=="Find")return geometry(L,m,owner,k,call);
    if(k=="AddTriangle" || k=="AddFace"){
        int length=k=="AddTriangle"?3:lua_gettop(L)-1;
        if(lua_istable(L,2))engineError(L,"AddFace takes vertex IDs as separate arguments, e.g. AddFace(v0, v1, v2).");
        if(length>1024)luaL_error(L,"too many face vertices");
        Ids ids;for(int i=0;i<length;i++)ids.push_back(arg(L,m,i+2,Vertex));
        return number(L,call,double(addFace(L,m,ids)));
    }
    if(k=="RemoveFace"){erase(m,arg(L,m,2,Face));return result(L,call,0);}
    if(k=="RemoveUnused")return array(L,owner,call,unused(L,m));
    if(k=="Triangulate"){triangulate(L,m);return result(L,call,0);}
    if(k=="GetAdjacentVertices" || k=="GetAdjacentFaces")
        return array(L,owner,call,adjacent(L,m,arg(L,m,2,k=="GetAdjacentFaces"?Face:Vertex)));
    if(k=="GetVertices" || k=="GetNormals" || k=="GetColors" || k=="GetUVs" || k=="GetFaces")
        return array(L,owner,call,all(L,m,k=="GetVertices"?Vertex:k=="GetFaces"?Face:k=="GetColors"?Color:k=="GetUVs"?UV:Normal));
    if(k=="ResetNormal"){checked(L,m,rawId(L,2),Normal).automatic=true;return result(L,call,0);}
    if(k=="GetColorAlpha" || k=="SetColorAlpha"){
        auto& c=checked(L,m,rawId(L,2),Color);
        if(k=="GetColorAlpha")return number(L,call,c.alpha);
        c.alpha=quant(luaL_checknumber(L,3));return result(L,call,0);
    }
    int type=k.find("Color")!=string_view::npos?Color:k.find("Normal")!=string_view::npos?Normal:
        k.find("UV")!=string_view::npos?UV:k=="GetVertexFaces"?Face:Vertex;
    bool get=k.substr(0,3)=="Get";
    auto suffix=k.substr(3);
    if(suffix.substr(0,9)=="FacesWith" || suffix.substr(0,12)=="VerticesWith"){
        bool generic=k.find("Attribute")!=string_view::npos;
        Id id=arg(L,m,2,generic?0:type);
        int target=suffix[0]=='F'?Face:Vertex;
        auto ids=related(L,m,id,target,generic);
        if(generic && target==Face && kind(id)!=Vertex){
            // Generic lookup starts at the most recently linked corner
            // and follows that vertex's incident faces. Typed lookups
            // above instead enumerate every occurrence of the attribute.
            auto corners=related(L,m,id,Vertex);
            auto direct=related(L,m,id,Face);
            ids.clear();
            if(!corners.empty()){
                ids=related(L,m,corners.front(),Face);
                auto first=std::find(ids.begin(),ids.end(),direct.front());
                if(first!=ids.end())std::rotate(ids.begin(),first,ids.end());
            }
        }
        return array(L,owner,call,ids);
    }
    if(suffix=="VertexFaces" || suffix=="VertexColors" || suffix=="VertexNormals" || suffix=="VertexUVs")
        return array(L,owner,call,related(L,m,arg(L,m,2,Vertex),type));
    if(suffix.substr(0,10)=="VertexFace"){
        auto& slot=atVertex(L,m,arg(L,m,3,Face),arg(L,m,2,Vertex));
        if(get)return number(L,call,double(slot[type-1]));
        slot[type-1]=arg(L,m,4,type);
        m.pools[Face].items.at(rawId(L,3)).changed=++m.sequence;
        return result(L,call,0);
    }
    if(suffix.substr(0,4)=="Face"){
        Id face=arg(L,m,2,Face);
        if(get)return array(L,owner,call,faceValues(L,m,face,type));
        setFace(L,m,face,readIds(L,m,3,type),type);return result(L,call,0);
    }
    if(k.substr(0,3)=="Add"){
        Item item;setValue(L,item,type,2,type==Color?3:0);
        return number(L,call,double(add(L,m,type,item)));
    }
    auto id=arg(L,m,2,type);
    if(get){value(L,m,id);return result(L,call);}
    setValue(L,m.pools[type].items.at(id),type,3);return result(L,call,0);
}

int coordinate(lua_State* L,float x){
    if(!(x>=-65536 && x<=65536))luaL_error(L,"invalid pixel coordinate");
    return int(x);
}
using Pixel=std::array<unsigned char,4>;
unsigned char byte(double v){
    if(!(v>0))return 0;
    return static_cast<unsigned char>(std::min(255.,v));
}
int mode(lua_State* L,int i,string_view type,string_view fallback){
    return itemsDB[descriptorEnum(L,i,type,fallback)].value;
}
Pixel ink(lua_State* L){
    auto c=uiValue(L,4);
    if(!c || c->kind!=UiKind::Color)luaL_error(L,"expected Color3");
    float t=lua_isnoneornil(L,5)?0:float(luaL_checknumber(L,5));
    return {byte(c->v[0]*256),byte(c->v[1]*256),byte(c->v[2]*256),byte((1.f-t)*256)};
}
void paint(Image& im,int x,int y,Pixel src,int blend,int lock,double coverage=1){
    if(x<0 || x>=im.width || y<0 || y>=im.height || coverage<=0)return;
    auto p=im.pixels.data()+4*(y*im.width+x);
    const double a=src[3]/255.,b=p[3]/255.;
    V3 normal{};
    if(blend==6){
        for(int i=0;i<3;i++)normal[i]=std::floor((src[i]*src[3]+p[i]*(255-src[3]))/255.)-127.5;
        normal=normalized(normal);
    }
    for(int j=0;j<4;j++){
        if((lock==2 && j==3) || (lock==3 && j!=3))continue;
        double d=p[j],s=src[j],out=s;
        auto change=[&](double mixed){return j==3?mixed:d+std::trunc((mixed-d)*a);};
        switch(blend){
        case 1:{
            double alpha=a+b*(1-a);
            out=j==3?255*alpha:alpha>0?(s*a+d*b*(1-a))/alpha:0;
            break;
        }
        case 2:break;
        case 3:out=std::min(255.,d+(j==3?s:std::floor(s*a)));break;
        case 4:out=std::ceil(d*s/255.);break;
        case 5:out=std::floor((s*src[3]+d*(255-src[3]))/255.);break;
        case 6:out=j==3?std::floor((s*src[3]+d*(255-src[3]))/255.):128+127.5*normal[j];break;
        case 7:out=std::max(0.,d-(j==3?s:std::floor(s*a)));break;
        case 8:out=change(std::min(s,d));break;
        case 9:out=change(std::max(s,d));break;
        case 10:out=change(255-std::floor((255-s)*(255-d)/255.));break;
        case 11:case 13:{
            double mix=(blend==11?d:s)<128?std::floor(2*s*d/255.):255-std::floor(2*(255-s)*(255-d)/255.);
            out=change(mix);break;
        }
        case 12:{
            double u=d/255.,v=s/255.;
            double curve=u<=.25?((16*u-12)*u+4)*u:std::sqrt(u);
            double mix=v<.5?u-(1-2*v)*u*(1-u):u+(2*v-1)*(curve-u);
            out=change(std::floor(mix*255));break;
        }
        case 14:out=change(std::abs(s-d));break;
        }
        p[j]=byte(d+coverage*(out-d));
    }
}
int drawImage(lua_State* L,Image& im,string_view k,const string& call,int x,int y){
    bool transform=k=="DrawImageTransformed";
    int index=transform?5:3;
    auto& s=session(L);
    auto obj=object(L,index);
    if(!obj || !s.images.count(obj->id))luaL_error(L,"expected EditableImage");
    auto& source=*s.images.at(obj->id);
    if(!source.width)luaL_error(L,"image destroyed");
    int blend=5,lock=1;
    double sx=1,sy=1,angle=0,px=0,py=0;
    if(transform){
        auto scale=v2(L,3);sx=scale[0];sy=scale[1];angle=luaL_checknumber(L,4)*3.141592653589793/180;
        if(!std::isfinite(sx) || !std::isfinite(sy) || !std::isfinite(angle) || sx==0 || sy==0)
            luaL_error(L,"invalid image transform");
        px=source.width*.5;py=source.height*.5;
        if(!lua_isnoneornil(L,6)){
            luaL_checktype(L,6,LUA_TTABLE);
            auto get=[&](const char* key){lua_pushstring(L,key);lua_rawget(L,6);return !lua_isnil(L,-1);};
            if(get("PivotPoint")){auto pivot=v2(L,-1);px=pivot[0];py=pivot[1];}
            if(get("CombineType"))blend=mode(L,-1,"ImageCombineType","AlphaBlend");
            if(get("AlphaBlendType"))lock=mode(L,-1,"ImageAlphaType","Default");
        }
    }else{
        blend=mode(L,4,"ImageCombineType","AlphaBlend");
        lock=mode(L,5,"ImageAlphaType","Default");
    }
    work(L,size_t(im.width)*im.height);
    std::vector<unsigned char> snapshot;
    if(&source==&im)snapshot=source.pixels;
    auto data=snapshot.empty()?source.pixels.data():snapshot.data();
    double co=std::cos(angle),si=std::sin(angle);
    for(int j=0;j<im.height;j++)for(int i=0;i<im.width;i++){
        double a=i+.5-x,b=j+.5-y;
        double u=(co*a+si*b)/sx+px,v=(-si*a+co*b)/sy+py;
        if(!(u>=0 && v>=0 && u<source.width && v<source.height))continue;
        Pixel col;std::memcpy(col.data(),data+4*(int(v)*source.width+int(u)),4);
        paint(im,i,j,col,blend,lock);
    }
    return result(L,call,0);
}
int stroke(lua_State* L,Image& im,string_view k,const string& call,int x,int y){
    if(k=="DrawLine" && (x<0 || y<0))engineError(L,"EditableImage:DrawLine expects p1 to be greater than or equal to 0, 0");
    if(x<0 || y<0 || x>=im.width || y>=im.height)luaL_error(L,"drawing origin out of bounds");
    auto col=ink(L);
    int blend=mode(L,6,"ImageCombineType","Overwrite"),lock=mode(L,8,"ImageAlphaType","Default");
    bool aa=mode(L,7,"AntiAliasing","Enabled")!=0;
    if(k=="DrawCircle"){
        int r=coordinate(L,float(luaL_checknumber(L,3)));
        if(r<1)engineError(L,"EditableImage:DrawCircle expects radius must be > 0");
        int x0=std::max(0,x-r),y0=std::max(0,y-r),x1=std::min(im.width-1,x+r),y1=std::min(im.height-1,y+r);
        work(L,size_t(x1-x0+1)*(y1-y0+1));
        for(int j=y0;j<=y1;j++)for(int i=x0;i<=x1;i++){
            double d=std::hypot(i-x,j-y);
            if(!aa || d<=r-1){if(d<=r)paint(im,i,j,col,blend,lock);continue;}
            if(d>=r)continue;
            double alpha=r-d;
            paint(im,i,j,col,blend,lock,alpha*alpha*(3-2*alpha));
        }
    }else{
        auto end=v2(L,3);
        int x2=coordinate(L,end[0]),y2=coordinate(L,end[1]);
        if(x2<0 || y2<0 || x2>=im.width || y2>=im.height)luaL_error(L,"line endpoint out of bounds");
        bool steep=std::abs(x2-x)<std::abs(y2-y);
        if(steep){std::swap(x,y);std::swap(x2,y2);}
        if(x>x2){std::swap(x,x2);std::swap(y,y2);}
        work(L,x2-x+1);
        auto plot=[&](int i,int j,double coverage){
            paint(im,steep?j:i,steep?i:j,col,blend,lock,aa?coverage:1);
        };
        for(int i=x;i<=x2;i++){
            double v=x2==x?y:y+double(y2-y)*(i-x)/(x2-x);
            int low=int(std::floor(v));double f=v-low;
            double opacity=x!=x2 && (i==x || i==x2)?.5:1.;
            plot(i,low,(1-f)*opacity);
            if(f>0)plot(i,low+1,f*opacity);
        }
    }
    return result(L,call,0);
}
int image(lua_State* L,Image& im,string_view k,const string& call){
    if(k=="Destroy"){
        im=Image{1,1,std::vector<unsigned char>(4)};
        pushVec(L,Vec{2,{1,1}});property(L,object(L,1),"Size",-1);lua_pop(L,1);
        return result(L,call,0);
    }
    if(!im.width)luaL_error(L,"image destroyed");
    auto pos=v2(L,2);int x=coordinate(L,pos[0]),y=coordinate(L,pos[1]);
    if(k=="DrawImage" || k=="DrawImageTransformed")return drawImage(L,im,k,call,x,y);
    if(k=="DrawLine" || k=="DrawCircle")return stroke(L,im,k,call,x,y);
    auto size=v2(L,3);int w=coordinate(L,size[0]),h=coordinate(L,size[1]);
    if((x<0 || y<0) && k=="DrawRectangle")engineError(L,"EditableImage:DrawRectangle expects position.X and position.Y to be greater than or equal to 0");
    if(x<0 || y<0)engineError(L,"EditableImage:%s expects position.X and position.Y to be greater than 0",string(k).c_str());
    if(w<1 || h<1)engineError(L,"EditableImage:%s expects size.X and size.Y to be greater than 0",string(k).c_str());
    if(x+w>im.width || y+h>im.height)engineError(L,"EditableImage:%s expects position + size to be within EditableImage bounds",string(k).c_str());
    size_t row=size_t(w)*4,n=row*h;
    work(L,size_t(w)*h);
    if(k=="DrawRectangle"){
        auto c=ink(L);
        int blend=mode(L,6,"ImageCombineType","Overwrite"),lock=mode(L,7,"ImageAlphaType","Default");
        for(int i=0;i<h;i++)for(int j=0;j<w;j++)paint(im,x+j,y+i,c,blend,lock);
        return result(L,call,0);
    }
    bool read=k=="ReadPixelsBuffer";
    void* buf=read?lua_newbuffer(L,n):lua_tobuffer(L,4,&n);
    if(!buf || n!=row*h)engineError(L,"EditableImage:WritePixelsBuffer expects buffer length to equal size.X * size.Y * 4 bytes");
    for(int i=0;i<h;i++){
        auto ptr=im.pixels.data()+4*((y+i)*im.width+x);
        auto data=static_cast<unsigned char*>(buf)+i*row;
        if(read)std::memcpy(data,ptr,row);else std::memcpy(ptr,data,row);
    }
    return result(L,call,read?1:0);
}

const char* family(const string& cls,string_view k){
    if(cls=="AssetService" && (k=="CreateEditableMesh" || k=="CreateEditableImage"))return "AssetService";
    if(cls=="EditableImage" && (k=="Destroy" || k=="WritePixelsBuffer" || k=="ReadPixelsBuffer" ||
       k=="DrawRectangle" || k=="DrawLine" || k=="DrawCircle" || k=="DrawImage" || k=="DrawImageTransformed"))return "EditableImage";
    if(cls=="EditableMesh"){
        static const std::set<string_view> methods={"AddBone","AddColor","AddFace","AddNormal","AddTriangle",
            "AddUV","AddVertex","BatchAdd","BatchGetFaceAttributes","BatchGetValues",
            "BatchGetVertexAttributes","BatchGetVertexFaceAttributes","BatchRemove","BatchSetFaceAttributes","BatchSetValues",
            "BatchSetVertexFaceAttributes","Clear","Destroy","FindClosestPointOnSurface","FindClosestVertex",
            "FindVerticesWithinSphere","GetAdjacentFaces","GetAdjacentVertices","GetBoneByName","GetBoneCFrame",
            "GetBoneIsVirtual","GetBoneName","GetBoneParent","GetBones","GetCenter",
            "GetColor","GetColorAlpha","GetColors","GetFaceColors","GetFaceNormals",
            "GetFaceUVs","GetFaceVertices","GetFaces","GetFacesWithAttribute","GetFacesWithColor",
            "GetFacesWithNormal","GetFacesWithUV","GetFacsCorrectivePose","GetFacsCorrectivePoses","GetFacsPose",
            "GetFacsPoses","GetNormal","GetNormals","GetPosition","GetSize",
            "GetUV","GetUVs","GetVertexBoneWeights","GetVertexBones","GetVertexColors",
            "GetVertexFaceColor","GetVertexFaceNormal","GetVertexFaceUV","GetVertexFaces","GetVertexNormals",
            "GetVertexUVs","GetVertices","GetVerticesWithAttribute","GetVerticesWithColor","GetVerticesWithNormal",
            "GetVerticesWithUV","IdDebugString","MergeVertices","RaycastLocal","RemoveBone",
            "RemoveFace","RemoveUnused","ResetNormal","SetBoneCFrame","SetBoneIsVirtual",
            "SetBoneName","SetBoneParent","SetColor","SetColorAlpha","SetFaceColors",
            "SetFaceNormals","SetFaceUVs","SetFaceVertices","SetFacsBonePose","SetFacsCorrectivePose",
            "SetFacsPose","SetNormal","SetPosition","SetUV","SetVertexBoneWeights",
            "SetVertexBones","SetVertexFaceColor","SetVertexFaceNormal","SetVertexFaceUV","Triangulate"};
        if(methods.count(k))return "EditableMesh";
    }
    return nullptr;
}
int invoke(lua_State* L,int id,const string& cls,string_view k,const string& call){
    auto& s=session(L);
    if((cls=="EditableMesh" && !s.meshes.count(id)) || (cls=="EditableImage" && !s.images.count(id)))
        luaL_error(L,"expected a local editable resource");
    if(cls=="EditableMesh")return mesh(L,*s.meshes.at(id),id,k,call);
    if(cls=="EditableImage")return image(L,*s.images.at(id),k,call);
    bool pixels=k=="CreateEditableImage";
    int w=512,h=512;
    if(!lua_isnoneornil(L,2)){
        luaL_checktype(L,2,LUA_TTABLE);
        if(pixels){
            lua_pushliteral(L,"Size");lua_rawget(L,2);
            if(!lua_isnil(L,-1)){
                auto size=v2(L,-1);w=coordinate(L,size[0]);h=coordinate(L,size[1]);
                if(w<1 || h<1)engineError(L,"AssetService:CreateEditableImage expects size.X and size.Y to be positive");
                if(w>2048 || h>2048)engineError(L,"AssetService:CreateEditableImage expects size.X and size.Y to be less than 2048");
            }
            lua_pop(L,1);
        }
    }
    auto label=makeObject(L,{},pixels?"image":"mesh");
    auto obj=object(L,-1);
    instance(L,obj,pixels?"EditableImage":"EditableMesh");
    s.tree.at(obj->id).local=true;
    if(pixels){
        reserve(L,size_t(w)*h*4);
        auto img=std::make_shared<Image>();img->width=w;img->height=h;img->pixels.resize(w*h*4);
        s.images.emplace(obj->id,img);
        pushVec(L,Vec{2,{float(w),float(h)}});property(L,obj,"Size",-1);
    }else{
        reserve(L,sizeof(Mesh));
        s.meshes.emplace(obj->id,std::make_shared<Mesh>());
        lua_pushboolean(L,false);property(L,obj,"FixedSize",-1);
    }
    lua_pop(L,1);
    emit(L,"call","local "+label+" = "+call);s.producers[obj->id]=s.events;
    return 1;
}
} // namespace editable
