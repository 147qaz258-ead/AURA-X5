from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

from radar_engine.config import Source
from radar_engine.models import FetchedDocument
from radar_engine.extractor import extract_opportunity
from radar_engine.storage import RadarStore
from radar_engine.reminders import follow_opportunities, edition_watch_snapshot
from radar_engine.edition_tracker import edition_title_key, build_edition_query, run_due_watches


def test_title_key_and_query_target_next_edition():
    assert edition_title_key("2026年第16届机器人挑战赛") == edition_title_key("2027年第17届机器人挑战赛")
    query = build_edition_query({"title":"2026年第16届机器人挑战赛","organizer":"机器人协会"}, datetime(2026,12,1,tzinfo=timezone.utc))
    assert '"机器人挑战赛"' in query
    assert "2027" in query and "机器人协会" in query


def test_year_only_new_edition_is_recognized_when_old_event_has_no_year():
    from datetime import date
    from radar_engine.edition_tracker import _candidate_is_next
    watch = {"title":"机器人挑战赛","organizer":"机器人协会","canonical_url":"https://example.test/old"}
    candidate = {"title":"2027年机器人挑战赛","organizer":"机器人协会"}
    document = FetchedDocument("s","https://example.test/new","2027年机器人挑战赛","",
        "2027年机器人挑战赛，报名截止2027年1月20日")
    assert _candidate_is_next(watch,candidate,document,0.9,date(2026,12,1))


def test_weekly_next_edition_watch_creates_reviewable_hit_not_calendar_event(tmp_path):
    store = RadarStore(tmp_path / "edition.sqlite")
    source = Source("discover-cn-robot","全国机器人赛事","https://www.bing.com/search",
                    kind="search",scope="robotics",region="China",trust_level="platform",
                    search_query="机器人挑战赛",max_follow_links=4)
    store.upsert_source(source)
    old = FetchedDocument(source.id,"https://example.test/2026","2026年第16届机器人挑战赛",
        "机器人协会主办，报名截止2026年11月30日",
        "2026年第16届机器人挑战赛。主办方：机器人协会。报名截止：2026年11月30日。")
    old_candidate = extract_opportunity(old,source)
    assert old_candidate is not None
    old_discovery = store.upsert_discovery(old)
    old_id = store.upsert_opportunity(old_discovery,source.id,old.url,old_candidate)
    follow_opportunities(store,[old_id])

    new = FetchedDocument(source.id,"https://example.test/2027#division-a","2027年第17届机器人挑战赛",
        "机器人协会主办，报名截止2027年1月20日",
        "2027年第17届机器人挑战赛。主办方：机器人协会。报名截止：2027年1月20日。",
        metadata={"evidence_url":"https://example.test/2027"})
    new_second = FetchedDocument(source.id,"https://example.test/2027#division-b","2027年第17届机器人挑战赛",
        "机器人协会主办，报名截止2027年1月20日",
        "2027年第17届机器人挑战赛。主办方：机器人协会。报名截止：2027年1月20日。",
        metadata={"evidence_url":"https://example.test/2027"})
    class FakeFetcher:
        def fetch(self, query_source):
            assert "2027" in query_source.search_query
            return [new,new_second]

    now = datetime.now(timezone.utc) + timedelta(minutes=1)
    result = run_due_watches(store,FakeFetcher(),[source],now,limit=4)
    assert result["processed"] == 1
    assert result["hits"] == 2
    snapshot = edition_watch_snapshot(store)
    assert len(snapshot["hits"]) == 2
    assert len({item["canonical_url"] for item in snapshot["hits"]}) == 2
    assert snapshot["hits"][0]["title"] == "2027年第17届机器人挑战赛"
    assert snapshot["hits"][0]["status"] == "candidate"
    # The previous edition remains archived internally and never appears in the default opportunity list.
    assert len(store.list_opportunities()) == 0
    assert len(store.list_opportunities(include_history=True)) == 1
    assert snapshot["watches"][0]["last_status"] == "hits"


def test_watch_waits_seven_days_after_empty_search(tmp_path):
    store = RadarStore(tmp_path / "edition-empty.sqlite")
    source = Source("discover-cn-robot","全国机器人赛事","https://www.bing.com/search",
                    kind="search",search_query="机器人挑战赛")
    store.upsert_source(source)
    doc = FetchedDocument(source.id,"https://example.test/2026","2026年第16届机器人挑战赛",
        "报名截止2026年11月30日","2026年第16届机器人挑战赛报名截止2026年11月30日")
    candidate = extract_opportunity(doc,source)
    did = store.upsert_discovery(doc)
    oid = store.upsert_opportunity(did,source.id,doc.url,candidate)
    follow_opportunities(store,[oid])
    class EmptyFetcher:
        def fetch(self, source):
            return []
    now = datetime.now(timezone.utc) + timedelta(minutes=1)
    result = run_due_watches(store,EmptyFetcher(),[source],now)
    assert result["processed"] == 1 and result["hits"] == 0
    watch = edition_watch_snapshot(store)["watches"][0]
    assert watch["last_status"] == "no_results"
    assert watch["next_check_at"].startswith((now + timedelta(days=7)).date().isoformat())
