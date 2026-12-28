// Capture values before a conditional instruction. Determine the truth value
// only from a witnessed successor; never call Lua, a comparator or tostring.
string BranchTail::Value::text() const {
    if(kind==LUA_TNIL)return "nil";
    if(kind==LUA_TNUMBER)return numberText(scalar);
    if(kind==LUA_TBOOLEAN)return scalar?"true":"false";
    return reg<0?"<constant>":"r"+std::to_string(reg);
}
#ifdef LOGGER_ISOLATED
// Group the rolling window only when a run stops. Each comparison must have
// a witnessed successor. Never infer termination from one operand changing.
string BranchTail::ByteAudit::json() const {
    if(reads.empty())return {};
    string out=R"(,"byte_history":{"reads":)"+std::to_string(count)+
        R"(,"evictions":)"+std::to_string(evictions)+R"(,"invalidations":)"+std::to_string(invalidations)+
        R"(,"recent":[)";
    size_t start=count-std::min(count,reads.size());
    for(size_t i=start;i<count;++i){
        const auto& r=reads[i%reads.size()];
        if(i!=start)out+=",";
        out+=R"({"step":)"+std::to_string(r.step)+R"(,"created":)"+(r.birth?std::to_string(r.birth):"null")+R"(,"writers":[)";
        for(unsigned j=0;j<r.width;++j){
            if(j)out+=",";
            out+=r.writers[j]?std::to_string(r.writers[j]):"null";
        }
        out+="]}";
    }
    out+=R"(],"copies":[)";
    bool comma=false;
    for(const auto& b:copies){
        if(comma)out+=",";
        comma=true;
        out+=R"({"step":)"+std::to_string(b.step)+R"(,"source_created":)"+
            (b.sourceBirth?std::to_string(b.sourceBirth):"null")+"}";
    }
    return out+"]}";
}
string BranchTail::branchWindow() const {
    if(branches.empty() || !count)return bytes.json();
    size_t first=count-std::min(count,branches.size());
    string out=R"(,"branch_window":[)";
    for(size_t i=first;i<count;++i){
        const auto& t=branches[i%branches.size()];
        if(i!=first)out+=",";
        string pred=t.symbol?t.left.text()+t.symbol+t.right.text():"truthy("+t.left.text()+")";
        out+=R"({"step":)"+std::to_string(t.step)+R"(,"thread":)"+std::to_string(t.thread)+
             R"(,"proto":)"+std::to_string(t.proto)+R"(,"depth":)"+std::to_string(t.depth)+
             R"(,"pc":)"+std::to_string(t.pc)+R"(,"predicate":)"+quote(pred,true)+
             R"(,"result":)"+(t.result?"true":"false")+R"(,"successor":)"+
             std::to_string(t.result!=t.inverted?t.target:t.fall)+"}";
    }
    // IDs denote address equality within this suffix only. Never emit
    // pointers, table contents, strings from the guest, or constant data.
    size_t start=std::max(firstStep,lastStep-std::min(lastStep,accesses.size())+1);
    out+=R"(],"access_start":)"+std::to_string(start)+R"(,"access_window":[)";
    std::map<uintptr_t,size_t> ids;
    for(size_t step=start;step<=lastStep;++step){
        const auto& r=accesses[(step-1)%accesses.size()];
        if(step!=start)out+=",";
        out+="["+std::to_string(r.thread)+","+std::to_string(r.proto)+","+std::to_string(r.depth)+","+
            std::to_string(r.pc)+","+std::to_string(r.op)+","+std::to_string(r.a);
        if(r.op==LOP_MOVE || r.op==LOP_GETTABLE || r.op==LOP_SETTABLE ||
           r.op==LOP_GETTABLEN || r.op==LOP_SETTABLEN || r.op==LOP_GETUPVAL || r.op==LOP_SETUPVAL)
            out+=","+std::to_string(r.b);
        if(r.table){
            auto id=ids.try_emplace(r.table,ids.size()+1).first->second;
            out+=","+std::to_string(id)+","+std::to_string(r.index);
        }
        out+="]";
    }
    out+="]";
    // Z on the reversed instruction window. Detect recurring control flow
    // even when counters change. This does not imply identical VM states.
    const size_t n=lastStep>=start?lastStep-start+1:0;
    auto same=[&](size_t i,size_t j){
        const auto& x=accesses[(lastStep-1-i)%accesses.size()];
        const auto& y=accesses[(lastStep-1-j)%accesses.size()];
        return x.thread==y.thread && x.depth==y.depth && x.proto==y.proto &&
               x.pc==y.pc && x.op==y.op;
    };
    std::vector<size_t> z(n);
    size_t period=0,span=0;
    for(size_t i=1,left=0,right=0;i<n;++i){
        if(i<right)z[i]=std::min(right-i,z[i-left]);
        while(i+z[i]<n && same(z[i],i+z[i]))++z[i];
        if(i+z[i]>right){left=i;right=i+z[i];}
        if(z[i]>=2*i && i+z[i]>span){period=i;span=i+z[i];}
    }
    if(period){
        size_t from=lastStep-span+1;
        out+=R"(,"control_flow_repeat":{"period":)"+std::to_string(period)+
             R"(,"first_observed":)"+std::to_string(from)+
             R"(,"last_observed":)"+std::to_string(lastStep)+
             R"(,"whole_cycles":)"+std::to_string(span/period)+
             R"(,"reaches_window_start":)"+(from==start?"true":"false")+"}";
    }
    return out+bytes.json();
}
string BranchTail::trends() const {
    if(numericCount<4)return {};
    struct Site {
        const Test *first=nullptr,*last=nullptr;
        unsigned hits=0,yes=0,leftUp=0,leftDown=0,rightUp=0,rightDown=0;
        bool monotone() const {
            return (leftUp!=leftDown && (!leftUp || !leftDown)) ||
                   (rightUp!=rightDown && (!rightUp || !rightDown));
        }
    };
    std::map<std::array<uintptr_t,4>,Site> sites;
    size_t start=numericCount-std::min(numericCount,numbers.size());
    for(size_t i=start;i<numericCount;i++){
        const auto& t=numbers[i%numbers.size()];
        auto& site=sites[{t.thread,uintptr_t(t.depth),uintptr_t(t.proto),uintptr_t(t.pc)}];
        if(!site.last)site.first=&t;
        else{
            site.leftUp+=t.left.scalar>site.last->left.scalar;
            site.leftDown+=t.left.scalar<site.last->left.scalar;
            site.rightUp+=t.right.scalar>site.last->right.scalar;
            site.rightDown+=t.right.scalar<site.last->right.scalar;
        }
        site.last=&t;
        site.yes+=t.result;
        ++site.hits;
    }
    std::vector<Site> changed;
    for(const auto& pair:sites){
        auto& x=pair.second;
        if(x.hits>=4 && (x.leftUp || x.leftDown || x.rightUp || x.rightDown))changed.push_back(x);
    }
    std::sort(changed.begin(),changed.end(),[](const Site& a,const Site& b){
        if(a.monotone()!=b.monotone())return a.monotone();
        return a.last->step>b.last->step;
    });
    string out=R"(,"numeric_window":{"samples":)"+std::to_string(numericCount-start)+
        R"(,"sites":)"+std::to_string(sites.size())+R"(,"varying":)"+std::to_string(changed.size())+
        R"(,"comparisons":[)";
    auto pred=[](const Test& t){return quote(t.left.text()+t.symbol+t.right.text(),true);};
    for(size_t i=0;i<std::min<size_t>(12,changed.size());++i){
        const auto& x=changed[i];
        auto& t=*x.last;
        if(i)out+=",";
        out+=R"({"thread":)"+std::to_string(t.thread)+R"(,"depth":)"+std::to_string(t.depth)+
             R"(,"proto":)"+std::to_string(t.proto)+R"(,"pc":)"+std::to_string(t.pc)+
             R"(,"first":)"+std::to_string(x.first->step)+R"(,"last":)"+std::to_string(t.step)+
             R"(,"from":)"+pred(*x.first)+R"(,"to":)"+pred(t)+
             R"(,"hits":)"+std::to_string(x.hits)+R"(,"yes":)"+std::to_string(x.yes)+
             R"(,"left_up":)"+std::to_string(x.leftUp)+R"(,"left_down":)"+std::to_string(x.leftDown)+
             R"(,"right_up":)"+std::to_string(x.rightUp)+R"(,"right_down":)"+std::to_string(x.rightDown)+"}";
    }
    return out+"]}";
}
#endif
string BranchTail::json() const {
    if(!count)return {};
    string out=",\"recent_conditions\":[";
    size_t first=count>capacity?count-capacity:0;
    for(size_t i=first;i<count;++i){
        const auto& t=rows[i%capacity];
        string pred=t.symbol?t.left.text()+t.symbol+t.right.text():"truthy("+t.left.text()+")";
        if(i!=first)out+=",";
        out+="{\"step\":"+std::to_string(t.step)+",\"thread\":"+std::to_string(t.thread)+
             ",\"proto\":"+std::to_string(t.proto)+",\"pc\":"+std::to_string(t.pc)+
             ",\"depth\":"+std::to_string(t.depth)+",\"predicate\":"+quote(pred,true)+
             ",\"result\":"+(t.result?"true":"false")+"}";
    }
    return out+"]";
}

string conditionValue(Session& s,const TValue* value){
    if(ttisnil(value))return "nil";
    if(ttisboolean(value))return bvalue(value)?"true":"false";
    if(ttisnumber(value))return numberText(nvalue(value));
    if(ttisstring(value)){
        string_view text(svalue(value),tsvalue(value)->len);
        if(text.size()>64)return quote(text.substr(0,64))+"…";
        return quote(text);
    }
    if(ttisvector(value)){
        auto v=vvalue(value);
        return vectorText({3,{v[0],v[1],v[2]}});
    }
    if(ttisuserdata(value)){
        const auto* u=uvalue(value);
        if(u->tag==EnumTag && u->len==sizeof(EnumHandle))return enumLabel(*reinterpret_cast<const EnumHandle*>(u->data));
        if(u->tag==ProxyTag && u->len==sizeof(Object)){
            const auto* obj=reinterpret_cast<const Object*>(u->data);
            auto it=s.names.find(obj->id);
            if(it!=s.names.end())return it->second;
        }
        if(u->tag==VectorTag && u->len==sizeof(Vec)){
            auto v=vectorCopy(s,value,*reinterpret_cast<const Vec*>(u->data));
            return v.nameIndex?s.valueNames.at(v.nameIndex-1):vectorText(v);
        }
        if(u->tag==EngineTag && u->len==sizeof(Engine))return engineText(s,*reinterpret_cast<const Engine*>(u->data));
        if(u->tag==UiTag && u->len==sizeof(UiValue))return uiText(s,*reinterpret_cast<const UiValue*>(u->data));
    }
    return ttistable(value)?"<table>":ttisfunction(value)?"<function>":ttisthread(value)?"<thread>":"<value>";
}

