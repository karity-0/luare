-- luaRE runtime trace bootstrap. Events are prefixed so target stdout remains usable.
local target = assert(arg[1], "target Lua file is required")
local max_events = tonumber(arg[2]) or 20000
local event_prefix = "@@LUARE@@"
local target_source = "@" .. target
local event_count = 0
local call_depth = 0
local live_mode = arg[3] == "--luare-live"
local guard_mode = live_mode and arg[4] == "--luare-guard"
local snapshot_path = live_mode and os.getenv("LUARE_SNAPSHOT_PATH")
local logger_profile = os.getenv("LUARE_LOGGER_PROFILE") or ""
local decoded_enabled = logger_profile == "decoded"
local behavior_enabled = logger_profile == "behavior" or logger_profile == "native"
-- Run-to-completion logging has no source stepping or breakpoints.
local logger_mode = live_mode and guard_mode and logger_profile ~= ""
local pack_results = table.pack or function(...) return {n=select("#", ...), ...} end
local target_arg_start = guard_mode and 5 or (live_mode and 4 or 3)
local pause_mode = live_mode and "step" or "continue"
local pause_depth = 0
local breakpoints = {}
local temporary_breakpoints = {}
local public_debug = debug
local real_getinfo = debug.getinfo
local real_getlocal = debug.getlocal
local real_setlocal = debug.setlocal
local real_getupvalue = debug.getupvalue
local real_setupvalue = debug.setupvalue
local real_sethook = debug.sethook
local real_traceback = debug.traceback
local real_load = load
local real_loadstring = loadstring
local real_setfenv = setfenv
local real_pcall = pcall
local real_io_read = io.read
local real_io_open = io.open
local real_io_popen = io.popen
local real_io_write = io.write
local real_os_execute = os.execute
local real_os_remove = os.remove
local real_os_rename = os.rename
local real_loadfile = loadfile
local real_dofile = dofile
local real_require = require
local real_package_loadlib = package and package.loadlib
local open_native_env = rawget(_G, "__luare_open_env")
rawset(_G, "__luare_open_env", nil)
local unpack_values = table.unpack or unpack
local approval_sequence = 0
local decoded_stage_sequence = 0
local decoded_stage_by_source = {[target_source]=0}
local behavior_env, bindings, deleted, activate_observer

local function json_string(value)
    return '"' .. value:gsub('[%z\1-\31\\"]', function(ch)
        local escapes = { ['"']='\\"', ['\\']='\\\\', ['\b']='\\b', ['\f']='\\f', ['\n']='\\n', ['\r']='\\r', ['\t']='\\t' }
        return escapes[ch] or string.format('\\u%04X', string.byte(ch))
    end) .. '"'
end

local function is_array(value)
    local count, highest = 0, 0
    for key in next, value do
        if type(key) ~= "number" or key < 1 or key % 1 ~= 0 then return false end
        count = count + 1
        if key > highest then highest = key end
    end
    return highest == count
end

