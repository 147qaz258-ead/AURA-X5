import json

from radar_engine.config import Source
from radar_engine.service import RadarService
from radar_engine.storage import RadarStore
from radar_engine.models import FetchedDocument


def test_source_attempt_history_tracks_successful_empty_fetch_and_exception(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(json.dumps([
        {"id": "empty", "name": "Empty Feed", "url": "https://empty.example.test/events", "kind": "html", "trust_level": "official"},
        {"id": "broken", "name": "Broken Feed", "url": "https://broken.example.test/events", "kind": "html", "trust_level": "platform"},
        {"id": "no-results", "name": "No Results Search", "url": "https://search.example.test/query", "kind": "html", "trust_level": "platform"},
    ]), encoding="utf-8")

    class Fetcher:
        def fetch(self, source):
            if source.id == "broken":
                raise RuntimeError("HTTP 503")
            if source.id == "no-results":
                return [FetchedDocument(
                    source_id=source.id, url=source.url, title="Search status",
                    snippet="", text="", metadata={"scan_error": "search provider returned no relevant results"},
                )]
            return []

    service = RadarService(config, tmp_path / "radar.sqlite3", Fetcher())
    result = service.scan_now()
    assert result["status"] == "partial"

    with service.store.connect() as connection:
        rows = {
            row["source_id"]: dict(row)
            for row in connection.execute("SELECT * FROM source_scan_attempts")
        }
    assert rows["empty"]["status"] == "ok"
    assert rows["empty"]["document_count"] == 0
    assert rows["broken"]["status"] == "failed"
    assert "HTTP 503" in rows["broken"]["error"]
    assert rows["no-results"]["status"] == "no_results"
    assert rows["no-results"]["error_count"] == 0


def test_recent_source_success_rate_flags_persistently_unreliable_source(tmp_path):
    store = RadarStore(tmp_path / "radar.sqlite3")
    source = Source(
        id="unstable", name="Unstable Source", url="https://unstable.example.test/events",
        kind="html", scope="robotics", region="China", trust_level="platform",
    )
    store.upsert_source(source)

    for index in range(10):
        scan_id = store.create_scan(1)
        store.mark_scan_running(scan_id)
        status = "blocked_or_failed" if index < 4 else "no_results" if index == 4 else "ok"
        error = "HTTP 403" if status == "blocked_or_failed" else "search provider returned no relevant results" if status == "no_results" else ""
        store.record_source_attempt(
            scan_id, source.id, status, document_count=2 if status == "ok" else 0,
            opportunity_count=1 if status == "ok" else 0, error_count=1 if status == "blocked_or_failed" else 0,
            duration_ms=120, error=error,
        )
        store.update_source_status(source.id, status)
        store.finish_scan(scan_id, "partial" if status == "blocked_or_failed" else "completed", 0, 0,
                           [{"source_id": source.id, "source": source.name, "error": error}] if status == "blocked_or_failed" else [])

    diagnostics = store.diagnostics()
    detail = next(item for item in diagnostics["attention_sources"] if item["id"] == source.id)
    assert detail["recent_attempts"] == 10
    assert detail["recent_success_rate"] == 60
    assert detail["status"] == "degraded"
    assert detail["last_success_at"]
    assert diagnostics["summary"]["degraded_sources"] == 1
