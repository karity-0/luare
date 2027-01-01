// Lua 5.3 can inspect its own compiled functions. Keep the syntax decisions
// discarded by register lifting, but reference values in Plan53 rather than
// copying input text. A second text-only compile must reproduce the complete
// unstripped prototype tree before these hints can be exported.
#include <map>
#include <vector>
extern "C" {
#include "llex.h"
#include "lparser.h"
}

namespace {
struct Syntax53 {
    struct Part { int token,line; std::string value; };
    static constexpr size_t limit=3*1024*1024;
    // A compiler-only diagnostic can expand repeated references up to
    // the worker's text input limit. The exported plan stays bounded.
    size_t textLimit=limit;
    std::vector<Part> parts;
    size_t bytes=0,folded=0;
    bool recording=false,dumped=false;

    void finish(){
        recording=false;
        std::vector<Part>().swap(parts);
    }

    static std::string integer(lua_Integer v){
        return v==LUA_MININTEGER?"0x8000000000000000":std::to_string(v);
    }
    static std::string number(lua_Number v){
        char buf[48];
        std::snprintf(buf,sizeof buf,"%.17g",v);
        std::string s=buf;
        return s.find_first_of(".e")==s.npos?s+".0":s;
    }
    static std::string quoted(const TString* ts){
        std::string out="\"";
        for(size_t i=0;i<tsslen(ts);i++){
            unsigned char c=getstr(ts)[i];
            if(c>=32&&c<=126&&c!='"'&&c!='\\')out+=char(c);
            else{
                out+='\\';
                out+=char('0'+c/100);
                out+=char('0'+c/10%10);
                out+=char('0'+c%10);
            }
        }
        return out+'"';
    }
    void next(LexState* ls,const char* word){
        if(!recording)return;
        const auto& v=ls->t.seminfo;
        int t=ls->t.token;
        if(parts.size()>=300000||ls->linenumber>1000000||
           ((t==TK_NAME||t==TK_STRING)&&tsslen(v.ts)>524288)){
            recording=false;return;
        }
        std::string s;
        switch(t){
        case TK_NAME:s.assign(getstr(v.ts),tsslen(v.ts));break;
        case TK_STRING:s=quoted(v.ts);break;
        case TK_INT:s=integer(v.i);break;
        case TK_FLT:s=number(v.r);break;
        case TK_EOS:break;
        default:if(word)s=word;else s+=char(t);
        }
        if((bytes+=s.size()+1)>textLimit){recording=false;return;}
        parts.push_back({t,ls->linenumber,std::move(s)});
    }
    // Use the compiler's own reduction only for a constant expression
    // with no instructions, jumps or line transitions. The lookahead
    // belongs to the enclosing grammar production.
    void reduce(size_t mark,const expdesc* e){
        if(!recording||mark+2>=parts.size()||e->t!=-1||e->f!=-1||
           (e->k!=VKINT&&e->k!=VKFLT)||parts[mark].line!=parts[parts.size()-2].line)return;
        auto& p=parts[mark];
        p.token=e->k==VKINT?TK_INT:TK_FLT;
        p.value=e->k==VKINT?integer(e->u.ival):number(e->u.nval);
        parts[mark+1]=std::move(parts.back());
        parts.resize(mark+2);
        folded++;
    }
    // Indices follow Plan53's preorder. The two low bits distinguish
    // constants, lexical symbols and field/global names from string keys.
    struct Symbols {
        std::map<std::string,int> values;
        int locals=0,constants=0;
        void add(const Proto* p){
            for(int i=0;i<p->sizelocvars;i++,locals++){
                auto* ts=p->locvars[i].varname;
                if(tsslen(ts)<=96)values.emplace(getstr(ts),512+locals*4+1);
            }
            for(int i=0;i<p->sizek;i++,constants++){
                const auto* k=p->k+i;
                const int id=512+constants*4;
                if(ttisinteger(k))values.emplace(integer(ivalue(k)),id);
                else if(ttisfloat(k))values.emplace(number(fltvalue(k)),id);
                else if(ttisstring(k)){
                    auto ts=tsvalue(k);
                    values.emplace(quoted(ts),id);
                    const char* name=getstr(ts);
                    if(tsslen(ts)&&tsslen(ts)<=96&&!(name[0]>='0'&&name[0]<='9')&&
                       strspn(name,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789")==tsslen(ts))
                        values.emplace(name,id+2);
                }
            }
            for(int i=0;i<p->sizep;i++)add(p->p[i]);
        }
    };
    static int collect(lua_State*,const void* data,size_t n,void* ctx){
        auto& dst=*static_cast<std::string*>(ctx);
        if(n>limit-dst.size())return 1;
        if(n)dst.append(static_cast<const char*>(data),n);
        return 0;
    }
    std::string code,layout,original;
    const char* reason="capacity";
    void prepare(lua_State* L){
        bool valid=recording&&!parts.empty()&&parts.back().token==TK_EOS;
        recording=false;
        if(!valid||folded>300000)return;
        Symbols symbols;
        symbols.add(clLvalue(L->top-1)->p);
        int line=1;
        for(const auto& p:parts){
            if(p.line>line){
                code.append(p.line-line,'\n');
                layout+="-"+std::to_string(p.line-line)+",";
                line=p.line;
            }else if(!code.empty()&&p.token!=TK_EOS)code+=' ';
            if(p.token==TK_EOS)break;
            int id=p.token;
            if(id>TK_EOS){
                auto it=symbols.values.find(p.value);
                if(it==symbols.values.end()){
                    reason=id==TK_NAME?"unbound name":id==TK_STRING?"unbound string":"unbound number";
                    layout.clear();return;
                }
                id=it->second;
            }
            layout+=std::to_string(id)+",";
            code+=p.value;
            if(layout.size()>limit||code.size()>textLimit){layout.clear();return;}
        }
        if(layout.empty()||code.size()>textLimit||lua_dump(L,collect,&original,0)!=0){layout.clear();return;}
        layout.pop_back();
    }
    void attach(std::string& plan,bool compileOnly=false){
        if(!dumped&&!compileOnly)return;
        if(layout.empty()||layout.size()+plan.size()+128>limit){
            plan+=",\"lua53_replay_omitted\":\""+std::string(reason)+"\"";
            return;
        }
        // No libraries or execution in this state. Neither dump leaves
        // this worker and the guest never sees a substituted result.
        lua_State* check=luaL_newstate();
        if(!check)return;
        std::string compiled;
        bool same=luaL_loadbufferx(check,code.data(),code.size(),"=input","t")==LUA_OK&&
                  lua_dump(check,collect,&compiled,0)==0&&compiled==original;
        lua_close(check);
        if(!same){plan+=",\"lua53_replay_omitted\":\"recompile mismatch\"";return;}
        plan.pop_back();
        plan+=",\"syntax\":{\"version\":1,\"folded\":"+std::to_string(folded)+
              ",\"layout\":["+layout+"]}}";
    }
};
Syntax53 syntax53;
}

extern "C" void logger_token53(LexState* ls,const char* word){
    syntax53.next(ls,word);
}
extern "C" size_t logger_mark53(){
    return syntax53.parts.empty()?0:syntax53.parts.size()-1;
}
extern "C" void logger_reduce53(size_t mark,const expdesc* e){
    syntax53.reduce(mark,e);
}
