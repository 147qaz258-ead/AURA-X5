from __future__ import annotations

from threading import Event, Thread

from radar_engine.config import Source
from radar_engine.extractor import extract_delivery_format, extract_geography, extract_opportunity, extract_benefits, parse_event_date_range, parse_event_start_date, parse_explicit_deadline, parse_registration_start_date, parse_result_date
from radar_engine.models import FetchedDocument
from radar_engine.fetchers import SourceFetcher
from radar_engine.service import RadarService
import httpx
from radar_engine.storage import RadarStore, _participation_fit


def make_source() -> Source:
    return Source(
        id="test-source", name="Test Robotics", url="https://example.test/events",
        kind="html", scope="robotics,competition", region="global",
        trust_level="official", organizer="Test Org",
    )


def test_deadline_requires_explicit_deadline_language():
    assert parse_explicit_deadline("Registration deadline: November 30, 2026") == "2026-11-30"
    assert parse_explicit_deadline("Event takes place on November 30, 2026") is None
    assert parse_explicit_deadline("报名截止：2026年12月5日") == "2026-12-05"


def test_registration_start_requires_an_explicit_registration_opening_label():
    assert parse_registration_start_date("报名开始：2026年11月20日；报名截止：2026年12月1日") == "2026-11-20"
    assert parse_registration_start_date("比赛时间：2026年11月20日") is None



def test_event_start_date_is_distinct_from_registration_deadline():
    text = "比赛时间：2027年3月12日；报名截止：2027年2月28日"
    assert parse_event_start_date(text) == "2027-03-12"
    assert parse_explicit_deadline(text) == "2027-02-28"


def test_event_start_date_after_registration_deadline_is_not_suppressed():
    text = "报名截止：2027年2月28日；比赛时间：2027年3月12日"
    assert parse_event_start_date(text) == "2027-03-12"


def test_drobotics_date_range_and_unpunctuated_venue_are_extracted():
    text = "报名时间加载中。时间 2026.12.05 — 12.07 地点 上海 · 张江科学会堂"
    assert parse_event_start_date(text) == "2026-12-05"
    assert parse_event_date_range(text) == ("2026-12-05", "2026-12-07")
    assert extract_geography(text) == "上海"
    assert parse_event_start_date("报名时间：2026.11.20") is None


def test_drobotics_event_dates_and_venue_survive_opportunity_extraction():
    source = Source(
        id="drobotics-test", name="D-Robotics Hackathon",
        url="https://hackathon.d-robotics.cc/", kind="html",
        scope="robotics,competition,hardware", region="China",
        trust_level="official",
    )
    document = FetchedDocument(
        source_id=source.id,
        url=source.url,
        title="48H和真实世界碰一碰｜地瓜机器人黑客松招募开启",
        snippet="时间 2026.12.05 — 12.07；地点 上海 · 张江科学会堂",
        text="线下黑客松活动。时间 2026.12.05 — 12.07。地点 上海 · 张江科学会堂。",
    )
    candidate = extract_opportunity(document, source)
    assert candidate is not None
    assert candidate["start_date"] == "2026-12-05"
    assert candidate["event_end_date"] == "2026-12-07"
    assert candidate["event_location"] == "上海"
    assert candidate["delivery_format"] == "offline"
    assert any(
        item["field"] == "event_end_date" and item["value"] == "2026-12-07"
        for item in candidate["field_evidence"]
    )


def test_extracts_event_details_and_mainland_location():
    source = Source(
        id="test-source", name="Test Robotics", url="https://example.test/events",
        kind="html", scope="robotics,competition", region="China",
        trust_level="official", organizer="Test Org",
    )
    doc = FetchedDocument(
        source_id=source.id,
        url="https://example.test/shenzhen-challenge",
        title="深圳具身智能机器人挑战赛 2027",
        snippet="报名开始：2027年2月1日；报名截止：2027年2月28日；比赛时间：2027年3月12日。",
        text=(
            "参赛对象：高校学生及企业研发团队。比赛地点：深圳市南山区。"
            "线上初赛，线下决赛举行。报名线上提交。奖金池30万元，优秀团队可获得产业对接和孵化支持。"
        ),
    )
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    assert candidate["start_date"] == "2027-03-12"
    assert candidate["registration_start"] == "2027-02-01"
    assert candidate["deadline"] == "2027-02-28"
    assert "高校学生" in candidate["eligibility"]
    assert "奖金池" in candidate["benefits"]
    assert candidate["geography"] == "深圳"
    assert candidate["delivery_format"] == "hybrid"



