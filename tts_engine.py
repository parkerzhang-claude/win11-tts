# Win11TTS - 合成引擎（在线 Edge TTS / 离线 Windows 本地语音）
# Claude 2026-12-09 10:50 +08
"""双引擎合成。本模块不碰 GUI，所有函数都在后台线程里调用。

在线：edge-tts（微软 Edge 在线语音，无需 Key，无 SLA）
离线：Windows SAPI 5（win32com）+ Windows 本地语音 WinRT（OneCore，音色更多）
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import os
import tempfile
import time
from pathlib import Path

log = logging.getLogger("win11tts.engine")

def data_dir() -> Path:
    """GUI、CLI、MCP 共用的数据目录：%LOCALAPPDATA%\\Win11TTS\\data。
    claude-root-minipc 2026-12-10 12:40 +08"""
    base = os.environ.get("LOCALAPPDATA")
    if not base:  # 只有非 Windows 开发机会走到这里
        base = str(Path.home() / ".local" / "share")
    return Path(base) / "Win11TTS" / "data"


# ---------------------------------------------------------------- 常量 / 预设

# 语言选项 -> (locale 前缀, 显示名)。"MULTI" 为混读虚拟语言。
LANGUAGES = [
    ("zh-CN", "简体中文"),
    ("zh-TW", "台湾普通话"),
    ("zh-HK", "香港粤语"),
    ("en-US", "美式英语"),
    ("en-GB", "英式英语"),
    ("MULTI", "多语言 / 中英混读"),
]

# 角色音色预设。voice 必须是服务真实存在的 ShortName；运行时若服务未返回该音色，
# 预设自动隐藏，不伪装。标签来自微软 VoiceTag，不是臆造的人设。
PRESETS = [
    # (显示名, 在线 ShortName, 性别, 预设所属语言)
    ("温柔知性·熟女（晓晓）", "zh-CN-XiaoxiaoNeural", "Female", "zh-CN"),
    ("活泼萝莉（晓伊）", "zh-CN-XiaoyiNeural", "Female", "zh-CN"),
    ("台妹甜音（晓臻）", "zh-TW-HsiaoChenNeural", "Female", "zh-TW"),
    ("东北幽默妹（晓北）", "zh-CN-liaoning-XiaobeiNeural", "Female", "zh-CN"),
    ("陕西姑娘（晓妮）", "zh-CN-shaanxi-XiaoniNeural", "Female", "zh-CN"),
    ("粤语女声（晓佳）", "zh-HK-HiuGaaiNeural", "Female", "zh-HK"),
    ("阳光青年（云希）", "zh-CN-YunxiNeural", "Male", "zh-CN"),
    ("新闻播音（云扬）", "zh-CN-YunyangNeural", "Male", "zh-CN"),
    ("激情解说（云健）", "zh-CN-YunjianNeural", "Male", "zh-CN"),
    ("少年童声（云夏）", "zh-CN-YunxiaNeural", "Male", "zh-CN"),
    ("粤语男声（云龙）", "zh-HK-WanLungNeural", "Male", "zh-HK"),
    ("混读女声（Ava）", "en-US-AvaMultilingualNeural", "Female", "MULTI"),
    ("混读男声（Andrew）", "en-US-AndrewMultilingualNeural", "Male", "MULTI"),
    ("混读女声（Emma）", "en-US-EmmaMultilingualNeural", "Female", "MULTI"),
    ("混读男声（Brian）", "en-US-BrianMultilingualNeural", "Male", "MULTI"),
]

# 没有缓存、也拉不到列表时的内置候选（可用性以服务返回为准）
FALLBACK_VOICES = [
    {"ShortName": "zh-CN-XiaoxiaoNeural", "Gender": "Female", "Locale": "zh-CN",
     "FriendlyName": "Xiaoxiao", "Personalities": "Warm"},
    {"ShortName": "zh-CN-XiaoyiNeural", "Gender": "Female", "Locale": "zh-CN",
     "FriendlyName": "Xiaoyi", "Personalities": "Lively"},
    {"ShortName": "zh-CN-YunxiNeural", "Gender": "Male", "Locale": "zh-CN",
     "FriendlyName": "Yunxi", "Personalities": "Sunshine"},
    {"ShortName": "zh-CN-YunyangNeural", "Gender": "Male", "Locale": "zh-CN",
     "FriendlyName": "Yunyang", "Personalities": "Professional"},
    {"ShortName": "en-US-AriaNeural", "Gender": "Female", "Locale": "en-US",
     "FriendlyName": "Aria", "Personalities": "Positive"},
    {"ShortName": "en-US-AvaMultilingualNeural", "Gender": "Female", "Locale": "en-US",
     "FriendlyName": "Ava Multilingual", "Personalities": "Expressive"},
    {"ShortName": "en-US-AndrewMultilingualNeural", "Gender": "Male", "Locale": "en-US",
     "FriendlyName": "Andrew Multilingual", "Personalities": "Confident"},
]

# SAPI 的 Language 属性是十六进制 LCID，可能多个用 ';' 分隔
LCID_TO_LOCALE = {
    "804": "zh-CN", "1004": "zh-SG", "404": "zh-TW", "c04": "zh-HK", "1404": "zh-MO",
    "409": "en-US", "809": "en-GB", "c09": "en-AU", "1009": "en-CA", "1409": "en-NZ",
    "411": "ja-JP", "412": "ko-KR",
}


class EngineError(Exception):
    """引擎自身的失败（网络、服务、音色、合成），区别于用户取消。"""

    def __init__(self, message: str, kind: str = "engine"):
        super().__init__(message)
        self.kind = kind  # network / service / voice / audio / engine


# ------------------------------------------------------------ 在线 Edge TTS

def _fmt_rate(rate_pct: int) -> str:
    return f"{rate_pct:+d}%"


def _fmt_pitch(pitch_hz: int) -> str:
    return f"{pitch_hz:+d}Hz"


def online_timeout(text: str) -> int:
    """整体合成上限：随文本长度扩展，避免固定超时切断长文。

    实测：zh-CN 单语音色 804 字约 9 秒，但多语言音色（Ava/Andrew）明显更慢，
    538 字曾经 26 秒还没回来。所以基数和每字预算都放宽，宁可多等不要误判成故障
    ——误判会触发 30 秒冷却，让后面几次朗读都走离线。
    """
    return max(45, 25 + math.ceil(len(text) / 12))


def _communicate_kwargs(voice: str, rate_pct: int, pitch_hz: int) -> dict:
    """按实际安装的 edge-tts 版本决定能传哪些参数。"""
    import edge_tts

    kwargs: dict[str, object] = {
        "voice": voice, "rate": _fmt_rate(rate_pct), "pitch": _fmt_pitch(pitch_hz)}
    try:
        params = inspect.signature(edge_tts.Communicate.__init__).parameters
    except (TypeError, ValueError):
        return kwargs
    if "connect_timeout" in params:
        kwargs["connect_timeout"] = 8
    if "receive_timeout" in params:
        kwargs["receive_timeout"] = 15
    return {k: v for k, v in kwargs.items() if k in params or k == "voice"}


async def _save_online(text: str, path: Path, voice: str, rate_pct: int, pitch_hz: int) -> None:
    import edge_tts

    kwargs = _communicate_kwargs(voice, rate_pct, pitch_hz)
    comm = edge_tts.Communicate(text, **kwargs)
    await comm.save(str(path))


def synthesize_online(text: str, path: Path, voice: str, rate_pct: int = 0,
                      pitch_hz: int = 0) -> Path:
    """同步包装：在后台线程里跑一个独立 event loop。失败抛 EngineError。"""
    timeout = online_timeout(text)

    async def runner():
        await asyncio.wait_for(_save_online(text, path, voice, rate_pct, pitch_hz), timeout)

    t0 = time.monotonic()
    try:
        asyncio.run(runner())
    except asyncio.TimeoutError as exc:
        log.error("在线合成超时：voice=%s chars=%d timeout=%ds", voice, len(text), timeout)
        raise EngineError(f"在线合成超时（>{timeout}s）", "network") from exc
    except Exception as exc:  # noqa: BLE001 - 在线侧异常类型随版本变化，统一归类
        kind = "network" if _looks_like_network(exc) else "service"
        log.error("在线合成失败：voice=%s chars=%d kind=%s exc=%s",
                  voice, len(text), kind, type(exc).__name__)
        raise EngineError(f"在线合成失败：{type(exc).__name__}", kind) from exc

    if not path.exists() or path.stat().st_size < 1024:
        log.error("在线服务返回空音频：voice=%s chars=%d", voice, len(text))
        raise EngineError("在线服务未返回有效音频", "service")
    log.info("在线合成完成：voice=%s chars=%d %.2fs %.0fKB",
             voice, len(text), time.monotonic() - t0, path.stat().st_size / 1024)
    return path


def _looks_like_network(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    return any(k in name for k in ("timeout", "connect", "dns", "ssl", "clientconnector",
                                   "socket", "oserror", "servicedisconnected"))


def list_online_voices() -> list[dict]:
    """拉取在线音色列表。只在后台线程调用。失败抛 EngineError。"""
    import edge_tts

    async def runner():
        return await asyncio.wait_for(edge_tts.list_voices(), 20)

    try:
        raw = asyncio.run(runner())
    except Exception as exc:  # noqa: BLE001
        raise EngineError(f"获取在线音色失败：{type(exc).__name__}", "network") from exc

    out = []
    for v in raw:
        tag = v.get("VoiceTag") or {}
        personalities = tag.get("VoicePersonalities") or []
        out.append({
            "ShortName": v.get("ShortName", ""),
            "Gender": v.get("Gender", ""),
            "Locale": v.get("Locale", ""),
            "FriendlyName": (v.get("FriendlyName") or "").replace(
                "Microsoft ", "").replace(" Online (Natural)", ""),
            "Personalities": ",".join(personalities),
        })
    return [v for v in out if v["ShortName"]]


def save_voice_cache(path: Path, voices: list[dict]) -> None:
    """原子写入缓存，失败不影响主流程。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(voices, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("写入音色缓存失败：%s", type(exc).__name__)


def load_voice_cache(path: Path) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list) and data:
            return [v for v in data if isinstance(v, dict) and v.get("ShortName")]
    except (OSError, ValueError) as exc:
        log.warning("音色缓存不可用：%s", type(exc).__name__)
    return []


