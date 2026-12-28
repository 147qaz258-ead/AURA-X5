from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from radar_engine.config import Source
from radar_engine.models import FetchedDocument
from radar_engine.storage import RadarStore
from radar_engine.source_discovery import channel_links, remember_document, list_candidates, verify_due_candidates, enabled_sources

def test_discover_verify_twice_and_enable_without_official_trust(tmp_path):
    store=RadarStore(tmp_path/"sources.sqlite")
    source=Source("search","search","https://search.example.test",kind="search")
    store.upsert_source(source)
    html='<a href="/events">活动中心</a><a href="https://random.example.test">活动中心</a>'
    url="https://publisher.example.test/event/1"
    links=channel_links(url,html)
    assert links==[{"url":"https://publisher.example.test/events","label":"活动中心"}]
    doc=FetchedDocument(source.id,url,"机器人挑战赛","","报名",metadata={"publisher_channels":links})
    did=store.upsert_discovery(doc)
    remember_document(store,source,doc,did,{"title":doc.title})
    remember_document(store,source,doc,did,{"title":doc.title})
    assert len(list_candidates(store))==2
    assert all(row["evidence_count"]==1 for row in list_candidates(store))
    now=datetime(2026,12,1,tzinfo=timezone.utc)
    listing='<html><title>活动中心</title><a href="/event/1">机器人挑战赛</a><a href="/event/2">人工智能大赛</a></html>'
    fake=SimpleNamespace(client=None,max_bytes=10000)
    def get_public(*args,**kwargs):
        assert kwargs.get("trusted_hosts") == ("publisher.example.test",)
        return "https://publisher.example.test/events",listing
    assert verify_due_candidates(store,fake,now,get_public=get_public)==1
    assert enabled_sources(store,[source])==[]
    assert verify_due_candidates(store,fake,now+timedelta(hours=1),get_public=get_public)==0
    assert verify_due_candidates(store,fake,now+timedelta(days=1),get_public=get_public)==1
    auto=enabled_sources(store,[source])
    assert len(auto)==1 and auto[0].trust_level=="community"
    assert auto[0].url=="https://publisher.example.test/events"

def test_discovered_source_rejects_private_ip_literals():
    from radar_engine.source_discovery import stable_url
    assert stable_url("https://192.168.1.10/events") == ""
    assert stable_url("https://127.0.0.1/events") == ""
    assert stable_url("https://publisher.example.test/events") == "https://publisher.example.test/events"


def test_blocked_and_single_event_cannot_enable(tmp_path):
    from radar_engine.source_discovery import inspect_channel
    url="https://publisher.example.test/events"
    assert not inspect_channel(url,url,"<title>安全验证</title>")[0]
    assert not inspect_channel(url,url,'<a href="/one">机器人比赛</a>')[0]
    assert not inspect_channel(url,"https://other.example.test/events","")[0]