def test_geography_does_not_guess_from_organizer_description():
    source = make_source()
    doc = FetchedDocument(
        source_id=source.id,
        url="https://example.test/global-challenge",
        title="Global Robotics Challenge 2027",
        snippet="A global robotics competition. Registration deadline: 2026-12-20.",
        text="Organized by a Shenzhen-based company. Registration deadline: 2026-12-20.",
    )
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    assert candidate["geography"] == "地点待核实"
    assert candidate["event_location"] == "地点待核实"



def test_benefit_extraction_returns_bounded_evidence_snippets():
    text = "页面导航。 " + ("无关页面内容 " * 30) + "本赛道提供万元奖金和硬件大奖。更多介绍。"
    result = extract_benefits(text)
    assert "万元奖金" in result
    assert "页面导航" not in result
    assert len(result) < 240


def test_generic_competition_homepage_without_actionable_evidence_is_not_a_candidate():
    source = Source(
        id="contest-home", name="Contest Portal", url="https://example.test",
        kind="html", scope="robotics,competition", region="China",
        trust_level="official", organizer="Contest Committee",
    )
    doc = FetchedDocument(
        source_id=source.id,
        url="https://example.test/",
        title="中国机器人及人工智能大赛官网",
        snippet="全国机器人与人工智能大赛信息平台。",
        text="机器人赛事信息、组织机构介绍、历届活动与网站导航。",
    )
    assert extract_opportunity(doc, source) is None


def test_hong_kong_venue_is_not_classified_as_mainland():
    source = Source(
        id="china-source", name="China Association", url="https://example.test",
        kind="html", scope="robotics,forum", region="China",
        trust_level="association", organizer="Association",
    )
    assert extract_geography("大会在香港会议展览中心举行。", source) == "香港"


def test_opportunity_list_includes_source_and_participation_fit(tmp_path):
    source = make_source()
    store = RadarStore(tmp_path / "radar.sqlite3")
    store.upsert_source(source)
    doc = FetchedDocument(
        source.id, "https://example.test/online", "Online Robotics Challenge",
        "Online robotics challenge. Registration deadline: 2026-12-20.",
        "Remote online robotics challenge. Registration deadline: 2026-12-20.",
    )
    discovery_id = store.upsert_discovery(doc)
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    store.upsert_opportunity(discovery_id, source.id, doc.url, candidate)
    listed = store.list_opportunities()
    assert listed[0]["source_name"] == source.name
    assert listed[0]["source_trust_level"] == "official"
    assert listed[0]["participation_fit"] == "needs_verification"
    assert listed[0]["event_status"] == "unknown"


def test_stale_pending_candidate_is_downgraded_but_reviewed_candidate_is_preserved(tmp_path):
    source = make_source()
    store = RadarStore(tmp_path / "radar.sqlite3")
    store.upsert_source(source)

    pending_doc = FetchedDocument(
        source.id, "https://example.test/pending", "Robotics Challenge 2027",
        "Registration deadline: 2027-01-10.",
        "Robotics challenge. Registration deadline: 2027-01-10.",
    )
    pending_discovery = store.upsert_discovery(pending_doc)
    pending_candidate = extract_opportunity(pending_doc, source)
    assert pending_candidate is not None
    pending_id = store.upsert_opportunity(pending_discovery, source.id, pending_doc.url, pending_candidate)
    store.mark_opportunity_low_confidence(pending_discovery)
    pending = store.review_opportunity(pending_id, "pending", "")
    assert pending["confidence"] == "low"

    accepted_doc = FetchedDocument(
        source.id, "https://example.test/accepted", "Robotics Expo 2027",
        "Registration deadline: 2027-02-10.",
        "Robotics expo. Registration deadline: 2027-02-10.",
    )
    accepted_discovery = store.upsert_discovery(accepted_doc)
    accepted_candidate = extract_opportunity(accepted_doc, source)
    assert accepted_candidate is not None
    accepted_id = store.upsert_opportunity(accepted_discovery, source.id, accepted_doc.url, accepted_candidate)
    store.review_opportunity(accepted_id, "accepted", "manual confirmation")
    store.upsert_opportunity(accepted_discovery, source.id, accepted_doc.url, accepted_candidate)
    store.mark_opportunity_low_confidence(accepted_discovery)
    accepted = store.review_opportunity(accepted_id, "accepted", "manual confirmation")
    assert accepted["review_status"] == "accepted"
    assert accepted["confidence"] == "high"


