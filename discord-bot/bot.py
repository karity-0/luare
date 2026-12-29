"""Discord entry point. Only this process knows the bot token."""
import asyncio
from dataclasses import dataclass
from io import BytesIO
from itertools import combinations
import logging
import math
from time import monotonic
import os
from pathlib import Path
import re
from typing import Literal

import discord
from discord import app_commands
from dotenv import load_dotenv

from runner import RequestError, run_job, validate

LOG = logging.getLogger("luare.bot")
SOURCE = "UTF-8 소스 파일 (.lua, .luau, .txt 중 하나, 최대 10 MiB)"
CODE = "파일 대신 직접 입력할 코드 (코드 블록 가능)"
OUTPUT = "기본은 코드만 · full은 보고서까지 ZIP으로 받기"
Output = Literal["code", "full"]
FLAGS = {"rename": "rename", "cff": "cff_unflatten", "decompile": "decompile"}
LABELS = {"rename": "이름 정리", "cff": "제어 흐름 복원", "decompile": "VM 디컴파일"}


def parse_id(value, key):
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value) or int(value) >= 2**64:
        raise ValueError(f"{key}에 올바른 Discord ID를 입력하세요.")
    return int(value)


def user_ids(key):
    raw = os.getenv(key, "").strip()
    return frozenset(parse_id(x.strip(), key) for x in raw.split(",")) if raw else frozenset()


@dataclass(frozen=True)
class Settings:
    guild: int
    users: frozenset[int]
    trace_users: frozenset[int]

    @classmethod
    def read(cls):
        return cls(parse_id(os.getenv("DISCORD_GUILD_ID", "").strip(), "DISCORD_GUILD_ID"),
                   user_ids("LUARE_USER_IDS"), user_ids("LUARE_TRACE_USER_IDS"))


async def read_input(action, file, code):
    if (file is None) == (code is None):
        raise RequestError("file과 code 중 하나만 입력하세요.")
    if file is not None:
        validate(action, file.filename, file.size)
        try:
            data = await asyncio.wait_for(file.read(), timeout=15)
        except (discord.HTTPException, asyncio.TimeoutError, OSError):
            raise RequestError("첨부 파일을 읽지 못했습니다. 파일을 다시 첨부하세요.")
        return file.filename, data
    block = re.fullmatch(r"\s*```(luau|lua)?[ \t]*\r?\n(.*?)\r?\n?```\s*", code, re.S | re.I)
    if block:
        return "snippet." + (block[1] or "lua").lower(), block[2].encode()
    return "snippet.lua", code.encode()


def result_reply(result):
    if not result.files:
        return {"content": result.summary}
    if len(result.files) != 1:
        return {}
    name, raw = next(iter(result.files.items()))
    if name.endswith(".zip"):
        return {"content": result.summary}
    # Keep literal code fences and long results intact as one attachment.
    if len(raw) > 8000 or b"```" in raw or not raw.strip():
        return {}
    if name.endswith((".lua", ".luau")):
        language = "lua"
    elif name == "diagnostics.txt":
        language = "text"
    else:
        return {}
    text = raw.decode("utf-8").rstrip("\n")
    content = f"```{language}\n{text}\n```"
    if len(content.encode("utf-16-le")) > 4000:
        return {}
    return {"content": content, "allowed_mentions": discord.AllowedMentions.none()}


def option_names(value):
    return re.findall(r"[^,\s+]+", value.lower())


async def suggest_options(interaction: discord.Interaction, current: str):
    names = option_names(current)
    prefix = ""
    if names and not re.search(r"[,\s+]$", current) and names[-1] not in FLAGS:
        prefix = names.pop()
    chosen = list(dict.fromkeys(names))
    if any(name not in FLAGS for name in chosen):
        return []
    remaining = [key for key in FLAGS if key not in chosen]
    choices = []
    for size in range(len(remaining) + 1):
        for group in combinations(remaining, size):
            if prefix and not any(key.startswith(prefix) for key in group):
                continue
            value = " ".join([*chosen, *group])
            if value:
                label = f"{value}  ·  {LABELS[value]}" if value in LABELS else value
                choices.append(app_commands.Choice(name=label, value=value))
    return choices


MODES = {"clean": "핵심 코드", "detailed": "호출 · 연산 · 분기", "trace": "실행 순서 · 개별 기록"}
ACTIONS = {"trace": "Trace · Luau", "trace53": "Trace · Lua 5.3", "flow": "Flow",
           "deobfuscate": "Deobfuscate", "check": "Check", "report": "Report"}
BLOCK = re.compile(r"```[ \t]*(?:lua|luau)?[ \t]*\r?\n.*?```", re.I | re.S)


