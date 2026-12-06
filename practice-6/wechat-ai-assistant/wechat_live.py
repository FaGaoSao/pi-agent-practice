# -*- coding: utf-8 -*-
"""
wechat_live.py — 微信 4.2.x 实时读取器（只读，不修改原始库）
================================================================
解决："微信收到消息但程序看不到"

原理（已实测验证）:
  1. 微信 4.x 的 db_storage/*.db 是 SQLCipher4 加密（每库不同 salt）
  2. 原始 32 字节 key 可从 Weixin.exe 内存的 Config.Cipher 结构提取
  3. 解密：AES-256-CBC，key 直接使用（**不再做 PBKDF2**）
     页布局 page_size=4096, reserve=80:
       第1页: [0:16]=salt(密文) [16:4016]=密文body [4016:4032]=IV [4032:4096]=HMAC
       其余页: [0:4016]=密文body   [4016:4032]=IV [4032:4096]=HMAC
     明文第1页需要把 [0:16] 换成 b"SQLite format 3\\x00"
  4. 微信 checkpoint 频繁，**主库文件本身已是准实时**（实测延迟 10~90 秒）
  5. session.db 解密仅 ~0.03s，message_3.db ~0.09s → 可做成秒级轮询

性能策略（按需解密 / lazy decrypt）:
  - 启动只解 session.db（会话列表用），其它库首次访问时才解，见 _ensure()
  - key 提取(extract_keys)必须遍历所有库拿 salt，实测 4.5~5.8s，是启动耗时大头；
    结果按 {库: mtime,size} 指纹落盘缓存，指纹不变时启动走缓存(~0ms)
  - 缓存失效 / 去过期时间时，后台线程提 key，界面先用上次的解密结果；
    提 key 超时(KEY_TIMEOUT)则降级为无 key 模式，绝不卡死启动

用法:
  from wechat_live import WeChatLive
  wx = WeChatLive()          # 找 PID / 提 key / 只解 session.db
  wx.refresh()               # 刷新缓存(增量，只刷已解过的库)
  sessions = wx.sessions()   # 实时会话列表
  msgs = wx.messages("wxid_xxx22", limit=50)   # 首次调用才解 message_3.db

  其它模式:
  WeChatLive(no_key=True)            # 完全不提 key，只复用上次解密结果（最快）
  WeChatLive(async_key=True)         # 初始化不等 key，后台补
  WeChatLive(key_ttl=3600)           # key 缓存 1 小时后强制重提

单独运行:
  python wechat_live.py            # 打印实时会话列表
  python wechat_live.py --watch    # 每秒刷新
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time

PAGE = 4096
RESERVE = 80
MAGIC = b"SQLite format 3\x00"


def find_db_storage():
    """
    自动探测微信的 db_storage 目录。

    微信 4.x 的路径形如：
      <盘符>:\\Users\\<用户名>\\xwechat_files\\wxid_xxx_xxxx\\db_storage
    或：
      <盘符>:\\Users\\<用户名>\\Documents\\xwechat_files\\wxid_xxx_xxxx\\db_storage

    探测顺序：
      1. 环境变量 WECHAT_DB_DIR
      2. 常见盘符下的 xwechat_files
      3. 配置文件
    """
    # 1. 环境变量优先
    env = os.environ.get("WECHAT_DB_DIR")
    if env and os.path.isdir(env):
        return env

    # 2. 配置
    try:
        import config
        if config.WECHAT_DB_DIR and os.path.isdir(config.WECHAT_DB_DIR):
            return config.WECHAT_DB_DIR
    except Exception:
        pass

    # 3. 扫描常见位置
    # 注意：USERNAME 是显示名（可能是中文），USERPROFILE 才是真实目录名
    home = os.path.expanduser("~")
    profile_name = os.path.basename(home) if home else ""

    roots = []
    for drive in ("C:", "D:", "E:", "F:"):
        base = os.path.join(drive + os.sep, "Users")
        if not os.path.isdir(base):
            continue
        # 优先用当前用户目录名，其次遍历所有用户（兼容数据放在别的账号下）
        if profile_name and os.path.isdir(os.path.join(base, profile_name, "xwechat_files")):
            roots.append(os.path.join(base, profile_name, "xwechat_files"))
            roots.append(os.path.join(base, profile_name, "Documents", "xwechat_files"))
        try:
            for u in os.listdir(base):
                udir = os.path.join(base, u)
                if u in ("Public", "Default", "All Users", "Default User"):
                    continue
                for sub in ("xwechat_files", os.path.join("Documents", "xwechat_files")):
                    p = os.path.join(udir, sub)
                    if os.path.isdir(p) and p not in roots:
                        roots.append(p)
        except Exception:
            pass

    roots.append(os.path.join(home, "xwechat_files"))
    roots.append(os.path.join(home, "Documents", "xwechat_files"))

    for root in roots:
        if not os.path.isdir(root):
            continue
        # root 下面是 wxid_xxx_xxxx 这样的账号目录
        try:
            for acc in os.listdir(root):
                if not acc.startswith("wxid_"):
                    continue
                dbs = os.path.join(root, acc, "db_storage")
                if os.path.isdir(dbs):
                    return dbs
        except Exception:
            continue

    return ""


def detect_my_wxid(db_dir=None):
    """
    自动探测当前登录账号的 wxid。

    方法：db_storage 目录名形如 wxid_xxx_xxxx，取第一个下划线前的部分。
    若失败，回退到配置。
    """
    db_dir = db_dir or find_db_storage()
    if db_dir:
        # 路径：...\xwechat_files\wxid_fukztytakiaq22_f7f3\db_storage
        acc = os.path.basename(os.path.dirname(db_dir))
        if acc.startswith("wxid_"):
            # 微信账号目录形如 wxid_xxx_xxxx，末段为 4 位
            # 只在末段是纯十六进制/数字时才剥离，避免误截断
            m = re.match(r"^(wxid_[A-Za-z0-9]+)_([0-9a-fA-F]{4})$", acc)
            if m:
                return m.group(1)
            return acc

    try:
        import config
        if config.MY_WXID:
            return config.MY_WXID
    except Exception:
        pass
    return ""


DEFAULT_DB_DIR = find_db_storage()
MY_WXID = detect_my_wxid(DEFAULT_DB_DIR)

# 需要实时刷新的库（按重要性排序）
LIVE_DBS = [
    r"session\session.db",
    r"message\message_3.db",
]


def list_message_shards(db_dir=None):
    """
    列出所有 message 分片（message_N.db）。

    微信把消息分散在多个分片库中，不同会话落在不同分片，
    只读某一个分片会漏掉部分会话的消息。
    """
    d = db_dir or DEFAULT_DB_DIR
    if not d:
        return [r"message\message_3.db"]
    mdir = os.path.join(d, "message")
    if not os.path.isdir(mdir):
        return [r"message\message_3.db"]
    shards = []
    for f in sorted(os.listdir(mdir)):
        if re.match(r"^message_\d+\.db$", f):
            shards.append(os.path.join("message", f))
    return shards or [r"message\message_3.db"]
# 全量库（按需解密）
ALL_EXTRA = [r"contact\contact.db", r"message\message_fts.db"]

# key 提取子进程超时（秒）。实测 4.5~5.8s；超时直接降级，绝不让界面卡死。
KEY_TIMEOUT = 30

SKIP_USERNAMES = {
    "brandsessionholder", "brandservicesessionholder", "favorite",
    "notification_messages", "notifymessage", "voipnotifymessage",
    "voipmsgsession", "medianote", "floatbottle", "fmessage",
    "@placeholder_foldgroup", "weixin", "qqmail", "tmessage",
    "newsapp", "weibo", "facebook", "qqfriend", "qqsync",
    "exmail_tool", "filehelper_typing",
}


# ---------------------------------------------------------------- key 提取
def _find_weixin_pid():
    """找主 Weixin.exe（工作集最大的那个，通常是主进程）"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="mbcs", errors="ignore")
    except Exception:
        return None
    pids = []
    for line in out.stdout.splitlines():
        p = [x.strip('"') for x in line.split('","')]
        if len(p) >= 5 and p[0].lower() == "weixin.exe":
            try:
                pids.append((int(p[1]), int(p[4].replace(",", "").replace(" K", "").strip() or 0)))
            except ValueError:
                pass
    if not pids:
        return None
    pids.sort(key=lambda x: -x[1])
    return pids[0][0]


