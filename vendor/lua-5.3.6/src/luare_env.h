/* Native Lua 5.3 environment observer, used by both environment modes.
 * The bootstrap owns the event stream and guarded operations. The observer
 * never calls tostring, pairs, or a guest field getter to format a value. */
#define ENV_MT "luaRE.observed"
#define ENV_DATA lua_upvalueindex(1)
static char env_nil;

static int env_proxy_id(lua_State *L,int i) {
  int *v=(int *)luaL_testudata(L,i,ENV_MT);
  return v && lua_rawlen(L,i)==sizeof(int) ? *v : 0;
}

static void env_name(luaL_Buffer *b,int id) {
  char text[32];
  snprintf(text,sizeof(text),"env%d",id);
  luaL_addstring(b,text);
}

static void env_scalar(lua_State *L,luaL_Buffer *b,int i) {
  int type=lua_type(L,i);
  if (type==LUA_TSTRING) {
    size_t n,j;
    const unsigned char *s=(const unsigned char *)lua_tolstring(L,i,&n);
    luaL_addchar(b,'"');
    for(j=0;j<n && j<512;j++) {
      unsigned char c=s[j];
      if(c=='"' || c=='\\') { luaL_addchar(b,'\\'); luaL_addchar(b,c); }
      else if(c=='\n') luaL_addstring(b,"\\n");
      else if(c=='\r') luaL_addstring(b,"\\r");
      else if(c=='\t') luaL_addstring(b,"\\t");
      else if(c<32 || c==127) {
        char esc[6];
        snprintf(esc,sizeof(esc),"\\%03u",(unsigned)c);
        luaL_addstring(b,esc);
      } else luaL_addchar(b,c);
    }
    luaL_addchar(b,'"');
    if(n>512) luaL_addstring(b," --[[truncated]]");
  } else if(type==LUA_TNUMBER) {
    lua_pushvalue(L,i);
    lua_tolstring(L,-1,NULL);
    luaL_addvalue(b);
  } else if(type==LUA_TNIL) luaL_addstring(b,"nil");
  else if(type==LUA_TBOOLEAN) luaL_addstring(b,lua_toboolean(L,i)?"true":"false");
  else {
    int id=env_proxy_id(L,i);
    if(id) env_name(b,id);
    else {
      luaL_addstring(b,"nil --[[");
      luaL_addstring(b,lua_typename(L,type));
      luaL_addstring(b,"]]");
    }
  }
}

/* Render a bounded raw snapshot. Keep each pair in its own buffer so
 * lua_next can retain the original key even if a buffer grows. */
static void env_value(lua_State *L,luaL_Buffer *b,int i) {
  int count=0,partial=0;
  if(!lua_istable(L,i)){env_scalar(L,b,i);return;}
  if(!lua_checkstack(L,24)){luaL_addstring(b,"nil --[[table]]");return;}
  i=lua_absindex(L,i);
  lua_pushliteral(L,"{");
  lua_pushnil(L);
  while(lua_next(L,i)){
    int key=lua_gettop(L)-1,type=lua_type(L,key);
    luaL_Buffer pair;
    if(count==12 || (type!=LUA_TSTRING && type!=LUA_TNUMBER && type!=LUA_TBOOLEAN)
       || (type==LUA_TSTRING && lua_rawlen(L,key)>512)){
      partial=1;
      lua_pop(L,2);
      break;
    }
    luaL_buffinit(L,&pair);
    if(count) luaL_addstring(&pair,", ");
    luaL_addchar(&pair,'[');
    env_scalar(L,&pair,key);
    luaL_addstring(&pair,"] = ");
    env_scalar(L,&pair,key+1);
    luaL_pushresult(&pair);
    lua_remove(L,key+1);
    lua_insert(L,key);
    count++;
  }
  lua_pushstring(L,partial?"} --[[partial table]]":"}");
  lua_concat(L,count+2);
  luaL_addvalue(b);
}

static void env_args(lua_State *L,luaL_Buffer *b,int first,int n) {
  int i;
  luaL_addchar(b,'(');
  for(i=first;i<=n;i++){
    if(i!=first) luaL_addstring(b,", ");
    if(i-first>=64){luaL_addstring(b,"nil --[[more arguments]]");break;}
    env_value(L,b,i);
  }
  luaL_addchar(b,')');
}

static int env_next(lua_State *L,luaL_Buffer *b) {
  int id;
  lua_rawgeti(L,ENV_DATA,1);
  id=(int)lua_tointeger(L,-1);
  lua_pop(L,1);
  if(id<0 || id>=1000000) return luaL_error(L,"environment handle limit");
  lua_pushinteger(L,++id);
  lua_rawseti(L,ENV_DATA,1);
  luaL_addstring(b,"local ");
  env_name(b,id);
  luaL_addstring(b," = ");
  return id;
}