def filter_online(voices: list[dict], lang: str, gender: str) -> list[dict]:
    """lang 为 'MULTI' 时取多语言系列（ShortName 含 MultilingualNeural）。"""
    if lang == "MULTI":
        picked = [v for v in voices if "MultilingualNeural" in v["ShortName"]]
    else:
        picked = [v for v in voices if v["Locale"] == lang]
    if gender in ("Male", "Female"):
        picked = [v for v in picked if v["Gender"] == gender]
    return sorted(picked, key=lambda v: v["ShortName"])


def online_label(v: dict) -> str:
    extra = f" · {v['Personalities']}" if v.get("Personalities") else ""
    return f"{v['ShortName']}  —  {v.get('FriendlyName') or ''}{extra}".strip()


# --------------------------------------------------- 离线：Windows 本地语音
# 两条枚举路径：
#   sapi:<token id>   经典 SAPI 5（win32com）
#   winrt:<voice id>  Windows 本地语音（OneCore），音色通常更多

def _sapi_locales(lang_attr: str) -> list[str]:
    out = []
    for part in (lang_attr or "").split(";"):
        part = part.strip().lower().lstrip("0")
        if part in LCID_TO_LOCALE:
            out.append(LCID_TO_LOCALE[part])
    return out


def _list_sapi_voices() -> list[dict]:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        # 枚举放在内层函数里：返回时 speaker/token 等 COM 对象已释放，
        # 再 CoUninitialize，否则 pywin32 会在 stderr 打 "releasing IUnknown" 警告
        return _enum_sapi_voices(win32com.client)
    finally:
        pythoncom.CoUninitialize()


