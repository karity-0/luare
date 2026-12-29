# luaRE Discord bot

Use `/luare` in one Discord server to analyze a file or a short snippet. Try `/luare flow code:print(10)`. **Results are visible to everyone who can read the channel.** Keep secrets out of uploads. HTML reports can include source and runtime data.

## Setup

1. Create a dedicated app in the [Discord Developer Portal](https://discord.com/developers/applications). On startup, the bot syncs this app's command list for the selected server.
2. Under **Installation → Guild Install**, select `applications.commands` and `bot`. Grant Send Messages, Embed Links and Attach Files, then use the installation link to invite the bot. Grant View Channel and Read Message History for replies. See [Discord's setup guide](https://docs.discord.com/developers/quick-start/getting-started).
3. In `discord-bot/`, copy [config.example](config.example) to `.env` if the file does not exist. Set the token from the **Bot** page. To copy the server ID, enable Discord Developer Mode and right-click the server. Keep the token out of chat and Git.
4. Start the bot using the instructions below, then run `/luare help` in the server.

| Setting | Value | When empty |
| --- | --- | --- |
| `DISCORD_TOKEN` | Bot token | Startup fails |
| `DISCORD_GUILD_ID` | One server ID | Startup fails |
| `LUARE_USER_IDS` | Comma-separated user IDs | Everyone in the selected server can request analysis |
| `LUARE_TRACE_USER_IDS` | Comma-separated user IDs allowed to execute code | Execution disabled |

For a personal bot, put your ID in both lists. Trace users must also pass the general user list when it is configured.

### Start the bot

On Windows, run `.\start.cmd` from `discord-bot/`. Keep the window open. On Linux, run the following commands in the same directory with Python 3.10 or newer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B bot.py
```

## Use a message as input

Select **Apps → luaRE** on a message containing one file or a fenced code block. The menu is private. Results appear in the channel.

You can also mention the bot with an attachment or code block, or reply to a message with `@luaRE trace`. The current message takes priority. If Discord hides the replied-to content, use **Apps → luaRE** on the original.

## Commands

| Command | Input and options | Result |
| --- | --- | --- |
| `/luare flow` | `file` or `code` | Lua annotated with source locations and control flow |
| `/luare deobfuscate` | `file` or `code`, optional `options` | Proposed rewrite, or a short explanation if unchanged. Check equivalence before use. |
| `/luare check` | `file` or `code` | Luau syntax status or compiler diagnostics |
| `/luare report` | A luaRE JSONL or NDJSON log in `file` | ZIP containing an HTML report. The source does not run again. |
| `/luare trace` | `file` or `code`, optional `runtime` and `mode` | Code observed during an isolated run |
| `/luare ping` | None | Discord gateway latency when available, even during analysis |
| `/luare help` | None | Commands and your execution permissions |

### Deobfuscation options

Leave `options` empty for the default transforms. Select one or more names from autocomplete or type them in any order, separated by spaces. For example, `options:rename cff` enables both passes.

| Name | Effect |
| --- | --- |
| `rename` | Rename variables and aliases |
| `cff` | Attempt to reconstruct flattened control flow |
| `decompile` | Try to decompile supported virtual machines |

### Trace modes

By default, `/luare trace` uses Luau and Clean. Pick a different `mode` only when needed. In the message menu, select a runtime and mode together.

| Mode | Luau mention | What you see |
| --- | --- | --- |
| Clean | `@luaRE trace` | Visible calls, writes and results |
| Detailed | `@luaRE detailed` | Calls, intermediate calculations, returns and branches |
| Trace | `@luaRE raw` | Recorded operations and events in order |

You can also write `@luaRE trace detailed` or `@luaRE trace53 raw`. Append `full` to include the selected view with the JSONL and HTML report. Long traces can be sampled. When instruction data is missing, including on Lua 5.3, only captured events are available.

### Output

Short results appear in a channel code block. Long results and code containing Markdown fences arrive as a single file. Choose `output:full` for one ZIP with the available files from the same request.

| Command | ZIP contents |
| --- | --- |
| `flow` | Annotated Lua and an HTML graph with references |
| `deobfuscate` | Analysis JSON and the proposed code if changed |
| `trace` | Observed code, JSONL and an HTML report when available |

### Limits and privacy

- Use UTF-8 source up to 10 MiB. Reports are limited to 16 MiB and 20,000 events.
- Isolated Luau can compile local `loadstring` text. Simulated button inputs appear in separate sections. See [reading a trace](../docs/traces.md).
- The bot processes one request at a time with three waiting slots. Each user can have one outstanding request and must wait five seconds after completion. An empty LUARE_USER_IDS triggers a startup warning. Timeouts are 30 seconds for analysis, 50 seconds for Lua 5.3 and 75 seconds for Luau including input replays.
- Share reports only in channels where everyone may see the source and captured values.

## Runtime and updates

Keep `discord-bot/` inside luaRE. Install the [native inspector](../README.md#installation) for syntax checks and the isolated workers for traces and deobfuscation. For Windows hosts, also create the Linux environment inside WSL2 in the same discord-bot directory with `python3 -m venv .venv-wsl` and `.venv-wsl/bin/python -m pip install -r requirements.txt`.

Deobfuscation is static. A Linux subprocess loads the bundled parser, then uses the logger's Landlock, seccomp and resource limits before receiving source over a pipe. No host retry is allowed. The external native structure inspector is unavailable in this mode. Flow, check and report still run in ordinary resource-limited processes.

Node.js 18+ enables the desktop formatters. Without Node, the bot returns recorded statements and events.

Each request starts a fresh worker. Local analyzer and report changes apply to the next request. Rebuild changed workers with `python install.py --isolated` from the repository root. Add `--native` for inspector changes.

Restart the bot after updating commands, `runner.py` or `.env`. The server invitation stays valid.

## Tests

Run from `discord-bot/`. Tests work without reading your token or connecting to Discord.

```powershell
.\.venv\Scripts\python.exe -B -m unittest -v test_bot
```

Set `$env:TEST_LUARE_LOGGER='1'` first to include the native inspector and both isolated workers. On Linux, use `TEST_LUARE_LOGGER=1 .venv/bin/python -B -m unittest -v test_bot`.
