# 环境配置说明

本文档说明如何在**新的电脑**上跑起微信 AI 助手。

---

## 1. 前置要求

| 项目 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 / 11 |
| Python | 3.11 或更高 |
| 微信 | 4.x 客户端，**已登录** |
| 权限 | 建议以管理员身份运行（读取微信进程内存需要） |

---

## 2. 安装依赖

```bash
cd wechat-ai-assistant
pip install PySide6-Essentials cryptography zstandard
```

| 包 | 用途 |
| --- | --- |
| `PySide6-Essentials` | 界面框架 |
| `cryptography` | 微信数据库解密（AES） |
| `zstandard` | 消息内容解压 |

---

## 3. 启动

### 推荐：拦截模式

```bash
cd wechat-ai-assistant
python main_intercept.py
```

程序会常驻后台（有个小面板显示状态）。之后**直接在微信里正常打字**即可：
按回车时 AI 会先判断这句话合不合适，没问题就直接发出，有问题会浮出提示。

### 备选：独立窗口模式

```bash
python main.py
```

打开一个三栏界面（会话列表 / 聊天记录 / AI 助手）。功能较少，只能发文本。

### 自测

```bash
python test_intercept.py
```

验证拦截链路各组件的正确性（13 项检查）。

首次启动需要 **5–10 秒**（从微信进程提取密钥并解密数据库），期间界面会显示「正在连接微信数据库…」。

---

## 4. 路径配置

程序会自动探测以下路径，**一般无需手动配置**：

| 路径 | 探测方式 |
| --- | --- |
| 微信数据库目录 | 扫描各盘符下 `Users/*/xwechat_files/wxid_*/db_storage` |
| 当前账号 wxid | 从数据库目录名解析 |
| 密钥提取工具 | 项目内 `tools/wcdb-key-tool/` |
| 人物画像目录 | 沿项目目录向上查找 `memory/output/profiles` |

如果自动探测失败，可用环境变量指定：

| 环境变量 | 说明 |
| --- | --- |
| `WECHAT_DB_DIR` | 微信 db_storage 目录的绝对路径 |
| `MY_WXID` | 自己的 wxid |
| `DECRYPT_DIR` | 解密快照目录（可选，用于快速模式） |
| `MEMORY_PROFILE_DIR` | 人物画像目录 |
| `WXAI_KEY_TOOL` | 密钥提取工具路径 |
| `PI_CLI` | Pi CLI 的 cli.js 路径 |

查看当前探测结果：

```bash
python config.py
```

---

## 5. 功能依赖

| 功能 | 是否需要额外配置 |
| --- | --- |
| 会话列表、聊天记录 | 只需微信登录 |
| 发送前判别（规则） | 无需配置 |
| 发送前判别（AI 精判） | 需设 `DEEPSEEK_API_KEY` |
| 人物画像 | 需 memory 目录下有对应画像文件 |
| AI 助手（Pi） | 需安装 Pi Agent |

### 启用 AI 精判

```bash
set DEEPSEEK_API_KEY=你的密钥
```

不设置时使用本地规则引擎，零延迟、可离线。

### Pi 助手配置

默认查找 `C:\Users\<你>\Desktop\程序\pi\packages\coding-agent\dist\bundle\cli.js`。
如路径不同，设置：

```bash
set PI_CLI=D:\your\path\packages\coding-agent\dist\bundle\cli.js
```

---

## 6. 常见问题

**Q：会话列表一直为空？**

1. 确认微信已登录并运行
2. 等待 10 秒以上（首次要提取密钥）
3. 命令行运行 `python config.py` 检查路径探测
4. 检查是否以管理员身份运行

**Q：提示「找不到 key 提取工具」？**

确认 `tools/wcdb-key-tool/wcdb_key_tool_windows.py` 存在。

**Q：消息显示「暂无消息记录」但微信里有？**

- 该会话可能是公众号（不支持）
- 或数据延迟（微信写库间隔 20–60 秒），点「刷新数据」

**Q：人物画像显示为空？**

只有 memory 流水线生成过画像的联系人才有。目录：`memory/output/profiles/`

**Q：AI 助手无响应？**

检查 `PI_CLI` 路径是否正确，命令行测试：

```bash
node <PI_CLI> --version
```

---

## 7. 目录说明

```
wechat-ai-assistant/
├── main.py               程序入口
├── config.py             路径配置
├── app_v2.py             主界面
├── data_service.py       数据服务
├── wechat_live.py        微信数据库读取
├── judge.py              判别引擎
├── profile_render.py     人物画像
├── pi_bridge.py          Pi 助手
├── safe_send.py          发送
├── send_engine.py        底层发送
├── tools/
│   └── wcdb-key-tool/    密钥提取工具（必需的第三方工具）
└── profiles/             画像缓存
```
