"""Install the luaRE desktop and build the local workers."""
from pathlib import Path
import argparse
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
LOGGER = ROOT / "logger"
WINDOWS = os.name == "nt"


def run(*args, cwd=ROOT, env=None):
    print("+", subprocess.list2cmdline([str(arg) for arg in args]), flush=True)
    subprocess.run(args, cwd=cwd, env=env, check=True)


def desktop():
    env = ROOT / ".venv"
    python = env / ("Scripts/python.exe" if WINDOWS else "bin/python")
    if not python.is_file():
        run(sys.executable, "-m", "venv", env)
    run(python, "-m", "pip", "install", "-r", ROOT / "requirements.txt")
    run(python, "-c", "import webview, tree_sitter, tree_sitter_lua, tree_sitter_luau")
    run(python, "-B", ROOT / "luare.py", "--version")


def prepare(archive, native):
    if sys.version_info < (3, 12):
        raise SystemExit("Use Python 3.12+ for the logger build, or choose --desktop.")
    args = [sys.executable, "-I", LOGGER / "build.py"]
    if archive:
        args.append(archive.resolve())
    env = os.environ.copy()
    if native:
        for tool in ("cmake", "ninja"):
            if not shutil.which(tool):
                raise SystemExit(f"Install {tool} and add it to PATH. See README.md.")
        if WINDOWS and not (env.get("CXX") or env.get("CC") or shutil.which("cl")):
            if shutil.which("clang++") and shutil.which("clang"):
                env.update(CC="clang", CXX="clang++")
    else:
        args.append("--prepare-only")
    run(*args, env=env)
    if native:
        exe = LOGGER / ".build/native" / ("karity-logger.exe" if WINDOWS else "karity-logger")
        run(exe, "check", ROOT / "ui/telemetry.luau")


def isolated():
    if WINDOWS:
        wsl = Path(os.environ["SystemRoot"]) / "System32/wsl.exe"
        if not wsl.is_file():
            raise SystemExit("Install WSL2 with a Linux x86-64 distribution, then run install.cmd --isolated.")
        prefix = [wsl, "--cd", LOGGER, "--exec", "/usr/bin/python3", "-I"]
    elif sys.platform == "linux":
        prefix = [sys.executable, "-I"]
    else:
        raise SystemExit("Isolation requires Linux x86-64 or WSL2. Use --desktop --native for the workbench.")
    run(*prefix, "-c", """import ctypes.util, platform, shutil
if platform.machine() != 'x86_64':
    raise SystemExit('The isolated workers require Linux x86-64.')
missing = [x for x in ['gcc', 'g++', 'make'] if not shutil.which(x)]
missing += [x for x in ['icuuc', 'zstd'] if not ctypes.util.find_library(x)]
if missing:
    raise SystemExit('Install Linux build prerequisites from README.md. Missing ' + ', '.join(missing))
""", cwd=LOGGER)
    for file in ("build_isolated.py", "build_isolated53.py"):
        run(*prefix, file, cwd=LOGGER)
    run(*prefix, "-c", """import runpy
verify = runpy.run_path('isolated.py')['verify']
for name in ('logger-linux','logger53-linux'):
    verify(name)
    print(name, 'isolation checks passed')
""", cwd=LOGGER)


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="With no component flags all three components are installed.")
    parser.add_argument("--desktop", action="store_true", help="create .venv and install the desktop")
    parser.add_argument("--native", action="store_true", help="build the native Luau inspector and trusted logger")
    parser.add_argument("--isolated", action="store_true", help="build and test the isolated Luau and Lua 5.3 workers")
    parser.add_argument("--archive", type=Path, help="local Luau 0.747 tarball")
    args = parser.parse_args()
    full = not (args.desktop or args.native or args.isolated)
    if full or args.desktop:
        desktop()
    if full or args.native or args.isolated:
        prepare(args.archive, full or args.native)
    if full or args.isolated:
        isolated()
    print("Setup complete.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Setup failed. {exc}")
