# -*- coding: utf-8 -*-
"""
微信 AI 助手 v2 —— 主界面
============================
改进：
  1. 秒开：先用轻量数据渲染，后台补实时数据
  2. 线程安全：所有 UI 更新走信号
  3. AI 入口：右侧可切换到「AI 助手」面板，操控 pi
  4. 完整画像：展示人物完整档案而非只有张力
  5. 会话列表随消息更新

布局：
  ┌────────┬──────────────┬──────────────┐
  │ 会话   │   聊天记录    │ 画像 / AI    │
  ├────────┴──────────────┴──────────────┤
  │         输入框 + 发送                 │
  └──────────────────────────────────────┘
"""
import os
import sys
import threading
import time
import traceback

from PySide6.QtCore import Qt, QTimer, Signal, QSize, QEvent
from PySide6.QtGui import QFont, QColor, QIcon, QPixmap, QPainter, QBrush
from PySide6.QtWidgets import (
    QSplitter,
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QTextEdit, QPushButton, QFrame,
    QMessageBox, QCheckBox, QScrollArea, QSizePolicy, QTabWidget, QTextBrowser,
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import data_service
import judge as judge_mod
import profile_render

try:
    import safe_send
    SEND_OK = True
except Exception:
    SEND_OK = False

try:
    import pi_bridge
    PI_OK = True
except Exception:
    PI_OK = False

C_GREEN = "#07C160"
C_GREEN_DARK = "#06AD56"
C_BG = "#F2F2F2"
C_SIDEBAR = "#EDEDED"
C_WHITE = "#FFFFFF"
C_TEXT = "#191919"
C_SUB = "#999999"
C_WARN = "#FFA726"
C_ERR = "#E53935"
C_BUBBLE_ME = "#95EC69"
C_BLUE = "#4A90E2"

QSS = """
* { font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif; }
QMainWindow, QWidget#root { background: %(bg)s; }
QWidget#sidebar { background: %(sidebar)s; }
QLineEdit#search {
    background: #FFFFFF; border: none; border-radius: 6px;
    padding: 7px 12px; font-size: 13px; color: %(text)s;
}
QListWidget#sessions { background: transparent; border: none; outline: none; }
QListWidget#sessions::item {
    background: transparent; border-bottom: 1px solid #E2E2E2; padding: 0px;
}
QListWidget#sessions::item:selected { background: #D9D9D9; }
QListWidget#sessions::item:hover { background: #E5E5E5; }
QTextEdit#input { background: %(white)s; border: 1px solid #E0E0E0; border-radius: 6px;
                  font-size: 14px; color: %(text)s; padding: 6px; }
QTextBrowser#panel { background: %(white)s; border: none; font-size: 13px; padding: 8px;
                     color: %(text)s; }
QFrame#header { background: %(white)s; border-bottom: 1px solid #E2E2E2; }
QFrame#inputBar { background: %(white)s; border-top: 1px solid #E2E2E2; }
QScrollArea#chatScroll { background: #F0F0F0; border: none; }
QWidget#chatBody { background: #F0F0F0; }
QPushButton#send {
    background: %(green)s; color: white; border: none; border-radius: 6px;
    padding: 8px 22px; font-size: 14px; font-weight: bold;
}
QPushButton#send:hover { background: %(greendark)s; }
QPushButton#send:disabled { background: #B9E8CB; color: #F0F0F0; }
QPushButton#ghost {
    background: transparent; color: %(sub)s; border: 1px solid #DDD;
    border-radius: 6px; padding: 6px 12px; font-size: 12px;
}
QPushButton#ghost:hover { background: #F0F0F0; }
QPushButton#ai {
    background: %(blue)s; color: white; border: none; border-radius: 6px;
    padding: 8px 16px; font-size: 13px; font-weight: bold;
}
QPushButton#ai:hover { background: #3A7BC8; }
QTabWidget::pane { border: none; background: %(white)s; }
QTabBar::tab {
    background: #E8E8E8; padding: 7px 16px; font-size: 12px;
    border-top-left-radius: 4px; border-top-right-radius: 4px;
}
QTabBar::tab:selected { background: %(white)s; color: %(green)s; font-weight: bold; }
QLabel#title { font-size: 15px; font-weight: bold; color: %(text)s; }
QLabel#sub { font-size: 12px; color: %(sub)s; }
QCheckBox { font-size: 13px; color: %(sub)s; }
""" % {"bg": C_BG, "sidebar": C_SIDEBAR, "white": C_WHITE, "text": C_TEXT,
       "sub": C_SUB, "green": C_GREEN, "greendark": C_GREEN_DARK, "blue": C_BLUE}


def make_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(QColor(C_GREEN)))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, 60, 60, 14, 14)
    p.setPen(QColor("white"))
    p.setFont(QFont("Arial", 28, QFont.Bold))
    p.drawText(pm.rect(), Qt.AlignCenter, "W")
    p.end()
    return QIcon(pm)


