# Prometheus fixtures

The input in original.lua was written for luaRE. It computes a sum, writes a global, prints and returns a value. All five generated files use seed 7729 and [Prometheus a98c50165f2a53f6d765a82eee60dfea53803445](https://github.com/prometheus-lua/Prometheus/commit/a98c50165f2a53f6d765a82eee60dfea53803445) from 2026-11-09.

Rebuild on Ubuntu 24.04 with Lua 5.1.5 and Python 3.12 from the repository root.

```sh
curl -fL https://codeload.github.com/prometheus-lua/Prometheus/tar.gz/a98c50165f2a53f6d765a82eee60dfea53803445 -o prometheus.tar.gz
python3 tools/generate_prometheus.py prometheus.tar.gz
```

The generator checks the archive SHA-256. Lua 5.3 uses a different random stream and produced an invalid Strong fixture during development. Use Lua 5.1 to generate all presets. The tests compare effects inside the isolated Lua 5.3 worker.
