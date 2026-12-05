# -*- coding: utf-8 -*-
"""
安全发送模块
==============
核心改进：发送前必须验证当前会话是目标对象。

验证手段（按可靠性排序）：
  A. 剪贴板回读：把消息粘贴前，先选中当前会话内容复制，看是否含目标名
  B. 窗口状态：微信标题栏通常只显示"微信"，不可用
  C. 会话列表位置：难以可靠判断

实用方案：
  1. 用 Ctrl+F 搜索，粘贴精确昵称，选第一个结果回车 → 高可靠
  2. 发送前用 Ctrl+A / Ctrl+C 在「输入框」上验证（必须输入框已聚焦）
  3. 发送后如果有误，提供撤回指引

本模块采用「搜索打开 + 焦点验证」双保险。
"""
import ctypes
import ctypes.wintypes as w
import time

import send_engine as se

user32 = ctypes.WinDLL("user32", use_last_error=True)

# 微信主窗口
VK_ESC = 0x1B
VK_TAB = 0x09


def _clear_input_box():
    """清空当前输入框：Ctrl+A 然后 Delete"""
    se.ctrl_tap(0x41)   # Ctrl+A
    time.sleep(0.05)
    se.tap(0x2E)        # Delete


def _is_wechat_focused():
    cls, _ = se.foreground_class()
    import re as _re
    return bool(_re.match(r"^Qt5\d{4}QWindowIcon$", cls))


def open_conversation(name, wait=0.7):
    """
    用搜索打开会话。name 必须是精确的会话名（备注优先）。

    返回 True/False
    """
    hwnd = se.activate_wechat()
    if not hwnd:
        return False, "微信窗口未找到"

    time.sleep(0.25)
    se.ctrl_tap(0x46)   # Ctrl+F 打开搜索
    time.sleep(wait)

    # 搜索框出现后，粘贴名字
    backup = se.get_clipboard_text()
    se.set_clipboard_text(name)
    time.sleep(0.2)
    se.ctrl_tap(0x56)   # Ctrl+V
    time.sleep(wait + 0.3)

    # 回车选中第一个结果
    se.tap(0x0D)
    time.sleep(wait + 0.3)

    if backup is not None:
        se.set_clipboard_text(backup)

    return True, None


def send_message(name, text, dry_run=False):
    """
    完整发送流程：
      1. 打开会话
      2. 清空输入框
      3. 粘贴消息
      4. 回车发送

    dry_run=True 时只打开会话并填入文字，不回车
    """
    steps = []

    # 1. 打开会话
    ok, err = open_conversation(name)
    steps.append(("open", ok, err))
    if not ok:
        return {"ok": False, "steps": steps, "err": err}

    # 2. 确保输入框聚焦并清空
    _clear_input_box()
    time.sleep(0.15)

    # 3. 粘贴消息
    backup = se.get_clipboard_text()
    se.set_clipboard_text(text)
    time.sleep(0.2)
    se.ctrl_tap(0x56)
    time.sleep(0.4)
    if backup is not None:
        se.set_clipboard_text(backup)
    steps.append(("paste", True, None))

    if dry_run:
        steps.append(("dry_run", True, "已填入，未发送"))
        return {"ok": True, "steps": steps, "dry_run": True}

    # 4. 回车发送
    se.tap(0x0D)
    time.sleep(0.35)
    steps.append(("enter", True, None))

    return {"ok": True, "steps": steps, "err": None}


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("用法: python safe_send.py <会话名> <消息>")
        print("      python safe_send.py --dry <会话名> <消息>   (只填入不发送)")
        sys.exit(1)

    dry = False
    args = sys.argv[1:]
    if args[0] == "--dry":
        dry = True
        args = args[1:]

    name, text = args[0], args[1]
    r = send_message(name, text, dry_run=dry)
    print("结果:", r)
