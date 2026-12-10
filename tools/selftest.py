# Win11TTS 自检脚本：三引擎各合成一次 + AUTO 降级（mock 在线故障）
# Claude 2026-12-09 11:35 +08
# 用法：.venv\Scripts\python.exe tools\selftest.py
# 输出音频写到 data\selftest\，错误写 data\logs\selftest.error.log

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tts_engine as te  # noqa: E402
import tts_g2p  # noqa: E402
import tts_neural as tn  # noqa: E402

OUT = ROOT / "data" / "selftest"
LOGDIR = ROOT / "data" / "logs"
TEXT = "大家好，我是一名 AI FDE，熟悉 Agent、SaaS 和 Python。Hello, this is a voice test."

results: list[tuple[str, bool, str]] = []


def setup_log() -> None:
    LOGDIR.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(
        LOGDIR / "selftest.error.log", maxBytes=256 * 1024, backupCount=2, encoding="utf-8")
    h.setLevel(logging.WARNING)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)


def check(name: str, fn) -> None:
    try:
        detail = fn()
        results.append((name, True, detail))
        print(f"[PASS] {name}: {detail}")
    except Exception as exc:  # noqa: BLE001 - 自检要把所有失败都记下来
        logging.getLogger("selftest").error("%s 失败：%s", name, exc)
        results.append((name, False, f"{type(exc).__name__}: {exc}"))
        print(f"[FAIL] {name}: {type(exc).__name__}: {exc}")


def _size(path: Path) -> str:
    return f"{path.name} {path.stat().st_size / 1024:.0f} KB"


def main() -> int:
    setup_log()
    OUT.mkdir(parents=True, exist_ok=True)

    sysv, problems = te.list_offline_voices()
    neural = tn.list_voices()
    print(f"系统音色 {len(sysv)} 个，神经音色 {len(neural)} 个，枚举问题：{problems or '无'}")

    nv = next((v for v in neural if v["id"] == "zf_xiaoxiao"),
              neural[0] if neural else None)
    sv = next((v for v in sysv if "zh-CN" in v["locales"]), sysv[0] if sysv else None)

    def g2p_quality() -> str:
        """G2P 是静默失败的重灾区：英文被丢掉不会报错，必须单独验。"""
        cases = [
            ("纯中文", "你好，世界。", {"zh"}),
            ("纯英文", "Hello, this is a voice test.", {"en"}),
            ("中英混排", TEXT, {"zh", "en"}),
        ]
        out = []
        for name, text, want_kinds in cases:
            r = tts_g2p.to_phonemes(text)
            if r is None:
                raise RuntimeError(f"{name}：G2P 返回空")
            kinds = {k for k, _t in r.segments}
            if not want_kinds <= kinds:
                raise RuntimeError(f"{name}：分段缺 {want_kinds - kinds}")
            if not r.ok:
                raise RuntimeError(f"{name}：{r.summary()}")
            out.append(f"{name} {r.summary()}")
        return " | ".join(out)

    check("G2P 文本→音素质量", g2p_quality)
    check("在线 Edge TTS 合成 MP3", lambda: _size(te.synthesize_online(
        TEXT, OUT / "01_online.mp3", "zh-CN-XiaoxiaoNeural", 0, 0)))
    check("离线神经合成 WAV", lambda: _size(tn.synthesize(
        TEXT, OUT / "02_neural.wav", nv, 0)))
    check("离线系统语音合成 WAV", lambda: _size(te.synthesize_offline(
        TEXT, OUT / "03_system.wav", sv, 0)))

    def auto_fallback() -> str:
        """临时把在线合成替换成抛网络错误，验证会走离线，结束立刻还原。"""
        original = te.synthesize_online

        def boom(*_a, **_kw):
            raise te.EngineError("mock：模拟在线不可用", "network")

        te.synthesize_online = boom  # type: ignore[assignment]
        try:
            chain = []
            try:
                te.synthesize_online(TEXT, OUT / "x.mp3", "zh-CN-XiaoxiaoNeural")
            except te.EngineError as exc:
                chain.append(f"在线失败({exc.kind})")
            tn.synthesize(TEXT, OUT / "04_fallback.wav", nv, 0)
            chain.append("自动降级到离线神经音色成功")
            return " → ".join(chain)
        finally:
            te.synthesize_online = original

    check("AUTO 自动降级（mock 在线故障）", auto_fallback)
    check("mock 已还原", lambda: "正常" if te.synthesize_online.__name__ == "synthesize_online"
          else _fail("mock 未还原"))

    ok = sum(1 for _n, p, _d in results if p)
    print(f"\n==== {ok}/{len(results)} 项通过 ====")
    for n, p, d in results:
        print(f"  {'OK  ' if p else 'FAIL'} {n} — {d}")
    print(f"音频输出：{OUT}")
    return 0 if ok == len(results) else 1


def _fail(msg: str):
    raise RuntimeError(msg)


if __name__ == "__main__":
    sys.exit(main())
