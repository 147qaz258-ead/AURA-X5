"""Discover explicit publisher links and validate public recurring channels before enabling them."""
from __future__ import annotations
import hashlib
import ipaddress
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit
from bs4 import BeautifulSoup
from .config import Source
from .discovery_search import public_page, relevant_search_lead
from .page_quality import blocked_reason
from .models import FetchedDocument
from .structured_events import extract_structured_events

CHANNEL_LABEL = re.compile(r"活动中心|赛事中心|赛事列表|活动列表|竞赛列表|通知公告|主办方官网|官方活动|活动日历|event calendar|upcoming events|all events|competitions", re.I)
DENIED_PATH = re.compile(r"/(?:login|signin|account|auth|captcha|verify)(?:/|$)", re.I)
METHOD = "verified public publisher discovery"

def stable_url(url):
    try:
        p = urlsplit(url)
        if p.scheme not in ("https", "http") or not p.hostname or p.username or p.password or p.port not in (None, 80, 443):
            return ""
        if DENIED_PATH.search(p.path) or p.hostname in {"localhost", "127.0.0.1", "::1"}:
            return ""
        try:
            if not ipaddress.ip_address(p.hostname).is_global:
                return ""
        except ValueError:
            pass
        return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))
    except ValueError:
        return ""

def channel_links(url, html):
    result = {}
    host = urlsplit(url).hostname
    for a in BeautifulSoup(html, "html.parser").select("a[href]"):
        label = a.get_text(" ", strip=True)
        target = stable_url(urljoin(url, a["href"]))
        if target and target != stable_url(url) and CHANNEL_LABEL.search(label):
            if urlsplit(target).hostname == host or "主办方官网" in label:
                result[target] = label[:120]
        if len(result) >= 12:
            break
    return [{"url":u,"label":label} for u,label in result.items()]

def remember_document(store, source, document, discovery_id, candidate):
    if blocked_reason(document):
        return
    # Only real event pages, or relevant catalog leads with explicit publisher links.
    if not candidate and not document.metadata.get("catalog_candidate"):
        return
    targets = {}
    if candidate and source.kind in {"search", "social", "catalog", "activityxing"}:
        target = stable_url(document.metadata.get("publisher_url") or document.url)
        if target:
            targets[target] = ("event", candidate.get("organizer") or candidate["title"])
    for url in document.metadata.get("publisher_links", []):
        if isinstance(url, str) and stable_url(url):
            targets[stable_url(url)] = ("event", document.title)
    if candidate:
        for item in document.metadata.get("publisher_channels", []):
            if isinstance(item, dict) and stable_url(item.get("url", "")):
                targets[stable_url(item["url"])] = ("channel", item.get("label", document.title))
    if not targets:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with store.connect() as conn:
        known = {stable_url(row[0]) for row in conn.execute("SELECT url FROM sources")}
        for url, (kind, label) in targets.items():
            if url in known:
                continue
            conn.execute("""INSERT INTO source_candidates(url,kind,label,first_seen_at,last_seen_at)
                VALUES(?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET last_seen_at=excluded.last_seen_at,
                kind=CASE WHEN excluded.kind='channel' THEN 'channel' ELSE source_candidates.kind END""",
                (url,kind,str(label)[:250],now,now))
            conn.execute("INSERT OR IGNORE INTO source_candidate_evidence(url,discovery_id,source_id,observed_at) VALUES(?,?,?,?)",
                         (url,discovery_id,source.id,now))

def list_candidates(store, limit=100):
    with store.connect() as conn:
        rows = conn.execute("""SELECT c.*, (SELECT COUNT(*) FROM source_candidate_evidence e WHERE e.url=c.url) AS evidence_count
                            FROM source_candidates c ORDER BY last_seen_at DESC LIMIT ?""",(limit,)).fetchall()
    return [dict(row) for row in rows]