def test_extracts_robotics_competition_with_evidence():
    source = make_source()
    doc = FetchedDocument(
        source_id=source.id,
        url="https://example.test/robotics-hackathon",
        title="Robotics Hackathon 2027",
        snippet="Open robotics challenge. Registration deadline: 2026-12-20.",
        text="A global robotics hackathon for embedded AI builders. Registration deadline: 2026-12-20.",
    )
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    assert candidate["category"] == "hackathon"
    assert candidate["deadline"] == "2026-12-20"
    assert candidate["evidence_url"] == doc.url
    assert candidate["review_status"] == "pending"


def test_irrelevant_page_is_ignored():
    source = make_source()
    doc = FetchedDocument(
        source_id=source.id, url="https://example.test/cooking",
        title="A cooking recipe", snippet="How to make pasta", text="A simple dinner recipe.",
    )
    assert extract_opportunity(doc, source) is None

def test_generic_navigation_keywords_do_not_create_opportunity():
    source = make_source()
    doc = FetchedDocument(
        source_id=source.id, url="https://example.test/about",
        title="Introduction - Example", snippet="AI developer resources",
        text="Generic company introduction with robotics mentioned in the footer.",
    )
    assert extract_opportunity(doc, source) is None


def test_robocup_is_classified_as_competition_not_expo():
    source = make_source()
    doc = FetchedDocument(
        source_id=source.id, url="https://2027.robocup.org/",
        title="RoboCup 2027", snippet="World championship for intelligent robots",
        text="The robotics competition takes place at the exhibition center.",
    )
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    assert candidate["category"] == "competition"

def test_expo_source_scope_prevents_page_footer_competition_noise():
    source = Source(
        id="ces", name="CES", url="https://www.ces.tech/", scope="expo,robotics,ai,hardware",
        region="North America", trust_level="official",
    )
    doc = FetchedDocument(
        source_id="ces", url=source.url, title="CES - The Most Powerful Tech Event in the World",
        snippet="The global technology event for innovators and exhibitors.",
        text="Robotics products, AI hardware and a footer link to a separate competition.",
    )
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    assert candidate["category"] == "expo"


def test_payment_due_is_not_treated_as_application_deadline():
    assert parse_explicit_deadline("Payment due: November 17, 2026") is None


class FakeFetcher:
    def __init__(self, documents):
        self.documents = documents

    def fetch(self, source):
        return self.documents.get(source.id, [])

    def close(self):
        pass


def test_same_opportunity_across_notice_pages_is_stored_once(tmp_path):
    source = make_source()
    store = RadarStore(tmp_path / "radar.sqlite3")
    store.upsert_source(source)
    first_doc = FetchedDocument(
        source.id, "https://example.test/challenge", "Robotics Challenge 2027",
        "报名开始：2026年11月20日；报名截止：2026年12月10日。",
        "Robotics Challenge 2027. 报名开始：2026年11月20日；报名截止：2026年12月10日。",
    )
    second_doc = FetchedDocument(
        source.id, "https://example.test/challenge-registration", "Robotics Challenge 2027 报名通知",
        "报名截止：2026年12月15日；结果公布：2026年12月25日。",
        "Robotics Challenge 2027 报名通知。报名截止：2026年12月15日；结果公布：2026年12月25日。",
    )
    first_id = store.upsert_opportunity(store.upsert_discovery(first_doc), source.id, first_doc.url, extract_opportunity(first_doc, source))
    second_id = store.upsert_opportunity(store.upsert_discovery(second_doc), source.id, second_doc.url, extract_opportunity(second_doc, source))
    listed = store.list_opportunities()
    assert first_id == second_id
    assert len(listed) == 1
    assert listed[0]["registration_start"] == "2026-11-20"
    assert listed[0]["deadline"] == "2026-12-15"
    assert listed[0]["result_date"] == "2026-12-25"

