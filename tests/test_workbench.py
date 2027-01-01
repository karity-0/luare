import hashlib
import json
from pathlib import Path
import tempfile
import shutil
import unittest
from unittest.mock import Mock, patch

import luau_backend
from lua_flow import annotate, build_cfg, build_xrefs, display_cfg, normalize_source, render_html
from luare import DesktopApi, IntegratedApplication, landing_page


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.app = IntegratedApplication()
        self.addCleanup(self.app.close)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        # Windows runners may supply an 8.3 TEMP alias. The loader resolves
        # the path before dispatching work and storing report paths.
        self.path = Path(directory.name).resolve() / "example.luau"
        self.source = b'print("example")'
        self.digest = hashlib.sha256(self.source).hexdigest()
        self.path.write_bytes(self.source)
        self.api = DesktopApi(self.app)
        self.api._window = Mock()

    @patch('luau_backend.collect_isolated',return_value={'exit':0})
    def test_guest_trace_requires_an_explicit_isolated_run(self,collect):
        self.app.load_target(self.path)
        confirm=self.api._window.create_confirmation_dialog
        confirm.return_value=False
        self.assertIn('error',self.api.luau('trace',self.digest,False,'a','isolated-guest'))
        self.assertIn('in-memory',confirm.call_args.args[1])
        confirm.return_value=True
        for action in ('explore','check'):
            self.assertIn('error',self.api.luau(action,self.digest,False,'b','isolated-guest'))
        collect.assert_not_called()
        self.assertEqual(self.api.luau('trace',self.digest,False,'c','isolated-guest')['exit'],0)
        self.assertEqual(collect.call_args.args,(self.source,'isolated-luau'))
        self.assertEqual(collect.call_args.kwargs['profile'],{'executor':'executor'})
        self.assertEqual(collect.call_args.kwargs['replay_tick_us'],1000)
        self.assertTrue(collect.call_args.kwargs['retain_chunks'])
        self.api.luau('trace',self.digest,False,'d','isolated-luau')
        self.assertTrue(collect.call_args.kwargs['retain_chunks'])
        self.assertNotIn('profile',collect.call_args.kwargs)
        self.assertNotIn('replay_tick_us',collect.call_args.kwargs)
        self.assertFalse(collect.call_args.kwargs['diagnose_locals'])
        self.api.luau('trace',self.digest,False,'e','isolated-53')
        self.assertTrue(collect.call_args.kwargs['diagnose_locals'])
        self.assertFalse(collect.call_args.kwargs['retain_chunks'])
        self.assertIn('without running',confirm.call_args.args[1])
        self.api.luau('trace',self.digest,False,'f','isolated-luau-strict')
        self.assertEqual(collect.call_args.args,(self.source,'isolated-luau-strict'))
        self.assertTrue(collect.call_args.kwargs['retain_chunks'])
        self.assertIn('local tree',confirm.call_args.args[1])

    @patch('luau_backend.collect_isolated',return_value={'exit':0})
    def test_legacy_trace_opt_in(self,collect):
        self.app.load_target(self.path)
        confirm=self.api._window.create_confirmation_dialog
        mode='isolated-53-legacy'
        confirm.return_value=False
        self.assertIn('error',self.api.luau('trace',self.digest,False,'a',mode))
        self.assertIn('text-only loadstring',confirm.call_args.args[1])
        confirm.return_value=True
        for action in ('check','explore'):
            self.assertIn('error',self.api.luau(action,self.digest,False,'b',mode))
        collect.assert_not_called()
        self.assertEqual(self.api.luau('trace',self.digest,False,'c',mode)['exit'],0)
        self.assertEqual(collect.call_args.args,(self.source,mode))
        self.assertFalse(collect.call_args.kwargs['diagnose_locals'])
        self.assertFalse(collect.call_args.kwargs['retain_chunks'])

    @patch('luau_backend.capture')
    def test_legacy_worker_requires_profile_confirmation(self,capture):
        root=self.path.parent
        (root/'.build').mkdir()
        (root/'.build/logger53-linux').touch()
        (root/'isolated.py').touch()
        mode='isolated-53-legacy'
        header=dict(event='start',isolation='linux-seccomp-v1',legacy53=True,table_seed=0)
        with patch.object(luau_backend,'LOGGER_ROOT',root):
            for option in ('clean','diagnose_locals','retain_chunks','explore','profile','replay_tick_us','script_path'):
                with self.assertRaises(ValueError):
                    luau_backend.collect_isolated(self.source,mode,**{option:True})
            capture.assert_not_called()
            for change in (dict(legacy53=False),dict(table_seed=True),dict(table_seed=2**32),dict(event='return')):
                capture.return_value=dict(exit=0,events=[{**header,**change}])
                with self.assertRaises(ValueError):
                    luau_backend.collect_isolated(self.source,mode)
            capture.return_value=dict(exit=0,events=[header,dict(event='return')])
            with self.assertRaises(ValueError):
                luau_backend.collect_isolated(self.source,'isolated-53')
            self.assertEqual(capture.call_args.args[0][-2:],['--stdin','--lua53'])
            luau_backend.collect_isolated(self.source,mode)
            self.assertEqual(Path(capture.call_args.args[0][-2]).name,'isolated.py')
            self.assertEqual(capture.call_args.args[0][-1],'--legacy53-stdin')
            self.assertEqual(header['runtime'],'lua53')

    @patch('luau_backend.capture')
    def test_local_limit_diagnostic_preserves_original_failure(self,capture):
        reason="input:201: too many local variables (limit is 200) in main function"
        def failure():
            return {'exit':1,'events':[{'event':'start'},{'event':'error','code':reason}]}
        source=b'local x=1; '*201+b'print(x)'
        header={'event':'start','compile_only':True,'isolation':'linux-seccomp-v1'}
        capture.return_value={'exit':0,'events':[header,{'event':'check','lua53_ir':{'version':1}}]}
        result=failure()
        luau_backend._local_limit_plan(source,result,['python','isolated.py'],None,None)
        self.assertEqual(capture.call_args.args[0],['python','isolated.py','--compile53-stdin'])
        self.assertEqual(result['exit'],1)
        self.assertEqual(len(result['events']),2)
        tail=result['events'][-1]
        self.assertEqual(tail.pop('local_limit_plan')['blocks'],[(201,1)])
        self.assertEqual(result,failure())
        header.pop('compile_only')
        luau_backend._local_limit_plan(source,result,[],None,None)
        self.assertEqual(result,failure())
        capture.reset_mock()
        luau_backend._local_limit_plan(source+b'local f=function() return x end',result,[],None,None)
        capture.assert_not_called()
        self.assertEqual(result,failure())

    def test_debugger_and_logger_use_open_snapshot(self):
        self.app.load_target(self.path)
        self.path.write_text("error('edited after opening')")
        self.app.check_snapshot(self.digest)
        with self.assertRaises(RuntimeError):
            self.app.check_snapshot("stale")
        with patch("luare.LiveDebugger") as debug, patch("luare.LiveDebugSession"):
            self.app.start_debugger()
            self.assertEqual(debug.call_args.kwargs["snapshot"],self.source)
        with patch("luare.SandboxLoggerSession") as logger, patch("luare.bundled_lua",return_value=self.path):
            self.app.start_logger()
            self.assertEqual(logger.call_args.kwargs["snapshot"],self.source)

    @unittest.skipUnless(shutil.which("lua"),"requires Lua")
    def test_snapshot_restart_and_original_line_numbers(self):
        from lua_flow import LiveDebugger
        original=b"#!/usr/bin/lua\nlocal n=2\nprint(n)\n"
        self.path.write_text("error('fixture has changed')")
        stmts=normalize_source(original.decode())
        annotate(stmts)
        engine=LiveDebugger(self.path,stmts,snapshot=original,snapshot_directory=self.app.temp_root,guard=True)
        try:
            for attempt in range(2):
                if attempt:
                    engine.restart()
                event=engine.read_until_stop()
                self.assertEqual(event.get("line"),2,event)
                self.assertEqual(engine.command("continue")["event"],"session_end")
                self.assertIn("2",engine.console)
        finally:
            engine.close()

    def test_late_file_load_cannot_replace_newer_selection(self):
        import threading
        import luare
        old=self.path
        new=old.with_name("new.luau")
        new.write_text("return 99")
        entered=threading.Event()
        resume=threading.Event()
        finished=threading.Event()
        callback=Mock()
        render=luare.render_html
        load=self.app.load_target
        def delayed(stmts,meta,name,**options):
            if name==old.name:
                entered.set()
                resume.wait(4)
            return render(stmts,meta,name,**options)
        def record(*args,**kwargs):
            try:
                return load(*args,**kwargs)
            finally:
                if args[0]==old:
                    finished.set()
        with patch("luare.render_html",side_effect=delayed),patch.object(self.app,"load_target",side_effect=record):
            self.app.begin_load_target(old,completed=callback)
            self.assertTrue(entered.wait(3))
            self.app.load_target(new)
            resume.set()
            self.assertTrue(finished.wait(3))
            self.assertEqual(self.app.target,new.resolve())
            self.assertEqual(self.app._snapshot,b"return 99")
            callback.assert_not_called()

    def test_logger_prompts_bound_to_snapshot_and_run(self):
        self.app.load_target(self.path)
        self.app.logger=Mock()
        self.app.logger.state.return_value={"inputs":[]}
        self.app._logger_runs=2
        self.assertEqual(self.app.logger_state()["run"],2)
        self.app.check_logger_run({"digest":self.digest,"run":2})
        for request in [{"run":1,"digest":self.digest},{"run":2,"digest":"old"},{"digest":self.digest}]:
            with self.assertRaises(RuntimeError):
                self.app.check_logger_run(request)

    def test_reject_repeated_input(self):
        import threading
        from luare import SandboxLoggerSession
        logger=SandboxLoggerSession.__new__(SandboxLoggerSession)
        logger.lock=threading.RLock()
        logger.inputs=["first"]
        logger.current={"event":"input_request"}
        logger.running=False
        with self.assertRaisesRegex(RuntimeError,"no longer current"):
            logger.send_input("first",index=0)
        self.assertEqual(logger.inputs,["first"])

    def test_wrapper_outline(self):
        from lua_outline import outline
        source=("return (function(n) local t={x=function(v) return v end} "
                "for i=1,3 do if i<n then a() elseif n==i then break else b() end end "
                "repeat n=n-1 until n<0 return t end)(...)")
        rows=outline(source)
        annotate(rows)
        self.assertEqual([r.kind for r in rows].count("function"),2)
        self.assertEqual(rows[-1].text,"return closure_1(...)")
        self.assertEqual(rows[-1].calls[0][0],"closure_1")
        cfg=build_cfg(rows)
        self.assertEqual({x["scope"] for x in cfg["nodes"]},{"<main>","closure_1","closure_2"})
        self.assertTrue(any(e["label"]=="false" for e in cfg["edges"]))
        self.assertIsNone(outline("local ="))
        with self.assertRaises(ValueError):
            outline(source,limit=4)

    def test_long_string_balance(self):
        rows=normalize_source("local s=[=[abc(\n\n ) ( xyz]=]\nprint(42)")
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[1].src_line,4)
        self.assertIn("abc(\n\n )",rows[0].text)

    @patch("luau_backend.collect")
    def test_static_result_preview_is_detached(self, collect):
        self.app.load_target(self.path)
        original=self.app.current_page()
        job={"number":4,"status":"complete","result":"local x=1\nprint(x)",
             "details":{"kind":"transformed","blocks":{"D1.1":"return 2"}}}
        with patch.object(self.app,"plugin_state",return_value={"job":job}):
            page=self.app.plugin_preview(4,"result","")
            self.assertIn("const appMode = false",page)
            self.assertIn("const liveDebug = false",page)
            self.assertIn("AST outline · D1.1",self.app.plugin_preview(4,"blocks","D1.1"))
            for args in [(3,"result",""),(4,"views","Passes"),(4,"methods","missing")]:
                with self.assertRaises(ValueError):
                    self.app.plugin_preview(*args)
        self.assertEqual(self.app.current_page(),original)
        self.assertIsNone(self.app.session)
        self.assertIsNone(self.app.logger)
        collect.assert_not_called()

    @patch("luau_backend.collect")
    def test_static_open_and_check_use_snapshot(self, collect):
        self.app.load_target(self.path)
        self.assertIsNone(self.app.session)
        self.assertIsNone(self.app.logger)
        collect.assert_not_called()
        self.path.write_text("error('on disk')")
        self.api.luau("check", self.digest)
        collect.assert_called_once_with(self.source, "check")
        self.api._window.create_confirmation_dialog.assert_not_called()

    @patch("luau_backend.collect")
    def test_exec_requires_matching_target_and_confirmation(self, collect):
        self.app.load_target(self.path)
        self.api._window.create_confirmation_dialog.return_value = False
        self.assertIn("error", self.api.luau("trace", self.digest))
        self.api._window.create_confirmation_dialog.return_value = True
        self.assertIn("error", self.api.luau("trace", "stale"))
        self.assertIn("error", self.api.luau("other", self.digest))
        collect.assert_not_called()
        self.api.luau("trace", self.digest)
        collect.assert_called_once_with(self.source,"trace",summary=False,cancel=collect.call_args.kwargs["cancel"])
        self.assertFalse(collect.call_args.kwargs["cancel"].is_set())

    @patch("luau_backend.collect")
    def test_switch_while_confirming(self, collect):
        self.app.load_target(self.path)

        def switch(*_):
            self.path.write_text("return 42")
            self.app.load_target(self.path)
            return True

        self.api._window.create_confirmation_dialog.side_effect = switch
        self.assertIn("error", self.api.luau("trace", self.digest))
        collect.assert_not_called()

    def test_strings_are_not_symbols_or_calls(self):
        stmts = normalize_source('local x = "ghost(1)"\nprint(x, [=[phantom()]=])')
        annotate(stmts)
        refs = build_xrefs(stmts)
        self.assertEqual({s["name"] for s in refs["symbols"]}, {"x", "print"})
        self.assertEqual(len(refs["strings"]), 2)

    def test_display_graph_only_collapses_structural_markers(self):
        stmts = normalize_source('local function f(x)\nif x then\nreturn 1\nelse\nreturn 2\nend\nend')
        annotate(stmts)
        raw = build_cfg(stmts)
        graph = display_cfg(raw)
        self.assertTrue(any(n["text"] == "else" for n in raw["nodes"]))
        targets = {node["id"]: node["text"] for node in graph["nodes"]}
        self.assertEqual({e["label"]: targets[e["to"]] for e in graph["edges"]
                          if e["label"] in ("true", "false")}, {"true": "return 1", "false": "return 2"})
        self.assertNotIn("end", targets.values())

    def test_report_is_self_contained_and_substitutes_once(self):
        source = 'print("__PROJECT_JSON__ </script>")'
        stmts = normalize_source(source)
        page = render_html(stmts, annotate(stmts), "__SOURCE_ROWS__", source_text=source)
        self.assertIn("<title>__SOURCE_ROWS__</title>", page)
        self.assertIn('id="luau-view"', page)
        self.assertIn('id="finder"', page)
        self.assertEqual(page.count("</script>"), 1)
        self.assertNotIn("<script>alert", landing_page("</div><script>alert()"))

    @unittest.skipUnless(luau_backend.executable().is_file(), "optional native logger")
    def test_luau_version_output(self):
        for summary in (True, False):
            with self.subTest(summary=summary):
                trace = luau_backend.collect(b'print(_VERSION, type(_VERSION))', "trace", summary=summary)
                self.assertEqual(trace["exit"], 0)
                self.assertEqual([e["code"] for e in trace["events"] if e["event"] == "output"],
                                 ['print("Luau", "string")'])

    @unittest.skipUnless(luau_backend.executable().is_file(), "optional native logger")
    def test_native_check_and_trace_with_owned_fixture(self):
        ok = luau_backend.collect(b'error("must not execute")', "check")
        self.assertEqual(ok["exit"], 0)
        self.assertEqual(ok["events"][0]["event"], "check")
        invalid = luau_backend.collect(b"local =", "check")
        custom = luau_backend.collect(b"local =", "check", script_path="Workspace.Folder.Check")
        self.assertIn("Workspace.Folder.Check:1:", custom["events"][0]["code"])
        self.assertIn("Workspace.Script:1:", invalid["events"][0]["code"])
        trace = luau_backend.collect(b'for i=1,3 do print(i) end', "trace")
        self.assertEqual(sum(r["event"] == "output" for r in trace["events"]), 3)
        self.assertTrue(any("target" in r for r in trace["events"]))
        self.assertEqual(trace["events"][0]["source_sha256"],hashlib.sha256(b'for i=1,3 do print(i) end').hexdigest())
        self.assertNotIn("source_sha256",ok["events"][0])

    def test_pending_reload_is_replaced_and_cancelled_on_close(self):
        with patch("luare.threading.Timer", side_effect=[Mock(), Mock()]) as timer:
            self.api._reload(1)
            first = self.api._reload_timer
            self.api._reload(1)
            first.cancel.assert_called_once()
            timer.call_args_list[0].args[1]()
            last = self.api._reload_timer
            self.api._stop_reloads()
            last.cancel.assert_called_once()
            timer.call_args_list[1].args[1]()
            self.api._reload(1)
            self.assertEqual(timer.call_count, 2)
            self.api._window.evaluate_js.assert_not_called()

    def test_report_roundtrip_has_no_runnable_target(self):
        self.app.load_target(self.path)
        rows = [{"event":"output", "code":"한글 </script><img>","line":3}]
        path = self.path.with_suffix(".jsonl")
        self.api._window.create_file_dialog.return_value = [str(path)]
        self.assertTrue(self.api.save_events(rows))
        self.assertIn("한글", path.read_text(encoding="utf8"))
        with patch("luare.normalize_source") as analyze, patch("luau_backend.collect") as collect:
            self.app.load_target(path)
            self.assertIsNone(self.app.target)
            self.assertIsNone(self.app._snapshot)
            self.assertIsNone(self.app.project_path)
            self.assertEqual(self.app.report_path, path)
            self.assertIn("data-report-only", self.app.current_page())
            self.assertNotIn("</script><img>", self.app.current_page())
            self.assertIn("error", self.api.luau("trace", self.digest))
            self.api._window.create_confirmation_dialog.assert_not_called()
            analyze.assert_not_called()
            collect.assert_not_called()
        with self.assertRaises(ValueError):
            self.api.save_events(rows)
        alias = path.with_name("alias.jsonl")
        alias.hardlink_to(path)
        self.api._window.create_file_dialog.return_value = [str(alias)]
        with self.assertRaises(ValueError):
            self.api.save_events(rows)
        self.app.load_target(self.path)
        self.assertIsNone(self.app.report_path)
        self.app.check_snapshot(self.digest)

    def test_report_validation_and_byte_limit(self):
        path = self.path.with_suffix(".ndjson")
        for invalid in ("", "[]", "not json", '{"event":"x"}', '{"event":"x","line":true,"code":"x"}'):
            path.write_text(invalid)
            with self.assertRaises(ValueError):
                self.app.load_target(path)
        path.write_text('{"event":"limit","reason":"한글"}',encoding="utf-8-sig")
        with patch("luau_backend.MAX_REPORT",path.stat().st_size-1), self.assertRaises(ValueError):
            self.app.load_target(path)
        self.app.load_target(path)
        self.assertEqual(self.app.report_path,path)

    def test_export_uses_native_destination(self):
        destination = self.path.with_suffix(".jsonl")
        rows = [{"event": "output", "code": "hello", "line": 2}]
        dialog = self.api._window.create_file_dialog
        dialog.return_value = None
        self.assertFalse(self.api.save_events(rows))
        dialog.return_value = [str(self.path)]
        with self.assertRaises(ValueError):
            self.api.save_events(rows)
        self.assertEqual(self.path.read_bytes(), self.source)
        dialog.return_value = [str(destination)]
        self.assertTrue(self.api.save_events(rows))
        self.assertEqual(json.loads(destination.read_bytes()), rows[0])

    def test_input_limit_before_spawn(self):
        with patch("luau_backend.subprocess.Popen") as run:
            with self.assertRaises(ValueError):
                luau_backend.collect(b"x" * (10 * 1024 * 1024 + 1), "check")
            run.assert_not_called()

    @unittest.skipUnless(luau_backend.os.name=="nt","Windows native launch")
    def test_windows_logger_requires_limits(self):
        with patch("luau_backend.executable",return_value=self.path), \
             patch("luau_backend.capture") as capture:
            with self.assertRaisesRegex(ValueError, "trusted .exe"):
                luau_backend.collect(b"return 42","trace")
            capture.assert_not_called()
        binary=self.path.with_suffix(".exe")
        binary.touch()
        with patch("luau_backend.executable",return_value=binary), \
             patch("luau_backend.capture",return_value={"events":[{"event":"check"}]}) as capture:
            for action in ("check","trace"):
                luau_backend.collect(b"return 42",action)
                self.assertIn("--job-limits",capture.call_args.args[0])

    def test_logger_child_environment(self):
        import os, sys
        stub="""import json, os
print(json.dumps(dict(event="output",line=1,code="test",
    inherited="LUARE_TEST_PRIVATE" in os.environ or "LUARE_LOGGER" in os.environ,
    temp=os.environ.get("TMP"), path=os.environ.get("PATH"))))
print(json.dumps(dict(event="return",line=2,code="done")))"""
        with patch.dict(os.environ, LUARE_TEST_PRIVATE="unused", LUARE_LOGGER="dummy"):
            result=luau_backend.capture([sys.executable,"-c",stub],self.path.parent)
        first=result["events"][0]
        self.assertFalse(first["inherited"])
        self.assertIsNone(first["path"])
        self.assertEqual(Path(first["temp"]),self.path.parent)

    def test_oversized_diagnostics_on_fast_exit(self):
        import sys
        stub="""import sys,json
print(json.dumps(dict(event="check",line=1,code="ok")),flush=True)
sys.stderr.write("x"*1100000)"""
        result=luau_backend.capture([sys.executable,"-c",stub],self.path.parent)
        self.assertEqual(result["events"][-1]["reason"],"output limit")

    def test_trace_progress_during_child_wait(self):
        from concurrent.futures import ThreadPoolExecutor
        import sys, time
        token=luau_backend.TraceControl()
        record=json.dumps(dict(event="output",line=2,code="hello"))
        stub=f"import time; print({record!r},flush=True); print('{{',end='',flush=True); time.sleep(30)"
        with ThreadPoolExecutor(1) as pool:
            run=pool.submit(luau_backend.capture,[sys.executable,"-c",stub],self.path.parent,token,timeout=5)
            try:
                end=time.monotonic()+3
                while time.monotonic()<end and not run.done():
                    progress=token.progress()
                    if progress and progress["rows"]:
                        break
                    time.sleep(.03)
                self.assertFalse(run.done())
                self.assertEqual(progress["rows"],[dict(line=2,code="hello")])
            finally:
                token.set()
            result=run.result(timeout=3)
        self.assertIsNone(token.progress())
        self.assertEqual(result["events"][0]["code"],"hello")
        self.assertEqual(result["events"][-1]["reason"],"user stop")

    def test_native_record_boundaries(self):
        event=dict(event="output",code="한글\u2028value",line=1)
        raw=json.dumps(event,ensure_ascii=False).encode()
        self.assertEqual(luau_backend.parse_records(b" \t"+raw+b"\t\r\n\n"+raw),([event,event],False))
        for invalid in (raw+b",{}",raw+b"x",b"[]",b'{"event":1}',b'{"event":"x"}\xff'):
            with self.assertRaises(ValueError):
                luau_backend.parse_records(invalid)
        rows,overflow=luau_backend.parse_records((b'{"event":"output"}\n'*20000)+b"excess")
        self.assertTrue(overflow)
        self.assertEqual(len(rows),20000)

    def test_progress_parses_only_needed_tail(self):
        token=luau_backend.TraceControl()
        with tempfile.TemporaryFile() as reader:
            for i in range(1500):
                reader.write(json.dumps(dict(event="output",line=i,code=str(i))).encode()+b"\n")
            reader.write(b'{"event":"step","code":"ignored"}\n{"incomplete":')
            reader.flush()
            with patch("luau_backend.json.loads",wraps=json.loads) as decode:
                token.sample(reader,1)
                self.assertEqual(decode.call_count,9)
            self.assertEqual([r["line"] for r in token.progress()["rows"]],list(range(1492,1500)))

    def test_progress_partial_lines_and_bound(self):
        token=luau_backend.TraceControl()
        with tempfile.TemporaryFile() as reader:
            def feed(raw,now):
                reader.seek(0,2)
                reader.write(raw)
                reader.flush()
                token.sample(reader,now)
                return token.progress()
            rows=[json.dumps(dict(event="output",line=i,code="a"*600)) for i in range(12)]
            first=feed(("\n".join(rows)+"\n"+'{"event":"output",').encode(),1)
            self.assertEqual([r["line"] for r in first["rows"]],list(range(4,12)))
            self.assertEqual(len(first["rows"][0]["code"]),321)
            second=feed(b'"code":"tail","line":42}\n',2)
            self.assertEqual(second["rows"][-1],dict(line=42,code="tail"))
            self.assertEqual(second["elapsed_ms"],1000)
            self.assertEqual(first["rows"][-1]["line"],11)

    def test_progress_does_not_change_child_output(self):
        import sys
        token=luau_backend.TraceControl()
        stub="""import time,json
for n in range(3):
    print(json.dumps(dict(event="output",line=n+1,code=str(n))),flush=True)
    time.sleep(.25)
print(json.dumps(dict(event="return",line=4,code="done")))"""
        report=luau_backend.capture([sys.executable,"-c",stub],self.path.parent,token,timeout=5)
        self.assertEqual(report["exit"],0)
        self.assertEqual([r["code"] for r in report["events"]],["0","1","2","done"])
        self.assertTrue(token.progress()["rows"])

    def test_interrupted_trace_uses_only_complete_step_locations(self):
        import sys
        data=[dict(event="step",thread=2,proto=3,pc=i,line=9,code="step") for i in range(25)]
        stub="import sys; print("+repr("\n".join(json.dumps(r) for r in data))+"); print('{',end=''); sys.exit(1)"
        result=luau_backend.capture([sys.executable,"-c",stub],self.path.parent)
        end=result["events"][-1]
        self.assertEqual(end["line"],-1)
        self.assertTrue(end["host"])
        self.assertEqual([r["pc"] for r in end["recent_steps"]],list(range(9,25)))
        self.assertNotIn("before_instruction",end)

    def test_interrupted_trace_keeps_complete_records(self):
        import sys
        record=json.dumps(dict(event="output",line=1,code="hello"))
        stub=f"import time; print({record!r},flush=True); print('{{',end='',flush=True); time.sleep(30)"
        result=luau_backend.capture([sys.executable,"-c",stub],self.path.parent,timeout=1.5)
        self.assertEqual([r["event"] for r in result["events"]],["output","limit"])
        self.assertEqual(result["events"][-1]["reason"],"time limit")
        self.assertEqual(result["exit"],3)
        stub=f"print({record!r}); print('x'*1000)"
        result=luau_backend.capture([sys.executable,"-c",stub],self.path.parent,max_bytes=120)
        self.assertEqual(result["events"][-1]["reason"],"output limit")
        self.assertEqual(result["events"][0]["code"],"hello")

    @patch("luau_backend.collect")
    def test_stop_active_trace_only(self,collect):
        self.app.load_target(self.path)
        self.api._window.create_confirmation_dialog.return_value=True
        def run(source,action,summary,cancel):
            self.assertIsNone(self.api.luau_progress("current"))
            with tempfile.TemporaryFile() as reader:
                cancel.sample(reader,0)
            self.assertIsNone(self.api.luau_progress("earlier"))
            self.assertEqual(self.api.luau_progress("current")["rows"],[])
            self.assertFalse(self.api.stop_luau("earlier"))
            self.assertFalse(cancel.is_set())
            self.assertIn("error",self.api.luau("trace",self.digest,True,"second"))
            self.assertTrue(self.api.stop_luau("current"))
            self.assertIsNone(self.api.luau_progress("current"))
            self.assertTrue(cancel.is_set())
            return {"exit":3,"events":[]}
        collect.side_effect=run
        self.assertEqual(self.api.luau("trace",self.digest,True,"current")["exit"],3)
        self.assertFalse(self.api.stop_luau("current"))
        self.assertIsNone(self.app._luau_run)

    @patch("luau_backend.collect")
    def test_load_cancels_old_trace(self,collect):
        self.app.load_target(self.path)
        self.api._window.create_confirmation_dialog.return_value=True
        def run(source,action,summary,cancel):
            self.app.load_target(self.path)
            self.assertTrue(cancel.is_set())
            return {"exit":0,"events":[]}
        collect.side_effect=run
        self.assertIn("error",self.api.luau("trace",self.digest,True,"first"))

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_error_call_stack_is_preserved_in_both_trace_modes(self):
        src=b"""local function deep()
    print("reached")
    error("intentional")
end
local function wrap()
    deep()
end
wrap()
"""
        frames=[]
        for summary in (True,False):
            result=luau_backend.collect(src,"trace",summary=summary)
            self.assertEqual(result["exit"],1)
            end=result["events"][-1]
            self.assertEqual(end["event"],"error")
            self.assertEqual([f["line"] for f in end["frames"]],[3,6,8])
            self.assertEqual([f.get("name") for f in end["frames"][:2]],["deep","wrap"])
            frames.append(end["frames"])
        self.assertEqual(frames[0],frames[1])

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_blocked_preview_preserves_trace(self):
        src=b"""local code='print("unreachable")' .. string.rep(" ",65536)
local ok=pcall(loadstring,code)
return ok,#code"""
        for summary in (False,True):
            rows=luau_backend.collect(src,"trace",summary=summary)["events"]
            row,=[r for r in rows if r["event"]=="blocked"]
            self.assertEqual(row["source_bytes"],65536+len('print("unreachable")'))
            self.assertEqual(len(row["preview"]),8192)
            self.assertTrue(row["preview"].startswith('print("unreachable")'))
            self.assertFalse(any(r["event"]=="output" for r in rows))
            self.assertEqual(rows[-1]["code"],"return false, "+str(row["source_bytes"]))

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_external_input_links_survive_adapter(self):
        source=b"""local a=game:HttpGet("https://example.invalid/first")
local b=game:HttpGet("https://example.invalid/second")
local ok=pcall(loadstring,a)
return ok"""
        for summary in (False,True):
            events=luau_backend.collect(source,"trace",summary=summary)["events"]
            first,second=[r for r in events if r.get("external")]
            blocked,=[r for r in events if r["event"]=="blocked"]
            self.assertEqual(blocked["inputs"],[first["seq"]])
            self.assertNotIn(second["seq"],blocked["inputs"])
            self.assertEqual([first["operation"],blocked["operation"]],["HttpGet","loadstring"])
            self.assertEqual([first["line"],blocked["line"]],[1,3])
            self.assertEqual(events[-1]["code"],"return false")

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_child_wait_trace(self):
        source=b"""local root=Instance.new("Folder")
root.ChildAdded:Once(function(obj) obj.Name="Panel" end)
task.delay(1,function() Instance.new("Frame",root) end)
local missing=root:WaitForChild("Other",0.25)
local panel=root:WaitForChild("Panel",2)
task.defer(function() panel:Destroy() end)
return missing,root.ChildRemoved:Wait()==panel"""
        for summary in (False,True):
            rows=luau_backend.collect(source,"trace",summary=summary)["events"]
            self.assertEqual(rows[-1]["code"],"return nil, true")
            timeout,match,removed=[r for r in rows if r["event"]=="task_resume"]
            self.assertTrue(timeout["timed_out"])
            self.assertEqual(timeout["virtual_time"],0.25)
            self.assertEqual(match["child_name"],"Panel")
            self.assertEqual(match["parent_id"],timeout["parent_id"])
            self.assertEqual(match["virtual_time"],1)
            self.assertEqual(removed["fire"],next(r["fire"] for r in rows if r.get("change")=="ChildRemoved"))

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_changed_signal_from_writes(self):
        source=b"""local f=Instance.new("Folder")
f:GetPropertyChangedSignal("Name"):Connect(function()
    f:SetAttribute("label", f.Name)
end)
task.defer(function() f.Name="new" end)
return f.AttributeChanged:Wait(), f:GetAttribute("label")"""
        for summary in (False,True):
            rows=luau_backend.collect(source,"trace",summary=summary)["events"]
            changes=[r for r in rows if r.get("action")=="Change"]
            self.assertEqual([r["attribute"] for r in changes],[False,True])
            self.assertEqual(next(r["fire"] for r in rows if r["event"]=="callback_begin"),changes[0]["fire"])
            self.assertEqual(next(r["fire"] for r in rows if r["event"]=="task_resume"),changes[1]["fire"])
            self.assertEqual(rows[-1]["code"],'return "label", "new"')

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_event_wait_delivery_and_suspension(self):
        source=b"""local bus=Instance.new("BindableEvent")
local request=Instance.new("BindableEvent")
request.Event:Connect(function()
    local n=bus.Event:Wait()
    print(n)
end)
request:Fire()
task.defer(function() bus:Fire(99) end)
return bus.Event:Wait()"""
        for summary in (False,True):
            report=luau_backend.collect(source,"trace",summary=summary)
            self.assertEqual(report["exit"],0)
            events=report["events"]
            self.assertEqual(events[-1]["code"],"return 99")
            self.assertEqual([r["code"] for r in events if r["event"]=="output"],["print(99)"])
            child=next(r["callback_thread"] for r in events if r["event"]=="callback_begin")
            fire=[r["fire"] for r in events if r.get("action")=="Fire"][-1]
            self.assertEqual([(r["task_thread"],r["fire"]) for r in events
                              if r["event"]=="task_resume"],[(child,fire),(1,fire)])
            pending=luau_backend.collect(b'local bus=Instance.new("BindableEvent") bus.Event:Wait()',
                                         "trace",summary=summary)
            self.assertEqual(pending["exit"],1)
            self.assertEqual(pending["events"][-1]["event"],"suspended")
            self.assertFalse(any(r["event"] in ("limit","error") for r in pending["events"]))

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_scheduled_callback_lifetimes(self):
        source=b"""local bus = Instance.new("BindableEvent")
local active = {}
bus.Event:Connect(function(i)
    active[i] = coroutine.running()
    task.wait(0.2)
    if i == 2 then error("failed") end
    task.wait(0.1)
    print(i)
end)
for i = 1, 3 do bus:Fire(i) end
task.cancel(active[3])
print("parent")"""
        for summary in (True, False):
            result=luau_backend.collect(source,"trace",summary=summary)
            self.assertEqual(result["exit"],0)
            events=result["events"]
            ids=[r["callback_thread"] for r in events if r["event"]=="callback_begin"]
            self.assertEqual(len(set(ids)),3)
            self.assertEqual([r["callback_thread"] for r in events
                              if r["event"]=="callback_yield" and r.get("waiting")],ids)
            self.assertEqual([r["task_thread"] for r in events if r["event"]=="task_resume"],
                             [ids[0],ids[1],ids[0]])
            self.assertEqual([(r["event"],r["task_thread"]) for r in events
                              if r["event"] in ("task_end","task_cancel","task_error")],
                             [("task_cancel",ids[2]),("task_error",ids[1]),("task_end",ids[0])])
            self.assertEqual([(r["thread"],r["code"]) for r in events if r["event"]=="output"],
                             [(1,'print("parent")'),(ids[0],"print(1)")])

    @unittest.skipUnless(luau_backend.executable().is_file(),"optional native logger")
    def test_explicit_callback_delivery(self):
        source=b"""local bus = Instance.new("BindableEvent")
local total = 0

local function add(value)
    total += value
    print("Total", total)
end

local connection = bus.Event:Connect(add)
bus.Event:Once(function(value)
    print("First", value)
end)

bus:Fire(3)
bus:Fire(5)
connection:Disconnect()
bus:Fire(10)
return total"""
        records=[]
        for summary in (True,False):
            result=luau_backend.collect(source,"trace",summary=summary)
            self.assertEqual(result["exit"],0)
            events=result["events"]
            self.assertEqual(events[-1]["code"],"return 8")
            records.append([r["code"] for r in events if r["event"] not in ("step","call_summary","line_summary","branch_summary")])
            runs=[r for r in events if r["event"]=="callback_begin"]
            output=[r for r in events if r["event"]=="output"]
            self.assertEqual([r["fire"] for r in runs],[1,1,2])
            self.assertEqual([r["callback_thread"] for r in runs],[r["thread"] for r in output])
            self.assertEqual([r["code"] for r in output],['print("Total", 3)','print("First", 3)','print("Total", 8)'])
        self.assertEqual(records[0],records[1])
