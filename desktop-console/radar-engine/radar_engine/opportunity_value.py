"""Explainable commercial-opportunity scoring for the personal opportunity radar.

This is a deterministic evidence model, not an LLM truth detector. It ranks
real participation opportunities by domain fit, commercial return, actionability,
source quality and the user's China/offline/hardware priorities.
"""
from __future__ import annotations

import json
import re
from datetime import date

from .identity import is_github_repository_url


DOMAIN_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("机器人与具身智能", ("机器人", "robotics", "robot", "robocup", "humanoid", "具身智能", "physical ai", "embodied ai", "机械臂", "无人机", "无人车", "自动驾驶")),
    ("AI与智能体", ("人工智能", "大模型", "智能体", "agent", "machine learning", "deep learning", "multimodal", "多模态", "AIGC", "artificial intelligence", " AI ")),
    ("硬件与智能制造", ("智能硬件", "hardware", "嵌入式", "芯片", "半导体", "智能制造", "自动化", "工业机器人", "制造业", "物联网", "iot", "传感器", "电子设计", "3d打印", "edge ai")),
    ("开发者与开源生态", ("开发者", "developer", "openharmony", "atomgit", "gitee", "开源社区", "open source", "ROS", "SDK", "开发者大会")),
    ("产业与产品创新", ("产业创新", "产业应用", "企业创新", "硬科技", "科技创新", "产品创新", "产业数字化", "工业互联网", "enterprise innovation")),
)

COMMERCIAL_GROUPS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("奖金或资金支持", ("奖金", "奖金池", "现金奖励", "奖金额", "cash prize", "prize pool", "grant", "funding", "资金支持", "项目资助", "补贴"), 6),
    ("投资或孵化", ("投资", "融资", "投融资", "孵化", "加速器", "加速营", "创业营", "accelerator", "incubator", "venture capital", "seed funding"), 6),
    ("企业命题或产业场景", ("企业命题", "产业命题", "真实场景", "企业需求", "产业需求", "供需对接", "产业对接", "采购", "订单", "试点", "企业合作", "industry challenge", "corporate challenge"), 6),
    ("展会或产品展示", ("展位", "参展", "展会", "博览会", "产品展示", "现场展示", "现场演示", "路演", "demo day", "showcase", "展台", "展区"), 6),
    ("合作与产业资源", ("合作伙伴", "赞助", "资源对接", "渠道资源", "产业资源", "导师支持", "sponsorship", "industry matching"), 4),
    ("招聘或实习", ("招聘", "实习", "岗位", "职位", "internship", "job opening", "careers"), 3),
)

CATEGORY_POINTS = {
    "industry_challenge": 15,
    "incubation": 15,
    "demo_day": 14,
    "expo": 13,
    "forum": 11,
    "competition": 10,
    "hackathon": 9,
    "media_call": 10,
    "internship": 8,
    "open_source": 7,
    "other": 0,
}

_CHINA_CITIES = (
    "深圳", "珠海", "广州", "东莞", "佛山", "香港", "澳门", "台湾", "北京", "上海",
    "杭州", "苏州", "南京", "成都", "重庆", "武汉", "合肥", "长沙", "西安", "郑州",
    "青岛", "厦门", "福州", "天津", "宁波", "无锡", "昆明", "南宁", "贵阳", "济南",
    "广东", "广西", "福建", "浙江", "江苏", "安徽", "江西", "湖南", "湖北", "河南",
    "河北", "山东", "山西", "陕西", "四川", "云南", "贵州", "辽宁", "吉林", "黑龙江",
    "内蒙古", "甘肃", "青海", "宁夏", "新疆", "海南", "中国", "大陆",
)
_FOREIGN_LOCATIONS = (
    "美国", "加拿大", "墨西哥", "英国", "法国", "德国", "意大利", "西班牙", "葡萄牙", "荷兰",
    "比利时", "瑞士", "瑞典", "挪威", "丹麦", "芬兰", "爱尔兰", "奥地利", "波兰", "捷克",
    "希腊", "土耳其", "俄罗斯", "乌克兰", "以色列", "阿联酋", "沙特", "南非", "埃及", "印度",
    "日本", "韩国", "新加坡", "马来西亚", "泰国", "越南", "印度尼西亚", "印尼", "菲律宾",
    "澳大利亚", "新西兰", "巴西", "阿根廷", "智利", "哥伦比亚", "秘鲁", "USA", "United States",
    "Canada", "United Kingdom", "UK", "London", "New York", "San Jose", "San Francisco",
    "Los Angeles", "Seattle", "Boston", "Pune", "Delhi", "Mumbai", "Bengaluru", "Tokyo",
    "Seoul", "Singapore",
)
_GBA_CITIES = ("深圳", "珠海", "广州", "东莞", "佛山", "香港", "澳门")


