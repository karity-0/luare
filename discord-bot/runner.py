"""Validation and process boundary between Discord and luaRE."""
from dataclasses import dataclass
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

MIB = 1024 * 1024
WORKER = Path(__file__).resolve().with_name("worker.py")


class RequestError(Exception):
    """A message intended for the command user."""


@dataclass
class Result:
    summary: str
    files: dict[str, bytes]


def validate(action, filename, size):
    suffix = Path(filename).suffix.lower()
    if action == "report":
        if suffix not in {".jsonl", ".ndjson"}:
            raise RequestError("로그는 .jsonl 또는 .ndjson 파일을 첨부하세요.")
        limit = 16
    else:
        if suffix not in {".lua", ".luau", ".txt"}:
            raise RequestError(".lua, .luau 또는 .txt 파일을 첨부하세요.")
        limit = 10
    if not 0 < size <= limit * MIB:
        raise RequestError(f"비어 있지 않은 {limit} MiB 이하의 파일을 사용하세요.")
    return ".lua" if suffix == ".txt" else suffix


def pack(summary, paths, limit, *, bundle=None):
    total = sum(p.stat().st_size for p in paths)
    if total > 64 * MIB:
        raise RequestError("결과가 너무 큽니다. 입력을 줄이거나 기본 코드 출력을 사용하세요.")
    if not bundle and total <= limit:
        return Result(summary, {p.name: p.read_bytes() for p in paths})
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        for path in paths:
            archive.write(path, path.name)
    if stream.tell() > limit:
        raise RequestError("압축 후에도 Discord 전송 한도를 초과했습니다. 입력을 나눠 주세요.")
    return Result(summary, {(bundle or "luare") + ".zip": stream.getvalue()})


def run_job(action, filename, data, limit, *, options=None, runtime=None, mode="clean", full=False):
    suffix = validate(action, filename, len(data))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise RequestError("UTF-8로 저장한 텍스트 파일이 필요합니다.")
    if not text.strip() or "\0" in text or text.startswith("\x1bLua"):
        raise RequestError("빈 파일과 바이너리 파일은 분석할 수 없습니다.")
    if action == "trace" and runtime not in {"isolated-luau", "isolated-53"}:
        raise RequestError("격리 런타임을 선택하세요.")
    request = dict(action=action, suffix=suffix, full=full, options=options or {}, runtime=runtime)
    if action == "trace":
        if mode not in {"clean", "detailed", "trace"}:
            raise RequestError("지원하지 않는 출력 모드입니다.")
        request["mode"] = mode
        node = shutil.which("node")
        if node:
            request["renderer"] = str(Path(node).resolve())
    with tempfile.TemporaryDirectory(prefix="luare-bot-") as tmp:
        directory = Path(tmp)
        (directory / "input").write_bytes(data)
        (directory / "job.json").write_text(json.dumps(request), encoding="utf-8")
        # Do not pass the Discord token, Python hooks or the upload's filename.
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
        if os.environ.get("LUARE_LOGGER"):
            env["LUARE_LOGGER"] = str(Path(os.environ["LUARE_LOGGER"]).expanduser().resolve())
        env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
        try:
            child = subprocess.run(
                [sys.executable, "-I", "-B", str(WORKER)], cwd=directory, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=75 if action=="trace" and runtime=="isolated-luau" else 50 if action=="trace" else 30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise RequestError("분석 시간 한도를 초과했습니다. 입력을 나눠 주세요.")
        if child.returncode:
            raise RequestError("분석기가 중단되었습니다. 입력 크기와 서버의 luaRE 설치를 확인하세요.")
        response = json.loads((directory / "result.json").read_text(encoding="utf-8"))
        if "error" in response:
            raise RequestError(response["error"])
        paths = [directory / name for name in response["files"]]
        bundle = action if full or action == "report" else None
        return pack(response["summary"], paths, min(10 * MIB, limit), bundle=bundle)
