from __future__ import annotations

import re
from datetime import date

from .config import Source
from .models import FetchedDocument
from .page_quality import non_event_reason, directory_without_evidence
from .identity import (
    canonical_event_title, is_generic_page_title, is_github_repository_url,
    opportunity_identity_base_key, opportunity_identity_key,
)
RELEVANCE_TERMS = (
    "robot", "robotics", "humanoid", "embodied ai", "physical ai", "robot arm",
    "machine vision", "automation", "industrial ai", "hardware", "embedded",
    "edge ai", "iot", "autonomous", "manipulation", "agent", "artificial intelligence",
    " ai ", "open source", "developer", "maker", "manufacturing", "智能机器人",
    "具身智能", "人形机器人", "机器人", "智能硬件", "嵌入式", "边缘计算", "机器视觉",
    "自动化", "开发者", "人工智能", "智能制造", "开源", "openharmony", "atomgit", "gitee", "openlet", "昇腾", "代码贡献", "系统移植", "大模型", "多模态", "ai4s", "芯片", "物联网", "传感器", "电子设计", "软件工程", "操作系统", "应用开发", "编程", "工业设计", "机械设计", "产品设计", "3d打印", "opc", "科技创新", "硬科技",
)
CATEGORY_TERMS = {
    "hackathon": ("hackathon", "黑客松", "雾客松"),
    "competition": ("competition", "contest", "challenge", "robotics competition", "robocup",
                    "world championship", "world cup", "竞赛", "大赛", "挑战赛", "比赛", "杯"),
    "industry_challenge": ("industry challenge", "corporate challenge", "企业命题", "产业命题", "真实命题"),
    "expo": ("expo", "exhibition", "trade show", "fair", "展会", "博览会", "展览"),
    "forum": ("conference", "forum", "summit", "congress", "workshop", "meetup", "大会", "论坛", "峰会", "研讨会", "工作坊", "沙龙", "交流会"),
    "demo_day": ("demo day", "pitch day", "roadshow", "showcase", "路演", "成果展演", "展示日"),
    "incubation": ("accelerator", "incubator", "incubation", "venture builder", "孵化", "加速营", "创业营", "投资"),
    "media_call": ("call for entries", "call for projects", "award submission", "征集", "作品征集", "媒体征集"),
    "open_source": ("open source", "open-source", "github", "maintainer", "开源社区", "贡献者"),
    "internship": ("internship", "intern", "careers", "career", "jobs", "job openings", "recruitment", "graduate program", "实习", "校招", "招聘", "职位", "岗位"),
}
EVENT_TERMS = tuple(term for terms in CATEGORY_TERMS.values() for term in terms)
REGISTRATION_START_HINTS = (
    "报名开始", "报名启动", "报名开启", "开始报名", "报名起始", "申请开始",
    "申请开放", "注册开始", "registration opens", "registration open", "registration start",
    "applications open", "application opens", "apply from", "registration begins",
)
REGISTRATION_DEADLINE_HINTS = (
    "apply by", "applications close", "application closes", "registration closes",
    "application deadline", "registration deadline", "报名截止", "申请截止",
    "申报截止", "报名截至", "报名结束",
)
SUBMISSION_DEADLINE_HINTS = (
    "submission closes", "submit by", "submission deadline", "作品提交截止",
    "提交作品截止", "提交截止", "作品截止", "提交截至", "作品征集截止", "投稿截止", "征集截止",
)
# Generic deadline labels are not proof of registration.
DEADLINE_HINTS = REGISTRATION_DEADLINE_HINTS + SUBMISSION_DEADLINE_HINTS + ("deadline", "截止日期", "征集截止")
EVENT_DATE_HINTS = (
    "活动时间", "比赛时间", "赛事时间", "举办时间", "活动日期", "比赛日期", "赛事日期",
    "开始时间", "举行时间", "展会时间", "路演时间", "论坛时间", "大会时间", "决赛时间", "时间",
    "活动将于", "比赛将于", "赛事将于", "将于", "举行于", "举办于",
    "event date", "event dates", "event starts", "starts on", "takes place",
    "will take place", "held on", "scheduled for", "event period",
)
EVENT_DATE_RANGE_HINTS = (
    "活动时间", "比赛时间", "赛事时间", "举办时间", "活动日期", "比赛日期", "赛事日期",
    "开始时间", "举行时间", "展会时间", "路演时间", "论坛时间", "大会时间", "决赛时间", "时间",
)
PUBLISH_DATE_HINTS = ("发布时间", "发布日期", "更新日期", "发布于", "更新于", "published on", "posted on", "last updated")
RESULT_DATE_HINTS = (
    "结果公布", "结果公示", "评审结果公布", "评审结果公示", "入围名单公布",
    "获奖名单公布", "录取结果公布", "名单公布时间", "结果发布日期", "公布结果",
    "公布名单", "结果通知时间", "results announced", "result announcement",
    "winners announced", "shortlist announcement", "decision notification",
)
ELIGIBILITY_HINTS = (
    "参赛对象", "报名对象", "参赛资格", "报名资格", "参与对象", "申请对象", "面向对象",
    "适用对象", "申请资格", "eligibility", "who can apply", "who can participate",
)
BENEFIT_TERMS = (
    "奖金", "奖品", "奖金池", "孵化", "投资", "导师", "实习", "曝光", "赞助",
    "展位申请", "参展报名", "产业对接", "资源对接", "资金支持", "项目扶持",
    "prize", "award", "cash prize", "grant", "funding", "incubation",
    "investment", "mentorship", "exposure", "showcase", "sponsorship",
)
STRONG_BENEFIT_TERMS = (
    "奖金", "奖品", "奖金池", "孵化支持", "项目孵化", "投资支持", "资金支持",
    "导师支持", "实习机会", "曝光机会", "展位申请", "参展报名", "赞助",
    "cash prize", "grant", "funding", "incubation", "mentorship", "internship", "sponsorship",
)
REGISTRATION_SIGNAL_TERMS = (
    "报名截止", "报名入口", "报名通道", "立即报名", "报名启动", "报名开启",
    "申请入口", "立即申请", "参赛报名", "作品提交", "提交作品", "征集通知",
    "招募计划", "参赛通知", "报名方式", "报名须知", "registration deadline",
    "application deadline", "call for entries", "call for projects", "apply now", "register now",
)
MAINLAND_LOCATION_TERMS = (
    "深圳市", "珠海市", "广州市", "东莞市", "佛山市", "杭州市", "南京市", "苏州市",
    "成都市", "武汉市", "合肥市", "青岛市", "厦门市", "福州市", "长沙市", "郑州市",
    "西安市", "重庆市", "天津市", "北京市", "上海市", "哈尔滨市", "沈阳市", "大连市",
    "南昌市", "济南市", "贵阳市", "昆明市", "南宁市", "海口市", "三亚市",
    "深圳", "珠海", "广州", "东莞", "佛山", "杭州", "南京", "苏州", "成都", "武汉",
    "合肥", "青岛", "厦门", "福州", "长沙", "郑州", "西安", "重庆", "天津", "北京",
    "上海", "哈尔滨", "沈阳", "大连", "南昌", "济南", "贵阳", "昆明", "南宁", "海口",
    "三亚", "广东省", "浙江省", "江苏省", "四川省", "湖北省", "安徽省", "山东省",
    "福建省", "湖南省", "河南省", "陕西省",
)
LOCATION_HINTS = (
    "比赛地点", "赛事地点", "活动地点", "举办地点", "决赛地点", "线下地点",
    "举办地", "活动地址", "比赛地址", "地点", "地址", "venue", "location",
    "held in", "will be held in", "takes place in", "held at", "会展中心",
    "会议展览中心", "展览中心", "展馆", "举行", "举办",
)
NON_MAINLAND_LOCATION_TERMS = (
    ("Hong Kong", "香港"), ("Macau", "澳门"), ("Macao", "澳门"), ("Taiwan", "台湾"),
    ("香港", "香港"), ("澳门", "澳门"), ("台湾", "台湾"),
)
MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
DATE_PATTERNS = (
    re.compile(r"(?P<y>20\d{2})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})"),
    re.compile(r"(?P<y>20\d{2})\s*年\s*(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*日?"),
    re.compile(r"(?P<mon>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(?P<d>\d{1,2})(?:,)?\s+(?P<y>20\d{2})", re.I),
)


