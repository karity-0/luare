// TextChatService state stays within a single trace. DisplaySystemMessage
// never submits anything to an external chat service.
namespace localChat {
bool handles(string_view cls,string_view op){
    return (cls=="TextChannel" && op=="DisplaySystemMessage") ||
           (cls=="ChatWindowConfiguration" && op=="DeriveNewMessageProperties");
}
void initialize(lua_State* L){
    auto& s=session(L);
    int parent=lua_gettop(L);
    string root=s.names.at(object(L,parent)->id);
    for(auto name:{"BubbleChatConfiguration","ChannelTabsConfiguration","ChatInputBarConfiguration","ChatWindowConfiguration"}){
        makeObject(L,root+"."+name);
        Object* obj=object(L,-1);
        instance(L,obj,name,parent);
        localInstance(L,obj);
        if(string_view(name)=="ChatWindowConfiguration"){
            auto put=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
            lua_pushnumber(L,18);put("TextSize");
            lua_pushboolean(L,true);put("Enabled");
            pushUI(L,{UiKind::Color,{1,1,1}});put("TextColor3");
            pushUI(L,{UiKind::Color,{}});put("TextStrokeColor3");
            lua_pushnumber(L,.5);put("TextStrokeTransparency");
            pushUI(L,{UiKind::Color,{25./255,27./255,29./255}});put("BackgroundColor3");
            lua_pushnumber(L,.3);put("BackgroundTransparency");
            for(auto k:{"HeightScale","WidthScale"}){lua_pushnumber(L,1);put(k);}
            for(auto k:{"AbsoluteSize","AbsolutePosition"}){pushVec(L,{2,{}});put(k);}
            pushDefaultEnum(L,"HorizontalAlignment","Left");put("HorizontalAlignment");
            pushDefaultEnum(L,"VerticalAlignment","Top");put("VerticalAlignment");
            pushDescriptor(L,oldFont(L,"BuilderSansMedium"));put("FontFace");
        }
        lua_pop(L,1);
    }
}
int invoke(lua_State* L,int id,const string& cls,const string& call,bool sending=false){
    auto& s=session(L);
    bool msg=cls=="TextChannel";
    string text,metadata;
    if(msg){
        text=instanceStringArg(L,2);
        if(!lua_isnoneornil(L,3))metadata=instanceStringArg(L,3);
        int ancestor=s.tree.at(id).parent;
        while(ancestor && s.classes.at(ancestor)!="TextChatService")ancestor=s.tree.at(ancestor).parent;
        if(!ancestor)engineError(L,"DisplaySystemMessage error: TextChannel not a descendant of TextChatService");
    }
    string label=makeObject(L,{},msg?"message":"properties");
    auto o=object(L,-1);
    instance(L,o,msg?"TextChatMessage":"ChatWindowMessageProperties");
    localInstance(L,o);
    s.tree.at(o->id).name="Instance";
    auto put=[&](const char* key){property(L,o,key,-1);lua_pop(L,1);};
    lua_pushliteral(L,"Instance");put("Name");
    lua_pushlstring(L,text.data(),text.size());put("Text");
    lua_pushliteral(L,"");put("PrefixText");
    if(msg){
        lua_pushlstring(L,metadata.data(),metadata.size());put("Metadata");
        lua_pushliteral(L,"");put("Translation");
        property(L,o,"TextChannel",1);
        lua_pushlightuserdata(L,&nilMarker);put("TextSource");
        pushDefaultEnum(L,"TextChatMessageStatus",sending?"Sending":"Success");put("Status");
        // A trace-local identifier. Never reuse the HttpService GUID stream.
        char buf[41];std::snprintf(buf,sizeof buf,"%040x",unsigned(o->id));
        lua_pushstring(L,sending?"":buf);put("MessageId");
        dateNew(L,"now");put("Timestamp");
    }else{
        int fields=worldMethods::fieldTable(L,id);
        for(auto key:{"TextSize","TextColor3","TextStrokeColor3","TextStrokeTransparency","FontFace"}){
            lua_getfield(L,fields,key);put(key);
        }
        lua_pop(L,1);
    }
    emit(L,"call","local "+label+" = "+call,-1,sending?R"(,"external":true,"operation":"SendAsync","delivery":"not_sent")":"");s.producers[o->id]=s.events;
    return 1;
}
}
