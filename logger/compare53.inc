/* Included in the staged Lua 5.3 VM. No Lua calls while describing operands. */
#include <stdio.h>
#include <float.h>
#include <stdint.h>
#include <string.h>
extern void logger_comparison(lua_State* L,unsigned proto,int line,int definition,int pc,int destination,
                              int jumpWhenTrue,int result,const char* expr);
static void describe53(char *dst,size_t n,const TValue *v){
    if(ttisnil(v)) snprintf(dst,n,"nil");
    else if(ttisboolean(v)) snprintf(dst,n,"%s",bvalue(v)?"true":"false");
    else if(ttisinteger(v)) snprintf(dst,n,LUA_INTEGER_FMT,ivalue(v));
    else if(ttisfloat(v)) snprintf(dst,n,LUA_NUMBER_FMT,fltvalue(v));
    else if(ttisstring(v)){
        size_t j=1,k=0;
        dst[0]='"';
        for(;k<vslen(v)&&j+6<n;k++){
            unsigned char c=(unsigned char)svalue(v)[k];
            if(c<32||c>=127||c=='"'||c=='\\'){
                snprintf(dst+j,5,"\\%03u",(unsigned)c);
                j+=4;
            }else dst[j++]=(char)c;
        }
        dst[j++]='"';
        if(k<vslen(v))dst[j++]='~';
        dst[j]=0;
    }else snprintf(dst,n,"<%s>",ttistable(v)?"table":ttisfunction(v)?"function":
                  ttisthread(v)?"thread":"userdata");
}
extern void logger_comparison_limit(lua_State*);
static unsigned compare53_count=0;
static unsigned proto53_count=0;
static int truncated53=0;
static struct {
    uintptr_t key;
    unsigned id;
} protos53[2048];
static struct {
    unsigned proto;
    int pc,line,target;
    unsigned count,attempts,jumps,passes;
} sites53[4096];
unsigned logger_total53=0,logger_unindexed53=0;
int logger_site53(unsigned k,int *out){
    if(k>=4096 || !sites53[k].proto)return 0;
    out[0]=sites53[k].proto;out[1]=sites53[k].pc;out[2]=sites53[k].line;
    out[3]=sites53[k].target;out[4]=sites53[k].jumps;out[5]=sites53[k].passes;
    out[6]=sites53[k].attempts-sites53[k].jumps-sites53[k].passes;
    return 1;
}
static unsigned sample53(Proto* p,int pc,int line,int target,unsigned *slot){
    unsigned k=(unsigned)((uintptr_t)p>>4)&2047u,probe,id;
    ++logger_total53;
    for(probe=0;probe<32;probe++,k=(k+1)&2047u){
        if(!protos53[k].key){
            protos53[k].key=(uintptr_t)p;
            protos53[k].id=++proto53_count;
        }
        if(protos53[k].key==(uintptr_t)p)break;
    }
    if(probe==32)return 0;
    id=protos53[k].id;
    k=(id*71u+(unsigned)pc)&4095u;
    for(probe=0;probe<32;probe++,k=(k+1)&4095u){
        if(!sites53[k].proto){sites53[k].proto=id;sites53[k].pc=pc;}
        if(sites53[k].proto==id && sites53[k].pc==pc){
            *slot=k;
            sites53[k].line=line;
            sites53[k].target=target;
            ++sites53[k].attempts;
            if(compare53_count>=1024 || sites53[k].count>=8)return 0;
            ++sites53[k].count;
            ++compare53_count;
            return id;
        }
    }
    return 0;
}
static int observe53(lua_State* L,CallInfo *ci,Proto* p,Instruction i,const TValue* a,const TValue* b){
    int op=GET_OPCODE(i),test=op==OP_TEST || op==OP_TESTSET;
    int pc=(int)(ci->u.l.savedpc-p->code)-1;
    int sense=test?GETARG_C(i):GETARG_A(i);
    int line=p->lineinfo && pc>=0 && pc<p->sizelineinfo?p->lineinfo[pc]:-1;
    int target=pc+2+GETARG_sBx(*ci->u.l.savedpc);
    char lhs[72],rhs[72],expr[168];
    unsigned slot=4096;
    unsigned sample=sample53(p,pc,line,target,&slot);
    int result;
    if(slot==4096)++logger_unindexed53;
    if(!sample && !truncated53){truncated53=1;logger_comparison_limit(L);}
    if(sample){
        describe53(lhs,sizeof(lhs),a);
        if(!test)describe53(rhs,sizeof(rhs),b);
    }
    /* A metamethod can move the stack. Only pre-copied data is used below. */
    result=test?!l_isfalse(a):op==OP_EQ?luaV_equalobj(L,a,b):
           op==OP_LT?luaV_lessthan(L,a,b):luaV_lessequal(L,a,b);
    /* Errors during __lt etc. leave an attempted comparison with unknown outcome. */
    if(slot<4096){
        if(result==sense)++sites53[slot].jumps;
        else ++sites53[slot].passes;
    }
    if(sample){
        if(test)snprintf(expr,sizeof(expr),"truthy(%s)",lhs);
        else snprintf(expr,sizeof(expr),"%s %s %s",lhs,op==OP_EQ?"==":op==OP_LT?"<":"<=",rhs);
        logger_comparison(L,sample,line,p->linedefined,pc,result==sense?target:pc+2,sense,result,expr);
    }
    return result;
}

/* Called only after the VM has committed a write. No Lua calls, guest
   metamethods or stack operations are used to describe either operand. */
extern const void* logger_env53;
extern void logger_store53(lua_State*,int,const char*,const char*,int);
static int literal53(char* dst,size_t n,const TValue* v){
    if(ttisfloat(v)){
        lua_Number x=fltvalue(v);
        if(x!=x)snprintf(dst,n,"(0/0)");
        else if(x>DBL_MAX || x< -DBL_MAX)snprintf(dst,n,x<0?"(-1/0)":"(1/0)");
        else {
            snprintf(dst,n,"%.17g",(double)x);
            if(!strpbrk(dst,".eE"))strcat(dst,".0");
        }
        return 1;
    }
    describe53(dst,n,v);
    return ttisnil(v) || ttisboolean(v) || ttisinteger(v) ||
           (ttisstring(v) && dst[strlen(dst)-1]=='"');
}
static void stored53(lua_State* L,Table* target,const TValue* key,const TValue* value){
    char k[260],v[1028];
    int line=-1,complete;
    if(!logger_env53 || target!=logger_env53)return;
    if(isLua(L->ci)){
        Proto* p=clLvalue(L->ci->func)->p;
        int pc=(int)(L->ci->u.l.savedpc-p->code)-1;
        if(p->lineinfo && pc>=0 && pc<p->sizelineinfo)line=p->lineinfo[pc];
    }
    complete=literal53(k,sizeof k,key);
    complete&=literal53(v,sizeof v,value);
    logger_store53(L,line,k,v,complete);
}