def test_store_deduplicates_discovery_and_preserves_review(tmp_path):
    source = make_source()
    store = RadarStore(tmp_path / "radar.sqlite3")
    store.upsert_source(source)
    doc = FetchedDocument(source.id, "https://example.test/a", "Robotics Challenge",
                          "Deadline: 2026-12-20", "Robotics Challenge. Deadline: 2026-12-20")
    first = store.upsert_discovery(doc)
    second = store.upsert_discovery(doc)
    assert first == second
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    opp_id = store.upsert_opportunity(first, source.id, doc.url, candidate)
    reviewed = store.review_opportunity(opp_id, "accepted", "checked against organizer page")
    assert reviewed["review_status"] == "accepted"
    assert store.counts()["discoveries"] == 1


def test_service_scan_persists_records_and_completes(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"test-source","name":"Test Robotics","url":"https://example.test/events",'
        '"kind":"html","scope":"robotics","region":"global","trust_level":"official",'
        '"organizer":"Test Org","enabled":true}]',
        encoding="utf-8",
    )
    doc = FetchedDocument(
        "test-source", "https://example.test/challenge", "Robotics Challenge 2027",
        "Global robotics challenge. Deadline: 2026-12-20.",
        "Global robotics challenge. Deadline: 2026-12-20.",
    )
    service = RadarService(config, tmp_path / "radar.sqlite3", FakeFetcher({"test-source": [doc, doc]}))
    result = service.scan_now()
    assert result["status"] == "completed"
    assert result["discovery_count"] == 1
    assert result["opportunity_count"] == 1
    assert service.store.counts()["pending_review"] == 1


def test_scan_records_source_failures_without_crashing(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"test-source","name":"Test Robotics","url":"https://example.test/events",'
        '"kind":"html","scope":"robotics","region":"global","trust_level":"official","enabled":true}]',
        encoding="utf-8",
    )

    class BrokenFetcher:
        def fetch(self, source):
            raise RuntimeError("simulated blocked page")

    service = RadarService(config, tmp_path / "radar.sqlite3", BrokenFetcher())
    result = service.scan_now()
    assert result["status"] == "failed"
    assert result["errors"][0]["source_id"] == "test-source"


def test_json_source_fetcher_maps_public_repository_items():
    source = Source(
        id="github", name="GitHub Robotics Open Source",
        url="https://api.github.com/search/repositories?q=topic%3Arobotics",
        kind="json", scope="open_source,robotics", region="global", trust_level="platform",
    )
    fetcher = SourceFetcher()
    response = httpx.Response(
        200,
        json={"items": [{
            "full_name": "example/robot-arm",
            "html_url": "https://github.com/example/robot-arm",
            "description": "Open robotics arm project",
            "topics": ["robotics", "hardware"],
            "language": "Python",
            "updated_at": "2026-11-20T10:00:00Z",
        }]},
        request=httpx.Request("GET", source.url),
    )
    fetcher._get = lambda _url: response
    docs = fetcher.fetch(source)
    fetcher.close()
    assert len(docs) == 1
    assert docs[0].url == "https://github.com/example/robot-arm"
    assert "robotics" in docs[0].text.lower()


def test_github_repository_is_not_misclassified_as_an_event_opportunity():
    source = Source(
        id="github", name="GitHub Robotics Open Source",
        url="https://api.github.com/search/repositories?q=topic%3Arobotics",
        kind="json", scope="open_source,robotics,hardware,developer", region="global",
        trust_level="platform",
    )
    doc = FetchedDocument(
        source_id="github", url="https://github.com/jsk-ros-pkg/solidworks_urdf_exporter2",
        title="jsk-ros-pkg/solidworks_urdf_exporter2 · GitHub Robotics",
        snippet="SolidWorks URDF exporter for robotics projects.",
        text="Robotics open-source project.",
    )
    candidate = extract_opportunity(doc, source)
    assert candidate is None


def test_empty_source_selection_does_not_scan_everything(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"test-source","name":"Test Robotics","url":"https://example.test/events",'
        '"kind":"html","scope":"robotics","region":"global","trust_level":"official","enabled":true}]',
        encoding="utf-8",
    )
    service = RadarService(config, tmp_path / "radar.sqlite3", FakeFetcher({}))
    result = service.scan_now([])
    assert result["source_count"] == 0
    assert result["status"] == "completed"



def test_participation_fit_prioritizes_mainland_and_online():
    assert _participation_fit("深圳", "offline", "competition") == "mainland"
    assert _participation_fit("global", "hybrid", "competition") == "global_online"
    assert _participation_fit("North America", "unknown", "expo") == "overseas_offline"
    assert _participation_fit("香港", "offline", "expo") == "non_mainland_offline"
    assert _participation_fit("香港", "online", "competition") == "global_online"


