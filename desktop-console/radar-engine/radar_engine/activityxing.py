"""ActivityXing public event adapter.

Uses public event listings and public event detail pages. Requests are sequential,
capped at eight detail pages per scan, and stop on soft limits. No login,
CAPTCHA bypass, proxy rotation, or access-control evasion is used.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
import httpx

from .models import FetchedDocument
from .page_quality import blocked_reason
from .retry import retry_transient

_EVENT_PATH = re.compile(r"^/event/(?P<id>\d+)/?$", re.I)
_TITLE_KEYS = {"title", "eventtitle", "eventname", "ativityname", "activityname", "name"}
_TIME_KEYS = {"ativitytime", "activitytime", "eventtime", "starttime", "startdate", "begintime", "startdatetime", "start", "startshort"}
_LOCATION_KEYS = {"ativityaddress", "activityaddress", "eventaddress", "address", "location", "venue", "cityname", "city"}
_ORGANIZER_KEYS = {"orgname", "organizername", "organizationname", "creatorname", "organizer", "organizerlist"}
_MODE_KEYS = {"eventattendancemode", "activitymode", "ativitytype", "activitytype", "eventtype", "mode"}
_TICKET_KEYS = {"eventticketsjson", "ticketsjson", "tickets", "ticketlist"}


def _trusted_host(host: str | None) -> bool:
    value = (host or "").lower().rstrip(".")
    return value == "huodongxing.com" or value.endswith(".huodongxing.com")


def _canonical_event_url(url: str, canonicalize) -> tuple[str, str] | None:
    parsed = urlparse(url)
    match = _EVENT_PATH.fullmatch(parsed.path or "")
    if parsed.scheme not in {"http", "https"} or not _trusted_host(parsed.hostname) or not match:
        return None
    event_id = match.group("id")
    canonical = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}/event/{event_id}"
    return canonicalize(canonical), event_id


def _event_links(root_url: str, html: str, limit: int) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, tuple[str, str]] = {}
    root_host = (urlparse(root_url).hostname or "").lower()
    for anchor in soup.select("a[href]"):
        absolute = urljoin(root_url, anchor.get("href", "").strip())
        parsed = _canonical_event_url(absolute, lambda value: value)
        if not parsed:
            continue
        url, event_id = parsed
        label = " ".join(anchor.stripped_strings) or f"活动行活动 {event_id}"
        previous = found.get(event_id)
        if previous is None:
            found[event_id] = (url, label)
        elif (urlparse(url).hostname or "").lower() == root_host and (urlparse(previous[0]).hostname or "").lower() != root_host:
            found[event_id] = (url, label)
    return list(found.values())[:limit]


def _balanced_value(source: str, start: int) -> str | None:
    if start >= len(source) or source[start] not in "{[":
        return None
    opening = source[start]
    closing = "}" if opening == "{" else "]"
    depth = 0
    quote = ""
    escaped = False
    for index in range(start, len(source)):
        char = source[index]
        if quote:
            if escaped:
                escaped = False
            elif char == chr(92):
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    return None


def _decode_assignment(script: str, names: tuple[str, ...]):
    for name in names:
        match = re.search(rf"(?<![\w$]){re.escape(name)}\s*[:=]\s*", script, re.I)
        if not match:
            continue
        start = match.end()
        while start < len(script) and script[start].isspace():
            start += 1
        if start >= len(script):
            continue
        if script[start] in {"'", '"'}:
            quote = script[start]
            end = start + 1
            escaped = False
            while end < len(script):
                char = script[end]
                if escaped:
                    escaped = False
                elif char == chr(92):
                    escaped = True
                elif char == quote:
                    break
                end += 1
            if end >= len(script):
                continue
            raw = script[start:end + 1]
            try:
                decoded = json.loads(raw) if quote == '"' else ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                continue
            if isinstance(decoded, str):
                try:
                    return json.loads(decoded)
                except ValueError:
                    return decoded
            return decoded
        raw = _balanced_value(script, start)
        if raw:
            try:
                return json.loads(raw)
            except ValueError:
                continue
    return None


def _walk_dicts(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _plain(value) -> str:
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).casefold() in {"name", "title", "address", "value", "text"} and child:
                return _plain(child)
    if isinstance(value, list):
        for item in value:
            result = _plain(item)
            if result:
                return result
    return ""


def _find_value(payloads: list, aliases: set[str]) -> str:
    for payload in payloads:
        for item in _walk_dicts(payload):
            for key, value in item.items():
                if str(key).casefold() in aliases:
                    result = _plain(value)
                    if result:
                        return result
    return ""


def _ticket_items(payloads: list) -> list[dict]:
    for payload in payloads:
        for item in _walk_dicts(payload):
            for key, value in item.items():
                if str(key).casefold() in _TICKET_KEYS:
                    if isinstance(value, str):
                        try:
                            value = json.loads(value)
                        except ValueError:
                            continue
                    if isinstance(value, dict):
                        value = value.get("items") or value.get("data") or [value]
                    if isinstance(value, list):
                        tickets = []
                        for ticket in value[:30]:
                            if not isinstance(ticket, dict):
                                continue
                            name = _find_value([ticket], {"title", "name", "ticketname"})
                            price = _find_value([ticket], {"price", "ticketprice", "saleprice"})
                            if name or price:
                                tickets.append({"name": name[:120], "price": price[:40]})
                        return tickets
    return []


def _normalize_event_time(value: str) -> str:
    match = re.search(r"/Date\((\d+)", value)
    if not match:
        return value
    instant = datetime.fromtimestamp(int(match.group(1)) / 1000, timezone.utc)
    china_time = instant.astimezone(timezone(timedelta(hours=8)))
    return china_time.strftime("%Y-%m-%d %H:%M")


def _soft_limit(html: str, title: str = "") -> bool:
    text = f"{title} {BeautifulSoup(html, 'html.parser').get_text(' ', strip=True)[:3000]}"
    return bool(re.search(r"哎呀[，,]?访问太快|访问频繁|操作过于频繁|安全验证|人机验证|验证码|captcha|too many requests", text, re.I))


def _delay_seconds() -> float:
    try:
        requested = float(os.environ.get("RADAR_ACTIVITYXING_DELAY_SECONDS", "6.5"))
    except (TypeError, ValueError):
        requested = 6.5
    return min(60.0, max(6.5, requested))


def _parse_event(fetcher, source, url: str, event_id: str, html: str) -> FetchedDocument:
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.find("h1")
    og_title = soup.find("meta", attrs={"property": "og:title"})
    page_title = (h1.get_text(" ", strip=True) if h1 else "") or (og_title.get("content", "").strip() if og_title else "")

    payloads = []
    for script_tag in soup.find_all("script"):
        script = script_tag.string or script_tag.get_text()
        if not script:
            continue
        stripped = script.strip()
        if stripped.startswith(("{", "[")):
            try:
                payloads.append(json.loads(stripped))
            except ValueError:
                pass
        event_data = _decode_assignment(script, ("ativityJson", "ativityData", "activityData", "eventData", "eventDetail"))
        if event_data is not None:
            payloads.insert(0, event_data)
        tickets = _decode_assignment(script, ("eventTicketsJson", "EventTicketsJson"))
        organizer_list = _decode_assignment(script, ("OrganizerList", "organizerList"))
        if organizer_list is not None:
            payloads.append({"organizerList": organizer_list})
        if tickets is not None:
            payloads.append({"eventTicketsJson": tickets})

    title = page_title or _find_value(payloads, _TITLE_KEYS)
    if not title:
        title_tag = soup.find("title")
        title = title_tag.get_text(" ", strip=True) if title_tag else f"活动行活动 {event_id}"

    organizer = _find_value(payloads, _ORGANIZER_KEYS)
    event_time = _normalize_event_time(_find_value(payloads, _TIME_KEYS))
    location = _find_value(payloads, _LOCATION_KEYS)
    mode = _find_value(payloads, _MODE_KEYS)
    tickets = _ticket_items(payloads)

    base = fetcher._parse_html(source.id, url, html, source, fallback_title=title)
    body_parts = [base.text]
    if event_time:
        body_parts.append(f"活动时间：{event_time}")
    if location:
        body_parts.append(f"活动地点：{location}")
    if organizer:
        body_parts.append(f"主办方：{organizer}")
    if tickets:
        body_parts.append("票种：" + "；".join(ticket["name"] for ticket in tickets if ticket["name"]))
    body = "\n".join(part for part in body_parts if part)
    lower_mode = mode.casefold()
    lower_body = body.casefold()
    if any(term in lower_mode or term in lower_body for term in ("线上+线下", "线上线下", "mixed", "hybrid")):
        delivery = "hybrid"
    elif any(term in lower_mode or term in lower_body for term in ("线上活动", "线上直播", "online", "virtual")):
        delivery = "online"
    elif location:
        delivery = "offline"
    else:
        delivery = "unknown"

    structured = {
        "title": title[:500],
        "identifier": f"activityxing:{event_id}",
        "organizer": organizer,
        "event_location": location if delivery != "online" else "",
        "delivery_format": delivery,
        "event_start": event_time,
    }
    digest = hashlib.sha256((title + "\n" + body + "\n" + json.dumps(structured, ensure_ascii=False) + "\n" + json.dumps(tickets, ensure_ascii=False)).encode("utf-8")).hexdigest()
    description = base.snippet or body[:900]
    return replace(
        base,
        title=title[:500],
        snippet=description[:1200],
        text=body[:80000],
        metadata={
            **base.metadata,
            "method": "activityxing_structured",
            "document_kind": "event_detail",
            "activityxing_event_id": event_id,
            "structured_event": structured,
            "ticket_types": tickets,
            "ticket_type_count": len(tickets),
            "evidence_url": url,
            "content_sha256": digest,
        },
    )


def fetch_activityxing(fetcher, source, canonicalize) -> list[FetchedDocument]:
    root_response = fetcher._get(source.url)
    root_url = str(root_response.url)
    root = fetcher._parse_html(source.id, root_url, root_response.text, source)
    if blocked_reason(root):
        return [root]
    if _soft_limit(root_response.text, root.title):
        return [replace(root, metadata={**root.metadata, "document_kind": "event_collection", "scan_error": "ActivityXing returned a soft-limit/challenge page"})]

    root = replace(root, metadata={**root.metadata, "document_kind": "event_collection"})
    limit = min(8, max(0, source.max_follow_links))
    links = _event_links(root_url, root_response.text, limit)
    if not links:
        return [replace(root, metadata={**root.metadata, "scan_error": "no public ActivityXing event detail links found"})]

    documents = [root]
    for index, (url, event_id) in enumerate(links):
        if index:
            time.sleep(_delay_seconds())
        try:
            response = retry_transient(lambda: fetcher._get(url))
            canonical = _canonical_event_url(str(response.url), canonicalize)
            if not canonical:
                documents.append(FetchedDocument(
                    source.id, url + "#activityxing-invalid-redirect", event_id, "", "",
                    metadata={"document_kind": "search_lead", "scan_error": "event detail redirected outside ActivityXing"},
                ))
                continue
            final_url, final_id = canonical
            if _soft_limit(response.text):
                documents.append(FetchedDocument(
                    source.id, final_url + "#activityxing-soft-limit", f"活动行访问受限 {final_id}", "", "",
                    metadata={"document_kind": "search_lead", "target_url": final_url, "scan_error": "ActivityXing soft limit/challenge detected; remaining detail requests stopped"},
                ))
                break
            documents.append(_parse_event(fetcher, source, final_url, final_id, response.text))
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            documents.append(FetchedDocument(
                source.id, url + "#activityxing-fetch-error", f"活动行活动 {event_id}", "", "",
                metadata={"document_kind": "search_lead", "target_url": url, "scan_error": f"ActivityXing HTTP {status}; remaining detail requests stopped"},
            ))
            if status in {403, 429, 503}:
                break
        except Exception as exc:
            documents.append(FetchedDocument(
                source.id, url + "#activityxing-fetch-error", f"活动行活动 {event_id}", "", "",
                metadata={"document_kind": "search_lead", "target_url": url, "scan_error": f"{type(exc).__name__}: {exc}"[:250]},
            ))
    return documents
