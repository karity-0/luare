// Bytecode supplies boundaries only. No instructions in an unvisited arm
// become trace rows. Offsets always refer to verified instruction starts.
FlowPlan& flowPlan(Session& s,const Proto* p){
    if(s.flowProto==p)return *s.currentFlow;
    auto [it,created]=s.flowPlans.try_emplace(p);
    auto& plan=it->second;
    s.flowProto=p;s.currentFlow=&plan;
    if(!created || p->sizecode>262144 || s.flowWords+size_t(p->sizecode)>524288)return plan;
    s.flowWords+=p->sizecode;
    plan.previous.assign(p->sizecode+1,-1);
    plan.back.assign(p->sizecode,-1);
    for(int pc=0;pc<p->sizecode;){
        auto word=p->code[pc];
        auto op=LuauOpcode(LUAU_INSN_OP(word));
        int next=pc+Luau::getOpLength(op);
        if(next<=pc || next>p->sizecode)break;
        plan.previous[next]=pc;
        if(op==LOP_JUMPBACK || op==LOP_FORNLOOP){
            int head=int(Luau::getJumpTarget(word,pc));
            if(head>=0 && head<pc)plan.back[head]=pc;
        }
        pc=next;
    }
    return plan;
}

void closeBlocks(Session& s,ThreadTrace& trace,const Proto* p,int pc,int depth){
    auto& open=trace.openBlocks;
    while(!open.empty()){
        auto& b=s.regions[open.back()];
        if(depth>b.depth)break;
        bool same=depth==b.depth && b.proto==p->bytecodeid;
        if(same && pc>=b.begin && pc<b.end && LUAU_INSN_OP(p->code[pc])!=LOP_RETURN)break;
        if(same && (pc==b.end || pc==b.join || LUAU_INSN_OP(p->code[pc])==LOP_RETURN)){
            b.last=s.events;
            b.closed=true;
        }
        open.pop_back();
    }
}

void observeBlock(lua_State* L,Session& s,ThreadTrace& trace,const Proto* p,int pc,int depth,int priorEvents){
    if(!trace.openBlocks.empty())closeBlocks(s,trace,p,pc,depth);
    if(s.regions.size()>=1200 || depth>128)return;
    auto& plan=flowPlan(s,p);
    if(plan.previous.empty())return;
    const auto& d=trace.decision;
    auto thread=reinterpret_cast<uintptr_t>(L->userdata);
    if(s.events>priorEvents && d.resolvedAt==s.steps && d.proto==p->bytecodeid && d.depth==depth &&
       d.target>d.fall && d.target<p->sizecode && (pc==d.target || pc==d.fall) &&
       d.pc>=0 && d.fall>=0){
        int tail=plan.previous[d.target];
        if(tail>=d.fall){
            auto last=p->code[tail];
            auto op=LuauOpcode(LUAU_INSN_OP(last));
            int dest=op==LOP_JUMP || op==LOP_JUMPBACK?int(Luau::getJumpTarget(last,tail)):-1;
            bool hasElse=op==LOP_JUMP && dest>d.target && dest<p->sizecode && plan.previous[dest]>=0;
            int join=hasElse?dest:d.target;
            bool taken=pc==d.fall;
            FlowRegion b{thread,p->bytecodeid,depth,d.pc,s.events,s.events,0,pc,taken?d.target:join,join};
            b.kind=taken?"then":hasElse?"else":"skip";
            if(op==LOP_JUMPBACK && dest>=0 && dest<=d.pc && plan.back[dest]==tail){
                b.head=dest;
                if(d.fall==tail){
                    auto it=trace.loopStarts.find({depth,dest});
                    if(it!=trace.loopStarts.end() && it->second.first==b.proto){
                        b.kind=pc==tail?"repeat":"until";
                        b.first=it->second.second;
                        b.last=s.events;b.closed=true;
                    }
                }else{
                    b.kind=taken?"while":"exit";
                    if(taken)b.end=tail;
                }
            }
            if(!b.closed && (pc>=b.end || LUAU_INSN_OP(p->code[pc])==LOP_RETURN)){
                b.last=s.events;b.closed=true;
            }
            if(!b.closed)trace.openBlocks.push_back(s.regions.size());
            s.regions.push_back(b);
        }
    }
    int back=plan.back[pc];
    if(back<0 || s.regions.size()>=1200)return;
    auto word=p->code[back];
    if(LUAU_INSN_OP(word)==LOP_JUMPBACK){
        if(trace.loopStarts.size()<128)trace.loopStarts[{depth,pc}]={p->bytecodeid,s.events+1};
    }else if(s.numericSamples<256){
        int index=LUAU_INSN_A(word)+2;
        if(index>=p->maxstacksize || !ttisnumber(L->ci->base+index))return;
        double n=nvalue(L->ci->base+index);
        if(!std::isfinite(n) || std::abs(n)>1e9 || std::trunc(n)!=n)return;
        FlowRegion b{thread,p->bytecodeid,depth,back,0,s.events+1,0,pc,back,back+1};
        b.kind="for";b.index=int(n);
        trace.openBlocks.push_back(s.regions.size());
        s.regions.push_back(b);s.numericSamples++;
    }
}

string regionReport(Session& s){
    string out;
    for(auto& b:s.regions){
        if(!b.closed || b.last<b.first)continue;
        using std::to_string;
        out+=out.empty()?",\"regions\":[":",";
        out+="{\"kind\":"+quote(b.kind,true)+",\"thread\":"+to_string(b.thread)+
            ",\"proto\":"+to_string(b.proto)+",\"pc\":"+to_string(b.pc)+
            ",\"first\":"+to_string(b.first)+",\"last\":"+to_string(b.last)+
            ",\"test\":"+to_string(b.test)+",\"join\":"+to_string(b.join);
        if(b.kind==string_view("for"))out+=",\"index\":"+to_string(b.index);
        out+="}";
    }
    if(!out.empty())out+="]";
    return out;
}
