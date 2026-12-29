# Reading a trace

Use **Ctrl+O** to open source or a JSONL file. **Ctrl+K** searches statements and accepts line numbers such as `:42`. **Ctrl+S** stores annotations and layout in a separate project file.

## Output

Each view reads the same run. Switching views does not run the script again.

| View | Use it for |
| --- | --- |
| Clean | Review visible effects, prints, errors and the final return. |
| Detailed | Inspect calls, intermediate expressions, consumed results and branch outcomes. |
| Trace | Check the captured order, instruction positions, source lines, call depth and thread. |

For example, `table.pack(print("hello"))` prints once and forwards zero values. A Detailed trace can show the nested call when the interpreter witnessed dynamic forwarding. `table.pack((print("hello")))` passes a single nil. Equal values alone do not establish forwarding.

**Sampled** means the step count exceeds the capture window. Detailed folds repeated sites. Trace shows the retained samples and events, including gaps between windows. Optimized runs can skip instructions. Lua 5.3 and older logs without expression data use their recorded events. Generated statements can include placeholder names and comments. Use the original source for editing.

**Expand repeats** reveals the retained steps behind a folded Detailed view. Folding also applies to complete runs. Clean can group consecutive numeric writes to one property into a loop over the recorded values. Use Trace to check their original order.

## Reviewing a reconstruction

In **Logger → Analysis → Combined**, select a linked line to open its source or choose **Step** to inspect the matching operation in Trace. A selector lists possible source statements when the location is ambiguous. Expand **Data flow** to follow returns, calls and global writes back to the definitions they use. A join can have several incoming definitions, including a value from the previous loop iteration.

**Inferred** marks a reconstruction from recorded instructions. **Static** marks an unobserved instruction and **Mixed** marks a line that includes an unobserved expression. Filter by label to inspect missing or conflicting evidence. Return checks compare recorded counts and simple literals where possible. They do not execute the candidate. Partial fragments can omit control flow or entire functions. A VM projection describes the observed guest calculation and can leave returns unresolved.

On dense input, open **inferred branch links** and search by PC or condition. Use the fragment filter to find a function or expression. A full instruction range can depend on captured variables. Fragments from a separate worker stay in their own section. **Observed result** lists literal output and any known top-level return from one run. It omits input logic and other events.

![Combined view with a mixed conditional expression and links to captured steps](recovery.png)

## Execution and limits

Opening a file, checking syntax or importing JSONL does not run the script. **Run trace** executes the current snapshot. Use **Isolated · Luau** or **Isolated · Lua 5.3** for external inputs. Trusted modes and the debugger run with local permissions.

The isolated worker cannot open files, connect to the network or start programs. Isolation reduces risk but cannot guarantee containment. For suspected malware, use a disposable offline VM.

| Result | What to check |
| --- | --- |
| `return` | The main thread returned. Look for errors in background tasks. |
| `protected_error` | The script caught a failure and may have continued. |
| `blocked` | The requested operation was denied. Inspect the request without following external links. |
| `suspended` | A thread is waiting for an event or timer. Check for simulated input sections. |
| `limit` | The run stopped early. Check the reason and the last captured operations. |

**Retries.** On a long run, the supervisor may repeat the same input with lighter instrumentation. A report selects one primary run. Lua 5.3 may also retry different native integer widths when reading binary data. The [logger reference](../logger/README.md#isolated-workers) lists the budgets.

**Nested source.** Isolated Luau can compile local text passed to `loadstring`. Clean shows the effects when the function runs. Detailed and Trace also show compilation. Remote content is never fetched.

### Simulated button input

A script can wait for a click, poll a GUI property or return after registering callbacks. For eligible buttons the logger replays one signal per fresh worker. It supports `Activated` and `MouseButton1Click`, including connected listeners and `Wait()`.

Clean groups each replay under a numbered `simulatedInput` function. This is a display name. The section can include work that continued after the listener returned. The primary run keeps its own status.

- Regular traces try up to six signals. Effects-only traces try up to two.
- Two workers can run at a time within a shared 26-second replay window.
- Replays check the initial effects and button list. A mismatch is labeled separately.
- Each section holds up to 4,096 display events and 512 KiB of code. Look for a partial replay notice if clipped.

The model checks the GUI hierarchy and visibility flags. It does not test pixel occlusion, enter text or explore multi-click sequences.

## Inspect a Luau run

| View | Use it to |
| --- | --- |
| **Path** and **Comparisons** | See which comparisons ran and where execution went next |
| **Flow** | Group observed branches and loops using bytecode boundaries |
| **Calculations** | Check sampled math calls and modeled values |
| **This call** and **Same site** | Focus on one invocation or compare visits to one location |
| **Output flow** | Follow supported output arguments back to their producers |
| **VM flow** and **VM fragments** | Inspect repeated instruction reads and the operations linked to them |
| **Decompiled** | Inspect reconstructed expressions and control flow where coverage permits |

A linked input records an observed transfer. Nearby events alone do not establish a dependency. Missing branches, untracked values and sampled operations leave gaps. Generated code can contain placeholders.

**Explore branches** runs a baseline and up to seven more isolated Luau workers within 23 seconds. Direct comparisons of PlaceId, GameId, JobId, player name and UserId with literals can supply a new profile for a fresh worker. Other trials vary seeds or scalar arguments. A transformed or ambiguous value is left alone. Clean and Analysis show the profile, observed conditions and outputs per run. The exported event stream belongs to the primary run. Separate trial observations and coverage are stored in its terminal exploration record. **Static paths** can show code that no trial reached.

Use **Stop** to keep complete events received so far. **Export** saves the event stream. Reports can include source, URLs and literal values.

### Replay random inputs

In `logger/` on Linux or WSL, replace `123` with the start event's `replay_seed`.

```sh
python3 -I isolated.py --stdin --replay-seed 123 < input.luau
```

A seed repeats initial random inputs. Script-supplied seeds, timing and iteration order can affect the result. For Studio comparisons, see the [fixture guide](../tools/README.md#studio-comparison).

## Optional Lua 5.3 debugger

Run these commands from the repository root.

The patched interpreter is provided as source under `vendor/lua-5.3.6`. Build it from the luaRE directory with one of these commands:

```sh
# Windows with MinGW
mingw32-make -C vendor/lua-5.3.6/src mingw

# Linux
make -C vendor/lua-5.3.6/src linux
```

Choose the runtime in **Logger**
before starting a run. Trusted modes execute code without OS isolation.
Use only trusted input. Luau provides simulated Roblox objects.

For Lua 5.3, **Environment Logger** records global writes, print calls,
guarded operations and top-level returns with native C handlers. Missing
globals read as nil. **Symbolic globals** models unknown objects and their
calls, which can change control flow. Returned functions are never invoked
automatically. Lua 5.3 logs a shallow preview of up to 12 raw entries
per printed table. Native raw table operations use the actual global table.
Successful rawset writes to the script global table are recorded in native mode.
The logger asks for approval on io.open reads and writes. This is a partial
guard and does not isolate the filesystem. **Loaded source** shows dynamic chunks. VM diagnostics can
produce large instruction logs.

On Windows, run build_lua53_x86.cmd with Visual Studio C++ x86 tools to
build the optional 32-bit interpreter. Both environment modes prefer it when
present. Otherwise they use the regular bundled build. Lua bytecode dumps
can depend on the interpreter's word size.