def _enum_sapi_voices(client) -> list[dict]:
    voices = []
    speaker = client.Dispatch("SAPI.SpVoice")
    for token in speaker.GetVoices():
        try:
            desc = token.GetDescription()
        except Exception:  # noqa: BLE001 - 坏 token 跳过，不让枚举整体失败
            continue
        try:
            lang_attr = token.GetAttribute("Language")
        except Exception:  # noqa: BLE001
            lang_attr = ""
        try:
            gender = token.GetAttribute("Gender")
        except Exception:  # noqa: BLE001
            gender = ""
        voices.append({
            "key": "sapi:" + token.Id,
            "id": token.Id,
            "backend": "sapi",
            "name": desc,
            "locales": _sapi_locales(lang_attr),
            "gender": (gender or "").capitalize(),
        })
    return voices


def _list_winrt_voices() -> list[dict]:
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer, VoiceGender

    voices = []
    # pywinrt 4.x 把 WinRT 静态属性映射成类属性 all_voices（不是 get_all_voices）
    for info in SpeechSynthesizer.all_voices:
        gender = "Male" if info.gender == VoiceGender.MALE else "Female"
        voices.append({
            "key": "winrt:" + info.id,
            "id": info.id,
            "backend": "winrt",
            "name": f"{info.display_name}（本地语音）",
            "locales": [info.language] if info.language else [],
            "gender": gender,
        })
    return voices


def list_offline_voices() -> tuple[list[dict], list[str]]:
    """返回 (音色列表, 问题说明)。两条路径分别失败都不影响另一条。"""
    voices: list[dict] = []
    problems: list[str] = []
    for name, fn in (("SAPI 5", _list_sapi_voices), ("Windows 本地语音", _list_winrt_voices)):
        try:
            voices.extend(fn())
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{name} 枚举失败：{type(exc).__name__}")
            log.warning("%s 枚举失败：%s", name, type(exc).__name__)
    # 同一音色可能两条路径都出现（如 Huihui），按名称去重，保留 SAPI 版本
    seen, uniq = set(), []
    for v in voices:
        tag = v["name"].replace("（本地语音）", "").strip().lower()
        if tag in seen:
            continue
        seen.add(tag)
        uniq.append(v)
    return uniq, problems


