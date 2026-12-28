"""Run only the reviewed engine fixture in a fresh Studio baseplate and compare locally."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_engine import ROOT, LIMIT, SCHEMA, compare, parse


def fixture():
    data = (Path(__file__).resolve().parent / "studio" / "engine_probe.luau").read_bytes().replace(b"\r\n", b"\n")
    # RunScript has command bar privileges. Review changes before updating this digest.
    if hashlib.sha256(data).hexdigest() != "21af358add9d6cd9700a14cfcf338221ff6e4ce90e016fe2a58c42868cefe27c":
        raise ValueError("Unreviewed fixture. No script was executed.")
    return data


def extract(raw):
    if len(raw) > LIMIT:
        raise ValueError("Studio output too large")
    # Studio echoes the source before the actual print lines.
    return parse(b"\n".join(line for line in raw.removeprefix(b"\xef\xbb\xbf").splitlines()
                            if line.startswith(b"LRE1|")))


def save(folder, name, rows):
    text = "".join(f"LRE1|{key}|{','.join(values) if values is not None else 'error'}|\n"
                   for key, values in rows.items())
    (folder / name).write_text(text, encoding="utf8")


def main():
    if sys.platform != "win32" or len(sys.argv) != 1:
        raise ValueError("Run python tools/studio_check.py on Windows without arguments")
    data = fixture()
    versions = Path(os.environ["LOCALAPPDATA"]) / "Roblox" / "Versions"
    studio = max(versions.glob("version-*/RobloxStudioBeta.exe"),
                 key=lambda p: p.stat().st_mtime, default=None)
    if studio is None:
        raise ValueError("Roblox Studio not found")
    logger = ROOT / ".build/native/karity-logger.exe"
    if not logger.is_file():
        raise ValueError("Build the native Windows logger first")
    output = Path(tempfile.mkdtemp(prefix="studio-", dir=ROOT / ".build"))
    print("Results", output, flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        script, log = Path(tmp)/"probe.luau", Path(tmp)/"result.log"
        script.write_bytes(data)
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = subprocess.SW_HIDE
        child = subprocess.Popen([str(studio), "--task", "RunScript", "--runScriptFile",
                                  str(script), "--outputFile", str(log), "--quitAfterExecution"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 startupinfo=info, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            status = child.wait(timeout=150)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise
        if status:
            raise ValueError(f"Studio exited with code {status}")
        with log.open("rb") as f:
            reference = extract(f.read(LIMIT+1))
        save(output, "studio.txt", reference)
        trace = subprocess.run([str(logger), "trace", str(script), "--json"], stdout=subprocess.PIPE,
                               check=True, timeout=30)
        events = list(map(json.loads, trace.stdout.splitlines()))
        if not events or events[-1]["event"] != "return":
            raise ValueError("Incomplete native trace")
        local = parse("\n".join(e["code"] for e in events if e["event"] == "output").encode())
        save(output, "native.txt", local)
    issues = compare(reference, local)
    report = dict(studio=studio.parent.name, fixture=hashlib.sha256(data).hexdigest(),
                  cases=len(SCHEMA), fields=sum(SCHEMA.values()), issues=issues)
    (output/"report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(f"{len(SCHEMA)} cases, {sum(SCHEMA.values())} fields, {len(issues)} differences or failed cases")
    for issue in issues:
        print(issue)
    return int(bool(issues))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