// Track observed transfers only. Never invoke a table metamethod or retain
// a GC pointer for dereference. Reused table addresses lose old entries.
void resumeInputs(Session& s,const CallInfo* frame,int topSize,uintptr_t thread,int depth,int pc){
    auto& f=s.sources;
    int proto=frame->p->bytecodeid;
    bool same=s.recent.thread==thread;
    bool linear=same && s.recent.depth==depth && s.recent.proto==proto &&
        (s.nextReadPC==pc || (s.recent.fall>=0 && s.recent.target==pc));
    // FORNPREP jumps past an empty loop. FORNLOOP falls through on
    // completion. Retire only the loop's own registers on either exit.
    if(linear && s.readCount && s.recent.pc>=0 && s.recent.pc<frame->p->sizecode &&
       ((s.recent.opcode==LOP_FORNPREP && pc==s.recent.target) ||
        (s.recent.opcode==LOP_FORNLOOP && pc==s.recent.fall))){
        int base=LUAU_INSN_A(frame->p->code[s.recent.pc]);
        for(int i=s.readCount-1;i>=0;--i){
            if(s.readSlots[i].reg<base || s.readSlots[i].reg>base+2)continue;
            --s.readCount;
            if(i!=s.readCount)s.readSlots[i]=std::move(s.readSlots[s.readCount]);
        }
    }
    // The fast path skips the fallback CALL. Commit only on its actual
    // continuation; a fallback will stage its own access at the real CALL.
    if(same && depth==s.recent.depth && proto==s.recent.proto && s.recent.pc>=0 &&
       s.recent.pc<pc && s.recent.opcode>=0 && Luau::isFastCall(LuauOpcode(s.recent.opcode))){
        auto fast=frame->p->code[s.recent.pc];
        int fallback=s.recent.pc+1+LUAU_INSN_C(fast);
        if(fallback<pc && fallback<frame->p->sizecode){
            auto word=frame->p->code[fallback];
            auto op=LuauOpcode(LUAU_INSN_OP(word));
            if((op==LOP_CALL || op==LOP_CALLFB) && fallback+int(Luau::getOpLength(op))==pc){
                // The VM skipped the fallback argument moves and call. Only
                // registers below the result base can survive the call.
                linear=true;
                int first=LUAU_INSN_A(word);
                for(int i=s.readCount-1;i>=0;--i)if(s.readSlots[i].reg>=first){
                    --s.readCount;
                    if(i!=s.readCount)s.readSlots[i]=std::move(s.readSlots[s.readCount]);
                }
            }
        }
    }
    if(f.arrayInit){
        auto& init=*f.arrayInit;
        if(same && depth==s.recent.depth && proto==s.recent.proto && pc==init.after){
            if(init.clear)f.eraseTable(init.clear);
            else if(init.dest>=0 && init.dest<topSize && ttistable(frame->base+init.dest)){
                auto tab=hvalue(frame->base+init.dest);
                auto id=uintptr_t(tab);
                f.eraseTable(id);
                if(init.value && tab->sizearray>0 && init.value->matches(tab->array)){
                    size_t n=size_t(tab->sizearray);
                    size_t keep=std::min(n,f.room(id));
                    if(keep){
                        auto& cells=f.cells[id];
                        for(size_t j=0;j<keep;++j)cells.emplace(std::to_string(j+1),*init.value);
                        f.added(keep);
                        f.writes+=int(keep);
                    }
                    if(n>keep)f.dropCells(id,n-keep);
                }
            }
        }
        f.arrayInit.reset();
    }
    if(f.raw){
        auto& r=*f.raw;
        if(same && depth==s.recent.depth && proto==s.recent.proto && pc==r.after){
            linear=true;
            auto it=f.cells.find(r.id);
            // Commit only on a witnessed successful return. Move snapshots
            // by slot, even if adjacent entries have identical values.
            if(r.shift && it!=f.cells.end()){
                auto& slots=it->second;
                size_t previous=slots.size();
                if(r.shift<0){
                    auto removed=slots.find(r.key);
                    if(removed!=slots.end()){
                        if(r.dest>=0){
                            f.load=removed->second;
                            f.load->source.reg=r.dest;
                        }
                        slots.erase(removed);
                    }
                }
                if(r.first<=r.last){
                    std::map<string,SavedCell> shifted;
                    for(auto pos=slots.begin();pos!=slots.end();){
                        int idx=0;
                        const auto& key=pos->first;
                        auto parsed=std::from_chars(key.data(),key.data()+key.size(),idx);
                        if(parsed.ec==std::errc{} && parsed.ptr==key.data()+key.size() &&
                           idx>=r.first && idx<=r.last){
                            shifted.emplace(std::to_string(idx+r.shift),std::move(pos->second));
                            pos=slots.erase(pos);
                        }else ++pos;
                    }
                    if(r.shift>0)slots.erase(std::to_string(r.last+1));
                    slots.merge(shifted);
                }
                f.usedCells-=previous-slots.size();
                if(slots.empty()){f.cells.erase(it);it=f.cells.end();}
            }
            if(r.write){
                if(it!=f.cells.end()){
                    f.usedCells-=it->second.erase(r.key);
                    if(it->second.empty())f.cells.erase(it);
                }
                if(r.value){
                    if(f.room(r.id)){
                        f.note(r.value->source,s.steps,proto,s.recent.pc,s.recent.opcode,"store");
                        if(f.cells[r.id].emplace(std::move(r.key),std::move(*r.value)).second)f.added();
                        ++f.writes;
                    }else f.dropCells(r.id);
                }
            }else if(!r.shift && r.dest>=0 && it!=f.cells.end()){
                auto cell=it->second.find(r.key);
                if(cell!=it->second.end()){
                    f.load=cell->second;
                    f.load->source.reg=r.dest;
                }
            }
        }
        f.raw.reset();
    }
    // A table access can enter a Lua metamethod without any CALL instruction.
    // Only follow the actual nested frame and matching scalar arguments.
    if(f.indexDest>=0 && same && depth==s.recent.depth+1 && !f.entering && !f.leaving &&
       (pc==0 || (pc==1 && LUAU_INSN_OP(frame->p->code[0])==LOP_PREPVARARGS))){
        auto op=LuauOpcode(s.recent.opcode);
        bool read=op==LOP_GETTABLE || op==LOP_GETTABLEN || op==LOP_GETTABLEKS;
        f.reserveFrame();
        SavedInputs inputs{s.recent.depth,s.recent.proto,s.recent.pc+int(Luau::getOpLength(op)),
                          proto,f.indexDest,int(read),{},{},false,{}};
        for(int i=0;i<s.readCount;i++){
            const auto& src=s.readSlots[i];
            if(!read || src.reg!=f.indexDest)inputs.live.push_back(src);
        }
        auto accept=[&](std::optional<SavedCell>& cell,int arg){
            if(!cell || arg>=frame->p->numparams || arg>=topSize || !cell->matches(frame->base+arg))return;
            inputs.params.push_back(cell->source);
            inputs.params.back().reg=arg;
            f.note(cell->source,s.steps,proto,pc,op,read?"index":"newindex");
        };
        accept(f.indexKey,1);
        if(!read)accept(f.indexValue,2);
        f.frames.push_back(std::move(inputs));
        f.entering=true;
    }
    f.indexDest=-1;f.indexKey.reset();f.indexValue.reset();
    // The VM consumes CAPTURE words inside the closure instruction.
    if(same && depth==s.recent.depth && proto==s.recent.proto &&
       (s.recent.opcode==LOP_NEWCLOSURE || s.recent.opcode==LOP_DUPCLOSURE) &&
       s.recent.pc>=0 && s.recent.pc<pc && isLfunction(frame->func)){
        int start=s.recent.pc+1,reg=LUAU_INSN_A(frame->p->code[start-1]);
        if(reg<topSize && isLfunction(frame->base+reg)){
            auto child=clvalue(frame->base+reg);
            auto id=uintptr_t(child);
            f.closures.erase(id);
            if(pc==start+child->nupvalues){
                linear=true;
                std::map<int,SavedCell> entries;
                auto parent=f.closures.find(uintptr_t(clvalue(frame->func)));
                for(int i=0;i<child->nupvalues;++i){
                    auto word=frame->p->code[start+i];
                    auto v=child->l.uprefs+i;
                    if(ttisupval(v) && LUAU_INSN_A(word)==LCT_REF)
                        f.closed.erase(uintptr_t(upvalue(v)));
                    if(LUAU_INSN_OP(word)!=LOP_CAPTURE || !SavedCell::supported(v))continue;
                    int kind=LUAU_INSN_A(word),r=LUAU_INSN_B(word);
                    if(kind==LCT_VAL && r!=reg){
                        for(int j=0;j<s.readCount;++j)
                            if(s.readSlots[j].reg==r)entries.emplace(i,SavedCell{s.readSlots[j],v});
                    }else if(kind==LCT_UPVAL && parent!=f.closures.end()){
                        auto it=parent->second.find(r);
                        if(it!=parent->second.end() && it->second.matches(v))entries.emplace(i,it->second);
                    }
                }
                if(!entries.empty()){
                    if(f.closures.size()<128)f.closures.emplace(id,std::move(entries));
                    else {++f.discarded;++f.closureDrops;}
                }
            }
        }
    }
    if(!linear){
        if(s.readCount && !f.entering && !f.leaving)
            f.note(s.readSlots[0],s.steps,s.recent.proto,s.recent.pc,s.recent.opcode,same?"discontinuity":"thread");
        s.readCount=0;
    }
    if(!same)f.frames.clear();
    auto add=[&](RegisterSource& src){
        // Open results and varargs can extend past the fixed register file.
        // Only carry slots that exist in this activation at the next hook.
        if(src.reg>=0 && src.reg<topSize)s.addSource(std::move(src));
    };
    if(f.crossing.to){
        auto& edge=f.crossing;
        auto wait=f.paused.find(thread);
        if(edge.to==thread && !same){
            auto restore=[&](SavedCell& cell,int reg,bool arg){
                if(reg<0 || reg>=topSize ||
                   !cell.matches(frame->base+reg))return;
                cell.source.reg=reg;
                if(arg){
                    f.note(cell.source,s.steps,proto,pc,-1,edge.returning?"co_result":"co_argument");
                    if(edge.returning)++f.coOut;else ++f.coIn;
                }
                add(cell.source);
            };
            if(wait!=f.paused.end()){
                auto& w=wait->second;
                if(w.proto==proto && w.depth==depth && w.pc==pc){
                    // A yield may be inside a helper. The eventual return
                    // belongs to the original coroutine entry, not that helper.
                    if(!edge.returning && w.entryDepth>=0){
                        auto caller=f.callers.find(thread);
                        if(caller!=f.callers.end())caller->second.second=w.entryDepth;
                    }
                    f.frames=std::move(w.stack);
                    for(auto& cell:w.locals)restore(cell,cell.source.reg,false);
                    if(!edge.returning || w.wrapped || (w.dest>0 && w.dest<=topSize &&
                       ttisboolean(frame->base+w.dest-1) && bvalue(frame->base+w.dest-1))){
                        for(auto& cell:edge.args)
                            if(w.count<0 || cell.source.reg<w.count)restore(cell,w.dest+cell.source.reg,true);
                    }
                }
            }else if(!edge.returning && (pc==0 || (pc==1 && LUAU_INSN_OP(frame->p->code[0])==LOP_PREPVARARGS))){
                for(auto& cell:edge.args){
                    if(cell.source.reg<frame->p->numparams)restore(cell,cell.source.reg,true);
                    else if(frame->p->is_vararg && (f.entryArgs.size()<16 || f.entryArgs.count(thread))){
                        cell.source.reg-=frame->p->numparams;
                        auto it=f.entryArgs.try_emplace(thread,SourceFlow::EntryArgs{depth,proto,{}}).first;
                        it->second.values.push_back(std::move(cell));
                    }
                }
            }
            if(!edge.returning){
                auto it=f.callers.find(thread);
                if(it!=f.callers.end() && it->second.second<0)it->second.second=depth;
            }
        }
        if(wait!=f.paused.end())f.paused.erase(wait);
        edge={};
    }
    if(f.freshBuffer>=0){
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==f.freshPC &&
           f.freshBuffer<topSize && ttisbuffer(frame->base+f.freshBuffer)){
            auto buf=bufvalue(frame->base+f.freshBuffer);
            auto id=uintptr_t(buf);
            f.ranges.erase(id);
            if(f.bufferOrigin && buf->len){
                if(buf->len<=1024 && f.ranges.size()<16){
                    auto& data=f.ranges[id];
                    for(unsigned j=0;j<buf->len;++j)data.emplace(j,*f.bufferOrigin);
                    ++f.bufferWrites;
                }else ++f.rangeDrops;
            }
        }
        f.bufferOrigin.reset();
        f.freshBuffer=-1;
    }
#ifdef LOGGER_ISOLATED
    auto& audit=s.terminal.bytes;
    if(audit.allocationReg>=0){
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==audit.allocationPC &&
           audit.allocationReg<topSize && ttisbuffer(frame->base+audit.allocationReg))
            audit.allocate(uintptr_t(bufvalue(frame->base+audit.allocationReg)),s.steps);
        audit.allocationReg=-1;
    }
    if(audit.pending){
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==audit.pending->after &&
           s.steps==audit.pending->step+1)audit.commit();
        audit.pending.reset();
    }
