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

The default `plain` profile has no executor globals. Set `executor` to `"executor"` for `getgenv`, `writefile`, `readfile`, `request` and `identifyexecutor`. The latter returns `"luaRE", "simulated"`. Files are per-run memory entries (128 names, 1 MiB per file, 4 MiB total). Requests never contact a network. The desktop option **Isolated · Luau + guest APIs** selects this profile and advances the guest clock by 1 ms per clock read. For repeatable CLI runs, pass the same `--replay-seed`, `--replay-epoch-ms` and `--replay-tick-us 1000` values to both inputs.

`StarterGui:SetCore("SendNotification", data)` checks the string fields `Title` and `Text` and logs a simulated call. It displays no host notification and delivers no button response. `WaitForChild(name, math.huge)` waits for child delivery without scheduling a timeout. A missing delivery can leave the main thread suspended.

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

The desktop defaults to **Isolated · Luau**. Select **Isolated · Luau + strict services** to reject unknown service fields after looking up declared members and local children. Lua 5.3 uses a separate worker. Discord traces always use isolation. These modes execute the input.

Select **Isolated · Lua 5.3 + legacy APIs** in the desktop logger or use `tools.compare_legacy` for replay checks. This keeps Lua 5.3 syntax and adds global `unpack`, guest function environments, string/table `debug.setmetatable` and text-only `loadstring`. Each run allows 128 loads, 512 KiB per chunk and 2 MiB total. Desktop reports record the table seed and can include compiled source text up to 256 KiB per chunk within a shared 1 MiB preview and source budget. The default profile still blocks dynamic loading. Thread environment replacement, bytecode input and external requests remain unavailable.

If Lua 5.3 rejects an oversized local block, the desktop can compile a separate copy with reused local slots. The original error remains. The copy is never executed. Its local names and object lifetimes may differ.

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

Clean and detailed Luau requests use the same first pass and retry policy. Clean drops the static plan after collection. With local source compilation enabled, both modes start with 8 million instructions and can retry a budget stop in compact mode (4 billion instructions). If the compact pass finds an error or a wait without new effects, an available final retry uses the original compiler and a 50 million instruction budget to locate the stop. It must preserve the initial sequence of calls, writes, outputs, blocked operations and loads. Other fallbacks can use effects-only tracing (500 million instructions). With local source compilation disabled, both modes start with 50 million instructions.

After a successful nested compilation, the compact retry can combine two CPU allocations into a 20-second checkpoint with a 22-second hard limit. Each load shares the worker clock. Independent runs can still reach different CPU checkpoints.

### Batch diagnostics

`isolated.summarize` reports `status` for the terminal event and `terminal` for the result including background failures. The legacy `outcome` may report a dynamic load even on a budget stop. `loads` remains an alias of `blocked_loads`. Use `compiled_loads` and `failed_loads` for local compilation. Successful compilation alone does not establish invocation.

On suspension, `reason` reports the timer budget or the pending operation for the suspended thread when available. `waiting_for` holds the matching task description. The `retries` map keeps each retry's status, reason and available step count separate from the original stop. These strings may contain guest text.

The `coverage` object reports `covered`, `steps`, `sampled` and `clipped`. Normal detail tracing covers the beginning, short windows at steps 8192, 16384, 32768 and so on, and selected effects. Sampling can occur before the 5,500 operation or byte limit clips a trace. Focused diagnostic replays have a separate window.

Offline `tools.compare_replay` runs reserve the pooled allocation up front for each input, including scripts that never call `loadstring`. Paired replays default to 4 billion instructions per input. Use `--instruction-limit N` for up to 8 billion under the same CPU and wall time caps. Loader probes retain their 4 billion ceiling. Changed buffer writes on a timeout indicate activity, without proving that a program will terminate.

For local paired replays only, `--long-compute` allows 24 billion instructions per input, 90 CPU seconds (92 hard) and 115 seconds of wall time. The worker keeps up to 2,048 digests of 16,384 integer writes each. The memory, event, file and network restrictions remain unchanged. A limit still counts as an incomplete run.

### Nested source and input

`loadstring` compiles local Luau text inside the same worker. Success returns a function. Syntax errors return `nil` and a diagnostic. A function runs only when invoked. The limit is 128 attempts, 10 MiB per chunk and 16 MiB of nested text per worker. Guest bytecode and network access stay blocked.

