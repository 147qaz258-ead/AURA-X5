from datetime import datetime, timedelta, timezone

from radar_engine.config import Source
from radar_engine.scheduling import source_schedule, load_schedule
from radar_engine.storage import RadarStore
from radar_engine.models import FetchedDocument
from radar_engine.extractor import extract_opportunity
from radar_engine.reminders import follow_opportunities


def test_priority_cadence_and_independent_backoff():
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    sources = [Source(id=s, name=s, url="https://example.test") for s in ("normal","wechat-priority","xhs-blocked","new")]
    attempts = [{"source_id":s, "status":status, "finished_at":(now-timedelta(hours=hours)).isoformat()}
                for s,status,hours in [("normal","ok",4),("wechat-priority","no_results",4),("xhs-blocked","blocked_or_failed",4),("xhs-blocked","failed",8)]]
    result = {x["source_id"]:x for x in source_schedule(sources, attempts, now)}
    assert not result["normal"]["due"]
    assert result["wechat-priority"]["due"]
    assert not result["xhs-blocked"]["due"]
    assert result["xhs-blocked"]["consecutive_failures"] == 2
    assert result["new"]["due"]


def test_followed_near_deadline_gets_urgent_independent_cadence():
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    source = Source("normal", "normal", "https://example.test")
    priorities = {"normal": 2}
    result = source_schedule([source], [], now, 360, priorities)[0]
    assert result["interval_minutes"] == 30
    assert result["reason"] == "deadline_urgent"
    assert result["deadline_days_remaining"] == 2
    assert result["due"] is True
    assert result["overdue_minutes"] == 0


def test_sleep_catch_up_marks_overdue_sources():
    now = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    source = Source("normal", "normal", "https://example.test")
    attempts = [{"source_id": "normal", "status": "ok", "finished_at": (now-timedelta(hours=12)).isoformat()}]
    result = source_schedule([source], attempts, now)[0]
    assert result["due"] is True
    assert result["overdue_minutes"] == 360


def test_only_followed_officially_verified_near_deadline_raises_priority(tmp_path):
    store = RadarStore(tmp_path / "urgent.sqlite")
    source = Source("official-deadline", "官方赛事", "https://example.test", trust_level="official")
    store.upsert_source(source)
    document = FetchedDocument(source.id, source.url, "2026年机器人挑战赛",
        "报名截止：2026年12月3日", "2026年机器人挑战赛。报名截止：2026年12月3日。")
    candidate = extract_opportunity(document, source)
    assert candidate and candidate["deadline"] == "2026-12-03"
    discovery = store.upsert_discovery(document)
    opportunity_id = store.upsert_opportunity(discovery, source.id, document.url, candidate)
    now = datetime(2026, 12, 1, 0, tzinfo=timezone.utc)
    assert load_schedule(store, [source], now)[0]["interval_minutes"] == 360
    follow_opportunities(store, [opportunity_id])
    schedule = load_schedule(store, [source], now)[0]
    assert schedule["interval_minutes"] == 30
    assert schedule["reason"] == "deadline_urgent"


def test_schedule_persists_across_store_restart(tmp_path):
    path = tmp_path / "schedule.sqlite"
    store = RadarStore(path)
    source = Source("test", "test", "https://example.test")
    store.upsert_source(source)
    scan = store.create_scan(1)
    store.record_source_attempt(scan, source.id, "ok")
    assert not load_schedule(RadarStore(path), [source])[0]["due"]
