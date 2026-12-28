#define luare_vm_c
#define LUA_CORE

#include "lprefix.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ldebug.h"
#include "lopcodes.h"
#include "lstring.h"
#include "ltable.h"
#include "lfunc.h"
#include "luare_vm.h"

static int observer_enabled = -1;
static const char *observer_source = NULL;

static const char *value_kind(const TValue *value) {
  switch (ttnov(value)) {
    case LUA_TNIL: return "nil";
    case LUA_TBOOLEAN: return "boolean";
    case LUA_TLIGHTUSERDATA: return "lightuserdata";
    case LUA_TNUMBER: return "number";
    case LUA_TSTRING: return "string";
    case LUA_TTABLE: return "table";
    case LUA_TFUNCTION: return "function";
    case LUA_TUSERDATA: return "userdata";
    case LUA_TTHREAD: return "thread";
    default: return "unknown";
  }
}

static void json_text(FILE *out, const char *text, size_t length) {
  size_t i;
  fputc('"', out);
  for (i = 0; i < length; i++) {
    unsigned char c = (unsigned char)text[i];
    if (c == '"' || c == '\\') { fputc('\\', out); fputc(c, out); }
    else if (c == '\n') fputs("\\n", out);
    else if (c == '\r') fputs("\\r", out);
    else if (c == '\t') fputs("\\t", out);
    else if (c < 32) fprintf(out, "\\u%04x", (unsigned)c);
    else fputc(c, out);
  }
  fputc('"', out);
}

static void value_text(FILE *out, const TValue *value) {
  if (ttisnil(value)) fputs("null", out);
  else if (ttisboolean(value)) fputs(bvalue(value) ? "true" : "false", out);
  else if (ttisinteger(value)) fprintf(out, LUA_INTEGER_FMT, ivalue(value));
  else if (ttisfloat(value)) {
    lua_Number n = fltvalue(value);
    if (isfinite(n)) fprintf(out, LUA_NUMBER_FMT, n);
    else fputs(isnan(n) ? "\"<nan>\"" : (n < 0 ? "\"<-inf>\"" : "\"<inf>\""), out);
  }
  else if (ttisstring(value)) {
    size_t length = vslen(value);
    if (length > 512) {
      char clipped[516];
      memcpy(clipped, svalue(value), 512);
      memcpy(clipped + 512, "...", 3);
      clipped[515] = '\0';
      json_text(out, clipped, 515);
    }
    else json_text(out, svalue(value), length);
  }
  else {
    const char *kind = value_kind(value);
    fputc('"', out); fputc('<', out); fputs(kind, out); fputs(">\"", out);
  }
}

static const TValue *operand_value(Instruction instruction, int operand,
                                   StkId base, TValue *constants) {
  OpCode opcode = GET_OPCODE(instruction);
  enum OpArgMask mode;
  int raw = operand == 0 ? GETARG_B(instruction) : GETARG_C(instruction);
  if (getOpMode(opcode) != iABC) return NULL;
  mode = operand == 0 ? getBMode(opcode) : getCMode(opcode);
  if (mode == OpArgR) return base + raw;
  if (mode == OpArgK) return ISK(raw) ? constants + INDEXK(raw) : base + raw;
  return NULL;
}

static void pseudo_text(FILE *out, Instruction i) {
  int a = GETARG_A(i), b = GETARG_B(i), c = GETARG_C(i);
  switch (GET_OPCODE(i)) {
    case OP_MOVE: fprintf(out, "R%d := R%d", a, b); break;
    case OP_LOADK: fprintf(out, "R%d := K%d", a, GETARG_Bx(i)); break;
    case OP_GETTABUP: fprintf(out, "R%d := U%d[%s%d]", a, b, ISK(c) ? "K" : "R", ISK(c) ? INDEXK(c) : c); break;
    case OP_GETTABLE: fprintf(out, "R%d := R%d[%s%d]", a, b, ISK(c) ? "K" : "R", ISK(c) ? INDEXK(c) : c); break;
    case OP_SETTABLE: fprintf(out, "R%d[%s%d] := %s%d", a, ISK(b) ? "K" : "R", ISK(b) ? INDEXK(b) : b, ISK(c) ? "K" : "R", ISK(c) ? INDEXK(c) : c); break;
    case OP_ADD: fprintf(out, "R%d := %s%d + %s%d", a, ISK(b) ? "K" : "R", ISK(b) ? INDEXK(b) : b, ISK(c) ? "K" : "R", ISK(c) ? INDEXK(c) : c); break;
    case OP_SUB: fprintf(out, "R%d := %s%d - %s%d", a, ISK(b) ? "K" : "R", ISK(b) ? INDEXK(b) : b, ISK(c) ? "K" : "R", ISK(c) ? INDEXK(c) : c); break;
    case OP_MUL: fprintf(out, "R%d := %s%d * %s%d", a, ISK(b) ? "K" : "R", ISK(b) ? INDEXK(b) : b, ISK(c) ? "K" : "R", ISK(c) ? INDEXK(c) : c); break;
    case OP_DIV: fprintf(out, "R%d := %s%d / %s%d", a, ISK(b) ? "K" : "R", ISK(b) ? INDEXK(b) : b, ISK(c) ? "K" : "R", ISK(c) ? INDEXK(c) : c); break;
    case OP_CONCAT: fprintf(out, "R%d := concat(R%d..R%d)", a, b, c); break;
    case OP_CALL: fprintf(out, "R%d(...) := call R%d(R%d..R%d)", a, a, a + 1, b ? a + b - 1 : a + 1); break;
    case OP_TAILCALL: fprintf(out, "return call R%d(R%d..R%d)", a, a + 1, b ? a + b - 1 : a + 1); break;
    case OP_RETURN: fprintf(out, "return R%d..R%d", a, b ? a + b - 2 : a); break;
    default: fprintf(out, "%s A=%d B=%d C=%d", luaP_opnames[GET_OPCODE(i)], a, b, c); break;
  }
}

