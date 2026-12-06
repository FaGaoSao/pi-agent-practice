# -*- coding: utf-8 -*-
"""
发送拦截器 —— 在微信原生输入框上工作
========================================
流程：
  用户在微信原生输入框打字
      ↓
  按回车 → 全局键盘钩子拦截（吞掉 keydown + keyup）
      ↓
  读输入框内容（Ctrl+A + Ctrl+C 剪贴板方案）
      ↓
  AI 判别
      ↓
  ┌ 通过   → 补发回车，消息正常发出
  └ 不通过 → 悬浮提示，内容保留供用户修改

设计要点：
  · 不改微信任何东西（零注入，只用 ReadProcessMemory 级别的操作 + 剪贴板）
  · 只在微信窗口前台时工作，不影响其他程序
  · 输入法选词时不拦截（否则会吃掉选词回车，打不了字）
  · 忙碌时放行而不是吞掉（否则会丢消息）
  · 拦截后恢复输入框的光标位置（Ctrl+A 会全选）
"""
import ctypes
import ctypes.wintypes as w
import threading
import time

import input_reader

user32 = ctypes.WinDLL("user32", use_last_error=True)

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
VK_RETURN = 0x0D
VK_END = 0x23


# ---------- Win32 签名（必须显式声明，否则 64 位指针会溢出）----------
LRESULT = ctypes.c_ssize_t
HHOOK = ctypes.c_void_p
user32.SetWindowsHookExW.restype = HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, HHOOK, ctypes.c_uint]
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [HHOOK, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
user32.UnhookWindowsHookEx.argtypes = [HHOOK]
user32.GetForegroundWindow.restype = ctypes.c_void_p
user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", w.DWORD), ("scanCode", w.DWORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


# 必须全局持有回调，否则被 GC 回收导致钩子静默失效
_KEEP = []


def find_wechat_hwnd():
    """找微信主窗口"""
    result = [0]
    P = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def cb(h, l):
        b = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(h, b, 256)
        c = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(h, c, 256)
        if b.value == "微信" and "Qt" in c.value:
            result[0] = h
        return True

    user32.EnumWindows(P(cb), 0)
    return result[0]


def is_wechat_focused():
    """前台窗口是否是微信"""
    fg = user32.GetForegroundWindow()
    if not fg:
        return False
    c = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(fg, c, 256)
    b = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(fg, b, 256)
    return b.value == "微信" and "Qt" in c.value


def _ime_is_composing():
    """
    判断输入法是否在选词状态。

    用 ImmGetContext + ImmGetCompositionString 判断。
    选词状态下按回车是"上屏"，不是"发送"，必须放行。
    """
    try:
        imm32 = ctypes.WinDLL("imm32")
        imm32.ImmGetContext.restype = ctypes.c_void_p
        imm32.ImmGetContext.argtypes = [ctypes.c_void_p]
        imm32.ImmGetCompositionStringW.restype = ctypes.c_long
        imm32.ImmGetCompositionStringW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        imm32.ImmReleaseContext.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        himc = imm32.ImmGetContext(hwnd)
        if not himc:
            return False
        try:
            GCS_COMPSTR = 0x0008
            n = imm32.ImmGetCompositionStringW(himc, GCS_COMPSTR, None, 0)
            return n > 0
        finally:
            imm32.ImmReleaseContext(hwnd, himc)
    except Exception:
        return False


class SendInterceptor:
    """发送拦截器"""

    def __init__(self, on_intercept, debug=False):
        """
        on_intercept: 回调 (text) -> bool | None
                     True  → 放行（补发回车）
                     False → 拦截（不发送）
        """
        self.on_intercept = on_intercept
        self.debug = debug
        self.hook = None
        self.running = False
        self._busy = False
        self._pending_release = False   # 已吞下 keydown，等待 keyup 一起吞

    def _log(self, *a):
        if self.debug:
            print("[intercept]", *a)

    # ---------- 钩子 ----------
    def _hook_proc(self, nCode, wParam, lParam):
        if nCode < 0:
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        try:
            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = kb.vkCode
            msg = int(wParam or 0)

            if vk == VK_RETURN:
                # 只处理微信前台
                if not is_wechat_focused():
                    return user32.CallNextHookEx(None, nCode, wParam, lParam)

                # 输入法选词中：放行（这是上屏，不是发送）
                if _ime_is_composing():
                    return user32.CallNextHookEx(None, nCode, wParam, lParam)

                if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    # 忙碌中：放行，避免吞掉用户消息
                    if self._busy:
                        return user32.CallNextHookEx(None, nCode, wParam, lParam)

                    self._busy = True
                    self._pending_release = True
                    try:
                        threading.Thread(
                            target=self._handle_enter, daemon=True).start()
                    except Exception:
                        self._busy = False
                        self._pending_release = False
                        return user32.CallNextHookEx(None, nCode, wParam, lParam)
                    # 吞掉 keydown
                    return 1

                if msg in (WM_KEYUP, WM_SYSKEYUP):
                    # 如果 keydown 被吞了，keyup 也要吞，否则微信会收到孤儿抬起
                    if self._pending_release:
                        return 1
                    return user32.CallNextHookEx(None, nCode, wParam, lParam)

        except Exception as e:
            self._log("hook err", e)

        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    # ---------- 处理 ----------
    def _handle_enter(self):
        """处理回车：读内容 → 判别 → 放行或拦截"""
        try:
            time.sleep(0.05)   # 等按键事件落定

            text = None
            try:
                text = input_reader.read_input_box(timeout_ms=150)
            except Exception as e:
                self._log("读取失败", e)

            self._log("读到内容:", repr(text))

            # 读不到 / 空输入框 → 放行
            if not text:
                self._finish(True)
                return

            # 判别
            allow = True
            try:
                allow = self.on_intercept(text)
                if allow is None:
                    allow = True
            except Exception as e:
                self._log("回调异常，放行", e)
                allow = True

            self._finish(bool(allow))

        except Exception as e:
            self._log("处理异常，放行", e)
            self._finish(True)

    def _finish(self, allow):
        """收尾：放行则补发回车，拦截则恢复光标"""
        try:
            if allow:
                self._release()
            else:
                self._restore_cursor()
                self._log("已拦截，未发送")
        finally:
            self._busy = False
            self._pending_release = False

    def _release(self):
        """补发回车，让消息正常发出"""
        try:
            # 先让 keyup 过去（避免 _pending_release 干扰）
            time.sleep(0.03)
            self._pending_release = False
            import send_engine
            send_engine.tap(VK_RETURN)
        except Exception as e:
            self._log("补发回车失败", e)

    def _restore_cursor(self):
        """
        把光标移到输入框末尾。

        读内容时按过 Ctrl+A，会让文字处于全选状态；
        发送 End 键可取消选择并把光标移到末尾，用户可以直接接着改。
        """
        try:
            time.sleep(0.02)
            import send_engine
            send_engine.tap(VK_END)
        except Exception as e:
            self._log("恢复光标失败", e)

    # ---------- 生命周期 ----------
    def start(self):
        """启动钩子"""
        if self.running:
            return True
        try:
            CMP = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int,
                                     ctypes.c_void_p, ctypes.c_void_p)
            self._cb = CMP(self._hook_proc)
            _KEEP.append(self._cb)
            self.hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._cb, None, 0)
            if not self.hook:
                self._log("钩子安装失败, err =", ctypes.get_last_error())
                return False
            self.running = True
            return True
        except Exception as e:
            self._log("启动异常", e)
            return False

    def stop(self):
        if self.hook:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
        self.running = False
