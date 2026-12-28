// A solid is a disjoint set of convex cells in the output part's local frame.
// Clip each polygon against a plane, then close the cut with a new planar face.
namespace solid {
using Face=std::vector<V3>;
using Cell=std::vector<Face>;
using Cells=std::vector<Cell>;
constexpr double eps=1e-8;
struct Plane {V3 n;double d;};
struct Operand {int id;Engine local;bool negative;};
struct Shape {
    Cells cells;
    std::vector<Operand> history;
    V3 size{},offset{},centroid{};
    double volume=0;
    size_t vertices=0;
};
void work(lua_State* L,size_t n){
    auto& s=session(L);
    if(n>16000000 || (s.solidWork+=n)>16000000)stop(s,"solid computation budget",L);
}
void charge(lua_State* L,size_t n){
    auto& s=session(L);
    if(n>1200000 || (s.solidVertices+=n)>1200000)stop(s,"solid vertex budget",L);
}
V3 scaled(V3 p,V3 scale){for(int i=0;i<3;i++)p[i]*=scale[i];return p;}
V3 transformed(const Engine& cf,V3 p){return plus3(cf.p,rotate3(cf.r,p));}
V3 mean(const Face& f){
    V3 v{};for(auto& p:f)v=plus3(v,p);
    return f.empty()?V3{}:times3(v,1./f.size());
}
V3 axis(const Face& f){
    V3 normal{};
    for(size_t i=2;i<f.size();i++)
        normal=plus3(normal,cross3(sub3(f[i-1],f[0]),sub3(f[i],f[0])));
    return normalized(normal);
}
void unique(Face& f,V3 p){
    for(auto& x:f)if(len3(sub3(p,x))<eps)return;
    f.push_back(p);
}
Face sorted(Face f,V3 n){
    auto mid=mean(f);
    auto u=normalized(cross3(n,std::abs(n[0])<.8?axes[0]:axes[1]));
    auto v=cross3(n,u);
    auto angle=[&](V3 x){x=sub3(x,mid);return std::atan2(inner3(x,v),inner3(x,u));};
    std::sort(f.begin(),f.end(),[&](V3 a,V3 b){return angle(a)<angle(b);});
    return f;
}
void validate(lua_State* L,V3 p){
    for(double x:p)if(!(std::abs(x)<=1e12))engineError(L,"Invalid local geometry");
}
struct Bounds {
    V3 lo{1e100,1e100,1e100},hi{-1e100,-1e100,-1e100};
    void add(V3 p){for(int j=0;j<3;++j){lo[j]=std::min(lo[j],p[j]);hi[j]=std::max(hi[j],p[j]);}}
    V3 size()const{return sub3(hi,lo);}
    V3 center()const{return times3(plus3(hi,lo),.5);}
};
Bounds bounds(const Cell& cell){
    Bounds b;for(auto& f:cell)for(auto p:f)b.add(p);return b;
}
bool overlaps(const Bounds& a,const Bounds& b,double tol=0){
    for(int j=0;j<3;j++)if(a.hi[j]+tol<b.lo[j] || b.hi[j]+tol<a.lo[j])return false;
    return true;
}
Cell clip(lua_State* L,const Cell& cell,Plane plane){
    bool in=false,out=false;
    for(auto& f:cell){
        work(L,f.size());
        for(auto x:f){
            double d=inner3(plane.n,x)-plane.d;
            in|=d < -eps;out|=d > eps;
        }
    }
    if(!in)return {};
    if(!out)return cell;
    Cell result;Face cut;
    for(auto& f:cell){
        Face face;
        auto prev=f.back();
        double a=inner3(plane.n,prev)-plane.d;
        for(auto p:f){
            double b=inner3(plane.n,p)-plane.d;
            if((a < -eps && b > eps) || (a > eps && b < -eps)){
                auto hit=plus3(prev,times3(sub3(p,prev),a/(a-b)));
                face.push_back(hit);work(L,cut.size());unique(cut,hit);
            }
            if(b<=eps)face.push_back(p);
            if(std::abs(b)<=eps){work(L,cut.size());unique(cut,p);}
            prev=p;a=b;
        }
        if(face.size()>=3 && len3(axis(face))>0)result.push_back(std::move(face));
    }
    if(cut.size()>=3)result.push_back(sorted(std::move(cut),plane.n));
    if(result.size()<4)return {};
    return result;
}
void append(lua_State* L,Cells& set,Cell c){
    if(c.empty())return;
    if(set.size()>=2048)stop(session(L),"solid decomposition budget",L);
    for(auto& f:c)charge(L,f.size());
    set.push_back(std::move(c));
}
Plane planeOf(const Face& f){
    auto n=axis(f);return {n,inner3(f[0],n)};
}
// Partition A along each supporting plane of B. Each outside piece can be
// emitted immediately because the next plane only processes the inside.
void partition(lua_State* L,const Cell& a,const Cell& b,Cells& dst,bool difference){
    work(L,a.size()+b.size());
    if(!overlaps(bounds(a),bounds(b),-eps)){
        if(difference)append(L,dst,a);
        return;
    }
    Cell piece=a;
    for(auto& face:b){
        auto p=planeOf(face);
        if(difference)append(L,dst,clip(L,piece,{times3(p.n,-1),-p.d}));
        piece=clip(L,piece,p);
        if(piece.empty())return;
    }
    if(!difference)append(L,dst,std::move(piece));
}
void subtract(lua_State* L,Cells& a,const Cells& b){
    for(auto& cut:b){
        Cells next;
        for(auto& x:a)partition(L,x,cut,next,true);
        a=std::move(next);
        if(a.empty())break;
    }
}
void combine(lua_State* L,Cells& a,Cells b,string_view op){
    if(op=="SubtractAsync")subtract(L,a,b);
    else if(op=="IntersectAsync"){
        Cells result;
        for(auto& x:a)for(auto& y:b)partition(L,x,y,result,false);
        a=std::move(result);
    }else{
        subtract(L,b,a);
        for(auto& piece:b)append(L,a,std::move(piece));
    }
}
bool touching(lua_State* L,const Cell& a,const Cell& b){
    work(L,a.size()+b.size());
    if(!overlaps(bounds(a),bounds(b),eps))return false;
    for(auto& f:a){
        auto p=planeOf(f);
        for(auto& g:b){
            work(L,f.size()+g.size());
            if(inner3(p.n,axis(g))>-.9999999 || std::abs(inner3(g[0],p.n)-p.d)>eps)continue;
            auto separated=[&](const Face& src,const Face& other,V3 n){
                V3 prev=src.back();
                for(auto x:src){
                    auto edge=cross3(n,sub3(x,prev));
                    prev=x;
                    if(len3(edge)<eps)continue;
                    work(L,other.size());
                    bool any=false;
                    for(auto y:other)if(inner3(edge,sub3(y,x))>eps){any=true;break;}
                    if(!any)return true;
                }
                return false;
            };
            if(!separated(f,g,p.n) && !separated(g,f,axis(g)))return true;
        }
    }
    return false;
}
std::vector<Cells> components(lua_State* L,Cells cells,bool split){
    std::vector<Cells> groups;
    if(cells.empty())return groups;
    if(!split){groups.push_back(std::move(cells));return groups;}
    for(size_t i=0;i<cells.size();i++)if(!cells[i].empty()){
        Cells group;
        group.push_back(std::move(cells[i]));cells[i].clear();
        for(size_t j=0;j<group.size();j++){
            work(L,cells.size());
            for(size_t k=i+1;k<cells.size();k++)if(!cells[k].empty() && touching(L,group[j],cells[k])){
                group.push_back(std::move(cells[k]));cells[k].clear();
            }
        }
        groups.push_back(std::move(group));
    }
    return groups;
}
void measure(Shape& s){
    Bounds bound;
    for(auto& cell:s.cells){
        V3 origin=cell.front().front();
        for(auto& face:cell){
            for(auto p:face)bound.add(p);
            s.vertices+=face.size();
            for(size_t i=2;i<face.size();i++){
                auto a=face[0],b=face[i-1],c=face[i];
                double volume=std::abs(inner3(sub3(a,origin),cross3(sub3(b,origin),sub3(c,origin))))/6;
                s.centroid=plus3(s.centroid,times3(plus3(plus3(origin,a),plus3(b,c)),.25*volume));
                s.volume+=volume;
            }
        }
    }
    if(s.volume>0)s.centroid=times3(s.centroid,1/s.volume);
    s.size=bound.size();s.offset=bound.center();
}
// Small convex hulls for wedges and sweep segments. Extract the perimeter
// of a planar face, dropping interior points from the two endpoint shapes.
Face perimeter(Face points,V3 n){
    V3 u=normalized(cross3(n,std::abs(n[0])<.8?axes[0]:axes[1])),v=cross3(n,u);
    std::sort(points.begin(),points.end(),[&](V3 a,V3 b){
        double x=inner3(a,u),y=inner3(b,u);
        return x==y?inner3(a,v)<inner3(b,v):x<y;
    });
    Face loop;
    for(int side=0;side<2;side++){
        size_t start=loop.size();
        for(auto p:points){
            while(loop.size()>=start+2){
                auto a=loop[loop.size()-2],b=loop.back();
                if(inner3(cross3(sub3(b,a),sub3(p,a)),n)>1e-12)break;
                loop.pop_back();
            }
            loop.push_back(p);
        }
        loop.pop_back();std::reverse(points.begin(),points.end());
    }
    return loop;
}
Cell hull(lua_State* L,const Face& points){
    if(points.size()>64)stop(session(L),"solid hull budget",L);
    Cell result;
    std::set<std::vector<size_t>> seen;
    size_t count=points.size();
    for(auto& p:points)validate(L,p);
    for(size_t i=0;i<count;i++)for(size_t j=i+1;j<count;j++)for(size_t k=j+1;k<count;k++){
        work(L,count);
        V3 n=normalized(cross3(sub3(points[j],points[i]),sub3(points[k],points[i])));
        if(!len3(n))continue;
        bool below=false,above=false;
        std::vector<size_t> indices;
        for(size_t l=0;l<count;l++){
            double d=inner3(n,sub3(points[l],points[i]));
            if(d>eps)above=true;
            else if(d<-eps)below=true;
            else indices.push_back(l);
            if(below && above)break;
        }
        if(below==above || indices.size()<3 || !seen.insert(indices).second)continue;
        Face face;for(auto l:indices)face.push_back(points[l]);
        face=perimeter(std::move(face),above?times3(n,-1):n);
        if(face.size()>=3)result.push_back(std::move(face));
    }
    return result;
}
Cell primitive(lua_State* L,V3 h,string_view kind){
    // Project a six-by-six grid on each cube face onto the unit sphere.
    // Use the outward convex diagonal in each quadrant. The cylinder rim
    // uses the same projected grid at the equator.
    if(kind=="Ball"){
        Cell cell;
        double r=std::min({h[0],h[1],h[2]});
        for(int k=0;k<3;k++)for(int sign:{-1,1}){
            auto point=[&](int i,int j){
                V3 p{};
                p[k]=3*sign;p[(k+1)%3]=i;p[(k+2)%3]=j*sign;
                V3 v=normalized(p);
                for(auto& value:v)value=float(value);
                return times3(v,r);
            };
            for(int i=-3;i<3;i++)for(int j=-3;j<3;j++){
                auto a=point(i,j),b=point(i+1,j),c=point(i+1,j+1),d=point(i,j+1);
                if((i<0)==(j<0)){
                    cell.push_back({a,b,c});cell.push_back({a,c,d});
                }else{
                    cell.push_back({a,b,d});cell.push_back({b,c,d});
                }
            }
        }
        return cell;
    }
    if(kind=="Cylinder"){
        Cell cell;
        Face left,right;
        double r=std::min(h[1],h[2]);
        for(int k=0;k<4;k++)for(int j=-3;j<3;j++){
            V3 v{0,3.,double(j)};
            for(int t=0;t<k;t++)v={0,-v[2],v[1]};
            v=times3(normalized(v),r);
            left.push_back({-h[0],v[1],v[2]});
            right.push_back({h[0],v[1],v[2]});
        }
        for(size_t i=0;i<left.size();i++){
            auto j=(i+1)%left.size();
            cell.push_back({left[i],left[j],right[j],right[i]});
        }
        std::reverse(left.begin(),left.end());
        cell.push_back(std::move(left));cell.push_back(std::move(right));
        return cell;
    }
    Face points;
    for(int i:{-1,1})for(int j:{-1,1})for(int k:{-1,1}){
        if(j>0 && ((kind=="Wedge" && k<0) || (kind=="CornerWedge" && (i<0 || k>0))))continue;
        points.push_back({i*h[0],j*h[1],k*h[2]});
    }
    return hull(L,points);
}
Engine pose(lua_State* L,int id){
    int f=worldMethods::fieldTable(L,id);auto cf=partFrame(L,f,"CFrame");lua_pop(L,1);
    cf.name=0;return cf;
}
V3 sizeOf(lua_State* L,int id){
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,"Size");auto size=readV(L,-1);lua_pop(L,2);return size;
}
V3 ratio(const Shape& s,V3 size){
    for(int i=0;i<3;i++)size[i]=s.size[i]>eps?size[i]/s.size[i]:1;
    return size;
}
Cells load(lua_State* L,int id,Engine cf){
    auto& s=session(L);
    if(!localPart(s,id))engineError(L,"CSG: One of the primitives was of unknown type (error -4)");
    V3 size=sizeOf(L,id),scale{1,1,1};
    Cells cells;
    if(s.solids.count(id)){
        auto& shape=*s.solids.at(id);
        scale=ratio(shape,size);
        charge(L,shape.vertices);
        cells=shape.cells;
    }else{
        string_view kind=s.classes.at(id);
        if(kind=="Part"){
            int f=worldMethods::fieldTable(L,id);lua_getfield(L,f,"Shape");
            if(auto e=enumHandle(L,-1);e && e->item>=0)kind=itemsDB[e->item].name;
            lua_pop(L,2);
        }
        if((s.classes.at(id)!="Part" && isClass(s.classes.at(id),"Part")) || kind=="MeshPart")kind="Block";
        if(kind=="WedgePart")kind="Wedge";
        if(kind=="CornerWedgePart")kind="CornerWedge";
        if(kind!="Block" && kind!="Wedge" && kind!="CornerWedge" && kind!="Cylinder" && kind!="Ball")
            engineError(L,"CSG: One of the primitives was of unknown type (error -4)");
        append(L,cells,primitive(L,times3(size,.5),kind));
    }
    for(auto& cell:cells)for(auto& face:cell)for(auto& p:face){
        p=transformed(cf,scaled(p,scale));validate(L,p);
    }
    return cells;
}
// For curved sweeps, keep the visible triangle horizon instead of
// enumerating every supporting triple. All faces point away from core.
Cell sweepHull(lua_State* L,const Face& points){
    if(points.size()<=32)return hull(L,points);
    using Tri=std::array<size_t,3>;
    std::vector<Tri> faces;
    for(auto p:points)validate(L,p);
    auto farthest=[&](auto distance){
        double best=eps;
        size_t selected=0;
        for(size_t j=1;j<points.size();j++){
            double d=distance(sub3(points[j],points[0]));
            if(d>best){selected=j;best=d;}
        }
        return selected;
    };
    size_t b=farthest([](V3 p){return len3(p);});
    V3 edge=normalized(sub3(points[b],points[0]));
    size_t c=farthest([&](V3 p){return len3(cross3(edge,p));});
    V3 n=normalized(cross3(edge,sub3(points[c],points[0])));
    size_t d=farthest([&](V3 p){return std::abs(inner3(n,p));});
    if(!b || !c || !d)return {};
    auto core=mean({points[0],points[b],points[c],points[d]});
    auto normal=[&](Tri t){
        auto p=points[t[0]];
        return normalized(cross3(sub3(points[t[1]],p),sub3(points[t[2]],p)));
    };
    auto add=[&](Tri t){
        auto axis=normal(t);
        if(!len3(axis))return;
        if(inner3(sub3(core,points[t[0]]),axis)>0)std::swap(t[1],t[2]);
        faces.push_back(t);
    };
    add({0,b,c});add({0,c,d});add({0,d,b});add({b,d,c});
    for(size_t j=1;j<points.size();j++){
        if(j==b || j==c || j==d)continue;
        std::set<std::pair<size_t,size_t>> horizon;
        work(L,faces.size());
        size_t keep=0;
        for(auto tri:faces){
            if(inner3(sub3(points[j],points[tri[0]]),normal(tri))<=eps){
                faces[keep++]=tri;
                continue;
            }
            for(int k=0;k<3;k++){
                auto u=tri[k],v=tri[(k+1)%3];
                if(!horizon.erase({v,u}))horizon.insert({u,v});
            }
        }
        faces.resize(keep);
        for(auto [u,v]:horizon)add({u,v,j});
        if(faces.size()>4096)stop(session(L),"solid sweep face budget",L);
    }
    Cell result;
    for(auto t:faces)result.push_back({points[t[0]],points[t[1]],points[t[2]]});
    return result;
}
Cells sweepCells(lua_State* L,int id,const Engine& origin,const std::vector<Engine>& frames){
    auto cells=load(L,id,Engine{});
    Cells result;
    for(auto& c:cells){
        Face points;
        for(auto& f:c)for(auto p:f){
            work(L,points.size());unique(points,p);
            if(points.size()>512)stop(session(L),"solid sweep vertex budget",L);
        }
        Face previous;
        for(auto& frame:frames){
            Engine pose=compose(inverse(origin),frame);
            Face current;for(auto p:points)current.push_back(transformed(pose,p));
            if(!previous.empty()){
                for(auto p:current){work(L,previous.size());unique(previous,p);}
                auto section=sweepHull(L,previous);
                if(!section.empty())combine(L,result,Cells{std::move(section)},"UnionAsync");
            }
            previous=std::move(current);
        }
    }
    return result;
}
Cells fragment(lua_State* L,const Cells& source,const Face& sites,size_t i){
    Cells out;
    for(auto& cell:source){
        auto piece=cell;
        for(size_t j=0;j<sites.size() && !piece.empty();j++)if(i!=j){
            V3 n=normalized(sub3(sites[j],sites[i]));
            if(!len3(n)){if(j<i)piece.clear();continue;}
            piece=clip(L,piece,{n,inner3(times3(plus3(sites[i],sites[j]),.5),n)});
        }
        append(L,out,std::move(piece));
    }
    return out;
}
} // namespace solid
