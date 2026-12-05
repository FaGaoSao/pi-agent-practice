# -*- coding: utf-8 -*-
"""
Pi 桥接层：让 AI 能操作微信
================================
能力：
  · 让 pi 分析最近消息（按群/按人）
  · 让 pi 帮发消息
  · 让 pi 基于人物画像给建议

实现：调用 pi CLI 的非交互模式（pi -p --mode text）
  stderr 会混入插件日志，需要过滤
"""
import json
import os
import re
import subprocess
import sys
import time

try:
    import config
    PI_CLI = config.PI_CLI
    PI_ROOT = config.PI_ROOT or os.path.dirname(PI_CLI)
except Exception:
    PI_ROOT = ""
    PI_CLI = ""
PI_SESSION_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_pi_sessions")


def _node_exe():
    """用系统 node（已验证可跑 pi）"""
    return "node"


def _filter_output(raw):
    """过滤 pi 的插件日志，只留正文"""
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        # 跳过日志行
        if s.startswith("[pi-") or s.startswith("[P4]") or s.startswith("[WCF"):
            continue
        if "Dynamic tool activation" in s:
            continue
        if re.match(r"^\[\d{4}-\d{2}-\d{2}", s):
            continue
        lines.append(ln)
    return "\n".join(lines).strip()


def ask_pi(prompt, timeout=180, no_tools=True):
    """
    调用 pi 询问一个问题，返回文本回答
    no_tools=True 时禁用工具，纯对话
    """
    if not os.path.exists(PI_CLI):
        return None, "pi CLI 未找到: %s" % PI_CLI

    os.makedirs(PI_SESSION_DIR, exist_ok=True)
    cmd = [
        _node_exe(), PI_CLI,
        "-p", "--mode", "text", "--no-session",
        "--session-dir", PI_SESSION_DIR,
    ]
    if no_tools:
        cmd.append("--no-tools")
    cmd.append(prompt)

    try:
        r = subprocess.run(
            cmd, cwd=PI_ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="ignore", timeout=timeout,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        out = _filter_output(r.stdout or "")
        if not out:
            return None, "pi 无输出 (exit=%s): %s" % (r.returncode, (r.stderr or "")[:200])
        return out, None
    except subprocess.TimeoutExpired:
        return None, "pi 响应超时（%d 秒）" % timeout
    except Exception as e:
        return None, str(e)


def build_context(sessions=None, focus_wxid=None, messages=None, profile_text=None,
                  max_sessions=20, max_msgs=40):
    """组装给 pi 的上下文"""
    parts = []

    if profile_text:
        parts.append("=== 当前联系人画像 ===\n" + profile_text)

    if messages:
        parts.append("=== 当前会话最近消息 ===")
        for m in messages[-max_msgs:]:
            t = time.strftime("%m-%d %H:%M", time.localtime(m["ts"])) if m.get("ts") else ""
            parts.append("[%s] %s: %s" % (t, m.get("who", "?"), str(m.get("text", ""))[:150]))

    if sessions:
        parts.append("=== 会话列表（按时间倒序）===")
        for s in sessions[:max_sessions]:
            parts.append("[%s] %s | %s" % (s.get("time_text", ""), s.get("name", ""),
                                           str(s.get("summary", ""))[:50]))

    return "\n".join(parts)


def ask_with_context(user_question, context, timeout=240):
    """带上下文问 pi"""
    prompt = """你是微信消息助手。下面是用户的微信数据，请据此回答用户的问题。

%s

=== 用户问题 ===
%s

要求：
- 直接回答，不要复述数据
- 涉及建议时给出具体可执行的做法
- 用中文回答""" % (context, user_question)
    return ask_pi(prompt, timeout=timeout)


if __name__ == "__main__":
    print("=== 测试 pi 调用 ===")
    out, err = ask_pi("用一句话说你好")
    print("结果:", out or ("错误: " + str(err)))
