// Offline recommendations only. No geometry is uploaded or modified.
namespace geometryQueries {
using Body=sweep::Body;
bool handles(const string& cls,string_view op){
    if(cls=="GeometryService")return op=="GenerateFragmentSites" || op=="CalculateConstraintsToPreserve";
    if(cls=="FeatureMatchingTable")return op=="GetSchema";
    if(cls=="FeatureMatchingService")return op=="CreateTable";
    if(cls=="PointsService")return op=="GetAwardablePoints";
    return op=="GetLayoutNodeTree" && isClass(cls,"LayerCollector");
}
void charge(lua_State* L,size_t n=1){
    auto& s=session(L);
    if((s.boundsWork+=n)>1000000)stop(s,"geometry query budget",L);
}
struct Options {
    double spacing=0,radius=0,tolerance=0;
    bool originSet=false;
    V3 origin{};
    string_view weld="Touching";
};
Options options(lua_State* L,int index,bool fragment){
    Options o;
    if(lua_isnoneornil(L,index))return o;
    if(!lua_istable(L,index))engineError(L,"Unable to cast %s to Dictionary",deviceValues::typeName(L,index));
    lua_pushnil(L);
    while(lua_next(L,index)){
        charge(L);
        if(lua_type(L,-2)!=LUA_TSTRING)engineError(L,"Unable to cast Array to Dictionary");
        auto key=stringData(L,-2);
        auto number=[&]{
            if(lua_isboolean(L,-1))return double(lua_toboolean(L,-1));
            if(!lua_isnumber(L,-1)){
                if(fragment)engineError(L,"Argument for Key '%s' needs to be a number",string(key).c_str());
                engineError(L,"argument for Key 'tolerance' needs to be a float");
            }
            return double(float(lua_tonumber(L,-1)));
        };
        if(fragment){
            if(key=="SiteSpacing" || key=="Radius"){
                double v=number();
                if(!std::isfinite(v) || v<=0)engineError(L,"GeometryService:GenerateFragmentSites: %s must be a positive number.",string(key).c_str());
                (key=="Radius"?o.radius:o.spacing)=v;
            }else if(key=="Origin"){
                if(auto v=vec(L,-1);!v || v->dims!=3)engineError(L,"Argument for Key 'Origin' needs to be a Vector3");
                o.origin=readV(L,-1);o.originSet=true;
            }else engineError(L,"Key '%s' is not a valid option.",string(key.substr(0,256)).c_str());
        }else if(key=="tolerance")o.tolerance=number();
        else if(key=="weldConstraintPreserve"){
            string_view mode;
            if(auto e=enumHandle(L,-1);e && e->item>=0 && e->group==descriptorGroup("WeldConstraintPreserve"))mode=itemsDB[e->item].name;
            else if(lua_type(L,-1)==LUA_TSTRING)mode=stringData(L,-1);
            if(mode=="All")o.weld="All";
            else if(mode=="None")o.weld="None";
            else if(mode!="Touching")engineError(L,"argument for Key 'weldConstraintPreserve' needs to be a Enum.WeldConstraintPreserve");
        }else engineError(L,"Key '%s' is not a valid member of CSGConstraintOptions",string(key.substr(0,256)).c_str());
        lua_pop(L,1);
    }
    if(fragment && o.originSet!=(o.radius>0))engineError(L,"GeometryService:GenerateFragmentSites: Either both origin and radius should be provided, or neither.");
    return o;
}
Body body(lua_State* L,int id){
    auto& cls=session(L).classes.at(id);
    int f=worldMethods::fieldTable(L,id);
    Body b;
    lua_getfield(L,f,"CFrame");
    if(auto cf=engine(L,-1);cf && cf->kind==Frame)b.pose=*cf;
    lua_pop(L,1);
    lua_getfield(L,f,"Size");
    if(auto size=vec(L,-1);size && size->dims==3)b.half=times3(readV(L,-1),.5);
    else engineError(L,"Missing part dimensions");
    lua_pop(L,1);
    lua_getfield(L,f,"Shape");
    if(auto e=enumHandle(L,-1);e && e->item>=0)b.type=itemsDB[e->item].name;
    else if(cls=="WedgePart")b.type="Wedge";
    else if(cls=="CornerWedgePart")b.type="CornerWedge";
    lua_pop(L,2);
    return b;
}
int sites(lua_State* L,int id,const string& call){
    auto part=object(L,2);
    auto& s=session(L);
    if(lua_isnone(L,2))deviceValues::require(L,2);
    if(!lua_isnil(L,2) && (!part || !s.tree.count(part->id)))engineError(L,"Unable to cast value to Object");
    auto opt=options(L,3,true);
    if(!part || !isClass(s.classes.at(part->id),"BasePart"))
        engineError(L,"GeometryService:GenerateFragmentSites: Parameter 1 must be a BasePart.");
    auto b=body(L,part->id);
    auto size=times3(b.half,2);
    double step=opt.spacing;
    if(!step)step=opt.originSet?opt.radius*.5:std::cbrt(size[0]*size[1]*size[2]/5.);
    if(!(step>0 && std::isfinite(step)))engineError(L,"Invalid fragment spacing");
    int dims[3],total=1;
    for(int axis=0;axis<3;axis++){
        double count=opt.originSet?std::ceil(2*opt.radius/step)+3:std::ceil(size[axis]/step);
        if(!(count>=1 && count<=10000/total))engineError(L,"GeometryService:GenerateFragmentSites: SiteSpacing is too small relative to the part size. Reduce the part size or increase SiteSpacing.");
        dims[axis]=int(count);total*=dims[axis];
    }
    charge(L,total);
    lua_createtable(L,total,0);
    int result=lua_gettop(L),outer=0,inside=0,outside=0;
    if(opt.originSet){
        lua_createtable(L,total,0);outer=lua_gettop(L);
        lua_pushvalue(L,outer);lua_rawseti(L,result,++inside);
    }
    auto& rng=s.siteState;
    V3 center=opt.originSet?opt.origin:b.pose.p;
    for(int i=0;i<total;i++){
        int cell[]={i/(dims[1]*dims[2]),(i/dims[2])%dims[1],i%dims[2]};
        bool shell=false;
        for(int a=0;a<3;a++)shell|=cell[a]==0 || cell[a]+1==dims[a];
        V3 delta;
        for(int a=0;a<3;a++){
            double jitter=(drawFraction(rng)-.5)*(outer && shell?.866:1.);
            delta[a]=(cell[a]-.5*(dims[a]-1)+jitter)*step;
        }
        auto v=plus3(center,frameRotate(b.pose.r,delta));
        pushVec(L,asVec(v));
        if(outer && len3(sub3(readV(L,-1),center))>=opt.radius)lua_rawseti(L,outer,++outside);
        else lua_rawseti(L,result,++inside);
    }
    if(outer)lua_pop(L,1);
    resultTable(L,id,call,"sites");return 1;
}
// Distance between two convex supports. A point uses zero half extents.
double gap(lua_State* L,const Body& a,const Body& b){
    sweep::Simplex hull;
    V3 v=sub3(a.pose.p,b.pose.p);
    double best=len3(v);
    for(int iter=0;iter<40 && best>1e-8;iter++){
        charge(L);
        auto w=sub3(a.support(times3(v,-1)),b.support(v));
        if(best*best-inner3(v,w)<=1e-11*std::max(1.,best*best))break;
        if(hull.n>=4)break;
        hull.vertices[hull.n++]={w,{}};
        if(hull.reduce())return 0;
        v=hull.nearest;
        best=len3(v);
    }
    return best;
}
int reference(lua_State* L,int fields,const char* key){
    lua_getfield(L,fields,key);
    auto obj=object(L,-1);
    int id=obj && session(L).tree.count(obj->id)?obj->id:0;
    lua_pop(L,1);
    return id;
}
struct Target {int id;Body shape;};
struct Link {int id,parent,a,b;};
int preserve(lua_State* L,int id,const string& call){
    auto& s=session(L);
    deviceValues::require(L,3);
    if(!lua_istable(L,3))engineError(L,"Unable to cast %s to Array",object(L,3)?"Instance":deviceValues::typeName(L,3));
    auto src=object(L,2);
    if(lua_isnil(L,2))engineError(L,"CalculateConstraintsToPreserve: source cannot be nil");
    if(!src || !s.tree.count(src->id))engineError(L,"Unable to cast value to Object");
    int source=src->id;
    if(!isClass(s.classes.at(source),"BasePart"))engineError(L,"CalculateConstraintsToPreserve Error: source input must be a BasePart");
    auto opt=options(L,4,false);
    std::vector<Target> destinations;
    lua_pushnil(L);
    while(lua_next(L,3)){
        charge(L);
        if(lua_type(L,-2)!=LUA_TNUMBER)engineError(L,"Unable to cast Dictionary to Array");
        lua_pop(L,1);
    }
    int n=lua_objlen(L,3);
    if(n>8192)stop(s,"constraint destination budget",L);
    for(int i=1;i<=n;i++){
        lua_rawgeti(L,3,i);
        auto o=object(L,-1);
        if(!o || !s.tree.count(o->id))engineError(L,"Unable to cast value to Object");
        if(!isClass(s.classes.at(o->id),"BasePart"))engineError(L,"CalculateConstraintsToPreserve Error: parts in destination input must be a BasePart");
        destinations.push_back({o->id,body(L,o->id)});
        lua_pop(L,1);
    }
    int world=worldMethods::root(s,source);
    std::vector<Link> attached,noCollision,weld;
    if(world){
        charge(L,s.tree.size());
        for(const auto& [other,st]:s.tree){
            if(!st.parent)continue;
            const auto& cls=s.classes.at(other);
            bool nc=cls=="NoCollisionConstraint",wc=cls=="WeldConstraint";
            if(!nc && !wc && !isClass(cls,"Constraint"))continue;
            if(worldMethods::root(s,other)!=world)continue;
            auto f=worldMethods::fieldTable(L,other);
            lua_getfield(L,f,"Enabled");bool enabled=!lua_isboolean(L,-1) || lua_toboolean(L,-1);lua_pop(L,1);
            if(nc || wc){
                int a=reference(L,f,"Part0"),b=reference(L,f,"Part1");
                int peer=a==source?b:b==source?a:0;
                if(enabled && localPart(s,peer) && worldMethods::root(s,peer)==world && (nc || opt.weld!="None"))
                    (nc?noCollision:weld).push_back({other,st.parent,a,b});
            }else for(auto key:{"Attachment0","Attachment1"}){
                int a=reference(L,f,key);
                if(a && s.tree.at(a).parent==source && isClass(s.classes.at(a),"Attachment"))
                    attached.push_back({other,st.parent,a,0});
            }
            lua_pop(L,1);
        }
    }
    for(auto v:{&attached,&noCollision,&weld})
        std::stable_sort(v->begin(),v->end(),[](const Link& a,const Link& b){return a.id<b.id;});
    lua_newtable(L);
    int out=lua_gettop(L),i=0;
    auto field=[&](const char* name,int value){
        if(value){lua_getref(L,s.tree.at(value).ref);lua_setfield(L,-2,name);}
    };
    auto append=[&]{
        if(++i>65536)stop(s,"constraint result budget",L);
        lua_rawseti(L,out,i);
    };
    if(!attached.empty()){
        Body shape=body(L,source);
        for(auto& link:attached){
            Body point;point.pose.p=compose(shape.pose,scene::localFrame(L,link.a)).p;
            double limit=gap(L,point,shape)+opt.tolerance;
            int chosen=0;
            for(auto& t:destinations){
                charge(L);
                double d=gap(L,point,t.shape);
                if(d<=limit && (!chosen || d<limit)){
                    limit=d;chosen=t.id;
                }
            }
            lua_createtable(L,0,4);
            field("Attachment",link.a);field("Constraint",link.id);
            field("AttachmentParent",chosen);
            if(chosen)field("ConstraintParent",link.parent==source || link.parent==link.a?chosen:localPart(s,link.parent)?link.parent:0);
            append();
        }
    }
    for(bool nc:{true,false})for(auto& link:nc?noCollision:weld){
        auto peer=link.a==source?link.b:link.a;
        bool touching=!nc && opt.weld=="Touching";
        Body shape;if(touching)shape=body(L,peer);
        auto add=[&](int target){
            lua_createtable(L,0,4);
            field(nc?"NoCollisionConstraint":"WeldConstraint",link.id);
            if(target)field(nc?"NoCollisionParent":"WeldConstraintParent",link.parent==source?target:localPart(s,link.parent)?link.parent:0);
            field(nc?"NoCollisionPart0":"WeldConstraintPart0",target && link.a==source?target:link.a);
            field(nc?"NoCollisionPart1":"WeldConstraintPart1",target && link.b==source?target:link.b);
            append();
        };
        int prior=i;
        for(auto& t:destinations){
            charge(L);
            if(!touching || gap(L,t.shape,shape)<=.100001)add(t.id);
        }
        if(!nc && prior==i)add(0);
    }
    resultTable(L,id,call,"recommendations");return 1;
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(cls=="GeometryService")return op=="GenerateFragmentSites"?sites(L,id,call):preserve(L,id,call);
    if(cls=="PointsService"){
        lua_pushnumber(L,2147483647);
        return scene::returned(L,call);
    }
    if(cls=="FeatureMatchingService"){
        deviceValues::require(L,3);deviceValues::require(L,2);
        for(int i:{2,6})if(!lua_isnoneornil(L,i) && !lua_istable(L,i))
            engineError(L,"Unable to cast %s to Dictionary",deviceValues::typeName(L,i));
        engineError(L,"FeatureMatchingService:CreateTable is not yet enabled");
    }
    if(cls=="FeatureMatchingTable")engineError(L,"FeatureMatchingTable:GetSchema is not yet enabled");
    engineError(L,"Internal Permission is required for this feature.");
    return 0;
}
} // namespace geometryQueries