static void env_event(lua_State *L,luaL_Buffer *b,const char *kind) {
  lua_Debug ar;
  int line=-1;
  if(lua_getstack(L,1,&ar) && lua_getinfo(L,"l",&ar)) line=ar.currentline;
  luaL_pushresult(b);
  lua_rawgeti(L,ENV_DATA,2);
  lua_insert(L,-2);
  lua_pushstring(L,kind);
  lua_pushinteger(L,line);
  lua_call(L,3,0);
}

static int env_proxy(lua_State *L,int id) {
  int *p=(int *)lua_newuserdata(L,sizeof(int));
  *p=id;
  luaL_setmetatable(L,ENV_MT);
  return 1;
}

static void env_field(lua_State *L,luaL_Buffer *b,int global) {
  if(global) luaL_addstring(b,"_ENV");
  else env_value(L,b,1);
  luaL_addchar(b,'[');
  env_value(L,b,2);
  luaL_addchar(b,']');
}

static int env_get(lua_State *L) {
  luaL_Buffer b;
  int global=lua_toboolean(L,lua_upvalueindex(2)),id;
  lua_settop(L,2);
  if(global) {
    lua_rawgeti(L,ENV_DATA,5);
    int symbolic=lua_toboolean(L,-1);
    lua_pop(L,1);
    if(symbolic){
      lua_rawgeti(L,ENV_DATA,3);
      lua_pushvalue(L,2);
      lua_rawget(L,-2);
      if(lua_touserdata(L,-1)==&env_nil){lua_pushnil(L);return 1;}
      if(!lua_isnil(L,-1)) return 1;
      lua_pop(L,1);
    } else {
      /* Repeated optional-global probes are diagnostic only. Keep one key. */
      if(lua_type(L,2)==LUA_TSTRING){
        lua_rawgeti(L,ENV_DATA,6);
        if(lua_rawequal(L,-1,2)){lua_pushnil(L);return 1;}
        lua_pop(L,1);
        lua_pushvalue(L,2);
        lua_rawseti(L,ENV_DATA,6);
      }
      luaL_buffinit(L,&b);
      luaL_addstring(&b,"-- missing global: ");
      env_field(L,&b,1);
      env_event(L,&b,"missing");
      lua_pushnil(L);
      return 1;
    }
  }
  luaL_buffinit(L,&b);
  id=env_next(L,&b);
  env_field(L,&b,global);
  env_event(L,&b,global?"global_read":"index");
  env_proxy(L,id);
  if(global && !lua_isnil(L,2)){
    lua_pushvalue(L,2);
    lua_pushvalue(L,-2);
    lua_rawset(L,3);
  }
  return 1;
}

static int env_raw_write(lua_State *L) {
  luaL_Buffer b;
  luaL_buffinit(L,&b);
  luaL_addstring(&b,"rawset(_G, ");
  env_value(L,&b,2);
  luaL_addstring(&b,", ");
  env_value(L,&b,3);
  luaL_addchar(&b,')');
  env_event(L,&b,"global_write");
  return 0;
}

static int env_set(lua_State *L) {
  int global=lua_toboolean(L,lua_upvalueindex(2));
  luaL_Buffer b;
  lua_settop(L,3);
  luaL_buffinit(L,&b);
  env_field(L,&b,global);
  luaL_addstring(&b," = ");
  env_value(L,&b,3);
  env_event(L,&b,global?"global_write":"write");
  if(global){
    lua_rawgeti(L,ENV_DATA,5);
    if(!lua_toboolean(L,-1)){
      lua_pop(L,1);
      lua_rawset(L,1);
      return 0;
    }
    lua_pop(L,1);
    lua_rawgeti(L,ENV_DATA,3);
    lua_pushvalue(L,2);
    if(lua_isnil(L,3)) lua_pushlightuserdata(L,&env_nil);
    else lua_pushvalue(L,3);
    lua_rawset(L,-3);
  }
  return 0;
}

static int env_call(lua_State *L) {
  int n=lua_gettop(L),id;
  luaL_Buffer b;
  luaL_buffinit(L,&b);
  id=env_next(L,&b);
  env_value(L,&b,1);
  env_args(L,&b,2,n);
  env_event(L,&b,"call");
  return env_proxy(L,id);
}

static int env_print(lua_State *L) {
  int n=lua_gettop(L);
  luaL_Buffer b;
  luaL_buffinit(L,&b);
  luaL_addstring(&b,"print");
  env_args(L,&b,1,n);
  env_event(L,&b,"output");
  lua_rawgeti(L,ENV_DATA,4);
  lua_insert(L,1);
  lua_call(L,n,0);
  return 0;
}

