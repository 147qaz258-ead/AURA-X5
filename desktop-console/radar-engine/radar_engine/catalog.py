"""Discovery adapters for public, individually linked event directories."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import re
from urllib.parse import parse_qs, urljoin, urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from .models import FetchedDocument
from .page_quality import blocked_reason
from .discovery_search import relevant_search_lead
from .retry import retry_transient

MAX_CATALOG_API_RESPONSE_BYTES = 16_000_000

_OFFICIAL_LABEL = re.compile(
    r"官方报名|主办方来源|官方赛事|赛事官网|活动官网|查看官网|^官网|^报名链接|^报名入口|^报名$|^去报名$|^立即报名|查看原页面|^Luma$|^活动行$|official (?:event|registration|website)|^register\b",
    re.I,
)
_CARD_EVENT = re.compile(
    r"比赛|竞赛|大赛|挑战赛|系列赛|赛季|赛项|规则|通知|公告|黑客松|报名|征集|展会|博览会|论坛|峰会|路演|沙龙|大会|工作坊|开发者|活动|meetup|workshop|conference|summit|hackathon|competition|challenge|expo|developer",
    re.I,
)
_CARD_TECH = re.compile(
    r"机器人|具身智能|人工智能|智能硬件|硬科技|智能制造|自动化|开发者|开源|OpenHarmony|AtomGit|AI|Agent|硬件|芯片|嵌入式|Kubernetes|云原生|robot|robotics|open.?source|hardware|software",
    re.I,
)
_CARD_DATE = re.compile(
    r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?"
    r"|(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)
_CITY = re.compile(
    r"深圳|珠海|广州|东莞|佛山|杭州|南京|苏州|成都|武汉|合肥|青岛|厦门|福州|长沙|郑州|西安|重庆|天津|北京|上海|哈尔滨|沈阳|大连|南昌|济南|贵阳|昆明|南宁|海口|三亚|香港|澳门|台湾"
)
_CARD_META_TITLES = {
    "进行中", "已结束", "报名中", "报名已截止", "即将开始", "类型", "地点",
    "主办方", "立即报名", "奖励", "线上活动", "线下活动", "开发者线下沙龙",
    "应用开发赛", "专场", "专题",
}


def _node_text(node) -> str:
    return "\n".join(
        re.sub(r"\s+", " ", value).strip()
        for value in node.stripped_strings
        if value and value.strip()
    )


def _event_card_title(node, text: str) -> str:
    for heading in node.select("h1,h2,h3,h4,[class*='title']"):
        value = " ".join(heading.stripped_strings).strip()
        if 4 <= len(value) <= 240 and value.casefold() not in _CARD_META_TITLES:
            return value
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines:
        first = re.sub(r"\s+(?:进行中|已结束|报名中|报名已截止|即将开始)$", "", lines[0]).strip()
        if 4 <= len(first) <= 240 and first.casefold() not in _CARD_META_TITLES and not re.fullmatch(r"20\d{2}", first):
            return first
    for line in lines[:8]:
        cleaned = re.sub(r"\s+(?:进行中|已结束|报名中|报名已截止|即将开始)$", "", line).strip()
        if 4 <= len(cleaned) <= 240 and cleaned.casefold() not in _CARD_META_TITLES and _CARD_EVENT.search(cleaned):
            return cleaned
    return ""


def _card_year(node, text: str) -> str:
    match = re.search(r"20\d{2}", text)
    if match:
        return match.group(0)
    for parent in [node, *list(node.parents)[:5]]:
        year_node = parent.select_one(".month-title h2")
        if year_node:
            year = re.search(r"20\d{2}", year_node.get_text(" ", strip=True))
            if year:
                return year.group(0)
    return ""


def _normalize_card_evidence(text: str, title: str, year: str) -> str:
    lines = [text]
    # Directory cards often put the date before its label. Convert only explicit
    # card labels into the extractor's label-first evidence form.
    deadline = re.search(
        r"(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?)(?:\s+\d{1,2}:\d{2})?\s*(?:报名截止|申请截止|报名结束)",
        text,
    )
    if deadline:
        raw = deadline.group(1)
        parsed = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})", raw)
        if parsed:
            lines.append(f"报名截止：{parsed.group(1)}年{parsed.group(2)}月{parsed.group(3)}日")
    event_date = re.search(
        r"(?:将于|活动时间|比赛时间|赛事时间|举办时间|决赛时间|举行时间)\s*"
        r"(20\d{2}年?\s*\d{1,2}月\s*\d{1,2}日|20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}月\s*\d{1,2}日)",
        text,
    )
    if not event_date and year:
        # On year-grouped calendars, a month/day field is an event date unless
        # its nearest explicit label says it is a registration/submission deadline.
        for match in re.finditer(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", text):
            prefix = text[max(0, match.start() - 35):match.start()]
            if re.search(r"报名截止|申请截止|提交截止|投稿截止", prefix):
                continue
            suffix = text[match.end():match.end() + 50]
            if re.search(r"地点|举行|举办|活动|比赛|决赛|大会|沙龙|论坛", suffix) or _CITY.search(suffix):
                event_date = match
                break
    if event_date:
        raw = event_date.group(0)
        if re.match(r"^\d{1,2}\s*月", raw):
            month, day = re.findall(r"\d+", raw)[:2]
            lines.append(f"活动时间：{year}年{month}月{day}日")
        elif re.match(r"^20\d{2}[-/.]", raw):
            parsed = re.match(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})", raw)
            if parsed:
                lines.append(f"活动时间：{parsed.group(1)}年{parsed.group(2)}月{parsed.group(3)}日")
        else:
            lines.append(f"活动时间：{raw}")
    return "\n".join(lines)


def event_card_documents(source, page_url, html):
    """Turn public event cards into independent discoveries, even without detail links."""
    soup = BeautifulSoup(html, "html.parser")
    nodes = list(soup.select(
        ".events-card, [class*='event-card'], [class*='activity-card'], "
        "[class*='competition-card'], [class*='event-item'], [class*='activity-item']"
    ))
    if source.detail_pattern:
        for anchor in soup.select("a[href]"):
            parsed = urlparse(urljoin(page_url, anchor.get("href", "")))
            if parsed.hostname == urlparse(page_url).hostname and re.fullmatch(source.detail_pattern, parsed.path):
                nodes.append(anchor)

    output = []
    seen = set()
    for node in nodes:
        text = _node_text(node)
        if not 20 <= len(text) <= 2200 or not _CARD_DATE.search(text):
            continue
        if not _CARD_EVENT.search(text) or not _CARD_TECH.search(text):
            continue
        # Prefer the smallest card container; a surrounding row may contain
        # several independent cards and must not be stored as one opportunity.
        if node.name != "a":
            nested = node.select(
                ".events-card, [class*='event-card'], [class*='activity-card'], "
                "[class*='competition-card'], [class*='event-item'], [class*='activity-item']"
            )
            if any(child is not node and len(_node_text(child)) >= 20 for child in nested):
                continue
        title = _event_card_title(node, text)
        if not title:
            continue
        year = _card_year(node, text)
        evidence = _normalize_card_evidence(text, title, year)
        location_match = _CITY.search(text)
        online = bool(re.search(r"线上活动|线上举行|在线活动|线上直播|virtual event|online event", text, re.I))
        offline = bool(re.search(r"线下|现场|会场|展馆|举行|举办", text, re.I)) or bool(location_match)
        delivery = "hybrid" if online and offline else "online" if online else "offline" if offline else "unknown"
        if location_match:
            evidence += f"\n活动地点：{location_match.group(0)}"
        if delivery != "unknown":
            format_label = {"online": "线上", "offline": "线下", "hybrid": "线上线下"}[delivery]
            evidence += f"\n活动形式：{format_label}"
        anchor = (
            node if node.name == "a" and node.get("href")
            else node.find("a", href=True) or node.find_parent("a", href=True)
        )
        target = urljoin(page_url, anchor.get("href")) if anchor else page_url
        parsed_target = urlparse(target)
        if parsed_target.scheme not in {"http", "https"}:
            target = page_url
        digest = hashlib.sha256((target + "\n" + title).encode("utf-8", errors="replace")).hexdigest()[:16]
        key = (target, title)
        if key in seen:
            continue
        seen.add(key)
        metadata = {
            "method": "html_event_card",
            "document_kind": "event_card",
            "catalog_url": page_url,
            "card_year": year,
            "card_location": location_match.group(0) if location_match else "",
            "card_delivery_format": delivery,
            "registration_url_candidate": "",
        }
        if source.aggregator:
            metadata.update({"document_kind": "search_lead", "catalog_candidate": True,
                             "quality_reason": "aggregator_card_requires_official_verification"})
        output.append(FetchedDocument(
            source.id, f"{target.split('#')[0]}#radar-card-{digest}", title[:500],
            evidence[:1200], evidence[:80000], metadata=metadata,
        ))
        if len(output) >= 100:
            break
    return output


def detail_links(source, root_url, html, canonicalize):
    soup = BeautifulSoup(html, "html.parser")
    host = urlparse(root_url).hostname
    by_url = {}
    for anchor in soup.select("a[href]"):
        target = canonicalize(urljoin(root_url, anchor["href"]))
        parsed = urlparse(target)
        if parsed.scheme not in ("http", "https") or parsed.hostname != host:
            continue
        if not re.fullmatch(source.detail_pattern, parsed.path):
            continue
        label = _node_text(anchor).replace("\n", " ")
        if len(label) < 20:
            for parent in list(anchor.parents)[:4]:
                if parent.name in {"body", "html"}:
                    break
                candidate = _node_text(parent).replace("\n", " ")
                if 20 <= len(candidate) <= 1800 and len(parent.select("a[href]")) <= 2:
                    label = candidate
                    break
        if not label:
            continue
        if len(label) > len(by_url.get(target, "")):
            by_url[target] = label
    links = list(by_url.items())

    def priority(item):
        label = item[1]
        active = bool(re.search(r"报名中|开放报名|开放中|进行中|即将开始", label))
        ended = bool(re.search(r"已结束|已截止|报名已截止", label))
        return (ended, not active, not relevant_search_lead(label, ""))

    links.sort(key=priority)
    return links[:source.max_follow_links]


def pagination_links(root_url, html, canonicalize, limit=3):
    """Follow only same-directory, explicitly numbered public pagination links."""
    soup = BeautifulSoup(html, "html.parser")
    root = urlparse(root_url)
    found = []
    seen = {canonicalize(root_url)}
    for anchor in soup.select("a[href]"):
        href = anchor.get("href", "").strip()
        if not href:
            continue
        target = canonicalize(urljoin(root_url, href))
        parsed = urlparse(target)
        if parsed.scheme not in {"http", "https"} or parsed.hostname != root.hostname:
            continue
        if parsed.path.rstrip("/") != root.path.rstrip("/"):
            continue
        query = parse_qs(parsed.query)
        page_value = next((values[0] for key, values in query.items()
                           if key.casefold() in {"page", "p", "pageno", "pagenum", "currentpage"} and values), "")
        label = " ".join(anchor.stripped_strings).strip().casefold()
        rel = " ".join(anchor.get("rel", [])).casefold()
        explicit_next = "next" in rel or bool(re.search(r"下一页|下页|更多|next|›|»", label))
        if not page_value and not explicit_next:
            continue
        if target in seen:
            continue
        seen.add(target)
        found.append(target)
    return found[:max(0, min(limit, 5))]


def official_links(detail_url, html, canonicalize):
    host = urlparse(detail_url).hostname
    seen = set()
    links = []
    for anchor in BeautifulSoup(html, "html.parser").select("a[href]"):
        label = " ".join(anchor.stripped_strings)
        if not _OFFICIAL_LABEL.search(label):
            continue
        url = canonicalize(urljoin(detail_url, anchor["href"]))
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or parsed.hostname == host or url in seen:
            continue
        seen.add(url)
        links.append(url)
        if len(links) >= 2:
            break
    return links




def _api_local_date(value):
    if value in (None, "", 0, "0"):
        return None
    try:
        stamp = float(value)
        if stamp > 10_000_000_000:
            stamp /= 1000
        return datetime.fromtimestamp(stamp, timezone.utc).astimezone(
            ZoneInfo("Asia/Shanghai")
        ).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _api_rich_text(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return value
    parts = []

    def walk(item):
        if isinstance(item, str):
            clean = re.sub(r"\s+", " ", item).strip()
            if clean:
                parts.append(clean)
        elif isinstance(item, list):
            for child in item:
                walk(child)
        elif isinstance(item, dict):
            for key, child in item.items():
                if key.casefold() in {"href", "src", "uuid", "style", "customform"}:
                    continue
                walk(child)

    walk(value)
    return "\n".join(dict.fromkeys(parts))


def _safe_http_link(value):
    if not isinstance(value, str):
        return ""
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        return ""
    return value.strip()


def api_race_documents(source, rows, page_url=None, page_number=1):
    """Normalize ModelScope's public race API records without retaining signup form PII."""
    output = []
    category_map = {
        "hackathon": "hackathon", "competition": "competition", "contest": "competition",
        "application": "competition", "meetup": "forum", "forum": "forum",
        "expo": "expo", "exhibition": "expo", "internship": "internship",
    }
    for row in rows:
        if not isinstance(row, dict):
            continue
        race_id = str(row.get("Id") or row.get("ID") or row.get("id") or "").strip()
        title = str(row.get("Title") or row.get("Name") or "").strip()
        if not race_id or not title:
            continue
        brief = str(row.get("Brief") or row.get("Description") or "").strip()
        content = _api_rich_text(row.get("Content") or "")
        signup_start = _api_local_date(row.get("SignUpStart"))
        deadline = _api_local_date(row.get("RegistrationDeadline"))
        event_end = _api_local_date(row.get("EndTime"))
        event_location = str(row.get("EventLocation") or "").strip()
        event_type = str(row.get("EventType") or "").strip().casefold()
        delivery = (
            "hybrid" if "hybrid" in event_type else
            "offline" if "offline" in event_type else
            "online" if "online" in event_type else "unknown"
        )
        organizers = row.get("OrganizerInfo") or []
        organizer_names = [
            str(item.get("Name") or "").strip()
            for item in organizers if isinstance(item, dict) and item.get("Name")
        ]
        organizer = " / ".join(dict.fromkeys(organizer_names))
        registration_url = _safe_http_link(row.get("SignUpUrl") or "")
        category = category_map.get(str(row.get("Category") or "").casefold(), "")
        year_match = re.search(r"20\d{2}", title + " " + brief)
        edition = year_match.group(0) if year_match else ""
        text_parts = [brief, content]
        if signup_start:
            text_parts.append(f"报名开始：{signup_start}")
        if deadline:
            text_parts.append(f"报名截止：{deadline}")
        if event_location:
            text_parts.append(f"活动地点：{event_location}")
        if delivery != "unknown":
            format_label = {"offline": "线下", "online": "线上", "hybrid": "线上线下"}[delivery]
            text_parts.append(f"活动形式：{format_label}")
        if organizer:
            text_parts.append(f"主办方：{organizer}")
        if event_end:
            text_parts.append(f"活动结束时间：{event_end}")
        full_text = _normalize_card_evidence("\n".join(part for part in text_parts if part), title, edition)
        if registration_url:
            full_text += f"\n官方报名链接：{registration_url}"
        url = f"{(page_url or source.url).split('#')[0]}#race-{race_id}"
        structured = {
            "identifier": f"modelscope:{race_id}", "title": title, "organizer": organizer,
            "category": category, "event_location": event_location, "delivery_format": delivery,
            "registration_start": signup_start or "", "registration_deadline": deadline or "",
            "registration_url": registration_url, "event_end": event_end or "",
            "timezone": "Asia/Shanghai", "edition": edition, "aliases": [title],
            "source_method": "modelscope_public_api",
        }
        published_at = row.get("PublishTime")
        metadata = {
            "method": "modelscope_public_api", "document_kind": "structured_event",
            "api_id": race_id, "api_page": page_number, "event_status": row.get("Status"),
            "event_type": row.get("EventType"), "event_category": row.get("Category"),
            "registration_url_candidate": registration_url, "evidence_url": url,
            "structured_event": structured,
        }
        output.append(FetchedDocument(
            source.id, url, title[:500], brief[:1200], full_text[:80000],
            published_at=str(published_at) if published_at else None, metadata=metadata,
        ))
    return output