class SessionItem(QWidget):
    def __init__(self, sess):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 9, 10, 9)
        lay.setSpacing(10)

        av = QLabel()
        av.setFixedSize(42, 42)
        av.setAlignment(Qt.AlignCenter)
        color = C_GREEN if sess.get("is_group") else C_BLUE
        av.setStyleSheet("background:%s; color:white; border-radius:6px;"
                         "font-size:16px; font-weight:bold;" % color)
        name = str(sess.get("name") or "?")
        av.setText(name[0] if name else "?")
        lay.addWidget(av)

        right = QVBoxLayout()
        right.setSpacing(4)
        top = QHBoxLayout()
        unread = sess.get("unread", 0) or 0
        nl = QLabel(name[:20])
        if unread > 0:
            nl.setStyleSheet("font-size:14px; color:%s; font-weight:bold;" % C_TEXT)
        else:
            nl.setStyleSheet("font-size:14px; color:%s;" % C_TEXT)
        top.addWidget(nl, 1)
        tl = QLabel(str(sess.get("time_text") or ""))
        tl.setStyleSheet("font-size:11px; color:%s;" % C_SUB)
        top.addWidget(tl, 0)
        right.addLayout(top)

        bot = QHBoxLayout()
        sl = QLabel(str(sess.get("summary") or "")[:40])
        sl.setStyleSheet("font-size:12px; color:%s;" % C_SUB)
        bot.addWidget(sl, 1)
        unread = sess.get("unread", 0) or 0
        if unread > 0:
            b = QLabel(str(unread) if unread < 100 else "99+")
            b.setStyleSheet("background:%s; color:white; border-radius:9px;"
                            "font-size:10px; font-weight:bold; padding:1px 6px;"
                            "min-width:14px;" % C_ERR)
            bot.addWidget(b, 0)
        right.addLayout(bot)
        lay.addLayout(right, 1)


class DateDivider(QWidget):
    def __init__(self, label):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 10, 20, 6)
        lab = QLabel(label)
        lab.setAlignment(Qt.AlignCenter)
        lab.setStyleSheet("color:#B0B0B0; font-size:12px; background:#E8E8E8;"
                          "border-radius:4px; padding:3px 10px;")
        lay.addStretch(1)
        lay.addWidget(lab)
        lay.addStretch(1)



# 头像颜色池：按发送者名哈希取色，同一人颜色稳定
_AVATAR_COLORS = [
    "#07C160", "#4A90E2", "#E94B4B", "#F5A623", "#9B59B6",
    "#16A085", "#D35400", "#2C3E50", "#C0392B", "#8E44AD",
    "#3498DB", "#1ABC9C", "#E67E22", "#E74C3C", "#A569BD",
]


def _avatar_color(name):
    if not name:
        return "#9AA0A6"
    h = 0
    for ch in str(name):
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return _AVATAR_COLORS[h % len(_AVATAR_COLORS)]


def _avatar_text(name):
    """头像文字：取第一个有意义的字符"""
    if not name:
        return "?"
    s2 = str(name).strip()
    for ch in s2:
        if ch.isalnum() or "\u4e00" <= ch <= "\u9fff":
            return ch
    return s2[0] if s2 else "?"


class MessageBubble(QWidget):
    """单条消息气泡"""

    def __init__(self, who, text, ts, sender_name=""):
        super().__init__()
        me = (who == "我")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(12, 3, 12, 3)
        outer.setSpacing(8)

        # ---- 头像 ----
        av = QLabel()
        av.setFixedSize(34, 34)
        av.setAlignment(Qt.AlignCenter)
        if me:
            av.setStyleSheet("background:%s; color:white; border-radius:5px;"
                             "font-size:13px; font-weight:bold;" % C_BLUE)
            av.setText("我")
        else:
            color = _avatar_color(sender_name)
            av.setStyleSheet("background:%s; color:white; border-radius:5px;"
                             "font-size:13px; font-weight:bold;" % color)
            av.setText(_avatar_text(sender_name))
        if sender_name:
            av.setToolTip(sender_name)

        # ---- 气泡 ----
        bubble = QLabel(text)
        bubble.setWordWrap(True)
        bubble.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bubble.setMaximumWidth(520)
        bubble.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        if me:
            bubble.setStyleSheet("background:%s; color:#191919; border-radius:6px;"
                                 "padding:9px 12px; font-size:14px;" % C_BUBBLE_ME)
        else:
            bubble.setStyleSheet("background:#FFFFFF; color:#191919; border-radius:6px;"
                                 "padding:9px 12px; font-size:14px; border:1px solid #E6E6E6;")

        # ---- 时间 ----
        t = time.strftime("%H:%M", time.localtime(ts)) if ts else ""
        tl = QLabel(t)
        tl.setStyleSheet("font-size:10px; color:#B0B0B0;")

        # ---- 排布 ----
        if me:
            outer.addStretch(1)
            outer.addWidget(tl, 0, Qt.AlignBottom)
            outer.addWidget(bubble, 0, Qt.AlignTop)
            outer.addWidget(av, 0, Qt.AlignTop)
        else:
            outer.addWidget(av, 0, Qt.AlignTop)
            if sender_name:
                # 群聊：头像旁显示发送者名
                col = QVBoxLayout()
                col.setSpacing(2)
                nm = QLabel(sender_name)
                nm.setStyleSheet("font-size:11px; color:#888;")
                col.addWidget(nm)
                col.addWidget(bubble, 0, Qt.AlignLeft)
                outer.addLayout(col, 0)
            else:
                outer.addWidget(bubble, 0, Qt.AlignTop)
            outer.addWidget(tl, 0, Qt.AlignBottom)
            outer.addStretch(1)


