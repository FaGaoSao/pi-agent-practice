# -*- coding: utf-8 -*-
"""
WeChat AI Reply Assistant — 核心引擎 v1
==========================================
组成：
  win_input.py     发送到微信（SendInput + 剪贴板）
  wechat_send.py   打开指定会话并发送消息
  judge.py         AI 判别（画像 + 上下文 + 三档规则）
  profiles.py      画像加载

本文件：发送引擎 —— 把文字真正送进微信并发出
"""
import ctypes
import re
import ctypes.wintypes as w
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

# ---------------- SendInput 结构（x64 必须 40 字节） ----------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
                ("dwFlags", w.DWORD), ("time", w.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", w.DWORD), ("wParamL", w.WORD), ("wParamH", w.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _U)]


user32.SendInput.restype = w.UINT
user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

VK_CONTROL, VK_V, VK_RETURN, VK_F = 0x11, 0x56, 0x0D, 0x46
WECHAT_CLASS_RE = r"^Qt5\d{4}QWindowIcon$"  # 兼容不同 Qt 小版本


def _key(vk, up=False):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki.wVk = vk
    inp.ki.wScan = 0
    inp.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def tap(vk, delay=0.04):
    _key(vk, False)
    time.sleep(delay)
    _key(vk, True)
    time.sleep(delay)


def ctrl_tap(vk, delay=0.04):
    _key(VK_CONTROL, False)
    time.sleep(0.02)
    _key(vk, False)
    time.sleep(delay)
    _key(vk, True)
    _key(VK_CONTROL, True)
    time.sleep(delay)


# ---------------- 剪贴板 ----------------
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def set_clipboard_text(text):
    """写文本到剪贴板"""
    user32.OpenClipboard.restype = w.BOOL
    user32.OpenClipboard.argtypes = [w.HWND]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [w.UINT, ctypes.c_void_p]
    user32.EmptyClipboard.argtypes = []
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

    for _ in range(8):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = kernel32.GlobalLock(h)
        if not p:
            return False
        ctypes.memmove(p, data, len(data))
        kernel32.GlobalUnlock(h)
        ok = user32.SetClipboardData(CF_UNICODETEXT, h)
        return bool(ok)
    finally:
        user32.CloseClipboard()


def get_clipboard_text():
    user32.OpenClipboard.restype = w.BOOL
    user32.OpenClipboard.argtypes = [w.HWND]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.GetClipboardData.argtypes = [w.UINT]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(None):
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = kernel32.GlobalLock(ctypes.c_void_p(h))
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(ctypes.c_void_p(h))
    finally:
        user32.CloseClipboard()


# ---------------- 窗口操作 ----------------
def find_wechat_hwnd():
    P = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    found = [0]

    def cb(h, l):
        b = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(h, b, 256)
        if b.value == "微信":
            c = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(h, c, 256)
            if re.match(WECHAT_CLASS_RE, c.value):
                found[0] = h
                return False
        return True

    user32.EnumWindows(P(cb), 0)
    return found[0]


def activate_wechat():
    hwnd = find_wechat_hwnd()
    if not hwnd:
        return 0
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    time.sleep(0.15)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.25)
    return hwnd


def foreground_class():
    h = user32.GetForegroundWindow()
    b = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(h, b, 256)
    return b.value, h


# ---------------- 核心：发送一条消息 ----------------
def send_text_to_wechat(text, restore_clipboard=True, wait=0.35):
    """
    流程：
      1. 激活微信窗口
      2. 备份剪贴板 → 写入目标文本
      3. Ctrl+V 粘贴
      4. 回车发送
      5. 恢复剪贴板

    返回 dict: {ok, stage, err}
    """
    if not text:
        return {"ok": False, "stage": "input", "err": "empty text"}

    hwnd = activate_wechat()
    if not hwnd:
        return {"ok": False, "stage": "activate", "err": "wechat window not found"}

    cls, fg = foreground_class()
    if not re.match(WECHAT_CLASS_RE, cls):
        return {"ok": False, "stage": "activate",
                "err": "foreground is %r, not WeChat" % cls}

    backup = get_clipboard_text() if restore_clipboard else None

    if not set_clipboard_text(text):
        return {"ok": False, "stage": "clipboard", "err": "set clipboard failed"}

    time.sleep(wait)
    ctrl_tap(VK_V)          # 粘贴
    time.sleep(wait)
    tap(VK_RETURN)          # 发送
    time.sleep(wait)

    if restore_clipboard and backup is not None:
        set_clipboard_text(backup)

    return {"ok": True, "stage": "done", "err": None}


def open_chat_by_search(keyword, wait=0.6):
    """
    通过 微信搜索 打开会话：
      Ctrl+F → 输入关键字 → 回车
    """
    hwnd = activate_wechat()
    if not hwnd:
        return False
    time.sleep(0.2)
    ctrl_tap(VK_F)
    time.sleep(wait)
    # 搜索框出现后，直接粘贴关键字
    backup = get_clipboard_text()
    set_clipboard_text(keyword)
    time.sleep(0.15)
    ctrl_tap(VK_V)
    time.sleep(wait)
    tap(VK_RETURN)
    time.sleep(wait)
    if backup is not None:
        set_clipboard_text(backup)
    return True


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        text = sys.argv[1]
        print("发送:", text)
        print(send_text_to_wechat(text))
    else:
        print("用法: python send_engine.py <要发送的文字>")
        print("当前微信窗口:", hex(find_wechat_hwnd() or 0))
