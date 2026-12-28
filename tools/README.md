# Development tools

Run these commands from the repository root. Use the project Python environment and [build the relevant workers](../docs/build.md) first. Store generated reports under `.build/`.

| Command | Purpose |
| --- | --- |
| `python tools/audit_static.py FOLDER --graphs` | Compare static plugin results for local Lua and Luau files |
| `python tools/benchmark_trace.py` | Measure native execution, JSONL parsing and desktop collection |
| `python tools/benchmark.py --runs 7` | Benchmark the native logger with built-in fixtures |
| `python tools/audit_methods.py` | Print the native method inventory as CSV |
| `python3 tools/audit_methods.py --isolated` | Print the isolated inventory on Linux or WSL |

The inventory checks method bindings in a local catalog. It does not establish full behavioral compatibility.

## Studio comparison

On Windows, `python tools/studio_check.py` opens a blank Studio place, runs the reviewed [fixture](studio/engine_probe.luau), compares the results with the native logger and closes Studio. Reports go to `logger/.build/studio-*/`.

Studio RunScript has command-bar permissions. Keep third-party scripts out of the fixture. Review changes before updating the pinned SHA-256 digest with LF line endings.

To compare manually, save one set of `LRE1|` lines from the fixture as UTF-8. On Linux or WSL run the following commands.

```sh
python3 -I tools/compare_engine.py --capture > .build/local.txt
python3 -I tools/compare_engine.py .build/studio.txt .build/local.txt
```

## Metadata

`python tools/generate_api.py API-Dump.json` regenerates `logger/api_data.inc` from the [Client Tracker dump](https://github.com/MaximumADHD/Roblox-Client-Tracker/blob/roblox/API-Dump.json). Rebuild the logger after changing generated tables.

The other generators read saved Studio output from the corresponding [probes](studio/). Review the generated changes before committing them.

| Probe | Generator | Output |
| --- | --- | --- |
| `studio_catalog_probe.luau` | `generate_catalog.py LOG` | `logger/studio_catalog.inc` |
| `studio_editor_probe.luau` | `generate_editor.py LOG FILE` | Named file |
| `studio_rig_probe.luau` | `generate_rigs.py LOG FILE` | Named file |
| `reflection_dump.luau` | `generate_reflection.py LOG` | Standard output |
