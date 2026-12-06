# -*- coding: utf-8 -*-
"""
微信 AI 助手 —— 拦截模式入口
================================
与 main.py 的区别：

  main.py          独立窗口模式：在自建界面里打字，功能受限（只能发文本）
  main_intercept.py 拦截模式：用户直接在微信里打字，程序在后台拦截发送

拦截模式的工作方式：
  1. 程序后台常驻，安装全局键盘钩子
  2. 用户在微信原生输入框写消息，按回车
  3. 钩子拦下回车 → 读取输入内容 → AI 判别
  4. 通过 → 补发回车，消息正常发出
     不通过 → 弹出悬浮提示，内容保留让用户修改

优势：微信全部功能可用（图片、语音、表情、文件），只是多了个把关。
"""
import ctypes
import os
import sys
import time


def _bootstrap_deps():
    """把依赖目录加入 sys.path（复用 main.py 的实现）"""
    try:
        import PySide6  # noqa: F401
        return
    except ImportError:
        pass
    try:
        import importlib.util as _iu
        _spec = _iu.spec_from_file_location(
            "_m_boot", os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py"))
        _m = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_m)
        _m._bootstrap_deps()
    except Exception as e:
        print("[bootstrap]", e)



sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_bootstrap_deps()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtGui import QFont, QColor, QIcon, QPixmap, QPainter, QBrush
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QTextEdit, QPushButton, QFrame, QCheckBox, QMessageBox, QSystemTrayIcon, QMenu,
)

import judge as judge_mod
import data_service
import interceptor as intercept_mod
import input_reader

C_GREEN = "#07C160"
C_WARN = "#FFA726"
C_ERR = "#E53935"
C_TEXT = "#191919"
C_SUB = "#888888"
C_BG = "#F5F5F5"


def make_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(QColor(C_GREEN)))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, 60, 60, 14, 14)
    p.setPen(QColor("white"))
    p.setFont(QFont("Arial", 26, QFont.Bold))
    p.drawText(pm.rect(), Qt.AlignCenter, "W")
    p.end()
    return QIcon(pm)


class PromptWindow(QMainWindow):
    """
    判别结果提示窗。

    设计要点：
      · 无边框、置顶、不抢焦点（WS_EX_NOACTIVATE）
      · 吸附在微信窗口右侧
      · 不改微信任何东西
    """

    sig_result = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AI 判别")
        self.setWindowFlags(
            Qt.WindowStaysOnTopHint | Qt.Tool | Qt.FramelessWindowHint
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)  # 不抢焦点
        self.resize(360, 220)
        self.setWindowIcon(make_icon())
        self.setStyleSheet("QMainWindow{background:%s;}" % C_BG)

        self.sig_result.connect(self.on_result)

        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # 标题行
        head = QHBoxLayout()
        self.icon_label = QLabel("✓")
        self.icon_label.setFont(QFont("Microsoft YaHei UI", 18, QFont.Bold))
        head.addWidget(self.icon_label)
        self.title = QLabel("判别中…")
        self.title.setFont(QFont("Microsoft YaHei UI", 13, QFont.Bold))
        head.addWidget(self.title, 1)
        lay.addLayout(head)

        # 原文
        self.original = QLabel("")
        self.original.setWordWrap(True)
        self.original.setStyleSheet("color:%s; font-size:12px;" % C_SUB)
        lay.addWidget(self.original)

        # 问题 / 建议
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(90)
        self.detail.setStyleSheet(
            "border:none; background:#FFFFFF; border-radius:6px;"
            "font-size:12px; padding:6px;")
        lay.addWidget(self.detail)

        # 按钮
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_ok = QPushButton("仍然发送")
        self.btn_ok.setStyleSheet(
            "QPushButton{background:%s;color:white;border:none;"
            "border-radius:5px;padding:6px 14px;font-size:12px;}" % C_GREEN)
        self.btn_ok.clicked.connect(self.on_accept)
        btns.addWidget(self.btn_ok)

        self.btn_cancel = QPushButton("我再改改")
        self.btn_cancel.setStyleSheet(
            "QPushButton{background:transparent;color:%s;border:1px solid #DDD;"
            "border-radius:5px;padding:6px 14px;font-size:12px;}" % C_SUB)
        self.btn_cancel.clicked.connect(self.on_cancel)
        btns.addWidget(self.btn_cancel)
        lay.addLayout(btns)

        self._pending_text = None
        self._on_decision = None

    def show_result(self, text, result, on_decision):
        """
        显示判别结果。

        text: 用户输入的内容
        result: judge 返回的字典
        on_decision: 回调 (bool) -> None，True=发送 False=不发送
        """
        self._pending_text = text
        self._on_decision = on_decision

        verdict = result.get("verdict", "ok")
        if verdict == "block":
            self.icon_label.setText("✗")
            self.icon_label.setStyleSheet("color:%s;" % C_ERR)
            self.title.setText("建议不要发送")
            self.title.setStyleSheet("color:%s;" % C_ERR)
        elif verdict == "revise":
            self.icon_label.setText("!")
            self.icon_label.setStyleSheet("color:%s;" % C_WARN)
            self.title.setText("建议修改")
            self.title.setStyleSheet("color:%s;" % C_WARN)
        else:
            self.icon_label.setText("✓")
            self.icon_label.setStyleSheet("color:%s;" % C_GREEN)
            self.title.setText("可以发送")
            self.title.setStyleSheet("color:%s;" % C_GREEN)

        self.original.setText("原文：" + text[:100])
        self.detail.setPlainText(result.get("reason", ""))

        self.move_near_wechat()
        self.show()
        self.raise_()

    def on_result(self, r):
        pass

    def move_near_wechat(self):
        """吸附到微信窗口右侧"""
        try:
            hwnd = intercept_mod.find_wechat_hwnd()
            if not hwnd:
                return
            import ctypes.wintypes as wt
            r = wt.RECT()
            ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
            x = r.left + (r.right - r.left) - 370
            y = r.top + (r.bottom - r.top) - 240
            self.move(x, y)
        except Exception:
            pass

    def on_accept(self):
        """仍然发送"""
        cb = self._on_decision
        self.hide()
        if cb:
            cb(True)

    def on_cancel(self):
        """不发送"""
        cb = self._on_decision
        self.hide()
        if cb:
            cb(False)