def _find_key_tool():
    """
    自动查找 wcdb_key_tool_windows.py

    查找顺序：
      1. 环境变量 WXAI_KEY_TOOL
      2. 项目目录及上级
      3. 桌面「程序」目录（常见的手动放置位置）
      4. 用户主目录
    """
    env = os.environ.get("WXAI_KEY_TOOL")
    if env and os.path.exists(env):
        return env

    cands = []

    # PyInstaller 打包后资源解压到 sys._MEIPASS
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(os.path.join(meipass, "wcdb_key_tool_windows.py"))
        cands.append(os.path.join(meipass, "tools", "wcdb-key-tool", "wcdb_key_tool_windows.py"))
    # 可执行文件同级目录
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        cands.append(os.path.join(exe_dir, "wcdb_key_tool_windows.py"))
        cands.append(os.path.join(exe_dir, "tools", "wcdb-key-tool", "wcdb_key_tool_windows.py"))
        cands.append(os.path.join(exe_dir, "_internal", "wcdb_key_tool_windows.py"))

    # 项目目录逐级向上
    d = os.path.dirname(os.path.abspath(__file__))
    for _ in range(6):
        if not d or d == os.path.dirname(d):
            break
        cands.append(os.path.join(d, "wcdb-key-tool", "wcdb_key_tool_windows.py"))
        cands.append(os.path.join(d, "tools", "wcdb-key-tool", "wcdb_key_tool_windows.py"))
        cands.append(os.path.join(d, "wcdb_key_tool_windows.py"))
        d = os.path.dirname(d)

    # 桌面常见位置
    home = os.path.expanduser("~")
    for base in (home, os.path.join(home, "Desktop"), os.path.join(home, "桌面"),
                 os.path.join(home, "Documents")):
        if not os.path.isdir(base):
            continue
        cands.append(os.path.join(base, "wcdb-key-tool", "wcdb_key_tool_windows.py"))
        # 桌面下的「程序」目录
        try:
            for sub in os.listdir(base):
                p = os.path.join(base, sub, "wcdb-key-tool", "wcdb_key_tool_windows.py")
                cands.append(p)
        except Exception:
            pass

    for c in cands:
        if c and os.path.exists(c):
            return c
    return ""