def match_offline_voice(voices: list[dict], lang: str, gender: str,
                        preferred_key: str | None = None) -> tuple[dict | None, str]:
    """按文档优先级匹配离线音色。返回 (音色, 说明)；匹配不到返回 (None, 原因)。"""
    if preferred_key:
        for v in voices:
            if v["key"] == preferred_key:
                return v, "使用指定离线音色"
    if not voices:
        return None, "系统没有可用的本地语音"

    target = "en-US" if lang == "MULTI" else lang
    base = target.split("-")[0]
    # 粤语单独成基础语言，禁止和普通话无提示互换
    if target == "zh-HK":
        base = "zh-HK"

    def same_locale(v):
        return target in v["locales"]

    def same_base(v):
        if base == "zh-HK":
            return any(loc in ("zh-HK", "zh-MO") for loc in v["locales"])
        return any(loc.split("-")[0] == base and loc not in ("zh-HK", "zh-MO")
                   for loc in v["locales"])

    for pred, note in ((lambda v: same_locale(v) and v["gender"] == gender, "同语言同性别"),
                       (same_locale, "同语言（性别不同）"),
                       (lambda v: same_base(v) and v["gender"] == gender, "同语系同性别"),
                       (same_base, "同语系")):
        if gender not in ("Male", "Female") and note.endswith("同性别"):
            continue
        hit = [v for v in voices if pred(v)]
        if hit:
            return hit[0], note
    return None, f"没有 {target} 的本地语音，请在 设置 → 时间和语言 → 语音 中添加语音包"


def _synthesize_sapi(text: str, path: Path, voice_id: str | None, rate_pct: int) -> None:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    speaker = stream = selected = None
    try:
        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        if voice_id:
            for token in speaker.GetVoices():
                if token.Id == voice_id:
                    selected = token
                    break
            if selected is None:
                raise EngineError("指定的本地音色不可用", "voice")
            speaker.Voice = selected
        speaker.Rate = max(-10, min(10, round(rate_pct / 10)))
        speaker.Volume = 100
        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Format.Type = 22  # SAFT22kHz16BitMono
        stream.Open(str(path), 3, False)  # SSFMCreateForWrite
        speaker.AudioOutputStream = stream
        speaker.Speak(text, 16)  # SVSFIsNotXML
    finally:
        try:
            if stream is not None:
                stream.Close()
        finally:
            selected = speaker = stream = None  # noqa: F841 - 本线程内释放 COM
            pythoncom.CoUninitialize()


def _synthesize_winrt(text: str, path: Path, voice_id: str | None, rate_pct: int) -> None:
    import pythoncom
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    from winrt.windows.storage.streams import DataReader

    pythoncom.CoInitialize()
    try:
        async def runner():
            synth = SpeechSynthesizer()
            if voice_id:
                for info in SpeechSynthesizer.all_voices:
                    if info.id == voice_id:
                        synth.voice = info
                        break
                else:
                    raise EngineError("指定的本地音色不可用", "voice")
            synth.options.speaking_rate = max(0.5, min(3.0, 1.0 + rate_pct / 100.0))
            stream = await synth.synthesize_text_to_stream_async(text)
            size = int(stream.size)
            reader = DataReader(stream.get_input_stream_at(0))
            await reader.load_async(size)
            # pywinrt 的 read_bytes 要传入可写缓冲区，传长度会 TypeError
            buf = bytearray(size)
            reader.read_bytes(buf)
            path.write_bytes(bytes(buf))

        asyncio.run(runner())
    finally:
        pythoncom.CoUninitialize()


def synthesize_offline(text: str, path: Path, voice: dict | None, rate_pct: int = 0) -> Path:
    """在后台线程内完成 COM 初始化/调用/释放，不跨线程传 COM 对象。"""
    backend = (voice or {}).get("backend", "sapi")
    voice_id = (voice or {}).get("id")
    try:
        if backend == "winrt":
            _synthesize_winrt(text, path, voice_id, rate_pct)
        else:
            _synthesize_sapi(text, path, voice_id, rate_pct)
    except EngineError as exc:
        log.error("本地合成失败：backend=%s voice=%s chars=%d %s",
                  backend, voice_id, len(text), exc)
        raise
    except Exception as exc:  # noqa: BLE001
        log.error("本地合成异常：backend=%s voice=%s chars=%d exc=%s",
                  backend, voice_id, len(text), type(exc).__name__)
        raise EngineError(f"本地合成失败：{type(exc).__name__}", "engine") from exc

    if not path.exists() or path.stat().st_size < 1024:
        log.error("本地引擎输出为空：backend=%s voice=%s chars=%d",
                  backend, voice_id, len(text))
        raise EngineError("本地引擎未生成有效音频", "engine")
    log.info("本地合成完成：backend=%s voice=%s chars=%d %.0fKB",
             backend, voice_id, len(text), path.stat().st_size / 1024)
    return path