def _valid_date(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _date_near_hints(text: str, hints: tuple[str, ...], avoid_hints: tuple[str, ...] = ()) -> str | None:
    """Accept only an explicit event-date label immediately preceding the date.

    A competition title near a page publication timestamp is not evidence of the
    event date. The label must precede the date, the intervening text must be
    short, and publication/registration/submission labels take precedence.
    """
    lowered = text.lower()
    hint_positions = [
        (match.start(), hint)
        for hint in hints
        for match in re.finditer(re.escape(hint), lowered, re.I)
    ]
    avoid_positions = [
        (match.start(), hint)
        for hint in avoid_hints
        for match in re.finditer(re.escape(hint), lowered, re.I)
    ]
    if not hint_positions:
        return None

    matches = []
    for pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            candidates = []
            for position, hint in hint_positions:
                if position > match.start():
                    continue
                gap = match.start() - (position + len(hint))
                if gap < 0 or gap > 90:
                    continue
                bridge = text[position + len(hint):match.start()]
                if re.search(r"发布时间|发布日期|更新日期|发布于|报名|申请|注册|提交|投稿|截止|结束|征集", bridge, re.I):
                    continue
                if len(bridge.strip()) > 55:
                    continue
                if any(
                    avoid_position <= position < avoid_position + len(avoid_hint)
                    for avoid_position, avoid_hint in avoid_positions
                ):
                    continue
                candidates.append((gap, position))
            if not candidates:
                continue
            target_distance, hint_position = min(candidates)
            nearby_avoids = [
                position for position, _ in avoid_positions
                if abs(position - match.start()) <= 120
            ]
            if nearby_avoids and min(abs(position - match.start()) for position in nearby_avoids) <= target_distance:
                continue
            try:
                month = MONTHS[match.group("mon").lower()[:3]] if match.groupdict().get("mon") else int(match.group("m"))
                parsed = _valid_date(int(match.group("y")), month, int(match.group("d")))
                if parsed:
                    matches.append((target_distance, match.start(), parsed))
            except (ValueError, KeyError):
                continue
    return min(matches, key=lambda item: (item[0], item[1]))[2] if matches else None


REGISTRATION_RANGE_HINTS = ("报名时间", "报名及作品提交时间", "报名及提交作品时间", "报名及作品提交截止时间", "参赛报名", "报名&提交作品", "报名与作品提交", "registration period")
SUBMISSION_RANGE_HINTS = ("作品提交", "提交作品时间", "作品征集时间", "报名及作品提交时间", "报名及提交作品时间")

def _labeled_range(text, hints):
    # A partial second date may inherit only the explicitly stated first year/month.
    label = "|".join(re.escape(h) for h in sorted(hints,key=len,reverse=True))
    pattern = re.compile(r"(?:" + label + r")\s*[:：]?\s*(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日(?:\s*\d{1,2}[:：]\d{2}(?::\d{2})?)?\s*(?:—|–|至|到|~|～|-)\s*(?:(20\d{2})\s*年\s*)?(?:(\d{1,2})\s*月\s*)?(\d{1,2})\s*日",re.I)
    for match in pattern.finditer(text):
        year,month,day,endyear,endmonth,endday=match.groups()
        start=_valid_date(int(year),int(month),int(day))
        end=_valid_date(int(endyear or year),int(endmonth or month),int(endday))
        if start and end and start<=end:
            return start,end
    return None

def parse_registration_start_date(text: str) -> str | None:
    """Extract only an explicitly labeled opening or registration range."""
    period = _labeled_range(text, REGISTRATION_RANGE_HINTS)
    return _labeled_deadline(text, REGISTRATION_START_HINTS) or (period[0] if period else None)


def _labeled_deadline(text: str, hints: tuple[str, ...]) -> str | None:
    """Only associate a full date with its own explicit, preceding label."""
    matches = []
    for pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            prefix = text[max(0, match.start() - 100):match.start()]
            for hint in hints:
                label = re.search(re.escape(hint) + r"\s*(?:(?:时间|日期|为|至|到|于|is|on|at|by)\s*){0,3}[:：]?\s*$", prefix, re.I)
                if not label:
                    continue
                try:
                    month = MONTHS[match.group("mon").lower()[:3]] if match.groupdict().get("mon") else int(match.group("m"))
                    parsed = _valid_date(int(match.group("y")), month, int(match.group("d")))
                    if parsed:
                        matches.append((match.start(), parsed))
                except (ValueError, KeyError):
                    continue
    return min(matches)[1] if matches else None


def parse_explicit_deadline(text: str) -> str | None:
    """Registration deadline only; submission and ambiguous labels are excluded."""
    period = _labeled_range(text, REGISTRATION_RANGE_HINTS)
    return _labeled_deadline(text, REGISTRATION_DEADLINE_HINTS + ("报名及作品提交截止", "报名及提交作品截止")) or (period[1] if period else None)


def parse_submission_deadline(text: str) -> str | None:
    period = _labeled_range(text, SUBMISSION_RANGE_HINTS)
    return _labeled_deadline(text, SUBMISSION_DEADLINE_HINTS + ("报名及作品提交截止", "报名及提交作品截止")) or (period[1] if period else None)


def parse_event_start_date(text: str) -> str | None:
    """Extracts event dates, never publication, registration or submission timestamps."""
    avoid = DEADLINE_HINTS + REGISTRATION_START_HINTS + REGISTRATION_RANGE_HINTS + PUBLISH_DATE_HINTS
    return _date_near_hints(text, EVENT_DATE_HINTS, avoid)


_EVENT_RANGE_SUFFIX = re.compile(
    r"\s*(?:\d{1,2}[:：]\d{2}\s*)?(?:—|–|至|到|~|～|-)\s*"
    r"(?P<end>(?:20\d{2}\s*(?:[-/.]|年)\s*)?(?:\d{1,2}\s*(?:[-/.]|月)\s*)?\d{1,2}\s*日?)"
)


def _date_from_match(match: re.Match[str]) -> str | None:
    try:
        month = MONTHS[match.group("mon").lower()[:3]] if match.groupdict().get("mon") else int(match.group("m"))
        return _valid_date(int(match.group("y")), month, int(match.group("d")))
    except (ValueError, KeyError):
        return None


def _parse_full_date(value: str) -> str | None:
    for pattern in DATE_PATTERNS:
        match = pattern.fullmatch(value.strip())
        if match:
            return _date_from_match(match)
    return None


def parse_event_date_range(text: str) -> tuple[str, str] | None:
    start_date = parse_event_start_date(text)
    if not start_date:
        return None
    start = date.fromisoformat(start_date)
    for pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            if _date_from_match(match) != start_date:
                continue
            range_match = _EVENT_RANGE_SUFFIX.match(text[match.end():match.end() + 40])
            if not range_match:
                continue
            end_text = range_match.group("end").strip()
            end_date = _parse_full_date(end_text)
            if not end_date:
                partial = re.fullmatch(r"(?P<month>\d{1,2})\s*[-/.月]\s*(?P<day>\d{1,2})\s*日?", end_text)
                if partial:
                    end_date = _valid_date(start.year, int(partial.group("month")), int(partial.group("day")))
                else:
                    partial = re.fullmatch(r"(?P<day>\d{1,2})\s*日?", end_text)
                    if partial:
                        end_date = _valid_date(start.year, start.month, int(partial.group("day")))
            if end_date and end_date >= start_date:
                return start_date, end_date
    return None


def _event_range_quote(text: str, start_date: str) -> str:
    for pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            if _date_from_match(match) != start_date:
                continue
            range_match = _EVENT_RANGE_SUFFIX.match(text[match.end():match.end() + 40])
            if range_match:
                return text[max(0, match.start() - 30):match.end() + range_match.end()]
    return ""


def parse_result_date(text: str) -> str | None:
    """Extract a result announcement date only when the page explicitly labels it."""
    return _labeled_deadline(text, RESULT_DATE_HINTS)


def _extract_labeled_value(text: str, labels: tuple[str, ...]) -> str:
    label = "|".join(re.escape(item) for item in sorted(labels, key=len, reverse=True))
    match = re.search(r"(?:" + label + r")\s*[:：]\s*([^。；;\n]{2,90})", text or "", re.I)
    if not match:
        return ""
    value = re.sub(r"\s+", " ", match.group(1)).strip(" ，,；;。")
    return value[:100]


def _extract_edition(text: str) -> str:
    match = re.search(r"(?:20\d{2}\s*年?\s*)?第\s*\d+\s*(?:届|季|期|轮)|\bSeason\s*\d+\b|\bS\d+\b", text or "", re.I)
    if match:
        return match.group(0).strip()[:60]
    year = re.search(r"20\d{2}", text or "")
    return year.group(0) if year else ""


def _extract_timezone(text: str) -> str:
    if re.search(r"北京时间|中国标准时间|Asia/Shanghai", text or "", re.I):
        return "Asia/Shanghai"
    match = re.search(r"\b(?:UTC|GMT)\s*([+-]\d{1,2}(?::?\d{2})?)\b", text or "", re.I)
    return "UTC" + match.group(1) if match else ""


def _date_precision(value: str, fallback: str = "unknown") -> str:
    if fallback in {"minute", "hour", "day", "month", "year"}:
        return fallback
    if re.search(r"T\d{2}:\d{2}|\b\d{1,2}:\d{2}\b", value or ""):
        return "minute"
    if re.match(r"^20\d{2}-\d{2}-\d{2}$", value or ""):
        return "day"
    if re.match(r"^20\d{2}-\d{2}$", value or ""):
        return "month"
    if re.match(r"^20\d{2}$", value or ""):
        return "year"
    return "unknown"


def _extract_after_hint(text: str, hints: tuple[str, ...], limit: int = 260) -> str:
    lowered = text.lower()
    positions = [(lowered.find(hint.lower()), hint) for hint in hints if lowered.find(hint.lower()) >= 0]
    if not positions:
        return ""
    position, _ = min(positions, key=lambda item: item[0])
    snippet = re.sub(r"\s+", " ", text[position:position + limit]).strip()
    parts = re.split(r"(?<=[。！？!?])\s*|[；;]", snippet, maxsplit=1)
    return (parts[0] if parts else snippet)[:240].strip()


def extract_eligibility(text: str) -> str:
    return _extract_after_hint(text, ELIGIBILITY_HINTS)


def extract_benefits(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text)
    matches: list[tuple[int, str]] = []
    for term in BENEFIT_TERMS:
        for match in re.finditer(re.escape(term), normalized, re.I):
            start = max(0, match.start() - 90)
            end = min(len(normalized), match.end() + 110)
            left_breaks = [normalized.rfind(mark, start, match.start()) for mark in ("。", "；", ";", "!", "?")]
            left_break = max(left_breaks, default=-1)
            if left_break >= start:
                start = left_break + 1
            right_breaks = [
                position for mark in ("。", "；", ";", "!", "?")
                if (position := normalized.find(mark, match.end(), end)) >= 0
            ]
            if right_breaks:
                end = min(right_breaks)
            snippet = normalized[start:end].strip(" \t,，:：;；")
            if snippet:
                matches.append((match.start(), snippet[:220]))
    snippets: list[str] = []
    for _, snippet in sorted(matches, key=lambda item: item[0]):
        if not any(snippet in existing or existing in snippet for existing in snippets):
            snippets.append(snippet)
        if len(snippets) >= 3:
            break
    return "；".join(snippets)[:500]


GENERIC_PAGE_TERMS = (
    "官网", "官方网站", "首页", "信息平台", "竞赛部", "活动中心",
    "homepage", "home page", "portal", "about us", "overview", "introduction", "简介", "介绍", "概况",
)


LOCATION_CITY_MAP = (
    ("深圳市", "深圳"), ("深圳", "深圳"), ("珠海市", "珠海"), ("珠海", "珠海"),
    ("广州市", "广州"), ("广州", "广州"), ("东莞市", "东莞"), ("东莞", "东莞"),
    ("佛山市", "佛山"), ("佛山", "佛山"), ("杭州市", "杭州"), ("杭州", "杭州"),
    ("南京市", "南京"), ("南京", "南京"), ("苏州市", "苏州"), ("苏州", "苏州"),
    ("成都市", "成都"), ("成都", "成都"), ("武汉市", "武汉"), ("武汉", "武汉"),
    ("合肥市", "合肥"), ("合肥", "合肥"), ("青岛市", "青岛"), ("青岛", "青岛"),
    ("厦门市", "厦门"), ("厦门", "厦门"), ("福州市", "福州"), ("福州", "福州"),
    ("长沙市", "长沙"), ("长沙", "长沙"), ("郑州市", "郑州"), ("郑州", "郑州"),
    ("西安市", "西安"), ("西安", "西安"), ("重庆市", "重庆"), ("重庆", "重庆"),
    ("天津市", "天津"), ("天津", "天津"), ("北京市", "北京"), ("北京", "北京"),
    ("上海市", "上海"), ("上海", "上海"), ("哈尔滨市", "哈尔滨"), ("哈尔滨", "哈尔滨"),
    ("沈阳市", "沈阳"), ("沈阳", "沈阳"), ("大连市", "大连"), ("大连", "大连"),
    ("南昌市", "南昌"), ("南昌", "南昌"), ("济南市", "济南"), ("济南", "济南"),
    ("贵阳市", "贵阳"), ("贵阳", "贵阳"), ("昆明市", "昆明"), ("昆明", "昆明"),
    ("南宁市", "南宁"), ("南宁", "南宁"), ("海口市", "海口"), ("海口", "海口"),
    ("三亚市", "三亚"), ("三亚", "三亚"),
    ("Hong Kong", "香港"), ("香港", "香港"), ("Macau", "澳门"), ("Macao", "澳门"), ("澳门", "澳门"),
    ("Taiwan", "台湾"), ("台湾", "台湾"), ("San Jose", "San Jose"), ("Las Vegas", "Las Vegas"),
    ("Hannover", "Hannover"), ("Munich", "Munich"), ("Detroit", "Detroit"), ("Tokyo", "Tokyo"),
    ("Singapore", "Singapore"), ("Seoul", "Seoul"), ("London", "London"), ("Paris", "Paris"),
    ("New York", "New York"), ("Berlin", "Berlin"), ("Amsterdam", "Amsterdam"),
    ("Toronto", "Toronto"), ("Vancouver", "Vancouver"), ("Melbourne", "Melbourne"), ("Sydney", "Sydney"),
)

LOCATION_CAPTURE_PATTERNS = (
    re.compile(r"(?:比赛|赛事|活动|决赛|展会|大会|会议|举办)?\s*(?:地点|地址)\s*[:：]?\s*([^。；;\n]{1,100})", re.I),
    re.compile(r"(?:venue|location)\s*[:：]\s*([^.;\n]{1,100})", re.I),
    re.compile(r"(?:将在|将于|于|在)\s*([^。；;\n]{2,80}?)\s*(?:举行|举办|召开|开幕)", re.I),
    re.compile(r"(?:will be held|takes place|held)\s+(?:in|at)\s+([^.;\n]{2,100})", re.I),
)
def _city_from_segment(segment: str) -> str | None:
    lowered = segment.lower()
    matches: list[tuple[int, int, str]] = []
    for term, label in LOCATION_CITY_MAP:
        position = lowered.find(term.lower())
        if position >= 0:
            matches.append((position, -len(term), label))
    return min(matches)[2] if matches else None

def extract_geography(text: str, _source: Source | None = None) -> str:
    """Return only an explicitly evidenced event venue; source region is not a venue."""
    lowered = (text or "").lower()
    locations: list[str] = []
    for pattern in LOCATION_CAPTURE_PATTERNS:
        for match in pattern.finditer(text or ""):
            segment = match.group(1)
            if re.search(r"主办方|主办单位|承办方|承办单位|总部|organizer|headquarters|sponsor", segment, re.I):
                continue
            city = _city_from_segment(segment)
            if city and city not in locations:
                locations.append(city)
    return " / ".join(locations) if locations else "地点待核实"


def extract_participation_scope(text: str) -> str:
    lowered = (text or "").lower()
    if any(term in lowered for term in ("面向全球", "全球开放", "全球开发者", "全球参赛", "worldwide", "global applicants", "global developers", "open to all countries")):
        return "全球"
    if any(term in lowered for term in ("中国大陆地区", "仅限中国大陆", "中国境内", "全国范围", "全国高校", "全国各地", "面向全国", "mainland china", "nationwide")):
        return "中国大陆 / 全国"
    return ""


def extract_event_organizer(text: str) -> str:
    patterns = (
        r"(?:主办单位|主办方|主办机构|组织单位)\s*[:：]\s*([^。；;\n]{2,100})",
        r"(?:organized by|organizer)\s*[:：]?\s*([^.;\n]{2,100})",
    )
    for pattern in patterns:
        match = re.search(pattern, text or "", flags=re.I)
        if match:
            value = re.sub(r"\s+", " ", match.group(1)).strip(" ，,；;。")
            # Page-body extraction can swallow every following organizer/agenda field.
            # Such a concatenated fragment is not a reliable identity signal.
            if len(value) > 80 or re.search(r"联合主办|论坛主办|承办单位|协办单位|指导单位|支持单位|组织单位|活动议程|大会日程", value):
                return ""
            return value[:100]
    return ""


def extract_organizer_location(text: str) -> str:
    patterns = (
        r"(?:主办方|主办单位|组织单位|organizer).{0,30}?(?:位于|总部位于|总部设在|located in|based in)\s*([^。；;\n]{2,60})",
        r"(?:总部所在地|总部地址)\s*[:：]\s*([^。；;\n]{2,60})",
        r"(?:headquartered in|headquarters in)\s*([^.;\n]{2,60})",
    )
    for pattern in patterns:
        match = re.search(pattern, text or "", flags=re.I)
        if match:
            city = _city_from_segment(match.group(1))
            if city:
                return city
    return ""


def _contains_term(text: str, term: str) -> bool:
    lowered_term = term.lower()
    if re.fullmatch(r"[a-z0-9]+(?:[ -][a-z0-9]+)*", lowered_term):
        pattern = r"(?<![a-z0-9])" + re.escape(lowered_term).replace(r"\ ", r"\s+") + r"(?![a-z0-9])"
        return re.search(pattern, text.lower()) is not None
    return lowered_term in text.lower()

def classify_opportunity(text: str) -> str:
    lowered = text.lower()
    for category in ("hackathon", "competition", "industry_challenge", "expo", "forum",
                     "demo_day", "incubation", "media_call", "open_source", "internship"):
        if any(_contains_term(lowered, term) for term in CATEGORY_TERMS[category]):
            return category
    return "other"


ONLINE_FORMAT_TERMS = (
    "线上初赛", "线上决赛", "线上比赛", "线上赛事", "线上举行", "线上举办", "线上进行",
    "线上活动", "线上参赛", "线上参与", "线上评审", "线上黑客松", "全程线上",
    "online competition", "online event", "virtual event", "virtual hackathon",
    "remote competition", "remote event", "held online", "online final", "online preliminary",
)
OFFLINE_FORMAT_TERMS = (
    "线下初赛", "线下决赛", "线下比赛", "线下赛事", "线下举行", "线下举办", "线下活动",
    "线下路演", "线下黑客松", "现场比赛", "现场决赛", "现场路演", "现场展示",
    "现场答辩", "现场演示", "in-person", "in person", "onsite", "on-site",
    "offline competition", "offline event", "held in person",
)


def extract_delivery_format(text: str, _geography: str = "") -> str:
    lowered = re.sub(r"\s+", " ", text.lower())
    online = any(term in lowered for term in ONLINE_FORMAT_TERMS) or bool(
        re.search(r"\bonline\s+(?:robotics\s+)?(?:competition|challenge|hackathon|contest|tournament|event)\b", lowered)
    )
    offline = any(term in lowered for term in OFFLINE_FORMAT_TERMS) or bool(
        re.search(r"\b(?:offline|in-person|onsite|on-site)\s+(?:robotics\s+)?(?:competition|challenge|hackathon|contest|event)\b", lowered)
    )
    return "hybrid" if online and offline else "offline" if offline else "online" if online else "unknown"


def _field_evidence(document, structured, values, source_text):
    """Store traceable rule inputs rather than treating a summary as proof of every field."""
    result = []
    def add(field, value, quote, method="text_rule"):
        if value and quote:
            result.append({"field": field, "value": value, "quote": quote[:500],
                           "method": method, "url": document.metadata.get("evidence_url") or document.url})
    add("title", values["title"], document.title, "page_title")
    for field in ("event_location", "delivery_format", "organizer"):
        if structured.get(field) and structured.get(field) != "unknown":
            add(field, values.get(field), str(structured[field]), structured.get("structured_method", "jsonld"))
    if structured.get("event_end") and values.get("event_end_date"):
        add("event_end_date", values["event_end_date"], str(structured["event_end"]), structured.get("structured_method", structured.get("source_method", "structured_event")))
    elif values.get("event_end_date"):
        event_range = parse_event_date_range(source_text)
        if event_range and event_range[1] == values["event_end_date"]:
            add("event_end_date", values["event_end_date"], _event_range_quote(source_text, event_range[0]))
    for field, key in (("registration_start", "registration_start"),
                       ("deadline", "registration_deadline"),
                       ("submission_deadline", "submission_deadline"),
                       ("registration_url", "registration_url")):
        if structured.get(key) and values.get(field):
            add(field, values[field], str(structured[key]),
                structured.get("structured_method", structured.get("source_method", "structured_event")))
    date_fields = (("start_date", EVENT_DATE_HINTS, parse_event_start_date),
                   ("registration_start", REGISTRATION_START_HINTS + REGISTRATION_RANGE_HINTS, parse_registration_start_date),
                   ("deadline", REGISTRATION_DEADLINE_HINTS + REGISTRATION_RANGE_HINTS, parse_explicit_deadline),
                   ("submission_deadline", SUBMISSION_DEADLINE_HINTS + SUBMISSION_RANGE_HINTS, parse_submission_deadline),
                   ("result_date", RESULT_DATE_HINTS, parse_result_date))
    for field, hints, parser in date_fields:
        value = values.get(field)
        if not value:
            continue
        for hint in hints:
            for match in re.finditer(re.escape(hint), source_text, re.I):
                excerpt = source_text[max(0, match.start()-80):match.end()+180]
                if parser(excerpt) == value:
                    add(field, value, excerpt)
                    break
            if any(record["field"] == field for record in result):
                break
    if not structured.get("event_location") and values.get("event_location") not in ("", "地点待核实"):
        for pattern in LOCATION_CAPTURE_PATTERNS:
            for match in pattern.finditer(source_text):
                if extract_geography(match.group(0)) not in ("", "地点待核实"):
                    add("event_location", extract_geography(match.group(0)), match.group(0))
    if structured.get("delivery_format", "unknown") == "unknown":
        for terms, mode in ((ONLINE_FORMAT_TERMS, "online"), (OFFLINE_FORMAT_TERMS, "offline")):
            for term in terms:
                match = re.search(re.escape(term), source_text, re.I)
                if match:
                    add("delivery_format", mode, match.group(0))
                    break
    if not structured.get("organizer") and values.get("identity_organizer"):
        organizer = values["identity_organizer"]
        if organizer in source_text:
            add("organizer", organizer, organizer)
    return result


def extract_opportunity(document: FetchedDocument, source: Source) -> dict | None:
    if non_event_reason(document) or document.metadata.get("candidate_eligible") is False:
        return None
    structured = document.metadata.get("structured_event") or {}
    combined = f" {document.title} {document.snippet} {document.text} ".lower()
    title_and_snippet = f" {document.title} {document.snippet} ".lower()
    source_text = " ".join((document.title, document.snippet, document.text))
    raw_title = str(structured.get("title") or document.title)
    canonical_title = canonical_event_title(raw_title, source_text)
    if not canonical_title:
        return None

    matched = sorted({term for term in RELEVANCE_TERMS if term in combined})
    primary_category = classify_opportunity(title_and_snippet)
    category = primary_category if primary_category != "other" else classify_opportunity(combined)
    if (category == "other" or structured.get("structured_method") == "public_aggregator_index") and structured.get("category") in CATEGORY_TERMS:
        category = str(structured["category"])
    scoped_categories = [name for name in CATEGORY_TERMS if name in source.scope.split(",")]
    if primary_category == "other" and len(scoped_categories) == 1 and category in {"competition", "hackathon", "expo", "forum"}:
        category = scoped_categories[0]
    source_key = source.name.split()[0].lower() if source.name.split() else ""
    title_has_event = any(_contains_term(canonical_title.lower(), term) for term in EVENT_TERMS)
    strong_event_signal = (
        bool(structured)
        or document.metadata.get("document_kind") == "event_card"
        or any(_contains_term(title_and_snippet, term) for term in EVENT_TERMS)
        or title_has_event
        or (len(scoped_categories) == 1 and source_key and source_key in title_and_snippet)
    )
    if not matched and category == "other":
        return None
    if not strong_event_signal:
        return None
    # A repository is a project resource, not an event listing.
    if is_github_repository_url(document.url):
        return None
    if is_generic_page_title(document.title) and canonical_title == document.title.strip():
        return None
    registration_start = parse_registration_start_date(source_text) or (str(structured.get("registration_start") or "")[:10] or None)
    deadline = parse_explicit_deadline(source_text) or (str(structured.get("registration_deadline") or structured.get("deadline") or "")[:10] or None)
    submission_deadline = parse_submission_deadline(source_text) or (str(structured.get("submission_deadline") or "")[:10] or None)
    event_start = parse_event_start_date(source_text)
    event_range = parse_event_date_range(source_text) if event_start else None
    event_start = event_start or (str(structured.get("event_start", ""))[:10] or None)
    event_end_at = str(structured.get("event_end") or (event_range[1] if event_range else ""))
    event_end_date = event_end_at[:10] or None
    event_start_at = str(structured.get("event_start") or event_start or "")
    event_timezone = str(structured.get("timezone") or _extract_timezone(source_text))
    date_precision = _date_precision(event_start_at, str(structured.get("date_precision") or "unknown"))
    edition = str(structured.get("edition") or _extract_edition(canonical_title + " " + source_text))
    track = str(structured.get("track") or _extract_labeled_value(source_text, ("赛道", "专项赛", "赛项", "方向", "Track", "Category")))
    sub_event = str(structured.get("sub_event") or _extract_labeled_value(source_text, ("赛区", "分赛区", "分站", "分组", "区域赛", "Region")))
    registration_url = str(structured.get("registration_url") or document.metadata.get("registration_url_candidate") or "")
    registration_url_status = "structured" if structured.get("registration_url") else "candidate" if registration_url else "unknown"
    aliases = list(structured.get("aliases") or [])
    aliases.extend((canonical_title, document.title))
    aliases = sorted({str(item).strip() for item in aliases if str(item).strip()})[:30]
    deadline_status = "unknown"
    if deadline:
        deadline_status = "open" if date.fromisoformat(deadline) >= date.today() else "closed"

    event_location = structured.get("event_location") or extract_geography(source_text, source)
    if structured.get("event_location"):
        event_location = " / ".join(dict.fromkeys(_city_from_segment(city) or ("深圳" if city.casefold() == "shenzhen" else city) for city in event_location.split(" / ")))
    delivery_format = structured.get("delivery_format", "unknown")
    if delivery_format == "unknown":
        delivery_format = extract_delivery_format(source_text, event_location)
    if delivery_format == "unknown" and event_location != "地点待核实":
        delivery_format = "offline"
    if delivery_format == "online":
        event_location = ""
    geography = event_location or ("线上活动（无实体举办地）" if delivery_format == "online" else "地点待核实")
    participation_scope = extract_participation_scope(source_text)
    identity_organizer = structured.get("organizer") or extract_event_organizer(source_text)
    organizer_location = extract_organizer_location(source_text)
    organizer = identity_organizer or source.organizer or ("" if source.kind == "search" else source.name)
    result_date = parse_result_date(source_text) or (str(structured.get("result_date") or "")[:10] or None)
    eligibility = extract_eligibility(source_text)
    benefits = extract_benefits(source_text)

    registration_signal = any(term in combined for term in REGISTRATION_SIGNAL_TERMS)
    strong_benefit_signal = any(term in combined for term in STRONG_BENEFIT_TERMS)
    notice_title_signal = any(term in title_and_snippet for term in ("通知", "公告", "征集", "报名", "决赛"))
    actionable_evidence = bool(registration_start or deadline or submission_deadline or result_date or event_start or eligibility or registration_signal or strong_benefit_signal or notice_title_signal)
    # Media RSS feeds are discovery channels, not event calendars. Require an
    # actual date or participation/call-for-entry signal so news stories about
    # funding, product launches and industry commentary do not become events.
    if source.kind == "rss" and source.id.startswith("wechat-") and not (
        registration_start or deadline or submission_deadline or result_date or event_start or registration_signal or notice_title_signal
    ):
        return None
    generic_page_title = is_generic_page_title(document.title)
    if not structured and (directory_without_evidence(document, actionable_evidence) or (generic_page_title and not (registration_start or deadline or submission_deadline or result_date or event_start))):
        return None
    confidence = "high" if title_has_event and deadline else "medium" if structured or (strong_event_signal and matched and (actionable_evidence or not generic_page_title)) else "low"
    if confidence == "low":
        return None

    summary = document.snippet.strip() or document.text[:500].strip()
    identity_base_key = opportunity_identity_base_key(canonical_title, source_text)
    identity_key = opportunity_identity_key(identity_organizer, category, canonical_title, source_text)
    if structured.get('identifier') or structured.get('event_start'):
        # Publisher IDs survive rescheduling; otherwise keep recurring same-name dates separate.
        import hashlib
        from .identity import identity_group_key
        material = 'schema-event-id|' + structured['identifier'] if structured.get('identifier') else identity_base_key + '|' + structured['event_start'][:10]
        identity_base_key = hashlib.sha256(material.encode()).hexdigest()
        identity_key = identity_group_key(identity_base_key, identity_organizer)
    fingerprint = identity_key
    field_evidence = _field_evidence(document, structured, {"title": canonical_title, "event_location": event_location, "delivery_format": delivery_format, "organizer": organizer, "identity_organizer": identity_organizer, "start_date": event_start, "event_end_date": event_end_date, "registration_start": registration_start, "deadline": deadline, "submission_deadline": submission_deadline, "registration_url": registration_url, "result_date": result_date}, source_text)

    return {
        "title": canonical_title[:500],
        "source_title": document.title[:500],
        "summary": summary[:1200],
        "category": category,
        "organizer": organizer,
        "identity_organizer": identity_organizer,
        "identity_base_key": identity_base_key,
        "geography": geography,
        "event_location": event_location,
        "participation_scope": participation_scope,
        "organizer_location": organizer_location,
        "source_region": source.region,
        "delivery_format": delivery_format,
        "start_date": event_start,
        "event_end_date": event_end_date,
        "event_start_at": event_start_at or None,
        "event_end_at": event_end_at or None,
        "event_timezone": event_timezone,
        "date_precision": date_precision,
        "edition": edition,
        "track": track,
        "sub_event": sub_event,
        "aliases": aliases,
        "registration_url": registration_url,
        "registration_url_status": registration_url_status,
        "registration_start": registration_start,
        "identity_key": identity_key,
        "deadline": deadline,
        "submission_deadline": submission_deadline,
        "result_date": result_date,
        "deadline_status": deadline_status,
        "eligibility": eligibility,
        "benefits": benefits,
        "confidence": confidence,
        "tags": matched[:20],
        "evidence_url": document.metadata.get("evidence_url") or document.url,
        "evidence_snippet": summary[:700],
        "review_status": "pending",
        "fingerprint": fingerprint,
        "field_evidence": field_evidence,
    }