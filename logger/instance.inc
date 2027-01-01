// Store only explicitly modeled instance metadata. Unknown properties keep proxy behavior.
void property(lua_State* L, Object* obj, const char* key, int value) {
    int index=value<0?lua_gettop(L)+value+1:value;
    lua_getref(L,obj->fields);
    lua_pushvalue(L,index);
    lua_setfield(L,-2,key);
    lua_pop(L,1);
}
// The modeled tree contains only objects observed during this run.
void attach(lua_State* L,int id,int parent) {
    auto& s=session(L);
    auto& obj=s.tree.at(id);
    if (obj.locked) luaL_error(L,"Parent is locked after Destroy");
    for(int p=parent;p && s.tree.count(p);p=s.tree.at(p).parent) {
        if (p==id) luaL_error(L,"cyclic parenting");
        // Destroy locks the old nodes' own Parent, not a newly attached child's.
    }
    if (obj.parent==parent) return;
    obj.lastLayout=0;
    s.unlistedRules.erase(id);
    s.layoutCache.clear();
    if (obj.parent) {
        auto& old=s.children[obj.parent];
        old.erase(std::remove(old.begin(),old.end(),id),old.end());
    }
    obj.parent=parent;
    if (parent) {
        s.children[parent].push_back(id);
        if(s.sceneTime!=s.now){s.sceneTime=s.now;++s.sceneEpoch;}
        obj.sceneJoin=s.sceneEpoch;
    }
}

[[noreturn]] void lockedParent(lua_State* L,int id,int target){
    auto& tree=session(L).tree;
    const auto& v=tree.at(id);
    engineError(L,"The Parent property of %s is locked, current parent: %s, new parent %s",
        v.name.c_str(),v.parent?tree.at(v.parent).name.c_str():"NULL",
        target?tree.at(target).name.c_str():"NULL");
}
void updateMetadata(lua_State* L,int id,string_view name) {
    auto& s=session(L);
    if (!s.tree.count(id)) return;
    if(name=="Parent" && (s.classes.at(id)=="PlayerMouse" || serviceName(s.classes.at(id)))){
        auto next=object(L,3);
        if((!next && lua_isnil(L,3)) || (next && s.tree.count(next->id))){
            int target=next?next->id:0;
            if(target!=s.tree.at(id).parent)lockedParent(L,id,target);
        }
    }
    if (name=="Archivable" && (s.tree.at(id).local || serviceName(s.classes.at(id)))) {
        lua_pushboolean(L,lua_toboolean(L,3));
        lua_replace(L,3);
        s.tree.at(id).archivable=lua_toboolean(L,3);
    } else if (name=="Name") {
        if (lua_isnil(L,3)) { s.tree.at(id).named=false; return; }
        if (lua_type(L,3)!=LUA_TSTRING) luaL_error(L,"expected string Name");
        s.tree.at(id).name=string(bytes(L,3));
        s.tree.at(id).named=true;
        childAvailable(L,id);
    } else if (name=="Parent") {
        auto parent=object(L,3);
        if (!parent && !lua_isnil(L,3)) luaL_error(L,"expected instance Parent or nil");
        attach(L,id,parent?parent->id:0);
        childAvailable(L,id);
    }
}

std::vector<int> childrenOf(Session& s,int id,bool recursive) {
    std::vector<int> result=s.children[id];
    if (recursive) {
        for(size_t i=0;i<result.size();++i) {
            auto child=s.children.find(result[i]);
            if (child!=s.children.end())
                for(int descendant:child->second)result.push_back(descendant);
        }
    }
    return result;
}

// GetDescendants enumerates each subtree in pre-order. Keep recursive
// FindFirstChild on its own path: direct children take precedence there.
std::vector<int> enumerateDescendants(Session& s,int root){
    std::vector<int> result,stack{root};
    while(!stack.empty()){
        int id=stack.back();
        stack.pop_back();
        if(id!=root)result.push_back(id);
        auto it=s.children.find(id);
        if(it!=s.children.end())stack.insert(stack.end(),it->second.rbegin(),it->second.rend());
    }
    return result;
}

