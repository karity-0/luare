// Parse only. No compilation, VM allocation or guest callbacks.
namespace inspect {
using namespace Luau;

string field(AstExpr* key) {
    if (!key) return {};
    if (auto n = key->as<AstExprConstantNumber>()) {
        if (n->value >= 0 && n->value <= 2147483647 && n->value == int(n->value))
            return "[" + std::to_string(int(n->value)) + "]";
    }
    if (auto s = key->as<AstExprConstantString>()) {
        if (s->value.size > 64) return {};
        string name(s->value.data,s->value.size);
        if (identifier(name)) return name;
    }
    return {};
}

string global(AstExpr* value, int depth = 0) {
    if (depth > 6) return {};
    if (auto name = value->as<AstExprGlobal>()) return name->name.value;
    if (auto access = value->as<AstExprIndexName>()) {
        string base = global(access->expr,depth+1);
        if (!base.empty()) return base + "." + access->index.value;
    }
    return {};
}

AstExpr* ungroup(AstExpr* expr) {
    while(auto group=expr->as<AstExprGroup>()) expr=group->expr;
    return expr;
}

struct Writes final : AstVisitor {
    std::unordered_set<AstLocal*> changed;
    void record(AstExpr* expr) {
        if(auto var=ungroup(expr)->as<AstExprLocal>()) changed.insert(var->local);
    }
    bool visit(AstStatAssign* node) override {
        for(auto var:node->vars) record(var);
        return true;
    }
    bool visit(AstStatCompoundAssign* node) override {
        record(node->var);
        return true;
    }
    bool visit(AstStatFunction* node) override {
        record(node->name);
        return true;
    }
};

struct Calls final : AstVisitor {
    const Writes& writes;
    explicit Calls(const Writes& changes):writes(changes) {}
    AstLocal* receiver = nullptr;
    std::map<string,int> refs, indirect, assigned;
    std::unordered_map<AstLocal*,string> aliases;
    std::vector<Location> blocks;
    std::vector<Position> statements;
    bool visit(AstStatBlock* block) override {
        if (block->body.size) {
            for (auto child : block->body) statements.push_back(child->location.begin);
            blocks.emplace_back(block->body.data[0]->location.begin, block->location.end);
        }
        return true;
    }
    string member(AstExpr* expr) const {
        expr=ungroup(expr);
        AstExpr* base=nullptr;
        string key;
        if (auto a=expr->as<AstExprIndexName>()) {
            base=a->expr; key=a->index.value;
        } else if (auto a=expr->as<AstExprIndexExpr>()) {
            base=a->expr; key=field(a->index);
        }
        if (!base) return {};
        auto local=ungroup(base)->as<AstExprLocal>();
        if (!local || local->local!=receiver) return {};
        return key;
    }
    string alias(AstExpr* expr) const {
        if (auto var=ungroup(expr)->as<AstExprLocal>()) {
            auto pos=aliases.find(var->local);
            if (pos!=aliases.end()) return pos->second;
        }
        return {};
    }
    bool visit(AstStatLocal* node) override {
        if (writes.changed.count(receiver)) return true;
        for (size_t i=0;i<node->vars.size && i<node->values.size;++i) {
            auto local=node->vars.data[i];
            if (writes.changed.count(local)) continue;
            auto value=node->values.data[i];
            auto key=member(value);
            if (key.empty()) key=alias(value);
            if (!key.empty()) aliases.emplace(local,key);
        }
        return true;
    }
    void write(AstExpr* expr) {
        auto key=member(expr);
        if (!key.empty()) ++assigned[key];
    }
    bool visit(AstStatAssign* node) override {
        for (auto var:node->vars) write(var);
        return true;
    }
    bool visit(AstStatCompoundAssign* node) override {write(node->var);return true;}
    bool visit(AstStatFunction* node) override {write(node->name);return true;}
    bool visit(AstExprCall* call) override {
        auto key=member(call->func);
        if (!key.empty()) ++refs[key];
        else if (auto name=alias(call->func); !name.empty()) ++indirect[name];
        return true;
    }
};

struct Tables final : AstVisitor {
    const Writes& writes;
    explicit Tables(const Writes& changes):writes(changes) {}
    AstExprTable* best=nullptr;
    size_t count=0;
    std::map<AstExprTable*,string> entries;
    std::unordered_map<AstLocal*,AstExprTable*> locals;

