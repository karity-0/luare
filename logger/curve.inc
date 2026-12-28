float curveNumber(lua_State* L,int i){
    float x=float(luaL_checknumber(L,i));
    if(!std::isfinite(x))luaL_error(L,"nonfinite curve input");
    return x;
}
int interpolation(lua_State* L,int i){
    auto e=enumHandle(L,i);
    if(!e || e->group<0 || e->item<0 || typesDB[e->group].name!="KeyInterpolationMode")
        luaL_error(L,"expected KeyInterpolationMode");
    return e->item;
}
void pushKey(lua_State* L,CurveKey key,const string& expr){
    auto& s=session(L);
    auto name=fresh(s,"keyframe");
    emit(L,"call","local "+name+" = "+expr);
    s.valueNames.push_back(name);
    key.name=int(s.valueNames.size());
    s.valueOrigins[key.name]=s.events;
    *static_cast<CurveKey*>(lua_newuserdatatagged(L,sizeof(CurveKey),47))=key;
    luaL_getmetatable(L,"CurveKey");lua_setmetatable(L,-2);
}
int curveNew(lua_State* L){
    float t=curveNumber(L,1),v=curveNumber(L,2);
    int mode;
    if(lua_isnoneornil(L,3)){
        pushDefaultEnum(L,"KeyInterpolationMode","Cubic");
        mode=interpolation(L,-1);
        lua_pop(L,1);
    }else mode=interpolation(L,3);
    CurveKey k{t,v,mode};
    pushKey(L,k,"FloatCurveKey.new("+arguments(L,1)+")");
    return 1;
}
int curveKeyEqual(lua_State* L){
    auto a=curveKey(L,1),b=curveKey(L,2);
    lua_pushboolean(L,a && b && a->mode==b->mode && a->time==b->time && a->value==b->value &&
        a->hasLeft==b->hasLeft && a->hasRight==b->hasRight &&
        (!a->hasLeft || a->left==b->left) && (!a->hasRight || a->right==b->right));
    return 1;
}
int curveKeyText(lua_State* L){
    auto k=curveKey(L,1);
    if(!k)luaL_typeerror(L,1,"FloatCurveKey");
    auto number=[](float f){
        char buf[48];std::snprintf(buf,sizeof buf,"%.9g",double(f));return string(buf);
    };
    string out="{"+string(itemsDB[k->mode].name)+", "+number(k->time)+", "+number(k->value)+", "+
        (k->hasLeft?number(k->left):"nil")+", "+(k->hasRight?number(k->right):"nil")+"}";
    lua_pushlstring(L,out.data(),out.size());
    return 1;
}
int keyRead(lua_State* L){
    auto k=curveKey(L,1);
    auto field=bytes(L,2);
    if(field=="Time")lua_pushnumber(L,k->time);
    else if(field=="Value")lua_pushnumber(L,k->value);
    else if(field=="LeftTangent" || field=="RightTangent"){
        bool left=field=="LeftTangent";
        if(left?k->hasLeft:k->hasRight)lua_pushnumber(L,left?k->left:k->right);
        else lua_pushnil(L);
    }
    else if(field=="Interpolation")pushEnum(L,int(catalog(typesDB,"KeyInterpolationMode")-typesDB),k->mode);
    else luaL_error(L,"unknown FloatCurveKey field");
    return 1;
}
int keyWrite(lua_State* L){
    auto k=curveKey(L,1);
    auto field=bytes(L,2);
    if(field=="Time")k->time=curveNumber(L,3);
    else if(field=="Value")k->value=curveNumber(L,3);
    else if(field=="LeftTangent"){
        k->left=curveNumber(L,3);
        k->hasLeft=true;
    }else if(field=="RightTangent" && itemsDB[k->mode].name=="Cubic"){
        k->right=curveNumber(L,3);
        k->hasRight=true;
    }
    else if(field=="Interpolation"){
        k->mode=interpolation(L,3);
        if(itemsDB[k->mode].name!="Cubic"){
            k->right=0;
            k->hasRight=false;
        }
    }
    else luaL_error(L,"invalid FloatCurveKey assignment");
    emit(L,"write",show(L,1)+"."+string(field)+" = "+show(L,3));
    return 0;
}
// Keep ValueCurveKey payloads in a private weak-key table shared by the
// constructor and methods. The VM owns their lifetimes, including closures.
void copyCurvePayload(lua_State* L,int index,int& remaining,int depth=0){
    int source=lua_absindex(L,index);
    if(!lua_istable(L,source)){lua_pushvalue(L,source);return;}
    if(depth>=32)luaL_error(L,"nested or cyclic curve value");
    luaL_checkstack(L,6,"curve value");
    lua_newtable(L);
    int copy=lua_gettop(L);
    lua_pushnil(L);
    while(lua_next(L,source)){
        if(--remaining<0)luaL_error(L,"curve value too large");
        lua_pushvalue(L,-2);
        copyCurvePayload(L,-2,remaining,depth+1);
        lua_rawset(L,copy);
        lua_pop(L,1);
    }
}
void setCurvePayload(lua_State* L,int key,int value){
    if(lua_isnil(L,value))luaL_error(L,"ValueCurveKey requires a non-nil value");
    int remaining=65536;
    lua_pushvalue(L,key);
    copyCurvePayload(L,value,remaining);
    lua_rawset(L,lua_upvalueindex(1));
}
void getCurvePayload(lua_State* L,int key){
    lua_pushvalue(L,key);
    lua_rawget(L,lua_upvalueindex(1));
}
FrameQuat keyRotation(lua_State* L,int index){
    auto frame=engine(L,index);
    return frame && frame->kind==Frame?frameQuat(frame->r):FrameQuat{0,0,0,1};
}
Engine keyFrame(const VariantCurveKey& k){
    auto [x,y,z,w]=k.quaternion;
    Engine frame;
    frame.r=quaternionMatrix(x,y,z,w);
    return frame;
}
int variantKeyNew(lua_State* L){
    int argc=lua_gettop(L);
    if(argc<2 || argc>3)luaL_error(L,"expected time, value and optional interpolation");
    VariantCurveKey k;
    k.rotation=lua_toboolean(L,lua_upvalueindex(2));
    k.time=float(lua_tonumber(L,1));
    int group=int(catalog(typesDB,"KeyInterpolationMode")-typesDB);
    k.mode=argc==3?interpolation(L,3):itemIndex(group,k.rotation?"Cubic":"Constant");
    if(k.rotation){
        k.quaternion=keyRotation(L,2);
        k.left=k.right=0.f;
    }else if(lua_isnil(L,2))luaL_error(L,"ValueCurveKey requires a non-nil value");
    k.name=namedValue(L,string(k.type())+".new("+arguments(L,1)+")","keyframe");
    *static_cast<VariantCurveKey*>(lua_newuserdatatagged(L,sizeof k,53))=k;
    luaL_getmetatable(L,"KarityVariantCurveKey");lua_setmetatable(L,-2);
    if(!k.rotation)setCurvePayload(L,-1,2);
    return 1;
}
int variantKeyIndex(lua_State* L){
    const auto& k=*variantCurveKey(L,1);
    auto field=bytes(L,2);
    auto number=[&](std::optional<float> n){
        if(n)lua_pushnumber(L,*n);else lua_pushnil(L);
    };
    if(field=="Time")number(k.time);
    else if(field=="LeftTangent")number(k.left);
    else if(field=="RightTangent")number(k.right);
    else if(field=="Interpolation")pushEnum(L,int(catalog(typesDB,"KeyInterpolationMode")-typesDB),k.mode);
    else if(field=="Value"){
        if(k.rotation)return pushEngine(L,keyFrame(k),show(L,1)+".Value");
        getCurvePayload(L,1);
        if(lua_istable(L,-1)){
            int remaining=65536;
            copyCurvePayload(L,-1,remaining);
        }
    }else luaL_error(L,"unknown %s field",k.type());
    return 1;
}
int variantKeyWrite(lua_State* L){
    auto& k=*variantCurveKey(L,1);
    auto field=bytes(L,2);
    if(field=="Time"){
        float value=lua_isnumber(L,3)?float(lua_tonumber(L,3)):NAN;
        if(std::isnan(value))k.time.reset();else k.time=value;
    }else if(field=="Interpolation"){
        k.mode=interpolation(L,3);
        if(itemsDB[k.mode].name!="Cubic")k.right.reset();
    }else if(field=="Value"){
        if(k.rotation)k.quaternion=keyRotation(L,3);
        else setCurvePayload(L,1,3);
    }else if(field=="LeftTangent" || (field=="RightTangent" && itemsDB[k.mode].name=="Cubic")){
        auto& tangent=field=="LeftTangent"?k.left:k.right;
        // An invalid, non-nil tangent converts to a positive quiet NaN.
        // The sign of the platform NAN macro differs between toolchains.
        if(!lua_isnil(L,3))tangent=lua_isnumber(L,3)?float(lua_tonumber(L,3)):
            std::numeric_limits<float>::quiet_NaN();
        else if(k.rotation)tangent.reset();
    }else luaL_error(L,"invalid %s assignment",k.type());
    emit(L,"write",show(L,1)+"."+string(field)+" = "+show(L,3));
    return 0;
}
int variantKeyEqual(lua_State* L){
    auto a=variantCurveKey(L,1),b=variantCurveKey(L,2);
    bool same=a && b && a->rotation==b->rotation && a->mode==b->mode && a->time==b->time &&
        a->left==b->left && a->right==b->right;
    if(same && a->rotation)same=a->quaternion==b->quaternion;
    else if(same){
        getCurvePayload(L,1);
        getCurvePayload(L,2);
        // Avoid recursive comparisons when a key is itself stored as a value.
        same=variantCurveKey(L,-2)?lua_rawequal(L,-2,-1):lua_equal(L,-2,-1);
    }
    lua_pushboolean(L,same);
    return 1;
}
int variantKeyString(lua_State* L){
    const auto& k=*variantCurveKey(L,1);
    if(!k.rotation){lua_pushliteral(L,"");return 1;}
    auto tangent=[](std::optional<float> x){return x?spatialFloat(*x):string("nil");};
    string text="{"+string(itemsDB[k.mode].name)+", "+spatialFloat(k.time.value_or(NAN))+
        ", "+frameNumbers(keyFrame(k))+", "+tangent(k.left)+", "+tangent(k.right)+"}";
    lua_pushlstring(L,text.data(),text.size());
    return 1;
}
void prepareVariantCurveKeys(lua_State* L){
    lua_newtable(L);
    int values=lua_gettop(L);
    lua_newtable(L);
    lua_pushliteral(L,"k");lua_setfield(L,-2,"__mode");
    lua_setmetatable(L,values);
    luaL_newmetatable(L,"KarityVariantCurveKey");
    for(auto [key,fn]:std::initializer_list<std::pair<const char*,lua_CFunction>>{
            {"__index",variantKeyIndex},{"__newindex",variantKeyWrite},
            {"__eq",variantKeyEqual},{"__tostring",variantKeyString}}){
        lua_pushvalue(L,values);
        bindValueSlot(L,key,fn,1);
    }
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    for(bool rotation:{true,false}){
        lua_newtable(L);
        lua_pushvalue(L,values);
        lua_pushboolean(L,rotation);
        lua_pushcclosure(L,variantKeyNew,"new",2);lua_setfield(L,-2,"new");
        lua_setreadonly(L,-1,true);lua_setglobal(L,rotation?"RotationCurveKey":"ValueCurveKey");
    }
    lua_pop(L,1);
}
void prepareCurve(lua_State* L){
    prepareVariantCurveKeys(L);
    luaL_newmetatable(L,"CurveKey");
    bindValueSlot(L,"__index",keyRead);
    bindValueSlot(L,"__eq",curveKeyEqual);
    bindValueSlot(L,"__tostring",curveKeyText);
    lua_pushcfunction(L,keyWrite,"__newindex");lua_setfield(L,-2,"__newindex");
    lua_pushliteral(L,"The metatable is locked");lua_setfield(L,-2,"__metatable");
    lua_setreadonly(L,-1,true);lua_pop(L,1);
    lua_newtable(L);
    lua_pushcfunction(L,curveNew,"new");lua_setfield(L,-2,"new");
    lua_setreadonly(L,-1,true);lua_setglobal(L,"FloatCurveKey");
}
bool curveMethod(string_view name){
    return name=="GetValueAtTime" || name=="SetKeys" || name=="GetKeyAtIndex" ||
           name=="GetKeys" || name=="InsertKey" || name=="RemoveKeyAtIndex" || name=="GetKeyIndicesAtTime";
}
float sampleCurve(const std::vector<CurveKey>& keys,float t){
    auto it=std::upper_bound(keys.begin(),keys.end(),t,[](float t,const CurveKey& k){return t<k.time;});
    if(it==keys.begin())return it->value;
    auto& a=it[-1];
    if(it==keys.end() || t==a.time || itemsDB[a.mode].name=="Constant")return a.value;
    auto& b=*it;
    // Preserve single-precision evaluation for ordinary values. Two finite
    // endpoints can still have a difference outside the float range.
    auto evaluate=[&](auto start){
        using Real=decltype(start);
        Real dt=Real(b.time)-start,u=(Real(t)-start)/dt;
        if(itemsDB[a.mode].name=="Linear")return (Real(1)-u)*a.value+u*b.value;
        // Missing tangents follow adjacent segments without modifying the
        // key returned by GetKeys. An explicit zero suppresses this behavior.
        auto slope=[](const CurveKey& x,const CurveKey& y){
            return (Real(y.value)-x.value)/(Real(y.time)-x.time);
        };
        auto inferred=[&](const CurveKey& prev,const CurveKey& mid,const CurveKey& next,string_view adjacent){
            if(adjacent=="Constant")return Real(0);
            if(adjacent=="Linear")return &mid==&a?slope(prev,mid):slope(mid,next);
            if(mid.hasRight)return Real(mid.right);
            if(mid.hasLeft)return Real(mid.left);
            Real before=Real(mid.value)-prev.value,after=Real(next.value)-mid.value;
            if((before<=0 && after>=0) || (before>=0 && after<=0))return Real(0);
            // At a sharp change in height, limit the mean slope by the
            // smaller vertical span. The two time intervals may differ.
            Real weight=std::min(Real(.5),Real(2)*std::min(std::abs(before),std::abs(after))/std::abs(before+after));
            return (slope(prev,mid)+slope(mid,next))*weight;
        };
        Real right=a.right,left=b.left;
        if(!a.hasRight && it-keys.begin()>=2)
            right=inferred(it[-2],a,b,itemsDB[it[-2].mode].name);
        if(!b.hasLeft && it+1!=keys.end())
            left=inferred(a,b,it[1],itemsDB[b.mode].name);
        // Evaluate the cubic Hermite basis before weighting the endpoints.
        Real u2=u*u,u3=u2*u;
        return (2*u3-3*u2+1)*a.value + (u3-2*u2+u)*(right*dt) +
               (3*u2-2*u3)*b.value + (u3-u2)*(left*dt);
    };
    float value=evaluate(a.time);
    if(std::isfinite(value) && std::isfinite(b.time-a.time))return value;
    return float(evaluate(double(a.time)));
}
// RotationCurve and FloatCurve share the sorted key storage and Length signals.
// Studio returns a zero-based insertion offset for both types. RotationCurve
// GetKeyAtIndex uses a different offset, independent of the removal index.
// Quantize the stored copy, never the source key or query time.
float storedCurveTime(float t){
    return float(std::round(double(t)*2400.)/2400.);
}
CurveKey readStoredKey(lua_State* L,int idx,bool rotation){
    if(rotation){
        auto k=variantCurveKey(L,idx);
        if(!k || !k->rotation || !k->time || !std::isfinite(*k->time))luaL_error(L,"expected RotationCurveKey");
        CurveKey out{*k->time,0,k->mode};
        out.left=k->left.value_or(0);out.right=k->right.value_or(0);
        out.hasLeft=k->left.has_value();out.hasRight=k->right.has_value();
        out.rotation=k->quaternion;
        return out;
    }
    auto k=curveKey(L,idx);
    if(!k)luaL_error(L,"expected FloatCurveKey");
    return *k;
}
void pushStoredKey(lua_State* L,const CurveKey& key,const string& expr,bool rotation){
    if(!rotation){pushKey(L,key,expr);return;}
    VariantCurveKey out;
    out.time=key.time;out.mode=key.mode;out.rotation=true;out.quaternion=key.rotation;
    if(key.hasLeft)out.left=key.left;
    if(key.hasRight)out.right=key.right;
    out.name=namedValue(L,expr,"keyframe");
    *static_cast<VariantCurveKey*>(lua_newuserdatatagged(L,sizeof out,53))=out;
    luaL_getmetatable(L,"KarityVariantCurveKey");lua_setmetatable(L,-2);
}
Engine sampleRotation(const std::vector<CurveKey>& keys,float t){
    auto it=std::upper_bound(keys.begin(),keys.end(),t,[](float t,const CurveKey& k){return t<k.time;});
    const auto& a=it==keys.begin()?keys.front():it[-1];
    auto basis=[](const CurveKey& k){auto q=k.rotation;return quaternionMatrix(q[0],q[1],q[2],q[3]);};
    Engine result;
    result.r=basis(a);
    if(it==keys.begin() || it==keys.end() || t==a.time || itemsDB[a.mode].name=="Constant")return result;
    float dt=it->time-a.time,x=(t-a.time)/dt;
    if(itemsDB[a.mode].name=="Cubic"){
        float sq=x*x,cube=sq*x;
        x=(3*sq-2*cube)+(cube-2*sq+x)*a.right*dt+(cube-sq)*it->left*dt;
    }
    result.r=interpolateQuats(a.rotation,it->rotation,x,result.r);
    return result;
}
void localInstance(lua_State*,Object*);
bool axesMethod(string_view cls,string_view key){
    if(cls!="EulerRotationCurve" && cls!="Vector3Curve")return false;
    return key=="X" || key=="Y" || key=="Z" ||
        (cls=="EulerRotationCurve"?(key=="GetAnglesAtTime" || key=="GetRotationAtTime"):key=="GetValueAtTime");
}
int axesCall(lua_State* L,int id,string_view key,const string& call){
    auto& s=session(L);
    if(key.size()==1){
        auto child=namedChild(s,id,key);
        if(child && s.classes.at(child)=="FloatCurve"){
            lua_getref(L,s.tree.at(child).ref);
            emit(L,"call",call);
        }else{
            auto name=makeObject(L,{},"curve");
            auto obj=object(L,-1);
            instance(L,obj,"FloatCurve",1);
            localInstance(L,obj);
            s.curves.try_emplace(obj->id);
            s.tree.at(obj->id).name=string(key);
            lua_pushlstring(L,key.data(),key.size());property(L,obj,"Name",-1);lua_pop(L,1);
            emit(L,"call","local "+name+" = "+call);
        }
        return 1;
    }
    float t=curveNumber(L,2);
    V3 angles{};
    lua_createtable(L,3,0);
    for(int i=0;i<3;i++){
        auto p=s.curves.find(namedChild(s,id,string_view("XYZ").substr(i,1)));
        if(p==s.curves.end() || p->second.empty())continue;
        angles[i]=sampleCurve(p->second,t);
        lua_pushnumber(L,angles[i]);lua_rawseti(L,-2,i+1);
    }
    if(key=="GetRotationAtTime"){
        lua_pop(L,1);
        lua_getref(L,object(L,1)->fields);
        lua_getfield(L,-1,"RotationOrder");
        auto order=enumHandle(L,-1);
        Engine result;
        result.r=eulerBasis(angles,order && order->item>=0?string(itemsDB[order->item].name):"XYZ");
        lua_pop(L,2);
        return pushEngine(L,result,call);
    }
    resultTable(L,id,call,"components");
    return 1;
}
int curveCall(lua_State* L,int id,string_view method,const string& call){
    auto& s=session(L);
    bool rotation=s.classes.at(id)=="RotationCurve";
    auto& keys=s.curves[id];
    const int count=int(keys.size());
    auto charge=[&](int work){
        if((s.curveWork+=work)>65536)stop(s,"curve key budget",L);
    };
    auto lower=[&](float t){
        return std::lower_bound(keys.begin(),keys.end(),t,[](const CurveKey& k,float time){return k.time<time;});
    };
    if(method=="GetKeyIndicesAtTime"){
        float t=curveNumber(L,2);
        auto it=lower(t);
        int before=int(it-keys.begin());
        int after=std::min(count,before+1);
        if(it!=keys.end() && it->time==t)before=after;
        else if(count && !before)before=1;
        if(count>1){
            before=std::clamp(int(std::upper_bound(keys.begin(),keys.end(),t,
                [](float time,const CurveKey& k){return time<k.time;})-keys.begin()),1,count-1);
            after=before+1;
        }
        lua_createtable(L,2,0);
        lua_pushinteger(L,before);lua_rawseti(L,-2,1);
        lua_pushinteger(L,after);lua_rawseti(L,-2,2);
        resultTable(L,id,call,"indices");
        return 1;
    }else if(method=="GetKeys"){
        charge(count);
        // GetKeys returns independent mutable copies. Keep a reference to
        // each copy in the output even if its array slot is later overwritten.
        auto name=fresh(s,"keyframes");
        emit(L,"call","local "+name+" = "+call);
        lua_createtable(L,count,0);
        for(int i=0;i<count;++i){
            pushStoredKey(L,keys[i],name+"["+std::to_string(i+1)+"]",rotation);
            lua_rawseti(L,-2,i+1);
        }
        return 1;
    }else if(method=="InsertKey"){
        auto value=readStoredKey(L,2,rotation);
        value.time=storedCurveTime(value.time);
        auto k=&value;
        auto it=lower(k->time);
        int index=int(it-keys.begin())+1;
        bool added=it==keys.end() || it->time!=k->time;
        if(added && count>=4096)stop(s,"curve key budget",L);
        charge(added?count-index+2:1);
        if(added)keys.insert(it,*k);
        else *it=*k;
        lua_createtable(L,2,0);
        lua_pushboolean(L,added);lua_rawseti(L,-2,1);
        lua_pushinteger(L,index-1);lua_rawseti(L,-2,2);
        if(!added){
            resultTable(L,id,call,"insertion");
            return 1;
        }
    }else if(method=="RemoveKeyAtIndex"){
        int index=luaL_checkinteger(L,2),n=luaL_optinteger(L,3,1);
        if(index<1 || index>count || n<0)luaL_error(L,"invalid key range");
        int removed=std::min(n,count-index+1);
        if(removed){
            charge(count-index+1);
            keys.erase(keys.begin()+index-1,keys.begin()+(index-1+removed));
        }
        lua_pushinteger(L,removed);
    }else if(method=="SetKeys"){
        luaL_checktype(L,2,LUA_TTABLE);
        int n=lua_objlen(L,2);
        if(n>4096 || (s.curveWork+=n)>65536)stop(s,"curve key budget",L);
        if(rotation && n)engineError(L,"Variant cast failed");
        std::vector<CurveKey> pending;
        for(int i=1;i<=n;i++){
            lua_rawgeti(L,2,i);
            auto k=curveKey(L,-1);
            if(!k)luaL_error(L,"expected FloatCurveKey");
            pending.push_back(*k);
            pending.back().time=storedCurveTime(k->time);
            lua_pop(L,1);
        }
        std::stable_sort(pending.begin(),pending.end(),[](auto& a,auto& b){return a.time<b.time;});
        keys.clear();
        for(auto& k:pending){
            if(keys.empty() || keys.back().time!=k.time)keys.push_back(k);
        }
        lua_pushinteger(L,int(keys.size()));
    }else if(method=="GetKeyAtIndex"){
        int i=luaL_checkinteger(L,2);
        if(rotation){
            if(i<2 || i>count+1)engineError(L,"RotationCurve index is out of range");
            --i;
        }
        if(i<1 || i>int(keys.size()))luaL_error(L,"key index out of range");
        pushStoredKey(L,keys[i-1],call,rotation);
        return 1;
    }else{
        float t=curveNumber(L,2);
        if(keys.empty())lua_pushnil(L);
        else if(rotation)return pushEngine(L,sampleRotation(keys,t),call);
        else lua_pushnumber(L,sampleCurve(keys,t));
    }
    const int result=lua_gettop(L);
    auto publish=[&](const string& meta){
        // Property names may be on the stack above the original return value.
        lua_pushvalue(L,result);
        if(method=="InsertKey")resultTable(L,id,call,"insertion",0,meta);
        else{
            emit(L,"call",call,-1,scalarMeta(L)+meta);
            rememberResult(L,call,true);
        }
        lua_pop(L,1);
    };
    if(int(keys.size())!=count)publishProperties(L,id,{"Length"},false,0,0,publish);
    else publish({});
    return 1;
}
