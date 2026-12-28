// Rigid-body values for isolated local primitives in world coordinates.
namespace rigidValues {
bool handles(string_view op){
    for(auto k:{"ApplyImpulse","ApplyAngularImpulse","ApplyImpulseAtPosition","AngularAccelerationToTorque",
        "TorqueToAngularAcceleration","GetNetworkOwner","SetNetworkOwner","SetNetworkOwnershipAuto"})
        if(op==k)return true;
    return false;
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    int root=worldMethods::root(s,id);
    bool anchored=worldMethods::flag(L,id,"Anchored");
    if(op.find("Network")!=string_view::npos){
        if(!root || s.classes.at(root)!="Workspace")
            engineError(L,"Can only call Network Ownership API on a part that is descendent of Workspace");
        if(anchored)engineError(L,"Network Ownership API cannot be called on Anchored parts or parts welded to Anchored parts.");
        if(op=="GetNetworkOwner"){lua_pushnil(L);return scene::returned(L,call);}
        return scene::done(L,call);
    }
    if(op=="ApplyImpulseAtPosition"){animation::require(L,3);readV(L,3);}
    animation::require(L,2);
    auto input=readV(L,2);
    // No physics step consumes impulses in an edit session.
    if(op.substr(0,5)=="Apply")return scene::done(L,call);
    bool inverse=op=="TorqueToAngularAcceleration";
    V3 omega=lua_isnoneornil(L,3)?V3{}:readV(L,3);
    if(!root || anchored){
        double inf=std::numeric_limits<double>::infinity();
        return vectorResult(L,inverse?V3{}:V3{inf,inf,inf},call);
    }
    int f=worldMethods::fieldTable(L,id);
    auto basis=partFrame(L,f,"CFrame").r;
    lua_getfield(L,f,"Size");auto size=readV(L,-1);lua_pop(L,1);
    lua_getfield(L,f,"Shape");
    auto shape=enumHandle(L,-1);
    auto kind=shape && shape->item>=0?itemsDB[shape->item].name:string_view{};
    lua_pop(L,2);
    UiValue material{UiKind::Physical};
    if(!currentPhysical(L,material))engineError(L,"No physical material for part");
    float a=std::max(.05f,float(size[0])),b=std::max(.05f,float(size[1])),c=std::max(.05f,float(size[2]));
    float density=float(material.v[0]);
    V3 inertia{};
    if(kind=="Ball"){
        float radius=std::min({a,b,c})*.5f;
        float mass=float(4.*3.141592653589793/3.*radius*radius*radius*density);
        inertia.fill(.4f*mass*radius*radius);
    }else if(kind=="Cylinder"){
        float r=std::min(b,c)*.5f;
        float mass=float(3.141592653589793*r*r*a*density);
        float transverse=mass*(3*r*r+a*a)/12;
        inertia={.5f*mass*r*r,transverse,transverse};
    }else{
        float mass=a*b*c*density;
        inertia={mass*(b*b+c*c)/12,mass*(a*a+c*c)/12,mass*(a*a+b*b)/12};
    }
    auto transform=[&](V3 v,bool reciprocal){
        auto local=frameRotate(transposed(basis),v);
        for(int i=0;i<3;i++)local[i]=reciprocal?float(local[i])/float(inertia[i]):float(local[i])*float(inertia[i]);
        return frameRotate(basis,local);
    };
    auto gyro=frameCross(omega,transform(omega,false));
    V3 out=inverse?transform(sub3(input,gyro),true):plus3(transform(input,false),gyro);
    return vectorResult(L,out,call,0,{"Size","Shape","CFrame","Material","CustomPhysicalProperties"});
}
}
