from __future__ import annotations

from pathlib import Path
from dataclasses import replace
from threading import Lock
from time import monotonic

from .config import ROOT, Source, database_path, load_source_registry
from .extractor import extract_opportunity
from .fetchers import SourceFetcher
from .storage import RadarStore, utc_now
from .models import FetchedDocument
from .page_quality import blocked_reason
from .retry import retry_transient


SCAN_BATCH_SIZE = 4
PUBLIC_EVENT_INDEX_BATCH_SIZE = 40


class RadarService:
    def __init__(self, source_config: str | Path | None = None, db_path: str | Path | None = None,
                 fetcher: SourceFetcher | None = None):
        self.source_config_path = (
            Path(source_config).expanduser().resolve()
            if source_config
            else (ROOT / "config" / "sources.json").resolve()
        )
        self.configured_sources, self.config_fingerprint = load_source_registry(self.source_config_path)
        self.sources = list(self.configured_sources)
        self.store = RadarStore(db_path or database_path())
        self.store.recover_interrupted_scans()
        self.fetcher = fetcher or SourceFetcher()
        self._scan_lock = Lock()
        for source in self.sources:
            self.store.upsert_source(source)
        self.refresh_discovered_sources()
        self._seed_tracked_opportunities()

    def _seed_tracked_opportunities(self) -> None:
        # An explicitly tracked official notice remains visible even if fetching fails.
        # Never replace an existing row or manufacture an unannounced date.
        source = next((s for s in self.sources if s.id == "bilibili-ai-creation-s2" and s.enabled), None)
        if source is None:
            return
        title = "B站AI创造公开赛 S2"
        summary = "官方规则：2026年10月24日起征集AI创造主题原创视频；投稿截止和数据统计截止以另行公告为准，获奖名单于统计截止后15个自然日内公布。"
        with self.store.connect() as connection:
            rows = connection.execute("SELECT id,title,canonical_url FROM opportunities WHERE source_id=? AND canonical_url=?", (source.id, source.url)).fetchall()
            if rows:
                # Repair only the known tracked notice damaged by a previous challenge page.
                # Preserve primary ID, review/application status, all user dates and raw discovery.
                from .identity import opportunity_identity_base_key, identity_group_key
                base = opportunity_identity_base_key(title, summary)
                key = identity_group_key(base, "哔哩哔哩")
                for row in rows:
                    if not blocked_reason(FetchedDocument(source.id, source.url, row['title'], '', '')):
                        continue
                    connection.execute("""UPDATE opportunities SET title=?,summary=?,source_title=?,category='competition',organizer=?,identity_organizer=?,identity_base_key=?,identity_key=?,delivery_format='online',event_location='',geography=?,confidence='high',evidence_snippet=? WHERE id=?""",
                        (title, summary, title, '哔哩哔哩', '哔哩哔哩', base, key, '线上活动（无实体举办地）', summary, row['id']))
                    connection.execute("UPDATE opportunity_sources SET source_title=?, evidence_snippet=? WHERE opportunity_id=? AND canonical_url=?", (title, summary, row['id'], source.url))
                return
            exists = connection.execute("SELECT 1 FROM opportunities WHERE source_id=? OR canonical_url=? LIMIT 1", (source.id, source.url)).fetchone()
        if exists:
            return
        document = FetchedDocument(source.id, source.url, title, summary, summary)
        discovery_id = self.store.upsert_discovery(document)
        self.store.upsert_opportunity(discovery_id, source.id, source.url, {
            "title": title, "summary": summary, "category": "competition", "organizer": "哔哩哔哩",
            "geography": "中国", "delivery_format": "online", "start_date": None, "deadline": None,
            "result_date": None, "deadline_status": "unknown", "eligibility": "以官方参赛账号及原创稿件规则为准",
            "benefits": "作品展示、用户反馈、奖励与潜在孵化机会", "confidence": "high", "tags": ["AI", "作品曝光"],
            "evidence_url": source.url, "evidence_snippet": summary, "review_status": "accepted",
            "fingerprint": "tracked-bilibili-ai-creation-s2",
        })

    @property
    def is_scanning(self) -> bool:
        return self._scan_lock.locked()

    def close(self) -> None:
        close = getattr(self.fetcher, "close", None)
        if callable(close):
            close()

    def refresh_discovered_sources(self):
        from .source_discovery import enabled_sources
        auto = enabled_sources(self.store, self.configured_sources)
        for source in auto:
            self.store.upsert_source(source)
        self.sources = [*self.configured_sources, *auto]

    def maintain_sources(self):
        from .source_discovery import verify_due_candidates
        if not self._scan_lock.acquire(blocking=False):
            return False
        try:
            verify_due_candidates(self.store, self.fetcher)
            self.refresh_discovered_sources()
            return True
        finally:
            self._scan_lock.release()

    def scan_due_edition_watches(self):
        from .edition_tracker import run_due_watches
        if not self._scan_lock.acquire(blocking=False):
            return {"processed": 0, "hits": 0, "errors": [], "busy": True}
        try:
            return run_due_watches(self.store, self.fetcher, self.sources, limit=4)
        finally:
            self._scan_lock.release()

    def selected_sources(self, source_ids: list[str] | None = None) -> list[Source]:
        selected = [source for source in self.sources if source.enabled]
        if source_ids is not None:
            allowed = set(source_ids)
            selected = [source for source in selected if source.id in allowed]
        return selected

    def create_scan(self, source_ids: list[str] | None = None) -> str:
        sources = self.selected_sources(source_ids)
        return self.store.create_scan(len(sources), [source.id for source in sources])

    def pending_scan_ids(self, limit: int = 1) -> list[str]:
        return self.store.list_resumable_scans(limit)

    def resume_pending_scans(self, limit: int = 1, max_sources: int | None = None) -> list[dict]:
        """Resume queued scans from their first unfinished source after a process restart."""
        results = []
        for scan_id in self.pending_scan_ids(limit):
            results.append(self.run_scan(scan_id, max_sources=max_sources))
        return results

    def run_scan(
        self, scan_id: str, source_ids: list[str] | None = None, max_sources: int | None = None
    ) -> dict:
        if max_sources is not None and max_sources < 1:
            raise ValueError("max_sources must be at least 1")
        if not self._scan_lock.acquire(blocking=False):
            self.store.finish_scan(
                scan_id,
                "skipped",
                0,
                0,
                [{"source_id": "", "source": "scheduler", "error": "Another scan is already running."}],
            )
            return self.store.get_scan(scan_id) or {"id": scan_id, "status": "skipped"}

        try:
            queue = self.store.list_scan_queue(scan_id)
            if not queue:
                selected = self.selected_sources(source_ids)
                self.store.prepare_scan_queue(scan_id, [source.id for source in selected])
                queue = self.store.list_scan_queue(scan_id)

            source_by_id = {source.id: source for source in self.sources}
            pending_rows = [row for row in queue if row["status"] in {"pending", "running"}]
            if max_sources is not None:
                pending_rows = pending_rows[:max_sources]
            sources = []
            for row in pending_rows:
                source = source_by_id.get(row["source_id"])
                if source is None or not source.enabled:
                    self.store.mark_scan_source(
                        scan_id, row["source_id"], "done", 0, 0,
                        "Source is no longer configured or enabled; skipped during resume.",
                    )
                    continue
                sources.append(source)

            self.store.mark_scan_running(scan_id)
            from .coverage import query_context
            for configured_source in sources:
                source = configured_source
                self.store.mark_scan_source(scan_id, source.id, "running")
                source_started_at = utc_now()
                source_timer = monotonic()
                source_document_count = 0
                source_opportunity_count = 0
                source_discovery_ids: set[str] = set()
                source_opportunity_ids: set[str] = set()
                source_discovery_count = 0
                source_error = ""
                context = {}
                try:
                    context = query_context(source, source_started_at)
                    if context["executed_query"]:
                        source = replace(source, search_query=context["executed_query"])
                    from .public_event_index import METHOD as PUBLIC_EVENT_INDEX_METHOD
                    batched_index = source.collection_method == PUBLIC_EVENT_INDEX_METHOD
                    if batched_index and self.store.has_scan_documents(scan_id, source.id):
                        progress = self.store.scan_document_progress(scan_id, source.id)
                        source_document_count = progress["total"]
                        documents = self.store.pending_scan_documents(
                            scan_id, source.id, PUBLIC_EVENT_INDEX_BATCH_SIZE
                        )
                    else:
                        fetched_documents = retry_transient(lambda: self.fetcher.fetch(source))
                        if batched_index:
                            source_document_count = self.store.stage_scan_documents(
                                scan_id, source.id, fetched_documents
                            )
                            documents = self.store.pending_scan_documents(
                                scan_id, source.id, PUBLIC_EVENT_INDEX_BATCH_SIZE
                            )
                        else:
                            documents = fetched_documents
                            source_document_count = len(documents)
                    blocked = []
                    processed_documents: dict[str, str | None] = {}
                    for document in documents:
                        reason = blocked_reason(document)
                        if reason:
                            blocked.append({"source_id": source.id, "source": source.name,
                                            "url": document.url, "error": reason})
                            # Preserve the last successful document and separately retain the failure evidence.
                            blocked_doc = replace(
                                document,
                                url=document.url.split("#")[0] + "#radar-blocked",
                                metadata={**document.metadata, "blocked_url": document.url, "blocked_reason": reason},
                            )
                            discovery_id = self.store.upsert_discovery(blocked_doc)
                            source_discovery_ids.add(discovery_id)
                            if batched_index:
                                processed_documents[document.url] = None
                            continue
                        discovery_id = self.store.upsert_discovery(document)
                        source_discovery_ids.add(discovery_id)
                        if document.metadata.get("scan_error"):
                            blocked.append({
                                "source_id": source.id, "source": source.name,
                                "url": document.metadata.get("target_url", document.url),
                                "error": document.metadata["scan_error"],
                            })
                        candidate = extract_opportunity(document, source)
                        from .source_discovery import remember_document
                        remember_document(self.store, source, document, discovery_id, candidate)
                        if candidate:
                            opportunity_id = self.store.upsert_opportunity(
                                discovery_id, source.id, document.url, candidate
                            )
                            if opportunity_id:
                                source_opportunity_ids.add(opportunity_id)
                                if batched_index:
                                    processed_documents[document.url] = opportunity_id
                            else:
                                self.store.mark_opportunity_low_confidence(discovery_id)
                                if batched_index:
                                    processed_documents[document.url] = None
                        else:
                            self.store.mark_opportunity_low_confidence(discovery_id)
                            if batched_index:
                                processed_documents[document.url] = None

                    if batched_index:
                        self.store.complete_scan_documents(scan_id, source.id, processed_documents)
                        progress = self.store.scan_document_progress(scan_id, source.id)
                        source_opportunity_count = progress["opportunities"]
                        if progress["pending"]:
                            self.store.mark_scan_source(
                                scan_id, source.id, "pending", progress["processed"],
                                source_opportunity_count, "",
                            )
                            continue
                        source_discovery_count = progress["processed"]
                    else:
                        source_discovery_count = len(source_discovery_ids)
                        source_opportunity_count = len(source_opportunity_ids)
                    no_results_only = bool(blocked) and all(
                        "search provider returned no relevant results" in str(item.get("error") or "").lower()
                        for item in blocked
                    )
                    source_error = "" if no_results_only else "；".join(
                        str(item.get("error") or "") for item in blocked[:5]
                    )
                    source_status = (
                        "no_results" if no_results_only or (not documents and source.kind in {"search", "social"})
                        else "blocked_or_failed" if blocked else "ok"
                    )
                    self.store.record_source_attempt(
                        scan_id, source.id, source_status, source_document_count, source_opportunity_count,
                        0 if no_results_only else len(blocked),
                        int((monotonic() - source_timer) * 1000), source_error, source_started_at, **context,
                    )
                    self.store.update_source_status(source.id, source_status)
                    self.store.mark_scan_source(
                        scan_id, source.id, "done",
                        source_discovery_count, source_opportunity_count, source_error,
                    )
                except Exception as exc:
                    message = f"{type(exc).__name__}: {exc}"[:600]
                    source_error = message
                    self.store.record_source_attempt(
                        scan_id, source.id, "failed", source_document_count, source_opportunity_count,
                        1, int((monotonic() - source_timer) * 1000), message, source_started_at, **context,
                    )
                    self.store.update_source_status(source.id, "blocked_or_failed")
                    self.store.mark_scan_source(
                        scan_id, source.id, "done", len(source_discovery_ids),
                        len(source_opportunity_ids), message,
                    )

            totals = self.store.scan_queue_totals(scan_id)
            errors = self.store.scan_queue_errors(scan_id)
            if totals["pending_count"]:
                status = "queued"
            else:
                status = "completed" if not errors else "partial" if (
                    totals["discovery_count"] or totals["opportunity_count"]
                ) else "failed"
            self.store.finish_scan(
                scan_id, status, totals["discovery_count"], totals["opportunity_count"], errors
            )
            return self.store.get_scan(scan_id) or {"id": scan_id, "status": "unknown"}
        finally:
            self._scan_lock.release()

    def scan_now(self, source_ids: list[str] | None = None, max_sources: int | None = None) -> dict:
        scan_id = self.create_scan(source_ids)
        return self.run_scan(scan_id, source_ids, max_sources)
