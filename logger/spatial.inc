// Local value math. Columns of a rotation basis are right, up and back.
using V3=std::array<double,3>;
using Basis=std::array<V3,3>;
constexpr Basis axes={{{1,0,0},{0,1,0},{0,0,1}}};
V3 plus3(V3 a,V3 b){for(int i=0;i<3;i++) a[i]+=b[i];return a;}
V3 times3(V3 a,double t){for(double& v:a)v*=t;return a;}
V3 sub3(V3 a,V3 b){return plus3(a,times3(b,-1));}
double inner3(V3 a,V3 b){return a[0]*b[0]+a[1]*b[1]+a[2]*b[2];}
V3 cross3(V3 a,V3 b){return {a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]};}
double len3(V3 a){return std::sqrt(inner3(a,a));}
V3 normalized(V3 a,V3 fallback={}){double n=len3(a);return n>1e-14?times3(a,1/n):fallback;}
V3 rotate3(const Basis& r,V3 a){
    return plus3(plus3(times3(r[0],a[0]),times3(r[1],a[1])),times3(r[2],a[2]));
}
Basis transposed(Basis r){
    for(int i=0;i<3;i++) for(int j=0;j<i;j++) std::swap(r[i][j],r[j][i]);
    return r;
}
Basis product3(Basis a,Basis b){for(auto& v:b)v=rotate3(a,v);return b;}
Basis quaternionMatrix(float x,float y,float z,float w){
    return {{{1-2*(y*y+z*z),2*(x*y+w*z),2*(x*z-w*y)},
             {2*(x*y-w*z),1-2*(x*x+z*z),2*(y*z+w*x)},
             {2*(x*z+w*y),2*(y*z-w*x),1-2*(x*x+y*y)}}};
}
Basis normalizedQuaternionMatrix(float x,float y,float z,float w){
    // A zero quaternion gives NaN components. Preserve the float
    // pairwise sum and scale instead of taking a detour through angles.
    float inv=1.f/std::sqrt((x*x+y*y)+(z*z+w*w));
    return quaternionMatrix(x*inv,y*inv,z*inv,w*inv);
}
// The public axes are Vector3 columns. Round at the same boundaries
// whether the caller composes three frames or requests one Euler frame.
Basis storedBasis(Basis r){
    for(auto& axis:r)for(auto& value:axis)value=float(value);
    return r;
}
// Engine angle parameters are floats. Rounding only the output matrix
// loses even the sign of sin(pi) and cos(pi/2).
V3 frameRotate(const Basis& r,const V3& v);
float turnTrig(float angle,bool cosine){
#ifdef _WIN32
    return cosine?std::cos(angle):std::sin(angle);
#else
    // Reduce to [-pi/4,pi/4] before evaluating the two Taylor series.
    // Split pi/2 preserves small residuals near quarter turns. Use libm
    // beyond the tested interval instead of losing bits in reduction.
    if(!std::isfinite(angle)||std::abs(angle)>8192)
     return float(cosine?std::cos(double(angle)):std::sin(double(angle)));
    double k=std::round(double(angle)*0.63661977236758134);
    double x=(double(angle)-k*1.57079632673412561417)-k*6.07710050650619224932e-11;
    int quadrant=int(k)+int(cosine);
    double z=x*x;
    double value=(quadrant&1)?
      1+z*(-.5+z*(1./24+z*(-1./720+z*(1./40320-z/3628800)))):
      x+x*z*(-1./6+z*(1./120+z*(-1./5040+z/362880)));
    return float((quadrant&2)?-value:value);
#endif
}
Basis eulerBasis(V3 radians,string_view order){
    // Multiply the three axis rotations without summing structural zeros.
    // In particular, the sign of a zero sine affects subsequent atan2.
    int i=order[0]-'X',j=order[1]-'X',k=order[2]-'X';
    float d=(i+1)%3==j?1.f:-1.f;
    auto sine=[&](int n){return d*turnTrig(float(radians[n]),false);};
    auto cosine=[&](int n){return turnTrig(float(radians[n]),true);};
    float si=sine(i),sj=sine(j),sk=sine(k);
    float ci=cosine(i),cj=cosine(j),ck=cosine(k);
    Basis result{};
    result[i][i]=cj*ck;
    result[j][i]=-cj*sk;
    result[k][i]=sj;
    result[i][j]=si*sj*ck+ci*sk;
    result[j][j]=ci*ck-si*sj*sk;
    result[k][j]=-si*cj;
    result[i][k]=si*sk-ci*sj*ck;
    result[j][k]=ci*sj*sk+si*ck;
    result[k][k]=ci*cj;
    return result;
}
// Engine axis construction uses single precision, including normalization.
Basis axisFrame(V3 axis,float angle){
    Vec unit{3,{float(axis[0]),float(axis[1]),float(axis[2])}};
    float length=std::sqrt(dot(unit,unit));
    // A zero axis produces non-finite components, even for a zero angle.
    for(auto& v:unit.v)v*=1.f/length;
    auto v=unit.v;
    float c=turnTrig(angle,true),s=turnTrig(angle,false);
    Basis r{};
    for(int i=0;i<3;i++)for(int j=0;j<3;j++){
        float term=v[i]*v[j]*(1.f-c);
        r[j][i]=i==j?term+c:term+(j==(i+1)%3?-s:s)*v[3-i-j];
    }
    return r;
}
V3 frameUnit(V3 v,V3 fallback=V3{}){
    float x=v[0],y=v[1],z=v[2];
    float length=std::sqrt(x*x+y*y+z*z);
    if(!(length>0) || !std::isfinite(length))return normalized(v,fallback);
    float inv=1.f/length;
    return V3{x*inv,y*inv,z*inv};
}
V3 frameCross(V3 a,V3 b){
    V3 r{};
    for(int i=0;i<3;i++){
        int j=(i+1)%3,k=(i+2)%3;
        r[i]=float(a[j]*b[k])-float(a[k]*b[j]);
    }
    return r;
}
Basis facing(V3 direction,V3 up,bool legacy=false){
    if(direction==V3{}){
        double n=std::numeric_limits<float>::quiet_NaN();
        return {V3{-n,-n,-n},V3{legacy?n:-n,legacy?n:-n,legacy?n:-n},V3{n,n,n}};
    }
    V3 z=frameUnit(times3(direction,-1),axes[2]);
    V3 x;
    if(legacy){
        // The two-argument constructor projects a reference axis onto
        // the view plane. Near vertical it switches axes before projection.
        int axis=std::abs(z[1])>.99f?0:1;
        V3 projected{};
        for(int i=0;i<3;i++)projected[i]=float(axes[axis][i])-float(z[i]*z[axis]);
        x=times3(frameUnit(frameCross(z,frameUnit(projected))),-1);
    }else if(up==V3{}){
        double n=std::numeric_limits<float>::quiet_NaN();
        x={n,n,n};
    }else{
        auto side=frameCross(frameUnit(up),z);
        constexpr float threshold=5e-7f;
        if(len3(side)<threshold)side=frameCross(axes[0],z);
        if(len3(side)<threshold)side=frameCross(axes[1],z);
        x=frameUnit(side);
    }
    V3 y=frameCross(z,x);
    return {x,y,z};
}
V3 halfTurnAxis(const Basis& r){
    int major=0;
    for(int i=1;i<3;++i)if(r[i][i]>r[major][major])major=i;
    int j=(major+1)%3,k=(major+2)%3;
    float root=std::sqrt(1.f+float(r[major][major])-float(r[j][j])-float(r[k][k]));
    V3 axis{};
    axis[major]=root*.5f;
    for(int i:{j,k})axis[i]=float(r[std::max(i,major)][std::min(i,major)])*(1.f/root);
    return axis;
}
// Use the trace or the largest diagonal to keep the conversion stable near pi.
using FrameQuat=std::array<float,4>;
FrameQuat frameQuat(const Basis& r){
    float trace=float(r[0][0])+float(r[1][1])+float(r[2][2]);
    FrameQuat q{};
    if(trace>0){
        float root=std::sqrt(1+trace);
        q[3]=root*.5f;
        for(int i=0;i<3;i++){
            int j=(i+1)%3,k=(i+2)%3;
            q[i]=(float(r[j][k])-float(r[k][j]))*(.5f/root);
        }
    }else{
        int i=0;
        for(int n=1;n<3;n++)if(r[n][n]>r[i][i])i=n;
        int j=(i+1)%3,k=(i+2)%3;
        // Preserve float rounding when subtracting the two other diagonals.
        int first=std::min(j,k),second=std::max(j,k);
        float root=std::sqrt(1.f+float(r[i][i])-float(r[first][first])-float(r[second][second]));
        q[i]=root*.5f;
        q[j]=(float(r[i][j])+float(r[j][i]))*(.5f/root);
        q[k]=(float(r[i][k])+float(r[k][i]))*(.5f/root);
        q[3]=(float(r[j][k])-float(r[k][j]))*(.5f/root);
    }
    return q;
}
float axisAngleFromCosine(float cosine);
Basis interpolateQuats(FrameQuat q,FrameQuat p,float t,const Basis& a,bool normalizeFrame=false){
    auto dot4=[](const FrameQuat& x,const FrameQuat& y){
        return (x[0]*y[0]+x[1]*y[1])+(x[2]*y[2]+x[3]*y[3]);
    };
    float d=dot4(q,p);
    if(d<0){d=-d;for(auto& x:p)x=-x;}
    float left=1-t,right=t;
    // Studio switches to the linear blend between dots .9998045 and .999811.
    bool spherical=d<.999807f;
    if(spherical){
        float scale=1.f/std::sqrt(1.f-d*d);
        // Match the single-precision angle used by ToAxisAngle. Rounding
        // double acos to float can shift both interpolation weights by a bit.
        float theta=axisAngleFromCosine(d);
        left=turnTrig(left*theta,false)*scale;
        right=turnTrig(right*theta,false)*scale;
    }
    for(int i=0;i<4;i++)q[i]=q[i]*left+p[i]*right;
    // The linear path normalizes its blend before the matrix conversion.
    // RotationCurve exposes the interpolated quaternion directly.
    // CFrame.Lerp normalizes once more during conversion to a basis.
    int passes=(spherical?0:1)+(normalizeFrame?1:0);
    for(int n=0;n<passes;n++){
        float length2=dot4(q,q);
        if(length2==0)return a;
        float inv=1/std::sqrt(length2);
        for(auto& v:q)v*=inv;
    }
    auto [x,y,z,w]=q;
    return quaternionMatrix(x,y,z,w);
}
Basis interpolateBasis(const Basis& a,const Basis& b,float t){
    return interpolateQuats(frameQuat(a),frameQuat(b),t,a,true);
}
float frameDot(V3 a,V3 b){
    return float(a[0]*b[0])+float(a[1]*b[1])+float(a[2]*b[2]);
}
// Unlike lookAt, Gram-Schmidt does not invent a direction for a null axis.
V3 orthogonalUnit(V3 a){
    float inv=1.f/std::sqrt(frameDot(a,a));
    return V3{float(a[0])*inv,float(a[1])*inv,float(a[2])*inv};
}
Basis betweenFrame(V3 a,V3 b){
    float length=std::sqrt(frameDot(a,a)*frameDot(b,b));
    if(length==0){
        double n=-std::numeric_limits<float>::quiet_NaN();
        return {V3{n,n,n},V3{n,n,n},V3{n,n,n}};
    }
    float w=length+frameDot(a,b);
    V3 axis=frameCross(a,b);
    if(w<length*1e-6f){
        w=0;
        axis=std::abs(a[0])>std::abs(a[1])?V3{-a[2],0,a[0]}:V3{0,-a[2],a[1]};
    }
    float x=axis[0],y=axis[1],z=axis[2];
    float inv=1.f/std::sqrt((x*x+y*y)+(z*z+w*w));
    return normalizedQuaternionMatrix(x*inv,y*inv,z*inv,w*inv);
}
V3 readV(lua_State* L,int i){
    auto v=vec(L,i);
    if(!v || v->dims!=3) luaL_error(L,"expected Vector3");
    return {v->v[0],v->v[1],v->v[2]};
}
Vec asVec(V3 v){return {3,{float(v[0]),float(v[1]),float(v[2])}};}
constexpr int EngineTag=45;
enum Kind {Frame,Beam,Box,Date};
const char* engineNames[]={"CFrame","Ray","Region3","DateTime"};
struct Engine {
    Kind kind=Frame;
    V3 p{},d{};
    Basis r=axes;
    long long ms=0;
    int name=0;
};
Engine* engine(lua_State* L,int i){return static_cast<Engine*>(lua_touserdatatagged(L,i,EngineTag));}
const char* engineType(lua_State* L,int i){auto a=engine(L,i);return a?engineNames[a->kind]:nullptr;}
Engine requireEngine(lua_State* L,int i,Kind k){
    auto v=engine(L,i);
    if(!v || v->kind!=k) luaL_error(L,"expected %s",engineNames[k]);
    return *v;
}
string engineText(Session& s,const Engine& a){
    return a.name?s.valueNames.at(a.name-1):"CFrame.identity";
}
// Display text is independent from the round-trip literals in logged code.
string spatialFloat(float x){
    if(std::isnan(x))return "NAN";
    if(std::isinf(x))return x<0?"-INF":"INF";
    char buf[48];
    std::snprintf(buf,sizeof buf,"%.9g",double(x));
    return buf;
}
string spatialVector(const V3& v){
    return spatialFloat(v[0])+", "+spatialFloat(v[1])+", "+spatialFloat(v[2]);
}
string frameNumbers(const Engine& a){
    string t=spatialVector(a.p);
    for(int i=0;i<3;i++)for(int j=0;j<3;j++)t+=", "+spatialFloat(a.r[j][i]);
    return t;
}
int namedValue(lua_State* L,const string& expr,const char* hint,int only=0,std::initializer_list<const char*> properties={},const string& extra={}){
    auto& s=session(L);
    auto name=fresh(s,hint);
    Sources inputs;
    int count=lua_gettop(L);
    if(count && object(L,1)){
        auto& state=session(L);
        int owner=object(L,1)->id;
        addProducer(state,inputs,owner);
        auto dependency=[&](const char* key){
            auto it=state.lastPartWrite.find({owner,key});
            if(it!=state.lastPartWrite.end())inputs.insert(it->second);
        };
        for(auto key:properties) dependency(key);
    }
    for(int i=1;i<=count && inputs.size()<128;i++){
        if(only && i!=1 && i!=only)continue;
        auto e=engine(L,i);auto v=vec(L,i);auto u=uiValue(L,i);
        int n=e?e->name:v?v->nameIndex:u?u->nameIndex:0;
        s.collectValue(n,inputs);
    }
    emit(L,"call","local "+name+" = "+expr,-1,originMeta(inputs)+extra);
    s.valueNames.push_back(name);
    int index=int(s.valueNames.size());
    s.valueOrigins[index]=s.events;
    return index;
}
int pushEngine(lua_State* L,Engine a,const string& expr,int only=0,std::initializer_list<const char*> properties={}){
    // Keep the stored frame consistent with its Vector3 position and axes.
    // Intermediate matrix products still use double precision.
    if(a.kind==Frame){
        for(auto& v:a.p)v=float(v);
        a.r=storedBasis(a.r);
    }
    a.name=expr.empty()?0:namedValue(L,expr,a.kind==Frame?"frame":a.kind==Beam?"ray":a.kind==Box?"region":"date",only,properties);
    *static_cast<Engine*>(lua_newuserdatatagged(L,sizeof(Engine),EngineTag))=a;
    luaL_getmetatable(L,"KarityEngineValue");
    lua_setmetatable(L,-2);
    return 1;
}
int vectorResult(lua_State* L,V3 v,const string& expr,int only=0,std::initializer_list<const char*> properties={}){
    pushVec(L,asVec(v),namedValue(L,expr,"vector",only,properties));
    return 1;
}
// Compose stored frames with the same float products and accumulations
// as their public Vector3 columns. Retain double helpers for interpolation.
V3 frameRotate(const Basis& r,const V3& v){
    V3 result{};
    for(int i=0;i<3;i++){
        float xy=float(r[0][i])*float(v[0])+float(r[1][i])*float(v[1]);
        result[i]=xy+float(r[2][i])*float(v[2]);
    }
    return result;
}
Engine compose(Engine a,const Engine& b){
    a.p=plus3(a.p,frameRotate(a.r,b.p));
    auto basis=a.r;
    for(int i=0;i<3;i++)a.r[i]=frameRotate(basis,b.r[i]);
    return a;
}
Engine inverse(Engine a){
    a.r=transposed(a.r);
    a.p=frameRotate(a.r,sub3(V3{},a.p));
    return a;
}
string orderAt(lua_State* L,int i){
    if(lua_isnoneornil(L,i))return "XYZ";
    string order;
    if(auto e=enumHandle(L,i);e && e->item>=0 && typesDB[e->group].name=="RotationOrder")
        order=string(itemsDB[e->item].name);
    for(auto known:{"XYZ","XZY","YXZ","YZX","ZXY","ZYX"}) if(order==known)return order;
    luaL_error(L,"expected Enum.RotationOrder");
}
#ifndef _WIN32
// Coefficients from AMD AOCL-LibM src/ref/acosf.c. See licenses/AOCL-LibM.txt.
// t is the squared reduced argument. Keep the correction in float:
// rounding it after a double-precision inverse sine changes the last bit.
float reducedArcCorrection(float t){
    float p=std::fma(-0.003961374378484765f,t,-0.01338192889439258f);
    p=std::fma(p,t,-0.05652986832018452f);
    p=std::fma(p,t,0.1841616069651007f);
    float denominator=std::fma(-0.8364112768542067f,t,1.104969615245203f);
    return (t*p)/denominator;
}
// Split off eight significant bits so the square of the high term is exact.
struct ArcRoot {
    float z,hi,lo;
    explicit ArcRoot(float t):z(std::sqrt(t)){
        int exp=0;
        float fraction=std::frexp(z,&exp);
        hi=std::ldexp(std::floor(fraction*256.f),exp-8);
        lo=(t-hi*hi)/(z+hi);
    }
};
#endif
float angleFromSine(float value){
#ifdef _WIN32
    return std::asin(value);
#else
    float x=std::abs(value);
    if(!(x>0.f && x<1.f))return std::asin(value);
    if(x<.5f)return std::copysign(std::fma(x,reducedArcCorrection(x*x),x),value);
    // asin(x) = pi/2 - 2 asin(sqrt((1-x)/2))
    float t=.5f*(1.f-x);
    ArcRoot root(t);
    // Round pi/4 down so that restoring the high term at the end
    // does not change a midpoint tie near the poles.
    constexpr float quarter=0x1.921fb4p-1f;
    constexpr float tail=float(1.57079632679489661923-2.*quarter);
    float correction=std::fma(2.f*root.z,reducedArcCorrection(t),2.f*root.lo-tail);
    return std::copysign(quarter+((quarter-2.f*root.hi)-correction),value);
#endif
}
float axisAngleFromCosine(float cosine){
    float x=std::clamp(cosine,-1.f,1.f);
#ifdef _WIN32
    return std::acos(x);
#else
    constexpr double halfPi=1.57079632679489661923;
    if(!(std::abs(x)<1.f))return float(std::acos(double(x)));
    if(std::abs(x)<.5f)
        return float((halfPi-double(x))-x*reducedArcCorrection(x*x));
    float t=.5f*(1.f-std::abs(x));
    float correction=reducedArcCorrection(t);
    if(x<0){
        float u=2.f*std::sqrt(t);
        return float((2.*halfPi-double(u))-u*correction);
    }
    ArcRoot root(t);
    return 2.f*(root.hi+std::fma(root.z,correction,root.lo));
#endif
}
V3 extractEuler(const Basis& r,const string& order){
    int i=order[0]-'X',j=order[1]-'X',k=order[2]-'X';
    double parity=(i+1)%3==j?1.:-1.;
    V3 out{};
    double sine=r[k][i];
    // Studio enters the singular branch seven float steps below unity.
    if(std::abs(sine)>1.-8.*0x1p-24){
        double sign=std::copysign(1.,sine);
        out[j]=parity*sign*1.5707963267948966;
        if(order=="ZYX")out[i]=std::atan2(-r[j][k],-sign*r[i][k]);
        else out[i]=std::atan2(parity*sign*r[i][j],r[j][j]);
    }else{
        out[j]=parity*angleFromSine(float(sine));
        out[i]=std::atan2(-parity*r[k][j],r[k][k]);
        out[k]=std::atan2(-parity*r[j][i],r[i][i]);
    }
    return out;
}
#include "calendar.inc"
int engineNew(lua_State* L){
    Kind kind=Kind(lua_tointeger(L,lua_upvalueindex(1)));
    string fn=lua_tostring(L,lua_upvalueindex(2));
    int n=lua_gettop(L);
    Engine a{kind};
    auto num=[&](int i){return luaL_checknumber(L,i);};
    if(kind==Date)return dateNew(L,fn);
    if(kind==Beam || kind==Box){
        a.p=n?readV(L,1):V3{};a.d=n>=2?readV(L,2):V3{};
    }else if(fn=="new"){
        if(n==1 || n==2){
            a.p=readV(L,1);
            if(n==2)a.r=facing(sub3(readV(L,2),a.p),axes[1],true);
        }else if(n==3 || n==7 || n==12){
            a.p={num(1),num(2),num(3)};
            if(n==12)for(int i=0;i<9;i++)a.r[i%3][i/3]=num(4+i);
            if(n==7)a.r=normalizedQuaternionMatrix(float(num(4)),float(num(5)),float(num(6)),float(num(7)));
        }else if(n)luaL_error(L,"unsupported CFrame.new arguments");
    }else if(fn=="lookAt" || fn=="lookAlong"){
        a.p=readV(L,1);
        auto dir=readV(L,2);
        a.r=facing(fn=="lookAt"?sub3(dir,a.p):dir,n>2?readV(L,3):axes[1]);
    }else if(fn=="fromAxisAngle") a.r=axisFrame(readV(L,1),float(num(2)));
    else if(fn=="fromMatrix"){
        a.p=readV(L,1);a.r[0]=readV(L,2);a.r[1]=readV(L,3);
        if(n>3)a.r[2]=readV(L,4);
        else{
            auto back=frameCross(a.r[0],a.r[1]);
            float length=std::sqrt(frameDot(back,back));
            a.r[2]=length>1e-6f?orthogonalUnit(back):back;
        }
    }else if(fn=="fromRotationBetweenVectors"){
        a.r=betweenFrame(readV(L,1),readV(L,2));
    }else{
        string order=fn=="fromOrientation" || fn=="fromEulerAnglesYXZ"?"YXZ":fn=="fromEulerAngles"?orderAt(L,4):"XYZ";
        a.r=eulerBasis({num(1),num(2),num(3)},order);
    }
    return pushEngine(L,a,string(engineNames[kind])+"."+fn+"("+arguments(L,1)+")");
}
int invokeEngine(lua_State* L,string fn);
int extractedEngine(lua_State* L){
    if(!lua_gettop(L))luaL_error(L,"missing receiver");
    requireEngine(L,1,Kind(lua_tointeger(L,lua_upvalueindex(2))));
    return invokeEngine(L,string(bytes(L,lua_upvalueindex(1))));
}
void canonicalFrameMember(string& key){
    for(auto alias:{"x","y","z","lookVector","upVector","rightVector","inverse","lerp",
                    "pointToObjectSpace","pointToWorldSpace","vectorToObjectSpace","vectorToWorldSpace",
                    "toAxisAngle","toEulerAngles","toEulerAnglesXYZ","toEulerAnglesYXZ",
                    "toObjectSpace","toWorldSpace","toOrientation"}){
        if(key==alias){key[0]=char(key[0]-'a'+'A');break;}
    }
}
int engineIndex(lua_State* L){
    if(!lua_gettop(L) || !engine(L,1))luaL_error(L,"expected value receiver");
    auto a=*engine(L,1);
    if(lua_type(L,2)!=LUA_TSTRING)luaL_error(L,"expected field name");
    auto key=string(bytes(L,2));
    if(a.kind==Frame)canonicalFrameMember(key);
    auto expr=show(L,1)+"."+key;
    static constexpr string_view methods[]={"PointToWorldSpace","PointToObjectSpace","VectorToWorldSpace","VectorToObjectSpace",
        "ToWorldSpace","ToObjectSpace","Inverse","Orthonormalize","GetComponents","components","ToAxisAngle","ToOrientation",
        "ToEulerAnglesXYZ","ToEulerAnglesYXZ","ToEulerAngles","Lerp","AngleBetween","FuzzyEq"};
    if((a.kind==Frame && std::find(std::begin(methods),std::end(methods),key)!=std::end(methods)) ||
       (a.kind==Beam && (key=="ClosestPoint" || key=="Distance")) ||
       (a.kind==Box && key=="ExpandToGrid") ||
       (a.kind==Date && (key=="ToLocalTime" || key=="ToUniversalTime" || key=="ToIsoDate" ||
                         key=="FormatUniversalTime" || key=="FormatLocalTime"))){
        static const char* const examples[]={"CFrame.identity","Ray.new(Vector3.zero, Vector3.zero)",
            "Region3.new(Vector3.zero, Vector3.zero)","DateTime.fromUnixTimestamp(0)"};
        return valueMethod(L,examples[a.kind],key,extractedEngine,int(a.kind));
    }
    if(a.kind==Date)return dateIndex(L,a,key);
    if(a.kind==Beam){
        if(key=="Unit" || key=="unit"){
            float square=frameDot(a.d,a.d);
            float inv=1.f/std::sqrt(square<std::numeric_limits<float>::min()?0.f:square);
            for(auto& x:a.d)x=float(x)*inv;
            return pushEngine(L,a,expr);
        }
        if(key=="Origin" || key=="Direction")return vectorResult(L,key=="Origin"?a.p:a.d,expr);
    }else if(a.kind==Box){
        if(key=="Size")return vectorResult(L,sub3(a.d,a.p),expr);
        if(key=="CFrame")return pushEngine(L,{Frame,times3(plus3(a.p,a.d),.5)},expr);
    }else{
        if(key=="Rotation"){a.p={};return pushEngine(L,a,expr);}
        if(key=="Position" || key=="p")return vectorResult(L,a.p,expr);
        if(key=="LookVector" || key=="lookVector")return vectorResult(L,times3(a.r[2],-1),expr);
        if(key=="RightVector" || key=="XVector")return vectorResult(L,a.r[0],expr);
        if(key=="UpVector" || key=="YVector")return vectorResult(L,a.r[1],expr);
        if(key=="ZVector")return vectorResult(L,a.r[2],expr);
        if(key.size()==1 && key[0]>='X' && key[0]<='Z'){lua_pushnumber(L,a.p[key[0]-'X']);return 1;}
    }
    luaL_error(L,"unknown %s field %.80s",engineNames[a.kind],key.c_str());
}
int engineMethod(lua_State* L){
    auto atom=lua_namecallatom(L,nullptr);
    return invokeEngine(L,atom?atom:"");
}
int invokeEngine(lua_State* L,string fn){
    if(!lua_gettop(L) || !engine(L,1))luaL_error(L,"expected value receiver");
    auto a=*engine(L,1);
    if(a.kind==Frame)canonicalFrameMember(fn);
    auto base=show(L,1)+":"+fn+"(";
    if(a.kind==Date)return dateMethod(L,a,fn,base);
    if(a.kind==Frame && (fn=="PointToWorldSpace" || fn=="PointToObjectSpace" ||
            fn=="VectorToWorldSpace" || fn=="VectorToObjectSpace" ||
            fn=="ToWorldSpace" || fn=="ToObjectSpace")){
        int n=lua_gettop(L)-1;
        if(!lua_checkstack(L,n+8))luaL_error(L,"too many transform arguments");
        bool objectSpace=fn.find("Object")!=string::npos;
        // Frame conversion composes with the inverse. Points instead
        // translate before rotating so the origin maps exactly to zero.
        if(objectSpace){
            if(fn[0]=='T')a=inverse(a);
            else a.r=transposed(a.r);
        }
        for(int i=2;i<=n+1;i++){
            auto arg=show(L,i);
            if(arg.size()>2 && arg.front()=='(' && arg.back()==')')arg=arg.substr(1,arg.size()-2);
            auto expr=base+arg+")";
            if(fn[0]=='T')pushEngine(L,compose(a,requireEngine(L,i,Frame)),expr,i);
            else{
                auto point=readV(L,i);
                if(objectSpace && fn[0]=='P')point=sub3(point,a.p);
                auto v=frameRotate(a.r,point);
                vectorResult(L,!objectSpace && fn[0]=='P'?plus3(v,a.p):v,expr,i);
            }
        }
        return n;
    }
    string expr=base+arguments(L,2)+")";
    if(a.kind==Beam && (fn=="ClosestPoint" || fn=="Distance")){
        auto point=readV(L,2);
        // Project with the original double-precision displacement. Unit
        // uses a different, float-only calculation and is undefined at zero.
        double square=inner3(a.d,a.d);
        double t=square<=1e-5*(1.+square)?0.:inner3(sub3(point,a.p),a.d)/square;
        auto q=t>0?plus3(a.p,times3(a.d,t)):a.p;
        if(fn=="ClosestPoint")return vectorResult(L,q,expr);
        lua_pushnumber(L,len3(sub3(point,q)));observeCalculation(L,fn);return 1;
    }
    if(a.kind==Box && fn=="ExpandToGrid"){
        float k=lua_isboolean(L,2)?float(lua_toboolean(L,2)):float(luaL_checknumber(L,2));
        if(!std::isfinite(k) || k<=0)luaL_error(L,"expected positive resolution");
        float inv=1.f/k;
        for(int i=0;i<3;i++){
            a.p[i]=std::floor(float(a.p[i])*inv)*k;
            a.d[i]=std::ceil(float(a.d[i])*inv)*k;
        }
        return pushEngine(L,a,expr);
    }
    if(a.kind!=Frame)luaL_error(L,"unsupported method");
    if(fn=="Inverse")return pushEngine(L,inverse(a),expr);
    if(fn=="Orthonormalize"){
        auto x=orthogonalUnit(a.r[0]);
        auto y=a.r[1],z=a.r[2];
        float xy=frameDot(x,y);
        for(int i=0;i<3;i++)y[i]=float(y[i])-float(x[i]*xy);
        y=orthogonalUnit(y);
        float xz=frameDot(x,z),yz=frameDot(y,z);
        for(int i=0;i<3;i++)z[i]=float(z[i])-(float(x[i]*xz)+float(y[i]*yz));
        a.r={x,y,orthogonalUnit(z)};
        return pushEngine(L,a,expr);
    }
    if(fn=="GetComponents" || fn=="components"){
        for(double x:a.p)lua_pushnumber(L,x);
        for(int i=0;i<9;i++)lua_pushnumber(L,a.r[i%3][i/3]);
        observeCalculation(L,fn,12);return 12;
    }
    if(fn=="ToAxisAngle"){
        float cosine=(float(a.r[0][0])+float(a.r[1][1])+float(a.r[2][2])-1.f)*.5f;
        Vec skew=asVec({a.r[1][2]-a.r[2][1],a.r[2][0]-a.r[0][2],a.r[0][1]-a.r[1][0]});
        float length=std::sqrt(dot(skew,skew));
        V3 direction=axes[0];
        if(cosine<=-1)direction=halfTurnAxis(a.r);
        else if(cosine<1 && length>0){
            float scale=1.f/length;
            for(int i=0;i<3;i++)direction[i]=skew.v[i]*scale;
        }
        vectorResult(L,direction,expr);
        float radians=axisAngleFromCosine(cosine);
        lua_pushnumber(L,radians);observeCalculation(L,fn,2);return 2;
    }
    if(fn=="ToOrientation" || fn=="ToEulerAnglesXYZ" || fn=="ToEulerAnglesYXZ" || fn=="ToEulerAngles"){
        string order=fn=="ToEulerAngles"?orderAt(L,2):fn=="ToEulerAnglesXYZ"?"XYZ":"YXZ";
        for(double x:extractEuler(a.r,order))lua_pushnumber(L,float(x));
        observeCalculation(L,fn,3);
        return 3;
    }
    auto b=requireEngine(L,2,Frame);

    if(fn=="Lerp"){
        float t=float(luaL_checknumber(L,3));
        if(t==1)return pushEngine(L,b,expr);
        if(t==0)return pushEngine(L,a,expr);
        for(int i=0;i<3;i++){
            float start=float(a.p[i]),delta=float(b.p[i])-start;
            a.p[i]=start+float(t)*delta;
        }
        a.r=interpolateBasis(a.r,b.r,float(t));
        return pushEngine(L,a,expr);
    }
    if(fn=="AngleBetween"){
        auto delta=product3(transposed(a.r),b.r);
        double c=std::clamp((delta[0][0]+delta[1][1]+delta[2][2]-1)*.5,-1.,1.);
        lua_pushnumber(L,std::atan2(std::sqrt(1-c*c),c));
        observeCalculation(L,fn);return 1;
    }
    if(fn=="FuzzyEq"){
        float eps=fuzzyTolerance(L,false);
        bool ok=true;
        float sum=0.f;
        for(int i=0;i<3;i++){
            ok=ok && fuzzyComponent(a.p[i],b.p[i],eps);
            for(int j=0;j<3;j++){
                float delta=float(a.r[i][j])-float(b.r[i][j]);
                sum+=delta*delta;
            }
        }
        // Chordal distance of the two rotation matrices.
        ok=ok && std::sqrt(sum)/std::sqrt(2.f)<=eps;
        lua_pushboolean(L,ok);observeCalculation(L,fn);return 1;
    }
    luaL_error(L,"unsupported CFrame method");
}
template<char op> int engineOp(lua_State* L){
    if(op=='='){
        auto a=engine(L,1),b=engine(L,2);
        lua_pushboolean(L,a && b && a->kind==b->kind && a->p==b->p && a->r==b->r && a->d==b->d && a->ms==b->ms);
        return 1;
    }
    if(op=='<' || op=='l'){
        auto a=requireEngine(L,1,Date),b=requireEngine(L,2,Date);
        lua_pushboolean(L,op=='<'?a.ms<b.ms:a.ms<=b.ms);return 1;
    }
    auto a=requireEngine(L,1,Frame);
    string expr=show(L,1)+" "+op+" "+show(L,2);
    if(op=='*'){
        if(vec(L,2))return vectorResult(L,plus3(a.p,frameRotate(a.r,readV(L,2))),expr);
        return pushEngine(L,compose(a,requireEngine(L,2,Frame)),expr);
    }
    a.p=plus3(a.p,times3(readV(L,2),op=='+'?1:-1));
    return pushEngine(L,a,expr);
}
int engineString(lua_State* L){
    auto a=*engine(L,1);
    string text;
    if(a.kind==Date)text=std::to_string(a.ms);
    else if(a.kind==Frame)text=frameNumbers(a);
    else if(a.kind==Beam)text="{"+spatialVector(a.p)+"}, {"+spatialVector(a.d)+"}";
    else{
        auto center=times3(plus3(a.p,a.d),.5);
        text=frameNumbers({Frame,center})+"; "+spatialVector(sub3(a.d,a.p));
    }
    lua_pushlstring(L,text.data(),text.size());return 1;
}
void prepareEngine(lua_State* L){
    luaL_newmetatable(L,"KarityEngineValue");
    for(auto [key,func]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",engineIndex},{"__namecall",engineMethod},{"__eq",engineOp<'='>},{"__tostring",engineString},
        {"__mul",engineOp<'*'>},{"__add",engineOp<'+'>},{"__sub",engineOp<'-'>},{"__lt",engineOp<'<'>},{"__le",engineOp<'l'>}}){
        bindValueSlot(L,key,func);
    }
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    for(Kind k:{Frame,Beam,Box,Date}){
        lua_newtable(L);
        auto add=[&](const char* key){
            lua_pushinteger(L,k);lua_pushstring(L,key);
            lua_pushcclosure(L,engineNew,key,2);lua_setfield(L,-2,key);
        };
        if(k==Date){
            for(auto key:{"now","fromUnixTimestamp","fromUnixTimestampMillis","fromUniversalTime","fromLocalTime","fromIsoDate"})add(key);
        }else add("new");
        if(k==Frame){
            pushEngine(L,{},"");lua_setfield(L,-2,"identity");
            for(auto key:{"Angles","lookAt","lookAlong","fromEulerAngles","fromEulerAnglesXYZ","fromEulerAnglesYXZ",
                          "fromOrientation","fromAxisAngle","fromMatrix","fromRotationBetweenVectors"})add(key);
        }
        lua_setreadonly(L,-1,true);lua_setglobal(L,engineNames[k]);
    }
}
