# -*- mode: python ; coding: utf-8 -*-
# Win11TTS 打包配置：onedir，两个入口共用一份 _internal（V06 §2）
# claude-root-minipc 2026-12-10 13:20 +08
# 依据：https://pyinstaller.org/en/stable/spec-files.html  "Multipackaging with One-Folder Apps"
#   —— 多个 onedir 程序用同一个 COLLECT，共享依赖目录。
# 用法：pyinstaller --noconfirm --clean win11tts.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH)
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
nums = [int(x) for x in VERSION.split(".")] + [0] * 4
VER4 = tuple(nums[:4])

# EXE 版本资源：由 VERSION 一处生成，产物名同样取它
version_txt = ROOT / "build" / "version_info.txt"
version_txt.parent.mkdir(exist_ok=True)
version_txt.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={VER4}, prodvers={VER4}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('080404b0', [
      StringStruct('CompanyName', 'api-cloud.cc'),
      StringStruct('FileDescription', 'Win11 语音朗读'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('ProductName', 'Win11 语音朗读'),
      StringStruct('ProductVersion', '{VERSION}'),
      StringStruct('OriginalFilename', '语音朗读.exe')])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
""", encoding="utf-8")

# claude-root-minipc 2026-12-10 15:30 +08：名片两图（S7/S13）。图片不入库，构建前由 workflow 按 assets.lock
# 下载校验到 assets/；缺图直接构建失败，不出没有名片的包
ASSETS = [line.split()[1].replace(".jpg", ".png") for line in (ROOT / "assets.lock").read_text(encoding="utf-8").splitlines()
          if line.strip() and not line.startswith("#")]
missing = [n for n in ASSETS if not (ROOT / "assets" / n).is_file()]
if missing:
    raise SystemExit(f"缺少名片素材 {missing}：先按 assets.lock 下载到 assets/")
datas = ([(str(ROOT / "VERSION"), ".")] + [(str(ROOT / "assets" / n), "assets") for n in ASSETS]
         + collect_data_files("customtkinter"))
# 发行版不含 Kokoro：环境里本来就没装，这里再显式排除，防止误入
excludes = ["kokoro_onnx", "onnxruntime", "misaki", "espeakng_loader", "phonemizer",
            "numpy", "jieba"]

gui_a = Analysis([str(ROOT / "app.pyw")], pathex=[str(ROOT)], datas=datas,
                 excludes=excludes, noarchive=False)
cli_a = Analysis([str(ROOT / "tts_cli.py")], pathex=[str(ROOT)], datas=datas,
                 excludes=excludes, noarchive=False)

gui_exe = EXE(PYZ(gui_a.pure), gui_a.scripts, [], exclude_binaries=True,
              name="语音朗读", console=False, version=str(version_txt), upx=False)
cli_exe = EXE(PYZ(cli_a.pure), cli_a.scripts, [], exclude_binaries=True,
              name="语音朗读-cli", console=True, version=str(version_txt), upx=False)

coll = COLLECT(gui_exe, gui_a.binaries, gui_a.datas,
               cli_exe, cli_a.binaries, cli_a.datas,
               upx=False, name=f"Win11TTS-{VERSION}")
