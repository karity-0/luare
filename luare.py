from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import luau_backend
from workbench import APP_TITLE, UI, landing_page, loading_page, report_page
from lua_flow import LiveDebugger, LiveDebugSession, annotate, build_project, normalize_source, render_html, render_lua


def bundled_lua() -> Path:
    name = "lua.exe" if os.name == "nt" else "lua"
    return Path(__file__).with_name("vendor") / "lua-5.3.6" / "src" / name


class PluginManager:
    """Discover manifest-based plugins and run each one out of process."""

    def __init__(self, root: Path, work_root: Path):
        self.root = root
        self.work_root = work_root
        self.lock = threading.RLock()
        self.plugins = self._discover()
        self.job = {"status": "idle", "plugin_id": None, "result": "", "error": None}
        self._job_number = 0

    def _discover(self) -> dict[str, dict]:
        found = {}
        if not self.root.exists():
            return found
        for manifest_path in sorted(self.root.glob("*/plugin.json")):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                plugin_id = manifest["id"]
                entrypoint = (manifest_path.parent / manifest["entrypoint"]).resolve()
                if not isinstance(plugin_id, str) or not entrypoint.is_file():
                    continue
                manifest = dict(manifest)
                manifest["directory"] = str(manifest_path.parent.resolve())
                manifest["entrypoint_path"] = str(entrypoint)
                found[plugin_id] = manifest
            except (OSError, KeyError, TypeError, json.JSONDecodeError):
                continue
        return found

    def public_state(self) -> dict:
        with self.lock:
            plugins = []
            for manifest in self.plugins.values():
                plugins.append({key: value for key, value in manifest.items() if key not in {"directory", "entrypoint_path"}})
            return {"plugins": plugins, "job": dict(self.job, number=self._job_number)}

    def reset(self) -> None:
        with self.lock:
            self._job_number += 1
            self.job = {"status": "idle", "plugin_id": None, "result": "", "error": None}

    def run(self, plugin_id: str, source: Path, options: dict, snapshot: bytes | None = None) -> None:
        with self.lock:
            if self.job["status"] == "running":
                raise RuntimeError("a plugin is already running")
            manifest = self.plugins.get(plugin_id)
            if manifest is None:
                raise ValueError(f"unknown plugin: {plugin_id}")
            self._job_number += 1
            job_number = self._job_number
            job_dir = self.work_root / str(job_number)
            job_dir.mkdir(parents=True, exist_ok=True)
            if snapshot is not None:
                source = job_dir / ("input.luau" if source.suffix.lower()==".luau" else "input.lua")
                source.write_bytes(snapshot)
            request_path = job_dir / "request.json"
            result_path = job_dir / "result.json"
            request_path.write_text(json.dumps({"source_path": str(source.resolve()), "options": options}, ensure_ascii=False), encoding="utf-8")
            self.job = {"status": "running", "plugin_id": plugin_id, "result": "", "error": None}

        def worker() -> None:
            try:
                completed = subprocess.run(
                    [sys.executable, manifest["entrypoint_path"], str(request_path), str(result_path)],
                    cwd=manifest["directory"], capture_output=True, text=True, timeout=300, check=False,
                )
                if completed.returncode != 0:
                    detail = completed.stderr.strip() or completed.stdout.strip() or f"plugin exited with code {completed.returncode}"
                    raise RuntimeError(detail[-4000:])
                payload = json.loads(result_path.read_text(encoding="utf-8"))
                if payload.get("error"):
                    raise RuntimeError(str(payload["error"]))
                result = payload.get("result", "")
                if not isinstance(result, str):
                    raise RuntimeError("plugin result must be text")
                with self.lock:
                    if self._job_number != job_number:
                        return
                    self.job = {"status": "complete", "plugin_id": plugin_id, "result": result, "error": None, "details": payload.get("details", {}),
                                "source_sha256": hashlib.sha256(snapshot).hexdigest() if snapshot is not None else None,
                                "result_sha256": hashlib.sha256(result.encode()).hexdigest()}
            except Exception as exc:
                with self.lock:
                    if self._job_number != job_number:
                        return
                    self.job = {"status": "error", "plugin_id": plugin_id, "result": "", "error": str(exc)}

        threading.Thread(target=worker, daemon=True).start()


