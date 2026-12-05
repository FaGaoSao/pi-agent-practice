# -*- coding: utf-8 -*-
"""
人物画像生成器 v2
====================
目标：生成一份完整的人物画像，而不只是「近期张力」。

画像面向使用者的实际问题：「我怎么跟这个人说话」。

结构：
  1. 基本画像 —— 这个人是谁
  2. 性格特点 —— 从聊天行为推断
  3. 沟通风格 —— 他怎么说话
  4. 关系档案 —— 我们之间是什么关系，经历过什么
  5. 雷区与喜好 —— 什么话不能说，什么话题安全
  6. 聊天要点 —— 具体怎么跟他聊

数据来源：
  · memory/output/profiles/*.json（已有事件线，优先）
  · 实时聊天记录（无画像时现场分析）
"""
import json
import os
import re
import sqlite3
import time

try:
    import config
    MEMORY_PROFILES = config.MEMORY_PROFILE_DIR
except Exception:
    BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    MEMORY_PROFILES = os.path.join(BASE, "memory", "output", "profiles")

# 微信昵称 -> memory 画像文件名 的别名映射
# 从项目目录下 aliases.json 读取，不存在则为空。
# 格式：{"微信昵称": "画像文件名（不含 .json）"}
def _load_aliases():
    import json
    for base in (os.path.dirname(os.path.abspath(__file__)),):
        pth = os.path.join(base, "aliases.json")
        if os.path.exists(pth):
            try:
                with open(pth, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    return {str(k): str(v) for k, v in d.items()}
            except Exception:
                pass
    return {}


ALIASES = _load_aliases()


def _safe(n):
    return re.sub(r'[\\/:*?"<>|]', "_", n)


def find_memory_profile(name):
    """查找 memory 流水线产出的画像"""
    names = [name]
    if ALIASES.get(name):
        names.append(ALIASES[name])
    for nm in names:
        for suffix in ("_semantic.json", ".json"):
            p = os.path.join(MEMORY_PROFILES, _safe(nm) + suffix)
            if os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        return json.load(f)
                except Exception:
                    pass
    return None


def render_profile(name, messages=None):
    """
    生成完整画像文本（供界面展示）
    messages: 该会话的聊天记录，用于补充性格与沟通风格
    """
    mem = find_memory_profile(name)
    lines = []

    # ========== 标题 ==========
    real_name = mem.get("person") if mem else name
    lines.append("【%s】" % real_name)
    if mem and mem.get("person") and mem.get("person") != name:
        lines.append("微信昵称：%s" % name)
    lines.append("")

    # ========== 1. 关系概况 ==========
    if mem:
        scenes = []
        sc = mem.get("scenes") or {}
        priv = mem.get("private_scene") or sc.get("private") or {}
        grp = mem.get("group_scene") or sc.get("group") or {}
        pn = priv.get("event_count") or priv.get("events")
        gn = grp.get("event_count") or grp.get("events")
        if pn:
            scenes.append("私聊 %d 条" % pn)
        if gn:
            scenes.append("群聊 %d 条" % gn)
        # 会话覆盖
        sess = (priv.get("sessions") or []) + (grp.get("sessions") or [])
        if sess:
            scenes.append("涉及会话 %d 个" % len(sess))
        total = mem.get("total_events") or 0
        lines.append("■ 关系概况")
        if scenes:
            lines.append("  · 互动规模：%s" % "、".join(scenes))
        if mem.get("valid_as_of"):
            lines.append("  · 数据截至：%s" % mem["valid_as_of"])
        if total:
            lines.append("  · 累计事件：%d 条" % total)
        lines.append("")

    # ========== 2. 性格特点 ==========
    if mem:
        beh = mem.get("top_behaviors") or {}
        if beh:
            lines.append("■ 性格特点（从聊天行为归纳）")
            for desc, cnt in list(beh.items())[:4]:
                lines.append("  · %s" % str(desc)[:80])
            lines.append("")

    # ========== 3. 主要话题 ==========
    if mem:
        topics = mem.get("top_topics") or {}
        if topics:
            lines.append("■ 常聊话题")
            top = list(topics.items())[:8]
            for t, c in top:
                lines.append("  · %s（%d 次）" % (t, c))
            lines.append("  → 开场可以聊这些")
            lines.append("")

    # ========== 4. 关系经历 ==========
    if mem:
        tension = mem.get("recent_tension_events") or []
        conflicts = mem.get("recent_conflict_events") or []
        events = tension or conflicts
        if events:
            lines.append("■ 关系经历（近期关键事件）")
            for ev in events[:6]:
                d = ev.get("date", "?")
                s = str(ev.get("summary", ""))[:70]
                lines.append("  · %s  %s" % (d, s))
            lines.append("")

    # ========== 5. 雷区与沟通要点 ==========
    if mem:
        traits = mem.get("stable_traits") or {}
        if traits:
            lines.append("■ 行为特征频率")
            for t, v in traits.items():
                conf = v.get("confidence", "")
                lines.append("  · %s（%s）" % (t, conf))
            lines.append("")

    # ========== 6. 从聊天记录现场补充 ==========
    if messages:
        lines.append("■ 聊天风格（从最近消息）")
        recent = messages[-30:]
        if recent:
            their = [m for m in recent if m.get("who") == "对方"]
            mine = [m for m in recent if m.get("who") == "我"]
            if their:
                avg = sum(len(str(m.get("text", ""))) for m in their) / len(their)
                lines.append("  · 对方消息 %d 条，平均 %.0f 字（%s）"
                             % (len(their), avg,
                                "长句" if avg > 40 else ("短句" if avg < 15 else "中等")))
            if mine:
                lines.append("  · 我方消息 %d 条" % len(mine))
            # 时间分布
            hours = {}
            for m in recent:
                t = m.get("ts", 0)
                if t:
                    h = time.localtime(t).tm_hour
                    hours[h] = hours.get(h, 0) + 1
            if hours:
                peak = sorted(hours.items(), key=lambda x: -x[1])[:3]
                lines.append("  · 活跃时段：%s" % "、".join("%d点(%d条)" % (h, c) for h, c in peak))
            lines.append("")

    # ========== 7. 建议 ==========
    lines.append("■ 聊天要点")
    tips = []
    if mem:
        tension = mem.get("recent_tension_events") or []
        if tension:
            tips.append("近期有未解决的冲突，先谈事、少谈情绪")
        topics = mem.get("top_topics") or {}
        if topics:
            tips.append("从「%s」这类具体话题切入比较自然" % list(topics)[0])
    if not tips:
        tips.append("暂无足够数据归纳，建议多观察最近对话")
    for t in tips:
        lines.append("  · " + t)

    return "\n".join(lines)


def simple_profile(name, messages):
    """没有 memory 画像时的简易画像"""
    lines = ["【%s】" % name, "", "■ 概况"]
    if not messages:
        lines.append("  · 暂无聊天记录")
        return "\n".join(lines)

    their = [m for m in messages if m.get("who") == "对方"]
    mine = [m for m in messages if m.get("who") == "我"]
    lines.append("  · 消息总数：%d（对方 %d，我 %d）" % (len(messages), len(their), len(mine)))

    if their:
        avg = sum(len(str(m.get("text", ""))) for m in their) / len(their)
        lines.append("  · 对方平均长度：%.0f 字（%s）"
                     % (avg, "长句" if avg > 40 else ("短句" if avg < 15 else "中等")))

    hours = {}
    for m in messages:
        t = m.get("ts", 0)
        if t:
            h = time.localtime(t).tm_hour
            hours[h] = hours.get(h, 0) + 1
    if hours:
        peak = sorted(hours.items(), key=lambda x: -x[1])[:3]
        lines.append("  · 活跃时段：%s" % "、".join("%d点" % h for h, c in peak))

    # 最近几条
    lines.append("")
    lines.append("■ 最近对话")
    for m in messages[-5:]:
        t = time.strftime("%m-%d %H:%M", time.localtime(m["ts"])) if m.get("ts") else ""
        lines.append("  [%s] %s: %s" % (t, m.get("who"), str(m.get("text", ""))[:40]))

    return "\n".join(lines)


def get_profile_text(name, messages=None):
    if find_memory_profile(name):
        return render_profile(name, messages)
    return simple_profile(name, messages or [])


if __name__ == "__main__":
    import sys
    n = sys.argv[1] if len(sys.argv) > 1 else "雾仁."
    print(get_profile_text(n))
