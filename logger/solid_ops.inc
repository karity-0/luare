namespace solid {
const char* family(const string& cls,string_view k){
    if(k=="GetDebugAppliedForce" || k=="GetDebugAppliedTorque")return isClass(cls,"Constraint")?"Constraint":nullptr;
    if(k=="UnionAsync" || k=="IntersectAsync" || k=="SubtractAsync"){
        if(cls=="GeometryService")return "GeometryService";
        if(isClass(cls,"BasePart"))return "BasePart";
    }
    if(cls=="GeometryService" && (k=="NegateAsync" || k=="SeparateAsync" || k=="SplitApartAsync" ||
        k=="FragmentAsync" || k=="BakeToMeshAsync" || k=="SweepPartAsync"))return "GeometryService";
    return nullptr;
}
bool read(lua_State* L,int id,string_view key,const string& path){
    auto& s=session(L);
    auto it=s.solids.find(id);
    if(it==s.solids.end())return false;
    if(key!="CenterOfMass" && key!="AssemblyCenterOfMass" && key!="ExtentsCFrame")return false;
    const auto& shape=*it->second;
    auto cf=pose(L,id);
    auto offset=scaled(key=="ExtentsCFrame"?shape.offset:shape.centroid,ratio(shape,sizeOf(L,id)));
    if(key=="ExtentsCFrame"){
        cf.p=transformed(cf,offset);
        pushEngine(L,cf,path);
    }else pushVec(L,asVec(key=="CenterOfMass"?offset:transformed(cf,offset)),namedValue(L,path,"center",0,{"CFrame","Size"}));
    return true;
}
double volume(const Shape& shape,V3 size){
    auto scale=ratio(shape,size);
    return shape.volume*scale[0]*scale[1]*scale[2];
}
struct Settings {
    bool split=true;
    string_view collision="Default",render="Automatic",fluid="Automatic";
};
Settings settings(lua_State* L,string_view op,int i,bool legacy){
    Settings o;
    bool sweep=op=="SweepPartAsync",frag=op=="FragmentAsync";
    if(legacy){
        o.split=false;
        if(!lua_isnoneornil(L,4))o.render=itemsDB[deviceValues::item(L,4,"RenderFidelity")].name;
        if(!lua_isnoneornil(L,3))o.collision=itemsDB[deviceValues::item(L,3,"CollisionFidelity")].name;
    }else if(!lua_isnoneornil(L,i)){
        editable::dictionaryArg(L,i);
        lua_pushnil(L);
        while(lua_next(L,i)){
            work(L,1);
            if(lua_type(L,-2)!=LUA_TSTRING)engineError(L,"Unable to cast Array to Dictionary");
            auto key=bytes(L,-2);
            if(key=="SplitApart" && !sweep){
                if(lua_isboolean(L,-1))o.split=lua_toboolean(L,-1);
                else if(lua_type(L,-1)==LUA_TNUMBER)o.split=lua_tonumber(L,-1)!=0;
                else if(key=="SplitApart" && lua_type(L,-1)==LUA_TSTRING && (bytes(L,-1)=="false" || bytes(L,-1)=="true"))o.split=bytes(L,-1)=="true";
                else engineError(L,"argument for Key 'SplitApart' needs to be a boolean");
            }else if(key=="CollisionFidelity" || key=="RenderFidelity" || key=="FluidFidelity"){
                int g=descriptorGroup(key),idx=-1;
                if(auto e=enumHandle(L,-1);e && e->group==g)idx=e->item;
                else if(lua_type(L,-1)==LUA_TSTRING)idx=itemIndex(g,bytes(L,-1));
                if(idx<0)engineError(L,"argument for Key '%s' needs to be a Enum.%s",key.data(),key.data());
                auto name=itemsDB[idx].name;
                if(key=="CollisionFidelity")o.collision=name;
                else if(key=="RenderFidelity")o.render=name;
                else o.fluid=name;
            }else engineError(L,sweep || frag?"Key '%.128s' is not a valid option.":"Key '%.128s' is not a valid member of CSGOptions",lua_tostring(L,-2));
            lua_pop(L,1);
        }
    }
    if(!legacy && !frag && o.collision=="Box")o.collision="Hull";
    if(!sweep && !frag && o.render=="Performance")o.render="Automatic";
    return o;
}
int arrayCount(lua_State* L,int index,bool instances=false){
    deviceValues::require(L,index);
    if(!lua_istable(L,index) || offlineAssets::dictionary(L,index)){
        if(instances)engineError(L,"Unable to cast value to Objects");
        engineError(L,"Unable to cast %s to Array",localData::castName(L,index));
    }
    int n=lua_objlen(L,index);
    if(n<0 || n>512)stop(session(L),"solid input budget",L);
    return n;
}
int objectId(lua_State* L,int i){
    auto v=object(L,i);
    if(!v || !session(L).tree.count(v->id))engineError(L,"Unable to cast value to Object");
    return v->id;
}
void setPose(lua_State* L,Object* o,Engine pose){
    pose.name=0;
    auto set=[&](const char* key){property(L,o,key,-1);lua_pop(L,1);};
    pushEngine(L,pose,"");set("CFrame");pushVec(L,asVec(pose.p));set("Position");
    for(auto k:{"Orientation","Rotation"}){
        pushVec(L,asVec(times3(extractEuler(pose.r,k[0]=='O'?"YXZ":"XYZ"),57.29577951308232)));set(k);
    }
}
void parent(lua_State* L,int id,int dest){
    auto& s=session(L);
    if(s.tree.at(id).parent==dest)return;
    attach(L,id,dest);
    lua_getref(L,s.tree.at(id).ref);
    if(dest)lua_getref(L,s.tree.at(dest).ref);else lua_pushlightuserdata(L,&nilMarker);
    property(L,object(L,-2),"Parent",-1);lua_pop(L,2);
}
int snapshot(lua_State* L,int id){
    cloneInstance(L,id,"",true,true);
    int copy=object(L,-1)->id;lua_pop(L,1);
    return copy;
}
int create(lua_State* L,int source,const string& cls,Engine origin,Cells cells,const Settings& opt,
           std::vector<Operand> history={},bool center=false,bool fragment=false){
    auto& s=session(L);
    auto shape=std::make_shared<Shape>();
    shape->cells=std::move(cells);
    measure(*shape);
    if(!(shape->volume>0))engineError(L,"CSG: Empty geometry");
    for(int i=0;i<3;i++)if(std::abs(shape->centroid[i])<1e-12)shape->centroid[i]=0;
    if(center){
        V3 shift=shape->offset;
        for(auto& c:shape->cells)for(auto& f:c)for(auto& p:f)p=sub3(p,shift);
        for(auto& part:history)part.local.p=sub3(part.local.p,shift);
        origin.p=transformed(origin,shift);
        shape->centroid=sub3(shape->centroid,shift);shape->offset={};
    }
    charge(L,shape->vertices+history.size()*8);
    shape->history=std::move(history);
    bool neg=cls=="NegateOperation",mesh=cls=="MeshPart";
    const char* name=neg?"NegativePart":mesh?"MeshPart":cls=="IntersectOperation"?"Intersection":"Union";
    makeObject(L,{},cls);
    auto o=object(L,-1);
    instance(L,o,cls);localInstance(L,o);initPart(L,o);
    if(mesh)jointOps::init(L,o,cls);
    auto set=[&](const char* key){property(L,o,key,-1);lua_pop(L,1);};
    s.tree.at(o->id).name=name;lua_pushstring(L,name);set("Name");
    s.solids[o->id]=shape;
    setPose(L,o,origin);
    pushVec(L,asVec(shape->size));set("Size");
    if(mesh){
        V3 size=shape->size;
        if(fragment){
            auto parentSize=sizeOf(L,source);
            for(int j=0;j<3;j++)size[j]/=std::max(.001,parentSize[j]);
        }
        pushVec(L,asVec(size));set("MeshSize");
    }else{lua_pushboolean(L,false);set("UsePartColor");}
    pushDefaultEnum(L,"CollisionFidelity",opt.collision);set("CollisionFidelity");
    pushDefaultEnum(L,"RenderFidelity",opt.render);set("RenderFidelity");
    pushDefaultEnum(L,"FluidFidelity",opt.fluid);set("FluidFidelity");
    if(neg){
        lua_pushboolean(L,true);set("Anchored");
        lua_pushboolean(L,false);set("CanCollide");
        lua_pushnumber(L,.1f);set("Transparency");
        pushUI(L,{UiKind::Color,{1.,1.,1.}});set("Color");
        pushUI(L,{UiKind::Brick,{1001}});set("BrickColor");
    }else{
        int f=worldMethods::fieldTable(L,source);
        for(auto k:{"Color","BrickColor","Transparency","Material","MaterialVariant","Reflectance",
                    "CanCollide","Anchored","CanQuery","CanTouch","CastShadow","CustomPhysicalProperties","CollisionGroup"}){
            lua_getfield(L,f,k);
            if(!lua_isnil(L,-1))property(L,o,k,-1);
            lua_pop(L,1);
        }
        lua_pop(L,1);
    }
    int id=o->id;lua_pop(L,1);
    return id;
}
int restore(lua_State* L,const Operand& operand,Engine origin,V3 scale){
    auto& s=session(L);
    auto pose=operand.local;
    pose.p=scaled(pose.p,scale);
    auto cf=compose(origin,pose);
    int copy=snapshot(L,operand.id);
    lua_getref(L,s.tree.at(copy).ref);
    auto obj=object(L,-1);
    setPose(L,obj,cf);
    pushVec(L,asVec(scaled(sizeOf(L,operand.id),scale)));property(L,obj,"Size",-1);
    lua_pop(L,2);
    if(operand.negative)
        return create(L,copy,"NegateOperation",cf,load(L,copy,Engine{}),{},{{copy,Engine{},false}});
    return copy;
}
struct Entry {int id;int index=0;bool fresh=true;};
int publish(lua_State* L,int owner,const string& call,const std::vector<Entry>& entries,bool single){
    auto& s=session(L);
    if(single){
        if(entries.empty()){lua_pushnil(L);return scene::returned(L,call);}
        int id=entries.front().id;
        lua_getref(L,s.tree.at(id).ref);
        emit(L,"call","local "+s.names.at(id)+" = "+call);
        s.producers[id]=s.events;
        return 1;
    }
    if(entries.empty())return scene::list(L,owner,call,{});
    // Emit the constructor once, then derive the observed parts from its array.
    auto name=fresh(s,entries[0].index?"fragments":"parts");
    emit(L,"call","local "+name+" = "+call);
    int seq=s.events;
    lua_createtable(L,int(entries.size()),0);
    int i=0;
    for(auto item:entries){
        ++i;
        if(item.index){
            lua_createtable(L,0,2);lua_pushinteger(L,item.index);lua_setfield(L,-2,"Index");
        }
        lua_getref(L,s.tree.at(item.id).ref);
        if(item.index)lua_setfield(L,-2,"Instance");
        lua_rawseti(L,-2,i);
        if(item.fresh){
            auto rhs=name+"["+std::to_string(i)+"]"+(item.index?".Instance":"");
            emit(L,"read","local "+s.names.at(item.id)+" = "+rhs,-1,originMeta(Sources{seq}));
            s.producers[item.id]=s.events;
        }
    }
    return 1;
}
int unary(lua_State* L,int owner,string_view op,const string& call){
    auto& s=session(L);
    bool negate=op=="NegateAsync";
    int n=arrayCount(L,2,true);
    if(!n)engineError(L,"GeometryService:%s: requires instances; no instances passed.",op.data());
    std::vector<int> inputs;
    for(int i=1;i<=n;i++){
        lua_rawgeti(L,2,i);int id=objectId(L,-1);lua_pop(L,1);
        if(!localPart(s,id) || s.classes.at(id)=="MeshPart")engineError(L,"GeometryService:%s: %s failed: Part type not supported in CSG. Only blocks, spheres, cylinders, wedges and corner-wedges are currently supported.",op.data(),negate?"Negation":"Separate");
        inputs.push_back(id);
    }
    std::vector<Entry> result;
    std::vector<std::pair<int,int>> moves;
    for(auto id:inputs){
        auto origin=pose(L,id);
        int dest=s.tree.at(id).parent;
        auto shape=s.solids.count(id)?s.solids.at(id):nullptr;
        if(!shape && !negate && isClass(s.classes.at(id),"PartOperation"))
            engineError(L,"GeometryService:SeparateAsync: Separate failed: Something went wrong. CSG returned error code -6. Please file a bug report, preferably with a file containing the problematic object(s).");
        if(shape && !shape->history.empty() && (!negate || s.classes.at(id)=="NegateOperation")){
            auto scale=ratio(*shape,sizeOf(L,id));
            for(auto& part:shape->history){
                int fresh=restore(L,part,origin,scale);
                result.push_back({fresh});moves.emplace_back(fresh,dest);
            }
        }else if(negate){
            int copy=snapshot(L,id);
            int fresh=create(L,id,"NegateOperation",origin,load(L,id,Engine{}),{},{{copy,Engine{},false}});
            result.push_back({fresh});moves.emplace_back(fresh,dest);
        }else{result.push_back({id,0,false});continue;}
        moves.emplace_back(id,0);
    }
    for(auto [id,p]:moves)parent(L,id,p);
    return publish(L,owner,call,result,false);
}
int generate(lua_State* L,int owner,bool frag,const string& call){
    auto opt=settings(L,frag?"FragmentAsync":"SweepPartAsync",4,false);
    int n=arrayCount(L,3);
    deviceValues::require(L,2);
    auto& s=session(L);
    int source=objectId(L,2);
    if(!localPart(s,source))engineError(L,"Expected BasePart");
    auto origin=pose(L,source);
    std::vector<Entry> parts;
    if(frag){
        Face sites;
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,3,i);
            auto p=vec(L,-1);
            if(!p || p->dims!=3)engineError(L,"GeometryService:FragmentAsync: `sites` contains a non-Vector3 value.");
            auto site=transformed(inverse(origin),readV(L,-1));validate(L,site);
            sites.push_back(site);lua_pop(L,1);
        }
        // Coincident sites still own distinct fragments. Use a small,
        // deterministic local displacement; the engine's jitter is unknown.
        auto size=sizeOf(L,source);
        Face original=sites;
        for(size_t i=0;i<sites.size();i++){
            size_t rank=0;
            for(size_t j=0;j<i;j++)if(len3(sub3(original[i],original[j]))<1e-7)++rank;
            if(rank){
                size_t k=(5-rank%3)%3;
                double step=.002*size[k]*(1+(rank-1)/6);
                sites[i][k]+=((rank-1)/3)%2?-step:step;
            }
        }
        auto cells=load(L,source,Engine{});
        for(int i=0;i<n;i++){
            auto chunks=components(L,fragment(L,cells,sites,i),opt.split);
            for(auto& chunk:chunks)
                parts.push_back({create(L,source,"MeshPart",origin,std::move(chunk),opt,{},false,true),i+1});
        }
    }else{
        std::vector<Engine> frames;
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,3,i);
            frames.push_back(requireEngine(L,-1,Frame));
            lua_pop(L,1);
        }
        if(n<2)engineError(L,"SweepPartAsync requires two or more frames");
        auto cells=sweepCells(L,source,origin,frames);
        if(!cells.empty())parts.push_back({create(L,source,"MeshPart",origin,std::move(cells),opt)});
    }
    return publish(L,owner,call,parts,!frag);
}
int booleanOp(lua_State* L,int owner,bool legacy,string_view op,const string& call){
    auto& s=session(L);
    Settings opt=settings(L,op,4,legacy);
    int list=legacy?2:3;
    int count=arrayCount(L,list,legacy);
    if(!legacy)deviceValues::require(L,2);
    int source=legacy?owner:objectId(L,2);
    std::vector<int> inputs;
    auto linked=[&](int id){
        for(;id;id=s.tree.at(id).parent)if(s.classes.at(id)=="DataModel")return true;
        return false;
    };
    bool linkedInput=linked(source);
    bool mesh=s.classes.at(source)=="MeshPart";
    for(int i=1;i<=count;i++){
        lua_rawgeti(L,list,i);int id=objectId(L,-1);lua_pop(L,1);
        inputs.push_back(id);linkedInput|=linked(id);
        mesh|=s.classes.at(id)=="MeshPart";
    }
    if(legacy && !linkedInput)engineError(L,"CSG API requires at least one object to be linked to a DataModel");
    if(!localPart(s,source))engineError(L,"CSG: One of the primitives was of unknown type (error -4)");
    auto origin=pose(L,source);
    Cells primary=load(L,source,Engine{}),others;
    for(auto id:inputs){
        if(!localPart(s,id))engineError(L,"CSG: One of the primitives was of unknown type (error -4)");
        auto cf=compose(inverse(origin),pose(L,id));
        combine(L,others,load(L,id,cf),"UnionAsync");
    }
    if(count)combine(L,primary,std::move(others),op);
    auto groups=components(L,std::move(primary),opt.split);
    std::vector<Entry> parts;
    if(!groups.empty()){
        std::vector<Operand> history;
        if(!mesh){
            for(auto id:inputs)history.push_back({snapshot(L,id),compose(inverse(origin),pose(L,id)),op=="SubtractAsync"});
            history.push_back({snapshot(L,source),Engine{},false});
        }
        auto cls=mesh?"MeshPart":op=="IntersectAsync" && count?"IntersectOperation":"UnionOperation";
        for(auto& chunk:groups)
            parts.push_back({create(L,source,cls,origin,std::move(chunk),opt,history,legacy)});
    }
    return publish(L,owner,call,parts,legacy);
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    if(op=="GetDebugAppliedForce" || op=="GetDebugAppliedTorque"){
        deviceValues::require(L,2);
        if(!lua_isnumber(L,2) && !lua_isboolean(L,2))engineError(L,"Unable to cast %s to int",localData::castName(L,2));
        engineError(L,"Querying applied forces is not currently supported.");
    }
    if(op=="BakeToMeshAsync" || op=="SplitApartAsync"){
        if(!lua_isnoneornil(L,3))editable::dictionaryArg(L,3);
        deviceValues::require(L,2);
        if(op=="SplitApartAsync"){
            arrayCount(L,2);
            engineError(L,"GeometryService:SplitApartAsync: This API is not yet released!");
        }
        objectId(L,2);
        engineError(L,"GeometryService:BakeToMeshAsync: This API is not available yet");
    }
    if(op=="SeparateAsync" || op=="NegateAsync")return unary(L,id,op,call);
    if(op=="FragmentAsync" || op=="SweepPartAsync")return generate(L,id,op=="FragmentAsync",call);
    return booleanOp(L,id,cls!="GeometryService",op,call);
}
} // namespace solid
