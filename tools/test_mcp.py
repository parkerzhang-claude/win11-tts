# Win11TTS - MCP stdio 协议测试（源码或打包后的 EXE 都能测）
# claude-root-minipc 2026-12-10 13:40 +08
"""用法：
  python tools/test_mcp.py                         # 跑源码 tts_cli.py --mcp（协议用例）
  python tools/test_mcp.py --exe PATH --synth      # 跑打包后的 EXE，并真实离线导出一次（需 Windows 语音）
每条用例失败即退出 1。检查 stdout 每一行都是合法 JSON-RPC 帧。
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_session(cmd: list[str], lines: list[str], timeout: int) -> tuple[list[dict], str, int]:
    proc = subprocess.run(cmd, input="\n".join(lines) + "\n", capture_output=True,
                          encoding="utf-8", timeout=timeout, cwd=ROOT)
    frames = []
    for raw in proc.stdout.splitlines():
        try:
            frames.append(json.loads(raw))
        except json.JSONDecodeError:
            fail(f"stdout 出现非 JSON 行：{raw[:200]!r}")
    return frames, proc.stderr, proc.returncode


def fail(msg: str) -> None:
    print(f"FAIL {msg}")
    sys.exit(1)


def req(rid, method, params=None) -> str:
    m = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        m["params"] = params
    return json.dumps(m, ensure_ascii=False)


def call(rid, name, args) -> str:
    return req(rid, "tools/call", {"name": name, "arguments": args})


INIT = req(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                             "clientInfo": {"name": "test", "version": "0"}})
INITED = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe")
    ap.add_argument("--synth", action="store_true")
    a = ap.parse_args()
    cmd = [a.exe, "--mcp"] if a.exe else [sys.executable, "tts_cli.py", "--mcp"]

    lines = [
        INIT, INITED,
        req(2, "ping"),
        req(3, "tools/list"),
        call(4, "no_such_tool", {}),
        req(5, "no/such/method"),
        "{not json",
        call(6, "speak", {"text": "你好", "rate": 500}),
        call(7, "speak", {"text": "# 标题\n\n" + "字" * 2100}),
        call(8, "speak", {"text": "你好", "bogus": 1}),
        call(9, "synthesize", {"text": "```\ncode only\n```"}),
        req("str-id", "ping"),
    ]
    frames, err, code = run_session(cmd, lines, 60)
    by_id = {f.get("id"): f for f in frames}

    def check(cond, what):
        print(("ok   " if cond else "FAIL ") + what)
        if not cond:
            print("frames:", json.dumps(frames, ensure_ascii=False)[:2000])
            print("stderr:", err[-2000:])
            sys.exit(1)

    init = by_id.get(1, {}).get("result", {})
    check(init.get("protocolVersion") == "2025-11-25", "初始化：同版本原样返回")
    check("tools" in init.get("capabilities", {}), "初始化：声明 tools 能力")
    check(by_id.get(2, {}).get("result") == {}, "ping 返回空对象")
    names = sorted(t["name"] for t in by_id.get(3, {}).get("result", {}).get("tools", []))
    check(names == ["list_voices", "speak", "synthesize"], f"tools/list 三个工具 {names}")
    check(by_id.get(4, {}).get("error", {}).get("code") == -32602, "未知工具 → -32602 协议错误")
    check(by_id.get(5, {}).get("error", {}).get("code") == -32601, "未知方法 → -32601")
    check(any(f.get("id") is None and f.get("error", {}).get("code") == -32700 for f in frames),
          "坏 JSON → -32700")
    for rid, what in ((6, "rate 越界"), (7, "播放超 2000 字"), (8, "多余参数"),
                      (9, "清洗后为空")):
        r = by_id.get(rid, {}).get("result", {})
        check(r.get("isError") is True and r["content"][0]["text"], f"{what} → isError 工具错误")
    check(by_id.get("str-id", {}).get("result") == {}, "字符串 id 原样保留")
    check(len(frames) == len(lines) - 1, f"通知不回复：{len(frames)} 帧对 {len(lines)} 行")
    check(code == 0, f"stdin EOF 正常退出，退出码 {code}")

    old, _, _ = run_session(cmd, [req(1, "initialize", {"protocolVersion": "1999-01-01",
                                                        "capabilities": {}})], 30)
    check(old[0]["result"]["protocolVersion"] == "2025-11-25", "不支持的版本 → 回最新支持版本")

    if a.synth:
        frames, err, code = run_session(cmd, [INIT, INITED, call(2, "list_voices", {}),
                                              call(3, "synthesize", {"text": "**Hello**, this is an MCP export test.",
                                                                     "lang": "en-US"})], 120)
        by_id = {f.get("id"): f for f in frames}
        lv = by_id.get(2, {}).get("result", {})
        check(not lv.get("isError") and lv["structuredContent"]["offline"], "list_voices 有离线音色")
        r = by_id.get(3, {}).get("result", {})
        check(not r.get("isError"), f"synthesize 成功 {json.dumps(r, ensure_ascii=False)[:400]}")
        sc = r["structuredContent"]
        f = Path(sc["file"])
        check(f.exists() and f.stat().st_size > 1024 and f.suffix == ".wav" and sc["format"] == "wav",
              f"导出文件 {f} {f.stat().st_size if f.exists() else 0} 字节")
        check(sc["duration_s"] > 0.5 and sc["backend"] in ("sapi", "winrt"),
              f"时长 {sc['duration_s']}s 后端 {sc['backend']} 音色 {sc['voice']}")
        check(f.parent.name == "export", "导出位置在 Win11TTS\\export")
        print(json.dumps(sc, ensure_ascii=False))
    print("ALL PASS")


if __name__ == "__main__":
    main()
