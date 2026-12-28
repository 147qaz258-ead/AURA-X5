"""Extract schema.org Event and public framework-hydration records from static HTML.

No JavaScript execution, login, CAPTCHA bypass, or private API calls are used.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .models import FetchedDocument
from .identity import is_generic_page_title


def _walk(value):
    if isinstance(value, list):
        for item in value:
            yield from _walk(item)
    elif isinstance(value, dict):
        types = value.get("@type", [])
        types = [types] if isinstance(types, str) else types
        if isinstance(types, list) and any(
            isinstance(t, str) and t.rstrip("/").split("/")[-1].endswith("Event")
            and not t.endswith("EventSeries") for t in types
        ):
            yield value
        for key in ("@graph", "itemListElement", "item", "mainEntity", "event", "subEvent"):
            yield from _walk(value.get(key))


def _text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _named(value):
    if isinstance(value, dict):
        for key in ("name", "title", "label", "value", "city", "addressLocality",
                    "locality", "addressRegion", "streetAddress", "address", "venue"):
            if value.get(key) is not None:
                nested = _named(value[key])
                if nested:
                    return nested
        return ""
    if isinstance(value, list):
        return " / ".join(filter(None, (_named(item) for item in value)))[:500]
    return _text(value)


def _key(value):
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def _get(item, *names):
    indexed = {_key(key): value for key, value in item.items()}
    for name in names:
        value = indexed.get(_key(name))
        if value is not None and value != "":
            return value
    return None


def _absolute(base, value):
    raw = _named(value)
    url = urljoin(base, raw)
    parsed = urlparse(url)
    return url if parsed.scheme in ("http", "https") and parsed.netloc else base


def _date_precision(value):
    text = _text(value)
    if not text:
        return "unknown"
    if re.search(r"T\d{2}:\d{2}", text) or re.search(r"\b\d{1,2}:\d{2}\b", text):
        return "minute"
    if re.match(r"^20\d{2}-\d{2}-\d{2}$", text):
        return "day"
    if re.match(r"^20\d{2}-\d{2}$", text):
        return "month"
    if re.match(r"^20\d{2}$", text):
        return "year"
    return "unknown"


def _structured_document(source_id, page_url, item, method, seen):
    title = _named(_get(item, "name", "title", "eventName", "competitionName",
                        "activityName", "contestName", "subject"))
    if not title or len(title) > 500:
        return None
    description = _named(_get(item, "description", "summary", "intro", "content", "brief", "abstract"))
    start = _named(_get(item, "startDate", "start_date", "eventStart", "event_start",
                        "startAt", "start_at", "startTime", "start_time", "eventDate"))
    end = _named(_get(item, "endDate", "end_date", "eventEnd", "event_end",
                      "endAt", "end_at", "endTime", "end_time"))
    registration_start = _named(_get(item, "registrationStart", "registration_start",
                                     "registerStart", "applyStart", "applicationStart"))
    registration_deadline = _named(_get(item, "registrationDeadline", "registration_deadline",
                                        "registrationEnd", "registerEnd", "applyEnd",
                                        "applicationDeadline", "application_deadline"))
    submission_deadline = _named(_get(item, "submissionDeadline", "submission_deadline",
                                      "submitEnd", "workDeadline", "projectSubmissionDeadline"))
    result_date = _named(_get(item, "resultDate", "result_date", "announcementDate",
                              "awardDate", "winnerAnnouncement"))
    organizer = _named(_get(item, "organizer", "host", "sponsor", "organization", "owner"))
    location = _named(_get(item, "location", "venue", "city", "address", "eventLocation"))
    mode = _named(_get(item, "eventAttendanceMode", "deliveryFormat", "eventMode", "format", "online"))
    mode_key = mode.rstrip("/").split("/")[-1].casefold()
    if mode_key in {"onlineeventattendancemode", "online", "virtual"}:
        delivery = "online"
    elif mode_key in {"offlineeventattendancemode", "offline", "onsite", "inperson"}:
        delivery = "offline"
    elif mode_key in {"mixedeventattendancemode", "hybrid", "mixed"}:
        delivery = "hybrid"
    else:
        delivery = "unknown"
    event_url = _absolute(page_url, _get(item, "eventUrl", "detailUrl", "url", "link", "href"))
    registration_url = _absolute(page_url, _get(item, "registrationUrl", "registerUrl",
                                                "applyUrl", "signupUrl", "applicationUrl")) if _get(
        item, "registrationUrl", "registerUrl", "applyUrl", "signupUrl", "applicationUrl"
    ) else ""
    raw_identifier = _named(_get(item, "@id", "eventId", "event_id", "competitionId",
                                 "contestId", "activityId", "uuid", "id"))
    if raw_identifier and not urlparse(raw_identifier).scheme:
        identifier = f"{urlparse(page_url).hostname}:{raw_identifier}"
    else:
        identifier = raw_identifier
    aliases_value = _get(item, "alternateName", "aliases", "alias", "aka")
    aliases = _named(aliases_value).split(" / ") if aliases_value is not None else []
    track = _named(_get(item, "track", "trackName", "categoryName", "competitionTrack", "赛道"))
    sub_event = _named(_get(item, "division", "region", "subEvent", "branch", "stage", "赛区"))
    timezone = _named(_get(item, "timezone", "timeZone", "eventTimezone", "eventTimeZone"))
    if not timezone:
        offset = re.search(r"(Z|[+-]\d{2}:?\d{2})$", start)
        timezone = offset.group(1) if offset else ""
    body_lines = [description]
    for label, value in (
        ("报名开始", registration_start), ("报名截止", registration_deadline),
        ("作品提交截止", submission_deadline), ("结果公布", result_date),
        ("活动时间", start), ("活动结束", end), ("主办方", organizer),
        ("活动地点", location), ("赛道", track), ("赛区", sub_event),
    ):
        if value:
            body_lines.append(f"{label}：{value}")
    body = "\n".join(filter(None, body_lines))
    identity = identifier or (event_url if event_url != page_url else f"{title}|{start}|{organizer}")
    digest = hashlib.sha256(identity.encode("utf-8", errors="replace")).hexdigest()[:20]
    if digest in seen:
        return None
    seen.add(digest)
    fields = {
        "title": title, "event_location": location, "delivery_format": delivery,
        "organizer": organizer, "event_start": start, "event_end": end,
        "registration_start": registration_start, "registration_deadline": registration_deadline,
        "submission_deadline": submission_deadline, "result_date": result_date,
        "identifier": identifier, "registration_url": registration_url,
        "timezone": timezone, "date_precision": _date_precision(start),
        "edition": "", "track": track, "sub_event": sub_event, "aliases": aliases,
        "structured_method": method,
    }
    url = event_url if event_url != page_url else page_url
    discovery_url = url.split("#")[0] + "#radar-event-" + digest
    return FetchedDocument(source_id, discovery_url, title, description[:1200], body[:80000],
        metadata={"method": method, "document_kind": "structured_event",
                  "structured_event": fields, "evidence_url": page_url,
                  "page_url": page_url, "declared_event_url": url,
                  "registration_url_candidate": registration_url})


def _walk_hydration(value, parent_key="", depth=0):
    if depth > 18:
        return
    if isinstance(value, list):
        for item in value[:1500]:
            yield from _walk_hydration(item, parent_key, depth + 1)
        return
    if not isinstance(value, dict):
        return
    title = _named(_get(value, "name", "title", "eventName", "competitionName",
                        "activityName", "contestName", "subject"))
    keys = {_key(key) for key in value}
    event_markers = {
        "startdate", "start_date", "eventstart", "eventid", "competitionid", "contestid",
        "registrationdeadline", "registrationend", "registerend", "applyend",
        "registrationurl", "applyurl", "eventurl", "organizer", "host",
        "submissiondeadline", "resultdate", "eventattendanceMode".casefold(),
    }
    if title and keys & event_markers:
        yield value
    for key, child in list(value.items())[:250]:
        if isinstance(child, (dict, list)):
            yield from _walk_hydration(child, str(key), depth + 1)


def _hydration_payloads(soup):
    decoder = json.JSONDecoder()
    for script in soup.select("script"):
        script_id = (script.get("id") or "").casefold()
        script_type = (script.get("type") or "").casefold()
        if script_type not in {"application/json", "application/ld+json"} and script_id not in {
            "__next_data__", "__nuxt_data__", "__nuxt__", "__apollo_state__", "__initial_state__",
            "__app_state__", "__redux_state__", "__preloaded_state__", "__data__"
        }:
            text = script.string or script.get_text()
            markers = ("window.__INITIAL_STATE__", "window.__APP_STATE__", "window.__APOLLO_STATE__",
                       "window.__NEXT_DATA__", "window.__NUXT__", "window.__REDUX_STATE__",
                       "window.__PRELOADED_STATE__", "window.__DATA__")
            starts = []
            for marker in markers:
                pos = text.find(marker)
                if pos >= 0:
                    brace = text.find("{", pos)
                    bracket = text.find("[", pos)
                    candidates = [x for x in (brace, bracket) if x >= 0]
                    if candidates:
                        starts.append(min(candidates))
            for start in starts:
                try:
                    payload, _ = decoder.raw_decode(text[start:])
                    yield payload
                except (ValueError, TypeError):
                    continue
            continue
        if script_type == "application/ld+json":
            continue
        raw = script.string or script.get_text()
        if not raw.strip():
            continue
        try:
            yield json.loads(raw)
        except (ValueError, TypeError):
            continue


_TIMELINE_STAGE_FIELDS = {
    "报名开始": "registrationStart",
    "报名截止": "registrationDeadline",
    "报名结束": "registrationDeadline",
    "提交作品截止": "submissionDeadline",
    "提交作品结束": "submissionDeadline",
    "作品提交截止": "submissionDeadline",
    "作品提交结束": "submissionDeadline",
    "结果公布": "resultDate",
    "结果公示": "resultDate",
    "获奖名单公布": "resultDate",
}
_TIMELINE_SECTION_TITLES = {"介绍", "作品提交", "报名须知", "参赛要求", "奖项设置", "赛事介绍", "大赛介绍", "活动介绍"}
_TIMELINE_STAGE_PREFIXES = ("报名", "资格审查", "提交作品", "作品提交", "评审", "初赛", "复赛", "决赛", "培训", "开营", "比赛", "活动", "赛事")
_TIMELINE_STAGE_SUFFIXES = ("开始", "结束", "截止", "公布", "公示")


def _is_timeline_stage(title: str) -> bool:
    normalized = re.sub(r"\s+", "", title)
    return normalized in _TIMELINE_STAGE_FIELDS or any(
        normalized.startswith(prefix) and normalized.endswith(suffix)
        for prefix in _TIMELINE_STAGE_PREFIXES
        for suffix in _TIMELINE_STAGE_SUFFIXES
    )


def _timeline_fields(item: dict) -> tuple[str, str, str]:
    title = _named(_get(item, "name", "title", "eventName", "competitionName", "activityName", "contestName", "subject"))
    competition_id = _named(_get(item, "competitionId", "competition_id"))
    field = _TIMELINE_STAGE_FIELDS.get(re.sub(r"\s+", "", title), "")
    value = _named(_get(item, "startDate", "start_date", "eventStart", "event_start", "startAt", "start_at", "startTime", "start_time", "eventDate"))
    return competition_id, field, value


def extract_structured_events(source_id, page_url, html):
    soup = BeautifulSoup(html, "html.parser")
    events = []
    seen = set()
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            payload = json.loads(script.string or script.get_text())
        except (ValueError, TypeError):
            continue
        for item in _walk(payload):
            doc = _structured_document(source_id, page_url, item, "jsonld", seen)
            if doc:
                events.append(doc)
            if len(events) >= 100:
                return events

    parents: dict[str, dict] = {}
    standalone: list[dict] = []
    stage_fields: dict[str, dict[str, str]] = {}
    for payload in _hydration_payloads(soup):
        for item in _walk_hydration(payload):
            title = _named(_get(item, "name", "title", "eventName", "competitionName", "activityName", "contestName", "subject"))
            competition_id, field, value = _timeline_fields(item)
            if _is_timeline_stage(title):
                if competition_id and field and value:
                    fields = stage_fields.setdefault(competition_id, {})
                    current = fields.get(field)
                    if current is None or (field != "registrationStart" and value > current) or (field == "registrationStart" and value < current):
                        fields[field] = value
                continue
            if competition_id and title in _TIMELINE_SECTION_TITLES:
                continue
            if competition_id:
                parents.setdefault(competition_id, dict(item))
            else:
                standalone.append(item)

    for competition_id, item in parents.items():
        merged = dict(item)
        fields = stage_fields.get(competition_id, {})
        for key, value in fields.items():
            if not _get(merged, key):
                merged[key] = value
        method = "hydration_timeline" if fields else "hydration_json"
        doc = _structured_document(source_id, page_url, merged, method, seen)
        if doc:
            events.append(doc)

    for item in standalone:
        doc = _structured_document(source_id, page_url, item, "hydration_json", seen)
        if doc:
            events.append(doc)

    unparented = {key: value for key, value in stage_fields.items() if key not in parents}
    if len(unparented) == 1:
        competition_id, fields = next(iter(unparented.items()))
        page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
        if page_title and not is_generic_page_title(page_title):
            synthetic = {"title": page_title, "competitionId": competition_id, **fields}
            doc = _structured_document(source_id, page_url, synthetic, "hydration_timeline", seen)
            if doc:
                events.append(doc)
    return events
