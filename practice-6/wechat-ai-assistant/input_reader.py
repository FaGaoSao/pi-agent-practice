# -*- coding: utf-8 -*-
"""
微信输入框读取 —— 剪贴板方案
================================
核心思路：不猜微信内部结构，而是接管用户的正常操作。

微信输入框既然是给人用的，就必须支持 Ctrl+A（全选）和 Ctrl+C（复制），
否则用户连自己写的字都复制不了。因此模拟这两个按键，就能拿到输入内容。

关键细节：必须**先清空剪贴板**再按 Ctrl+C，然后轮询等待，
否则会读到上一次的旧值。
"""
import ctypes
import ctypes.wintypes as w
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

VK_CTRL = 0x11
VK_A = 0x41
VK_C = 0x43
VK_V = 0x56

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
                ("dwFlags", w.DWORD), ("time", w.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", w.DWORD), ("wParamL", w.WORD), ("wParamH", w.WORD)]


class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _INPUTunion)]


def _send_key(vk, up=False):
    """发送一次按键（含抬起）"""
    ii = INPUT * 2
    arr = ii()
    for idx, is_up in enumerate((False, True)):
        arr[idx].type = INPUT_KEYBOARD
        arr[idx].u.ki.wVk = vk
        arr[idx].u.ki.wScan = user32.MapVirtualKeyW(vk, 0)
        arr[idx].u.ki.dwFlags = KEYEVENTF_KEYUP if is_up else 0
        arr[idx].u.ki.time = 0
        arr[idx].u.ki.dwExtraInfo = None
    user32.SendInput(2, arr, ctypes.sizeof(INPUT))


def ctrl_combo(vk):
    """发送 Ctrl+<vk> 组合键"""
    ii = INPUT * 4
    arr = ii()
    specs = [(VK_CTRL, 0), (vk, 0), (vk, KEYEVENTF_KEYUP), (VK_CTRL, KEYEVENTF_KEYUP)]
    for idx, (k, flags) in enumerate(specs):
        arr[idx].type = INPUT_KEYBOARD
        arr[idx].u.ki.wVk = k
        arr[idx].u.ki.wScan = user32.MapVirtualKeyW(k, 0)
        arr[idx].u.ki.dwFlags = flags
        arr[idx].u.ki.time = 0
        arr[idx].u.ki.dwExtraInfo = None
    user32.SendInput(4, arr, ctypes.sizeof(INPUT))


# ---------------- 剪贴板 ----------------

def _open_clipboard(retries=8):
    """打开剪贴板，失败重试"""
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def clear_clipboard():
    """清空剪贴板"""
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        return True
    finally:
        user32.CloseClipboard()


def set_clipboard(text):
    """写文本到剪贴板"""
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [w.UINT, ctypes.c_void_p]

    if not _open_clipboard():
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
        return bool(user32.SetClipboardData(CF_UNICODETEXT, h))
    finally:
        user32.CloseClipboard()


def get_clipboard():
    """读剪贴板文本，无内容返回 None"""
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


# ---------------- 核心：读输入框 ----------------

def read_input_box(timeout_ms=150):
    """
    读取微信输入框内容。

    原理：模拟 Ctrl+A 全选 + Ctrl+C 复制，从剪贴板取内容。
    微信必须支持这两个操作（否则用户无法编辑/复制自己的文字）。

    返回：
      读取成功 → 输入框文本（可能为空串）
      失败     → None

    ⚠️ 调用前须确保微信窗口在前台且输入框有焦点。
    """
    backup = get_clipboard()

    try:
        # 1. 清空剪贴板（关键：避免读到旧值）
        clear_clipboard()

        # 2. Ctrl+A 全选
        ctrl_combo(VK_A)
        time.sleep(0.01)

        # 3. Ctrl+C 复制
        ctrl_combo(VK_C)

        # 4. 轮询等待剪贴板出现内容
        deadline = time.time() + timeout_ms / 1000.0
        text = None
        while time.time() < deadline:
            text = get_clipboard()
            if text:
                break
            time.sleep(0.002)

        return text if text is not None else ""

    except Exception:
        return None

    finally:
        # 恢复原剪贴板
        try:
            if backup:
                time.sleep(0.005)
                set_clipboard(backup)
        except Exception:
            pass


if __name__ == "__main__":
    print("剪贴板方案测试")
    print("请在微信输入框里打好字，然后 3 秒内切到微信")

    for i in range(3, 0, -1):
        print("  %d..." % i)
        time.sleep(1)

    found = [None]
    # 找微信窗口
    P = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def cb(h, l):
        b = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(h, b, 256)
        if b.value == "微信":
            found[0] = h
        return True

    user32.EnumWindows(P(cb), 0)
    hwnd = found[0]

    if not hwnd:
        print("未找到微信窗口")
    else:
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.5)
        txt = read_input_box()
        print("读取结果:", repr(txt))