class InterceptApp(QMainWindow):
    """拦截模式主控窗（小面板，显示状态）"""

    sig_show_prompt = Signal(str, object)
    sig_status = Signal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("微信 AI 助手（拦截模式）")
        self.resize(340, 200)
        self.setWindowIcon(make_icon())
        self.setStyleSheet("QMainWindow{background:%s;}" % C_BG)

        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        t = QLabel("拦截模式运行中")
        t.setFont(QFont("Microsoft YaHei UI", 13, QFont.Bold))
        lay.addWidget(t)

        hint = QLabel(
            "现在直接在微信里打字即可。\n"
            "按回车后，AI 会先判断这句话是否可以发送：\n"
            "  · 没问题 → 直接发出\n"
            "  · 有问题 → 弹窗提示，内容保留让你修改"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:%s; font-size:12px;" % C_SUB)
        lay.addWidget(hint)

        self.status = QLabel("等待你输入…")
        self.status.setStyleSheet("color:%s; font-size:12px;" % C_GREEN)
        lay.addWidget(self.status)

        self.chk_judge = QCheckBox("启用 AI 判别")
        self.chk_judge.setChecked(True)
        self.chk_judge.setStyleSheet("font-size:12px;")
        lay.addWidget(self.chk_judge)

        lay.addStretch(1)

        row = QHBoxLayout()
        btn_test = QPushButton("测试读输入框")
        btn_test.clicked.connect(self.test_read)
        row.addWidget(btn_test)

        btn_quit = QPushButton("退出")
        btn_quit.clicked.connect(self.quit_app)
        row.addWidget(btn_quit)
        lay.addLayout(row)

        self.sig_show_prompt.connect(self.show_prompt)
        self.sig_status.connect(lambda s: self.status.setText(s))

        self.prompt = PromptWindow()
        self.ds = data_service.DataService()

        # 启动钩子
        self.it = intercept_mod.SendInterceptor(self.on_intercept, debug=False)
        self.hooked = False

        QTimer.singleShot(200, self.start_intercept)
        QTimer.singleShot(100, self.ds.init_async)

    def start_intercept(self):
        self.hooked = self.it.start()
        if self.hooked:
            self.status.setText("拦截已开启，去微信里试试")
        else:
            self.status.setText("⚠️ 拦截启动失败（可能需要管理员权限）")

    def on_intercept(self, text):
        """
        钩子回调：判断这条消息能不能发。

        在后台线程调用，返回 True 表示放行。

        设计取舍：不做「阻塞等用户点确认」——那样会让发送卡住几十秒，
        体验很差。改为：判定有问题就**直接拦下并提示**，内容留在输入框里，
        用户改完再按回车重新判别即可。想强发就再按一次回车（第二次如果
        还是被拦，说明确实有问题，程序会把原因说清楚）。
        """
        try:
            if not self.chk_judge.isChecked():
                return True

            # 取上下文（失败不影响判别）
            ctx = []
            try:
                sess = self.ds.sessions(10)
                if sess:
                    ctx = self.ds.messages(sess[0].get("wxid"), 15) or []
            except Exception:
                pass

            # 判别
            try:
                r = judge_mod.judge(text, context=ctx)
            except Exception as e:
                print("[judge err]", e)
                return True   # 判别失败就放行，绝不阻塞用户

            verdict = r.get("verdict", "ok")

            if verdict == "ok":
                self.sig_status.emit("✓ 可以发送")
                return True

            # 有问题：拦下 + 提示（不阻塞）
            self.sig_show_prompt.emit(text, r)
            self.sig_status.emit("已拦截，请修改后再发")
            return False

        except Exception as e:
            print("[intercept err]", e)
            return True

    def show_prompt(self, text, result):
        """在主线程显示提示窗"""
        try:
            self.prompt.show_result(text, result, None)
        except Exception as e:
            print("[prompt err]", e)

    def test_read(self):
        """测试读输入框"""
        hwnd = intercept_mod.find_wechat_hwnd()
        if not hwnd:
            QMessageBox.warning(self, "提示", "未找到微信窗口")
            return
        ctypes.windll.user32.ShowWindow(hwnd, 9)
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        time.sleep(0.4)
        txt = input_reader.read_input_box()
        if txt is None:
            QMessageBox.information(self, "结果", "读取失败（可能不在输入框）")
        else:
            QMessageBox.information(self, "结果", "读到内容：\n\n%s" % (txt or "（空）"))

    def quit_app(self):
        self.it.stop()
        QApplication.quit()


def main():
    app = QApplication(sys.argv)
    w = InterceptApp()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
