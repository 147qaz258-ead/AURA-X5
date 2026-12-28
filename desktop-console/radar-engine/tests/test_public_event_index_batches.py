import json

from radar_engine.models import FetchedDocument
from radar_engine.public_event_index import METHOD
from radar_engine.service import PUBLIC_EVENT_INDEX_BATCH_SIZE, RadarService


class FakeFetcher:
    def __init__(self, documents):
        self.documents = documents
        self.calls = 0

    def fetch(self, source):
        self.calls += 1
        return self.documents


def test_public_index_scan_is_persistently_batched_and_resumable(tmp_path):
    source_config = tmp_path / "sources.json"
    source_config.write_text(json.dumps([{
        "id": "test-public-index",
        "name": "Test public index",
        "url": "https://index.example/events.json",
        "kind": "json",
        "scope": "robotics,ai,hardware,hackathon,competition,open_source",
        "region": "global",
        "trust_level": "platform",
        "enabled": True,
        "collection_method": METHOD,
    }]), encoding="utf-8")

    documents = []
    for index in range(PUBLIC_EVENT_INDEX_BATCH_SIZE + 5):
        title = f"2027 AI 黑客松 第{index}场"
        documents.append(FetchedDocument(
            source_id="test-public-index",
            url=f"https://events.example/{index}",
            title=title,
            snippet=title,
            text=title,
            metadata={
                "document_kind": "event_card",
                "structured_event": {
                    "title": title,
                    "structured_method": "public_aggregator_index",
                    "delivery_format": "online",
                    "category": "hackathon",
                    "organizer": f"主办方{index}",
                },
            },
        ))

    fetcher = FakeFetcher(documents)
    service = RadarService(
        source_config=source_config,
        db_path=tmp_path / "radar.sqlite",
        fetcher=fetcher,
    )
    try:
        first = service.scan_now(["test-public-index"])
        assert first["status"] == "queued"
        progress = service.store.scan_document_progress(first["id"], "test-public-index")
        assert progress == {
            "total": PUBLIC_EVENT_INDEX_BATCH_SIZE + 5,
            "processed": PUBLIC_EVENT_INDEX_BATCH_SIZE,
            "pending": 5,
            "opportunities": PUBLIC_EVENT_INDEX_BATCH_SIZE,
        }

        second = service.run_scan(first["id"], max_sources=1)
        assert second["status"] == "completed"
        assert fetcher.calls == 1
        assert service.store.scan_document_progress(first["id"], "test-public-index") == {
            "total": PUBLIC_EVENT_INDEX_BATCH_SIZE + 5,
            "processed": PUBLIC_EVENT_INDEX_BATCH_SIZE + 5,
            "pending": 0,
            "opportunities": PUBLIC_EVENT_INDEX_BATCH_SIZE + 5,
        }
        counts = service.store.counts()
        assert counts["total_opportunities"] == PUBLIC_EVENT_INDEX_BATCH_SIZE + 5
        assert counts["needs_verification"] == PUBLIC_EVENT_INDEX_BATCH_SIZE + 5
        assert counts["opportunities"] == 0
        with service.store.connect() as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM scan_document_queue WHERE scan_id=? AND status='processed' AND payload_json='{}'",
                (first["id"],),
            ).fetchone()[0] == PUBLIC_EVENT_INDEX_BATCH_SIZE + 5
    finally:
        service.close()
