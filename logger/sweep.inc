// Support mapping for translations of convex parts in a local WorldRoot.
// The simplex carries points on the stationary shape as well as differences.
namespace sweep {
bool handles(string_view k){
    return k=="Blockcast" || k=="Spherecast" || k=="Shapecast" || k=="BulkMoveTo";
}
struct Body {
    Engine pose;
    V3 half{};
    string_view type="Block";
    V3 support(V3 world)const{
        V3 d=rotate3(transposed(pose.r),world);
        auto coord=[&](int axis){return half[axis]<0?half[axis]:d[axis]>0?half[axis]:d[axis]<0?-half[axis]:0.;};
        V3 point{coord(0),coord(1),coord(2)};
        if(type=="Ball")point=times3(normalized(d),std::min({half[0],half[1],half[2]}));
        else if(type=="Cylinder"){
            point=times3(normalized({0,d[1],d[2]}),std::min(half[1],half[2]));
            point[0]=coord(0);
        }else if(type=="Wedge" || type=="CornerWedge"){
            // A triangular prism and a rectangular pyramid respectively.
            auto [x,y,z]=half;
            point={coord(0),-y,coord(2)};
            V3 high={type=="Wedge"?coord(0):x,y,type=="Wedge"?z:-z};
            if(inner3(high,d)>inner3(point,d))point=high;
        }
        return plus3(pose.p,rotate3(pose.r,point));
    }
};
struct Vertex { V3 diff,point; };
struct Simplex {
    std::array<Vertex,4> vertices{};
    int n=0;
    V3 nearest{},contact{};
    // Minimize distance to the origin over the vertices, edges and triangle
    // interiors. Keep only the winning face for the next support direction.
    bool reduce(){
        double best=std::numeric_limits<double>::infinity();
        int keep=0;
        auto test=[&](int i,int j,int k,double u,double v){
            if(u<0 || v<0 || u+v>1)return;
            auto mix=[&](V3 a,V3 b,V3 c){
                return plus3(a,plus3(times3(sub3(b,a),u),times3(sub3(c,a),v)));
            };
            auto& a=vertices[i];auto& b=vertices[j];auto& c=vertices[k];
            auto p=mix(a.diff,b.diff,c.diff);
            double dist=inner3(p,p);
            if(dist<best){
                best=dist;nearest=p;contact=mix(a.point,b.point,c.point);
                keep=(1<<i)|(1<<j)|(1<<k);
            }
        };
        bool inside=n==4;
        for(int i=0;i<n;++i){
            auto a=vertices[i].diff;
            test(i,i,i,0,0);
            for(int j=i+1;j<n;++j){
                auto u=sub3(vertices[j].diff,a);
                double len=inner3(u,u);
                if(len>0)test(i,j,i,-inner3(a,u)/len,0);
                for(int k=j+1;k<n;++k){
                    auto v=sub3(vertices[k].diff,a),normal=cross3(u,v);
                    double denom=inner3(normal,normal);
                    if(denom<=1e-26){inside=false;continue;}
                    if(n==4 && inner3(a,normal)*inner3(sub3(vertices[6-i-j-k].diff,a),normal)>=0)inside=false;
                    test(i,j,k,inner3(cross3(v,a),normal)/denom,inner3(cross3(a,u),normal)/denom);
                }
            }
        }
        int size=0;
        for(int i=0;i<n;i++)if(keep&(1<<i))vertices[size++]=vertices[i];
        n=size;
        return inside || best<1e-16;
    }
};
bool intersect(lua_State* L,const Body& moving,const Body& target,V3 dir,double& limit,V3& normal,V3& contact){
    V3 axis=sub3(moving.pose.p,target.pose.p);
    double along=std::clamp(-inner3(axis,dir),0.,limit);
    if(len3(plus3(axis,times3(dir,along)))>len3(moving.half)+len3(target.half)+1e-6)return false;
    double t=0;
    Simplex simplex;
    V3 separating{};
    for(int iteration=0;iteration<80;++iteration){
        if(++session(L).rayWork>4000000)stop(session(L),"convex query budget",L);
        auto unit=normalized(axis);
        V3 q=target.support(unit);
        V3 w=plus3(sub3(moving.support(times3(unit,-1)),q),times3(dir,t));
        double gap=inner3(w,unit);
        if(gap>1e-10){
            double approach=-inner3(dir,unit);
            if(approach<1e-12)return false;
            double dt=gap/approach;
            t+=dt;
            if(t>=limit-1e-9)return false;
            separating=unit;
            auto step=times3(dir,dt);
            w=plus3(w,step);
            for(int j=0;j<simplex.n;++j)simplex.vertices[j].diff=plus3(simplex.vertices[j].diff,step);
        }
        if(simplex.n>=4)return false;
        simplex.vertices[simplex.n++]={w,q};
        // A curved surface can converge to a nonzero single-precision
        // residual. Accept a stalled simplex only within the spatial tolerance.
        double prior=inner3(axis,axis);
        bool inside=simplex.reduce();
        double next=inner3(simplex.nearest,simplex.nearest);
        if(inside || (next<1e-12 && next>=prior*(1.-1e-7))){
            if(t<=1e-8)return false;
            limit=t;normal=separating;contact=simplex.contact;
            return true;
        }
        axis=simplex.nearest;
    }
    return false;
}
bool finite(V3 v){return std::isfinite(v[0]) && std::isfinite(v[1]) && std::isfinite(v[2]);}
const char* castName(lua_State* L,int i){
    if(auto q=queryValue(L,i))return q->type();
    if(auto e=engine(L,i);e && e->kind==Frame)return "CoordinateFrame";
    return localData::castName(L,i);
}
V3 vector(lua_State* L,int i){
    deviceValues::require(L,i);
    auto v=vec(L,i);
    if(!v || v->dims!=3)engineError(L,"Unable to cast %s to Vector3",castName(L,i));
    return readV(L,i);
}
Engine frame(lua_State* L,int i){
    deviceValues::require(L,i);
    auto e=engine(L,i);
    if(!e || e->kind!=Frame)engineError(L,"Unable to cast %s to CoordinateFrame",castName(L,i));
    return *e;
}
void dimensions(lua_State* L,Body& b,V3 size){
    if(!finite(size))engineError(L,"Invalid size. Must contain finite values.");
    double side=*std::max_element(size.begin(),size.end());
    if(side>512.)engineError(L,"Attempt to shapecast with side length %s. The maximum side length is 512.000000.",std::to_string(side).c_str());
    b.half=times3(size,.5);
}
int cast(lua_State* L,int root,string_view op,const string& call){
    auto& s=session(L);
    bool part=op=="Shapecast",sphere=op=="Spherecast";
    Body body;
    int param=part?4:5,source=0;
    QuerySettings defaults;
    const QuerySettings* q=&defaults;
    V3 size{};
    if(part && !lua_isnoneornil(L,6))size=vector(L,6);
    if(part && !lua_isnoneornil(L,5))body.pose=frame(L,5);
    if(!lua_isnoneornil(L,param)){
        auto v=queryValue(L,param);
        if(!v || v->overlap)engineError(L,"Unable to cast %s to RaycastParams",castName(L,param));
        q=&s.queries.at(v->slot);
    }
    auto dir=vector(L,param-1);
    if(part){
        auto o=object(L,2);
        if(!o && !lua_isnoneornil(L,2))engineError(L,"Unable to cast value to Object");
        if(!o || !localPart(s,o->id))engineError(L,"Shapecast argument #1 expects a BasePart");
        source=o->id;
        const auto& cls=s.classes.at(source);
        int top=lua_gettop(L);
        bool usePose=lua_isnoneornil(L,5),useSize=lua_isnoneornil(L,6);
        int f=worldMethods::fieldTable(L,source);
        if(usePose)body.pose=partFrame(L,f,"CFrame");
        if(useSize){lua_getfield(L,f,"Size");size=readV(L,-1);lua_pop(L,1);}
        if(cls=="Part"){
            lua_getfield(L,f,"Shape");
            if(auto e=enumHandle(L,-1);e && e->item>=0)body.type=itemsDB[e->item].name;
        }else if(cls=="WedgePart")body.type="Wedge";
        else if(cls=="CornerWedgePart")body.type="CornerWedge";
        lua_settop(L,top);
        dimensions(L,body,size);
    }else if(sphere){
        deviceValues::require(L,3);
        if(!lua_isnumber(L,3) && !lua_isboolean(L,3))engineError(L,"Unable to cast %s to float",castName(L,3));
        float radius=lua_isboolean(L,3)?float(lua_toboolean(L,3)):float(lua_tonumber(L,3));
        body.pose.p=vector(L,2);
        if(!finite(body.pose.p))engineError(L,"Invalid position. Must contain finite values.");
        if(!std::isfinite(radius))engineError(L,"Invalid Radius. Must contain finite values.");
        if(radius<0)engineError(L,"Invalid Radius. Must be greater than or equal to 0, got %s.",std::to_string(radius).c_str());
        if(radius>256)engineError(L,"Attempt to spherecast with radius %s. The maximum radius is 256.000000.",std::to_string(radius).c_str());
        body.half={radius,radius,radius};body.type="Ball";
    }else{
        size=vector(L,3);body.pose=frame(L,2);
        dimensions(L,body,size);
    }
    if(!finite(body.pose.p) || !finite(body.pose.r[0]) || !finite(body.pose.r[1]) || !finite(body.pose.r[2]))
        engineError(L,"Invalid CFrame. Must contain finite values.");
    double limit=len3(dir);
    if(limit>1024.)engineError(L,"Attempt to shapecast with distance %s. The maximum distance is 1024.",std::to_string(limit).c_str());
    RayResult r{};
    if(limit>0 && (s.classes.at(root)=="Workspace" || inModel(s,root))){
        dir=times3(dir,1./limit);
        s.sceneTime=s.now;++s.sceneEpoch;
        camera::visitParts(L,root,*q,false,[&](int id,const Engine& cf,V3 half,string_view shape){
            if(id==source)return false;
            if(!intersect(L,body,Body{cf,half,shape},dir,limit,r.normal,r.p))return false;
            r.id=id;r.distance=float(limit);
            lua_getfield(L,-1,"Material");
            if(auto m=enumHandle(L,-1);m && m->item>=0)r.material=m->item;
            lua_pop(L,1);
            return false;
        });
    }
    if(!r.id){lua_pushnil(L);emit(L,"call",call+" -- nil");return 1;}
    r.name=namedValue(L,call,"hit");
    *static_cast<RayResult*>(lua_newuserdatatagged(L,sizeof(RayResult),59))=r;
    luaL_getmetatable(L,"KarityRayResult");lua_setmetatable(L,-2);
    return 1;
}
// Validate the entire batch before publishing any transforms. Listeners
// see the final pose of every moved part, including duplicate entries.
int bulk(lua_State* L,const string& call){
    auto& s=session(L);
    bool only=false;
    if(!lua_isnoneornil(L,4))
        only=itemsDB[deviceValues::item(L,4,"BulkMoveMode")].name=="FireCFrameChanged";
    deviceValues::require(L,3);
    if(!lua_istable(L,3) || offlineAssets::dictionary(L,3))engineError(L,"Unable to cast %s to Array",castName(L,3));
    if(!lua_istable(L,2))engineError(L,"Expected table argument, got %s",luaL_typename(L,2));
    int parts=lua_objlen(L,2),frames=lua_objlen(L,3);
    if(parts!=frames)engineError(L,"Length of part list (%d) and length of CFrame list (%d) do not match.",parts,frames);
    if(parts>8192 || (s.boundsWork+=parts+1)>1000000)stop(s,"bulk move budget",L);
    std::vector<int> order;
    std::unordered_map<int,int> sources;
    for(int i=1;i<=parts;++i){
        lua_rawgeti(L,2,i);
        auto obj=object(L,-1);
        if(!obj || !s.tree.count(obj->id))engineError(L,"Unable to cast value to Object");
        int id=obj->id;
        if(!localPart(s,id))engineError(L,"Can only call BulkMoveTo on BaseParts, partList[%d] is a %s.",i,s.classes.at(id).c_str());
        lua_pop(L,1);
        lua_rawgeti(L,3,i);
        auto value=engine(L,-1);
        if(!value || value->kind!=Frame)engineError(L,"CFrame list must only contain CFrames, cframeList[%d] is a %s.",i,castName(L,lua_gettop(L)));
        lua_pop(L,1);
        if(!sources.count(id))order.push_back(id);
        sources[id]=i;
    }
    std::vector<int> moved;
    emit(L,"call",call);
    const std::vector<string> keys={"CFrame","Position","Rotation","Orientation"};
    for(int id:order){
        int f=worldMethods::fieldTable(L,id);
        lua_rawgeti(L,3,sources.at(id));
        auto pose=*engine(L,-1);
        auto old=partFrame(L,f,"CFrame");
        if(old.r==pose.r && old.p==pose.p){lua_pop(L,2);continue;}
        lua_setfield(L,f,"CFrame");
        pushVec(L,asVec(pose.p));lua_setfield(L,f,"Position");
        for(auto field:{"Rotation","Orientation"}){
            auto angles=extractEuler(pose.r,field[0]=='O'?"YXZ":"XYZ");
            pushVec(L,asVec(times3(angles,180./3.14159265358979323846)));lua_setfield(L,f,field);
        }
        lua_pop(L,1);
        for(const auto& key:keys){
            s.derivedFields[{id,key}]=s.events;
            s.lastPartWrite[{id,key}]=s.events;
        }
        moved.push_back(id);
    }
    for(int id:moved)publishProperties(L,id,keys,only,0,0,[](const string&){});
    return 0;
}
}
