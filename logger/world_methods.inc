// Per-world collision filters. No physics simulation or host scene access.
namespace worldMethods {
int root(Session& s,int id){
    while(id && s.tree.count(id)){
        if(isClass(s.classes.at(id),"WorldRoot"))return id;
        id=s.tree.at(id).parent;
    }
    return 0;
}
const char* family(Session& s,int id,const string& cls,string_view k){
    if(isClass(cls,"WorldRoot") && (k=="ArePartsTouchingOthers" || k=="GetPartBoundsInBox" || k=="GetPartBoundsInRadius" || k=="GetPartsInPart" ||
        k=="FindPartsInRegion3" || k=="findPartsInRegion3" || k=="FindPartsInRegion3WithIgnoreList" || k=="FindPartsInRegion3WithWhiteList" ||
        k=="IsRegion3Empty" || k=="IsRegion3EmptyWithIgnoreList" || k=="FindPartOnRay" || k=="findPartOnRay" ||
        k=="FindPartOnRayWithIgnoreList" || k=="FindPartOnRayWithWhitelist"))return "WorldRoot";
    if(cls=="PhysicsService" || isClass(cls,"WorldRoot")){
        if(k=="GetMaxCollisionGroups" || k=="GetRegisteredCollisionGroups" || k=="IsCollisionGroupRegistered" ||
           k=="CollisionGroupsAreCollidable" || k=="RegisterCollisionGroup" || k=="UnregisterCollisionGroup" ||
           k=="RenameCollisionGroup" || k=="CollisionGroupSetCollidable")
            return cls=="PhysicsService"?"PhysicsService":"WorldRoot";
        if(cls=="PhysicsService" && (k=="GetCollisionGroups" || k=="GetCollisionGroupId" || k=="GetCollisionGroupName" ||
            k=="CreateCollisionGroup" || k=="RemoveCollisionGroup" || k=="CollisionGroupContainsPart" || k=="SetPartCollisionGroup"))
            return "PhysicsService";
    }
    if(cls=="UserInputService" && (k=="GetStringForKeyCode" || k=="GetImageForKeyCode" || k=="IsGamepadButtonDown"))return "UserInputService";
    if(localPart(s,id) && (k=="GetConnectedParts" || k=="GetNoCollisionConstraints" || k=="GetJoints" ||
        k=="GetTouchingParts" || k=="Resize" || k=="resize" || k=="CanSetNetworkOwnership" ||
        k=="GetNetworkOwnershipAuto" || k=="CanCollideWith"))return "BasePart";
    if(cls=="Camera" && (k=="GetTiltSpeed" || k=="GetPanSpeed"))return "Camera";
    if(cls=="Model" && (k=="GetScale" || k=="ScaleTo" || k=="TranslateBy" || k=="move" || k=="MoveTo" || k=="PivotTo" || k=="SetPrimaryPartCFrame" ||
        k=="GetBoundingBox" || k=="GetExtentsSize" || k=="GetModelSize" || k=="GetModelCFrame" ||
        k=="GetPivot" || k=="GetPrimaryPartCFrame"))return "Model";
    return nullptr;
}
int fieldTable(lua_State* L,int id){
    lua_getref(L,session(L).tree.at(id).ref);
    lua_getref(L,object(L,-1)->fields);
    lua_remove(L,-2);
    return lua_gettop(L);
}
// For each intersecting pair in X/Z, find the vertical interval which
// would leave the translated model overlapping that obstacle.
double lift(lua_State* L,const std::vector<int>& children,int world,V3 offset){
    auto& s=session(L);
    struct Bounds {V3 center,radius;};
    std::vector<Bounds> members,others;
    std::unordered_set<int> moving(children.begin(),children.end());
    if((s.boundsWork+=s.tree.size())>1000000)stop(s,"model placement budget",L);
    for(auto& [id,state]:s.tree){
        if(!localPart(s,id) || root(s,id)!=world)continue;
        int f=fieldTable(L,id);
        lua_getfield(L,f,"CanCollide");bool active=lua_toboolean(L,-1);lua_pop(L,1);
        if(!active){lua_pop(L,1);continue;}
        auto cf=partFrame(L,f,"CFrame");
        lua_getfield(L,f,"Size");auto h=times3(readV(L,-1),.5);lua_pop(L,2);
        V3 radius{};
        for(int i=0;i<3;i++)for(int j=0;j<3;j++)radius[j]+=std::abs(cf.r[i][j])*h[i];
        if(moving.count(id))members.push_back({plus3(cf.p,offset),radius});
        else others.push_back({cf.p,radius});
    }
    if((s.boundsWork+=members.size()*others.size())>1000000)stop(s,"model collision budget",L);
    std::vector<std::pair<double,double>> spans;
    for(auto& a:members)for(auto& b:others){
        auto d=sub3(b.center,a.center),h=plus3(a.radius,b.radius);
        if(std::abs(d[0])>=h[0] || std::abs(d[2])>=h[2] || !(d[1]+h[1]>0))continue;
        if(spans.size()>=65536)stop(s,"model collision budget",L);
        spans.emplace_back(d[1]-h[1],d[1]+h[1]);
    }
    double shift=0;
    std::sort(spans.begin(),spans.end());
    for(auto [lo,hi]:spans){
        if(lo>=shift)break;
        shift=std::max(shift,hi);
    }
    return shift;
}
int model(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    bool moving=k=="MoveTo" || k=="move";
    if(moving){
        if(lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
        auto v=vec(L,2);
        if(!v || v->dims!=3)engineError(L,"Unable to cast %s to Vector3",luaL_typename(L,2));
        if(!root(s,id)){emit(L,"call",call);return 0;}
    }
    auto fields=fieldTable(L,id);
    lua_getfield(L,fields,"PrimaryPart");
    auto part=object(L,-1);
    int primary=part && localPart(s,part->id)?part->id:0;
    lua_pop(L,1);
    auto children=childrenOf(s,id,true);
    if((s.boundsWork+=children.size()+1)>1000000)stop(s,"model bounds budget",L);
    if(std::find(children.begin(),children.end(),primary)==children.end())primary=0;
    Engine pivot;
    bool pinned=false;
    if(primary){
        auto f=fieldTable(L,primary);
        pivot=partFrame(L,f,"CFrame");
        if(k=="GetPrimaryPartCFrame" || k=="GetModelCFrame")return pushEngine(L,pivot,call);
        pivot=compose(pivot,partFrame(L,f,"PivotOffset"));
        pinned=true;
        lua_pop(L,1);
    }else{
        if(k=="GetPrimaryPartCFrame")engineError(L,"Model:GetPrimaryPartCFrame() failed because no PrimaryPart has been set, or the PrimaryPart no longer exists. Please set Model.PrimaryPart before using this.");
        lua_getfield(L,fields,"WorldPivot");
        if(auto a=engine(L,-1);a && a->kind==Frame){pivot=*a;pinned=true;}
        lua_pop(L,1);
    }
    if(!pinned){
        // An unpinned model follows a part frame, not necessarily the world
        // axes. Estimate the dominant orientation from projected face area.
        double best=-1;
        for(int child:children){
            if(!localPart(s,child))continue;
            int f=fieldTable(L,child);
            auto cf=partFrame(L,f,"CFrame");
            lua_getfield(L,f,"Size");
            auto dims=readV(L,-1);
            lua_pop(L,2);
            V3 span{};
            for(int i=0;i<3;i++)for(int j=0;j<3;j++)span[j]+=dims[i]*std::abs(cf.r[i][j]);
            double area=std::max({span[0]*span[1],span[1]*span[2],span[0]*span[2]});
            if(area>best){
                pivot.r=cf.r;
                best=area;
            }
        }
    }
    Engine box=pivot;
    V3 low{},high{};
    bool found=false;
    auto inv=transposed(pivot.r);
    for(int child:children){
        if(!localPart(s,child))continue;
        auto f=fieldTable(L,child);
        auto cf=partFrame(L,f,"CFrame");
        lua_getfield(L,f,"Size");
        auto half=times3(readV(L,-1),.5);
        lua_pop(L,2);
        auto center=frameRotate(inv,sub3(cf.p,pivot.p));
        V3 radius{};
        for(int i=0;i<3;i++){
            auto axis=frameRotate(inv,cf.r[i]);
            for(int j=0;j<3;j++)radius[j]+=half[i]*std::abs(axis[j]);
        }
        for(int i=0;i<3;i++){
            double a=center[i]-radius[i],b=center[i]+radius[i];
            low[i]=found?std::min(low[i],a):a;
            high[i]=found?std::max(high[i],b):b;
        }
        found=true;
    }
    box.p=plus3(pivot.p,frameRotate(pivot.r,times3(plus3(low,high),.5)));
    auto size=sub3(high,low);
    if(moving || k=="ScaleTo" || k=="PivotTo" || k=="TranslateBy" || k=="SetPrimaryPartCFrame"){
        if(!pinned)pivot=box;
        Engine target=pivot;
        float factor=1;
        if(moving){
            if(!found){emit(L,"call",call);return 0;}
            target.p=readV(L,2);
            target.p[1]+=lift(L,children,root(s,id),sub3(target.p,pivot.p));
        }else if(k=="ScaleTo"){
            float requested=float(luaL_checknumber(L,2));
            if(!(requested>0 && std::isfinite(requested)))engineError(L,"Only positive non-zero scale values are allowed.");
            factor=requested/session(L).tree.at(id).modelScale;
            if(!std::isfinite(factor))engineError(L,"Invalid scale factor.");
            session(L).tree.at(id).modelScale=requested;
        }else if(k=="TranslateBy")target.p=plus3(pivot.p,readV(L,2));
        else{
            target=requireEngine(L,2,Frame);
            if(k=="SetPrimaryPartCFrame"){
                if(!primary)engineError(L,"Model:SetPrimaryPartCFrame() failed because no PrimaryPart has been set.");
                target=compose(target,partFrame(L,fieldTable(L,primary),"PivotOffset"));
                lua_pop(L,1);
            }
        }
        for(int child:children){
            if(!localPart(s,child))continue;
            auto f=fieldTable(L,child);
            auto pose=partFrame(L,f,"CFrame");
            if(k=="ScaleTo"){
                pose.p=plus3(pivot.p,times3(sub3(pose.p,pivot.p),factor));
                lua_getfield(L,f,"Size");
                auto extent=times3(readV(L,-1),factor);
                lua_pop(L,1);
                for(auto& x:extent)x=std::clamp(x,double(.001f),2048.);
                pushVec(L,asVec(extent));lua_setfield(L,f,"Size");
                auto offset=partFrame(L,f,"PivotOffset");
                offset.p=times3(offset.p,factor);
                pushEngine(L,offset,"");lua_setfield(L,f,"PivotOffset");
            }else if(moving)pose.p=plus3(pose.p,sub3(target.p,pivot.p));
            else if(k=="TranslateBy")pose.p=plus3(pose.p,readV(L,2));
            else pose=compose(target,compose(inverse(pivot),pose));
            pushEngine(L,pose,"");lua_setfield(L,f,"CFrame");
            pushVec(L,asVec(pose.p));lua_setfield(L,f,"Position");
            if(k=="PivotTo" || k=="SetPrimaryPartCFrame"){
                for(auto name:{"Orientation","Rotation"}){
                    pushVec(L,asVec(times3(extractEuler(pose.r,name[0]=='O'?"YXZ":"XYZ"),180/3.14159265358979323846)));
                    lua_setfield(L,f,name);
                }
            }
            lua_pop(L,1);
            for(auto key:{"Position","CFrame","Orientation","Rotation","PivotOffset","Size"})
                s.derivedFields[{child,key}]=s.events+1;
        }
        if(!primary && (k=="PivotTo" || moving)){
            // On first placement an inferred pivot follows the parts before
            // it is pinned to the additional world-space translation.
            if(moving && !pinned)target.p=plus3(target.p,sub3(target.p,pivot.p));
            pushEngine(L,target,"");lua_setfield(L,fields,"WorldPivot");
        }
        emit(L,"call",call);return 0;
    }
    if(k=="WorldPivot")return pushEngine(L,pinned?pivot:box,call);
    if(k=="GetPivot" || k=="GetModelCFrame")return pushEngine(L,pinned && k=="GetPivot"?pivot:box,call);
    if(k!="GetBoundingBox")return vectorResult(L,size,call);
    auto name=fresh(s,"bounds"),dim=fresh(s,"extents");
    emit(L,"call","local "+name+", "+dim+" = "+call);
    auto record=[&](const string& v){
        s.valueNames.push_back(v);
        int slot=int(s.valueNames.size());
        s.valueOrigins[slot]=s.events;
        return slot;
    };
    pushEngine(L,box,"");engine(L,-1)->name=record(name);
    pushVec(L,asVec(size),record(dim));
    return 2;
}
using Groups=std::array<std::pair<string,uint32_t>,32>;
Groups& groups(Session& s,int world){
    if(world && s.classes.at(world)=="Workspace")world=0;
    auto& g=s.collisionGroups[world];
    if(g[0].first.empty())g[0]={"Default",~0u};
    return g;
}
int find(const Groups& groups,string_view name){
    if(!name.empty())for(int i=0;i<32;i++)if(groups[i].first==name)return i;
    return -1;
}
string partName(lua_State* L,int id){
    auto f=fieldTable(L,id);
    lua_getfield(L,f,"CollisionGroup");
    string name=lua_isstring(L,-1)?string(bytes(L,-1)):"Default";
    lua_pop(L,2);
    return name;
}
bool collides(const Groups& g,int a,int b){
    return a<0 || b<0 || (g[a].second&(1u<<b));
}
struct Link {int id,a,b;bool rigid,breakable;};
std::vector<Link> jointLinks(lua_State* L,int world,bool noCollision=false){
    auto& s=session(L);
    std::vector<Link> out;
    if(!world)return out;
    auto all=childrenOf(s,world,true);
    if((s.boundsWork+=all.size()+1)>1000000)stop(s,"joint query budget",L);
    for(int child:all){
        const auto& cls=s.classes.at(child);
        if((cls=="NoCollisionConstraint")!=noCollision)continue;
        bool joint=cls=="WeldConstraint" || isClass(cls,"JointInstance");
        bool attached=!joint && !noCollision;
        if((attached && !isClass(cls,"Constraint")) || root(s,child)!=world)continue;
        int f=fieldTable(L,child);
        lua_getfield(L,f,"Enabled");
        bool enabled=!lua_isboolean(L,-1) || lua_toboolean(L,-1);
        lua_pop(L,1);
        if(!enabled){lua_pop(L,1);continue;}
        auto part=[&](const char* key){
            lua_getfield(L,f,key);
            auto o=object(L,-1);
            int p=o && s.tree.count(o->id)?o->id:0;
            lua_pop(L,1);
            if(attached){
                if(!p || !isClass(s.classes.at(p),"Attachment"))return 0;
                while(p && !localPart(s,p))p=s.tree.at(p).parent;
            }
            return p && localPart(s,p) && root(s,p)==world?p:0;
        };
        int a=part(attached?"Attachment0":"Part0"),b=part(attached?"Attachment1":"Part1");
        lua_pop(L,1);
        if(a && b && a!=b)out.push_back({child,a,b,joint || cls=="RigidConstraint",joint});
    }
    return out;
}
int connections(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    int world=root(s,id);
    bool deep=lua_toboolean(L,2);
    std::vector<int> result;
    std::unordered_map<int,std::vector<int>> links;
    for(auto& link:jointLinks(L,world,k=="GetNoCollisionConstraints")){
        if(k=="GetConnectedParts"){
            if(link.rigid){links[link.a].push_back(link.b);links[link.b].push_back(link.a);}
        }else if(link.a==id || link.b==id)result.push_back(link.id);
    }
    if(k=="GetConnectedParts" && (world || !deep)){
        result.push_back(id);
        std::unordered_set<int> seen{id};
        for(size_t i=0;i<result.size() && (deep || i==0);i++)
            for(int v:links[result[i]])if(seen.insert(v).second)result.push_back(v);
    }
    lua_createtable(L,int(result.size()),0);
    int i=0;
    for(int child:result){lua_getref(L,s.tree.at(child).ref);lua_rawseti(L,-2,++i);}
    resultTable(L,id,call,"connections");
    return 1;
}
string keyDisplay(lua_State* L,bool image){
    // Studio desktop US layout. Shifted punctuation uses the physical key.
    auto key=itemsDB[descriptorEnum(L,2,"KeyCode","")];
    int code=key.value;
    bool pad=code>=1000 && code<=1017;
    if(image){
        if(!pad && !(code>=1051 && code<=1056))return {};
        return "rbxasset://textures/ui/Controls/DefaultController/"+string(key.name)+"@2x.png";
    }
    if(pad)return string(key.name);
    if(code>='a' && code<='z')return string(1,char(code-32));
    if(code==32 || (code>=44 && code<=57) || (code>=91 && code<=93) || code==96)return string(1,char(code));
    if(code>=34 && code<=43)return string(1,"'3457'908="[code-34]);
    if(code>=58 && code<=64)return string(1,";;,=./2"[code-58]);
    if(code>=123 && code<=126)return string(1,"[\\]`"[code-123]);
    switch(code){
        case 94:return "6";
        case 95:case 269:return "-";
        case 270:return "+";
        case 316:return "*";
        default:return {};
    }
}
// OBB separating axes and closest-point radius tests for local parts.
bool intersects(const Engine& a,V3 ha,const Engine& b,V3 hb,double radius){
    V3 d=sub3(a.p,b.p);
    if(radius>=0){
        auto pos=frameRotate(transposed(b.r),d);
        double sum=0;
        for(int i=0;i<3;i++){
            double gap=std::max(0.,std::abs(pos[i])-hb[i]);
            sum+=gap*gap;
        }
        return sum<=radius*radius;
    }
    auto separates=[&](V3 axis){
        double distance=std::abs(inner3(axis,d)),limit=0;
        for(int i=0;i<3;i++)limit+=ha[i]*std::abs(inner3(axis,a.r[i]))+hb[i]*std::abs(inner3(axis,b.r[i]));
        return distance>limit+1e-7;
    };
    for(int i=0;i<3;++i){
        if(separates(a.r[i]) || separates(b.r[i]))return false;
        for(int j=0;j<3;j++)if(separates(cross3(a.r[i],b.r[j])))return false;
    }
    return true;
}
bool filterPart(lua_State* L,int world,int id,const string& group){
    auto& g=groups(session(L),world);
    return collides(g,find(g,group),find(g,partName(L,id)));
}
int query(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    QuerySettings defaults;
    auto legacy=[&](bool single,bool include){
        defaults.include=include;
        if(!lua_isnoneornil(L,3)){
            if(single){
                auto o=object(L,3);
                if(!o || !s.tree.count(o->id))luaL_typeerror(L,3,"Instance");
                defaults.lists[0].push_back(o->id);
            }else appendFilter(L,defaults.lists[0],3);
        }
    };
    if(k.find("OnRay")!=string_view::npos){
        auto ray=requireEngine(L,2,Beam);
        legacy(k=="FindPartOnRay" || k=="findPartOnRay",k=="FindPartOnRayWithWhitelist");
        auto hit=camera::cast(L,id,ray.p,ray.d,defaults);
        if(hit.id)lua_getref(L,s.tree.at(hit.id).ref);else lua_pushnil(L);
        pushVec(L,asVec(hit.id?hit.p:plus3(ray.p,ray.d)));
        pushVec(L,asVec(hit.normal));
        if(hit.id)pushEnum(L,int(catalog(typesDB,"Material")-typesDB),hit.material);
        else pushDefaultEnum(L,"Material","Air");
        emit(L,"call",call);rememberResult(L,call,true,4);return 4;
    }
    Engine box;
    V3 half{};
    double radius=-1;
    int skip=0;
    bool empty=k=="IsRegion3Empty" || k=="IsRegion3EmptyWithIgnoreList";
    const QuerySettings* q=&defaults;
    if(k.find("Region3")!=string_view::npos){
        auto region=requireEngine(L,2,Box);
        box.p=times3(plus3(region.p,region.d),.5);
        half=times3(sub3(region.d,region.p),.5);
        legacy(k=="FindPartsInRegion3" || k=="findPartsInRegion3" || k=="IsRegion3Empty",k=="FindPartsInRegion3WithWhiteList");
        defaults.maxParts=empty?1:luaL_optinteger(L,4,20);
    }else{
        int param=k=="GetPartsInPart"?3:4;
        if(!lua_isnoneornil(L,param)){
            auto arg=queryValue(L,param);
            if(!arg || !arg->overlap)luaL_error(L,"expected OverlapParams");
            q=&s.queries.at(arg->slot);
        }
        if(k=="GetPartBoundsInRadius"){
            box.p=readV(L,2);
            radius=std::max(0.,luaL_checknumber(L,3)+double(q->radius));
        }else if(k=="GetPartBoundsInBox"){
            box=requireEngine(L,2,Frame);half=times3(readV(L,3),.5);
        }else{
            auto obj=object(L,2);
            if(!obj || !localPart(s,obj->id))luaL_typeerror(L,2,"BasePart");
            skip=obj->id;
            int f=fieldTable(L,skip);
            box=partFrame(L,f,"CFrame");lua_getfield(L,f,"Size");
            half=times3(readV(L,-1),.5);lua_pop(L,2);
        }
        for(auto& x:half)x+=q->radius;
    }
    lua_newtable(L);
    int n=0;
    camera::visitParts(L,id,*q,false,[&](int part,const Engine& cf,V3 extent,string_view shape){
        if(part==skip)return false;
        if(skip && shape!="Block")s.usedApproximation=true;
        if(!intersects(box,half,cf,extent,radius))return false;
        lua_getref(L,s.tree.at(part).ref);
        lua_rawseti(L,-4,++n);
        return q->maxParts>0 && n>=q->maxParts;
    });
    if(empty){
        lua_pushboolean(L,!n);emit(L,"call",call,-1,scalarMeta(L));rememberResult(L,call,true);
    }else resultTable(L,id,call,"parts");
    return 1;
}
bool flag(lua_State* L,int id,const char* key){
    int f=fieldTable(L,id);
    lua_getfield(L,f,key);
    bool v=lua_toboolean(L,-1);lua_pop(L,2);return v;
}
int contacts(lua_State* L,int id,bool many,const string& call){
    auto& s=session(L);
    std::vector<int> check;
    int world=many?id:root(s,id);
    if(many){
        luaL_checktype(L,2,LUA_TTABLE);
        appendFilter(L,check,2);
        for(int p:check)if(!localPart(s,p) || root(s,p)!=world)
            engineError(L,"All parts passed to ArePartsTouchingOthers must be in the WorldRoot");
    }else check.push_back(id);
    QuerySettings q;
    q.lists[1]=check;
    q.respect=true;
    double tolerance=many?std::max(0.,luaL_optnumber(L,3,.0002)):0;
    int n=0;
    lua_newtable(L);
    const int list=lua_gettop(L);
    if(world)for(int part:check){
        if(!flag(L,part,"CanCollide"))continue;
        int f=fieldTable(L,part);
        Engine pose=partFrame(L,f,"CFrame");
        lua_getfield(L,f,"Size");
        auto h=times3(readV(L,-1),.5);
        lua_pop(L,2);
        for(auto& x:h)x=std::max(0.,x-std::max(tolerance,1e-6));
        q.group=partName(L,part);
        camera::visitParts(L,world,q,false,[&](int other,const Engine& cf,V3 extent,string_view shape){
            if(!intersects(pose,h,cf,extent,-1))return false;
            if(shape!="Block")s.usedApproximation=true;
            lua_getref(L,s.tree.at(other).ref);lua_rawseti(L,list,++n);
            return many;
        });
        if(n)break;
    }
    if(many){
        lua_pushboolean(L,n>0);
        emit(L,"call",call,-1,scalarMeta(L));rememberResult(L,call,true);
    }else resultTable(L,id,call,"touching");
    return 1;
}
int resize(lua_State* L,int id,const string& call){
    int side=itemsDB[descriptorEnum(L,2,"NormalId","")].value;
    int axis=side%3;
    double delta=luaL_checkinteger(L,3);
    if(delta){
        int f=fieldTable(L,id);
        Engine cf=partFrame(L,f,"CFrame");
        lua_getfield(L,f,"Size");auto size=readV(L,-1);lua_pop(L,1);
        size[axis]=std::clamp(size[axis]+delta,double(.001f),2048.);
        cf.p=plus3(cf.p,times3(cf.r[axis],(side>=3?-.5:.5)*delta));
        pushVec(L,asVec(size));lua_setfield(L,f,"Size");
        pushEngine(L,cf,"");lua_setfield(L,f,"CFrame");
        pushVec(L,asVec(cf.p));lua_setfield(L,f,"Position");
        lua_pop(L,1);
    }
    lua_pushboolean(L,delta!=0);
    emit(L,"call",call,-1,scalarMeta(L));rememberResult(L,call,true);
    return 1;
}
int invoke(lua_State* L,int id,string_view k,const string& call,const char* family){
    auto& s=session(L);
    auto scalar=[&](){
        emit(L,"call",call,-1,scalarMeta(L));
        rememberResult(L,call,true);
        return 1;
    };
    auto done=[&](){emit(L,"call",call);return 0;};
    if(k=="GetTouchingParts" || k=="ArePartsTouchingOthers")return contacts(L,id,k=="ArePartsTouchingOthers",call);
    if(k=="Resize" || k=="resize")return resize(L,id,call);
    if(k=="CanSetNetworkOwnership" || k=="GetNetworkOwnershipAuto"){
        int w=root(s,id);
        const char* err=!w || s.classes.at(w)!="Workspace"?
            "Can only call Network Ownership API on a part that is descendent of Workspace":
            flag(L,id,"Anchored")?"Network Ownership API cannot be called on Anchored parts or parts welded to Anchored parts.":nullptr;
        if(err && k=="GetNetworkOwnershipAuto")engineError(L,"%s",err);
        lua_pushboolean(L,!err);
        if(!err)return scalar();
        lua_pushstring(L,err);
        emit(L,"call",call);rememberResult(L,call,true,2);return 2;
    }
    if(string_view(family)=="WorldRoot" && k.find("CollisionGroup")==string_view::npos)
        return query(L,id,k,call);
    if(k=="GetScale"){lua_pushnumber(L,s.tree.at(id).modelScale);return scalar();}
    if(k=="IsGamepadButtonDown"){
        descriptorEnum(L,2,"UserInputType","");descriptorEnum(L,3,"KeyCode","");
        lua_pushboolean(L,false);return scalar();
    }
    if(k=="GetStringForKeyCode" || k=="GetImageForKeyCode"){
        auto text=keyDisplay(L,k=="GetImageForKeyCode");
        lua_pushlstring(L,text.data(),text.size());return scalar();
    }
    if(k=="GetJoints" || k=="GetConnectedParts" || k=="GetNoCollisionConstraints")return connections(L,id,k,call);
    if(string_view(family)=="Camera"){
        lua_pushnumber(L,0);return scalar();
    }
    if(string_view(family)=="Model")return model(L,id,k,call);
    auto& g=groups(s,root(s,id));
    auto checkPart=[&](int index){
        auto o=object(L,index);
        if(!o || !localPart(s,o->id))luaL_typeerror(L,index,"BasePart");
        return o->id;
    };
    if(k=="CanCollideWith"){
        int other=checkPart(2);
        if(!root(s,id) || root(s,id)!=root(s,other))engineError(L,"CanCollideWith expects both parts to be descendants of the same WorldRoot.");
        auto enabled=[&](int part){
            lua_getfield(L,fieldTable(L,part),"CanCollide");
            bool value=lua_toboolean(L,-1);lua_pop(L,2);return value;
        };
        lua_pushboolean(L,enabled(id) && enabled(other) && collides(g,find(g,partName(L,id)),find(g,partName(L,other))));
        return scalar();
    }
    if(k=="GetMaxCollisionGroups"){lua_pushinteger(L,32);return scalar();}
    if(k=="GetCollisionGroups" || k=="GetRegisteredCollisionGroups"){
        lua_newtable(L);int n=0;
        for(int i=0;i<32;i++)if(!g[i].first.empty()){
            lua_newtable(L);
            lua_pushlstring(L,g[i].first.data(),g[i].first.size());lua_setfield(L,-2,"name");
            lua_pushnumber(L,int32_t(g[i].second));lua_setfield(L,-2,"mask");
            if(k=="GetCollisionGroups"){lua_pushinteger(L,i);lua_setfield(L,-2,"id");}
            lua_rawseti(L,-2,++n);
        }
        resultTable(L,id,call,"groups");return 1;
    }
    if(k=="GetCollisionGroupName"){
        int i=luaL_checkinteger(L,2);
        lua_pushstring(L,i>=0 && i<32?g[i].first.c_str():"");return scalar();
    }
    auto read=[&](int i){
        size_t n=0;
        auto name=luaL_checklstring(L,i,&n);
        if(n>4096)stop(s,"collision group name budget",L);
        return string(name,n);
    };
    if(k=="SetPartCollisionGroup"){
        int p=checkPart(2);
        auto name=read(3);
        if(find(g,name)<0)engineError(L,"Collision group not found.");
        property(L,object(L,2),"CollisionGroup",3);
        s.legacyGroups.erase(p);
        return done();
    }
    auto a=read(2);
    int i=find(g,a);
    if(k=="IsCollisionGroupRegistered"){lua_pushboolean(L,i>=0);return scalar();}
    if(k=="GetCollisionGroupId"){
        if(i<0)engineError(L,"Collision group not found.");
        lua_pushinteger(L,i);return scalar();
    }
    if(k=="CollisionGroupContainsPart"){lua_pushboolean(L,partName(L,checkPart(3))==a);return scalar();}
    if(k=="CollisionGroupsAreCollidable" || k=="CollisionGroupSetCollidable"){
        int j=find(g,read(3));
        if(k=="CollisionGroupsAreCollidable"){lua_pushboolean(L,collides(g,i,j));return scalar();}
        if(i<0 || j<0)engineError(L,"Both collision groups must be registered.");
        if(lua_isnoneornil(L,4))engineError(L,"Argument 3 missing or nil");
        auto set=[&](int x,int y){
            if(lua_toboolean(L,4))g[x].second|=1u<<y;
            else g[x].second&=~(1u<<y);
        };
        set(i,j);set(j,i);return done();
    }
    if(a.empty())engineError(L,"Collision group requires a valid name.");
    if(i==0)engineError(L,"Can not use/change the Default collision group.");
    if(k=="RenameCollisionGroup"){
        auto b=read(3);
        if(i<0 || b.empty() || find(g,b)>=0)engineError(L,"Invalid collision group name.");
        g[i].first=b;
    }else if(k=="UnregisterCollisionGroup" || k=="RemoveCollisionGroup"){
        if(i>=0){
            g[i]={};
            for(auto& entry:g)entry.second|=1u<<i;
        }
    }else{
        if(i<0){
            i=1;while(i<32 && !g[i].first.empty())i++;
            if(i==32)engineError(L,"Maximum number of collision groups reached.");
            g[i]={a,~0u};
        }
        if(k=="CreateCollisionGroup"){lua_pushinteger(L,i);return scalar();}
    }
    return done();
}
}
