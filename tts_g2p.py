# Win11TTS - 文本到音素（G2P）独立模块 + 质量验证
# Claude 2026-12-09 13:05 +08
"""神经引擎的"翻译"层：文本 -> 音素串。

单独拆出来的原因：这一层出错是**静默**的——音素表里没有的字符会被模型直接丢掉，
不报错、不中断，表现为"英文那半句没读"。所以每次转换都跑一次覆盖率验证，
有丢字就记日志并把问题交给上层显示。

分工：
  中文段 -> misaki ZHG2P（拼音 + 声调）
  英文段 -> kokoro 自带 espeak en-us
  其他   -> 退回 espeak 整句处理（返回 None 让调用方走这条路）
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("win11tts.g2p")

_zh_g2p = None   # misaki 中文 G2P，首次用时加载（带 jieba 词典，约 0.5 秒）
_en_tok = None   # kokoro 自带 espeak 分词器，同时提供音素表用于验证

# espeak 的英文后端不认中文全角标点，会连停顿一起丢掉
_PUNCT = str.maketrans({
    "，": ", ", "、": ", ", "。": ". ", "！": "! ", "？": "? ",
    "：": ": ", "；": "; ", "（": " (", "）": ") ", "“": '"', "”": '"',
    "‘": "'", "’": "'", "—": " - ", "…": "...",
})

_CJK = re.compile(r"[㐀-䶿一-鿿]")
_LATIN = re.compile(r"[A-Za-z]")


class G2PResult:
    """一次转换的结果和质量信息。"""

    def __init__(self, phonemes: str, segments: list[tuple[str, str]],
                 dropped: str, coverage: float):
        self.phonemes = phonemes
        self.segments = segments       # [('zh', '原文片段'), ('en', '...')]
        self.dropped = dropped         # 音素表里没有、会被模型丢掉的字符
        self.coverage = coverage       # 0..1，未被丢弃的音素字符占比

    @property
    def ok(self) -> bool:
        return bool(self.phonemes) and self.coverage >= 0.98

    def summary(self) -> str:
        kinds = "+".join(sorted({k for k, _t in self.segments})) or "空"
        s = f"{kinds} {len(self.segments)}段 覆盖率{self.coverage:.0%}"
        if self.dropped:
            s += f" 丢弃字符[{self.dropped}]"
        return s


def analyze(text: str) -> dict:
    """统计中英文字符占比，供上层决定用哪个音色（中文音色读英文会逐字母拼读）。"""
    zh = len(_CJK.findall(text))
    en = len(_LATIN.findall(text))
    total = zh + en
    if total == 0:
        return {"zh": 0, "en": 0, "mixed": False, "mainly": "zh", "en_ratio": 0.0}
    ratio = en / total
    return {
        "zh": zh,
        "en": en,
        "mixed": zh > 0 and en > 0,
        "mainly": "en" if ratio > 0.5 else "zh",
        "en_ratio": ratio,
    }


def segment(text: str) -> list[tuple[str, str]]:
    """切成 [('zh', '...'), ('en', '...')]。标点、空格、数字跟随上一段。"""
    runs: list[tuple[str, str]] = []
    cur: str | None = None
    buf: list[str] = []
    for ch in text:
        if _CJK.match(ch):
            kind = "zh"
        elif ch.isascii() and ch.isalpha():
            kind = "en"
        else:
            kind = cur
        if kind is None:
            kind = "zh"
        if cur is not None and kind != cur and buf:
            runs.append((cur, "".join(buf)))
            buf = []
        cur = kind
        buf.append(ch)
    if buf and cur:
        runs.append((cur, "".join(buf)))
    return runs


def _ensure_backends() -> None:
    global _zh_g2p, _en_tok
    if _zh_g2p is None:
        from misaki import zh

        _zh_g2p = zh.ZHG2P()
    if _en_tok is None:
        from kokoro_onnx.tokenizer import Tokenizer

        _en_tok = Tokenizer()


def verify(phonemes: str) -> tuple[str, float]:
    """按 Kokoro 音素表检查，返回 (会被丢掉的字符, 覆盖率)。

    模型的 tokenize 对表外字符是静默丢弃，所以这里提前比对音素表。
    """
    if not phonemes:
        return "", 0.0
    try:
        vocab = getattr(_en_tok, "vocab", None) or {}
    except Exception:  # noqa: BLE001
        vocab = {}
    if not vocab:
        return "", 1.0
    bad = [c for c in phonemes if c not in vocab]
    dropped = "".join(sorted(set(bad)))
    coverage = 1.0 - len(bad) / len(phonemes)
    return dropped, coverage


def to_phonemes(text: str) -> G2PResult | None:
    """中英混排 -> 音素串。任何一步失败返回 None，调用方退回 espeak 整句。"""
    try:
        _ensure_backends()
    except Exception as exc:  # noqa: BLE001
        log.warning("G2P 后端不可用，退回 espeak：%s", type(exc).__name__)
        return None

    zh_g2p, en_tok = _zh_g2p, _en_tok
    if zh_g2p is None or en_tok is None:
        return None

    segs = segment(text)
    parts: list[str] = []
    try:
        for kind, chunk in segs:
            if not chunk.strip():
                parts.append(chunk)
                continue
            if kind == "zh":
                res = zh_g2p(chunk)
                ph = res if isinstance(res, str) else res[0]
                # misaki 会原样保留全角标点，而 Kokoro 音素表里没有，会被静默丢掉，
                # 停顿也跟着没了，所以统一换成半角
                if isinstance(ph, str):
                    ph = ph.translate(_PUNCT)
            else:
                ph = en_tok.phonemize(chunk.translate(_PUNCT), lang="en-us")
            if isinstance(ph, str):
                parts.append(ph)
    except Exception as exc:  # noqa: BLE001
        log.warning("G2P 转换失败，退回 espeak：%s", type(exc).__name__)
        return None

    phonemes = "".join(parts).strip()
    if not phonemes:
        return None
    dropped, coverage = verify(phonemes)
    result = G2PResult(phonemes, segs, dropped, coverage)
    if not result.ok:
        # 覆盖率不足说明有内容会被静默吞掉，必须留痕（不记原文，只记字符类别）
        log.warning("G2P 质量不达标：%s", result.summary())
    return result
