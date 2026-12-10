# Win11 语音朗读 · 构建与重建说明

claude-root-minipc 2026-12-10 +08（S12）。本文件随重建包 `Win11TTS-<版本>-rebuild.zip` 提供。

## 1. 重建包里有什么

| 内容 | 位置 |
|---|---|
| 本程序源码快照（与发行包同一 commit，含 spec、锁文件、workflow、许可目录） | `source/` |
| edge-tts 7.4.2、pygame-ce 2.5.8 的 PyPI 官方源码包（sha256 见 `source/rebuild-sources.txt`） | `lib-sources/` |
| 构建时实际安装的包清单 / 发行包文件清单 / 构建记录 | `build-freeze.txt`、`manifest.txt`、`BUILD-INFO.txt` |
| 名片面板的两张图（主视觉、微信二维码；sha256 见 `source/assets.lock`） | `assets/` |

发行包只带上面两张图，不含音频素材，也不含 Kokoro 模型、ONNXRuntime、espeak-ng。
图片不在源码仓库里：workflow 构建时按 `assets.lock` 从 api-cloud.cc 下载并校验哈希；站点上的图如已更换或不可达，把重建包 `assets/` 下的两张图放进仓库的 `assets/` 目录后，删掉 workflow 里「拉取名片素材」一步再构建。

## 2. 官方构建方式

- 构建在 GitHub Actions 的 `windows-2025` runner 上进行，Python 3.13（`actions/setup-python`），
  workflow 为 `source/.github/workflows/build.yml`，手动触发。
  依赖 wheel 默认从 `https://dl.api-cloud.cc/deps/win-cp313/` 安装（两个锁文件开头的 `--no-index` / `--find-links` 两行，按哈希校验）；
  该地址不可达时删掉这两行，即改从 PyPI 安装，哈希仍锁定。
- 依赖全部来自 PyPI，`pip install --require-hashes --only-binary=:all: --no-deps` 按
  `requirements.lock`（运行依赖）和 `requirements-build.lock`（PyInstaller 等）逐个校验哈希安装。
- 打包：`pyinstaller --noconfirm --clean win11tts.spec`（onedir，两个 EXE 共用 `_internal`）。
- 许可材料：`tools/collect_licenses.py` 把 `licenses/`、`THIRD-PARTY-NOTICES.txt`、`README.txt`
  拷进发行目录，并从实际安装的包和构建机 Python 取许可文件与版本号。
- 实际 commit、run ID、runner 镜像记录在 `BUILD-INFO.txt`。

### 原生库来源怎么核的

pygame-ce wheel 里的 SDL2 系列 DLL 不是 pygame-ce 自己编译的，它的构建脚本
`buildconfig/download_win_prebuilt.py`（在 `lib-sources/pygame_ce-2.5.8.tar.gz` 里）用 **sha1 固定**了
5 个上游预编译包的下载地址。我们把发行包里每个 DLL 的 SHA-256 和这 5 个包里的 DLL 逐个比对，
全部一致后才按上游包里的许可文件写 `THIRD-PARTY-NOTICES.txt`。`zlib1.dll` 不在这 5 个包里，
它带 PSF 签名、被 `tcl86t.dll` 引用，来自构建机的 CPython 安装。

## 3. 换用修改过的 edge-tts 或 pygame-ce 重建

2026-12-10 已按以下步骤实测：用 0.9.0-s12-r8 重建包在一个独立私有仓库里，分别换入带标记的 edge-tts 和
pygame-ce 修改版各重建一次，运行 EXE 确认加载的是修改版、另一个库仍是原版（pygame-ce 的 wheel 在 GitHub
`windows-2025` runner 上从源码包编译）。

1. 把 `source/` 放进你自己的 GitHub 仓库（私有即可），确认 Actions 可用。
2. 准备修改版：
   - **edge-tts**（纯 Python）：解开 `lib-sources/edge_tts-7.4.2.tar.gz` 修改后，`pip wheel --no-deps <目录>`
     得到 `.whl`。
   - **pygame-ce**（含 C 扩展）：在装有 MSVC 的 Windows 上按 pygame-ce 官方文档从
     `lib-sources/pygame_ce-2.5.8.tar.gz` 构建 `cp313-win_amd64` wheel。
3. 把 wheel 放到仓库的 `wheels/` 目录，用 `pip hash wheels\<文件>.whl` 取哈希。
4. 改 `requirements.lock` 里对应那一段：去掉原来的 `<包>==<版本> \ --hash=...` 几行，换成
   `./wheels/<文件>.whl --hash=sha256:<上一步的哈希>`（pip 支持本地文件加哈希，仍在 `--require-hashes` 下）。
5. 在 Actions 页手动运行 `build-windows`，下载产物。发行目录结构不变，换掉的是 `_internal` 里对应的模块。

注意：两个库的 Python 代码被 PyInstaller 打进 EXE 内的归档（`_internal\pygame\` 下只有扩展模块和 DLL），
不能只替换文件，需要按上面的步骤重建。
