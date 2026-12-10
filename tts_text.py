"""朗读前的文本清洗：把 Markdown 标记、链接、装饰符号去掉，只留要念的字。
Claude 2026-12-10 09:50 +08

起因：Parker 从聊天里复制 Markdown 粘进来朗读，Edge TTS 把 ** ## ``` # 和
URL 原样念了出来。三个引擎都是"给什么念什么"，所以清洗放在引擎之前、
G2P 之前，一次处理，三个引擎共用。

原则：只删"排版用"的符号，不删正文和中英文标点（标点是停顿，必须留）。
clean() 返回 (文本, 统计)；统计只有计数，不含文本内容，可以安全写日志。
"""
from __future__ import annotations

import re
import unicodedata

# 行首列表符号：- * + 或 1. / 1) ；数字序号保留下来（念出"1、"是有意义的）
_RE_FENCE = re.compile(r"^[ \t]*(?:```|~~~)")
_RE_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]*")
_RE_QUOTE = re.compile(r"^[ \t]{0,3}(?:>[ \t]?)+")
_RE_BULLET = re.compile(r"^[ \t]*[-*+•·][ \t]+")
_RE_ORDERED = re.compile(r"^[ \t]*(\d{1,3})[.)][ \t]+")
_RE_HRULE = re.compile(r"^[ \t]{0,3}(?:-{3,}|\*{3,}|_{3,}|={3,})[ \t]*$")
_RE_TABLE_SEP = re.compile(r"^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(\|[ \t]*:?-{2,}:?[ \t]*)+\|?[ \t]*$")

_RE_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# 聊天记录里图片常被复制成不带叹号的 [image](...)/[图片](...)，文字本身没有朗读价值
_RE_IMAGE_LIKE = re.compile(r"\[[ \t]*(?:image|img|图片|表情|icon|favicon)[^\]]*\]\([^)]*\)", re.I)
_RE_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_RE_AUTOLINK = re.compile(r"<(https?://[^>]+)>")
_RE_BARE_URL = re.compile(r"(?:https?://|ftp://|www\.)\S+")
_RE_MAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")

_RE_CODE_INLINE = re.compile(r"`+([^`]*)`+")
_RE_BOLD = re.compile(r"(\*\*|__|~~)")
_RE_EMPH = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])")

# 控制字符 / 零宽 / BOM（粘贴来的文本常带）
_RE_ZERO_WIDTH = re.compile(r"[​-‏  ﻿­]")
_RE_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# 画框/树形字符（目录树 ├── └──）和项目符号装饰
_DECOR = "│├└┌┐┘┤┬┴┼─━┃╭╮╯╰╱╲▪▫●○◆◇■□★☆✓✔✗✘※→←↑↓⇒"
_RE_DECOR = re.compile(f"[{re.escape(_DECOR)}]+")

# 只剩符号/空白的行（清洗后残留的 ``` 之类）
_RE_SYMBOL_ONLY = re.compile(r"^[\s\W_]+$", re.UNICODE)
_RE_MULTI_BLANK = re.compile(r"\n{3,}")
_RE_SPACES = re.compile(r"[ \t]{2,}")


def _is_emoji(ch: str) -> bool:
    """只删真表情。℃ ℉ ° № ™ § 这些也是 So 类但要念出来，所以按区段判，不按类别判。"""
    o = ord(ch)
    if o < 0x2190:
        return False
    return (o >= 0x1F000                      # 真正的 emoji 平面
            or 0x2600 <= o <= 0x27BF          # 杂项符号、装饰性箭头/勾叉
            or 0x2B00 <= o <= 0x2BFF          # ★ ⬛ 之类
            or o in (0xFE0F, 0xFE0E, 0x20E3)  # 变体选择符、键帽
            or (0x2190 <= o <= 0x21FF and unicodedata.category(ch) == "So"))


def _strip_emoji(text: str) -> tuple[str, int]:
    out = []
    n = 0
    for ch in text:
        if _is_emoji(ch):
            n += 1
            continue
        out.append(ch)
    return "".join(out), n


