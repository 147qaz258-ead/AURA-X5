from __future__ import annotations

import hashlib
import re
import unicodedata


_NOTICE_PREFIXES = ("关于举行", "关于举办", "关于开展", "关于", "通知：", "通知:")
_STAGE_SUFFIXES = (
    "省级层次选拔赛", "省级选拔赛", "全国总决赛", "全国决赛", "区域决赛", "区域赛", "分站赛",
    "赛前线上培训", "赛前培训", "线上培训", "报名启动", "报名开启", "招募开启", "报名通知",
    "报名公告", "报名指南", "报名入口", "报名通道", "申请通知", "申请指南", "申请入口",
    "结果公示", "结果公布", "评审结果", "获奖名单", "入围名单", "决赛安排", "赛程安排",
    "开营通知", "活动通知", "征集通知", "征集公告", "通知公告", "官方公告", "公告", "通知",
    "的通知", "的公告",
)
_GENERIC_TITLES = {
    "2026", "2027", "简介", "赛事简介", "比赛介绍", "活动介绍", "展会介绍", "竞赛活动",
    "竞赛活动列表", "竞赛活动中心", "比赛活动", "官网", "首页", "calendar", "firstcalendar",
    "events", "event", "contestrules", "hardwarecontests", "mobilenavigation", "热招职位",
    "开发者实践", "赛事中心", "活动中心", "竞赛与培训部",
}
_EVENT_KEYWORDS = (
    "大赛", "竞赛", "挑战赛", "黑客松", "博览会", "产业链展", "开发者大会", "大会", "论坛", "峰会",
    "路演", "作品征集", "征集活动", "专项赛", "prize", "hackathon", "challenge", "competition",
    "conference", "summit", "expo", "accelerator", "program", "championship",
)
_TRACK_PATTERNS = (
    r"人形机器人专项赛", r"四足机器人专项赛", r"无人机专项赛", r"机械臂专项赛", r"具身智能专项赛",
    r"(?:AI|人工智能|机器人|智能制造|硬件|软件)[^。；;，,]{0,8}赛道",
)


