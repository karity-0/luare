# luaRE 2.2.0

Read Lua and Luau source, follow branches, and inspect what ran.

Open **Logger → Analysis** to compare source, captured activity and diagnostics.

![luaRE showing a Luau program and its control flow](docs/workbench.png)

## Installation

The desktop, native logger, isolated workers and Discord bot live in this repository. Run commands from the repository root.

### Windows

Install Python 3.12 or newer. For the full build, install CMake 3.20+, Ninja, a C++17 toolchain with a Windows SDK, and an x86-64 Linux distribution under WSL2. Set that distribution as the WSL default. In Ubuntu, install the worker dependencies once.

```sh
sudo apt update
sudo apt install build-essential python3 libicu-dev libzstd-dev libgcrypt20
```

Then run the following in PowerShell. The first command creates a local virtual environment, installs the desktop packages, verifies Luau 0.747, builds the native logger and tests both isolated workers.

```powershell
.\install.cmd
.\start.cmd
```

For source browsing and saved reports, run `.\install.cmd --desktop` and then `.\start.cmd`. You can add components later.

| Command | Component |
| --- | --- |
| `.\install.cmd --desktop` | Desktop and Python dependencies in `.venv` |
| `.\install.cmd --native` | Luau syntax checker, inspector and trusted logger |
| `.\install.cmd --isolated` | Isolated Luau and Lua 5.3 workers |

### Linux

On x86-64 Linux, install Python 3.12+, venv, CMake, Ninja, a C++17 toolchain, the worker dependencies above and a [pywebview backend](https://pywebview.flowrl.com/guide/installation.html).

```sh
python3 install.py
.venv/bin/python luare.py
```

`install.py` accepts the same component flags as `install.cmd`. The [build guide](docs/build.md) covers local archives, updates and tests.

## First run

1. Select **Open example** or press **Ctrl+O** to open a file. Opening source does not execute it.
2. Explore a function in the graph or search with **Ctrl+K**.
3. To observe the bundled example, open **Logger**, select **Isolated · Luau** and confirm the run.
4. Switch between **Clean** for visible effects, **Detailed** for expressions and branches, and **Trace** for individual recorded operations.

![Detailed view of the bundled example](docs/logger.png)

A trace shows the primary run and labels any simulated button replays separately. Long runs use bounded samples. Roblox APIs are simulated and some calls remain unresolved. Keep the JSONL export if you want to inspect the run again.

## Execution safety

**The desktop Logger starts in Isolated · Luau.** Tracing executes the script. Opening source, checking syntax and reading a saved trace do not execute the script.

| Entry point | Where the script runs |
| --- | --- |
| **Isolated · Luau**, **Isolated · Lua 5.3** | A dedicated Linux worker under Linux or WSL2 |
| **Explore branches** | Isolated Luau workers |
| Discord `/luare trace` | Isolated workers only, disabled until you allow specific users |
| **Trusted · Luau**, **Trusted · Lua 5.3**, native `logger.cmd trace` and live debugging | Local processes without the Linux isolation policy. Use trusted code only. |

Isolated execution requires Linux or WSL2 with Landlock ABI 3+ enabled. Both isolated workers apply [system call filtering](https://docs.kernel.org/userspace-api/seccomp_filter.html) and resource limits before reading the script. They block file opens, network connections and process creation. If a worker is missing or isolation setup fails, the run stops. luaRE never switches an isolated request to Trusted mode.

The policy applies to the worker. Local plugins and the desktop app run with your account's permissions. For suspected malware, use a disposable offline VM as an additional boundary. Reports can include source, URLs and literal values. See [worker limits and verification](logger/README.md#isolated-workers).

## Tools

- [Trace guide](docs/traces.md) covers branches, limits, replay and the optional Lua debugger.
- [Recovery comparison (한국어)](docs/recovery-quality.md) includes the Luau replay results, confidence labels, and reproduction steps.
- [Discord bot](discord-bot/README.md) posts observed code in the requesting channel. Use `/luare trace` with `output:full` to include JSONL and HTML in a ZIP.
- [Plugins](plugins/README.md) includes the bundled Lua source transforms.
- [Logger reference](logger/README.md) covers native commands, resource limits and event fields.
- [Development tools](tools/README.md) covers benchmarks, API data and Studio comparisons.

## Continuous integration

The [Tests workflow](.github/workflows/tests.yml) runs on pushes and pull requests. Verbose unittest logs record each skipped test and its reason.

- Linux runs the full Python and JavaScript suites, including both isolated workers. The bundled patched Lua 5.3.6 also provides `lua` on PATH. The Windows launch, system ICU and job limit tests require Windows.
- Windows runs the desktop and native suites. Linux runs the VM IR and worker regression modules because they use isolated workers. Tests that require a patched Lua executable or a Lua 5.3 interpreter on PATH can skip on Windows.

Linux requires Landlock ABI 3 or newer. A failed ABI check or worker verification fails the job.

## License

luaRE is licensed under the [MIT License](LICENSE). Bundled components retain their own notices. See [third-party notices](THIRD_PARTY.md).
