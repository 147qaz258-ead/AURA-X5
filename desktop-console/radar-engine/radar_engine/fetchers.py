from __future__ import annotations

import hashlib
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from .config import Source
from .models import FetchedDocument
from .structured_events import extract_structured_events
from .page_quality import blocked_reason
from .discovery_search import public_page, search_results, relevant_search_lead
from .catalog import fetch_catalog
from .activityxing import fetch_activityxing
from .social_discovery import fetch_social


USER_AGENT = "PersonalTimelineOpportunityRadar/0.1 (+local research tool)"
MAX_RESPONSE_BYTES = 2_500_000
LINK_TERMS = (
    "competition", "challenge", "hackathon", "event", "program", "apply",
    "deadline", "register", "conference", "expo", "summit",
    "accelerator", "contest", "prize", "intern", "career", "careers", "recruit", "job", "startup",
    "showcase", "call", "open-source", "internship", "hot-jobs",
    "赛事", "比赛", "大赛", "挑战", "报名", "活动", "展会", "路演", "孵化", "征集", "实习", "招聘", "校招", "职位", "岗位", "论坛", "峰会", "揭榜", "项目申报", "产品展示", "训练营", "创新创业",
)


def canonicalize_url(url: str) -> str:
    parsed = urlparse(url)
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if not key.lower().startswith("utm_") and key.lower() not in {"ref", "source", "fbclid", "gclid"}]
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or "/", "", urlencode(query), ""))


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


