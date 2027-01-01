"""One isolated analysis. Load trusted dependencies before accepting input."""
import ctypes
import importlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    plugin_dir = ROOT / "plugins" / "lua-deobfuscator"
    sys.path[:0] = [str(plugin_dir), str(plugin_dir / "engine")]
    from plugin import analyze_source
    from ts_utils import analysis_scope

    for module in (
        "beautify core passes passes.ordered_cff static_fragments static_structure "
        "static_pool static_dispatch dispatch_graph dispatch_calls dispatch_context "
        "integer_guards method_routes vm_frontends vm_decompile vm_lift "
        "register_opcodes register_program register_lift flat_program flat_handlers "
        "vm_frontend_prometheus vm_frontend_ironbrew vm_frontend_moonsec vm_frontend_psu"
    ).split():
        importlib.import_module(module)
    guard = ctypes.CDLL(str(ROOT / "logger/.build/deob-isolation.so"))
    guard.enter.restype = ctypes.c_bool
    if not guard.enter():
        os._exit(1)

    # The guard has closed all other descriptors. No subprocess inspectors.
    options = json.loads(sys.stdin.buffer.readline(4096))
    options["structures"] = False
    raw = sys.stdin.buffer.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024:
        os._exit(1)
    with analysis_scope():
        result, details = analyze_source(raw.decode("utf8"), options, bounded=True)
    details["isolation"] = "linux-seccomp-v1"
    data = json.dumps([result, details], ensure_ascii=False).encode("utf8")
    if len(data) > 32 * 1024 * 1024:
        os._exit(1)
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    os._exit(0)


def relay():
    # WSL may supply non-FIFO descriptors. Always give the child real Linux pipes.
    import subprocess
    with subprocess.Popen([sys.executable, "-I", "-B", __file__],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        ready = child.stdout.readline(32)
        if ready != b"luaRE-isolated-v2\n":
            child.kill()
            return 1
        sys.stdout.buffer.write(ready)
        sys.stdout.buffer.flush()
        data, _ = child.communicate(sys.stdin.buffer.read(11 * 1024 * 1024), timeout=20)
        if not child.returncode:
            sys.stdout.buffer.write(data)
        return child.returncode


if __name__ == "__main__":
    if sys.argv[1:] == ["--relay"]:
        raise SystemExit(relay())
    main()
