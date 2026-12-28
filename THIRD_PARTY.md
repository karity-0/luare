# Third-party notices

The [project license](LICENSE) covers luaRE contributions. Preserve the applicable component notices when distributing sources or builds.

| Component | Source and notice |
| --- | --- |
| Lua 5.3.6 and local runtime changes | [Source notes](vendor/README.luare.md) and [Lua license](logger/licenses/Lua.txt) |
| Luau 0.747 | [Upstream](https://github.com/luau-lang/luau/tree/0.747) and [Luau license](logger/licenses/Luau.txt) |
| Inverse trigonometric coefficients in `logger/spatial.inc` | [AMD AOCL-LibM notice](logger/licenses/AOCL-LibM.txt) |
| Roblox class names and API metadata | [Client Tracker API dump](https://github.com/MaximumADHD/Roblox-Client-Tracker/blob/roblox/API-Dump.json) processed by [generate_api.py](tools/generate_api.py) |

The desktop and bot install their own dependencies. See the [desktop requirements](requirements.txt) and [bot requirements](discord-bot/requirements.txt).