`isolated.collect` replays attached buttons' `Activated`, `MouseButton1Click`, `MouseButton1Down` and `MouseButton1Up` signals and GuiObject `MouseEnter` and `MouseLeave` signals. Pointer positions are simulated at (0, 0). Each trial starts a fresh isolated worker with the original seed and compiler mode. The logger checks visibility, enabled state, listeners and waiters. It samples up to six initial signals (two in effects-only mode) and reserves room for additional non-click signals up to twelve initial trials. A further six follow-ups can explore newly exposed signals or a pointer press, movement and release, with a combined cap of sixteen trials. Sequences reach at most four inputs. Follow-ups carry the preceding signal IDs in `via` and require a matching setup and effect prefix. Set `buttons=False` to skip these replays.

Replay also supports a simulated `LocalPlayer.Idled` event at 120 seconds. The isolated worker logs VirtualUser calls during this callback without sending host input. A separate budget of 512 events and 96 KiB covers listeners and up to 48 scheduled descendant tasks. This keeps effects after a yield visible even when frame updates fill the replay timeline. Task bodies use the scheduled thread ID. Unrelated background events stay in the expanded timeline.

Clean first tries to reconstruct functions, nested calls, successful protected calls, loops and branches from the Luau instruction graph. A static plan may fill gaps only after the instruction layout and bindings match. Unexecuted paths are marked inline. On unsupported graphs, errors, dynamic loads or input replays, Clean groups observed effects by invocation. A unique callback declaration and connection can show a completed simulated listener at its declaration. Handler names are derived from the object and event where possible. Ambiguous and incomplete replays stay separate. Expand to inspect the original timeline. In this view inferred loops summarize matching outputs and guards reflect witnessed VM operands.

Repeated instance creation can appear as a loop with a row of observed values per iteration. This preserves the sampled coordinates and colors without guessing a random generator. The renderer checks the event boundaries, thread and references beyond each group before folding. Repeated scalar branches within an activation can share a local helper. Its calls remain in their observed positions.

For local isolated runs, the returned scripted UI can also be probed with pointer input, focus loss with Return, a single frame, a child removal notification (the child stays attached), and a zero-argument call to a raw Lua function in the returned table's Close field. Each trial gets a separate isolated execution. The primary path never invokes Close. These are synthetic observations and cannot establish what a real user typed or whether other inputs take different branches.

For supported nil calls, nil indexing, instance calls, method failures and environment changes, `failed_call` records the attempted call before unwinding. The renderer marks placeholder environment arguments explicitly. Both workers use local and upvalue names and table accesses when available. Unresolved slots appear as registers. Clean shows a reconstructed `pcall` with `-- failed` when the stack confirms the handler and the arguments are complete. Expand for the raw error and VM location. Previews include up to six arguments and 96 bytes per string. Plain table previews use raw slots, up to three table levels, twelve fields per table and a shared value budget. Cycles, metatables and oversized values fall back to type names. Treat trace previews as potentially sensitive.

`nil_origins` carries up to eight observed lookup keys and their read and write steps. Clean uses the most recent key as a local alias for a non-global lookup. When a slot receives multiple missing fields, Clean shows the observed nil assignments in order. Expand to see their instruction steps. A key can identify a missing dependency even when no function object exists. The logger tracks table identity, integer and short string keys, direct Lua arguments and results, coroutine switches, raw writes and table clearing. Tracking is bounded to 128 tables and 32 keys per table. The native logger tracks within its instruction budget. The isolated logger starts with 49,152 steps and adds 65,536 after each simulated input. For later unresolved protected calls, the controller can retry up to two focused windows under its deadline. It accepts metadata only for a matching execution prefix. Earlier writes outside the window and unsupported native operations may remain unresolved.

Low-level `capture` does not simulate clicks automatically. It previews dynamic source unless `local_source=True` is set. The trusted native logger and isolated Lua 5.3 keep their own loading policies.

For comparisons with a restricted Studio Script, `capture(..., studio_restricted_globals=True)` models the call errors of `getfenv`, `setfenv` and `loadstring`. Keep `local_source` off. This option models only those three globals and does not enforce Roblox instance permissions.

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
| `failure_site` | Failing Luau call or index operation on nil, or a call on a table without a metatable. PCs refer to this run. A nearby assignment may identify the lookup key type or a directly witnessed Luau return (`returned_by`). For small plain tables the worker counts entries, key types and functions without serializing keys or values. |
| `inputs`, `input_history` | Observed value transfers. Missing links can indicate a sampling boundary. |
| `source_load`, `blocked` | Local compilation or denied operation. Previews can contain up to 8 KiB of source. Desktop isolated Luau traces enable `--retain-chunks` for successful loads. Reports can include full source in `chunk_source` (256 KiB per chunk, 1 MiB encoded total). Treat reports as private. |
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
