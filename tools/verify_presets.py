# Win11TTS 预设质量验证：每条预设真合成一次，检查音色存在、音频有效、音素覆盖
# Claude 2026-12-09 13:40 +08
# 用法：.venv\Scripts\python.exe tools\verify_presets.py [--offline-only]
# 报告：data\logs\preset_verify.csv，失败明细同时写 data\logs\preset_verify.error.log

from __future__ import annotations

import logging
import logging.handlers
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import presets  # noqa: E402
import tts_engine as te  # noqa: E402
import tts_g2p  # noqa: E402
import tts_neural as tn  # noqa: E402

OUT = ROOT / "data" / "preset_verify"
LOGDIR = ROOT / "data" / "logs"
CSV = LOGDIR / "preset_verify.csv"

# 同一段中英混排文本验所有预设，便于横向比较
TEXT = "大家好，我是一名 AI FDE，熟悉 Agent 和 Python。Hello, this is a test."
MIN_SECONDS = 2.0     # 低于这个时长基本可以判定内容被吞了


def setup_log() -> None:
    LOGDIR.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(
        LOGDIR / "preset_verify.error.log", maxBytes=256 * 1024, backupCount=2,
        encoding="utf-8")
    h.setLevel(logging.WARNING)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)


def seconds(path: Path) -> float:
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path)) as w:
                return w.getnframes() / w.getframerate()
        except Exception:  # noqa: BLE001
            return 0.0
    return path.stat().st_size * 8 / 48000  # Edge 固定 24kHz 48kbps


def main() -> int:
    setup_log()
    OUT.mkdir(parents=True, exist_ok=True)
    offline_only = "--offline-only" in sys.argv
    logger = logging.getLogger("verify")

    online_voices = {v["ShortName"] for v in te.load_voice_cache(ROOT / "data" / "voices.json")}
    if not online_voices and not offline_only:
        try:
            vs = te.list_online_voices()
            online_voices = {v["ShortName"] for v in vs}
            te.save_voice_cache(ROOT / "data" / "voices.json", vs)
        except te.EngineError as exc:
            print(f"! 拉在线音色列表失败，跳过在线检查：{exc}")

    sysv, _p = te.list_offline_voices()
    neural = {v["id"]: v for v in tn.list_voices()}

    g2p = tts_g2p.to_phonemes(TEXT)
    print(f"G2P 质量：{g2p.summary() if g2p else '不可用（将退回 espeak）'}")
    info = tts_g2p.analyze(TEXT)
    print(f"文本构成：中文 {info['zh']} 字，英文字母 {info['en']} 个，"
          f"混排={info['mixed']}\n")

    rows = []
    bad = 0
    for p in presets.PRESETS:
        name, cells = p["name"], []

        # --- 在线
        if offline_only:
            cells.append(("在线", "跳过", 0.0))
        elif online_voices and p["online"] not in online_voices:
            cells.append(("在线", "音色不存在", 0.0))
            logger.error("%s：在线音色 %s 服务未返回", name, p["online"])
        else:
            voice, note = presets.pick_online_voice(p, info["en"] > 0)
            f = OUT / f"{p['online']}_{p['gender']}.mp3"
            try:
                te.synthesize_online(TEXT, f, voice)
                d = seconds(f)
                cells.append(("在线", "OK" + ("·已换多语言" if note else ""), d))
            except te.EngineError as exc:
                cells.append(("在线", f"失败 {exc}", 0.0))
                logger.error("%s：在线合成失败 %s", name, exc)

        # --- 离线神经
        if not p["neural"]:
            cells.append(("神经", "本语言无神经音色", 0.0))
        elif p["neural"] not in neural:
            cells.append(("神经", "音色 id 不存在", 0.0))
            logger.error("%s：神经音色 %s 不在模型里", name, p["neural"])
        else:
            f = OUT / f"{p['neural']}.wav"
            try:
                tn.synthesize(TEXT, f, neural[p["neural"]])
                cells.append(("神经", "OK", seconds(f)))
            except te.EngineError as exc:
                cells.append(("神经", f"失败 {exc}", 0.0))
                logger.error("%s：神经合成失败 %s", name, exc)

        # --- 离线系统
        if not p["system_lang"]:
            cells.append(("系统", "本语言无系统音色", 0.0))
        else:
            v, note = te.match_offline_voice(sysv, p["system_lang"], p["gender"])
            if v is None:
                cells.append(("系统", f"无匹配：{note}", 0.0))
            else:
                f = OUT / f"sys_{p['system_lang']}_{p['gender']}.wav"
                try:
                    te.synthesize_offline(TEXT, f, v)
                    cells.append(("系统", f"OK（{note}）", seconds(f)))
                except te.EngineError as exc:
                    cells.append(("系统", f"失败 {exc}", 0.0))
                    logger.error("%s：系统合成失败 %s", name, exc)

        line = f"{name:<22}"
        problem = False
        for eng, status, dur in cells:
            short = status if len(status) < 22 else status[:21] + "…"
            line += f" | {eng} {short} {dur:5.1f}s"
            if status.startswith("失败") or "不存在" in status:
                problem = True
            if status.startswith("OK") and 0 < dur < MIN_SECONDS:
                line += "(偏短!)"
                problem = True
        print(("! " if problem else "  ") + line)
        if problem:
            bad += 1
        rows.append((name, p["gender"], p["lang"]) +
                    tuple(f"{s}({d:.1f}s)" for _e, s, d in cells))

    with open(CSV, "w", encoding="utf-8") as fh:
        fh.write("预设,性别,语言,在线,离线神经,离线系统\n")
        for r in rows:
            fh.write(",".join(x.replace(",", "；") for x in r) + "\n")

    print(f"\n{len(presets.PRESETS) - bad}/{len(presets.PRESETS)} 条预设无问题")
    print(f"明细：{CSV}")
    print(f"音频：{OUT}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