#endif
    if(f.copyRange){
        auto& w=*f.copyRange;
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==w.after){
            if(w.bytes.empty())f.ranges.erase(w.id);
            else if(w.bytes.size()<=1024 && (f.ranges.size()<16 || f.ranges.count(w.id))){
                f.ranges[w.id]=std::move(w.bytes);
                ++f.bufferWrites;
            }else{f.ranges.erase(w.id);++f.rangeDrops;}
        }
        f.copyRange.reset();
    }
    if(f.writeRange){
        const auto& w=*f.writeRange;
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==w.after){
            // Failed writes must leave every old byte intact.
            auto old=f.ranges.find(w.id);
            if(old!=f.ranges.end()){
                auto& bytes=old->second;
                bytes.erase(bytes.lower_bound(w.offset),bytes.lower_bound(w.offset+w.width));
                if(bytes.empty())f.ranges.erase(old);
            }
            if(!w.source.inputs.empty() && w.width<=1024 &&
               (f.ranges.size()<16 || f.ranges.count(w.id)) &&
               f.ranges[w.id].size()+w.width<=1024){
                auto& bytes=f.ranges[w.id];
                for(unsigned j=0;j<w.width;j++)bytes.emplace(w.offset+j,w.source);
                f.note(w.source,s.steps,proto,pc,-1,"buffer_write");
                ++f.bufferWrites;
            }else if(!w.source.inputs.empty())++f.rangeDrops;
        }
        f.writeRange.reset();
    }
    if(f.search){
        auto& search=*f.search;
        auto& src=search.result;
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==search.after &&
           src.reg>=0 && src.reg<topSize && ttisnumber(frame->base+src.reg)){
            double found=nvalue(frame->base+src.reg);
            for(auto& [index,value]:search.entries)
                if(index<=found)src.merge(value,s.retainInputs);
            if(!src.inputs.empty())add(src);
        }
        f.search.reset();
    }
    if(!f.unpackFields.empty()){
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==f.nativePC){
            for(auto& field:f.unpackFields){
                if(field.reg>=0 && field.reg<topSize &&
                   (ttisnumber(frame->base+field.reg) || ttisstring(frame->base+field.reg)))
                    add(field);
            }
        }
        f.unpackFields.clear();
    }
    if(f.native && f.nativeNumbers){
        // Only number-valued results of byte, frexp and modf. Fixed CALLs
        // pad with nil, while open calls set top to the actual result end.
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==f.nativePC){
            int n=std::min(f.nativeNumbers,topSize-f.native->reg);
            for(int i=0;i<n;i++){
                if(!ttisnumber(frame->base+f.native->reg+i))break;
                auto src=*f.native;
                src.reg+=i;
                if(i){
                    src.expression="select("+std::to_string(i+1)+", "+src.expression+")";
                    src.bound();
                }
                add(src);
            }
        }
        f.nativeNumbers=0;
        f.native.reset();
    }
    if(f.native){
        if(same && s.recent.depth==depth && s.recent.proto==proto && pc==f.nativePC &&
           f.native->reg<std::min(topSize,int(frame->p->maxstacksize)) &&
           (ttisnumber(frame->base+f.native->reg) || ttisstring(frame->base+f.native->reg) || ttisboolean(frame->base+f.native->reg)))
        {
            if(f.native->expression.rfind("buffer.",0)==0){
                f.extend(s.steps);
                ++f.bufferReads;
                f.note(*f.native,s.steps,proto,pc,-1,"buffer_read");
            }
            if(f.native->packId){
                auto v=frame->base+f.native->reg;
                auto entry=f.layouts.find(f.native->packId);
                if(entry!=f.layouts.end() && ttisstring(v) && tsvalue(v)->len<=1024)
                    entry->second.data.assign(svalue(v),tsvalue(v)->len);
                else f.native->packId=0;
            }
            add(*f.native);
        }
        f.native.reset();
    }
    if(!f.frames.empty()){
        auto& top=f.frames.back();
        if(f.entering){
            if(depth==top.depth+1+int(top.protectedCall) && proto==top.callee && (pc==0 ||
               (pc==1 && LUAU_INSN_OP(frame->p->code[0])==LOP_PREPVARARGS))){
                for(auto& src:top.params){add(src);++f.args;}
                top.params.clear();
            }else f.frames.pop_back();
        }else if(f.leaving){
            if(depth==top.depth && proto==top.caller && pc==top.pc){
                for(auto& src:top.live)add(src);
                if(!top.protectedCall || (top.base>0 && top.base<=topSize &&
                   ttisboolean(frame->base+top.base-1) && bvalue(frame->base+top.base-1)))
                    for(auto& src:top.params)if(src.reg<topSize){add(src);++f.returns;}
            }
            f.frames.pop_back();
        }
        // Errors can unwind several nested frames without executing RETURN.
        // Only restore the protected caller at its exact continuation. Use
        // the live list updated by SETUPVAL, never the failed arguments.
        while(!f.frames.empty() && depth<=f.frames.back().depth){
            auto& saved=f.frames.back();
            if(saved.protectedCall && same && s.recent.depth>depth &&
               saved.depth==depth && saved.caller==proto && saved.pc==pc){
                for(auto& source:saved.live)add(source);
                ++f.recoveredCallers;
                if(f.thrown && saved.results!=0 && saved.base>0 && saved.base<topSize &&
                   ttisboolean(frame->base+saved.base-1) && !bvalue(frame->base+saved.base-1) &&
                   f.thrown->matches(frame->base+saved.base)){
                    f.thrown->source.reg=saved.base;
                    add(f.thrown->source);
                    ++f.recoveredErrors;
                }
            }
            f.frames.pop_back();
        }
    }
    f.thrown.reset();
    f.entering=f.leaving=false;
    if(linear && f.fresh>=0){
        auto v=frame->base+f.fresh;
        if(ttistable(v))f.eraseTable(uintptr_t(hvalue(v)));
    }
    f.fresh=-1;
    if(f.packDest>=0){
        if(linear && f.packDest<topSize && ttistable(frame->base+f.packDest)){
            auto id=uintptr_t(hvalue(frame->base+f.packDest));
            f.eraseTable(id);
            if(!f.packed.empty()){
                if(f.room(id)>=f.packed.size()){
                    f.added(f.packed.size());
                    f.writes+=int(f.packed.size());
                    f.cells.emplace(id,std::move(f.packed));
                }else f.dropCells(id,f.packed.size());
            }
        }
        f.packDest=-1;
        f.packed.clear();
    }
    auto reload=[&](SavedCell& cell){
        int reg=cell.source.reg;
        if(reg<0 || reg>=topSize)return;
        auto v=frame->base+reg;
        if(cell.matches(v)){
            f.note(cell.source,s.steps,proto,pc,-1,"reload");
            // Extend the observation interval only for confirmed transfers.
            f.extend(s.steps);
            add(cell.source);
            ++f.loads;
        }
    };
    if(f.selector){
        auto& src=*f.selector;
        int reg=src.reg;
        if(linear && reg>=0 && reg<topSize && reg<frame->p->maxstacksize &&
           (SavedCell::supported(frame->base+reg) || ttisnil(frame->base+reg))){
            src.lookup=true;
            src.expression="lookup["+src.expression+"]";
            if(f.load && f.load->source.reg==reg && f.load->matches(frame->base+reg)){
                src.merge(f.load->source,s.retainInputs);
                f.extend(s.steps);
                src.expression+=" -> "+f.load->source.expression;
                ++f.loads;
                f.load.reset();
            }
            src.bound();
            f.note(src,s.steps,proto,pc,-1,"lookup");
            add(src);
        }
        f.selector.reset();
    }
    if(f.load){
        if(linear)reload(*f.load);
        f.load.reset();
    }
    if(!f.unpacked.empty()){
        if(same && depth==s.recent.depth && proto==s.recent.proto && pc==f.unpackPC)
            for(auto& cell:f.unpacked)reload(cell);
        f.unpacked.clear();
    }
    s.readDest=-1;
}
void transferInputs(lua_State* L,Session& s,int stackTop,const CallInfo* frame,int pc,uint32_t word){
    auto& f=s.sources;
    auto op=LuauOpcode(LUAU_INSN_OP(word));
    int a=LUAU_INSN_A(word),b=LUAU_INSN_B(word),c=LUAU_INSN_C(word);
    auto base=frame->base;
    // Only use live VM objects to look up scalar snapshots. Shared cells
    // change owners when the stack closes, and may be reused after GC.
    auto saveClosed=[&](UpVal* uv,int reg){
        auto id=uintptr_t(uv);
        f.closed.erase(id);
        if(reg<0 || reg>=stackTop || !SavedCell::supported(base+reg))return;
        for(int j=0;j<s.readCount;j++)if(s.readSlots[j].reg==reg){
            if(f.closed.size()>=512){++f.discarded;++f.upvalueDrops;return;}
            f.closed.emplace(id,SavedCell{s.readSlots[j],base+reg});
            ++f.closedWrites;
            return;
        }
    };
    if((op==LOP_CLOSEUPVALS || op==LOP_RETURN) && L->openupval){
        auto first=base+(op==LOP_RETURN?0:a);
        for(auto uv=L->openupval;uv && uv->v>=first;uv=uv->u.open.threadnext)
            saveClosed(uv,int(uv->v-base));
    }
    if((op==LOP_SETUPVAL || op==LOP_GETUPVAL) && isLfunction(frame->func)){
        auto cl=clvalue(frame->func);
        if(b<cl->nupvalues && ttisupval(cl->l.uprefs+b)){
            auto uv=upvalue(cl->l.uprefs+b);
            if(upisopen(uv)){
                // Only follow a live caller in this thread. Stack addresses can
                // move during a call, so resolve the owning slot every time.
                for(auto it=f.frames.rbegin();it!=f.frames.rend();++it){
                    if(it->depth<=0 || it->depth>=frame-L->base_ci)continue;
                    auto owner=L->base_ci+it->depth;
                    if(!isLua(owner) || !owner->p || owner->p->bytecodeid!=it->caller)continue;
                    int limit=std::min(int(owner->p->maxstacksize),it->base-int(it->protectedCall));
                    int reg=0;
                    while(reg<limit && owner->base+reg!=uv->v)++reg;
                    if(reg>=limit)continue;
                    auto& live=it->live;
                    auto found=std::find_if(live.begin(),live.end(),[&](const auto& x){return x.reg==reg;});
                    if(op==LOP_SETUPVAL){
                        if(found!=live.end())live.erase(found);
                        if(a<stackTop && SavedCell::supported(base+a)){
                            for(int j=0;j<s.readCount;++j)if(s.readSlots[j].reg==a){
                                live.push_back(s.readSlots[j]);
                                live.back().reg=reg;
                                f.note(live.back(),s.steps,frame->p->bytecodeid,pc,op,"open_write");
                                break;
                            }
                        }
                    }else if(found!=live.end() && SavedCell::supported(uv->v)){
                        f.load.emplace(*found,uv->v);
                        f.load->source.reg=a;
                        f.note(*found,s.steps,frame->p->bytecodeid,pc,op,"open_read");
                    }
                    break;
                }
            }else{
                if(op==LOP_SETUPVAL)saveClosed(uv,a);
                else{
                    auto it=f.closed.find(uintptr_t(uv));
                    if(it!=f.closed.end() && it->second.matches(uv->v)){
                        f.load=it->second;
                        f.load->source.reg=a;
                        ++f.closedReads;
                    }
                }
            }
        }
    }
    if(op==LOP_GETUPVAL && !f.closures.empty() && isLfunction(frame->func)){
        auto fn=clvalue(frame->func);
        auto owner=f.closures.find(uintptr_t(fn));
        if(owner!=f.closures.end() && b<fn->nupvalues){
            auto it=owner->second.find(b);
            if(it!=owner->second.end() && it->second.matches(fn->l.uprefs+b)){
                f.load=it->second;
                f.load->source.reg=a;
            }
        }
    }
    // FASTPCALL encodes the destination and arity in the fallback CALL.
    // Accept the edge only when the next hook observes its actual Lua frame.
    bool fastProtected=op==LOP_FASTPCALL;
    if(op==LOP_FINCONSTRUCT)return;
    if(fastProtected){
        if(a!=0 || pc+c+1>=frame->p->sizecode)return;
        pc+=c+1;
        word=frame->p->code[pc];
        op=LuauOpcode(LUAU_INSN_OP(word));
        if(op!=LOP_CALL)return;
        a=LUAU_INSN_A(word);b=LUAU_INSN_B(word);c=LUAU_INSN_C(word);
    }
    if(!b && (op==LOP_CALL || op==LOP_CALLFB || op==LOP_RETURN))
        b=std::max(0,stackTop-a+(op==LOP_RETURN?1:0));
    auto transfer=[&](uintptr_t to,int start,int end,bool back,bool suspend,bool wrapped=false,bool guarded=false){
        auto& edge=f.crossing;
        edge={to,back,{}};
        auto id=s.recent.thread;
        if(suspend){
            int skip=int(!back && !wrapped)+int(guarded);
            SourceFlow::Pause w{frame->p->bytecodeid,s.recent.depth,pc+int(Luau::getOpLength(op)),
                                a+skip,c?std::max(0,c-1-skip):-1,{},std::move(f.frames),wrapped};
            if(back){
                auto caller=f.callers.find(id);
                if(caller!=f.callers.end())w.entryDepth=caller->second.second;
            }
            w.guarded=guarded;
            f.paused.insert_or_assign(id,std::move(w));
        }
        for(int i=0;i<s.readCount;i++){
            const auto& src=s.readSlots[i];
            if(src.reg<0 || src.reg>=stackTop || !SavedCell::supported(base+src.reg))continue;
            if(suspend && src.reg<a)f.paused.at(id).locals.emplace_back(src,base+src.reg);
            if(src.reg>=start && src.reg<end){
                edge.args.emplace_back(src,base+src.reg);
                edge.args.back().source.reg-=start;
            }
        }
    };
    if(op==LOP_RETURN && !f.callers.empty()){
        auto it=f.callers.find(s.recent.thread);
        if(it!=f.callers.end() && it->second.second==s.recent.depth)
            transfer(it->second.first,a,a+b-1,true,false);
    }
    auto arrayIndex=[&](int r,int& value){
        if(r>=stackTop)return false;
        double n;
        if(ttisnumber(base+r))n=nvalue(base+r);
        else if(!ttisstring(base+r) || !luaO_str2d(svalue(base+r),&n))return false;
        n=std::trunc(n);
        if(!(n>=INT32_MIN && n<=INT32_MAX))return false;
        value=int(n);
        return true;
    };
    auto rangeSource=[&](int firstReg,int count){
        RegisterSource selection;
        for(int j=0;j<s.readCount;j++){
            const auto& src=s.readSlots[j];
            if(src.reg<firstReg || src.reg>=firstReg+count)continue;
            if(!selection.expression.empty())selection.expression+=", ";
            selection.expression+=src.expression;
            selection.merge(src,s.retainInputs);
        }
        if(!selection.inputs.empty()){
            selection.lookup=true;
            selection.expression="range["+selection.expression+"]";
            selection.bound();
        }
        return selection;
    };
    // Take snapshots before any overlapping move. For dynamic ranges a
    // previously untagged value can still be selected by an observed input.
    auto selectedCells=[&](LuaTable* table,int first,int last,const RegisterSource& selection,auto save){
        if(last<first)return;
        auto known=f.cells.find(uintptr_t(table));
        if(known!=f.cells.end())for(const auto& [key,cell]:known->second){
            int i;
            auto p=std::from_chars(key.data(),key.data()+key.size(),i);
            if(p.ec!=std::errc{} || p.ptr!=key.data()+key.size() || i<first || i>last)continue;
            if(!cell.matches(luaH_getnum(table,i)))continue;
            auto copy=cell;
            if(!selection.inputs.empty()){
                copy.source.merge(selection,s.retainInputs);
                copy.source.expression=selection.expression+" -> "+copy.source.expression;
                copy.source.bound();
            }
            save(i,std::move(copy));
        }
        if(selection.inputs.empty())return;
        int64_t count=int64_t(last)-first+1;
        int64_t cap=std::min<int64_t>(count,SourceFlow::perTable);
        if(cap<count)f.dropCells(uintptr_t(table),size_t(count-cap));
        for(int64_t n=0;n<cap;n++){
            int i=int(first+n);
            if(known!=f.cells.end() && known->second.count(std::to_string(i)))continue;
            auto value=luaH_getnum(table,i);
            if(SavedCell::supported(value))save(i,SavedCell{selection,value});
        }
    };
    auto unpack=[&](int tableReg,int dest,int count,int start,int end,int after,int indices=0){
        if(tableReg>=stackTop || !ttistable(base+tableReg) || !count)return;
        auto table=hvalue(base+tableReg);
        if(table->metatable)return;
        f.unpackPC=after;
        int limit=count<0?INT32_MAX-dest:std::min(count,frame->p->maxstacksize-dest);
        if(limit<=0)return;
        int last=int(std::min<int64_t>(end,int64_t(start)+limit-1));
        auto range=rangeSource(tableReg+1,indices);
        selectedCells(table,start,last,range,[&](int i,SavedCell cell){
            cell.source.reg=dest+(i-start);
            f.unpacked.push_back(std::move(cell));
        });
    };
    auto rawAccess=[&](bool write,int tableReg,const TValue* key,int valueReg,int dest,int after){
        if(tableReg>=stackTop || !ttistable(base+tableReg))return;
        auto table=hvalue(base+tableReg);
        if(write && table->readonly)return;
        string name;
        if(ttisstring(key) && tsvalue(key)->len<=128)name="$"+string(svalue(key),tsvalue(key)->len);
        else if(ttisnumber(key) && std::abs(nvalue(key))<=2147483647 && std::trunc(nvalue(key))==nvalue(key))
            name=std::to_string(int(nvalue(key)));
        else return;
        f.raw=SourceFlow::RawAccess{uintptr_t(table),after,dest,std::move(name),write,{}};
        if(write && valueReg>=0 && valueReg<stackTop && SavedCell::supported(base+valueReg)){
            for(int i=0;i<s.readCount;i++)if(s.readSlots[i].reg==valueReg){
                f.raw->value.emplace(s.readSlots[i],base+valueReg);
                break;
            }
        }
    };
    auto arrayInit=[&](int dest,int value,int after){
        f.arrayInit=SourceFlow::ArrayInit{after,dest,0,{}};
        if(value<0 || value>=stackTop || !SavedCell::supported(base+value))return;
        for(int i=0;i<s.readCount;i++)if(s.readSlots[i].reg==value){
            f.arrayInit->value.emplace(s.readSlots[i],base+value);
            break;
        }
    };
    if(Luau::isFastCall(op) && (a==LBF_TABLE_CREATE || a==LBF_TABLE_CLEAR) && pc+c+1<frame->p->sizecode){
        int fallback=pc+c+1;
        auto call=frame->p->code[fallback];
        int after=fallback+int(Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call))));
        int dest=LUAU_INSN_A(call);
        if(a==LBF_TABLE_CLEAR){
            int tab=op==LOP_FASTCALL?dest+1:b;
            if(tab<stackTop && ttistable(base+tab))
                f.arrayInit=SourceFlow::ArrayInit{after,-1,uintptr_t(hvalue(base+tab)),{}};
        }else if(LUAU_INSN_C(call)!=1){
            int value=-1;
            if(op==LOP_FASTCALL2)value=int(frame->p->code[pc+1]);
            else if(op==LOP_FASTCALL3)value=int(frame->p->code[pc+1]&255);
            else if(op==LOP_FASTCALL && LUAU_INSN_B(call)>=3)value=dest+2;
            arrayInit(dest,value,after);
        }
        return;
    }
    auto listChange=[&](int tab,int index,int value,int dest,int after){
        if(tab<0 || tab>=stackTop || !ttistable(base+tab))return;
        auto table=hvalue(base+tab);
        auto id=uintptr_t(table);
        bool insert=value!=-1;
        if(table->readonly)return;
        if(table->metatable || index>=stackTop || value>=stackTop){f.eraseTable(id);return;}
        const RegisterSource* tracked=nullptr;
        if(value>=0 && SavedCell::supported(base+value))
            for(int i=0;i<s.readCount;i++)if(s.readSlots[i].reg==value)tracked=&s.readSlots[i];
        if(!tracked && !f.cells.count(id))return;
        int n=luaH_getn(table);
        int pos=insert?n+1:n;
        if(index>=0 && (insert || !ttisnil(base+index))){
            auto v=base+index;
            if(!ttisnumber(v) || !(std::abs(nvalue(v))<=2147483647) || nvalue(v)!=std::trunc(nvalue(v))){
                f.eraseTable(id);
                return;
            }
            pos=int(nvalue(v));
        }
        bool inside=pos>0 && pos<=n;
        if(!insert && !inside)return;
        f.raw=SourceFlow::RawAccess{id,after,dest,std::to_string(pos),insert,{}};
        if(inside){
            f.raw->shift=insert?1:-1;
            f.raw->first=pos+int(!insert);
            f.raw->last=n;
        }
        if(tracked)f.raw->value.emplace(*tracked,base+value);
    };
    auto currentVarargs=[&]()->const std::vector<SavedCell>*{
        const std::vector<SavedCell>* args=nullptr;
        if(!f.frames.empty()){
            auto& top=f.frames.back();
            if(top.depth+1+int(top.protectedCall)==s.recent.depth && top.callee==frame->p->bytecodeid)
                args=&top.varargs;
        }
        auto entry=f.entryArgs.find(s.recent.thread);
        if(!args && entry!=f.entryArgs.end() && entry->second.depth==s.recent.depth &&
           entry->second.proto==frame->p->bytecodeid)args=&entry->second.values;
        return args;
    };
    if(op==LOP_FASTCALL1 && a==LBF_SELECT_VARARG && pc+c+1<frame->p->sizecode){
        if(b>=stackTop || !ttisnumber(base+b))return;
        double n=std::trunc(nvalue(base+b));
        auto args=currentVarargs();
        if(!args || !(n>=1 && n<=std::numeric_limits<int>::max()))return;
        int fallback=pc+c+1;
        auto call=frame->p->code[fallback];
        for(auto& cell:*args)if(cell.source.reg==int(n)-1){
            f.unpackPC=fallback+int(Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call))));
            f.unpacked.push_back(cell);
            f.unpacked.back().source.reg=LUAU_INSN_A(call);
            break;
        }
        return;
    }
    if(Luau::isFastCall(op) && a==LBF_TABLE_INSERT && pc+c+1<frame->p->sizecode){
        int fallback=pc+c+1;
        auto call=frame->p->code[fallback];
        int after=fallback+int(Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call))));
        int reg=LUAU_INSN_A(call);
        if(op==LOP_FASTCALL2)
            listChange(b,-1,int(frame->p->code[pc+1]),-1,after);
        else if(op==LOP_FASTCALL2K)
            listChange(b,-1,-2,-1,after);
        else if(op==LOP_FASTCALL && LUAU_INSN_B(call)==3)
            listChange(reg+1,-1,reg+2,-1,after);
        return;
    }
    if(Luau::isFastCall(op) && (a==LBF_RAWGET || a==LBF_RAWSET) && pc+c+1<frame->p->sizecode){
        auto call=frame->p->code[pc+c+1];
        int dest=LUAU_INSN_A(call),args=LUAU_INSN_B(call);
        bool write=a==LBF_RAWSET;
        int tableReg=dest+1,keyReg=dest+2,valueReg=dest+3;
        const TValue* key=nullptr;
        if(op==LOP_FASTCALL2K){
            auto idx=frame->p->code[pc+1];
            if(write || idx>=unsigned(frame->p->sizek))return;
            tableReg=b;
            key=frame->p->k+idx;
        }else if(op==LOP_FASTCALL2 || op==LOP_FASTCALL3){
            if(write && op!=LOP_FASTCALL3)return;
            auto aux=frame->p->code[pc+1];
            tableReg=b;keyReg=LUAU_INSN_AUX_A(aux);valueReg=LUAU_INSN_AUX_B(aux);
        }else if(op!=LOP_FASTCALL || (args && args<(write?4:3)))return;
        if(!key && keyReg<stackTop)key=base+keyReg;
        if(key)rawAccess(write,tableReg,key,valueReg,LUAU_INSN_C(call)==1?-1:dest,pc+c+2);
        return;
    }
    if(Luau::isFastCall(op) && !f.cells.empty()){
        if(a==LBF_TABLE_UNPACK && op==LOP_FASTCALL1 && pc+c+1<frame->p->sizecode){
            uint32_t call=frame->p->code[pc+c+1];
            unpack(b,LUAU_INSN_A(call),LUAU_INSN_C(call)-1,1,std::numeric_limits<int>::max(),pc+c+2);
        }
        return;
    }
    if(op==LOP_CALL || op==LOP_CALLFB){
        // A protected resume prefixes two success flags, a protected
        // wrap only one. Neither flag is a result of the resumed body.
        bool protectedEntry=fastProtected || (iscfunction(base+a) && clvalue(base+a)->c.f==f.pcallFn);
        int callee=a+int(protectedEntry);
        if(callee<a+b && callee<stackTop && iscfunction(base+callee)){
            auto function=clvalue(base+callee);
            bool wrapped=function->c.f==f.wrapEntry && function->nupvalues==1 &&
                         ttisthread(function->c.upvals);
            if(wrapped || (function->c.f==f.resumeFn && callee+1<a+b &&
                           callee+1<stackTop && ttisthread(base+callee+1))){
                auto co=wrapped?thvalue(function->c.upvals):thvalue(base+callee+1);
                auto id=reinterpret_cast<uintptr_t>(co->userdata);
                if(co->status!=LUA_YIELD && lua_costatus(L,co)!=LUA_COSUS)return;
                if(id && id!=s.recent.thread && !f.callers.count(id) &&
                   f.paused.size()<16 && f.callers.size()<16){
                    f.callers[id]={s.recent.thread,-1};
                    transfer(id,callee+(wrapped?1:2),a+b,false,true,wrapped,protectedEntry);
                }
                return;
            }
        }
        if(!fastProtected && iscfunction(base+a)){
            auto fn=clvalue(base+a)->c.f;
            if(fn==f.errorFn && b>=2 && a+1<stackTop && SavedCell::supported(base+a+1)){
                for(int i=0;i<s.readCount;++i)if(s.readSlots[i].reg==a+1){
                    f.thrown.emplace(s.readSlots[i],base+a+1);
                    break;
                }
            }
            if(fn==f.freezeFn || fn==f.isFrozenFn)return;
            // Native concat reads raw scalar slots. Searching for a table or
            // userdata can call __eq and must keep the mutation fallback.
            bool search=fn==f.findFn && b>=3 && a+2<stackTop &&
                        (ttisnumber(base+a+2) || ttisstring(base+a+2) || ttisboolean(base+a+2));
            if((fn==f.concatFn || search) && b>=2 && a+1<stackTop && ttistable(base+a+1)){
                if(c==1)return;
                auto table=hvalue(base+a+1);
                auto known=f.cells.find(uintptr_t(table));
                if(known==f.cells.end() && !s.readCount)return;
#ifdef LOGGER_ISOLATED
                if(known!=f.cells.end())++f.tableConsumers[search?"table.find":"table.concat"];
#endif
                auto arg=[&](int i,int fallback,int& out){
                    if(i>=b || a+i>=stackTop || ttisnil(base+a+i)){out=fallback;return true;}
                    if(!ttisnumber(base+a+i))return false;
                    double v=std::trunc(nvalue(base+a+i));
                    if(!(v>=INT32_MIN && v<=INT32_MAX))return false;
                    out=int(v);
                    return true;
                };
                int first=1,last=INT32_MAX;
                if(!arg(3,1,first))return;
                if(search){
                    if(first<1)return;
                }else if(b<=4 || a+4>=stackTop || ttisnil(base+a+4))last=luaH_getn(table);
                else if(!arg(4,0,last))return;
                RegisterSource result;
                result.reg=a;
                result.expression=search?"table.find(...)":"table.concat(...)";
                result.shortened=true;
                for(int j=0;j<s.readCount;j++){
                    const auto& src=s.readSlots[j];
                    int i=src.reg-a;
                    if(i>=2 && i<b && i<=(search?3:4) && (search || i!=2 || first<last))
                        result.merge(src,s.retainInputs);
                }
                int after=pc+Luau::getOpLength(op);
                if(search)f.search.emplace(SourceFlow::ArraySearch{after,{},{}});
                if(known!=f.cells.end())for(const auto& [key,cell]:known->second){
                    int i;
                    auto parsed=std::from_chars(key.data(),key.data()+key.size(),i);
                    if(parsed.ec!=std::errc{} || parsed.ptr!=key.data()+key.size() || i<first || i>last)continue;
                    if(!cell.matches(luaH_getnum(table,i)))continue;
                    if(!search)result.merge(cell.source,s.retainInputs);
                    else if(f.search->entries.size()<128)f.search->entries.emplace_back(i,cell.source);
                    else {result.partial=true;break;}
                }
                if(search)f.search->result=std::move(result);
                else if(!result.inputs.empty()){
                    f.native=std::move(result);
                    f.nativePC=after;
                }
                return;
            }
            // Only our Random receiver has fully observed table mutations.
            // Keep the conservative invalidation for all other native methods.
            int target=a+int(fn==f.pcallFn);
            if(target+1<stackTop && (b==0 || target+1<a+b) &&
               iscfunction(base+target) && ttisuserdata(base+target+1)){
                auto callee=clvalue(base+target)->c.f;
                auto receiver=uvalue(base+target+1);
                if((callee==randomMethod || callee==extractedMethod) &&
                   receiver->tag==ProxyTag && receiver->len==sizeof(Object) &&
                   s.randoms.count(reinterpret_cast<const Object*>(receiver->data)->id))return;
            }
            if(fn==f.clearFn && b>=2 && a+1<stackTop && ttistable(base+a+1)){
                f.arrayInit=SourceFlow::ArrayInit{pc+int(Luau::getOpLength(op)),-1,uintptr_t(hvalue(base+a+1)),{}};
                return;
            }
            if(fn==f.selectFn){
                // select("#", ...) depends on arity, not the argument values.
                if(b<3 || c==1 || a+1>=stackTop || !ttisnumber(base+a+1))return;
                double n=std::trunc(nvalue(base+a+1));
                if(n<0)n+=b-1;
                if(!(n>=1 && n<=b-2))return;
                int start=a+1+int(n);
                f.unpackPC=pc+int(Luau::getOpLength(op));
                for(int j=0;j<s.readCount;++j){
                    auto& src=s.readSlots[j];
                    if(src.reg<start || src.reg>=a+b || src.reg>=stackTop ||
                       (c && src.reg-start>=c-1) || !SavedCell::supported(base+src.reg))continue;
                    f.unpacked.emplace_back(src,base+src.reg);
                    f.unpacked.back().source.reg=a+(src.reg-start);
                }
                return;
            }
            if(fn==f.createFn && c!=1){
                arrayInit(a,b>=3?a+2:-1,pc+Luau::getOpLength(op));
                return;
            }
            if((fn==f.insertFn && (b==3 || b==4)) || (fn==f.removeFn && b>=2)){
                bool insert=fn==f.insertFn;
                int index=b>=(insert?4:3)?a+2:-1;
                listChange(a+1,index,insert?a+b-1:-1,insert || c==1?-1:a,pc+Luau::getOpLength(op));
                return;
            }
            if(fn==f.rawRead || fn==f.rawWrite){
                bool write=fn==f.rawWrite;
                if(b>=(write?4:3) && a+2<stackTop)
                    rawAccess(write,a+1,base+a+2,a+3,c==1?-1:a,pc+Luau::getOpLength(op));
                return;
            }
            if(fn==f.yieldFn && f.paused.size()<16){
                auto it=f.callers.find(s.recent.thread);
                if(it!=f.callers.end())transfer(it->second.first,a+1,a+b,true,true);
                return;
            }
            if((!f.cells.empty() || (fn==f.moveFn && s.readCount)) && b>=2 && a+1<stackTop && ttistable(base+a+1)){
                auto input=hvalue(base+a+1);
                auto known=f.cells.find(uintptr_t(input));
#ifdef LOGGER_ISOLATED
                if(known!=f.cells.end()){
                    auto entry=s.nativeCounts.find(fn);
                    if(entry!=s.nativeCounts.end())++f.tableConsumers[entry->second.name];
                }
#endif
                if(fn==f.cloneFn && !input->metatable && c!=1){
                    f.packDest=a;
                    if(known!=f.cells.end())f.packed=known->second;
                    return;
                }
                if(fn==f.moveFn && b>=5 && a+4<stackTop){
                    auto dst=base+a+1;
                    if(b>=6 && a+5<stackTop && !ttisnil(base+a+5))dst=base+a+5;
                    if(!ttistable(dst))return;
                    auto output=hvalue(dst);
                    auto id=uintptr_t(output);
                    if(output->readonly)return;
                    if(input->metatable || output->metatable){f.eraseTable(id);return;}
                    int first,last,to;
                    if(!arrayIndex(a+2,first) || !arrayIndex(a+3,last) || !arrayIndex(a+4,to)){
                        f.eraseTable(id);return;
                    }
                    if(first>last || int64_t(last)-first>=INT32_MAX || int64_t(to)+last-first>INT32_MAX)return;
                    auto index=[](const string& k,int& i){
                        auto result=std::from_chars(k.data(),k.data()+k.size(),i);
                        return result.ec==std::errc{} && result.ptr==k.data()+k.size();
                    };
                    std::map<string,SavedCell> moved;
                    auto selection=rangeSource(a+2,3);
                    selectedCells(input,first,last,selection,[&](int i,SavedCell cell){
                        moved.emplace(std::to_string(int64_t(to)+i-first),std::move(cell));
                    });
                    if(!f.cells.count(id) && (moved.empty() || !f.room(id))){
                        f.dropCells(id,moved.size());
                        return;
                    }
                    auto& target=f.cells[id];
                    for(auto it=target.begin();it!=target.end();){
                        int i;
                        if(index(it->first,i) && i>=to && i<=int64_t(to)+last-first){
                            it=target.erase(it);
                            --f.usedCells;
                        }
                        else ++it;
                    }
                    size_t available=f.room(id);
                    for(auto& item:moved){
                        if(!available){f.dropCells(id);continue;}
                        --available;
                        if(target.emplace(item.first,std::move(item.second)).second)f.added();
                        ++f.writes;
                    }
                    if(target.empty())f.eraseTable(id);
                    return;
                }
            }
            if(fn==f.packFn && c!=1){
                f.packDest=a;
                for(int i=0;i<s.readCount;i++){
                    auto& src=s.readSlots[i];
                    if(src.reg<=a || src.reg>=a+b || src.reg>=stackTop)continue;
                    auto v=base+src.reg;
                    if(SavedCell::supported(v))
                        f.packed.emplace(std::to_string(src.reg-a),SavedCell{src,v});
                }
                return;
            }
            if(fn==f.unpackFn && b>=2 && a+1<stackTop && ttistable(base+a+1)){
                int first=1,last;
                if(b>=3 && a+2<stackTop && !ttisnil(base+a+2) && !arrayIndex(a+2,first))return;
                if(b<4 || a+3>=stackTop || ttisnil(base+a+3))last=luaH_getn(hvalue(base+a+1));
                else if(!arrayIndex(a+3,last))return;
                unpack(a+1,a,c-1,first,last,pc+int(Luau::getOpLength(op)),std::min(2,b-2));
                return;
            }
        }
        bool guarded=(fastProtected || (iscfunction(base+a) && clvalue(base+a)->c.f==f.pcallFn)) &&
                     b>=2 && a+1<stackTop && isLfunction(base+a+1);
        if(fastProtected && !guarded)return;
        int entry=a+int(guarded);
        if(guarded || isLfunction(base+a)){
            f.reserveFrame();
            auto target=clvalue(base+entry)->l.p;
            SavedInputs inputs{s.recent.depth,frame->p->bytecodeid,pc+int(Luau::getOpLength(op)),
                               target->bytecodeid,entry,c?std::max(0,c-1-int(guarded)):-1,{},{},guarded,{}};
            for(int i=0;i<s.readCount;i++){
                auto& src=s.readSlots[i];
                if(src.reg<a)inputs.live.push_back(src);
                else if(src.reg>entry && b && src.reg<a+b && src.reg-entry-1<target->numparams){
                    inputs.params.push_back(src);
                    inputs.params.back().reg-=entry+1;
                }else if(target->is_vararg && src.reg>entry && src.reg<a+b && src.reg<stackTop &&
                         SavedCell::supported(base+src.reg)){
                    inputs.varargs.emplace_back(src,base+src.reg);
                    inputs.varargs.back().source.reg-=entry+1+target->numparams;
                }
            }
            f.frames.push_back(std::move(inputs));
            f.entering=true;
        }else if(!f.cells.empty() && !isLfunction(base+a)){
            // Native calls may mutate table arguments, even to an equal value.
            int end=b?std::min(a+b,int(frame->p->maxstacksize)):int(frame->p->maxstacksize);
            if(!b)f.clearCells();
            else for(int r=a+1;r<end;++r)if(ttistable(base+r) && !hvalue(base+r)->readonly)
                f.eraseTable(uintptr_t(hvalue(base+r)));
        }
        return;
    }
    if(op==LOP_GETVARARGS){
        auto args=currentVarargs();
        if(args){
            f.unpackPC=pc+Luau::getOpLength(op);
            for(auto& cell:*args){
                int index=cell.source.reg;
                if(index<0 || (b && index>=b-1))continue;
                f.unpacked.push_back(cell);
                f.unpacked.back().source.reg=a+index;
            }
        }
        return;
    }
    if(op==LOP_RETURN && !f.frames.empty()){
        auto& top=f.frames.back();
        if(top.depth+1+int(top.protectedCall)==s.recent.depth && top.callee==frame->p->bytecodeid){
            f.leaving=true;
            for(int i=0;i<s.readCount;i++){
                auto& src=s.readSlots[i];
                int offset=src.reg-a;
                if(offset>=0 && offset<(b?b-1:stackTop-a) && (top.results<0 || offset<top.results)){
                    top.params.push_back(src);
                    top.params.back().reg=top.base+offset;
                }
            }
        }
        return;
    }
    if(op==LOP_NEWTABLE || op==LOP_DUPTABLE){
        if(!f.cells.empty())f.fresh=a;
        return;
    }
    bool list=op==LOP_SETLIST;
    bool write=list || op==LOP_SETTABLE || op==LOP_SETTABLEN || op==LOP_SETTABLEKS || op==LOP_SETUDATAKS;
    bool read=op==LOP_GETTABLE || op==LOP_GETTABLEN || op==LOP_GETTABLEKS || op==LOP_GETUDATAKS;
    if(op==LOP_GETTABLE && b<stackTop && c<stackTop && ttistable(base+b) &&
       !hvalue(base+b)->metatable && SavedCell::supported(base+c)){
        for(int i=0;i<s.readCount;i++)if(s.readSlots[i].reg==c){
            f.selector=s.readSlots[i];
            f.selector->reg=a;
            break;
        }
    }
    if(!list && (read || write) && op!=LOP_GETUDATAKS && op!=LOP_SETUDATAKS &&
       b<stackTop && ttistable(base+b) && hvalue(base+b)->metatable){
        f.indexDest=a;
        for(int i=0;i<s.readCount;i++){
            const auto& src=s.readSlots[i];
            if(src.reg>=stackTop || src.reg<0)continue;
            auto v=base+src.reg;
            if(!SavedCell::supported(v))continue;
            if((op==LOP_GETTABLE || op==LOP_SETTABLE) && src.reg==c)f.indexKey.emplace(src,v);
            if(write && src.reg==a)f.indexValue.emplace(src,v);
        }
    }
    if((!write && !read) || (f.cells.empty() && (!write || !s.readCount)))return;
    auto tab=base+(list?a:b);
    if(!ttistable(tab))return;
    auto table=hvalue(tab);
    uintptr_t id=uintptr_t(table);
    // Freezing preserves existing slots. A rejected write cannot replace them.
    if(write && table->readonly)return;
    if(table->metatable){f.eraseTable(id);return;}
    if(!s.readCount && !f.cells.count(id))return;
    auto store=[&](string key,int reg){
        if(auto it=f.cells.find(id);it!=f.cells.end()){
            f.usedCells-=it->second.erase(key);
            if(it->second.empty())f.cells.erase(it);
        }
        for(int i=0;i<s.readCount;i++)if(s.readSlots[i].reg==reg){
            auto v=base+reg;
            if(!SavedCell::supported(v))return;
            if(!f.room(id)){
                f.dropCells(id);
                return;
            }
            f.note(s.readSlots[i],s.steps,frame->p->bytecodeid,pc,op,"store");
            if(f.cells[id].emplace(std::move(key),SavedCell{s.readSlots[i],v}).second)f.added();
            ++f.writes;
            break;
        }
    };
    if(list){
        if(!c)c=std::max(1,stackTop-b+1);
        unsigned start=frame->p->code[pc+1];
        if(c>257){f.eraseTable(id);return;}
        for(int i=0;i<c-1;i++)store(std::to_string(start+i),b+i);
        return;
    }
    string key;
    if(op==LOP_GETTABLEN || op==LOP_SETTABLEN)key=std::to_string(c+1);
    else{
        bool dynamic=op==LOP_GETTABLE || op==LOP_SETTABLE;
        int index=dynamic?0:int(LUAU_INSN_AUX_KV16(frame->p->code[pc+1]));
        if(!dynamic && op!=LOP_SETUDATAKS && op!=LOP_GETUDATAKS)index=int(frame->p->code[pc+1]);
        if(!dynamic && (index<0 || index>=frame->p->sizek))return;
        auto k=dynamic?base+c:frame->p->k+index;
        if(ttisstring(k) && tsvalue(k)->len<=128)key="$"+string(svalue(k),tsvalue(k)->len);
        else if(ttisnumber(k) && std::abs(nvalue(k))<=2147483647 && std::trunc(nvalue(k))==nvalue(k))
            key=std::to_string(int(nvalue(k)));
        else return;
    }
    if(write)store(std::move(key),a);
    else if(auto it=f.cells.find(id);it!=f.cells.end()){
        auto found=it->second.find(key);
        if(found!=it->second.end()){
            f.load=found->second;
            f.load->source.reg=a;
        }
    }
}
// Follow simple, single-result native arithmetic only on a witnessed return.
// The expression contains no guest string conversion or metamethod calls.
const char* fastMathName(unsigned id){
    switch(id){
    case LBF_BUFFER_READI8:return "buffer.readi8";
    case LBF_BUFFER_READU8:return "buffer.readu8";
    case LBF_BUFFER_WRITEU8:return "buffer.writeu8";
    case LBF_BUFFER_READI16:return "buffer.readi16";
    case LBF_BUFFER_READU16:return "buffer.readu16";
    case LBF_BUFFER_WRITEU16:return "buffer.writeu16";
    case LBF_BUFFER_READI32:return "buffer.readi32";
    case LBF_BUFFER_READU32:return "buffer.readu32";
    case LBF_BUFFER_WRITEU32:return "buffer.writeu32";
    case LBF_BUFFER_READF32:return "buffer.readf32";
    case LBF_BUFFER_WRITEF32:return "buffer.writef32";
    case LBF_BUFFER_READF64:return "buffer.readf64";
    case LBF_BUFFER_WRITEF64:return "buffer.writef64";
    case LBF_STRING_BYTE:return "string.byte";
    case LBF_STRING_SUB:return "string.sub";
    case LBF_STRING_CHAR:return "string.char";
    case LBF_STRING_LEN:return "string.len";
    case LBF_MATH_MODF:return "math.modf";
    case LBF_MATH_FREXP:return "math.frexp";
    case LBF_MATH_ABS:return "math.abs";
    case LBF_MATH_CEIL:return "math.ceil";
    case LBF_MATH_FLOOR:return "math.floor";
    case LBF_MATH_ROUND:return "math.round";
    case LBF_MATH_SIGN:return "math.sign";
    case LBF_MATH_CLAMP:return "math.clamp";
    case LBF_MATH_MAX:return "math.max";
    case LBF_MATH_MIN:return "math.min";
    case LBF_MATH_SQRT:return "math.sqrt";
    case LBF_MATH_FMOD:return "math.fmod";
    case LBF_MATH_ACOS:return "math.acos";
    case LBF_MATH_ASIN:return "math.asin";
    case LBF_MATH_ATAN2:return "math.atan2";
    case LBF_MATH_ATAN:return "math.atan";
    case LBF_MATH_COSH:return "math.cosh";
    case LBF_MATH_COS:return "math.cos";
    case LBF_MATH_DEG:return "math.deg";
    case LBF_MATH_EXP:return "math.exp";
    case LBF_MATH_LDEXP:return "math.ldexp";
    case LBF_MATH_LOG10:return "math.log10";
    case LBF_MATH_LOG:return "math.log";
    case LBF_MATH_POW:return "math.pow";
    case LBF_MATH_RAD:return "math.rad";
    case LBF_MATH_SINH:return "math.sinh";
    case LBF_MATH_SIN:return "math.sin";
    case LBF_MATH_TANH:return "math.tanh";
    case LBF_MATH_TAN:return "math.tan";
    case LBF_MATH_LERP:return "math.lerp";
    case LBF_MATH_ISNAN:return "math.isnan";
    case LBF_MATH_ISINF:return "math.isinf";
    case LBF_MATH_ISFINITE:return "math.isfinite";
    case LBF_BIT32_ARSHIFT:return "bit32.arshift";
    case LBF_BIT32_BNOT:return "bit32.bnot";
    case LBF_BIT32_BTEST:return "bit32.btest";
    case LBF_BIT32_EXTRACT:return "bit32.extract";
    case LBF_BIT32_LROTATE:return "bit32.lrotate";
    case LBF_BIT32_REPLACE:return "bit32.replace";
    case LBF_BIT32_RROTATE:return "bit32.rrotate";
    case LBF_BIT32_COUNTLZ:return "bit32.countlz";
    case LBF_BIT32_COUNTRZ:return "bit32.countrz";
    case LBF_BIT32_BYTESWAP:return "bit32.byteswap";
    case LBF_BIT32_EXTRACTK:return "bit32.extract";
    case LBF_BIT32_BAND:return "bit32.band";
    case LBF_BIT32_BOR:return "bit32.bor";
    case LBF_BIT32_BXOR:return "bit32.bxor";
    case LBF_BIT32_LSHIFT:return "bit32.lshift";
    case LBF_BIT32_RSHIFT:return "bit32.rshift";
    default:return nullptr;
    }
}
void stageArithmetic(Session& s,const CallInfo* frame,int pc,uint32_t word,int top){
    auto op=LuauOpcode(LUAU_INSN_OP(word));
    int a=LUAU_INSN_A(word),b=LUAU_INSN_B(word),c=LUAU_INSN_C(word);
    bool fast=Luau::isFastCall(op);
    int callPC=fast?pc+c+1:pc;
    if(callPC>=frame->p->sizecode)return;
    uint32_t call=frame->p->code[callPC];
    int dest=LUAU_INSN_A(call);
    int count=LUAU_INSN_B(call)-1;
    if(count<0)count=top-dest-1;
    int regs[3]={dest+1,dest+2,dest+3};
    const TValue* constant=nullptr;
    string_view name;
    if(fast){
        auto function=fastMathName(a);
        if(!function)return;
        name=function;
        if(op!=LOP_FASTCALL){
            regs[0]=b;
            count=op==LOP_FASTCALL1?1:op==LOP_FASTCALL3?3:2;
            if(count>1){
                uint32_t aux=frame->p->code[pc+1];
                if(op==LOP_FASTCALL2K){
                    if(aux>=unsigned(frame->p->sizek))return;
                    constant=frame->p->k+aux;
                    regs[1]=-1;
                }else{
                    regs[1]=LUAU_INSN_AUX_A(aux);
                    regs[2]=LUAU_INSN_AUX_B(aux);
                }
            }
        }
    }else{
#ifdef LOGGER_ISOLATED
        if(!iscfunction(frame->base+dest))return;
        auto it=s.nativeCounts.find(clvalue(frame->base+dest)->c.f);
        if(it==s.nativeCounts.end())return;
        name=it->second.name;
#else
        if(!iscfunction(frame->base+dest))return;
        auto it=s.sources.stock.find(clvalue(frame->base+dest)->c.f);
        if(it==s.sources.stock.end())return;
        name=it->second;
#endif
        for(int i=0;i<s.readCount;++i){
            int reg=s.readSlots[i].reg;
            if(reg>dest && reg<=dest+count){
                s.sources.note(s.readSlots[i],s.steps,frame->p->bytecodeid,pc,op,"native");
                ++s.sources.nativeUses[string(name)];
                break;
            }
        }
    }
    if(name.substr(0,7)=="buffer."){
        auto& f=s.sources;
        int after=callPC+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call)));
