// Object-backed assets are session-local. Never resolve a URI on the host.
namespace editable {
const char* resourceFamily(const string& cls,string_view k){
    if(cls=="AssetService" && (k=="CreateMeshPartAsync" || k=="CreateEditableImageAsync" ||
        k=="CreateEditableMeshAsync" || k=="CreateDataModelContentAsync" || k=="CreateDecalAsync" ||
        k=="CreateTextureAsync" || k=="CreateSurfaceAppearanceAsync"))return "AssetService";
    if(cls=="MeshPart" && k=="GetSurfaceSlotsAsync")return "MeshPart";
    if(cls=="EditableImage" && (k=="DrawImageProjected" || k=="SampleImageProjected"))return "EditableImage";
    return nullptr;
}
int project(lua_State*,int,bool,const string&);
const char* variantName(lua_State* L,int i){
    auto obj=object(L,i);
    if(obj && (session(L).meshes.count(obj->id) || session(L).images.count(obj->id)))return "Object";
    if(contentValue(L,i))return "Content";
    return localData::castName(L,i);
}
void dictionaryArg(lua_State* L,int i){
    if(!lua_istable(L,i) || lua_objlen(L,i)>0)
        engineError(L,"Unable to cast %s to Dictionary",variantName(L,i));
}
void chargeCopy(lua_State* L,const Mesh& m){
    size_t n=sizeof(Mesh);
    for(auto& pool:m.pools){
        work(L,pool.items.size()+pool.freed.size());
        n+=pool.freed.size()*sizeof(Id);
        for(auto& [id,v]:pool.items){
            n+=sizeof(Item)+96+v.corners.size()*sizeof(Corner)+v.bones.size()*sizeof(Id)+v.weights.size()*sizeof(float);
        }
    }
    for(auto& [id,j]:m.joints)n+=sizeof(Joint)+96+j.name.size();
    for(auto& [keys,poses]:m.poses){
        work(L,1+poses.size());
        n+=128+keys.size()*sizeof(int)+poses.size()*sizeof(std::pair<Id,Engine>);
    }
    reserve(L,n);
}
int meshPart(lua_State* L,const Mesh& mesh,const string& call){
    const char* options[]={"CollisionFidelity","RenderFidelity","FluidFidelity"};
    string_view values[]={"Default","Automatic","Automatic"};
    if(!lua_isnoneornil(L,3)){
        lua_pushnil(L);
        while(lua_next(L,3)){
            work(L);
            if(lua_type(L,-2)!=LUA_TSTRING)engineError(L,"Unable to cast Array to Dictionary");
            auto key=bytes(L,-2);
            int i=0;
            while(i<3 && key!=options[i])++i;
            if(i==3)engineError(L,"'%.128s' is not a valid MeshPart creation option",lua_tostring(L,-2));
            int g=descriptorGroup(key),j=-1;
            if(auto e=enumHandle(L,-1);e && e->group==g)j=e->item;
            if(lua_type(L,-1)==LUA_TSTRING)j=itemIndex(g,bytes(L,-1));
            if(j<0)engineError(L,"'%s' should be of type 'Enum.%s'",options[i],options[i]);
            values[i]=itemsDB[j].name;
            if(i==0 && lua_type(L,-1)==LUA_TSTRING && values[i]=="Box")values[i]="Hull";
            lua_pop(L,1);
        }
    }
    if(mesh.pools[Face].items.empty())engineError(L,"Invalid mesh. Cannot create a MeshPart from an empty mesh. Mesh has no faces.");
    auto& vertices=mesh.pools[Vertex].items;
    work(L,vertices.size());
    V3 low{},high{};
    if(!vertices.empty())low=high=vertices.begin()->second.p;
    for(auto& [id,v]:vertices)for(int j=0;j<3;++j){
        low[j]=std::min(low[j],v.p[j]);high[j]=std::max(high[j],v.p[j]);
    }
    auto extent=sub3(high,low);
    for(auto& v:extent)v=std::max(.001,v);
    auto label=makeObject(L,{},"MeshPart");
    auto o=object(L,-1);
    instance(L,o,"MeshPart");localInstance(L,o);initPart(L,o);jointOps::init(L,o,"MeshPart");
    property(L,o,"MeshContent",2);
    pushVec(L,asVec(extent));property(L,o,"MeshSize",-1);property(L,o,"Size",-1);lua_pop(L,1);
    for(int i=0;i<3;++i){
        pushDefaultEnum(L,options[i],values[i]);property(L,o,options[i],-1);lua_pop(L,1);
    }
    emit(L,"call","local "+label+" = "+call);session(L).producers[o->id]=session(L).events;
    return 1;
}
int createMaps(lua_State* L,string_view k,const string& call){
    dictionaryArg(L,2);
    bool surface=k=="CreateSurfaceAppearanceAsync";
    const char* cls=surface?"SurfaceAppearance":k=="CreateDecalAsync"?"Decal":"Texture";
    const char* method=surface?"CreateSurfaceAppearance":k.data();
    const char* inputs[]={"ColorMap","NormalMap","MetalnessMap","RoughnessMap","EmissiveMask"};
    const char* outputs[]={"ColorMapContent","NormalMapContent","MetalnessMapContent","RoughnessMapContent","EmissiveMaskContent"};
    bool any=false;
    int base=lua_gettop(L)+1;
    for(int i=0;i<(surface?5:4);++i){
        const char* key=surface?inputs[i]:i?outputs[i]:"TextureContent";
        lua_pushstring(L,key);lua_rawget(L,2);
        if(lua_isnil(L,-1))continue;
        auto c=contentValue(L,-1);
        if(!c || c->resource<=0 || !session(L).images.count(c->resource))
            engineError(L,"AssetService:%s: %s value should be an EditableImage Content",method,key);
        any=true;
    }
    if(!any)engineError(L,"AssetService:%s: No Content Maps provided",method);
    auto label=makeObject(L,{},cls);
    auto obj=object(L,-1);
    instance(L,obj,cls);localInstance(L,obj);jointOps::init(L,obj,cls);
    for(int i=0;i<(surface?5:4);++i)if(!lua_isnil(L,base+i)){
        property(L,obj,outputs[i],base+i);
        if(!i && !surface)property(L,obj,"TextureContent",base);
    }
    emit(L,"call","local "+label+" = "+call);session(L).producers[obj->id]=session(L).events;
    return 1;
}
// Positive keys refer to live Objects. Negative keys own immutable snapshots;
// the script can only get a fresh editable copy of those bytes.
int snapshot(lua_State* L,int src,const string& call){
    auto& s=session(L);
    if(src<=0)engineError(L,"The input content type is not supported by AssetService::CreateDataModelContentAsync yet!");
    int key=-int(1+s.images.size()+s.meshes.size());
    if(s.images.count(src)){
        auto& im=*s.images.at(src);
        reserve(L,128+im.pixels.size());work(L,im.pixels.size()/4);
        s.images.emplace(key,std::make_shared<Image>(im));
    }else{
        auto& mesh=*s.meshes.at(src);
        chargeCopy(L,mesh);s.meshes.emplace(key,std::make_shared<Mesh>(mesh));
    }
    int name=namedValue(L,"select(2, "+call+")","content");
    pushDefaultEnum(L,"CreateContentResult","Success");pushContent(L,{},name,key);
    return 2;
}
int resourceCall(lua_State* L,int id,const string& cls,string_view k,const string& call){
    if(cls=="EditableImage")return project(L,id,k=="SampleImageProjected",call);
    if(k=="GetSurfaceSlotsAsync")engineError(L,"MeshPart:GetSurfaceSlotsAsync is not yet enabled");
    deviceValues::require(L,2);
    if(k=="CreateDecalAsync" || k=="CreateTextureAsync" || k=="CreateSurfaceAppearanceAsync")return createMaps(L,k,call);
    bool image=k=="CreateEditableImageAsync",part=k=="CreateMeshPartAsync";
    auto content=contentValue(L,2);
    if(!content && lua_type(L,2)!=LUA_TSTRING)engineError(L,"Unable to cast %s to Content",variantName(L,2));
    if(!lua_isnoneornil(L,3))dictionaryArg(L,3);
    if(k=="CreateDataModelContentAsync")return snapshot(L,content?content->resource:0,call);
    if(!content || content->length)engineError(L,"External asset loading is unavailable offline");
    auto& s=session(L);
    int src=content->resource;
    if(!src){
        if(part)engineError(L,"Invalid Content.SourceType (None)");
        engineError(L,"Failed to load %s ",image?"texture":"mesh");
    }
    if(src<0 && image && !s.images.count(src))engineError(L,"Cannot convert non-image Runtime Content to EditableImage.");
    if(src<0 && !image && !s.meshes.count(src)){
        if(part)engineError(L,"CreateMeshPartAsync failed to parse mesh: Error reading mesh data: unknown version");
        engineError(L,"Cannot convert non-mesh Runtime Content to EditableMesh.");
    }
    if(image && !s.images.count(src))
        engineError(L,"AssetService:CreateEditableImageAsync: Object is expected to be an EditableImage");
    if(!image && !s.meshes.count(src)){
        if(part)engineError(L,"Invalid Content.Object. Expected EditableMesh, got Object");
        engineError(L,"AssetService:CreateEditableMeshAsync: Object is expected to be an EditableMesh.");
    }
    if(part)return meshPart(L,*s.meshes.at(src),call);
    bool fixed=true;
    if(!image && !lua_isnoneornil(L,3)){
        lua_pushliteral(L,"FixedSize");lua_rawget(L,3);
        if(!lua_isnil(L,-1)){
            if(!lua_isboolean(L,-1))engineError(L,"AssetService:CreateEditableMeshAsync: FixedSize Val should be a bool");
            fixed=lua_toboolean(L,-1);
        }
        lua_pop(L,1);
    }
    if(image){
        size_t n=s.images.at(src)->pixels.size();
        reserve(L,n+sizeof(Image));work(L,n/4);
    }else chargeCopy(L,*s.meshes.at(src));
    auto label=makeObject(L,{},image?"image":"mesh");
    auto o=object(L,-1);
    instance(L,o,image?"EditableImage":"EditableMesh");
    s.tree.at(o->id).local=true;
    if(image){
        auto copy=std::make_shared<Image>(*s.images.at(src));
        s.images.emplace(o->id,copy);
        pushVec(L,Vec{2,{float(copy->width),float(copy->height)}});property(L,o,"Size",-1);
    }else{
        s.meshes.emplace(o->id,std::make_shared<Mesh>(*s.meshes.at(src)));
        lua_pushboolean(L,fixed);property(L,o,"FixedSize",-1);
    }
    lua_pop(L,1);
    emit(L,"call","local "+label+" = "+call);s.producers[o->id]=s.events;
    return 1;
}
} // namespace editable