def fetch_catalog_api(fetcher, source, canonicalize):
    from .discovery_search import assert_public_url

    endpoint = source.api_endpoint
    api_host = urlparse(endpoint).hostname
    assert_public_url(endpoint, trusted_hosts=(api_host,) if api_host else ())
    parsed_source = urlparse(source.url)
    headers = {
        "Accept": "application/json", "Content-Type": "application/json",
        "Origin": f"{parsed_source.scheme}://{parsed_source.netloc}", "Referer": source.url,
    }
    output = []
    total = None
    seen_ids = set()
    for page_number in range(1, source.api_page_limit + 1):
        payload = {
            "PageSize": source.api_page_size, "PageNumber": page_number,
            "Sort": "Default", "Query": "", "Criterion": [],
        }
        if source.api_method.upper() == "POST":
            response = fetcher.client.post(endpoint, json=payload, headers=headers, follow_redirects=False)
        else:
            response = fetcher.client.get(endpoint, params=payload, headers=headers, follow_redirects=False)
        response.raise_for_status()
        if len(response.content) > MAX_CATALOG_API_RESPONSE_BYTES:
            raise ValueError(f"Catalog API response exceeded {MAX_CATALOG_API_RESPONSE_BYTES} bytes")
        if "json" not in response.headers.get("content-type", "").lower():
            raise ValueError("Catalog API did not return JSON")
        body = response.json()
        if not isinstance(body, dict) or body.get("Code") not in (200, "200"):
            raise ValueError(f"Catalog API returned an unexpected response: {str(body)[:240]}")
        data = body.get("Data") or {}
        rows = data.get("Races") or data.get("Items") or data.get("List") or []
        if not isinstance(rows, list):
            raise ValueError("Catalog API returned an invalid event list")
        if total is None:
            try:
                total = int(data.get("TotalCount") or data.get("Total") or 0)
            except (TypeError, ValueError):
                total = 0
        for doc in api_race_documents(source, rows, source.url, page_number):
            api_id = str(doc.metadata.get("api_id") or "")
            if api_id and api_id not in seen_ids:
                seen_ids.add(api_id)
                output.append(doc)
        if not rows or (total and page_number * source.api_page_size >= total):
            break
    return output


