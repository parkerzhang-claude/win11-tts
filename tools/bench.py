# Win11TTS 基准测试：三引擎耗时 / 实时率 / 内存占用
# Claude 2026-12-09 12:40 +08
# 用法：.venv\Scripts\python.exe tools\bench.py
# 只测本机，不改任何配置；输出到控制台 + data\logs\bench.csv

from __future__ import annotations

import os
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tts_engine as te  # noqa: E402
import tts_neural as tn  # noqa: E402

OUT = ROOT / "data" / "bench"
CSV = ROOT / "data" / "logs" / "bench.csv"

SHORT = "大家好，我是一名 AI FDE，熟悉 Agent、SaaS 和 Python。Hello, this is a voice test."
MEDIUM = SHORT * 4
LONG = SHORT * 12


def rss_mb() -> float:
    """当前进程内存（MB）。用 Windows API，不额外装 psutil。"""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]

        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        windll = getattr(ctypes, "windll")  # Windows 专有，Linux 侧静态检查看不到
        handle = windll.kernel32.GetCurrentProcess()
        # 新版 Windows 的导出名在 kernel32 里是 K32GetProcessMemoryInfo，
        # psapi.GetProcessMemoryInfo 在某些构建上拿不到值（会静默返回 0）
        for fn in (getattr(windll.kernel32, "K32GetProcessMemoryInfo", None),
                   getattr(windll.psapi, "GetProcessMemoryInfo", None)):
            if fn is None:
                continue
            if fn(handle, ctypes.byref(pmc), pmc.cb) and pmc.WorkingSetSize:
                return pmc.WorkingSetSize / 1024 / 1024
        return -1.0
    except Exception:  # noqa: BLE001
        return -1.0


def audio_seconds(path: Path) -> float:
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path)) as w:
                return w.getnframes() / w.getframerate()
        except Exception:  # noqa: BLE001
            return 0.0
    # Edge TTS 固定 24kHz 48kbps 单声道，用码率估算即可
    return path.stat().st_size * 8 / 48000


def run(name: str, fn, path: Path, chars: int, rows: list) -> None:
    t0 = time.monotonic()
    try:
        fn()
        dt = time.monotonic() - t0
        dur = audio_seconds(path)
        rtf = dt / dur if dur else 0
        kb = path.stat().st_size / 1024
        print(f"  {name:<14} {chars:>5}字  合成 {dt:6.2f}s  音频 {dur:6.2f}s  "
              f"实时率 {rtf:4.2f}x  {kb:7.0f}KB  内存 {rss_mb():6.0f}MB")
        rows.append((name, chars, f"{dt:.2f}", f"{dur:.2f}", f"{rtf:.2f}",
                     f"{kb:.0f}", f"{rss_mb():.0f}", "OK"))
    except Exception as exc:  # noqa: BLE001
        dt = time.monotonic() - t0
        print(f"  {name:<14} {chars:>5}字  失败 {dt:.2f}s  {type(exc).__name__}: {exc}")
        rows.append((name, chars, f"{dt:.2f}", "0", "0", "0", f"{rss_mb():.0f}",
                     f"FAIL {type(exc).__name__}"))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    CSV.parent.mkdir(parents=True, exist_ok=True)
    rows: list[tuple] = []

    sysv, _p = te.list_offline_voices()
    neural = tn.list_voices()
    nv = next((v for v in neural if v["id"] == "zf_xiaoxiao"), None)
    sv = next((v for v in sysv if "zh-CN" in v["locales"]), None)

    print(f"基线内存：{rss_mb():.0f}MB（未加载模型）\n")

    for tag, text in (("短 67字", SHORT), ("中 268字", MEDIUM), ("长 804字", LONG)):
        print(f"[{tag}]")
        n = len(text)
        p1 = OUT / f"online_{n}.mp3"
        run("在线 EdgeTTS", lambda: te.synthesize_online(text, p1, "zh-CN-XiaoxiaoNeural"),
            p1, n, rows)
        p2 = OUT / f"neural_{n}.wav"
        run("离线神经", lambda: tn.synthesize(text, p2, nv), p2, n, rows)
        p3 = OUT / f"system_{n}.wav"
        run("离线系统", lambda: te.synthesize_offline(text, p3, sv), p3, n, rows)
        print()

    with open(CSV, "w", encoding="utf-8") as fh:
        fh.write("引擎,字数,合成秒,音频秒,实时率,音频KB,进程内存MB,结果\n")
        for r in rows:
            fh.write(",".join(str(x) for x in r) + "\n")
    print(f"明细：{CSV}")
    print(f"音频：{OUT}")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(main())
