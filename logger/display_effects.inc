// Local property and command state. No rendering, system playback or input injection.
namespace displayEffects {
bool handles(string_view c,string_view k){
    if(c=="VideoFrame" || c=="VideoPlayer" || c=="AudioTextToSpeech")
        return k=="Play" || k=="Pause" || (c!="VideoFrame" && k=="Unload");
    if(c=="Motor")return k=="SetDesiredAngle";
    if(c=="ParticleEmitter" || c=="ParticleEmitter2D")return k=="Emit" || k=="Clear";
    if(c=="Trail")return k=="Clear";
    if(c=="Beam")return k=="SetTextureOffset";
    if(c=="Tool")return k=="Activate" || k=="Deactivate";
    return c=="ProximityPrompt" && (k=="InputHoldBegin" || k=="InputHoldEnd");
}
void init(lua_State* L,Object* o,const string& c){
    auto set=[&](const char* k){property(L,o,k,-1);lua_pop(L,1);};
    auto flag=[&](const char* k,bool x){lua_pushboolean(L,x);set(k);};
    auto num=[&](const char* k,double x){lua_pushnumber(L,x);set(k);};
    auto text=[&](const char* k,const char* x){lua_pushstring(L,x);set(k);};
    if(c=="VideoFrame" || c=="VideoPlayer" || c=="AudioTextToSpeech"){
        bool frame=c=="VideoFrame";
        for(auto k:{"TimeLength","TimePosition"})num(k,0);
        num("Volume",1);
        flag("IsLoaded",false);flag(frame?"Playing":"IsPlaying",false);flag(frame?"Looped":"Looping",false);
        if(frame)text("Video","");
        else num("PlaybackSpeed",1);
        if(c=="AudioTextToSpeech"){text("VoiceId","");text("Text","");num("Pitch",0);}
    }else if(c=="Motor"){
        for(auto k:{"DesiredAngle","CurrentAngle","MaxVelocity"})num(k,0);
    }else if(c=="Tool"){
        flag("Enabled",true);flag("RequiresHandle",true);flag("ManualActivationOnly",false);
    }else if(c=="ProximityPrompt"){
        for(auto k:{"Enabled","RequiresLineOfSight","ClickablePrompt"})flag(k,true);
        num("HoldDuration",0);num("MaxActivationDistance",10);
        text("ObjectText","");text("ActionText","Interact");
        pushDefaultEnum(L,"KeyCode","E");set("KeyboardKeyCode");
        pushDefaultEnum(L,"KeyCode","ButtonX");set("GamepadKeyCode");
        pushDefaultEnum(L,"ProximityPromptStyle","Default");set("Style");
        pushDefaultEnum(L,"ProximityPromptExclusivity","OnePerButton");set("Exclusivity");
    }else if(c=="Beam" || c=="Trail" || c=="ParticleEmitter" || c=="ParticleEmitter2D"){
        flag("Enabled",true);num("Brightness",1);num("LightInfluence",0);
        if(c!="ParticleEmitter2D")num("LightEmission",0);
        if(c=="Beam" || c=="Trail"){
            flag("FaceCamera",false);text("Texture","");num("TextureLength",1);
            pushDefaultEnum(L,"TextureMode","Stretch");set("TextureMode");
            if(c=="Beam"){num("TextureSpeed",1);num("Segments",10);num("Width0",1);num("Width1",1);}
            else num("Lifetime",2);
        }else{
            num("Rate",20);
            if(c=="ParticleEmitter")text("Texture","rbxasset://textures/particles/sparkles_main.dds");
            else{
                pushUI(L,{UiKind::Range,{64,64}});set("Speed");
                pushUI(L,{UiKind::Range,{5,10}});set("Lifetime");
            }
        }
    }
}
double number(lua_State* L,bool integer,double fallback){
    if(lua_isnoneornil(L,2))return fallback;
    if(lua_isboolean(L,2))return lua_toboolean(L,2);
    if(lua_isnumber(L,2))return lua_tonumber(L,2);
    const char* kind=deviceValues::typeName(L,2);
    if(lua_istable(L,2)){
        kind="Array";lua_pushnil(L);
        if(lua_next(L,2)){
            if(lua_type(L,-2)==LUA_TSTRING)kind="Dictionary";
            lua_pop(L,2);
        }
    }
    engineError(L,"Unable to cast %s to %s",kind,integer?"int":"float");return 0;
}
int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call,const Sources& inputs){
    auto& s=session(L);
    if(cls=="ParticleEmitter" || cls=="ParticleEmitter2D" || cls=="Trail" || cls=="Beam"){
        if(op=="Clear")s.effectValues.erase(id);
        else if(op=="Emit"){
            double requested=number(L,true,16);
            if(requested>0 && requested<=INT32_MAX)s.effectValues[id]+=std::trunc(requested);
        }else s.effectValues[id]=float(number(L,false,0));
        return scene::done(L,call);
    }
    if(cls=="Tool" || cls=="ProximityPrompt"){
        bool begin=op=="Activate" || op=="InputHoldBegin";
        if(begin && worldMethods::flag(L,id,"Enabled"))s.effectValues[id]=s.now;
        else s.effectValues.erase(id);
        return scene::done(L,call);
    }
    if(op=="Unload")return scene::done(L,call);
    const char* key;
    if(cls=="Motor"){
        deviceValues::require(L,2);key="DesiredAngle";lua_pushnumber(L,float(number(L,false,0)));
    }else{
        key=cls=="VideoFrame"?"Playing":"IsPlaying";
        lua_pushboolean(L,op=="Play" && (cls!="VideoPlayer" || worldMethods::flag(L,id,"IsLoaded")));
    }
    int fields=worldMethods::fieldTable(L,id);
    lua_getfield(L,fields,key);bool changed=!lua_equal(L,-1,-3);lua_pop(L,1);
    lua_pushvalue(L,-2);lua_setfield(L,fields,key);lua_pop(L,2);
    if(!changed)return scene::done(L,call);
    s.derivedFields[{id,key}]=s.events+1;
    notifyProperties(L,id,call,{key},inputs,false,false,0,0,true);
    return 0;
}
} // namespace displayEffects
