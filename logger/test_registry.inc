// In-memory Studio play tests. Guest callbacks share the enclosing worker limits.
namespace localTests {
double clockNow(){
    return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
using Record=Session::TestRecord;
using Registry=Session::TestRegistry;

bool handles(string_view c,string_view k){
    if(c=="TestSuite")return k=="RegisterTest" || k=="GetTestTags";
    if(c=="TestCase")return k=="Check" || k=="Require" || k=="GetTestTags";
    if(c=="TestExecutionContext")return k=="Skip";
    if(c=="TestResult")return k=="GetFailures" || k=="GetTestTags";
    if(c=="TestFailure")return k=="GetActual" || k=="GetExpected" || k=="GetSource";
    return c=="TestRunResult" && k=="GetTests";
}

void spend(lua_State* L,size_t amount=1){
    auto& r=session(L).tests;
    if((r.work+=amount)>2000000 || r.records.size()>=4096)stop(session(L),"test registry budget",L);
}
int create(lua_State* L,const char* cls){
    spend(L,32);
    makeObject(L,{},cls);
    auto o=object(L,-1);
    instance(L,o,cls);
    session(L).tests.records.emplace(o->id,Record{});
    return o->id;
}
void field(lua_State* L,const char* key){
    property(L,object(L,-2),key,-1);
    lua_pop(L,1);
}
void text(lua_State* L,const char* key,const string& value){
    spend(L,value.size());
    lua_pushlstring(L,value.data(),value.size());field(L,key);
}
void number(lua_State* L,const char* key,double value){
    lua_pushnumber(L,value);field(L,key);
}
void identity(lua_State* L,const Record& x){
    text(L,"SuiteName",x.suite);
    text(L,"TestName",x.name);
    text(L,"TestId",x.key);
}
void list(lua_State* L,const std::vector<int>& items){
    spend(L,items.size());
    lua_createtable(L,int(items.size()),0);
    int i=0;
    for(int id:items){
        lua_getref(L,session(L).tree.at(id).ref);
        lua_rawseti(L,-2,++i);
    }
}
void tags(lua_State* L,int idx,const char* fieldName,std::vector<string>& dst){
    if(!lua_istable(L,idx))return;
    lua_rawgetfield(L,idx,fieldName);
    if(!lua_isnil(L,-1)){
        auto fail=[&](){engineError(L,"TestService registration: '%s' must be an array of strings.",fieldName);};
        if(!lua_istable(L,-1))fail();
        int n=lua_objlen(L,-1);
        if(n>256)stop(session(L),"test tag budget",L);
        for(int i=1;i<=n;++i){
            lua_rawgeti(L,-1,i);
            if(lua_type(L,-1)!=LUA_TSTRING)fail();
            string tag(bytes(L,-1));
            spend(L,tag.size()+dst.size()+1);
            if(std::find(dst.begin(),dst.end(),tag)==dst.end())dst.push_back(tag);
            lua_pop(L,1);
        }
    }
    lua_pop(L,1);
}
string escaped(const string& name){
    string out;
    for(char ch:name){
        if(ch=='/' || ch=='\\')out.push_back('\\');
        out.push_back(ch);
    }
    return out;
}
int registration(lua_State* L,int owner,bool suite,bool nested,const string& call){
    auto& r=session(L).tests;
    string name=instanceStringArg(L,2);
    spend(L,name.size()+1);
    if(name.empty()){
        if(!suite)engineError(L,"RegisterTest: the test name must not be empty.");
        engineError(L,"RegisterSuite: the suite name must not be empty.");
    }
    if(!suite && !lua_isfunction(L,3)){
        if(lua_isnoneornil(L,3))engineError(L,"Argument 2 missing or nil");
        engineError(L,"Unable to cast %s to Function",lua_istable(L,3)?"Array":lua_typename(L,lua_type(L,3)));
    }
    Record x;
    if(nested){
        auto& parent=r.records.at(owner);
        for(auto& tag:parent.tags)spend(L,tag.size()+1);
        x.suite=parent.suite;x.tags=parent.tags;x.timeout=parent.timeout;
    }else if(suite)x.suite=name;
    int options=suite?3:4;
    if(!lua_isnoneornil(L,options)){
        if(!lua_istable(L,options))engineError(L,"Unable to cast value to Dictionary");
        tags(L,options,"Tags",x.tags);
        lua_rawgetfield(L,options,"TimeoutSec");
        if(!lua_isnil(L,-1)){
            x.timeout=luaL_checknumber(L,-1);
            if(!(x.timeout>=0 && x.timeout<=86400))
                engineError(L,"TestService registration: 'TimeoutSec' must be from 0 to 86400 seconds (0 means TestService sets no timeout; the place's script timeout still applies).");
        }
        lua_pop(L,1);
    }
    if(suite && r.suites.count(name)){
        int id=r.suites.at(name);
        auto& prev=r.records.at(id);
        if((!x.tags.empty() && x.tags!=prev.tags) || (x.timeout!=30 && x.timeout!=prev.timeout))
            engineError(L,"TestService:RegisterSuite('%s') was already registered with different options.",name.c_str());
        lua_getref(L,session(L).tree.at(id).ref);
        return scene::returned(L,call);
    }
    if(!suite){
        x.name=name;
        x.key=escaped(x.suite)+"/"+escaped(name);
        if(r.ids.count(x.key))engineError(L,"RegisterTest: duplicate TestId '%s'",x.key.c_str());
        x.callback=lua_ref(L,3);
    }
    int id=create(L,suite?"TestSuite":"TestCase");
    if(suite){
        text(L,"SuiteName",x.suite);r.suites[name]=id;
    }else{
        identity(L,x);r.ids[x.key]=id;r.order.push_back(id);
    }
    number(L,"TimeoutSec",x.timeout);
    r.records.at(id)=std::move(x);
    return scene::returned(L,call);
}

// Compare plain arrays and dictionaries without invoking guest metamethods.
bool same(lua_State* L,int a,int b,int depth=0){
    spend(L);
    if(lua_rawequal(L,a,b))return true;
    if(!lua_istable(L,a) || !lua_istable(L,b) || depth>=16)return false;
    luaL_checkstack(L,5,"test comparison");
    int top=lua_gettop(L),count=0;
    a=lua_absindex(L,a);b=lua_absindex(L,b);
    lua_pushnil(L);
    while(lua_next(L,a)){
        ++count;
        lua_pushvalue(L,-2);lua_rawget(L,b);
        if(!same(L,-2,-1,depth+1)){lua_settop(L,top);return false;}
        lua_pop(L,2);
    }
    lua_pushnil(L);
    while(lua_next(L,b)){spend(L);--count;lua_pop(L,1);}
    return !count;
}

int check(lua_State* L,int id,bool require,const string& call){
    auto& s=session(L);
    auto& r=s.tests;
    string msg=lua_isnoneornil(L,4)?"":instanceStringArg(L,4);
    if(msg.empty())msg="Values are not equal";
    if(lua_gettop(L)<3)lua_settop(L,3);
    bool pass=same(L,2,3);
    if(id==r.active && r.result){
        auto& result=r.records.at(r.result);
        if(pass)++result.passed;
        else{
            int failure=create(L,"TestFailure");
            auto& f=r.records.at(failure);
            f.actual=lua_ref(L,2);f.expected=lua_ref(L,3);
            text(L,"Message",msg);text(L,"Matcher","equal");
            lua_Debug ar{};
            int line=0;
            for(int i=0;i<32 && lua_getinfo(L,i,"l",&ar);++i)
                if(ar.currentline>0){line=ar.currentline;break;}
            number(L,"Line",line);
            text(L,"StackTrace",lua_debugtrace(L));
            result.items.push_back(failure);
            lua_pop(L,1);
        }
    }
    if(!pass && require)engineError(L,"Require failed: %s",msg.c_str());
    return scene::done(L,call);
}

struct Filter {
    string suite,key,name;
    std::vector<string> include;
    bool matches(const Record& x)const{
        if((!suite.empty() && suite!=x.suite) || (!key.empty() && key!=x.key) ||
           x.name.find(name)==string::npos)return false;
        if(include.empty())return true;
        for(auto& tag:include)if(std::find(x.tags.begin(),x.tags.end(),tag)!=x.tags.end())return true;
        return false;
    }
};
Filter filter(lua_State* L){
    Filter f;
    if(lua_isnoneornil(L,2))return f;
    if(!lua_istable(L,2))engineError(L,"Unable to cast value to Dictionary");
    lua_pushnil(L);
    while(lua_next(L,2)){
        if(lua_type(L,-2)!=LUA_TSTRING)engineError(L,"TestService:RunTestsAsync: invalid filter key");
        string k(bytes(L,-2));
        if(k=="Suite" || k=="TestId" || k=="NamePattern"){
            if(lua_type(L,-1)!=LUA_TSTRING)engineError(L,"TestService:RunTestsAsync: expected string");
            auto& target=k=="Suite"?f.suite:k=="TestId"?f.key:f.name;
            target=string(bytes(L,-1));
            spend(L,target.size());
        }else if(k!="IncludeTags")
            engineError(L,"TestService:RunTestsAsync: unknown filter field '%s'. Valid fields: Suite, TestId, NamePattern, IncludeTags.",k.c_str());
        lua_pop(L,1);
    }
    tags(L,2,"IncludeTags",f.include);
    return f;
}

void runOne(lua_State* L,int id,int run,int& passed,int& failed,int& skipped){
    auto& s=session(L);
    auto& r=s.tests;
    auto& x=r.records.at(id);
    const double started=s.now;
    const double deadline=x.timeout>0?started+x.timeout:std::numeric_limits<double>::infinity();
    auto begin=clockNow();
    int result=create(L,"TestResult");
    auto& y=r.records.at(result);
    r.records.at(run).items.push_back(result);
    for(auto& tag:x.tags)spend(L,tag.size()+1);
    y.tags=x.tags;
    identity(L,x);
    int context=create(L,"TestExecutionContext");
    if(s.callbackDepth>=24)stop(s,"callback nesting budget",L);
    auto child=lua_newthread(L);
    lua_singlestep(child,1);
    lua_getref(child,x.callback);
    lua_getref(child,s.tree.at(id).ref);
    lua_getref(child,s.tree.at(context).ref);
    r.active=id;r.context=context;r.result=result;
    ++s.callbackDepth;
    s.recent={};
    int status=lua_resume(child,L,2);
    --s.callbackDepth;
    finishSchedulingSlice(s,child);
    if(status==LUA_YIELD)status=drainJobs(L,status,child,deadline);
    r.active=r.context=r.result=0;
    string err;
    bool timedOut=status==LUA_YIELD && std::isfinite(deadline);
    if(status==LUA_YIELD){
        auto it=s.scheduled.find(child);
        if(it!=s.scheduled.end())removePending(L,it->second);
        lua_resetthread(child);
        if(!timedOut)err="Test suspended without a scheduled wake or timeout";
    }else if(status!=LUA_OK && !y.skipped){
        err=lua_gettop(child) && lua_isstring(child,-1)?string(bytes(child,-1)):"Test callback failed";
    }
    lua_pop(L,2); // child, context
    const char* state="Pass";
    if(timedOut){++failed;state="TimedOut";}
    else if(y.skipped){++skipped;state="Skipped";}
    else if(status!=LUA_OK || !y.items.empty()){++failed;state="Fail";}
    else ++passed;
    pushDefaultEnum(L,"TestCaseStatus",state);field(L,"Status");
    number(L,"PassedChecks",y.passed);number(L,"FailedChecks",double(y.items.size()));
    number(L,"Duration",s.now-started+(clockNow()-begin));
    text(L,"SkipReason",y.skip);text(L,"UncaughtError",err);
    lua_pop(L,1);
}
int run(lua_State* L,const string& call){
    auto& r=session(L).tests;
    if(r.running)engineError(L,"TestService:RunTestsAsync is already running");
    auto f=filter(L);
    const double started=session(L).now;
    auto begin=clockNow();
    int run=create(L,"TestRunResult");
    int passed=0,failed=0,skipped=0;
    // Iterate a snapshot. Tests registered inside a callback belong to later runs.
    auto order=r.order;
    r.running=true;
    for(int id:order){
        auto& x=r.records.at(id);
        spend(L,1+x.name.size()+f.include.size()*x.tags.size());
        if(f.matches(x))runOne(L,id,run,passed,failed,skipped);
    }
    r.running=false;
    int total=passed+failed+skipped;
    pushDefaultEnum(L,"TestRunStatus",failed?"Fail":passed?"Pass":skipped?"Skipped":"NoTests");field(L,"Status");
    number(L,"Passed",passed);number(L,"Failed",failed);
    number(L,"Skipped",skipped);number(L,"Total",total);
    double duration=session(L).now-started+(clockNow()-begin);
    number(L,"Duration",duration);
    text(L,"Summary",std::to_string(passed)+" passed, "+std::to_string(failed)+" failed, "+
        std::to_string(skipped)+" skipped ("+std::to_string(total)+" total) in "+
        std::to_string(static_cast<long long>(duration*1000))+"ms");
    return scene::returned(L,call);
}

int invoke(lua_State* L,int id,const string& cls,string_view op,const string& call){
    auto& s=session(L);
    auto& r=s.tests;
    if(op=="RegisterTest" || op=="RegisterSuite")return registration(L,id,op=="RegisterSuite",cls=="TestSuite",call);
    if(op=="ListTests"){list(L,r.order);return scene::returned(L,call);}
    if(op=="RunTestsAsync")return run(L,call);
    if(op=="ResetTestRegistry"){
        if(r.running)engineError(L,"Cannot reset test registry during a run");
        for(int test:r.order)lua_unref(L,r.records.at(test).callback);
        r.suites.clear();r.ids.clear();r.order.clear();
        return scene::done(L,call);
    }
    if(!r.records.count(id))engineError(L,"Invalid test object");
    auto& x=r.records.at(id);
    if(op=="Check" || op=="Require")return check(L,id,op=="Require",call);
    if(op=="GetTestTags"){
        lua_createtable(L,int(x.tags.size()),0);
        int i=0;
        for(auto& tag:x.tags){spend(L,tag.size()+1);lua_pushlstring(L,tag.data(),tag.size());lua_rawseti(L,-2,++i);}
    }else if(op=="GetFailures" || op=="GetTests")list(L,x.items);
    else if(op=="GetSource")lua_getref(L,s.tree.at(s.entryScript).ref);
    else if(op=="GetActual" || op=="GetExpected"){
        auto ref=op=="GetActual"?x.actual:x.expected;
        if(ref==LUA_REFNIL)lua_pushnil(L);else lua_getref(L,ref);
    }else if(op=="Skip"){
        if(r.context!=id || !r.result)engineError(L,"Test is not running");
        auto& y=r.records.at(r.result);
        y.skip=instanceStringArg(L,2);y.skipped=true;
        engineError(L,"Test skipped: %s",y.skip.c_str());
    }else engineError(L,"Invalid test method");
    return scene::returned(L,call);
}
} // namespace localTests
