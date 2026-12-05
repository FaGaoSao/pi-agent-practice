# -*- coding: utf-8 -*-
"""
程序入口：隐藏控制台窗口后启动主界面
========================================
PyInstaller 用 --console 打包（--windowed 模式下 Qt 窗口不显示），
这里在启动时立即隐藏控制台黑窗，双击体验接近原生 GUI 程序。
"""
import ctypes
import os
import sys


def hide_console():
    """隐藏控制台窗口"""
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)   # SW_HIDE
    except Exception:
        pass


_MUTEX_NAME = "Global\\WeChatAIAssistant_SingleInstance_v1"


def acquire_single_instance():
    """
    获取单实例互斥量。
    返回 (handle, is_first)。is_first=False 表示已有实例在运行。
    """
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        h = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        ERROR_ALREADY_EXISTS = 183
        if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            return h, False
        return h, True
    except Exception:
        return None, True


def activate_existing_window():
    """把已存在的窗口提到前台"""
    try:
        user32 = ctypes.windll.user32
        P = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def cb(hwnd, lparam):
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == "微信 AI 助手":
                user32.ShowWindow(hwnd, 9)      # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                return False
            return True

        user32.EnumWindows(P(cb), 0)
    except Exception:
        pass


def main():
    hide_console()

    # 单实例保护：已有实例则激活它并退出
    _mutex, is_first = acquire_single_instance()
    if not is_first:
        activate_existing_window()
        return

    # 确保能导入同目录模块
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)

    # 崩溃日志（打包后看不到控制台，写文件便于排查）
    log_path = os.path.join(here, "crash.log")

    def excepthook(tp, val, tb):
        import traceback
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write("\n==== %s ====\n" % __import__("time").strftime("%Y-%m-%d %H:%M:%S"))
                traceback.print_exception(tp, val, tb, file=f)
        except Exception:
            pass

    sys.excepthook = excepthook

    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QTimer
        import app_v2

        app = QApplication(sys.argv)
        w = app_v2.MainWindow()
        w.show()
        QTimer.singleShot(100, w.ds.init_async)
        sys.exit(app.exec())
    except Exception:
        import traceback
        with open(log_path, "a", encoding="utf-8") as f:
            traceback.print_exc(file=f)
        raise


if __name__ == "__main__":
    main()