def test_overlapping_scans_do_not_run_at_the_same_time(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"test-source","name":"Test Robotics","url":"https://example.test/events",'
        '"kind":"html","scope":"robotics","region":"global","trust_level":"official","enabled":true}]',
        encoding="utf-8",
    )
    entered = Event()
    release = Event()

    class BlockingFetcher:
        def fetch(self, source):
            entered.set()
            release.wait(timeout=5)
            return []

        def close(self):
            pass

    service = RadarService(config, tmp_path / "radar.sqlite3", BlockingFetcher())
    first_id = service.create_scan()
    worker = Thread(target=service.run_scan, args=(first_id,))
    worker.start()
    assert entered.wait(timeout=2)

    second = service.scan_now()
    assert second["status"] == "skipped"
    release.set()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert service.store.get_scan(first_id)["status"] == "completed"



def test_service_recovers_interrupted_scans_on_restart(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"test-source","name":"Test Robotics","url":"https://example.test/events",'
        '"kind":"html","scope":"robotics","region":"global","trust_level":"official","enabled":true}]',
        encoding="utf-8",
    )
    database = tmp_path / "radar.sqlite3"
    store = RadarStore(database)
    scan_id = store.create_scan(1)
    store.mark_scan_running(scan_id)

    service = RadarService(config, database, FakeFetcher({}))
    recovered = service.store.get_scan(scan_id)
    assert recovered["status"] == "interrupted"
    assert recovered["finished_at"]
    assert "restarted" in recovered["errors"][0]["error"].lower()


def test_legacy_database_without_scan_queue_is_migrated_on_startup(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"test-source","name":"Test Robotics","url":"https://example.test/events",'
        '"kind":"html","scope":"robotics","region":"global","trust_level":"official","enabled":true}]',
        encoding="utf-8",
    )
    database = tmp_path / "legacy.sqlite3"
    store = RadarStore(database)
    store.upsert_source(make_source())
    scan_id = store.create_scan(1, ["test-source"])
    store.mark_scan_running(scan_id)
    with store.connect() as connection:
        connection.execute("DROP TABLE scan_source_queue")

    service = RadarService(config, database, FakeFetcher({}))
    recovered = service.store.get_scan(scan_id)
    with service.store.connect() as connection:
        queue_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_source_queue'"
        ).fetchone()
    assert queue_table is not None
    backup_files = list(tmp_path.glob("legacy.sqlite3.before-v3-*.bak"))
    assert len(backup_files) == 1
    import sqlite3
    with sqlite3.connect(backup_files[0]) as backup:
        assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert backup.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_source_queue'"
        ).fetchone() is None
    assert recovered["status"] == "interrupted"
    assert "restarted" in recovered["errors"][0]["error"].lower()
    service.close()


def test_scan_queue_resumes_only_unfinished_sources_after_restart(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"source-a","name":"Source A","url":"https://a.example.test/events",'
        '"kind":"html","scope":"robotics","region":"China","trust_level":"official","enabled":true},'
        '{"id":"source-b","name":"Source B","url":"https://b.example.test/events",'
        '"kind":"html","scope":"robotics","region":"China","trust_level":"official","enabled":true}]',
        encoding="utf-8",
    )
    database = tmp_path / "radar.sqlite3"
    first = RadarService(config, database, FakeFetcher({}))
    scan_id = first.create_scan()
    queue = first.store.list_scan_queue(scan_id)
    assert [row["source_id"] for row in queue] == ["source-a", "source-b"]
    first.store.mark_scan_source(scan_id, "source-a", "done", 1, 1)
    first.store.mark_scan_source(scan_id, "source-b", "running")
    first.store.mark_scan_running(scan_id)

    doc = FetchedDocument(
        "source-b", "https://b.example.test/robotics-challenge",
        "Robotics Challenge 2027", "A robotics challenge for hardware developers.",
        "Robotics Challenge 2027. A robotics challenge for hardware developers.",
    )

    class CountingFetcher:
        def __init__(self):
            self.calls = []

        def fetch(self, source):
            self.calls.append(source.id)
            return [doc] if source.id == "source-b" else []

        def close(self):
            pass

    fetcher = CountingFetcher()
    resumed_service = RadarService(config, database, fetcher)
    recovered = resumed_service.store.get_scan(scan_id)
    assert recovered["status"] == "queued"
    assert resumed_service.pending_scan_ids() == [scan_id]

    results = resumed_service.resume_pending_scans()
    assert len(results) == 1
    assert results[0]["status"] == "completed"
    assert fetcher.calls == ["source-b"]
    assert results[0]["discovery_count"] == 2
    assert results[0]["opportunity_count"] == 2
    resumed_service.close()
    first.close()


