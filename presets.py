# Win11TTS - 精选角色预设（主路径）
# Claude 2026-12-09 13:30 +08
"""每条预设把三个引擎的音色都钉死，选了就三边一致，不会出现"选男声给女声"。

字段说明：
  name          显示名
  gender        Male / Female，用于按性别过滤
  lang          预设语言，用于按语言过滤
  online        在线音色 ShortName（必须是服务真实返回的）
  online_mixed  文本里有英文时改用的多语言音色；None 表示本身就能混读
  neural        离线神经音色 id；None 表示该语言没有对应神经音色
  system_lang   离线系统语音按哪个 locale 匹配；None 表示没有合适的系统音色

所有条目都由 tools\\verify_presets.py 实际合成验证过，验证不过的不进这张表。
"""

from __future__ import annotations

ONLINE_MIXED_F = "en-US-AvaMultilingualNeural"      # 女声中英无缝混读
ONLINE_MIXED_M = "en-US-AndrewMultilingualNeural"   # 男声中英无缝混读

PRESETS: list[dict] = [
    # ---- 简体中文 · 女
    {"name": "温柔知性·熟女（晓晓）", "gender": "Female", "lang": "zh-CN",
     "online": "zh-CN-XiaoxiaoNeural", "online_mixed": ONLINE_MIXED_F,
     "neural": "zf_xiaoxiao", "system_lang": "zh-CN"},
    {"name": "活泼萝莉（晓伊）", "gender": "Female", "lang": "zh-CN",
     "online": "zh-CN-XiaoyiNeural", "online_mixed": ONLINE_MIXED_F,
     "neural": "zf_xiaoyi", "system_lang": "zh-CN"},
    {"name": "东北幽默妹（晓北）", "gender": "Female", "lang": "zh-CN",
     "online": "zh-CN-liaoning-XiaobeiNeural", "online_mixed": ONLINE_MIXED_F,
     "neural": "zf_xiaobei", "system_lang": "zh-CN"},
    {"name": "陕西姑娘（晓妮）", "gender": "Female", "lang": "zh-CN",
     "online": "zh-CN-shaanxi-XiaoniNeural", "online_mixed": ONLINE_MIXED_F,
     "neural": "zf_xiaoni", "system_lang": "zh-CN"},
    # ---- 简体中文 · 男
    {"name": "阳光青年（云希）", "gender": "Male", "lang": "zh-CN",
     "online": "zh-CN-YunxiNeural", "online_mixed": ONLINE_MIXED_M,
     "neural": "zm_yunxi", "system_lang": "zh-CN"},
    {"name": "新闻播音（云扬）", "gender": "Male", "lang": "zh-CN",
     "online": "zh-CN-YunyangNeural", "online_mixed": ONLINE_MIXED_M,
     "neural": "zm_yunyang", "system_lang": "zh-CN"},
    {"name": "激情解说（云健）", "gender": "Male", "lang": "zh-CN",
     "online": "zh-CN-YunjianNeural", "online_mixed": ONLINE_MIXED_M,
     "neural": "zm_yunjian", "system_lang": "zh-CN"},
    {"name": "少年童声（云夏）", "gender": "Male", "lang": "zh-CN",
     "online": "zh-CN-YunxiaNeural", "online_mixed": ONLINE_MIXED_M,
     "neural": "zm_yunxia", "system_lang": "zh-CN"},
    # ---- 中英混读（本身就是多语言音色，不需要再切）
    {"name": "中英混读女声（Ava）", "gender": "Female", "lang": "MULTI",
     "online": ONLINE_MIXED_F, "online_mixed": None,
     "neural": "zf_xiaoxiao", "system_lang": "zh-CN"},
    {"name": "中英混读男声（Andrew）", "gender": "Male", "lang": "MULTI",
     "online": ONLINE_MIXED_M, "online_mixed": None,
     "neural": "zm_yunxi", "system_lang": "zh-CN"},
    # ---- 台湾普通话（神经模型没有台湾音色，用普通话代读并标注）
    {"name": "台妹甜音（晓臻）", "gender": "Female", "lang": "zh-TW",
     "online": "zh-TW-HsiaoChenNeural", "online_mixed": ONLINE_MIXED_F,
     "neural": "zf_xiaoxiao", "system_lang": "zh-CN"},
    {"name": "台湾男声（云哲）", "gender": "Male", "lang": "zh-TW",
     "online": "zh-TW-YunJheNeural", "online_mixed": ONLINE_MIXED_M,
     "neural": "zm_yunxi", "system_lang": "zh-CN"},
    # ---- 香港粤语（离线完全没有粤语音色，明确标 None，不拿普通话冒充）
    {"name": "粤语女声（晓佳）", "gender": "Female", "lang": "zh-HK",
     "online": "zh-HK-HiuGaaiNeural", "online_mixed": None,
     "neural": None, "system_lang": None},
    {"name": "粤语男声（云龙）", "gender": "Male", "lang": "zh-HK",
     "online": "zh-HK-WanLungNeural", "online_mixed": None,
     "neural": None, "system_lang": None},
    # ---- 美式英语
    {"name": "美式女声（Ava）", "gender": "Female", "lang": "en-US",
     "online": ONLINE_MIXED_F, "online_mixed": None,
     "neural": "af_heart", "system_lang": "en-US"},
    {"name": "美式男声（Andrew）", "gender": "Male", "lang": "en-US",
     "online": ONLINE_MIXED_M, "online_mixed": None,
     "neural": "am_michael", "system_lang": "en-US"},
    # ---- 英式英语
    {"name": "英式女声（Sonia）", "gender": "Female", "lang": "en-GB",
     "online": "en-GB-SoniaNeural", "online_mixed": None,
     "neural": "bf_emma", "system_lang": "en-US"},
    {"name": "英式男声（Ryan）", "gender": "Male", "lang": "en-GB",
     "online": "en-GB-RyanNeural", "online_mixed": None,
     "neural": "bm_george", "system_lang": "en-US"},
]


