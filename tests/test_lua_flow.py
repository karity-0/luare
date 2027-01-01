import tempfile
import unittest
import shutil
import subprocess
import sys
import json
import os
import threading
import time
import urllib.request
from pathlib import Path

from lua_flow import (
    normalize_source, annotate, render_lua, render_html, build_cfg,
    build_xrefs, build_project, collect_trace, LiveDebugger, LiveDebugSession, SymbolicRuntime, make_debug_server,
    classify, highlight_lua,
)
from luare import DesktopApi, IntegratedApplication, bundled_lua, landing_page, make_app_server


class FlowTests(unittest.TestCase):
    def test_control_keywords(self):
        for name in ("breakfast()", "returnValue()", "goto_label()"):
            self.assertEqual(classify(name), "stmt")
        for head in ("break", "return x", "goto label"):
            self.assertEqual(classify(head), "terminal")
        for head in ("if (a\n and b) then", "elseif (a\n or b) then", "while (x\n > 0) do", "for i=1,\n5 do"):
            self.assertEqual(classify(head), head.split()[0])

    def analyze(self, src):
        stmts = normalize_source(src)
        meta = annotate(stmts)
        return stmts, meta, render_lua(stmts)

    def test_integrated_app_landing_page_has_open_action(self):
        page = landing_page()
        self.assertIn('Open Lua target', page)
        self.assertIn('window.pywebview.api.open_file()', page)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_integrated_app_uses_temporary_workspace_and_live_session(self):
        source = 'local value = 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'app_case.lua'
            target.write_text(source, encoding='utf-8')
            app = IntegratedApplication(guard=True)
            server = None
            thread = None
            try:
                html_path = app.load_target(target)
                self.assertTrue(html_path.is_file())
                self.assertTrue(html_path.is_relative_to(app.temp_root))
                page = app.current_page()
                self.assertIn('const appMode = true', page)
                self.assertNotIn('id="app-open"', page)
                self.assertFalse((target.parent / 'app_case.flow.html').exists())
                self.assertEqual(app.state()['events'], [])
                app.command('restart')

                state = {}
                for _ in range(40):
                    state = app.state()
                    if state.get('last_pause'):
                        break
                    time.sleep(0.025)
                self.assertEqual(state['last_pause']['line'], 1)

                server = make_app_server(app)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f'http://127.0.0.1:{server.server_address[1]}'
                served = urllib.request.urlopen(base + '/', timeout=2).read().decode('utf-8')
                self.assertIn('app_case.lua', served)
            finally:
                if server is not None:
                    server.shutdown()
                    server.server_close()
                if thread is not None:
                    thread.join(timeout=2)
                app.close()

    def test_desktop_api_does_not_expose_recursive_native_objects(self):
        app = IntegratedApplication()
        try:
            api = DesktopApi(app)
            self.assertNotIn('app', vars(api))
            self.assertNotIn('window', vars(api))
            self.assertIn('_app', vars(api))
            self.assertIn('_window', vars(api))
        finally:
            app.close()

    def test_integrated_app_background_load_exposes_loading_page(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'background.lua'
            target.write_text('print("ready")\n', encoding='utf-8')
            app = IntegratedApplication()
            gate = threading.Event()
            original_load = app.load_target

            def delayed_load(path,**kwargs):
                gate.wait(timeout=2)
                return original_load(path,**kwargs)

            app.load_target = delayed_load
            try:
                app.begin_load_target(target)
                self.assertIn('Analyzing target', app.current_page())
                gate.set()
                for _ in range(80):
                    if 'const appMode = true' in app.current_page():
                        break
                    time.sleep(0.025)
                self.assertIn('const appMode = true', app.current_page())
            finally:
                gate.set()
                app.close()

    def test_integrated_app_saves_and_reloads_project(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory).resolve() / 'saved.lua'
            target.write_text('local answer = 42\n', encoding='utf-8')
            app = IntegratedApplication()
            try:
                app.load_target(target)
                project = {'version': 1, 'user': {'renames': {'answer': 'result'}}}
                saved = app.save_project(project)
                self.assertEqual(saved, target.with_suffix('.luare.json'))
                app.load_target(target)
                self.assertIn('result', app.current_page())
            finally:
                app.close()

    def test_source_hover_previews_foldable_values(self):
        rendered = highlight_lua(r'local x = 2 + 3 * 4; local a = string.char(104, 105); local b = "\104\105"')
        self.assertIn('class="fold-preview"', rendered)
        self.assertIn('folded: 14', rendered)
        self.assertGreaterEqual(rendered.count('folded: hi'), 2)
        combined = highlight_lua('local s = string.char(104) .. string.char(105)')
        self.assertEqual(combined.count('folded: hi'), 1)

    def test_plugin_manifest_is_discovered(self):
        app = IntegratedApplication()
        try:
            plugins = app.plugin_state()['plugins']
            plugin = next(item for item in plugins if item['id'] == 'lua-deobfuscator')
            self.assertEqual([option['id'] for option in plugin['options']], ['structures', 'constant_arrays', 'dispatch', 'strings', 'number_folding', 'cff_unflatten', 'rename', 'decompile'])
        finally:
            app.close()

    @unittest.skipUnless(bundled_lua().exists(), 'patched Lua runtime is not built')
    def test_sandbox_logger_is_separate_and_reconstructs_execution(self):
        source = 'local path = "do-not-delete.txt"\nlocal ok, err = os.remove(path)\nprint(ok, err)\n'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'logger_case.lua'
            protected = Path(directory) / 'do-not-delete.txt'
            target.write_text(source, encoding='utf-8')
            protected.write_text('keep', encoding='utf-8')
            app = IntegratedApplication()
            try:
                app.load_target(target)
                app.start_logger()
                state = {}
                for _ in range(80):
                    state = app.logger_state()
                    if state.get('status') == 'approval':
                        break
                    time.sleep(0.025)
                self.assertEqual(state['current']['event'], 'approval_required')
                self.assertEqual(state['current']['capability'], 'filesystem.delete')
                self.assertTrue(state['reconstructed'])
                self.assertNotEqual(Path(state['sandbox']), target.parent)
                app.logger_decision('deny', state['current']['request_id'])
                for _ in range(80):
                    state = app.logger_state()
                    if state.get('status') in {'complete', 'error'}:
                        break
                    time.sleep(0.025)
                self.assertEqual(state['status'], 'complete')
                self.assertEqual(protected.read_text(encoding='utf-8'), 'keep')
                self.assertEqual(app.state()['events'], [])
            finally:
                app.close()

    @unittest.skipUnless(bundled_lua().exists(), 'patched Lua runtime is not built')
    def test_sandbox_logger_accepts_program_input_and_resumes(self):
        source = 'local value = io.read()\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'logger_input.lua'
            target.write_text(source, encoding='utf-8')
            app = IntegratedApplication()
            try:
                app.load_target(target)
                app.start_logger()
                state = {}
                for _ in range(80):
                    state = app.logger_state()
                    if state.get('status') == 'input':
                        break
                    time.sleep(0.025)
                self.assertEqual(state['current']['event'], 'input_request')
                app.logger_input('hello 한글')
                for _ in range(80):
                    state = app.logger_state()
                    if state.get('status') in {'complete', 'error'}:
                        break
                    time.sleep(0.025)
                self.assertEqual(state['status'], 'complete')
                self.assertEqual(state['inputs'], ['hello 한글'])
                self.assertIn('hello 한글', state['console'])
            finally:
                app.close()

    @unittest.skipUnless(bundled_lua().exists(), 'patched Lua runtime is not built')
    def test_sandbox_logger_captures_exact_decoded_chunk(self):
        source = 'local fn = load("return 6 * 7", "=decoded-stage")\nprint(fn())\n'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'decoded.lua'
            target.write_text(source, encoding='utf-8')
            app = IntegratedApplication()
            try:
                app.load_target(target)
                app.start_logger('decoded')
                for _ in range(100):
                    state = app.logger_state()
                    if state.get('status') == 'approval':
                        break
                    time.sleep(0.02)
                self.assertEqual(state.get('status'), 'approval', state)
                self.assertEqual(state['current']['callee'], 'load')
                app.logger_decision('approve', state['current']['request_id'])
                for _ in range(100):
                    state = app.logger_state()
                    if state.get('status') in {'complete', 'error'}:
                        break
                    time.sleep(0.02)
                self.assertEqual(state['status'], 'complete')
                self.assertIn('return 6 * 7', state['reconstructed'])
                decoded = [event for event in state['events'] if event.get('event') == 'decoded_chunk']
                self.assertEqual(decoded[0]['chunk_name'], '=decoded-stage')
                self.assertEqual(decoded[0]['parent_stage'], 0)
            finally:
                app.close()

    @unittest.skipUnless(bundled_lua().exists(), 'patched Lua runtime is not built')
    def test_sandbox_logger_reconstructs_environment_behavior_without_vm_events(self):
        source = 'local service = game:GetService("Players")\nservice.Name = "demo"\nprint(service.Name)\n'
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'behavior.lua'
            target.write_text(source, encoding='utf-8')
            app = IntegratedApplication()
            try:
                app.load_target(target)
                app.start_logger('behavior')
                for _ in range(100):
                    state = app.logger_state()
                    if state.get('status') in {'complete', 'error'}:
                        break
                    time.sleep(0.02)
                self.assertEqual(state['status'], 'complete')
                self.assertIn('_ENV["game"]', state['reconstructed'])
                self.assertIn('GetService', state['reconstructed'])
                self.assertFalse(any(event.get('event') == 'vm_instruction' for event in state['events']))
            finally:
                app.close()

    @unittest.skipUnless(bundled_lua().exists(), "patched Lua runtime is not built")
    def test_native_rawset_global_events(self):
        app = IntegratedApplication()
        self.addCleanup(app.close)
        target = app.temp_root / "raw-write.lua"
        target.write_text("""
local set = rawset
local t = set({}, "hidden", 123)
assert(t.hidden == 123)
assert(set(_G,"field",1) == _G and field==1)
set(_ENV,"field",false)
set(_G,"field",nil)
assert(not pcall(set,_G,nil,1))
assert(rawget(_G,"field")==nil)
""", encoding="utf8")
        app.load_target(target)
        app.start_logger()
        app.logger.worker.join(4)
        state = app.logger_state()
        self.assertEqual(state["status"], "complete", state["error"])
        self.assertEqual(state["reconstructed"].splitlines(),
                         ['rawset(_G, "field", 1)', 'rawset(_G, "field", false)', 'rawset(_G, "field", nil)'])

    @unittest.skipUnless(bundled_lua().exists(), "patched Lua runtime is not built")
    def test_logger_invalid_load_does_not_request_approval(self):
        for mode in ("native", "behavior"):
            with self.subTest(mode=mode):
                app = IntegratedApplication()
                try:
                    target = app.temp_root / "invalid_load.lua"
                    target.write_text("""
local called = false
local function reader() called = true end
assert(not pcall(load) and not pcall(load,nil))
assert(not pcall(load,setmetatable({},{__tostring=function() return "return 1" end})))
assert(not pcall(load,reader,{}) and not pcall(load,"",nil,{}))
assert(not called)
print("checked")
""", encoding="utf8")
                    app.load_target(target)
                    app.start_logger(mode)
                    app.logger.worker.join(4)
                    state = app.logger_state()
                    self.assertEqual(state["status"], "complete", state.get("error"))
                    self.assertIn("checked", state["reconstructed"])
                finally:
                    app.close()

    @unittest.skipUnless(bundled_lua().exists(), "patched Lua runtime is not built")
    def test_logger_global_table_and_read_approval(self):
        app = IntegratedApplication()
        self.addCleanup(app.close)
        target = app.temp_root / "globals.lua"
        target.write_text("""
assert(rawget(_G, "_VERSION") == _VERSION)
local t = {}
print(setmetatable({ok=42},{__pairs=function() error("unexpected callback") end}))
assert(rawset(t, "x", 3) == t and rawget(t, "x") == 3)
first = 0
first = 1
assert(rawget(_G,"first") == 1)
assert(rawset(_G,"first",2) == _G and first == 2)
math = nil
assert(rawget(_G,"math") == nil and math == nil)
local seen = {}
for k,v in pairs(_G) do seen[k] = v end
assert(seen.first == 2 and seen.math == nil and seen.print == print)
assert(io.open("unused-test-fixture", "r") == nil)
print("ok")
""", encoding="utf8")
        app.load_target(target)
        for mode in ("native", "behavior"):
            with self.subTest(mode=mode):
                app.start_logger(mode)
                app.logger.worker.join(3)
                state = app.logger_state()
                self.assertEqual(state["status"], "approval", state["error"])
                self.assertIn('_ENV["first"] = 1', state["reconstructed"])
                self.assertIn('print({["ok"] = 42})', state["reconstructed"])
                self.assertEqual(state["current"]["capability"], "filesystem.read")
                app.logger_decision("deny", state["current"]["request_id"])
                app.logger.worker.join(3)
                self.assertEqual(app.logger_state()["status"], "complete")
                self.assertIn('print("ok")', app.logger_state()["reconstructed"])

    @unittest.skipUnless(bundled_lua().exists(), "patched Lua runtime is not built")
    def test_lua53_version_output(self):
        app = IntegratedApplication()
        self.addCleanup(app.close)
        target = app.temp_root / "version.lua"
        target.write_text('print(_VERSION, type(_VERSION))', encoding="utf8")
        app.load_target(target)
        for mode in ("native", "behavior"):
            with self.subTest(mode=mode):
                app.start_logger(mode)
                app.logger.worker.join(4)
                state = app.logger_state()
                self.assertEqual(state["status"], "complete", state["error"])
                self.assertEqual(state["reconstructed"], 'print("Lua 5.3", "string")')

    @unittest.skipUnless(bundled_lua().exists(), "patched Lua runtime is not built")
    def test_native_logger_default_and_stop(self):
        app = IntegratedApplication()
        self.addCleanup(app.close)
        target = app.temp_root / "native.lua"
        target.write_text('assert(absent == nil)\nx = 4\nassert(_G.x == x)\nprint("ok")', encoding="utf8")
        app.load_target(target)
        app.start_logger()
        app.logger.worker.join(4)
        state = app.logger_state()
        self.assertEqual(state["status"], "complete", state["error"])
        self.assertEqual(state["mode"], "native")
        self.assertIn('print("ok")', state["reconstructed"])
        self.assertNotIn("absent", state["reconstructed"])
        kinds = {e.get("behavior_kind") for e in state["events"]}
        self.assertTrue({"global_write", "missing", "output"} <= kinds)
        target.write_text('while true do end', encoding="utf8")
        app.load_target(target)
        app.start_logger()
        time.sleep(0.1)
        self.assertTrue(app.logger.running)
        app.stop_logger()
        self.assertFalse(app.logger.worker.is_alive())
        self.assertEqual(app.logger_state()["status"], "stopped")

    @unittest.skipUnless(bundled_lua().exists(), "patched Lua runtime is not built")
    def test_logger_activity_only_and_vm_records(self):
        import os
        from unittest.mock import patch
        app = IntegratedApplication()
        self.addCleanup(app.close)
        target = app.temp_root / "profile.lua"
        def run(source,mode):
            target.write_text(source,encoding="utf-8")
            app.load_target(target)
            app.start_logger(mode)
            app.logger.worker.join(5)
            state=app.logger_state()
            self.assertEqual(state["status"],"complete",state.get("error"))
            self.assertFalse(any(e["event"] in ("line","call","return") for e in app.logger.debugger.events))
            return state
        with patch.dict(os.environ,LUARE_VM_TRACE="1",LUARE_LOGGER_PROFILE="raw"):
            state=run('print("seen")\nfor i=1,50000 do local x=i end\nprint("seen")\nreturn nil, 3, nil','behavior')
            self.assertEqual(state["reconstructed"],'print("seen")\nprint("seen")\nreturn nil, 3, nil')
            self.assertFalse(any(e["event"]=="vm_instruction" for e in state["events"]))
            state=run('return function() error("must not run") end','behavior')
            self.assertIn("function, not invoked",state["reconstructed"])
            self.assertEqual(run('print(1)','decoded')["reconstructed"],"")
        state=run('print("first")\nlocal x=0/0\nprint(x,1/0,-1/0)','raw')
        ops=[e for e in state["events"] if e["event"]=="vm_instruction"]
        self.assertEqual(ops[0]["pc"],0)
        self.assertEqual(ops[0]["opcode"],"GETTABUP")
        self.assertFalse(any("@@LUARE_VM@@" in text for text in state["console"]))

    def test_inline_if_is_split_and_linked(self):
        stmts, meta, out = self.analyze('if x then foo() else bar() end')
        self.assertEqual([s.kind for s in stmts], ['if', 'stmt', 'else', 'stmt', 'end'])
        self.assertIn('-- branch true -> @0x000002 | false -> @0x000003', out)

    def test_local_function_call_uses_same_symbol_id(self):
        stmts, meta, out = self.analyze('local function foo(x)\n return x\nend\nfoo(1)')
        fid = meta['functions']['foo']
        self.assertIn(f'-- {fid} def foo', out)
        self.assertIn(f'-- {fid} call foo -> @0x000001 | return -> <exit>', out)

    def test_assigned_function_gets_scope_and_runtime_order(self):
        stmts, meta, out = self.analyze('local decode = function(x)\n return x\nend\ndecode(1)')
        self.assertEqual(stmts[0].kind, 'function')
        self.assertIn('decode', meta['functions'])
        self.assertIn('-- @0x000001 [src:1]', out)
        self.assertIn('-- @0x000002 [src:4]', out)
        self.assertIn('-- @0x000003 [src:2]', out)
        page = render_html(stmts, meta, 'x.lua')
        self.assertIn('"scope": "decode"', page)

    def test_function_definition_skips_body_in_runtime_flow(self):
        _, _, out = self.analyze('function foo()\n print("body")\nend\nprint("after")')
        self.assertIn('-- next -> @0x000002', out)
        self.assertIn('-- return -> <caller>\nend', out)

    def test_statement_ids_follow_first_runtime_visit_across_function_call(self):
        _, _, out = self.analyze('a = 1\nfunction b()\n\nend\nc = 3\nb()')
        self.assertIn('-- @0x000001 [src:1]\n-- next -> @0x000002\na = 1', out)
        self.assertIn('-- @0x000002 [src:2]', out)
        self.assertIn('-- @0x000003 [src:5]\n-- next -> @0x000004\nc = 3', out)
        self.assertIn('-- @0x000004 [src:6]', out)
        self.assertIn('-- @0x000005 [src:4]\n-- return -> <caller>\nend', out)

    def test_called_function_body_is_numbered_before_later_top_level_code(self):
        _, _, out = self.analyze('function b()\nwork()\nend\nb()\nafter = true')
        self.assertIn('-- @0x000002 [src:4]', out)
        self.assertIn('-- @0x000003 [src:2]', out)
        self.assertIn('-- @0x000004 [src:3]', out)
        self.assertIn('-- @0x000005 [src:5]', out)

    def test_return_marks_dynamic_caller(self):
        _, _, out = self.analyze('function foo()\n return 1\nend')
        self.assertIn('-- return -> <caller>', out)

    def test_break_targets_after_loop(self):
        _, _, out = self.analyze('while x do\n if y then break end\n x = x - 1\nend\nprint("done")')
        self.assertIn('-- break -> @0x000007', out)

    def test_call_at_if_arm_tail_returns_after_if(self):
        _, _, out = self.analyze('if x then foo() else bar() end\nprint("after")')
        self.assertIn('call foo -> <external> | return -> @0x000006', out)
        self.assertIn('call bar -> <external> | return -> @0x000006', out)

    def test_nested_loop_and_arm_exits(self):
        from lua_flow import build_statement_cfg
        def paths(source):
            st,_,_=self.analyze(source)
            ids={s.sid:s.text for s in st}
            return {(ids[e["from"]],e["label"],ids[e["to"]]) for e in build_statement_cfg(st)["edges"]}
        edges=paths("while a do\nif b then\nf()\nelse\ng()\nend\nend\nz()")
        self.assertIn(("f()","next","while a do"),edges)
        self.assertIn(("g()","next","while a do"),edges)
        self.assertIn(("while a do","false","z()"),edges)
        edges=paths("if a then\nwhile b do\nbreak\nend\nelse\ng()\nend\nz()")
        self.assertIn(("break","break","z()"),edges)
        self.assertIn(("while b do","false","z()"),edges)
        edges=paths("if a then\nf()\nelse\ng()\nend")
        self.assertFalse(any(s=="f()" and k=="next" for s,k,t in edges))
        edges=paths("do\nrepeat\nf()\nuntil a\nend\nz()")
        self.assertIn(("until a","true","z()"),edges)
        self.assertIn(("until a","false","f()"),edges)
        edges=paths("if a then\nelse\ng()\nend\nz()")
        self.assertIn(("if a then","true","z()"),edges)

    def test_call_at_loop_tail_returns_to_loop_header(self):
        _, _, out = self.analyze('while x do\n foo()\nend\nprint("after")')
        self.assertIn('call foo -> <external> | return -> @0x000001', out)

    def test_call_in_condition_resumes_condition_before_branch(self):
        _, _, out = self.analyze('if ready() then foo() end')
        self.assertIn('call ready -> <external> | return -> <resume:@0x000001>', out)

    def test_goto_resolves_label_in_same_scope(self):
        _, meta, out = self.analyze('goto done\nprint("skip")\n::done::\nprint("ok")')
        self.assertIn('-- goto L0x', out)
        self.assertIn('done -> @0x000003', out)
        self.assertIn('-- L0x', out)
        self.assertIn('label done', out)
        self.assertTrue(meta['labels'])

    def test_goto_does_not_cross_function_scope(self):
        _, _, out = self.analyze('::done::\nfunction f()\n goto done\nend')
        self.assertIn('-- goto done -> <label:unresolved>', out)

    def test_and_condition_describes_short_circuit(self):
        _, _, out = self.analyze('if a() and b() then ok() end')
        self.assertIn('cond-step E0x', out)
        self.assertRegex(out, r'\[1\] a\(\) \| true -> E0x[0-9A-F]+ \| false -> <exit>')
        self.assertIn('[2] b() | true -> @0x000002 | false -> <exit>', out)

    def test_or_condition_describes_short_circuit(self):
        _, _, out = self.analyze('while cached or refresh() do break end')
        self.assertRegex(out, r'\[1\] cached \| true -> @0x000002 \| false -> E0x[0-9A-F]+')
        self.assertIn('[2] refresh() | true -> @0x000002 | false -> <exit>', out)

    def test_mixed_and_or_respects_lua_precedence(self):
        _, _, out = self.analyze('if a() and b() or c() then ok() end')
        self.assertRegex(out, r'\[1\] a\(\) \| true -> E0x[0-9A-F]+ \| false -> E0x[0-9A-F]+')
        self.assertRegex(out, r'\[2\] b\(\) \| true -> @0x000002 \| false -> E0x[0-9A-F]+')
        self.assertIn('[3] c() | true -> @0x000002 | false -> <exit>', out)

    def test_while_has_back_edge(self):
        stmts, meta, out = self.analyze('while x > 0 do\nx=x-1\nend')
        self.assertIn('-- loop -> @0x000001', out)

    def test_semicolon_split_respects_call_args(self):
        stmts, _, _ = self.analyze('foo("a;b"); bar()')
        self.assertEqual(len(stmts), 2)

    def test_call_stack_keeps_groups_strings_and_unclosed_calls(self):
        from lua_flow import extract_call_sites
        text = 'f((g(")")), [=[fake()]=], ((h())), k(m()'
        sites = extract_call_sites(text)
        self.assertEqual([x["name"] for x in sites], list("fghkm"))
        self.assertEqual([x["name"] for x in sites[0]["children"]], list("ghk"))
        self.assertIs(sites[-1]["parent"], sites[-2])
        self.assertEqual(sites[-2]["end"], len(text)-1)
        self.assertEqual(text[sites[1]["start"]:sites[1]["end"]+1], 'g(")")')
        sites = extract_call_sites("f(" + ",".join(["g()"]*4000) + ")")
        self.assertEqual(len(sites[0]["children"]), 4000)
        annotate(normalize_source("f("*1300 + ")"*1300))

    def test_nested_calls_are_emitted_as_eval_dependencies(self):
        _, meta, out = self.analyze('result = foo(bar(), baz(qux()))')
        self.assertIn('eval-call A0x', out)
        self.assertIn('bar -> <external> | return -> <eval:A0x', out)
        self.assertIn('qux -> <external> | return -> <eval:A0x', out)
        self.assertIn('baz waits <- [A0x', out)
        self.assertIn('foo waits <- [A0x', out)
        self.assertIn('sibling-order:unspecified', out)
        self.assertEqual(len(meta['call_sites'][0]), 4)

    def test_duplicate_calls_keep_distinct_eval_sites(self):
        _, meta, out = self.analyze('foo(bar(), bar())')
        sites = meta['call_sites'][0]
        bars = [site for site in sites if site['name'] == 'bar']
        self.assertEqual(len(bars), 2)
        self.assertNotEqual(bars[0]['eid'], bars[1]['eid'])
        self.assertIn('sibling-order:unspecified', out)

    def test_html_contains_jump_logic(self):
        stmts, meta, _ = self.analyze('function foo()\nend\nfoo()')
        page = render_html(stmts, meta, 'x.lua')
        self.assertIn('Backspace', page)
        self.assertIn('symbolMap', page)
        self.assertIn('class="jump jump-', page)

    def test_html_visually_separates_code_and_typed_annotations(self):
        stmts, meta, _ = self.analyze('if ready() then return "yes" end')
        page = render_html(stmts, meta, 'x.lua')
        self.assertIn('class="statement-unit kind-if"', page)
        self.assertIn('annotation annotation-anchor', page)
        self.assertIn('annotation annotation-branch', page)
        self.assertIn('annotation annotation-symbol', page)
        self.assertIn('<span class="tok-keyword">if</span>', page)
        self.assertIn('<span class="tok-string">&quot;yes&quot;</span>', page)

        statement = page[page.index('class="statement-unit kind-if"'):]
        self.assertLess(statement.index('annotation-anchor'), statement.index('class="line code"'))
        self.assertLess(statement.index('class="line code"'), statement.index('annotation-branch'))

    def test_html_has_source_execution_flow_and_graph_views(self):
        stmts, meta, _ = self.analyze('a = 1\nfunction b()\nend\nc = 3\nb()')
        page = render_html(stmts, meta, 'x.lua')
        self.assertIn('data-view="source"', page)
        self.assertIn('data-view="flow"', page)
        self.assertIn('data-view="graph"', page)
        self.assertIn('id="graph-world"', page)
        self.assertIn('id="graph-prev"', page)
        self.assertIn('id="graph-next"', page)
        self.assertIn('pageSize:36', page)
        self.assertIn("viewport.addEventListener('wheel'", page)
        self.assertIn("element.addEventListener('pointerdown',startNodeDrag)", page)

        flow = page[page.index('id="flow-view"'):page.index('id="graph-view"')]
        ordered_ids = [f'id="flow-stmt-0x{number:06X}"' for number in range(1, 6)]
        positions = [flow.index(anchor) for anchor in ordered_ids]
        self.assertEqual(positions, sorted(positions))

    def test_graph_data_contains_function_scopes_and_call_edges(self):
        stmts, meta, _ = self.analyze('function b()\nwork()\nend\nb()')
        page = render_html(stmts, meta, 'x.lua')
        self.assertIn('"scope": "b"', page)
        self.assertIn('"scope": "\\u003Cmain\\u003E"', page)
        self.assertIn('"label": "call b"', page)

    def test_graph_coalesces_straight_line_statements_into_basic_blocks(self):
        stmts, _, _ = self.analyze('a = 1\nb = 2\nc = 3')
        cfg = build_cfg(stmts)
        self.assertEqual(len(cfg['nodes']), 1)
        self.assertEqual(cfg['nodes'][0]['statements'], ['0x000001', '0x000002', '0x000003'])
        self.assertEqual(cfg['nodes'][0]['text'], 'a = 1\nb = 2\nc = 3')

    def test_xrefs_index_definitions_reads_writes_calls_and_strings(self):
        stmts, _, _ = self.analyze('local value = "seed"\nvalue = value .. "!"\nprint(value)')
        xrefs = build_xrefs(stmts)
        value = next(item for item in xrefs['symbols'] if item['name'] == 'value')
        self.assertEqual(value['definitions'], ['0x000001'])
        self.assertEqual(value['writes'], ['0x000001', '0x000002'])
        self.assertEqual(value['reads'], ['0x000002', '0x000003'])
        printer = next(item for item in xrefs['symbols'] if item['name'] == 'print')
        self.assertEqual(printer['calls'], ['0x000003'])
        self.assertEqual([item['value'] for item in xrefs['strings']], ['"!"', '"seed"'])

    def test_html_has_searchable_analysis_xref_view(self):
        stmts, meta, _ = self.analyze('local value = 1\nprint(value)')
        page = render_html(stmts, meta, 'x.lua')
        self.assertIn('data-view="analysis"', page)
        self.assertIn('id="analysis-search"', page)
        self.assertIn('const xrefData = {', page)
        self.assertIn('function renderAnalysisDetail(item)', page)

    def test_project_refresh_preserves_user_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'project_case.lua'
            path.write_text('local value = 1\nprint(value)\n', encoding='utf-8')
            stmts = normalize_source(path.read_text(encoding='utf-8'))
            annotate(stmts)
            existing = {'user': {'renames': {'value': 'decodedValue'}, 'bookmarks': ['0x000002']}}
            project = build_project(path, stmts, existing)
        self.assertEqual(project['user']['renames']['value'], 'decodedValue')
        self.assertEqual(project['user']['bookmarks'], ['0x000002'])
        self.assertTrue(project['source_hash'])
        self.assertTrue(project['analysis']['xrefs']['symbols'])

    def test_cli_project_writes_luare_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'database.lua'
            path.write_text('local value = 1\nprint(value)\n', encoding='utf-8')
            result = subprocess.run(
                [sys.executable, str((Path(__file__).resolve().parents[1] / 'lua_flow.py')), str(path), '--project'],
                capture_output=True, text=True, encoding='utf-8', errors='replace', check=False,
            )
            project_path = path.with_name('database.luare.json')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(project_path.exists())
            project = json.loads(project_path.read_text(encoding='utf-8'))
            self.assertEqual(project['version'], 1)
            self.assertIn('xrefs', project['analysis'])

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_runtime_trace_maps_lines_and_captures_locals(self):
        source = 'local function add(a, b)\n local total = a + b\n return total\nend\nlocal answer = add(2, 3)\nprint(answer)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trace_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            trace = collect_trace(path, stmts, timeout=5, max_events=500)

        self.assertEqual(trace['exit_code'], 0)
        self.assertFalse(trace['timed_out'])
        self.assertIn('5', trace['console'])
        line_events = [event for event in trace['events'] if event['event'] == 'line']
        self.assertTrue(any(event.get('sid') for event in line_events))
        answer_event = next(event for event in line_events if event.get('line') == 6)
        answer_local = next(item for item in answer_event['locals'] if item['name'] == 'answer')
        self.assertEqual(answer_local['value']['value'], 5)

    def test_html_embeds_debug_trace_timeline_and_inspectors(self):
        stmts, meta, _ = self.analyze('local answer = 5\nprint(answer)')
        trace = {
            'exit_code': 0,
            'events': [{
                'seq': 1,
                'event': 'line',
                'line': 2,
                'sid': '0x000002',
                'statements': ['0x000002'],
                'locals': [{'name': 'answer', 'value': {'type': 'number', 'value': 5}}],
                'upvalues': [],
                'stack': [{'name': '<chunk>', 'line': 2}],
            }],
            'console': ['5'],
            'stderr': [],
        }
        page = render_html(stmts, meta, 'x.lua', trace)
        self.assertIn('data-view="debug"', page)
        self.assertIn('id="trace-events"', page)
        self.assertIn('id="debug-source"', page)
        self.assertIn('id="debug-inspector"', page)
        self.assertIn('const traceData = {', page)
        self.assertIn('"answer"', page)
        self.assertIn('function selectTrace(index)', page)
        self.assertIn('Run to Cursor F4', page)
        self.assertIn("event.key==='F7'", page)
        self.assertIn('Current Locals · editable', page)
        self.assertIn('trace.liveSnapshot=state.last_pause', page)
        self.assertIn('Restart F2', page)
        self.assertIn("event.key==='F2'", page)

    def test_html_patch_workspace_embeds_exact_source_and_downloads_copy(self):
        source = '-- keep blank lines\n\nlocal value = "</script>"\n'
        stmts, meta, _ = self.analyze(source)
        page = render_html(stmts, meta, 'sample.lua', source_text=source)
        self.assertIn('data-view="patch"', page)
        self.assertIn('id="patch-draft"', page)
        self.assertIn('Save .patched.lua', page)
        self.assertIn('function applyPatchPreview()', page)
        self.assertIn('Source/Flow/Graph preview updated', page)
        self.assertIn("+'.patched.lua'", page)
        self.assertIn('\\u003C/script\\u003E', page)
        self.assertNotIn('const originalSource = "-- keep blank lines\\n\\nlocal value = "</script>', page)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_cli_trace_writes_json_and_embeds_debug_view(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cli_trace.lua'
            path.write_text('local value = 7\nprint(value)\n', encoding='utf-8')
            result = subprocess.run(
                [
                    sys.executable,
                    str((Path(__file__).resolve().parents[1] / 'lua_flow.py')),
                    str(path),
                    '--trace',
                    '--html',
                    '--trace-timeout', '5',
                    '--max-events', '500',
                ],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                check=False,
            )
            trace_path = path.with_name('cli_trace.trace.json')
            html_path = path.with_name('cli_trace.flow.html')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(trace_path.exists())
            self.assertIn('"event": "line"', trace_path.read_text(encoding='utf-8'))
            self.assertIn('Debug Trace', html_path.read_text(encoding='utf-8'))

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_steps_and_continues_target(self):
        source = 'local value = 1\nvalue = value + 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'live_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, max_events=500) as debugger:
                first = debugger.read_until_stop()
                self.assertTrue(first['paused'])
                self.assertEqual(first['line'], 1)
                second = debugger.command('step')
                self.assertTrue(second['paused'])
                self.assertEqual(second['line'], 2)
                value = next(item for item in second['locals'] if item['name'] == 'value')
                self.assertEqual(value['value']['value'], 1)
                end = debugger.command('continue')
                self.assertEqual(end['event'], 'session_end')
                self.assertIn('2', debugger.console)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_honors_breakpoints(self):
        source = 'local value = 1\nvalue = value + 1\nvalue = value + 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'break_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, max_events=500) as debugger:
                first = debugger.read_until_stop()
                self.assertEqual(first['line'], 1)
                acknowledgement = debugger.command('break 4')
                self.assertEqual(acknowledgement['event'], 'breakpoint_set')
                stopped = debugger.command('continue')
                self.assertTrue(stopped['paused'])
                self.assertEqual(stopped['line'], 4)
                end = debugger.command('continue')
                self.assertEqual(end['event'], 'session_end')
                self.assertIn('3', debugger.console)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_runs_to_cursor_once(self):
        source = 'local value = 1\nvalue = value + 1\nvalue = value + 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'runto_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, max_events=500) as debugger:
                first = debugger.read_until_stop()
                self.assertEqual(first['line'], 1)
                stopped = debugger.command('runto 3')
                self.assertTrue(stopped['paused'])
                self.assertEqual(stopped['line'], 3)
                end = debugger.command('continue')
                self.assertEqual(end['event'], 'session_end')

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_restarts_after_exit(self):
        source = 'local value = 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'restart_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, max_events=500) as debugger:
                first = debugger.read_until_stop()
                self.assertEqual(first['line'], 1)
                self.assertEqual(debugger.command('continue')['event'], 'session_end')
                debugger.restart()
                restarted = debugger.read_until_stop()
                self.assertTrue(restarted['paused'])
                self.assertEqual(restarted['line'], 1)
                debugger.command('continue')

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_session_restart_restores_breakpoints(self):
        source = 'local value = 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'restart_break_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            session = LiveDebugSession(LiveDebugger(path, stmts, max_events=500))

            def wait_stopped():
                state = {}
                for _ in range(100):
                    state = session.state()
                    if not state['running']:
                        return state
                    time.sleep(0.01)
                self.fail('live session did not stop')

            try:
                self.assertEqual(wait_stopped()['last_pause']['line'], 1)
                session.command('break 2')
                wait_stopped()
                session.command('continue')
                self.assertEqual(wait_stopped()['last_pause']['line'], 2)
                session.command('continue')
                self.assertEqual(wait_stopped()['current']['event'], 'session_end')
                session.command('restart')
                self.assertEqual(wait_stopped()['last_pause']['line'], 1)
                session.command('continue')
                self.assertEqual(wait_stopped()['last_pause']['line'], 2)
            finally:
                session.close()

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_hides_and_protects_its_hook(self):
        source = 'assert(debug.gethook() == nil, "hook detected")\ndebug.sethook()\nlocal value = 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'anti_hook_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, max_events=500) as debugger:
                first = debugger.read_until_stop()
                self.assertEqual(first['line'], 1)
                end = debugger.command('continue')
                self.assertEqual(end['event'], 'session_end')
                self.assertIn('1', debugger.console)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_changes_a_paused_local(self):
        source = 'local value = 1\nvalue = value + 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'setlocal_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, max_events=500) as debugger:
                debugger.read_until_stop()
                paused = debugger.command('step')
                value = next(item for item in paused['locals'] if item['name'] == 'value')
                changed = debugger.command(f"setlocal {value['index']} lua 3430")
                self.assertEqual(changed['event'], 'value_set')
                updated = next(item for item in changed['locals'] if item['name'] == 'value')
                self.assertEqual(updated['value']['value'], 40)
                end = debugger.command('continue')
                self.assertEqual(end['event'], 'session_end')
                self.assertIn('41', debugger.console)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_supplies_program_input(self):
        source = 'io.write("input your name: ")\nio.flush()\nlocal name = io.read("l")\nprint("hello " .. name)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, max_events=500) as debugger:
                debugger.read_until_stop()
                waiting = debugger.command('continue')
                self.assertEqual(waiting['event'], 'input_request')
                end = debugger.command('input 416C696365')
                self.assertEqual(end['event'], 'session_end')
                self.assertIn('input your name: ', debugger.console)
                self.assertIn('hello Alice', debugger.console)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debugger_step_over_and_step_out(self):
        source = 'local function bump(value)\n local result = value + 1\n return result\nend\nlocal answer = bump(1)\nprint(answer)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'depth_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)

            with LiveDebugger(path, stmts, max_events=500) as debugger:
                debugger.read_until_stop()
                call_line = debugger.command('step')
                self.assertEqual(call_line['line'], 5)
                after_call = debugger.command('over')
                self.assertEqual(after_call['line'], 6)
                debugger.command('continue')

            with LiveDebugger(path, stmts, max_events=500) as debugger:
                debugger.read_until_stop()
                debugger.command('step')
                inside = debugger.command('step')
                self.assertEqual(inside['line'], 2)
                after_return = debugger.command('out')
                self.assertEqual(after_return['line'], 6)
                debugger.command('continue')

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_live_debug_http_bridge_serves_state_and_commands(self):
        source = 'local value = 1\nvalue = value + 1\nprint(value)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'web_case.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            meta = annotate(stmts)
            debugger = LiveDebugger(path, stmts, max_events=500)
            session = LiveDebugSession(debugger)
            page = render_html(stmts, meta, 'web_case.lua', live_debug=True)
            self.assertIn("if (liveDebug && !appMode) switchView('debug')", page)
            server = make_debug_server(page, session, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                self.assertIn('const liveDebug = true', urllib.request.urlopen(base + '/', timeout=2).read().decode('utf-8'))
                state = {}
                for _ in range(40):
                    state = json.loads(urllib.request.urlopen(base + '/api/state', timeout=2).read())
                    if state.get('last_pause'):
                        break
                    time.sleep(0.025)
                self.assertEqual(state['last_pause']['line'], 1)

                request = urllib.request.Request(
                    base + '/api/command',
                    data=json.dumps({'command': 'step'}).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                self.assertEqual(urllib.request.urlopen(request, timeout=2).status, 202)
                for _ in range(40):
                    state = json.loads(urllib.request.urlopen(base + '/api/state', timeout=2).read())
                    if state.get('last_pause', {}).get('line') == 2:
                        break
                    time.sleep(0.025)
                self.assertEqual(state['last_pause']['line'], 2)
            finally:
                server.shutdown()
                server.server_close()
                session.close()
                thread.join(timeout=2)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter is not installed')
    def test_guard_suspends_and_resumes_dangerous_operation(self):
        source = (
            'local file, err = io.open("created.txt", "w")\n'
            'if file then file:write("approved"); file:close() end\n'
            'print(err or "wrote")\n'
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'guard_case.lua'
            output = Path(directory) / 'created.txt'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)

            with LiveDebugger(path, stmts, max_events=500, guard=True) as debugger:
                debugger.read_until_stop()
                request = debugger.command('continue')
                self.assertEqual(request['event'], 'approval_required')
                self.assertEqual(request['capability'], 'filesystem.write')
                self.assertIn('io.open("created.txt", "w")', request['pseudo_source'])
                end = debugger.command(f"deny {request['request_id']}")
                self.assertEqual(end['event'], 'session_end')
                self.assertFalse(output.exists())

            with LiveDebugger(path, stmts, max_events=500, guard=True) as debugger:
                debugger.read_until_stop()
                request = debugger.command('continue')
                end = debugger.command(f"approve {request['request_id']}")
                self.assertEqual(end['event'], 'session_end')
                self.assertEqual(output.read_text(encoding='utf-8'), 'approved')

    def test_guard_approval_ui_is_rendered(self):
        stmts = normalize_source('os.remove("x")\n')
        meta = annotate(stmts)
        page = render_html(stmts, meta, 'guard.lua', live_debug=True)
        self.assertIn('Approval required', page)
        self.assertIn("sendLiveCommand('approve '+event.request_id)", page)
        self.assertIn("sendLiveCommand('deny '+event.request_id)", page)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is not installed')
    def test_generated_app_javascript_is_parseable(self):
        source = 'local value = 1\nprint(value)\n'
        stmts = normalize_source(source)
        meta = annotate(stmts)
        page = render_html(stmts, meta, 'syntax.lua', live_debug=True, source_text=source, app_mode=True)
        script = page[page.rfind('<script>') + len('<script>'):page.rfind('</script>')]
        completed = subprocess.run(
            ['node', '-e', "new Function(require('fs').readFileSync(0,'utf8'))"],
            input=script,
            text=True,
            encoding='utf-8',
            capture_output=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_patched_vm_observer_is_wired_into_dispatch(self):
        source_root = Path(__file__).resolve().parents[1] / 'vendor' / 'lua-5.3.6' / 'src'
        observer = (source_root / 'luare_vm.c').read_text(encoding='utf-8')
        dispatch = (source_root / 'lvm.c').read_text(encoding='utf-8')
        self.assertIn('@@LUARE_VM@@', observer)
        self.assertIn('luare_vm_observe(L, ci, cl, base, i);', dispatch)
        self.assertLess(dispatch.index('luare_vm_observe(L, ci, cl, base, i);'), dispatch.index('vmdispatch (GET_OPCODE(i))'))

    def test_symbolic_runtime_recovers_shadow_register_expression(self):
        symbolic = SymbolicRuntime()
        common = {'event': 'vm_instruction', 'frame': 'f', 'registers': {}}
        symbolic.enrich({**common, 'pc': 0, 'opcode': 'LOADK', 'constant': '/tmp', 'operands': {'A': 0, 'B': 0, 'C': 0}})
        symbolic.enrich({**common, 'pc': 1, 'opcode': 'LOADK', 'constant': '/cache', 'operands': {'A': 1, 'B': 0, 'C': 0}})
        event = symbolic.enrich({**common, 'pc': 2, 'opcode': 'CONCAT', 'operands': {'A': 2, 'B': 0, 'C': 1}})
        self.assertEqual(event['symbolic_source'], 'R2 := "/tmp" .. "/cache"')

    def test_symbolic_runtime_bounds_expression_growth(self):
        symbolic = SymbolicRuntime()
        event = symbolic.enrich({
            'event': 'vm_instruction', 'frame': 'f', 'pc': 0, 'opcode': 'LOADK',
            'constant': 'x' * 10000, 'registers': {},
            'operands': {'A': 0, 'B': 0, 'C': 0},
        })
        self.assertLessEqual(len(event['symbolic_source']), SymbolicRuntime.MAX_EXPRESSION + 6)
        self.assertIn('<truncated>', event['symbolic_source'])

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / 'vendor' / 'lua-5.3.6' / 'src' / ('lua.exe' if sys.platform == 'win32' else 'lua')).exists(), 'patched Lua runtime is not built')
    def test_patched_vm_emits_parseable_instruction_events(self):
        executable = Path(__file__).resolve().parents[1] / 'vendor' / 'lua-5.3.6' / 'src' / ('lua.exe' if sys.platform == 'win32' else 'lua')
        env = dict(os.environ, LUARE_VM_TRACE='1')
        completed = subprocess.run([str(executable), '-e', 'local x=2+3; print(x)'], capture_output=True, text=True, env=env, check=True)
        events = [json.loads(line[len('@@LUARE_VM@@'):]) for line in completed.stderr.splitlines() if line.startswith('@@LUARE_VM@@')]
        self.assertTrue(events)
        self.assertEqual(events[0]['event'], 'vm_instruction')
        self.assertIn('pseudo_source', events[0])
        self.assertIn('registers', events[0])

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / 'vendor' / 'lua-5.3.6' / 'src' / ('lua.exe' if sys.platform == 'win32' else 'lua')).exists(), 'patched Lua runtime is not built')
    def test_live_debugger_combines_vm_symbolics_and_approval_gate(self):
        executable = Path(__file__).resolve().parents[1] / 'vendor' / 'lua-5.3.6' / 'src' / ('lua.exe' if sys.platform == 'win32' else 'lua')
        source = 'local path = "missing.txt"\nlocal ok, err = os.remove(path)\nprint(ok, err)\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'combined.lua'
            path.write_text(source, encoding='utf-8')
            stmts = normalize_source(source)
            annotate(stmts)
            with LiveDebugger(path, stmts, lua_executable=str(executable), guard=True, vm_trace=True, max_events=500) as debugger:
                debugger.read_until_stop()
                request = debugger.command('continue')
                self.assertEqual(request['event'], 'approval_required')
                self.assertTrue(any(event.get('event') == 'vm_instruction' for event in debugger.events))
                self.assertTrue(any(event.get('symbolic_source') for event in debugger.events if event.get('event') == 'vm_instruction'))
                debugger.command(f"deny {request['request_id']}")

    def test_html_links_analysis_anchors_to_definition_rows(self):
        stmts, meta, _ = self.analyze('::again::\nif a() and b() then foo(bar()) end')
        page = render_html(stmts, meta, 'x.lua')
        for prefix in ('A0x', 'C0x', 'E0x', 'L0x'):
            self.assertIn(f'href="#nav-{prefix}', page)
            self.assertIn(f'id="nav-{prefix}', page)

    def test_short_circuit_routes_use_real_eval_anchor_ids(self):
        _, _, out = self.analyze('if a and b or c then ok() end')
        self.assertNotIn('<expr:', out)
        self.assertRegex(out, r'cond-step E0x[0-9A-F]+ \[1\].*true -> E0x[0-9A-F]+')


if __name__ == '__main__':
    unittest.main()
