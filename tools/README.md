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

## Measurement and recovery

Run from the project root on Linux or WSL2 with the project virtual environment active, Node on PATH and both isolated workers built. Use separate output directories for each experiment. These commands consume repository fixtures and locally produced artifacts. Keep third-party scripts and recordings out of the experiment directories.

### Runtime measurements

```sh
mkdir -p .build/comparison
python -B tools/measure.py A .build/comparison/reg0.json --root /path/to/built-baseline
python -B tools/measure.py B .build/comparison/reg1.json
python -B tools/measure.py C .build/comparison/reg2.json --count 5
```

A and B use the legacy projection. Choose the baseline checkout explicitly with `--root`. C includes the analysis context and combined renderer. The Python driver verifies the workers and runs the language fixtures. It starts `measure.cjs` with Node garbage collection enabled. The first run warms up the process. Compare the fixture and worker fingerprints before reading timing, memory and round-trip results. Use `--dump DIRECTORY` for per-case artifacts.

### Recovery experiments

For a single checkout, use a fresh directory for the recordings.

```sh
out=.build/comparison/C
python -B tools/recovery_capture.py "$out" --holdout
node tools/recovery_eval.cjs "$PWD" "$out"
python -B tools/recovery_replay.py "$out"
```

1. Capture writes case JSON and `timing.txt`. Omit `--holdout` for development cases only. Use `--root` to select a different built checkout.
2. The Node evaluator loads the selected checkout's UI code and writes `projection.txt` from the recorded events.
3. Replay compares candidate effects against the reference in the isolated worker and writes `replay.txt`. It accepts several recording directories.

For a full comparison, repeat those steps for A and B with the corresponding trusted checkout paths, keeping the same corpus selection. Supply all three measurement JSON files above. Build the patched Lua 5.3 executable in `vendor/lua-5.3.6/src` before measuring components. This step runs the repository's fixed examples directly in that executable.

```sh
python -B tools/recovery_components.py .build/comparison/components.json
python -B tools/recovery_score.py .build/comparison
```

Scoring reads A, B and C plus the component and regression files. Review `scores.json` and `comparison.md` alongside replay mismatches. Agreement only covers the tested inputs.

For the [quality suite](../docs/recovery-quality.md), run `python -B tools/recovery_quality.py` with the native inspector also available. Add `--baseline` to compare against local Git commit `b7f79d2` and generate `.build/quality/cases.html`. The driver calls `recovery_quality.cjs` for each version. Use `--reuse` only for unchanged recordings.

## Register VM recovery

Enable **decompile** to lift a supported standalone register program. The frontend recognizes handler effects and reads the literal instruction graph. Supported constructs include numeric loops, forward conditionals, table accesses, fixed-arity calls and returns. Unsupported closures, control flow or dynamic operands can prevent a complete lift. Register names are synthetic.

For embedded programs, **VM program** lists instructions and unresolved pool slots. **VM function** accepts an environment and constant pool. Both are partial inspection views. They omit wrapper effects. Discord full output includes these views in the analysis JSON.

If you own both builds, use the local CLI with the matching standalone Vmify output from the same source and build settings. Example using the authored fixtures on Linux or WSL2:

```sh
dir=$(mktemp -d)
f=tests/fixtures/prometheus
for preset in Medium Strong; do
  python -B tools/register_symbols.py "$f/$preset.lua" --export-from "$f/Vmify.lua" --output "$dir/$preset.json"
  python -B tools/register_symbols.py "$f/$preset.lua" --symbols "$dir/$preset.json" --output "$dir/$preset.lua"
done
```

Export checks the instruction sequence and known constants. The JSON contains plaintext string slots and a SHA-256 digest of the normalized target text. Keep it private. Matching shapes alone cannot prove that two builds have the same strings. Use a trusted matching artifact and review the candidate. The CLI refuses to overwrite files. The plugin also accepts the parsed JSON in the `register_symbols` option. No symbol files are discovered automatically or read by the Discord worker.