def filter_presets(lang: str, gender: str) -> list[dict]:
    """按当前语言和性别过滤。gender 传 'All' 表示不限。"""
    out = [p for p in PRESETS if p["lang"] == lang]
    if gender in ("Male", "Female"):
        out = [p for p in out if p["gender"] == gender]
    return out


def find(name: str) -> dict | None:
    return next((p for p in PRESETS if p["name"] == name), None)


ENGLISH_PRESET_F = "美式女声（Ava）"
ENGLISH_PRESET_M = "美式男声（Andrew）"


def route_by_text(preset: dict, info: dict) -> tuple[dict, str]:
    """按文本实际语言挑预设：中文内容用中文音色，英文内容用英文音色。

    这是最稳的做法，不做翻译、不改写文本。只在两种情况下换预设：
      1. 选了中文预设但正文几乎全是英文 -> 换同性别英文预设
      2. 选了英文预设但正文几乎全是中文 -> 换同性别中文预设
    中英混排不换，交给多语言音色（在线）和混合音素（离线神经）。
    """
    if info["zh"] + info["en"] == 0:
        return preset, ""
    ratio = info["en_ratio"]
    is_en_preset = preset["lang"] in ("en-US", "en-GB")
    gender = preset["gender"]

    if not is_en_preset and ratio >= 0.9:
        name = ENGLISH_PRESET_F if gender == "Female" else ENGLISH_PRESET_M
        target = find(name)
        if target:
            return target, f"正文是英文，已自动换成{target['name']}"
    if is_en_preset and ratio <= 0.1:
        target = next((p for p in PRESETS
                       if p["lang"] == "zh-CN" and p["gender"] == gender), None)
        if target:
            return target, f"正文是中文，已自动换成{target['name']}"
    return preset, ""


def pick_online_voice(preset: dict, has_english: bool) -> tuple[str, str]:
    """返回 (实际使用的在线音色, 说明)。

    中文神经音色遇到英文会逐字母拼读（实测 Edge 的 zh-CN-* 都这样），
    所以文本里有英文时换成多语言音色。
    """
    if has_english and preset.get("online_mixed"):
        return preset["online_mixed"], "文本含英文，已自动换多语言音色避免逐字母拼读"
    return preset["online"], ""
