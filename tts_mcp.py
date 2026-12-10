# Win11TTS - MCP stdio 服务（标准库实现，入口：语音朗读-cli.exe --mcp）
# claude-root-minipc 2026-12-10 13:20 +08
"""最小 MCP 服务：初始化与版本协商、initialized 通知、ping、tools/list、tools/call。

工具：speak（朗读，不阻塞，返回时已开始播放）、synthesize（导出到
%LOCALAPPDATA%\\Win11TTS\\export，不覆盖）、list_voices（默认只查本机离线音色）。
默认 offline；只有显式 engine=online 才把文本发给微软 Edge 朗读服务。

stdout 只写换行分隔的 UTF-8 JSON-RPC 帧；其余一切输出（含第三方库的 print）都改走 stderr。
依据：MCP 2025-11-25 规范 basic/lifecycle、basic/transports、server/tools。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import tts_cli as cli
import tts_engine as te

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # 新的在前
MAX_LINE_BYTES = 1024 * 1024       # 单条请求上限，超过按解析错误处理
TOOL_TIMEOUT_S = 180               # 单次工具调用上限（合成 + 枚举）
EXPORT_MAX_CHARS = 20_000          # 导出上限；播放上限沿用 CLI 的 PLAY_LIMIT

log = logging.getLogger("win11tts.mcp")

_SCHEMA_VOICE = {
    "engine": {"type": "string", "enum": ["offline", "online"], "default": "offline",
               "description": "offline 用本机 SAPI/WinRT 语音；online 会把文本发送给微软 Edge 朗读服务"},
    "lang": {"type": "string", "default": "zh-CN", "description": "离线选声语言，如 zh-CN、en-US"},
    "gender": {"type": "string", "enum": ["All", "Male", "Female"], "default": "All"},
    "voice": {"type": "string",
              "description": "可选。离线填 list_voices 返回的 key；在线填 ShortName，如 zh-CN-YunxiNeural"},
    "rate": {"type": "integer", "minimum": -50, "maximum": 100, "default": 0,
             "description": "语速百分比"},
    "pitch": {"type": "integer", "minimum": -50, "maximum": 50, "default": 0,
              "description": "音高 Hz，仅 online 支持"},
    "clean": {"type": "boolean", "default": True,
              "description": "是否先做 Markdown 清洗（去掉标记、链接地址、代码块等）"},
}

TOOLS = [
    {
        "name": "speak",
        "title": "朗读文本",
        "description": (f"在这台 Windows 电脑上朗读文本或 Markdown（不超过 {cli.PLAY_LIMIT} 字）。"
                        "返回时已开始播放，不等播完；再次调用会打断上一段。"
                        "返回实际使用的后端、音色和音频时长。"),
        "inputSchema": {"type": "object", "required": ["text"], "additionalProperties": False,
                        "properties": {"text": {"type": "string", "description": "要朗读的文本或 Markdown"},
                                       **_SCHEMA_VOICE}},
    },
    {
        "name": "synthesize",
        "title": "导出音频文件",
        "description": (f"把文本或 Markdown 合成为音频文件（不超过 {EXPORT_MAX_CHARS} 字），"
                        "保存到 %LOCALAPPDATA%\\Win11TTS\\export，文件名自动生成、不覆盖。"
                        "离线产出 WAV，在线产出 MP3。返回文件路径、格式、时长、后端和音色。"),
        "inputSchema": {"type": "object", "required": ["text"], "additionalProperties": False,
                        "properties": {"text": {"type": "string", "description": "要合成的文本或 Markdown"},
                                       **_SCHEMA_VOICE}},
    },
    {
        "name": "list_voices",
        "title": "列出音色",
        "description": "列出本机离线音色（SAPI/WinRT）。include_online=true 时另外联网拉取在线音色列表。",
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
            "include_online": {"type": "boolean", "default": False},
            "lang": {"type": "string", "description": "可选，按语言过滤，如 zh-CN"}}},
    },
]
_TOOL_NAMES = {t["name"] for t in TOOLS}


class ToolInputError(Exception):
    """参数不合法：作为工具执行错误（isError）返回，让模型自己改参数重试。"""


class Server:
    def __init__(self, data: Path, out) -> None:
        self.data = data
        self.out = out                      # 真正的 stdout，只写协议帧
        self.work = data / "temp" / f"mcp{os.getpid()}"
        self.export_dir = data.parent / "export"
        self.initialized = False
        self.playing: Path | None = None    # 正在播放的临时文件，下次播放或退出时清理
        self.seq = 0

    # ------------------------------------------------------------ 传输
    def send(self, msg: dict) -> None:
        self.out.write(json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.out.flush()

    def reply(self, rid, result: dict) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    def error(self, rid, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def run(self, stdin) -> int:
        self.work.mkdir(parents=True, exist_ok=True)
        try:
            while True:
                line = stdin.readline(MAX_LINE_BYTES + 1)
                if not line:                # EOF：客户端关闭输入流，正常退出
                    break
                if len(line) > MAX_LINE_BYTES:
                    stdin.readline()        # 丢掉这一行剩余部分
                    self.error(None, -32700, "请求超过 1 MB 上限")
                    continue
                line = line.strip()
                if line:
                    self.handle_line(line)
        finally:
            self.stop_playback()
            shutil.rmtree(self.work, ignore_errors=True)
        log.info("MCP 服务结束")
        return cli.EXIT_OK

    def handle_line(self, line: str) -> None:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            self.error(None, -32700, "Parse error")
            return
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                return                      # 客户端对我们请求的响应；本服务不发请求，忽略
            self.error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
            return
        method, params = msg["method"], msg.get("params") or {}
        if "id" not in msg:                 # 通知：不回复
            if method == "notifications/initialized":
                self.initialized = True
            return
        rid = msg["id"]
        try:
            if method == "initialize":
                self.reply(rid, self.initialize(params))
            elif method == "ping":
                self.reply(rid, {})
            elif method == "tools/list":
                self.reply(rid, {"tools": TOOLS})
            elif method == "tools/call":
                self.call_tool(rid, params)
            else:
                self.error(rid, -32601, f"Method not found: {method}")
        except Exception as exc:  # noqa: BLE001 - 兜底：单个请求出错不拖垮服务
            log.exception("处理请求失败 method=%s", method)
            self.error(rid, -32603, f"Internal error: {type(exc).__name__}")

    # ------------------------------------------------------------ 协议
    def initialize(self, params: dict) -> dict:
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        client = (params.get("clientInfo") or {})
        log.info("initialize client=%s/%s asked=%s use=%s",
                 client.get("name"), client.get("version"), asked, version)
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "win11tts", "title": "Win11 语音朗读", "version": cli.version()},
            "instructions": ("在用户的 Windows 电脑上朗读文本或 Markdown。默认离线（本机语音），"
                             "只有 engine=online 才会把文本发给微软。长文用 synthesize 导出。"),
        }

    def call_tool(self, rid, params: dict) -> None:
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in _TOOL_NAMES:
            self.error(rid, -32602, f"Unknown tool: {name}")
            return
        if not isinstance(args, dict):
            self.error(rid, -32602, "arguments 必须是对象")
            return

        box: dict = {}

        def work():
            try:
                box["ok"] = getattr(self, f"tool_{name}")(args)
            except BaseException as exc:  # noqa: BLE001 - 交回主线程统一归类
                box["err"] = exc

        t0 = time.monotonic()
        worker = threading.Thread(target=work, name=f"tool-{name}", daemon=True)
        worker.start()
        worker.join(TOOL_TIMEOUT_S)
        if worker.is_alive():
            log.error("工具超时 name=%s >%ds", name, TOOL_TIMEOUT_S)
            self.reply(rid, _tool_error(f"{name} 超过 {TOOL_TIMEOUT_S} 秒未完成"))
            return
        err = box.get("err")
        if err is None:
            log.info("工具完成 name=%s %.2fs", name, time.monotonic() - t0)
            result = box["ok"]
            self.reply(rid, {"content": [{"type": "text",
                                          "text": json.dumps(result, ensure_ascii=False)}],
                             "structuredContent": result, "isError": False})
        elif isinstance(err, (ToolInputError, cli.CliError)):
            log.warning("工具失败 name=%s %s", name, err)
            self.reply(rid, _tool_error(str(err)))
        else:
            log.error("工具异常 name=%s exc=%s", name, type(err).__name__, exc_info=err)
            self.reply(rid, _tool_error(f"内部错误：{type(err).__name__}"))

    # ------------------------------------------------------------ 工具
    def _voice_args(self, args: dict, limit: int) -> tuple[str, dict]:
        allowed = set(_SCHEMA_VOICE) | {"text"}
        extra = set(args) - allowed
        if extra:
            raise ToolInputError(f"不认识的参数：{', '.join(sorted(extra))}")
        text = args.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ToolInputError("text 必须是非空字符串")
        opts = {
            "engine": _enum(args, "engine", ("offline", "online"), "offline"),
            "lang": _str(args, "lang", "zh-CN"),
            "gender": _enum(args, "gender", ("All", "Male", "Female"), "All"),
            "voice": _str(args, "voice", None),
            "rate": _int(args, "rate", -50, 100),
            "pitch": _int(args, "pitch", -50, 50),
        }
        clean = args.get("clean", True)
        if not isinstance(clean, bool):
            raise ToolInputError("clean 必须是布尔值")
        text = cli.prepare_text(text, clean=clean)
        if len(text) > limit:
            raise ToolInputError(f"清洗后 {len(text)} 字，超过 {limit} 字上限"
                                 + ("，长文请用 synthesize 导出" if limit == cli.PLAY_LIMIT else ""))
        return text, opts

    def _render(self, text: str, opts: dict) -> tuple[Path, dict]:
        self.seq += 1
        suffix = ".mp3" if opts["engine"] == "online" else ".wav"
        tmp = self.work / f"r{self.seq}{suffix}"
        info = cli.render(text, tmp, **opts)
        info["chars"] = len(text)
        log.info("合成完成 %s", info)
        return tmp, info

    def tool_speak(self, args: dict) -> dict:
        text, opts = self._voice_args(args, cli.PLAY_LIMIT)
        tmp, info = self._render(text, opts)
        try:
            import pygame
            self.stop_playback()
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.music.load(str(tmp))
            pygame.mixer.music.play()
        except Exception as exc:  # noqa: BLE001 - pygame 错误类型不稳定
            tmp.unlink(missing_ok=True)
            raise cli.CliError(f"播放失败：{type(exc).__name__}: {exc}", cli.EXIT_PLAY) from exc
        self.playing = tmp
        info["playing"] = True
        return info

    def tool_synthesize(self, args: dict) -> dict:
        text, opts = self._voice_args(args, EXPORT_MAX_CHARS)
        tmp, info = self._render(text, opts)
        self.export_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for n in range(1, 1000):
            target = self.export_dir / f"tts-{stamp}-{n:03d}{tmp.suffix}"
            try:
                with open(target, "xb") as dst, open(tmp, "rb") as src:  # x：已存在就换名，不覆盖
                    shutil.copyfileobj(src, dst)
                break
            except FileExistsError:
                continue
            except OSError:
                target.unlink(missing_ok=True)  # 写一半失败不留半成品
                raise
        else:
            raise cli.CliError("导出目录同一秒内文件过多", cli.EXIT_INPUT)
        tmp.unlink(missing_ok=True)
        info.update(file=str(target), format=tmp.suffix[1:])
        return info

    def tool_list_voices(self, args: dict) -> dict:
        extra = set(args) - {"include_online", "lang"}
        if extra:
            raise ToolInputError(f"不认识的参数：{', '.join(sorted(extra))}")
        include_online = args.get("include_online", False)
        if not isinstance(include_online, bool):
            raise ToolInputError("include_online 必须是布尔值")
        lang = _str(args, "lang", None)
        voices, problems = te.list_offline_voices()
        offline = [{"key": v["key"], "name": v["name"], "backend": v["backend"],
                    "locales": v["locales"], "gender": v["gender"]}
                   for v in voices if not lang or lang in v["locales"]]
        result: dict = {"offline": offline, "problems": problems}
        if include_online:
            try:
                online = te.list_online_voices()
            except te.EngineError as exc:
                raise cli.CliError(str(exc), cli.EXIT_ENGINE) from exc
            result["online"] = [{"voice": v["ShortName"], "name": v["FriendlyName"],
                                 "locale": v["Locale"], "gender": v["Gender"]}
                                for v in online if not lang or v["Locale"] == lang]
        return result

    def stop_playback(self) -> None:
        if self.playing is None:
            return
        try:
            import pygame
            if pygame.mixer.get_init():
                pygame.mixer.music.stop()
                pygame.mixer.music.unload()
        except Exception:  # noqa: BLE001 - 清理阶段不影响主流程
            log.warning("停止播放失败", exc_info=True)
        self.playing.unlink(missing_ok=True)
        self.playing = None


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _enum(args: dict, key: str, allowed: tuple, default: str) -> str:
    v = args.get(key, default)
    if v not in allowed:
        raise ToolInputError(f"{key} 只能是 {' / '.join(allowed)}")
    return v


def _str(args: dict, key: str, default):
    v = args.get(key, default)
    if v is not None and (not isinstance(v, str) or not v.strip()):
        raise ToolInputError(f"{key} 必须是非空字符串")
    return v


def _int(args: dict, key: str, lo: int, hi: int) -> int:
    v = args.get(key, 0)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ToolInputError(f"{key} 必须是 {lo}~{hi} 的整数")
    return v


def serve(data: Path) -> int:
    # 先把 sys.stdout 换成 stderr：之后任何库的 print/横幅都进 stderr，协议帧只走 proto
    proto = sys.stdout
    sys.stdout = sys.stderr
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING)
    stderr_handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logging.getLogger().addHandler(stderr_handler)
    log.info("MCP 服务启动 version=%s", cli.version())
    return Server(data, proto).run(sys.stdin)
