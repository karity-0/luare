#ifndef luare_vm_h
#define luare_vm_h

#include "lobject.h"
#include "lstate.h"

LUAI_FUNC void luare_vm_observe(lua_State *L, CallInfo *ci,
                                LClosure *closure, StkId base,
                                Instruction instruction);

#endif