class SandboxLoggerSession:
    """Run-to-completion VM logger with approval stops and an isolated cwd."""

    def __init__(self, target: Path, statements, lua_executable: str, sandbox: Path, mode: str = "semantic", *, snapshot: bytes | None = None):
        self.sandbox = sandbox
        self.mode = mode
        self.debugger = LiveDebugger(
            target,
            statements,
            lua_executable=lua_executable,
            guard=True,
            vm_trace=mode in {"raw", "semantic", "devirtualized"},
            working_directory=sandbox,
            event_history_limit=10000,
            max_events=0,
            logger_profile=mode, snapshot=snapshot, snapshot_directory=sandbox.parent,
        )
        self.lock = threading.RLock()
        self.running = True
        self.current = None
        self.error = None
        self.inputs: list[str] = []
        self.stopped = False
        self.worker = threading.Thread(target=self._advance, daemon=True)
        self.worker.start()

    def _advance(self, command: str | None = None) -> None:
        try:
            event = self.debugger.command(command) if command else self.debugger.read_until_stop()
            if command is None and event.get("paused") and event.get("event") == "line":
                event = self.debugger.command("continue")
            with self.lock:
                if self.stopped:
                    return
                self.current = event
                if event.get("event") == "error":
                    self.error = event.get("message") or "Lua runtime error"
                elif event.get("event") == "process_exit":
                    self.error = f"Lua exited without a final event (code {event.get('exit_code')})"
                self.running = False
        except Exception as exc:
            with self.lock:
                if self.stopped:
                    return
                self.error = str(exc)
                self.running = False

    def decide(self, decision: str, request_id: int) -> None:
        if decision not in {"approve", "deny"}:
            raise ValueError("decision must be approve or deny")
        with self.lock:
            if self.running:
                raise RuntimeError("sandbox logger is running")
            if not self.current or self.current.get("event") != "approval_required":
                raise RuntimeError("no logger approval is pending")
            if int(self.current.get("request_id", -1)) != request_id:
                raise RuntimeError("approval request is no longer current")
            self.running = True
            self.worker = threading.Thread(target=self._advance, args=(f"{decision} {request_id}",), daemon=True)
            self.worker.start()

    def send_input(self, value: str, index: int | None = None) -> None:
        with self.lock:
            if index is not None and index!=len(self.inputs):
                raise RuntimeError("Program input is no longer current")
            if self.running:
                raise RuntimeError("sandbox logger is running")
            if not self.current or self.current.get("event") != "input_request":
                raise RuntimeError("sandbox logger is not waiting for input")
            self.inputs.append(value)
            payload = value.encode("utf-8").hex() or "-"
            self.running = True
            self.worker = threading.Thread(target=self._advance, args=(f"input {payload}",), daemon=True)
            self.worker.start()

    def state(self) -> dict:
        with self.lock:
            events = list(self.debugger.events)
            reconstructed = []
            if self.mode == "decoded":
                for event in self.debugger.artifacts:
                    if event.get("event") == "decoded_chunk" and event.get("source"):
                        reconstructed.append(f"-- stage {event.get('stage_id', '?')} via {event.get('callee', 'load')} ({event.get('chunk_name') or 'anonymous'})\n{event['source']}")
            elif self.mode in {"native","behavior"}:
                reconstructed = [event["behavior_source"] for event in events
                                 if event.get("event") == "behavior" and event.get("behavior_source") and event.get("behavior_kind")!="missing"]
            semantic_ops = {"GETTABUP", "GETTABLE", "SETTABUP", "SETTABLE", "CALL", "TAILCALL", "RETURN", "CLOSURE", "JMP", "EQ", "LT", "LE", "TEST", "TESTSET", "FORLOOP", "TFORLOOP"}
            if self.mode not in {"decoded", "behavior", "native"}:
                previous = None
                for event in events:
                    if event.get("event") == "vm_instruction" and event.get("symbolic_source"):
                        if self.mode != "raw" and event.get("opcode") not in semantic_ops:
                            continue
                        line = event.get("line", "?")
                        rendered = f"-- line {line}\n{event['symbolic_source']}"
                        if self.mode != "raw" and rendered == previous:
                            continue
                        reconstructed.append(rendered)
                        previous = rendered
            status = "stopped" if self.stopped else "running" if self.running else "approval" if self.current and self.current.get("event") == "approval_required" else "input" if self.current and self.current.get("event") == "input_request" else "complete" if self.current and self.current.get("event") == "session_end" else "error" if self.error or (self.current and self.current.get("event") == "error") else "paused"
            public_events = []
            for event in events[-250:]:
                if event.get("event") == "decoded_chunk" and "source" in event:
                    event = dict(event)
                    source = event.pop("source")
                    event["source_preview"] = source[:512]
                    event["source_clipped"] = len(source) > 512
                public_events.append(event)
            return {
                "status": status,
                "running": self.running,
                "current": self.current,
                "events": public_events,
                "reconstructed": "\n".join(reconstructed[-1000:]),
                "sandbox": str(self.sandbox),
                "error": self.error,
                "mode": self.mode,
                "runtime": Path(self.debugger.lua_executable).name,
                "inputs": list(self.inputs),
                "console": list(self.debugger.console),
            }

    def close(self) -> None:
        if self.running:
            self.stop()
        else:
            self.debugger.close()

    def stop(self) -> None:
        with self.lock:
            self.stopped = True
            self.running = False
            self.current = {"event": "session_end", "reason": "stopped"}
        # A running logger has no debugger hook to consume a quit command.
        process = self.debugger.process
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=2)
        self.worker.join(timeout=2)
        self.debugger.close()


