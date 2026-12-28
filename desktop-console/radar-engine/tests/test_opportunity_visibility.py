from datetime import date, timedelta

from radar_engine.config import Source
from radar_engine.extractor import extract_opportunity
from radar_engine.models import FetchedDocument
from radar_engine.participation import classify_opportunity_visibility
from radar_engine.storage import RadarStore


def test_visibility_uses_participation_dates_and_official_future_editions():
    today = date(2026, 12, 5)

    assert classify_opportunity_visibility(
        {"deadline": "2026-12-04", "submission_deadline": "2026-12-12", "event_end_date": "2026-12-01"},
        today,
    )[0] == "active"
    assert classify_opportunity_visibility(
        {"deadline": "2026-12-04", "start_date": "2027-01-10"},
        today,
    )[0] == "historical"
    assert classify_opportunity_visibility({"start_date": "2027-01-10"}, today)[0] == "upcoming"
    assert classify_opportunity_visibility(
        {"start_date": "2026-11-01", "event_end_date": "2026-11-02"},
        today,
    )[0] == "historical"
    assert classify_opportunity_visibility(
        {"event_start_at": "2026-12-01T09:00:00", "event_end_at": "2026-12-10T18:00:00"},
        today,
    )[0] == "active"
    assert classify_opportunity_visibility(
        {"title": "RoboCup 2027", "source_trust_level": "official"},
        today,
    )[0] == "upcoming"
    assert classify_opportunity_visibility(
        {"title": "RoboCup 2027", "source_trust_level": "platform"},
        today,
    )[0] == "needs_verification"
    assert classify_opportunity_visibility(
        {
            "title": "2026年第二十届iCAN大学生创新创业大赛",
            "source_trust_level": "official",
            "summary": "相关资料提及2027年其他活动",
        },
        today,
    )[0] == "needs_verification"
    assert classify_opportunity_visibility(
        {"title": "科技创业营", "summary": "长期报名"},
        today,
    )[0] == "active"
    assert classify_opportunity_visibility(
        {"title": "竞赛/活动 - ModelScope", "deadline": "2026-12-10"},
        today,
    )[0] == "needs_verification"
    assert classify_opportunity_visibility(
        {"deadline": "2026-12-05", "summary": "报名已截止"},
        today,
    )[0] == "historical"
    assert classify_opportunity_visibility(
        {"deadline": "2026-12-05", "submission_deadline": "2026-12-06", "summary": "报名已截止"},
        today,
    )[0] == "active"
    assert classify_opportunity_visibility(
        {"application_status": "applied_pending", "event_end_date": "2026-11-01"},
        today,
    )[0] == "active"
    assert classify_opportunity_visibility(
        {"title": "【测试专用】Build on SGLang 线上黑客松", "deadline": "2026-12-31"},
        today,
    )[0] == "needs_verification"
    assert classify_opportunity_visibility(
        {"title": "昇腾CANN社区任务【7月】", "deadline": "2026-12-31", "event_end_date": "2026-07-31"},
        today,
    )[0] == "historical"
    assert classify_opportunity_visibility(
        {"deadline": "2026-12-04", "event_start_at": "2026-12-01", "event_end_at": "2026-12-10"},
        today,
    )[0] == "active"
    assert classify_opportunity_visibility(
        {"deadline": "2026-12-04", "event_start_at": "2026-12-12", "event_end_at": "2026-12-15"},
        today,
    )[0] == "historical"


def test_same_source_document_duplicates_merge_even_when_identity_keys_differ():
    from radar_engine.storage import _group_opportunity_rows

    rows = [
        {"identity_key": "one", "fingerprint": "one", "source_id": "dji", "canonical_url": "https://careers.example/jobs", "title": "热招职位 - DJI大疆招聘"},
        {"identity_key": "two", "fingerprint": "two", "source_id": "dji", "canonical_url": "https://careers.example/jobs", "title": "热招职位 - DJI大疆招聘"},
        {"identity_key": "three", "fingerprint": "three", "source_id": "other", "canonical_url": "https://other.example/jobs", "title": "热招职位 - DJI大疆招聘"},
    ]

    groups = _group_opportunity_rows(rows)
    assert sorted(len(group) for group in groups) == [1, 2]