def event_links(url, html):
    host = urlsplit(url).hostname
    result = {}
    for a in BeautifulSoup(html,"html.parser").select("a[href]"):
        label = a.get_text(" ",strip=True)
        target = stable_url(urljoin(url,a["href"]))
        if target and target != stable_url(url) and urlsplit(target).hostname == host and relevant_search_lead(label,""):
            result[target] = label
        if len(result) >= 20:
            break
    return result

def inspect_channel(url, final, html):
    if not stable_url(final) or urlsplit(url).hostname != urlsplit(final).hostname:
        return False, "publisher changed host"
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if blocked_reason(FetchedDocument("candidate", final, title, "", "")):
        return False, "blocked or login"
    if len(event_links(final,html)) >= 2 or len(extract_structured_events("candidate",final,html)) >= 2:
        return True, "public recurring event listing"
    return False, "no recurring event listing evidence"

def verify_due_candidates(store, fetcher, now=None, limit=4, get_public=public_page):
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    cutoff = (now-timedelta(hours=24)).isoformat(timespec="seconds")
    with store.connect() as conn:
        rows = conn.execute("""SELECT * FROM source_candidates WHERE kind='channel' AND status!='enabled'
             AND (last_checked_at IS NULL OR last_checked_at<=?) ORDER BY COALESCE(last_checked_at,''), first_seen_at LIMIT ?""",
             (cutoff,limit)).fetchall()
    for row in rows:
        try:
            host = urlsplit(row["url"]).hostname
            final, html = get_public(fetcher.client, row["url"], fetcher.max_bytes, trusted_hosts=(host,) if host else ())
            ok, detail = inspect_channel(row["url"], final, html)
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"[:500]
        passes = row["successful_checks"] + 1 if ok else 0
        status = "enabled" if passes >= 2 else "observed" if ok else "unverified"
        with store.connect() as conn:
            conn.execute("""UPDATE source_candidates SET status=?,last_checked_at=?,successful_checks=?,verification_note=?
                WHERE url=? AND status!='enabled'""",(status,stamp,passes,detail,row["url"]))
    return len(rows)

def enabled_sources(store, configured):
    known = {stable_url(s.url) for s in configured}
    with store.connect() as conn:
        rows = conn.execute("SELECT url,label FROM source_candidates WHERE status='enabled' AND kind='channel' ORDER BY url").fetchall()
    return [Source(id="auto-publisher-"+hashlib.sha256(row["url"].encode()).hexdigest()[:20],
                   name=row["label"] or row["url"],url=row["url"],kind="html",scope="robotics,ai,hardware,open-source",
                   region="unknown",trust_level="community",follow_links=True,max_follow_links=5,
                   directory_only=True,collection_method=METHOD)
            for row in rows if stable_url(row["url"]) and row["url"] not in known]

def fetch_discovered_source(fetcher, source):
    """Every request on an auto-discovered channel uses the guarded public fetch path."""
    host = urlsplit(source.url).hostname
    final, html = public_page(fetcher.client, source.url, fetcher.max_bytes, trusted_hosts=(host,) if host else ())
    if not host or urlsplit(final).hostname != host:
        raise ValueError("discovered publisher redirected to another host")
    from dataclasses import replace
    root = fetcher._parse_html(source.id, final, html, source)
    if blocked_reason(root):
        return [root]
    docs = fetcher._html_documents(root,html)
    docs[0] = replace(docs[0],metadata={**docs[0].metadata,"document_kind":"event_collection"})
    links = event_links(final,html)
    if not links and len(docs)==1:
        return [replace(docs[0], metadata={**docs[0].metadata,"scan_error":"verified channel no longer exposes event links"})]
    for url,label in list(links.items())[:source.max_follow_links]:
        try:
            child, body = public_page(fetcher.client,url,fetcher.max_bytes,trusted_hosts=(host,))
            docs.extend(fetcher._html_documents(fetcher._parse_html(source.id,child,body,source,fallback_title=label),body))
        except Exception as exc:
            docs.append(FetchedDocument(source.id,url+"#radar-channel-error",label,"","",metadata={"document_kind":"search_lead","scan_error":str(exc)[:250]}))
    return docs