def infer_event_country(location: str, reported: set[str] | None = None) -> str:
    """Infer event country from publisher evidence and a recognizable physical location."""
    evidence = reported or set()
    if "global" in location.casefold() or any(term in location for term in ("全球开放", "面向全球", "全球参赛")):
        return "global"
    if "cn" in evidence:
        return "cn"
    if "overseas" in evidence:
        return "overseas"
    place = location.strip()
    if place in {"线上活动", "线上活动（无实体举办地）", "地点待核实", "线上", "未知", "待核实"}:
        return "global" if "global" in evidence else ""
    if place and any(term.casefold() in place.casefold() for term in _FOREIGN_LOCATIONS):
        return "overseas"
    if place and any(term in place for term in _CHINA_CITIES):
        return "cn"
    if place and re.search(r"[A-Za-z]", place) and not re.search(r"[\u4e00-\u9fff]", place):
        return "overseas"
    if place and re.search(r"[\u4e00-\u9fff]", place):
        return "cn"
    return "global" if "global" in evidence else ""
_GLOBAL_TERMS = ("全球", "全球开放", "面向全球", "全球开发者", "全球参赛", "worldwide", "open to all countries", "global applicants", "all countries")
_LOW_RELEVANCE_TERMS = (
    "game jam", "gamejam", "gaming", "电竞", "游戏开发", "crypto trading", "trading bot",
    "defi", "ctf", "capture the flag", "competitive programming", "算法刷题", "数学建模",
    "web frontend", "frontend only", "前端网页开发",
)


def _has(text: str, term: str) -> bool:
    lowered = term.casefold()
    if re.fullmatch(r"[a-z0-9]+(?:[ -][a-z0-9]+)*", lowered):
        pattern = r"(?<![a-z0-9])" + re.escape(lowered).replace(r"\ ", r"\s+") + r"(?![a-z0-9])"
        return re.search(pattern, text.casefold()) is not None
    return lowered in text.casefold()


def _date(value: object) -> date | None:
    if not isinstance(value, str) or len(value.strip()) < 10:
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _text(value: dict) -> str:
    tags = value.get("tags") if isinstance(value.get("tags"), list) else []
    if not tags and isinstance(value.get("tags_json"), str):
        try:
            tags = json.loads(value["tags_json"])
        except (TypeError, json.JSONDecodeError):
            tags = []
    fields = (
        "title", "summary", "organizer", "category", "track", "sub_event",
        "eligibility", "benefits", "evidence_snippet", "participation_scope",
        "event_location", "geography",
    )
    return " ".join(str(value.get(key) or "") for key in fields) + " " + " ".join(str(tag) for tag in tags)