def clean(text: str, drop_code_blocks: bool = True) -> tuple[str, dict]:
    """返回 (清洗后的文本, 统计)。统计里只有计数，不含原文。"""
    stats = {"code_blocks": 0, "links": 0, "urls": 0, "emoji": 0,
             "marks": 0, "dropped_lines": 0}

    text = _RE_ZERO_WIDTH.sub("", text)
    text = _RE_CTRL.sub(" ", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # 1) 围栏代码块整块处理（成对才算，落单的 ``` 当普通行、后面会被符号行规则清掉）
    lines = text.split("\n")
    fence_idx = [i for i, ln in enumerate(lines) if _RE_FENCE.match(ln)]
    if drop_code_blocks and len(fence_idx) >= 2:
        kept, inside = [], False
        for ln in lines:
            if _RE_FENCE.match(ln):
                if inside:
                    inside = False
                else:
                    inside = True
                    stats["code_blocks"] += 1
                continue
            if not inside:
                kept.append(ln)
        lines = kept

    # 2) 逐行去排版标记
    out_lines = []
    for ln in lines:
        if _RE_HRULE.match(ln) or _RE_TABLE_SEP.match(ln):
            stats["dropped_lines"] += 1
            continue

        before = ln
        ln = _RE_HEADING.sub("", ln)
        ln = _RE_QUOTE.sub("", ln)
        ln = _RE_BULLET.sub("", ln)
        ln = _RE_ORDERED.sub(r"\1、", ln)

        n_img = len(_RE_IMAGE.findall(ln)) + len(_RE_IMAGE_LIKE.findall(ln))
        ln = _RE_IMAGE.sub("", ln)
        ln = _RE_IMAGE_LIKE.sub("", ln)
        n_link = len(_RE_LINK.findall(ln))
        ln = _RE_LINK.sub(r"\1", ln)          # 链接只留显示文字
        ln = _RE_AUTOLINK.sub("", ln)
        n_url = len(_RE_BARE_URL.findall(ln)) + len(_RE_MAIL.findall(ln))
        ln = _RE_BARE_URL.sub("", ln)
        ln = _RE_MAIL.sub("", ln)
        stats["links"] += n_img + n_link
        stats["urls"] += n_url

        ln = _RE_CODE_INLINE.sub(r"\1", ln)   # 行内代码留内容去反引号
        ln = _RE_EMPH.sub(r"\1", ln)
        ln = _RE_BOLD.sub("", ln)
        ln = _RE_DECOR.sub(" ", ln)

        ln, n_emoji = _strip_emoji(ln)
        stats["emoji"] += n_emoji

        if ln != before:
            stats["marks"] += 1

        # 清洗后只剩符号的行直接丢（例如落单的 ``` 或 | | |）
        if ln.strip() and _RE_SYMBOL_ONLY.match(ln):
            stats["dropped_lines"] += 1
            continue

        if ln.count("|") >= 2:                 # 表格行：竖线念成停顿，首尾的不要
            ln = ln.strip().strip("|").replace("|", "，")
        out_lines.append(_RE_SPACES.sub(" ", ln).rstrip())

    text = "\n".join(out_lines)
    text = _RE_MULTI_BLANK.sub("\n\n", text).strip()
    return text, stats


def summary(stats: dict) -> str:
    """给状态栏用的一句话；没清掉任何东西就返回空串。"""
    parts = []
    if stats["code_blocks"]:
        parts.append(f"跳过代码块 {stats['code_blocks']}")
    if stats["links"] or stats["urls"]:
        parts.append(f"去链接 {stats['links'] + stats['urls']}")
    if stats["marks"]:
        parts.append(f"去标记 {stats['marks']} 行")
    if stats["emoji"]:
        parts.append(f"去表情 {stats['emoji']}")
    return "已清理：" + "、".join(parts) if parts else ""
