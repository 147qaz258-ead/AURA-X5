"""Public hackathon.com index (CC BY 4.0). Aggregator evidence is not primary evidence."""
from datetime import date
import re
from .models import FetchedDocument
from .source_discovery import stable_url
from .identity import is_github_repository_url

METHOD = "hackathon.com public event index"
ATTRIBUTION = "来源：黑客松.com（CC BY 4.0）；聚合线索，待主办方原文核验。"

def _date(value):
    if not isinstance(value, str):
        return ""
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return ""

def _display(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return "；".join(
            f"{key}: {rendered}" for key, item in value.items()
            if (rendered := _display(item))
        )
    if isinstance(value, list):
        return "、".join(rendered for item in value if (rendered := _display(item)))
    return ""


def event_documents(source, payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("Unexpected hackathon.com search.json schema")
    rows = payload["results"]
    if payload.get("total") != len(rows):
        raise ValueError("Incomplete public event index")
    documents = []
    seen = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        title = item.get("name")
        url = stable_url(item.get("url") or "")
        if not isinstance(title, str) or not title.strip() or not url or is_github_repository_url(url):
            continue
        key = (url, str(item.get("id") or title))
        if key in seen:
            continue
        seen.add(key)
        mode = item.get("mode")
        structured = {"title": title.strip(), "structured_method": "public_aggregator_index", "delivery_format": mode if mode in {"online", "offline", "hybrid"} else "unknown"}
        for field, key_name in (("organizer", "organizer"), ("event_location", "city")):
            value = item.get(key_name)
            if isinstance(value, str) and value.strip():
                structured[field] = value.strip()
        for field, key_name in (("event_start", "start"), ("event_end", "end")):
            value = _date(item.get(key_name))
            if value:
                structured[field] = value
        registration_start = _date(item.get("registration_start") or item.get("register_start"))
        if registration_start:
            structured["registration_start"] = registration_start
        result_date = _date(item.get("result_date"))
        if result_date:
            structured["result_date"] = result_date
        deadline = _date(item.get("deadline"))
        if deadline and item.get("deadline_kind") == "registration":
            structured["registration_deadline"] = deadline
        elif deadline and item.get("deadline_kind") == "submission":
            structured["submission_deadline"] = deadline
        register = stable_url(item.get("register_url") or "")
        if register and item.get("register_kind") == "signup":
            structured["registration_url"] = register
        # An index about hackathons also contains other competitions and contribution programs.
        # Do not use the platform's generic tags as proof that every event is a hackathon.
        lower = title.casefold()
        structured["category"] = "open_source" if item.get("activity_kind") in {"ongoing_contribution", "timeboxed_contribution"} else "hackathon" if re.search(r"hackathon|黑客松|创客马拉松|客松",lower) else "competition"
        tags = item.get("tags")
        tags = [str(tag)[:100] for tag in tags[:30]] if isinstance(tags, list) else []
        # Preserve the index's summary and qualifiers; the original event page remains a separate link.
        eligibility = _display(item.get("eligibility"))
        tracks = _display(item.get("tracks"))
        domains = _display(item.get("domains"))
        perks = _display(item.get("perks_detail") or item.get("perks"))
        parts = [
            title, _display(item.get("answer")), structured.get("organizer", ""),
            f"地点：{structured['event_location']}" if structured.get("event_location") else "",
            f"形式：{mode}" if mode in {"online", "offline", "hybrid"} else "",
            f"资格：{eligibility}" if eligibility else "",
            f"赛道：{tracks}" if tracks else "",
            f"领域：{domains}" if domains else "",
            f"资源：{perks}" if perks else "",
            _display(item.get("prizes_note")), " ".join(tags), ATTRIBUTION,
        ]
        snippet = " · ".join(str(value) for value in parts if value)[:1800]
        if deadline and not (structured.get("registration_deadline") or structured.get("submission_deadline")):
            snippet += f" · 来源标示日期 {deadline}（用途待核实）"
        if isinstance(item.get("prize"), str) and item["prize"]:
            snippet += " · " + item["prize"][:180]
        documents.append(FetchedDocument(source.id, url, title.strip(), snippet, snippet,
            published_at=item.get("verified_at") if isinstance(item.get("verified_at"), str) else None,
            metadata={"method": METHOD, "document_kind": "event_card", "structured_event": structured,
                      "evidence_url": source.url, "publisher_links": [url], "index_id": item.get("id"),
                      "source_tier_reported": item.get("source_tier"),
                      "candidate_eligible": item.get("publish_ready") is True,
                      "activity_kind": item.get("activity_kind"),
                      "lifecycle_reported": item.get("lifecycle"),
                      "country_reported": item.get("country"),
                      "officiality_reported": item.get("officiality_label"),
                      "attribution": ATTRIBUTION}))
    return documents

def fetch_event_index(fetcher, source):
    response = fetcher._get(source.url, max_bytes=8_000_000)
    return event_documents(source, response.json())
