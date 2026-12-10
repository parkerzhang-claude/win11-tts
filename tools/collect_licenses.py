# 收集发行包的许可材料（V06 §5.2，S12）
# claude-root-minipc 2026-12-10 +08
# 用法（CI，PyInstaller 之后）：.venv\Scripts\python tools\collect_licenses.py --dist dist\Win11TTS-<ver>
# 做的事：
#   1. 把仓库 licenses/、THIRD-PARTY-NOTICES.txt、README.txt 拷进发行目录；
#   2. 按 requirements.lock（+ PyInstaller 两个包）从实际安装的 dist-info 拷许可文件，写 licenses/python/INDEX.txt；
#   3. 拷构建机 CPython 安装目录的 LICENSE.txt；
#   4. 记录构建机实际的 Python / OpenSSL / Tcl-Tk / zlib 版本（NOTICES 不写死版本号）。
# 某个包找不到许可文件就失败退出（pygame-ce 的 wheel 本来不带，用仓库里 sdist 的 LGPL.txt，列为已知例外）。
import argparse
import importlib.metadata as md
import re
import shutil
import ssl
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LICENSE_NAME = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|AUTHORS)", re.I)
# wheel 不带许可文件、已由仓库 licenses/ 覆盖的包
KNOWN_NO_FILE = {"pygame-ce": "licenses/pygame-ce-2.5.8.LGPL.txt（取自 pygame-ce 2.5.8 sdist docs/LGPL.txt）"}
BUILD_PKGS = ["pyinstaller", "pyinstaller-hooks-contrib"]  # 引导程序和运行时 hook 会嵌进 EXE


def locked_names(lock: Path) -> list[str]:
    names = []
    for line in lock.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==", line)
        if m:
            names.append(m.group(1))
            continue
        # 收件人按 BUILD.md 换入的本地 wheel：./wheels/<名>-<版本>-....whl（名里的 _ 还原成 -）
        m = re.match(r"^\./wheels/([A-Za-z0-9_.]+?)-\d[^/\s]*\.whl\s", line)
        if m:
            names.append(m.group(1).replace("_", "-").lower())
    return names


def license_files(dist: md.Distribution) -> list[Path]:
    out = []
    for f in dist.files or []:
        parts = f.parts
        if not parts or not parts[0].endswith(".dist-info"):
            continue
        if "licenses" in parts[1:-1] or LICENSE_NAME.match(parts[-1]):
            out.append(Path(str(dist.locate_file(f))))
    return out


def license_label(dist: md.Distribution) -> str:
    meta = dist.metadata
    if "License-Expression" in meta:
        return meta["License-Expression"]
    lic = (meta["License"] if "License" in meta else "").strip().splitlines()
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or []
                   if c.startswith("License ::")]
    parts = []
    if lic and len(lic[0]) < 80:
        parts.append(lic[0])
    parts += classifiers
    return " / ".join(parts) or "（元数据未写，见许可文件）"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", required=True, help="PyInstaller 输出目录 dist\\Win11TTS-<ver>")
    target = Path(ap.parse_args().dist)
    if not target.is_dir():
        print(f"ERROR 发行目录不存在：{target}", file=sys.stderr)
        return 1

    lic_dir = target / "licenses"
    shutil.copytree(ROOT / "licenses", lic_dir, dirs_exist_ok=True)
    for name in ("THIRD-PARTY-NOTICES.txt", "README.txt"):
        shutil.copy2(ROOT / name, target / name)

    # Python 包
    py_dir = lic_dir / "python"
    py_dir.mkdir(exist_ok=True)
    names = locked_names(ROOT / "requirements.lock") + BUILD_PKGS
    index = ["# 构建时从已安装包的元数据生成；“元数据许可”只是包作者填写的字段，以同目录许可文件正文为准。",
             "# 包名 | 版本 | 元数据许可 | 许可文件"]
    missing = []
    for name in names:
        dist = md.distribution(name)
        ver = dist.version
        files = license_files(dist)
        dest = py_dir / f"{name}-{ver}"
        copied = []
        for f in files:
            dest.mkdir(exist_ok=True)
            out = dest / f.name
            if out.exists():  # 同名文件放在不同子目录时（如 licenses/LICENSE 与 LICENSE）
                out = dest / f"{f.parent.name}-{f.name}"
            shutil.copy2(f, out)
            copied.append(out.relative_to(target).as_posix())
        if not copied:
            if name in KNOWN_NO_FILE:
                copied = [KNOWN_NO_FILE[name]]
            else:
                missing.append(name)
        index.append(f"{name} | {ver} | {license_label(dist)} | {'; '.join(copied) or '缺'}")
    (py_dir / "INDEX.txt").write_text("\n".join(index) + "\n", encoding="utf-8")

    # 构建机 CPython
    py_ver = "%d.%d.%d" % sys.version_info[:3]
    cpy = Path(sys.base_prefix) / "LICENSE.txt"
    if not cpy.is_file():
        print(f"ERROR 构建机 Python 安装目录缺 LICENSE.txt：{cpy}", file=sys.stderr)
        return 1
    shutil.copy2(cpy, lic_dir / f"CPython-{py_ver}.LICENSE.txt")

    import tkinter  # 只取版本号，不建窗口
    versions = [
        "# 构建机（GitHub Actions runner）上实际打进包的运行时版本，由 tools/collect_licenses.py 生成",
        f"Python: {sys.version.splitlines()[0]}",
        f"OpenSSL (libcrypto-3.dll / libssl-3.dll): {ssl.OPENSSL_VERSION}",
        f"Tcl/Tk (tcl86t.dll / tk86t.dll): Tcl {tkinter.Tcl().eval('info patchlevel')} / Tk {tkinter.TkVersion}",
        f"zlib (zlib1.dll, 运行时): {zlib.ZLIB_RUNTIME_VERSION}",
    ]
    (lic_dir / "BUILD-RUNTIME-VERSIONS.txt").write_text("\n".join(versions) + "\n", encoding="utf-8")
    print("\n".join(versions))
    print(f"python packages: {len(names)}, license dirs: {sum(1 for p in py_dir.iterdir() if p.is_dir())}")

    if missing:
        print(f"ERROR 这些包找不到许可文件：{', '.join(missing)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
