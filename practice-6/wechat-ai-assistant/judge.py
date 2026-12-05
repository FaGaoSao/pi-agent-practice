# -*- coding: utf-8 -*-
"""
AI 判别模块
=============
输入：接收方画像 + 最近上下文 + 待发文本
输出：{verdict, level, problems[], rewrite, reason}

判别规则：红线 / 边界 / 表达 三档
规则引擎（本地，零延迟、无需 API）+ 可选 LLM 增强
"""
import json
import os
import re

PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiles")
os.makedirs(PROFILE_DIR, exist_ok=True)

# ---------------- 三档规则库 ----------------
RED_LINES = [
    (r"你(就是|真是|根本就是)?(个)?(傻|蠢|笨|废|垃圾|贱|狗)", "人身攻击"),
    (r"(妈的|他妈的|操你|草你|滚蛋|去死|闭嘴|死开)", "辱骂"),
    (r"(道德有问题|人品有(问题|缺陷))", "人格定性"),
    (r"(不忠不孝|不仁不义|以怨报德|忘恩负义|白眼狼)", "道德指控"),
    (r"你(是不是)?(脑子|心理)(有(问题|病)|不正常)", "精神评判"),
    (r"人菜话(多|又)", "贬损绰号"),
    (r"(没妈教|有人生没人养)", "侮辱家人"),
    # 新增：定性式评价
    (r"你这个?(组长|队长|人|家伙|组长)?.{0,3}当得很?失败", "人格定性"),
    (r"(失败|不合格|不称职)的?(组长|队长|负责人)", "人格定性"),
    (r"(太让我失望|对你很失望|对你彻底失望)", "情绪施压"),
    (r"(你就是|你不过是|无非就是).{0,10}(人|东西)", "贬低定性"),
    (r"(甩手掌柜|过河拆桥|吃里扒外|功利心(太)?(强|重))", "道德指控"),
]

BOUNDARY_LINES = [
    (r"(你|你们)(俩|两个)?.{0,4}(谈恋爱|关系|暧昧)", "打探私人关系"),
    (r"(见不得人|不可告人)的?(关系)", "关系定性"),
    (r"(花瓶|貌美如花|好不好看|长得|漂亮|丑(的|死)|耐看)", "外貌评价"),
    (r"(现在|马上|立刻|今晚)(就)?(来|过来)(陪|找)我", "命令式索取陪伴"),
    (r"(你必须|你得)(马上|立刻|现在)", "强制要求"),
    (r"我给过你(几次|机会)", "追溯式记账"),
    (r"(深夜|这么晚).{0,6}(聊|说|发)", "深夜打扰"),
]

EXPRESSION_LINES = [
    (r"你为(什么|啥)", "质问句式（可用「是不是」替代）"),
    (r"^为什么", "质问开头"),
    (r"(呵呵|随便你|随你便|我无所谓|随便吧)", "阴阳怪气"),
    (r"(这是命令|必须听我的|我说了算|我说的话没用了)", "命令口吻"),
    (r"(我早就说过|早跟你说过|这是你第[一二三四五六七八九十]次)", "追责语气"),
    (r"(你还没|怎么还没|又没)", "催促责难"),
    (r"你应(该|当)", "指令句式（可用「我希望」替代）"),
    (r"(我都说了|说了多少遍|跟你说几遍)", "不耐烦"),
]


def _scan(text, rules):
    hits = []
    for pat, label in rules:
        if re.search(pat, text):
            hits.append(label)
    return hits


def rule_judge(text, profile=None):
    """纯规则判别，零依赖、毫秒级"""
    if not text or not text.strip():
        return {
            "verdict": "empty",
            "level": "none",
            "problems": [],
            "rewrite": "",
            "reason": "内容为空",
        }

    t = text.strip()
    red = _scan(t, RED_LINES)
    bnd = _scan(t, BOUNDARY_LINES)
    exp = _scan(t, EXPRESSION_LINES)

    problems = []
    for x in red:
        problems.append({"level": "红线", "issue": x})
    for x in bnd:
        problems.append({"level": "边界", "issue": x})
    for x in exp:
        problems.append({"level": "表达", "issue": x})

    if red:
        verdict = "block"
        level = "red"
    elif bnd:
        verdict = "revise"
        level = "boundary"
    elif exp:
        verdict = "revise"
        level = "expression"
    else:
        verdict = "ok"
        level = "none"

    # 规则改写建议
    rewrite = _suggest_rewrite(t, level)

    reason = {
        "red": "命中红线，建议不要发送",
        "boundary": "越过了关系边界，建议修改",
        "expression": "表达方式可能引起误解，可优化",
        "none": "未发现问题",
    }.get(level, "")

    return {
        "verdict": verdict,
        "level": level,
        "problems": problems,
        "rewrite": rewrite,
        "reason": reason,
    }


