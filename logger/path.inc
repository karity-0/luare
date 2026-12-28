// Evaluate curves in parent pixel space. Arc lengths integrate speed
// over bounded intervals. Bounds use the analytic extrema of the cubic centerline.
constexpr int pathMax=100;
bool pathMethod(string_view m){
    for(auto name:{"GetControlPoint","GetControlPoints","GetMaxControlPoints","SetControlPoints",
                   "InsertControlPoint","UpdateControlPoint","RemoveControlPoint","GetBoundingRect",
                   "GetLength","GetPositionOnCurve","GetTangentOnCurve",
                   "GetPositionOnCurveArcLength","GetTangentOnCurveArcLength"})
        if(m==name)return true;
    return false;
}
bool sampledPathMethod(string_view method){
    return method=="GetLength" || method=="GetBoundingRect" ||
           method=="GetTangentOnCurveArcLength" || method=="GetPositionOnCurveArcLength";
}
PathData pathPoint(lua_State* L,int index){
    auto x=checkedUI(L,index);
    if(x.kind!=UiKind::PathPoint)luaL_error(L,"expected Path2DControlPoint");
    PathData out{};
    std::copy_n(x.v,12,out.begin());
    return out;
}
UiValue pathValue(const PathData& point){
    UiValue x{UiKind::PathPoint};
    std::copy_n(point.begin(),12,x.v);
    return x;
}
void pathBudget(lua_State* L,int cost){
    auto& s=session(L);
    if((s.pathWork+=cost)>1000000)stop(s,"path sampling budget",L);
}
// Studio rounds the two screen-space edges before taking their extent.
struct PathRect {
    float origin[2],size[2];
    explicit PathRect(const GuiBox& box){
        for(int i=0;i<2;++i){
            float start=float(box.pos[i]),end=start+float(box.size[i]);
            origin[i]=std::min(start,end);
            size[i]=std::abs(end-start);
        }
    }
};
struct PathGeometry {
    const LocalPath& path;
    PathRect box;
    int count;
};
// GetLength uses a midpoint chord test. A collinear reversal may
// deliberately measure as a single chord. Keep arc lookup independent.
using PathPixel=std::array<double,2>;
// Resolve each control point before subdivision. Rounding a sampled
// scale to pixels instead loses the original pixel-space tangent.
struct PixelCurve {
    PathPixel p,q,s,r;
    bool left=false,right=false;
    PixelCurve(const PathGeometry& g,int i){
        auto pixel=[&](const PathData& point,int offset){
            PathPixel v{};
            for(int j=0;j<2;j++){
                int n=offset+j*2;
                // The size already reflects UIScale. Path offsets and
                // handle offsets are absolute pixels in that rectangle.
                float coord=float(point[n])*g.box.size[j]+float(point[n+1]);
                v[j]=offset?coord:coord+g.box.origin[j];
            }
            return v;
        };
        const auto& a=g.path.points[i];
        const auto& b=g.path.points[(i+1)%g.path.points.size()];
        p=pixel(a,0);r=pixel(b,0);
        q=pixel(a,8);s=pixel(b,4);
        for(int j=0;j<2;j++){
            left|=q[j]!=0;right|=s[j]!=0;
            q[j]=float(q[j]+p[j]);s[j]=float(s[j]+r[j]);
        }
    }
    struct Polynomial {float start,a,b,c;};
    Polynomial polynomial(int i) const{
        float start=p[i],end=r[i],a=0,b=0,c=end-start;
        if(left && right){
            float first=q[i],second=s[i];
            a=3*(first-second)+end-start;
            b=3*(start+second)-6*first;
            c=3*(first-start);
        }else if(left || right){
            float control=left?q[i]:s[i];
            b=start-2*control+end;
            c=2*(control-start);
        }
        return {start,a,b,c};
    }
    // Parametric tangents are pixel derivatives per local segment.
    // Evaluate in float with Horner's rule, including intermediate rounding.
    enum class Position { Absolute, Relative, LastChord };
    PathPixel sample(float t,bool derivative,bool integration=false,Position mode=Position::Absolute) const{
        PathPixel out{};
        for(int i=0;i<2;i++){
            auto [start,a,b,c]=polynomial(i);
            // Arc integration rounds the derivative coefficient first.
            if(derivative)out[i]=((integration?3*a*t:a*(3*t))+2*b)*t+c;
            // The last chord folds the two lower coefficients first.
            else if(mode==Position::LastChord)out[i]=a+(b+c);
            else out[i]=((a*t+b)*t+c)*t+(mode==Position::Relative?0.f:start);
        }
        return out;
    }
    // The length subdivision uses displacement, omitting the constant
    // polynomial term before rounding. Translating the path must not add
    // cancellation error to the individual chords.
    PathPixel displacement(float t) const{
        return sample(t,false,false,Position::Relative);
    }
    PathPixel endpoint() const{
        return sample(1,false,false,Position::LastChord);
    }
};
float pathLength(lua_State* L,const PixelCurve& g,float lo,float hi,
                  PathPixel a,PathPixel b,int depth=0){
    // Large pixel coordinates can exhaust float precision before the chord test.
    // Bound subdivisions separately from control point copies and quadrature.
    auto& state=session(L);
    if(++state.pathSubdivisions>16*1024*1024)stop(state,"path sampling budget",L);
    auto distance=[](PathPixel x,PathPixel y){
        float dx=float(x[0])-float(y[0]),dy=float(x[1])-float(y[1]);
        float squared=dx*dx+dy*dy;
        return std::isfinite(squared)?std::sqrt(squared):std::hypot(dx,dy);
    };
    if(!g.left && !g.right)return distance(a,b);
    float mid=(lo+hi)*.5f;
    auto c=g.displacement(mid);
    float split=distance(a,c)+distance(c,b);
    // Stop when the parameter interval no longer has a distinct float midpoint.
    if(depth>=32 || mid==lo || mid==hi || !(split-distance(a,b)>1e-5f))return split;
    return pathLength(L,g,lo,mid,a,c,depth+1)
          +pathLength(L,g,mid,hi,c,b,depth+1);
}
// Invert a distance within one segment. The distance requested by the
// caller uses GetLength's rounded chord sum, not the integral of speed.
float bracketArcParameter(lua_State* L,const PixelCurve& curve,float target,float length){
    if(!(length>0 && target>0))return 0;
    if(!curve.left && !curve.right)return std::min(1.f,target/length);
    auto speed=[&](double t){
        auto v=curve.sample(float(t),true,true);
        return std::hypot(v[0],v[1]);
    };
    auto integrate=[&](double from,double to){
        double h=(to-from)*.5,m=(to+from)*.5,r=h*std::sqrt(.6);
        return h*(5*(speed(m-r)+speed(m+r))+8*speed(m))/9;
    };
    // Bracket first. Bisection inside the bracket also handles stationary
    // control points, where dividing by speed would be unstable.
    constexpr int bins=32,iterations=20;
    pathBudget(L,3*(bins+iterations));
    double total=0;
    for(int i=0;i<bins;i++){
        double start=double(i)/bins,end=double(i+1)/bins;
        double next=total+integrate(start,end);
        if(next>=target){
            double lo=start,hi=end;
            for(int k=0;k<iterations;k++){
                double mid=(lo+hi)*.5;
                if(total+integrate(start,mid)<target)lo=mid;
                else hi=mid;
            }
            return float((lo+hi)*.5);
        }
        total=next;
    }
    return 1;
}
// Integrate du/ds = 1 / |P'(u)| from zero to the requested distance.
// Keep the per-stage float rounding and the final endpoint residual.
float arcParameter(lua_State* L,const PixelCurve& curve,float target,float length){
    if(!(length>0 && target>0))return 0;
    if(!curve.left && !curve.right)return std::min(1.f,target/length);
    constexpr int steps=32;
    pathBudget(L,4*steps);
    float h=target/steps,u=0;
    auto advance=[&](float at){
        auto d=curve.sample(at,true,true);
        float x=d[0],y=d[1],speed=std::sqrt(x*x+y*y);
        if(!(speed>0 && std::isfinite(speed)))return std::numeric_limits<float>::quiet_NaN();
        return h/speed;
    };
    for(int i=0;i<steps;i++){
        float a=advance(u),b=advance(u+a*.5f);
        float c=advance(u+b*.5f),d=advance(u+c);
        u+=(a+2*(b+c)+d)*(1.f/6);
        // Studio keeps finite RK overshoot, including near a stationary point.
        if(!std::isfinite(u))
            return bracketArcParameter(L,curve,target,length);
    }
    return u;
}
UiValue pathBounds(const PathGeometry& g,double thickness){
    if(g.count==0){
        constexpr float limit=std::numeric_limits<float>::max();
        return {UiKind::Rect,{-limit,-limit,limit,limit}};
    }
    auto lo=PixelCurve(g,0).p,hi=lo;
    for(int segment=0;segment<g.count;segment++){
        PixelCurve curve(g,segment);
        auto p=curve.p,q=curve.r;
        for(int axis=0;axis<2;++axis){
            auto include=[&](double value){
                lo[axis]=std::min(lo[axis],value);
                hi[axis]=std::max(hi[axis],value);
            };
            // Bounds are evaluated in Bernstein form after converting
            // back from the same rounded coefficients used by sample().
            include(p[axis]);
            if(!curve.left && !curve.right){
                include(q[axis]);
                continue;
            }
            auto [start,a,b,c]=curve.polynomial(axis);
            if(curve.left!=curve.right){
                float mid=start+c*.5f;
                float end=(2*mid-start)+b;
                include(end);
                float denom=start-2*mid+end;
                if(denom!=0){
                    float t=(start-mid)/denom,u=1-t;
                    if(t>0 && t<1)include((start*u+(2*mid)*t)*u+end*(t*t));
                }
                continue;
            }
            constexpr float third=1.f/3;
            float first=start+c*third;
            float second=2*first-start+b*third;
            float end=start+3*(second-first)+a;
            include(end);
            // Derivative divided by three: A*t^2 + 2*B*t + C.
            float A=-start+3*first-3*second+end;
            float B=start-2*first+second,C=first-start;
            auto root=[&,origin=start](float t){
                if(!(t>0 && t<1))return;
                float u=1-t,uu=u*u;
                include(origin*(uu*u)+t*((3*first)*uu+t*((3*second)*u+end*t)));
            };
            // For a zero cubic coefficient Studio keeps only the
            // endpoints on that axis, even when B is nonzero.
            if(A!=0){
                float disc=B*B-A*C;
                if(disc>=0){
                    float d=std::sqrt(disc);
                    root((-B+d)/A);
                    root((-B-d)/A);
                }
            }
        }
    }
    float pad=thickness>0 ? (float(thickness)+1.f)*0.5f : 0.f;
    return {UiKind::Rect,{float(lo[0]-pad),float(lo[1]-pad),float(hi[0]+pad),float(hi[1]+pad)}};
}
int pathCall(lua_State* L,int id,string_view method,const string& call){
    auto& s=session(L);
    auto& path=s.paths.at(id);
    auto& points=path.points;
    int count=int(points.size());
    auto changed=[&](){
        path.geometryParent=0;
        path.length=-1;
        auto signal=s.pathSignals.find(id);
        if(signal==s.pathSignals.end()){emit(L,"call",call);return 0;}
        return queueNotification(L,id,signal->second,call);
    };
    if(method=="GetMaxControlPoints"){
        lua_pushinteger(L,pathMax);
        emit(L,"call",call);
        return 1;
    }
    if(method=="GetControlPoints"){
        pathBudget(L,count);
        lua_createtable(L,count,0);
        for(int i=0;i<count;i++){
            pushUI(L,pathValue(points[i]));
            lua_rawseti(L,-2,i+1);
        }
        resultTable(L,id,call,"points");
        return 1;
    }
    if(method=="SetControlPoints"){
        if(lua_isnoneornil(L,2))luaL_error(L,"Argument 1 missing or nil");
        luaL_checktype(L,2,LUA_TTABLE);
        // A nonempty table without an array prefix is a dictionary.
        lua_rawgeti(L,2,1);
        bool empty=lua_isnil(L,-1);
        lua_pop(L,1);
        if(empty){
            lua_pushnil(L);
            if(lua_next(L,2))luaL_error(L,"Unable to cast Dictionary to Array");
        }
        int n=0;
        for(;n<=pathMax;++n){
            lua_rawgeti(L,2,n+1);
            bool done=lua_isnil(L,-1);
            lua_pop(L,1);
            if(done)break;
        }
        pathBudget(L,n);
        // Studio converts elements in order. A failed conversion retains
        // the accepted prefix without invalidating a cached length.
        points.clear();
        for(int i=1;i<=std::min(n,pathMax);i++){
            lua_rawgeti(L,2,i);
            auto item=uiValue(L,-1);
            if(!item || item->kind!=UiKind::PathPoint){
                path.selected=std::min(path.selected,std::max(1,int(points.size())));
                luaL_error(L,"Variant cast failed");
            }
            points.push_back(pathPoint(L,-1));
            lua_pop(L,1);
        }
        path.selected=std::min(path.selected,std::max(1,int(points.size())));
        if(n>pathMax){
            path.geometryParent=0;
            path.length=-1;
            luaL_error(L,"Path2D:SetControlPoints() only supports %d control points.",pathMax);
        }
        return changed();
    }
    if(method=="InsertControlPoint" || method=="UpdateControlPoint" || method=="RemoveControlPoint" || method=="GetControlPoint"){
        if(lua_isnoneornil(L,2))luaL_error(L,"Argument 1 missing or nil");
        double number=lua_isboolean(L,2)?double(lua_toboolean(L,2)):std::round(luaL_checknumber(L,2));
        int index=number>=INT32_MIN && number<=INT32_MAX?int(number):INT32_MIN;
        bool insert=method=="InsertControlPoint";
        if(insert || method=="UpdateControlPoint"){
            if(lua_isnoneornil(L,3))luaL_error(L,"Argument 2 missing or nil");
            auto item=uiValue(L,3);
            if(!item || item->kind!=UiKind::PathPoint)luaL_error(L,"expected Path2DControlPoint");
        }
        if(index<1 || index>count+int(insert))
            luaL_error(L,"Path2D:%s() at index %d access out of bounds",string(method).c_str(),index);
        if(insert && count>=pathMax)
            luaL_error(L,"Path2D:InsertControlPoint() only supports %d control points.",pathMax);
        if(insert || method=="UpdateControlPoint"){
            int parent=s.tree.at(id).parent;
            if(!parent || !s.classes.count(parent) || !isClass(s.classes.at(parent),"GuiBase2d"))
                luaL_error(L,"Attempting to use Path2D with invalid parent");
        }
        auto it=points.begin()+(index-1);
        if(method=="GetControlPoint")return pushUI(L,pathValue(*it),namedValue(L,call,"point"));
        pathBudget(L,count+1);
        if(insert)points.insert(it,pathPoint(L,3));
        else if(method=="RemoveControlPoint")points.erase(it);
        else *it=pathPoint(L,3);
        path.selected=std::min(path.selected,std::max(1,int(points.size())));
        return changed();
    }
    bool length=method=="GetLength",bounds=method=="GetBoundingRect";
    bool arc=method=="GetPositionOnCurveArcLength" || method=="GetTangentOnCurveArcLength";
    bool tangent=method=="GetTangentOnCurve" || method=="GetTangentOnCurveArcLength";
    if(!length && !bounds && count<2)luaL_error(L,"path requires at least two points");
    double t=length || bounds?0:luaL_checknumber(L,2);
    if(std::isnan(t))luaL_error(L,"curve parameter out of range");
    t=std::clamp(t,0.,1.);
    int parent=s.tree.at(id).parent;
    bool attached=parent && s.classes.count(parent) && isClass(s.classes.at(parent),"GuiBase2d");
    // Control points are resolved lazily. The pixel curve survives detachment,
    // while the conversion to relative units needs a live parent rectangle.
    if(attached && path.geometryParent!=parent){
        path.geometry=resolveGui(L,parent);
        path.geometryParent=parent;
        path.length=-1;
        s.observedBoxes[parent]=path.geometry;
    }else if(!path.geometryParent){
        luaL_error(L,"Attempting to use Path2D with invalid parent");
    }
    PathGeometry g{path,PathRect(path.geometry),std::max(0,count-1)+int(path.closed && count>=3)};
    double scaled=arc?t*g.count:float(t)*g.count;
    if((arc || length) && path.length<0){
        path.segmentLengths.resize(g.count);
        float total=0;
        for(int i=0;i<g.count;i++){
            PixelCurve curve(g,i);
            path.segmentLengths[i]=pathLength(L,curve,0,1,PathPixel{},curve.endpoint());
            total+=path.segmentLengths[i];
        }
        path.length=total;
    }
    if(bounds || length){
        if(length){
            lua_pushnumber(L,path.length);
            emit(L,"call",call+" -- approximate",-1,",\"approximate\":true"+scalarMeta(L));
            rememberResult(L,call,true);
            return 1;
        }
        pathBudget(L,g.count*6+1);
        lua_getref(L,object(L,1)->fields);
        lua_getfield(L,-1,"Thickness");
        double thickness=lua_tonumber(L,-1);
        lua_pop(L,2);
        return pushUI(L,pathBounds(g,thickness),namedValue(L,call,"bounds"));
    }
    int segment=std::clamp(int(scaled),0,g.count-1);
    float u=float(scaled-segment);
    if(arc){
        pathBudget(L,g.count);
        const auto& lengths=path.segmentLengths;
        float remaining=float(t)*path.length;
        segment=0;
        while(segment+1<g.count && remaining>=lengths[segment]){
            remaining-=lengths[segment++];
        }
        // A rounded overshoot wraps even on an open path. Exact equality
        // retains the final segment and its incoming tangent.
        if(remaining>lengths[segment]){
            segment=0;
            u=0;
        }else u=arcParameter(L,PixelCurve(g,segment),remaining,lengths[segment]);
    }
    auto value=PixelCurve(g,segment).sample(u,tangent);
    if(tangent){
        Vec v{2,{float(value[0]),float(value[1])}};
        pushVec(L,v,namedValue(L,call,"tangent",0,{},R"(,"scalar_result":)"+quote(vectorText(v),true)));
        return 1;
    }
    UiValue p{UiKind::Size,{}};
    auto rect=attached?PathRect(s.observedBoxes.at(parent)):g.box;
    // A path uses the extent of the parent rectangle, including when
    // the GUI reports a negative signed size. Tiny areas use offsets.
    float width=rect.size[0],height=rect.size[1];
    if(!attached || width*height<=1e-5f){
        p.v[1]=std::trunc(value[0]);
        p.v[3]=std::trunc(value[1]);
    }else{
        p.v[0]=(float(value[0])-rect.origin[0])/width;
        p.v[2]=(float(value[1])-rect.origin[1])/height;
    }
    return pushUI(L,p,namedValue(L,call,"point",0,{},R"(,"scalar_result":)"+quote(uiText(s,p),true)));
}