def message_source(message):
    files = [f for f in message.attachments if Path(f.filename).suffix.lower()
             in {".lua", ".luau", ".txt", ".jsonl", ".ndjson"}]
    blocks = BLOCK.findall(message.content)
    if len(files) + len(blocks) > 1:
        raise RequestError("파일 또는 코드 블록 하나만 지정하세요.")
    return (files[0] if files else None, blocks[0] if blocks else None)


async def resolve_source(message):
    source = message_source(message)
    if any(source):
        return source
    ref = message.reference
    if (message.type == discord.MessageType.reply and ref and ref.channel_id == message.channel.id
            and ref.message_id):
        if isinstance(ref.resolved, discord.Message):
            source = message_source(ref.resolved)
            if any(source):
                return source
        try:
            source = message_source(await message.channel.fetch_message(ref.message_id))
        except discord.HTTPException:
            pass
        if any(source):
            return source
    raise RequestError("파일이나 Lua 코드 블록을 찾지 못했습니다. 원본 메시지에서 앱 → luaRE를 선택하세요.")


def command_args(name, flags, file):
    if name not in ACTIONS:
        raise RequestError("trace · trace53 · flow · deobfuscate · check · report")
    opts = set(flags)
    full = "full" in opts
    opts.discard("full")
    if name in {"trace", "trace53"}:
        if "raw" in opts:
            opts.remove("raw")
            opts.add("trace")
        if len(opts) > 1 or not opts.issubset(MODES):
            raise RequestError("출력 모드를 하나만 선택하세요. `clean` · `detailed` · `trace`")
        return "trace", dict(runtime="isolated-53" if name == "trace53" else "isolated-luau",
                             mode=next(iter(opts), "clean"), full=full)
    if opts and (name != "deobfuscate" or not opts.issubset(FLAGS)):
        raise RequestError("지원하지 않는 옵션입니다. `/luare help`를 확인하세요.")
    if name == "report" and not file:
        raise RequestError("보고서에는 JSONL 또는 NDJSON 파일이 필요합니다.")
    if name == "deobfuscate":
        return name, dict(options={FLAGS[k]: True for k in opts}, full=full)
    return name, dict(full=full and name == "flow")


class ActionMenu(discord.ui.View):
    def __init__(self, group, owner, file, code):
        super().__init__(timeout=120)
        self.group, self.owner = group, owner
        report = file and Path(file.filename).suffix.lower() in {".jsonl", ".ndjson"}
        if not report and owner in group.settings.trace_users:
            picker = discord.ui.Select(placeholder="격리 실행 · 런타임과 출력 선택", row=0, options=[
                discord.SelectOption(label=f"{runtime} · {mode.title()}", description=description,
                                     value=f"{key}:{mode}")
                for key, runtime in (("trace", "Luau"), ("trace53", "Lua 5.3"))
                for mode, description in MODES.items()
            ])

            async def run_trace(interaction):
                key, mode = interaction.data["values"][0].split(":")
                action, kwargs = command_args(key, [mode], file)
                await group.analyze(interaction, action, file, code, **kwargs)

            picker.callback = run_trace
            self.add_item(picker)
        for name, label in ACTIONS.items():
            if bool(report) != (name == "report"):
                continue
            if name in {"trace", "trace53"}:
                continue
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.secondary)

            async def choose(interaction, key=name):
                action, kwargs = command_args(key, [], file)
                await group.analyze(interaction, action, file, code, **kwargs)

            button.callback = choose
            self.add_item(button)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner:
            await interaction.response.send_message("요청자만 선택할 수 있습니다.", ephemeral=True)
            return False
        return await self.group.interaction_check(interaction)


