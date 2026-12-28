from datetime import date, timedelta
from dataclasses import replace

from radar_engine.config import load_sources
from radar_engine.coverage import REGIONS, TOPICS, SLOTS, regional_query, expand_search_query, coverage_report
from radar_engine.discovery_search import relevant_search_lead
from radar_engine.fetchers import SourceFetcher


def test_rolling_week_has_all_34_regions():
    assert len(set(REGIONS)) == 34
    assert {"香港","澳门","台湾"} <= set(REGIONS)
    for start in [date(2026,11,30), date(2026,12,31), date(2027,1,5)]:
        assert {regional_query(start+timedelta(days=i),slot)[0] for i in range(7) for slot in range(SLOTS)} == set(REGIONS)
        for slot in range(SLOTS):
            region,topic,query = regional_query(start,slot)
            assert query.startswith(region+" ")
            assert topic in TOPICS
            assert expand_search_query("{coverage_region:"+str(slot)+"}",start)==query


def test_every_national_topic_configured_on_three_channels():
    sources=load_sources()
    report=coverage_report(sources,[],date(2026,11,30))
    assert report["configured_topic_count"]==12
    assert not report["missing_planned_regions"]
    assert all(ch["configured"] for t in report["topics"] for ch in t["channels"].values())
    assert all(ch["last_status"]=="never" for t in report["topics"] for ch in t["channels"].values())
    assert all(s.region=="China" for s in sources if s.id.startswith("v3-"))
    assert all("深圳" not in s.search_query for s in sources if s.id.startswith("v3-"))


def test_disabled_slot_and_source_status_not_confused_with_recall():
    sources=load_sources()
    sources=[replace(s,enabled=False) if s.id=="v3-region-0" else s for s in sources]
    report=coverage_report(sources,[{"id":"discover-cn-ai","last_status":"blocked_or_failed","last_scanned_at":"2026-11-30"}],date(2026,11,30))
    assert report["missing_planned_regions"]
    ai=next(t for t in report["topics"] if t["id"]=="ai")
    assert ai["channels"]["discover-cn-ai"]["last_status"]=="blocked_or_failed"
    assert "recall" in report["note"]


def test_non_robotics_technology_leads_are_not_filtered():
    for title in ["OpenHarmony 系统移植贡献者招募","AtomGit 开源挑战赛","全国嵌入式芯片设计大赛","香港软件工程竞赛","台湾工业设计比赛","澳门3D打印作品征集","AI4S 模型挑战赛"]:
        assert relevant_search_lead(title,"")
    assert not relevant_search_lead("拉面市场报告","市场分析")


def test_fetcher_expands_region_before_search(monkeypatch):
    import radar_engine.fetchers as module
    src=next(s for s in load_sources() if s.id=="v3-region-0")
    observed=[]
    def search(client, source, limit):
        observed.append(source.search_query)
        return "mock",[]
    monkeypatch.setattr(module,"search_results",search)
    f=SourceFetcher()
    try:
        f.fetch(src)
        assert observed == [expand_search_query(src.search_query)]
    finally:
        f.close()