def _suggest_rewrite(text, level):
    t = text
    # 通用改写：质问 → 询问
    t = re.sub(r"你为什么(不|没)(.{0,20})", r"是不是\1\2", t)
    t = re.sub(r"你应该(.{0,20})", r"我希望\1", t)
    t = re.sub(r"你必须", "你需要", t)
    t = re.sub(r"这是命令", "这是请求", t)
    if level == "red":
        return "（建议重写）把对人本身的评价换成对具体事情的描述。例如：\n「我对这件事有不同看法，我们单独聊聊？」"
    if t != text:
        return "可以考虑：" + t
    return ""


def load_profile(name):
    """按名字加载画像 JSON（不存在返回 None）"""
    if not name:
        return None
    safe = re.sub(r'[\\/:*?"<>|]', "_", name)
    p = os.path.join(PROFILE_DIR, safe + ".json")
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def llm_judge(text, profile, context, api_key=None, model="deepseek-chat", memory_block=""):
    """
    可选：调用 LLM 做更精细的判别。
    没有 api_key 时返回 None，由调用方回退到规则引擎。

    memory_block: memory/ 流水线产出的人物画像文本（含冲突时间线）
    """
    key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        return None
    try:
        import urllib.request
    except ImportError:
        return None

    prof_desc = ""
    if profile:
        prof_desc = json.dumps({
            "name": profile.get("identity", {}).get("display_name"),
            "relation": profile.get("identity", {}).get("relation"),
            "taboos": profile.get("communication", {}).get("fails", []),
            "current_tension": profile.get("relationship", {}).get("current_tension"),
        }, ensure_ascii=False)

    ctx_desc = ""
    if context:
        ctx_desc = "\n".join("%s: %s" % (c.get("who"), c.get("text")) for c in context[-12:])

    prompt = (
        "你是微信消息发送前的把关助手。判断下面这条准备发出的消息是否合适。\n"
        "标准分三档：\n"
        "  红线 —— 人身攻击、人格定性、隐私外泄（必须拦截）\n"
        "  边界 —— 外貌评价、越界追问私人关系、命令式索取陪伴\n"
        "  表达 —— 质问句式、命令口吻、阴阳怪气\n\n"
        "=== 收件人画像 ===\n%s\n%s\n\n"
        "=== 最近对话 ===\n%s\n\n"
        "=== 准备发送的消息 ===\n%s\n\n"
        "请结合画像中的「近期未解决张力」判断：这句话会不会踩到对方的敏感点。\n"
        "只输出 JSON：{\"verdict\":\"ok|revise|block\",\"level\":\"none|boundary|expression|red\","
        "\"problems\":[\"问题1\"],\"rewrite\":\"改写建议\",\"reason\":\"一句话理由\"}"
        % (prof_desc or "（无结构化画像）", memory_block or "", ctx_desc or "（无）", text)
    )
    req = urllib.request.Request(
        "https://api.deepseek.com/chat/completions",
        data=json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        return json.loads(content)
    except Exception:
        return None


def judge(text, name=None, context=None, use_llm=None):
    """
    主入口：规则优先，LLM 可选增强

    name    : 收件人名字（用于加载画像）
    context : 最近对话 [{who, text}]
    use_llm : None=自动（有 API key 就用），True/False 强制
    """
    profile = load_profile(name)
    mem_profile = None
    mem_block = ""
    try:
        import profile_bridge
        mem_profile = profile_bridge.load_memory_profile(name)
        mem_block = profile_bridge.to_prompt_block(mem_profile)
    except Exception:
        pass

    base = rule_judge(text, profile)

    if use_llm is None:
        use_llm = bool(os.environ.get("DEEPSEEK_API_KEY"))

    if use_llm:
        llm = llm_judge(text, profile, context, memory_block=mem_block)
        if llm and llm.get("verdict"):
            # LLM 不能降级红线判定
            if base["level"] == "red" and llm.get("level") != "red":
                llm["level"] = "red"
                llm["verdict"] = "block"
            llm["engine"] = "llm"
            llm["profile_loaded"] = bool(profile or mem_profile)
            return llm

    base["engine"] = "rule"
    base["profile_loaded"] = bool(profile or mem_profile)
    base["memory_profile"] = mem_profile.get("person") if mem_profile else None
    return base


if __name__ == "__main__":
    import sys
    samples = [
        "你这个组长当得很失败",
        "改的咋样了？",
        "周末要不要吃个饭？不方便的话改天",
        "你为什么还没做完",
        "你应该早点说",
    ]
    if len(sys.argv) > 1:
        samples = [" ".join(sys.argv[1:])]
    for s in samples:
        r = judge(s)
        print("「%s」" % s)
        print("   ->", r["verdict"], "|", r["level"], "|", r["reason"])
        if r["problems"]:
            print("   问题:", [p["issue"] for p in r["problems"]])
        print()
