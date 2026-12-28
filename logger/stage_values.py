"""Stage Luau 0.747 table and weak-reference handling for traced Vector3 values."""
from pathlib import Path
import sys


def stage(source: Path, output: Path):
    def rewrite(name, edits):
        text = (source / name).read_text(encoding="utf8")
        for before, after in edits:
            if text.count(before) != 1:
                raise RuntimeError("Unexpected Luau layout in " + name + ": " + before)
            text = text.replace(before, after)
        (output / name).write_text(text, encoding="utf8")

    # Use Luau's own component hashing in both generic lookup and tagged
    # dispatch. Never dereference a dead key or lightuserdata as a GC object.
    rewrite("ltable.cpp", [
        ("static LuaNode* mainposition(const LuaTable* t, const TValue* key)", """extern const float* loggerVectorComponents(const GCObject*) noexcept;
static LuaNode* mainposition(const LuaTable* t, const TValue* key)"""),
        ("        return hashpointer(t, pvalue(key));\n    default:", """        return hashpointer(t, pvalue(key));
    case LUA_TUSERDATA:
        if (const float* v = loggerVectorComponents(gcvalue(key)))
            return hashvec(t, v);
        return hashpointer(t, gcvalue(key));
    default:"""),
        ("mainpositiontagged<LUA_TGCO>(const LuaTable* t, GCObject* key)\n{", """mainpositiontagged<LUA_TGCO>(const LuaTable* t, GCObject* key)
{
    if (const float* v = loggerVectorComponents(key))
        return hashvec(t, v);"""),
    ])
    # A native vector is a value even in a weak table. Mark its backing
    # object on traversal, before Luau sweeps any weak tables. Do not
    # retain wrappers in the logger's own weak interning pool.
    rewrite("lgc.cpp", [
        ("    if (weakkey && weakvalue)\n        return 1;", """    extern bool loggerVectorPool(const global_State*, const LuaTable*) noexcept;
    extern const float* loggerVectorComponents(const GCObject*) noexcept;
    if ((weakkey || weakvalue) && !loggerVectorPool(g, h))
    {
        if (weakvalue)
            for (int j = 0; j < h->sizearray; ++j)
            {
                TValue* value = &h->array[j];
                if (ttisuserdata(value) && loggerVectorComponents(gcvalue(value)))
                    markvalue(g, value);
            }
        for (int j = 0; j < sizenode(h); ++j)
        {
            LuaNode* entry = gnode(h, j);
            if (ttisnil(gval(entry)))
                continue;
            if (weakkey && ttisuserdata(gkey(entry)) && loggerVectorComponents(gcvalue(gkey(entry))))
                markvalue(g, gkey(entry));
            if (weakvalue && ttisuserdata(gval(entry)) && loggerVectorComponents(gcvalue(gval(entry))))
                markvalue(g, gval(entry));
        }
    }
    if (weakkey && weakvalue)
        return 1;"""),
    ])


if __name__ == "__main__":
    stage(Path(sys.argv[1]), Path(sys.argv[2]))
