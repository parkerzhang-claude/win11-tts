# Win11TTS - 桌面语音朗读工具 GUI
# Claude 2026-12-09 11:20 +08
"""三引擎：在线 Edge TTS / 离线神经 Kokoro / 离线系统语音(SAPI+WinRT)。

后台线程负责合成，通过 queue 把状态交给主线程；主线程用 after 轮询并操作 pygame。
后台禁止直接改 Tk 控件。不保存朗读文本，日志不记录文本内容。
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import queue
import shutil
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, filedialog

APP_DIR = Path(__file__).parent
sys.path.insert(0, str(APP_DIR))

import customtkinter as ctk  # noqa: E402
import presets  # noqa: E402
import tts_engine as te  # noqa: E402
import tts_g2p  # noqa: E402
import tts_neural as tn  # noqa: E402
import tts_text  # noqa: E402

# 运行时数据固定在 %LOCALAPPDATA%\Win11TTS\data，与程序目录分开（打包后程序目录只读）。
# 源码版原本就装在 %LOCALAPPDATA%\Win11TTS，算出来是同一个目录，已有设置不丢。
# claude-root-minipc 2026-12-10 12:40 +08（V06 §2）
DATA_DIR = te.data_dir()
LOG_DIR = DATA_DIR / "logs"
SETTINGS_FILE = DATA_DIR / "settings.json"
VOICES_FILE = DATA_DIR / "voices.json"
LOG_FILE = LOG_DIR / "app.log"
ERROR_LOG_FILE = LOG_DIR / "app.error.log"
METRICS_FILE = LOG_DIR / "metrics.csv"
TEMP_ROOT = DATA_DIR / "temp"
SESSION_DIR = TEMP_ROOT / f"s{os.getpid()}-{int(time.time())}"

ONLINE_COOLDOWN = 30.0  # 在线故障后的冷却秒数（仅内存，不持久化）

# 软看门狗：离线引擎（SAPI 的 COM、Kokoro 的 ONNX 推理）不能安全强杀，
# 杀了会留下半写文件和卡住的 COM 对象。所以只报警 + 记日志，由用户决定是否停止。
# 预期耗时按实测：神经约 0.027s/字，系统约 0.0006s/字，在线约 0.011s/字，取最慢的留 3 倍余量。
WATCHDOG_BASE = 20.0        # 固定开销（模型首次加载等）
WATCHDOG_PER_CHAR = 0.09    # 每字预算秒数
WATCHDOG_HARD_MULT = 3.0    # 超过这个倍数判定为疑似卡死

DEFAULTS = {
    "mode": "AUTO",
    "lang": "zh-CN",
    "gender": "全部",
    "online_voice": "zh-CN-XiaoxiaoNeural",
    "neural_voice": "",
    "system_voice": "",
    "prefer_neural": True,
    "auto_lang": True,
    "clean_text": True,      # Claude 2026-12-10：朗读前去掉 Markdown 标记/链接/装饰符号
    "drop_code_blocks": True,
    "loop": False,           # Claude 2026-12-10：播完自动从头再播
    "rate": 0,
    "pitch": 0,
    "volume": 80,
    "online_notice_ok": False,  # claude-root-minipc 2026-12-10：首次在线朗读前的告知已确认并记住
}

GENDERS = {"全部": "All", "男声": "Male", "女声": "Female"}
NO_PRESET = "（不使用预设）"

log = logging.getLogger("win11tts")


def setup_logging() -> None:
    """两个日志文件，都带轮转，不记录朗读文本：
      data/logs/app.log        —— INFO 及以上，看完整流程
      data/logs/app.error.log  —— 仅 WARNING/ERROR，排障只看这个
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    full = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=512 * 1024, backupCount=3, encoding="utf-8")
    full.setLevel(logging.INFO)
    full.setFormatter(fmt)
    root.addHandler(full)

    errs = logging.handlers.RotatingFileHandler(
        ERROR_LOG_FILE, maxBytes=512 * 1024, backupCount=5, encoding="utf-8")
    errs.setLevel(logging.WARNING)
    errs.setFormatter(fmt)
    root.addHandler(errs)

    def hook(exc_type, exc, tb):
        # pythonw.exe 没有控制台，未捕获异常必须落盘，否则什么都看不到
        root.error("未捕获异常 %s: %s\n%s", exc_type.__name__, exc,
                   "".join(traceback.format_tb(tb)))

    sys.excepthook = hook

    if not METRICS_FILE.exists():
        try:
            METRICS_FILE.write_text(
                "时间,引擎,字数,合成秒,音频KB,结果,说明\n", encoding="utf-8")
        except OSError:
            pass

    def thread_hook(args):
        root.error("后台线程未捕获异常 %s: %s\n%s", args.exc_type.__name__, args.exc_value,
                   "".join(traceback.format_tb(args.exc_traceback)))

    threading.excepthook = thread_hook


def write_metric(engine: str, chars: int, synth_s: float, size_kb: float,
                 result: str, note: str) -> None:
    """每次朗读记一行，用于看稳定性和耗时。只记统计量，不记朗读文本。"""
    try:
        note = note.replace('"', "'").replace("\n", " ")
        with open(METRICS_FILE, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')},{engine},{chars},"
                     f"{synth_s:.2f},{size_kb:.0f},{result},\"{note}\"\n")
    except OSError as exc:
        log.warning("写入 metrics 失败：%s", type(exc).__name__)


def load_settings() -> dict:
    import json
    cfg = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for k in DEFAULTS:
                if k in data:
                    cfg[k] = data[k]
    except (OSError, ValueError) as exc:
        log.warning("配置不可用，使用默认值：%s", type(exc).__name__)
    return cfg


def save_settings(cfg: dict) -> None:
    import json
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
            json.dump({k: cfg.get(k, v) for k, v in DEFAULTS.items()},
                      fh, ensure_ascii=False, indent=2)
    except OSError as exc:
        log.warning("保存配置失败：%s", type(exc).__name__)


def cleanup_old_sessions() -> None:
    """只清理超过 24 小时的旧会话目录，避免删掉其他实例正在用的文件。"""
    try:
        cutoff = time.time() - 24 * 3600
        for d in TEMP_ROOT.glob("s*"):
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


class Job:
    """一次合成任务的快照：启动时固定，之后参数变化不影响它。"""

    def __init__(self, jid: int, text: str, mode: str, lang: str, gender: str,
                 online_voice: str, neural_voice: dict | None,
                 system_voice: dict | None, prefer_neural: bool,
                 rate: int, pitch: int, out_dir: Path):
        self.id = jid
        self.text = text
        self.mode = mode
        self.lang = lang
        self.gender = gender
        self.online_voice = online_voice
        self.neural_voice = neural_voice
        self.system_voice = system_voice
        self.prefer_neural = prefer_neural
        self.rate = rate
        self.pitch = pitch
        self.out_dir = out_dir


# ---------------------------------------------------------------- 深色主题
# claude-root-minipc 2026-12-10 13:20 +08：S5 深色 + 有限调色，取自博客 api-cloud.cc 的
# 青色/翠绿/琥珀强调色。只在这里定义颜色，控件通过 ThemeManager 统一取色。
BG = "#0b0f17"         # 窗口底色
CARD = "#121826"       # 分组卡片
FIELD = "#0e1420"      # 输入框、下拉
LINE = "#243041"       # 描边、分隔
TEXT = "#e5e7eb"
MUTED = "#94a3b8"
ACCENT = "#22d3ee"     # 主强调（青）
ACCENT_HOVER = "#67e8f9"
ACCENT_DIM = "#155e75"
OK = "#34d399"
WARN = "#fbbf24"
ERR = "#f87171"
GHOST = {"fg_color": CARD, "hover_color": LINE, "border_width": 1,
         "border_color": LINE, "text_color": TEXT}


