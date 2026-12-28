// Inspect only the virtual data model. Audio samples and devices stay outside the guest.
namespace audioGraph {
struct Pins {const char* cls; string_view input,output;};
constexpr Pins pins[]={
    {"VideoDisplay","Input",""},{"VideoPlayer","","Output"},
    {"AudioAnalyzer","Input",""},
    {"AudioChannelMixer","BackLeft,BackRight,Center,Input,Left,Right,Sub,SurroundLeft,SurroundRight,TopBackLeft,TopBackRight,TopLeft,TopRight","Output"},
    {"AudioChannelSplitter","Input","BackLeft,BackRight,Center,Left,Output,Right,Sub,SurroundLeft,SurroundRight,TopBackLeft,TopBackRight,TopLeft,TopRight"},
    {"AudioChorus","Input","Output"},{"AudioCompressor","Input,Sidechain","Output"},
    {"AudioDeviceInput","","Output"},{"AudioDeviceOutput","Input",""},
    {"AudioDistortion","Input","Output"},{"AudioEcho","Input","Output"},
    {"AudioEmitter","Input",""},{"AudioEqualizer","Input","Output"},
    {"AudioFader","Input","Output"},{"AudioFilter","Input","Output"},
    {"AudioFlanger","Input","Output"},{"AudioGate","Input","Output"},
    {"AudioLimiter","Input","Output"},{"AudioListener","","Output"},
    {"AudioPitchShifter","Input","Output"},{"AudioPlayer","","Output"},
    {"AudioRecorder","Input",""},{"AudioReverb","Input","Output"},{"AudioSpeechToText","Input",""},
    {"AudioStreamReader","Input",""},{"AudioStreamWriter","","Output"},
    {"AudioTextToSpeech","","Output"},{"AudioTremolo","Input","Output"},{"AudioWindSynthesizer","","Output"},
};
const Pins* lookup(string_view cls){
    for(auto& p:pins)if(cls==p.cls)return &p;
    return nullptr;
}
const char* family(const string& cls,string_view op){
    if(op=="GetInputPins" || op=="GetOutputPins" || op=="GetConnectedWires"){
        if(auto p=lookup(cls))return p->cls;
    }
    if(cls=="AudioEmitter" || cls=="AudioListener"){
        if(op=="GetAudibilityFor" || op=="GetWorldCFrame" || op=="GetAngleAttenuation" || op=="SetAngleAttenuation" ||
           op=="GetDistanceAttenuation" || op=="SetDistanceAttenuation" ||
           op==(cls=="AudioEmitter"?"GetInteractingListeners":"GetInteractingEmitters"))return cls.c_str();
    }
    if(cls=="AudioFilter" && op=="GetGainAt")return "AudioFilter";
    if(cls=="AudioAnalyzer" && op=="GetSpectrum")return "AudioAnalyzer";
    if(cls=="AudioPlayer" && (op=="Play" || op=="Stop"))return "AudioPlayer";
    return nullptr;
}
void init(lua_State* L,Object* obj,const string& cls){
    auto put=[&](const char* k){property(L,obj,k,-1);lua_pop(L,1);};
    if(cls=="Wire"){
        lua_pushliteral(L,"Output");put("SourceName");
        lua_pushliteral(L,"Input");put("TargetName");
        for(auto key:{"SourceInstance","TargetInstance"}){lua_pushlightuserdata(L,&nilMarker);put(key);}
    }else if(cls=="AudioEmitter" || cls=="AudioListener"){
        lua_pushliteral(L,"");put("AudioInteractionGroup");
    }else if(cls=="AudioFilter"){
        pushDefaultEnum(L,"AudioFilterType","Peak");put("FilterType");
        lua_pushnumber(L,2000);put("Frequency");lua_pushnumber(L,.707f);put("Q");
        lua_pushnumber(L,0);put("Gain");lua_pushboolean(L,false);put("Bypass");
    }else if(cls=="AudioPlayer" || cls=="AudioFader"){
        lua_pushnumber(L,1);put("Volume");
        if(cls=="AudioFader"){lua_pushboolean(L,false);put("Bypass");return;}
        lua_pushnumber(L,1);put("PlaybackSpeed");
        for(auto key:{"IsPlaying","IsReady","Looping"}){lua_pushboolean(L,false);put(key);}
        for(auto key:{"TimePosition","TimeLength"}){lua_pushnumber(L,0);put(key);}
    }else if(cls=="AudioAnalyzer"){
        for(auto key:{"PeakLevel","RmsLevel"}){lua_pushnumber(L,0);put(key);}
    }
}
bool nextPin(string_view& names,string_view& name){
    if(names.empty())return false;
    auto n=names.find(',');
    name=names.substr(0,n);
    names=n==string_view::npos?string_view{}:names.substr(n+1);
    return true;
}
bool valid(string_view names,string_view test){
    string_view name;
    while(nextPin(names,name))if(name==test)return true;
    return false;
}
int root(lua_State* L,int id){
    auto& s=session(L);
    for(;id;id=s.tree.at(id).parent){
        if(++s.boundsWork>1000000)stop(s,"audio graph budget",L);
        if(s.classes.at(id)=="DataModel")return id;
    }
    return 0;
}
string textField(lua_State* L,int id,const char* k){
    int f=worldMethods::fieldTable(L,id);
    lua_getfield(L,f,k);string value;
    if(lua_type(L,-1)==LUA_TSTRING)value=string(bytes(L,-1));
    lua_pop(L,2);return value;
}
int endpoint(lua_State* L,int wire,const char* key){
    int f=worldMethods::fieldTable(L,wire);
    lua_getfield(L,f,key);auto o=object(L,-1);
    int id=o && session(L).tree.count(o->id)?o->id:0;
    lua_pop(L,2);return id;
}
std::vector<int> connected(lua_State* L,int id,string_view pin,bool check){
    auto& s=session(L);
    int owner=root(L,id);
    if(!owner)return {};
    if((s.boundsWork+=s.tree.size())>1000000)stop(s,"audio graph budget",L);
    std::vector<int> wires,result;
    for(auto& [k,state]:s.tree)if(state.parent && s.classes.at(k)=="Wire")wires.push_back(k);
    std::sort(wires.begin(),wires.end());
    std::set<std::tuple<int,int,string,string>> seen;
    std::unordered_map<int,std::vector<int>> edges;
    for(int wire:wires){
        if(root(L,wire)!=owner)continue;
        int from=endpoint(L,wire,"SourceInstance"),to=endpoint(L,wire,"TargetInstance");
        if(!from || !to || from==to || root(L,from)!=owner || root(L,to)!=owner)continue;
        auto src=lookup(s.classes.at(from)),dst=lookup(s.classes.at(to));
        if(!src || !dst)continue;
        auto out=textField(L,wire,"SourceName"),in=textField(L,wire,"TargetName");
        if(!valid(src->output,out) || !valid(dst->input,in) || !seen.emplace(from,to,out,in).second)continue;
        std::vector<int> q{to};
        std::unordered_set<int> visited{to};
        for(size_t i=0;i<q.size() && !visited.count(from);i++)for(int next:edges[q[i]]){
            if(++s.boundsWork>1000000)stop(s,"audio graph budget",L);
            if(visited.insert(next).second)q.push_back(next);
        }
        if(visited.count(from))continue;
        edges[from].push_back(to);
        if(check?wire==id:((from==id && out==pin) || (to==id && in==pin)))result.push_back(wire);
    }
    return result;
}
float gain(lua_State* L,int ref,float x,float fallback){
    if(!ref)return fallback;
    auto& s=session(L);
    float lo=-1,hi=std::numeric_limits<float>::infinity(),a=0,b=0;
    lua_getref(L,ref);
    int curve=lua_gettop(L);
    lua_pushnil(L);
    while(lua_next(L,curve)){
        if(++s.boundsWork>1000000)stop(s,"audio graph budget",L);
        float t=float(lua_tonumber(L,-2)),y=float(lua_tonumber(L,-1));
        if(t<=x && t>lo){lo=t;a=y;}
        if(t>=x && t<hi){hi=t;b=y;}
        lua_pop(L,1);
    }
    lua_pop(L,1);
    if(lo<0)return std::isfinite(hi)?b:fallback;
    if(!std::isfinite(hi) || hi==lo)return a;
    return a+(b-a)*((x-lo)/(hi-lo));
}
// Frequency response of 48 kHz digital filters. Work with magnitude squared
// to avoid constructing samples. GetGainAt measures the filter even in bypass.
int response(lua_State* L,int id,const string& call){
    if(lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
    int fields=worldMethods::fieldTable(L,id);
    auto number=[&](const char* k){
        lua_getfield(L,fields,k);double x=lua_tonumber(L,-1);lua_pop(L,1);return x;
    };
    double hz=number("Frequency"),q=number("Q"),db=number("Gain");
    lua_getfield(L,fields,"FilterType");
    auto e=enumHandle(L,-1);
    if(!e || e->item<0)engineError(L,"Invalid filter type");
    string_view type=itemsDB[e->item].name;
    lua_pop(L,2);
    constexpr double step=3.14159265358979323846/48000.;
    double f=std::clamp(double(float(lua_tonumber(L,2))),2.4,23997.6);
    double r=std::tan(step*f)/std::tan(step*hz),r2=r*r,r4=r2*r2;
    double d=(1-r2)*(1-r2),band=r2/(q*q),g=std::pow(10.,db/20.);
    double power=1;
    if(type=="Peak")power=(d+band*g)/(d+band/g);
    else if(type=="LowShelf")power=(g+r4)/(1/g+r4);
    else if(type=="HighShelf")power=(1+g*r4)/(1+r4/g);
    else if(type=="Bandpass")power=band/(d+band);
    else if(type=="Notch")power=std::max(d/(d+band),double(std::numeric_limits<float>::epsilon())*std::numeric_limits<float>::epsilon());
    else if(type=="Lowpass6dB"){
        double pole=std::exp(-2*step*hz);
        power=(1-pole)*(1-pole)/(1+pole*pole-2*pole*std::cos(2*step*f));
    }else{
        int order=type.find("48dB")!=string_view::npos?4:type.find("24dB")!=string_view::npos?2:1;
        double stageQ=std::pow(q,1./order);
        power=std::pow((type.substr(0,4)=="High"?r4:1)/(d+r2/(stageQ*stageQ)),order);
    }
    lua_pushnumber(L,float(10*std::log10(power)));return scene::returned(L,call);
}
int audibility(lua_State* L,int id,const string& cls,const string& call){
    auto& s=session(L);
    if(lua_isnone(L,2))engineError(L,"Argument 1 missing or nil");
    auto other=object(L,2);
    if(!other && !lua_isnil(L,2))engineError(L,"Unable to cast value to Object");
    auto output=[&](float v){lua_pushnumber(L,v);return scene::returned(L,call);};
    if(!other || !s.tree.count(other->id) || s.classes.at(other->id)!=(cls=="AudioListener"?"AudioEmitter":"AudioListener"))return output(0);
    int em=cls=="AudioListener"?other->id:id,li=cls=="AudioListener"?id:other->id;
    if(!s.tree.at(li).parent || !s.tree.at(em).parent)return output(0);
    auto group=[&](int i){return root(L,i)?textField(L,i,"AudioInteractionGroup"):string();};
    if(group(li)!=group(em))return output(0);
    auto frame=[&](int i){
        auto it=s.mixerFrames.find(i);
        if(it==s.mixerFrames.end() || it->second.at!=s.now)
            {
                auto f=scene::parentFrame(L,i);
                s.mixerFrames[i]={s.now,f.p,{-f.r[0][2],-f.r[1][2],-f.r[2][2]}};
            }
        return s.mixerFrames.at(i);
    };
    auto e=frame(em),l=frame(li);
    V3 delta=sub3(l.p,e.p);
    float distance=float(std::sqrt(inner3(delta,delta)));
    float volume=gain(L,s.audioCurves[em][0],distance,distance>4?4.f/distance:1.f)*
                 gain(L,s.audioCurves[li][0],distance,1.f);
    auto angle=[&](int i,const Session::MixerFrame& f,double sign){
        int ref=s.audioCurves[i][1];
        if(!ref)return 1.f;
        V3 forward=f.forward;
        double cosAngle=distance>0?sign*inner3(delta,forward)/distance:1;
        return gain(L,ref,float(std::acos(std::clamp(cosAngle,-1.,1.))*57.29577951308232),1.f);
    };
    return output(volume*angle(em,e,1)*angle(li,l,-1));
}
int attenuation(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    bool angle=op.substr(3,5)=="Angle";
    auto& ref=s.audioCurves[id][angle?1:0];
    if(op.substr(0,3)=="Get"){
        if(ref){lua_getref(L,ref);lua_clonetable(L,-1);lua_remove(L,-2);}
        else lua_newtable(L);
        resultTable(L,id,call,"attenuation");return 1;
    }
    luaL_checktype(L,2,LUA_TTABLE);
    lua_newtable(L);
    int curve=lua_gettop(L);
    lua_pushnil(L);
    while(lua_next(L,2)){
        if(++s.curveWork>65536)stop(s,"curve key budget",L);
        if(lua_type(L,-2)!=LUA_TNUMBER || lua_type(L,-1)!=LUA_TNUMBER)
            engineError(L,"%s:%s: numeric %s expected.",s.classes.at(id).c_str(),string(op).c_str(),
                lua_type(L,-2)!=LUA_TNUMBER?"key":"value");
        float x=float(lua_tonumber(L,-2)),y=float(lua_tonumber(L,-1));
        lua_pushnumber(L,std::clamp(x,0.f,angle?180.f:std::numeric_limits<float>::max()));
        lua_pushnumber(L,std::clamp(y,0.f,1.f));
        lua_rawset(L,curve);lua_pop(L,1);
    }
    if(ref)lua_unref(L,ref);
    ref=lua_ref(L,curve);
    return scene::done(L,call);
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    auto& s=session(L);
    if(op=="GetInputPins" || op=="GetOutputPins"){
        auto p=lookup(cls);
        string_view remaining=op=="GetInputPins"?p->input:p->output,name;
        lua_newtable(L);
        int n=0;
        while(nextPin(remaining,name)){lua_pushlstring(L,name.data(),name.size());lua_rawseti(L,-2,++n);}
        resultTable(L,id,call,"pins");return 1;
    }
    if(op=="GetSpectrum")return scene::list(L,id,call,{}); // no audio samples in this environment
    if(op=="GetConnectedWires"){
        if(lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
        luaL_checktype(L,2,LUA_TSTRING);
        return scene::list(L,id,call,connected(L,id,bytes(L,2),false));
    }
    if(op=="GetGainAt")return response(L,id,call);
    if(op=="GetAudibilityFor")return audibility(L,id,cls,call);
    if(op=="GetWorldCFrame"){
        if(!s.tree.at(id).parent){lua_pushnil(L);return scene::returned(L,call);}
        return pushEngine(L,scene::parentFrame(L,id),call);
    }
    if(op=="GetInteractingListeners" || op=="GetInteractingEmitters"){
        std::vector<int> result;
        auto owner=root(L,id);
        auto group=textField(L,id,"AudioInteractionGroup");
        if((s.boundsWork+=s.tree.size())>1000000)stop(s,"audio group budget",L);
        if(owner)for(auto& [other,state]:s.tree){
            if(s.classes.at(other)!=(cls=="AudioEmitter"?"AudioListener":"AudioEmitter"))continue;
            if(root(L,other)==owner && textField(L,other,"AudioInteractionGroup")==group)result.push_back(other);
        }
        std::sort(result.begin(),result.end());
        return scene::list(L,id,call,result);
    }
    if(op=="Play" || op=="Stop"){
        lua_pushboolean(L,op=="Play");property(L,object(L,1),"IsPlaying",-1);lua_pop(L,1);
        return scene::done(L,call);
    }
    return attenuation(L,id,op,call);
}
} // namespace audioGraph
