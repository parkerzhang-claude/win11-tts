Win11 语音朗读（Win11TTS）
==========================
（claude-root-minipc 2026-12-10 +08，S12）

把文字或 Markdown 念出来，或导出成音频文件。Windows 10/11 x64，解压即用，不需要装 Python。

一、两个程序
------------
- 语音朗读.exe       图形界面，双击打开。
- 语音朗读-cli.exe   命令行 / AI 接口（MCP），两个程序共用 _internal\ 目录，不要拆开。

数据和设置保存在 %LOCALAPPDATA%\Win11TTS\data；导出文件默认在 %LOCALAPPDATA%\Win11TTS\export。

二、语音来源
------------
- 在线：Microsoft Edge 在线语音（需要联网）。
- 离线：Windows 自带的系统语音（SAPI / WinRT）。断网时自动改用离线语音；显式要求在线时仍会联网。
- 本发行版不含离线神经语音模型。
- 离线英文男声（美式男声、英式男声预设）需要系统装有英文男声（David / Mark，
  来自“设置 → 时间和语言 → 语音”里的“英语(美国)”语音包）。没装时会念成系统已有的其他英文声音，
  自检脚本把这种情况记为“目标机未覆盖”，不算失败。

三、命令行
----------
  语音朗读-cli.exe --text "你好"                     用离线系统语音朗读
  语音朗读-cli.exe --file 说明.md --engine online    在线朗读 Markdown（先去掉标记和链接）
  语音朗读-cli.exe --text "你好" --out hello.wav     导出（离线 .wav / 在线 .mp3），不覆盖已有文件
  type 说明.md | 语音朗读-cli.exe --stdin             从管道读 UTF-8 文本
  语音朗读-cli.exe --list-voices                     列出本机离线音色
退出码：0 成功；2 参数错误；3 输入错误；4 合成/音色错误；5 播放错误。

四、给 AI 用（MCP）
-------------------
  语音朗读-cli.exe --mcp
标准输入/输出上的 MCP 服务，不监听任何网络端口。提供三个工具：
  speak（朗读，默认先清洗 Markdown）、synthesize（导出到上面的 export 目录，不覆盖）、list_voices。
接入示例（把路径换成你解压的位置）：
  Codex CLI：   codex mcp add win11-tts -- "<解压目录>\语音朗读-cli.exe" --mcp
  Claude Code： claude mcp add --transport stdio win11-tts -- "<解压目录>\语音朗读-cli.exe" --mcp

五、已验证范围（截至本版本构建）
--------------------------------
- 文本清洗用例：构建时全部通过。
- 18 条预设：在线部分在构建机上逐条校验；离线部分需在目标机上校验，结果随交付记录提供。
- MCP：在 Windows 笔记本上直接按协议调用三个工具通过（含导出 WAV、在线朗读）；
  用 Codex CLI 0.175.0 实际接入并让它朗读 Markdown，清洗后正确出声，进程无网络端口。
- 未验：Claude Code 实际调用工具（连接成功，但当时客户端登录过期，调用没有完成）。

六、许可
--------
本程序使用的第三方组件及其许可见 THIRD-PARTY-NOTICES.txt 和 licenses\ 目录。
edge-tts（LGPL-3.0）与 pygame-ce（LGPL-2.1）的对应源码和重建说明在同版本的 rebuild 包中提供。
下载地址：https://dl.api-cloud.cc/win11-tts/v0.9.0/ （与本程序 ZIP 同目录，文件名以 rebuild 开头）。