def apply_theme() -> None:
    """必须在创建任何控件之前调用：customtkinter 建控件时才读取主题颜色。"""
    ctk.set_appearance_mode("dark")
    t = ctk.ThemeManager.theme
    t["CTk"]["fg_color"] = BG
    t["CTkToplevel"]["fg_color"] = BG
    t["CTkFrame"].update(fg_color=CARD, top_fg_color=CARD, corner_radius=14,
                         border_width=1, border_color=LINE)
    t["CTkButton"].update(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=BG,
                          text_color_disabled="#475569", corner_radius=10)
    t["CTkLabel"]["text_color"] = TEXT
    t["CTkTextbox"].update(fg_color=FIELD, border_color=LINE, border_width=1,
                           text_color=TEXT, corner_radius=14,
                           scrollbar_button_color=LINE, scrollbar_button_hover_color=MUTED)
    t["CTkOptionMenu"].update(fg_color=FIELD, button_color=LINE, button_hover_color=ACCENT_DIM,
                              text_color=TEXT, text_color_disabled="#64748b",
                              corner_radius=10)
    t["DropdownMenu"].update(fg_color=CARD, hover_color=ACCENT_DIM, text_color=TEXT)
    t["CTkSegmentedButton"].update(fg_color=FIELD, selected_color=ACCENT,
                                   selected_hover_color=ACCENT_HOVER, unselected_color=FIELD,
                                   unselected_hover_color=LINE, text_color=TEXT,
                                   corner_radius=10)
    t["CTkSlider"].update(fg_color=LINE, progress_color=ACCENT_DIM, button_color=ACCENT,
                          button_hover_color=ACCENT_HOVER)
    t["CTkCheckBox"].update(fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color="#475569",
                            checkmark_color=BG, text_color=TEXT, corner_radius=8,
                            border_width=2)
    t["CTkScrollableFrame"]["label_fg_color"] = CARD
    t["CTkScrollbar"].update(button_color=LINE, button_hover_color=MUTED)


