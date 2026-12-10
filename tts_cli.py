# Win11TTS - 命令行入口（S2 原型：朗读/导出/列音色/stdio 探针）
# claude-root-minipc 2026-12-10 12:50 +08
"""给终端和 AI 调用的入口，打包成 console 版 `语音朗读-cli.exe`，与 GUI 共用同一份依赖。

退出码：0 成功；2 参数错误；3 输入错误；4 合成/音色错误；5 播放错误。
诊断写 stderr，并落 %LOCALAPPDATA%\\Win11TTS\\data\\logs\\cli.log / cli.error.log（轮转）。
日志只记运行元数据（引擎、音色、字数、耗时），不记朗读全文。
"""

from __future__ import annotations

import os

# 必须在导入 pygame 之前设置，否则 pygame 会往 stdout 打横幅，污染 MCP 协议帧
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import argparse  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import logging.handlers  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import tts_engine as te  # noqa: E402
import tts_text  # noqa: E402

VERSION_FILE = Path(__file__).resolve().parent / "VERSION"
PLAY_LIMIT = 2000  # 播放上限字数，长文请用 --out 导出

EXIT_OK, EXIT_USAGE, EXIT_INPUT, EXIT_ENGINE, EXIT_PLAY = 0, 2, 3, 4, 5

log = logging.getLogger("win11tts.cli")


class CliError(Exception):
    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


def version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "dev"


def setup_logging(data: Path) -> None:
    log_dir = data / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s pid=%(process)d %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    full = logging.handlers.RotatingFileHandler(
        log_dir / "cli.log", maxBytes=512 * 1024, backupCount=3, encoding="utf-8")
    full.setLevel(logging.INFO)
    full.setFormatter(fmt)
    errs = logging.handlers.RotatingFileHandler(
        log_dir / "cli.error.log", maxBytes=512 * 1024, backupCount=5, encoding="utf-8")
    errs.setLevel(logging.WARNING)
    errs.setFormatter(fmt)
    root.addHandler(full)
    root.addHandler(errs)


def utf8_stdio() -> None:
    # 管道里的中文统一按 UTF-8 读写，不跟随控制台代码页
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="strict" if stream is sys.stdin
                               else "replace")


def read_input(args) -> str:
    try:
        if args.text is not None:
            text = args.text
        elif args.file is not None:
            text = Path(args.file).read_text(encoding="utf-8-sig")
        else:
            text = sys.stdin.read()
    except UnicodeDecodeError as exc:
        raise CliError("输入不是 UTF-8 编码", EXIT_INPUT) from exc
    except OSError as exc:
        raise CliError(f"读不到输入文件：{type(exc).__name__}", EXIT_INPUT) from exc
    if not args.no_clean:
        text, _stats = tts_text.clean(text)
    text = text.strip()
    if not text:
        raise CliError("输入为空（清洗后没有可朗读内容）", EXIT_INPUT)
    return text


def pick_offline(lang: str, gender: str, voice_key: str | None) -> dict:
    voices, problems = te.list_offline_voices()
    for p in problems:
        log.warning("离线音色枚举问题：%s", p)
    if voice_key:
        hit = next((v for v in voices if v["key"] == voice_key), None)
        if hit is None:
            raise CliError(f"指定的离线音色不可用：{voice_key}", EXIT_ENGINE)
        return hit
    voice, note = te.match_offline_voice(voices, lang, gender)
    if voice is None:
        raise CliError(note, EXIT_ENGINE)
    # 明确要男声/女声却只能给另一种，按错误处理，不悄悄降级
    if gender in ("Male", "Female") and voice["gender"] != gender:
        raise CliError(f"没有 {lang} 的{'男' if gender == 'Male' else '女'}声本地语音", EXIT_ENGINE)
    return voice


def synthesize(args, text: str, out: Path) -> dict:
    if args.engine == "online":
        voice = args.voice or ("zh-CN-YunxiNeural" if args.gender == "Male"
                               else "zh-CN-XiaoxiaoNeural")
        te.synthesize_online(text, out, voice, args.rate, args.pitch)
        return {"backend": "online", "voice": voice}
    if args.pitch:
        raise CliError("离线引擎不支持音高调节", EXIT_USAGE)
    voice = pick_offline(args.lang, args.gender, args.voice)
    te.synthesize_offline(text, out, voice, args.rate)
    return {"backend": voice["backend"], "voice": voice["key"]}


def play(path: Path) -> None:
    try:
        import pygame
        pygame.mixer.init()
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(0.1)
        pygame.mixer.music.unload()
        pygame.mixer.quit()
    except Exception as exc:  # noqa: BLE001 - pygame 错误类型不稳定
        raise CliError(f"播放失败：{type(exc).__name__}: {exc}", EXIT_PLAY) from exc