class LuaRE(app_commands.Group, name="luare", description="Lua와 Luau 소스 및 실행 로그 분석"):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.pending = set()
        self.cooldown = {}
        self.slot = asyncio.Lock()

    @property
    def busy(self):
        return bool(self.pending)

    def refusal(self, user):
        now = monotonic()
        self.cooldown = {uid: until for uid, until in self.cooldown.items() if until > now}
        if user in self.pending:
            return "이미 분석 중이거나 대기 중인 요청이 있습니다."
        if user in self.cooldown:
            return f"{math.ceil(self.cooldown[user] - now)}초 후 다시 시도하세요."
        if len(self.pending) >= 4:
            return "대기열이 가득 찼습니다. 잠시 후 다시 시도하세요."

    async def interaction_check(self, interaction):
        users = self.settings.users
        if interaction.guild_id == self.settings.guild and (not users or interaction.user.id in users):
            return True
        await interaction.response.send_message("이 서버 또는 계정에는 사용 권한이 없습니다.", ephemeral=True)
        return False

    async def analyze(self, interaction, action, file, code=None, **kwargs):
        if action == "trace" and interaction.user.id not in self.settings.trace_users:
            await interaction.response.send_message("격리 실행 권한이 없습니다.", ephemeral=True)
            return
        user = interaction.user.id
        reason = self.refusal(user)
        if reason:
            await interaction.response.send_message(reason, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=False, thinking=True)
        await self.deliver(interaction.edit_original_response, "attachments", interaction.filesize_limit,
                           action, file, code, user_id=user, **kwargs)

    async def deliver(self, send, attachment_key, limit, action, file, code, *, user_id, **kwargs):
        # Recheck after defer. Reserve synchronously before yielding to another request.
        reason = self.refusal(user_id)
        if reason:
            await send(content=reason)
            return
        self.pending.add(user_id)
        try:
            async with self.slot:
                filename, data = await read_input(action, file, code)
                task = asyncio.create_task(asyncio.to_thread(run_job, action, filename, data, limit, **kwargs))
                try:
                    result = await asyncio.shield(task)
                except asyncio.CancelledError:
                    # Cancelling the waiter cannot stop an already running thread.
                    await asyncio.gather(task, return_exceptions=True)
                    raise
        except RequestError as exc:
            await send(content=str(exc))
            return
        finally:
            self.pending.remove(user_id)
            self.cooldown[user_id] = monotonic() + 5
        reply = result_reply(result)
        attachments = []
        if "content" not in reply or any(name.endswith(".zip") for name in result.files):
            attachments = [discord.File(BytesIO(raw), filename=name) for name, raw in result.files.items()]
            reply[attachment_key] = attachments
        try:
            await send(**reply)
        except discord.HTTPException:
            await send(content="결과를 보낼 수 없습니다. 첨부 권한과 용량을 확인하세요.")
        finally:
            for attachment in attachments:
                attachment.close()

    @app_commands.command(description="흐름 주석을 붙인 Lua 코드 보기")
    @app_commands.describe(file=SOURCE, code=CODE, output=OUTPUT)
    async def flow(self, interaction: discord.Interaction, file: discord.Attachment | None = None,
                   code: str | None = None, output: Output = "code"):
        await self.analyze(interaction, "flow", file, code, full=output == "full")

    @app_commands.command(description="Lua 코드 정리와 복원")
    @app_commands.describe(file=SOURCE, code=CODE, output=OUTPUT,
                           options="원하는 기능만 공백으로 구분 · rename cff decompile")
    @app_commands.autocomplete(options=suggest_options)
    async def deobfuscate(self, interaction: discord.Interaction, file: discord.Attachment | None = None,
                          code: str | None = None, options: str = "", output: Output = "code"):
        names = option_names(options)
        if any(name not in FLAGS for name in names):
            await interaction.response.send_message(
                "`rename`, `cff`, `decompile` 중 원하는 이름만 입력하세요. 예시 `rename cff`", ephemeral=True)
            return
        await self.analyze(interaction, "deobfuscate", file, code,
                           options={FLAGS[name]: True for name in names}, full=output == "full")

    @app_commands.command(description="실행 없이 Luau 문법 검사")
    @app_commands.describe(file=SOURCE, code=CODE)
    async def check(self, interaction: discord.Interaction, file: discord.Attachment | None = None,
                    code: str | None = None):
        await self.analyze(interaction, "check", file, code)

    @app_commands.command(description="저장된 luaRE 이벤트 로그를 HTML 보고서로 변환해 ZIP으로 받기")
    @app_commands.describe(file="luaRE에서 내보낸 .jsonl 또는 .ndjson 파일 (최대 16 MiB)")
    async def report(self, interaction: discord.Interaction, file: discord.Attachment):
        await self.analyze(interaction, "report", file)

    @app_commands.command(description="격리 실행 후 로깅된 코드 보기")
    @app_commands.describe(runtime="코드를 실행할 격리 런타임", file=SOURCE, code=CODE,
                           mode="기본 Clean · 세부 연산 Detailed · 실행 순서 Trace", output=OUTPUT)
    @app_commands.choices(mode=[app_commands.Choice(name=f"{m.title()} · {label}", value=m)
                                for m, label in MODES.items()])
    async def trace(self, interaction: discord.Interaction, runtime: Literal["Luau", "Lua 5.3"] = "Luau",
                    file: discord.Attachment | None = None, code: str | None = None,
                    mode: str = "clean", output: Output = "code"):
        target = {"Luau": "isolated-luau", "Lua 5.3": "isolated-53"}[runtime]
        await self.analyze(interaction, "trace", file, code, runtime=target, mode=mode, full=output == "full")

    @app_commands.command(description="봇 응답과 Discord 게이트웨이 지연 시간 확인")
    async def ping(self, interaction: discord.Interaction):
        latency = interaction.client.latency
        message = f"Pong! · {latency * 1000:.0f} ms" if math.isfinite(latency) else "Pong!"
        await interaction.response.send_message(message, ephemeral=False)

    @app_commands.command(description="명령어와 파일 형식 확인")
    async def help(self, interaction: discord.Interaction):
        allowed = interaction.user.id in self.settings.trace_users
        message = (
            "**luaRE**  ·  `file` 첨부 또는 `code` 직접 입력\n\n"
            "결과는 채널에 공개됩니다. 민감한 코드는 올리지 마세요.\n"
            "메시지 앱 → luaRE 또는 파일·코드 블록에 답장으로 `@luaRE trace`\n\n"
            "`ping`  연결 확인\n"
            "`flow`  흐름 주석\n"
            "`deobfuscate`  코드 정리 · `options:rename cff`\n"
            "`check`  Luau 문법 검사\n"
            f"`trace`  격리 실행 · {'사용 가능' if allowed else '권한 없음'}\n"
            "`mode`  Clean · Detailed · Trace  /  `@luaRE detailed`\n"
            "`report`  JSONL → HTML\n\n"
            "`output:full`  코드와 보고서를 ZIP으로 받기\n"
            "`options`  이름 정리 `rename` · 제어 흐름 `cff` · VM 복원 `decompile`"
        )
        await interaction.response.send_message(message, ephemeral=False)