def test_cross_source_same_event_merges_only_when_start_date_matches():
    from radar_engine.storage import _group_opportunity_rows

    rows = [
        {"id": "modelscope", "identity_key": "modelscope-key", "fingerprint": "a", "source_id": "modelscope", "canonical_url": "https://modelscope.cn/event/437", "title": "2026魔搭开发者大会", "start_date": "2026-12-12"},
        {"id": "aggregator", "identity_key": "aggregator-key", "fingerprint": "b", "source_id": "aggregator", "canonical_url": "https://events.example/event/437", "title": "魔搭开发者大会", "start_date": "2026-12-12"},
        {"id": "next-edition", "identity_key": "next-key", "fingerprint": "c", "source_id": "other", "canonical_url": "https://other.example/event/2027", "title": "魔搭开发者大会", "start_date": "2027-12-12"},
    ]

    groups = _group_opportunity_rows(rows)
    assert sorted(len(group) for group in groups) == [1, 2]
    merged = next(group for group in groups if len(group) == 2)
    assert {item["id"] for item in merged} == {"modelscope", "aggregator"}


def test_cross_source_same_event_is_one_listing_and_detail_group(tmp_path):
    from radar_engine.storage import RadarStore

    today = date.today()
    event_date = (today + timedelta(days=30)).isoformat()
    sources = [
        Source(id="modelscope", name="ModelScope", url="https://modelscope.cn/events", kind="html", scope="forum,competition", region="China", trust_level="official", organizer="ModelScope"),
        Source(id="aggregator", name="Event Aggregator", url="https://events.example/list", kind="html", scope="forum,competition", region="China", trust_level="platform", organizer="Event Aggregator"),
    ]
    store = RadarStore(tmp_path / "cross-source.sqlite3")
    for source in sources:
        store.upsert_source(source)

    for source, title, slug in (
        (sources[0], "2026魔搭开发者大会", "modelscope-event"),
        (sources[1], "魔搭开发者大会", "aggregator-event"),
    ):
        structured = {
            "title": title,
            "structured_method": "visibility_test",
            "category": "forum",
            "event_start": event_date,
        }
        document = FetchedDocument(
            source_id=source.id,
            url=f"{source.url}/{slug}",
            title=title,
            snippet="",
            text=f"活动时间：{event_date}",
            metadata={"document_kind": "event_card", "structured_event": structured},
        )
        candidate = extract_opportunity(document, source)
        assert candidate is not None
        discovery_id = store.upsert_discovery(document)
        store.upsert_opportunity(discovery_id, source.id, document.url, candidate)

    visible = store.list_opportunities(limit=100)
    assert len(visible) == 1
    assert visible[0]["source_count"] == 2
    assert len(visible[0]["related_opportunity_ids"]) == 2
    detail = store.get_opportunity(visible[0]["related_opportunity_ids"][1])
    assert detail is not None
    assert detail["source_count"] == 2


def test_rejected_opportunities_are_not_in_default_list_or_counts(tmp_path):
    today = date.today()
    future = (today + timedelta(days=30)).isoformat()
    source = Source(
        id="rejected-test", name="Rejected Test", url="https://example.test/events",
        kind="html", scope="competition", region="China", trust_level="official",
    )
    store = RadarStore(tmp_path / "rejected.sqlite3")
    store.upsert_source(source)
    structured = {"title": "未来机器人挑战赛", "structured_method": "visibility_test", "category": "competition", "event_start": future}
    document = FetchedDocument(
        source_id=source.id, url="https://example.test/events/one", title="未来机器人挑战赛",
        snippet="", text=f"活动时间：{future}",
        metadata={"document_kind": "event_card", "structured_event": structured},
    )
    candidate = extract_opportunity(document, source)
    assert candidate is not None
    discovery_id = store.upsert_discovery(document)
    opportunity_id = store.upsert_opportunity(discovery_id, source.id, document.url, candidate)
    assert len(store.list_opportunities()) == 1
    store.review_opportunity(opportunity_id, "rejected", "不是有效活动")
    assert store.list_opportunities() == []
    assert len(store.list_opportunities(review_status="rejected")) == 1
    assert store.counts()["opportunities"] == 0