def compact_opportunity_summary(value: dict, limit: int = 150) -> str:
    title = str(value.get("title") or "").strip()
    title_tokens = [token for token in re.split(r"[\s·；;|（）()\-—:：]+", title) if len(token) > 1]
    raw = str(value.get("summary") or value.get("evidence_snippet") or "").strip()
    fragments = re.split(r"\s*[·；;|]\s*", raw)
    kept: list[str] = []
    for fragment in fragments:
        item = re.sub(r"\s+", " ", fragment).strip(" ·；;|")
        if not item or item.startswith(("来源：", "Source:", "赛道：", "领域：", "形式：", "资格：")):
            continue
        if title:
            matched_tokens = sum(token.casefold() in item.casefold() for token in title_tokens)
            if matched_tokens >= max(1, (len(title_tokens) * 2 + 2) // 3):
                continue
            item = re.sub(re.escape(title), "", item, flags=re.IGNORECASE).strip(" ：:，,。()（）-—")
        if len(item) < 8 or item in kept:
            continue
        if any(item in previous or previous in item for previous in kept):
            continue
        kept = [previous for previous in kept if item not in previous]
        kept.append(item)
        if len(kept) == 2:
            break
    if not kept:
        fallback = str(value.get("benefits") or value.get("track") or value.get("eligibility") or "").strip()
        kept = [fallback] if fallback else []
    result = "；".join(kept)
    return result[:limit].rstrip(" ；，。") + ("…" if len(result) > limit else "")


def calculate_opportunity_value(value: dict, today: date | None = None) -> dict:
    """Return a bounded, explainable score for real-world opportunity value."""
    current = today or date.today()
    text = _text(value)
    title = str(value.get("title") or "")
    category = str(value.get("category") or "other")
    delivery = str(value.get("delivery_format") or "unknown").lower()
    location = str(value.get("event_location") or value.get("geography") or "")
    scope = str(value.get("participation_scope") or "")
    country = str(value.get("event_country") or "").casefold()
    trust_levels = [
        str(source.get("trust_level") or "").casefold()
        for source in value.get("sources", []) if isinstance(source, dict)
    ]
    if not trust_levels:
        trust_levels = [str(value.get("source_trust_level") or "").casefold()]

    reasons: list[str] = []
    domain_hits = [label for label, terms in DOMAIN_GROUPS if any(_has(text, term) for term in terms)]
    domain_points = min(24, 12 + max(0, len(domain_hits) - 1) * 5) if domain_hits else 0
    score = domain_points
    if domain_hits:
        reasons.append("领域匹配：" + "、".join(domain_hits[:3]))
    else:
        reasons.append("缺少明确的AI、机器人、硬件或产业科技方向")

    category_points = CATEGORY_POINTS.get(category, 0)
    score += category_points
    category_labels = {
        "industry_challenge": "企业/产业命题", "incubation": "创业孵化",
        "demo_day": "路演展示", "expo": "展会", "forum": "行业论坛",
        "competition": "科技竞赛", "hackathon": "黑客松", "media_call": "项目征集",
        "internship": "招聘/实习", "open_source": "开源活动",
    }
    if category_points:
        reasons.append("机会类型：" + category_labels.get(category, "科技活动"))

    commercial_hits: list[str] = []
    commercial_points = 0
    for label, terms, points in COMMERCIAL_GROUPS:
        if any(_has(text, term) for term in terms):
            commercial_hits.append(label)
            commercial_points += points
    commercial_points = min(25, commercial_points)
    score += commercial_points
    if commercial_hits:
        reasons.append("实际收益信号：" + "、".join(commercial_hits[:4]))
    else:
        reasons.append("尚未发现明确奖金、资金、投资、企业合作或展示资源")

    registration_url = str(value.get("registration_url") or "").strip()
    deadline = _date(value.get("deadline"))
    submission_deadline = _date(value.get("submission_deadline"))
    event_start = _date(value.get("start_date") or value.get("event_start_at"))
    action_points = 0
    if registration_url.startswith(("https://", "http://")):
        action_points += 5
    if deadline and deadline >= current:
        action_points += 4
    if submission_deadline and submission_deadline >= current:
        action_points += 4
    if event_start and event_start >= current:
        action_points += 3
    if len(str(value.get("eligibility") or "").strip()) >= 5:
        action_points += 1
    if len(str(value.get("benefits") or "").strip()) >= 5:
        action_points += 2
    score += action_points
    if registration_url:
        reasons.append("已有可访问的报名/申请入口")
    if deadline and deadline >= current:
        reasons.append("报名截止日期尚未到")
    elif submission_deadline and submission_deadline >= current:
        reasons.append("作品提交截止日期尚未到")
    elif not deadline:
        reasons.append("报名截止日期待核实")

    trust_points = {"official": 8, "association": 7, "platform": 5, "trusted": 5, "community": 3}
    trust = max((trust_points.get(level, 1) for level in trust_levels), default=1)
    domains = {
        str(source.get("url") or "").split("/")[2].lower().removeprefix("www.")
        for source in value.get("sources", []) if isinstance(source, dict) and str(source.get("url") or "").startswith(("https://", "http://"))
    }
    if len(domains) >= 2:
        trust = min(10, trust + 2)
        reasons.append("多个独立来源交叉印证")
    score += trust
    if trust >= 7:
        reasons.append("来源可信度较高")

    fit_points = 0
    if delivery == "offline":
        fit_points += 4
        reasons.append("线下活动，优先于纯线上")
    elif delivery == "hybrid":
        fit_points += 2
    if country == "overseas" and any(_has(scope + " " + text, term) for term in _GLOBAL_TERMS):
        fit_points += 4
        reasons.append("明确面向全球参与者开放")
    if any(city in location for city in _GBA_CITIES):
        fit_points += 4 if "深圳" in location else 3
        reasons.append("位于粤港澳大湾区")
    elif any(city in location for city in _CHINA_CITIES):
        fit_points += 2
        reasons.append("中国境内活动")
    if value.get("hardware_exhibition_status") == "yes":
        fit_points += 3
        reasons.append("明确支持硬件/实物展示")
    score += min(10, fit_points)

    penalties: list[str] = []
    if is_github_repository_url(str(value.get("canonical_url") or "")):
        score = 0
        penalties.append("这是代码仓库，不是活动机会")
    elif country == "overseas" and delivery == "offline":
        score -= 28
        penalties.append("海外线下活动，不属于国内优先范围")
    elif country == "overseas" and delivery in {"online", "hybrid"} and not any(_has(scope + " " + text, term) for term in _GLOBAL_TERMS):
        score -= 12
        penalties.append("海外线上活动，未证明对全球参与者开放")
    if any(_has(text, term) for term in _LOW_RELEVANCE_TERMS) and not any(
        label in domain_hits for label in ("机器人与具身智能", "AI与智能体", "硬件与智能制造")
    ) and not commercial_hits:
        score -= 15
        penalties.append("内容偏游戏、刷题或泛编程，缺少产业回报")
    actionable = bool(registration_url.startswith(("https://", "http://")) or (deadline and deadline >= current) or (submission_deadline and submission_deadline >= current) or (event_start and event_start >= current))
    if not domain_hits and not commercial_hits and not actionable:
        score -= 18
        penalties.append("与目标科技领域及商业收益关联较弱")
    if category == "open_source" and not any(_has(text, term) for term in ("挑战赛", "贡献者", "征集", "招募", "challenge", "contributor", "申请")):
        score -= 10
        penalties.append("开源条目缺少明确的活动招募或参与机制")
    if penalties:
        reasons.extend(penalties)

    score = max(0, min(100, int(round(score))))
    if score >= 60:
        level, label = "high", "高价值"
    elif score >= 55:
        level, label = "strong", "值得优先关注"
    elif score >= 45:
        level, label = "watch", "可关注"
    elif score >= 30:
        level, label = "low", "低优先级"
    else:
        level, label = "irrelevant", "低相关"

    return {
        "value_score": score,
        "priority_score": score,
        "value_level": level,
        "value_label": label,
        "value_reasons": reasons[:8],
        "short_summary": compact_opportunity_summary(value),
        "domain_matches": domain_hits,
        "commercial_signals": commercial_hits,
    }
