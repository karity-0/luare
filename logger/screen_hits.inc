// A hit test uses only the local PlayerGui tree. Off-screen templates and
// world-space surfaces have no rendered screen coordinates in this session.
namespace screenHits {
const char* family(const string& cls,string_view method){
    if(method!="GetGuiObjectsAtPosition")return nullptr;
    if(isClass(cls,"BasePlayerGui"))return "BasePlayerGui";
    if(isClass(cls,"LayerCollector"))return "LayerCollector";
    return nullptr;
}
bool contains(const GuiBox& box,double x,double y){
    if(box.size[0]<=0 || box.size[1]<=0)return false;
    double dx=x-box.pos[0]-box.size[0]*.5,dy=y-box.pos[1]-box.size[1]*.5;
    return std::abs(dx*box.cosine+dy*box.sine)<=box.size[0]*.5 &&
           std::abs(dy*box.cosine-dx*box.sine)<=box.size[1]*.5;
}
struct Hit {int id;double z;};
int query(lua_State* L,int owner,const string& call){
    auto& s=session(L);
    auto coord=[&](int i){
        if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
        if(!lua_isnumber(L,i))engineError(L,"Unable to cast %s to int",luaL_typename(L,i));
        return std::round(lua_tonumber(L,i));
    };
    double y=coord(3),x=coord(2);
    std::vector<Hit> layers;
    std::vector<int> result;
    auto number=[&](int id,const char* key){
        int table=worldMethods::fieldTable(L,id);
        lua_getfield(L,table,key);auto v=lua_tonumber(L,-1);lua_pop(L,2);
        return std::isfinite(v)?v:0.;
    };
    auto flag=[&](int id,const char* key){
        int table=worldMethods::fieldTable(L,id);
        lua_getfield(L,table,key);bool v=lua_toboolean(L,-1);lua_pop(L,2);return v;
    };
    auto screen=[&](int id){
        if(s.classes.at(id)!="ScreenGui" || !flag(id,"Enabled"))return;
        int p=s.tree.at(id).parent;
        while(p && s.classes.at(p)=="Folder")p=s.tree.at(p).parent;
        if(p && s.classes.at(p)=="PlayerGui" && inModel(s,p))
            layers.push_back({id,number(id,"DisplayOrder")});
    };
    if(s.classes.at(owner)=="PlayerGui"){
        for(int id:childrenOf(s,owner,true))screen(id);
    }else screen(owner);
    auto order=[](const Hit& a,const Hit& b){return a.z<b.z;};
    std::stable_sort(layers.begin(),layers.end(),order);
    for(auto layer:layers){
        int fields=worldMethods::fieldTable(L,layer.id);lua_getfield(L,fields,"ZIndexBehavior");
        auto e=enumHandle(L,-1);
        bool sibling=e && e->item>=0 && itemsDB[e->item].name=="Sibling";lua_pop(L,2);
        std::vector<Hit> hits;
        auto visit=[&](auto&& self,int parent,int depth)->void{
            if(depth>=64)stop(s,"hit-test depth",L);
            std::vector<Hit> entries;
            for(int id:childrenOf(s,parent,false)){
                if(++s.layoutWork>65536)stop(s,"hit-test work",L);
                if(s.classes.at(id)=="Folder"){self(self,id,depth+1);continue;}
                if(isClass(s.classes.at(id),"GuiObject") && flag(id,"Visible"))
                    entries.push_back({id,number(id,"ZIndex")});
            }
            if(sibling)std::stable_sort(entries.begin(),entries.end(),order);
            for(auto entry:entries){
                auto box=resolveGui(L,entry.id);
                bool inside=contains(box,x,y);
                if(inside)hits.push_back(entry);
                if(inside || !flag(entry.id,"ClipsDescendants"))self(self,entry.id,depth+1);
            }
        };
        visit(visit,layer.id,0);
        if(!sibling)std::stable_sort(hits.begin(),hits.end(),order);
        for(auto hit:hits)result.push_back(hit.id);
    }
    std::reverse(result.begin(),result.end());
    return scene::list(L,owner,call,result);
}
}
