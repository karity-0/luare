# luaRE Logger

Use the [desktop guide](../docs/traces.md) for trace views and replay. The commands below run from `logger/`.

## Luau environment

Run the supervisor from this directory with a local JSON profile.

```sh
python3 -I isolated.py --stdin --profile profile.json --script-path Workspace.Script < example.luau
```

```json
{"PlaceId":0,"GameId":0,"PlayerName":"Player","UserId":0,"JobId":"","executor":"plain"}
```

All fields are optional. The example shows the defaults. The supervisor accepts up to 4096 bytes and rejects duplicate or unknown keys. IDs are integers from 0 through 2^53 − 1. Player names use 1–32 ASCII letters, digits or underscores. Job IDs allow the same characters and hyphens up to 128 characters. The worker receives values as arguments. The start event includes the resolved profile and script path.

The path is a dotted Instance name with up to 16 components and 128 UTF-8 bytes. The default follows the [Studio chunk probe](../tools/studio/chunk_probe.luau). Both Luau backend functions accept `script_path` and a `profile` dictionary. The native binary accepts `--place-id`, `--game-id`, `--player-name`, `--user-id`, `--job-id`, `--executor` and `--script-path`.

The default `plain` profile has no executor globals. Set `executor` to `"executor"` for `getgenv`, `writefile`, `readfile` and `request`. Files are per-run memory entries (128 names, 1 MiB per file, 4 MiB total). Requests never contact a network.

## Local HTTP responses

Use a UTF-8 JSON object mapping exact HTTP or HTTPS URLs to local files. Relative filenames resolve from the manifest directory. For example, put the following in `responses.json`.

```json
{"https://example.invalid/one":"one.luau","https://example.invalid/two":"two.luau"}
```

```sh
python3 -I isolated.py --stdin --http-stubs responses.json < loader.luau
```

Only the local Luau supervisor reads files. It accepts up to 32 entries in a 128 KiB manifest, 1 MiB per response and 4 MiB combined. After isolation succeeds it sends the bytes over stdin. The worker uses exact matches for HttpGet, HttpGetAsync and the executor request API. Unmapped URLs and HttpPost calls stay blocked. No network requests are sent. The terminal event lists up to 64 unique requested URLs of up to 2048 bytes each. The `urls_clipped` flag marks omissions. Clean displays the list as comments. URLs may contain private query parameters, so review reports before sharing. Discord jobs have no stub option.

## Isolated workers

The desktop defaults to **Isolated · Luau**. Lua 5.3 uses a separate worker. Discord traces always use isolation. All three execute the input.

From the repository root, run `python install.py --isolated` on x86-64 Linux or Windows with WSL2. The installer builds and verifies both workers. Rebuild after changing the VM or [isolation policy](isolation.h).

Workers require Landlock ABI 3+ and seccomp filter synchronization. Before reading input they drop capabilities, restrict filesystem access and allow only a small set of system calls. The supervisor checks startup before sending source. If setup fails, tracing stops.

Keep the binaries under your control. Startup checks cannot authenticate a replaced executable. Treat imported logs as untrusted and use a disposable offline VM for suspected malware.

| Limit | Isolated Luau |
| --- | --- |
| Input | 10 MiB |
| Memory per worker | 64 MiB guest heap, 256 MiB address space |
| Events | 20,000 per run |
| Report | 16 MiB |
| CPU per worker | 10-second checkpoint, 12-second hard limit by default |
| Primary request | 30 seconds including retries |
| Button replays | Up to 26 additional seconds, two workers at a time |

A regular Luau pass can record 50 million instructions. An effects-only retry allows 500 million and a compact retry allows 4 billion. Discord Clean starts with 8 million instructions and can go directly to compact mode. After a successful nested compilation, that retry can combine two CPU allocations into a 20-second checkpoint with a 22-second hard limit. Each load shares the worker clock.

### Nested source and input

`loadstring` compiles local Luau text inside the same worker. Success returns a function. Syntax errors return `nil` and a diagnostic. A function runs only when invoked. The limit is 128 attempts, 10 MiB per chunk and 16 MiB of nested text per worker. Guest bytecode and network access stay blocked.

`isolated.collect` can replay an attached button's `Activated` or `MouseButton1Click` signal in a fresh worker. It checks visibility, enabled state, listeners and waiters. Each trial uses the same seed and compiler mode. The logger checks the observed setup before displaying a trial. Set `buttons=False` to skip these replays.

Low-level `capture` does not simulate clicks automatically. It previews dynamic source unless `local_source=True` is set. The trusted native logger and isolated Lua 5.3 keep their own loading policies.

## Native CLI

**Use trusted code only.** Native tracing runs outside the Linux sandbox. Windows builds use a [Job Object](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) limited to one process, 256 MiB of committed memory and 15 seconds of user CPU time. If job setup fails the logger exits before reading the input.

```powershell
python build.py
.\logger.cmd inspect examples\demo.luau
.\logger.cmd check examples\demo.luau
.\logger.cmd trace examples\demo.luau --json --summary
.\logger.cmd trace examples\inputs.luau --flow --json | python flow.py
```

The first build verifies the Luau 0.747 archive against its pinned SHA-256 digest. For an offline build, pass the local archive to `build.py`. On Linux run `.build/native/karity-logger` directly.

| Command or flag | Behavior |
| --- | --- |
| `inspect` | Parse syntax and report method references without creating a VM |
| `check` | Compile and load source without running the body |
| `trace` | Execute the script, scheduled tasks and triggered callbacks |
| `--json` | Write one JSON object per line |
| `--summary` | Count visits, calls and jump outcomes |
| `--flow` | Record individual steps instead of a summary |
| `--limit N` | Set the instruction budget, default 2,000,000 |
| `--external API` | Add a modeled global named `API` |

Exit codes are `0` for completion, `1` for a script error or yield, `2` for invalid input or usage and `3` for a limit or host error.

## Reading JSONL

Keep the start event and the original order. Later events can reference an earlier stack or object definition. `flow.py` reads events without executing the script again.

| Field or event | Interpretation |
| --- | --- |
| `seq`, `thread`, `line` | Event order, executing thread and source line |
| `proto`, `pc` | Function and instruction within one run |
| `stack_id`, `frames` | Reused stack identifier and its first recorded definition |
| `inputs`, `input_history` | Observed value transfers. Missing links can indicate a sampling boundary. |
| `source_load`, `blocked` | Local compilation or denied operation. Previews can contain up to 8 KiB of source. |
| `ui_choices`, `ui_paths` | Eligible inputs and independent replay results |
| `protected_error` | An error caught by the script |
| `callback_error`, `task_error` | Failures that may occur even when the main thread returns |
| `suspended` | A waiting thread or pending background work |
| `limit` | Stop reason, observed steps and available recent operations |

A modeled call may return a placeholder. Timing, input handling, platform services and numeric precision can differ from Studio. See the [development tools](../tools/README.md) for API inventories, Studio comparisons and benchmarks.

## Sources

- [Luau 0.747](https://github.com/luau-lang/luau/tree/0.747) supplies the compiler and VM.
- [Roblox Client Tracker](https://github.com/MaximumADHD/Roblox-Client-Tracker/blob/roblox/API-Dump.json) supplies class and enum metadata.
- Earlier public versions of UnveilR and Nameless informed the output format and module organization. Their source and binaries are excluded.
- See [component licenses](licenses/) and [third-party notices](../THIRD_PARTY.md).