int namedChild(Session& s,int id,string_view name) {
    auto it=s.children.find(id);
    if(it!=s.children.end())
        for(int k:it->second)
            if(s.tree.at(k).named && s.tree.at(k).name==name) return k;
    return 0;
}

// A declared legacy method can have its own closure even when its operation
// is identical to today's method. Ordinary lower-initial aliases share one.
template<size_t N>
bool declaresMember(string_view cls,string_view key,const string_view (&entries)[N]){
    if(key.size()>255)return false;
    for(int depth=0;!cls.empty() && depth<64;++depth){
        auto e=catalog(classesDB,cls);
        if(!e)return false;
        string member=string(cls)+"."+string(key);
        if(std::binary_search(std::begin(entries),std::end(entries),string_view(member)))return true;
        cls=e->parent;
    }
    return false;
}
bool declaresMember(string_view cls,string_view key){
    return declaresMember(cls,key,instanceMembers);
}
// The dump includes editor-only properties. Resolve the closest declaration
// before checking visibility, including a subclass overriding a hidden field.
bool nonScriptable(string_view cls,string_view key){
    if(key.size()>255 || key.find('.')!=string_view::npos)return false;
    for(int depth=0;!cls.empty() && depth<64;++depth){
        auto entry=catalog(classesDB,cls);
        if(!entry)break;
        string member=string(cls)+"."+string(key);
        if(std::binary_search(std::begin(instanceProperties),std::end(instanceProperties),string_view(member)))
            return std::binary_search(std::begin(nonScriptableProperties),std::end(nonScriptableProperties),string_view(member));
        cls=entry->parent;
    }
    return false;
}
const PropertyRule* propertyRule(string_view cls,string_view field){
    if(field.size()>255 || field.find('.')!=string_view::npos)return nullptr;
    for(int depth=0;depth<64 && !cls.empty();++depth){
        auto p=catalog(classesDB,cls);
        if(!p)break;
        if(auto rule=catalog(propertyRules,string(cls)+"."+string(field)))return rule;
        cls=p->parent;
    }
    return nullptr;
}
string instanceAlias(const string& cls,string_view key){
    if(key.empty() || key.size()>255 || key.front()<'a' || key.front()>'z')return {};
    string candidate(key);
    candidate[0]-='a'-'A';
    if(declaresMember(cls,candidate))return candidate;
    return {};
}
void resolveInstanceKey(lua_State* L,bool writing=false){
    auto id=object(L,1)->id;
    if(!session(L).tree.count(id))return;
    luaL_checktype(L,2,LUA_TSTRING);
    auto& cls=session(L).classes.at(id);
    if(writing && !declaresMember(cls,bytes(L,2)))return;
    auto key=instanceAlias(cls,bytes(L,2));
    if(!key.empty()){
        lua_pushlstring(L,key.data(),key.size());
        lua_replace(L,2);
    }
}

bool instanceMethod(string_view name) {
    for (auto key:{"QueryDescendants","GetFullName","AddTag","RemoveTag","HasTag","GetTags","IsA","Clone","GetActor","FindFirstDescendant","WaitForChild","FindFirstChild","FindFirstChildOfClass","FindFirstChildWhichIsA",
        "FindFirstAncestor","FindFirstAncestorOfClass","FindFirstAncestorWhichIsA",
        "GetChildren","children","GetDescendants","IsAncestorOf","IsDescendantOf","Destroy","Remove",
        "ClearAllChildren","GetPropertyChangedSignal","GetStyledPropertyChangedSignal","GetAttributeChangedSignal","SetAttribute","GetAttribute","GetAttributes"})
        if (name==key) return true;
    return false;
}

