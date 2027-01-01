// Headless projection and local primitive queries. No OS pointer or host scene.
namespace camera {
constexpr float pi=3.14159265358979323846f;
void init(lua_State* L,Object* obj,bool current){
    auto put=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
    bool startup=current && session(L).clientStartup;
    // Before the first render the camera viewport and Mouse.ViewSize differ.
    pushVec(L,current && !startup?Vec{2,{1280,720,0}}:Vec{2,{1,1,0}});put("ViewportSize");
    Engine cf;
    cf.p=startup?V3{0,0.390434444f,-4.51195717f}:V3{0,20,20};
    const float tilt=0.707106829f;
    cf.r={{{1,-0.f,0},{0,tilt,-tilt},{-0.f,tilt,tilt}}};
    pushEngine(L,cf,"");put("CFrame");
    Engine focus;focus.p={0,0,-5};
    pushEngine(L,focus,"");put("Focus");
    lua_pushnumber(L,70);put("FieldOfView");
    lua_pushnumber(L,-.5);put("NearPlaneZ");
    pushDefaultEnum(L,"CameraType","Fixed");put("CameraType");
    pushDefaultEnum(L,"FieldOfViewMode","Vertical");put("FieldOfViewMode");
}
V3 advance(V3 o,V3 d,float dist){
    for(int i=0;i<3;++i)o[i]=float(o[i])+float(d[i])*dist;
    return o;
}
// Optional, host-supplied viewport events. Coordinates are viewport pixels.
// Rendering never reads the host display or operating system pointer.
bool addView(Session& s,string_view text){
    if(s.views.size()>=256)return false;
    std::array<int,8> v{};
    auto p=text.data(),end=p+text.size();
    for(size_t i=0;i<v.size();++i){
        auto parsed=std::from_chars(p,end,v[i]);
        if(parsed.ec!=std::errc())return false;
        p=parsed.ptr;
        if(i+1<v.size() && (p==end || *p++!=','))return false;
    }
    auto [frame,w,h,x,y,top,bottom,nearMM]=v;
    if(p!=end || frame<0 || w<1 || h<1 || w>32768 || h>32768 ||
        x< -65536 || x>65536 || y< -65536 || y>65536 ||
        top<0 || bottom<0 || top>=h || bottom>=h-top || nearMM<=0 || nearMM>100000)return false;
    return s.views.emplace(frame,ViewInput{w,h,x,y,top,bottom,nearMM*.001f}).second;
}
const ViewInput* currentInput(Session& s){
    if(s.views.empty())return nullptr;
    double index=std::floor(s.now/s.frameTime()+1e-7);
    auto it=s.views.upper_bound(int(std::clamp(index,0.,2147483647.)));
    return it==s.views.begin()?nullptr:&std::prev(it)->second;
}
const ViewInput* inputFor(lua_State* L,Object* obj){
    auto& s=session(L);
    auto input=currentInput(s);
    if(!input || !s.services.count("Workspace"))return nullptr;
    lua_getref(L,s.services.at("Workspace"));
    lua_getref(L,object(L,-1)->fields);
    lua_getfield(L,-1,"CurrentCamera");
    bool current=object(L,-1)==obj;
    lua_pop(L,3);
    return current?input:nullptr;
}
int readInput(lua_State* L,string_view cls,string_view k,const string& path){
    const auto v=cls=="Camera"?inputFor(L,object(L,1)):currentInput(session(L));
    if(!v)return -1;
    if(cls=="Camera"){
        if(k=="ViewportSize")pushVec(L,Vec{2,{float(v->width),float(v->height),0}});
        else if(k=="NearPlaneZ")lua_pushnumber(L,-v->nearDepth);
        else return -1;
    }else if(k=="X")lua_pushinteger(L,v->x);
    else if(k=="Y")lua_pushinteger(L,v->y-v->top);
    else if(k=="ViewSizeX")lua_pushinteger(L,v->width);
    else if(k=="ViewSizeY")lua_pushinteger(L,v->height-v->top-v->bottom);
    else return -1;
    emit(L,"read","do local _ = "+path+" end");
    return 1;
}


struct View {
    Engine pose;
    float w=1,h=1,slope=1,fov=70,nearDepth=.5f,inset=0;
    View(lua_State* L,Object* obj){
        lua_getref(L,obj->fields);
        pose=partFrame(L,-1,"CFrame");
        lua_getfield(L,-1,"ViewportSize");
        if(auto v=vec(L,-1)){w=v->v[0];h=v->v[1];}
        lua_pop(L,1);
        lua_getfield(L,-1,"FieldOfView");
        if(auto v=inputFor(L,obj)){
            w=float(v->width);h=float(v->height);nearDepth=v->nearDepth;inset=float(v->top);
        }
        fov=float(lua_tonumber(L,-1));
        float angle=fov*pi/360.f;
        slope=float(std::tan(double(angle)));
        lua_pop(L,2);
    }
    Engine ray(float x,float y,float depth)const{
        float focal=.5f*h/slope;
        V3 offset={(x-.5f*w)/focal,(.5f*h-y)/focal,-1};
        Engine r{Beam};
        r.d=frameUnit(frameRotate(pose.r,offset));
        auto local=frameRotate(transposed(pose.r),r.d);
        float distance=-nearDepth/float(local[2]);
        r.p=advance(pose.p,r.d,distance+depth);
        return r;
    }
};
bool method(string_view op){
    return op=="ScreenPointToRay" || op=="ViewportPointToRay" ||
           op=="WorldToScreenPoint" || op=="WorldToViewportPoint";
}
int project(lua_State* L,string_view op,const string& call){
    View view(L,object(L,1));
    if(op=="ScreenPointToRay" || op=="ViewportPointToRay"){
        auto x=float(luaL_checknumber(L,2)),y=float(luaL_checknumber(L,3));
        if(op=="ScreenPointToRay")y+=view.inset;
        return pushEngine(L,view.ray(x,y,float(luaL_optnumber(L,4,0))),call);
    }
    V3 v=frameRotate(transposed(view.pose.r),sub3(readV(L,2),view.pose.p));
    float z=-float(v[2]),scale=.5f*view.h/(z*view.slope);
    float x=.5f*view.w+float(v[0])*scale,y=.5f*view.h-float(v[1])*scale;
    vectorResult(L,{x,op=="WorldToScreenPoint"?y-view.inset:y,z},call);
    lua_pushboolean(L,z>0 && x>=0 && x<=view.w && y>=0 && y<=view.h);
    return 2;
}

// Clip a segment in object space against half-spaces and a sphere or
// infinite cylinder. Only a strictly interior entry along the segment counts.
bool intersect(V3 o,V3 d,V3 half,string_view shape,double& limit,V3& normal){
    double entry=0,exit=limit;
    V3 face{};
    auto clip=[&](V3 n,double bound){
        double den=inner3(n,d),num=bound-inner3(n,o);
        if(den==0)return num>=0;
        double t=float(num)*(1.f/float(den));
        if(den>0)exit=std::min(exit,t);
        else if(t>entry){entry=t;face=n;}
        return entry<exit;
    };
    bool cylinder=shape=="Cylinder";
    if(cylinder || shape=="Ball"){
        double radius=std::min(half[1],half[2]);
        if(cylinder){
            if(!clip(axes[0],half[0]) || !clip({-1,0,0},half[0]))return false;
            o[0]=d[0]=0;
        }
        else radius=std::min(radius,half[0]);
        double a=inner3(d,d),b=inner3(o,d),c=inner3(o,o)-radius*radius;
        if(a==0){if(c>0)return false;}
        else{
            double disc=b*b-a*c;
            if(!(disc>=0))return false;
            double t=(-b-std::sqrt(disc))/a;
            exit=std::min(exit,(-b+std::sqrt(disc))/a);
            if(t>entry){entry=t;face=plus3(o,times3(d,t));}
        }
    }else{
        for(int i=0;i<3;++i)
            if(!clip(axes[i],half[i]) || !clip(times3(axes[i],-1),half[i]))return false;
        if(shape=="Wedge" && !clip({0,half[2],-half[1]},0))return false;
        if(shape=="CornerWedge" && (!clip({-half[1],half[0],0},0) || !clip({0,half[2],half[1]},0)))return false;
    }
    if(!(entry>0 && entry<exit))return false;
    normal=frameUnit(face);
    limit=entry;
    return true;
}

template<class Visit>
void visitParts(lua_State* L,int root,const QuerySettings& q,bool pointer,Visit visit){
    auto& s=session(L);
    std::unordered_map<int,int> mask;
    auto charge=[&](){if(++s.rayWork>4000000)stop(s,"scene query budget",L);};
    for(int i=0;i<3;++i)for(int id:q.lists[i]){charge();mask[id]|=1<<i;}
    struct Node {int id,flags;};
    std::vector<Node> stack{{root,0}};
    while(!stack.empty()){
        auto [id,flags]=stack.back();stack.pop_back();
        charge();
        if(pointer && id!=root && s.tree.at(id).sceneJoin==s.sceneEpoch)continue;
        if(auto it=mask.find(id);it!=mask.end())flags|=it->second;
        if((flags&2) || (!q.include && (flags&1)))continue;
        if(auto it=s.children.find(id);it!=s.children.end())
            for(int child:it->second)stack.push_back({child,flags});
        if((q.include && !(flags&1)) || (q.set[2] && !(flags&4)) || !localPart(s,id))continue;
        lua_getref(L,s.tree.at(id).ref);
        lua_getref(L,object(L,-1)->fields);
        auto flag=[&](const char* key){
            lua_getfield(L,-1,key);
            bool value=lua_toboolean(L,-1);lua_pop(L,1);return value;
        };
        if(!flag("CanCollide") && (q.respect || !flag("CanQuery"))){lua_pop(L,2);continue;}
        if(!worldMethods::filterPart(L,root,id,q.group)){lua_pop(L,2);continue;}
        auto cf=partFrame(L,-1,"CFrame");
        lua_getfield(L,-1,"Size");
        auto half=times3(readV(L,-1),.5);
        lua_pop(L,1);
        string_view shape=s.classes.at(id);
        if(shape=="WedgePart")shape="Wedge";
        if(shape=="CornerWedgePart")shape="CornerWedge";
        lua_getfield(L,-1,"Shape");
        if(auto e=enumHandle(L,-1);e && e->item>=0)shape=itemsDB[e->item].name;
        lua_pop(L,1);
        bool done=visit(id,cf,half,shape);
        lua_pop(L,2);
        if(done)break;
    }
}

RayResult cast(lua_State* L,int root,V3 origin,V3 delta,const QuerySettings& q,bool pointer=false){
    auto& s=session(L);
    RayResult hit{};
    // Workspace queries synchronize newly attached geometry. Mouse reads
    // see the last synchronized tree plus live transforms and removals.
    if(s.sceneTime!=s.now || (!pointer && s.classes.at(root)=="Workspace")){
        s.sceneTime=s.now;
        ++s.sceneEpoch;
    }
    double distance=pointer?10000.:len3(delta);
    if(!(distance>0 && std::isfinite(distance)))return hit;
    auto direction=frameUnit(delta);
    visitParts(L,root,q,pointer,[&](int id,const Engine& cf,V3 half,string_view shape){
        Basis inv=transposed(cf.r);
        V3 n{};
        auto localOrigin=frameRotate(inv,sub3(origin,cf.p));
        auto localDirection=frameRotate(inv,direction);
        if(intersect(localOrigin,localDirection,half,shape,distance,n)){
            hit.id=id;
            // Keep the intersection in object space until the last transform.
            auto point=advance(localOrigin,localDirection,float(distance));
            hit.p=advance(cf.p,frameRotate(cf.r,point),1);
            V3 displacement=sub3(hit.p,origin);
            float x=displacement[0],y=displacement[1],z=displacement[2];
            hit.distance=std::sqrt(x*x+y*y+z*z);
            hit.normal=frameRotate(cf.r,n);
            for(auto& value:hit.normal)if(value==0)value=0;
            int axis=0;
            for(int i=1;i<3;++i)if(std::abs(n[i])>std::abs(n[axis]))axis=i;
            hit.face=axis+(n[axis]<0?3:0);
            lua_getfield(L,-1,"Material");
            if(auto e=enumHandle(L,-1);e && e->item>=0)hit.material=e->item;
            lua_pop(L,1);
        }
        return false;
    });
    return hit;
}
int resultRead(lua_State* L){
    auto r=rayResult(L,1);
    if(!r || lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected RaycastResult field");
    auto k=bytes(L,2);
    auto path=show(L,1)+"."+string(k);
    if(k=="Position" || k=="Normal")return vectorResult(L,k=="Position"?r->p:r->normal,path);
    if(k=="Instance")lua_getref(L,session(L).tree.at(r->id).ref);
    else if(k=="Material")pushEnum(L,int(catalog(typesDB,"Material")-typesDB),r->material);
    else if(k=="Distance")lua_pushnumber(L,r->distance);
    else luaL_error(L,"%s is not a valid member of RaycastResult",lua_tostring(L,2));
    emit(L,"read","do local _ = "+path+" end");
    return 1;
}
int resultText(lua_State* L){
    auto r=rayResult(L,1);
    if(!r)luaL_error(L,"expected RaycastResult");
    auto text="RaycastResult{"+session(L).tree.at(r->id).name+" @ "+spatialVector(r->p)+
        "; normal = "+spatialVector(r->normal)+"; material = "+string(itemsDB[r->material].name)+"}";
    lua_pushlstring(L,text.data(),text.size());
    return 1;
}
void prepare(lua_State* L){
    luaL_newmetatable(L,"KarityRayResult");
    bindValueSlot(L,"__index",resultRead);
    bindValueSlot(L,"__tostring",resultText);
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
}
int raycast(lua_State* L,int id,const string& call){
    V3 origin=readV(L,2),delta=readV(L,3);
    QuerySettings defaults;
    const QuerySettings* q=&defaults;
    if(!lua_isnoneornil(L,4)){
        auto arg=queryValue(L,4);
        if(!arg || arg->overlap)luaL_error(L,"expected RaycastParams");
        q=&session(L).queries.at(arg->slot);
    }
    auto r=cast(L,id,origin,delta,*q);
    if(!r.id){lua_pushnil(L);emit(L,"call",call+" -- nil");return 1;}
    r.name=namedValue(L,call,"raycast");
    *static_cast<RayResult*>(lua_newuserdatatagged(L,sizeof(RayResult),59))=r;
    luaL_getmetatable(L,"KarityRayResult");lua_setmetatable(L,-2);
    return 1;
}
int mouse(lua_State* L,string_view k,const string& path){
    if(k!="UnitRay" && k!="Origin" && k!="Hit" && k!="Target" && k!="TargetSurface")return -1;
    auto& s=session(L);
    lua_getref(L,s.services.at("Workspace"));
    auto world=object(L,-1);
    lua_getref(L,world->fields);
    lua_getfield(L,-1,"CurrentCamera");
    auto obj=object(L,-1);
    if(!obj || !s.classes.count(obj->id) || s.classes.at(obj->id)!="Camera")
        engineError(L,"No current camera");
    View view(L,obj);
    lua_pop(L,3);
    lua_getref(L,object(L,1)->fields);
    lua_getfield(L,-1,"X");lua_getfield(L,-2,"Y");
    auto input=currentInput(s);
    auto ray=input?view.ray(float(input->x),float(input->y),0)
                  :view.ray(float(lua_tonumber(L,-2)),float(lua_tonumber(L,-1)),0);
    lua_pop(L,2);
    lua_getfield(L,-1,"TargetFilter");
    QuerySettings filter;
    if(auto item=object(L,-1))filter.lists[0].push_back(item->id);
    lua_pop(L,2);
    if(k=="UnitRay")return pushEngine(L,ray,path);
    Engine frame;
    frame.p=ray.p;
    frame.r=facing(sub3(advance(ray.p,ray.d,1),ray.p),axes[1],true);
    if(k=="Origin")return pushEngine(L,frame,path);
    auto hit=cast(L,world->id,ray.p,ray.d,filter,true);
    if(k=="Hit"){
        frame.p=hit.id?hit.p:advance(ray.p,ray.d,10000);
        return pushEngine(L,frame,path);
    }
    if(k=="TargetSurface"){
        constexpr const char* faces[]={"Right","Top","Back","Left","Bottom","Front"};
        pushDefaultEnum(L,"NormalId",faces[hit.face]);
    }else if(hit.id)lua_getref(L,s.tree.at(hit.id).ref);
    else lua_pushnil(L);
    emit(L,"read","do local _ = "+path+" end");
    return 1;
}
} // namespace camera
