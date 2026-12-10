# 免责声明 / Disclaimer

<!-- claude-root-minipc 2026-12-10 22:55 +08: written for the public release, per Parker ("要写好免责声明", purpose: FDE productivity showcase) -->

## 中文

1. **用途**：本项目是作者（Parker，FDE）的个人作品，用来展示 AI 辅助软件工程的研发效率：从需求到 1.0.0 发行的全过程（AI 编码、多 AI 交叉审核、云端构建、实机验收）都可以在本仓库的提交历史和 Actions 记录里查到。它不是商业产品，不提供技术支持、更新承诺或服务等级保证。
2. **按现状提供**：软件和源码“按现状”提供，不附带任何明示或默示担保（包括适销性、特定用途适用性和不侵权）。使用风险由使用者自行承担；在法律允许的最大范围内，作者不对使用或无法使用本软件造成的任何直接或间接损失负责。
3. **与微软无关**：本项目与 Microsoft 没有任何关联，也未获其认可或赞助。Microsoft、Windows、Microsoft Edge 是 Microsoft Corporation 的商标。
4. **在线语音**：在线朗读通过开源库 edge-tts 调用 Microsoft Edge 的在线朗读服务。这不是微软公开承诺的开发者接口，可能随时变更、限流或停止，届时在线朗读会失效（程序会改用 Windows 自带语音）。使用在线朗读时，待朗读文本会发送给 Microsoft：请不要朗读密码、个人隐私或保密资料，并自行遵守 Microsoft 的相关条款。
5. **合成音频**：如要商用或再分发合成的音频，请先自行核对 Microsoft 在线服务或 Windows 系统语音的条款并取得必要授权；作者不对音频的使用方式负责。
6. **未做代码签名**：EXE 没有代码签名，Windows SmartScreen 可能提示“未知发布者”。请只从本仓库 Releases 或 https://dl.api-cloud.cc 下载，并用 SHA256SUMS.txt 核对哈希。作者不建议关闭任何系统安全防护。
7. **第三方组件**：发行包内第三方组件各自适用其许可，见 THIRD-PARTY-NOTICES.txt 与 licenses/ 目录；edge-tts（LGPL-3.0）和 pygame-ce（LGPL-2.1）的对应源码与重建说明在 `Win11TTS-1.0.0-rebuild.zip` 中提供。
8. **源码许可**：本仓库公开源码用于展示与核验。除第三方组件外，项目自身代码未附开源许可证，著作权由作者保留；如需复用请先联系作者。

## English

1. **Purpose**: This is a personal project by the author (Parker, an FDE) to showcase AI-assisted software engineering productivity. The whole path from requirements to the 1.0.0 release (AI coding, cross-review by several AIs, cloud builds, sign-off on real hardware) is visible in this repository's commit history and Actions runs. It is not a commercial product and comes with no support, update commitment or service level.
2. **Provided "as is"**: The software and source are provided "as is", without warranty of any kind, express or implied, including merchantability, fitness for a particular purpose and non-infringement. You use it at your own risk. To the maximum extent permitted by law, the author is not liable for any direct or indirect damage arising from using or being unable to use it.
3. **Not affiliated with Microsoft**: This project is not affiliated with, endorsed or sponsored by Microsoft. Microsoft, Windows and Microsoft Edge are trademarks of Microsoft Corporation.
4. **Online voices**: Online speech uses the open-source edge-tts library to reach the Microsoft Edge read-aloud service. This is not a developer API that Microsoft publicly commits to; it may change, be throttled or stop at any time, and online speech will then stop working (the app falls back to built-in Windows voices). When you use online speech, the text is sent to Microsoft: do not read out passwords, personal data or confidential material, and follow Microsoft's applicable terms yourself.
5. **Generated audio**: Before any commercial use or redistribution of generated audio, check the terms of the Microsoft online service or the Windows system voices and obtain any rights you need. The author is not responsible for how the audio is used.
6. **Unsigned binaries**: The EXEs are not code-signed, so Windows SmartScreen may show "Unknown publisher". Download only from this repository's Releases or https://dl.api-cloud.cc and verify the hashes against SHA256SUMS.txt. The author does not recommend turning off any system security protection.
7. **Third-party components**: Bundled third-party components are under their own licences, listed in THIRD-PARTY-NOTICES.txt and licenses/. The corresponding source and rebuild instructions for edge-tts (LGPL-3.0) and pygame-ce (LGPL-2.1) are in `Win11TTS-1.0.0-rebuild.zip`.
8. **Source licence**: The source is public for demonstration and verification. Apart from third-party components, the project's own code carries no open-source licence and the author reserves all rights; contact the author before reusing it.