class IntegratedApplication:
    """Own one desktop workbench, its temporary outputs, and active debugger."""

    def __init__(self, lua_executable: str = "lua", guard: bool = True, vm_trace: bool = False):
        self.lua_executable = lua_executable
        self.guard = guard
        self.vm_trace = vm_trace
        self.lock = threading.RLock()
        self._temporary = tempfile.TemporaryDirectory(prefix="luare-")
        self.temp_root = Path(self._temporary.name)
        self.plugins = PluginManager(Path(__file__).with_name("plugins"), self.temp_root / "plugin-jobs")
        self.page = landing_page()
        self._snapshot: bytes | None = None
        self._luau_run = None
        self.target: Path | None = None
        self.report_path: Path | None = None
        self.debugger: LiveDebugger | None = None
        self.session: LiveDebugSession | None = None
        self.logger: SandboxLoggerSession | None = None
        self.project_path: Path | None = None
        self._logger_runs = 0
        self._load_number = 0
        self._closed = False

    def load_target(self, target: str | Path, *, request_number: int | None = None) -> Path:
        path = Path(target).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Lua target not found: {path}")
        with self.lock:
            if self._closed:
                raise RuntimeError("Workspace closed")
            if request_number is None:
                self._load_number+=1
                request_number=self._load_number
            elif request_number!=self._load_number:
                raise RuntimeError("Target selection superseded")
        report = path.suffix.lower() in (".jsonl", ".ndjson")
        if report:
            page = report_page(path, luau_backend.MAX_REPORT)
            project_path = source = flow_text = None
        else:
            from analysis_context import normalize
            source_bytes = path.read_bytes()
            source = normalize(source_bytes)
            statements = normalize_source(source)
            metadata = annotate(statements)
            project_path = path.with_suffix(".luare.json")
            existing_project = None
            if project_path.exists():
                try:
                    existing_project = json.loads(project_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    existing_project = None
            project = build_project(path, statements, existing_project)
            page = render_html(statements, metadata, path.name, live_debug=True, source_text=source, app_mode=True, project_data=project, source_bytes=source_bytes)

            flow_text = render_lua(statements)
        digest = hashlib.blake2s(str(path).encode("utf-8"), digest_size=6).hexdigest()
        workspace = self.temp_root / digest
        html_path = workspace / f"{path.stem}.flow.html"
        flow_path = workspace / f"{path.stem}.flow.lua"
        with self.lock:
            if request_number!=self._load_number or self._closed:
                raise RuntimeError("Target selection superseded")
            workspace.mkdir(parents=True, exist_ok=True)
            html_path.write_text(page, encoding="utf-8")
            if flow_text is not None:
                flow_path.write_text(flow_text, encoding="utf-8")
            old_session = self.session
            old_logger = self.logger
            self.target = None if report else path
            self.report_path = path if report else None
            self.debugger = None
            self.session = None
            self.logger = None
            self.project_path = project_path
            self.plugins.reset()
            if self._luau_run:
                self._luau_run[1].set()
            self._snapshot = source.encode("utf-8") if source is not None else None
            self.page = page
        if old_session is not None:
            old_session.close()
        if old_logger is not None:
            old_logger.close()
        return html_path

    def begin_load_target(self, target: str | Path, completed=None) -> None:
        path = Path(target).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Lua target not found: {path}")
        with self.lock:
            if self._closed:
                raise RuntimeError("Workspace closed")
            self._load_number+=1
            request_number=self._load_number
            old_session, old_logger = self.session, self.logger
            self.session = None
            self.debugger = None
            self.logger = None
            self.target = self.report_path = self.project_path = None
            self.plugins.reset()
            if self._luau_run:
                self._luau_run[1].set()
            self._snapshot = None
            self.page = loading_page(path)
        if old_session is not None:
            old_session.close()
        if old_logger is not None:
            old_logger.close()

        def analyze() -> None:
            try:
                self.load_target(path,request_number=request_number)
            except Exception as exc:
                with self.lock:
                    if request_number!=self._load_number or self._closed:
                        return
                    self.target = None
                    self.page = landing_page(str(exc))
            with self.lock:
                current=request_number==self._load_number and not self._closed
            if current and completed is not None:
                completed()

        threading.Thread(target=analyze, daemon=True).start()

    def check_snapshot(self, digest):
        if self._snapshot is None or hashlib.sha256(self._snapshot).hexdigest()!=digest:
            raise RuntimeError("The open file changed. Reload the current workspace.")

    def start_debugger(self) -> None:
        with self.lock:
            if self.target is None:
                raise RuntimeError("open a Lua target first")
            if self.session is not None:
                return
            if self._snapshot is None:
                raise RuntimeError("Wait for static analysis to finish.")
            source = self._snapshot.decode("utf-8")
            statements = normalize_source(source)
            annotate(statements)
            debugger = LiveDebugger(
                self.target, statements, lua_executable=self.lua_executable,
                guard=self.guard, vm_trace=self.vm_trace, max_events=0,
                event_history_limit=20000, snapshot=self._snapshot, snapshot_directory=self.temp_root,
            )
            self.debugger = debugger
            self.session = LiveDebugSession(debugger)

    def start_logger(self, mode: str = "native") -> None:
        if mode not in {"raw", "semantic", "devirtualized", "decoded", "behavior", "native"}:
            raise ValueError("unsupported logger mode")
        with self.lock:
            if self.target is None:
                raise RuntimeError("open a Lua target first")
            if self.logger is not None and self.logger.running:
                raise RuntimeError("sandbox logger is already running")
            runtime = bundled_lua()
            if mode in {"native", "behavior"} and os.name=="nt":
                x86=runtime.with_name("lua-x86.exe")
                if x86.is_file():
                    runtime=x86
            if not runtime.exists():
                raise RuntimeError(f"patched logger runtime is not built: {runtime}")
            if self.logger is not None:
                self.logger.close()
            self._logger_runs += 1
            sandbox = self.temp_root / "sandbox" / str(self._logger_runs)
            sandbox.mkdir(parents=True, exist_ok=True)
            if self._snapshot is None:
                raise RuntimeError("Wait for static analysis to finish.")
            # Native environment events already carry source lines.
            statements = [] if mode in {"native", "behavior"} else normalize_source(self._snapshot.decode("utf-8"))
            if statements:
                annotate(statements)
            self.logger = SandboxLoggerSession(self.target, statements, str(runtime.resolve()), sandbox, mode=mode, snapshot=self._snapshot)
            if mode == "devirtualized":
                self.plugins.run("lua-deobfuscator", self.target, {"number_folding": True, "cff_unflatten": True, "rename": False, "decompile": True},self._snapshot)

    def show_error(self, message: str) -> None:
        with self.lock:
            if self.target is None and self.report_path is None:
                self.page = landing_page(message)

    def save_project(self, project: dict, destination: str | Path | None = None) -> Path:
        with self.lock:
            if self.target is None:
                raise RuntimeError("open a Lua target first")
            path = Path(destination).resolve() if destination else (self.project_path or self.target.with_suffix(".luare.json"))
            project["source"] = str(self.target)
            path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
            self.project_path = path
            return path

    def current_page(self) -> str:
        with self.lock:
            return self.page

    def state(self) -> dict:
        with self.lock:
            session = self.session
        if session is None:
            return {"running": False, "not_started": True, "current": None, "last_pause": None, "error": None, "process_exit": 0, "events": [], "console": [], "stderr": []}
        return session.state()

    def command(self, command: str) -> None:
        with self.lock:
            session = self.session
        if session is None:
            if command == "restart":
                self.start_debugger()
                return
            raise RuntimeError("start the debugger first")
        session.command(command)

    def check_logger_run(self, body: dict) -> None:
        self.check_snapshot(body.get("digest"))
        number=body.get("run")
        if self.logger is None or type(number) is not int or number!=self._logger_runs:
            raise RuntimeError("Logger session changed. Refresh before responding.")

    def logger_state(self) -> dict:
        with self.lock:
            logger = self.logger
            number = self._logger_runs
        if logger is None:
            return {"status": "idle", "running": False, "current": None, "events": [], "reconstructed": "", "sandbox": None, "error": None}
        state = logger.state()
        state["run"]=number
        if logger.mode == "devirtualized":
            plugin_job = self.plugins.public_state()["job"]
            state["devirtualization_status"] = plugin_job.get("status")
            if plugin_job.get("plugin_id") == "lua-deobfuscator" and plugin_job.get("status") == "complete":
                if plugin_job.get("details", {}).get("decompiled"):
                    state["dynamic_result"] = state["reconstructed"]
                    state["static_result"] = plugin_job.get("result")
                    state["reconstructed"] = plugin_job.get("result", state["reconstructed"])
                else:
                    state["devirtualization_status"] = "partial"
            elif plugin_job.get("status") == "error":
                state["devirtualization_error"] = plugin_job.get("error")
        return state

    def logger_decision(self, decision: str, request_id: int) -> None:
        with self.lock:
            logger = self.logger
        if logger is None:
            raise RuntimeError("sandbox logger is not running")
        logger.decide(decision, request_id)

    def logger_input(self, value: str, index: int | None = None) -> None:
        with self.lock:
            logger = self.logger
        if logger is None:
            raise RuntimeError("sandbox logger is not running")
        logger.send_input(value,index)

    def stop_logger(self) -> None:
        with self.lock:
            logger = self.logger
        if logger is not None:
            logger.stop()

    def plugin_state(self) -> dict:
        return self.plugins.public_state()

    def plugin_preview(self, number: int, category: str, key: str) -> str:
        """Build a temporary static workspace without changing the open project."""
        job=self.plugin_state()["job"]
        if job["status"]!="complete" or job["number"]!=number:
            raise ValueError("Analysis result expired")
        details=job.get("details",{})
        if category=="result" and details.get("kind") in ("transformed","pool candidate","VM candidate"):
            source=job["result"]
            key="Result"
        elif category in ("methods","blocks","fragments"):
            source=details.get(category,{}).get(key)
        else:
            raise ValueError("Unsupported preview type")
        if not isinstance(source,str) or not source:
            raise ValueError("No source available")
        if len(source)>1_500_000:
            raise ValueError("Choose a smaller block or function")
        from lua_outline import outline
        statements=outline(source)
        if not statements:
            statements=normalize_source(source)
        else:
            key="AST outline · "+key
        if len(statements)>24000:
            raise ValueError("Choose a smaller block or function")
        meta=annotate(statements)
        return render_html(statements,meta,"Static · "+key,source_text=source,static_preview=True)

    def run_plugin(self, plugin_id: str, options: dict) -> None:
        with self.lock:
            if self.target is None or self._snapshot is None:
                raise RuntimeError("open a Lua target first")
            if not isinstance(options, dict):
                raise ValueError("plugin options must be an object")
            self.plugins.run(plugin_id, self.target, options, self._snapshot)

    def close(self) -> None:
        with self.lock:
            self._closed=True
            self._load_number+=1
            if self._luau_run:
                self._luau_run[1].set()
            self._snapshot=None
            session, self.session = self.session, None
            logger, self.logger = self.logger, None
        if session is not None:
            session.close()
        if logger is not None:
            logger.close()
        self._temporary.cleanup()


def make_app_server(app: IntegratedApplication, host: str = "127.0.0.1", port: int = 0):
    class Handler(http.server.BaseHTTPRequestHandler):
        def send_bytes(self, status: int, payload: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def send_json(self, status: int, value) -> None:
            self.send_bytes(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def local_host(self):
            local = f"{self.server.server_address[0]}:{self.server.server_address[1]}"
            return self.headers.get_all("Host") == [local]

        def do_GET(self):
            if not self.local_host():
                self.send_json(403, {"error": "Expected a local request"})
                return
            try:
                if self.path in ("/", "/index.html"):
                    self.send_bytes(200, app.current_page().encode("utf-8"), "text/html; charset=utf-8")
                elif self.path == "/api/state":
                    self.send_json(200, app.state())
                elif self.path == "/api/logger/state":
                    self.send_json(200, app.logger_state())
                elif self.path == "/api/plugins/state":
                    self.send_json(200, app.plugin_state())
                else:
                    self.send_json(404, {"error": "not found"})
            except Exception as exc:
                try:
                    self.send_json(500, {"error": str(exc)})
                except (BrokenPipeError, ConnectionError):
                    pass

        def do_POST(self):
            # Reject browser requests from other origins before touching the target.
            origin = self.headers.get("Origin")
            local = f"{self.server.server_address[0]}:{self.server.server_address[1]}"
            if (not self.local_host() or (origin and origin != "http://" + local)
                    or self.headers.get_content_type() != "application/json"):
                self.send_json(403, {"error": "Expected a local JSON request"})
                return
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 4096)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if self.path == "/api/command":
                    command = body.get("command", "")
                    if not isinstance(command, str):
                        raise ValueError("command must be a string")
                    with app.lock:
                        app.check_snapshot(body.get("digest"))
                        app.command(command)
                    self.send_json(202, {"accepted": command})
                elif self.path == "/api/logger/start":
                    with app.lock:
                        app.check_snapshot(body.get("digest"))
                        app.start_logger(str(body.get("mode", "native")))
                    self.send_json(202, {"accepted": "logger"})
                elif self.path == "/api/logger/decision":
                    with app.lock:
                        app.check_logger_run(body)
                        app.logger_decision(str(body.get("decision", "")), int(body.get("request_id", -1)))
                    self.send_json(202, {"accepted": body.get("decision")})
                elif self.path == "/api/logger/input":
                    value = body.get("value", "")
                    if not isinstance(value, str):
                        raise ValueError("logger input must be a string")
                    with app.lock:
                        app.check_logger_run(body)
                        app.logger_input(value,int(body.get("index",-1)))
                    self.send_json(202, {"accepted": "input"})
                elif self.path == "/api/logger/stop":
                    with app.lock:
                        app.check_logger_run(body)
                        app.stop_logger()
                    self.send_json(202, {"accepted": "stop"})
                elif self.path == "/api/plugins/preview":
                    page=app.plugin_preview(body.get("number"),body.get("category"),body.get("key"))
                    self.send_bytes(200,page.encode("utf-8"),"text/html; charset=utf-8")
                elif self.path == "/api/plugins/run":
                    app.run_plugin(str(body.get("plugin_id", "")), body.get("options", {}))
                    self.send_json(202, {"accepted": "plugin"})
                else:
                    self.send_json(404, {"error": "not found"})
            except Exception as exc:
                self.send_json(409, {"error": str(exc)})

        def log_message(self, format, *args):
            return

    return http.server.ThreadingHTTPServer((host, port), Handler)


class DesktopApi:
    def __init__(self, app: IntegratedApplication):
        # pywebview recursively exposes public JS-API attributes. Keeping the
        # native Window and application graph public causes it to walk
        # window.native.AccessibilityObject until Python's recursion limit.
        self._app = app
        self._window = None
        self._reload_timer = None
        self._closing = False

    def open_demo(self) -> bool:
        if self._window is None:
            return False
        if not (UI / "telemetry.luau").is_file():
            return False
        path = self._app.temp_root / "telemetry.luau"
        path.write_bytes((UI / path.name).read_bytes())
        self._app.begin_load_target(path, lambda: self._reload(0.05))
        self._window.set_title(f"{APP_TITLE} — {path.name}")
        self._reload(0.05)
        return True

    def luau_progress(self, run_id: str) -> dict | None:
        with self._app.lock:
            active=self._app._luau_run
            if not run_id or not active or active[0]!=run_id:
                return None
            return active[1].progress()

    def stop_luau(self, run_id: str) -> bool:
        with self._app.lock:
            active=self._app._luau_run
            if not run_id or not active or active[0]!=run_id:
                return False
            active[1].set()
            return True

    def luau(self, action: str, digest: str, summary: bool = False, run_id: str = "", isolation: str = "") -> dict:
        with self._app.lock:
            source, path = self._app._snapshot, self._app.target
        if source is None or not path or hashlib.sha256(source).hexdigest() != digest:
            return {"error": "Target changed. Reopen the file."}
        explore=action=="explore"
        if explore:
            if isolation!="isolated-luau":return {"error":"Exploration requires isolated Luau"}
            action="trace"
        if action not in ("check", "trace"):
            return {"error": "Unknown Luau action"}
        guest=isolation=="isolated-guest"
        if guest:
            isolation="isolated-luau"
        if isolation not in ("","isolated-luau","isolated-luau-strict","isolated-53","isolated-53-legacy") or (isolation and action!="trace"):
            return {"error":"Unknown isolated trace request"}
        if not isinstance(run_id,str) or len(run_id)>80:
            return {"error":"Invalid trace identifier."}
        token=(run_id,luau_backend.TraceControl())
        if action=="trace":
            with self._app.lock:
                if self._app._luau_run:
                    return {"error":"A trace is already running."}
                self._app._luau_run=token
        try:
            if action == "trace":
                confirm = getattr(self._window, "create_confirmation_dialog", None)
                if isolation:
                    if not confirm or not confirm("Run isolated trace?",
                            f"Run {path.name} using the Linux seccomp worker ({isolation})? "
                            + ("Explore branches in up to 8 fresh workers with different seeds and scalar input arguments. " if explore else
                               "Reports can include source compiled by loadstring. Button handlers may run in separate simulated input replays. " if isolation in ("isolated-luau","isolated-luau-strict") else
                               "Lua 5.3 with legacy APIs enables guest function environments and limited text-only loadstring. Reports can include loaded source. " if isolation=="isolated-53-legacy" else
                               "If the local variable limit is exceeded, a separate diagnostic copy may be compiled without running it. ")
                            + ("Guest APIs use an in-memory filesystem, offline requests and a 1 ms clock step. " if guest else "")
                            + ("Service fields must be declared or present in the local tree. " if isolation=="isolated-luau-strict" else "")
                            + "File and network access are denied. OS isolation reduces risk but cannot guarantee safety."):
                        return {"error":"Execution cancelled."}
                elif not confirm or not confirm("Run Luau code?",
                        f"Execute the original snapshot of {path.name} in karity-logger? "
                        "This includes scheduled tasks and callbacks triggered by BindableEvent:Fire(), hierarchy, property and attribute changes. "
                        "Only run trusted code. There is no OS sandbox."):
                    return {"error": "Execution cancelled."}
            with self._app.lock:
                if source is not self._app._snapshot:
                    return {"error": "Target changed. Reopen the file."}
            if action=="trace":
                result=(luau_backend.collect_isolated(source,isolation,cancel=token[1],explore=True) if explore else
                        luau_backend.collect_isolated(source,isolation,cancel=token[1],profile={"executor":"executor"},
                                                      replay_tick_us=1000,retain_chunks=True) if guest else
                        luau_backend.collect_isolated(source,isolation,cancel=token[1],retain_chunks=isolation in ('isolated-luau','isolated-luau-strict'),
                                                      diagnose_locals=isolation=='isolated-53') if isolation else
                        luau_backend.collect(source,action,summary=summary,cancel=token[1]))
                with self._app.lock:
                    if source is not self._app._snapshot:
                        return {"error":"Target changed. Trace discarded."}
                return result
            return luau_backend.collect(source, action)
        except subprocess.TimeoutExpired:
            return {"error": "Luau process timed out after 12 seconds."}
        except (OSError, ValueError, RuntimeError) as exc:
            return {"error": str(exc)}

        finally:
            with self._app.lock:
                if self._app._luau_run is token:
                    self._app._luau_run=None

    def save_events(self, rows: list) -> bool:
        if not self._window or not isinstance(rows, list) or not 0 < len(rows) <= 20000:
            return False
        if not all(isinstance(row, dict) and isinstance(row.get("event"), str) for row in rows):
            return False
        data = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n" for row in rows).encode("utf-8")
        if len(data) > luau_backend.MAX_REPORT:
            raise ValueError("Export exceeds 16 MiB.")
        import webview
        selected = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename="trace.jsonl",
                                                   file_types=("Luau events (*.jsonl)",))
        if not selected:
            return False
        path = Path(selected[0] if isinstance(selected, (tuple, list)) else selected)
        if path.suffix.lower() != ".jsonl":
            raise ValueError("Select a .jsonl file.")
        with self._app.lock:
            for current in (self._app.target, self._app.report_path):
                if current and (path.resolve() == current or
                                (path.exists() and current.exists() and path.samefile(current))):
                    raise ValueError("Choose a different file from the open document.")
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                temporary = Path(tmp.name)
            try:
                temporary.write_bytes(data)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return True

    def open_file(self) -> bool:
        if self._window is None:
            return False
        try:
            import webview
            selected = self._window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False, file_types=("Source and traces (*.lua;*.luau;*.jsonl;*.ndjson)", "All files (*.*)"))
            if not selected:
                return False
            path = selected[0] if isinstance(selected, (tuple, list)) else selected
            self._app.begin_load_target(path, lambda: self._reload(0.05))
            self._window.set_title(f"{APP_TITLE} — {Path(path).name}")
            self._reload(0.05)
            return True
        except Exception as exc:
            self._app.show_error(str(exc))
            return False

    def _stop_reloads(self):
        with self._app.lock:
            self._closing = True
            if self._reload_timer:
                self._reload_timer.cancel()
                self._reload_timer = None

    def _reload(self, delay: float) -> None:
        def reload_window():
            with self._app.lock:
                if self._reload_timer is not timer or self._app._closed:
                    return
                self._reload_timer = None
            try:
                self._window.evaluate_js("window.location.reload()")
            except Exception:
                pass

        with self._app.lock:
            if self._closing or self._app._closed:
                return
            if self._reload_timer:
                self._reload_timer.cancel()
            timer = threading.Timer(delay, reload_window)
            timer.daemon = True
            self._reload_timer = timer
            timer.start()

    def save_project(self, save_as: bool = False) -> bool:
        if self._window is None or self._app.target is None:
            return False
        try:
            project = self._window.evaluate_js("project")
            destination = None
            if save_as or self._app.project_path is None:
                import webview
                default_name = (self._app.target.stem + ".luare.json") if self._app.target else "analysis.luare.json"
                selected = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename=default_name, file_types=("luaRE project (*.luare.json)",))
                if not selected:
                    return False
                destination = selected[0] if isinstance(selected, (tuple, list)) else selected
            saved = self._app.save_project(project, destination)
            self._window.set_title(f"{APP_TITLE} — {self._app.target.name} — saved {saved.name}")
            return True
        except Exception:
            return False

    def open_plugins(self) -> bool:
        if self._window is None:
            return False
        try:
            self._window.evaluate_js("switchView('plugins')")
            return True
        except Exception:
            return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="luaRE integrated desktop workbench")
    parser.add_argument("--version", action="version", version=APP_TITLE)
    parser.add_argument("input", nargs="?", type=Path, help="Lua source or JSONL trace to open")
    parser.add_argument("--lua", default="lua", help="Lua interpreter used by the debugger")
    parser.add_argument("--no-guard", action="store_true", help="disable protected-operation approval gates")
    parser.add_argument("--vm-trace", action="store_true", help="enable bundled VM opcode/register tracing")
    args = parser.parse_args(argv)
    if args.vm_trace and args.lua == "lua":
        runtime = bundled_lua()
        if not runtime.exists():
            parser.error(f"bundled runtime is not built: {runtime}")
        args.lua = str(runtime.resolve())
    try:
        import webview
    except ImportError:
        parser.error("pywebview is required for the desktop GUI: python -m pip install pywebview")

    app = IntegratedApplication(args.lua, guard=not args.no_guard, vm_trace=args.vm_trace)
    try:
        if args.input is not None:
            app.load_target(args.input)
    except (OSError, ValueError, RecursionError) as exc:
        app.close()
        parser.error(str(exc))

    server = make_app_server(app)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    host, port = server.server_address[:2]
    api = DesktopApi(app)
    document = app.target or app.report_path
    title = f"{APP_TITLE} — {document.name}" if document else APP_TITLE
    from webview.menu import Menu, MenuAction, MenuSeparator
    menu = [
        Menu("File", [MenuAction("Open...", api.open_file), MenuSeparator(), MenuAction("Save Project", api.save_project), MenuAction("Save Project As...", lambda: api.save_project(True)), MenuSeparator(), MenuAction("Quit", lambda: api._window.destroy())]),
        Menu("Plugins", [MenuAction("Open Plugins", api.open_plugins)]),
    ]
    window = webview.create_window(title, f"http://{host}:{port}/", js_api=api, width=1440, height=900, min_size=(900, 600), menu=menu)
    api._window = window
    window.events.closing += api._stop_reloads
    try:
        webview.start(debug=False)
    finally:
        server.shutdown()
        server.server_close()
        app.close()
        server_thread.join(timeout=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