#ifdef LOGGER_ISOLATED
        auto& audit=s.terminal.bytes;
        auto record=[&](uintptr_t id,unsigned off,unsigned width,bool write){
            if(!audit.reads.empty() && (write || width<=8))
                audit.pending=BranchTail::ByteAudit::Pending{after,id,off,width,write,s.steps};
        };
        if(!audit.reads.empty() && (name=="buffer.create" || name=="buffer.fromstring") && LUAU_INSN_C(call)!=1){
            audit.allocationPC=after;
            audit.allocationReg=dest;
        }
#endif
        if(name=="buffer.create" || name=="buffer.fromstring"){
            if(LUAU_INSN_C(call)==1)return;
            if(name=="buffer.fromstring" && count && regs[0]>=0 && regs[0]<top && ttisstring(frame->base+regs[0])){
                for(int i=0;i<s.readCount;++i)if(s.readSlots[i].reg==regs[0]){
                    f.bufferOrigin=s.readSlots[i];
                    auto& source=*f.bufferOrigin;
                    source.expression="buffer.fromstring("+source.expression+")";
                    source.bound();
                    // String provenance is whole-value, not per-character.
                    source.partial|=tsvalue(frame->base+regs[0])->len>1;
                    break;
                }
            }
            if(!f.ranges.empty() || f.bufferOrigin){f.freshBuffer=dest;f.freshPC=after;}
            return;
        }
        if(count<1 || regs[0]<0 || regs[0]>=top || !ttisbuffer(frame->base+regs[0]))return;
        auto buf=bufvalue(frame->base+regs[0]);
        auto id=uintptr_t(buf);
        bool write=name.substr(7,5)=="write";
        auto invalidateOnSuccess=[&](){
            if(f.ranges.count(id))f.copyRange=SourceFlow::PendingCopy{after,id,{}};
        };
        auto position=[](const TValue* v,unsigned& out){
            if(!v)return false;
            double n;
            if(ttisnumber(v))n=nvalue(v);
            else if(!ttisstring(v) || !luaO_str2d(svalue(v),&n))return false;
            n=std::trunc(n);
            if(!(n>=0 && n<=INT32_MAX))return false;
            out=unsigned(n);
            return true;
        };
        // A range selector affects which bytes receive a value. Preserve
        // that distinction even for writes of untracked constants.
        auto selection=[&](int destination,int from,int length){
            RegisterSource result;
            for(int i=0;i<s.readCount;++i){
                const auto& arg=s.readSlots[i];
                if(arg.reg<0)continue;
                auto label=arg.reg==destination?"to=":arg.reg==from?"offset=":arg.reg==length?"length=":nullptr;
                if(!label)continue;
                if(!result.expression.empty())result.expression+=", ";
                result.expression+=label+arg.expression;
                result.merge(arg,s.retainInputs);
                result.lookup=true;
                result.bound();
            }
            return result;
        };
        auto selected=[&](RegisterSource& value,const RegisterSource& index){
            if(index.inputs.empty())return;
            value.partial|=value.inputs.empty();
            value.merge(index,s.retainInputs);
            value.expression=string(name)+"("+index.expression+
                (value.expression.empty()?string():", "+value.expression)+")";
            value.bound();
        };
        if(name=="buffer.copy" || name=="buffer.fill"){
            bool copy=name=="buffer.copy";
#ifdef LOGGER_ISOLATED
            if(!audit.reads.empty())record(id,0,~0u,true); // invalidate if no precise range is available
#endif
            if(fast || count<3 || dest+count>=top || (copy && !ttisbuffer(frame->base+dest+3))){
                invalidateOnSuccess();return;
            }
            auto arg=[&](int i,unsigned& out){
                if(i>count || (i>3 && ttisnil(frame->base+dest+i)))return i>3;
                return position(frame->base+dest+i,out);
            };
            auto src=copy?bufvalue(frame->base+dest+3):buf;
            unsigned to=0,from=0;
            if(!arg(2,to) || to>buf->len || (copy && (!arg(4,from) || from>src->len))){
                invalidateOnSuccess();return;
            }
            unsigned width=copy?src->len-from:buf->len-to;
            if(!arg(copy?5:4,width) || width>buf->len-to || (copy && width>src->len-from)){
                invalidateOnSuccess();return;
            }
#ifdef LOGGER_ISOLATED
            record(id,to,width,true);
            if(copy && audit.pending)audit.pending->source=uintptr_t(src);
#endif
            if(!width)return;
            // Stage before the call so overlapping ranges use memmove semantics.
            SourceFlow::PendingCopy pending{after,id,{}};
            auto& bytes=pending.bytes;
            auto old=f.ranges.find(id);
            if(old!=f.ranges.end()){
                bytes=old->second;
                bytes.erase(bytes.lower_bound(to),bytes.lower_bound(to+width));
            }
            if(copy){
                auto in=f.ranges.find(uintptr_t(src));
                if(in!=f.ranges.end()){
                    auto& data=in->second;
                    for(auto it=data.lower_bound(from);it!=data.end() && it->first<from+width;++it)
                        bytes.emplace(to+(it->first-from),it->second);
                }
            }else for(int j=0;j<s.readCount;++j)if(s.readSlots[j].reg==dest+3){
                if(width<=1024-bytes.size()){
                    for(unsigned k=0;k<width;++k)bytes.emplace(to+k,s.readSlots[j]);
                }else ++f.rangeDrops;
                break;
            }
            int lenArg=copy?5:4;
            auto index=selection(dest+2,copy && count>=4?dest+4:-1,count>=lenArg?dest+lenArg:-1);
            if(!index.inputs.empty()){
                size_t outside=bytes.size()-std::distance(bytes.lower_bound(to),bytes.lower_bound(to+width));
                if(width+outside<=1024){
                    for(unsigned j=0;j<width;++j)selected(bytes[to+j],index);
                }else{
                    ++f.rangeDrops;
                    for(auto it=bytes.lower_bound(to);it!=bytes.end() && it->first<to+width;++it)
                        selected(it->second,index);
                }
            }
            f.copyRange=std::move(pending);
            return;
        }
        bool whole=name=="buffer.tostring";
        if(!whole && !write && name.substr(7,4)!="read")return;
        auto suffix=name.substr(write?12:11);
        unsigned width=suffix=="u8" || suffix=="i8"?1:suffix=="u16" || suffix=="i16"?2:
            suffix=="i32" || suffix=="u32" || suffix=="f32"?4:suffix=="f64"?8:0;
        if(name=="buffer.writestring" && !fast && count>=3 && dest+count<top && ttisstring(frame->base+dest+3)){
            auto len=tsvalue(frame->base+dest+3)->len;
            if(count==3 || ttisnil(frame->base+dest+4))width=unsigned(len);
            else if(!position(frame->base+dest+4,width) || width>len){
                invalidateOnSuccess();return;
            }
            if(!width)return;
        }
        if(name=="buffer.readstring" && !fast && count>=3 && dest+3<top)
            position(frame->base+dest+3,width);
        const TValue* pos=count<2 || regs[1]>=top?nullptr:regs[1]<0?constant:frame->base+regs[1];
        unsigned offset=0;
        if(whole){
            if(!buf->len)return;
            width=buf->len;
        }else if(!width || !position(pos,offset) || offset>buf->len || width>buf->len-offset){
#ifdef LOGGER_ISOLATED
            if(write && !audit.reads.empty())record(id,0,~0u,true);
#endif
            if(write)invalidateOnSuccess();
            return;
        }
