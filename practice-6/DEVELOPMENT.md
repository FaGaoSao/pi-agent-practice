# 开发记录（团队内部）

> 本文档记录**开发过程中的实现细节**，供接手的人快速上手。
> 需求层面的内容（要做什么、验收标准）见 [README.md](README.md)。

---

## 1. 分工与文件边界

分工按**功能需求编号**划分（见 README 3.4），每个人负责自己的需求条目对应的代码文件。

| 成员 | 负责需求 | 负责文件 | 状态 |
| --- | --- | --- | --- |
| A 数据/界面 | FR-01~05 | `app_v2.py`、`data_service.py`、`wechat_live.py`、`config.py` | ✅ 完成 |
| B 判别 | FR-06~08 | `judge.py`、`app_v2.py` 的 `do_send` / `show_result` 段 | ✅ 完成 |
| C 画像 | FR-09 | `profile_render.py` | ✅ 完成（选做项未做） |
| D Pi/发送 | FR-10~13 | `pi_bridge.py`、`safe_send.py`、`send_engine.py`、`main.py` | ✅ 完成 |

### 协作约定

1. **接口先行**：A 先冻结 `ds.sessions()` / `ds.messages(wxid, limit)` / `ds.ready` 三个接口，B、C、D 基于此开发。
2. **文件边界**：`app_v2.py` 是共享文件，按函数段划分——判别相关由 B 维护，AI 相关由 D 维护，骨架由 A 维护。
3. **避免冲突**：改动他人负责的文件前先沟通；公共逻辑改动需通知所有人。
4. **本地验证**：改动后自行跑一遍 README 第 4 节的验收条件。

---

## 2. 代码地图

| 文件 | 作用 | 关键函数 |
| --- | --- | --- |
| `main.py` | 程序入口 | `hide_console()`、`acquire_single_instance()` |
| `app_v2.py` | 主界面 | `MainWindow`、`SessionItem`、`MessageBubble`、`_on_scroll`、`_ai_watchdog` |
| `config.py` | 路径探测 | `_find_decrypt_dir()`、`_find_memory_profiles()`、`_find_pi_root()` |
| `data_service.py` | 数据服务 | `DataService.sessions()`、`DataService.messages()`、`load_name_map()` |
| `wechat_live.py` | 微信数据库读取 | `WeChatLive`、`extract_keys()`、`decrypt_db()`、`_ensure()` |
| `judge.py` | 判别引擎 | `judge()`、`rule_judge()`、`llm_judge()` |
| `profile_render.py` | 人物画像 | `get_profile_text()`、`render_profile()`、`simple_profile()` |
| `pi_bridge.py` | Pi 调用 | `ask_pi()`、`build_context()`、`ask_with_context()` |
| `safe_send.py` | 安全发送 | `send_message()`、`open_conversation()` |
| `send_engine.py` | 底层输入 | `set_clipboard_text()`、`SendInput` 封装 |
| `tools/wcdb-key-tool/` | 密钥提取（第三方） | `wcdb_key_tool_windows.py` |

---

## 3. 实现中遇到的问题与解决

### 3.1 微信逆向部分

| 问题 | 原因 | 解决 |
| --- | --- | --- |
| 数据库打不开 | SQLCipher4 加密，每库独立 salt | 从 `Weixin.exe` 内存的 `Config.Cipher` 结构提取 32 字节 key |
| 解密出乱码 | key 被错误地做了 PBKDF2 派生 | 微信 4.x 的 key **直接作为 AES-256 密钥**使用，不做派生 |
| 页布局对不上 | 不知道 reserve 大小 | 实测 `page_size=4096, reserve=80`：第 1 页 `[16:4016]` 为密文体，`[4016:4032]` 为 IV |
| 找不到某会话的消息表 | 消息按 `Msg_<md5(wxid)>` 分表 | 用 md5(wxid) 算出表名；发言人从 `Name2Id` 映射 |
| 做不到实时 | 微信频繁 checkpoint | 主库文件本身已准实时（延迟 10~90 秒），轮询即可 |

### 3.2 工程问题

| 问题 | 现象 | 原因 | 解决 |
| --- | --- | --- | --- |
| 启动慢 | 4.53 秒 | 耗时不在解密（0.2 秒），而在 key 提取（4.5 秒） | key 按 `{库: mtime,size}` 指纹缓存到 `%TEMP%`，命中后 0.026 秒 |
| AI 输入框"点不动" | 偶尔失效 | worker 线程直接操作 QLabel/QTextEdit 等 Qt 控件 | 改为只 emit 信号 + `QTimer.singleShot(0, ...)` 切回主线程 |
| AI 卡在"思考中…" | 永久等待 | `ai_busy` 只在 worker 的 finally 复位，线程异常即死锁 | 加 260 秒 watchdog 超时兜底 + 所有不可用分支明确提示 |
| 切会话后消息全空 | 第二个会话无数据 | SQLite 连接被缓存复用，多线程并发读静默失败 | `_conn()` 每次新建连接，用完即关 |
| 改了代码没生效 | 重启后仍是旧行为 | 单实例锁：已有实例时新进程 54ms 退出，只激活旧窗口 | 改代码后先关闭旧窗口再启动 |
| 启动先显示旧数据 | 列表短暂显示几小时前的消息 | `quick_sessions()` 读 `_decrypted` 旧快照 | 移除旧快照路径，等真实数据就绪再渲染 |
| 加载更多按钮无效 | 点击无反应 | 拉取后整屏重建并跳回底部 | 改为滚动到顶部自动加载，加载后保持滚动位置 |
| 消息串到别的会话 | 快速连点后内容错乱 | 异步回调乱序 | 用 `_gen` 生成号校验，不匹配则丢弃 |

---

## 4. 性能数据

| 指标 | 优化前 | 优化后 |
| --- | --- | --- |
| 初始化（冷缓存） | 4.53 s | 4.41 s（key 提取无法避免） |
| 初始化（热缓存） | 4.53 s | **0.026 s** |
| 会话列表 | 0.07 s | 0.05 s |
| 消息首次 | 0.01 s | 0.11 s（含懒解密 21 MB） |
| 消息再次 | 0.01 s | 0.004 s |
| 点"刷新"重复解密 | 每次重解 message_3 | 0 |

---

## 5. 已知限制与后续方向

### 已知限制

| 限制 | 说明 |
| --- | --- |
| 数据延迟 | 10–90 秒，取决于微信写库频率 |
| 发送抢焦点 | 发送时需激活微信窗口 |
| 需管理员权限 | 读取微信进程内存 |
| 不支持公众号 | 只处理私聊和群聊 |
| 版本脆弱 | 微信升级后加密方式或窗口类名可能变化 |

### 后续方向

| 方向 | 归属 | 说明 |
| --- | --- | --- |
| 群聊专门视角 | C | 目前群画像复用个人画像逻辑 |
| 画像每日自动更新 | C | 需要一个定时任务 + diff 机制 |
| Pi 工具调用可视化 | D | 需要解析 `--mode json` 事件流 |
| 发送前校验目标会话 | D | 降低误发风险 |
