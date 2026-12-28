// Per-object PCG stream using Luau's multiplier and increment. This is a
// local simulation, not a guarantee of bit-identical engine sequences.
uint32_t draw32(uint64_t& state){
    uint64_t old=state;
    state=old*6364136223846793005ULL+105;
    unsigned shift=unsigned(old>>59);
    uint32_t word=uint32_t((old^(old>>18))>>27);
    return (word>>shift)|(word<<((32-shift)&31));
}
double drawFraction(uint64_t& state){
    uint64_t bits=draw32(state);
    bits|=uint64_t(draw32(state))<<32;
    return std::ldexp(double(bits),-64);
}
int pushRandom(lua_State* L,uint64_t state,const string& expr,const string& meta){
    auto& s=session(L);
    auto name=makeObject(L,{},"rng");
    int id=object(L,-1)->id;
    luaL_getmetatable(L,"KarityRandom");
    lua_setmetatable(L,-2);
    s.randoms[id]=state;
    emit(L,"call","local "+name+" = "+expr,-1,",\"simulated\":true"+meta);
    s.producers[id]=s.events;
    return 1;
}
// Avoid out-of-range floating-to-integral conversions, including NaN.
int64_t randomIntegerArgument(double x){
    return x>=-0x1p63 && x<0x1p63?static_cast<int64_t>(x):INT64_MIN;
}
int randomNew(lua_State* L){
    bool automatic=lua_isnoneornil(L,1);
    double seed=automatic?double(session(L).automaticSeeds()>>11):luaL_checknumber(L,1);
    if(std::abs(seed)>9007199254740991.)seed=0;
    // Follow the constructor parameter contract, including negative fractions.
    int64_t normalized=randomIntegerArgument(seed);
    uint64_t state=105+uint64_t(normalized);
    draw32(state);
    return pushRandom(L,state,"Random.new("+arguments(L,1)+")",
        ",\"effective_seed\":"+std::to_string(normalized)+",\"automatic_seed\":"+(automatic?"true":"false"));
}
bool rngMethod(string_view m){
    return m=="Clone" || m=="NextUnitVector" || m=="NextInteger" || m=="NextNumber" || m=="Shuffle";
}
int rngCall(lua_State* L,int id,string_view m,const string& call){
    auto& s=session(L);
    auto& state=s.randoms.at(id);
    Sources inputs;
    addProducer(s,inputs,id);
    if(m=="Clone")return pushRandom(L,state,call,originMeta(inputs));
    if(m=="NextUnitVector"){
        // One 32-bit word per spherical coordinate, azimuth first.
        float angle=6.283185307179586f*std::ldexp(float(draw32(state)),-32);
        float z=std::ldexp(float(draw32(state)),-31)-1.f;
        float r=std::sqrt(std::max(0.f,1.f-z*z));
        auto v=asVec({r*turnTrig(angle,true),r*turnTrig(angle,false),z});
        pushVec(L,v,namedValue(L,call,"vector",0,{},",\"scalar_result\":"+quote(vectorText(v),true)));
        s.producers[id]=s.events;
        return 1;
    }
    if(m=="Shuffle"){
        luaL_checktype(L,2,LUA_TTABLE);
        // #t can stop at an earlier border in a sparse array. Inspect the
        // allocated array only, ignoring unused capacity and hash entries.
        // Finish validation before consuming random draws or swapping values.
        auto array=hvalue(luaA_toobject(L,2));
        if(array->sizearray>262144-s.shuffleWork)stop(s,"shuffle budget",L);
        s.shuffleWork+=array->sizearray;
        int n=0;
        for(int i=0;i<array->sizearray;++i){
            if(ttisnil(array->array+i))continue;
            if(i!=n)luaL_error(L,"array contains a hole");
            if(++n>65536)stop(s,"shuffle budget",L);
        }
        // Validation precedes the first draw. A read-only array of length
        // zero or one needs no swap, otherwise the first write fails.
        if(n>1 && lua_getreadonly(L,2)){
            draw32(state);
            emit(L,"call",call+" -- readonly table",-1,originMeta(inputs)+R"(,"shuffle_failed":true)");
            s.producers[id]=s.events;
            luaL_error(L,"readonly table");
        }
        std::array<unsigned,128> order{};
        const bool recordOrder=s.json && n<=int(order.size());
        if(recordOrder)for(int i=0;i<n;i++)order[i]=i+1;
        // Apply the same permutation to the last complete observed array.
        // Keep the partial-snapshot fallback for unobserved slots.
        auto table=s.tables.find(lua_topointer(L,2));
        std::array<string*,128> entries{};
        bool tracked=table!=s.tables.end() && !table->second.partial && n<=int(entries.size());
        for(int i=1;tracked && i<=n;++i){
            auto& known=table->second.entries;
            auto slot=known.find("["+std::to_string(i)+"]");
            if(slot==known.end())tracked=false;
            else entries[i-1]=&slot->second;
        }
        auto cells=s.sources.cells.find(uintptr_t(array));
        bool follow=cells!=s.sources.cells.end();
        for(int i=n;i>1;i--){
            int j=1+int((uint64_t(i)*draw32(state))>>32);
            lua_rawgeti(L,2,i);lua_rawgeti(L,2,j);
            lua_rawseti(L,2,i);lua_rawseti(L,2,j);
            if(follow && i!=j){
                // Re-key existing cells, including a swap with an untracked slot.
                // No new source cells are allocated and the slot budget is unchanged.
                auto& saved=cells->second;
                auto left=std::to_string(i),right=std::to_string(j);
                auto u=saved.extract(left),v=saved.extract(right);
                if(u){u.key()=right;saved.insert(std::move(u));}
                if(v){v.key()=left;saved.insert(std::move(v));}
            }
            if(recordOrder)std::swap(order[i-1],order[j-1]);
            if(tracked && i!=j)entries[i-1]->swap(*entries[j-1]);
        }
        if(table!=s.tables.end() && table->second.lastEvent)inputs.insert(table->second.lastEvent);
        string meta=originMeta(inputs);
        if(s.json){
            meta+=R"(,"shuffle_length":)"+std::to_string(n);
            if(recordOrder){
                meta+=R"(,"shuffle_order":[)";
                for(int i=0;i<n;++i)meta+=(i?",":"")+std::to_string(order[i]);
                meta+="]";
            }
        }
        emit(L,"call",call,-1,meta);
        if(follow && n>1){
            RegisterSource selection;
            selection.inputs.insert(s.events);
            // The permutation moves the value itself, independently of the later key.
            for(int i=1;i<=n;i++){
                auto cell=cells->second.find(std::to_string(i));
                if(cell!=cells->second.end())cell->second.source.merge(selection,s.retainInputs);
            }
        }
        s.producers[id]=s.events;
        if(table!=s.tables.end())table->second.lastEvent=s.events;
        return 0;
    }
    double a=0,b=1;
    if(m=="NextInteger" || lua_gettop(L)>1){
        a=luaL_checknumber(L,2);b=luaL_checknumber(L,3);
    }
    if(m=="NextInteger"){
        int64_t lower=randomIntegerArgument(a),upper=randomIntegerArgument(b);
        if(lower>upper)std::swap(lower,upper);
        uint64_t width=uint64_t(upper)-uint64_t(lower)+1;
        uint64_t lo=draw32(state),offset;
        if(width<UINT32_MAX)offset=(width*lo)>>32;
        else{
            // Large inclusive ranges consume two draws. Studio truncates
            // each mixed product separately, before summing the offsets.
            uint64_t hi=draw32(state);
            uint64_t whole=width>>32,part=uint32_t(width);
            offset=hi*whole+((hi*part)>>32)+((lo*whole)>>32);
        }
        // Add modulo 2^64 so that intervals spanning zero never overflow.
        uint64_t raw=uint64_t(lower)+offset;
        lua_pushnumber(L,raw<=uint64_t(INT64_MAX)?double(raw):-double(0-raw));
    }else{
        if(a>b)std::swap(a,b);
        double t=drawFraction(state);
        lua_pushnumber(L,a*(1.-t)+b*t);
    }
    emit(L,"call",call,-1,scalarMeta(L)+originMeta(inputs));
    rememberResult(L,call,true);
    s.producers[id]=s.events;
    return 1;
}
