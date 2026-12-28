# Bundled Lua runtime

`lua-5.3.6/` is the PUC Lua 5.3.6 source distribution from
<https://www.lua.org/ftp/lua-5.3.6.tar.gz>.

- Downloaded archive SHA-256: `FC5FD69BB8736323F026672B1B7235DA613D7177E72558893A0BDCD320466D60`
- Upstream license: `lua-5.3.6/doc/readme.html` and `lua-5.3.6/README`
- luaRE additions: `src/luare_vm.c`, `src/luare_vm.h`, `src/luare_env.h`
- Patched upstream files: `src/lbaselib.c`, `src/lua.c`, `src/lvm.c`, `src/Makefile`

The environment logger is enabled by LUARE_LOGGER_PROFILE=native or behavior.
The VM observer is disabled unless `LUARE_VM_TRACE` is set. `LUARE_VM_SOURCE`
optionally restricts events to one exact Lua chunk source name.
