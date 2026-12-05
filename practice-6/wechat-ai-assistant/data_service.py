# -*- coding: utf-8 -*-
"""
数据服务层（线程安全 + 渐进式加载）
======================================
目标：界面秒开，数据后台补齐。

策略：
  1. 界面启动时立即用「轻量模式」渲染会话列表（只读 session.db，0.1s）
  2. 后台初始化 WeChatLive（5.4s，提取密钥并解密）
  3. 初始化完成后切换到「实时模式」，数据更完整

线程模型：
  · 所有数据读取都在 worker 线程
  · 所有 UI 更新都通过信号回到主线程
  · 绝不在 worker 线程碰 Qt 对象
"""
import os
import sqlite3
import threading
import time
import traceback

try:
    import config
    DECRYPT = config.DECRYPT_DIR
except Exception:
    DECRYPT = ""
SESSION_DB = os.path.join(DECRYPT, "session", "session.db")
CONTACT_DB = os.path.join(DECRYPT, "contact", "contact.db")

SKIP = {
    "brandsessionholder", "brandservicesessionholder", "favorite",
    "notification_messages", "notifymessage", "voipnotifymessage",
    "voipmsgsession", "medianote", "floatbottle", "fmessage",
    "@placeholder_foldgroup", "weixin", "qqmail", "tmessage",
    "newsapp", "weibo", "facebook", "qqfriend", "qqsync",
    "exmail_tool",
}


def fmt_time(ts, now=None):
    """微信风格时间"""
    if not ts:
        return ""
    now = now or time.time()
    d = time.localtime(ts)
    t = time.localtime(now)
    if (d.tm_year, d.tm_yday) == (t.tm_year, t.tm_yday):
        return time.strftime("%H:%M", d)
    if d.tm_year == t.tm_year:
        return time.strftime("%m-%d", d)
    return time.strftime("%Y-%m", d)


def _clean_summary(s):
    import re
    if not s:
        return ""
    s = str(s).strip()
    if s.startswith("<?xml") or s.startswith("<msg"):
        m = re.search(r"<title>(.*?)</title>", s, re.S)
        if m:
            t = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            return ("[分享]" + t) if t else ""
        m = re.search(r'\bdesc\s*=\s*"([^"]{1,40})"', s)
        if m:
            return "[表情]" + m.group(1)
        return "[消息]"
    s = s.replace("\n", " ")
    return s[:60] + ("…" if len(s) > 60 else "")


def load_name_map():
    """wxid -> 显示名"""
    m = {}
    if not os.path.exists(CONTACT_DB):
        return m
    try:
        con = sqlite3.connect("file:%s?mode=ro" % CONTACT_DB, uri=True, timeout=3)
    except Exception:
        return m
    try:
        for u, remark, nick in con.execute(
                "SELECT username, remark, nick_name FROM contact"):
            if not u:
                continue
            name = (remark or "").strip() or (nick or "").strip()
            if name:
                m[u] = name
    except Exception:
        pass
    finally:
        con.close()
    return m


def _fix_name(wxid, name, names_map):
    """确保名字不是 wxid 本身"""
    if name and name != wxid and not name.startswith("wxid_") and not name.endswith("@chatroom"):
        return name
    return names_map.get(wxid) or name or wxid


def quick_sessions(limit=300):
    """
    已废弃：原用于读 _decrypted 旧快照实现秒开。

    问题：旧快照可能滞后数小时，界面会先显示过期数据再跳变。
    现改为等真实数据，此函数保留但返回空列表。
    """
    return []


def quick_sessions_legacy(limit=300):
    """旧实现（读 _decrypted 快照），已不使用"""
    if not os.path.exists(SESSION_DB):
        return []
    names = load_name_map()
    try:
        con = sqlite3.connect("file:%s?mode=ro" % SESSION_DB, uri=True, timeout=3)
    except Exception:
        return []
    rows = []
    try:
        rows = con.execute(
            "SELECT username, unread_count, summary, last_timestamp, sort_timestamp "
            "FROM SessionTable WHERE username IS NOT NULL AND username != '' "
            "ORDER BY sort_timestamp DESC LIMIT ?", (limit,)).fetchall()
    except Exception:
        return []
    finally:
        con.close()

    out = []
    now = time.time()
    for u, unread, summary, last_ts, sort_ts in rows:
        u = (u or "").strip()
        if not u or u in SKIP or "sessionholder" in u:
            continue
        # 过滤公众号（只处理私聊和群聊）
        if u.startswith("gh_") or "@openim" in u or "@kefu" in u:
            continue
        is_group = u.endswith("@chatroom")
        name = names.get(u) or (("群聊" + u.split("@")[0][-6:]) if is_group else u)
        ts = sort_ts or last_ts or 0
        out.append({
            "wxid": u,
            "name": name,
            "summary": _clean_summary(summary),
            "unread": int(unread or 0),
            "ts": int(ts),
            "is_group": is_group,
            "time_text": fmt_time(ts, now),
        })
    return out


class DataService:
    """数据服务：管理实时模块的生命周期"""

    def __init__(self, on_ready=None):
        self.live = None
        self.ready = False
        self.error = None
        self._lock = threading.Lock()
        self._on_ready = on_ready

    def init_async(self):
        """后台初始化实时模块"""
        def work():
            try:
                from wechat_live import WeChatLive
                live = WeChatLive()
                with self._lock:
                    self.live = live
                    self.ready = True
                if self._on_ready:
                    self._on_ready()
            except Exception as e:
                with self._lock:
                    self.error = str(e)
                traceback.print_exc()

        threading.Thread(target=work, daemon=True).start()

    def sessions(self, limit=300):
        with self._lock:
            live = self.live
        if live is not None:
            try:
                ss = live.sessions(limit)
                if ss:
                    now = time.time()
                    names = load_name_map()
                    fixed = 0
                    for s in ss:
                        s["time_text"] = fmt_time(s.get("ts"), now)
                        old = s.get("name")
                        new = _fix_name(s.get("wxid"), old, names)
                        if new != old:
                            s["name"] = new
                            fixed += 1
                    if fixed:
                        print("[data] 修复了 %d 个会话名称" % fixed)
                    # 统一按时间倒序
                    ss.sort(key=lambda x: -(x.get("ts") or 0))
                    return ss
            except Exception:
                traceback.print_exc()
        return quick_sessions(limit)

    def messages(self, wxid, limit=60):
        with self._lock:
            live = self.live
        if live is not None:
            try:
                return live.messages(wxid, limit)
            except Exception:
                traceback.print_exc()
        # 无实时模块时无可用数据源
        return []

    def refresh(self):
        with self._lock:
            live = self.live
        if live is not None:
            try:
                live.refresh()
            except Exception:
                traceback.print_exc()