int searchInstance(lua_State* L,int id,string_view method,const string& code) {
    auto& s=session(L);
    if (lua_type(L,2)!=LUA_TSTRING) luaL_error(L,"expected name or class");
    auto query=bytes(L,2);
    bool ancestor=method.find("Ancestor")!=string_view::npos;
    bool exact=method.find("OfClass")!=string_view::npos;
    bool inherited=method.find("WhichIsA")!=string_view::npos;
    auto matches=[&](int key) {
        if (exact) return s.classes.at(key)==query;
        if (inherited) return isClass(s.classes.at(key),query);
        const auto& child=s.tree.at(key);
        return child.named && child.name==query;
    };
    int found=0;
    if (ancestor) {
        for (int k=s.tree.at(id).parent;k && s.tree.count(k);k=s.tree.at(k).parent)
            if (matches(k)) { found=k; break; }
    } else {
        for(int k:childrenOf(s,id,method=="FindFirstDescendant" || (!exact && lua_toboolean(L,3))))
            if(matches(k)) { found=k; break; }
    }
    if (found) lua_getref(L,s.tree.at(found).ref);
    else lua_pushnil(L);
    emit(L,"call",code+" -- modeled: "+(found?s.names.at(found):"nil"));
    return 1;
}

void instance(lua_State*,Object*,const string&,int parent=0,int index=-1);
#include "initial_services.inc"
#include "service_tokens.inc"
bool initialService(string_view cls){
    for(auto row:initialServices)if(row.cls==cls)return true;
    return false;
}
namespace localChat {void initialize(lua_State*);}
namespace clientPlayer {void init(lua_State*,Object*,int peer=0);}
void initializeService(lua_State* L,const string& key,int parent){
    auto& s=session(L);
    instance(L,object(L,-1),key,parent);
    auto id=object(L,-1)->id;
    for(auto row:initialServices)if(key==row.cls && key!=row.name){
        s.tree.at(id).name=string(row.name);
        lua_pushlstring(L,row.name.data(),row.name.size());
        property(L,object(L,-2),"Name",-1);lua_pop(L,1);
        break;
    }
    if(key=="Workspace"){
        lua_pushboolean(L,false);property(L,object(L,-2),"StreamingEnabled",-1);lua_pop(L,1);
    }
    if(key=="GamepadService"){
        lua_pushboolean(L,false);property(L,object(L,-2),"GamepadCursorEnabled",-1);lua_pop(L,1);
    }
    if(key=="UserInputService"){
        pushDefaultEnum(L,"MouseBehavior","Default");property(L,object(L,-2),"MouseBehavior",-1);lua_pop(L,1);
    }
    if(key=="GuiService"){
        auto obj=object(L,-1);
        lua_pushlightuserdata(L,&nilMarker);property(L,obj,"SelectedObject",-1);lua_pop(L,1);
        for(auto name:{"AutoSelectGuiEnabled","CoreGuiNavigationEnabled","GuiNavigationEnabled","TouchControlsEnabled",
                       "MenuIsOpen","IsModalDialog","ReducedMotionEnabled"}){
            string_view field=name;
            lua_pushboolean(L,field!="MenuIsOpen" && field!="IsModalDialog" && field!="ReducedMotionEnabled");
            property(L,obj,name,-1);lua_pop(L,1);
        }
        lua_pushnumber(L,1);property(L,obj,"PreferredTransparency",-1);lua_pop(L,1);
    }
    if(key=="VRService" || key=="UserInputService"){
        auto obj=object(L,-1);
        auto put=[&](const char* name){property(L,obj,name,-1);lua_pop(L,1);};
        lua_pushboolean(L,false);put("VREnabled");
        if(key=="VRService"){
            pushDefaultEnum(L,"VRScaling","World");put("AutomaticScaling");
            pushDefaultEnum(L,"UserCFrame","Head");put("GuiInputUserCFrame");
        }else{
            for(auto name:{"AccelerometerEnabled","GyroscopeEnabled","GamepadEnabled"}){
                lua_pushboolean(L,false);put(name);
            }
        }
    }
    if(key=="ContentProvider"){
        lua_pushinteger(L,0);property(L,object(L,-2),"RequestQueueSize",-1);lua_pop(L,1);
    }
    s.services[key]=lua_ref(L,-1);
    if(s.clientStartup && key=="NetworkClient"){
        int parentIndex=lua_gettop(L);
        makeObject(L,s.names.at(id)+".ClientReplicator");
        instance(L,object(L,-1),"ClientReplicator",parentIndex);
        lua_pop(L,1);
    }
    if(key=="TextChatService")localChat::initialize(L);
    if(key=="LocalizationService"){
        for(auto field:{"RobloxLocaleId","SystemLocaleId"}){
            lua_pushliteral(L,"en-us");property(L,object(L,-2),field,-1);lua_pop(L,1);
        }
    }
    if(key=="Players"){
        int service=lua_gettop(L);
        auto players=object(L,service);
        makeObject(L,s.names.at(id)+".LocalPlayer");
        instance(L,object(L,-1),"Player",service);
        s.localPlayerId=object(L,-1)->id;
        clientPlayer::init(L,object(L,-1));
        property(L,players,"LocalPlayer",-1);
        // WaitForChild and direct indexing must observe the same initial tree.
        int player=lua_gettop(L);
        for(auto child:{"PlayerGui","PlayerScripts","Backpack","StarterGear"}){
            makeObject(L,s.names.at(s.localPlayerId)+"."+child);
            instance(L,object(L,-1),child,player);
            if(string_view(child)=="PlayerGui"){
                auto gui=object(L,-1);
                pushDefaultEnum(L,"ScreenOrientation","LandscapeLeft");property(L,gui,"CurrentScreenOrientation",-1);lua_pop(L,1);
                pushDefaultEnum(L,"ScreenOrientation","LandscapeSensor");property(L,gui,"ScreenOrientation",-1);lua_pop(L,1);
            }
            lua_pop(L,1);
        }
        lua_pop(L,1);
        // Optional offline roster. These are service-owned children, not
        // clones of the client or user-creatable instances.
        for(int peer=1;peer<=s.replayPeers;++peer){
            makeObject(L,{},"peer"+std::to_string(peer));
            instance(L,object(L,-1),"Player",service);
            clientPlayer::init(L,object(L,-1),peer);
            lua_pop(L,1);
        }
    }
}
// Materialize the same initial tree for direct traversal and selectors.
// Already resolved service handles keep their identity and current state.
void ensureModelServices(lua_State* L,int root){
    auto& s=session(L);
    if(s.modelServicesReady || s.classes.at(root)!="DataModel" || s.names.at(root)!="game")return;
    for(auto row:initialServices){
        string name(row.cls);
        if(s.services.count(name) || unavailableService(name) || (s.clientStartup && editOnlyService(name)))continue;
        makeObject(L,"game:GetService("+quote(name)+")");
        initializeService(L,name,1);
        lua_pop(L,1);
    }
    s.modelServicesReady=true;
}
#include "selectors.inc"
// Capture membership before a subtree is detached. Callbacks see committed state.
using TagEvents=std::vector<std::pair<int,int>>;
void deliverTags(lua_State*,const TagEvents&);
bool inModel(const Session& s,int id){
    while(id && s.tree.count(id)){
        if(s.names.at(id)=="game" && s.classes.at(id)=="DataModel")return true;
        id=s.tree.at(id).parent;
    }
    return false;
}
void collectTags(Session& s,TagEvents& out,int id,bool added,bool includeRoot=true){
    if(s.tagSignals.empty())return;
    auto one=[&](int item){
        for(const auto& tag:s.tree.at(item).tags){
            auto found=s.tagSignals.find({tag,added});
            if(found!=s.tagSignals.end())out.emplace_back(found->second.first,item);
        }
    };
    if(includeRoot)one(id);
    for(int item:childrenOf(s,id,true))one(item);
}
string instanceStringArg(lua_State* L,int i){
    if(lua_isnoneornil(L,i))engineError(L,"Argument %d missing or nil",i-1);
    if(lua_isstring(L,i)){
        return string(bytes(L,i));
    }
    if(lua_isboolean(L,i))return lua_toboolean(L,i)?"true":"false";
    if(auto o=object(L,i);o && session(L).tree.count(o->id))return "Instance";
    if(auto e=enumHandle(L,i))return e->item>=0?string(itemsDB[e->item].name):enumLabel(*e);
    if(auto v=vec(L,i)){
        char buffer[LUAI_MAXNUM2STR];
        string result;
        for(int j=0;j<v->dims;++j){
            if(j)result+=", ";
            result.append(buffer,luai_num2str(buffer,v->v[j]));
        }
        return result;
    }
    if(lua_istable(L,i)){
        lua_pushnil(L);
        if(!lua_next(L,i))return "{}";
        lua_pop(L,2);
    }
    return luaL_typename(L,i);
}
void destroyTree(lua_State* L,int id,bool destroy,TagEvents& pending){
    if(!session(L).tagSignals.empty() && inModel(session(L),id))collectTags(session(L),pending,id,false,destroy);
    auto& s=session(L);
    auto nodes=childrenOf(s,id,true);
    s.layoutCache.clear();
    s.children.erase(id);
    if (destroy) nodes.push_back(id);
    for (int k:nodes) {
        auto& child=s.tree.at(k);
        if(child.locked) continue;
        if (k==id) attach(L,k,0);
        child.parent=0;
        if(auto weld=s.seatWelds.find(k);weld!=s.seatWelds.end()){
            lua_getref(L,s.tree.at(weld->second).ref);
            lua_pushlightuserdata(L,&nilMarker);
            property(L,object(L,-2),"Occupant",-1);
            lua_pop(L,2);
            s.seatWelds.erase(weld);
        }
        child.locked=true;
        disconnectOwner(L,k);
        s.children.erase(k);
        lua_getref(L,child.ref);
        lua_pushlightuserdata(L,&nilMarker);
        property(L,object(L,-2),"Parent",-1);
        lua_pop(L,2);
    }
}
int hierarchy(lua_State* L,int id,string_view method,const string& code) {
    auto& s=session(L);
    if (!s.tree.count(id)) return -1;
    if(s.classes.at(id)=="CollectionService"){
        if(method=="GetAllTags"){
            lua_newtable(L);
            std::unordered_set<string> seen;
            int n=0;
            for(const auto& root:s.tree){
                if(s.names.at(root.first)!="game")continue;
                for(int child:childrenOf(s,root.first,true)){
                    for(const auto& t:s.tree.at(child).tags)if(seen.insert(t).second){
                        lua_pushlstring(L,t.data(),t.size());
                        lua_rawseti(L,-2,++n);
                    }
                }
                break;
            }
            for(const auto& entry:s.tagSignals){
                const auto& tag=entry.first.first;
                if(seen.insert(tag).second){
                    lua_pushlstring(L,tag.data(),tag.size());lua_rawseti(L,-2,++n);
                }
            }
            resultTable(L,id,code,"tags");
            return 1;
        }
        if(method=="GetTagged"){
            auto tag=instanceStringArg(L,2);
            lua_newtable(L);
            int n=0;
            // Walk only the current DataModel. Detached clones keep their
            // tags, but must not appear in service queries until parented.
            for(const auto& root:s.tree){
                if(s.names.at(root.first)!="game") continue;
                for(int child:childrenOf(s,root.first,true)){
                    const auto& node=s.tree.at(child);
                    if(std::find(node.tags.begin(),node.tags.end(),tag)==node.tags.end()) continue;
                    lua_getref(L,node.ref);
                    lua_rawseti(L,-2,++n);
                }
                break;
            }
            resultTable(L,id,code,"tagged");
            return 1;
        }
        if((method=="AddTag" || method=="RemoveTag" || method=="GetTags" || method=="HasTag")
           && (lua_gettop(L)>=3 || (method=="GetTags" && lua_gettop(L)>=2))){
            auto receiver=object(L,2);
            if(!receiver || !s.tree.count(receiver->id)){
                if(method=="GetTags"){lua_newtable(L);resultTable(L,id,code,"tags");return 1;}
                emit(L,"call",code);
                if(method=="HasTag"){lua_pushboolean(L,false);return 1;}
                return 0;
            }
            int target=receiver->id;
            lua_remove(L,1);
            id=target;
        }
    }
    if(method=="QueryDescendants")return selectors::run(L,id,code);
    if(method=="GetChildren" || method=="GetDescendants" || method.find("FindFirst")==0)
        ensureModelServices(L,id);
    if(method=="IsLoaded" && s.classes.at(id)=="DataModel"){
        lua_pushboolean(L,s.loaded);
        emit(L,"call",code+(s.loaded?" -- modeled: true":" -- modeled: false"));
        return 1;
    }
    if (method=="GetActor") {
        for(int k=id;k && s.tree.count(k);k=s.tree.at(k).parent){
            if(s.classes.at(k)!="Actor")continue;
            lua_getref(L,s.tree.at(k).ref);
            emit(L,"call",code+" -- modeled: "+s.names.at(k));
            return 1;
        }
        lua_pushnil(L);
        emit(L,"call",code+" -- modeled: nil");
        return 1;
    }
    if (method=="GetFullName") {
        std::vector<int> path;
        for(int k=id;k;k=s.tree.at(k).parent){
            if(k!=id && s.classes.at(k)=="DataModel") break;
            path.push_back(k);
        }
        string name;
        for(auto it=path.rbegin();it!=path.rend();++it) {
            if(it!=path.rbegin()) name+=".";
            name+=s.tree.at(*it).name;
            if(name.size()>MiB) luaL_error(L,"instance path too long");
        }
        lua_pushlstring(L,name.data(),name.size());
        emit(L,"call",code+" -- "+displayString(L,-1,256));
        return 1;
    }
    if (method=="GetTags") {
        const auto& tags=s.tree.at(id).tags;
        lua_createtable(L,int(tags.size()),0);
        int i=0;
        for(const auto& t:tags){
            lua_pushlstring(L,t.data(),t.size());
            lua_rawseti(L,-2,++i);
        }
        resultTable(L,id,code,"tags",s.tree.at(id).tagEvent);
        return 1;
    }
    if (method=="AddTag" || method=="RemoveTag" || method=="HasTag") {
        auto& tags=s.tree.at(id).tags;
        auto tag=instanceStringArg(L,2);
        auto found=std::find(tags.begin(),tags.end(),tag);
        if(method=="HasTag") {
            bool present=found!=tags.end();
            lua_pushboolean(L,present);
            emit(L,"call",code+(present?" -- true":" -- false"));
            return 1;
        }
        bool add=method=="AddTag";
        bool changed=!tag.empty() && (add==(found==tags.end()));
        if(changed && add){
            if(tag.size()+64>16*MiB-s.stateWork)stop(s,"tag storage budget",L);
            s.stateWork+=tag.size()+64;
            tags.emplace_back(tag);
        }else if(changed)tags.erase(found);
        auto& last=s.tree.at(id).tagEvent;
        Sources inputs;
        addProducer(s,inputs,id);
        if(last) inputs.insert(last);
        emit(L,"call",code,-1,originMeta(inputs));
        last=s.events;
        if(changed && !s.tagSignals.empty() && inModel(s,id)){
            auto signal=s.tagSignals.find({tag,add});
            if(signal!=s.tagSignals.end())deliverTags(L,{{signal->second.first,id}});
        }
        return 0;
    }
    if (method=="SetAttribute" || method=="GetAttribute" || method=="GetAttributes") {
        int& ref=s.tree.at(id).attributes;
        if (method!="GetAttributes" && lua_type(L,2)!=LUA_TSTRING)
            luaL_error(L,"expected attribute name");
        if (method=="SetAttribute") {
            int type=lua_type(L,3);
            if (type!=LUA_TNIL && type!=LUA_TSTRING && type!=LUA_TBOOLEAN &&
                type!=LUA_TNUMBER && !vec(L,3) && !uiValue(L,3) &&
                !(sequenceValue(L,3) && sequenceValue(L,3)->count>1) &&
                !(engine(L,3) && engine(L,3)->kind==Frame)) luaL_error(L,"unsupported attribute value");
            if (!ref) {
                lua_newtable(L);
                ref=lua_ref(L,-1);
            } else lua_getref(L,ref);
            lua_pushvalue(L,2);
            lua_rawget(L,-2);
            const bool changed=changedValue(L);
            lua_pop(L,1);
            lua_pushvalue(L,2);
            lua_pushvalue(L,3);
            lua_rawset(L,-3);
            recordChange(L,id,true,changed,code);
            return 0;
        }
        if (method=="GetAttributes") {
            if (!ref) lua_newtable(L);
            else {
                lua_getref(L,ref);
                lua_clonetable(L,-1);
                int copy=lua_gettop(L);
                lua_pushnil(L);
                while(lua_next(L,copy)){
                    if(auto q=sequenceValue(L,-1)){
                        lua_pushvalue(L,-2);
                        pushSequence(L,*q);
                        lua_rawset(L,copy);
                    }
                    lua_pop(L,1);
                }
            }
            resultTable(L,id,code,"attributes");
        } else {
            if (!ref) lua_pushnil(L);
            else {
                lua_getref(L,ref);
                lua_pushvalue(L,2);
                lua_rawget(L,-2);
            }
            if(auto q=sequenceValue(L,-1))pushSequence(L,*q);
            emit(L,"call",code+" -- modeled: "+show(L,-1));
        }
        return 1;
    }
    if (method.find("FindFirst")==0 && instanceMethod(method))
        return searchInstance(L,id,method,code);
    if(s.classes.at(id)=="Players" && (method=="GetPlayerFromCharacter" || method=="GetPlayerByUserId")){
        bool byId=method=="GetPlayerByUserId";
        if(byId && lua_isnoneornil(L,2))engineError(L,"Argument 1 missing or nil");
        double uid=byId?luaL_checknumber(L,2):0;
        int match=0;
        for(int child:childrenOf(s,id,false)){
            if(s.classes.at(child)!="Player")continue;
            lua_getref(L,s.tree.at(child).ref);
            lua_getref(L,object(L,-1)->fields);
            lua_getfield(L,-1,byId?"UserId":"Character");
            bool found=byId?(lua_type(L,-1)==LUA_TNUMBER && lua_tonumber(L,-1)==uid):
                (object(L,2) && lua_rawequal(L,2,-1));
            lua_pop(L,3);
            if(found){match=child;break;}
        }
        if(match)lua_getref(L,s.tree.at(match).ref);else lua_pushnil(L);
        emit(L,"call",code);rememberResult(L,code,true);return 1;
    }
    bool players=method=="GetPlayers" && s.classes.at(id)=="Players";
    if (players || method=="GetChildren" || method=="GetDescendants") {
        auto list=method=="GetDescendants"?enumerateDescendants(s,id):childrenOf(s,id,false);
        lua_createtable(L,int(list.size()),0);
        int i=0;
        for (int child:list) {
            if(players && s.classes.at(child)!="Player")continue;
            lua_getref(L,s.tree.at(child).ref);
            lua_rawseti(L,-2,++i);
        }
        resultTable(L,id,code,players?"players":method=="GetChildren"?"children":"descendants");
        return 1;
    }
    if(method=="IsDescendantOf" || method=="IsAncestorOf") {
        if(lua_isnil(L,2)){
            bool result=method=="IsDescendantOf";
            lua_pushboolean(L,result);
            emit(L,"call",code+(result?" -- true":" -- false"));
            return 1;
        }
        auto other=object(L,2);
        if (!other) luaL_error(L,"missing instance");
        int from=id,to=other->id;
        if(method=="IsAncestorOf") std::swap(from,to);
        bool result=false;
        while(s.tree.count(from)) {
            from=s.tree.at(from).parent;
            if (from==to) {result=true;break;}
        }
        lua_pushboolean(L,result);
        emit(L,"call",code+(result?" -- true":" -- false"));
        return 1;
    }
    if(method=="Remove"){
        // Legacy Remove detaches the entire subtree. It does not lock
        // the nodes or dispose their connections like Destroy does.
        int parent=s.tree.at(id).parent;
        auto nodes=childrenOf(s,id,true);
        nodes.push_back(id);
        TagEvents pending;
        if(!s.tagSignals.empty() && inModel(s,id))collectTags(s,pending,id,false);
        if(parent)attach(L,id,0);
        for(int k:nodes){
            auto& child=s.tree.at(k);
            child.parent=0;
            s.children.erase(k);
            lua_getref(L,child.ref);
            lua_pushlightuserdata(L,&nilMarker);
            property(L,object(L,-2),"Parent",-1);
            lua_pop(L,2);
        }
        s.layoutCache.clear();
        recordChildren(L,parent,false,{id},code);
        deliverTags(L,pending);
        return 0;
    }
    if (method=="Destroy" || method=="ClearAllChildren") {
        int owner=method=="Destroy"?s.tree.at(id).parent:id;
        auto removed=method=="Destroy"?std::vector<int>{id}:childrenOf(s,id,false);
        TagEvents pending;
        destroyTree(L,id,method=="Destroy",pending);
        recordChildren(L,owner,false,removed,code);
        deliverTags(L,pending);
        return 0;
    }
    return -1;
}

