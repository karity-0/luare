from pathlib import Path
import json
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
EXE = ROOT / ".build/native" / ("karity-logger.exe" if os.name == "nt" else "karity-logger")


class HelpersCases:
    def trace(self, code, *args, status=0, mode="trace"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.luau"
            path.write_text(code, encoding="utf-8")
            proc = subprocess.run([EXE, mode, path, "--json", *args], capture_output=True, timeout=5)
            self.assertEqual(proc.returncode, status, (proc.stdout[-500:], proc.stderr[-500:]))
            self.rows = [json.loads(line) for line in proc.stdout.splitlines()]
            return [r.get("code") for r in self.rows]
