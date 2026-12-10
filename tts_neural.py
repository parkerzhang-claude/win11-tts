# Win11TTS - 离线神经音色引擎（Kokoro ONNX，完全本地，无网络）
# Claude 2026-12-09 11:10 +08
"""离线神经合成。模型文件放 Win11TTS\\models，首次加载约占 400MB 内存。

音色命名：zf_* 中文女声，zm_* 中文男声，af_/am_ 美式，bf_/bm_ 英式。
模型缺失或加载失败时本模块所有函数抛 EngineError，由上层降级到系统语音。
"""

from __future__ import annotations

import logging
import sys
import threading
import wave
from pathlib import Path

import tts_g2p
from tts_engine import EngineError

log = logging.getLogger("win11tts.neural")

MODEL_DIR = Path(__file__).parent / "models"
MODEL_FILE = MODEL_DIR / "kokoro-v1.0.onnx"
VOICES_FILE = MODEL_DIR / "voices-v1.0.bin"

# 角色预设 -> (显示名, 音色 id, 性别, 语言)
NEURAL_PRESETS = [
    ("温柔知性·熟女（晓晓·神经）", "zf_xiaoxiao", "Female", "zh-CN"),
    ("活泼萝莉（晓伊·神经）", "zf_xiaoyi", "Female", "zh-CN"),
    ("东北幽默妹（晓北·神经）", "zf_xiaobei", "Female", "zh-CN"),
    ("陕西姑娘（晓妮·神经）", "zf_xiaoni", "Female", "zh-CN"),
    ("阳光青年（云希·神经）", "zm_yunxi", "Male", "zh-CN"),
    ("新闻播音（云扬·神经）", "zm_yunyang", "Male", "zh-CN"),
    ("激情解说（云健·神经）", "zm_yunjian", "Male", "zh-CN"),
    ("少年童声（云夏·神经）", "zm_yunxia", "Male", "zh-CN"),
    ("美式女声（Heart·神经）", "af_heart", "Female", "en-US"),
    ("美式男声（Michael·神经）", "am_michael", "Male", "en-US"),
    ("英式女声（Emma·神经）", "bf_emma", "Female", "en-GB"),
    ("英式男声（George·神经）", "bm_george", "Male", "en-GB"),
]

# espeak 后端的语言代码：中文必须是 cmn（没有 "zh"）
_LANG_CODE = {"zh-CN": "cmn", "zh-TW": "cmn", "zh-HK": "cmn",
              "en-US": "en-us", "en-GB": "en-gb", "MULTI": "cmn"}

# Kokoro 音色 id 前缀 -> 语言。**没列出的前缀一律视为"其他语言"，不能当通用音色**：
# em_/ef_ 是西班牙语，ff_ 法语，hf_/hm_ 印地语，if_/im_ 意大利语，
# jf_/jm_ 日语，pf_/pm_ 葡萄牙语。漏映射会导致选中文男声时跳出 em_alex（西语）。
_VOICE_PREFIX_LANG = {
    "zf": "zh-CN", "zm": "zh-CN",
    "af": "en-US", "am": "en-US",
    "bf": "en-GB", "bm": "en-GB",
    "ef": "es-ES", "em": "es-ES",
    "ff": "fr-FR",
    "hf": "hi-IN", "hm": "hi-IN",
    "if": "it-IT", "im": "it-IT",
    "jf": "ja-JP", "jm": "ja-JP",
    "pf": "pt-BR", "pm": "pt-BR",
}

_lock = threading.Lock()
_model = None          # 懒加载后缓存，避免每次朗读重新载入 310MB 模型
_voice_ids: list[str] = []


def available() -> bool:
    # 打包发行版不含 Kokoro 依赖，本机即使有模型文件也禁用（V06 §2）
    if getattr(sys, "frozen", False):
        return False
    return MODEL_FILE.exists() and VOICES_FILE.exists()


def _load():
    """加载模型。只在持有 _lock 时调用。"""
    global _model, _voice_ids
    if _model is not None:
        return _model
    if not available():
        raise EngineError("神经音色模型未下载（models 目录为空）", "model")
    try:
        from kokoro_onnx import Kokoro
    except Exception as exc:  # noqa: BLE001
        raise EngineError(f"神经引擎依赖缺失：{type(exc).__name__}", "model") from exc
    try:
        _model = Kokoro(str(MODEL_FILE), str(VOICES_FILE))
        _voice_ids = sorted(_model.get_voices())
    except Exception as exc:  # noqa: BLE001
        _model = None
        raise EngineError(f"神经模型加载失败：{type(exc).__name__}", "model") from exc
    log.info("神经模型已加载，音色 %d 个", len(_voice_ids))
    return _model


