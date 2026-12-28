namespace pages {
bool handles(const string& cls,string_view k){
    if(k=="ApplyLayout" || k=="SetCustomSortFunction")return isClass(cls,"UIGridStyleLayout");
    return cls=="UIPageLayout" && (k=="Next" || k=="Previous" || k=="JumpTo" || k=="JumpToIndex");
}
int read(lua_State* L,int id,const string& path){
    collect(L,id);
    auto& s=session(L);
    int current=s.pageStates.at(id).page;
    if(current)lua_getref(L,s.tree.at(current).ref);
    else lua_pushnil(L);
    emit(L,"read","do local _ = "+path+" end");
    return 1;
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    auto& s=session(L);
    if(op=="SetCustomSortFunction"){
        if(!lua_isnoneornil(L,2) && !lua_isfunction(L,2))
            engineError(L,"Unable to cast %s to Function",deviceValues::typeName(L,2));
        localData::replace(L,s.layoutCallbacks[id],lua_isnoneornil(L,2)?0:2);
        s.layoutCache.clear();return scene::done(L,call);
    }
    if(op=="ApplyLayout"){
        s.layoutCache.clear();
        if(s.classes.at(id)=="UIPageLayout")collect(L,id);
        return scene::done(L,call);
    }
    auto order=collect(L,id);
    auto& state=s.pageStates.at(id);
    int n=int(order.items.size()),index=order.selected;
    double requested=0;
    if(op=="JumpToIndex"){
        deviceValues::require(L,2);
        if(!lua_isboolean(L,2) && !lua_isnumber(L,2))
            engineError(L,"Unable to cast %s to int",deviceValues::typeName(L,2));
        double i=lua_isboolean(L,2)?lua_toboolean(L,2):std::round(lua_tonumber(L,2));
        if(n && std::isfinite(i)){requested=std::clamp(i,-2147483648.,2147483647.);index=(int(std::fmod(requested,n))+n)%n;}
    }else if(op=="JumpTo"){
        if(lua_isnone(L,2))engineError(L,"Argument 1 missing or nil");
        auto o=object(L,2);
        if(!o && !lua_isnil(L,2))engineError(L,"Unable to cast value to Object");
        if(!state.page)return scene::done(L,call);
        if(!o || !s.tree.count(o->id))engineError(L,"nil Instance passed to PageLayout JumpTo");
        int target=o->id;
        if(!isClass(s.classes.at(target),"GuiObject"))
            engineError(L,"%s passed to PageLayout JumpTo is not a GuiObject",s.tree.at(target).name.c_str());
        auto it=std::find(order.items.begin(),order.items.end(),target);
        if(it==order.items.end())
            engineError(L,"%s passed to PageLayout JumpTo is not part of the layout",s.tree.at(target).name.c_str());
        index=int(it-order.items.begin());
    }else if(index>=0){
        index+=op=="Next"?1:-1;
        if(flag(L,id,"Circular"))index=(index+n)%n;
    }
    if(index<0 || index>=n || state.page==order.items[index])return scene::done(L,call);
    state.page=order.items[index];
    // A detached, animated layout selects immediately, but there is no
    // renderer to advance its scroll position.
    if(!flag(L,id,"Animated") || inModel(s,id)){
        if(!flag(L,id,"Circular"))state.anchor+=index-std::fmod(state.anchor,n);
        else if((op=="Next" || op=="Previous") && std::fmod(std::fmod(state.anchor,n)+n,n)==order.selected)
            state.anchor+=op=="Next"?1:-1;
        else{
            // Circular movement carries the scroll offset across the end.
            double at=std::fmod(state.anchor,n);
            double to=op=="JumpToIndex"?requested:index;
            if(at==0 && to==n-1)to=-1;
            else if(at==n-1 && to==0)to=n;
            state.anchor+=to-at;
        }
    }
    s.layoutCache.clear();
    publishProperties(L,id,{"CurrentPage"},false,0,0,[&](const string& meta){emit(L,"call",call,-1,meta);});
    return 0;
}
}