def fetch_catalog_html(fetcher, source, canonicalize, get_public):
    root_response = fetcher._get(source.url)
    root_url = str(root_response.url)
    root_html = root_response.text
    trusted_hosts = tuple(dict.fromkeys([urlparse(source.url).hostname, *source.publisher_hosts]))
    pages = [(root_url, root_html)]
    for page_url in pagination_links(root_url, root_html, canonicalize):
        try:
            final, html = retry_transient(
                lambda page_url=page_url: get_public(fetcher.client, page_url, fetcher.max_bytes,
                                                    trusted_hosts=trusted_hosts)
            )
            if all(canonicalize(final) != canonicalize(existing_url) for existing_url, _ in pages):
                pages.append((final, html))
        except Exception:
            continue

    docs = []
    links = []
    seen_links = set()
    for page_url, html in pages:
        root = fetcher._parse_html(source.id, page_url, html, source)
        if blocked_reason(root):
            docs.append(root)
            continue
        root = replace(root, metadata={**root.metadata, "document_kind": "event_collection"})
        docs.append(root)
        if not source.aggregator:
            docs.extend(doc for doc in fetcher._html_documents(root, html) if doc.url != root.url)
            docs.extend(event_card_documents(source, page_url, html))
        for url, label in detail_links(source, page_url, html, canonicalize):
            if url not in seen_links:
                seen_links.add(url)
                links.append((url, label))
    links = links[:source.max_follow_links]
    if not links:
        if len(docs) > len(pages):
            return docs
        return [replace(docs[0], metadata={**docs[0].metadata,
                        "scan_error": "no matching event detail links or structured event cards"})]

    for url, label in links:
        try:
            final, html = retry_transient(
                lambda url=url: get_public(fetcher.client, url, fetcher.max_bytes,
                                           trusted_hosts=trusted_hosts)
            )
            page = fetcher._parse_html(source.id, final, html, source, fallback_title=label[:180])
            if blocked_reason(page):
                docs.append(page)
                continue
            if not source.aggregator:
                detail_docs = fetcher._html_documents(page, html)
                # Some SPA directories expose a shell-only detail route to crawlers.
                # Keep the card evidence and do not turn the empty shell into an event.
                if len(detail_docs) == 1 and len(page.text.strip()) < 180 and re.search(
                    r"简介|介绍|活动介绍|比赛介绍|overview", page.title, re.I
                ):
                    docs.append(replace(page, metadata={**page.metadata,
                        "document_kind": "search_lead", "quality_reason": "client_rendered_detail_shell"}))
                else:
                    docs.extend(detail_docs)
                continue

            # Third-party catalog details are leads, never verified dates.
            from .identity import canonical_event_title, is_generic_page_title, normalize_identity_text
            from .extractor import extract_opportunity
            heading = BeautifulSoup(html, "html.parser").find("h1")
            title = heading.get_text(" ", strip=True)[:240] if heading else page.title[:240]
            targets = official_links(final, html, canonicalize)
            eligible = bool(title and not is_generic_page_title(title) and relevant_search_lead(title, page.text[:1600]))
            lead = replace(page, title=title, metadata={**page.metadata, "document_kind": "search_lead",
                "catalog_url": root_url, "catalog_candidate": eligible, "publisher_links": targets})
            resolved = False
            if not targets:
                docs.append(replace(lead, metadata={**lead.metadata, "quality_reason": "official_link_missing"}))
                continue
            for target in targets:
                try:
                    official_url, official_html = retry_transient(
                        lambda target=target: get_public(fetcher.client, target, fetcher.max_bytes,
                                                         trusted_hosts=trusted_hosts)
                    )
                    official_page = fetcher._parse_html(source.id, official_url, official_html, source)
                    official_page = replace(official_page, metadata={**official_page.metadata,
                        "discovered_via": page.url, "publisher_url": target})
                    official_docs = fetcher._html_documents(official_page, official_html)
                    keys = {normalize_identity_text(title),
                            normalize_identity_text(canonical_event_title(title) or title)}
                    for doc in official_docs:
                        candidate = extract_opportunity(doc, source)
                        if candidate and normalize_identity_text(candidate["title"]) in keys:
                            resolved = True
                            docs.append(doc)
                        elif blocked_reason(doc):
                            docs.append(doc)
                        else:
                            docs.append(replace(doc, url=doc.url + "#radar-catalog-unmatched",
                                metadata={**doc.metadata, "document_kind": "search_lead",
                                          "quality_reason": "publisher_identity_unconfirmed"}))
                except Exception as exc:
                    lead = replace(lead, metadata={**lead.metadata,
                        "scan_error": f"{type(exc).__name__}: {exc}"[:250]})
            docs.append(replace(lead, metadata={**lead.metadata, "catalog_resolved": resolved}))
        except Exception as exc:
            docs.append(FetchedDocument(source.id, url + "#radar-catalog-error", label[:300], "", "",
                metadata={"document_kind": "search_lead", "target_url": url,
                          "scan_error": f"{type(exc).__name__}: {exc}"[:250]}))
    return docs

def fetch_catalog(fetcher, source, canonicalize, get_public):
    if source.api_endpoint:
        try:
            documents = fetch_catalog_api(fetcher, source, canonicalize)
            if documents:
                return documents
        except Exception as exc:
            fallback = fetch_catalog_html(fetcher, source, canonicalize, get_public)
            fallback.append(FetchedDocument(
                source.id, source.url + "#catalog-api-error", source.name,
                "The structured catalog API could not be read; HTML fallback was used.", "",
                metadata={"method": "catalog_api", "document_kind": "search_lead",
                          "scan_error": f"{type(exc).__name__}: {exc}"[:500]},
            ))
            return fallback
    return fetch_catalog_html(fetcher, source, canonicalize, get_public)