#ifdef LOGGER_ISOLATED
        if(!whole)record(id,offset,width,write);
#endif
        auto it=f.ranges.find(id);
        if(write){
            if(count<3 || regs[2]<0 || regs[2]>=top)return;
            RegisterSource value;
            for(int i=0;i<s.readCount;i++)if(s.readSlots[i].reg==regs[2]){
                value=s.readSlots[i];
                break;
            }
            selected(value,selection(regs[1],-1,suffix=="string" && count>=4?dest+4:-1));
            if(it!=f.ranges.end() || !value.inputs.empty())
                f.writeRange=SourceFlow::PendingRange{after,id,offset,width,std::move(value)};
        }else if(LUAU_INSN_C(call)!=1){
            RegisterSource src;
            src.reg=dest;
            src.expression=string(name)+"(@"+std::to_string(offset);
            for(int i=0;i<s.readCount;i++){
                auto& input=s.readSlots[i];
                if(whole || (input.reg!=regs[1] && !(suffix=="string" && input.reg==regs[2])))continue;
                src.merge(input,s.retainInputs);
                src.lookup=true;
                src.expression+=input.reg==regs[1]?", offset=":", length=";
                src.expression+=input.expression;
            }
            unsigned tracked=0;
            if(it!=f.ranges.end()){
                for(auto byte=it->second.lower_bound(offset);byte!=it->second.end() && byte->first<offset+width;++byte){
                    if(!src.shortened && (!tracked || !std::includes(src.inputs.begin(),src.inputs.end(),
                        byte->second.inputs.begin(),byte->second.inputs.end()))){
                        src.expression+=", "+byte->second.expression;
                        src.bound();
                    }
                    src.merge(byte->second,s.retainInputs);
                    ++tracked;
                }
            }
            if(src.inputs.empty())return;
            src.partial|=tracked<width;
            src.expression+=")";
            src.bound();
            f.native=std::move(src);f.nativePC=after;
        }
        return;
    }
    bool strings=name=="string.pack" || name=="string.unpack" || name=="string.byte" ||
                 name=="string.rep" || name=="string.reverse" || name=="string.lower" || name=="string.upper" ||
                 name=="string.sub" || name=="string.char" || name=="string.len";
    if(!strings && name.substr(0,5)!="math." && name.substr(0,6)!="bit32.")return;
    if(name=="math.random" || name=="math.randomseed" || name=="math.noise")return;
    if(count<1 || count>64 || LUAU_INSN_C(call)==1)return;
    bool pair=name=="math.modf" || name=="math.frexp";
    if(!strings && !pair && LUAU_INSN_C(call)>2)return;
    // Specialized FASTCALL operands use explicit registers or a constant.
    // Longer argument lists are contiguous after the CALL destination.
    auto regAt=[&](int i){return i<3?regs[i]:dest+1+i;};
    RegisterSource out;
    out.reg=dest;
    for(int i=0;i<count;i++){
        if(regAt(i)>=top)return;
        auto v=regAt(i)<0?constant:frame->base+regAt(i);
        if(!v || (!ttisnumber(v) && !(strings && ttisstring(v))))return;
        for(int j=0;j<s.readCount;j++)if(s.readSlots[j].reg==regAt(i))
            out.merge(s.readSlots[j],s.retainInputs);
    }
    if(out.inputs.empty())return;
    s.sources.note(out,s.steps,frame->p->bytecodeid,pc,op,"calculation");
    out.expression=string(name)+"(";
    for(int i=0;i<count;i++){
        if(out.expression.size()>240)break;
        if(i)out.expression+=", ";
        const RegisterSource* src=nullptr;
        for(int j=0;j<s.readCount;j++)if(s.readSlots[j].reg==regAt(i))src=&s.readSlots[j];
        auto v=regAt(i)<0?constant:frame->base+regAt(i);
        if(fast && a==LBF_BIT32_EXTRACTK && i==1 && constant && ttisnumber(constant)){
            int packed=int(nvalue(constant));
            out.expression+=std::to_string(packed&31)+", "+std::to_string(1+(packed>>5));
        }else if(src)out.expression+=src->expression;
        else if(ttisnumber(v))out.expression+=numberText(nvalue(v));
        else out.expression+="<string>";
    }
    out.expression+=")";
    out.bound();
    if((name=="string.pack" || name=="string.unpack") && regAt(0)>=0 &&
       ttisstring(frame->base+regAt(0)) && tsvalue(frame->base+regAt(0))->len<=256){
        auto& flow=s.sources;
        auto source=[&](int i)->RegisterSource{
            for(int j=0;j<s.readCount;j++)if(s.readSlots[j].reg==regAt(i))return s.readSlots[j];
            return {};
        };
        string fmt=svalue(frame->base+regAt(0));
        if(name=="string.pack"){
            if(flow.layouts.size()>=32)flow.layouts.erase(flow.layouts.begin());
            out.packId=++flow.nextLayout;
            auto& layout=flow.layouts[out.packId];
            layout.format=fmt;
            layout.formatSource=source(0);
            for(int i=1;i<count;i++)layout.fields.push_back(source(i));
        }else if(count>=2 && regAt(1)>=0 && ttisstring(frame->base+regAt(1))){
            // Only predict result slots. Luau validates the format and reads the bytes.
            auto data=frame->base+regAt(1);
            auto entry=flow.layouts.find(source(1).packId);
            auto layout=entry==flow.layouts.end()?nullptr:&entry->second;
            if(layout && (layout->format!=fmt || layout->data!=string_view(svalue(data),tsvalue(data)->len) ||
               (count>2 && (regAt(2)<0 || !ttisnumber(frame->base+regAt(2)) || nvalue(frame->base+regAt(2))!=1))))
                layout=nullptr;
            RegisterSource base=source(0);
            if(count>2)base.merge(source(2),s.retainInputs);
            if(layout)base.merge(layout->formatSource,s.retainInputs);
            RegisterSource cursor=base;
            int n=0,requested=int(LUAU_INSN_C(call))-1;
            auto stage=[&](RegisterSource field){
                if(n<64 && (requested<0 || n<requested) && !field.inputs.empty()){
                    field.reg=dest+n;
                    field.packId=0;
                    field.expression="select("+std::to_string(n+1)+", "+out.expression+")";
                    field.bound();
                    flow.unpackFields.push_back(std::move(field));
                }
                ++n;
            };
            bool align=false;
            for(char ch:fmt){
                if(ch>='0' && ch<='9')continue;
                if(align){align=false;continue;}
                if(ch=='X'){align=true;continue;}
                if(string_view("bBhHlLjJTfdniIscz").find(ch)==string_view::npos)continue;
                RegisterSource field=base;
                if(layout && size_t(n)<layout->fields.size())
                    field.merge(layout->fields[n],s.retainInputs);
                else {field=out;field.partial=true;}
                if(ch=='s' || ch=='z')cursor.merge(field,s.retainInputs);
                stage(std::move(field));
            }
            stage(std::move(cursor));
            flow.nativePC=callPC+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call)));
            return;
        }
    }
    if(pair || name=="string.byte"){
        int requested=int(LUAU_INSN_C(call))-1;
        int limit=pair?2:64;
        s.sources.nativeNumbers=requested<0?limit:std::min(requested,limit);
    }
    s.sources.native=std::move(out);
    s.sources.nativePC=callPC+Luau::getOpLength(LuauOpcode(LUAU_INSN_OP(call)));
}
// A comparison lowered to two complementary LOADBs stores its truth
// value in a register. Do not attach ordinary control dependencies to
// constants in longer branches, even when the observed values coincide.
RegisterSource booleanResult(Session& s,const CallInfo* frame,int pc,int top){
    const auto& recent=s.recent;
    auto p=frame->p;
    int branch=recent.branch;
    if(branch<0 || branch>=pc || recent.destination!=pc)return {};
    auto word=p->code[branch];
    auto op=LuauOpcode(LUAU_INSN_OP(word));
    bool literal=op>=LOP_JUMPXEQKNIL && op<=LOP_JUMPXEQKS;
    bool simple=op==LOP_JUMPIF || op==LOP_JUMPIFNOT;
    if(!literal && !simple && !(op>=LOP_JUMPIFEQ && op<=LOP_JUMPIFNOTLT))return {};
    int first=branch+Luau::getOpLength(op);
    if(first+1>=p->sizecode || (pc!=first && pc!=first+1) ||
       int(Luau::getJumpTarget(word,uint32_t(branch)))!=first+1)return {};
    auto no=p->code[first],yes=p->code[first+1];
    if(LUAU_INSN_OP(no)!=LOP_LOADB || LUAU_INSN_OP(yes)!=LOP_LOADB ||
       LUAU_INSN_A(no)!=LUAU_INSN_A(yes) || LUAU_INSN_B(no)==LUAU_INSN_B(yes) ||
       LUAU_INSN_C(no)!=1 || LUAU_INSN_C(yes)!=0)return {};
    auto aux=p->code[branch+1];
    int left=LUAU_INSN_A(word),right=literal || simple?-1:int(LUAU_INSN_AUX_A(aux));
    if(left>=top || right>=top)return {};
    RegisterSource result;
    auto operand=[&](int reg){
        for(int i=0;i<s.readCount;++i)if(s.readSlots[i].reg==reg){
            result.merge(s.readSlots[i],s.retainInputs);
            return s.readSlots[i].expression;
        }
        return conditionValue(s,frame->base+reg);
    };
    string expression=operand(left);
    bool invert=op==LOP_JUMPIFNOT || op==LOP_JUMPIFNOTEQ || op==LOP_JUMPIFNOTLT || op==LOP_JUMPIFNOTLE;
    if(simple)expression="truthy("+expression+")";
    else{
        string other;
        if(!literal)other=operand(right);
        else{
            invert=LUAU_INSN_AUX_NOT(aux);
            if(op==LOP_JUMPXEQKNIL)other="nil";
            else if(op==LOP_JUMPXEQKB)other=LUAU_INSN_AUX_KB(aux)?"true":"false";
            else{
                int k=LUAU_INSN_AUX_KV(aux);
                if(k>=p->sizek)return {};
                other=conditionValue(s,p->k+k);
            }
        }
        expression+=(op==LOP_JUMPIFLT || op==LOP_JUMPIFNOTLT)?" < ":
                    (op==LOP_JUMPIFLE || op==LOP_JUMPIFNOTLE)?" <= ":" == ";
        expression+=other;
    }
    if(result.inputs.empty())return {};
    result.expression=(invert==bool(LUAU_INSN_B(yes))?"not (":"(")+expression+")";
    result.reg=LUAU_INSN_A(yes);
    result.bound();
    return result;
}