def list_voices() -> list[dict]:
    """返回可用神经音色（模型缺失时返回空列表，不抛异常，供界面灰显）。"""
    if not available():
        return []
    try:
        with _lock:
            _load()
    except EngineError as exc:
        log.warning("神经音色不可用：%s", exc)
        return []
    out = []
    labels = {v[1]: v[0] for v in NEURAL_PRESETS}
    for vid in _voice_ids:
        prefix = vid[:2]
        lang = _VOICE_PREFIX_LANG.get(prefix, "")
        gender = "Female" if prefix[1] == "f" else "Male"
        out.append({
            "key": "neural:" + vid,
            "id": vid,
            "backend": "neural",
            "name": labels.get(vid, vid),
            "locales": [lang] if lang else [],
            "gender": gender,
        })
    return out


def match_voice(voices: list[dict], lang: str, gender: str,
                preferred_key: str | None = None) -> tuple[dict | None, str]:
    if preferred_key:
        for v in voices:
            if v["key"] == preferred_key:
                return v, "使用指定神经音色"
    if not voices:
        return None, "神经音色不可用"
    # 粤语、台湾普通话没有专属神经音色，统一用普通话音色，并在界面说明
    target = {"zh-TW": "zh-CN", "zh-HK": "zh-CN", "MULTI": "zh-CN"}.get(lang, lang)
    note = "普通话神经音色代读（无专属粤语/台湾音色）" if target != lang else "同语言同性别"
    for pred, n in ((lambda v: target in v["locales"] and v["gender"] == gender, note),
                    (lambda v: target in v["locales"], "同语言（性别不同）")):
        hit = [v for v in voices if pred(v)]
        if hit:
            return hit[0], n
    return None, f"没有 {target} 的神经音色"


def synthesize(text: str, path: Path, voice: dict | None, rate_pct: int = 0) -> Path:
    """合成 WAV。rate_pct -50..+50 映射到 speed 0.5..1.5。"""
    vid = (voice or {}).get("id") or "zf_xiaoxiao"
    lang_codes = (voice or {}).get("locales") or ["zh-CN"]
    lang = _LANG_CODE.get(lang_codes[0], "cmn")
    speed = max(0.5, min(1.5, 1.0 + rate_pct / 100.0))
    # 只要文本里有汉字就走混合 G2P：英文音色如果用 espeak 英文后端读中文，
    # 会把汉字当生词乱念（实测同一句话 12.7 秒 vs 正常 5 秒）。
    need_mixed = lang == "cmn" or tts_g2p.analyze(text)["zh"] > 0
    g2p = tts_g2p.to_phonemes(text) if need_mixed else None
    phonemes = g2p.phonemes if g2p else None
    if g2p and not g2p.ok:
        log.warning("神经合成的音素覆盖不全：%s", g2p.summary())
    try:
        with _lock:
            model = _load()
            if phonemes:
                samples, sample_rate = model.create(
                    phonemes, voice=vid, speed=speed, is_phonemes=True)
            else:
                samples, sample_rate = model.create(
                    text, voice=vid, speed=speed, lang=lang)
    except EngineError as exc:
        log.error("神经合成失败：voice=%s chars=%d %s", vid, len(text), exc)
        raise
    except Exception as exc:  # noqa: BLE001
        log.error("神经合成异常：voice=%s chars=%d phonemes=%s exc=%s",
                  vid, len(text), bool(phonemes), type(exc).__name__)
        raise EngineError(f"神经合成失败：{type(exc).__name__}", "engine") from exc

    try:
        import numpy as np

        pcm = np.clip(np.asarray(samples, dtype="float32"), -1.0, 1.0)
        pcm = (pcm * 32767.0).astype("<i2")
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(pcm.tobytes())
    except Exception as exc:  # noqa: BLE001
        log.error("神经音频写入失败：path=%s exc=%s", path.name, type(exc).__name__)
        raise EngineError(f"神经音频写入失败：{type(exc).__name__}", "engine") from exc

    if not path.exists() or path.stat().st_size < 1024:
        log.error("神经引擎输出为空：voice=%s chars=%d", vid, len(text))
        raise EngineError("神经引擎未生成有效音频", "engine")
    log.info("神经合成完成：voice=%s chars=%d %.0fKB 音素=%s",
             vid, len(text), path.stat().st_size / 1024, bool(phonemes))
    return path
