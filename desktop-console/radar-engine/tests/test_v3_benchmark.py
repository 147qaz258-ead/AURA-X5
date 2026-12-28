import json
from datetime import date
from radar_engine.config import Source
from radar_engine.models import FetchedDocument
from radar_engine.storage import RadarStore
from radar_engine.extractor import extract_opportunity
from radar_engine.benchmark import evaluate

def test_benchmark_uses_independent_denominator_and_evidence(tmp_path):
    store=RadarStore(tmp_path/"test.sqlite")
    source=Source("official","official","https://example.test",trust_level="official")
    store.upsert_source(source)
    doc=FetchedDocument(source.id,"https://example.test/a","2027机器人挑战赛","","报名截止：2027年2月20日")
    candidate=extract_opportunity(doc,source)
    did=store.upsert_discovery(doc)
    store.upsert_opportunity(did,source.id,doc.url,candidate)
    manifest=tmp_path/"benchmark.json"
    manifest.write_text(json.dumps({"events":[{"id":"known","title":candidate["title"],"url":doc.url,"registration_deadline":"2027-02-20"},{"id":"missing","title":"不存在的另一项活动","url":"https://example.test/b","registration_deadline":"2027-01-01"}]}),encoding="utf-8")
    result=evaluate(store.path,manifest,now=date(2027,3,1))
    assert result["sample_size"]==2 and result["recall_percent"]==50
    assert result["registration_evidence_match_percent"]==100
    assert result["false_positive_rate"] is None