/* An ordinary global table is required by next, pairs and raw operations.
 * No Lua calls, allocations or stack changes are allowed at instruction fetch. */
static void existing_global_write(lua_State *L, CallInfo *ci, LClosure *cl,
                                  StkId base, Instruction i) {
  TValue marker;
  const TValue *found, *key, *val;
  const TValue *target = GET_OPCODE(i)==OP_SETTABUP ? cl->upvals[GETARG_A(i)]->v : base+GETARG_A(i);
  if (!ttistable(target) || !hvalue(target)->metatable) return;
  setpvalue(&marker,hvalue(target));
  found=luaH_get(hvalue(&G(L)->l_registry),&marker);
  if(!ttistable(found) || hvalue(found)!=hvalue(target)) return;
  key=operand_value(i,0,base,cl->p->k);
  if(ttisnil(luaH_get(hvalue(target),key))) return;
  val=operand_value(i,1,base,cl->p->k);
  fprintf(stderr,"@@LUARE@@{\"event\":\"behavior\",\"engine\":\"lua53-native\",\"behavior_kind\":\"global_write\",\"line\":%d,",
          getfuncline(cl->p,cast_int(ci->u.l.savedpc-cl->p->code)-1));
  fprintf(stderr,"\"key_type\":\"%s\",\"value_type\":\"%s\",\"key\":",value_kind(key),value_kind(val));
  value_text(stderr,key);
  fputs(",\"value\":",stderr);
  value_text(stderr,val);
  fputs("}\n",stderr);
  fflush(stderr);
}

void luare_vm_observe(lua_State *L, CallInfo *ci, LClosure *closure,
                      StkId base, Instruction instruction) {
  Proto *proto;
  int pc, line, a;
  TValue *constants;
  const TValue *bvalue_at, *cvalue_at;
  static int native_globals;
  if (observer_enabled < 0) {
    const char *setting = getenv("LUARE_VM_TRACE");
    observer_enabled = setting && setting[0] && strcmp(setting, "0") != 0;
    observer_source = getenv("LUARE_VM_SOURCE");
    setting=getenv("LUARE_LOGGER_PROFILE");
    native_globals=setting && !strcmp(setting,"native");
  }
  if(native_globals && (GET_OPCODE(instruction)==OP_SETTABUP || GET_OPCODE(instruction)==OP_SETTABLE))
    existing_global_write(L,ci,closure,base,instruction);
  if (!observer_enabled) return;
  proto = closure->p;
  if (observer_source && proto->source && strcmp(getstr(proto->source), observer_source) != 0) return;
  constants = proto->k;
  pc = cast_int((ci->u.l.savedpc - proto->code) - 1);
  line = getfuncline(proto, pc);
  a = GETARG_A(instruction);
  bvalue_at = operand_value(instruction, 0, base, constants);
  cvalue_at = operand_value(instruction, 1, base, constants);
  fputs("@@LUARE_VM@@{\"event\":\"vm_instruction\",\"line\":", stderr);
  fprintf(stderr, "%d,\"pc\":%d,\"opcode\":", line, pc);
  json_text(stderr, luaP_opnames[GET_OPCODE(instruction)], strlen(luaP_opnames[GET_OPCODE(instruction)]));
  fputs(",\"pseudo_source\":", stderr);
  fputc('"', stderr); pseudo_text(stderr, instruction); fputc('"', stderr);
  fprintf(stderr, ",\"frame\":\"%p\",\"operands\":{\"A\":%d,\"B\":%d,\"C\":%d,\"Bx\":%d,\"B_constant\":%s,\"C_constant\":%s},\"registers\":{\"A\":%d,\"A_value\":",
          (void *)ci, a, GETARG_B(instruction), GETARG_C(instruction), GETARG_Bx(instruction),
          ISK(GETARG_B(instruction)) ? "true" : "false", ISK(GETARG_C(instruction)) ? "true" : "false", a);
  value_text(stderr, base + a);
  fputs(",\"B_value\":", stderr); if (bvalue_at) value_text(stderr, bvalue_at); else fputs("null", stderr);
  fputs(",\"C_value\":", stderr); if (cvalue_at) value_text(stderr, cvalue_at); else fputs("null", stderr);
  fputs("}", stderr);
  if (GET_OPCODE(instruction) == OP_LOADK) {
    fputs(",\"constant\":", stderr);
    value_text(stderr, constants + GETARG_Bx(instruction));
  }
  fputs("}\n", stderr);
  fflush(stderr);
}
