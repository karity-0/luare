# Build and test

Run from the repository root. Python 3.12+ prepares the pinned Luau archive. `install.py` installs the requested components only. With no component flags it installs all three. It does not install system packages, change WSL settings or start a bot.

## Updates

| Changed files | What to do |
| --- | --- |
| Desktop Python, scripts or styles | Reopen the app or reload the source. |
| Desktop requirements | Run `python install.py --desktop`. |
| Native Luau sources | Run `python install.py --native --isolated`. |
| Worker code or patched Lua 5.3 | Run `python install.py --isolated`. |
| Discord commands or credentials | Restart the bot. See [bot setup](../discord-bot/README.md). |

For an existing Luau archive, pass `--archive /path/to/luau-0.747.tar.gz` to the installer. The build checks its digest before extraction. The desktop install still uses pip. Without the flag, the build checks the cached archive under `logger/.build` or downloads it on the first build.

The native executable lives in `logger/.build/native`. `LUARE_LOGGER` can override this path for trusted checks and native traces. Isolated runs always use `logger/.build/logger-linux` or `logger/.build/logger53-linux`. A missing worker stops the run. For Windows, verify the default WSL distribution with `wsl --list --verbose`.

## Tests

Activate the desktop environment with `.venv\Scripts\activate.bat` in Command Prompt or `source .venv/bin/activate` on Linux. Install Node.js for the JavaScript and VM tests. Use the optional Lua 5.3 interpreter described in [the trace guide](traces.md) for the debugger tests.

```sh
python -B -m unittest discover -s tests -t .
node tests/test_execution.cjs
node tests/test_trace_ir.cjs
node tests/test_analysis.cjs
python3 -B -m unittest tests.regression.test_workers tests.regression.test_exploration  # Linux or WSL
```

From `logger/`, run `python -B -m unittest tests` for native tests and `python3 -B -m unittest check_isolation` in Linux or WSL for worker tests. The bot has a [separate test environment](../discord-bot/README.md).

Browser tests use Chrome and `playwright-core`. From the repository root, install it with `npm install --prefix .build/test-browser playwright-core`. Set `LUARE_CHROME` to the browser executable if necessary.

```sh
python -m tests.browser_checks
python -m tests.browser_checks --native-trace
```
