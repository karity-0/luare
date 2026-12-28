// Offline editor defaults from the public Studio API. No assets are fetched.
namespace avatarEditor {
using localCatalog::RuleEntry;
using localCatalog::RuleType;
struct Scale {const char* key;float low,high,step;};
#include "editor_data.inc"
string_view base(string_view name){
    if(name.size()>5 && name.substr(name.size()-5)=="Async")name.remove_suffix(5);
    return name;
}
bool handles(string_view cls,string_view op){
    if(cls!="AvatarEditorService")return false;
    auto key=base(op);
    for(auto name:{"CheckApplyDefaultClothing","ConformToAvatarRules","GetAvatarRules","GetHeadShapes",
        "GetBatchItemDetails","GetInventory","GetOutfits","GetFavorite","GetItemDetails","GetOutfitDetails",
        "GetRecommendedAssets","GetRecommendedBundles","GetBundlesByAssetId","SearchCatalog"})
        if(key==name)return declaresMember(cls,op);
    return false;
}
int choice(lua_State* L,int i,const char* type){
    if(lua_istable(L,i) || object(L,i))
        engineError(L,"Unable to cast %s to %s",localData::castName(L,i),type);
    return deviceValues::item(L,i,type);
}
// Convert sRGB to CIELAB with D65 white, then compare using CIEDE2000.
V3 lab(const UiValue& color){
    auto linear=[](double x){
        x=std::clamp(x,0.,1.);
        return x<=.04045?x/12.92:std::pow((x+.055)/1.055,2.4);
    };
    auto f=[](double x){return x>216./24389?std::cbrt(x):(24389./27*x+16)/116;};
    double r=linear(color.v[0]),g=linear(color.v[1]),b=linear(color.v[2]);
    double x=f((.4124564*r+.3575761*g+.1804375*b)/.95047);
    double y=f(.2126729*r+.7151522*g+.072175*b);
    double z=f((.0193339*r+.119192*g+.9503041*b)/1.08883);
    return {116*y-16,500*(x-y),200*(y-z)};
}
double deltaE(V3 a,V3 b){
    constexpr double rad=3.14159265358979323846/180;
    auto ratio=[](double t){
        double p=std::pow(t/25,7);
        return std::sqrt(p/(p+1));
    };
    auto chroma=[](V3 c){return std::hypot(c[1],c[2]);};
    double k=1+.5*(1-ratio((chroma(a)+chroma(b))*.5));
    a[1]*=k;b[1]*=k;
    auto hue=[&](V3 x){
        if(!x[1] && !x[2])return 0.;
        double h=std::atan2(x[2],x[1])/rad;
        return h<0?h+360:h;
    };
    double h1=hue(a),h2=hue(b),h=(h1+h2)*.5,dh=h2-h1;
    double c1=chroma(a),c2=chroma(b),c=(c1+c2)*.5;
    if(c1*c2==0){dh=0;h=h1+h2;}
    else if(std::abs(dh)>180){h+=h<180?180:-180;dh+=dh>0?-360:360;}
    double t=1-.17*std::cos((h-30)*rad)+.24*std::cos(2*h*rad)+
        .32*std::cos((3*h+6)*rad)-.20*std::cos((4*h-63)*rad);
    double ll=std::pow((a[0]+b[0])*.5-50,2);
    double light=(b[0]-a[0])/(1+.015*ll/std::sqrt(20+ll));
    double saturation=(c2-c1)/(1+.045*c);
    double angle=2*std::sqrt(c1*c2)*std::sin(dh*.5*rad)/(1+.015*c*t);
    double rt=-2*ratio(c)*std::sin(60*rad*std::exp(-std::pow((h-275)/25,2)));
    return std::sqrt(light*light+saturation*saturation+angle*angle+rt*saturation*angle);
}
int dress(lua_State* L,bool conform,const string& call){
    auto& s=session(L);
    deviceValues::require(L,2);
    int original=clientPlayer::instanceArg(L,2);
    if(s.classes.at(original)!="HumanoidDescription")
        engineError(L,"Argument 1 is invalid: expected 'HumanoidDescription' instance type");
    if(!s.tree.at(original).archivable){
        if(conform)engineError(L,"ConformToAvatarRules unexpected error cloning humanoidDescription");
        engineError(L,"CheckApplyDefaultClothingAsync: HumanoidDescription could not be cloned. Is HumanoidDescription.Archivable set to false?");
    }
    int fields=worldMethods::fieldTable(L,original);
    auto number=[&](const char* key){
        lua_getfield(L,fields,key);
        double n=lua_tonumber(L,-1);
        lua_pop(L,1);
        return n;
    };
    auto shade=[&](const char* key){
        characterRig::sync(L,original,key,false);
        lua_getfield(L,fields,key);auto color=checkedUI(L,-1);lua_pop(L,1);
        return lab(color);
    };
    bool pants=number("Pants")==0,shirt=number("Shirt")==0;
    if(pants){
        auto torso=shade("TorsoColor");
        pants=deltaE(torso,shade("LeftLegColor"))<threshold ||
              deltaE(torso,shade("RightLegColor"))<threshold;
    }
    lua_pop(L,1);
    if(!pants && !conform){
        lua_pushnil(L);
        return scene::returned(L,call);
    }
    cloneInstance(L,original,"",false,true);
    int copy=object(L,-1)->id;
    fields=worldMethods::fieldTable(L,copy);
    auto set=[&](const char* key,double value){lua_pushnumber(L,value);lua_setfield(L,fields,key);};
    if(pants){
        set("Pants",defaultPant);
        if(shirt)set("Shirt",defaultShirt);
    }
    if(conform){
        for(auto& rule:scales){
            float value=std::clamp(float(number(rule.key)),rule.low,rule.high);
            set(rule.key,std::round(value/rule.step)*rule.step);
        }
        set("DepthScale",1);
    }
    lua_pop(L,1);
    emit(L,"call","local "+s.names.at(copy)+" = "+call);
    s.producers[copy]=s.events;
    return 1;
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    auto k=base(op);
    using offlineCalls::user;
    using offlineCalls::number;
    if(k=="GetHeadShapes")return localCatalog::metadata(L,id,call,headsData,"headShapes");
    if(k=="GetAvatarRules")return localCatalog::metadata(L,id,call,rulesData,"avatarRules");
    if(k=="CheckApplyDefaultClothing" || k=="ConformToAvatarRules")return dress(L,k=="ConformToAvatarRules",call);
    if(k=="GetInventory" || k=="GetOutfits" || k=="GetFavorite"){
        if(k=="GetInventory")offlineCalls::array(L,2);
        else if(k=="GetFavorite"){choice(L,3,"AvatarItemType");user(L,2,false);}
        else{
            if(!lua_isnoneornil(L,3))choice(L,3,"OutfitType");
            if(!lua_isnoneornil(L,2))choice(L,2,"OutfitSource");
        }
        engineError(L,"Permission must be obtained with PromptAllowInventoryReadAccess before calling this method");
    }
    auto offlineList=[&](const char* hint){
        lua_newtable(L);
        resultTable(L,id,call,hint,0,R"(,"external":true,"operation":)"+quote(op,true)+
            R"(,"delivery":"not_sent","modeled":"offline catalog","placeholder":true)");
        return 1;
    };
    if(k=="GetBatchItemDetails"){
        choice(L,3,"AvatarItemType");
        int count=offlineCalls::array(L,2);
        if(count>100)engineError(L,"A maximum of 100 item details can be requested at once");
        bool nonempty=false;
        for(int i=1;i<=count;i++){
            lua_rawgeti(L,2,i);
            if(!lua_isboolean(L,-1) && lua_type(L,-1)!=LUA_TNUMBER)
                engineError(L,"Unexpected value in itemIds, must be an int");
            nonempty|=lua_isboolean(L,-1)?lua_toboolean(L,-1)!=0:std::round(lua_tonumber(L,-1))>0;
            lua_pop(L,1);
        }
        if(!nonempty){lua_newtable(L);resultTable(L,id,call,"items");return 1;}
        return offlineList("items");
    }else if(k=="GetItemDetails"){
        choice(L,3,"AvatarItemType");user(L,2,false);
        if(number(L,2)<=0)engineError(L,"AvatarEditorService::getItemDetails failed: HTTP request failed with status code: 400");
    }else if(k=="GetRecommendedAssets"){
        if(!lua_isnoneornil(L,3))user(L,3,false);
        choice(L,2,"AvatarAssetType");
    }else if(k=="SearchCatalog"){
        deviceValues::require(L,2);
        if(!catalogParams(L,2))engineError(L,"Unable to cast %s to CatalogSearchParams",localData::castName(L,2));
    }else{
        if(k=="GetBundlesByAssetId" && !lua_isnoneornil(L,3))user(L,3,false);
        user(L,2,false);
        if(k=="GetBundlesByAssetId" && number(L,2)<=0)engineError(L,"Invalid assetId: must be a positive integer.");
        if(k=="GetOutfitDetails" && number(L,2)<=0)engineError(L,"HTTP 400");
        if(k=="GetRecommendedBundles")return offlineList("bundles");
    }
    return -1; // External catalog contents are unknown.
}
} // namespace avatarEditor
