// Typed fallbacks for properties with no dedicated getter or stored value.
// Consult the actual receiver first, then its ancestors. Never read a host
// setting or allocate the entire default set when an instance is created.
namespace observedDefaults {
enum class Kind { Null,Boolean,Number,Text,Enum,Content,Brick,Identity,
                  ConstantSequence,Vector2,Vector3,Dimension,Size,Range,Color };
struct Entry {
    string_view name;
    Kind kind;
    double n[4]{};
    string_view text{},item{};
};
#include "property_data.inc"

const Entry* lookup(string_view cls,string_view field){
    if(cls.size()>255 || field.size()>255 || field.find('.')!=string_view::npos)return nullptr;
    for(int depth=0;depth<64 && !cls.empty();++depth){
        auto owner=catalog(classesDB,cls);
        if(!owner)return nullptr;
        if(auto item=catalog(values,string(cls)+"."+string(field)))return item;
        cls=owner->parent;
    }
    return nullptr;
}
void push(lua_State* L,const Entry& entry){
    auto p=entry.n;
    switch(entry.kind){
    case Kind::Null: lua_pushlightuserdata(L,&nilMarker);break;
    case Kind::Boolean: lua_pushboolean(L,p[0]!=0);break;
    case Kind::Number: lua_pushnumber(L,p[0]);break;
    case Kind::Text: lua_pushlstring(L,entry.text.data(),entry.text.size());break;
    case Kind::Enum: pushDefaultEnum(L,entry.text,entry.item);break;
    case Kind::Content: pushContent(L,entry.text,0);break;
    case Kind::Identity: pushEngine(L,{},"");break;
    case Kind::Vector2: pushVec(L,{2,{float(p[0]),float(p[1])}});break;
    case Kind::Vector3: pushVec(L,asVec({p[0],p[1],p[2]}));break;
    case Kind::Brick: pushUI(L,{UiKind::Brick,{p[0]}});break;
    case Kind::Color: pushUI(L,{UiKind::Color,{p[0],p[1],p[2]}});break;
    case Kind::Dimension: pushUI(L,{UiKind::Dimension,{p[0],p[1]}});break;
    case Kind::Size: pushUI(L,{UiKind::Size,{p[0],p[1],p[2],p[3]}});break;
    case Kind::Range: pushUI(L,{UiKind::Range,{p[0],p[1]}});break;
    case Kind::ConstantSequence:{
        SequenceValue sequence;
        sequence.count=2;
        sequence.points[0].x=sequence.points[1].x=float(p[0]);
        sequence.points[1].time=1;
        pushSequence(L,sequence);
        break;
    }
    }
}
// The table lookup result is on top. Explicit nil uses nilMarker and must
// shadow any non-nil default, including after a clone.
bool fill(lua_State* L,string_view cls,string_view key){
    if(!lua_isnil(L,-1))return false;
    auto value=lookup(cls,key);
    if(!value)return false;
    lua_pop(L,1);
    push(L,*value);
    return true;
}
} // namespace observedDefaults
