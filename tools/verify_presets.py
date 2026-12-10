# Win11TTS 预设质量验证：每条预设真合成一次，检查音色存在、音频有效、音素覆盖
# Claude 2026-12-09 13:40 +08
# 用法：.venv\Scripts\python.exe tools\verify_presets.py [--offline-only | --online-only] [--skip-neural]（L2 用 --skip-neural；CI runner 用 --online-only）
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
    # claude-root-minipc 2026-12-10 S11：按 V06 L2 改——记实际音色 ID/语言/性别/后端；
    # 无匹配、零时长/偏短、在线非预期音色一律算失败；系统语音因本机缺语音而降级记"未覆盖"；--skip-neural 跳过神经并记录（发布包不含神经引擎）
    setup_log()
    OUT.mkdir(parents=True, exist_ok=True)
    offline_only = "--offline-only" in sys.argv
    online_only = "--online-only" in sys.argv
    skip_neural = "--skip-neural" in sys.argv or online_only
    logger = logging.getLogger("verify")

    online_meta: dict[str, dict] = {}
    if not offline_only:
        vs = te.load_voice_cache(ROOT / "data" / "voices.json")
        if not vs:
            try:
                vs = te.list_online_voices()
                te.save_voice_cache(ROOT / "data" / "voices.json", vs)
            except te.EngineError as exc:
                print(f"! 拉在线音色列表失败，在线项全部记失败：{exc}")
                logger.error("在线音色列表不可用：%s", exc)
        online_meta = {v["ShortName"]: v for v in vs}

    sysv = [] if online_only else te.list_offline_voices()[0]
    neural = {} if skip_neural else {v["id"]: v for v in tn.list_voices()}

    info = tts_g2p.analyze(TEXT)
    print(f"文本构成：中文 {info['zh']} 字，英文字母 {info['en']} 个，混排={info['mixed']}\n")

    # 每格：(引擎, 状态, 时长, 后端, 音色ID, 音色语言, 音色性别, 是否算失败)
    rows = []
    bad = 0
    for p in presets.PRESETS:
        name, cells = p["name"], []

        # --- 在线
        if offline_only:
            cells.append(("在线", "跳过", 0.0, "", "", "", "", False))
        else:
            voice, _note = presets.pick_online_voice(p, info["en"] > 0)
            meta = online_meta.get(voice)
            if meta is None:
                cells.append(("在线", "音色不存在", 0.0, "edge", voice, "", "", True))
                logger.error("%s：在线音色 %s 服务未返回", name, voice)
            else:
                f = OUT / f"{voice}_{p['gender']}.mp3"
                try:
                    te.synthesize_online(TEXT, f, voice)
                    d = seconds(f)
                    # 只认预设里写死的两个音色；性别必须和预设一致
                    ok = voice in (p["online"], p.get("online_mixed")) and meta.get("Gender") == p["gender"]
                    cells.append(("在线", "OK" if ok else "降级", d, "edge", voice,
                                  meta.get("Locale", ""), meta.get("Gender", ""), not ok))
                except te.EngineError as exc:
                    cells.append(("在线", f"失败 {exc}", 0.0, "edge", voice, "", "", True))
                    logger.error("%s：在线合成失败 %s", name, exc)

        # --- 离线神经
        if skip_neural:
            cells.append(("神经", "跳过（发布包不含神经引擎）", 0.0, "", "", "", "", False))
        elif not p["neural"]:
            cells.append(("神经", "本语言无神经音色", 0.0, "", "", "", "", False))
        elif p["neural"] not in neural:
            cells.append(("神经", "音色 id 不存在", 0.0, "kokoro", p["neural"], "", "", True))
            logger.error("%s：神经音色 %s 不在模型里", name, p["neural"])
        else:
            f = OUT / f"{p['neural']}.wav"
            try:
                tn.synthesize(TEXT, f, neural[p["neural"]])
                cells.append(("神经", "OK", seconds(f), "kokoro", p["neural"], p["lang"], p["gender"], False))
            except te.EngineError as exc:
                cells.append(("神经", f"失败 {exc}", 0.0, "kokoro", p["neural"], "", "", True))
                logger.error("%s：神经合成失败 %s", name, exc)

        # --- 离线系统
        if online_only:
            cells.append(("系统", "跳过", 0.0, "", "", "", "", False))
        elif not p["system_lang"]:
            cells.append(("系统", "本语言无系统音色", 0.0, "", "", "", "", False))
        else:
            v, note = te.match_offline_voice(sysv, p["system_lang"], p["gender"])
            if v is None:
                cells.append(("系统", f"无匹配：{note}", 0.0, "", "", p["system_lang"], p["gender"], True))
                logger.error("%s：系统音色无匹配 %s", name, note)
            else:
                f = OUT / f"sys_{p['system_lang']}_{p['gender']}.wav"
                vmeta = (v["backend"], v["key"], "/".join(v["locales"]), v.get("gender", ""))
                try:
                    te.synthesize_offline(TEXT, f, v)
                    # match_offline_voice 按档位依次找，降到后面的档位 = 本机没装同语言同性别语音（环境缺口），
                    # 记"未覆盖"而不算失败；Parker 12-10 定：求职展示用，不装语音包
                    ok = note == "同语言同性别"
                    cells.append(("系统", "OK" if ok else f"未覆盖（本机无同语言同性别语音，{note}）",
                                  seconds(f)) + vmeta + (False,))
                    if not ok:
                        logger.warning("%s：系统音色目标机未覆盖 %s → %s", name, note, v["key"])
                except te.EngineError as exc:
                    cells.append(("系统", f"失败 {exc}", 0.0) + vmeta + (True,))
                    logger.error("%s：系统合成失败 %s", name, exc)

        line = f"{name:<22}"
        problem = False
        for i, (eng, status, dur, *_m, fail) in enumerate(cells):
            if status.startswith("OK") and dur < MIN_SECONDS:
                status = f"时长异常 {dur:.1f}s"
                cells[i] = (eng, status, dur, *_m, True)
                logger.error("%s：%s %s", name, eng, status)
                fail = True
            short = status if len(status) < 22 else status[:21] + "…"
            line += f" | {eng} {short} {dur:5.1f}s"
            problem = problem or fail
        print(("! " if problem else "  ") + line)
        if problem:
            bad += 1
        rows.append((name, p["gender"], p["lang"], cells))

    with open(CSV, "w", encoding="utf-8") as fh:
        fh.write("预设,预设性别,预设语言,引擎,状态,时长s,后端,音色ID,音色语言,音色性别,失败\n")
        for name, g, lang, cells in rows:
            for eng, status, dur, backend, vid, vlang, vg, fail in cells:
                vals = (name, g, lang, eng, status, f"{dur:.1f}", backend, vid, vlang, vg,
                        "是" if fail else "")
                fh.write(",".join(str(x).replace(",", "；") for x in vals) + "\n")

    uncovered = sum(1 for _n, _g, _l, cells in rows
                    if any(c[1].startswith("未覆盖") for c in cells) and not any(c[-1] for c in cells))
    print(f"\n{len(presets.PRESETS) - bad - uncovered} 条通过 + {uncovered} 条目标机未覆盖 + {bad} 条失败"
          f"（共 {len(presets.PRESETS)} 条）")
    print(f"明细：{CSV}")
    print(f"音频：{OUT}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
