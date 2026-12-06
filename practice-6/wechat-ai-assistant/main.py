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


def _bootstrap_deps():
    """
    把 PySide6 等依赖的安装目录加入 sys.path。

    开发环境下 PySide6 可能装在非标准目录（如 pip install --target 指定的位置），
    不在默认 site-packages 中。这里自动探测几个常见位置，
    避免用户必须手动设置 PYTHONPATH。

    也支持用环境变量 PYSIDE6_DIR 显式指定。

    注意：扫描目录时处处要 try/except —— Windows 的
    "Application Data" 等是符号链接，直接 listdir 会抛 PermissionError，
    未捕获会导致整个探测中断。
    """
    # 已经有 PySide6 就不用管
    try:
        import PySide6  # noqa: F401
        return sys.modules["PySide6"].__file__
    except ImportError:
        pass

    def _has_pyside(d):
        """判断目录下是否有 PySide6 包"""
        if not d:
            return False
        try:
            return os.path.isdir(os.path.join(d, "PySide6"))
        except Exception:
            return False

    here = os.path.dirname(os.path.abspath(__file__))

    cands = []

    # 1. 环境变量优先
    env = os.environ.get("PYSIDE6_DIR")
    if env:
        cands.append(env)

    # 2. 项目目录各级父目录下的 _libs2 / vendor / libs 等
    d = here
    for _ in range(6):
        if not d or d == os.path.dirname(d):
            break
        for sub in ("_libs2", "vendor", "libs", "deps",
                    os.path.join(".venv", "Lib", "site-packages"),
                    os.path.join("venv", "Lib", "site-packages")):
            cands.append(os.path.join(d, sub))
        d = os.path.dirname(d)

    # 3. 兄弟目录（桌面及其下两级）
    home = os.path.expanduser("~")
    bases = [os.path.join(home, "Desktop"), os.path.join(home, "桌面")]

    # 项目目录各级父目录也作为扫描起点
    d = here
    for _ in range(4):
        if not d or d == os.path.dirname(d):
            break
        bases.append(d)
        d = os.path.dirname(d)

    seen = set()
    for base in bases:
        if not base or base in seen:
            continue
        seen.add(base)
        try:
            if not os.path.isdir(base):
                continue
        except Exception:
            continue

        try:
            level1 = os.listdir(base)
        except Exception:
            continue

        for sub in level1:
            full = os.path.join(base, sub)
            try:
                if not os.path.isdir(full):
                    continue
            except Exception:
                continue

            cands.append(os.path.join(full, "_libs2"))
            cands.append(os.path.join(full, "libs"))

            # 再往下扫两层（兼容 程序/某项目/子目录/_libs2 这种嵌套）
            try:
                level2 = os.listdir(full)
            except Exception:
                continue
            for sub2 in level2:
                full2 = os.path.join(full, sub2)
                try:
                    if not os.path.isdir(full2):
                        continue
                except Exception:
                    continue
                cands.append(os.path.join(full2, "_libs2"))
                try:
                    level3 = os.listdir(full2)
                except Exception:
                    continue
                for sub3 in level3:
                    full3 = os.path.join(full2, sub3)
                    try:
                        if os.path.isdir(full3):
                            cands.append(os.path.join(full3, "_libs2"))
                    except Exception:
                        continue

    # 逐一检查
    for c in cands:
        if _has_pyside(c):
            if c not in sys.path:
                sys.path.insert(0, c)
            return c

    return None


def _check_deps():
    """检查关键依赖，缺失时给出明确提示（而不是静默退出）"""
    missing = []
    for mod, pkg in (("PySide6", "PySide6-Essentials"),
                     ("cryptography", "cryptography"),
                     ("zstandard", "zstandard")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        msg = ("缺少依赖：%s\n\n"
               "请在命令行执行：\n    pip install -r requirements.txt\n\n"
               "若已安装在非标准目录，请设置环境变量：\n"
               "    set PYSIDE6_DIR=<包含 PySide6 文件夹的目录>\n"
               % ", ".join(missing))
        print(msg, file=sys.stderr)
        try:
            ctypes.windll.user32.MessageBoxW(0, msg, "微信 AI 助手 - 缺少依赖", 0x10)
        except Exception:
            pass
        return False
    return True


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
    # 先把依赖目录加进 sys.path（避免用户必须手动设 PYTHONPATH）
    _bootstrap_deps()

    # 检查依赖，缺失时明确提示而不是静默退出
    if not _check_deps():
        # 保留控制台让用户看到信息
        try:
            input("\n按回车键退出…")
        except Exception:
            pass
        return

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