def test_scan_batches_resume_without_repeating_completed_sources(tmp_path):
    config = tmp_path / "sources.json"
    config.write_text(
        '[{"id":"source-a","name":"Source A","url":"https://a.example.test/events",'
        '"kind":"html","scope":"robotics","region":"China","trust_level":"official","enabled":true},'
        '{"id":"source-b","name":"Source B","url":"https://b.example.test/events",'
        '"kind":"html","scope":"robotics","region":"China","trust_level":"official","enabled":true},'
        '{"id":"source-c","name":"Source C","url":"https://c.example.test/events",'
        '"kind":"html","scope":"robotics","region":"China","trust_level":"official","enabled":true}]',
        encoding="utf-8",
    )
    calls: list[str] = []

    class CountingFetcher:
        def fetch(self, source: Source) -> list[FetchedDocument]:
            calls.append(source.id)
            return []

        def close(self) -> None:
            pass

    service = RadarService(config, tmp_path / "batch.sqlite3", CountingFetcher())
    first = service.scan_now(max_sources=2)
    assert first["status"] == "queued"
    assert calls == ["source-a", "source-b"]
    queue = {row["source_id"]: row["status"] for row in service.store.list_scan_queue(first["id"])}
    assert queue == {"source-a": "done", "source-b": "done", "source-c": "pending"}

    resumed = service.resume_pending_scans(max_sources=2)
    assert [result["status"] for result in resumed] == ["completed"]
    assert calls == ["source-a", "source-b", "source-c"]
    service.close()


def test_result_date_requires_an_explicit_result_announcement_label():
    assert parse_result_date("评审结果公布：2026年12月10日") == "2026-12-10"
    assert parse_result_date("活动时间：2026年12月10日") is None
    assert parse_result_date("结果公布：2026年12月10日；报名截止：2026年12月1日") == "2026-12-10"


def test_delivery_format_does_not_confuse_online_registration_with_online_event():
    assert extract_delivery_format("报名线上提交，决赛线下举行", "深圳") == "offline"
    assert extract_delivery_format("线上初赛，线下决赛", "深圳") == "hybrid"
    assert extract_delivery_format("全程线上举行的机器人挑战赛", "全球 / 地点待核实") == "online"
    assert extract_delivery_format("机器人挑战赛，暂未公布参赛形式", "全球 / 地点待核实") == "unknown"
    assert extract_delivery_format("机器人挑战赛，举办地点深圳", "深圳") == "unknown"


def test_application_status_and_result_date_are_persisted_and_preserved(tmp_path):
    source = make_source()
    store = RadarStore(tmp_path / "radar.sqlite3")
    store.upsert_source(source)
    doc = FetchedDocument(
        source.id, "https://example.test/results", "Robotics Challenge 2027",
        "报名截止：2026年12月1日；结果公布：2026年12月10日。",
        "线上初赛，线下决赛。报名截止：2026年12月1日；结果公布：2026年12月10日。",
    )
    discovery_id = store.upsert_discovery(doc)
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    assert candidate["deadline"] == "2026-12-01"
    assert candidate["result_date"] == "2026-12-10"
    opportunity_id = store.upsert_opportunity(discovery_id, source.id, doc.url, candidate)

    applied = store.update_application_status(opportunity_id, "applied_pending")
    assert applied["application_status"] == "applied_pending"
    edited = store.update_opportunity_date(opportunity_id, "result_date", "2026-12-12")
    assert edited["result_date"] == "2026-12-12"
    assert edited["application_status"] == "applied_pending"
    store.update_opportunity_date(opportunity_id, "deadline", "2026-12-03")
    candidate["deadline"] = "2026-12-04"
    candidate["result_date"] = "2026-12-11"
    store.upsert_opportunity(discovery_id, source.id, doc.url, candidate)
    persisted = store.list_opportunities()[0]
    assert persisted["deadline"] == "2026-12-03"
    assert persisted["result_date"] == "2026-12-12"
    assert persisted["application_status"] == "applied_pending"

