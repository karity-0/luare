// Offline rig metadata and chain geometry. No animation or solver step is run.
namespace rigQuery {
bool handles(string_view cls,string_view op){
    if(cls=="HumanoidRigDescription")
        return op=="GetJoint" || op=="GetJointFromName" || op=="SetJoint" || op=="SetTposeAdjustment" ||
            op=="GetJointNames" || op=="GetR6JointNames" || op=="GetR15JointNames" || op=="GetR15JointLabels";
    if(cls=="IKControl")return op=="GetChainCount" || op=="GetChainLength" ||
        op=="GetNodeLocalCFrame" || op=="GetNodeWorldCFrame" || op=="GetRawFinalTarget" || op=="GetSmoothedFinalTarget";
    if(cls=="UIDragDetector")return op=="GetReferencePosition" || op=="GetReferenceRotation" ||
        op=="AddConstraintFunction" || op=="SetDragStyleFunction";
    return false;
}
struct Joint {const char* label;const char* part;int rig;};
constexpr Joint joints[]={
    {"Root","LowerTorso",6},{"Waist","UpperTorso",15},{"Spine","",0},{"Chest","",0},{"Neck","Head",6},{"HeadBase","",0},
    {"LeftClavicle","",0},{"LeftShoulder","LeftUpperArm",6},{"LeftElbow","LeftLowerArm",15},{"LeftWrist","LeftHand",15},
    {"RightClavicle","",0},{"RightShoulder","RightUpperArm",6},{"RightElbow","RightLowerArm",15},{"RightWrist","RightHand",15},
    {"LeftHip","LeftUpperLeg",6},{"LeftKnee","LeftLowerLeg",15},{"LeftAnkle","LeftFoot",15},{"LeftToeBase","",0},
    {"RightHip","RightUpperLeg",6},{"RightKnee","RightLowerLeg",15},{"RightAnkle","RightFoot",15},{"RightToeBase","",0}
};
int reference(lua_State* L,int id,const char* field){
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,field);
    auto obj=object(L,-1);
    int out=obj && session(L).tree.count(obj->id)?obj->id:0;
    lua_pop(L,2);return out;
}
int description(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    if(k=="GetJointNames" || k=="GetR6JointNames" || k=="GetR15JointNames" || k=="GetR15JointLabels"){
        int index=0;lua_newtable(L);
        for(auto& j:joints){
            if(k=="GetR6JointNames" && j.rig!=6)continue;
            if(k!="GetJointNames" && !j.rig)continue;
            if(k=="GetR15JointLabels")pushDefaultEnum(L,"RigLabel",j.label);
            else lua_pushstring(L,j.label);
            lua_rawseti(L,-2,++index);
        }
        resultTable(L,id,call,"joints");return 1;
    }
    if(k=="SetJoint"){
        if(lua_isnone(L,3))engineError(L,"Argument 2 missing or nil");
        auto obj=object(L,3);
        if(!lua_isnil(L,3) && (!obj || !s.tree.count(obj->id)))engineError(L,"Unable to cast value to Object");
    }
    if(k=="SetTposeAdjustment"){
        deviceValues::require(L,3);
        if(!engine(L,3) || engine(L,3)->kind!=Frame)
            engineError(L,"Unable to cast %s to CoordinateFrame",localData::castName(L,3));
    }
    deviceValues::require(L,2);
    int item=-1;
    if(k=="GetJointFromName"){
        if(lua_type(L,2)==LUA_TSTRING){
            auto word=bytes(L,2);
            auto matches=[&](string_view name){
                if(word.empty() || name.size()!=word.size())return false;
                for(size_t i=0;i<name.size();++i)
                    if(std::tolower((unsigned char)word[i])!=std::tolower((unsigned char)name[i]))return false;
                return true;
            };
            for(auto& joint:joints)if(matches(joint.label) || matches(joint.part)){
                item=itemIndex(descriptorGroup("RigLabel"),joint.label);break;
            }
        }
    }else{
        if(object(L,2))engineError(L,"Unable to cast Instance to RigLabel");
        item=deviceValues::item(L,2,"RigLabel");
    }
    auto key=std::make_pair(id,item);
    bool valid=item>=0 && itemsDB[item].value!=0;
    if(k=="SetTposeAdjustment"){
        if(valid)localData::replace(L,s.rigAdjustments[key],3);
        return scene::done(L,call);
    }
    if(k=="SetJoint"){
        if(valid)s.rigJoints[key]=lua_isnil(L,3)?0:object(L,3)->id;
        return scene::done(L,call);
    }
    auto it=s.rigJoints.find(key);
    if(it!=s.rigJoints.end() && it->second)lua_getref(L,s.tree.at(it->second).ref);
    else lua_pushnil(L);
    return scene::returned(L,call);
}
int numberArg(lua_State* L,int i){
    deviceValues::require(L,i);
    if(lua_isboolean(L,i))return lua_toboolean(L,i);
    if(!lua_isnumber(L,i))engineError(L,"Unable to cast %s to int",localData::castName(L,i));
    double n=std::round(lua_tonumber(L,i));
    return (n>=-2147483648. && n<=2147483647.)?int(n):0;
}
std::vector<int> collectChain(lua_State* L,int id){
    auto& s=session(L);
    int root=reference(L,id,"ChainRoot"),tip=reference(L,id,"EndEffector");
    if(!root || !tip)return {};
    auto bone=[&](int i){return i && s.classes.at(i)=="Bone";};
    if(!bone(tip) && isClass(s.classes.at(tip),"Attachment") && bone(s.tree.at(tip).parent))
        tip=s.tree.at(tip).parent;
    std::vector<int> out;
    std::map<int,int> predecessors;
    bool scanned=false;
    for(int cur=tip;cur;){
        if(++s.boundsWork>1000000 || out.size()>=256)stop(s,"IK chain budget",L);
        if(std::find(out.begin(),out.end(),cur)!=out.end())break;
        if(!localPart(s,cur) && !isClass(s.classes.at(cur),"Attachment"))break;
        out.push_back(cur);
        if(cur==root)break;
        if(bone(cur)){cur=s.tree.at(cur).parent;continue;}
        if(!localPart(s,cur))break;
        if(!scanned){
            for(auto& entry:s.tree){
                if(++s.boundsWork>1000000)stop(s,"IK joint budget",L);
                if(entry.second.parent && s.classes.at(entry.first)=="Motor6D"){
                    int a=reference(L,entry.first,"Part0"),b=reference(L,entry.first,"Part1");
                    if(a && b)predecessors.emplace(b,a);
                }
            }
            scanned=true;
        }
        auto from=predecessors.find(cur);
        if(from==predecessors.end())break;
        cur=from->second;
    }
    std::reverse(out.begin(),out.end());return out;
}
int ik(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    if(k=="GetSmoothedFinalTarget" || k=="GetRawFinalTarget")return pushEngine(L,{},call);
    auto& chains=s.ikChains;
    if(!chains.count(id))chains.emplace(id,collectChain(L,id));
    auto& chain=chains.at(id);
    auto frame=[&](int part,bool world){
        auto pose=scene::localFrame(L,part);
        if(world && isClass(s.classes.at(part),"Attachment"))return compose(scene::parentFrame(L,part),pose);
        return pose;
    };
    if(k=="GetChainCount")lua_pushinteger(L,chain.empty()?0:int(chain.size()-1));
    else if(k=="GetChainLength"){
        float length=0;
        for(size_t i=1;i<chain.size();i++){
            if(++s.boundsWork>1000000)stop(s,"IK length budget",L);
            auto offset=sub3(frame(chain[i],true).p,frame(chain[i-1],true).p);
            length+=std::sqrt(float(inner3(offset,offset)));
        }
        lua_pushnumber(L,length);
    }else{
        int i=numberArg(L,2);
        Engine result;
        if(i>0 && size_t(i)<=chain.size())result=frame(chain[i-1],k=="GetNodeWorldCFrame");
        return pushEngine(L,result,call);
    }
    return scene::returned(L,call);
}
int drag(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    if(k=="AddConstraintFunction" || k=="SetDragStyleFunction" || k=="SetPermissionPolicyFunction"){
        bool add=k=="AddConstraintFunction";
        int i=add?3:2;
        deviceValues::require(L,i);
        if(!lua_isfunction(L,i))engineError(L,"Unable to cast %s to Function",localData::castName(L,i));
        if(!add){
            localData::replace(L,k=="SetPermissionPolicyFunction"?s.dragPolicies[id]:s.dragStyles[id],i);
            return scene::done(L,call);
        }
        int priority=numberArg(L,2);
        auto label=makeObject(L,{},"connection");
        luaL_getmetatable(L,"KarityConnection");lua_setmetatable(L,-2);
        int conn=object(L,-1)->id;
        auto callback=s.refs.find(lua_topointer(L,i));
        int cb=callback==s.refs.end()?0:callback->second;
        s.connections.emplace(conn,Connection{lua_ref(L,-1),true,0,cb,lua_ref(L,i),false,++s.serial});
        s.dragConstraints[id].emplace(priority,conn);
        emit(L,"call","local "+label+" = "+call,-1,",\"connection\":"+std::to_string(conn)+",\"active\":true");
        return 1;
    }
    int ref=reference(L,id,"ReferenceUIInstance");
    if(!ref){
        int parent=s.tree.at(id).parent;
        ref=parent?s.tree.at(parent).parent:0;
        if(!ref)ref=parent;
    }
    bool pos=k=="GetReferencePosition";
    if(ref && isClass(s.classes.at(ref),"GuiObject")){
        int f=worldMethods::fieldTable(L,ref);
        lua_getfield(L,f,pos?"Position":"Rotation");
        if(pos){
            if(auto value=uiValue(L,-1))return pushUI(L,*value,namedValue(L,call,"position"));
        }else if(lua_isnumber(L,-1))return scene::returned(L,call);
    }
    if(pos)return pushUI(L,{UiKind::Size,{}},namedValue(L,call,"position"));
    lua_pushnumber(L,0);return scene::returned(L,call);
}
// Property-driven drag updates do not synthesize mouse or touch input.
// A reference frame interprets the requested translation in its own axes.
void moveGui(lua_State* L,int id,bool rotating){
    auto& s=session(L);
    int owner=s.tree.at(id).parent;
    if(!owner || !isClass(s.classes.at(owner),"GuiObject") || s.tree.at(owner).locked)return;
    auto parent=s.tree.at(owner).parent;
    int ref=reference(L,id,"ReferenceUIInstance");
    if(ref && !isClass(s.classes.at(ref),"GuiObject"))return;
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,"ResponseStyle");
    auto style=enumHandle(L,-1);
    string_view response=style && style->item>=0?itemsDB[style->item].name:string_view{};
    lua_pop(L,1);
    bool scale=response=="Scale";
    if(!scale && response!="Offset"){lua_pop(L,1);return;}
    auto dim=uiValue(L,3);
    if(rotating?!lua_isnumber(L,3):(!dim || dim->kind!=UiKind::Size)){lua_pop(L,1);return;}
    GuiNode gui(L,owner);
    GuiBox space=resolveGui(L,parent);
    double angle=rotating?float(lua_tonumber(L,3)):0;
    double delta[2]{};
    auto pixels=[&](int axis,const GuiBox& bounds){
        return float(float(dim->v[axis*2])*float(bounds.size[axis])+float(dim->v[axis*2+1]));
    };
    if(ref){
        GuiBox base=resolveGui(L,ref),current=resolveGui(L,owner);
        double dx=current.pos[0]+current.size[0]*.5-base.pos[0]-base.size[0]*.5;
        double dy=current.pos[1]+current.size[1]*.5-base.pos[1]-base.size[1]*.5;
        double tx,ty;
        constexpr double degree=0.017453292519943295;
        if(rotating){
            double radius=std::hypot(dx,dy);
            // Keep the relative rotation in float degrees before rotating
            // the existing offset. The final pixel delta truncates toward zero.
            double local=angle*degree;
            float bearing=float(std::atan2(dy,dx))*180.f/3.14159265358979323846f;
            angle=float(angle+base.rotation-bearing);
            float turn=float(angle)*float(degree);
            float c=float(std::cos(double(turn))),sn=float(std::sin(double(turn)));
            tx=float(dx)*c-float(dy)*sn;
            ty=float(dx)*sn+float(dy)*c;
            UiValue value{UiKind::Size};
            value.v[1]=std::round(radius*std::cos(local));
            value.v[3]=std::round(radius*std::sin(local));
            pushUI(L,value);lua_setfield(L,f,"DragUDim2");
        }else{
            double x=pixels(0,base),y=pixels(1,base);
            tx=x*base.cosine-y*base.sine;
            ty=y*base.cosine+x*base.sine;
        }
        delta[0]=(tx-dx)*space.cosine+(ty-dy)*space.sine;
        delta[1]=(ty-dy)*space.cosine-(tx-dx)*space.sine;
    }else if(!rotating){
        for(int i=0;i<2;i++)delta[i]=pixels(i,space);
    }
    lua_pop(L,1);
    int fields=worldMethods::fieldTable(L,owner);
    std::vector<string> keys;
    auto pos=gui.pos;
    for(int i=0;i<2;i++){
        if(scale){
            if(space.size[i]!=0)pos.v[i*2]=float(pos.v[i*2]+delta[i]/space.size[i]);
        }else pos.v[i*2+1]=wrappedOffset(pos.v[i*2+1]+std::trunc(delta[i]));
    }
    if(!std::equal(pos.v,pos.v+4,gui.pos.v)){
        pushUI(L,pos);lua_setfield(L,fields,"Position");
        keys.emplace_back("Position");
    }
    if(rotating && angle!=0){
        lua_pushnumber(L,float(gui.rotation+angle));lua_setfield(L,fields,"Rotation");
        keys.emplace_back("Rotation");
    }
    lua_pop(L,1);
    if(!keys.empty()){
        s.layoutCache.clear();s.pageBounds.erase(owner);
        publishProperties(L,owner,keys,false,0,0,[](const string&){});
    }
}
void init(lua_State* L,Object* o,string_view cls){
    if(cls=="UIDragDetector"){
        auto put=[&](const char* key){property(L,o,key,-1);lua_pop(L,1);};
        lua_pushboolean(L,true);put("Enabled");
        pushDefaultEnum(L,"UIDragDetectorDragStyle","TranslatePlane");put("DragStyle");
        pushDefaultEnum(L,"UIDragDetectorResponseStyle","Offset");put("ResponseStyle");
        pushDefaultEnum(L,"UIDragDetectorBoundingBehavior","Automatic");put("BoundingBehavior");
        pushDefaultEnum(L,"UIDragDetectorDragSpace","Parent");put("DragSpace");
        pushDefaultEnum(L,"UIDragDetectorDragRelativity","Absolute");put("DragRelativity");
        pushVec(L,{2,{1,0}});put("DragAxis");
        for(auto key:{"MinDragTranslation","MaxDragTranslation"}){pushUI(L,{UiKind::Size,{}});put(key);}
        for(auto key:{"MinDragAngle","MaxDragAngle"}){lua_pushnumber(L,0);put(key);}
        pushUI(L,{UiKind::Size,{}});property(L,o,"DragUDim2",-1);lua_pop(L,1);
        lua_pushnumber(L,0);property(L,o,"DragRotation",-1);lua_pop(L,1);
        lua_pushlightuserdata(L,&nilMarker);property(L,o,"ReferenceUIInstance",-1);lua_pop(L,1);
    }
    if(cls=="IKControl"){
        lua_pushlightuserdata(L,&nilMarker);
        for(auto key:{"ChainRoot","EndEffector","Target","Pole"})property(L,o,key,-1);
        lua_pop(L,1);
        pushEngine(L,{},"");
        for(auto key:{"Offset","EndEffectorOffset"})property(L,o,key,-1);
        lua_pop(L,1);
    }
}
int invoke(lua_State* L,int id,string_view cls,string_view k,const string& call){
    if(cls=="IKControl")return ik(L,id,k,call);
    if(cls=="UIDragDetector")return drag(L,id,k,call);
    return description(L,id,k,call);
}
}
