import json
from pathlib import Path

from radar_engine.config import Source
from radar_engine.extractor import extract_opportunity
from radar_engine.fetchers import SourceFetcher
from radar_engine.identity import opportunity_identity_base_key
from radar_engine.models import FetchedDocument
from radar_engine.service import RadarService
from radar_engine.storage import RadarStore
from radar_engine.structured_events import extract_structured_events


def source():
    return Source(id="test", name="Robotics Events", url="https://example.test/events", scope="robotics,competition", region="China", trust_level="official")


def html_events(items):
    return '<html><head><title>Robotics Events</title><script type="application/ld+json">' + json.dumps(items, ensure_ascii=False) + '</script></head><body>Robotics event collection</body></html>'


def item(date, city="深圳", event_id=None):
    value = {"@type":"Event", "name":"Robotics Challenge", "description":"Robotics challenge for developers", "startDate":date, "location":{"@type":"Place","address":{"addressLocality":city}}, "eventAttendanceMode":"https://schema.org/OfflineEventAttendanceMode"}
    if event_id:
        value["@id"] = event_id
    return value


def test_multiple_jsonld_events_are_distinct_and_not_registration_dates(tmp_path):
    s = source()
    fetcher = SourceFetcher()
    try:
        html = html_events([item("2027-01-15"), item("2027-02-15", "杭州")])
        root = fetcher._parse_html(s.id, s.url, html, s)
        docs = fetcher._html_documents(root, html)
        assert len(docs) == 3
        assert extract_opportunity(docs[0], s) is None
        store = RadarStore(tmp_path / "radar.sqlite3")
        store.upsert_source(s)
        for doc in docs[1:]:
            candidate = extract_opportunity(doc, s)
            assert candidate["registration_start"] is None
            assert candidate["deadline"] is None
            assert candidate["delivery_format"] == "offline"
            assert candidate["evidence_url"] == s.url
            assert any(e["field"] == "event_location" for e in candidate["field_evidence"])
            store.upsert_opportunity(store.upsert_discovery(doc), s.id, doc.url, candidate)
        assert len(store.list_opportunities()) == 2
    finally:
        fetcher.close()


def test_stable_structured_id_survives_rescheduling(tmp_path):
    s = source()
    store = RadarStore(tmp_path / "radar.sqlite3")
    store.upsert_source(s)
    ids = []
    for day in ["2027-01-15", "2027-02-15"]:
        doc = extract_structured_events(s.id, s.url, html_events([item(day, event_id="#challenge-1")]))[0]
        ids.append(store.upsert_opportunity(store.upsert_discovery(doc), s.id, doc.url, extract_opportunity(doc, s)))
    assert ids[0] == ids[1]
    assert len(store.list_opportunities()) == 1


def test_trailing_edition_year_is_not_erased():
    assert opportunity_identity_base_key("Robotics Challenge 2026") != opportunity_identity_base_key("Robotics Challenge 2027")
    assert opportunity_identity_base_key("机器人挑战赛 2026") != opportunity_identity_base_key("机器人挑战赛 2027")


def test_blocked_fetch_preserves_last_valid_page(tmp_path):
    s = source()
    config = tmp_path / "sources.json"
    config.write_text(json.dumps([{"id":s.id,"name":s.name,"url":s.url,"scope":s.scope,"region":"China","trust_level":"official"}]), encoding="utf-8")
    good = FetchedDocument(s.id,s.url,"Robotics Challenge 2027","Registration deadline: 2027-02-01.","Robotics Challenge 2027. Registration deadline: 2027-02-01.")
    bad = FetchedDocument(s.id,s.url,"验证码_哔哩哔哩","机器人赛事","Robot event CAPTCHA")
    class Fetcher:
        def __init__(self):
            self.doc = good
        def fetch(self, _source):
            return [self.doc]
    fetcher = Fetcher()
    service = RadarService(config,tmp_path/"radar.sqlite3",fetcher)
    service.scan_now()
    fetcher.doc = bad
    result = service.scan_now()
    assert result["status"] in {"partial","failed"}
    assert result["errors"][0]["error"] == "blocked_or_challenge"
    assert len(service.store.list_opportunities()) == 1
    with service.store.connect() as con:
        assert con.execute("SELECT title FROM discoveries WHERE canonical_url=?", (s.url,)).fetchone()[0] == good.title
        assert con.execute("SELECT COUNT(*) FROM discoveries").fetchone()[0] == 2


def test_field_evidence_and_date_conflict(tmp_path):
    s = source()
    store = RadarStore(tmp_path/"radar.sqlite3")
    store.upsert_source(s)
    for n, day in enumerate(["2027-02-01","2027-02-15"]):
        doc = FetchedDocument(s.id,f"https://example.test/notice-{n}","Robotics Challenge 2027",f"Registration deadline: {day}.",f"Robotics Challenge. Registration deadline: {day}.")
        candidate = extract_opportunity(doc,s)
        store.upsert_opportunity(store.upsert_discovery(doc),s.id,doc.url,candidate)
    rows = store.list_opportunities()
    assert len(rows) == 1
    assert rows[0]["field_conflicts"]["deadline"] == ["2027-02-01","2027-02-15"]
    assert len({e["url"] for e in rows[0]["field_evidence"] if e["field"]=="deadline"}) == 2