static int env_text(lua_State *L) {
  lua_pushfstring(L,"env%d",env_proxy_id(L,1));
  return 1;
}

static int env_op(lua_State *L) {
  const char *op=lua_tostring(L,lua_upvalueindex(2));
  if(!op) return luaL_error(L,"invalid observer operation");
  int unary=op[0]=='u', compare=op[0]=='<' || op[0]=='=',id=0;
  luaL_Buffer b;
  lua_settop(L,2);
  luaL_buffinit(L,&b);
  if(!compare && strcmp(op,"u#")) id=env_next(L,&b);
  else luaL_addstring(&b,"-- observed ");
  if(unary) luaL_addstring(&b,op+1);
  env_value(L,&b,1);
  if(!unary){
    luaL_addchar(&b,' ');luaL_addstring(&b,op);luaL_addchar(&b,' ');
    env_value(L,&b,2);
  }
  env_event(L,&b,compare?"compare":"operator");
  if(id) return env_proxy(L,id);
  if(compare) lua_pushboolean(L,0);
  else lua_pushinteger(L,0);
  return 1;
}

static int env_pairs(lua_State *L) {
  lua_getglobal(L,"next");
  lua_newtable(L);
  lua_pushnil(L);
  return 3;
}

static void env_access(lua_State *L,int global) {
  lua_pushvalue(L,2);lua_pushboolean(L,global);
  lua_pushcclosure(L,env_get,2);lua_setfield(L,-2,"__index");
  lua_pushvalue(L,2);lua_pushboolean(L,global);
  lua_pushcclosure(L,env_set,2);lua_setfield(L,-2,"__newindex");
}

/* Register only after the controller finishes populating the namespace. */
static int env_activate(lua_State *L) {
  luaL_checktype(L,1,LUA_TTABLE);
  lua_pushvalue(L,1);
  lua_rawsetp(L,LUA_REGISTRYINDEX,lua_topointer(L,1));
  lua_pushliteral(L,"luaRE.globalRawWrite");
  lua_pushvalue(L,ENV_DATA);
  lua_pushcclosure(L,env_raw_write,1);
  lua_rawset(L,LUA_REGISTRYINDEX);
  return 0;
}

static int env_open(lua_State *L) {
  static const char *ops[][2]={
    {"__add","+"},{"__sub","-"},{"__mul","*"},{"__div","/"},{"__idiv","//"},
    {"__mod","%"},{"__pow","^"},{"__concat",".."},{"__unm","u-"},{"__len","u#"},
    {"__eq","=="},{"__lt","<"},{"__le","<="},{"__band","&"},{"__bor","|"},
    {"__bxor","~"},{"__bnot","u~"},{"__shl","<<"},{"__shr",">>"},{NULL,NULL}
  };
  int i;
  int symbolic=lua_toboolean(L,2);
  luaL_checktype(L,1,LUA_TFUNCTION);
  lua_settop(L,1);
  lua_newtable(L); /* 2: counter, event sink, bindings, original print */
  lua_pushvalue(L,1);lua_rawseti(L,2,2);
  lua_newtable(L);lua_rawseti(L,2,3);
  lua_getglobal(L,"print");lua_rawseti(L,2,4);
  lua_pushboolean(L,symbolic);lua_rawseti(L,2,5);
  luaL_newmetatable(L,ENV_MT);
  env_access(L,0);
  lua_pushvalue(L,2);lua_pushcclosure(L,env_call,1);lua_setfield(L,-2,"__call");
  lua_pushcfunction(L,env_text);lua_setfield(L,-2,"__tostring");
  lua_pushcfunction(L,env_pairs);lua_setfield(L,-2,"__pairs");
  for(i=0;ops[i][0];i++){
    lua_pushvalue(L,2);lua_pushstring(L,ops[i][1]);
    lua_pushcclosure(L,env_op,2);lua_setfield(L,-2,ops[i][0]);
  }
  lua_pop(L,1);
  lua_newtable(L);
  lua_rawgeti(L,2,3);
  lua_pushvalue(L,-2);lua_setfield(L,-2,"_G");
  lua_pushvalue(L,2);lua_pushcclosure(L,env_print,1);lua_setfield(L,-2,"print");
  lua_pop(L,1);
  lua_newtable(L);
  env_access(L,1);
  lua_setmetatable(L,-2);
  lua_rawgeti(L,2,3);
  lua_pushlightuserdata(L,&env_nil);
  lua_pushvalue(L,2);
  lua_pushcclosure(L,env_activate,1);
  return 4;
}
#undef ENV_DATA
#undef ENV_MT
