// A bounded selector evaluator over the local Instance tree. No guest
// property lookups or service calls are made while matching a selector.
namespace selectors {
struct Filter {string key,value;bool invert;};
struct Step {bool direct;std::vector<Filter> terms;};
class Parser {
    lua_State* L;
    string_view text;
    bool take(char ch){
        if(text.empty() || text[0]!=ch)return false;
        text.remove_prefix(1);return true;
    }
    void spaces(){
        while(take(' ') || take('\t') || take('\n') || take('\r')){}
    }
    [[noreturn]]void invalid(){luaL_error(L,"unsupported or invalid instance selector");}
    string id(){
        size_t n=0;
        while(n<text.size()){
            unsigned char c=text[n];
            if(!(c=='_' || c=='-' || (c>='a' && c<='z') || (c>='A' && c<='Z') || (c>='0' && c<='9')))break;
            ++n;
        }
        if(!n)invalid();
        string value(text.substr(0,n));text.remove_prefix(n);return value;
    }
    Filter term(){
        if(take('.'))return {"Tag",id(),false};
        if(take('#'))return {"Name",id(),false};
        if(take('[')){
            spaces();auto field=id();spaces();
            if(!take('=') || (field!="Name" && field!="ClassName" && field!="Archivable"))invalid();
            spaces();
            string value;
            if(take('"')){
                size_t end=text.find('"');if(end==string_view::npos)invalid();
                value=string(text.substr(0,end));text.remove_prefix(end+1);
            }else value=id();
            spaces();if(!take(']'))invalid();
            return {field,value,false};
        }
        return {"Type",id(),false};
    }
public:
    Parser(lua_State* L,string_view v):L(L),text(v.substr(0,v.find(char(0)))){}
    std::vector<std::vector<Step>> parse(){
        if(text.size()>4096)invalid();
        std::vector<std::vector<Step>> groups;
        spaces();
        while(!text.empty()){
            if(groups.size()>=64)invalid();
            auto& group=groups.emplace_back();
            do{
                bool direct=take('>') && !take('>');
                spaces();
                if(group.size()>=32)invalid();
                auto& step=group.emplace_back(Step{direct,{}});
                do{
                    if(step.terms.size()>=32)invalid();
                    if(text.substr(0,5)==":not("){
                        text.remove_prefix(5);spaces();
                        auto filter=term();filter.invert=true;spaces();
                        if(!take(')'))invalid();
                        step.terms.push_back(filter);
                    }else step.terms.push_back(term());
                    spaces();
                }while(!text.empty() && text.front()!=',' && text.front()!='>');
            }while(!text.empty() && text.front()=='>');
            if(!take(','))break;
            spaces();
        }
        return groups;
    }
};
bool match(Session& s,int id,const Step& step){
    const auto& state=s.tree.at(id);
    const auto& cls=s.classes.at(id);
    for(auto& f:step.terms){
        bool ok=f.key=="Type"?isClass(cls,f.value):
            f.key=="Name"?state.name==f.value:
            f.key=="ClassName"?cls==f.value:
            f.key=="Archivable"?f.value==(state.archivable?"true":"false"):
            std::find(state.tags.begin(),state.tags.end(),f.value)!=state.tags.end();
        if(ok==f.invert)return false;
    }
    return true;
}
std::vector<int> evaluate(lua_State* L,int root,string_view query,bool collection=true){
    auto groups=Parser(L,query).parse();
    auto& s=session(L);
    if(!groups.empty())ensureModelServices(L,root);
    int work=65536;
    std::vector<int> ids;
    for(const auto& group:groups){
        std::vector<int> current{root};
        for(auto& step:group){
            std::vector<int> result;
            for(int parent:current){
                std::vector<int> todo;
                auto append=[&](int id){
                    auto it=s.children.find(id);
                    if(it==s.children.end())return;
                    if(it->second.size()>size_t(work))luaL_error(L,"descendant query budget exceeded");
                    todo.insert(todo.end(),it->second.rbegin(),it->second.rend());
                };
                append(parent);
                while(!todo.empty()){
                    work-=int(step.terms.size());
                    if(work<0)luaL_error(L,"descendant query budget exceeded");
                    int id=todo.back();todo.pop_back();
                    if(match(s,id,step))result.push_back(id);
                    if(!step.direct)append(id);
                }
            }
            current=std::move(result);
        }
        ids.insert(ids.end(),current.begin(),current.end());
    }
    if(collection && (s.collectionWork+=size_t(65536-work)+query.size())>1000000)
        stop(s,"collection query budget",L);
    return ids;
}
int run(lua_State* L,int root,const string& code){
    luaL_checktype(L,2,LUA_TSTRING);
    auto ids=evaluate(L,root,bytes(L,2),false);
    int count=0;
    lua_createtable(L,int(ids.size()),0);
    for(int id:ids){
        lua_getref(L,session(L).tree.at(id).ref);lua_rawseti(L,-2,++count);
    }
    resultTable(L,root,code,"matches");return 1;
}
} // namespace selectors
