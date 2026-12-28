"""Weekly next-edition discovery for opportunities explicitly followed by the user.

Hits remain reviewable leads; they are never silently inserted into the calendar.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from .extractor import extract_opportunity
from .identity import normalize_identity_text
from .page_quality import blocked_reason


YEAR_RE = re.compile(r"20\d{2}")
ORDINAL_RE = re.compile(r"第\s*(\d+)\s*(?:届|季|期|轮)")
SEASON_RE = re.compile(r"\bS(\d+)\b", re.I)
NEXT_TERMS = ("下一届", "新一届", "下届", "next edition", "next season", "upcoming edition")


def edition_title_key(value: str) -> str:
    text = (value or "").casefold()
    text = re.sub(r"20\d{2}\s*年?", " ", text)
    text = ORDINAL_RE.sub(" ", text)
    text = SEASON_RE.sub(" ", text)
    text = re.sub(r"第\s*\d+\s*(?:届|季|期|轮)", " ", text)
    return normalize_identity_text(text)


def build_edition_query(watch: dict, now: datetime) -> str:
    title = str(watch.get("title") or "").strip()
    organizer = str(watch.get("organizer") or "").strip()
    base = re.sub(r"20\d{2}\s*年?|第\s*\d+\s*(?:届|季|期|轮)|\bS\d+\b", " ", title, flags=re.I)
    base = re.sub(r"\s+", " ", base).strip(" -—·|")
    if len(base) < 4:
        base = title
    next_year = now.year + 1
    parts = [f'"{base[:90]}"']
    if organizer and normalize_identity_text(organizer) not in normalize_identity_text(base):
        parts.append(f'"{organizer[:40]}"')
    parts.append(f'({now.year} OR {next_year} OR "下一届" OR "新一届")')
    parts.append("(报名 OR 招募 OR 赛事 OR 挑战赛 OR 活动 OR competition)")
    return " ".join(parts)[:420]


def _edition_number(value: str) -> int | None:
    match = ORDINAL_RE.search(value or "") or SEASON_RE.search(value or "")
    return int(match.group(1)) if match else None


def _year(value: str) -> int | None:
    values = [int(item) for item in YEAR_RE.findall(value or "")]
    return max(values) if values else None


def _candidate_is_next(watch: dict, candidate: dict, document, score: float, today) -> bool:
    if score < 0.62:
        return False
    old_title = str(watch.get("title") or "")
    new_title = str(candidate.get("title") or "")
    old_org = normalize_identity_text(str(watch.get("organizer") or ""))
    new_org = normalize_identity_text(str(candidate.get("organizer") or ""))
    if old_org and new_org and old_org != new_org and old_org not in new_org and new_org not in old_org:
        return False
    if document.url == watch.get("canonical_url"):
        return False
    old_number, new_number = _edition_number(old_title), _edition_number(new_title)
    if old_number is not None and new_number is not None and new_number > old_number:
        return True
    old_year = _year(old_title) or _year(str(watch.get("start_date") or "")) or _year(str(watch.get("deadline") or ""))
    new_year = _year(new_title) or _year(document.text + " " + document.title)
    if new_year is not None and (
        (old_year is not None and new_year > old_year)
        or (old_year is None and new_year > today.year)
    ):
        return True
    text = (document.title + " " + document.snippet + " " + document.text).casefold()
    if any(term.casefold() in text for term in NEXT_TERMS):
        return True
    candidate_date = candidate.get("start_date") or candidate.get("deadline") or candidate.get("registration_start")
    if candidate_date:
        try:
            date_value = datetime.fromisoformat(candidate_date).date()
            original_deadline = watch.get("deadline") or watch.get("start_date")
            original_is_past = False
            if original_deadline:
                original_is_past = datetime.fromisoformat(original_deadline).date() < today
            if date_value > today and original_is_past:
                return True
        except ValueError:
            pass
    return False


def due_watches(store, now: datetime | None = None, limit: int = 12) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    with store.connect() as connection:
        rows = connection.execute("""SELECT w.opportunity_id,w.next_check_at,w.last_checked_at,
            o.title,o.organizer,o.category,o.start_date,o.deadline,o.identity_base_key,o.canonical_url
            FROM edition_watch_state w
            JOIN radar_follows f ON f.opportunity_id=w.opportunity_id
            JOIN opportunities o ON o.id=w.opportunity_id
            WHERE w.next_check_at<=? AND o.application_status='not_applied'
              AND o.review_status!='rejected'
            ORDER BY w.next_check_at LIMIT ?""", (stamp, max(1, min(limit, 50)))).fetchall()
    return [dict(row) for row in rows]


def _record_hit(store, watch, discovery_id, candidate, score, now, document_url):
    with store.connect() as connection:
        connection.execute("""INSERT INTO edition_watch_hits(
            id,opportunity_id,discovery_id,title,canonical_url,summary,start_date,
            registration_start,deadline,submission_deadline,result_date,evidence_url,
            evidence_snippet,match_score,detected_at,status
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'candidate')
        ON CONFLICT(opportunity_id,canonical_url) DO UPDATE SET
            discovery_id=excluded.discovery_id,title=excluded.title,summary=excluded.summary,
            start_date=excluded.start_date,registration_start=excluded.registration_start,
            deadline=excluded.deadline,submission_deadline=excluded.submission_deadline,
            result_date=excluded.result_date,evidence_url=excluded.evidence_url,
            evidence_snippet=excluded.evidence_snippet,match_score=MAX(edition_watch_hits.match_score,excluded.match_score),
            detected_at=excluded.detected_at""",
        (str(uuid.uuid4()),watch["opportunity_id"],discovery_id,candidate.get("title",""),
         document_url or candidate.get("canonical_url") or candidate.get("evidence_url") or "",
         candidate.get("summary",""),candidate.get("start_date"),candidate.get("registration_start"),
         candidate.get("deadline"),candidate.get("submission_deadline"),candidate.get("result_date"),
         candidate.get("evidence_url",""),candidate.get("evidence_snippet",""),score,
         now.astimezone(timezone.utc).isoformat(timespec="seconds")))


def _finish_watch(store, opportunity_id, now, status, count, error=""):
    delay = timedelta(days=1) if status == "failed" else timedelta(days=7)
    checked = now.astimezone(timezone.utc)
    with store.connect() as connection:
        connection.execute("""UPDATE edition_watch_state SET last_checked_at=?,next_check_at=?,
            last_status=?,last_result_count=?,last_error=? WHERE opportunity_id=?""",
            (checked.isoformat(timespec="seconds"),(checked+delay).isoformat(timespec="seconds"),
             status,max(0,count),(error or "")[:600],opportunity_id))


def run_due_watches(store, fetcher, sources, now: datetime | None = None, limit: int = 12) -> dict:
    now = now or datetime.now(timezone.utc)
    watches = due_watches(store, now, limit)
    if not watches:
        return {"processed":0,"hits":0,"errors":[]}
    search_source = next((item for item in sources if item.enabled and item.kind=="search" and item.id=="discover-cn-robot"), None)
    if search_source is None:
        search_source = next((item for item in sources if item.enabled and item.kind=="search"), None)
    if search_source is None:
        for watch in watches:
            _finish_watch(store,watch["opportunity_id"],now,"failed",0,"No enabled public search source")
        return {"processed":len(watches),"hits":0,"errors":["No enabled public search source"]}
    from .retry import retry_transient
    errors, total_hits = [], 0
    for watch in watches:
        count = 0
        try:
            query = build_edition_query(watch, now)
            query_source = replace(search_source,search_query=query,max_follow_links=min(6,search_source.max_follow_links or 6))
            documents = retry_transient(lambda: fetcher.fetch(query_source))
            for document in documents:
                if blocked_reason(document):
                    continue
                discovery_id = store.upsert_discovery(document)
                candidate = extract_opportunity(document,query_source)
                if not candidate:
                    continue
                old_key = edition_title_key(watch["title"])
                new_key = edition_title_key(candidate.get("title",""))
                score = SequenceMatcher(None,old_key,new_key).ratio() if old_key and new_key else 0.0
                if _candidate_is_next(watch,candidate,document,score,now.date()):
                    _record_hit(store,watch,discovery_id,candidate,score,now,document.url)
                    count += 1
            _finish_watch(store,watch["opportunity_id"],now,"hits" if count else "no_results",count)
            total_hits += count
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"[:600]
            errors.append({"opportunity_id":watch["opportunity_id"],"error":message})
            _finish_watch(store,watch["opportunity_id"],now,"failed",count,message)
    return {"processed":len(watches),"hits":total_hits,"errors":errors}
