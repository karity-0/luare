"""Rebuild the authored corpus from a locally supplied, pinned source archive."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

REVISION = "a98c50165f2a53f6d765a82eee60dfea53803445"
SHA256 = "f755ca8eb67fc58438b048fe371d9d9b385be1e6eca076b5636f0e619271c6b0"
PRESETS = ("Weak", "Medium", "Strong", "Cff", "Vmify")
ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/prometheus"
DRIVER = """
local p = require('src.prometheus')
local config = p.Presets[arg[1]]
config.Seed = 7729
local pipeline = p.Pipeline:fromConfig(config)
local generated = pipeline:apply(io.read('*a'), 'original.lua')
local out = assert(io.open(arg[2], 'wb'))
out:write(generated)
out:close()
"""


def generate(archive):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Expected Prometheus archive at " + REVISION)
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(archive) as source:
            source.extractall(tmp, filter="data")
        project = Path(tmp) / ("Prometheus-" + REVISION)
        (project / "generate.lua").write_text(DRIVER, encoding="utf8")
        for preset in PRESETS:
            output = FIXTURES / (preset + ".lua")
            subprocess.run(["lua5.1", "generate.lua", preset, str(output)], cwd=project,
                           input=(FIXTURES / "original.lua").read_bytes(), timeout=45, check=True)


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
