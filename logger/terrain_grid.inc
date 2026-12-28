// Bounded sparse terrain. Coordinates and simulated material state stay in
// this trace. No host world, renderer, or external asset is consulted.
namespace terrainGrid {
constexpr string_view materials[]={
    "Air","Water","Grass","Slate","Concrete","Brick","Sand","WoodPlanks","Rock",
    "Glacier","Snow","Sandstone","Mud","Basalt","Ground","CrackedLava","Asphalt",
    "Cobblestone","Ice","LeafyGrass","Salt","Limestone","Pavement"
};
bool handles(string_view k){
    for(auto op:{"ReadVoxels","WriteVoxels","ReadVoxelChannels","WriteVoxelChannels",
        "Clear","CountCells","FillRegion","ReplaceMaterial","FillBlock","FillBall",
        "FillCylinder","FillWedge","GetCell","SetCell","SetCells","GetWaterCell",
        "SetWaterCell","CopyRegion","PasteRegion","AutowedgeCell","AutowedgeCells",
        "GetMaterialSlot","SetMaterialSlot","ResetMaterialSlot",
        "WorldToCellPreferSolid","WorldToCellPreferEmpty"})if(k==op)return true;
    return false;
}
int slotFor(string_view name){
    for(int i=0;i<int(std::size(materials));++i)if(name==materials[i])return i;
    return 2;
}
int material(lua_State* L,int i){
    if(lua_istable(L,i))engineError(L,"Unable to cast %s to Material",localData::castName(L,i));
    return slotFor(itemsDB[deviceValues::item(L,i,"Material")].name);
}
void pushMaterial(lua_State* L,int index){pushDefaultEnum(L,"Material",materials[index]);}
int visible(const Voxel& v){return v.amount?v.solid:v.water?1:0;}
int level(const Voxel& v){return v.amount?v.amount:v.water;}
Voxel single(int slot,int amount){
    if(!amount || !slot)return {};
    if(slot==1)return {0,0,amount};
    return {slot,amount,0};
}
Voxel get(const Grid& g,const Cell& p){
    auto found=g.cells.find(p);
    return found==g.cells.end()?Voxel{}:found->second;
}
void put(Grid& g,const Cell& p,Voxel v){
    // Each 8x8x8 chunk estimates its own occupied cell count in pairs.
    Cell block;
    for(int i=0;i<3;i++)block[i]=int(std::floor(p[i]/8.));
    int& volume=g.volumes[block];
    g.count-=2*((volume+511)/512);
    volume+=level(v)-level(get(g,p));
    g.count+=2*((volume+511)/512);
    if(!volume)g.volumes.erase(block);
    if(!level(v))g.cells.erase(p);
    else g.cells[p]=v;
}
double number(lua_State* L,int i){
    deviceValues::require(L,i);
    if(lua_isboolean(L,i))return lua_toboolean(L,i);
    if(!lua_isnumber(L,i))engineError(L,"Unable to cast %s to float",localData::castName(L,i));
    return float(lua_tonumber(L,i));
}
V3 point(lua_State* L,int i){
    deviceValues::require(L,i);
    auto v=vec(L,i);
    if(!v || v->dims!=3)engineError(L,"Unable to cast %s to Vector3",localData::castName(L,i));
    return {v->v[0],v->v[1],v->v[2]};
}
void limit(lua_State* L,size_t units){
    auto& g=session(L).terrain;
    if(units>1048576 || (g.work+=units)>1048576)stop(session(L),"terrain work budget",L);
}
size_t reserve(lua_State* L,const Bounds& b,bool tables=false){
    size_t total=1;
    for(int n:b.size){
        if(n<0 || n>65536)engineError(L,"Region is too large");
        total*=size_t(n);
    }
    if(total>262144 || (tables && (total>65536 || size_t(b.size[0])*(1+b.size[1])>65536)))
        stop(session(L),"terrain region budget",L);
    limit(L,total+(tables?size_t(b.size[0])*(1+b.size[1]):0));
    return total;
}
int coordinate(lua_State* L,double v){
    if(!std::isfinite(v) || std::abs(v)>10000000.)engineError(L,"Region is too large");
    return int(v);
}
Bounds region(lua_State* L){
    if(number(L,3)!=4)engineError(L,"Resolution has to be 4");
    deviceValues::require(L,2);
    auto v=engine(L,2);
    if(!v || v->kind!=Box)engineError(L,"Unable to cast %s to Region3",localData::castName(L,2));
    Bounds b;
    for(int i=0;i<3;i++){
        b.start[i]=coordinate(L,v->p[i]*.25);
        b.size[i]=coordinate(L,v->d[i]*.25)-b.start[i];
    }
    return b;
}
Bounds oldRegion(lua_State* L){
    deviceValues::require(L,2);
    auto v=geometryValue(L,2);
    if(!v || v->kind!=GeometryKind::Region)engineError(L,"Unable to cast %s to Region3int16",localData::castName(L,2));
    Bounds b;
    for(int i=0;i<3;i++){
        b.start[i]=v->bounds[0].v[i];
        b.size[i]=v->bounds[1].v[i]-b.start[i]+1;
    }
    return b;
}
template<class Fn>void each(const Bounds& b,Fn fn){
    if(!b.size[0] || !b.size[1] || !b.size[2])return;
    for(int x=0;x<b.size[0];++x)for(int y=0;y<b.size[1];++y)for(int z=0;z<b.size[2];++z)
        fn(Cell{b.start[0]+x,b.start[1]+y,b.start[2]+z});
}
void size(lua_State* L,const Bounds& b){
    pushVec(L,{3,{float(b.size[0]),float(b.size[1]),float(b.size[2])}});
}
enum Channel {Material,Occupancy,Liquid};
constexpr const char* channelNames[]={"SolidMaterial","SolidOccupancy","LiquidOccupancy"};
int channel(lua_State* L,const string& name){
    for(int i=0;i<3;i++)if(name==channelNames[i])return i;
    engineError(L,"Unknown channel id '%s'",name.c_str());
    return -1;
}
void array(lua_State* L,const Grid& g,const Bounds& b,int ch,bool channels){
    lua_createtable(L,b.size[0],channels?0:1);
    if(!channels){size(L,b);lua_setfield(L,-2,"Size");}
    for(int x=0;x<b.size[0];x++){
        lua_createtable(L,b.size[1],0);
        for(int y=0;y<b.size[1];y++){
            lua_createtable(L,b.size[2],0);
            for(int z=0;z<b.size[2];z++){
                auto v=get(g,{b.start[0]+x,b.start[1]+y,b.start[2]+z});
                if(ch==Material)pushMaterial(L,channels?v.solid:visible(v));
                else if(channels)lua_pushnumber(L,std::min(ch==Liquid?v.water:v.amount,255)/255.);
                else lua_pushnumber(L,level(v)/256.);
                lua_rawseti(L,-2,z+1);
            }
            lua_rawseti(L,-2,y+1);
        }
        lua_rawseti(L,-2,x+1);
    }
}
int read(lua_State* L,int id,bool channels,const string& call){
    auto& g=session(L).terrain;
    Bounds b=region(L);
    reserve(L,b,true);
    if(!channels){
        array(L,g,b,Material,false);array(L,g,b,Occupancy,false);
        auto& s=session(L);
        auto m=fresh(s,"materials"),o=fresh(s,"occupancy");
        emit(L,"call","local "+m+", "+o+" = "+call);
        rememberResult(L,call,true,2);
        return 2;
    }
    if(!lua_istable(L,4) || !lua_objlen(L,4))engineError(L,"Argument 3 must be array of channel ids");
    bool wanted[3]{};
    limit(L,lua_objlen(L,4));
    for(int i=1;i<=lua_objlen(L,4);++i){
        lua_rawgeti(L,4,i);
        int ch=channel(L,instanceStringArg(L,lua_gettop(L)));
        wanted[ch]=true;lua_pop(L,1);
    }
    lua_newtable(L);size(L,b);lua_setfield(L,-2,"Size");
    for(int ch=0;ch<3;ch++)if(wanted[ch]){
        array(L,g,b,ch,true);lua_setfield(L,-2,channelNames[ch]);
    }
    resultTable(L,id,call,"channels");return 1;
}
// Validate a complete write before committing any cell. Never invoke guest
// metamethods while traversing a three-dimensional array.
int quantize(double raw,bool channels){
    if(!std::isfinite(raw))return 0;
    if(channels){
        int n=int(std::fmod(std::trunc(std::fmod(raw,256.)*255.),256.));
        n=(n+256)%256;
        return n==255?256:n;
    }
    return raw<=0?0:std::max(1,int(std::round(std::min(1.,raw)*256)));
}
void unpack(lua_State* L,int index,const Bounds& b,int ch,bool channels,std::vector<Voxel>& values){
    const char* op=channels?"WriteVoxelChannels":"WriteVoxels";
    string name=channels?channelNames[ch]:ch==Material?"materials":"occupancy";
    auto check=[&](int table,int axis,int x=0,int y=0){
        if(lua_istable(L,table) && lua_objlen(L,table)==b.size[axis])return;
        string arg=name;
        if(x)arg+="["+std::to_string(x)+"]";
        if(y)arg+="["+std::to_string(y)+"]";
        string dimensions=std::to_string(b.size[axis]);
        for(int i=axis+1;i<3;i++)dimensions+="x"+std::to_string(b.size[i]);
        if(axis==2)dimensions+="-element";
        engineError(L,"Bad argument %s to '%s' (%s array expected)",arg.c_str(),op,dimensions.c_str());
    };
    check(index,0);
    size_t n=0;
    for(int x=1;x<=b.size[0];++x){
        lua_rawgeti(L,index,x);check(-1,1,x);
        for(int y=1;y<=b.size[1];++y){
            lua_rawgeti(L,-1,y);check(-1,2,x,y);
            for(int z=1;z<=b.size[2];++z){
                lua_rawgeti(L,-1,z);
                auto& v=values[n++];
                if(ch==Material){
                    auto e=enumHandle(L,-1);
                    if(!e || e->group!=descriptorGroup("Material") || e->item<0)
                        luaL_error(L,"Bad argument %s[%d][%d][%d] to '%s' (Enum.Material expected, got %s)",
                            name.c_str(),x,y,z,op,luaL_typename(L,-1));
                    v.solid=slotFor(itemsDB[e->item].name);
                }else{
                    if(!lua_isnumber(L,-1))
                        luaL_error(L,"Bad argument %s[%d][%d][%d] to '%s' (number expected, got %s)",
                            name.c_str(),x,y,z,op,luaL_typename(L,-1));
                    (ch==Liquid?v.water:v.amount)=quantize(lua_tonumber(L,-1),channels);
                }
                lua_pop(L,1);
            }
            lua_pop(L,1);
        }
        lua_pop(L,1);
    }
}
int write(lua_State* L,bool channels,const string& call){
    auto& g=session(L).terrain;
    Bounds b=region(L);
    std::vector<Voxel> values(reserve(L,b,true));
    size_t n=0;
    if(channels){
        if(!lua_istable(L,4))engineError(L,"No valid channel data provided");
        each(b,[&](Cell p){values[n++]=get(g,p);});
        bool any=false;
        for(int it=0;(it=lua_rawiter(L,4,it))>=0;){
            any=true;
            auto key=instanceStringArg(L,lua_gettop(L)-1);
            int ch=channel(L,key);
            unpack(L,lua_gettop(L),b,ch,true,values);
            lua_pop(L,2);
        }
        if(!any)engineError(L,"No valid channel data provided");
    }else{
        unpack(L,4,b,Material,false,values);
        unpack(L,5,b,Occupancy,false,values);
    }
    n=0;
    each(b,[&](Cell p){
        Voxel v=values[n++];
        if(!channels)v=single(v.solid,v.amount);
        else if(v.solid==1)v=single(1,v.amount);
        else{
            if(!v.amount || !v.solid)v.amount=v.solid=0;
            if(v.amount==256)v.water=0;
        }
        put(g,p,v);
    });
    return scene::done(L,call);
}
int legacy(lua_State* L,string_view op,const string& call){
    auto& g=session(L).terrain;
    bool many=op=="SetCells" || op=="AutowedgeCells";
    Bounds b;
    if(many)b=oldRegion(L);
    else{
        b.size={1,1,1};
        for(int i=0;i<3;i++)b.start[i]=environmentValues::cell(rigQuery::numberArg(L,i+2));
    }
    reserve(L,b);
    if(op=="GetWaterCell" || op=="GetCell"){
        auto v=get(g,b.start);
        if(op=="GetWaterCell"){
            lua_pushboolean(L,v.water>0);
            pushDefaultEnum(L,"WaterForce","None");pushDefaultEnum(L,"WaterDirection","NegX");
        }else{
            constexpr const char* names[]={"Empty","Water","Grass","Granite","Cement","Brick","Sand","WoodPlank",
                "Grass","Grass","Grass","RedPlastic","Grass","Grass","Grass","Grass","Asphalt",
                "Grass","BluePlastic","Grass","Grass","Grass","MossyStone"};
            int q=level(v);
            pushDefaultEnum(L,"CellMaterial",q<44?"Empty":names[visible(v)]);
            pushDefaultEnum(L,"CellBlock",q<44 || q>=214?"Solid":q<86?"CornerWedge":q<129?"VerticalWedge":"InverseCornerWedge");
            pushDefaultEnum(L,"CellOrientation","NegZ");
        }
        emit(L,"call",call);rememberResult(L,call,true,3);return 3;
    }
    if(op=="AutowedgeCell"){lua_pushboolean(L,false);return scene::returned(L,call);}
    if(op=="AutowedgeCells")return scene::done(L,call);
    Voxel v;
    if(op=="SetWaterCell"){
        deviceValues::item(L,5,"WaterForce");deviceValues::item(L,6,"WaterDirection");
        v=single(1,256);
    }else{
        int i=many?3:5;
        auto name=itemsDB[deviceValues::item(L,i,"CellMaterial")].name;
        auto block=itemsDB[deviceValues::item(L,i+1,"CellBlock")].name;
        deviceValues::item(L,i+2,"CellOrientation");
        int slot=name=="Empty"?0:name=="Granite"?3:name=="WoodPlank" || name=="WoodLog"?7:
            name=="Gravel"?16:name=="MossyStone"?22:name=="RedPlastic"?11:name=="BluePlastic"?18:
            name=="Iron" || name=="Aluminum" || name=="Gold" || name=="CinderBlock" || name=="Cement"?4:
            slotFor(name);
        v=single(slot,block=="Solid"?256:block=="CornerWedge"?86:block=="InverseCornerWedge"?171:128);
    }
    each(b,[&](Cell p){put(g,p,v);});
    return scene::done(L,call);
}
int copyRegion(lua_State* L,bool paste,const string& call){
    auto& s=session(L);auto& g=s.terrain;
    if(!paste){
        Bounds b=oldRegion(L);
        Snapshot out{b,{}};
        out.data.reserve(reserve(L,b));
        each(b,[&](Cell p){out.data.push_back(get(g,p));});
        auto name=makeObject(L,{},"terrainRegion");
        auto obj=object(L,-1);
        instance(L,obj,"TerrainRegion");
        localInstance(L,obj);
        size(L,b);property(L,obj,"SizeInCells",-1);lua_pop(L,1);
        g.saved.emplace(obj->id,std::move(out));
        emit(L,"call","local "+name+" = "+call);
        s.producers[obj->id]=s.events;return 1;
    }
    deviceValues::require(L,4);
    auto to=shortVector(L,3);
    if(!to || to->dims!=3)engineError(L,"Unable to cast %s to Vector3int16",localData::castName(L,3));
    int id=scene::instanceArg(L,2,"TerrainRegion");
    if(!g.saved.count(id))engineError(L,"No terrain region data");
    const auto& out=g.saved.at(id);
    auto b=out.region;reserve(L,b);
    std::copy_n(to->v,3,b.start.begin());
    bool empty=lua_toboolean(L,4);
    size_t n=0;
    each(b,[&](Cell p){
        auto v=out.data[n++];
        if(empty || level(v))put(g,p,v);
    });
    return scene::done(L,call);
}
int prefer(lua_State* L,bool solid,const string& call){
    auto& g=session(L).terrain;
    auto v=point(L,2);
    Cell base;
    for(int i=0;i<3;i++)base[i]=environmentValues::cell(std::floor(v[i]/4.));
    auto best=base;
    auto wanted=[&](Cell c){return (level(get(g,c))>=128)==solid;};
    if(!wanted(base)){
        limit(L,27);
        double minimum=std::numeric_limits<double>::infinity();
        for(int x=-1;x<=1;x++)for(int y=-1;y<=1;y++)for(int z=-1;z<=1;z++){
            Cell cell{base[0]+x,base[1]+y,base[2]+z};
            if(!wanted(cell))continue;
            double score=0;
            for(int i=0;i<3;i++){
                double delta=(4.*cell[i]+2)-v[i];
                score+=delta*delta;
            }
            if(score<minimum){best=cell;minimum=score;}
        }
    }
    return vectorResult(L,{double(best[0]),double(best[1]),double(best[2])},call);
}
int slots(lua_State* L,string_view op,const string& call){
    int index=rigQuery::numberArg(L,2);
    if(index<0 || index>=64)engineError(L,"slotIndex is out of range");
    auto& s=session(L);
    auto& table=s.terrain.slots;
    if(op=="GetMaterialSlot"){
        int key=index;
        V3 rgb{};
        if(table.count(index)){
            const auto& slot=table.at(index);key=slot.material;
            if(key<0)return scene::done(L,call);
            rgb=slot.tint;
        }else if(index>=int(std::size(materials)))return scene::done(L,call);
        else if(index>=2){
            int val=itemsDB[itemIndex(descriptorGroup("Material"),materials[index])].value;
            if(s.terrainColors.count(val))rgb=s.terrainColors.at(val);
            else for(const auto& p:environmentValues::palette)if(materials[index]==p.name){
                rgb={p.r/255.,p.g/255.,p.b/255.};break;
            }
        }
        pushMaterial(L,key);lua_pushliteral(L,"");editable::color(L,rgb);
        emit(L,"call",call);rememberResult(L,call,true,3);return 3;
    }
    if(index<2)engineError(L,op=="ResetMaterialSlot"?"Air and water slots cannot be reset":"Air and water slots cannot be set");
    if(op=="ResetMaterialSlot")table[index]={-1,{}};
    else{
        auto key=itemsDB[deviceValues::item(L,3,"Material")].name;
        int base=slotFor(key);
        if(base<2)engineError(L,"Custom air and water slots cannot be set");
        if(materials[base]!=key)engineError(L,"baseMaterial is not a terrain material");
        string variant=instanceStringArg(L,4);
        if(!variant.empty())engineError(L,"MaterialVariant '%s' not found for the specified base material",variant.c_str());
        table[index]={base,editable::rgb(L,5)};
    }
    return scene::done(L,call);
}
int fill(lua_State* L,string_view k,const string& call){
    auto& g=session(L).terrain;
    if(k=="FillRegion" || k=="ReplaceMaterial"){
        Bounds b=region(L);reserve(L,b);
        int a=material(L,4),to=k=="FillRegion"?a:material(L,5);
        each(b,[&](Cell p){
            auto v=get(g,p);
            if(k=="FillRegion")put(g,p,single(to,256));
            else if(visible(v)==a)put(g,p,single(to,a==0?256:level(v)));
        });
        return scene::done(L,call);
    }
    bool ball=k=="FillBall",cylinder=k=="FillCylinder",wedge=k=="FillWedge";
    Engine transform;
    V3 half{};
    if(ball){
        transform.p=point(L,2);
        half.fill(number(L,3));
    }else{
        deviceValues::require(L,2);
        auto cf=engine(L,2);
        if(!cf || cf->kind!=Frame)engineError(L,"Unable to cast %s to CoordinateFrame",localData::castName(L,2));
        transform=*cf;
        if(cylinder){
            double height=number(L,3),radius=number(L,4);
            half={radius,height*.5,radius};
        }else half=times3(point(L,3),.5);
    }
    int m=material(L,cylinder?5:4);
    Bounds b;
    for(int i=0;i<3;i++){
        if(!std::isfinite(half[i]))engineError(L,"Region is too large");
        if(half[i]<0 || (!ball && half[i]==0))return scene::done(L,call);
        double width=0;
        for(int j=0;j<3;j++)width+=std::abs(transform.r[j][i])*half[j];
        b.start[i]=coordinate(L,std::floor((transform.p[i]-width)*.25));
        b.size[i]=coordinate(L,std::ceil((transform.p[i]+width)*.25))-b.start[i];
    }
    reserve(L,b);
    auto inv=transposed(transform.r);
    // Cylinders are rasterized about the center of their cell-aligned bounds.
    if(cylinder)for(int i=0;i<3;i++)transform.p[i]=4.*b.start[i]+2.*b.size[i];
    each(b,[&](Cell p){
        V3 center{p[0]*4.+2,p[1]*4.+2,p[2]*4.+2};
        V3 q=rotate3(inv,sub3(center,transform.p));
        double factor=1;
        if(ball)factor=(half[0]-std::sqrt(inner3(q,q)))*.25+.5;
        else if(cylinder){
            if(std::abs(q[1])>half[1])return;
            factor=(half[0]-std::hypot(q[0],q[2]))*.25;
        }else{
            for(int i=0;i<(wedge?1:3);i++){
                double axis=std::min(half[i]*2,half[i]+2-std::abs(q[i]));
                factor=std::min(factor,axis*.25);
            }
            if(wedge){
                if(std::abs(q[1])>half[1] || std::abs(q[2])>half[2])return;
                float rise=float(half[1]/half[2]);
                float height=(float(q[2])-2.f)*rise-(float(q[1])-2.f);
                factor=std::min(factor,double(height)*.25);
            }
        }
        if(!(factor>0))return;
        float scaled=float(std::min(factor,1.))*255.f;
        int amount=cylinder?int(scaled)+1:int(std::round(scaled))+1;
        if(cylinder && amount==1)return;
        auto old=get(g,p);
        int before=level(old);
        if(!m){
            int remaining=std::min(before,257-amount);
            if(amount>=before)remaining=0;
            put(g,p,single(visible(old),remaining));
        }else if(m==1 && old.amount)return;
        else if(amount>=before)put(g,p,single(m,amount));
    });
    return scene::done(L,call);
}
int invoke(lua_State* L,int id,string_view op,const string& call){
    auto& g=session(L).terrain;
    if(op=="Clear"){
        g.cells.clear();g.volumes.clear();g.count=0;
        return scene::done(L,call);
    }
    if(op=="CountCells"){
        lua_pushinteger(L,g.count);
        return scene::returned(L,call);
    }
    if(op=="ReadVoxels" || op=="ReadVoxelChannels")return read(L,id,op=="ReadVoxelChannels",call);
    if(op=="WriteVoxels" || op=="WriteVoxelChannels")return write(L,op=="WriteVoxelChannels",call);
    if(op=="CopyRegion" || op=="PasteRegion")return copyRegion(L,op=="PasteRegion",call);
    if(op=="WorldToCellPreferEmpty" || op=="WorldToCellPreferSolid")return prefer(L,op=="WorldToCellPreferSolid",call);
    if(op=="GetMaterialSlot" || op=="SetMaterialSlot" || op=="ResetMaterialSlot")return slots(L,op,call);
    if(op.substr(0,4)=="Fill" || op=="ReplaceMaterial")return fill(L,op,call);
    return legacy(L,op,call);
}
}
