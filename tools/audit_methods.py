"""Inventory Roblox instance method dispatch using only local catalog names.

Checks restricted calls in the logger only. Other bindings are read without invocation.
Build the logger before running this script. CSV goes to stdout.
"""
from pathlib import Path
from collections import Counter
import csv
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1] / "logger"
DB = (ROOT / "api_data.inc").read_text(encoding="utf8")


def names(section):
    entries = DB.split(" " + section + "[]={", 1)[1].split("};", 1)[0]
    return [json.loads(row.strip().rstrip(",")) for row in entries.splitlines() if row.strip()]


def run(script, isolated, client_startup=False):
    if isolated:
        sys.path.insert(0, str(ROOT))
        import isolated as worker
        rc, data = worker.capture(script.encode(), client_startup=client_startup)
    else:
        exe = ROOT / ".build/native" / ("karity-logger.exe" if os.name == "nt" else "karity-logger")
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "methods.luau"
            file.write_text(script, encoding="utf8")
            result = subprocess.run([exe, "trace", file, "--json"] + (["--client-startup"] if client_startup else []), capture_output=True, timeout=10)
            rc, data = result.returncode, result.stdout
    if rc:
        raise RuntimeError(data[-400:])
    external = False
    for row in map(json.loads, data.splitlines()):
        if row.get("external_binding"):
            external = True
        if row.get("event") == "output":
            idx, kind = json.loads("[" + row["code"][6:-1] + "]")
            yield idx, (kind, external)
            external = False


def inventory(isolated, client_startup=False):
    functions = names("instanceFunctions")
    restricted = set(names("pluginMethods"))
    voids = set(names("voidMethods"))
    security = dict(re.findall(r'\{"(\w+[.]\w+)","(\w+)"\}', DB.split(' methodSecurity[]={')[1].split('};')[0]))
    restricted.update(security)
    services = set(re.findall(r'\{"(\w+)","\w*",true\}', DB))
    examples = {"DataModel": "game", "ServiceProvider": "game", "Instance": 'Instance.new("Folder")',
                "BasePart": 'Instance.new("Part")', "PVInstance": 'Instance.new("Part")',
                "Controller": 'Instance.new("HumanoidController")',
                "SensorBase": 'Instance.new("ControllerPartSensor")',
                "Pages": 'game:GetService("AssetService"):GetGamePlacesAsync()',
                "EditableMesh": 'game:GetService("AssetService"):CreateEditableMesh()',
                "EditableImage": 'game:GetService("AssetService"):CreateEditableImage({Size=Vector2.one})',
                "InputObject": 'game:GetService("UserInputService"):GetDeviceGravity()',
                "AnimationTrack": '(function() local a=Instance.new("Animation") a.AnimationId=game:GetService("AnimationClipProvider"):RegisterActiveAnimationClip(Instance.new("KeyframeSequence")) return Instance.new("Animator"):LoadAnimation(a) end)()',
                "TweenBase": 'game:GetService("TweenService"):Create(Instance.new("Part"),TweenInfo.new(),{})',
                "Translator": 'Instance.new("LocalizationTable"):GetTranslator("en-us")',
                "Player": 'game:GetService("Players").LocalPlayer',
                "PlayerScripts": 'game:GetService("Players").LocalPlayer.PlayerScripts',
                "PlayerGui": 'game:GetService("Players").LocalPlayer.PlayerGui',
                "ChatWindowConfiguration": 'game:GetService("TextChatService").ChatWindowConfiguration',
                "Logger": 'game:GetService("LogService"):GetLogger("Audit")',
                "GlobalSettings": "settings()", "UserSettings": "UserSettings()",
                "UserGameSettings": 'UserSettings():GetService("UserGameSettings")',
                "RenderSettings": 'settings():GetService("RenderSettings")',
                "VirtualInput": 'game:GetService("UserInputService"):CreateVirtualInput()',
                "Terrain": "workspace.Terrain", "WorldRoot": "workspace", "Workspace": "workspace"}
    if client_startup:
        replica='game:GetService("NetworkClient").ClientReplicator'
        test='game:GetService("TestService")'
        def result(suffix):
            return ('(function() local s='+test+' s:ResetTestRegistry() local c '
                    's:RegisterTest("Audit",function(t,x) c=x t:Check(1,2) end) '
                    'local r=s:RunTestsAsync() return '+suffix+' end)()')
        examples.update({
            "NetworkReplicator": replica, "ClientReplicator": replica,
            "TestSuite": test+':RegisterSuite("Audit")',
            "TestCase": test+':RegisterTest("Case",function() end)',
            "TestExecutionContext": result("c"), "TestRunResult": result("r"),
            "TestResult": result("r:GetTests()[1]"),
            "TestFailure": result("r:GetTests()[1]:GetFailures()[1]"),
        })
    for start in range(0, len(functions), 120):
        group = functions[start:start+120]
        lines = ["""local function read(o,k,cap)
    local f=o[k]
    if cap and type(f)=="function" then
        local ok,err=pcall(f,o)
        if ok or type(err)~="string" or not string.find(err,"lacking capability "..cap,1,true) then
            return "gate_mismatch"
        end
    end
    return type(f)
end"""]
        receivers = {}
        for i, entry in enumerate(group):
            cls, key = entry.split(".", 1)
            if not re.fullmatch(r'\w+', cls):
                raise ValueError(cls)
            if cls not in receivers:
                expr = examples.get(cls, ('game:GetService' if cls in services else 'Instance.new') + f'("{cls}")')
                receivers[cls] = expr
                lines.append('local valid,o=pcall(function() return '+expr+' end)')
            cap = json.dumps(security.get(entry, "PluginOrOpenCloud")) if entry in restricted else "nil"
            lines.append(f'do local ok,t=pcall(read,o,{json.dumps(key)},{cap}) print({i},valid and (ok and t or "read_error") or "no_receiver") end')
        results = dict(run("\n".join(lines), isolated, client_startup))
        if len(results) != len(group):
            raise RuntimeError("incomplete probe")
        for i, entry in enumerate(group):
            cls, key = entry.split(".", 1)
            kind, external = results[i]
            if external and kind == "function":
                status = "external_void" if entry in voids else "external_value"
            elif kind == "function":
                status = "permission_gate" if entry in restricted else "binding"
            elif kind in ("no_receiver", "read_error", "gate_mismatch"):
                status = kind
            else:
                status = "no_binding"
            yield entry, receivers[cls], kind, security.get(entry, "PluginOrOpenCloud" if entry in restricted else ""), status


if __name__ == "__main__":
    rows = list(inventory("--isolated" in sys.argv, "--client-startup" in sys.argv))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["method", "receiver", "read_type", "capability", "dispatch"])
    writer.writerows(rows)
    print(len(rows), dict(Counter(row[-1] for row in rows)), file=sys.stderr)