def normalize_identity_text(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = re.sub(r"\s*(?:·|[-–—])\s*(?:github robotics|modelscope)\s*$", "", text, flags=re.I)
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def is_generic_page_title(title: str) -> bool:
    text = unicodedata.normalize("NFKC", title or "").strip()
    text = re.sub(r"\s*(?:[-–—|｜·])\s*(?:ModelScope|Hackster\.io|GitHub Robotics)\s*$", "", text, flags=re.I).strip()
    normalized = normalize_identity_text(text)
    if normalized in _GENERIC_TITLES:
        return True
    if re.search(r"(?:官网|网站首页|竞赛与培训部|活动列表|赛事列表)$", text):
        return True
    if re.fullmatch(r"(?:20\d{2}|calendar|events?|contest rules|hardware contests|mobile navigation)", text, flags=re.I):
        return True
    return False


def is_github_repository_url(url: str) -> bool:
    from urllib.parse import urlparse

    parsed = urlparse(url or "")
    if (parsed.hostname or "").lower() not in {"github.com", "www.github.com"}:
        return False
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return False
    return parts[0].lower() not in {"topics", "collections", "orgs", "marketplace", "sponsors", "events", "features"}


def _strip_notice_wrappers(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").strip()
    for prefix in _NOTICE_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    text = re.sub(r"[（(](?:合肥|哈尔滨|深圳|杭州|上海|北京|线上|线下|online|offline)[^）)]*[）)]\s*$", "", text, flags=re.I)
    changed = True
    while changed:
        changed = False
        for suffix in sorted(_STAGE_SUFFIXES, key=len, reverse=True):
            if text.lower().endswith(suffix.lower()):
                text = text[:-len(suffix)].rstrip(" \t-—_：:，,。；;")
                changed = True
                break
    return text.strip(" \t-—_：:，,。；;|｜")


def _event_phrase(value: str) -> str | None:
    text = _strip_notice_wrappers(value)
    # Publisher suffixes are not event names; keep the full official competition title.
    text = re.sub(r"\s*[-–—|｜]\s*(?:开放原子大赛|开放原子开源基金会|地平线开发者社区|华为开发者联盟|旋武社区)\s*$", "", text)
    if "专项赛暨" in text and len(text) <= 160:
        return text
    segments = [part.strip() for part in re.split(r"[｜|_]+", text) if part.strip()]
    for segment in reversed(segments):
        cleaned = _strip_notice_wrappers(segment)
        if not cleaned or is_generic_page_title(cleaned):
            continue
        if not any(keyword in cleaned.casefold() for keyword in _EVENT_KEYWORDS):
            continue
        pattern = re.compile(
            r"(?:第[一二三四五六七八九十百零〇0-9]+届)?[A-Za-z0-9\u4e00-\u9fff·&+（）() \-]{2,60}?"
            r"(?:大赛|竞赛|挑战赛|黑客松|博览会|产业链展|开发者大会|大会|论坛|峰会|路演|prize|hackathon|challenge|competition|conference|summit|expo|accelerator|championship)",
            re.I,
        )
        matches = list(pattern.finditer(cleaned))
        if matches:
            phrase = matches[-1].group(0).strip(" -_—，,。；;")
            # Keep a suffix edition/year; the phrase regex otherwise truncates it.
            suffix = cleaned[matches[-1].end():]
            year = re.match(r"\s*[-（(]?\s*(20\d{2})(?:年|[）)])?(?=\s|$|[，,。；;])", suffix)
            if year and year.group(1) not in phrase:
                phrase = f"{phrase} {year.group(1)}"
            edition = re.match(r"\s*(S\d+|第[一二三四五六七八九十百0-9]+届)(?=\s|$|[·：:，,])", suffix, re.I)
            if edition and edition.group(1) not in phrase:
                phrase = f"{phrase} {edition.group(1)}"
            for track_pattern in _TRACK_PATTERNS:
                track = re.search(track_pattern, cleaned, flags=re.I)
                if track and track.group(0) not in phrase:
                    phrase = f"{phrase} {track.group(0)}"
                    break
            return phrase[:160]
        if len(cleaned) >= 4:
            return cleaned[:160]
    return None


def _event_phrase_from_body(text: str) -> str | None:
    body = unicodedata.normalize("NFKC", text or "")
    ddc = re.search(r"\bDDC\s*(20\d{2})\b", body, flags=re.I)
    if ddc and "地瓜机器人黑客松" in body:
        return f"DDC {ddc.group(1)} 地瓜机器人黑客松"
    for pattern in (
        r"(?:赛事名称|活动名称|比赛名称|展会名称|项目名称)\s*[:：]\s*([^。；;\n]{2,100})",
        r"(?:event name|event title|competition name)\s*[:：]\s*([^.;\n]{2,100})",
    ):
        match = re.search(pattern, body, flags=re.I)
        if match:
            phrase = _strip_notice_wrappers(match.group(1))
            if phrase and not is_generic_page_title(phrase):
                return phrase[:160]
    return None


def canonical_event_title(title: str, text: str = "") -> str | None:
    body_phrase = _event_phrase_from_body(text)
    title_phrase = _event_phrase(title)
    if body_phrase and body_phrase.startswith("DDC "):
        return body_phrase
    if body_phrase and (is_generic_page_title(title) or not title_phrase or any(term in (title or "") for term in ("培训", "报名", "通知", "公告"))):
        return body_phrase
    if title_phrase:
        return title_phrase
    if body_phrase:
        return body_phrase
    cleaned = _strip_notice_wrappers(title)
    if not cleaned or is_generic_page_title(cleaned):
        return None
    return cleaned[:160]

def opportunity_identity_base_key(title: str, text: str = "") -> str:
    canonical = canonical_event_title(title, text) or title or "unknown"
    normalized = normalize_identity_text(canonical)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def identity_group_key(base_key: str, organizer: str = "", disambiguator: str = "") -> str:
    normalized_organizer = normalize_identity_text(organizer)
    if normalized_organizer:
        material = f"{base_key}|organizer:{normalized_organizer}"
    elif disambiguator:
        material = f"{base_key}|unresolved:{normalize_identity_text(disambiguator)}"
    else:
        return base_key
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def opportunity_identity_key(organizer: str, category: str, title: str, text: str = "") -> str:
    """Identity ignores source category; edition and track stay in the canonical title."""
    return identity_group_key(opportunity_identity_base_key(title, text), organizer)
