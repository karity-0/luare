"""Self-contained workbench assets, also used by standalone HTML reports."""
import io
import json
from html import escape
from pathlib import Path

VERSION = "2.0.0"
APP_TITLE = f"luaRE {VERSION}"
UI = Path(__file__).with_name("ui")


def asset(name: str) -> str:
    return (UI / name).read_text(encoding="utf-8")


def report_page(path: Path, max_bytes: int) -> str:
    with path.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Trace exceeds 16 MiB.")
    rows = []
    for number, line in enumerate(io.StringIO(data.decode("utf-8-sig")), 1):
        if not line.strip():
            continue
        if len(rows) >= 20000:
            raise ValueError("Too many trace events.")
        try:
            row = json.loads(line)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"Invalid JSON at line {number}.") from exc
        if not isinstance(row, dict) or not isinstance(row.get("event"), str):
            raise ValueError(f"Invalid trace event at line {number}.")
        rows.append(row)
    if not rows:
        raise ValueError("Empty trace.")
    for index, row in enumerate(rows):
        if index == len(rows)-1 and row["event"] == "limit" and not row.get("code"):
            continue
        if not isinstance(row.get("code"), str) or type(row.get("line")) is not int:
            raise ValueError(f"Missing code or line in event {index+1}.")
    payload = json.dumps(rows, ensure_ascii=True, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    return ('<!doctype html><meta charset="utf-8"><title>luaRE</title><style>'
            + asset("workspace.css") + asset("report.css") + '</style>'
            + '<body data-view="luau" data-report-only><header id="filebar">'
            + '<strong>luaRE</strong><button id="open">Open file</button><span>'
            + escape(path.name) + '</span></header>' + asset("events.html")
            + '<script type="application/json" id="report-data">' + payload + '</script>'
            + '<script>' + asset("vm_flow.js") + "\n" + asset("trace_ir.js") + "\n" + asset("control.js") + "\n" + asset("execution.js") + "\n" + asset("events.js") + '</script></body>')


def landing_page(message: str = "") -> str:
    return (asset("home.html").replace("@STYLE@", asset("home.css"))
            .replace("@VERSION@", VERSION)
            .replace("@DEMO@", "" if (UI / "telemetry.luau").is_file() else "hidden")
            .replace("@MARK@", asset("mark.svg")).replace("@MESSAGE@", escape(message)))


def loading_page(target: Path) -> str:
    heading = "Opening trace" if target.suffix.lower() in (".jsonl", ".ndjson") else "Analyzing target"
    return ('<!doctype html><meta charset="utf-8"><title>luaRE</title><style>'
            + asset("home.css") + '</style><main class="loading">' + asset("mark.svg")
            + f'<h2>{heading}</h2><div>' + escape(target.name) + '</div><progress></progress></main>')


def enhance_workspace(page: str) -> str:
    return (page.replace("</style>", asset("workspace.css") + "</style>", 1)
            .replace('<body>', '<body data-view="source">', 1)
            .replace('<span id="brand">luaRE</span>', asset("toolbar.html").replace("@MARK@", asset("mark.svg")))
            .replace("<main>", asset("navigator.html") + "<main>", 1)
            .replace("</main>", asset("events.html") + "</main>", 1)
            .replace("</script></body>", "\n" + asset("plugins.js") + "\n" + asset("workspace.js") + "\n" + asset("vm_flow.js") + "\n" + asset("trace_ir.js") + "\n" + asset("control.js") + "\n" + asset("execution.js") + "\n" + asset("events.js") + "\n</script></body>"))
