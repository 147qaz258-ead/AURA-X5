from radar_engine.extractor import parse_registration_start_date, parse_explicit_deadline, parse_submission_deadline, extract_opportunity
from radar_engine.config import Source
from radar_engine.models import FetchedDocument
from radar_engine.storage import RadarStore
from radar_engine.date_verification import attach_date_verification

def test_ranges_and_multiple_labels():
    text="参赛报名 2026年11月5日—11月15日；作品提交 2026年11月16日—12月13日"
    assert parse_registration_start_date(text)=="2026-11-05"
    assert parse_explicit_deadline(text)=="2026-11-15"
    assert parse_submission_deadline(text)=="2026-12-13"
    assert parse_explicit_deadline("报名截止日期为2026年11月30日")=="2026-11-30"
    assert parse_explicit_deadline("报名时间：2026 年 10 月 8 日 10:00—2026 年 12 月 18 日 14:00")=="2026-12-18"
    assert parse_explicit_deadline("征集截止时间为2026年12月12日") is None

def test_conflict_and_manual_override():
    value={"deadline":"2027-01-03"}
    rows=[{"field":"deadline","value":"2027-01-03","quote":"报名截止","url":"https://example.test/a","trust_level":"official"}]
    assert attach_date_verification(value,rows)["calendar_dates"]["deadline"]=="2027-01-03"
    rows.append({**rows[0],"value":"2027-01-04"})
    assert attach_date_verification(value,rows)["calendar_dates"]["deadline"] is None
    value["deadline_overridden"]=1
    assert attach_date_verification(value,rows)["calendar_dates"]["deadline"]=="2027-01-03"

def test_unverified_dates_not_calendar_and_snapshot_history(tmp_path):
    store=RadarStore(tmp_path/"test.sqlite")
    source=Source("search","search","https://example.test",trust_level="platform")
    store.upsert_source(source)
    doc=FetchedDocument(source.id,source.url,"机器人挑战赛2027","","报名截止：2027年1月3日")
    did=store.upsert_discovery(doc)
    candidate=extract_opportunity(doc,source)
    oid=store.upsert_opportunity(did,source.id,doc.url,candidate)
    assert store.get_opportunity(oid)["calendar_dates"]["deadline"] is None
    assert store.update_opportunity_date(oid,"deadline","2027-01-05")["calendar_dates"]["deadline"]=="2027-01-05"
    store.upsert_discovery(doc)
    store.upsert_discovery(FetchedDocument(source.id,source.url,doc.title,"","报名截止：2027年1月5日"))
    with store.connect() as conn:
        assert conn.execute("SELECT count(*) FROM discovery_snapshots WHERE discovery_id=?",(did,)).fetchone()[0]==2