def cmd_speak(args, data: Path) -> int:
    text = read_input(args)
    suffix = ".mp3" if args.engine == "online" else ".wav"
    target = Path(args.out).resolve() if args.out else None
    if target is None and len(text) > PLAY_LIMIT:
        raise CliError(f"朗读超过 {PLAY_LIMIT} 字，请用 --out 导出", EXIT_INPUT)
    if target is not None:
        if target.suffix.lower() != suffix:
            raise CliError(f"{args.engine} 引擎只能导出 {suffix}", EXIT_USAGE)
        if target.exists():
            raise CliError(f"目标文件已存在，不覆盖：{target}", EXIT_INPUT)

    work = data / "temp" / f"cli{os.getpid()}-{int(time.time())}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        tmp = work / f"out{suffix}"
        t0 = time.monotonic()
        try:
            info = synthesize(args, text, tmp)
        except te.EngineError as exc:
            raise CliError(str(exc), EXIT_ENGINE) from exc
        info.update(chars=len(text), synth_s=round(time.monotonic() - t0, 2))
        log.info("合成完成 %s", info)
        if target is not None:
            # 先写到同目录临时名再改名，失败不留半成品
            part = target.with_name(target.name + ".part")
            shutil.copyfile(tmp, part)
            os.replace(part, target)
            info["file"] = str(target)
        else:
            play(tmp)
        print(json.dumps(info, ensure_ascii=False))
        return EXIT_OK
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_list(args) -> int:
    voices, problems = te.list_offline_voices()
    out = [{"key": v["key"], "name": v["name"], "backend": v["backend"],
            "locales": v["locales"], "gender": v["gender"]} for v in voices]
    print(json.dumps({"offline": out, "problems": problems}, ensure_ascii=False, indent=1))
    return EXIT_OK


def cmd_probe() -> int:
    """stdio 探针：逐行读 stdin，原样回显为 JSON 行，EOF 退出。
    用来实测 console 版 EXE 的管道、UTF-8 和 stdout 是否干净（导入 pygame 后仍无横幅）。"""
    import pygame  # noqa: F401 - 故意导入，验证不会往 stdout 打横幅
    n = 0
    for line in sys.stdin:
        n += 1
        line = line.rstrip("\r\n")
        sys.stdout.write(json.dumps({"seq": n, "chars": len(line), "echo": line},
                                    ensure_ascii=False) + "\n")
        sys.stdout.flush()
    log.info("探针结束 lines=%d", n)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="语音朗读-cli", description="Win11 语音朗读命令行")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--text", help="要朗读的文本")
    src.add_argument("--file", help="UTF-8 文本或 Markdown 文件")
    src.add_argument("--stdin", action="store_true", help="从标准输入读取（UTF-8）")
    p.add_argument("--engine", choices=["offline", "online"], default="offline",
                   help="默认 offline；online 会把文本发送给微软 Edge 朗读服务")
    p.add_argument("--lang", default="zh-CN", help="离线选声语言，默认 zh-CN")
    p.add_argument("--gender", choices=["All", "Male", "Female"], default="All")
    p.add_argument("--voice", help="在线 ShortName 或离线音色 key（见 --list-voices）")
    p.add_argument("--rate", type=int, default=0, help="语速百分比，-50~100")
    p.add_argument("--pitch", type=int, default=0, help="音高 Hz，仅在线")
    p.add_argument("--out", help="导出到文件（在线 .mp3 / 离线 .wav），不覆盖已有文件")
    p.add_argument("--no-clean", action="store_true", help="不做 Markdown 清洗")
    p.add_argument("--list-voices", action="store_true", help="列出本机离线音色")
    p.add_argument("--probe-stdio", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--version", action="version", version=version())
    return p


def main(argv: list[str] | None = None) -> int:
    utf8_stdio()
    args = build_parser().parse_args(argv)
    data = te.data_dir()
    setup_logging(data)
    log.info("启动 version=%s frozen=%s", version(), getattr(sys, "frozen", False))
    try:
        if args.probe_stdio:
            return cmd_probe()
        if args.list_voices:
            return cmd_list(args)
        if args.text is None and args.file is None and not args.stdin:
            raise CliError("需要 --text、--file 或 --stdin 之一", EXIT_USAGE)
        return cmd_speak(args, data)
    except CliError as exc:
        log.error("失败 code=%d %s", exc.code, exc)
        print(f"错误：{exc}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # noqa: BLE001 - 兜底：落日志并给非 0 退出码
        log.exception("未预期异常")
        print(f"内部错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ENGINE


if __name__ == "__main__":
    sys.exit(main())
