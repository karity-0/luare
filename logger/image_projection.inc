// Project a local mesh into an image, or sample it with the inverse mapping.
// Pixel centers are tested against a clipped triangle, never the entire UV domain.
namespace editable {
struct Projection {
    V3 center,dir,up,right,size;
    double fade;
    int blend,lock;
    bool sample;
    V3 plane(V3 p)const{
        V3 d=sub3(p,center);
        return {.5+inner3(d,right)/size[0],.5-inner3(d,up)/size[1],inner3(d,dir)/size[2]};
    }
};
void projectedPixel(Image& dst,int x,int y,Pixel src,int blend,int lock,float fade){
    if(fade>=1){paint(dst,x,y,src,blend,lock);return;}
    auto out=dst.pixels.data()+4*(y*dst.width+x);
    auto locked=[&](int j){return (lock==2 && j==3) || (lock==3 && j!=3);};
    float alpha=fade*src[3]/255.f;
    if(blend==3 || blend==7){
        for(int j=0;j<4;++j)if(!locked(j)){
            int amount=int(src[j]*(j==3?fade:alpha));
            out[j]=byte(blend==3?out[j]+amount:out[j]-amount);
        }
        return;
    }
    if(blend==4){
        // Multiply attenuates the factor before the single rounding step.
        for(int j=0;j<4;++j)if(!locked(j))out[j]=byte(std::ceil(out[j]*(1.-fade*(255-src[j])/255.)));
        return;
    }
    if(blend==6){
        V3 n;
        for(int j=0;j<3;++j)n[j]=std::floor(src[j]*alpha+out[j]*(1-alpha))-127.5;
        n=normalized(n);
        for(int j=0;j<3;++j)if(!locked(j))out[j]=byte(128+127.5*n[j]);
        if(!locked(3))out[3]=byte(src[3]*alpha+out[3]*(1-alpha));
        return;
    }
    Pixel before;
    std::memcpy(before.data(),out,4);
    paint(dst,x,y,src,blend,lock);
    for(int j=0;j<4;++j)if(!locked(j)){
        if(blend>=8)out[j]=byte(before[j]+std::trunc((out[j]-before[j])*fade));
        else out[j]=byte(out[j]*fade+before[j]*(1-fade));
    }
}
void raster(lua_State* L,Image& dst,const Image& source,Mesh& mesh,const Projection& pr){
    work(L,mesh.pools[Face].items.size());
    // Snapshot a self-projection before writing the destination.
    const auto& data=source.pixels;
    std::vector<unsigned char> copy;
    if(&source==&dst){
        work(L,data.size()/4);copy=data;
    }
    const auto* pixels=copy.empty()?data.data():copy.data();
    std::vector<float> depth;
    if(pr.sample){
        size_t n=size_t(dst.width)*dst.height;
        work(L,n);depth.assign(n,2);
    }
    for(auto& [id,face]:mesh.pools[Face].items){
        auto& corners=face.corners;
        work(L,corners.size());
        for(size_t k=2;k<corners.size();++k){
            V3 p[3],uv[3],screen[3];
            for(int j=0;j<3;++j){
                auto& c=corners[j?k-2+j:0];
                p[j]=checked(L,mesh,c[0],Vertex).p;
                uv[j]=checked(L,mesh,c[3],UV).p;
                screen[j]=pr.plane(p[j]);
            }
            V3 normal=normalized(cross3(sub3(p[1],p[0]),sub3(p[2],p[0])));
            double facing=-inner3(normal,pr.dir);
            if(!(facing>0))continue;
            double fade=1;
            if(pr.fade<90 && pr.fade>=0)
                fade=std::min(1.,facing/std::cos(pr.fade*.017453292519943295));
            const V3* a=pr.sample?screen:uv;
            V3 u=sub3(a[1],a[0]),v=sub3(a[2],a[0]);
            double det=u[0]*v[1]-u[1]*v[0];
            if(!std::isfinite(det) || det==0)continue;
            int lo[2],hi[2];
            for(int j=0;j<2;++j){
                int span=j?dst.height:dst.width;
                lo[j]=int(std::clamp(std::min({a[0][j],a[1][j],a[2][j]}),0.,1.)*span);
                hi[j]=int(std::ceil(std::clamp(std::max({a[0][j],a[1][j],a[2][j]}),0.,1.)*span));
            }
            work(L,size_t(hi[0]-lo[0])*(hi[1]-lo[1]));
            for(int y=lo[1];y<hi[1];++y)for(int x=lo[0];x<hi[0];++x){
                double dx=(x+.5)/dst.width-a[0][0],dy=(y+.5)/dst.height-a[0][1];
                double b=(dx*v[1]-dy*v[0])/det,c=(dy*u[0]-dx*u[1])/det;
                if(!(b>=-1e-9 && c>=-1e-9 && b+c<=1+1e-9))continue;
                V3 w{1-b-c,b,c};
                V3 q=pr.sample?baryPoint(screen[0],screen[1],screen[2],w):pr.plane(baryPoint(p[0],p[1],p[2],w));
                if(!(std::abs(q[2])<=.5))continue;
                if(pr.sample){
                    auto& d=depth[y*dst.width+x];
                    if(float(q[2])>=d)continue;
                    d=float(q[2]);
                    q=baryPoint(uv[0],uv[1],uv[2],w);
                }else if(!(q[0]>0 && q[0]<1 && q[1]>0 && q[1]<1))continue;
                if(!std::isfinite(q[0]) || !std::isfinite(q[1]))continue;
                int sx=std::min(source.width-1,int(std::clamp(float(q[0]),0.f,1.f)*source.width));
                int sy=std::min(source.height-1,int(std::clamp(float(q[1]),0.f,1.f)*source.height));
                Pixel pixel;
                std::memcpy(pixel.data(),pixels+4*(sy*source.width+sx),4);
                // Drawing includes shared edges in both faces. Sampling keeps
                // the closest face. Apply angle falloff before saturation.
                projectedPixel(dst,x,y,pixel,pr.blend,pr.lock,float(fade));
            }
        }
    }
}
int project(lua_State* L,int id,bool sample,const string& call){
    int config=sample?5:4;
    deviceValues::require(L,config);
    auto& s=session(L);
    auto mesh=object(L,2);
    if(!mesh)engineError(L,"Unable to cast value to Object");
    dictionaryArg(L,config-1);dictionaryArg(L,config);
    auto field=[&](int i,const char* key){
        lua_pushstring(L,key);lua_rawget(L,i);
    };
    auto param=[&](const char* key){
        field(config-1,key);
        auto v=vec(L,-1);
        if(!v || v->dims!=3)engineError(L,"EditableImage::DrawImageProjected Param ProjectionParams, is missing %s",key);
        V3 p=readV(L,-1);lua_pop(L,1);return p;
    };
    Projection pr{};
    pr.sample=sample;
    pr.dir=param("Direction");pr.up=param("Up");
    pr.center=param("Position");pr.size=param("Size");
    auto missing=[&](const char* key){
        engineError(L,"EditableImage::DrawImageProjected Param %s, is missing %s",
            sample?"SampleImageProjectedBrushConfig":"BrushConfig",key);
    };
    auto scalar=[&](const char* key){
        field(config,key);
        bool flag=lua_isboolean(L,-1);
        if(!flag && lua_type(L,-1)!=LUA_TNUMBER)missing(key);
        double value=flag?lua_toboolean(L,-1):lua_tonumber(L,-1);lua_pop(L,1);
        return value;
    };
    auto choice=[&](const char* key,const char* group){
        field(config,key);
        auto e=enumHandle(L,-1);
        int value=1;
        if(e && e->item>=0 && e->group==descriptorGroup(group))value=itemsDB[e->item].value;
        else if(sample)missing(key);
        lua_pop(L,1);return value;
    };
    if(!sample)field(config,"Decal");
    auto src=object(L,sample?3:-1);
    if(!src || !s.images.count(src->id)){
        if(!sample)missing("Decal");
        if(src)engineError(L,"SampleImageProjected: sourceTexture is nil");
        engineError(L,"Unable to cast value to Object");
    }
    if(!sample)lua_pop(L,1);
    pr.lock=choice("AlphaBlendType","ImageAlphaType");
    pr.blend=choice("ColorBlendType","ImageCombineType");
    pr.fade=scalar("FadeAngle");
    if(!sample)scalar("BlendIntensity"); // Validated even for modes where Studio ignores this field.
    if(!s.meshes.count(mesh->id))
        engineError(L,"%s: projectionSource must be an EditableMesh or WrapTextureTransfer",sample?"SampleImageProjected":"DrawImageProjected");
    for(double n:pr.size)if(!n)engineError(L,"Projection size cannot be 0 in any dimension.");
    for(double n:pr.size)if(n<0){
        if(sample)engineError(L,"Projection size cannot be negative in any dimension.");
        return result(L,call,0);
    }
    pr.right=normalized(cross3(pr.dir,pr.up));
    if(sample){
        if(!len3(pr.dir))engineError(L,"Projection Direction Vector cannot be zero");
        if(!len3(pr.up))engineError(L,"Projection Up Vector cannot be zero");
        if(!len3(pr.right))engineError(L,"Projection Up and Direction Vectors cannot be parallel");
    }
    pr.up=cross3(pr.right,pr.dir);
    if(!s.images.count(id))engineError(L,"Expected EditableImage");
    raster(L,*s.images.at(id),*s.images.at(src->id),*s.meshes.at(mesh->id),pr);
    return result(L,call,0);
}
} // namespace editable
