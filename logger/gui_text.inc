// The headless client has no text layout pass. ContentText can still be
// derived from the source without measuring glyphs or loading a font.
namespace guiText {
bool label(string_view cls){return cls=="TextBox" || cls=="TextLabel" || cls=="TextButton";}
bool image(string_view cls){return cls=="ImageButton" || cls=="ImageLabel";}
void init(lua_State* L,Object* obj,const string& cls){
    auto put=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
    auto flag=[&](const char* key,bool v){lua_pushboolean(L,v);put(key);};
    auto number=[&](const char* key,double v){lua_pushnumber(L,v);put(key);};
    auto empty=[&](const char* key){lua_pushliteral(L,"");put(key);};
    auto none=[&](const char* key){lua_pushlightuserdata(L,&nilMarker);put(key);};
    auto mode=[&](const char* key,const char* group,const char* value){pushDefaultEnum(L,group,value);put(key);};
    if(!isClass(cls,"GuiObject"))return;
    mode("BorderMode","BorderMode","Outline");mode("GuiState","GuiState","Idle");
    mode("InputSink","InputSink",isClass(cls,"GuiButton") || cls=="TextBox"?"Activate":"None");
    for(auto field:{"NextSelectionDown","NextSelectionLeft","NextSelectionRight","NextSelectionUp","SelectionImageObject"})none(field);
    flag("Draggable",false);number("SelectionOrder",0);
    pushUI(L,{UiKind::Brick,{194}});put("BackgroundColor");
    pushUI(L,{UiKind::Brick,{26}});put("BorderColor");number("Transparency",0);
    if(isClass(cls,"GuiButton")){
        flag("AutoButtonColor",true);flag("Modal",false);flag("Selected",false);
        none("HoverHapticEffect");none("PressHapticEffect");mode("Style","ButtonStyle","Custom");
    }
    if(image(cls)){
        if(cls=="ImageButton"){empty("HoverImage");empty("PressedImage");}
        empty("Image");pushUI(L,{UiKind::Color,{1,1,1}});put("ImageColor3");
        for(auto field:{"ImageRectOffset","ImageRectSize"}){pushVec(L,{2,{}});put(field);}
        flag("IsLoaded",false);mode("ResampleMode","ResamplerMode","Default");mode("ScaleType","ScaleType","Stretch");
        pushUI(L,{UiKind::Rect,{}});put("SliceCenter");number("SliceScale",1);
        pushUI(L,{UiKind::Size,{1,0,1,0}});put("TileSize");
    }
    if(!label(cls))return;
    const char* value=cls=="TextLabel"?"Label":cls=="TextButton"?"Button":"TextBox";
    lua_pushstring(L,value);put("Text");lua_pushstring(L,value);put("ContentText");
    if(cls=="TextBox"){
        pushUI(L,{UiKind::Color,{.5,.5,.5}});put("PlaceholderColor3");flag("ShowNativeInput",true);
    }
    mode("FontSize","FontSize","Size8");mode("TextDirection","TextDirection","Auto");
    mode("TextTruncate","TextTruncate","None");
    mode("TextXAlignment","TextXAlignment","Center");mode("TextYAlignment","TextYAlignment","Center");
    for(auto field:{"RichText","TextFits","TextScaled","TextWrapped","TextWrap"})flag(field,false);
    number("LineHeight",1);number("MaxVisibleGraphemes",-1);
    empty("OpenTypeFeatures");empty("OpenTypeFeaturesError");
    pushUI(L,{UiKind::Color,{}});put("TextStrokeColor3");
    pushUI(L,{UiKind::Brick,{26}});put("TextColor");
    pushVec(L,{2,{}});put("TextBounds");
}
string plain(string_view raw){
    string out;
    std::vector<string_view> stack;
    for(size_t i=0;i<raw.size();){
        auto part=raw.substr(i);
        if(part[0]=='&'){
            static constexpr std::pair<string_view,char> entities[]={
                {"&lt;",'<'},{"&gt;",'>'},{"&quot;",'"'},{"&apos;",'\''},{"&amp;",'&'}};
            bool match=false;
            for(auto& item:entities)if(part.substr(0,item.first.size())==item.first){
                out+=item.second;i+=item.first.size();match=true;break;
            }
            if(match)continue;
        }
        if(part.substr(0,4)=="<!--"){
            size_t end=part.find("-->",4);
            if(end==string_view::npos)return string(raw);
            i+=end+3;continue;
        }
        if(part[0]!='<' || part.size()<2 || part[1]==' '){out+=raw[i++];continue;}
        auto end=part.find('>');
        if(end==string_view::npos)return string(raw);
        auto tag=part.substr(1,end-1);
        if(tag.empty())return string(raw);
        bool closing=tag.front()=='/',single=tag.back()=='/';
        if(closing)tag.remove_prefix(1);
        auto name=tag.substr(0,tag.find_first_of(" /\t\r\n"));
        if(name.empty())return string(raw);
        if(closing){
            if(stack.empty() || stack.back()!=name)return string(raw);
            stack.pop_back();
        }else if(single){
            if(name=="br")out+='\n';
        }else{
            if(stack.size()>=128)return string(raw);
            stack.push_back(name);
        }
        i+=end+1;
    }
    return stack.empty()?out:string(raw);
}
void update(lua_State* L,const string& cls,string_view field){
    if(!isClass(cls,"GuiObject") || object(L,3))return;
    auto obj=object(L,1);
    auto put=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
    if(field=="Transparency" || field=="BackgroundTransparency"){
        lua_pushnumber(L,float(luaL_checknumber(L,3)));lua_replace(L,3);
        property(L,obj,field=="Transparency"?"BackgroundTransparency":"Transparency",3);
    }
    for(auto pair:{std::pair{"BackgroundColor","BackgroundColor3"},std::pair{"BorderColor","BorderColor3"},std::pair{"TextColor","TextColor3"}}){
        if(field==pair.second){
            auto c=uiValue(L,3);
            if(c && c->kind==UiKind::Color)if(auto b=nearestBrick(c->v)){
                pushUI(L,{UiKind::Brick,{double(b->number)}});put(pair.first);
            }
        }else if(field==pair.first){
            auto c=uiValue(L,3);
            if(c && c->kind==UiKind::Brick){
                auto& b=swatch(L,c->v[0]);
                pushUI(L,{UiKind::Color,{b.r/255.,b.g/255.,b.b/255.}});put(pair.second);
            }
        }
    }
    if(!label(cls))return;
    if(field=="Text" || field=="RichText"){
        if(field=="Text"){
            size_t n=0;luaL_checklstring(L,3,&n);
            auto text=bytes(L,3);
            auto end=text.find(char(0));
            if(end!=string_view::npos){lua_pushlstring(L,text.data(),end);lua_replace(L,3);}
        }
        lua_getref(L,obj->fields);
        lua_rawgetfield(L,-1,"RichText");
        lua_rawgetfield(L,-2,"Text");
        bool rich=lua_toboolean(L,field=="RichText"?3:-2);
        auto idx=field=="Text"?3:-1;
        if(rich && lua_type(L,idx)==LUA_TSTRING){
            auto v=bytes(L,idx);
            studioValues::charge(L,v.size()+32);
            auto text=plain(v);lua_pushlstring(L,text.data(),text.size());
        }else lua_pushvalue(L,idx);
        put("ContentText");lua_pop(L,3);
    }else if(field=="TextSize"){
        double n=luaL_checknumber(L,3);
        int px=std::isfinite(n)?int(std::clamp(n,1.,100.)):1;
        lua_pushinteger(L,px);lua_replace(L,3);
        int size=96;
        for(int step:{8,9,10,11,12,14,18,24,28,32,36,48,60,96})if(step>=px){size=step;break;}
        pushDefaultEnum(L,"FontSize","Size"+std::to_string(size));put("FontSize");
    }else if(field=="FontSize"){
        auto e=enumHandle(L,3);
        if(e && e->group==descriptorGroup("FontSize") && e->item>=0){
            auto name=itemsDB[e->item].name;
            int px=8;
            if(name.size()>4)std::from_chars(name.data()+4,name.data()+name.size(),px);
            lua_pushinteger(L,px);put("TextSize");
        }
    }else if(field=="LineHeight"){
        lua_pushnumber(L,std::clamp(float(luaL_checknumber(L,3)),0.f,3.f));lua_replace(L,3);
    }else if(field=="MaxVisibleGraphemes"){
        lua_pushinteger(L,std::max(-1,luaL_checkinteger(L,3)));lua_replace(L,3);
    }else if(field=="TextWrap" || field=="TextWrapped"){
        property(L,obj,field=="TextWrap"?"TextWrapped":"TextWrap",3);
        if(!lua_toboolean(L,3))property(L,obj,"TextScaled",3);
    }else if(field=="TextScaled" && lua_toboolean(L,3)){
        property(L,obj,"TextWrap",3);property(L,obj,"TextWrapped",3);
    }
}
}