def _python_exe():
    """
    返回可用于运行 Python 脚本的解释器路径。

    打包成 exe 后 sys.executable 指向 exe 本身，
    直接用它去跑 .py 脚本会导致「程序调用自己」无限递归，
    因此必须找到真正的 Python 解释器。
    """
    if not getattr(sys, "frozen", False):
        return sys.executable

    # 打包环境：优先用环境变量指定
    env_py = os.environ.get("WXAI_PYTHON")
    if env_py and os.path.exists(env_py):
        return env_py

    # 常见安装位置
    cands = [
        r"C:\Python311\python.exe",
        r"C:\Python312\python.exe",
        r"C:\Python310\python.exe",
    ]
    # PATH 里的 python
    for p in os.environ.get("PATH", "").split(os.pathsep):
        for nm in ("python.exe", "python3.exe"):
            cands.append(os.path.join(p, nm))

    for c in cands:
        if c and os.path.exists(c) and os.path.basename(c).lower() != "wechataiassistant.exe":
            # 排除指向自己的情况
            try:
                if os.path.samefile(c, sys.executable):
                    continue
            except Exception:
                pass
            return c

    raise RuntimeError(
        "找不到 Python 解释器。打包后运行需要本机安装 Python 3.11，"
        "或设置环境变量 WXAI_PYTHON 指向 python.exe")


