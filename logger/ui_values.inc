// Immutable UI values for the local Luau logger. No engine or renderer calls.
constexpr int UiTag=44;
enum class UiKind { Color, Dimension, Size, Range, Rect, PathPoint, Brick, Physical };
struct UiValue {
    UiKind kind;
    double v[12]{};
    int nameIndex=0;
};

const char* uiName(UiKind k) {
    if(k==UiKind::Physical)return "PhysicalProperties";
    if(k==UiKind::PathPoint)return "Path2DControlPoint";
    return k==UiKind::Rect?"Rect":k==UiKind::Brick?"BrickColor":k==UiKind::Range?"NumberRange":k==UiKind::Color?"Color3":k==UiKind::Dimension?"UDim":"UDim2";
}
UiValue* uiValue(lua_State* L,int i) {
    return static_cast<UiValue*>(lua_touserdatatagged(L,i,UiTag));
}
const char* uiType(lua_State* L,int i) {
    auto x=uiValue(L,i);
    return x?uiName(x->kind):nullptr;
}
UiValue checkedUI(lua_State* L,int i) {
    auto x=uiValue(L,i);
    if (!x) luaL_error(L,"expected a UI value");
    return *x;
}
struct RangeProperty {const char* owner;const char* key;double low,high;};
constexpr RangeProperty rangeProperties[]={
    {"ParticleEmitter","Lifetime",5,10},{"ParticleEmitter","Speed",5,5},
    {"ParticleEmitter","Rotation",0,0},{"ParticleEmitter","RotSpeed",0,0},
    {"AudioPlayer","LoopRegion",0,60000},{"AudioPlayer","PlaybackRegion",0,60000}
};
int components(const UiValue& x) {
    if(x.kind==UiKind::Physical)return 6;
    if(x.kind==UiKind::PathPoint)return 12;
    return x.kind==UiKind::Brick?1:x.kind==UiKind::Color?3:(x.kind==UiKind::Size||x.kind==UiKind::Rect)?4:2;
}
string uiNumbers(const UiValue& x) {
    string s;
    for(int i=0;i<components(x);++i)
        s+=(i?", ":"")+numberText(x.v[i]);
    return s;
}
string uiText(Session& s,const UiValue& x) {
    if (x.nameIndex) return s.valueNames.at(x.nameIndex-1);
    if(x.kind==UiKind::PathPoint){
        string text="Path2DControlPoint.new(";
        for(int i=0;i<3;i++){
            UiValue pair{UiKind::Size};
            std::copy_n(x.v+4*i,4,pair.v);
            if(i)text+=", ";
            text+="UDim2.new("+uiNumbers(pair)+")";
        }
        return text+")";
    }
    return string(uiName(x.kind))+".new("+uiNumbers(x)+")";
}
int pushUI(lua_State* L,UiValue x,int name=0) {
    if(x.kind==UiKind::Color)for(int i=0;i<3;i++)x.v[i]=float(x.v[i]);
    // UDim stores a single-precision scale and a signed pixel count.
    // Apply the conversion to arithmetic and interpolated results too.
    if(x.kind==UiKind::Dimension || x.kind==UiKind::Size || x.kind==UiKind::PathPoint){
        for(int i=0;i<components(x);i+=2){
            float scale=float(x.v[i]);
            x.v[i]=std::abs(scale)<std::numeric_limits<float>::min()?std::copysign(0.f,scale):scale;
            double pixels=std::trunc(x.v[i+1]);
            // An invalid conversion yields INT_MIN. Never cast an out-of-range value.
            x.v[i+1]=pixels>=INT32_MIN && pixels<=INT32_MAX?static_cast<int32_t>(pixels):INT32_MIN;
        }
    }
    x.nameIndex=name;
    *static_cast<UiValue*>(lua_newuserdatatagged(L,sizeof(UiValue),UiTag))=x;
    luaL_getmetatable(L,x.kind==UiKind::PathPoint?"KarityPoint":
        (x.kind==UiKind::Size || x.kind==UiKind::Color)?"KarityInterpolableUI":"KarityUI");
    lua_setmetatable(L,-2);
    return 1;
}

