from radar_engine.config import load_sources
from radar_engine.extractor import extract_opportunity
from radar_engine.public_event_index import event_documents
from radar_engine.storage import RadarStore
from radar_engine.models import FetchedDocument

def test_public_index_has_source_attribution_and_unverified_calendar_dates(tmp_path):
    sources = {s.id:s for s in load_sources()}
    source = sources["hackathon-com-public-index"]
    assert not sources["github-robotics-topics"].enabled
    assert source.trust_level == "platform"
    sample = {"id":"e1","name":"2027 深圳 AI 黑客松","url":"https://example.com/events/e1","organizer":"Example","answer":"2027 深圳 AI 黑客松，报名截止 2027-01-02。","eligibility":{"who":"个人及团队","team":None},"tracks":["AI 应用"],"start":"2027-01-05","end":"2027-01-06","deadline":"2027-01-02","deadline_kind":"registration","mode":"offline","city":"深圳","publish_ready":True,"source_tier":"T1","register_url":"https://example.com/signup","register_kind":"signup","tags":["AI"]}
    repo = {**sample,"id":"e2","url":"https://github.com/example/robot"}
    unknown = {**sample,"id":"e3","url":"https://example.com/events/e3","answer":"2027 深圳 AI 黑客松活动详情","deadline_kind":None}
    lower_tier = {**sample,"id":"e4","url":"https://example.com/events/e4","source_tier":"T2O"}
    not_publish_ready = {**sample,"id":"e5","url":"https://example.com/events/e5","publish_ready":False}
    docs = event_documents(source, {"results":[sample,repo,unknown,lower_tier,not_publish_ready],"total":5})
    assert len(docs)==4
    candidate = extract_opportunity(docs[0],source)
    assert candidate["category"]=="hackathon"
    assert candidate["deadline"]=="2027-01-02"
    assert "报名截止" in docs[0].snippet
    assert "赛道：AI 应用" in docs[0].snippet
    assert "资格：who: 个人及团队" in docs[0].snippet
    assert candidate["evidence_url"]==source.url
    assert "CC BY 4.0" in candidate["summary"]
    assert extract_opportunity(docs[1],source)["deadline"] is None
    assert extract_opportunity(docs[2],source) is not None
    assert docs[2].metadata["source_tier_reported"] == "T2O"
    assert docs[3].metadata["candidate_eligible"] is False
    assert extract_opportunity(docs[3],source) is None
    store=RadarStore(tmp_path/"test.sqlite")
    store.upsert_source(source)
    did=store.upsert_discovery(docs[0])
    oid=store.upsert_opportunity(did,source.id,docs[0].url,candidate)
    item=store.get_opportunity(oid)
    assert item["calendar_dates"]["deadline"] is None
    assert item["date_verification"]["deadline"]=="unverified"

def test_legacy_repository_not_counted_as_opportunity(tmp_path):
    source = next(s for s in load_sources() if s.id=="github-robotics-topics")
    db=tmp_path/"test.sqlite"
    store=RadarStore(db)
    store.upsert_source(source)
    doc=FetchedDocument(source.id,"https://github.com/example/robot","robot project","","robotics")
    did=store.upsert_discovery(doc)
    oid=store.upsert_opportunity(did,source.id,doc.url,{"title":"robot project","category":"open_source","confidence":"medium"})
    assert oid == ""
    assert store.list_opportunities()==[]
    assert store.counts()["opportunities"]==0
    assert store.counts()["discoveries"]==1
    assert len(store.list_opportunities(review_status="rejected"))==0
