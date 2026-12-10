# Win11 语音朗读 · Win11 TTS

<!-- claude-root-minipc 2026-12-10 22:55 +08: GitHub landing page; the user manual shipped inside the ZIP is README.txt -->

> **请先阅读 [免责声明 / Disclaimer](DISCLAIMER.md)。** 个人作品，用于展示 AI 辅助软件工程的研发效率（FDE 生产力展示），按现状提供，与 Microsoft 无关。
> Personal FDE productivity showcase, provided as is, not affiliated with Microsoft.

把文字、Markdown 和 AI 的回答读出来的 Windows 桌面工具：在线 Edge 神经音色 + Windows 系统语音（SAPI / WinRT）自动冗余，带命令行和 MCP 接口，Claude Code、Codex 等 AI 编程助手可以直接调用它做语音播报。

A Windows desktop tool that reads text, Markdown and AI answers aloud. Online Edge neural voices fall back to built-in Windows voices automatically; a CLI and an MCP server let AI coding agents use it as their voice.

## 下载 / Download (v1.0.0, Windows 10/11 x64)

- [GitHub Releases v1.0.0](https://github.com/parkerzhang-claude/win11-tts/releases/tag/v1.0.0)：`Win11TTS-1.0.0.zip`（程序包 / app）、`Win11TTS-1.0.0-rebuild.zip`（重建包 / rebuild kit）、`SHA256SUMS.txt`
- 备用 / Mirror: https://dl.api-cloud.cc/win11-tts/v1.0.0/Win11TTS-1.0.0.zip

解压即用，不需要装 Python。使用说明见包内 [README.txt](README.txt)。EXE 未做代码签名，请先核对 SHA-256：

```powershell
Get-FileHash .\Win11TTS-1.0.0.zip -Algorithm SHA256
```

## 研发过程 / How it was built

- 项目介绍与证据页 / Project page: https://hk.api-cloud.cc/software/desktop-tts.html
- 提交历史 / Commits: [commits/main](https://github.com/parkerzhang-claude/win11-tts/commits/main)
- 云端构建 / CI: [Actions](https://github.com/parkerzhang-claude/win11-tts/actions)，1.0.0 来自 run 48537809388 · commit 80d02ce
- 构建与重建说明 / Build notes: [BUILD.md](BUILD.md)

## 许可 / Licence

第三方组件见 [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt) 与 [licenses/](licenses/)。项目自身代码未附开源许可证，详见免责声明第 8 条。
Third-party components: see THIRD-PARTY-NOTICES.txt and licenses/. The project's own code carries no open-source licence; see item 8 of the disclaimer.
