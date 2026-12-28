// Immutable value types for trusted scripts. No host object access.
constexpr int VectorTag = 43;
struct Vec {
    int dims;
    float v[3];
    int nameIndex=0;
};

// The pinned VM copies TValue::extra on register moves, table storage
// and upvalue capture. Userdata does not use it for identity. Keep the
// source expression and signed zeros on that copy, not on the shared Vec.
Vec vectorCopy(const Session& s,const TValue* slot,const Vec& stored){
    Vec copy=stored;
    if(copy.dims==3){
        unsigned bits=unsigned(slot->extra[0]);
        unsigned origin=bits>>3;
        copy.nameIndex=origin<=s.valueNames.size()?int(origin):0;
        for(int i=0;i<3;++i)if(copy.v[i]==0)copy.v[i]=(bits&(1u<<i))?-0.f:0.f;
    }
    return copy;
}
std::optional<Vec> vec(lua_State* L, int index) {
    if(auto raw=lua_tovector(L,index))return Vec{3,{raw[0],raw[1],raw[2]}};
    auto p=static_cast<const Vec*>(lua_touserdatatagged(L,index,VectorTag));
    if(!p)return std::nullopt;
    return vectorCopy(session(L),luaA_toobject(L,index),*p);
}
Vec checked(lua_State* L, int index) {
    auto p = vec(L,index);
    if (!p) luaL_error(L,"expected a vector");
    return *p;
}
string numberText(double n) {
    if (!std::isfinite(n)) return std::isnan(n) ? "(0/0)" : n<0 ? "(-1/0)" : "(1/0)";
    char buf[48];
    return string(buf,std::to_chars(buf,buf+sizeof buf,n).ptr);
}
string vectorText(const Vec& x) {
    string result="Vector"+std::to_string(x.dims)+".new(";
    for (int i=0;i<x.dims;++i) result+=(i?", ":"")+numberText(x.v[i]);
    return result+")";
}
void pushVec(lua_State* L, Vec x, int nameIndex=0) {
    auto& s=session(L);
    luaL_checkstack(L,5,"vector result");
    // Userdata identity cannot represent a non-reflexive vector. Keep
    // NaN vectors in native storage so raw equality and table keys use
    // the VM's own rules. Do not attach an origin to a numeric payload.
    if(x.dims==3 && (std::isnan(x.v[0]) || std::isnan(x.v[1]) || std::isnan(x.v[2]))){
        lua_pushvector(L,x.v[0],x.v[1],x.v[2]);
        return;
    }
    const bool cache=x.dims==3 && s.vectorPool;
    if(cache){
        lua_getref(L,s.vectorPool);
        lua_pushvector(L,x.v[0],x.v[1],x.v[2]);
        lua_rawget(L,-2);
    }
    if(!cache || lua_isnil(L,-1)){
        if(cache)lua_pop(L,1);
        x.nameIndex=x.dims==3?0:nameIndex;
        *static_cast<Vec*>(lua_newuserdatatagged(L,sizeof(Vec),VectorTag))=x;
        luaL_getmetatable(L,"KarityVector");
        lua_setmetatable(L,-2);
        if(cache){
            lua_pushvector(L,x.v[0],x.v[1],x.v[2]);
            lua_pushvalue(L,-2);
            lua_rawset(L,-4);
        }
    }
    if(cache)lua_remove(L,-2);
    if(x.dims==3){
        unsigned bits=unsigned(nameIndex)<(1u<<28)?unsigned(nameIndex)<<3:0;
        for(int i=0;i<3;++i)if(x.v[i]==0 && std::signbit(x.v[i]))bits|=1u<<i;
        L->top[-1].extra[0]=int(bits);
    }
}
// Retain short expressions without sending an event on every vector math step.
// After the per-session budget, use the computed vector literal.
void pushDerived(lua_State* L,Vec result,string_view method,char op=0){
    auto& s=session(L);
    if(s.expressionBytes>=MiB || lua_gettop(L)>16){pushVec(L,result);return;}
    std::set<int> inputs;
    auto part=[&](int i){
        if(auto v=vec(L,i)){
            s.collectValue(v->nameIndex,inputs);
            return v->nameIndex?s.valueNames.at(v->nameIndex-1):vectorText(*v);
        }
        return numberText(lua_tonumber(L,i));
    };
    string text;
    if(op=='~')text="(-"+part(1)+")";
    else if(op=='f')text="("+part(1)+" // "+part(2)+")";
    else if(op)text="("+part(1)+" "+op+" "+part(2)+")";
    else if(method=="Unit")text=part(1)+".Unit";
    else {
        text=part(1)+":"+string(method)+"(";
        for(int i=2;i<=lua_gettop(L);i++)text+=(i==2?"":", ")+part(i);
        text+=")";
    }
    if(text.size()>192 || inputs.size()>8){pushVec(L,result);return;}
    s.expressionBytes+=text.size()+128+inputs.size()*48;
    s.valueNames.push_back(std::move(text));
    int id=int(s.valueNames.size());
    s.derivedInputs.emplace(id,std::move(inputs));
    pushVec(L,result,id);
}
int createVec(lua_State* L) {
    Vec x{int(lua_tointeger(L,lua_upvalueindex(1))),{}};
    for (int i=0;i<x.dims;++i) x.v[i]=float(lua_tonumber(L,i+1));
    auto& s=session(L);
    auto name=fresh(s,"vector");
    emit(L,"call","local "+name+" = "+vectorText(x));
    s.valueNames.push_back(name);
    s.valueOrigins[int(s.valueNames.size())]=s.events;
    pushVec(L,x,int(s.valueNames.size()));
    return 1;
}
float dot(const Vec& x, const Vec& y) {
    // Start with a product. Adding +0 first loses the sign when all
    // products are -0, unlike the native Luau dot expression.
    float xy=x.v[0]*y.v[0]+x.v[1]*y.v[1];
    return x.dims==3 ? xy+x.v[2]*y.v[2] : xy;
}
// Match the pinned Windows Luau CLI: float dot/cross, double sqrt and
// atan2. Select the overload explicitly for identical Linux behavior.
double angle3(lua_State* L,const float* a,const float* b,const float* normal,bool method=false){
    float cross[3];
    for(int i=0;i<3;++i){
        int j=(i+1)%3,k=(i+2)%3;
        cross[i]=a[j]*b[k]-a[k]*b[j];
    }
    auto inner=[](const float* u,const float* v){
        return u[0]*v[0]+u[1]*v[1]+u[2]*v[2];
    };
    const float squared=inner(cross,cross);
    const double cosine=inner(a,b);
    double angle=std::atan2(std::sqrt(double(squared)),cosine);
#ifdef LOGGER_ISOLATED
    // Stock 0.747 resolves sqrt(float) differently with the Linux toolchain.
    // Compare only finite results, without re-running any guest expression.
    auto& s=session(L);
    if(!method && s.effectsOnly && (!s.compact || s.floatAngle)){
        double other=std::atan2(double(std::sqrt(squared)),cosine);
        if(std::isfinite(angle) && std::isfinite(other) && angle!=other)++s.angleDifferences;
        if(s.floatAngle)angle=other;
    }
#else
    (void)L;
#endif
    // Vector3:Angle rounds the magnitude before atan2. vector.angle
    // uses the double square root in the Windows Luau library.
    if(method)angle=std::atan2(double(std::sqrt(squared)),cosine);
    return normal && inner(cross,normal)<0 ? -angle : angle;
}
int libraryAngle(lua_State* L){
    auto a=luaL_checkvector(L,1);
    auto b=luaL_checkvector(L,2);
    auto axis=luaL_optvector(L,3,nullptr);
    lua_pushnumber(L,angle3(L,a,b,axis));
    return 1;
}
int invokeVector(lua_State* L,string_view name);
int extractedVector(lua_State* L){
    if(!lua_gettop(L) || checked(L,1).dims!=lua_tointeger(L,lua_upvalueindex(2)))luaL_error(L,"invalid vector receiver");
    return invokeVector(L,bytes(L,lua_upvalueindex(1)));
}
string_view vectorMember(string_view name,int dims){
    if(name=="x")return "X";
    if(name=="y")return "Y";
    if(name=="z" && dims==3)return "Z";
    if(name=="magnitude")return "Magnitude";
    if(name=="unit")return "Unit";
    if(name=="lerp")return "Lerp";
    if(name=="isClose" && dims==3)return "FuzzyEq";
    return name;
}
int vectorIndex(lua_State* L) {
    auto x=checked(L,1);
    if (lua_type(L,2)!=LUA_TSTRING) luaL_error(L,"expected field name");
    auto name=vectorMember(bytes(L,2),x.dims);
    if (name.size()==1 && name[0]>='X' && name[0]<'X'+x.dims) {
        lua_pushnumber(L,x.v[name[0]-'X']);
        auto& s=session(L);
        if(x.nameIndex && s.readDest>=0 && !s.readCall &&
           s.recent.thread==reinterpret_cast<uintptr_t>(L->userdata)){
            std::set<int> inputs;
            s.collectValue(x.nameIndex,inputs);
            auto& expr=s.valueNames.at(x.nameIndex-1);
            if(!inputs.empty() && inputs.size()<=8 && expr.size()<=220){
                s.addSource({s.readDest,std::move(inputs),expr+"."+string(name)});
                s.readDest=-1;
            }
        }
    } else if (name=="Magnitude") {
        lua_pushnumber(L,std::sqrt(dot(x,x)));
        observeVectorRead(L,name);
    }
    else if (name=="Unit") {
        float len=std::sqrt(dot(x,x));
        float inv=1.0f/len;
        for(int i=0;i<x.dims;++i)x.v[i]*=inv;
        pushDerived(L,x,name);
        observeVectorRead(L,name);
    } else if(name=="Abs" || name=="Ceil" || name=="Floor" || name=="Sign" || name=="Min" || name=="Max" ||
              name=="Dot" || name=="FuzzyEq" || name=="Angle" || name=="Lerp" || name=="Cross"){
        return valueMethod(L,x.dims==3?"Vector3.zero":"Vector2.zero",name,extractedVector,x.dims);
    } else luaL_error(L,"unsupported Vector%d field",x.dims);
    return 1;
}
int vectorMethod(lua_State* L) {
    auto atom=lua_namecallatom(L,nullptr);
    return invokeVector(L,atom ? atom : "");
}
float fuzzyTolerance(lua_State* L,bool nativeVector){
    if(lua_gettop(L)<3)return 1e-5f;
    if(!nativeVector && lua_type(L,3)!=LUA_TNUMBER)luaL_error(L,"expected numeric epsilon");
    float eps=std::abs(float(lua_tonumber(L,3)));
    if(!nativeVector && eps>0.1f)luaL_error(L,"epsilon out of range");
    return eps;
}
bool fuzzyComponent(float first,float second,float epsilon){
    // Studio scales the tolerance with the receiver, not the larger operand.
    return std::abs(first-second)<=epsilon*(1.f+std::abs(first));
}
int invokeVector(lua_State* L,string_view name){
    auto x=checked(L,1);
    name=vectorMember(name,x.dims);
    if(name=="Abs" || name=="Ceil" || name=="Floor" || name=="Sign"){
        for(int i=0;i<x.dims;i++){
            float v=x.v[i];
            x.v[i]=name=="Abs"?std::abs(v):name=="Ceil"?std::ceil(v):
                   name=="Floor"?std::floor(v):float((v>0)-(v<0));
        }
        pushDerived(L,x,name);
        return 1;
    }
    if(name=="Min" || name=="Max"){
        for(int k=2;k<=lua_gettop(L);k++){
            auto y=checked(L,k);
            if(x.dims!=y.dims) luaL_error(L,"vector dimensions differ");
            // The later operand wins ties (including signed zero) and unordered comparisons.
            for(int i=0;i<x.dims;i++)
                x.v[i]=name=="Min"?std::min(y.v[i],x.v[i]):std::max(y.v[i],x.v[i]);
        }
        pushDerived(L,x,name);
        return 1;
    }
    auto y=checked(L,2);
    if (x.dims!=y.dims) luaL_error(L,"vector dimensions differ");
    if (name=="Dot") lua_pushnumber(L,dot(x,y));
    else if(name=="FuzzyEq"){
        float eps=fuzzyTolerance(L,x.dims==3);
        bool equal=true;
        for(int i=0;i<x.dims;i++){
            float a=x.v[i],b=y.v[i];
            equal=equal && (a==b || (std::isfinite(a) && std::isfinite(b) && fuzzyComponent(a,b,eps)));
        }
        lua_pushboolean(L,equal);
    }else if(name=="Angle"){
        // Studio rounds to float first, then limits the result to the double-precision endpoints.
        constexpr double pi=3.14159265358979323846;
        bool hasOption=lua_gettop(L)>=3;
        float angle;
        if(x.dims==3){
            Vec axis{};
            if(hasOption){
                axis=checked(L,3);
                if(axis.dims!=3)luaL_error(L,"expected Vector3 axis");
            }
            angle=float(angle3(L,x.v,y.v,hasOption?axis.v:nullptr,true));
        }else{
            if(hasOption && lua_type(L,3)!=LUA_TBOOLEAN)luaL_error(L,"expected boolean signed angle flag");
            float cross=x.v[0]*y.v[1]-x.v[1]*y.v[0];
            angle=float(std::atan2(double(cross),double(dot(x,y))));
            if(!lua_toboolean(L,3))angle=std::abs(angle);
        }
        lua_pushnumber(L,std::clamp(double(angle),-pi,pi));
    }
    else if (name=="Lerp") {
        float t=float(luaL_checknumber(L,3));
        for (int i=0;i<x.dims;++i)
            x.v[i]=x.v[i]+(y.v[i]-x.v[i])*t;
        pushDerived(L,x,name);
    } else if (name=="Cross") {
        float z=x.v[0]*y.v[1]-x.v[1]*y.v[0];
        if (x.dims==2) lua_pushnumber(L,z);
        else pushDerived(L,{3,{x.v[1]*y.v[2]-x.v[2]*y.v[1],x.v[2]*y.v[0]-x.v[0]*y.v[2],z}},name);
    } else luaL_error(L,"unsupported vector operation");
    observeCalculation(L,name);
    return 1;
}
template<char op> int vectorOp(lua_State* L) {
    auto a=vec(L,1), b=vec(L,2);
    if (!a && !b) luaL_error(L,"expected vector operand");
    Vec result=a?*a:*b;
    if (op=='~') {
        for(int i=0;i<result.dims;++i) result.v[i]=-result.v[i];
        pushDerived(L,result,"",op);
        return 1;
    }
    if (op=='=') {
        bool same=a && b && a->dims==b->dims;
        for(int i=0;same && i<result.dims;++i) same=a->v[i]==b->v[i];
        lua_pushboolean(L,same);
        return 1;
    }
    if ((a && b && a->dims!=b->dims) || ((!a || !b) && (op=='+' || op=='-')))
        luaL_error(L,"incompatible vector operands");
    for (int i=0;i<result.dims;++i) {
        float x=a?a->v[i]:float(luaL_checknumber(L,1));
        float y=b?b->v[i]:float(luaL_checknumber(L,2));
        if(result.dims==2 && (op=='/' || op=='f')){
            // Vector2 scalar divisors use a float reciprocal. Floor the rounded quotient.
            float quotient=b?x/y:x*(1.f/y);
            result.v[i]=op=='f'?std::floor(quotient):quotient;
        }else result.v[i]=op=='+'?x+y:op=='-'?x-y:op=='*'?x*y:op=='f'?float(luai_numidiv(x,y)):x/y;
    }
    pushDerived(L,result,"",op);
    return 1;
}
int vectorString(lua_State* L) {
    auto x=checked(L,1);
    string out;
    // Match luaL_tolstring's vector path. Source literals use numberText
    // separately so e.g. positive infinity stays a valid expression.
    char buffer[LUAI_MAXNUM2STR];
    for(int i=0;i<x.dims;++i){
        if(i)out+=", ";
        if(x.dims==2 && std::isnan(x.v[i])){out+="NAN";continue;}
        if(x.dims==2 && std::isinf(x.v[i])){out+=x.v[i]<0?"-INF":"INF";continue;}
        auto end=luai_num2str(buffer,x.v[i]);
        out.append(buffer,end);
    }
    lua_pushlstring(L,out.data(),out.size());
    observeVectorRead(L,"tostring");
    return 1;
}
// Keep integer vectors distinct from the native floating-point vector library.
constexpr int ShortVectorTag=50;
struct ShortVector {
    int dims;
    int v[3]{};
    int nameIndex=0;
    const char* type()const{return dims==2?"Vector2int16":"Vector3int16";}
    string components()const{
        string text=std::to_string(v[0])+", "+std::to_string(v[1]);
        if(dims==3)text+=", "+std::to_string(v[2]);
        return text;
    }
    string literal()const{return string(type())+".new("+components()+")";}
};
const ShortVector* shortVector(lua_State* L,int i){
    return static_cast<const ShortVector*>(lua_touserdatatagged(L,i,ShortVectorTag));
}
int shortComponent(double n){
    // Invalid signed 32-bit conversions have zero low bits. Reduce the
    // remaining results explicitly to avoid an out-of-range signed cast.
    n=std::trunc(n);
    if(!(n>=INT32_MIN && n<=INT32_MAX))return 0;
    int low=int(uint32_t(int32_t(n)) & 0xffffu);
    return low>=32768?low-65536:low;
}
int pushShortVector(lua_State* L,const ShortVector& x){
    *static_cast<ShortVector*>(lua_newuserdatatagged(L,sizeof(x),ShortVectorTag))=x;
    luaL_getmetatable(L,"KarityShortVector");
    lua_setmetatable(L,-2);
    return 1;
}
int createShortVector(lua_State* L){
    ShortVector x{int(lua_tointeger(L,lua_upvalueindex(1)))};
    for(int i=0;i<x.dims;++i)x.v[i]=shortComponent(lua_tonumber(L,i+1));
    auto& s=session(L);
    auto name=fresh(s,"vector");
    emit(L,"call","local "+name+" = "+x.literal());
    s.valueNames.push_back(name);
    x.nameIndex=int(s.valueNames.size());
    s.valueOrigins[x.nameIndex]=s.events;
    return pushShortVector(L,x);
}
int shortVectorIndex(lua_State* L){
    auto x=shortVector(L,1);
    if(!x || lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected integer vector field");
    auto name=vectorMember(bytes(L,2),x->dims);
    if(name.size()!=1 || name[0]<'X' || name[0]>='X'+x->dims)
        luaL_error(L,"unsupported integer vector field");
    lua_pushinteger(L,x->v[name[0]-'X']);
    observeVectorRead(L,name);
    return 1;
}
int shortVectorString(lua_State* L){
    auto x=shortVector(L,1);
    if(!x)luaL_error(L,"expected integer vector");
    lua_pushstring(L,x->components().c_str());
    observeVectorRead(L,"tostring");
    return 1;
}
template<char op> int shortVectorOp(lua_State* L){
    auto a=shortVector(L,1),b=shortVector(L,2);
    bool pair=a && b && a->dims==b->dims;
    if(op=='='){
        lua_pushboolean(L,pair && std::equal(a->v,a->v+a->dims,b->v));
        return 1;
    }
    if((!a && !b) || ((op=='+' || op=='-') && !pair))
        luaL_error(L,"incompatible integer vector operands");
    ShortVector result{a?a->dims:b->dims};
    double scalar=0;
    if(!pair && op!='~'){
        scalar=lua_tonumber(L,a?2:1);
        if(op=='*'){
            // Both scalar products start at float precision. Vector3int16
            // additionally converts the multiplier before the product.
            scalar=float(scalar);
            if(result.dims==3)scalar=shortComponent(scalar);
        }
    }
    for(int i=0;i<result.dims;++i){
        double x=a?a->v[i]:scalar;
        double y=(pair || !a)?b->v[i]:scalar;
        // Compute in a wider type before wrapping, including -32768 / -1.
        if(op=='/' && y==0 && result.dims==2)luaL_error(L,"division by zero");
        double value=op=='~'?-x:op=='+'?x+y:op=='-'?x-y:op=='*'?x*y:y==0?0:x/y;
        if(op=='*' && !pair && result.dims==2)value=float(value);
        result.v[i]=shortComponent(value);
    }
    auto& s=session(L);
    // Keep computed literals for unsupported scalar coercions. Never call
    // a user conversion while naming an arithmetic expression.
    if(s.expressionBytes<MiB && (pair || op=='~' || lua_type(L,a?2:1)==LUA_TNUMBER)){
        std::set<int> inputs;
        auto part=[&](const ShortVector* v,int i){
            if(!v)return numberText(lua_tonumber(L,i));
            s.collectValue(v->nameIndex,inputs);
            return v->nameIndex?s.valueNames.at(v->nameIndex-1):v->literal();
        };
        auto left=part(a,1);
        string text=op=='~'?"(-"+left+")":"("+left+" "+op+" "+part(b,2)+")";
        if(text.size()<=192 && inputs.size()<=8){
            s.expressionBytes+=text.size()+128+inputs.size()*48;
            s.valueNames.push_back(std::move(text));
            result.nameIndex=int(s.valueNames.size());
            s.derivedInputs.emplace(result.nameIndex,std::move(inputs));
        }
    }
    return pushShortVector(L,result);
}
void prepareShortVectors(lua_State* L){
    luaL_newmetatable(L,"KarityShortVector");
    for(auto [key,fn]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",shortVectorIndex},{"__tostring",shortVectorString},
        {"__add",shortVectorOp<'+'>},{"__sub",shortVectorOp<'-'>},{"__mul",shortVectorOp<'*'>},
        {"__div",shortVectorOp<'/'>},{"__unm",shortVectorOp<'~'>},{"__eq",shortVectorOp<'='>}}){
        bindValueSlot(L,key,fn);
    }
    lua_pushliteral(L,"The metatable is locked");
    lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);
    lua_pop(L,1);
    for(int d:{2,3}){
        lua_newtable(L);
        lua_pushinteger(L,d);
        lua_pushcclosure(L,createShortVector,"new",1);
        lua_setfield(L,-2,"new");
        lua_setreadonly(L,-1,true);
        lua_setglobal(L,d==2?"Vector2int16":"Vector3int16");
    }
}
enum class GeometryKind { Faces, Axes, Region };
struct GeometryValue {
    GeometryKind kind;
    int mask=0,name=0;
    ShortVector bounds[2]{{3},{3}};
    const char* type()const{
        return kind==GeometryKind::Faces?"Faces":kind==GeometryKind::Axes?"Axes":"Region3int16";
    }
};
const GeometryValue* geometryValue(lua_State* L,int i){
    return static_cast<const GeometryValue*>(lua_touserdatatagged(L,i,52));
}
int basicType(lua_State* L){
    luaL_checkany(L,1);
    auto v=static_cast<const Vec*>(lua_touserdatatagged(L,1,VectorTag));
    lua_pushstring(L,lua_typename(L,v && v->dims==3 ? LUA_TVECTOR : lua_type(L,1)));
    return 1;
}
int typeOf(lua_State* L) {
    luaL_checkany(L,1);
    if(auto q=sequenceValue(L,1))lua_pushstring(L,q->type());
    else if(auto g=geometryValue(L,1))lua_pushstring(L,g->type());
    else if(catalogParams(L,1))lua_pushliteral(L,"CatalogSearchParams");
    else if(waypoint(L,1))lua_pushliteral(L,"PathWaypoint");
    else if(webParams(L,1))lua_pushliteral(L,"WebViewParams");
    else if(userData(L,1))lua_pushliteral(L,"User");
    else if(adReward(L,1))lua_pushliteral(L,"AdReward");
    else if(contentValue(L,1))lua_pushliteral(L,"Content");
    else if(rayResult(L,1))lua_pushliteral(L,"RaycastResult");
    else if(auto settings=queryValue(L,1))lua_pushstring(L,settings->type());
    else if(capabilityValue(L,1))lua_pushliteral(L,"SecurityCapabilities");
    else if(sharedValue(L,1))lua_pushliteral(L,"SharedTable");
    else if(dockInfo(L,1))lua_pushliteral(L,"DockWidgetPluginGuiInfo");
    else if(auto d=descriptor(L,1))lua_pushstring(L,d->tween?"TweenInfo":"Font");
    else if(curveKey(L,1))lua_pushstring(L,"FloatCurveKey");
    else if(auto key=variantCurveKey(L,1))lua_pushstring(L,key->type());
    else if(auto obj=object(L,1);obj && session(L).randoms.count(obj->id))lua_pushstring(L,"Random");
    else if(auto e=enumTypeName(L,1)) lua_pushstring(L,e);
    else if(auto t=engineType(L,1)) lua_pushstring(L,t);
    else if(auto name=uiType(L,1)) lua_pushstring(L,name);
    else if(auto x=shortVector(L,1))lua_pushstring(L,x->type());
    else if(auto v=vec(L,1)) lua_pushstring(L,v->dims==2?"Vector2":"Vector3");
    else if (auto obj=object(L,1); obj && session(L).connections.count(obj->id)) lua_pushstring(L,"RBXScriptConnection");
    else if (auto obj=object(L,1); obj && session(L).signals.count(obj->id)) lua_pushstring(L,"RBXScriptSignal");
    else if (auto obj=object(L,1); obj && (session(L).meshes.count(obj->id) || session(L).images.count(obj->id))) lua_pushstring(L,"Object");
    else if (auto obj=object(L,1); obj && session(L).classes.count(obj->id) && (testObject(session(L).classes.at(obj->id)) || session(L).classes.at(obj->id)=="VirtualInput" || session(L).classes.at(obj->id)=="Logger")) lua_pushstring(L,"Object");
    else if (auto obj=object(L,1); obj && session(L).classes.count(obj->id)) lua_pushstring(L,"Instance");
    else {
        lua_pushvalue(L,lua_upvalueindex(1));
        lua_pushvalue(L,1);
        lua_call(L,1,1);
    }
    return 1;
}
template<bool axis> int vectorFromEnum(lua_State* L);
// Use the pinned Luau vector library for its math and argument validation.
// Keep modeled Vector3 values at the boundary so derived expressions retain
// their origins in property writes and calls. Vector2 is never promoted.
int vectorLibraryCall(lua_State* L){
    const int n=lua_gettop(L);
    luaL_checkstack(L,n+4,"vector arguments");
    lua_pushvalue(L,lua_upvalueindex(1));
    for(int i=1;i<=n;++i){
        if(auto v=vec(L,i);v && v->dims==3)lua_pushvector(L,v->v[0],v->v[1],v->v[2]);
        else lua_pushvalue(L,i);
    }
    lua_call(L,n,1);
    auto result=lua_tovector(L,-1);
    if(!result){
        if(lua_type(L,-1)==LUA_TNUMBER)observeCalculation(L,bytes(L,lua_upvalueindex(2)),1,true);
        return 1;
    }
    Vec v{3,{result[0],result[1],result[2]}};
    lua_pop(L,1);
    auto& s=session(L);
    if(s.expressionBytes>=MiB || n>16){pushVec(L,v);return 1;}
    std::set<int> inputs;
    string text="vector."+string(lua_tostring(L,lua_upvalueindex(2)))+"(";
    for(int i=1;i<=n;++i){
        if(i!=1)text+=", ";
        if(auto arg=vec(L,i)){
            s.collectValue(arg->nameIndex,inputs);
            text+=arg->nameIndex?s.valueNames.at(arg->nameIndex-1):vectorText(*arg);
        }else if(lua_type(L,i)==LUA_TNUMBER)text+=numberText(lua_tonumber(L,i));
        else {pushVec(L,v);return 1;}
    }
    text+=")";
    if(text.size()>192 || inputs.size()>8){pushVec(L,v);return 1;}
    s.expressionBytes+=text.size()+128+inputs.size()*48;
    s.valueNames.push_back(std::move(text));
    int id=int(s.valueNames.size());
    s.derivedInputs.emplace(id,std::move(inputs));
    pushVec(L,v,id);
    return 1;
}
// The VM marshals the bytes and checks bounds. Only Vector3 crosses
// the native vector boundary, even for the two-component buffer format.
template<bool write, int components> int bufferVectorCall(lua_State* L){
    if constexpr(write){
        if(lua_gettop(L)>=3){
            if(auto v=vec(L,3);v && v->dims==2){
                luaL_argerror(L,3,"vector expected, got Vector2");
            }else if(v && v->dims==3){
                lua_pushvector(L,v->v[0],v->v[1],v->v[2]);
                lua_replace(L,3);
            }
        }
    }
    auto fn=lua_tocfunction(L,lua_upvalueindex(1));
    int results=fn(L);
    if constexpr(!write){
        auto raw=lua_tovector(L,-1);
        Vec value{3,{raw[0],raw[1],raw[2]}};
        lua_pop(L,1);
        pushVec(L,value);
    }
    return results;
}
void prepareBufferVectors(lua_State* L){
    lua_getglobal(L,"buffer");
    auto bind=[&](const char* name,lua_CFunction wrapper){
        lua_getfield(L,-1,name);
        if(!lua_iscfunction(L,-1))luaL_error(L,"missing native buffer vector function");
        lua_pushcclosure(L,wrapper,name,1);
        lua_setfield(L,-2,name);
    };
    bind("readvectorf32x2",bufferVectorCall<false,2>);
    bind("readvectorf32x3",bufferVectorCall<false,3>);
    bind("writevectorf32x2",bufferVectorCall<true,2>);
    bind("writevectorf32x3",bufferVectorCall<true,3>);
    lua_pop(L,1);
}
void prepareVectorLibrary(lua_State* L){
    lua_getglobal(L,"vector");
    if(!lua_istable(L,-1)){lua_pop(L,1);return;}
    lua_newtable(L);
    for(auto name:{"create","magnitude","normalize","cross","dot","angle","floor","ceil",
                   "abs","sign","clamp","max","min","lerp"}){
        lua_getfield(L,-2,name);
        if(!lua_isfunction(L,-1)){lua_pop(L,1);continue;}
        if(string_view(name)=="angle"){
            lua_pop(L,1);
            lua_pushcfunction(L,libraryAngle,"angle");
        }
        lua_pushstring(L,name);
        lua_pushcclosure(L,vectorLibraryCall,name,2);
        lua_setfield(L,-2,name);
    }
    lua_getglobal(L,"Vector3");
    for(auto key:{"zero","one"}){
        lua_getfield(L,-1,key);
        lua_setfield(L,-3,key);
    }
    lua_pop(L,1);
    lua_setreadonly(L,-1,true);
    lua_setglobal(L,"vector");
    lua_pop(L,1);
}
void prepareVectors(lua_State* L) {
    prepareShortVectors(L);
    // Weak values let unreachable vectors go. Luau's s mode shrinks
    // sparse weak tables. The pool never crosses session boundaries.
    lua_newtable(L);
    lua_newtable(L);
    lua_pushliteral(L,"vs");
    lua_setfield(L,-2,"__mode");
    lua_setmetatable(L,-2);
    session(L).vectorPoolIdentity=lua_topointer(L,-1);
    session(L).vectorPool=lua_ref(L,-1);
    lua_pop(L,1);
    luaL_newmetatable(L,"KarityVector");
    for(auto [key,fn]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",vectorIndex},{"__namecall",vectorMethod},{"__tostring",vectorString},
        {"__add",vectorOp<'+' >},{"__sub",vectorOp<'-'>},{"__mul",vectorOp<'*'>},
        {"__idiv",vectorOp<'f'>},{"__div",vectorOp<'/'>},{"__unm",vectorOp<'~'>},{"__eq",vectorOp<'='>}}) {
        bindValueSlot(L,key,fn);
    }
    lua_pushliteral(L,"The metatable is locked");
    lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);
    // Native vectors share method lookup and formatting with traced values.
    lua_pushvector(L,0,0,0);
    lua_pushvalue(L,-2);
    lua_setmetatable(L,-2);
    lua_pop(L,2);
    for(int d:{2,3}) {
        lua_newtable(L);
        lua_pushinteger(L,d);
        lua_pushcclosure(L,createVec,"new",1);
        lua_setfield(L,-2,"new");
        for(auto key:{"min","max"}){
            lua_pushstring(L,key[1]=='i'?"Min":"Max");
            lua_pushinteger(L,d);
            lua_pushcclosure(L,extractedVector,key,2);
            lua_setfield(L,-2,key);
        }
        if(d==3){
            for(auto key:{"FromAxis","fromAxis","FromNormalId","fromNormalId"}){
                lua_pushcfunction(L,(key[4]=='A'?vectorFromEnum<true>:vectorFromEnum<false>),key);
                lua_setfield(L,-2,key);
            }
        }
        auto constant=[&](Vec v,const char* key){
            auto& names=session(L).valueNames;
            names.push_back("Vector"+std::to_string(d)+"."+key);
            pushVec(L,v,int(names.size()));
        };
        constant({d,{0,0,0}},"zero");
        lua_setfield(L,-2,"zero");
        constant({d,{1,1,1}},"one");
        lua_setfield(L,-2,"one");
        for(int i=0;i<d;i++){
            Vec axis{d,{}};
            axis.v[i]=1;
            constant(axis,i==0?"xAxis":i==1?"yAxis":"zAxis");
            lua_setfield(L,-2,i==0?"xAxis":i==1?"yAxis":"zAxis");
        }
        lua_setreadonly(L,-1,true);
        lua_setglobal(L,d==2?"Vector2":"Vector3");
    }
    prepareVectorLibrary(L);
    lua_pushcfunction(L,basicType,"type");
    lua_setglobal(L,"type");
    lua_getglobal(L,"typeof");
    lua_pushcclosure(L,typeOf,"typeof",1);
    lua_setglobal(L,"typeof");
}
