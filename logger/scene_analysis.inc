// Account for the local DataModel only. Children are grouped by class, not
// by object name. No renderer, Roblox engine heap or asset cache is queried.
namespace sceneAnalysis {
#include "scene_categories.inc"
bool handles(string_view op){
    for(auto name:{"GetInstanceCompositionAsync","GetUnparentedInstancesAsync","GetScriptMemoryAsync",
        "GetAudioMemoryAsync","GetAnimationMemoryAsync","GetCollisionGeometryMemoryAsync","GetTriangleCompositionAsync"})
        if(op==name)return true;
    return false;
}
int category(string_view cls){
    auto it=std::lower_bound(std::begin(buckets),std::end(buckets),cls,
        [](const Bucket& b,string_view key){return b.cls<key;});
    return it!=std::end(buckets) && it->cls==cls?it->index:int(std::size(groups)-1);
}
void objectNode(lua_State* L,string_view name){
    lua_createtable(L,0,3);
    lua_pushlstring(L,name.data(),name.size());lua_setfield(L,-2,"Name");
}
void setSize(lua_State* L,size_t size){
    lua_pushnumber(L,double(size));lua_setfield(L,-2,"Size");
}
void endGroup(lua_State* L,size_t size){
    lua_setfield(L,-2,"Children");
    setSize(L,size);
}
void leaf(lua_State* L,int index,string_view name,size_t n){
    objectNode(L,name);setSize(L,n);lua_rawseti(L,-2,index);
}
using Tally=std::map<string,int>;
int addGroup(lua_State* L,int index,string_view name,const Tally& counts){
    objectNode(L,name);lua_createtable(L,int(counts.size()),0);
    int item=0,total=0;
    for(auto& [key,n]:counts){
        leaf(L,++item,key,n);
        total+=n;
    }
    endGroup(L,total);
    lua_rawseti(L,-2,index);
    return total;
}
string ownerName(lua_State* L){
    auto& s=session(L);
    string result;
    for(int id=s.entryScript;id && s.classes.at(id)!="DataModel";id=s.tree.at(id).parent){
        const auto& state=s.tree.at(id);
        if(result.size()+state.name.size()+1>MiB)stop(s,"scene path budget",L);
        result=state.name+(result.empty()?"":".")+result;
        studioValues::charge(L,result.size());
    }
    return result;
}
void composition(lua_State* L,int service,bool detached){
    auto& s=session(L);
    studioValues::charge(L,128+s.tree.size()*24);
    std::array<Tally,std::size(groups)> values;
    int model=s.tree.at(service).parent;
    if(detached){
        std::unordered_set<int> attached;
        if(model)for(int key:childrenOf(s,model,true))attached.insert(key);
        for(auto& [id,item]:s.tree){
            if(item.scriptOwned && !attached.count(id))++values[0][s.classes.at(id)];
        }
    }else{
        // Traverse from the model once. Do not walk the ancestor chain for
        // every node in a deep hierarchy.
        if(model)for(int id:childrenOf(s,model,true)){
            auto& cls=s.classes.at(id);
            if(serviceName(cls) || !isClass(cls,"Instance"))continue;
            ++values[category(cls)][cls];
        }
    }
    lua_createtable(L,0,0);
    int total=0,count=0;
    for(size_t i=0;i<values.size();i++){
        if(values[i].empty())continue;
        auto label=detached?ownerName(L):string(groups[i]);
        total+=addGroup(L,++count,label,values[i]);
    }
    endGroup(L,total);
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    luaL_checkstack(L,14,"scene analysis");
    auto& s=session(L);
    studioValues::charge(L,384);
    auto name=op.substr(3,op.size()-8);
    size_t scriptBytes=s.heap>s.initialHeap?s.heap-s.initialHeap:0;
    objectNode(L,name);
    if(name=="InstanceComposition" || name=="UnparentedInstances"){
        composition(L,id,name=="UnparentedInstances");
    }else if(name=="TriangleComposition"){
        // This worker issues no draw calls. Mesh storage does not represent
        // submitted triangles, and there is no camera-dependent render pass.
        lua_newtable(L);lua_setfield(L,-2,"Children");
        lua_createtable(L,0,2);
        for(auto key:{"Triangles","Drawcalls"}){lua_pushinteger(L,0);lua_setfield(L,-2,key);}
        lua_setfield(L,-2,"Sizes");
    }else if(name=="ScriptMemory"){
        // Approximate the single input script's footprint by the live Luau
        // allocation delta. Never inspect host process or Studio memory.
        lua_newtable(L);
        auto path=ownerName(L);
        objectNode(L,"Scripts");lua_createtable(L,1,0);
        leaf(L,1,path,scriptBytes);
        endGroup(L,scriptBytes);lua_rawseti(L,-2,1);
        endGroup(L,scriptBytes);
    }else{
        // No decoded engine audio, animation or collision assets are loaded.
        lua_newtable(L);endGroup(L,0);
    }
    resultTable(L,id,call,"analysis");return 1;
}
} // namespace sceneAnalysis