class PlayViz(ctk.CTkCanvas):
    """S7 朗读状态动效：圆环上的放射短线。合成中是一段旋转的弧；播放时短线起伏；
    暂停时幅度收敛到很低并停转；结束后收回成静止的暗环。纯装饰，不读真实音量。
    claude-root-minipc 2026-12-10 13:20 +08"""

    BARS = 32
    FRAME_MS = 33

    def __init__(self, master, size: int, scale: float):
        px = int(size * scale)
        super().__init__(master, width=px, height=px, bg=CARD, highlightthickness=0)
        self.px = px
        self.state = "idle"
        self.amp = 0.0           # 当前幅度 0..1，按状态向目标值缓动
        self.phase = 0.0
        self.spin = 0.0
        self.running = False
        self.bars = [self.create_line(0, 0, 0, 0, fill=ACCENT_DIM, width=max(2, int(2 * scale)),
                                      capstyle="round") for _ in range(self.BARS)]
        r = px * 0.16
        c = px / 2
        self.core = self.create_oval(c - r, c - r, c + r, c + r, fill=ACCENT_DIM, outline="")
        self.arc = self.create_arc(4, 4, px - 4, px - 4, start=0, extent=0, style="arc",
                                   outline=ACCENT, width=max(2, int(3 * scale)))
        self._draw()

    def set_state(self, state: str) -> None:
        self.state = state
        if not self.running:
            self.running = True
            self.after(self.FRAME_MS, self._tick)

    def _tick(self) -> None:
        target = {"playing": 1.0, "paused": 0.12, "busy": 0.0, "idle": 0.0}[self.state]
        self.amp += (target - self.amp) * 0.12
        if self.state == "playing":
            self.phase += 0.16
        if self.state == "busy":
            self.spin = (self.spin + 9) % 360
        self._draw()
        settled = self.state in ("idle", "paused") and abs(self.amp - target) < 0.01
        if settled:
            self.running = False
            return
        self.after(self.FRAME_MS, self._tick)

    def _draw(self) -> None:
        import math

        c = self.px / 2
        inner = self.px * 0.24
        base = self.px * 0.04
        span = self.px * 0.20
        live = self.state in ("playing", "paused")
        color = ACCENT if self.state == "playing" else (WARN if self.state == "paused"
                                                         else ACCENT_DIM)
        for i, bar in enumerate(self.bars):
            a = 2 * math.pi * i / self.BARS
            wave = (math.sin(self.phase + i * 0.7) * 0.5 + 0.5) * 0.6 \
                + (math.sin(self.phase * 1.7 + i * 1.9) * 0.5 + 0.5) * 0.4
            length = base + span * self.amp * wave
            x0, y0 = c + inner * math.cos(a), c + inner * math.sin(a)
            x1, y1 = c + (inner + length) * math.cos(a), c + (inner + length) * math.sin(a)
            self.coords(bar, x0, y0, x1, y1)
            self.itemconfigure(bar, fill=color if live else ACCENT_DIM)
        self.itemconfigure(self.core, fill=color if live else ACCENT_DIM)
        if self.state == "busy":
            self.itemconfigure(self.arc, start=-self.spin, extent=110, state="normal")
        else:
            self.itemconfigure(self.arc, extent=0, state="hidden")


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.cfg = load_settings()
        self.title("语音朗读 · 三引擎自动冗余")
        # 高 DPI：customtkinter 按 DPI 放大控件（实测 1.75x），但 geometry 不跟着放大，
        # 不自己乘一次缩放的话控件会被窗口切掉。同时不超过屏幕可用范围。
        try:
            scale = float(ctk.ScalingTracker.get_widget_scaling(self))
        except Exception:  # noqa: BLE001
            scale = 1.0
        self._scale = scale
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        win_w = min(int(1200 * scale), max(900, sw - 80))  # 1200：右侧要放名片（claude-root-minipc 12-10）
        # 减 160 是给标题栏和任务栏留位：窗口比屏幕高时底部按钮会被挤出可视区
        win_h = min(int(700 * scale), max(640, sh - 160))
        self.geometry(f"{win_w}x{win_h}")
        # 宽屏名片放音色区右侧；窄屏放勾选框下面，避免挡住勾选框文字（claude-root-minipc 12-10）
        self._wide = win_w >= int(1150 * scale)
        self.minsize(min(880, win_w), min(620, win_h))

        self.q: queue.Queue = queue.Queue()
        self.job_id = 0
        self.active_job: Job | None = None
        self.worker: threading.Thread | None = None
        self.result_path: Path | None = None
        self.result_engine = ""
        self.online_fail_until = 0.0
        self.playing = False
        self.paused = False
        self.mixer_ok = False
        self.loop_count = 0          # Claude 2026-12-10：本次结果已重播几遍
        self._notice_seen = False    # 本次运行已看过在线告知

        self.online_voices = te.load_voice_cache(VOICES_FILE) or list(te.FALLBACK_VOICES)
        self.neural_voices: list[dict] = []
        self.system_voices: list[dict] = []
        self.offline_problems: list[str] = []
        self.active_preset: dict | None = None

        self._build_ui()
        self._init_mixer()
        cleanup_old_sessions()
        SESSION_DIR.mkdir(parents=True, exist_ok=True)

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._poll_queue)
        # 本地音色枚举和在线列表刷新都放后台，不阻塞启动
        threading.Thread(target=self._load_local_voices, daemon=True).start()
        if self.cfg["mode"] != "OFFLINE":
            threading.Thread(target=self._refresh_online_voices, daemon=True).start()

    # ------------------------------------------------------------- 界面构建
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent", border_width=0)
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
        ctk.CTkLabel(head, text="朗读文本", font=ctk.CTkFont(size=15, weight="bold")
                     ).pack(side="left")
        self.count_label = ctk.CTkLabel(head, text="0 字", text_color=MUTED)
        self.count_label.pack(side="left", padx=12)
        ctk.CTkButton(head, text="清空", width=64, command=self.clear_text, **GHOST).pack(side="right")
        ctk.CTkButton(head, text="粘贴", width=64, command=self.paste_text, **GHOST
                      ).pack(side="right", padx=6)
        ctk.CTkButton(head, text="关于 / 联系", width=96, command=self.on_about, **GHOST
                      ).pack(side="right", padx=(0, 10))

        self.textbox = ctk.CTkTextbox(self, font=ctk.CTkFont(size=15), wrap="word")
        self.textbox.grid(row=1, column=0, sticky="nsew", padx=16, pady=4)
        self.textbox.bind("<KeyRelease>", lambda _e: self.update_count())
        self.textbox.bind("<<Paste>>", lambda _e: self.after(50, self.update_count))

        # ---- 引擎 / 语言 / 性别 / 角色
        row1 = ctk.CTkFrame(self)
        row1.grid(row=2, column=0, sticky="ew", padx=16, pady=(8, 4))
        for i in range(8):
            row1.grid_columnconfigure(i, weight=1 if i % 2 else 0)

        ctk.CTkLabel(row1, text="模式").grid(row=0, column=0, padx=(10, 6), pady=10)
        self.mode_var = ctk.StringVar(value=self.cfg["mode"])
        self.mode_sel = ctk.CTkSegmentedButton(
            row1, values=["AUTO", "ONLINE", "OFFLINE"], variable=self.mode_var,
            command=self.on_mode_change)
        self.mode_sel.grid(row=0, column=1, sticky="w", pady=10)

        ctk.CTkLabel(row1, text="语言").grid(row=0, column=2, padx=(16, 6))
        self.lang_menu = ctk.CTkOptionMenu(
            row1, values=[n for _c, n in te.LANGUAGES], width=150,
            command=lambda _v: self.refresh_voice_menus())
        self.lang_menu.set(dict(te.LANGUAGES).get(self.cfg["lang"], "简体中文"))
        self.lang_menu.grid(row=0, column=3, sticky="w")

        ctk.CTkLabel(row1, text="性别").grid(row=0, column=4, padx=(16, 6))
        self.gender_menu = ctk.CTkOptionMenu(
            row1, values=list(GENDERS), width=90,
            command=lambda _v: self.refresh_voice_menus())
        self.gender_menu.set(self.cfg["gender"])
        self.gender_menu.grid(row=0, column=5, sticky="w")

        ctk.CTkLabel(row1, text="角色预设").grid(row=0, column=6, padx=(16, 6))
        self.preset_menu = ctk.CTkOptionMenu(row1, values=[NO_PRESET], width=230,
                                             command=self.on_preset)
        self.preset_menu.grid(row=0, column=7, sticky="w", padx=(0, 10))

        # ---- 三个引擎的音色
        row2 = ctk.CTkFrame(self)
        row2.grid(row=3, column=0, sticky="ew", padx=16, pady=4)
        row2.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(row2, text="在线音色").grid(row=0, column=0, padx=(10, 6), pady=(10, 3),
                                             sticky="w")
        self.online_menu = ctk.CTkOptionMenu(row2, values=["（加载中）"], dynamic_resizing=False)
        self.online_menu.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(0, 10), pady=(10, 3))

        ctk.CTkLabel(row2, text="离线神经音色").grid(row=1, column=0, padx=(10, 6), pady=3,
                                               sticky="w")
        self.neural_menu = ctk.CTkOptionMenu(row2, values=["（检测中）"], dynamic_resizing=False)
        self.neural_menu.grid(row=1, column=1, sticky="ew", padx=(0, 10), pady=3)

        ctk.CTkLabel(row2, text="离线系统音色").grid(row=2, column=0, padx=(10, 6),
                                               pady=(3, 10), sticky="w")
        self.system_menu = ctk.CTkOptionMenu(row2, values=["（检测中）"], dynamic_resizing=False)
        self.system_menu.grid(row=2, column=1, sticky="ew", padx=(0, 10), pady=(3, 10))

        self.prefer_var = ctk.BooleanVar(value=bool(self.cfg["prefer_neural"]))
        ctk.CTkCheckBox(row2, text="离线优先用神经音色（音质更好，首次加载稍慢）",
                        variable=self.prefer_var).grid(
            row=3, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 2))
        self.auto_lang_var = ctk.BooleanVar(value=bool(self.cfg["auto_lang"]))
        ctk.CTkCheckBox(row2, text="按正文语言自动选音色：中文用中文音色、英文用英文音色、"
                                   "中英混排用多语言音色（推荐）",
                        variable=self.auto_lang_var).grid(
            row=4, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 2))

        # Claude 2026-12-10：从聊天/文档复制的 Markdown 会被引擎逐符号念出来
        self.clean_var = ctk.BooleanVar(value=bool(self.cfg["clean_text"]))
        ctk.CTkCheckBox(row2, text="朗读前清理符号：Markdown 标记（** ## ` -）、链接网址、"
                                   "目录树线条、表情，不念出来（推荐）",
                        variable=self.clean_var).grid(
            row=5, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 2))
        self.drop_code_var = ctk.BooleanVar(value=bool(self.cfg["drop_code_blocks"]))
        ctk.CTkCheckBox(row2, text="连同 ``` 代码块一起跳过（关掉则只去掉反引号，照常朗读代码）",
                        variable=self.drop_code_var).grid(
            row=6, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 10))

        # claude-root-minipc 2026-12-10 16:05 +08：Parker 要主界面右侧空白处放名片（自述 + 二维码 + 博客网址），
        # 占"离线神经音色"到最后一个勾选框这几行；缺图只显示文字
        if self._wide:
            self._main_card(row2, 330).grid(row=1, column=2, rowspan=6, sticky="nsew", padx=(0, 10), pady=(3, 10))
        else:  # 窄屏竖向也放不下整块名片：只留一行链接，完整名片在"关于 / 联系"
            line = ctk.CTkFrame(row2, fg_color="transparent", border_width=0)
            line.grid(row=7, column=0, columnspan=3, sticky="w", padx=10, pady=(0, 8))
            link = ctk.CTkLabel(line, text="博客 api-cloud.cc", text_color=ACCENT, cursor="hand2",
                                font=ctk.CTkFont(underline=True))
            link.pack(side="left")
            link.bind("<Button-1>", lambda _e: webbrowser.open(self.BLOG_URL))
            ctk.CTkLabel(line, text="　·　微信二维码在右上角「关于 / 联系」", text_color=MUTED).pack(side="left")

        # ---- 滑块
        row3 = ctk.CTkFrame(self)
        row3.grid(row=4, column=0, sticky="ew", padx=16, pady=4)
        row3.grid_columnconfigure((1, 4), weight=1)

        self.rate_val = ctk.CTkLabel(row3, text="", width=70)
        self.pitch_val = ctk.CTkLabel(row3, text="", width=70)
        self.vol_val = ctk.CTkLabel(row3, text="", width=70)

        ctk.CTkLabel(row3, text="语速").grid(row=0, column=0, padx=(10, 6), pady=(10, 4))
        self.rate_slider = ctk.CTkSlider(row3, from_=-50, to=50, number_of_steps=20,
                                         command=self.on_rate)
        self.rate_slider.set(self.cfg["rate"])
        self.rate_slider.grid(row=0, column=1, sticky="ew", pady=(10, 4))
        self.rate_val.grid(row=0, column=2, padx=6)

        ctk.CTkLabel(row3, text="音调").grid(row=0, column=3, padx=(16, 6))
        self.pitch_slider = ctk.CTkSlider(row3, from_=-20, to=20, number_of_steps=8,
                                          command=self.on_pitch)
        self.pitch_slider.set(self.cfg["pitch"])
        self.pitch_slider.grid(row=0, column=4, sticky="ew")
        self.pitch_val.grid(row=0, column=5, padx=(6, 10))

        ctk.CTkLabel(row3, text="音量").grid(row=1, column=0, padx=(10, 6), pady=(4, 10))
        self.vol_slider = ctk.CTkSlider(row3, from_=0, to=100, number_of_steps=20,
                                        command=self.on_volume)
        self.vol_slider.set(self.cfg["volume"])
        self.vol_slider.grid(row=1, column=1, sticky="ew", pady=(4, 10))
        self.vol_val.grid(row=1, column=2, padx=6)
        self.pitch_hint = ctk.CTkLabel(row3, text="", text_color=MUTED)
        self.pitch_hint.grid(row=1, column=3, columnspan=3, sticky="w", padx=(16, 10))

        # ---- 按钮
        row4 = ctk.CTkFrame(self)
        row4.grid(row=5, column=0, sticky="ew", padx=16, pady=(4, 2))
        # claude-root-minipc 2026-12-10：S7 圆环动效放在朗读按钮左边，随合成/播放/暂停变化
        self.viz = PlayViz(row4, 52, self._scale)
        self.viz.pack(side="left", padx=(10, 8), pady=6)
        self.btn_speak = ctk.CTkButton(row4, text="朗读", width=110, height=38,
                                       corner_radius=19,
                                       font=ctk.CTkFont(size=15, weight="bold"),
                                       command=self.on_speak)
        self.btn_speak.pack(side="left")
        self.btn_pause = ctk.CTkButton(row4, text="暂停", width=90, height=38,
                                       command=self.on_pause, state="disabled", **GHOST)
        self.btn_pause.pack(side="left", padx=8)
        self.btn_stop = ctk.CTkButton(row4, text="停止", width=90, height=38,
                                      command=self.on_stop, state="disabled", **GHOST)
        self.btn_stop.pack(side="left")
        self.btn_replay = ctk.CTkButton(row4, text="重播上次", width=100, height=38,
                                        command=self.on_replay, state="disabled", **GHOST)
        self.btn_replay.pack(side="left", padx=8)
        self.btn_export = ctk.CTkButton(row4, text="导出音频", width=100, height=38,
                                        command=self.on_export, state="disabled", **GHOST)
        self.btn_export.pack(side="left")
        self.btn_refresh = ctk.CTkButton(row4, text="刷新音色", width=100, height=38,
                                         command=self.on_refresh, **GHOST)
        self.btn_refresh.pack(side="right", padx=(0, 10))
        # Claude 2026-12-10：循环播放的是已合成好的那段音频，不会反复合成（在线不重复请求）
        self.loop_var = ctk.BooleanVar(value=bool(self.cfg["loop"]))
        ctk.CTkCheckBox(row4, text="循环朗读", variable=self.loop_var,
                        command=self.on_loop_toggle).pack(side="right", padx=12)

        # ---- 状态栏
        bar = ctk.CTkFrame(self, height=34)
        bar.grid(row=6, column=0, sticky="ew", padx=16, pady=(4, 12))
        self.status = ctk.CTkLabel(bar, text="就绪", anchor="w")
        self.status.pack(side="left", padx=12, pady=3)
        self.engine_label = ctk.CTkLabel(bar, text="引擎：—", anchor="e", text_color=MUTED)
        self.engine_label.pack(side="right", padx=12, pady=3)

        self.on_rate(self.cfg["rate"])
        self.on_pitch(self.cfg["pitch"])
        self.on_volume(self.cfg["volume"])
        self.on_mode_change(self.cfg["mode"])
        self.update_count()

    # ------------------------------------------------------------ 小工具
    def _init_mixer(self) -> None:
        try:
            import pygame

            pygame.mixer.init()
            self.mixer_ok = True
        except Exception as exc:  # noqa: BLE001
            log.error("播放器初始化失败：%s", type(exc).__name__)
            self.set_status("播放器初始化失败，请检查音频设备（仍可导出音频）", "warn")

    def lang_code(self) -> str:
        return {n: c for c, n in te.LANGUAGES}[self.lang_menu.get()]

    def gender_code(self) -> str:
        return GENDERS[self.gender_menu.get()]

    def set_status(self, text: str, level: str = "info") -> None:
        colors = {"info": TEXT, "warn": WARN, "err": ERR, "ok": OK}
        self.status.configure(text=text, text_color=colors.get(level, TEXT))

    def update_count(self) -> None:
        n = len(self.textbox.get("1.0", "end-1c"))
        self.count_label.configure(text=f"{n} 字")

    def clear_text(self) -> None:
        self.textbox.delete("1.0", "end")
        self.update_count()

    def paste_text(self) -> None:
        try:
            self.textbox.insert("insert", self.clipboard_get())
        except Exception:  # noqa: BLE001 - 剪贴板为空或非文本
            self.set_status("剪贴板没有可粘贴的文本", "warn")
        self.update_count()

    def on_rate(self, v) -> None:
        self.rate_val.configure(text=f"{int(float(v)):+d}%")

    def on_pitch(self, v) -> None:
        self.pitch_val.configure(text=f"{int(float(v)):+d}Hz")

    def on_volume(self, v) -> None:
        self.vol_val.configure(text=f"{int(float(v))}%")
        if self.mixer_ok:
            try:
                import pygame

                pygame.mixer.music.set_volume(float(v) / 100.0)
            except Exception:  # noqa: BLE001
                pass

    def on_mode_change(self, mode: str) -> None:
        offline = mode == "OFFLINE"
        self.pitch_slider.configure(state="disabled" if offline else "normal")
        self.online_menu.configure(state="disabled" if offline else "normal")
        if offline:
            self.pitch_hint.configure(
                text="离线引擎不支持音调调节；OFFLINE 下文本不会上传到任何服务")
        else:
            self.pitch_hint.configure(
                text="AUTO/ONLINE 会把文本发送给微软在线语音服务；敏感内容请切 OFFLINE")
        self.refresh_voice_menus()

    # -------------------------------------------------- 音色加载与下拉刷新
    def _load_local_voices(self) -> None:
        try:
            sysv, problems = te.list_offline_voices()
        except Exception as exc:  # noqa: BLE001
            sysv, problems = [], [f"本地音色枚举异常：{type(exc).__name__}"]
        try:
            neural = tn.list_voices()
        except Exception as exc:  # noqa: BLE001
            neural = []
            problems.append(f"神经音色不可用：{type(exc).__name__}")
        self.q.put(("local_voices", (sysv, neural, problems)))

    def _refresh_online_voices(self) -> None:
        try:
            voices = te.list_online_voices()
            te.save_voice_cache(VOICES_FILE, voices)
            self.q.put(("online_voices", voices))
        except te.EngineError as exc:
            self.q.put(("online_voices_fail", str(exc)))

    def refresh_voice_menus(self) -> None:
        """刷新三个音色下拉。已选中的音色只要还在新列表里就保留，不被冲掉。"""
        lang, gender = self.lang_code(), self.gender_code()

        # ---- 在线
        picked = te.filter_online(self.online_voices, lang, gender)
        labels = [te.online_label(v) for v in picked] or ["（该语言/性别没有在线音色）"]
        self.online_menu.configure(values=labels)
        self._set_menu_keep(self.online_menu, labels)

        # ---- 离线神经：语言映射不到的音色（西语/日语等）不参与中文匹配
        nv = [v for v in self.neural_voices
              if lang in v["locales"] and (gender == "All" or v["gender"] == gender)]
        if not nv and self.neural_voices:
            auto, _note = tn.match_voice(self.neural_voices, lang, gender)
            nv = [auto] if auto else []
        if nv:
            nlabels = [v["name"] for v in nv]
            self.neural_menu.configure(values=nlabels, state="normal")
            self._set_menu_keep(self.neural_menu, nlabels)
        else:
            msg = ("（未安装神经模型）" if not self.neural_voices
                   else "（本语言没有神经音色）")
            self.neural_menu.configure(values=[msg], state="disabled")
            self.neural_menu.set(msg)
        self._neural_choices = nv

        # ---- 离线系统
        sv = [v for v in self.system_voices
              if self._lang_ok(v, lang) and (gender == "All" or v["gender"] == gender)]
        if not sv and self.system_voices:
            auto, _note = te.match_offline_voice(self.system_voices, lang, gender)
            sv = [auto] if auto else []
        if sv:
            slabels = [v["name"] for v in sv]
            self.system_menu.configure(values=slabels, state="normal")
            self._set_menu_keep(self.system_menu, slabels)
        else:
            msg = "（没有匹配的系统音色，请安装语音包）" if self.system_voices else "（检测中）"
            self.system_menu.configure(values=[msg], state="disabled")
            self.system_menu.set(msg)
        self._system_choices = sv

        self.refresh_presets()

    @staticmethod
    def _set_menu_keep(menu, values: list[str]) -> None:
        """保留当前选择：还在列表里就不动，否则取第一项。"""
        cur = menu.get()
        menu.set(cur if cur in values else values[0])

    @staticmethod
    def _lang_ok(voice: dict, lang: str) -> bool:
        if lang == "MULTI":
            return True
        return lang in voice["locales"]

    def refresh_presets(self) -> None:
        """预设按当前语言 + 性别过滤：选男声就不该再列出女声预设。"""
        lang, gender = self.lang_code(), self.gender_code()
        avail = {v["ShortName"] for v in self.online_voices}
        items = [NO_PRESET]
        for p in presets.filter_presets(lang, gender):
            if not avail or p["online"] in avail:
                items.append(p["name"])
        if len(items) == 1:
            items.append("（该语言/性别暂无预设，请直接选音色）")
        self.preset_menu.configure(values=items)
        if self.preset_menu.get() not in items:
            self.preset_menu.set(items[0])
            self.active_preset = None

    def on_preset(self, label: str) -> None:
        """选中预设：三个引擎的音色一次钉死，避免三边不一致。"""
        if label == NO_PRESET or label.startswith("（"):
            self.active_preset = None
            self.set_status("已取消预设，改为手动选音色")
            return
        p = presets.find(label)
        if p is None:
            return
        self.active_preset = p
        self.lang_menu.set(dict(te.LANGUAGES).get(p["lang"], "简体中文"))
        self.gender_menu.set({"Male": "男声", "Female": "女声"}[p["gender"]])
        self.refresh_voice_menus()
        self.preset_menu.set(label)

        notes = []
        match = next((lb for lb in self.online_menu.cget("values")
                      if lb.startswith(p["online"])), None)
        if match:
            self.online_menu.set(match)
        else:
            notes.append("在线音色不在当前列表")

        if p["neural"]:
            voice = next((v for v in self.neural_voices if v["id"] == p["neural"]), None)
            if voice:
                self.neural_menu.configure(values=[voice["name"]], state="normal")
                self.neural_menu.set(voice["name"])
                self._neural_choices = [voice]
            else:
                notes.append("神经音色未安装")
        else:
            self.neural_menu.configure(values=["（本语言无神经音色）"], state="disabled")
            self.neural_menu.set("（本语言无神经音色）")
            self._neural_choices = []

        if p["system_lang"]:
            voice, note = te.match_offline_voice(
                self.system_voices, p["system_lang"], p["gender"])
            if voice:
                self.system_menu.configure(values=[voice["name"]], state="normal")
                self.system_menu.set(voice["name"])
                self._system_choices = [voice]
            else:
                notes.append(note)
                self._system_choices = []
        else:
            self.system_menu.configure(values=["（本语言无系统音色）"], state="disabled")
            self.system_menu.set("（本语言无系统音色）")
            self._system_choices = []

        tail = ("；注意：" + "，".join(notes)) if notes else ""
        self.set_status(f"已套用预设：{p['name']}（在线 {p['online']}）{tail}",
                        "warn" if notes else "info")

    def on_refresh(self) -> None:
        self.set_status("正在刷新音色…")
        threading.Thread(target=self._load_local_voices, daemon=True).start()
        if self.mode_var.get() == "OFFLINE":
            self.set_status("OFFLINE 模式只枚举本地音色，不访问在线服务")
        else:
            threading.Thread(target=self._refresh_online_voices, daemon=True).start()

    # ------------------------------------------------------------ 合成流程
    def _current_online_short(self) -> str:
        label = self.online_menu.get()
        return label.split(" ")[0] if label and not label.startswith("（") else ""

    def on_speak(self) -> None:
        text = self.textbox.get("1.0", "end-1c").strip()
        if not text:
            self.set_status("请先输入要朗读的文本", "warn")
            return
        if self.worker and self.worker.is_alive():
            self.set_status("上一个任务还在进行，请先停止", "warn")
            return
        # claude-root-minipc 2026-12-10：S8 首次在线发送文本前告知（V06 §4）；
        # 没勾"记住"时本次运行只问一次
        if (self.mode_var.get() != "OFFLINE" and not self.cfg["online_notice_ok"]
                and not self._notice_seen):
            self._online_notice(self._after_notice)
            return

        self._discard_result()

        # Claude 2026-12-10：先清洗再分析语言，否则 URL 里的英文会把混排判断带偏
        clean_note = ""
        if self.clean_var.get():
            cleaned, cstats = tts_text.clean(text, bool(self.drop_code_var.get()))
            clean_note = tts_text.summary(cstats)
            if not cleaned:
                self.set_status("清理后没有可朗读的内容（整段都是符号或代码）", "warn")
                return
            if cleaned != text:
                log.info("文本清洗：%d -> %d 字 %s", len(text), len(cleaned), cstats)
            text = cleaned

        # 中文在线音色遇到英文会逐字母拼读，预设里有多语言音色就自动换
        online_voice = self._current_online_short()
        neural_override = system_override = None
        mix_note = ""
        if self.active_preset and self.auto_lang_var.get():
            info = tts_g2p.analyze(text)
            # 第一步：中文内容用中文音色、英文内容用英文音色
            routed, route_note = presets.route_by_text(self.active_preset, info)
            # 第二步：混排时在线换多语言音色，避免中文音色逐字母拼读英文
            online_voice, mix_note = presets.pick_online_voice(routed, info["en"] > 0)
            notes = [n for n in (route_note, mix_note) if n]
            mix_note = "；".join(notes)
            if routed is not self.active_preset:
                neural_override = next(
                    (v for v in self.neural_voices if v["id"] == routed["neural"]), None)
                if routed["system_lang"]:
                    system_override, _n = te.match_offline_voice(
                        self.system_voices, routed["system_lang"], routed["gender"])
            if notes:
                log.info("按文本语言路由：%s -> 在线 %s（%s）",
                         self.active_preset["name"], online_voice, mix_note)

        self.job_id += 1
        neural = neural_override or (
            self._neural_choices[0] if getattr(self, "_neural_choices", None) else None)
        system = system_override or (
            self._system_choices[0] if getattr(self, "_system_choices", None) else None)
        job = Job(self.job_id, text, self.mode_var.get(), self.lang_code(),
                  self.gender_code(), online_voice, neural, system,
                  bool(self.prefer_var.get()), int(self.rate_slider.get()),
                  int(self.pitch_slider.get()), SESSION_DIR)
        self.active_job = job
        self.job_started = time.monotonic()
        self.job_budget = WATCHDOG_BASE + WATCHDOG_PER_CHAR * len(text)
        self.job_warned = 0
        self.btn_speak.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.btn_pause.configure(state="disabled")
        notes_all = "；".join(n for n in (clean_note, mix_note) if n)
        self.set_status("正在合成…" + ("（" + notes_all + "）" if notes_all else ""))
        self.viz.set_state("busy")
        self.worker = threading.Thread(target=self._run_job, args=(job,), daemon=True)
        self.worker.start()

    def _run_job(self, job: Job) -> None:
        """后台线程：按模式依次尝试引擎，只通过队列回报。"""
        reasons: list[str] = []
        try:
            if job.mode == "ONLINE":
                chain = [("online", None)]
            else:
                # 发行版禁用神经音色（V06 §2）：不可用时不进链，免得每次先吃一次失败
                offline = ([("neural", None), ("system", None)] if job.prefer_neural
                           else [("system", None), ("neural", None)])
                if not tn.available():
                    offline = [("system", None)]
                if job.mode == "OFFLINE":
                    chain = offline
                else:  # AUTO
                    chain = []
                    if time.monotonic() >= self.online_fail_until:
                        chain.append(("online", None))
                    else:
                        reasons.append("在线处于 30 秒故障冷却期，本次直接用离线")
                    chain += offline

            for idx, (kind, _unused) in enumerate(chain):
                if idx > 0:
                    self.q.put(("fallback", (job.id, kind, reasons[-1] if reasons else "")))
                try:
                    path, engine_name = self._try_engine(job, kind)
                except te.EngineError as exc:
                    reasons.append(f"{self._engine_cn(kind)}：{exc}")
                    log.warning("job %d %s 失败 kind=%s %s", job.id, kind, exc.kind, exc)
                    if kind == "online" and exc.kind in ("network", "service"):
                        self.online_fail_until = time.monotonic() + ONLINE_COOLDOWN
                    continue
                self.q.put(("done", (job.id, path, engine_name, reasons)))
                return

            self.q.put(("failed", (job.id, reasons)))
        except Exception as exc:  # noqa: BLE001 - 后台线程不能把异常抛给 Tk
            log.error("job %d 异常 %s", job.id, type(exc).__name__)
            self.q.put(("failed", (job.id, reasons + [f"内部错误 {type(exc).__name__}"])))

    @staticmethod
    def _engine_cn(kind: str) -> str:
        return {"online": "在线 Edge TTS", "neural": "离线神经音色",
                "system": "离线系统语音"}[kind]

    def _try_engine(self, job: Job, kind: str) -> tuple[Path, str]:
        if kind == "online":
            if not job.online_voice:
                raise te.EngineError("没有可用的在线音色", "voice")
            out = job.out_dir / f"j{job.id}.mp3"
            te.synthesize_online(job.text, out, job.online_voice, job.rate, job.pitch)
            return out, f"在线 Edge TTS · {job.online_voice}"
        if kind == "neural":
            voice = job.neural_voice
            if voice is None:
                voices = self.neural_voices
                voice, _note = tn.match_voice(voices, job.lang, job.gender)
            if voice is None:
                raise te.EngineError("没有可用的神经音色", "voice")
            out = job.out_dir / f"j{job.id}n.wav"
            tn.synthesize(job.text, out, voice, job.rate)
            return out, f"离线神经 · {voice['name']}"
        voice = job.system_voice
        if voice is None:
            voice, note = te.match_offline_voice(self.system_voices, job.lang, job.gender)
            if voice is None:
                raise te.EngineError(note, "voice")
        out = job.out_dir / f"j{job.id}s.wav"
        te.synthesize_offline(job.text, out, voice, job.rate)
        return out, f"离线系统 · {voice['name']}"

    # -------------------------------------------------------- 队列与播放
    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        self._check_playback()
        self._check_watchdog()
        self.after(120, self._poll_queue)

    def _handle(self, kind: str, payload) -> None:
        if kind == "local_voices":
            sysv, neural, problems = payload
            self.system_voices, self.neural_voices = sysv, neural
            self.offline_problems = problems
            self.refresh_voice_menus()
            if problems:
                log.warning("离线枚举问题：%s", "; ".join(problems))
            return
        if kind == "online_voices":
            self.online_voices = payload
            self.refresh_voice_menus()
            return
        if kind == "online_voices_fail":
            self.set_status(f"在线音色列表未更新（{payload}），继续使用本地缓存", "warn")
            return

        jid = payload[0]
        if self.active_job is None or jid != self.active_job.id:
            return  # 迟到结果，丢弃
        if kind == "fallback":
            _j, nxt, reason = payload
            self.set_status(f"在线不可用，正在切换{self._engine_cn(nxt)}：{reason}", "warn")
            return
        if kind == "done":
            _j, path, engine_name, reasons = payload
            self.result_path, self.result_engine = path, engine_name
            elapsed = time.monotonic() - getattr(self, "job_started", time.monotonic())
            size_kb = path.stat().st_size / 1024 if path.exists() else 0
            write_metric(engine_name, len(self.active_job.text), elapsed, size_kb,
                         "成功", reasons[-1] if reasons else "")
            self.engine_label.configure(text=f"引擎：{engine_name}")
            tail = f"（{reasons[-1]}）" if reasons else ""
            self.set_status(f"合成完成，正在播放{tail}", "ok")
            self.btn_speak.configure(state="normal")
            self.btn_export.configure(state="normal")
            self.btn_replay.configure(state="normal")
            self._play(path)
            return
        if kind == "failed":
            _j, reasons = payload
            detail = "；".join(reasons) or "未知原因"
            elapsed = time.monotonic() - getattr(self, "job_started", time.monotonic())
            write_metric("无", len(self.active_job.text), elapsed, 0, "失败", detail)
            self.set_status(f"合成失败：{detail}", "err")
            self.engine_label.configure(text="引擎：—")
            self.btn_speak.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            self.active_job = None
            self.viz.set_state("idle")

    def _check_watchdog(self) -> None:
        """合成超过预算只提示和记日志，不强杀线程（COM/ONNX 杀不干净）。"""
        if not (self.active_job and self.worker and self.worker.is_alive()):
            return
        elapsed = time.monotonic() - getattr(self, "job_started", time.monotonic())
        budget = getattr(self, "job_budget", WATCHDOG_BASE)
        if self.job_warned == 0 and elapsed > budget:
            self.job_warned = 1
            log.warning("合成超出预算：已 %.0fs，预算 %.0fs，字数 %d，模式 %s",
                        elapsed, budget, len(self.active_job.text), self.active_job.mode)
            self.set_status(f"合成已 {elapsed:.0f} 秒（预算 {budget:.0f} 秒），仍在进行…",
                            "warn")
        elif self.job_warned == 1 and elapsed > budget * WATCHDOG_HARD_MULT:
            self.job_warned = 2
            log.error("合成疑似卡死：已 %.0fs（预算 %.0fs 的 %gx），字数 %d，模式 %s",
                      elapsed, budget, WATCHDOG_HARD_MULT,
                      len(self.active_job.text), self.active_job.mode)
            self.set_status(
                f"合成已 {elapsed:.0f} 秒，明显异常。建议点「停止」后重试或换引擎"
                "（后台线程不会被强杀，详见 data\\logs\\app.error.log）", "err")

    def _play(self, path: Path) -> None:
        if not self.mixer_ok:
            self.set_status("音频设备不可用，已生成文件可直接导出", "warn")
            self.btn_stop.configure(state="disabled")
            self.viz.set_state("idle")
            return
        try:
            import pygame

            pygame.mixer.music.load(str(path))
            pygame.mixer.music.set_volume(self.vol_slider.get() / 100.0)
            pygame.mixer.music.play()
            self.playing, self.paused = True, False
            self.viz.set_state("playing")
            self.btn_pause.configure(state="normal", text="暂停")
            self.btn_stop.configure(state="normal")
        except Exception as exc:  # noqa: BLE001
            log.error("播放失败：%s", type(exc).__name__)
            self.set_status(f"播放失败：{type(exc).__name__}（文件已生成，可导出）", "err")
            self.playing = False
            self.btn_stop.configure(state="disabled")
            self.viz.set_state("idle")

    def _check_playback(self) -> None:
        if not (self.playing and self.mixer_ok) or self.paused:
            return
        try:
            import pygame

            if not pygame.mixer.music.get_busy():
                self.playing = False
                # Claude 2026-12-10：循环朗读。重播同一个音频文件，不重新合成
                if (self.loop_var.get() and self.result_path
                        and self.result_path.exists()):
                    self.loop_count += 1
                    self._play(self.result_path)
                    if self.playing:
                        self.set_status(
                            f"循环朗读 · 第 {self.loop_count + 1} 遍 · {self.result_engine}")
                        return
                self.loop_count = 0
                self.btn_pause.configure(state="disabled", text="暂停")
                self.btn_stop.configure(state="disabled")
                self.viz.set_state("idle")
                self.set_status(f"播放完成 · {self.result_engine}", "ok")
        except Exception:  # noqa: BLE001
            self.playing = False

    def on_pause(self) -> None:
        if not (self.playing and self.mixer_ok):
            return
        import pygame

        if self.paused:
            pygame.mixer.music.unpause()
            self.paused = False
            self.viz.set_state("playing")
            self.btn_pause.configure(text="暂停")
            self.set_status("继续播放")
        else:
            pygame.mixer.music.pause()
            self.paused = True
            self.viz.set_state("paused")
            self.btn_pause.configure(text="继续")
            self.set_status("已暂停")

    def on_stop(self) -> None:
        self._stop_playback()
        busy = bool(self.worker and self.worker.is_alive())
        self.active_job = None  # 使当前任务失效，迟到结果不播放
        self.btn_pause.configure(state="disabled", text="暂停")
        self.btn_stop.configure(state="disabled")
        if busy:
            self.set_status("正在取消…（后台合成结束后结果将被丢弃）", "warn")
            self.after(400, self._wait_cancel)
        else:
            self.btn_speak.configure(state="normal")
            self.set_status("已停止")

    def _wait_cancel(self) -> None:
        if self.worker and self.worker.is_alive():
            self.after(400, self._wait_cancel)
            return
        self.btn_speak.configure(state="normal")
        self.set_status("已停止")

    def _stop_playback(self) -> None:
        self.viz.set_state("idle")
        if not self.mixer_ok:
            return
        try:
            import pygame

            pygame.mixer.music.stop()
            pygame.mixer.music.unload()
        except Exception:  # noqa: BLE001
            pass
        self.playing, self.paused = False, False

    def on_loop_toggle(self) -> None:
        """Claude 2026-12-10：勾上时如果已经播完了，就立刻从头开始；
        取消勾选不打断当前这一遍，放完就停。"""
        if not self.loop_var.get():
            self.set_status("循环朗读已关闭，当前这遍放完就停")
            return
        if self.playing:
            self.set_status("循环朗读已开启，放完自动从头再来")
        elif self.result_path and self.result_path.exists():
            self.loop_count = 0
            self._play(self.result_path)
            if self.playing:
                self.set_status(f"循环朗读 · 第 1 遍 · {self.result_engine}")
        else:
            self.set_status("循环朗读已开启，下次朗读完会自动重复")

    def on_replay(self) -> None:
        if self.result_path and self.result_path.exists():
            self.loop_count = 0
            self._play(self.result_path)
            self.set_status(f"重播上次结果 · {self.result_engine}")
        else:
            self.set_status("没有可重播的结果", "warn")
            self.btn_replay.configure(state="disabled")

    def _discard_result(self) -> None:
        """换新任务前先 stop/unload 再删，避免 Windows 文件锁。已导出的文件不动。"""
        self._stop_playback()
        self.loop_count = 0
        old = self.result_path
        self.result_path, self.result_engine = None, ""
        self.btn_export.configure(state="disabled")
        self.btn_replay.configure(state="disabled")
        if old and old.exists():
            try:
                old.unlink()
            except OSError:
                pass

    def on_export(self) -> None:
        if not (self.result_path and self.result_path.exists()):
            self.set_status("没有可导出的完整结果", "warn")
            self.btn_export.configure(state="disabled")
            return
        ext = self.result_path.suffix.lower()
        kind = ("MP3 音频", "*.mp3") if ext == ".mp3" else ("WAV 音频", "*.wav")
        target = filedialog.asksaveasfilename(
            title="导出音频", defaultextension=ext,
            initialfile=f"朗读_{time.strftime('%Y%m%d_%H%M%S')}{ext}",
            filetypes=[kind])
        if not target:
            return
        try:
            shutil.copyfile(self.result_path, target)
            self.set_status(f"已导出：{target}", "ok")
        except OSError as exc:
            log.error("导出失败：%s", type(exc).__name__)
            messagebox.showerror("导出失败", f"无法写入文件：{type(exc).__name__}")

    # ------------------------------------------------- 告知与关于（S8）
    # claude-root-minipc 2026-12-10 13:40 +08：文案按 V06 §4「界面与 README 的交付告知」
    NOTICES = (
        ("在线与离线",
         ("在线合成会把待朗读文本发送给 Microsoft Edge 朗读服务；AUTO 模式在线可用时也会走在线。"
          "刷新在线音色列表会联网。OFFLINE 只用本机已安装的 Windows 语音，文本不离开本机。")),
        ("本地存储与 AI 接口",
         ("设置、缓存、运行日志和临时音频都在本机 %LOCALAPPDATA%\\Win11TTS\\data。"
          "日志只记必要的运行信息，不记朗读全文。AI 接口由本机宿主经 stdio 启动，不监听端口；"
          # claude-root-minipc 2026-12-10 S10：Tk 不做行首禁则，句号曾被挤到行首，这里主动断行
          "\n显式要求在线时仍会联网。")),
        ("未签名与用途",
         ("本软件用于个人求职和技术展示，按现状提供，不承诺服务等级。程序未做代码签名，请用"
          "发布页的校验值核对；公司管理的电脑可能阻止运行。责任限制以适用法律为准。")),
        ("合成音频的使用",
         ("如要商用或再分发合成的音频，请先核对对应 Microsoft 服务或 Windows 语音的条款并取得"
          "授权。上游开源库的许可不包含在线语音服务的使用权。")),
        ("第三方组件",
         "所用开源组件的许可、对应源码和重建材料随发布包一同提供。"),
    )

    # claude-root-minipc 2026-12-10 15:40 +08：名片（S7，V06 §4）。身份与自述原样取自 api-cloud.cc 首页，
    # 不改写；二维码旁同时给博客地址，码失效时仍能找到联系方式
    BLOG_URL = "https://api-cloud.cc/"
    CARD_NAME = "Pitt | AI FDE"
    CARD_ROLE = "AI 原生工程与企业 AI 转型"
    CARD_BIO = ("以 10+ 年企业 IT 工程经验为底座，通过 1 人 + 4 AI Agent 的工程化协作，面向跨行业、跨平台、"
                "跨技术栈的企业真实需求，完成技术研究、需求分析、架构设计、软件研发、测试验证、部署交付与持续迭代。")
    HERO_FILE = "hero-light.png"   # 1024x558，博客 hero-light.jpg 构建时转成
    QR_FILE = "wechat-qr.png"                  # 720x720

    @staticmethod
    def _asset(name: str) -> tk.PhotoImage | None:
        """打包后图片在 _internal/assets（sys._MEIPASS），源码运行时在仓库 assets/。缺图只记日志不崩。"""
        base = Path(getattr(sys, "_MEIPASS", APP_DIR))
        try:
            return tk.PhotoImage(file=str(base / "assets" / name))
        except (tk.TclError, OSError) as exc:
            log.warning("名片图片加载失败：%s %s", name, exc)
            return None

    def _card(self, body, hero_w: int) -> None:
        """关于窗口顶部的名片：主视觉、身份自述、博客链接、微信二维码。"""
        self._card_imgs = []  # 持有引用，否则 PhotoImage 被回收后图片变空白
        hero = self._asset(self.HERO_FILE)
        if hero is not None:
            # Tk 原生 PhotoImage 只能整数缩放：宽度放得下就用原图，否则缩到一半（512）
            if hero_w < hero.width():
                hero = hero.subsample(2)
            self._card_imgs.append(hero)
            tk.Label(body, image=hero, bg=CARD, bd=0, highlightthickness=0).pack(padx=6, pady=(6, 10))
        ctk.CTkLabel(body, text=self.CARD_NAME, text_color=ACCENT,
                     font=ctk.CTkFont(size=18, weight="bold")).pack(anchor="w", padx=10)
        ctk.CTkLabel(body, text=self.CARD_ROLE, font=ctk.CTkFont(size=14, weight="bold")
                     ).pack(anchor="w", padx=10, pady=(2, 4))
        ctk.CTkLabel(body, text=self.CARD_BIO, wraplength=490, justify="left", text_color=MUTED
                     ).pack(anchor="w", padx=10)

        row = ctk.CTkFrame(body, fg_color="transparent", border_width=0)
        row.pack(fill="x", padx=10, pady=(12, 6))
        qr = self._asset(self.QR_FILE)
        if qr is not None:
            # 约 200 逻辑像素见方；整数缩放取最接近的倍数，保留原图白边便于扫码
            qr = qr.subsample(max(1, round(qr.width() / (200 * self._scale))))
            self._card_imgs.append(qr)
            tk.Label(row, image=qr, bg="white", bd=0, highlightthickness=0
                     ).grid(row=0, column=0, rowspan=3, sticky="nw", padx=(0, 16))
        ctk.CTkLabel(row, text="微信扫码联系", font=ctk.CTkFont(size=14, weight="bold")
                     ).grid(row=0, column=1, sticky="sw")
        link = ctk.CTkLabel(row, text="博客 api-cloud.cc", text_color=ACCENT, cursor="hand2",
                            font=ctk.CTkFont(size=14, underline=True))
        link.grid(row=1, column=1, sticky="w", pady=4)
        link.bind("<Button-1>", lambda _e: webbrowser.open(self.BLOG_URL))
        ctk.CTkLabel(row, text="二维码如失效，请访问 api-cloud.cc 获取最新联系方式。",
                     wraplength=260, justify="left", text_color=MUTED
                     ).grid(row=2, column=1, sticky="nw")
        ctk.CTkFrame(body, height=1, fg_color=LINE, border_width=0, corner_radius=0
                     ).pack(fill="x", padx=10, pady=(10, 2))

    def _main_card(self, parent, text_w: int) -> ctk.CTkFrame:
        """主界面右侧的名片：左边二维码，右边身份、自述、博客链接、失效提示。"""
        card = ctk.CTkFrame(parent, fg_color=CARD, border_width=1, border_color=LINE)
        qr = self._asset(self.QR_FILE)
        if qr is not None:
            # 约 150 逻辑像素见方，Tk 只能整数缩放；保留原图白边便于扫码
            self._main_qr = qr.subsample(max(1, round(qr.width() / (150 * self._scale))))
            tk.Label(card, image=self._main_qr, bg="white", bd=0, highlightthickness=0
                     ).grid(row=0, column=0, rowspan=5, sticky="n", padx=10, pady=10)
        ctk.CTkLabel(card, text=self.CARD_NAME, text_color=ACCENT,
                     font=ctk.CTkFont(size=16, weight="bold")).grid(row=0, column=1, sticky="w", pady=(8, 0))
        ctk.CTkLabel(card, text=self.CARD_ROLE, font=ctk.CTkFont(weight="bold")
                     ).grid(row=1, column=1, sticky="w")
        ctk.CTkLabel(card, text=self.CARD_BIO, wraplength=text_w, justify="left", text_color=MUTED
                     ).grid(row=2, column=1, sticky="w", padx=(0, 10))
        line = ctk.CTkFrame(card, fg_color="transparent", border_width=0)
        line.grid(row=3, column=1, sticky="w", pady=(4, 0))
        link = ctk.CTkLabel(line, text="博客 api-cloud.cc", text_color=ACCENT,
                            cursor="hand2", font=ctk.CTkFont(underline=True))
        link.pack(side="left")
        link.bind("<Button-1>", lambda _e: webbrowser.open(self.BLOG_URL))
        ctk.CTkLabel(line, text="　·　微信扫码联系", font=ctk.CTkFont(weight="bold")).pack(side="left")
        ctk.CTkLabel(card, text="二维码如失效，请访问 api-cloud.cc 获取最新联系方式。", text_color=MUTED,
                     font=ctk.CTkFont(size=11)).grid(row=4, column=1, sticky="nw", pady=(0, 8))
        return card

    def _dialog(self, title: str) -> ctk.CTkToplevel:
        win = ctk.CTkToplevel(self)
        win.title(title)
        win.transient(self)
        win.resizable(False, False)
        return win

    def _center(self, win) -> None:
        """对话框放到主窗口正中（Windows 默认会放在屏幕左上角附近）。"""
        win.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - win.winfo_width()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - win.winfo_height()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _online_notice(self, done) -> None:
        """首次在线发送前的告知。done(choice, remember)，choice 为 online/offline/cancel。"""
        win = self._dialog("在线朗读前请知悉")
        remember = ctk.BooleanVar(value=False)

        def finish(choice: str) -> None:
            keep = bool(remember.get())
            win.grab_release()
            win.destroy()
            done(choice, keep)

        box = ctk.CTkFrame(win)
        box.pack(fill="both", expand=True, padx=16, pady=16)
        ctk.CTkLabel(box, text="在线朗读会把文本发给微软", text_color=ACCENT,
                     font=ctk.CTkFont(size=16, weight="bold")).pack(anchor="w", padx=18,
                                                                    pady=(16, 6))
        ctk.CTkLabel(box, text=self.NOTICES[0][1], wraplength=440, justify="left"
                     ).pack(anchor="w", padx=18)
        ctk.CTkLabel(box, text="敏感内容请改用离线朗读。", text_color=MUTED
                     ).pack(anchor="w", padx=18, pady=(6, 0))
        ctk.CTkCheckBox(box, text="记住我的选择，以后不再提示", variable=remember
                        ).pack(anchor="w", padx=18, pady=(12, 4))
        btns = ctk.CTkFrame(box, fg_color="transparent", border_width=0)
        btns.pack(fill="x", padx=18, pady=(8, 16))
        ctk.CTkButton(btns, text="继续在线朗读", width=130, corner_radius=19,
                      command=lambda: finish("online")).pack(side="left")
        ctk.CTkButton(btns, text="改用离线朗读", width=120, **GHOST,
                      command=lambda: finish("offline")).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="取消", width=70, **GHOST,
                      command=lambda: finish("cancel")).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", lambda: finish("cancel"))
        self._center(win)
        win.after(50, win.grab_set)  # 窗口显示后再抓焦点，否则 Windows 上可能抓不到

    def _after_notice(self, choice: str, remember: bool) -> None:
        if choice == "cancel":
            self.set_status("已取消朗读")
            return
        self._notice_seen = True
        if choice == "offline":
            self.mode_var.set("OFFLINE")
            self.on_mode_change("OFFLINE")
        elif remember:
            self.cfg["online_notice_ok"] = True
            save_settings(self.cfg)
            log.info("在线告知：已确认并记住")
        self.on_speak()

    def on_about(self) -> None:
        if getattr(self, "_about", None) is not None and self._about.winfo_exists():
            self._about.focus()
            return
        from tts_cli import version

        win = self._about = self._dialog("关于 / 联系")
        # 主视觉原图 1024 宽：高缩放下把窗口放宽到能放下原图，放不下时 _card 缩到一半
        hero_w = 1024 if self._scale >= 1.5 else 512
        win_w = min(max(int(580 * self._scale), hero_w + int(90 * self._scale)),
                    self.winfo_screenwidth() - 80)
        win_h = min(int(680 * self._scale), self.winfo_screenheight() - 160)
        win.geometry(f"{win_w}x{win_h}")
        ctk.CTkLabel(win, text="语音朗读 Win11TTS", text_color=ACCENT,
                     font=ctk.CTkFont(size=18, weight="bold")).pack(anchor="w", padx=20,
                                                                    pady=(18, 0))
        ctk.CTkLabel(win, text=f"版本 {version()} · 在线 Edge / Windows 系统语音 / CLI·MCP 接口",
                     text_color=MUTED).pack(anchor="w", padx=20, pady=(2, 10))
        body = ctk.CTkScrollableFrame(win, fg_color=CARD, corner_radius=14,
                                      border_width=1, border_color=LINE)
        body.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self._card(body, hero_w if win_w >= hero_w + int(90 * self._scale) else 512)
        d = int(10 * self._scale)
        for title, text in self.NOTICES:
            row = ctk.CTkFrame(body, fg_color="transparent", border_width=0)
            row.pack(fill="x", padx=6, pady=8)
            dot = ctk.CTkCanvas(row, width=d, height=d, bg=CARD, highlightthickness=0)
            dot.create_oval(1, 1, d - 1, d - 1, fill=ACCENT, outline="")
            dot.grid(row=0, column=0, padx=(4, 10), pady=(6, 0), sticky="n")
            ctk.CTkLabel(row, text=title, font=ctk.CTkFont(size=14, weight="bold")
                         ).grid(row=0, column=1, sticky="w")
            ctk.CTkLabel(row, text=text, wraplength=470, justify="left", text_color=MUTED
                         ).grid(row=1, column=1, sticky="w")
        self._center(win)

    # ------------------------------------------------------------- 关闭
    def on_close(self) -> None:
        self.active_job = None
        self._stop_playback()
        self.cfg.update({
            "mode": self.mode_var.get(),
            "lang": self.lang_code(),
            "gender": self.gender_menu.get(),
            "online_voice": self._current_online_short() or self.cfg["online_voice"],
            # 菜单禁用时显示的是占位文字（如“（未安装神经模型）”），不能覆盖已保存的选择
            "neural_voice": (self.neural_menu.get() if getattr(self, "_neural_choices", None)
                             else self.cfg["neural_voice"]),
            "system_voice": (self.system_menu.get() if getattr(self, "_system_choices", None)
                             else self.cfg["system_voice"]),
            "prefer_neural": bool(self.prefer_var.get()),
            "auto_lang": bool(self.auto_lang_var.get()),
            "clean_text": bool(self.clean_var.get()),
            "drop_code_blocks": bool(self.drop_code_var.get()),
            "loop": bool(self.loop_var.get()),
            "rate": int(self.rate_slider.get()),
            "pitch": int(self.pitch_slider.get()),
            "volume": int(self.vol_slider.get()),
        })
        save_settings(self.cfg)
        try:
            shutil.rmtree(SESSION_DIR, ignore_errors=True)
        except OSError:
            pass
        self.destroy()


def main() -> None:
    setup_logging()
    log.info("启动 Win11TTS")
    apply_theme()
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
