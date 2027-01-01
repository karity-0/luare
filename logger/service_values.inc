// Local computations only. No service transport or host state is used.
namespace serviceValues {
bool runQuery(string_view key){
    return key=="IsClient" || key=="IsServer" || key=="IsRunning" || key=="IsEdit" ||
           key=="IsRunMode" || key=="IsStudio" || key=="IsResimulating";
}
// Check the declaring class, including overrides, before dispatching inherited methods.
const char* requiredCapability(string_view cls,string_view key){
    if(key.size()>255)return nullptr;
    for(int depth=0;!cls.empty() && depth<64;depth++){
        auto entry=catalog(classesDB,cls);
        if(!entry)return nullptr;
        auto member=string(cls)+"."+string(key);
        if(auto rule=catalog(methodSecurity,member))return rule->capability;
        if(std::binary_search(std::begin(instanceFunctions),std::end(instanceFunctions),string_view(member)))return nullptr;
        cls=entry->parent;
    }
    return nullptr;
}
void urlEncode(lua_State* L){
    if(lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
    if(lua_isboolean(L,2))lua_pushstring(L,lua_toboolean(L,2)?"true":"false");
    else if(lua_istable(L,2) && lua_objlen(L,2)==0){
        lua_pushnil(L);
        if(lua_next(L,2))luaL_error(L,"Unable to cast Dictionary to string");
        lua_pushliteral(L,"{}");
    }else lua_pushvalue(L,2);
    size_t size=0;
    auto src=luaL_checklstring(L,-1,&size);
    if(size>8*MiB)luaL_error(L,"URL input too large");
    constexpr char digits[]="0123456789ABCDEF";
    string out;
    out.reserve(size);
    for(size_t i=0;i<size;i++){
        unsigned char c=src[i];
        if((c>='0' && c<='9') || (c>='A' && c<='Z') || (c>='a' && c<='z'))out+=char(c);
        else {out+='%';out+=digits[c>>4];out+=digits[c&15];}
    }
    lua_pushlstring(L,out.data(),out.size());
}
int easingArg(lua_State* L,int idx,string_view group){
    int g=descriptorGroup(group);
    if(lua_type(L,idx)==LUA_TSTRING){
        int i=itemIndex(g,bytes(L,idx));
        if(i>=0)return itemsDB[i].value;
    }else if(lua_type(L,idx)==LUA_TNUMBER){
        double value=lua_tonumber(L,idx);
        auto& t=typesDB[g];
        for(int i=t.first;i<t.first+t.count;i++)if(itemsDB[i].value==value)return itemsDB[i].value;
    }else if(auto e=enumHandle(L,idx);e && e->group==g && e->item>=0)return itemsDB[e->item].value;
    luaL_error(L,"invalid easing argument");
}
float easeIn(float x,int style){
    if(x<=0 || x>=1)return x;
    switch(style){
    case 0:return x;
    case 1:return float(1.-std::cos(double(x)*1.5707963267948966));
    case 2:{
        float k=1.70158f;
        return x*x*((k+1)*x-k);
    }
    case 3:return x*x;
    case 4:return x*x*x*x;
    case 5:return x*x*x*x*x;
    case 6:{
        double t=1.f-x,b=0;
        if(t<1/2.75)b=0;
        else if(t<2/2.75){t-=1.5/2.75;b=.75f;}
        else if(t<2.5f/2.75){t-=2.25/2.75;b=.9375f;}
        else {t-=2.625/2.75;b=.984375f;}
        return 1-(7.5625*t*t+b);
    }
    case 7:return std::exp2(10*(x-1))*std::cos(20.420352248333657f*(1-x));
    case 8:return std::exp2(10*(x-1));
    case 9:return 1-std::sqrt(1-x*x);
    case 10:return x*x*x;
    }
    return x;
}
void tween(lua_State* L){
    for(int i=4;i>=2;--i)if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
    float x=std::clamp(float(luaL_checknumber(L,2)),0.f,1.f);
    int style=easingArg(L,3,"EasingStyle"),dir=easingArg(L,4,"EasingDirection");
    if(style>10)engineError(L,"TweenService:GetValue does not support Enum.EasingStyle.Spring or Enum.EasingStyle.Bezier");
    float y=dir==0?easeIn(x,style):dir==1?1-easeIn(1-x,style):
        x<.5f?.5f*easeIn(2*x,style):1-.5f*easeIn(2*(1-x),style);
    lua_pushnumber(L,y);
}
}
namespace virtualInput {
bool handles(string_view key){
    for(auto name:{"GetMouseLocation","GetMouseDelta","GetMouseButtonsPressed","GetKeysPressed",
        "GetConnectedGamepads","GetFocusedTextBox","GetLastInputType","IsKeyDown","IsMouseButtonPressed",
        "GetGamepadConnected","GetNavigationGamepads","IsNavigationGamepad","SetNavigationGamepad",
        "GetGamepadState","GetSupportedGamepadKeyCodes","GamepadSupports","GetDeviceGravity",
        "GetDeviceRotation","GetDeviceAcceleration"})if(key==name)return true;
    return false;
}
void inputObject(lua_State* L,string_view kind,string_view key,string_view state,const string& cache){
    auto& s=session(L);
    auto found=s.inputObjects.find(cache);
    if(found!=s.inputObjects.end()){lua_getref(L,found->second);return;}
    makeObject(L,{},"input");
    auto o=object(L,-1);
    instance(L,o,"InputObject");
    auto put=[&](const char* name){property(L,o,name,-1);lua_pop(L,1);};
    pushDefaultEnum(L,"UserInputType",kind);put("UserInputType");
    pushDefaultEnum(L,"KeyCode",key);put("KeyCode");
    pushDefaultEnum(L,"UserInputState",state);put("UserInputState");
    for(auto name:{"Position","Delta"}){pushVec(L,asVec({}));put(name);}
    s.inputObjects.emplace(cache,lua_ref(L,-1));
}
int invoke(lua_State* L,int id,string_view k,const string& call){
    auto& s=session(L);
    bool array=false;
    if(k=="GetMouseLocation" || k=="GetMouseDelta"){
        auto in=camera::currentInput(s);
        float x=0,y=0;
        if(k=="GetMouseLocation"){x=in?float(in->x):-1;y=in?float(in->y):-1;}
        pushVec(L,Vec{2,{x,y,0}});
    }else if(k=="GetFocusedTextBox")lua_pushnil(L);
    else if(k=="GetLastInputType")pushDefaultEnum(L,"UserInputType",s.input.last);
    else if(k=="IsKeyDown" || k=="IsMouseButtonPressed"){
        luaL_checkany(L,2);
        bool keyboard=k=="IsKeyDown";
        auto key=itemsDB[descriptorEnum(L,2,keyboard?"KeyCode":"UserInputType","")].name;
        lua_pushboolean(L,(keyboard?s.input.keys:s.input.buttons).count(string(key))>0);
    }else if(k=="GetDeviceGravity" || k=="GetDeviceAcceleration" || k=="GetDeviceRotation"){
        bool rotation=k=="GetDeviceRotation";
        inputObject(L,rotation?"Gyro":"Accelerometer","None","Change",string(k));
        if(rotation){
            pushEngine(L,{},"");
            emit(L,"call",call);
            return 2;
        }
    }else if(k=="GetNavigationGamepads"){
        lua_newtable(L);
        int n=0;
        for(int i=0;i<8;i++)if(s.navigationPads&(1<<i)){
            pushDefaultEnum(L,"UserInputType","Gamepad"+std::to_string(i+1));
            lua_rawseti(L,-2,++n);
        }
        array=true;
    }else if(k=="GetKeysPressed" || k=="GetMouseButtonsPressed" || k=="GetConnectedGamepads"){
        lua_newtable(L);array=true;
        if(k!="GetConnectedGamepads"){
            int n=0;
            for(auto& entry:k=="GetKeysPressed"?s.input.keys:s.input.buttons){
                lua_getref(L,entry.second);
                lua_rawseti(L,-2,++n);
            }
        }
    }else{
        luaL_checkany(L,2);
        auto pad=itemsDB[descriptorEnum(L,2,"UserInputType","")].name;
        if(pad.size()!=8 || pad.substr(0,7)!="Gamepad" || pad.back()<'1' || pad.back()>'8')
            engineError(L,"Expected gamepad input type");
        int mask=1<<(pad.back()-'1');
        if(k=="SetNavigationGamepad"){
            luaL_checktype(L,3,LUA_TBOOLEAN);
            if(lua_toboolean(L,3))s.navigationPads|=mask;
            else s.navigationPads&=~mask;
            emit(L,"call",call);return 0;
        }
        if(k=="IsNavigationGamepad")lua_pushboolean(L,(s.navigationPads&mask)!=0);
        else if(k=="GetGamepadState"){
            lua_newtable(L);array=true;
            int n=0;
            for(auto key:{"ButtonStart","ButtonA","ButtonSelect","ButtonB","ButtonX","ButtonY","ButtonL1","ButtonR1",
                "ButtonL2","ButtonR2","ButtonL3","ButtonUp","ButtonR3","ButtonLeft","DPadUp","DPadDown","DPadLeft",
                "DPadRight","Thumbstick1","Thumbstick2","ButtonCenter","ButtonBack","ButtonDown","ButtonRight"}){
                inputObject(L,pad,key,"End",string(pad)+key);
                lua_rawseti(L,-2,++n);
            }
        }else if(k=="GetSupportedGamepadKeyCodes"){lua_newtable(L);array=true;}
        else {
            if(k=="GamepadSupports"){luaL_checkany(L,3);descriptorEnum(L,3,"KeyCode","");}
            lua_pushboolean(L,false);
        }
    }
    if(array)resultTable(L,id,call,"inputs");
    else {emit(L,"call",call,-1,scalarMeta(L));rememberResult(L,call,true);}
    return 1;
}
}
namespace damping {
struct Step {
    float time,maxSpeed,dt;
    // Critically damped spring with one speed cap on the displacement vector.
    void apply(V3& x,V3 goal,V3& velocity,int dims) const{
        if(dt<=0)return;
        if(time<=1e-5f){x=goal;velocity={};return;}
        float omega=2.f/time,u=omega*dt;
        float decay=1.f/(1.f+u*(1.f+u*(.48f+.235f*u)));
        float cap=std::abs(maxSpeed)*time;
        float change[3]{},sq=0;
        for(int i=0;i<dims;i++){
            change[i]=float(x[i])-float(goal[i]);
            sq+=change[i]*change[i];
        }
        if(dims==1)change[0]=std::clamp(change[0],-cap,cap);
        else if(sq>cap*cap){
            // Studio rounds the reciprocal length before applying the speed cap.
            float scale=(1.f/std::sqrt(sq))*cap;
            for(int i=0;i<dims;i++)change[i]*=scale;
        }
        float overshoot=0;
        for(int i=0;i<dims;i++){
            float start=float(x[i]),v=float(velocity[i]),end=float(goal[i]);
            float temp=(v+omega*change[i])*dt;
            velocity[i]=(v-omega*temp)*decay;
            float next=(start-change[i])+(change[i]+temp)*decay;
            overshoot+=(end-start)*(next-end);
            x[i]=next;
        }
        if(overshoot>0){x=goal;velocity={};}
    }
};
int call(lua_State* L,const string& code,Sources inputs){
    for(int i=5;i>=2;--i)if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
    Step step{float(luaL_checknumber(L,5)),float(luaL_optnumber(L,6,std::numeric_limits<float>::infinity())),
              float(luaL_optnumber(L,7,session(L).frameTime()))};
    auto& s=session(L);
    auto position=fresh(s,"smoothed"),speed=fresh(s,"velocity");
    auto publish=[&](){
        emit(L,"call","local "+position+", "+speed+" = "+code,-1,originMeta(inputs));
    };
    auto index=[&](const string& name){
        s.valueNames.push_back(name);
        int i=int(s.valueNames.size());
        s.valueOrigins[i]=s.events;
        return i;
    };
    if(lua_type(L,2)==LUA_TNUMBER){
        V3 x{float(lua_tonumber(L,2))},y{float(luaL_checknumber(L,3))},v{float(luaL_checknumber(L,4))};
        step.apply(x,y,v,1);
        publish();
        lua_pushnumber(L,x[0]);lua_pushnumber(L,v[0]);
    }else if(auto a=vec(L,2)){
        auto b=checked(L,3),c=checked(L,4);
        if(b.dims!=a->dims || c.dims!=a->dims)luaL_error(L,"expected matching vector dimensions");
        for(auto id:{a->nameIndex,b.nameIndex,c.nameIndex})s.collectValue(id,inputs);
        V3 x{},y{},v{};
        for(int i=0;i<a->dims;i++){x[i]=a->v[i];y[i]=b.v[i];v[i]=c.v[i];}
        step.apply(x,y,v,a->dims);
        for(int i=0;i<a->dims;i++){a->v[i]=float(x[i]);c.v[i]=float(v[i]);}
        publish();
        pushVec(L,*a,index(position));pushVec(L,c,index(speed));
    }else if(engine(L,2)){
        auto start=requireEngine(L,2,Frame),end=requireEngine(L,3,Frame),v=requireEngine(L,4,Frame);
        for(auto id:{start.name,end.name,v.name})s.collectValue(id,inputs);
        step.apply(start.p,end.p,v.p,3);
        auto r=product3(transposed(end.r),start.r);
        auto cosine=float((r[0][0]+r[1][1]+r[2][2]-1)*.5);
        auto axis=cosine<=-1?halfTurnAxis(r):normalized({r[1][2]-r[2][1],r[2][0]-r[0][2],r[0][1]-r[1][0]},axes[0]);
        V3 rotation=times3(axis,axisAngleFromCosine(cosine));
        V3 spin{v.r[0][0],v.r[1][0],v.r[2][0]};
        step.apply(rotation,{},spin,3);
        float angle=float(len3(rotation));
        start.r=angle>0?product3(end.r,axisFrame(rotation,angle)):end.r;
        for(int i=0;i<3;i++)v.r[i][0]=spin[i];
        publish();
        pushEngine(L,start,"");engine(L,-1)->name=index(position);
        pushEngine(L,v,"");engine(L,-1)->name=index(speed);
    }else engineError(L,"Unsupported type (%s) for argument #1 in TweenService.SmoothDamp. SmoothDamp supports number, Vector2, Vector3, and CFrame.",luaL_typename(L,2));
    return 2;
}
}
