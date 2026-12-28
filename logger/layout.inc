// Bounded, headless 2D layout. No actual display or window is accessed.
void initGui(lua_State* L,Object* obj,const string& cls){
    auto put=[&](const char* key){property(L,obj,key,-1);lua_pop(L,1);};
    if(isClass(cls,"LayerCollector")){
        lua_pushboolean(L,true);put("Enabled");
        lua_pushboolean(L,true);put("ResetOnSpawn");
        pushDefaultEnum(L,"ZIndexBehavior","Global");put("ZIndexBehavior");
        if(cls=="ScreenGui"){
            lua_pushinteger(L,0);put("DisplayOrder");
            lua_pushboolean(L,false);put("IgnoreGuiInset");
            lua_pushboolean(L,true);put("ClipToDeviceSafeArea");
            pushDefaultEnum(L,"ScreenInsets","CoreUISafeInsets");put("ScreenInsets");
        }
    }
    if(cls=="UIStroke" || isClass(cls,"GuiObject")){
        for(auto& item:guiTransparency){
            if(!appliesToGui(cls,item))continue;
            lua_pushnumber(L,item.initial);
            put(item.name);
        }
    }
    if(isClass(cls,"GuiObject")){
        pushUI(L,{UiKind::Size,{}});put("Size");
        bool button=isClass(cls,"GuiButton") || cls=="TextBox";
        lua_pushboolean(L,button);put("Active");
        lua_pushboolean(L,button || cls=="ScrollingFrame");put("Selectable");
        lua_pushboolean(L,true);put("Interactable");
        lua_pushboolean(L,cls=="ScrollingFrame" || cls=="CanvasGroup");put("ClipsDescendants");
        lua_pushinteger(L,1);put("BorderSizePixel");
        lua_pushinteger(L,1);put("ZIndex");
        pushDefaultEnum(L,"AutomaticSize","None");put("AutomaticSize");
        pushUI(L,{UiKind::Color,{163/255.,162/255.,165/255.}});put("BackgroundColor3");
        pushUI(L,{UiKind::Color,{27/255.,42/255.,53/255.}});put("BorderColor3");
        if(cls=="TextBox" || cls=="TextButton" || cls=="TextLabel"){
            lua_pushinteger(L,8);put("TextSize");
            constexpr float unit=1.f/255;
            pushUI(L,{UiKind::Color,{27*unit,42*unit,53*unit}});put("TextColor3");
        }
        pushUI(L,{UiKind::Size,{}});put("Position");
        pushVec(L,{2,{}});put("AnchorPoint");
        lua_pushboolean(L,true);put("Visible");
        lua_pushinteger(L,0);put("LayoutOrder");
        pushDefaultEnum(L,"SizeConstraint","RelativeXY");put("SizeConstraint");
    }else if(cls=="BillboardGui"){
        pushUI(L,{UiKind::Size,{}});put("Size");
    }else if(cls=="UITextSizeConstraint"){
        lua_pushinteger(L,1);put("MinTextSize");
        lua_pushinteger(L,100);put("MaxTextSize");
    }else if(cls=="UIPadding"){
        for(auto key:{"PaddingLeft","PaddingTop","PaddingRight","PaddingBottom"}){
            pushUI(L,{UiKind::Dimension,{}});put(key);
        }
    }else if(cls=="UIAspectRatioConstraint"){
        lua_pushnumber(L,1);put("AspectRatio");
        pushDefaultEnum(L,"AspectType","FitWithinMaxSize");put("AspectType");
        pushDefaultEnum(L,"DominantAxis","Width");put("DominantAxis");
    }else if(cls=="UISizeConstraint"){
        const float inf=std::numeric_limits<float>::infinity();
        pushVec(L,{2,{}});put("MinSize");
        pushVec(L,{2,{inf,inf}});put("MaxSize");
    }else if(cls=="UIPageLayout"){
        pushUI(L,{UiKind::Dimension,{}});put("Padding");
        pushDefaultEnum(L,"FillDirection","Horizontal");put("FillDirection");
        pushDefaultEnum(L,"SortOrder","Name");put("SortOrder");
        pushDefaultEnum(L,"HorizontalAlignment","Left");put("HorizontalAlignment");
        pushDefaultEnum(L,"VerticalAlignment","Top");put("VerticalAlignment");
        pushDefaultEnum(L,"EasingStyle","Back");put("EasingStyle");
        pushDefaultEnum(L,"EasingDirection","Out");put("EasingDirection");
        lua_pushnumber(L,1);put("TweenTime");
        lua_pushboolean(L,false);put("Circular");
        for(auto field:{"Animated","GamepadInputEnabled","ScrollWheelInputEnabled","TouchInputEnabled"}){
            lua_pushboolean(L,true);put(field);
        }
    }else if(cls=="UIListLayout"){
        pushUI(L,{UiKind::Dimension,{}});put("Padding");
        pushDefaultEnum(L,"FillDirection","Vertical");put("FillDirection");
        pushDefaultEnum(L,"SortOrder","Name");put("SortOrder");
        pushDefaultEnum(L,"HorizontalAlignment","Left");put("HorizontalAlignment");
        pushDefaultEnum(L,"VerticalAlignment","Top");put("VerticalAlignment");
    }
}
struct GuiNode {
    int id;
    UiValue size{UiKind::Size,{}},pos{UiKind::Size},pad{UiKind::Dimension};
    Vec anchor{2,{}};
    double order=0,alignment[2]{};
    bool visible=true,byName=false;
    int axis=1,relative=-1;
    double scale=1,rotation=0;
    bool constrained=false,fitAspect=true,heightDominant=false;
    float aspect=0;
    Vec minimum{2,{}},maximum{2,{}};
    GuiNode(lua_State* L,int value):id(value){
        auto& s=session(L);
        if(++s.layoutWork>65536)stop(s,"layout budget",L);
        lua_getref(L,s.tree.at(id).ref);
        lua_getref(L,object(L,-1)->fields);
        auto dim=[&](const char* key,UiValue& dest){
            lua_getfield(L,-1,key);
            if(auto u=uiValue(L,-1);u && u->kind==dest.kind)dest=*u;
            lua_pop(L,1);
        };
        auto mode=[&](const char* key){
            lua_getfield(L,-1,key);
            auto e=enumHandle(L,-1);
            auto v=e && e->item>=0?itemsDB[e->item].name:string_view{};
            lua_pop(L,1);
            return v;
        };
        if(s.classes.at(id)=="UIListLayout" || s.classes.at(id)=="UIPageLayout"){
            dim("Padding",pad);
            axis=mode("FillDirection")=="Horizontal"?0:1;
            byName=mode("SortOrder")=="Name";
            for(int i=0;i<2;i++){
                auto v=mode(i?"VerticalAlignment":"HorizontalAlignment");
                alignment[i]=v=="Center"?.5:v=="Right" || v=="Bottom"?1:0;
            }
        }else{
            auto constraint=mode("SizeConstraint");
            if(constraint=="RelativeXX")relative=0;
            if(constraint=="RelativeYY")relative=1;
            auto children=s.children.find(id);
            if(children!=s.children.end()){
                bool scaled=false;
                for(int child:children->second){
                    if(++s.layoutWork>65536)stop(s,"layout budget",L);
                    const auto& cls=s.classes.at(child);
                    if(!((cls=="UIScale" && !scaled) || (cls=="UISizeConstraint" && !constrained) ||
                         (cls=="UIAspectRatioConstraint" && !aspect)))continue;
                    lua_getref(L,s.tree.at(child).ref);
                    lua_getref(L,object(L,-1)->fields);
                    if(cls=="UIScale"){
                        lua_getfield(L,-1,"Scale");
                        if(lua_isnumber(L,-1))scale=float(lua_tonumber(L,-1));
                        lua_pop(L,1);
                        scaled=true;
                    }else if(cls=="UIAspectRatioConstraint"){
                        lua_getfield(L,-1,"AspectRatio");
                        aspect=float(lua_tonumber(L,-1));
                        lua_pop(L,1);
                        fitAspect=mode("AspectType")=="FitWithinMaxSize";
                        heightDominant=mode("DominantAxis")=="Height";
                    }else{
                        lua_getfield(L,-1,"MinSize");
                        lua_getfield(L,-2,"MaxSize");
                        auto lo=vec(L,-2),hi=vec(L,-1);
                        if(lo && hi){minimum=*lo;maximum=*hi;constrained=true;}
                        lua_pop(L,2);
                    }
                    lua_pop(L,2);
                    if(scaled && constrained && aspect)break;
                }
            }
            lua_getfield(L,-1,"Rotation");rotation=lua_tonumber(L,-1);lua_pop(L,1);
            dim("Size",size);dim("Position",pos);
            lua_getfield(L,-1,"AnchorPoint");
            if(auto a=vec(L,-1))anchor=*a;
            lua_pop(L,1);
            lua_getfield(L,-1,"Visible");
            visible=lua_isnil(L,-1) || lua_toboolean(L,-1);
            lua_pop(L,1);
            lua_getfield(L,-1,"LayoutOrder");order=lua_tonumber(L,-1);lua_pop(L,1);
        }
        lua_pop(L,2);
    }
    GuiBox resolve(const GuiBox& parent)const{
        GuiBox box;
        box.scale=float(parent.scale*scale);
        box.rotation=float(parent.rotation+rotation);
        // Compose each local rotation before converting a child center.
        float radians=float(rotation)*0.017453292519943295f;
        float c=float(std::cos(double(radians))),sn=float(std::sin(double(radians)));
        box.cosine=parent.cosine*c-parent.sine*sn;
        box.sine=parent.sine*c+parent.cosine*sn;
        for(int i=0;i<2;i++){
            // Resolve in unscaled parent space before applying the full
            // chain. Reusing rounded screen pixels compounds scaling errors.
            float extent=float(parent.localSize[relative<0?i:relative])*float(size.v[2*i]);
            box.localSize[i]=extent+float(size.v[2*i+1]);
            box.size[i]=float(box.localSize[i])*float(box.scale);
            if(constrained){
                box.size[i]=std::max(double(minimum.v[i]),std::min(double(maximum.v[i]),box.size[i]));
                if(box.scale!=0)box.localSize[i]=float(box.size[i]/box.scale);
            }
        }
        // Aspect follows the size clamp regardless of constraint insertion
        // order. Fit uses the limiting dimension, otherwise keep the dominant one.
        if(aspect>0){
            float w=float(box.localSize[0]),h=float(box.localSize[1]);
            bool keepHeight=fitAspect ? w>h*aspect : heightDominant;
            int changed=keepHeight?0:1;
            box.localSize[changed]=keepHeight?h*aspect:w/aspect;
            box.size[changed]=float(box.localSize[changed])*float(box.scale);
        }
        for(int i=0;i<2;i++){
            float offset=float(parent.localSize[i])*float(pos.v[2*i])+float(pos.v[2*i+1]);
            // Resolve the anchor position on screen before subtracting
            // the scaled local pivot. Round through the center as Studio does.
            float half=float(box.size[i])*.5f;
            float pivot=(anchor.v[i]*float(box.localSize[i]))*float(box.scale);
            float position=float(parent.pos[i])+offset*float(parent.scale);
            float center=(position-pivot)+half;
            box.pos[i]=center-half;
        }
        return box;
    }
};
// Insets apply to the children's coordinate system, not the parent's
// reported AbsoluteSize. Both opposing scales use the original dimension.
GuiBox contentBox(lua_State* L,int parent,GuiBox outer){
    auto& s=session(L);
    auto it=s.children.find(parent);
    if(it==s.children.end())return outer;
    for(int child:it->second){
        if(++s.layoutWork>65536)stop(s,"layout budget",L);
        if(s.classes.at(child)!="UIPadding")continue;
        lua_getref(L,s.tree.at(child).ref);
        lua_getref(L,object(L,-1)->fields);
        for(int i=0;i<2;i++){
            auto inset=[&](const char* key){
                lua_getfield(L,-1,key);
                auto u=uiValue(L,-1);
                double pixels=u && u->kind==UiKind::Dimension?
                    outer.size[i]*u->v[0]+outer.scale*u->v[1]:0;
                lua_pop(L,1);
                return pixels;
            };
            double start=inset(i?"PaddingTop":"PaddingLeft");
            double end=inset(i?"PaddingBottom":"PaddingRight");
            outer.pos[i]=float(outer.pos[i]+start);
            outer.size[i]=float(outer.size[i]-start-end);
            if(outer.scale!=0)outer.localSize[i]=float(outer.size[i]/outer.scale);
        }
        lua_pop(L,2);
        break;
    }
    return outer;
}
// Positions are reported as center minus half the unrotated size.
GuiBox rotateChild(GuiBox child,const GuiBox& parent){
    float c=parent.cosine,s=parent.sine;
    if(c==1 && s==0)return child;
    float px=float(parent.pos[0]+parent.size[0]*.5),py=float(parent.pos[1]+parent.size[1]*.5);
    float dx=float(child.pos[0]+child.size[0]*.5)-px,dy=float(child.pos[1]+child.size[1]*.5)-py;
    child.pos[0]=px+(c*dx-s*dy)-float(child.size[0]*.5);
    child.pos[1]=py+(s*dx+c*dy)-float(child.size[1]*.5);
    return child;
}
#include "page_layout.inc"
namespace camera {const ViewInput* currentInput(Session&);}
GuiBox layerBounds(lua_State* L,int id,const string& cls){
    auto& s=session(L);
    GuiBox box;
    double x=800,y=600;
    if(cls=="BillboardGui")x=y=0;
    if(cls=="SurfaceGui"){
        lua_getref(L,s.tree.at(id).ref);
        lua_getref(L,object(L,-1)->fields);
        lua_getfield(L,-1,"CanvasSize");
        if(auto sz=vec(L,-1)){x=sz->v[0];y=sz->v[1];}
        lua_pop(L,3);
    }
    if(cls=="ScreenGui"){
        int parent=s.tree.at(id).parent;
        if(parent && (s.classes.at(parent)=="PlayerGui" || s.classes.at(parent)=="CoreGui")){
            x=box.size[0];y=box.size[1];
            if(auto v=camera::currentInput(s)){
                x=v->width;y=std::max(0,v->height-v->top-v->bottom);
            }
        }else if(auto prev=s.observedBoxes.find(id);prev!=s.observedBoxes.end())return prev->second;
    }
    box.localSize[0]=box.size[0]=x;
    box.localSize[1]=box.size[1]=y;
    return box;
}
GuiBox resolveGui(lua_State* L,int id,int depth=0){
    auto& s=session(L);
    // Recursive lookups always walk the ancestry to enforce the same depth limit.
    if(!depth){
        auto cached=s.layoutCache.find(id);
        if(cached!=s.layoutCache.end())return cached->second;
    }
    if(depth>=64)stop(s,"layout depth",L);
    if(!id || !s.tree.count(id))return {};
    const auto& cls=s.classes.at(id);
    if(cls=="ScreenGui" || cls=="SurfaceGui" || cls=="BillboardGui")return layerBounds(L,id,cls);
    bool content=s.classes.at(id)=="UIListLayout" || s.classes.at(id)=="UIPageLayout";
    if(!content && !isClass(s.classes.at(id),"GuiObject"))return {};
    int parent=s.tree.at(id).parent;
    auto pivot=resolveGui(L,parent,depth+1);
    auto outer=contentBox(L,parent,pivot);
    GuiNode node(L,id);
    auto box=node.resolve(outer);
    if(content)box.size[0]=box.size[1]=0;
    // An unattached GUI root contributes its size and scale to descendants
    // but has no enclosing coordinate system for its own transform.
    if(!parent && depth){
        box.pos[0]=box.pos[1]=box.rotation=0;
        box.cosine=1;box.sine=0;
        return box;
    }
    if(!node.visible || !parent){
        if(s.pageBounds.count(id))return s.pageBounds.at(id);
        return rotateChild(box,pivot);
    }
    auto& children=s.children[parent];
    if((s.layoutWork+=int(children.size()))>65536)stop(s,"layout budget",L);
    int layout=content?id:0;
    if(!content)for(int child:children)if(s.classes.at(child)=="UIListLayout" || s.classes.at(child)=="UIPageLayout"){layout=child;break;}
    if(!layout)return rotateChild(box,pivot);
    if(s.classes.at(layout)=="UIPageLayout")return pages::place(L,layout,id,outer,pivot,box);
    GuiNode list(L,layout);
    int axis=list.axis,cross=1-axis;
    double gap=list.pad.v[0]*outer.size[axis]+outer.scale*list.pad.v[1],total=0,before=0;
    struct Entry {int id;double order;GuiBox bounds;};
    std::vector<Entry> entries;
    int primary=0;
    double widest=0;
    for(int child:children){
        if(s.classes.at(child)=="UIListLayout" && !primary)primary=child;
        if(!isClass(s.classes.at(child),"GuiObject"))continue;
        GuiNode item(L,child);
        if(!item.visible)continue;
        auto resolved=item.resolve(outer);
        widest=std::max(widest,resolved.size[cross]);
        total+=resolved.size[axis]+(entries.empty()?0:gap);
        entries.push_back({child,item.order,resolved});
    }
    GuiBox extent;
    extent.size[axis]=total;
    extent.size[cross]=widest;
    if(content)box=extent;
    bool cache=!depth && layout==primary && entries.size()<=4096;
    if(content && !cache)return box;
    // Changing sort modes keeps the last displayed order for ties. Newly
    // attached siblings have no rank yet and retain their insertion order.
    std::stable_sort(entries.begin(),entries.end(),[&](const Entry& a,const Entry& b){
        const auto& x=s.tree.at(a.id);
        const auto& y=s.tree.at(b.id);
        if(list.byName && x.name!=y.name)return x.name<y.name;
        if(!list.byName && a.order!=b.order)return a.order<b.order;
        return (x.lastLayout==layout?x.layoutRank:SIZE_MAX)<(y.lastLayout==layout?y.layoutRank:SIZE_MAX);
    });
    for(size_t i=0;i<entries.size();++i){
        auto& child=s.tree.at(entries[i].id);
        child.lastLayout=layout;
        child.layoutRank=i;
    }
    if(cache){
        s.layoutCache.clear();
        s.layoutCache.emplace(layout,extent);
    }
    for(auto& item:entries){
        auto& bounds=item.bounds;
        bounds.pos[axis]=float(outer.pos[axis]+(outer.size[axis]-total)*list.alignment[axis]+before);
        bounds.pos[cross]=float(outer.pos[cross]+(outer.size[cross]-bounds.size[cross])*list.alignment[cross]);
        before+=bounds.size[axis]+gap;
        bounds=rotateChild(bounds,pivot);
        if(cache)s.layoutCache.emplace(item.id,bounds);
        if(item.id==id)box=bounds;
    }
    return box;
}