class MainWindow(QMainWindow):
    # 信号（跨线程安全）
    sig_sessions = Signal(list)
    sig_messages = Signal(list)
    sig_result = Signal(object)
    sig_finish = Signal(str, str)
    sig_ask_revise = Signal(object, str, object)
    sig_status = Signal(str)
    sig_profile = Signal(str)
    sig_ai_reply = Signal(str)
    sig_more_result = Signal(object)
    sig_reload_pending = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("微信 AI 助手")
                # 按屏幕大小自适应
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else None
        if avail:
            w_ = min(1560, avail.width() - 20)
            h_ = min(900, avail.height() - 60)
        else:
            w_, h_ = 1360, 800
        self.resize(w_, h_)
        self.setStyleSheet(QSS)
        self.setWindowIcon(make_icon())

        self.sessions = []
        self.current = None
        self.busy = False
        self._gen = 0
        self._all_msgs = []
        self.ai_busy = False
        self._loading_more = False
        self._no_more = False
        self._pending_wxid = None
        self._pending_gen = -1

        self.ds = data_service.DataService(on_ready=self._on_live_ready)

        self.sig_sessions.connect(self.render_sessions)
        self.sig_messages.connect(self.render_messages)
        self.sig_result.connect(self.show_result)
        self.sig_finish.connect(self.finish)
        self.sig_ask_revise.connect(self.ask_revise)
        self.sig_status.connect(lambda t: self.status.setText(t))
        self.sig_profile.connect(self.render_profile)
        self.sig_ai_reply.connect(self.render_ai)
        self.sig_more_result.connect(lambda fn: fn())
        self.sig_reload_pending.connect(self._reload_pending)

        self._build_ui()
        QTimer.singleShot(50, self.load_sessions_async)
        # 主线程轮询等待实时数据就绪（不依赖 worker 线程回调）
        self._ready_poll = QTimer(self)
        self._ready_poll.timeout.connect(self._check_ready)
        self._ready_poll.start(300)
        # 定时刷新未读数（30 秒）
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self.poll_unread)
        self._poll_timer.start(30000)

    # ---------------- UI ----------------
    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer_h = QHBoxLayout(root)
        outer_h.setContentsMargins(0, 0, 0, 0)
        outer_h.setSpacing(0)
        self.splitter = QSplitter(Qt.Horizontal)
        outer_h.addWidget(self.splitter)

        # 左：会话
        side = QWidget()
        side.setObjectName("sidebar")
        side.setMinimumWidth(150)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)

        sh = QWidget()
        shl = QHBoxLayout(sh)
        shl.setContentsMargins(10, 10, 10, 8)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("搜索")
        self.search.textChanged.connect(self.filter_sessions)
        shl.addWidget(self.search)
        sl.addWidget(sh)

        self.session_list = QListWidget()
        self.session_list.setObjectName("sessions")
        self.session_list.itemClicked.connect(self.on_select_session)
        sl.addWidget(self.session_list, 1)
        self.splitter.addWidget(side)

        # 中：聊天
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(54)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 16, 0)
        self.chat_title = QLabel("选择会话")
        self.chat_title.setObjectName("title")
        hl.addWidget(self.chat_title)
        hl.addStretch(1)
        self.status = QLabel("")
        self.status.setObjectName("sub")
        hl.addWidget(self.status)
        ml.addWidget(header)


        # 顶部提示（加载中 / 已到最早）
        self.load_hint = QLabel("")
        self.load_hint.setAlignment(Qt.AlignCenter)
        self.load_hint.setStyleSheet(
            "color:%s; font-size:12px; background:#FFFFFF; padding:6px;" % C_SUB)
        self.load_hint.setVisible(False)
        ml.addWidget(self.load_hint)

        self.chat_scroll = QScrollArea()
        self.chat_scroll.setObjectName("chatScroll")
        self.chat_scroll.setWidgetResizable(True)
        self.chat_body = QWidget()
        self.chat_body.setObjectName("chatBody")
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setContentsMargins(0, 8, 0, 8)
        self.chat_layout.setSpacing(0)
        self.chat_layout.addStretch(1)
        self.chat_scroll.setWidget(self.chat_body)
        # 滚动到顶部附近时自动加载更早消息
        self.chat_scroll.verticalScrollBar().valueChanged.connect(self._on_scroll)
        ml.addWidget(self.chat_scroll, 1)

        ibar = QFrame()
        ibar.setObjectName("inputBar")
        il = QVBoxLayout(ibar)
        il.setContentsMargins(12, 10, 12, 12)
        il.setSpacing(8)

        self.input = QTextEdit()
        self.input.setObjectName("input")
        self.input.setMaximumHeight(100)
        self.input.setPlaceholderText("输入消息，Ctrl+Enter 判别并发送…")
        il.addWidget(self.input)

        bl = QHBoxLayout()
        self.chk_judge = QCheckBox("AI 判别")
        self.chk_judge.setChecked(True)
        bl.addWidget(self.chk_judge)
        bl.addStretch(1)
        self.btn_send = QPushButton("判别并发送")
        self.btn_send.setObjectName("send")
        self.btn_send.clicked.connect(self.on_send)
        bl.addWidget(self.btn_send)
        il.addLayout(bl)
        ml.addWidget(ibar)
        mid.setMinimumWidth(280)
        self.splitter.addWidget(mid)

        # 右：面板（画像 / AI）
        right = QWidget()
        right.setObjectName("sidebar")
        right.setMinimumWidth(200)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 8, 8, 8)
        rl.setSpacing(6)

        self.tabs = QTabWidget()

        # --- 画像页 ---
        self.profile_view = QTextBrowser()
        self.profile_view.setObjectName("panel")
        self.tabs.addTab(self.profile_view, "人物画像")

        # --- AI 页 ---
        aiw = QWidget()
        ail = QVBoxLayout(aiw)
        ail.setContentsMargins(6, 6, 6, 6)
        ail.setSpacing(6)

        hint = QLabel("让 AI 帮你操作微信，例如：\n"
                      "· 分析我最近收到的消息\n"
                      "· 总结和这个人的关系\n"
                      "· 帮我起草一条回复")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size:11px; color:%s; padding:4px;" % C_SUB)
        ail.addWidget(hint)

        self.ai_view = QTextBrowser()
        self.ai_view.setObjectName("panel")
        ail.addWidget(self.ai_view, 1)

        self.ai_input = QTextEdit()
        self.ai_input.setObjectName("aiInput")
        self.ai_input.setAcceptRichText(False)
        self.ai_input.setTabChangesFocus(True)
        self.ai_input.setMinimumHeight(60)
        self.ai_input.setMaximumHeight(70)
        self.ai_input.setPlaceholderText("问 AI…（Ctrl+Enter 发送）")
        self.ai_input.setStyleSheet(
            "QTextEdit#aiInput {"
            " background:#FFFFFF; color:#191919;"
            " border:1px solid #E0E0E0; border-radius:6px;"
            " font-size:13px; padding:6px;"
            "}"
            "QTextEdit#aiInput:focus { border:1px solid %s; }" % C_BLUE)
        ail.addWidget(self.ai_input)

        arow = QHBoxLayout()
        self.btn_ai_ctx = QPushButton("用当前会话")
        self.btn_ai_ctx.setObjectName("ghost")
        self.btn_ai_ctx.clicked.connect(self.ask_ai_with_context)
        arow.addWidget(self.btn_ai_ctx)
        arow.addStretch(1)
        self.btn_ai = QPushButton("问 AI")
        self.btn_ai.setObjectName("ai")
        self.btn_ai.clicked.connect(self.ask_ai)
        arow.addWidget(self.btn_ai)
        ail.addLayout(arow)

        self.tabs.addTab(aiw, "AI 助手")
        rl.addWidget(self.tabs, 1)

        b1 = QPushButton("刷新数据")
        b1.setObjectName("ghost")
        b1.clicked.connect(self.refresh_all)
        rl.addWidget(b1)
        self.splitter.addWidget(right)

        # 三栏初始比例 260 : 700 : 340
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([260, 720, 340])

        self.input.installEventFilter(self)
        self.ai_input.installEventFilter(self)

    def eventFilter(self, obj, ev):
        try:
            if ev.type() == QEvent.KeyPress:
                key = ev.key()
                mods = ev.modifiers()
                if key in (Qt.Key_Return, Qt.Key_Enter) and (mods & Qt.ControlModifier):
                    if obj is self.input:
                        self.on_send()
                    elif obj is self.ai_input:
                        self.ask_ai()
                    # 吞掉事件，避免 QTextEdit 再插入换行
                    return True
                # 单独 Enter 在 AI 输入框里：换行；Ctrl+Enter 才是发送
        except Exception:
            traceback.print_exc()
        return super().eventFilter(obj, ev)

    # ---------------- 数据 ----------------
    def _check_ready(self):
        """主线程轮询：实时数据就绪后加载会话列表"""
        try:
            if not self.ds.ready:
                return
            self._ready_poll.stop()
            self._on_live_ready_ui()
        except Exception:
            traceback.print_exc()

    def _on_live_ready(self):
        """实时数据就绪后刷新界面

        !! 重要：本函数由 data_service.init_async 在【worker 线程】里直接调用，
        绝不能在这里直接碰 Qt 控件（会导致状态错乱 / 偶发崩溃 / 输入框失效）。
        只允许 emit 信号（Qt 自动改为 QueuedConnection 投递到主线程）或
        QTimer.singleShot(0, ...) 切回主线程执行。
        """
        try:
            self.sig_status.emit("实时数据已就绪")
            # 切回主线程再处理 UI 与后续动作
            QTimer.singleShot(0, self._on_live_ready_ui)
        except Exception:
            traceback.print_exc()

    def _on_live_ready_ui(self):
        """实时数据就绪后的 UI 收尾（保证在主线程执行）"""
        try:
            self.load_sessions_async()
            # 有等待中的会话，重新加载
            if self._pending_wxid:
                self.sig_reload_pending.emit()
        except Exception:
            traceback.print_exc()

    def _reload_pending(self):
        """重新加载之前因未就绪而空白的会话"""
        try:
            wxid = self._pending_wxid
            gen = self._pending_gen
            self._pending_wxid = None
            if not wxid or gen != self._gen:
                return
            def work():
                try:
                    msgs = self.ds.messages(wxid, 60)
                except Exception:
                    msgs = []
                if gen == self._gen:
                    self.sig_messages.emit(msgs)
            threading.Thread(target=work, daemon=True).start()
        except Exception:
            traceback.print_exc()

    def load_sessions_async(self):
        def work():
            try:
                ss = self.ds.sessions(300)
            except Exception:
                traceback.print_exc()
                ss = []
            self.sig_sessions.emit(ss)
        threading.Thread(target=work, daemon=True).start()

    def render_sessions(self, ss):
        try:
            # 数据未就绪：显示加载提示而不是空白
            if not ss and not self.ds.ready:
                self.sig_status.emit("正在加载会话…")
                self.session_list.clear()
                item = QListWidgetItem()
                item.setSizeHint(QSize(270, 62))
                widget = QLabel("正在连接微信数据库…\n首次启动需 5-10 秒")
                widget.setAlignment(Qt.AlignCenter)
                widget.setStyleSheet("color:%s; font-size:12px; padding:16px;" % C_SUB)
                self.session_list.addItem(item)
                self.session_list.setItemWidget(item, widget)
                return

            # 保留已知名称，避免刷新后名字丢失
            if not hasattr(self, "_name_cache"):
                self._name_cache = {}
            for s in (ss or []):
                wx = s.get("wxid")
                nm = s.get("name")
                if wx and nm and nm != wx and not str(nm).startswith("wxid_"):
                    self._name_cache[wx] = nm
                elif wx and wx in self._name_cache:
                    s["name"] = self._name_cache[wx]
            self.sessions = ss or []
            self.filter_sessions(self.search.text())
            # 静默刷新时不覆盖状态栏
            if not getattr(self, "_quiet_refresh", False):
                self.sig_status.emit("%d 个会话" % len(self.sessions))
        except Exception:
            traceback.print_exc()

    def filter_sessions(self, kw):
        try:
            self.session_list.clear()
            kw = (kw or "").strip().lower()
            shown = self.sessions
            if kw:
                shown = [s for s in self.sessions
                         if kw in str(s.get("name", "")).lower()
                         or kw in str(s.get("summary", "")).lower()]
            restore_idx = -1
            cur_wxid = self.current.get("wxid") if self.current else None
            for i, s in enumerate(shown):
                item = QListWidgetItem()
                item.setSizeHint(QSize(270, 62))
                item.setData(Qt.UserRole, s)
                self.session_list.addItem(item)
                self.session_list.setItemWidget(item, SessionItem(s))
                if cur_wxid and s.get("wxid") == cur_wxid:
                    restore_idx = i
            # 恢复选中态（不发 itemClicked，避免重复加载）
            if restore_idx >= 0:
                self.session_list.blockSignals(True)
                self.session_list.setCurrentRow(restore_idx)
                self.session_list.blockSignals(False)
                # 同步 current 为最新数据对象
                self.current = shown[restore_idx]
        except Exception:
            traceback.print_exc()

    def on_select_session(self, item):
        try:
            s = item.data(Qt.UserRole)
            if not s:
                return
            # 防重复：同一会话在短时间内重复触发只处理一次
            wxid = s.get("wxid")
            now = time.time()
            if (getattr(self, "_last_sel_wxid", None) == wxid
                    and now - getattr(self, "_last_sel_time", 0) < 0.3):
                return
            self._last_sel_wxid = wxid
            self._last_sel_time = now

            self.current = s
            self._gen += 1
            gen = self._gen
            self.chat_title.setText(str(s.get("name", "")))
            self.status.setText("群聊" if s.get("is_group") else "私聊")
            self.clear_chat("加载中…")
            self._no_more = False
            self._loading_more = False
            self.load_hint.setVisible(False)
            self.load_all_async(s, gen)
        except Exception:
            traceback.print_exc()

    def clear_chat(self, placeholder=""):
        try:
            while self.chat_layout.count() > 1:
                it = self.chat_layout.takeAt(0)
                w = it.widget()
                if w:
                    w.deleteLater()
            if placeholder:
                lab = QLabel(placeholder)
                lab.setAlignment(Qt.AlignCenter)
                lab.setStyleSheet("color:%s; font-size:13px; padding:20px;" % C_SUB)
                self.chat_layout.insertWidget(0, lab)
        except Exception:
            traceback.print_exc()

    def load_all_async(self, sess, gen):
        """一次读取，同时更新聊天记录和画像（避免并发读库）"""
        wxid = sess.get("wxid")
        name = str(sess.get("name", ""))

        if not wxid:
            self.sig_messages.emit([])
            self.sig_profile.emit("（无效会话）")
            return

        if not self.ds.ready:
            if gen == self._gen:
                self.clear_chat("正在连接微信数据库…\n首次启动需约 5-10 秒")
                self._pending_wxid = wxid
                self._pending_gen = gen
            return

        def work():
            msgs = []
            try:
                msgs = self.ds.messages(wxid, 60) or []
            except Exception:
                traceback.print_exc()

            # 画像（读同一批消息，不再重复查库）
            prof = ""
            try:
                prof = profile_render.get_profile_text(name, msgs)
            except Exception:
                traceback.print_exc()
                prof = "（画像生成失败）"

            if gen == self._gen:
                self.sig_messages.emit(msgs)
                self.sig_profile.emit(prof)

        threading.Thread(target=work, daemon=True).start()

    def load_messages_async(self, sess, gen):
        wxid = sess.get("wxid")
        if not wxid:
            self.sig_messages.emit([])
            return

        # 实时模块还没就绪时，先给提示，并在就绪后自动重试
        if not self.ds.ready:
            if gen == self._gen:
                self.clear_chat("正在连接微信数据库…\n首次启动需约 5-10 秒")
                self._pending_wxid = wxid
                self._pending_gen = gen
            return

        def work():
            try:
                msgs = self.ds.messages(wxid, 60)
            except Exception:
                traceback.print_exc()
                msgs = []
            if gen == self._gen:
                self.sig_messages.emit(msgs)
        threading.Thread(target=work, daemon=True).start()

    def load_profile_async(self, sess, gen):
        def work():
            try:
                msgs = self.ds.messages(sess.get("wxid"), 60)
                txt = profile_render.get_profile_text(str(sess.get("name", "")), msgs)
            except Exception:
                traceback.print_exc()
                txt = "（画像生成失败）"
            if gen == self._gen:
                self.sig_profile.emit(txt)
        threading.Thread(target=work, daemon=True).start()

    def render_profile(self, txt):
        try:
            self.profile_view.setPlainText(txt)
        except Exception:
            traceback.print_exc()

    def render_messages(self, msgs):
        try:
            self.clear_chat()
            self._all_msgs = list(msgs or [])
            if not self._all_msgs:
                self.clear_chat("暂无消息记录")
                return
            self._build_bubbles(self._all_msgs)
            for d in (0, 30, 80, 150, 300, 600):
                QTimer.singleShot(d, self._scroll_to_bottom)
        except Exception:
            traceback.print_exc()

    def _apply_more(self, msgs):
        """应用加载的更早消息，保持滚动位置"""
        try:
            sb = self.chat_scroll.verticalScrollBar()
            old_max = sb.maximum()
            self._all_msgs = msgs
            self._build_bubbles(msgs)

            def restore():
                try:
                    new_max = sb.maximum()
                    sb.setValue(max(0, sb.value() + (new_max - old_max)))
                except Exception:
                    pass
            QTimer.singleShot(50, restore)
        except Exception:
            traceback.print_exc()

    def _build_bubbles(self, msgs):
        while self.chat_layout.count() > 1:
            it = self.chat_layout.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        idx = 0
        last_day = None
        now = time.time()
        for m in msgs:
            ts = m.get("ts", 0) or 0
            day = time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else ""
            if day and day != last_day:
                self.chat_layout.insertWidget(idx, DateDivider(self._day_label(ts, now)))
                idx += 1
                last_day = day
            sender = m.get("sender") or ""
            sender_name = self._resolve_name(sender) if sender else ""
            self.chat_layout.insertWidget(
                idx, MessageBubble(m.get("who", "对方"), str(m.get("text", "")), ts, sender_name))
            idx += 1

    def _resolve_name(self, wxid):
        """wxid 转显示名，带缓存"""
        if not wxid:
            return ""
        cache = getattr(self, "_wxname_cache", None)
        if cache is None:
            cache = {}
            self._wxname_cache = cache
        if wxid in cache:
            return cache[wxid]
        try:
            import data_service
            if not hasattr(self, "_name_map") or not self._name_map:
                self._name_map = data_service.load_name_map()
            name = self._name_map.get(wxid, "")
        except Exception:
            name = ""
        if not name:
            # 兜底：显示 wxid 尾部
            name = "..." + wxid[-6:] if len(wxid) > 8 else wxid
        cache[wxid] = name
        return name

    @staticmethod
    def _day_label(ts, now):
        if not ts:
            return ""
        d = time.localtime(ts)
        t = time.localtime(now)
        if (d.tm_year, d.tm_yday) == (t.tm_year, t.tm_yday):
            return "今天"
        yday = t.tm_yday - 1 if t.tm_yday > 1 else 365
        if d.tm_year == t.tm_year and d.tm_yday == yday:
            return "昨天"
        if d.tm_year == t.tm_year:
            return time.strftime("%m月%d日", d) + " 周" + "一二三四五六日"[d.tm_wday]
        return time.strftime("%Y年%m月%d日", d)

    def _scroll_to_bottom(self):
        try:
            self.chat_body.layout().activate()
            self.chat_body.adjustSize()
            app = QApplication.instance()
            if app:
                app.processEvents()
            sb = self.chat_scroll.verticalScrollBar()
            sb.setValue(sb.maximum())
        except Exception:
            pass

    def _on_scroll(self, value):
        """滚动到顶部附近时自动加载更早的消息"""
        if value > 60:          # 离顶部还有距离
            return
        if self._loading_more:
            return
        if getattr(self, "_no_more", False):
            return
        if not self.current or not self._all_msgs:
            return
        self.load_more()

    def load_more(self):
        """加载更早的消息（滚动到顶部时自动触发）"""
        if not self.current or self._loading_more:
            return
        if getattr(self, "_no_more", False):
            return

        self._loading_more = True
        self.load_hint.setText("正在加载更早的消息…")
        self.load_hint.setVisible(True)

        wxid = self.current.get("wxid")
        n = len(self._all_msgs) + 40
        gen = self._gen
        old_count = len(self._all_msgs)

        def work():
            try:
                msgs = self.ds.messages(wxid, n)
            except Exception as e:
                print("[more] 加载失败:", e)
                msgs = []

            def apply():
                self._loading_more = False
                if gen != self._gen:
                    self.load_hint.setVisible(False)
                    return
                if not msgs or len(msgs) <= old_count:
                    # 没有更多了
                    self._no_more = True
                    self.load_hint.setText("已经到最早的消息了")
                    QTimer.singleShot(2000, lambda: self.load_hint.setVisible(False))
                    return
                self.load_hint.setVisible(False)
                self._apply_more(msgs)

            self.sig_more_result.emit(apply)

        threading.Thread(target=work, daemon=True).start()


    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self._all_msgs:
            QTimer.singleShot(50, self._scroll_to_bottom)

    def poll_unread(self):
        """静默刷新会话列表（只更新未读数与排序）"""
        if not self.ds.ready or self.busy:
            return

        def work():
            try:
                ss = self.ds.sessions(300)
            except Exception:
                return
            if ss:
                self.sig_sessions.emit(ss)

        threading.Thread(target=work, daemon=True).start()

    def refresh_all(self):
        self.sig_status.emit("刷新中…")

        def work():
            try:
                self.ds.refresh()
                ss = self.ds.sessions(300)
                self.sig_sessions.emit(ss)
                if self.current:
                    gen = self._gen
                    msgs = self.ds.messages(self.current.get("wxid"), 60)
                    if gen == self._gen and msgs:
                        self.sig_messages.emit(msgs)
                self.sig_status.emit("已刷新")
            except Exception:
                traceback.print_exc()
                self.sig_status.emit("刷新失败")
        threading.Thread(target=work, daemon=True).start()

    # ---------------- 发送 ----------------
    def on_send(self):
        try:
            if self.busy or not self.current:
                return
            text = self.input.toPlainText().strip()
            if not text:
                return
            self.busy = True
            self.btn_send.setEnabled(False)
            self.btn_send.setText("判别中…")
            sess = dict(self.current)
            threading.Thread(target=self.do_send, args=(sess, text), daemon=True).start()
        except Exception:
            traceback.print_exc()

    def do_send(self, sess, text):
        """
        判别并发送。任何情况下都必须给用户反馈，不允许无响应。
        """
        satisfied = False
        try:
            # 1) 取上下文（失败不影响判别）
            ctx = []
            try:
                ctx = self.ds.messages(sess.get("wxid"), 15) or []
            except Exception as e:
                print("[send] 取上下文失败（继续判别）:", e)

            # 2) 判别（带超时）
            if self.chk_judge.isChecked():
                r = self._judge_with_timeout(text, str(sess.get("name", "")), ctx)
                if r is None:
                    self.sig_finish.emit("判别超时，请重试", C_WARN)
                    satisfied = True
                    return
            else:
                r = {"verdict": "ok", "level": "none", "problems": [],
                     "rewrite": "", "reason": "已跳过判别", "engine": "none"}

            self.sig_result.emit(r)

            # 3) 按结论分派
            if r.get("verdict") == "block":
                self.sig_finish.emit("已拦截：%s" % r.get("reason", "命中红线"), C_ERR)
                satisfied = True
                return
            if r.get("verdict") == "revise":
                self.sig_ask_revise.emit(sess, text, r)
                satisfied = True
                return

            self._real_send(sess, text)
            self.sig_finish.emit("已发送", C_GREEN)
            satisfied = True
        except Exception as e:
            traceback.print_exc()
            self.sig_finish.emit("出错: %s" % e, C_ERR)
            satisfied = True
        finally:
            self.busy = False
            # 兜底：万一上面没走到任何 finish，也要恢复按钮
            if not satisfied:
                self.sig_finish.emit("处理异常终止", C_ERR)

    def _judge_with_timeout(self, text, name, ctx, timeout=15):
        """带超时的判别。超时返回 None。"""
        result = {}

        def work():
            try:
                result["r"] = judge_mod.judge(text, name=name, context=ctx)
            except Exception as e:
                result["e"] = e

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            print("[send] 判别超时 %d 秒" % timeout)
            return None
        if "e" in result:
            raise result["e"]
        return result.get("r")

    def _real_send(self, sess, text):
        if not SEND_OK:
            raise RuntimeError("发送模块不可用")
        r = safe_send.send_message(str(sess.get("name", "")), text)
        if not r.get("ok"):
            raise RuntimeError(str(r.get("err")))

    def show_result(self, r):
        try:
            icon = {"ok": "✓", "revise": "⚠", "block": "✗"}.get(r.get("verdict"), "?")
            color = {"ok": C_GREEN, "revise": C_WARN, "block": C_ERR}.get(r.get("verdict"), C_TEXT)
            txt = "%s %s" % (icon, r.get("reason", ""))
            if r.get("problems"):
                txt += " — " + "、".join(
                    (p.get("issue") if isinstance(p, dict) else str(p)) for p in r["problems"])
            self.status.setStyleSheet("color:%s; font-size:12px;" % color)
            self.status.setText(txt)
        except Exception:
            traceback.print_exc()

    def ask_revise(self, sess, text, r):
        try:
            self.busy = False
            self.btn_send.setEnabled(True)
            self.btn_send.setText("判别并发送")
            hint = r.get("reason", "")
            if r.get("problems"):
                hint += "\n\n问题：" + "、".join(
                    (p.get("issue") if isinstance(p, dict) else str(p)) for p in r["problems"])
            if r.get("rewrite"):
                hint += "\n\n建议：" + r["rewrite"]
            ok = QMessageBox.question(self, "建议修改", hint + "\n\n仍要发送吗？",
                                      QMessageBox.Yes | QMessageBox.No)
            if ok == QMessageBox.Yes:
                self.busy = True
                self.btn_send.setEnabled(False)
                threading.Thread(target=self._send_and_finish, args=(sess, text), daemon=True).start()
            else:
                self.finish("已取消", C_SUB)
        except Exception:
            traceback.print_exc()

    def _send_and_finish(self, sess, text):
        try:
            self._real_send(sess, text)
            self.sig_finish.emit("已发送", C_WARN)
        except Exception as e:
            self.sig_finish.emit("发送失败: %s" % e, C_ERR)
        finally:
            self.busy = False

    def finish(self, msg, color):
        try:
            if msg:
                self.status.setStyleSheet("color:%s; font-size:12px;" % color)
                self.status.setText(msg)
                # 判别结论保留 8 秒，让用户看清
                QTimer.singleShot(8000, self._restore_status)
            self.btn_send.setEnabled(True)
            self.btn_send.setText("判别并发送")
        except Exception:
            pass

    def _restore_status(self):
        """恢复状态栏为会话类型"""
        try:
            if self.current:
                kind = "群聊" if self.current.get("is_group") else "私聊"
                self.status.setStyleSheet("color:%s; font-size:12px;" % C_SUB)
                self.status.setText(kind)
        except Exception:
            pass

    # ---------------- AI ----------------
    def _ai_not_ready(self, reason):
        """AI 不可用时也必须给用户明确反馈，绝不能点了没反应"""
        try:
            self.ai_view.setPlainText(reason)
            self.btn_ai.setEnabled(True)
            self.btn_ai.setText("问 AI")
            self.btn_ai_ctx.setEnabled(True)
            self.ai_busy = False
        except Exception:
            traceback.print_exc()

    def _ai_begin(self):
        """进入「思考中」状态：禁用按钮、聚焦输入框仍保持可用"""
        self.ai_busy = True
        self.btn_ai.setEnabled(False)
        self.btn_ai.setText("思考中…")
        self.ai_view.setPlainText("AI 正在分析…")
        # 兜底：pi 超时 240s，这里给 260s，防止线程异常导致永久「思考中…」
        QTimer.singleShot(260000, self._ai_watchdog)

    def _ai_watchdog(self):
        """watchdog：若仍在 busy，强制恢复可用状态"""
        try:
            if self.ai_busy:
                self._ai_not_ready("错误：AI 响应超时（260 秒），已恢复，可重新提问。")
        except Exception:
            traceback.print_exc()

    def ask_ai(self):
        try:
            if not PI_OK:
                self._ai_not_ready("错误：pi_bridge 不可用（AI 模块加载失败），请检查依赖。")
                return
            if self.ai_busy:
                # 上一次请求卡住时允许用户重试，避免按钮永久「思考中…」
                self._ai_not_ready("提示：上一次请求仍在进行，已重置，请重新发送。")
                return
            q = self.ai_input.toPlainText().strip()
            if not q:
                self._ai_not_ready("提示：请先在输入框里输入问题。")
                return
            self._ai_begin()
            sessions = list(self.sessions or [])

            def work():
                try:
                    ctx = pi_bridge.build_context(sessions=sessions, max_sessions=25)
                    out, err = pi_bridge.ask_with_context(q, ctx)
                    self.sig_ai_reply.emit(out or ("错误：" + str(err)))
                except Exception as e:
                    traceback.print_exc()
                    self.sig_ai_reply.emit("错误：" + str(e))
                finally:
                    # ai_busy 只在主线程由 render_ai 复位，避免跨线程写共享状态
                    pass

            threading.Thread(target=work, daemon=True).start()
        except Exception:
            traceback.print_exc()
            self._ai_not_ready("错误：发起请求失败。")

    def ask_ai_with_context(self):
        """用当前会话的上下文问 AI"""
        try:
            if not PI_OK:
                self._ai_not_ready("错误：pi_bridge 不可用（AI 模块加载失败），请检查依赖。")
                return
            if self.ai_busy:
                self._ai_not_ready("提示：上一次请求仍在进行，已重置，请重新发送。")
                return
            if not self.current:
                self._ai_not_ready("提示：请先选择会话，再用「用当前会话」提问。")
                return
            q = self.ai_input.toPlainText().strip() or "分析这个人的情况和我们的关系"
            self.ai_busy = True
            self.btn_ai_ctx.setEnabled(False)
            self.btn_ai.setEnabled(False)
            self.btn_ai.setText("思考中…")
            self.ai_view.setPlainText("AI 正在分析…")
            sess = dict(self.current)

            def work():
                try:
                    msgs = self.ds.messages(sess.get("wxid"), 60)
                    prof = profile_render.get_profile_text(str(sess.get("name", "")), msgs)
                    ctx = pi_bridge.build_context(messages=msgs, profile_text=prof)
                    out, err = pi_bridge.ask_with_context(q, ctx)
                    self.sig_ai_reply.emit(out or ("错误：" + str(err)))
                except Exception as e:
                    traceback.print_exc()
                    self.sig_ai_reply.emit("错误：" + str(e))

            threading.Thread(target=work, daemon=True).start()
        except Exception:
            traceback.print_exc()
            self._ai_not_ready("错误：发起请求失败。")

    def render_ai(self, txt):
        """AI 回复回填（主线程执行），务必恢复按钮与 busy 状态"""
        try:
            self.ai_view.setPlainText(txt)
            self.ai_busy = False
            self.btn_ai.setEnabled(True)
            self.btn_ai.setText("问 AI")
            self.btn_ai_ctx.setEnabled(True)
        except Exception:
            traceback.print_exc()


def main():
    sys.excepthook = lambda *a: traceback.print_exception(*a)
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    # 启动后立即后台初始化实时数据
    QTimer.singleShot(100, w.ds.init_async)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
