// Shared ordering for page selection and pixel layout. Invisible pages do
// not consume space. CurrentPage retains its identity across sort changes.
namespace pages {
struct List {
    std::vector<int> items;
    int selected=-1;
};
List collect(lua_State* L,int id){
    auto& s=session(L);
    auto& state=s.pageStates[id];
    int parent=s.tree.at(id).parent;
    List result;
    if(!parent)return result;
    GuiNode layout(L,id);
    std::map<int,double> order;
    auto& children=s.children[parent];
    if((s.layoutWork+=int(children.size()))>65536)stop(s,"layout budget",L);
    for(int child:children)if(isClass(s.classes.at(child),"GuiObject")){
        GuiNode frame(L,child);
        if(frame.visible){
            result.items.push_back(child);
            order[child]=frame.order;
        }
    }
    auto& items=result.items;
    std::map<int,int> previous;
    int rank=0;
    for(int child:state.sorted)previous[child]=++rank;
    for(int child:items)if(!previous.count(child))previous[child]=++rank;
    std::stable_sort(items.begin(),items.end(),[&](int a,int b){
        if(layout.byName?s.tree.at(a).name==s.tree.at(b).name:order.at(a)==order.at(b))
            return previous.at(a)<previous.at(b);
        if(layout.byName)return s.tree.at(a).name<s.tree.at(b).name;
        return order[a]<order[b];
    });
    bool reset=!state.page || s.tree.at(state.page).parent!=parent;
    if(reset)state.page=items.empty()?0:items.front();
    auto active=std::find(items.begin(),items.end(),state.page);
    if(active!=items.end())result.selected=int(active-items.begin());
    if(reset)state.anchor=std::max(0,result.selected);
    else{
        // Keep the scroll position relative to the other pages. Changing a
        // child's LayoutOrder removes its old slot and inserts its new slot.
        auto moved=[&](int child){
            auto old=state.order.find(child);
            auto now=order.find(child);
            return !layout.byName && !state.byName && old!=state.order.end() && now!=order.end() && old->second!=now->second;
        };
        for(int i=int(state.sorted.size())-1;i>=0;i--){
            int child=state.sorted[i];
            if((!order.count(child) || moved(child)) && i<=state.anchor)state.anchor-=1;
        }
        for(size_t i=0;i<items.size();i++){
            int child=items[i];
            if((!state.order.count(child) || moved(child)) && i<=state.anchor)state.anchor+=1;
        }
    }
    state.byName=layout.byName;
    state.order=std::move(order);
    state.sorted=items;
    return result;
}
bool flag(lua_State* L,int id,const char* field){
    lua_getref(L,session(L).tree.at(id).ref);
    lua_getref(L,object(L,-1)->fields);
    lua_getfield(L,-1,field);
    bool value=lua_toboolean(L,-1);lua_pop(L,3);return value;
}
GuiBox place(lua_State* L,int layout,int target,const GuiBox& outer,const GuiBox& pivot,GuiBox box){
    auto& s=session(L);
    auto ordered=collect(L,layout);
    auto& state=s.pageStates.at(layout);
    GuiNode spec(L,layout);
    int axis=spec.axis,cross=1-axis;
    double gap=spec.pad.v[0]*outer.size[axis]+outer.scale*spec.pad.v[1];
    if(target==layout){
        auto n=ordered.items.size();
        box.size[axis]=float(n*outer.size[axis]+(n?n-1:0)*gap);
        box.size[cross]=outer.size[cross];
        return box;
    }
    auto at=std::find(ordered.items.begin(),ordered.items.end(),target);
    if(at==ordered.items.end())return box;
    double step=double(at-ordered.items.begin())-state.anchor;
    for(int i=0;i<2;i++){
        box.pos[i]=float(outer.pos[i]+(outer.size[i]-box.size[i])*spec.alignment[i]+
            (i==axis?step*(outer.size[i]+gap):0));
    }
    box=rotateChild(box,pivot);
    s.pageBounds[target]=box;
    return box;
}
}
