// A local template contains the hierarchy and public transforms only.
// LocalScript instances are inert. No character assets or scripts are loaded.
void initLocalInstance(lua_State*,const string&);
namespace characterRig {
struct Node {
    int parent;
    const char *type,*name;
    int a=0,b=0;
    double values[24]={};
};
#include "rig_defaults.inc"

bool handles(string_view cls,string_view op){
    return cls=="Players" && (op=="CreateHumanoidModelFromDescription" ||
                             op=="CreateHumanoidModelFromDescriptionAsync");
}
int create(lua_State* L,int parent,const string& cls,const char* name){
    auto& s=session(L);
    if(s.cloneCount>=4096)stop(s,"clone object budget",L);
    ++s.cloneCount;
    string path=parent?s.names.at(parent)+"["+quote(name)+"]":string();
    makeObject(L,path,"character");
    int id=object(L,-1)->id;
    instance(L,object(L,-1),cls);
    initLocalInstance(L,cls);
    lua_pop(L,1);
    localCatalog::setName(L,id,name);
    if(parent)solid::parent(L,id,parent);
    return id;
}
// Legacy description fields mirror the first matching body-part child.
const char* bodyKey(string_view key){
    for(auto part:{"Head","LeftArm","RightArm","LeftLeg","RightLeg","Torso"})
        if(key==part || key==string(part)+"Color")return part;
    return nullptr;
}
int findPart(lua_State* L,int id,const char* name){
    for(int child:scene::matching(L,id,"BodyPartDescription")){
        int f=worldMethods::fieldTable(L,child);
        lua_getfield(L,f,"BodyPart");
        auto e=enumHandle(L,-1);
        bool same=e && e->item>=0 && itemsDB[e->item].name==name;
        lua_pop(L,2);
        if(same)return child;
    }
    return 0;
}
void sync(lua_State* L,int id,string_view key,bool write){
    auto part=bodyKey(key);
    if(!part)return;
    bool color=key!=part;
    const char* field=color?"Color":"AssetId";
    int child=findPart(L,id,part);
    if(write){
        if(color && (!uiValue(L,3) || uiValue(L,3)->kind!=UiKind::Color))engineError(L,"Unable to cast value to Color3");
        if(!color && !lua_isnumber(L,3))engineError(L,"Unable to cast value to int64");
        if(!child){
            if(session(L).tree.at(id).locked)engineError(L,"Cannot add child to a destroyed instance");
            child=create(L,id,"BodyPartDescription","BodyPartDescription");
            int f=worldMethods::fieldTable(L,child);
            pushDefaultEnum(L,"BodyPart",part);lua_setfield(L,f,"BodyPart");
            lua_pop(L,1);
        }
        int f=worldMethods::fieldTable(L,child);
        lua_pushvalue(L,3);lua_setfield(L,f,field);
        lua_pop(L,1);
    }else{
        int f=worldMethods::fieldTable(L,id);
        if(child){
            int from=worldMethods::fieldTable(L,child);
            lua_getfield(L,from,field);lua_remove(L,from);
        }else if(color)pushUI(L,{UiKind::Color,{}});
        else lua_pushinteger(L,0);
        lua_setfield(L,f,string(key).c_str());
        lua_pop(L,1);
    }
}
Engine frame(const double* v){
    Engine f;
    for(int i=0;i<3;++i){
        f.p[i]=float(v[i]);
        for(int j=0;j<3;++j)f.r[j][i]=float(v[3+i*3+j]);
    }
    return f;
}
const char* shade(string_view name){
    if(name=="Head")return "HeadColor";
    if(name=="HumanoidRootPart")return nullptr;
    if(name.find("Torso")!=name.npos)return "TorsoColor";
    bool leg=name.find("Leg")!=name.npos || name.find("Foot")!=name.npos;
    if(name.find("Left")==0)return leg?"LeftLegColor":"LeftArmColor";
    return leg?"RightLegColor":"RightArmColor";
}
const char* scaleField(string_view n){
    for(auto field:{"BodyTypeScale","HeadScale"})if(n==field)return field;
    for(auto field:{"DepthScale","WidthScale","HeightScale","ProportionScale"})
        if(n.substr(0,4)=="Body" && n.substr(4)==field)return field;
    return nullptr;
}
int build(lua_State* L,const string& call){
    auto& s=session(L);
    if(!lua_isnoneornil(L,4))deviceValues::item(L,4,"AssetTypeVerification");
    int rig=deviceValues::item(L,3,"HumanoidRigType");
    bool modern=itemsDB[rig].name=="R15";
    deviceValues::require(L,2);
    int source=clientPlayer::instanceArg(L,2);
    if(s.classes.at(source)!="HumanoidDescription")
        engineError(L,"Argument 1 is invalid: expected 'HumanoidDescription' instance type");
    if(!lua_checkstack(L,32))stop(s,"clone stack budget",L);
    const Node* nodes=modern?segmented:classic;
    const int count=modern?int(std::size(segmented)):int(std::size(classic));
    std::vector<int> ids(count+1);
    ids[0]=create(L,0,"Model","Player");
    for(int i=1;i<=count;i++){
        const auto& node=nodes[i-1];
        int parent=ids[node.parent];
        if(string_view(node.type)=="HumanoidDescription"){
            cloneInstance(L,source,"",!s.tree.at(source).archivable,true);
            ids[i]=object(L,-1)->id;lua_pop(L,1);
            localCatalog::setName(L,ids[i],node.name);
            solid::parent(L,ids[i],parent);
        }else ids[i]=create(L,parent,node.type,node.name);
    }
    for(auto part:{"Head","LeftArm","LeftLeg","RightArm","RightLeg","Torso"})
        sync(L,source,string(part)+"Color",false);
    int src=worldMethods::fieldTable(L,source);
    auto ratio=[&](const char* key){
        lua_getfield(L,src,key);
        double value=lua_type(L,-1)==LUA_TNUMBER?lua_tonumber(L,-1):1;
        lua_pop(L,1);
        return std::isfinite(value)?double(float(value)):1.;
    };
    V3 body{1,1,1};
    if(modern)body={ratio("WidthScale"),ratio("HeightScale"),ratio("DepthScale")};
    double head=modern?ratio("HeadScale"):1;
    for(int i=1;i<=count;i++){
        const auto& node=nodes[i-1];
        const double* v=node.values;
        string_view cls(node.type),name(node.name);
        lua_getref(L,s.tree.at(ids[i]).ref);
        auto obj=object(L,-1);
        auto set=[&](const char* k){property(L,obj,k,-1);lua_pop(L,1);};
        auto ref=[&](const char* k,int n){lua_getref(L,s.tree.at(ids[n]).ref);set(k);};
        auto vec=[&](const char* k,V3 t){pushVec(L,asVec(t));set(k);};
        if(cls=="Humanoid"){
            pushDefaultEnum(L,"HumanoidRigType",modern?"R15":"R6");set("RigType");
            if(modern){lua_pushnumber(L,float(2.192423105239868*body[1]));set("HipHeight");}
        }else if(cls=="Part" || cls=="MeshPart"){
            V3 size;
            for(int j=0;j<3;j++)size[j]=v[j]*(name=="Head"?head:body[j]);
            vec("Size",size);
            solid::setPose(L,obj,frame(v+3));
            lua_pushboolean(L,v[15]!=0);set("CanCollide");
            lua_pushboolean(L,v[16]!=0);set("Massless");
            lua_pushnumber(L,v[17]);set("Transparency");
            if(auto key=shade(name)){
                lua_getfield(L,src,key);
                auto color=checkedUI(L,-1);
                set("Color");
                if(auto b=nearestBrick(color.v)){pushUI(L,{UiKind::Brick,{double(b->number)}});set("BrickColor");}
            }
        }else if(cls=="Attachment"){
            Engine f=frame(v);
            bool face=string_view(nodes[node.parent-1].name)=="Head";
            for(int j=0;j<3;j++)f.p[j]=float(f.p[j]*(face?head:body[j]));
            pushEngine(L,f,"");set("CFrame");
        }else if(cls=="Vector3Value")vec("Value",{v[0],v[1],v[2]});
        else if(cls=="NumberValue"){
            auto key=scaleField(name);
            lua_pushnumber(L,key?ratio(key):v[0]);set("Value");
        }else if(cls=="BodyColors"){
            for(auto k:{"HeadColor","LeftArmColor","LeftLegColor","RightArmColor","RightLegColor","TorsoColor"}){
                lua_getfield(L,src,k);set((string(k)+"3").c_str());
            }
        }else if(cls=="Motor6D" || cls=="NoCollisionConstraint"){
            ref("Part0",node.a);ref("Part1",node.b);
            if(cls=="Motor6D"){
                pushEngine(L,frame(v),"");set("C0");
                pushEngine(L,frame(v+12),"");set("C1");
            }
        }else if(cls=="AnimationConstraint" || cls=="BallSocketConstraint"){
            ref("Attachment0",node.a);ref("Attachment1",node.b);
        }
        lua_pop(L,1);
    }
    lua_pop(L,1);
    lua_getref(L,s.tree.at(ids[0]).ref);
    lua_getref(L,s.tree.at(ids[1]).ref);
    property(L,object(L,-2),"PrimaryPart",-1);
    lua_pop(L,1);
    emit(L,"call","local "+s.names.at(ids[0])+" = "+call);
    for(int id:ids)s.producers[id]=s.events;
    return 1;
}
} // namespace characterRig
