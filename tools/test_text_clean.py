"""tts_text.clean 的用例测试。Claude 2026-12-10 09:55 +08
样本取自 Parker 2026-12-10 实际朗读的那段聊天记录（Markdown）。
跑法： .venv\\Scripts\\python.exe tools\\test_text_clean.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tts_text  # noqa: E402

SAMPLE = """你这次面试暴露出来的，实际上是 **AI FDE 与 AI 产品经理两种岗位的能力评价体系不一致**的问题。

## **一、她问的 Skill 必须包含什么，其实非常简单**

我刚核实了 Agent Skills 官方规范。

```
my-skill/
├── SKILL.md        # 必须
├── scripts/        # 可选：执行脚本
└── assets/         # 可选：模板、资源文件
```

`SKILL.md` 中必须包含两个元数据字段：

- `name`：技能名称。
- `description`：技能功能与适用场景。

1. 第一条
2. 第二条

> 引用一句话

---

| 列A | 列B |
|-----|-----|
| 值1 | 值2 |

[image](https://www.google.com/s2/favicons?domain=https://agentskills.io\\&sz=32)

详见 [官方文档](https://agentskills.io) 和 www.example.com ，联系 a.b@c.com 😀
"""

CASES = [
    ("去掉粗体星号", "**重要**内容", "重要内容"),
    ("去掉标题井号", "## 一、标题", "一、标题"),
    ("去掉行内反引号", "字段 `name` 是必须的", "字段 name 是必须的"),
    ("去掉列表横杠", "- 第一项", "第一项"),
    ("有序列表念序号", "1. 第一项", "1、第一项"),
    ("链接只留文字", "详见 [官方文档](https://x.io)", "详见 官方文档"),
    ("图片整条删掉", "[image](https://x.io/a.png) 后文", "后文"),
    ("裸网址删掉", "打开 www.example.com 看看", "打开 看看"),
    ("邮箱删掉", "联系 a.b@c.com 谢谢", "联系 谢谢"),
    ("目录树线条删掉", "├── SKILL.md", "SKILL.md"),
    ("引用符号删掉", "> 引用一句话", "引用一句话"),
    ("分割线整行删掉", "正文\n---\n下一段", "正文\n下一段"),
    ("中文标点保留", "你好，世界。真的吗？", "你好，世界。真的吗？"),
    ("英文标点保留", "Hello, world. Really?", "Hello, world. Really?"),
    ("百分号温度保留", "增长 20%，气温 35℃", "增长 20%，气温 35℃"),
    ("零宽字符删掉", "你​好", "你好"),
    ("表情删掉", "好的 😀", "好的"),
]


def main() -> int:
    bad = 0
    for name, src, want in CASES:
        got, _ = tts_text.clean(src)
        ok = got == want
        bad += 0 if ok else 1
        print(f"[{'OK ' if ok else 'FAIL'}] {name}: {got!r}" + ("" if ok else f" != {want!r}"))

    out, stats = tts_text.clean(SAMPLE)
    print("\n--- 真实样本清洗结果 ---")
    print(out)
    print("--- 统计 ---")
    print(stats, "|", tts_text.summary(stats))

    leftovers = [s for s in ("**", "##", "```", "├", "http", "@c.com", "|---") if s in out]
    if leftovers:
        print("FAIL 样本里还剩符号：", leftovers)
        bad += 1
    if "SKILL.md 中必须包含" not in out:
        print("FAIL 正文被误删")
        bad += 1
    if "可选：执行脚本" in out:
        print("FAIL 代码块没跳过")
        bad += 1

    # 关掉代码块跳过时，代码内容应当保留
    out2, _ = tts_text.clean(SAMPLE, drop_code_blocks=False)
    if "SKILL.md" not in out2:
        print("FAIL drop_code_blocks=False 时代码内容丢了")
        bad += 1

    print(f"\n{'全部通过' if bad == 0 else str(bad) + ' 项失败'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