// Follow primitive arithmetic in one uninterrupted frame. Read operands
// before invalidating the destination: Luau permits A == B or A == C.
void advanceSources(lua_State* L,Session& s,int stackTop,const CallInfo* frame,int pc,uint32_t word){
    auto op=LuauOpcode(LUAU_INSN_OP(word));
    transferInputs(L,s,stackTop,frame,pc,word);
    int dest=LUAU_INSN_A(word),b=LUAU_INSN_B(word),c=LUAU_INSN_C(word);
    bool field=op==LOP_GETTABLEKS || op==LOP_GETTABLE || op==LOP_GETTABLEN || op==LOP_GETUDATAKS;
    bool invoke=op==LOP_CALL || op==LOP_CALLFB;
    bool call=invoke && c!=1;
    bool method=op==LOP_NAMECALL || op==LOP_NAMECALLUDATA;
    bool auditBytes=false;
#ifdef LOGGER_ISOLATED
    auditBytes=!s.terminal.bytes.reads.empty();
#endif
    if((s.readCount || !s.sources.ranges.empty() || auditBytes) &&
       (invoke || (op!=LOP_FASTPCALL && op!=LOP_FINCONSTRUCT && Luau::isFastCall(op))))
        stageArithmetic(s,frame,pc,word,stackTop);
    if(s.readCount){
        if(op==LOP_LENGTH && ttisstring(frame->base+b)){
            for(int i=0;i<s.readCount;++i)if(s.readSlots[i].reg==b){
                auto src=s.readSlots[i];
                src.expression="#("+src.expression+")";
                src.bound();
                src.reg=dest;
                s.sources.native=std::move(src);
                s.sources.nativePC=pc+1;
            }
        }

        bool rr=op>=LOP_ADD && op<=LOP_POW;
        bool rk=op>=LOP_ADDK && op<=LOP_POWK;
        bool kr=op==LOP_SUBRK || op==LOP_DIVRK;
        bool unary=op==LOP_MINUS || op==LOP_NOT;
        bool arithmetic=rr || rk || kr || unary || op==LOP_IDIV || op==LOP_IDIVK;
        auto source=[&](int reg)->const RegisterSource*{
            for(int i=0;i<s.readCount;i++)if(s.readSlots[i].reg==reg)return &s.readSlots[i];
            return nullptr;
        };
        if(op==LOP_SETUPVAL || op==LOP_SETGLOBAL || op==LOP_RETURN){
            for(int i=0;i<s.readCount;i++){
                auto& src=s.readSlots[i];
                if(op==LOP_RETURN){
                    bool ret=src.reg>=dest && src.reg<(b?dest+b-1:stackTop);
                    s.sources.note(src,s.steps,frame->p->bytecodeid,pc,op,ret?"returned":"out_of_scope");
                }else if(src.reg==dest){
                    s.sources.note(src,s.steps,frame->p->bytecodeid,pc,op,op==LOP_SETUPVAL?"upvalue":"global");
                }
            }
        }
        bool logic=op==LOP_AND || op==LOP_OR || op==LOP_ANDK || op==LOP_ORK;
        bool concat=op==LOP_CONCAT;
        RegisterSource next;
        if(logic && b<stackTop){
            // Both logical operators select an operand, not a coerced bool.
            // Skipped right operands must not contribute their sources.
            bool constant=op==LOP_ANDK || op==LOP_ORK;
            bool conjunction=op==LOP_AND || op==LOP_ANDK;
            auto left=frame->base+b;
            bool useRight=conjunction!=bool(l_isfalse(left));
            auto selector=source(b);
            auto right=useRight && !constant && c<stackTop?source(c):nullptr;
            if(selector || right){
                if(!useRight)next=*selector;
                else if(!selector)next=*right;
                else{
                    next=*selector;
                    next.packId=0;
                    if(right)next.merge(*right,s.retainInputs);
                    const TValue* value=constant?(c<frame->p->sizek?frame->p->k+c:nullptr):
                                                (c<stackTop?frame->base+c:nullptr);
                    string text=right?right->expression:value?conditionValue(s,value):"?";
                    next.expression="("+selector->expression+(conjunction?" and ":" or ")+text+")";
                    next.bound();
                }
                next.reg=dest;
                ++s.sources.logicResults;
            }
        }else if(concat && b<=c && c<stackTop){
            // luaV_concat can overwrite temporary operands and invoke a
            // metamethod. Only combine primitive strings and numbers.
            bool primitive=true,tracked=false;
            for(int i=b;i<=c;++i){
                auto v=frame->base+i;
                if(!ttisstring(v) && !ttisnumber(v)){primitive=false;break;}
                if(source(i))tracked=true;
            }
            if(primitive && tracked){
                next.reg=dest;
                next.expression="(";
                for(int i=b;i<=c;++i){
                    auto item=source(i);
                    if(item)next.merge(*item,s.retainInputs);
                    if(next.expression.size()<=240){
                        if(i!=b)next.expression+=" .. ";
                        next.expression+=item?item->expression:conditionValue(s,frame->base+i);
                    }
                }
                next.expression+=")";
                next.bound();
                ++s.sources.concatResults;
            }
        }else if(op==LOP_LOADB)next=booleanResult(s,frame,pc,stackTop);
        else if(op==LOP_MOVE){
            if(auto src=source(b)){next=*src;next.reg=dest;}
        }else if(arithmetic){
            const auto* left=kr?nullptr:source(b);
            const auto* right=(!unary && !rk && op!=LOP_IDIVK)?source(c):nullptr;
            if(left || right){
                auto number=[&](int i,bool constant)->const TValue*{
                    if(constant)return i<frame->p->sizek?frame->p->k+i:nullptr;
                    return i<frame->p->maxstacksize?frame->base+i:nullptr;
                };
                auto x=number(b,kr),y=unary?nullptr:number(c,rk || op==LOP_IDIVK);
                if(x && (op==LOP_NOT || ttisnumber(x)) && (unary || (y && ttisnumber(y)))){
                    static const char* names[]={" + "," - "," * "," / "," % "," ^ "};
                    const char* sign=rr?names[op-LOP_ADD]:rk?names[op-LOP_ADDK]:
                        op==LOP_SUBRK?" - ":op==LOP_DIVRK?" / ":" // ";
                    auto operand=[&](const RegisterSource* src,const TValue* v){
                        if(!src)return numberText(nvalue(v));
                        next.merge(*src,s.retainInputs);
                        return src->expression;
                    };
                    string text=operand(left,x);
                    if(unary)text=string(op==LOP_NOT?"not ":"- ")+text;
                    else text+=string(sign)+operand(right,y);
                    next.reg=dest;
                    next.expression="("+text+")";
                    next.bound();
                }
            }
        }
        // Unoptimized short-circuit selection may test the destination
        // and skip just one assignment to it. Require both paths to join
        // immediately, without extending dependencies into a whole block.
        int branchPC=s.recent.branch;
        if(branchPC==pc-1 && branchPC>=0 && s.recent.destination==pc &&
           (op==LOP_MOVE || op==LOP_LOADK || op==LOP_LOADN || op==LOP_LOADNIL ||
            (op==LOP_LOADB && !c))){
            auto jump=frame->p->code[branchPC];
            auto test=LuauOpcode(LUAU_INSN_OP(jump));
            if((test==LOP_JUMPIF || test==LOP_JUMPIFNOT) && LUAU_INSN_A(jump)==dest &&
               int(Luau::getJumpTarget(jump,uint32_t(branchPC)))==pc+1){
                if(auto selector=source(dest)){
                    string chosen;
                    int k=LUAU_INSN_D(word);
                    if(next.reg>=0)chosen=next.expression;
                    else if(op==LOP_MOVE && b<stackTop)chosen=conditionValue(s,frame->base+b);
                    else if(op==LOP_LOADN)chosen=std::to_string(k);
                    else if(op==LOP_LOADNIL)chosen="nil";
                    else if(op==LOP_LOADB)chosen=b?"true":"false";
                    else if(op==LOP_LOADK && k>=0 && k<frame->p->sizek)chosen=conditionValue(s,frame->p->k+k);
                    if(!chosen.empty()){
                        next.merge(*selector,s.retainInputs);
                        next.reg=dest;
                        next.expression="("+selector->expression+(test==LOP_JUMPIF?" or ":" and ")+chosen+")";
                        next.bound();
                        ++s.sources.logicResults;
                    }
                }
            }
        }
        bool single=field || arithmetic || logic || concat || op==LOP_MOVE || op==LOP_LOADK || op==LOP_LOADN ||
            op==LOP_LOADNIL || op==LOP_LOADB || op==LOP_GETGLOBAL || op==LOP_GETIMPORT ||
            op==LOP_GETUPVAL || op==LOP_LOADKX;
        bool branch=(op>=LOP_JUMPIF && op<=LOP_JUMPIFNOTLT) ||
                    (op>=LOP_JUMPXEQKNIL && op<=LOP_JUMPXEQKS) ||
                    op==LOP_JUMP || op==LOP_JUMPBACK || op==LOP_JUMPX;
        bool numericLoop=op==LOP_FORNPREP || op==LOP_FORNLOOP;
        // The bound controls execution but never contributes to the
        // arithmetic value of the index. Do not infer slow-path coercions.
        bool numericValues=numericLoop && dest+2<stackTop && ttisnumber(frame->base+dest) &&
            ttisnumber(frame->base+dest+1) && ttisnumber(frame->base+dest+2);
        if(numericValues && op==LOP_FORNLOOP){
            auto index=source(dest+2);
            auto stride=source(dest+1);
            if(index || stride){
                next.reg=dest+2;
                if(index)next.merge(*index,s.retainInputs);
                if(stride)next.merge(*stride,s.retainInputs);
                next.expression="("+(index?index->expression:numberText(nvalue(frame->base+dest+2)))+
                    " + "+(stride?stride->expression:numberText(nvalue(frame->base+dest+1)))+")";
                next.bound();
            }
        }
        bool iterator=op==LOP_FORGLOOP || op==LOP_FORGPREP || op==LOP_FORGPREP_NEXT || op==LOP_FORGPREP_INEXT;
        bool store=branch || numericLoop || iterator || op==LOP_PREPVARARGS ||
            op==LOP_CAPTURE || op==LOP_CLOSEUPVALS || op==LOP_SETUPVAL || Luau::isFastCall(op) || op==LOP_SETTABLE || op==LOP_SETTABLEKS || op==LOP_SETTABLEN || op==LOP_SETUDATAKS || op==LOP_SETLIST;
        single|=op==LOP_GETVARARGS || op==LOP_LENGTH || op==LOP_NEWTABLE || op==LOP_DUPTABLE || op==LOP_NEWCLOSURE || op==LOP_DUPCLOSURE;
        if(!single && !invoke && !method && !store && op!=LOP_RETURN){
            ++s.sources.untrackedOps[unsigned(op)];
            s.sources.note(s.readSlots[0],s.steps,frame->p->bytecodeid,pc,op,"unsupported");
            s.readCount=0;
        }
        for(int i=s.readCount-1;i>=0;i--){
            int reg=s.readSlots[i].reg;
            if((concat && reg>=b && reg<=c) || (numericLoop && reg>=dest && reg<=dest+2 && (!numericValues || (op==LOP_FORNLOOP && reg==dest+2))) || (iterator && reg>=dest) ||
               (!store && reg==dest) || (op==LOP_GETVARARGS && reg>=dest && (!b || reg<dest+b-1)) || (invoke && reg>=dest) || (method && reg==dest+1)){
                --s.readCount;
                if(i!=s.readCount)s.readSlots[i]=std::move(s.readSlots[s.readCount]);
            }
        }
        if(next.reg>=0)s.addSource(std::move(next));
    }
    if(field || call){
        s.readDest=dest;
        s.readCall=call;
        s.readResults=call?c-1:1;
    }
    if(s.readCount || field || call || s.sources.load || s.sources.fresh>=0 || s.sources.packDest>=0)
        s.nextReadPC=(op==LOP_JUMP || op==LOP_JUMPBACK || op==LOP_JUMPX ||
                      op==LOP_FORGPREP || op==LOP_FORGPREP_NEXT || op==LOP_FORGPREP_INEXT)?
                     Luau::getJumpTarget(word,uint32_t(pc)):pc+Luau::getOpLength(op)+(op==LOP_LOADB?c:0);
}