class SourceFetcher:
    """Fetches public pages only. It does not log in, evade access controls or bypass anti-bot measures."""

    def __init__(self, timeout: float = 18.0, max_bytes: int = MAX_RESPONSE_BYTES):
        self.max_bytes = max_bytes
        self.client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 8.0)),
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/rss+xml,application/atom+xml,application/xml;q=0.9,*/*;q=0.5"},
        )

    def close(self) -> None:
        self.client.close()

    def _get(self, url: str, *, max_bytes: int | None = None) -> httpx.Response:
        response = self.client.get(url)
        response.raise_for_status()
        limit = self.max_bytes if max_bytes is None else max_bytes
        if len(response.content) > limit:
            raise ValueError(f"Response exceeded {limit} bytes")
        return response

    def fetch(self, source: Source) -> list[FetchedDocument]:
        from .source_discovery import METHOD, fetch_discovered_source
        if source.collection_method == METHOD:
            return fetch_discovered_source(self, source)
        if source.kind == "catalog":
            return fetch_catalog(self, source, canonicalize_url, public_page)
        if source.kind == "activityxing":
            return fetch_activityxing(self, source, canonicalize_url)
        if source.kind == "social":
            return fetch_social(self, source)
        if source.kind == "search":
            return self._fetch_search(source)
        if source.kind == "json":
            from .public_event_index import METHOD, fetch_event_index
            if source.collection_method == METHOD:
                return fetch_event_index(self, source)
            return self._fetch_json(source)
        if source.kind in {"rss", "atom"}:
            return self._fetch_feed(source)
        if source.kind == "sitemap":
            return self._fetch_sitemap(source)
        return self._fetch_html_source(source)

    def _fetch_search(self, source: Source) -> list[FetchedDocument]:
        from dataclasses import replace
        from .coverage import expand_search_query
        source = replace(source, search_query=expand_search_query(source.search_query))
        limit = min(10, max(1, source.max_follow_links))
        provider, results = search_results(self.client, source, min(20, limit * 3))
        documents = []
        seen_pages = set()
        relevant_count = 0
        for url, title, snippet in results:
            normalized = canonicalize_url(url)
            lead = FetchedDocument(source.id, normalized + "#radar-search-lead", title, snippet, snippet,
                metadata={"method": provider, "document_kind": "search_lead", "query": source.search_query, "target_url": url})
            if not relevant_search_lead(title, snippet):
                documents.append(replace(lead, metadata={**lead.metadata, 'quality_reason': 'irrelevant_search_result'}))
                continue
            if relevant_count >= limit:
                break
            relevant_count += 1
            try:
                final_url, html = public_page(self.client, url, self.max_bytes)
                page = self._parse_html(source.id, final_url, html, source)
                if page.url not in seen_pages:
                    seen_pages.add(page.url)
                    documents.extend(self._html_documents(page, html))
            except Exception as exc:
                lead = replace(lead, metadata={**lead.metadata, "scan_error": f"{type(exc).__name__}: {exc}"[:300]})
            documents.append(lead)
        if results and not relevant_count:
            documents[0] = replace(documents[0], metadata={**documents[0].metadata, 'scan_error': 'search provider returned no relevant results'})
        return documents

    def _fetch_json(self, source: Source) -> list[FetchedDocument]:
        response = self._get(source.url)
        payload = response.json()
        if isinstance(payload, dict):
            items = payload.get("items") or payload.get("data") or []
        elif isinstance(payload, list):
            items = payload
        else:
            items = []
        documents: list[FetchedDocument] = []
        for item in items[:50]:
            if not isinstance(item, dict):
                continue
            name = item.get("full_name") or item.get("name") or item.get("title")
            url = item.get("html_url") or item.get("url")
            if not name or not isinstance(url, str) or not url.startswith(("http://", "https://")):
                continue
            description = (item.get("description") or item.get("summary") or "").strip()
            topics = item.get("topics") or item.get("tags") or []
            language = item.get("language") or ""
            updated = item.get("updated_at") or item.get("published_at") or ""
            text = " ".join(str(value) for value in (name, description, " ".join(topics) if isinstance(topics, list) else topics, language, updated))
            documents.append(FetchedDocument(
                source_id=source.id,
                url=canonicalize_url(url),
                title=f"{name} · GitHub Robotics",
                snippet=description or "Public robotics repository and open-source collaboration lead.",
                text=text[:80_000],
                published_at=updated or None,
                metadata={"method": "json", "configured_url": source.url, "repository": name},
            ))
        return documents

    def _fetch_html_source(self, source: Source) -> list[FetchedDocument]:
        response = self._get(source.url)
        root = self._parse_html(source.id, str(response.url), response.text, source)
        documents = self._html_documents(root, response.text)
        if source.directory_only and not blocked_reason(root):
            from dataclasses import replace
            documents[0] = replace(documents[0], metadata={**documents[0].metadata, 'document_kind': 'event_collection'})
        if blocked_reason(root):
            return documents
        if not source.follow_links or source.max_follow_links == 0:
            return documents

        root_host = urlparse(str(response.url)).netloc.lower()
        seen = {canonicalize_url(root.url)}
        candidates: list[tuple[str, str]] = []
        soup = BeautifulSoup(response.text, "html.parser")
        for anchor in soup.select("a[href]"):
            href = anchor.get("href", "").strip()
            label = anchor.get_text(" ", strip=True)
            if href and len(label) < 4:
                for parent in list(anchor.parents)[:4]:
                    if parent.name in {"body", "html"}:
                        break
                    candidate = parent.get_text(" ", strip=True)
                    if 20 <= len(candidate) <= 1800 and len(parent.select("a[href]")) <= 2:
                        label = candidate
                        break
            if not href or not label or len(label) < 4:
                continue
            target = canonicalize_url(urljoin(str(response.url), href))
            parsed = urlparse(target)
            if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() != root_host:
                continue
            if re.search(r"/(?:account|login|signin|sign-in|auth|cli)(?:/|$)", parsed.path, re.I):
                continue
            if target in seen:
                continue
            # Match visible label and path, not the host name (e.g. careers.dji.com).
            searchable = (label + " " + parsed.path).lower()
            if (relevant_search_lead(label, '') if source.directory_only else any(term in searchable for term in LINK_TERMS)):
                seen.add(target)
                candidates.append((target, label))
            if len(candidates) >= source.max_follow_links:
                break

        for target, label in candidates:
            try:
                time.sleep(0.15)
                child = self._get(target)
                content_type = child.headers.get("content-type", "").lower()
                if (content_type and "html" not in content_type and "xhtml" not in content_type
                        and not child.text.lstrip().lower().startswith(("<!doctype html", "<html", "<?xml"))):
                    continue
                parsed_child = self._parse_html(source.id, str(child.url), child.text, source, fallback_title=label)
                documents.extend(self._html_documents(parsed_child, child.text))
            except Exception:
                # The parent discovery is still useful; inaccessible child pages are not retried or bypassed.
                continue
        return documents

    def _html_documents(self, root: FetchedDocument, html: str) -> list[FetchedDocument]:
        from dataclasses import replace
        if blocked_reason(root):
            return [root]
        events = extract_structured_events(root.source_id, root.url, html)
        if not events:
            return [root]
        return [replace(root, metadata={**root.metadata, "document_kind": "event_collection"}), *events]

    def _parse_html(self, source_id: str, url: str, html: str, source: Source,
                    fallback_title: str | None = None) -> FetchedDocument:
        soup = BeautifulSoup(html, "html.parser")
        registration_url_candidate = ""
        current_host = urlparse(url).hostname
        for anchor in soup.select("a[href]"):
            label = " ".join(anchor.stripped_strings) or str(anchor.get("aria-label") or "")
            if not re.search(r"报名|注册|申请|参赛|register|apply|sign\s*up", label, re.I):
                continue
            target = urljoin(url, anchor.get("href", ""))
            parsed_target = urlparse(target)
            if parsed_target.scheme in {"http", "https"} and parsed_target.hostname == current_host and not re.search(r"/(?:login|signin|auth|captcha)(?:/|$)", parsed_target.path, re.I):
                registration_url_candidate = canonicalize_url(target)
                break
        for node in soup(["script", "style", "noscript", "svg", "canvas", "nav", "footer"]):
            node.decompose()
        og_title = soup.find("meta", attrs={"property": "og:title"})
        document_title = soup.title.get_text(" ", strip=True) if soup.title else ""
        h1 = soup.find("h1")
        heading = h1.get_text(" ", strip=True) if h1 else ""
        title = (
            (og_title.get("content", "").strip() if og_title else "")
            or document_title
            or heading
            or fallback_title
            or urlparse(url).netloc
        )
        if title.strip().lower() in {"简介", "介绍", "活动介绍", "比赛介绍", "overview", "home"} and fallback_title:
            title = fallback_title
        description = ""
        for attrs in ({"name": "description"}, {"property": "og:description"}):
            meta = soup.find("meta", attrs=attrs)
            if meta and meta.get("content"):
                description = meta["content"].strip()
                break
        published = None
        for attrs in (
            {"property": "article:published_time"},
            {"name": "date"},
            {"itemprop": "datePublished"},
        ):
            meta = soup.find("meta", attrs=attrs)
            if meta and meta.get("content"):
                published = meta["content"].strip()
                break
        main = soup.select_one('main, article, [role="main"]') or soup.body or soup
        body = "\n".join(re.sub(r"[^\S\n]+", " ", line).strip() for line in main.get_text("\n", strip=True).splitlines() if line.strip())[:80_000]
        snippet = description or body[:650]
        from .source_discovery import channel_links
        digest = hashlib.sha256((title + "\n" + body).encode("utf-8", errors="replace")).hexdigest()
        return FetchedDocument(
            source_id=source_id,
            url=canonicalize_url(url),
            title=title[:500],
            snippet=snippet[:1200],
            text=body,
            published_at=published,
            metadata={"method": "html", "configured_url": source.url, "content_sha256": digest, "publisher_channels": channel_links(url, html), "registration_url_candidate": registration_url_candidate},
        )

    def _fetch_feed(self, source: Source) -> list[FetchedDocument]:
        response = self._get(source.url)
        root = ET.fromstring(response.content)
        documents: list[FetchedDocument] = []
        for entry in root.iter():
            if _local_name(entry.tag) not in {"item", "entry"}:
                continue
            values: dict[str, str] = {}
            link = ""
            for child in list(entry):
                name = _local_name(child.tag)
                if name == "link":
                    link = child.attrib.get("href") or (child.text or "").strip()
                elif name in {"title", "description", "summary", "content", "pubdate", "published", "updated"}:
                    values[name] = " ".join("".join(child.itertext()).split())
            title = values.get("title", "").strip()
            url = canonicalize_url(urljoin(source.url, link or source.url))
            text = " ".join(filter(None, [values.get("summary"), values.get("description"), values.get("content")]))
            if title:
                documents.append(FetchedDocument(
                    source_id=source.id, url=url, title=title[:500],
                    snippet=(text or title)[:1200], text=text[:80_000],
                    published_at=values.get("published") or values.get("updated") or values.get("pubdate"),
                    metadata={"method": source.kind, "configured_url": source.url},
                ))
            if len(documents) >= 50:
                break
        return documents

    def _fetch_sitemap(self, source: Source) -> list[FetchedDocument]:
        response = self._get(source.url)
        root = ET.fromstring(response.content)
        locations = [node.text.strip() for node in root.iter() if _local_name(node.tag) == "loc" and node.text]
        if _local_name(root.tag) == "sitemapindex":
            locations = locations[:3]
            nested: list[str] = []
            for location in locations:
                try:
                    child = ET.fromstring(self._get(location).content)
                    nested.extend(node.text.strip() for node in child.iter()
                                  if _local_name(node.tag) == "loc" and node.text)
                except Exception:
                    continue
            locations = nested
        documents: list[FetchedDocument] = []
        for location in locations[:20]:
            try:
                page = self._get(location)
                documents.extend(self._html_documents(self._parse_html(source.id, str(page.url), page.text, source), page.text))
                time.sleep(0.15)
            except Exception:
                continue
        return documents
