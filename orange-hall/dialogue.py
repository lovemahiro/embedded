"""Stateless, suggestion-only form interpretation. Never submit on behalf of a visitor."""
import json
import re

# The same approved prompts drive the visible dialogue and the speech cache.
QUESTIONS = {
    "办理业务": "请问要办理哪项证件业务？例如校园卡补办、校园卡挂失、学生证补办或开具在读证明。",
    "学号": "请点击「刷脸自动填表」自动识别学号，或手动输入学号。",
    "姓名": "请点击「刷脸自动填表」自动填写姓名，或手动输入姓名。",
    "所属学院": "请点击「刷脸自动填表」自动填写学院，或手动输入所属学院。",
    "办理原因": "请简单说明办理原因，例如校园卡不慎遗失需要补办。",
    "宿舍位置": "请问是哪栋宿舍楼、哪个房间？",
    "楼栋": "房间号记下了，请问是几号楼？",
    "房间": "请问房间号是多少？",
    "故障类型": "是水电、空调、门窗、家具、网络，还是其他故障？",
    "故障描述": "具体出了什么问题？比如空调能开机，但不制冷。",
    "登记类型": "你是丢了东西，还是捡到了东西？",
    "物品": "请问是什么物品？",
    "地点": "东西是在哪里丢失或捡到的？",
    "特征说明": "有什么能辨认的特征？比如颜色、图案或标记。",
    "办理窗口": "想预约哪项服务？请说出服务名称。",
    "预约时间": "你想哪一天、几点来办理？",
    "日期": "请问是哪一天？",
    "时刻": "那天想几点来？请选择可预约的整点。",
    "无余位": "这个时段不能预约，请换个时间或选择下方的空闲时段。",
    "办理事项": "你想具体办理什么业务？",
    "核对": "信息已填好，请核对表单。需要修改可以直接告诉我，确认无误后再点确认提交。",
}
PROMPTS = {key: {"text": text, "voice": "form-" + str(i)}
           for i, (key, text) in enumerate(QUESTIONS.items())}

# Addresses and appointment times require deterministic parsing. No model-selected
# counter, time, reference, claim, state change or receipt is ever accepted.
ALLOWED = {
    "证件申办": ("办理原因",),
    "宿舍报修": ("故障类型", "故障描述"),
    "失物招领": ("物品", "地点", "特征说明"),
    "窗口预约": ("办理事项",),
}


def interpret(data, generate, categories):
    kind, text, missing = (data.get(k) for k in ("kind", "text", "missing"))
    if not isinstance(kind, str) or kind not in ALLOWED or not isinstance(text, str) or not 1 <= len(text.strip()) <= 120:
        raise ValueError("invalid turn")
    if not isinstance(missing, list) or not missing or any(k not in ALLOWED[kind] for k in missing):
        raise ValueError("invalid fields")
    keys = [k for k in ALLOWED[kind] if k in missing]
    focus = data.get("focus")
    prompt = f"从原文提取{kind}信息，照抄原文片段，只输出JSON，缺失字段省略。字段：" + "、".join(keys)
    if "故障类型" in keys:
        prompt += "。故障类型限" + "/".join(categories)
    context = data.get("context")
    if isinstance(context, str) and context:
        prompt += "。上轮主题：" + context[:32].replace("<|", "")
    if focus in keys:
        prompt += "。正在追问" + focus
    prompt += "。原文：" + text.replace("<|", "")
    result = generate(prompt)
    if result is None:
        return {"mode": "fallback", "fields": {}}
    try:
        parsed = json.loads(result)
    except (TypeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        return {"mode": "fallback", "fields": {}}
    fields = {}
    for key in keys:
        value = parsed.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        value = value.strip()
        if key == "故障类型":
            if value in categories:
                fields[key] = value
        elif value in text and len(value) <= (32 if key in ("地点", "物品") else 120):
            if not re.fullmatch(r"无|未知|不清楚|不知道|没有|未提供|随便", value):
                fields[key] = value
    return {"mode": "llm", "fields": fields}