def extract_keys(db_dir=DEFAULT_DB_DIR, tool_path=None, timeout=None):
    """
    调用 wcdb-key-tool 提取所有库的 key（实测 4.5~5.8s，28/29 命中）。
    返回 {rel_path: {"enc_key": hex, "salt": hex}}

    timeout: 可选，子进程超时秒数。超时/失败返回 {}（由调用方决定是否回退），
             不再直接抛异常，便于调用方先走缓存、再降级到无 key 模式。
    """
    if tool_path is None:
        tool_path = _find_key_tool()
    if not tool_path or not os.path.exists(tool_path):
        raise RuntimeError(
            "找不到 key 提取工具 wcdb_key_tool_windows.py。\n"
            "请设置环境变量 WXAI_KEY_TOOL 指向该文件。")
    out_json = os.path.join(tempfile.gettempdir(), "_wx_keys_%d.json" % os.getpid())
    try:
        os.remove(out_json)
    except Exception:
        pass
    try:
        r = subprocess.run([_python_exe(), tool_path, "extract", "--db-dir", db_dir,
                            "--output", out_json],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="ignore", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {}
    if not os.path.exists(out_json):
        raise RuntimeError("key 提取失败:\n%s\n%s" % (r.stdout[-2000:], r.stderr[-2000:]))
    with open(out_json, encoding="utf-8") as f:
        keys = json.load(f)
    try:
        os.remove(out_json)
    except Exception:
        pass
    return keys


# ------------------------------------------------------------- key 持久化缓存
# 说明：微信 4.x 的 enc_key 由 Config.Cipher 派生，**跨重启保持不变**；
# 但 key 提取必须遍历所有库拿 salt + 扫描 Weixin.exe 内存，实测 4.5~5.8s，
# 是初始化耗时的大头（解密所有库只要 ~0.2s）。因此把提取结果落盘缓存，
# 用 {源库相对路径: (mtime, size)} 作为指纹：库被删/换账号/微信重置时指纹
# 变化，缓存自动失效并重新提取。
KEY_CACHE_VERSION = 1
KEY_CACHE_TTL = None    # None = 指纹不变就一直用；设成秒数可强制周期性重提


def _keys_cache_path(db_dir):
    h = hashlib.md5(os.path.abspath(db_dir).encode("utf-8", "ignore")).hexdigest()[:12]
    return os.path.join(tempfile.gettempdir(), "_wx_keys_cache_%s.json" % h)


def _db_fingerprint(db_dir, max_files=400):
    """给 db_storage 目录做一个轻量指纹：所有 .db 的 (rel, mtime, size)。"""
    items = []
    try:
        for root, _dirs, files in os.walk(db_dir):
            for name in files:
                if not name.endswith(".db"):
                    continue
                p = os.path.join(root, name)
                try:
                    st = os.stat(p)
                except Exception:
                    continue
                items.append([os.path.relpath(p, db_dir), round(st.st_mtime, 3), st.st_size])
    except Exception:
        return None
    items.sort()
    if len(items) > max_files:
        return None                     # 库太多就不做指纹（避免遍历开销）
    h = hashlib.md5(json.dumps(items, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"hash": h, "dbs": {it[0]: {"mtime": it[1], "size": it[2]} for it in items}}


def load_key_cache(db_dir=DEFAULT_DB_DIR, ttl=KEY_CACHE_TTL):
    """读缓存的 key。指纹不一致（或超过 ttl）返回 None。"""
    path = _keys_cache_path(db_dir)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        if obj.get("version") != KEY_CACHE_VERSION:
            return None
        if not obj.get("keys"):
            return None
        if ttl is not None and (time.time() - float(obj.get("ts") or 0)) > ttl:
            return None
        cur = _db_fingerprint(db_dir)
        if cur is None or cur["hash"] != (obj.get("fingerprint") or {}).get("hash"):
            return None
        return obj["keys"]
    except Exception:
        return None


def save_key_cache(keys, db_dir=DEFAULT_DB_DIR):
    """把提取到的 key 落盘缓存（失败忽略，缓存只是优化）。"""
    fp = _db_fingerprint(db_dir)
    if fp is None or not keys:
        return False
    obj = {"version": KEY_CACHE_VERSION, "ts": time.time(),
           "db_dir": os.path.abspath(db_dir), "fingerprint": fp, "keys": keys}
    path = _keys_cache_path(db_dir)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)            # 原子写，多进程并发安全
        return True
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False


# ------------------------------------------------------------ SQLCipher 解密
def _aes_cipher():
    """返回 (Cipher, AES, CBC)。每次调用都 import，避免模块级硬依赖 cryptography。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    return Cipher, algorithms.AES, modes.CBC


def decrypt_page(raw_key, buf, pgno, _cp=None):
    """解单页。raw_key 直接作 AES 密钥（微信 4.2.x 实测）。

    _cp: 可选 (Cipher, AES, CBC) 三元组，批量解密时复用，省掉每页重复 import。
    """
    Cipher, AES, CBC = _cp or _aes_cipher()
    iv = buf[PAGE - RESERVE:PAGE - RESERVE + 16]
    body = buf[16:PAGE - RESERVE] if pgno == 1 else buf[:PAGE - RESERVE]
    d = Cipher(AES(raw_key), CBC(iv)).decryptor()
    pt = d.update(body) + d.finalize()
    if pgno == 1:
        pt = MAGIC + pt
    return pt + b"\x00" * RESERVE


def decrypt_db(db_path, raw_key, out_path, wal_path=None):
    """
    解密主库。

    实测结论：**不要回放 WAL**。
    微信 checkpoint 非常频繁且会在写入过程中反复覆盖 WAL；
    主库文件本身始终是一致快照（PRAGMA integrity_check = ok，且数据已是最新，
    延迟通常 < 60 秒）。强行把 WAL 帧叠到主库上会错过 checkpoint 边界，
    导致 "database disk image is malformed"。wal_path 参数仅为向后兼容保留。
    """
    size = os.path.getsize(db_path)
    npages = size // PAGE
    out = bytearray(npages * PAGE)
    cp = _aes_cipher()                  # 一次性 import，别每页都 import
    with open(db_path, "rb") as f:
        for pg in range(1, npages + 1):
            buf = f.read(PAGE)
            if len(buf) < PAGE:
                break
            out[(pg - 1) * PAGE:pg * PAGE] = decrypt_page(raw_key, buf, pg, cp)

    with open(out_path, "wb") as f:
        f.write(bytes(out))
    return npages, 0


# --------------------------------------------------------------- 主接口
class WeChatLive:
    def __init__(self, db_dir=DEFAULT_DB_DIR, work_dir=None, keys_file=None,
                 auto_key=True, verbose=False, prefetch=True, no_key=False,
                 keys_timeout=KEY_TIMEOUT, key_ttl=KEY_CACHE_TTL, async_key=False):
        """
        参数:
          prefetch     是否在初始化时预解密 session.db（会话列表用）。默认 True。
          no_key       True = 完全不提 key，直接复用上次解密结果（最快，~0ms）。
          keys_timeout key 提取子进程超时（秒），超时则降级为无 key 模式。
          key_ttl      key 缓存有效期（None=指纹不变就一直用）。
          async_key    初始化时不提 key（完全非阻塞）；首次使用未缓存的库时再提。
        """
        self.db_dir = db_dir
        self.verbose = verbose
        self.work_dir = work_dir or os.path.join(tempfile.gettempdir(), "_wx_live")
        os.makedirs(self.work_dir, exist_ok=True)
        self.keys = None
        self._dec = {}          # rel -> 解密后的本地路径
        self._mtime = {}        # rel -> 已处理的源 mtime
        self._db = {}           # rel -> sqlite3.Connection
        self._name_cache_v = [None, {}]   # [contact.db mtime, {wxid: name}]
        self._n2i_cache_v = [None, {}]    # [message_3.db mtime, {rowid: user_name}]
        self._db_lock = __import__('threading').RLock()   # 线程安全：_ensure/_conn 一律走它

        # ---- 1. 取 key（可用 key）------------------------------------
        # 顺序：显式 keys_file > 磁盘缓存(指纹一致) > 调工具提取(4.5~5.8s) > 无 key 降级
        self.key_source = "none"
        self._keys_ready = False
        if keys_file and os.path.exists(keys_file):
            try:
                with open(keys_file, encoding="utf-8") as f:
                    self.keys = json.load(f)
                self.key_source = "file"
            except Exception:
                self.keys = None
        if self.keys is None and not no_key and auto_key:
            cached = load_key_cache(db_dir, key_ttl)
            if cached:
                self.keys = cached
                self.key_source = "cache"
        if self.keys is not None:
            self._keys_ready = True
        elif no_key or not auto_key:
            self._keys_ready = True     # 明确不让提 key：保持无 key 状态，直接用已有解密结果
        elif async_key:
            self._keys_ready = False    # 留到首次真正需要时再提
        else:
            self._extract_keys(keys_timeout)
        self._lazy_key_on_demand = bool(async_key and not self._keys_ready)

        # ---- 2. 预解密：只解 session.db ---------------------------------
        # message_3.db / contact.db 等一律等到首次访问才解（惰性解密，见 _ensure）
        self._lazy_lock = __import__('threading').Lock()
        if prefetch and self._keys_ready:
            self._prefetch(LIVE_DBS[0])

    # --- 内部 ---
    def _log(self, *a):
        if self.verbose:
            print("[wx_live]", *a)

    def _extract_keys(self, timeout=KEY_TIMEOUT):
        """调工具提 key 并落盘缓存；失败/超时降级为无 key（下次启动重试）。"""
        t0 = time.time()
        try:
            keys = extract_keys(self.db_dir, timeout=timeout) or {}
            self.keys = keys or None
            self.key_source = "extract" if keys else "none"
            if keys:
                save_key_cache(keys, self.db_dir)
            self._log("extract_keys %.2fs, %d keys, source=%s" % (
                time.time() - t0, len(keys), self.key_source))
        except Exception as e:
            self.keys = self.keys or None
            self.key_source = "none"
            self._log("extract_keys failed in %.2fs: %s" % (time.time() - t0, e))
        self._keys_ready = True
        return self.keys

    def _need_keys(self):
        """惰性提取 key（async_key / no_key 模式下首次用到库时调用）。"""
        if self._keys_ready:
            return self.keys
        with self._lazy_lock:
            if not self._keys_ready:
                self._extract_keys(KEY_TIMEOUT)
        return self.keys

    def _may_lazy_key(self):
        """是否允许在首次访问时惰性提 key（只有 async_key 模式会走到这里）。"""
        return getattr(self, "_lazy_key_on_demand", False)

    def _prefetch(self, rel):
        """启动时预解密单个库（异常不影响启动）。"""
        t0 = time.time()
        try:
            p = self._ensure(rel, force=True)
        except Exception as e:
            self._log("prefetch %s failed: %s" % (rel, e))
            p = None
        self._log("prefetch %s -> %s (%.3fs)" % (rel, bool(p), time.time() - t0))
        return p

    def _find_key(self, rel):
        if not self._keys_ready and self._may_lazy_key():
            self._need_keys()
        if not self.keys:
            return None
        if rel in self.keys:
            return self.keys[rel]
        base = os.path.basename(rel).lower()
        for k, v in self.keys.items():
            if os.path.basename(k).lower() == base:
                return v
        return None

    def _ensure(self, rel, force=False):
        """解密(或增量重解)某库，返回本地 sqlite 路径（线程安全 + 缓存）"""
        with self._db_lock:
            info = self._find_key(rel)
            if not info:
                self._log("no key for", rel)
                return None
            src = os.path.join(self.db_dir, rel)
            if not os.path.exists(src):
                return None
            wal_src = src + "-wal"
            src_mtime = os.path.getmtime(src)
            stamp = src_mtime
            local = os.path.join(self.work_dir, rel.replace("\\", "_"))
            if not force and self._mtime.get(rel) == stamp and os.path.exists(local):
                return local

            # 关闭旧连接（解密前必须先关，否则 Windows 上文件被占用）
            con = self._db.pop(rel, None)
            if con:
                try:
                    con.close()
                except Exception:
                    pass
            try:
                for suf in ("-wal", "-shm"):
                    if os.path.exists(local + suf):
                        os.remove(local + suf)
            except Exception:
                pass

            tmp_src = local + ".src"
            shutil.copy2(src, tmp_src)
            try:
                raw = bytes.fromhex(info["enc_key"])
                npages, applied = decrypt_db(tmp_src, raw, local, None)
            finally:
                try:
                    os.remove(tmp_src)
                except Exception:
                    pass
            self._mtime[rel] = stamp
            self._dec[rel] = local
            self._log("decrypted %s pages=%d src_mtime=%s" % (
                rel, npages, time.strftime("%H:%M:%S", time.localtime(src_mtime))))
            return local

    def _conn(self, rel):
        """打开只读连接。每次新建，避免多线程复用同一连接导致读到空结果。"""
        p = self._ensure(rel)
        if not p:
            return None
        try:
            uri = "file:%s?mode=ro" % p.replace("\\", "/").replace("?", "%3f").replace("#", "%23")
            con = sqlite3.connect(uri, uri=True, timeout=5)
            con.text_factory = lambda b: b.decode("utf-8", "ignore")
            return con
        except Exception as e:
            self._log("open err", rel, e)
            return None

    # --- 公开 API ---
    def preload(self, *rels):
        """后台预热指定库（不阻塞界面）。默认预热 message_3.db。"""
        rels = rels or LIVE_DBS
        with self._db_lock:
            todo = [r for r in rels if self._mtime.get(r) is None]
        if not todo:
            return self

        def work():
            for rel in todo:
                try:
                    self._ensure(rel)
                except Exception as e:
                    self._log("preload %s failed: %s" % (rel, e))

        import threading as _t
        _t.Thread(target=work, daemon=True, name="wx-preload").start()
        return self

    def refresh(self):
        """强制刷新实时库（检测 mtime 变化才重解）。

        **只刷新已经解密过的库**：还没用到的库保持未解密状态，
        等真正被访问时再解（否则每次刷新的第一次都会白解 message_3.db 21MB）。
        """
        with self._db_lock:
            todo = [rel for rel in LIVE_DBS if rel in self._mtime]
        for rel in todo:
            self._ensure(rel)
        return self

    def sessions(self, limit=200, include_system=False):
        """实时会话列表，按最新消息倒序（线程安全）"""
        with self._db_lock:
            return self._sessions(limit, include_system)

    def _sessions(self, limit=200, include_system=False):
        con = self._conn(r"session\session.db")
        if con is None:
            return []
        try:
            return self._sessions_impl(con, limit, include_system)
        finally:
            try:
                con.close()
            except Exception:
                pass

    def _sessions_impl(self, con, limit=200, include_system=False):
        try:
            rows = con.execute(
                "SELECT username, unread_count, summary, last_timestamp, sort_timestamp "
                "FROM SessionTable WHERE username IS NOT NULL AND username != '' "
                "ORDER BY sort_timestamp DESC LIMIT ?", (limit,)).fetchall()
        except Exception as e:
            self._log("sessions err", e)
            return []
        names = self._name_map()
        out = []
        now = time.time()
        for u, un, summ, lt, st in rows:
            u = (u or "").strip()
            if not u:
                continue
            if not include_system and (u in SKIP_USERNAMES or "sessionholder" in u):
                continue
            if u.startswith("@") and "chatroom" not in u:
                continue
            # 只保留私聊和群聊，过滤公众号/服务号/企业号
            if u.startswith("gh_") or "@openim" in u or "@kefu" in u:
                continue
            is_group = u.endswith("@chatroom")
            out.append({
                "wxid": u,
                "name": names.get(u) or (("群聊" + u.split("@")[0][-6:]) if is_group else u),
                "summary": _clean_summary(summ),
                "unread": int(un or 0),
                "ts": int(st or lt or 0),
                "is_group": is_group,
                "age": now - (st or lt or 0),
            })
        return out

    def _name_map(self):
        """联系人 wxid -> 昵称/备注。按 contact.db 的 mtime 缓存，避免每次会话列表都重扫 1600 页。"""
        rel = r"contact\contact.db"
        info = self._find_key(rel)
        src = os.path.join(self.db_dir, rel)
        stamp = None
        if info and os.path.exists(src):
            try:
                stamp = os.path.getmtime(src)
            except Exception:
                stamp = None
        if stamp is not None and self._name_cache_v[0] == stamp:
            return self._name_cache_v[1]
        con = self._conn(rel)
        m = {}
        if con is None:
            return m
        try:
            m = self._name_map_impl(con)
        finally:
            try:
                con.close()
            except Exception:
                pass
        if stamp is not None:
            self._name_cache_v = [stamp, m]
        return m

    def _name_map_impl(self, con):
        m = {}
        try:
            for u, remark, nick in con.execute(
                    "SELECT username, remark, nick_name FROM contact"):
                if not u:
                    continue
                n = (remark or "").strip() or (nick or "").strip()
                if n:
                    m[u] = n
        except Exception:
            pass
        return m

    def messages(self, wxid, limit=60):
        """读某会话的消息。返回 [{who, text, ts}]（线程安全）"""
        with self._db_lock:
            return self._messages(wxid, limit)

    def _messages(self, wxid, limit=60):
        """
        读取某会话的消息。

        注意：同一个会话的 Msg_<md5(wxid)> 表可能同时存在于**多个分片库**中
        （微信迁移/扩容导致），各分片保存的是不同时间段的切片。
        因此必须合并所有分片后按时间取最新，只取第一个分片会漏掉最新消息。
        """
        all_rows = []
        seen = set()
        for rel in list_message_shards(self.db_dir):
            con = self._conn(rel)
            if con is None:
                continue
            try:
                rows = self._messages_impl(con, wxid, limit)
            except Exception:
                rows = []
            finally:
                try:
                    con.close()
                except Exception:
                    pass
            for r in rows or []:
                key = (r.get("ts"), r.get("text", "")[:40], r.get("who"))
                if key in seen:
                    continue
                seen.add(key)
                all_rows.append(r)

        if not all_rows:
            return []
        all_rows.sort(key=lambda x: x.get("ts") or 0)
        return all_rows[-limit:]

    def _messages_impl(self, con, wxid, limit=60):
        # 会话 -> 表名：Msg_<md5(wxid)>
        h = hashlib.md5(wxid.encode("utf-8")).hexdigest()
        tbl = "Msg_" + h
        try:
            has = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone()
        except Exception:
            has = None
        if not has:
            return []
        id2name = self._name2id(con)
        ME = MY_WXID
        try:
            rows = con.execute(
                "SELECT create_time, real_sender_id, local_type, message_content, server_id "
                "FROM %s ORDER BY create_time DESC LIMIT ?" % tbl, (limit * 3,)).fetchall()
        except Exception:
            return []
        # 只保留文字/图片/引用类，再在 Python 侧裁剪
        out = []
        for ct, sid, lt, mc, srv in rows:
            if lt not in (1, 3, 49):
                continue
            txt = _to_text(mc)
            who_name = id2name.get(sid, "")
            out.append({
                "who": "我" if (sid == 1 or who_name == ME) else "对方",
                "sender": who_name,
                "text": _clean(txt),
                "ts": ct,
            })
        out.sort(key=lambda x: x["ts"])
        return out[-limit:]

    def _name2id(self, con):
        """Name2Id 映射缓存：message_3.db 的 mtime 不变就复用（否则每次查消息都扫整张表）。"""
        stamp = self._mtime.get(r"message\message_3.db")
        if stamp is not None and self._n2i_cache_v[0] == stamp and self._n2i_cache_v[1]:
            return self._n2i_cache_v[1]
        id2name = {}
        try:
            for rid, n in con.execute("SELECT rowid, user_name FROM Name2Id"):
                id2name[rid] = n
        except Exception:
            return id2name
        if stamp is not None:
            self._n2i_cache_v = [stamp, id2name]
        return id2name


# ---------------------------------------------------------------- 工具
_ZSTD = None
try:
    import zstandard as _zstd
    _ZSTD = _zstd.ZstdDecompressor()
except Exception:
    pass


def _to_text(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    b = bytes(v)
    if _ZSTD and len(b) > 4 and b[:4] == b"\x28\xb5\x2f\xfd":
        try:
            return _ZSTD.decompress(b, max_output_size=8 * 1024 * 1024).decode("utf-8", "ignore")
        except Exception:
            pass
    return b.decode("utf-8", "ignore")


def _clean(t):
    if not t:
        return ""
    s = t.strip()
    # 群聊消息带 "wxid_xxx:\n正文" 前缀，先剥掉
    import re
    m = re.match(r'^(wxid_[A-Za-z0-9_\-]+|[0-9]+@chatroom):\n(.*)$', s, re.S)
    if m:
        tail = m.group(2).strip()
        if not tail.startswith("<"):
            return tail.replace("\n", " ")[:400]
        s = tail
    if not s.startswith("<"):
        return s.replace("\n", " ")[:400]
    if s.startswith("<?xml") or s.startswith("<msg"):
        import re
        if "<img" in s:
            m = re.search(r'\blength\s*=\s*"(\d+)"', s)
            return "[图片]" + ((" %sKB" % round(int(m.group(1)) / 1024)) if m else "")
        if "<emoji" in s or "emoticonmd5" in s:
            return "[表情]"
        if "<voicemsg" in s:
            return "[语音]"
        if "<videomsg" in s:
            return "[视频]"
        m = re.search(r"<title>(.*?)</title>", s, re.S)
        if m:
            inner = re.sub(r"<[^>]+>", "", m.group(1)).strip()
            return ("[分享] " + inner) if inner else "[链接]"
        m = re.search(r'\bdesc\s*=\s*"([^"]{1,40})"', s)
        return ("[表情] " + m.group(1)) if m else "[消息]"
    s = s.replace("\n", " ")
    return s[:400]


def _clean_summary(s):
    if not s:
        return ""
    s = str(s).strip()
    if s.startswith("<?xml") or s.startswith("<msg"):
        import re
        m = re.search(r"<title>(.*?)</title>", s, re.S)
        if m:
            return "[分享]" + re.sub(r"<[^>]+>", "", m.group(1)).strip()
        return "[消息]"
    return s.replace("\n", " ")[:60]


# ---------------------------------------------------------------- CLI
if __name__ == "__main__":
    watch = "--watch" in sys.argv
    t0 = time.time()
    wx = WeChatLive(verbose=True)
    print("初始化(提 key + 只解 session.db) 耗时 %.2fs, key 来源=%s" % (
        time.time() - t0, wx.key_source))
    while True:
        wx.refresh()
        ss = wx.sessions(30)
        print("\n=== %s  实时会话 %d 个 ===" % (
            time.strftime("%H:%M:%S"), len(ss)))
        for s in ss[:15]:
            tag = "[群]" if s["is_group"] else "[私]"
            print("  %s %-16s %s  前%.0fs  unread=%-3d %s" % (
                tag, s["name"][:16], time.strftime("%m-%d %H:%M", time.localtime(s["ts"])),
                s["age"], s["unread"], s["summary"][:34]))
        if ss:
            t1 = time.time()
            ms = wx.messages(ss[0]["wxid"], 10)
            print("  (首个会话 %d 条消息, 含首次解密 message_3.db: %.2fs)" % (
                len(ms), time.time() - t1))
        if not watch:
            break
        time.sleep(1)