UiValue rgbFromHSV(float h,float s,float v) {
    if(h<0)return {UiKind::Color,{0,0,0}};
    h*=6;
    int sector=h>=5?5:int(h);
    float f=h-sector;
    float p=v*(1-s),q=v*(1-s*f),t=v*(1-s*(1-f));
    switch(sector) {
        case 0: return {UiKind::Color,{v,t,p}};
        case 1: return {UiKind::Color,{q,v,p}};
        case 2: return {UiKind::Color,{p,v,t}};
        case 3: return {UiKind::Color,{p,q,v}};
        case 4: return {UiKind::Color,{t,p,v}};
        default: return {UiKind::Color,{v,p,q}};
    }
}
UiValue rgbFromHex(lua_State* L) {
    if(lua_type(L,1)!=LUA_TSTRING) luaL_error(L,"expected a hex string");
    auto text=bytes(L,1);
    text=text.substr(0,text.find(char(0)));
    if(!text.empty() && text.front()=='#') text.remove_prefix(1);
    if(text.size()!=3 && text.size()!=6) engineError(L,"Unable to convert characters to hex value");
    UiValue x{UiKind::Color};
    int width=int(text.size()/3);
    for(int i=0;i<3;++i){
        auto start=text.data()+width*i;
        unsigned component=0;
        auto read=std::from_chars(start,start+width,component,16);
        if(read.ec!=std::errc() || read.ptr!=start+width) engineError(L,"Unable to convert characters to hex value");
        x.v[i]=(width==1?component*17:component)/255.0;
    }
    return x;
}
struct Swatch { int number; const char* name; int r,g,b; const char* factory; int slot; };
static constexpr Swatch swatches[]={
#include "brick_colors.inc"
};
static_assert(sizeof(swatches)/sizeof(*swatches)==208);
const Swatch& swatch(lua_State* L,double number){
    for(const auto& color:swatches) if(color.number==number) return color;
    luaL_error(L,"unmodeled BrickColor number");
}
const Swatch* nearestBrick(const double* rgb){
    const Swatch* selected=nullptr;
    double best=std::numeric_limits<double>::infinity();
    for(const auto& c:swatches){
        double r=rgb[0]*255-c.r,g=rgb[1]*255-c.g,b=rgb[2]*255-c.b;
        double dist=r*r+g*g+b*b;
        if(dist<best){selected=&c;best=dist;}
    }
    return selected;
}
int makeBrick(lua_State* L,string_view fn){
    const Swatch* selected=nullptr;
    string args;
    if(fn=="palette" || fn=="random" || fn=="Random"){
        const int slot=fn=="palette"?luaL_checkinteger(L,1):int(session(L).paletteRandom() % 128);
        if(slot<0 || slot>127) luaL_error(L,"palette index must be 0..127");
        for(const auto& c:swatches) if(c.slot==slot) selected=&c;
        if(fn=="palette") args=std::to_string(slot);
        else {fn="new";args=std::to_string(selected->number);}
    }else if(fn=="new"){
        if(lua_gettop(L)==0) selected=&swatch(L,194);
        else if(lua_type(L,1)==LUA_TSTRING){
            for(const auto& c:swatches) if(bytes(L,1)==c.name){selected=&c;break;}
            if(selected) args=quote(selected->name);
        }else if(lua_type(L,1)==LUA_TNUMBER && lua_gettop(L)==1){
            selected=&swatch(L,lua_tonumber(L,1));
            args=std::to_string(selected->number);
        }else{
            double rgb[3];
            if(auto color=uiValue(L,1);color && color->kind==UiKind::Color){
                std::copy_n(color->v,3,rgb);
                args=uiText(session(L),*color);
            }else for(int i=0;i<3;i++){
                rgb[i]=luaL_checknumber(L,i+1);
                args+=(i?", ":"")+numberText(rgb[i]);
            }
            selected=nearestBrick(rgb);
        }
    }else for(const auto& c:swatches) if(c.factory && fn==c.factory) selected=&c;
    if(!selected) luaL_error(L,"unmodeled BrickColor name or constructor");
    auto& s=session(L);
    auto name=fresh(s,"brickColor");
    emit(L,"call","local "+name+" = BrickColor."+string(fn)+"("+args+")");
    s.valueNames.push_back(name);
    s.valueOrigins[int(s.valueNames.size())]=s.events;
    return pushUI(L,{UiKind::Brick,{double(selected->number)}},int(s.valueNames.size()));
}
int constructUI(lua_State* L) {
    auto kind=UiKind(lua_tointeger(L,lua_upvalueindex(1)));
    string_view fn=lua_tostring(L,lua_upvalueindex(2));
    if(kind==UiKind::Brick) return makeBrick(L,fn=="New"?"new":fn);
    UiValue x{kind};
    auto& s=session(L);
    string args;
    Sources inputs;
    if(kind==UiKind::PathPoint){
        int n=lua_gettop(L);
        if(n!=0 && n!=1 && n!=3)luaL_error(L,"expected zero, one, or three UDim2 values");
        for(int i=0;i<n;i++){
            auto v=checkedUI(L,i+1);
            if(v.kind!=UiKind::Size)luaL_error(L,"expected UDim2");
            s.collectValue(v.nameIndex,inputs);
            std::copy_n(v.v,4,x.v+i*4);
            args+=(i?", ":"")+uiText(s,v);
        }
    }else if(kind==UiKind::Rect){
        if(vec(L,1)){
            auto a=checked(L,1),b=checked(L,2);
            if(a.dims!=2 || b.dims!=2)luaL_error(L,"expected two Vector2 values");
            x={kind,{a.v[0],a.v[1],b.v[0],b.v[1]}};
            args=(a.nameIndex?s.valueNames.at(a.nameIndex-1):vectorText(a))+", "+(b.nameIndex?s.valueNames.at(b.nameIndex-1):vectorText(b));
        }else if(lua_gettop(L)){
            for(int i=0;i<4;i++)x.v[i]=float(luaL_checknumber(L,i+1));
            args=uiNumbers(x);
        }
        for(int i=0;i<2;i++)if(x.v[i]>x.v[i+2])std::swap(x.v[i],x.v[i+2]);
    }else if(kind==UiKind::Range){
        double low=luaL_checknumber(L,1);
        double high=luaL_optnumber(L,2,low);
        auto endpoint=[](double value){
            float f=float(value);
            return std::abs(f)<std::numeric_limits<float>::min()?std::copysign(0.0,value):double(f);
        };
        x.v[0]=endpoint(low);
        x.v[1]=endpoint(high);
        if(x.v[0]>x.v[1])luaL_error(L,"expected an ordered range");
        args=numberText(x.v[0]);
        if(!lua_isnoneornil(L,2)) args+=", "+numberText(x.v[1]);
    }else if(fn=="fromHex"){
        x=rgbFromHex(L);
        args=quote(bytes(L,1));
    }else if(kind==UiKind::Size && fn=="new" && uiValue(L,1) && uiValue(L,1)->kind==UiKind::Dimension){
        auto a=checkedUI(L,1);
        auto second=lua_gettop(L)>=2?uiValue(L,2):nullptr;
        auto b=second && second->kind==UiKind::Dimension?*second:UiValue{UiKind::Dimension};
        x={kind,{a.v[0],a.v[1],b.v[0],b.v[1]}};
        s.collectValue(a.nameIndex,inputs);
        s.collectValue(b.nameIndex,inputs);
        args=uiText(s,a)+", "+uiText(s,b);
    }else{
        const int n=fn=="fromScale"||fn=="fromOffset"?2:components(x);
        for(int i=0;i<n;++i){
            bool dimension=kind==UiKind::Size || kind==UiKind::Dimension;
            double v=dimension?(i<lua_gettop(L)?lua_tonumber(L,i+1):0.):
                fn=="fromHSV"?luaL_checknumber(L,i+1):luaL_optnumber(L,i+1,0);
            if(!dimension && !std::isfinite(v) && (kind!=UiKind::Color || fn=="fromHSV")) luaL_error(L,"expected finite UI component");
            args+=(i?", ":"")+numberText(v);
            x.v[i]=v;
        }
        if(fn=="fromRGB") for(int i=0;i<3;++i) x.v[i]=float(x.v[i])/255.f;
        if(fn=="fromHSV") x=rgbFromHSV(x.v[0],x.v[1],x.v[2]);
        if(fn=="fromScale") x={kind,{x.v[0],0,x.v[1],0}};
        if(fn=="fromOffset") x={kind,{0,x.v[0],0,x.v[1]}};
    }
    auto name=fresh(s,kind==UiKind::PathPoint?"point":kind==UiKind::Rect?"rect":kind==UiKind::Range?"range":kind==UiKind::Color?"color":kind==UiKind::Dimension?"dimension":"size");
    emit(L,"call","local "+name+" = "+uiName(kind)+"."+string(fn)+"("+args+")",-1,originMeta(inputs));
    s.valueNames.push_back(name);
    s.valueOrigins[int(s.valueNames.size())]=s.events;
    return pushUI(L,x,int(s.valueNames.size()));
}
int uiHSV(lua_State* L){
    auto x=checkedUI(L,1);
    if(x.kind!=UiKind::Color) luaL_error(L,"expected Color3");
    auto channel=[&](int i){return std::clamp(float(x.v[i]),0.f,1.f);};
    float r=channel(0),g=channel(1),b=channel(2);
    // Match ordered comparisons even on implementations that vectorize
    // initializer_list min/max. An unordered first component propagates.
    float hi=r,lo=r;
    if(g>hi)hi=g;
    if(b>hi)hi=b;
    if(g<lo)lo=g;
    if(b<lo)lo=b;
    float range=hi-lo;
    float h=0;
    if(range!=0){
        // Choose the sector by the lowest channel. Green wins the red seam.
        h=lo==r ? 3-(g-b)/range : lo==g ? 5-(b-r)/range : 1-(r-g)/range;
        h/=6;
    }
    lua_pushnumber(L,h);
    lua_pushnumber(L,hi==0?0:range/hi);
    lua_pushnumber(L,hi);
    return 3;
}
int uiHex(lua_State* L){
    auto x=checkedUI(L,1);
    if(x.kind!=UiKind::Color) luaL_error(L,"expected Color3");
    char result[7]{};
    for(int i=0;i<3;++i) {
        if(std::isnan(x.v[i])) engineError(L,"Unable to convert color to valid hex code");
        auto n=unsigned(std::round(std::clamp(float(x.v[i]),0.f,1.f)*255.f));
        std::snprintf(result+2*i,3,"%02x",n);
    }
    lua_pushstring(L,result);
    return 1;
}
// Track bounded expressions using the same producer IDs as vector math.
// Never keep a reference to the guest or re-evaluate a method for display.
void logUiCalculation(lua_State* L,const string& expr,const string& result,const Sources& inputs){
    ++session(L).scalarTotal;
    emit(L,"calculation",expr,-1,",\"scalar_result\":"+quote(result,true)+originMeta(inputs));
}
int derivedUI(lua_State* L,UiValue result,const char* operation){
    auto& s=session(L);
    if(s.expressionBytes>=MiB)return pushUI(L,result);
    std::set<int> inputs;
    auto part=[&](int i){
        auto u=uiValue(L,i);
        s.collectValue(u->nameIndex,inputs);
        return uiText(s,*u);
    };
    string text=part(1);
    if(*operation=='~')text="(-"+text+")";
    else if(*operation=='.')text+=operation;
    else if(*operation==':')text+=string(operation)+"("+part(2)+", "+numberText(lua_tonumber(L,3))+")";
    else text="("+text+" "+operation+" "+part(2)+")";
    if(text.size()>192 || inputs.size()>8)return pushUI(L,result);
    s.expressionBytes+=text.size()+128+48*inputs.size();
    s.valueNames.push_back(std::move(text));
    int id=int(s.valueNames.size());
    s.derivedInputs.emplace(id,std::move(inputs));
    pushUI(L,result,id);
    // Read back the stored value after conversion to float scale and integer pixels.
    if(*operation!='.' && sampleCalculation(L,string(uiName(result.kind))+operation)){
        auto stored=checkedUI(L,-1);
        stored.nameIndex=0;
        logUiCalculation(L,s.valueNames.at(id-1),uiText(s,stored),s.derivedInputs.at(id));
    }
    return 1;
}
int interpolateUI(lua_State* L,UiKind receiver) {
    auto x=checkedUI(L,1), y=checkedUI(L,2);
    double t=luaL_checknumber(L,3);
    if(x.kind!=receiver || x.kind!=y.kind || (x.kind!=UiKind::Color && x.kind!=UiKind::Size)) luaL_error(L,"incompatible interpolation");
    for(int i=0;i<components(x);++i){
        x.v[i]=float(x.v[i])+(float(y.v[i])-float(x.v[i]))*float(t);
        if(x.kind==UiKind::Size && i%2) x.v[i]=std::round(x.v[i]);
    }
    return derivedUI(L,x,":Lerp");
}
int uiLerp(lua_State* L){
    return interpolateUI(L,UiKind(lua_tointeger(L,lua_upvalueindex(2))));
}
int uiMethod(lua_State* L){
    const char* atom=lua_namecallatom(L,nullptr);
    string_view key=atom?atom:"";
    auto kind=checkedUI(L,1).kind;
    if(key=="Lerp" || key=="lerp")return interpolateUI(L,kind);
    if(kind==UiKind::Color && key=="ToHSV")return uiHSV(L);
    if(kind==UiKind::Color && key=="ToHex")return uiHex(L);
    luaL_error(L,"unsupported %s method",uiName(kind));
}
int pointField(string_view key){
    return key=="Position"?0:key=="LeftTangent"?4:key=="RightTangent"?8:-1;
}
int pointWrite(lua_State* L){
    auto point=uiValue(L,1);
    if(!point || point->kind!=UiKind::PathPoint || lua_type(L,2)!=LUA_TSTRING)
        luaL_error(L,"expected a Path2DControlPoint field");
    auto key=bytes(L,2);
    int offset=pointField(key);
    if(offset<0)luaL_error(L,"%s is not a valid member of Path2DControlPoint",lua_tostring(L,2));
    auto value=uiValue(L,3);
    if(!value || value->kind!=UiKind::Size)luaL_typeerror(L,3,"UDim2");
    auto& s=session(L);
    // A point obtained from an array is an independent mutable copy.
    if(!point->nameIndex){
        string name=fresh(s,"point");
        emit(L,"call","local "+name+" = "+uiText(s,*point));
        s.valueNames.push_back(name);
        point->nameIndex=int(s.valueNames.size());
        s.valueOrigins[point->nameIndex]=s.events;
    }
    std::copy_n(value->v,4,point->v+offset);
    Sources inputs;
    s.collectValue(point->nameIndex,inputs);
    s.collectValue(value->nameIndex,inputs);
    emit(L,"write",uiText(s,*point)+"."+string(key)+" = "+uiText(s,*value),-1,originMeta(inputs));
    s.valueOrigins[point->nameIndex]=s.events;
    return 0;
}
constexpr const char* physicalFields[]={"Density","Friction","Elasticity","FrictionWeight","ElasticityWeight","AcousticAbsorption"};
int uiIndex(lua_State* L) {
    auto x=checkedUI(L,1);
    if(lua_type(L,2)!=LUA_TSTRING) luaL_error(L,"expected a field name");
    auto key=bytes(L,2);
    if(x.kind==UiKind::Physical){
        for(int i=0;i<6;i++)if(key==physicalFields[i]){lua_pushnumber(L,x.v[i]);return 1;}
        luaL_error(L,"unknown PhysicalProperties field");
    }
    if(x.kind==UiKind::Brick){
        const auto& c=swatch(L,x.v[0]);
        if(key=="Name") lua_pushstring(L,c.name);
        else if(key=="Number") lua_pushinteger(L,c.number);
        else if(key=="Color") return pushUI(L,{UiKind::Color,{c.r*(1.f/255.f),c.g*(1.f/255.f),c.b*(1.f/255.f)}});
        else if(key=="r") lua_pushnumber(L,c.r*(1.f/255.f));
        else if(key=="g") lua_pushnumber(L,c.g*(1.f/255.f));
        else if(key=="b") lua_pushnumber(L,c.b*(1.f/255.f));
        else luaL_error(L,"unsupported BrickColor field");
    }else if(x.kind==UiKind::PathPoint){
        int offset=pointField(key);
        if(offset<0)luaL_error(L,"%s is not a valid member of Path2DControlPoint",lua_tostring(L,2));
        UiValue size{UiKind::Size};
        std::copy_n(x.v+offset,4,size.v);
        return derivedUI(L,size,offset==0?".Position":offset==4?".LeftTangent":".RightTangent");
    }else if(x.kind==UiKind::Rect){
        if(key=="Min" || key=="Max"){
            int i=key=="Min"?0:2;
            pushVec(L,{2,{float(x.v[i]),float(x.v[i+1]),0}});
        }else if(key=="Width")lua_pushnumber(L,x.v[2]-x.v[0]);
        else if(key=="Height")lua_pushnumber(L,x.v[3]-x.v[1]);
        else luaL_error(L,"unsupported Rect field");
    }else if(x.kind==UiKind::Range){
        if(key=="Min") lua_pushnumber(L,x.v[0]);
        else if(key=="Max") lua_pushnumber(L,x.v[1]);
        else luaL_error(L,"unsupported NumberRange field");
    }else if((key=="Lerp" || key=="lerp") && x.kind!=UiKind::Dimension)
        return valueMethod(L,x.kind==UiKind::Color?"Color3.new()":"UDim2.new()","Lerp",uiLerp,int(x.kind));
    else if(x.kind==UiKind::Color){
        if(key=="ToHSV") return valueMethod(L,"Color3.new()","ToHSV",uiHSV,int(x.kind));
        else if(key=="ToHex") return valueMethod(L,"Color3.new()","ToHex",uiHex,int(x.kind));
        else if(key=="R"||key=="r") lua_pushnumber(L,x.v[0]);
        else if(key=="G"||key=="g") lua_pushnumber(L,x.v[1]);
        else if(key=="B"||key=="b") lua_pushnumber(L,x.v[2]);
        else engineError(L,"%s is not a valid member of Color3",string(key.substr(0,256)).c_str());
    }else if(x.kind==UiKind::Dimension){
        if(key=="Scale") lua_pushnumber(L,x.v[0]);
        else if(key=="Offset") lua_pushnumber(L,x.v[1]);
        else luaL_error(L,"unsupported UDim field");
        if(sampleCalculation(L,key)){
            auto& s=session(L);
            Sources inputs;
            s.collectValue(x.nameIndex,inputs);
            auto expr=uiText(s,x)+"."+string(key);
            logUiCalculation(L,expr,numberText(lua_tonumber(L,-1)),inputs);
            rememberResult(L,expr);
        }
    }else if(key=="X"||key=="Width") return derivedUI(L,{UiKind::Dimension,{x.v[0],x.v[1]}},".X");
    else if(key=="Y"||key=="Height") return derivedUI(L,{UiKind::Dimension,{x.v[2],x.v[3]}},".Y");
    else luaL_error(L,"unsupported UDim2 field");
    return 1;
}
bool sameUI(const UiValue* x,const UiValue* y){
    return x && y && x->kind==y->kind && std::equal(x->v,x->v+components(*x),y->v);
}
int uiEqual(lua_State* L){
    auto x=uiValue(L,1),y=uiValue(L,2);
    bool equal=sameUI(x,y);
    if(x && y && (x->kind==UiKind::Dimension || x->kind==UiKind::Size) && x->kind==y->kind &&
       sampleCalculation(L,x->kind==UiKind::Dimension?"UDim.eq":"UDim2.eq")){
        auto& s=session(L);
        Sources inputs;
        s.collectValue(x->nameIndex,inputs);
        s.collectValue(y->nameIndex,inputs);
        logUiCalculation(L,uiText(s,*x)+" == "+uiText(s,*y),equal?"true":"false",inputs);
    }
    lua_pushboolean(L,equal);
    return 1;
}
// Arithmetic wraps signed 32-bit offsets. The sum of two signed
// offsets fits exactly in double, including the overflowing cases.
double wrappedOffset(double v){
    if(v>INT32_MAX)return v-4294967296.;
    if(v<INT32_MIN)return v+4294967296.;
    return v;
}
int uiNegate(lua_State* L){
    auto x=checkedUI(L,1);
    if(x.kind!=UiKind::Size && x.kind!=UiKind::Dimension)luaL_error(L,"expected UDim or UDim2");
    for(int i=0;i<components(x);i+=2){
        x.v[i]=-x.v[i];
        x.v[i+1]=wrappedOffset(-x.v[i+1]);
    }
    return derivedUI(L,x,"~");
}
template<int sign> int uiArithmetic(lua_State* L){
    auto x=checkedUI(L,1),y=checkedUI(L,2);
    if(x.kind!=y.kind || x.kind==UiKind::Physical || x.kind==UiKind::Color || x.kind==UiKind::Range || x.kind==UiKind::Rect || x.kind==UiKind::PathPoint || x.kind==UiKind::Brick) luaL_error(L,"incompatible UI operands");
    for(int i=0;i<components(x);i+=2){
        x.v[i]+=sign*y.v[i];
        x.v[i+1]=wrappedOffset(x.v[i+1]+sign*y.v[i+1]);
    }
    return derivedUI(L,x,sign==1?"+":"-");
}
string uiDisplayFloat(double v){
    if(std::isnan(v))return std::signbit(v)?"-nan(ind)":"nan";
    char text[48];
    std::snprintf(text,sizeof text,"%g",v);
    return text;
}
string spatialFloat(float x);
int uiString(lua_State* L) {
    auto x=checkedUI(L,1);
    if(x.kind==UiKind::Color){
        string text=uiDisplayFloat(x.v[0])+", "+uiDisplayFloat(x.v[1])+", "+uiDisplayFloat(x.v[2]);
        lua_pushlstring(L,text.data(),text.size());
        return 1;
    }
    if(x.kind==UiKind::Range){
        string text=uiDisplayFloat(x.v[0])+" "+uiDisplayFloat(x.v[1])+" ";
        lua_pushlstring(L,text.data(),text.size());
        return 1;
    }
    if(x.kind==UiKind::Brick){lua_pushstring(L,swatch(L,x.v[0]).name);return 1;}
    auto dimension=[&](int i){return spatialFloat(float(x.v[i]))+", "+std::to_string(int32_t(x.v[i+1]));};
    auto s=x.kind==UiKind::Size?"{"+dimension(0)+"}, {"+dimension(2)+"}":
        x.kind==UiKind::Dimension?dimension(0):uiNumbers(x);
    lua_pushlstring(L,s.data(),s.size());
    return 1;
}
void prepareUiValueType(lua_State* L,const char* name,bool hasMethods){
    luaL_newmetatable(L,name);
    if(hasMethods)bindValueSlot(L,"__namecall",uiMethod);
    for(auto [name,func]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",uiIndex},{"__eq",uiEqual},{"__tostring",uiString},
        {"__unm",uiNegate},{"__add",uiArithmetic<1>},{"__sub",uiArithmetic<-1>}}){
        bindValueSlot(L,name,func);
    }
    lua_pushliteral(L,"The metatable is locked");
    lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);
    lua_pop(L,1);
}
void prepareUI(lua_State* L){
    prepareUiValueType(L,"KarityUI",false);
    prepareUiValueType(L,"KarityInterpolableUI",true);
    luaL_newmetatable(L,"KarityPoint");
    for(auto [name,func]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
        {"__index",uiIndex},{"__newindex",pointWrite},{"__eq",uiEqual},{"__tostring",uiString}}){
        bindValueSlot(L,name,func);
    }
    lua_pushliteral(L,"The metatable is locked");
    lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);
    lua_pop(L,1);
    for(auto kind:{UiKind::Color,UiKind::Dimension,UiKind::Size,UiKind::Range,UiKind::Rect,UiKind::PathPoint,UiKind::Brick}){
        lua_newtable(L);
        auto add=[&](const char* name){
            lua_pushinteger(L,int(kind));
            lua_pushstring(L,name);
            lua_pushcclosure(L,constructUI,name,2);
            lua_setfield(L,-2,name);
        };
        add("new");
        if(kind==UiKind::Brick){ add("New"); add("palette"); add("random"); add("Random"); for(const auto& c:swatches) if(c.factory) add(c.factory); }
        if(kind==UiKind::Color){
            add("fromRGB"); add("fromHSV"); add("fromHex");
            lua_pushcfunction(L,uiHSV,"toHSV");
            lua_setfield(L,-2,"toHSV");
        }else if(kind==UiKind::Size){
            add("fromScale"); add("fromOffset");
        }
        lua_setreadonly(L,-1,true);
        lua_setglobal(L,uiName(kind));
    }
}
