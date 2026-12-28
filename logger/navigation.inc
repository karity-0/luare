// Local flat-surface navigation. The session owns no Studio navigation mesh.
// A visibility graph routes between expanded footprints on one supporting floor.
namespace navigation {
const char* family(const string& cls,string_view op){
    if(cls=="PathfindingService" && (op=="FindPathAsync" || op=="ComputeRawPathAsync" || op=="ComputeSmoothPathAsync"))return "PathfindingService";
    if(cls=="Path" && (op=="ComputeAsync" || op=="CheckOcclusionAsync" || op=="GetWaypoints" || op=="GetPointCoordinates"))return "Path";
    return nullptr;
}
using Route=Session::Route;
void work(lua_State* L,size_t n){
    if((session(L).navWork+=n)>4000000)stop(session(L),"pathfinding work budget",L);
}
struct Box {V3 low,high;string_view material;};
std::vector<Box> geometry(lua_State* L){
    auto& s=session(L);
    work(L,s.tree.size());
    std::vector<Box> out;
    for(auto& [id,state]:s.tree){
        if(!localPart(s,id))continue;
        int root=worldMethods::root(s,id);
        if(!root || s.classes.at(root)!="Workspace" || !worldMethods::flag(L,id,"CanCollide"))continue;
        int f=worldMethods::fieldTable(L,id);
        auto cf=partFrame(L,f,"CFrame");
        lua_getfield(L,f,"Size");auto half=times3(readV(L,-1),.5);lua_pop(L,1);
        lua_getfield(L,f,"Material");
        auto e=enumHandle(L,-1);
        string_view material=e && e->item>=0?itemsDB[e->item].name:"Plastic";
        lua_pop(L,2);
        V3 r{};
        for(int i=0;i<3;i++)for(int j=0;j<3;j++)r[j]+=std::abs(cf.r[i][j])*half[i];
        if(sweep::finite(cf.p) && sweep::finite(r))
            out.push_back({sub3(cf.p,r),plus3(cf.p,r),material});
    }
    return out;
}
bool inside(const Box& floor,V3 p,double r){
    return p[0]>=floor.low[0]+r && p[0]<=floor.high[0]-r &&
           p[2]>=floor.low[2]+r && p[2]<=floor.high[2]-r;
}
bool crosses(V3 a,V3 b,const Box& box){
    double nearT=0,farT=1;
    for(int j:{0,2}){
        double delta=b[j]-a[j];
        if(std::abs(delta)<1e-10){
            if(a[j]<=box.low[j] || a[j]>=box.high[j])return false;
            continue;
        }
        double x=(box.low[j]-a[j])/delta,y=(box.high[j]-a[j])/delta;
        nearT=std::max(nearT,std::min(x,y));farT=std::min(farT,std::max(x,y));
    }
    return nearT+1e-9<farT;
}
void solve(lua_State* L,Route& path,V3 a,V3 b){
    if(len3(sub3(a,b))>3000)engineError(L,"PathfindingService: path request is too long.");
    path.points.clear();
    if(!sweep::finite(a) || !sweep::finite(b) || (a[0]==b[0] && a[2]==b[2]))return;
    auto boxes=geometry(L);
    const Box* floor=nullptr;
    double best=std::numeric_limits<double>::infinity();
    for(auto& box:boxes){
        if(!inside(box,a,path.radius) || !inside(box,b,path.radius))continue;
        double gap=std::max(std::abs(a[1]-box.high[1]),std::abs(b[1]-box.high[1]));
        if(gap<=64 && gap<best){best=gap;floor=&box;}
    }
    if(!floor)return;
    a[1]=b[1]=floor->high[1];path.material=floor->material;
    std::vector<Box> blocks;
    for(auto box:boxes){
        if(box.high[1]<=a[1] || box.low[1]>=a[1]+path.height)continue;
        for(int j:{0,2}){box.low[j]-=path.radius;box.high[j]+=path.radius;}
        if(box.low[0]>floor->high[0] || box.high[0]<floor->low[0] ||
           box.low[2]>floor->high[2] || box.high[2]<floor->low[2])continue;
        blocks.push_back(box);
    }
    auto clear=[&](V3 p,V3 q){
        work(L,blocks.size()+1);
        for(auto& block:blocks)if(crosses(p,q,block))return false;
        return true;
    };
    std::vector<V3> nodes={a,b};
    if(!clear(a,b)){
        if(blocks.size()>64)stop(session(L),"pathfinding obstacle budget",L);
        for(auto& block:blocks)for(double z:{block.high[2],block.low[2]})for(double x:{block.low[0],block.high[0]}){
            V3 corner{x,a[1],z};
            if(inside(*floor,corner,path.radius))nodes.push_back(corner);
        }
    }
    size_t n=nodes.size();
    std::vector<double> cost(n,std::numeric_limits<double>::infinity());
    std::vector<size_t> parent(n,n);
    std::vector<bool> used(n);
    cost[0]=0;
    for(size_t step=0;step<n;step++){
        size_t k=n;
        for(size_t i=0;i<n;i++)if(!used[i] && (k==n || cost[i]<cost[k]))k=i;
        if(k==n || !std::isfinite(cost[k]))return;
        if(k==1)break;
        used[k]=true;
        for(size_t i=0;i<n;i++)if(!used[i]){
            double next=cost[k]+len3(sub3(nodes[i],nodes[k]));
            if(next<cost[i] && clear(nodes[i],nodes[k])){cost[i]=next;parent[i]=k;}
        }
    }
    std::vector<size_t> route;
    for(size_t j=1;j!=0;j=parent[j]){
        if(j>=n || route.size()>=n)return;
        route.push_back(j);
    }
    path.points.push_back(a);
    for(auto it=route.rbegin();it!=route.rend();++it){
        V3 start=path.points.back(),end=nodes[*it],delta=sub3(end,start);
        double length=len3(delta);
        for(double d=path.spacing;d<length;d+=path.spacing){
            if(path.points.size()>=8192)stop(session(L),"pathfinding waypoint budget",L);
            path.points.push_back(plus3(start,times3(delta,d/length)));
        }
        path.points.push_back(end);
    }
    if((session(L).navPoints+=path.points.size())>131072)stop(session(L),"pathfinding storage budget",L);
}
int points(lua_State* L,int id,Route& r,bool waypoints,const string& call){
    auto& s=session(L);work(L,r.points.size());
    if((s.navReads+=r.points.size())>131072)stop(s,"pathfinding read budget",L);
    lua_createtable(L,int(r.points.size()),0);
    int index=0;
    for(auto pos:r.points){
        ++index;
        if(!waypoints)pushVec(L,asVec(pos));
        else{
            auto p=static_cast<Waypoint*>(lua_newuserdatatagged(L,sizeof(Waypoint)+r.material.size(),61));
            p->len=r.material.size();std::memcpy(p+1,r.material.data(),p->len);
            for(int j=0;j<3;j++)p->pos[j]=float(pos[j]);
            p->action=itemIndex(descriptorGroup("PathWaypointAction"),"Walk");
            s.valueNames.push_back("PathWaypoint.new("+vectorText(asVec(pos))+", Enum.PathWaypointAction.Walk, "+quote(r.material)+")");
            p->name=int(s.valueNames.size());s.valueOrigins[p->name]=s.events+1;
            luaL_getmetatable(L,"KarityWaypoint");lua_setmetatable(L,-2);
        }
        lua_rawseti(L,-2,index);
    }
    resultTable(L,id,call,waypoints?"waypoints":"points");return 1;
}
int invoke(lua_State* L,int id,const string& cls,string_view k,const string& call){
    auto& s=session(L);
    if(k=="GetWaypoints" || k=="GetPointCoordinates")return points(L,id,s.navRoutes[id],k=="GetWaypoints",call);
    if(k=="CheckOcclusionAsync"){
        deviceValues::require(L,2);
        if(!lua_isnumber(L,2) && !lua_isboolean(L,2))engineError(L,"Unable to cast %s to int",localData::castName(L,2));
        double idx=lua_isboolean(L,2)?lua_toboolean(L,2):std::round(lua_tonumber(L,2));
        auto& p=s.navRoutes[id];
        if(!p.points.empty() && !(idx>=1 && idx<=p.points.size()))engineError(L,"Start point value is invalid");
        lua_pushinteger(L,-1);return scene::returned(L,call);
    }
    if(k=="ComputeRawPathAsync" || k=="ComputeSmoothPathAsync")terrainGrid::number(L,4);
    V3 b=sweep::vector(L,3),a=sweep::vector(L,2);
    bool create=cls=="PathfindingService";
    if(create){
        if(len3(sub3(a,b))>3000)engineError(L,"PathfindingService: path request is too long.");
        lua_settop(L,1);localObjects::path(L,call);id=object(L,-1)->id;
    }
    auto& path=s.navRoutes[id];
    solve(L,path,a,b);
    auto obj=object(L,create?-1:1);
    pushDefaultEnum(L,"PathStatus",path.points.empty()?"NoPath":"Success");
    property(L,obj,"Status",-1);lua_pop(L,1);
    if(create)return 1;
    return scene::done(L,call);
}
} // namespace navigation