class Client(discord.Client):
    def __init__(self, settings):
        if not settings.users:
            LOG.warning("LUARE_USER_IDS is empty. All members of the configured server can request analysis.")
        intents = discord.Intents.none()
        intents.guilds = intents.guild_messages = True
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.server = discord.Object(id=settings.guild)
        self.tree = app_commands.CommandTree(self)
        self.commands = LuaRE(settings)
        self.tree.add_command(self.commands, guild=self.server)
        self.tree.add_command(app_commands.ContextMenu(name="luaRE", callback=self.message_menu), guild=self.server)
        self.tree.on_error = self.command_error

    async def message_menu(self, interaction: discord.Interaction, message: discord.Message):
        if not await self.commands.interaction_check(interaction):
            return
        try:
            file, code = message_source(message)
            if not file and not code:
                raise RequestError("파일이나 Lua 코드 블록이 있는 원본 메시지를 선택하세요.")
        except RequestError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        view = ActionMenu(self.commands, interaction.user.id, file, code)
        await interaction.response.send_message("작업 선택 · 결과는 채널에 공개됩니다.", view=view, ephemeral=True)

    async def on_message(self, message):
        if (not self.user or message.author.bot or message.webhook_id or not message.guild
                or message.guild.id != self.server.id):
            return
        users = self.commands.settings.users
        if users and message.author.id not in users:
            return
        match = re.match(rf"^\s*<@!?{self.user.id}>(?=\s|$)", message.content)
        if not match:
            return
        args = option_names(message.content[match.end():].partition("```")[0])
        if args and args[0] in {"clean", "detailed", "raw"}:
            args = ["trace", "trace" if args[0] == "raw" else args[0], *args[1:]]
        try:
            if args and args[0] in {"trace", "trace53"} and message.author.id not in self.commands.settings.trace_users:
                raise RequestError("격리 실행 권한이 없습니다.")
            file, code = await resolve_source(message)
            if not args:
                view = ActionMenu(self.commands, message.author.id, file, code)
                await message.reply("작업 선택 · 결과는 채널에 공개됩니다.", view=view, mention_author=False)
                return
            action, kwargs = command_args(args[0], args[1:], file)
        except RequestError as exc:
            await message.reply(str(exc), mention_author=False)
            return

        async def send(**reply):
            await message.reply(mention_author=False, **reply)

        async with message.channel.typing():
            await self.commands.deliver(send, "files", message.guild.filesize_limit, action, file, code, user_id=message.author.id, **kwargs)

    async def setup_hook(self):
        await self.tree.sync(guild=self.server)
        LOG.info("Registered /luare in server %s", self.server.id)

    async def command_error(self, interaction, error):
        LOG.error("Command failed (%s)", type(getattr(error, "original", error)).__name__)
        message = "요청을 처리하지 못했습니다. 잠시 후 다시 시도하세요."
        if interaction.response.is_done():
            await interaction.edit_original_response(content=message)
        else:
            await interaction.response.send_message(message, ephemeral=False)


if __name__ == "__main__":
    load_dotenv(Path(__file__).with_name(".env"), interpolate=False)
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("discord-bot/.env 파일에 DISCORD_TOKEN을 입력하세요.")
    try:
        settings = Settings.read()
    except ValueError as exc:
        raise SystemExit(str(exc))
    Client(settings).run(token)