int instanceText(lua_State* L){
    auto obj=object(L,1);
    auto& tree=session(L).tree;
    if(!obj || !tree.count(obj->id))luaL_error(L,"expected Instance");
    const auto& name=tree.at(obj->id).name;
    lua_pushlstring(L,name.data(),name.size());
    return 1;
}
void instance(lua_State* L, Object* obj, const string& klass, int parent, int index) {
    auto& s=session(L);
    int absolute=lua_absindex(L,index);
    luaL_getmetatable(L,"KarityInstance");
    lua_setmetatable(L,absolute);
    s.classes[obj->id]=klass;
    s.tree.emplace(obj->id,InstanceState{lua_ref(L,index),klass});
    if(parent && !lua_isnil(L,parent)) {
        auto target=object(L,parent);
        if (!target) luaL_error(L,"expected instance Parent or nil");
        attach(L,obj->id,target->id);
        childAvailable(L,obj->id);
    }
    lua_pushlstring(L,klass.data(),klass.size());
    property(L,obj,"ClassName",-1);
    if(serviceName(klass)){
        bool archivable=klass!="JointsService";
        s.tree.at(obj->id).archivable=archivable;
        lua_pushboolean(L,archivable);
        property(L,obj,"Archivable",-1);
        lua_pop(L,1);
    }
    if(isClass(klass,"ValueBase")){
        s.tree.at(obj->id).name="Value";
        lua_pop(L,1);lua_pushliteral(L,"Value");
    }
    property(L,obj,"Name",-1);
    lua_pop(L,1);
    if(klass=="TestService"){
        lua_pushboolean(L,s.clientStartup);property(L,obj,"Enabled",-1);lua_pop(L,1);
        lua_pushboolean(L,true);property(L,obj,"AutoRuns",-1);lua_pop(L,1);
        lua_pushboolean(L,false);property(L,obj,"ExecuteWithStudioRun",-1);lua_pop(L,1);
    }
    if(isClass(klass,"BaseScript")){
        lua_pushboolean(L,1);
        property(L,obj,"Enabled",-1);
        lua_pop(L,1);
        lua_pushboolean(L,0);
        property(L,obj,"Disabled",-1);
        lua_pop(L,1);
        pushDefaultEnum(L,"RunContext","Legacy");
        property(L,obj,"RunContext",-1);
        lua_pop(L,1);
    }
    if (parent && !lua_isnil(L,parent)) property(L,obj,"Parent",parent);
    else {
        lua_pushlightuserdata(L,&nilMarker);
        property(L,obj,"Parent",-1);
        lua_pop(L,1);
    }
}
void serviceValue(lua_State* L, const string& key, const string& expression, const char* kind, int parent=1) {
    auto& s=session(L);
    auto found=s.services.find(key);
    if (found!=s.services.end()) {
        lua_getref(L,found->second);
        emit(L,kind,kind[0]=='r' ? "do local _ = "+expression+" end" : expression);
        return;
    }
    string label=makeObject(L,{},key);
    initializeService(L,key,parent);
    emit(L,kind,"local "+label+" = "+expression);
    s.producers[object(L,-1)->id]=s.events;
}
