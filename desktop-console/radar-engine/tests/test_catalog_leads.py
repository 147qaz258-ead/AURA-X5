import httpx
import pytest
from radar_engine.config import Source
from radar_engine.models import FetchedDocument
from radar_engine.storage import RadarStore
from radar_engine.retry import retry_transient

def test_catalog_leads_are_separate_deduplicated_and_have_no_calendar_dates(tmp_path):
    store = RadarStore(tmp_path/"radar.sqlite3")
    for sid in ("a","b"):
        store.upsert_source(Source(id=sid,name=sid,url="https://example.test/",kind="catalog"))
        store.upsert_discovery(FetchedDocument(sid,"https://example.test/"+sid,"2027机器人挑战赛","报名时间：2027年2月1日","",metadata={"catalog_candidate":True,"publisher_links":["https://host.test/apply"]}))
    store.upsert_discovery(FetchedDocument("a","https://example.test/root","目录","", "",metadata={"document_kind":"event_collection"}))
    store.upsert_discovery(FetchedDocument("a","https://example.test/resolved","已确认机器人赛事","", "",metadata={"catalog_candidate":True,"catalog_resolved":True}))
    leads=store.list_catalog_leads()
    assert len(leads)==1
    assert leads[0]["publisher_url"]=="https://host.test/apply"
    assert "deadline" not in leads[0]
    assert store.list_opportunities()==[]

def test_transient_retry_is_bounded(monkeypatch):
    monkeypatch.setattr("radar_engine.retry.time.sleep",lambda _:None)
    attempts=[]
    def operation():
        attempts.append(1)
        if len(attempts)==1:
            raise httpx.ConnectTimeout("temporary")
        return "ok"
    assert retry_transient(operation)=="ok"
    assert len(attempts)==2

@pytest.mark.parametrize("status",[403,429,404])
def test_no_retry_for_access_control_or_rate_limits(status):
    attempts=[]
    def operation():
        attempts.append(1)
        req=httpx.Request("GET","https://example.test/")
        res=httpx.Response(status,request=req)
        res.raise_for_status()
    with pytest.raises(httpx.HTTPStatusError):
        retry_transient(operation)
    assert len(attempts)==1
