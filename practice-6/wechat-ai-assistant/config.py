# -*- coding: utf-8 -*-
"""
配置：路径与运行参数
========================
所有路径集中在此，方便在别的机器上部署时修改。

路径解析顺序：
  1. 环境变量（最高优先级）
  2. 自动探测常见位置
  3. 相对项目目录推断

支持的部署形态：
  A. 项目在 WeChatFerry/导出记录/assistant 下（数据在上级目录）
  B. 项目在 pi 仓库里（数据在别的盘）
  C. 手动配置环境变量
"""
import os

_HERE = os.path.dirname(os.path.abspath(__file__))


def _first_exist(paths):
    """返回第一个存在的目录；都不存在则返回空字符串"""
    for p in paths:
        if p and os.path.isdir(p):
            return p
    return ""


# ---------------- 目录探测 ----------------

def _find_decrypt_dir():
    """找微信解密快照目录（含 message/ session/ contact/）"""
    env = os.environ.get("DECRYPT_DIR")
    if env and os.path.isdir(env):
        return env
    cands = [
        os.path.join(os.path.dirname(_HERE), "WeChatFerry", "_decrypted"),
        os.path.join(_HERE, "_decrypted"),
    ]
    # 向上逐级查找
    p = _HERE
    for _ in range(5):
        p = os.path.dirname(p)
        cands.append(os.path.join(p, "WeChatFerry", "_decrypted"))
    return _first_exist(cands)


def _find_memory_profiles():
    """找 memory 流水线的人物画像目录"""
    env = os.environ.get("MEMORY_PROFILE_DIR")
    if env and os.path.isdir(env):
        return env
    cands = [
        os.path.join(os.path.dirname(_HERE), "memory", "output", "profiles"),
        os.path.join(_HERE, "memory", "output", "profiles"),
    ]
    p = _HERE
    for _ in range(6):
        p = os.path.dirname(p)
        if not p or p == os.path.dirname(p):
            break
        cands.append(os.path.join(p, "memory", "output", "profiles"))
        cands.append(os.path.join(p, "导出记录", "memory", "output", "profiles"))
        # 兼容 WeChatFerry/导出记录/memory 的结构
        cands.append(os.path.join(p, "WeChatFerry", "导出记录", "memory", "output", "profiles"))
    return _first_exist(cands)


def _find_pi_cli():
    """找 pi CLI"""
    env = os.environ.get("PI_CLI")
    if env and os.path.exists(env):
        return env
    cands = [
    ]
    p = _HERE
    for _ in range(5):
        p = os.path.dirname(p)
        cands.append(os.path.join(p, "packages", "coding-agent", "dist", "bundle", "cli.js"))
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[0]


DECRYPT_DIR = _find_decrypt_dir()
MEMORY_PROFILE_DIR = _find_memory_profiles()
PI_CLI = _find_pi_cli()
def _find_pi_root(cli_path):
    """
    从 cli.js 向上找 pi 仓库根目录。

    pi CLI 依赖 cwd 查找 AGENTS.md、.pi/ 配置，
    所以优先返回含 AGENTS.md 的目录，其次含 .git 的目录。
    """
    if not cli_path:
        return ""
    d = os.path.dirname(cli_path)
    fallback = ""
    for _ in range(7):
        if not d or d == os.path.dirname(d):
            break
        if os.path.exists(os.path.join(d, "AGENTS.md")):
            return d
        if not fallback and os.path.isdir(os.path.join(d, ".git")):
            fallback = d
        d = os.path.dirname(d)

    if fallback:
        return fallback
    # 最终兜底：向上 4 级
    d = os.path.dirname(cli_path)
    for _ in range(3):
        d = os.path.dirname(d)
    return d


PI_ROOT = _find_pi_root(PI_CLI)

# 微信真实数据目录（加密库），实时解密用
WECHAT_DB_DIR = os.environ.get("WECHAT_DB_DIR", "")

# 我的 wxid
MY_WXID = os.environ.get("MY_WXID", "")

# 判别参数
JUDGE_CONTEXT_LIMIT = 30
LLM_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")


def describe():
    return "\n".join([
        "DECRYPT_DIR        = %s  [%s]" % (DECRYPT_DIR, "OK" if os.path.isdir(DECRYPT_DIR) else "缺失"),
        "MEMORY_PROFILE_DIR = %s  [%s]" % (MEMORY_PROFILE_DIR, "OK" if os.path.isdir(MEMORY_PROFILE_DIR) else "缺失"),
        "PI_CLI             = %s  [%s]" % (PI_CLI, "OK" if os.path.exists(PI_CLI) else "缺失"),
    ])


if __name__ == "__main__":
    print(describe())
