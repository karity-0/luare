"""Build against a hash-checked Luau release. Python 3.12+, Ninja and CMake."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from urllib.request import urlopen

root = Path(__file__).resolve().parent
build = root / ".build"
build.mkdir(exist_ok=True)
version = "0.747"
digest = "2c72471f91c42af7f2c07cc4cc602b27c215346d491d7ab3d80da63050ad43f2"
archive = build / f"luau-{version}.tar.gz"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("archive", nargs="?", type=Path, help="Local pinned Luau release tarball")
parser.add_argument("--prepare-only", action="store_true", help="Verify and unpack Luau for the Linux worker")
args = parser.parse_args()
if args.archive:
    data = args.archive.read_bytes()
elif archive.exists():
    data = archive.read_bytes()
else:
    with urlopen(f"https://codeload.github.com/luau-lang/luau/tar.gz/refs/tags/{version}", timeout=30) as response:
        data = response.read(8 * 1024 * 1024)
if hashlib.sha256(data).hexdigest() != digest:
    sys.exit("Luau archive digest mismatch")
if not archive.exists() or archive.read_bytes() != data:
    archive.write_bytes(data)
source = build / f"luau-{version}"
if not (source / ".extracted").exists():
    with tarfile.open(archive) as tar:
        tar.extractall(build, filter="data")
    (source / ".extracted").touch()
if args.prepare_only:
    print(source)
    sys.exit(0)
out = build / "native"
subprocess.run(["cmake", "-S", root, "-B", out, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
                f"-DLUAU_SOURCE={source}"], check=True)
subprocess.run(["cmake", "--build", out, "--parallel", str(min(6, os.cpu_count() or 2)),
                "--target", "karity-logger"], check=True)
print(out / ("karity-logger.exe" if os.name == "nt" else "karity-logger"))
