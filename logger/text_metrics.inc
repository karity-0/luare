// Offline width estimates from Studio measurements. These are advances,
// not glyphs. No renderer or font assets are loaded by the worker.
namespace textMetrics {
struct Face {string_view name;unsigned short widths[95];};
#include "text_advances.inc"
unsigned scalar(string_view v,size_t& i){
    unsigned ch=(unsigned char)v[i++];
    if(ch<128)return ch;
    if(ch<194 || ch>=245)return 0xfffd;
    int n=ch<224?1:ch<240?2:3;
    ch&=127u>>(n+1);
    while(n--){
        if(i>=v.size() || (v[i]&192)!=128)return 0xfffd;
        ch=ch*64+(v[i++]&63);
    }
    return ch;
}
int layout(lua_State* L,const string& call,const string& text,string_view name,double n,double w,double h){
    studioValues::charge(L,text.size()+32);
    const Face* face=nullptr;
    for(auto& f:advances)if(f.name==name){face=&f;break;}
    const double height=name=="Legacy"?std::floor(n*1.5):n;
    const bool wrap=w>0 && std::isfinite(w);
    double line=0,peak=0,space=0,word=0,lines=1;
    // Measure whole words before wrapping. Only split individual glyphs
    // when a word cannot fit on an empty line.
    auto next=[&](){peak=std::max(peak,line);line=0;lines++;};
    auto put=[&](double width){
        if(wrap && line>0 && std::round(line+width)>w)next();
        line+=width;
    };
    auto width=[&](unsigned c){
        if(c=='\t')return 4.*std::round(face?face->widths[0]*(n+1)/1025.:n*.25);
        if(c>=32 && c<127 && face)return face->widths[c-32]*(n+1)/1025.;
        if(c=='\r')return (n+1)*.242;
        if(c<32)return 0.;
        if(c>=0x300 && c<=0x36f)return 0.;
        if(c>=0x1f000)return (n+1)*.83675;
        if(face && c>=0xc0 && c<=0xff){
            // Latin-1 letters with diacritics use their base letter advance.
            constexpr char bases[]="AAAAAAACEEEEIIIIDNOOOOO OUUUUYPSaaaaaaaceeeeiiiidnooooo ouuuuypy";
            char base=bases[c-0xc0];
            if(base!=' ')return face->widths[base-32]*(n+1)/1025.;
        }
        if((c>=0x3000 && c<=0x9fff) || (c>=0xac00 && c<=0xd7a3))return (n+1)*.6215;
        return (n+1)*.5;
    };
    size_t i=0;
    while(i<text.size()){
        if(text[i]=='\n'){
            ++i;line+=space;space=0;next();continue;
        }
        if(text[i]==' ' || text[i]=='\t'){space+=width(text[i++]);continue;}
        size_t start=i;
        word=0;
        while(i<text.size() && text[i]!=' ' && text[i]!='\t' && text[i]!='\n')
            word+=width(scalar(text,i));
        if(wrap && line>0 && std::round(line+space+word)>w){next();space=0;}
        if(!wrap || std::round(space+word)<=w)line+=space+word;
        else {
            if(space && line>0)put(space);
            while(start<i)put(width(scalar(text,start)));
        }
        space=0;
    }
    peak=std::max(peak,line+space);
    if(wrap && height>0 && std::isfinite(h))lines=std::min(lines,std::max(1.,std::floor(h/height)));
    pushVec(L,{2,{float(std::round(peak)),float(lines*height)}});
    return scene::returned(L,call);
}
int measure(lua_State* L,const string& call){
    deviceValues::require(L,5);
    auto bound=vec(L,5);
    if(!bound || bound->dims!=2)engineError(L,"Unable to cast %s to Vector2",uiType(L,5)?uiType(L,5):deviceValues::typeName(L,5));
    auto name=itemsDB[deviceValues::item(L,4,"Font")].name;
    if(name=="Unknown")engineError(L,"Enum.Font.Unknown can't be passed to TextService:GetTextSize()");
    deviceValues::require(L,3);
    double n=lua_isboolean(L,3)?lua_toboolean(L,3):lua_tonumber(L,3);
    if(!std::isfinite(n))engineError(L,"Invalid font size");
    n=std::round(std::clamp(n,0.,65535.));
    string text=instanceStringArg(L,2);
    return layout(L,call,text,name,n,bound->v[0],bound->v[1]);
}
int bounds(lua_State* L,const string& call){
    deviceValues::require(L,2);
    auto obj=object(L,2);
    if(!obj)engineError(L,"Unable to cast value to Object");
    auto& s=session(L);
    if(!s.tree.count(obj->id) || s.classes.at(obj->id)!="GetTextBoundsParams")
        engineError(L,"Argument 1 is invalid: expected 'GetTextBoundsParams' instance type");
    int fields=worldMethods::fieldTable(L,obj->id);
    auto num=[&](const char* key){
        lua_getfield(L,fields,key);
        double v=lua_tonumber(L,-1);lua_pop(L,1);
        return v;
    };
    double n=num("Size"),w=num("Width");
    lua_getfield(L,fields,"Font");
    auto font=descriptor(L,-1);
    string name="SourceSans";
    if(font && !font->tween){
        fontEnum(L,*font);
        auto v=enumHandle(L,-1);
        if(v && v->item>=0 && itemsDB[v->item].name!="Unknown")name=itemsDB[v->item].name;
        lua_pop(L,1);
    }
    lua_pop(L,1);
    lua_getfield(L,fields,"RichText");
    bool rich=lua_toboolean(L,-1);
    lua_pop(L,1);
    lua_getfield(L,fields,"Text");
    string text=lua_type(L,-1)==LUA_TSTRING?string(bytes(L,-1)):string();
    lua_pop(L,2);
    if(rich){
        if(text.size()>=7 && text.compare(0,3,"<b>")==0 && text.compare(text.size()-4,4,"</b>")==0){
            if(name=="SourceSans" || name=="Arial" || name=="BuilderSans")name+="Bold";
        }
        if(text.rfind("<font ",0)==0){
            size_t start=text.find("size=");
            if(start!=string::npos && start<text.find('>')){
                start+=5;
                if(start<text.size() && (text[start]=='\'' || text[start]=='"'))++start;
                int size=0;
                for(;start<text.size() && text[start]>='0' && text[start]<='9' && size<1000;start++)
                    size=size*10+(text[start]-'0');
                if(size>0)n=std::min(size,100);
            }
        }
        text=guiText::plain(text);
    }
    return layout(L,call,text,name,n,w,std::numeric_limits<double>::infinity());
}
}
