// Operate on the session tree only. Collision subscriptions have no automatic
// contact delivery without a physics step.
namespace jointOps {
const char* family(const string& c,string_view k){
    if(c=="Workspace" && (k=="JoinToOutsiders" || k=="UnjoinFromOutsiders"))return "Workspace";
    if(k=="BindToCollisionSummaries" && isClass(c,"BasePart"))return "BasePart";
    if(k=="BreakJoints" || k=="breakJoints" || k=="MakeJoints" || k=="makeJoints"){
        if(isClass(c,"BasePart"))return "BasePart";
        if(c=="Model")return "Model";
    }
    if(c=="MeshPart" && k=="ApplyMesh")return "MeshPart";
    if(c=="ProceduralModel" && k=="ForceGeneration")return "ProceduralModel";
    if(c=="WireframeHandleAdornment" && (k=="AddLine" || k=="AddPath" || k=="AddText" || k=="AddLines" || k=="Clear"))
        return "WireframeHandleAdornment";
    return nullptr;
}
void init(lua_State* L,Object* o,const string& c){
    auto set=[&](const char* k){property(L,o,k,-1);lua_pop(L,1);};
    if(c=="Decal" || c=="Texture" || c=="SurfaceAppearance" || c=="MaterialVariant"){
        for(auto k:{"ColorMap","NormalMap","MetalnessMap","RoughnessMap"}){
            lua_pushliteral(L,"");set(k);
            pushContent(L,{},0);set((string(k)+"Content").c_str());
        }
        pushContent(L,{},0);set("EmissiveMaskContent");
    }
    if(c=="MeshPart"){
        for(auto k:{"MeshId","TextureID"}){lua_pushliteral(L,"");set(k);}
        for(auto k:{"MeshContent","TextureContent"}){pushContent(L,{},0);set(k);}
        for(auto k:{"DoubleSided","HasJointOffset","HasSkinnedMesh"}){lua_pushboolean(L,false);set(k);}
        pushVec(L,asVec({}));set("MeshSize");
        pushVec(L,asVec({}));set("JointOffset");
        pushDefaultEnum(L,"FluidFidelity","Automatic");set("FluidFidelity");
        pushDefaultEnum(L,"CollisionFidelity","Box");set("CollisionFidelity");
        pushDefaultEnum(L,"RenderFidelity","Automatic");set("RenderFidelity");
    }else if(c=="ImageLabel" || c=="ImageButton" || c=="Decal" || c=="Texture"){
        bool image=c=="ImageLabel" || c=="ImageButton";
        lua_pushliteral(L,"");set(image?"Image":"Texture");
        pushContent(L,{},0);set(image?"ImageContent":"TextureContent");
    }else if(c=="ProceduralModel"){
        lua_pushlightuserdata(L,&nilMarker);set("Generator");
        lua_pushliteral(L,"");set("GenerationError");
        pushVec(L,asVec({12,12,12}));set("Size");
    }else if(c=="WireframeHandleAdornment"){
        pushVec(L,asVec({1,1,1}));set("Scale");
        pushVec(L,asVec({}));set("SizeRelativeOffset");
        lua_pushinteger(L,1);set("Thickness");
        lua_pushinteger(L,-1);set("ZIndex");
        lua_pushboolean(L,false);set("AlwaysOnTop");
        lua_pushboolean(L,true);set("Visible");
        lua_pushinteger(L,0);set("Transparency");
        lua_pushlightuserdata(L,&nilMarker);set("Adornee");
        pushUI(L,{UiKind::Color,{13/255.,105/255.,172/255.}});set("Color3");
        pushEngine(L,{},"");set("CFrame");
    }
}
void texture(lua_State* L,const string& cls,string_view field){
    bool image=cls=="ImageLabel" || cls=="ImageButton";
    bool decal=cls=="Decal" || cls=="Texture";
    const char* legacy=image?"Image":cls=="MeshPart"?"TextureID":"Texture";
    const char* modern=image?"ImageContent":"TextureContent";
    bool alias=decal && (field=="Texture" || field=="TextureContent" || field=="ColorMap" || field=="ColorMapContent");
    if(decal || cls=="SurfaceAppearance" || cls=="MaterialVariant"){
        static const char* maps[][2]={{"ColorMap","ColorMapContent"},{"NormalMap","NormalMapContent"},
            {"MetalnessMap","MetalnessMapContent"},{"RoughnessMap","RoughnessMapContent"}};
        if(field=="EmissiveMaskContent" && !contentValue(L,3))
            engineError(L,"Unable to assign property EmissiveMaskContent. Content expected, got %s",luaL_typename(L,3));
        if(!decal || (field!="Texture" && field!="TextureContent")){
            bool found=false;
            for(auto& pair:maps)if(field==pair[0] || field==pair[1]){
                legacy=pair[0];modern=pair[1];found=true;break;
            }
            if(!found)return;
        }
    }else if(!image && cls!="MeshPart")return;
    if(field==legacy){
        if(!lua_isstring(L,3))
            engineError(L,"Unable to assign property %s. ContentId expected, got %s",legacy,contentValue(L,3)?"Content":luaL_typename(L,3));
        string uri(bytes(L,3));
        pushContent(L,uri,uri.empty()?0:namedValue(L,"Content.fromUri("+quote(uri)+")","content"));
        property(L,object(L,1),modern,-1);
        if(alias){
            property(L,object(L,1),field=="Texture"?"ColorMap":"Texture",3);
            property(L,object(L,1),field=="Texture"?"ColorMapContent":"TextureContent",-1);
        }
        lua_pop(L,1);
    }else if(field==modern){
        auto value=contentValue(L,3);
        if(!value)engineError(L,"Unable to assign property %s. Content expected, got %s",modern,luaL_typename(L,3));
        lua_pushlstring(L,value->uri().data(),value->length);
        property(L,object(L,1),legacy,-1);
        if(alias){
            property(L,object(L,1),field=="TextureContent"?"ColorMap":"Texture",-1);
            property(L,object(L,1),field=="TextureContent"?"ColorMapContent":"TextureContent",3);
        }
        lua_pop(L,1);
    }
}
int apply(lua_State* L,const string& call){
    if(lua_gettop(L)<2)engineError(L,"Argument 1 missing or nil");
    auto src=object(L,2);
    if(!src && !lua_isnil(L,2))engineError(L,"Unable to cast value to Object");
    auto& s=session(L);
    if(!src || !s.tree.count(src->id) || s.classes.at(src->id)!="MeshPart")
        engineError(L,"ApplyMesh requires an MeshPart object");
    lua_getref(L,src->fields);
    for(auto k:{"MeshId","MeshContent","TextureID","TextureContent","MeshSize","HasJointOffset","HasSkinnedMesh","JointOffset","CollisionFidelity","FluidFidelity","RenderFidelity"}){
        lua_getfield(L,-1,k);
        if(!lua_isnil(L,-1))property(L,object(L,1),k,-1);
        lua_pop(L,1);
    }
    lua_pop(L,1);
    return scene::done(L,call);
}
int draw(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    auto check=[&](int i,const char* kind,bool valid){
        deviceValues::require(L,i);
        if(!valid)engineError(L,"Unable to cast %s to %s",localData::castName(L,i),kind);
    };
    auto point=[&](int i){
        deviceValues::require(L,i);
        auto v=vec(L,i);check(i,"Vector3",v && v->dims==3);
    };
    unsigned added=1;
    if(op=="Clear"){s.effectValues.erase(id);return scene::done(L,call);}
    if(op=="AddLine"){point(3);point(2);}
    else if(op=="AddText"){
        if(!lua_isnoneornil(L,4))check(4,"int",lua_isnumber(L,4)||lua_isboolean(L,4));
        deviceValues::require(L,3);point(2);
    }else{
        if(op=="AddPath")check(3,"bool",lua_isboolean(L,3)||lua_type(L,3)==LUA_TNUMBER);
        deviceValues::require(L,2);
        check(2,"Array",lua_istable(L,2) && !offlineAssets::dictionary(L,2));
        int n=lua_objlen(L,2);
        if((s.boundsWork+=n)>1000000)stop(s,"wireframe point budget",L);
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,2,i);
            auto v=vec(L,-1);
            if(!v || v->dims!=3)engineError(L,"Variant cast failed");
            lua_pop(L,1);
        }
        added=op=="AddLines"?n/2:n<2?0:n-1+lua_toboolean(L,3);
    }
    s.effectValues[id]+=added;
    return scene::done(L,call);
}
struct Box {
    int id;
    Engine cf;
    V3 h;
    std::array<string_view,6> faces{};
};
Box box(lua_State* L,int id){
    int f=worldMethods::fieldTable(L,id);
    Box b{id,partFrame(L,f,"CFrame"),{}};
    lua_getfield(L,f,"Size");b.h=times3(readV(L,-1),.5);lua_pop(L,1);
    int i=0;
    for(auto key:{"LeftSurface","RightSurface","BottomSurface","TopSurface","FrontSurface","BackSurface"}){
        lua_getfield(L,f,key);
        if(auto e=enumHandle(L,-1);e && e->item>=0)b.faces[i]=itemsDB[e->item].name;
        i++;lua_pop(L,1);
    }
    lua_pop(L,1);
    return b;
}
const char* match(string_view a,string_view b){
    if(a=="Weld" || b=="Weld")return "Weld";
    if(a=="Glue" || b=="Glue")return "Glue";
    auto snap=[](string_view f){return f=="Studs" || f=="Inlet" || f=="Universal";};
    return snap(a) && snap(b) && (a!=b || a=="Universal")?"Snap":nullptr;
}
// Flat, aligned faces only. Do not create a rigid joint from mere AABB overlap.
const char* contact(const Box& a,const Box& b,Engine& pose,bool weld){
    auto delta=sub3(b.cf.p,a.cf.p);
    int face=-1,other=-1;
    V3 center=a.cf.p;
    for(int i=0;i<3;i++){
        int j=0;
        while(j<3 && std::abs(inner3(a.cf.r[i],b.cf.r[j]))<.999999)++j;
        if(j==3)return nullptr;
        double d=inner3(delta,a.cf.r[i]);
        double low=std::max(-a.h[i],d-b.h[j]),high=std::min(a.h[i],d+b.h[j]);
        if(high<low-1e-5)return nullptr;
        if(high-low<=1e-5){
            if(face>=0)return nullptr;
            face=2*i+(d>0);
            other=2*j+(inner3(delta,b.cf.r[j])<0);
        }
        center=plus3(center,times3(a.cf.r[i],(low+high)*.5));
    }
    if(face<0)return nullptr;
    pose.p=center;
    auto n=times3(a.cf.r[face/2],face%2?1:-1);
    auto x=times3(a.cf.r[face/2==0?2:0],face/2==2?1:-1);
    pose.r={x,cross3(n,x),n};
    return weld?"Weld":match(a.faces[face],b.faces[other]);
}
void join(lua_State* L,const Box& a,const Box& b,const Engine& frame,const char* cls){
    auto& s=session(L);
    lua_getref(L,s.tree.at(a.id).ref);
    int parent=lua_gettop(L);
    makeObject(L,s.names.at(a.id)+":FindFirstChildOfClass("+quote(cls)+")");
    auto joint=object(L,-1);
    instance(L,joint,cls,parent);localInstance(L,joint);
    auto set=[&](const char* k){property(L,joint,k,-1);lua_pop(L,1);};
    property(L,joint,"Part0",parent);
    lua_getref(L,s.tree.at(b.id).ref);set("Part1");
    lua_pushboolean(L,true);set("Enabled");
    pushEngine(L,compose(inverse(a.cf),frame),"");set("C0");
    pushEngine(L,compose(inverse(b.cf),frame),"");set("C1");
    lua_pop(L,2);
}
int change(lua_State* L,int id,bool model,bool remove,const string& call,const std::unordered_set<int>* selection=nullptr){
    auto& s=session(L);
    int world=worldMethods::root(s,id);
    if(!world)return scene::done(L,call);
    std::unordered_set<int> targets;
    if(selection)targets=*selection;
    else if(model){
        for(int i:childrenOf(s,id,true))if(localPart(s,i))targets.insert(i);
    }else targets.insert(id);
    auto links=worldMethods::jointLinks(L,world);
    if(remove){
        // Snapshot first. Parent listeners can change the tree during delivery.
        bool emitted=false;
        for(auto& link:links){
            if(selection && (targets.count(link.a)==targets.count(link.b) || s.classes.at(link.id)=="WeldConstraint"))continue;
            if(!link.breakable || (!targets.count(link.a) && !targets.count(link.b)))continue;
            if(s.tree.at(link.id).locked || !s.tree.at(link.id).parent)continue;
            scene::reparent(L,link.id,0,emitted?"-- detached joint":call);
            emitted=true;
        }
        return emitted?0:scene::done(L,call);
    }
    if(targets.empty())return scene::done(L,call);
    std::vector<Box> boxes;
    for(int i:childrenOf(s,world,true)){
        if(!localPart(s,i) || s.classes.at(i)!="Part" || worldMethods::root(s,i)!=world)continue;
        int f=worldMethods::fieldTable(L,i);
        lua_getfield(L,f,"Shape");auto e=enumHandle(L,-1);
        bool block=e && e->item>=0 && itemsDB[e->item].name=="Block";
        lua_pop(L,2);
        if(block)boxes.push_back(box(L,i));
    }
    if((s.boundsWork+=targets.size()*boxes.size())>1000000)stop(s,"joint pair budget",L);
    std::set<std::pair<int,int>> used;
    for(auto& e:links)if(e.rigid)used.emplace(std::min(e.a,e.b),std::max(e.a,e.b));
    for(auto& a:boxes)if(targets.count(a.id))for(auto& b:boxes){
        if(selection && targets.count(b.id))continue;
        if(a.id==b.id || (targets.count(b.id) && a.id>b.id))continue;
        auto pair=std::make_pair(std::min(a.id,b.id),std::max(a.id,b.id));
        if(used.count(pair))continue;
        Engine pose;
        if(auto kind=contact(a,b,pose,selection!=nullptr)){join(L,a,b,pose,kind);used.insert(pair);}
    }
    return scene::done(L,call);
}
int outside(lua_State* L,int world,bool remove,const string& call){
    auto& s=session(L);
    bool skip=!remove && itemsDB[deviceValues::item(L,3,"JointCreationMode")].name=="None";
    deviceValues::require(L,2);
    if(!lua_istable(L,2))engineError(L,"Expected table argument, got %s",luaL_typename(L,2));
    std::unordered_set<int> roots,targets;
    int count=lua_objlen(L,2);
    if((s.boundsWork+=count+s.tree.size())>1000000)stop(s,"outside selection budget",L);
    for(int i=1;i<=count;i++){
        lua_rawgeti(L,2,i);
        auto o=object(L,-1);
        if(!o || !s.tree.count(o->id))engineError(L,"Unable to cast value to Object");
        roots.insert(o->id);
        lua_pop(L,1);
    }
    if(skip || roots.empty())return scene::done(L,call);
    for(int child:childrenOf(s,world,true)){
        if(!localPart(s,child) || worldMethods::root(s,child)!=world)continue;
        for(int p=child;p;p=s.tree.at(p).parent){
            if(++s.boundsWork>1000000)stop(s,"outside selection budget",L);
            if(roots.count(p)){targets.insert(child);break;}
        }
    }
    return change(L,world,false,remove,call,&targets);
}
int invoke(lua_State* L,int id,const string& c,string_view k,const string& call){
    if(c=="Workspace")return outside(L,id,k=="UnjoinFromOutsiders",call);
    if(c=="WireframeHandleAdornment")return draw(L,id,k,call);
    if(k=="ApplyMesh")return apply(L,call);
    if(k=="BindToCollisionSummaries"){
        deviceValues::require(L,2);
        if(!lua_isfunction(L,2))engineError(L,"Unable to cast %s to Function",localData::castName(L,2));
        auto& s=session(L);
        int p=id;
        while(p && s.classes.at(p)!="Workspace")p=s.tree.at(p).parent;
        if(!p)engineError(L,"BasePart:BindToCollisionSummaries() - part must be in Workspace");
        return connectListener(L,id,-id,k,call);
    }
    if(k=="ForceGeneration"){
        // A new model has no generator. Never evaluate an arbitrary generator here.
        int f=worldMethods::fieldTable(L,id);lua_getfield(L,f,"Generator");
        bool empty=lua_isnil(L,-1) || lua_touserdata(L,-1)==&nilMarker;
        lua_pop(L,2);
        if(!empty)engineError(L,"Procedural model generator execution unavailable");
        lua_pushboolean(L,true);return scene::returned(L,call);
    }
    return change(L,id,c=="Model",k=="BreakJoints" || k=="breakJoints",call);
}
}