def test_opportunity_list_hides_historical_and_undated_records_by_default(tmp_path):
    today = date.today()
    past = (today - timedelta(days=30)).isoformat()
    future = (today + timedelta(days=30)).isoformat()
    source = Source(
        id="visibility-test",
        name="Visibility Test Official",
        url="https://example.test/events",
        kind="html",
        scope="competition,incubation",
        region="China",
        trust_level="official",
        organizer="Example Organizer",
    )
    store = RadarStore(tmp_path / "radar.sqlite3")
    store.upsert_source(source)

    def add(title: str, slug: str, fields: dict, snippet: str = "") -> None:
        structured = {
            "title": title,
            "structured_method": "visibility_test",
            "category": "competition",
            **fields,
        }
        document = FetchedDocument(
            source_id=source.id,
            url=f"https://example.test/{slug}",
            title=title,
            snippet=snippet,
            text=snippet,
            metadata={"document_kind": "event_card", "structured_event": structured},
        )
        candidate = extract_opportunity(document, source)
        assert candidate is not None
        discovery_id = store.upsert_discovery(document)
        store.upsert_opportunity(discovery_id, source.id, document.url, candidate)

    add("往届机器人挑战赛", "past", {"event_start": past, "event_end": past})
    add("报名已截止的未来赛事", "closed", {"registration_deadline": past, "event_start": future})
    add("仍可提交作品的赛事", "submission", {
        "event_start": past,
        "event_end": past,
        "submission_deadline": future,
    })
    add("即将举行的机器人赛事", "upcoming", {"event_start": future})
    add("RoboCup 2027", "robocup-2027", {})
    add("科技创业营", "incubation", {}, "长期报名")
    add("日期待核实的赛事", "unknown", {})

    visible = store.list_opportunities(limit=100)
    visible_titles = {item["title"] for item in visible}
    assert visible_titles == {
        "仍可提交作品的赛事",
        "即将举行的机器人赛事",
        "RoboCup 2027",
        "科技创业营",
    }

    all_records = store.list_opportunities(limit=100, include_history=True)
    statuses = {item["title"]: item["visibility_status"] for item in all_records}
    assert statuses["往届机器人挑战赛"] == "historical"
    assert statuses["报名已截止的未来赛事"] == "historical"
    assert statuses["仍可提交作品的赛事"] == "active"
    assert statuses["日期待核实的赛事"] == "needs_verification"


def test_upsert_does_not_reimport_low_value_historical_or_repository_records(tmp_path):
    source = Source(
        id="agg-cleanup-test", name="Cleanup Test", url="https://example.test/events",
        kind="html", scope="robotics", region="China", trust_level="platform",
    )
    store = RadarStore(tmp_path / "cleanup.sqlite3")
    store.upsert_source(source)
    past = (date.today() - timedelta(days=30)).isoformat()
    document = FetchedDocument(
        source_id=source.id, url="https://example.test/old-event", title="Campus Coding Hackathon",
        snippet="A campus coding hackathon.", text="A campus coding hackathon.",
        metadata={"document_kind": "event_card", "structured_event": {
            "title": "Campus Coding Hackathon", "category": "hackathon",
            "event_start": past, "event_end": past,
        }},
    )
    discovery_id = store.upsert_discovery(document)
    candidate = extract_opportunity(document, source)
    assert candidate is not None
    assert store.upsert_opportunity(discovery_id, source.id, document.url, candidate) == ""
    assert store.list_opportunities(limit=20, include_history=True) == []

    repository = {
        "title": "Robotics simulator repository", "summary": "Open-source robotics simulator",
        "category": "open_source", "delivery_format": "online", "review_status": "pending",
    }
    repository_discovery = store.upsert_discovery(FetchedDocument(
        source.id, "https://github.com/example/robotics-simulator", repository["title"],
        repository["summary"], repository["summary"],
    ))
    assert store.upsert_opportunity(
        repository_discovery, source.id, "https://github.com/example/robotics-simulator", repository
    ) == ""
    assert store.list_opportunities(limit=20, include_history=True) == []