    AstExprTable* table(AstExpr* expr) {
        expr=ungroup(expr);
        if(auto var=expr->as<AstExprLocal>()) {
            auto it=locals.find(var->local);
            return it==locals.end()?nullptr:it->second;
        }
        if(auto call=expr->as<AstExprCall>(); call && global(call->func)=="setmetatable" && call->args.size)
            expr=ungroup(call->args.data[0]);
        return expr->as<AstExprTable>();
    }
    bool visit(AstStatLocal* node) override {
        for(size_t i=0;i<node->vars.size && i<node->values.size;++i)
            if(!writes.changed.count(node->vars.data[i]))
                if(auto t=table(node->values.data[i])) locals.emplace(node->vars.data[i],t);
        return true;
    }
    bool visit(AstExprCall* call) override {
        if(auto name=call->func->as<AstExprIndexName>(); name && call->self) {
            if(auto t=table(name->expr)) {
                auto [it,added]=entries.emplace(t,name->index.value);
                if(!added && it->second!=name->index.value) it->second.clear();
            }
        }
        return true;
    }
    bool visit(AstExprTable* t) override {
        size_t methods=0;
        for (const auto& item : t->items)
            if (item.key && item.value->is<AstExprFunction>()) ++methods;
        if (methods>count) { count=methods; best=t; }
        return true;
    }
};

void counts(const std::map<string,int>& values) {
    bool sep=false;
    std::cout << "{";
    for (auto& [name,n] : values) {
        if(sep) std::cout << ",";
        sep=true;
        std::cout << quote(name,true) << ":" << n;
    }
    std::cout << "}";
}

int run(const string& source) {
    Allocator arena;
    AstNameTable names(arena);
    auto tree = Parser::parse(source.data(),source.size(),names,arena);
    if (!tree.errors.empty() || !tree.root) {
        std::cerr << "Luau syntax error";
        if (!tree.errors.empty()) std::cerr << ": " << tree.errors.front().what();
        std::cerr << '\n';
        return 1;
    }
    Writes writes;
    tree.root->visit(&writes);
    Tables tables(writes);
    tree.root->visit(&tables);
    auto t=tables.best;
    if (!t) { std::cout << "{\"fields\":[]}\n"; return 0; }
    std::vector<size_t> lines{0};
    for (size_t i=0;i<source.size();++i) if (source[i]=='\n') lines.push_back(i+1);
    auto offset=[&](Position p) {return lines.at(p.line)+p.column;};
    std::cout << "{\"entry\":" << quote(tables.entries[t],true) << ",\"fields\":[";
    bool first=true;
    for (auto& item : t->items) {
        string key=field(item.key);
        if (key.empty()) continue;
        if (!first) std::cout << ",";
        first=false;
        auto loc=item.value->location;
        std::cout << "{\"key\":" << quote(key,true) << ",\"start\":" << offset(loc.begin)
                  << ",\"end\":" << offset(loc.end) << ",\"line\":" << loc.begin.line+1;
        if (auto func=item.value->as<AstExprFunction>()) {
            Calls calls(writes);
            if (func->args.size) {
                calls.receiver=func->args.data[0];
            }
            func->body->visit(&calls);
            std::cout << ",\"calls\":";
            counts(calls.refs);
            std::cout << ",\"indirect\":";
            counts(calls.indirect);
            std::cout << ",\"writes\":";
            counts(calls.assigned);
            std::cout << ",\"layout\":[";
            std::map<size_t,int> markers;
            for (auto start : calls.statements) markers[offset(start)] += 0;
            for (const auto& block : calls.blocks) {
                ++markers[offset(block.begin)];
                --markers[offset(block.end)];
            }
            bool sep=false;
            for (const auto& [pos,change] : markers) {
                if (sep) std::cout << ",";
                sep=true;
                std::cout << "[" << pos << "," << change << "]";
            }
            std::cout << "]";
        } else std::cout << ",\"alias\":" << quote(global(item.value),true);
        std::cout << "}";
    }
    std::cout << "]}\n";
    return 0;
}
} // namespace inspect
