from radar_engine.extractor import parse_explicit_deadline, parse_submission_deadline, extract_opportunity
from radar_engine.models import FetchedDocument
from radar_engine.config import Source
from radar_engine.storage import RadarStore


def test_deadline_types_are_independent():
    text = "报名截止：2027年1月10日；作品提交截止：2027年2月20日"
    assert parse_explicit_deadline(text) == "2027-01-10"
    assert parse_submission_deadline(text) == "2027-02-20"
    assert parse_explicit_deadline("Submission deadline: February 20, 2027") is None
    assert parse_submission_deadline("Submission deadline: February 20, 2027") == "2027-02-20"
    assert parse_explicit_deadline("截止日期：2027年2月20日") is None


def test_submission_date_persisted_without_registration(tmp_path):
    source = Source(id="dates", name="Robotics", url="https://example.test", kind="html",
                    scope="competition", region="China", trust_level="official")
    doc = FetchedDocument(source.id, source.url, "机器人挑战赛2027", "", "作品提交截止：2027年2月20日")
    candidate = extract_opportunity(doc, source)
    assert candidate is not None
    assert candidate["deadline"] is None
    assert candidate["submission_deadline"] == "2027-02-20"
    assert any(e["field"] == "submission_deadline" for e in candidate["field_evidence"])
    store = RadarStore(tmp_path / "test.sqlite")
    store.upsert_source(source)
    discovery = store.upsert_discovery(doc)
    opportunity = store.upsert_opportunity(discovery, source.id, doc.url, candidate)
    store.update_application_status(opportunity, "accepted")
    store.upsert_opportunity(discovery, source.id, doc.url, candidate)
    record = store.list_opportunities()[0]
    assert record["deadline"] is None
    assert record["submission_deadline"] == "2027-02-20"
    assert record["application_status"] == "accepted"


def test_legacy_audit_is_read_only_and_protects_manual_dates(tmp_path):
    from radar_engine.date_audit import audit_date_types
    source = Source(id="dates", name="Robotics", url="https://example.test", kind="html",
                    scope="competition", region="China", trust_level="official")
    store = RadarStore(tmp_path / "audit.sqlite")
    store.upsert_source(source)
    doc = FetchedDocument(source.id, source.url, "机器人挑战赛2027", "", "作品提交截止：2027年2月20日")
    candidate = extract_opportunity(doc, source)
    discovery = store.upsert_discovery(doc)
    opportunity = store.upsert_opportunity(discovery, source.id, doc.url, candidate)
    with store.connect() as conn:
        conn.execute("UPDATE opportunities SET deadline=? WHERE id=?", ("2027-02-20", opportunity))
    assert audit_date_types(store.path)["possible_submission_misclassification"] == 1
    with store.connect() as conn:
        assert conn.execute("SELECT deadline FROM opportunities WHERE id=?", (opportunity,)).fetchone()[0] == "2027-02-20"
        conn.execute("UPDATE opportunities SET deadline_overridden=1 WHERE id=?", (opportunity,))
    report = audit_date_types(store.path)
    assert report["manual_deadlines_protected"] == 1
    assert report["possible_submission_misclassification"] == 0