void observeDecision(lua_State* L,Session& s,ThreadTrace& trace,const Proto* p,int pc,int depth,int line,bool linkedOnly=false){
    int priorEvents=s.events;
    auto& prev=trace.decision;
    if(prev.active){
        prev.active=false;
        bool same=prev.proto==p->bytecodeid && prev.depth==depth;
        bool known=same && prev.target!=prev.fall && (prev.target==pc || prev.fall==pc);
        bool result=(pc==prev.target)!=prev.inverted;
        string outcome=known?(result?"true":"false"):"?";
        string detail=",\"proto\":"+std::to_string(prev.proto)+",\"pc\":"+std::to_string(prev.pc)+
            ",\"predicate\":"+quote(prev.predicate,true)+",\"values\":"+quote(prev.values,true)+
            ",\"result\":"+(known?outcome:"null");
        detail+=",\"jump_when_true\":"+string(prev.inverted?"false":"true");
        detail+=",\"target\":"+std::to_string(prev.target)+",\"fallthrough\":"+std::to_string(prev.fall);
        if(prev.afterEvent && prev.inputs.empty()){
            detail+=",\"after_event\":"+std::to_string(prev.afterEvent)+",\"steps_after_event\":"+std::to_string(prev.afterDistance);
        }
        detail+=originMeta(prev.inputs,prev.partial);
        if(prev.lookup)detail+=R"(,"key_dependency":true)";
        if(prev.shortened)detail+=R"(,"expression_partial":true)";
        if(!prev.formulas.empty())detail+=R"(,"input_expression":)"+quote(prev.formulas,true);
        if(known)detail+=",\"destination\":"+std::to_string(pc)+",\"destination_line\":"+std::to_string(line)+
            ",\"outcome\":"+quote(pc==prev.target?"jump":"fallthrough",true);
        bool numeric=same && prev.pc>=0 && prev.pc<p->sizecode &&
            (LUAU_INSN_OP(p->code[prev.pc])==LOP_FORNPREP || LUAU_INSN_OP(p->code[prev.pc])==LOP_FORNLOOP);
        if(numeric)detail+=R"(,"numeric_for":true)";
        if(known && !numeric) prev.resolvedAt=s.steps;
        if(prev.lookup){
            auto key=std::make_tuple(reinterpret_cast<uintptr_t>(L->userdata),prev.proto,prev.pc);
            bool sample=false;
            if(s.lookupSites.size()<256 || s.lookupSites.count(key)){
                auto& site=s.lookupSites[key];
                sample=!site.first || (known && site.lastKnown!=int(result) && site.changes<3);
                site.observe(s.steps-1,known,result);
            }else ++s.ungroupedLookups;
            if(sample && s.lookupSamples<128)++s.lookupSamples;
            else prev.deferred=true;
        }
        if(prev.deferred){
            auto& slot=s.linkedTail[s.linkedTotal++%s.linkedTail.size()];
            slot=R"({"step":)"+std::to_string(s.steps-1)+detail+"}";
        }else emit(L,"condition","-- L"+std::to_string(prev.line)+"  "+prev.predicate+" → "+outcome+
            (prev.values.empty()?"":"  ·  "+prev.values),prev.line,detail);
    }
    // Consume the completed test before another conditional can overwrite it.
    if(!linkedOnly)observeBlock(L,s,trace,p,pc,depth,priorEvents);
    auto word=p->code[pc];
    auto op=LuauOpcode(LUAU_INSN_OP(word));
    bool numeric=op==LOP_FORNPREP || op==LOP_FORNLOOP;
    if(!numeric && !((op>=LOP_JUMPIF && op<=LOP_JUMPIFNOTLT) || (op>=LOP_JUMPXEQKNIL && op<=LOP_JUMPXEQKS)))return;
    bool nearby=s.lastEffect && s.effectThread==reinterpret_cast<uintptr_t>(L->userdata) &&
                s.steps>s.effectStep && s.steps-s.effectStep<=64;
    bool linked=false;
    if(s.readCount){
        int a=LUAU_INSN_A(word),b=-1;
        if(op>=LOP_JUMPIFEQ && op<=LOP_JUMPIFNOTLT && pc+1<p->sizecode)
            b=LUAU_INSN_AUX_A(p->code[pc+1]);
        for(int i=0;i<s.readCount;i++)
            if(s.readSlots[i].reg==a || s.readSlots[i].reg==b ||
               (numeric && (s.readSlots[i].reg==a+1 || s.readSlots[i].reg==a+2)))linked=true;
    }
    // Keep a small separate reserve for observed API results and the
    // first nearby test. Proximity alone never creates a data dependency.
    if((linkedOnly || numeric) && !linked)return;
    if(numeric){
        int base=LUAU_INSN_A(word);
        auto frame=L->ci->base;
        if(base+2>=p->maxstacksize || base+2>=L->top-frame ||
           !ttisnumber(frame+base) || !ttisnumber(frame+base+1) || !ttisnumber(frame+base+2))return;
    }
    bool reserve=s.decisionCount>=768;
    if(reserve){
        if(!s.decisionLimit){
            s.decisionLimit=true;
            emit(L,"condition_limit","-- Comparison sample limit reached",line);
        }
        if(!linked && (!nearby || s.nearbyCount>=64))return;
        // Leave the window open for another site when this one is full.
        if(!linked && s.nearbySites[{p->bytecodeid,pc}]>=2)return;
    }
    auto& slot=s.decisionCache[(unsigned(p->bytecodeid)*71u+unsigned(pc))&127u];
    if(slot.proto!=p->bytecodeid || slot.key!=pc || !slot.value)
        slot={p->bytecodeid,pc,&s.decisionSites[{p->bytecodeid,pc}]};
    auto& seen=*slot.value;
    if(seen>=12 && !reserve && !linked){
        if(seen==12){
            seen++;
            emit(L,"condition_limit","-- L"+std::to_string(line)+"  Further comparisons here omitted",line,
                ",\"proto\":"+std::to_string(p->bytecodeid)+",\"pc\":"+std::to_string(pc));
        }
        return;
    }
    int length=Luau::getOpLength(op);
    if(pc+length>p->sizecode)return;
    auto aux=length>1?p->code[pc+1]:0;
    int a=LUAU_INSN_A(word);
    if(a>=p->maxstacksize)return;
    prev.values.clear();
    prev.inputs.clear();
    prev.formulas.clear();
    prev.lookup=prev.partial=prev.shortened=false;
    prev.deferred=linked && reserve && s.linkedCount>=128;
    prev.afterEvent=nearby?s.lastEffect:0;
    prev.afterDistance=nearby?int(s.steps-s.effectStep):0;
    if(nearby)s.lastEffect=0;
    auto operand=[&](int reg){
        if(reg>=p->maxstacksize)return string("?");
        string text=conditionValue(s,L->ci->base+reg);
        for(int i=0;i<s.readCount;i++){
            const auto& src=s.readSlots[i];
            if(src.reg==reg){
                prev.inputs.insert(src.inputs.begin(),src.inputs.end());
                if(!prev.formulas.empty())prev.formulas+=", ";
                prev.formulas+=src.expression;
                prev.partial|=src.partial;
                prev.shortened|=src.shortened;
                prev.lookup|=src.lookup;
                break;
            }
        }
        for(int i=0;i<std::min(p->sizelocvars,256);i++){
            const auto& loc=p->locvars[i];
            if(loc.reg!=reg || !loc.varname || pc<loc.startpc || pc>=loc.endpc)continue;
            string_view name(getstr(loc.varname),loc.varname->len);
            if(!identifier(name))continue;
            if(name!=text){
                if(!prev.values.empty())prev.values+=", ";
                prev.values+=string(name)+" = "+text;
            }
            return string(name);
        }
        for(int i=0;i<s.readCount;i++){
            const auto& slot=s.readSlots[i];
            if(slot.reg!=reg)continue;
            if(!prev.values.empty())prev.values+=", ";
            prev.values+=slot.expression+" = "+text;
            return slot.expression;
        }
        return text;
    };
    prev.inverted=op==LOP_JUMPIFNOT || op==LOP_JUMPIFNOTEQ || op==LOP_JUMPIFNOTLE || op==LOP_JUMPIFNOTLT;
    if(numeric){
        string index=operand(a+2),stride=operand(a+1),limit=operand(a);
        if(op==LOP_FORNLOOP)index="("+index+" + "+stride+")";
        bool positive=nvalue(L->ci->base+a+1)>0;
        prev.predicate=positive?index+" <= "+limit:limit+" <= "+index;
        prev.inverted=op==LOP_FORNPREP;
    }else if(op==LOP_JUMPIF || op==LOP_JUMPIFNOT){
        prev.predicate=operand(a);
        prev.predicate="truthy("+prev.predicate+")";
    }else{
        prev.predicate=operand(a);
        string rhs;
        if(op>=LOP_JUMPXEQKNIL && op<=LOP_JUMPXEQKS){
            prev.inverted=LUAU_INSN_AUX_NOT(aux);
            if(op==LOP_JUMPXEQKNIL)rhs="nil";
            else if(op==LOP_JUMPXEQKB)rhs=LUAU_INSN_AUX_KB(aux)?"true":"false";
            else {
                int k=LUAU_INSN_AUX_KV(aux);
                if(k>=p->sizek)return;
                rhs=conditionValue(s,p->k+k);
            }
        }else rhs=operand(LUAU_INSN_AUX_A(aux));
        prev.predicate+=(op==LOP_JUMPIFLE || op==LOP_JUMPIFNOTLE)?" <= ":
                        (op==LOP_JUMPIFLT || op==LOP_JUMPIFNOTLT)?" < ":" == ";
        prev.predicate+=rhs;
    }
    prev.proto=p->bytecodeid;prev.pc=pc;prev.depth=depth;prev.line=line;
    prev.target=int(Luau::getJumpTarget(word,uint32_t(pc)));
    prev.fall=pc+length;
    prev.active=true;
    ++seen;
    // Key selection has its own sample pool so repeated lookups do not
    // displace comparisons on directly observed values.
    if(prev.lookup)prev.deferred=false;
    else if(!reserve)++s.decisionCount;
    else if(linked){if(!prev.deferred)++s.linkedCount;}
    else {
        ++s.nearbyCount;
        ++s.nearbySites[{p->bytecodeid,pc}];
    }
}