local function json(value)
    local kind = type(value)
    if kind == "nil" then return "null" end
    if kind == "boolean" then return value and "true" or "false" end
    if kind == "number" then
        if value ~= value or value == math.huge or value == -math.huge then return json_string(tostring(value)) end
        return tostring(value)
    end
    if kind == "string" then return json_string(value) end
    if kind ~= "table" then return json_string("<" .. kind .. ">") end
    local parts = {}
    if is_array(value) then
        for i = 1, #value do parts[#parts + 1] = json(value[i]) end
        return "[" .. table.concat(parts, ",") .. "]"
    end
    for key, item in next, value do
        parts[#parts + 1] = json_string(tostring(key)) .. ":" .. json(item)
    end
    return "{" .. table.concat(parts, ",") .. "}"
end

local function snapshot(value, depth, seen)
    local kind = type(value)
    if kind == "nil" or kind == "boolean" or kind == "number" then
        return { type=kind, value=value }
    end
    if kind == "string" then
        local clipped = #value > 512
        return { type=kind, value=clipped and value:sub(1, 512) or value, clipped=clipped or nil }
    end
    if kind == "function" then
        local ok, info = pcall(real_getinfo, value, "nS")
        return { type=kind, name=ok and info and info.name or nil, source=ok and info and info.short_src or nil, line=ok and info and info.linedefined or nil }
    end
    if kind == "thread" then return { type=kind, status=coroutine.status(value) } end
    if kind ~= "table" then return { type=kind } end
    if depth >= 1 or seen[value] then return { type="table", recursive=seen[value] or nil } end
    seen[value] = true
    local entries, key, count = {}, nil, 0
    while count < 12 do
        key = next(value, key)
        if key == nil then break end
        count = count + 1
        entries[#entries + 1] = { key=snapshot(key, depth + 1, seen), value=snapshot(value[key], depth + 1, seen) }
    end
    seen[value] = nil
    return { type="table", entries=entries, truncated=key ~= nil or nil }
end

local function locals_at(level)
    local values, index = {}, 1
    while true do
        local name, value = real_getlocal(level, index)
        if not name then break end
        if name:sub(1, 1) ~= "(" then
            values[#values + 1] = { name=name, index=index, value=snapshot(value, 0, {}) }
        end
        index = index + 1
    end
    return values
end

local function upvalues_at(level)
    local values = {}
    local info = real_getinfo(level, "f")
    if not info or not info.func then return values end
    local index = 1
    while true do
        local name, value = real_getupvalue(info.func, index)
        if not name then break end
        if name ~= "_ENV" then
            values[#values + 1] = { name=name, index=index, value=snapshot(value, 0, {}) }
        end
        index = index + 1
    end
    return values
end

local function stack_at(level)
    local frames = {}
    while #frames < 32 do
        local info = real_getinfo(level, "nSl")
        if not info then break end
        if info.source == target_source then
            frames[#frames + 1] = { name=info.name or "<chunk>", line=info.currentline, defined=info.linedefined }
        end
        level = level + 1
    end
    return frames
end

local function emit(event)
    event_count = event_count + 1
    event.seq = event_count
    io.stdout:write(event_prefix, json(event), "\n")
    io.stdout:flush()
end

local function display_value(value)
    local kind = type(value)
    if kind == "string" then
        local clipped = #value > 160 and value:sub(1, 160) .. "..." or value
        return string.format("%q", clipped)
    end
    if kind == "number" or kind == "boolean" or kind == "nil" then return tostring(value) end
    return "<" .. kind .. ">"
end

local function capture_decoded_chunk(callee, source, chunk_name)
    if not (decoded_enabled or behavior_enabled) or type(source) ~= "string" then return end
    local parent_stage, parent_source = 0, target_source
    for level = 3, 16 do
        local info = real_getinfo(level, "S")
        if not info then break end
        if decoded_stage_by_source[info.source] ~= nil then
            parent_stage, parent_source = decoded_stage_by_source[info.source], info.source
            break
        end
    end
    decoded_stage_sequence = decoded_stage_sequence + 1
    local stage_source = chunk_name or "=(load)"
    if callee == "loadfile" or callee == "dofile" then stage_source = "@" .. tostring(chunk_name) end
    decoded_stage_by_source[stage_source] = decoded_stage_sequence
    emit({
        event="decoded_chunk", stage_id=decoded_stage_sequence, parent_stage=parent_stage, parent_source=parent_source,
        callee=callee, chunk_name=chunk_name, source=source, source_size=#source, depth=call_depth,
    })
end

local function behavior_log(source, kind, line)
    if behavior_enabled then
        emit({event="behavior", behavior_kind=kind, behavior_source=source,
              engine="lua53-native", line=line, depth=call_depth})
    end
end

local function callsite()
    local level = 3
    while level < 16 do
        local info = real_getinfo(level, "nSl")
        if not info then break end
        if info.source == target_source then
            return info.currentline, info.name or (info.linedefined == 0 and "<chunk>" or "<anonymous>")
        end
        level = level + 1
    end
    return nil, nil
end

local function approval_gate(capability, callee, effect, ...)
    approval_sequence = approval_sequence + 1
    local request_id = approval_sequence
    local arguments, rendered = {...}, {}
    for index = 1, select("#", ...) do rendered[index] = display_value(arguments[index]) end
    local line, function_name = callsite()
    behavior_log(callee .. "(" .. table.concat(rendered, ", ") .. ")", "protected_call")
    emit({
        event="approval_required", paused=true, request_id=request_id,
        capability=capability, callee=callee, arguments=rendered,
        pseudo_source=callee .. "(" .. table.concat(rendered, ", ") .. ")",
        effects={effect}, line=line, function_name=function_name, depth=call_depth,
        stack=stack_at(4),
    })
    local decision, decided_id = coroutine.yield("__LUARE_APPROVAL__", request_id)
    local approved = decision == "approve" and tonumber(decided_id) == request_id
    emit({
        event="approval_resolved", request_id=request_id,
        decision=approved and "approved" or "denied", capability=capability,
        callee=callee, line=line, function_name=function_name, depth=call_depth,
    })
    return approved
end

local function denied(callee)
    return nil, callee .. " denied by luaRE approval policy"
end

local function install_guard()
    os.execute = function(command)
        if not approval_gate("process.execute", "os.execute", {kind="process", command=command}, command) then return denied("os.execute") end
        return real_os_execute(command)
    end
    os.remove = function(path)
        if not approval_gate("filesystem.delete", "os.remove", {kind="delete", target=path}, path) then return denied("os.remove") end
        return real_os_remove(path)
    end
    os.rename = function(from, to)
        if not approval_gate("filesystem.rename", "os.rename", {kind="rename", source=from, target=to}, from, to) then return denied("os.rename") end
        return real_os_rename(from, to)
    end
    io.open = function(path, mode)
        local actual_mode = mode or "r"
        local writing = actual_mode:find("[wa+]") ~= nil
        local capability = writing and "filesystem.write" or "filesystem.read"
        if (writing or logger_mode) and not approval_gate(capability, "io.open", {kind="open", target=path, mode=actual_mode}, path, actual_mode) then
            return denied("io.open")
        end
        return real_io_open(path, mode)
    end
    if real_io_popen then
        io.popen = function(command, mode)
            if not approval_gate("process.pipe", "io.popen", {kind="process", command=command, mode=mode or "r"}, command, mode) then return denied("io.popen") end
            return real_io_popen(command, mode)
        end
    end
    io.write = function(...)
        if not approval_gate("stream.write", "io.write", {kind="write", target="default output"}, ...) then return denied("io.write") end
        return real_io_write(...)
    end
    local lua53 = _VERSION == "Lua 5.3"
    local argtype, argc, argerror = type, select, error
    local function check_load_string(value, index)
        local kind = argtype(value)
        if value ~= nil and kind ~= "number" and kind ~= "string" then
            argerror("bad argument #" .. index .. " to 'load' (string expected, got " .. kind .. ")", 3)
        end
    end
    load = function(...)
        local chunk, chunkname, mode, env = ...
        -- Reject invalid calls before asking permission. Never invoke a reader here.
        if lua53 then
            check_load_string(mode, 3)
            check_load_string(chunkname, 2)
            local kind = argtype(chunk)
            if kind ~= "string" and kind ~= "number" and kind ~= "function" then
                local actual = argc("#", ...) == 0 and "no value" or kind
                argerror("bad argument #1 to 'load' (function expected, got " .. actual .. ")", 2)
            end
        end
        local load_input = chunk
        if type(chunk) == "function" and (decoded_enabled or behavior_enabled) then
            local parts, captured = {}, false
            load_input = function()
                local piece = chunk()
                if type(piece) == "string" then parts[#parts + 1] = piece end
                if piece == nil and not captured then
                    captured = true
                    capture_decoded_chunk("load(reader)", table.concat(parts), chunkname)
                end
                return piece
            end
        else
            capture_decoded_chunk("load", chunk, chunkname)
        end
        if not approval_gate("code.compile", "load", {kind="compile", chunk=display_value(chunk), name=chunkname}, chunk, chunkname, mode) then return denied("load") end
        local selected_env = env or behavior_env
        if selected_env ~= nil then return real_load(load_input, chunkname, mode, selected_env) end
        return real_load(load_input, chunkname, mode)
    end
    if real_loadstring then
        loadstring = function(chunk, chunkname)
            capture_decoded_chunk("loadstring", chunk, chunkname)
            if not approval_gate("code.compile", "loadstring", {kind="compile", name=chunkname}, chunk, chunkname) then return denied("loadstring") end
            local loaded, load_error = real_loadstring(chunk, chunkname)
            if loaded and behavior_env and real_setfenv then real_setfenv(loaded, behavior_env) end
            return loaded, load_error
        end
    end
    loadfile = function(path, mode, env)
        if not approval_gate("code.load", "loadfile", {kind="load", target=path}, path, mode) then return denied("loadfile") end
        local file = real_io_open(path, "rb")
        if file then local source = file:read("*a"); file:close(); capture_decoded_chunk("loadfile", source, path) end
        local selected_env = env or behavior_env
        if selected_env ~= nil then return real_loadfile(path, mode, selected_env) end
        return real_loadfile(path, mode)
    end
    dofile = function(path)
        if not approval_gate("code.execute", "dofile", {kind="execute", target=path}, path) then return denied("dofile") end
        local file = real_io_open(path, "rb")
        if file then local source = file:read("*a"); file:close(); capture_decoded_chunk("dofile", source, path) end
        if behavior_env then
            local loaded, load_error = real_loadfile(path, "t", behavior_env)
            if not loaded then error(load_error, 2) end
            return loaded()
        end
        return real_dofile(path)
    end
    require = function(name)
        if not approval_gate("code.require", "require", {kind="require", module=name}, name) then return denied("require") end
        return real_require(name)
    end
    if real_package_loadlib then
        package.loadlib = function(path, init)
            if not approval_gate("native.load", "package.loadlib", {kind="native_load", target=path, symbol=init}, path, init) then return denied("package.loadlib") end
            return real_package_loadlib(path, init)
        end
    end
end

local function should_pause(line)
    if not live_mode then return false end
    if temporary_breakpoints[line] then
        temporary_breakpoints[line] = nil
        return true
    end
    if breakpoints[line] then return true end
    if pause_mode == "step" then return true end
    if pause_mode == "over" and call_depth <= pause_depth then return true end
    if pause_mode == "out" and call_depth < pause_depth then return true end
    return false
end

local function decode_hex(encoded)
    if #encoded % 2 ~= 0 or encoded:find("[^%x]") then return nil, "invalid hex payload" end
    return (encoded:gsub("..", function(pair) return string.char(tonumber(pair, 16)) end))
end

local function evaluate_value(encoded)
    local expression, decode_error = decode_hex(encoded)
    if not expression then return false, decode_error end
    local chunk, compile_error
    if _VERSION == "Lua 5.1" and real_loadstring then
        chunk, compile_error = real_loadstring("return " .. expression, "=(luaRE value)")
        if chunk and real_setfenv then real_setfenv(chunk, {}) end
    else
        chunk, compile_error = real_load("return " .. expression, "=(luaRE value)", "t", {})
    end
    if not chunk then return false, compile_error end
    local ok, value = real_pcall(chunk)
    if not ok then return false, value end
    return true, value
end

local function set_paused_value(scope, index, encoded)
    local ok, value = evaluate_value(encoded)
    if not ok then return false, value end
    -- set_paused_value -> await_command -> hook -> target frame
    if scope == "local" then
        local name = real_setlocal(4, index, value)
        if not name then return false, "local is no longer available" end
        return true, name
    end
    local info = real_getinfo(4, "f")
    if not info or not info.func then return false, "function frame is no longer available" end
    local name = real_setupvalue(info.func, index, value)
    if not name then return false, "upvalue is no longer available" end
    return true, name
end

local function target_io_read(...)
    local formats = {...}
    emit({ event="input_request", formats=formats, depth=call_depth })
    while true do
        local command = real_io_read("*l")
        if not command then return nil end
        if command == "quit" then
            real_sethook()
            error("__LUARE_QUIT__", 0)
        end
        local encoded = command:match("^input%s+([%x]+)$")
        if command == "input -" then encoded = "" end
        if encoded ~= nil then
            local value, decode_error = decode_hex(encoded)
            if not value then
                emit({ event="command_error", message=decode_error, depth=call_depth })
            else
                local format = formats[1]
                if format == "n" or format == "*n" then return tonumber(value) end
                if format == "L" or format == "*L" then return value .. "\n" end
                return value
            end
        else
            emit({ event="command_error", message="target is waiting for input", depth=call_depth })
        end
    end
end

local function await_command(paused_item)
    while true do
        local command = real_io_read("*l")
        if not command then error("__LUARE_QUIT__", 0) end
        if command == "step" then
            pause_mode = "step"
            return
        elseif command == "over" then
            pause_mode = "over"
            pause_depth = call_depth
            return
        elseif command == "out" then
            pause_mode = "out"
            pause_depth = call_depth
            return
        elseif command == "continue" then
            pause_mode = "continue"
            return
        elseif command == "quit" then
            real_sethook()
            error("__LUARE_QUIT__", 0)
        else
            local break_line = tonumber(command:match("^break%s+(%d+)$"))
            local clear_line = tonumber(command:match("^clear%s+(%d+)$"))
            local runto_line = tonumber(command:match("^runto%s+(%d+)$"))
            local value_scope, value_index, value_payload
            value_index, value_payload = command:match("^setlocal%s+(%d+)%s+lua%s+(%x+)$")
            if value_index then
                value_scope = "local"
            else
                value_index, value_payload = command:match("^setupvalue%s+(%d+)%s+lua%s+(%x+)$")
                if value_index then value_scope = "upvalue" end
            end
            if break_line then
                breakpoints[break_line] = true
                emit({ event="breakpoint_set", line=break_line, depth=call_depth })
            elseif clear_line then
                breakpoints[clear_line] = nil
                emit({ event="breakpoint_cleared", line=clear_line, depth=call_depth })
            elseif runto_line then
                temporary_breakpoints[runto_line] = true
                pause_mode = "continue"
                return
            elseif value_scope then
                local ok, name_or_error = set_paused_value(value_scope, tonumber(value_index), value_payload)
                if ok then
                    emit({
                        event="value_set", paused=true, scope=value_scope, name=name_or_error,
                        line=paused_item.line, function_name=paused_item.function_name, depth=call_depth,
                        locals=locals_at(4), upvalues=upvalues_at(4), stack=stack_at(4),
                    })
                else
                    emit({ event="command_error", paused=true, message=name_or_error, line=paused_item.line, depth=call_depth })
                end
            else
                emit({ event="command_error", message="unknown command: " .. command, depth=call_depth })
            end
        end
    end
end

local function hook(event, line)
    local info = real_getinfo(2, "nSfl")
    if not info or info.source ~= target_source then return end
    if event == "call" then call_depth = call_depth + 1 end
    local item = {
        event=event == "tail call" and "tail_call" or event,
        line=line or info.currentline,
        function_name=info.name or (info.linedefined == 0 and "<chunk>" or "<anonymous>"),
        defined_line=info.linedefined,
        depth=call_depth,
    }
    if event == "line" then
        item.locals = locals_at(3)
        item.upvalues = upvalues_at(3)
        item.stack = stack_at(3)
        item.paused = should_pause(line or info.currentline) or nil
    end
    emit(item)
    if max_events > 0 and event_count >= max_events then
        real_sethook()
        error("luaRE trace event limit reached", 0)
    end
    if item.paused then await_command(item) end
    if event == "return" or event == "tail return" then call_depth = math.max(0, call_depth - 1) end
end

if behavior_enabled then
    if not open_native_env then
        emit({event="error",message="Rebuild the bundled Lua 5.3 interpreter for native environment logging."})
        os.exit(1)
    end
    behavior_env, bindings, deleted, activate_observer = open_native_env(behavior_log, logger_profile == "behavior")
end
local chunk, load_error
if snapshot_path then
    -- Read the controller's private copy. Keep the original chunk name and
    -- arg[0] for line mappings. Never fall back to a changed target on disk.
    local input, err = real_io_open(snapshot_path, "rb")
    if not input then
        load_error = err or "snapshot unavailable"
    else
        local text = input:read("*a")
        input:close()
        if not text then
            load_error = "snapshot read failed"
        else
            if text:sub(1,1) == "#" then text = text:gsub("^#[^\n]*", "", 1) end
            if _VERSION == "Lua 5.1" and real_loadstring then
                chunk, load_error = real_loadstring(text, target_source)
                if chunk and behavior_env and real_setfenv then real_setfenv(chunk, behavior_env) end
            elseif behavior_env then
                chunk, load_error = real_load(text, target_source, "t", behavior_env)
            else
                chunk, load_error = real_load(text, target_source, "t")
            end
        end
    end
elseif behavior_env then chunk, load_error = real_loadfile(target, "t", behavior_env)
else chunk, load_error = real_loadfile(target) end
if not chunk then
    emit({ event="error", message=load_error, depth=0 })
    os.exit(1)
end

local original_arg = arg
local script_arg = { [0]=target }
for index = target_arg_start, #original_arg do script_arg[index - target_arg_start + 1] = original_arg[index] end
_G.arg = script_arg
if not logger_mode then real_sethook(hook, "crl") end
if live_mode then
    if not logger_mode then
        public_debug.gethook = function() return nil end
        public_debug.sethook = function() return nil end
    end
    io.read = target_io_read
end
if guard_mode then install_guard() end
if behavior_env and logger_profile == "native" then
    -- A normal table keeps standard raw operations and iteration consistent.
    assert(bindings, "Rebuild the bundled Lua 5.3 runtime")
    for k,v in next,_G do rawset(behavior_env,k,v) end
    for k,v in next,bindings do rawset(behavior_env,k,v) end
    assert(activate_observer, "Rebuild the bundled Lua 5.3 runtime")(behavior_env)
elseif behavior_env then
    -- Populate the script namespace only after the guarded functions are installed.
    assert(bindings, "Rebuild the bundled Lua 5.3 runtime")
    for key,value in next,_G do
        if bindings[key] == nil then bindings[key] = value end
    end
    local function global_next(t,key)
        if not rawequal(t,behavior_env) then return next(t,key) end
        repeat
            local k,v = next(bindings,key)
            if k == nil then return nil end
            if v ~= deleted then return k,v end
            key = k
        until false
    end
    bindings.next = global_next
    bindings.pairs = function(t)
        if rawequal(t,behavior_env) then return global_next,t,nil end
        return pairs(t)
    end
    bindings.rawget = function(t,key)
        if not rawequal(t,behavior_env) then return rawget(t,key) end
        local v = rawget(bindings,key)
        if v == deleted then return nil end
        return v
    end
    bindings.rawset = function(t,key,...)
        if not rawequal(t,behavior_env) or select("#",...) == 0 then return rawset(t,key,...) end
        behavior_env[key] = ...
        return t
    end
end
emit({ event="session_start", target=target, depth=0 })
local target_thread = coroutine.create(function() return xpcall(chunk, real_traceback) end)
real_sethook()
if not logger_mode then real_sethook(target_thread, hook, "crl") end
local resume_values = {}
local ok = true
local runtime_error = nil
while true do
    local resumed = pack_results(coroutine.resume(target_thread, unpack_values(resume_values)))
    resume_values = {}
    if not resumed[1] then
        ok = false
        runtime_error = resumed[2]
        break
    end
    if coroutine.status(target_thread) == "dead" then
        ok = resumed[2]
        if ok and behavior_enabled and resumed.n > 2 then
            local values, opaque = {}, false
            for i=3, math.min(resumed.n, 34) do
                local value = resumed[i]
                local kind = type(value)
                local text = display_value(value)
                if kind == "function" then
                    text = "<function, not invoked>"
                    opaque = true
                elseif (kind == "string" and #value > 160) or
                       (kind ~= "string" and kind ~= "number" and kind ~= "boolean" and kind ~= "nil") then
                    opaque = true
                end
                values[#values+1] = text
            end
            if resumed.n > 34 then values[#values+1] = "..."; opaque = true end
            behavior_log((opaque and "-- returned: " or "return ") .. table.concat(values, ", "), "result")
        end
        runtime_error = resumed[3]
        break
    end
    if resumed[2] == "__LUARE_APPROVAL__" then
        local request_id = tonumber(resumed[3])
        while true do
            local command = real_io_read("*l")
            if not command or command == "quit" then
                emit({ event="session_end", reason="quit", depth=call_depth })
                os.exit(0)
            end
            local decision, decided_id = command:match("^(approve)%s+(%d+)$")
            if not decision then decision, decided_id = command:match("^(deny)%s+(%d+)$") end
            if decision and tonumber(decided_id) == request_id then
                resume_values = {decision, request_id}
                break
            end
            emit({ event="command_error", paused=true, request_id=request_id, message="target is waiting for approve " .. request_id .. " or deny " .. request_id, depth=call_depth })
        end
    else
        ok = false
        runtime_error = "unexpected target yield: " .. tostring(resumed[2])
        break
    end
end
real_sethook(target_thread)
if ok then
    emit({ event="session_end", depth=0 })
elseif tostring(runtime_error):find("__LUARE_QUIT__", 1, true) then
    emit({ event="session_end", reason="quit", depth=call_depth })
    ok = true
else
    emit({ event="error", message=runtime_error, depth=call_depth })
end
if not ok then os.exit(1) end
