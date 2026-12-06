# 开发记录（团队内部）

> 本文档记录**开发过程中的实现细节**，供接手的人快速上手。
> 需求层面的内容（要做什么、验收标准）见 [README.md](README.md)。

---

## 1. 分工与文件边界

分工按**功能需求编号**划分（见 README 3.4），每个人负责自己的需求条目对应的代码文件。

| 成员 | 负责需求 | 主要文件 | 状态 |
| --- | --- | --- | --- |
| A 数据/界面/发送 | FR-01~05 | `interceptor.py`、`input_reader.py`、`main_intercept.py`、`app_v2.py`、`data_service.py`、`wechat_live.py`、`config.py`、`safe_send.py`、`send_engine.py`、`main.py` | ✅ 已完成 |
| B 发送前把关 | FR-06~08 | `judge.py`、`app_v2.py` 的 `do_send` / `show_result` 段 | ✅ 已完成 |
| C 群消息分级与提醒 | FR-09~11 | 新增 `classifier.py`（分级引擎）；`app_v2.py` 新增「重要提醒」页签 | ⬜ 待实现 |
| D AI 助手 | FR-12~14 | `pi_bridge.py`、`app_v2.py` 的 AI 页签段 | ⬜ 部分实现（单轮问答已有，多轮与自主检索待做） |

> 说明：A 与 B 的能力已在代码中可用；C 的群消息分级与提醒、D 的多轮与自主检索属于本期待实现部分，接口见第 1.2 节。

### 1.1 协作约定

| # | 约定 |
| --- | --- |
| 1 | **接口先行**：A 冻结数据接口，B、C、D 基于此开发（见 1.2） |
| 2 | **文件边界**：`app_v2.py` 是共享文件，按功能段划分——会话与聊天区归 A，判别相关归 B，提醒页签归 C，AI 页签归 D |
| 3 | **避免冲突**：改动他人负责的文件前先沟通；公共逻辑改动通知所有人 |
| 4 | **本地验证**：改动后自行跑一遍 README 第 4 节的验收条件 |

### 1.2 数据接口（A 提供）

| 接口 | 说明 |
| --- | --- |
| `ds.sessions(limit)` | 会话列表，每项含 `wxid` / `name` / `summary` / `unread` / `ts` / `is_group` |
| `ds.messages(wxid, limit)` | 某会话的消息，每项含 `who` / `sender` / `text` / `ts` |
| `ds.ready` | 实时数据是否就绪（未就绪时界面显示占位） |
| `ds.refresh()` | 触发一次增量刷新 |

### 1.3 C 组需要的增量接口（待实现）

群消息分级需要「上次之后的新消息」，建议由数据层补一个接口：

```python
def new_messages_since(cursor):
    """返回 cursor 之后的新消息与新的游标。
    每条含 wxid / 群名 / 发送者 / 文本 / ts / msg_id"""
```

实现建议：以 `(wxid, msg_id)` 作为游标，落盘到本地，重启不重算。

---

## 2. 代码地图

| 文件 | 作用 | 关键函数 |
| --- | --- | --- |
| `main_intercept.py` | **拦截模式入口**（推荐） | `InterceptApp`、`PromptWindow` |
| `interceptor.py` | 发送拦截器 | `SendInterceptor`、`is_wechat_focused()`、`_ime_is_composing()` |
| `input_reader.py` | 读微信输入框 | `read_input_box()`（剪贴板方案） |
| `main.py` | 独立窗口模式入口 | `hide_console()`、`acquire_single_instance()` |
| `test_intercept.py` | 拦截链路自测 | 13 项检查 |
| `app_v2.py` | 主界面 | `MainWindow`、`SessionItem`、`MessageBubble`、`_on_scroll`、`_ai_watchdog` |
| `config.py` | 路径探测 | `_find_decrypt_dir()`、`_find_memory_profiles()`、`_find_pi_root()` |
| `data_service.py` | 数据服务 | `DataService.sessions()`、`DataService.messages()`、`load_name_map()` |
| `wechat_live.py` | 微信数据库读取 | `WeChatLive`、`extract_keys()`、`decrypt_db()`、`_ensure()` |
| `judge.py` | 发送前判别 | `judge()`、`rule_judge()`、`llm_judge()` |
| `classifier.py` | 群消息分级（**待实现**） | 建议：`classify(messages)` → 每条的档位与理由 |
| `pi_bridge.py` | Pi 调用 | `ask_pi()`、`build_context()`、`ask_with_context()` |
| `safe_send.py` | 安全发送 | `send_message()`、`open_conversation()` |
| `send_engine.py` | 底层输入 | `set_clipboard_text()`、`SendInput` 封装 |
| `tools/wcdb-key-tool/` | 密钥提取（第三方） | `wcdb_key_tool_windows.py` |

---

## 2.5 拦截模式的实现要点

### 两种运行模式

| 模式 | 入口 | 说明 |
| --- | --- | --- |
| **拦截模式（推荐）** | `python main_intercept.py` | 用户直接在微信里打字，程序后台拦截发送。微信功能全保留 |
| 独立窗口模式 | `python main.py` | 在三栏界面里操作。只能发文本，功能受限 |

### 读输入框：为什么用剪贴板

试过 UIA、MSAA、调试端口、内存特征扫描、进程内 hook，全部失败——
它们都在「猜微信内部怎么存」。

最后绕开这个问题：**微信输入框必须支持 Ctrl+A / Ctrl+C**（否则用户没法编辑、复制自己写的字），
所以程序代替用户按这两个键，从剪贴板取内容。

```python
clear_clipboard()      # 关键：先清空，否则读到上次的旧值
ctrl_combo(VK_A)       # 全选
ctrl_combo(VK_C)       # 复制
poll_clipboard(150ms)  # 轮询等待，拿到就返回
```

### 拦截回车的几个坑

| 坑 | 现象 | 处理 |
| --- | --- | --- |
| 只吞 keydown 不吞 keyup | 微信收到孤儿抬起事件 | **keydown 和 keyup 都要吞**，用 `_pending_release` 标记 |
| 忙碌时吞掉按键 | 用户快速连按回车会丢消息 | 忙碌时**放行**，不吞 |
| 输入法选词时拦截 | 中文选词回车被吃掉，打不了字 | `ImmGetCompositionString` 检测组合串，**选词时放行** |
| Ctrl+A 导致文字全选 | 拦截后用户得重新点输入框 | 拦截后按 `End` 键**取消选择并把光标移到末尾** |
| 等用户点确认 | 发送卡住几十秒 | **不阻塞**：判有问题直接拦下+提示，用户改完再按回车 |
| 钩子回调超时 | 系统会摘掉钩子 | 回调里只做判断，耗时操作丢到后台线程 |

### 自测

```bash
python test_intercept.py
```

13 项检查，覆盖剪贴板、钩子安装/卸载、微信窗口定位、输入法检测、
判别正确性、判别性能、拦截逻辑、空输入放行。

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
