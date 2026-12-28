from datetime import date
from radar_engine.config import load_sources
from radar_engine.coverage import query_context, actual_coverage, regional_query
from radar_engine.service import RadarService


def test_region_query_uses_china_day_at_utc_boundary():
    source=next(s for s in load_sources() if s.id=="v3-region-0")
    context=query_context(source,"2026-11-30T16:01:00+00:00")
    region,topic,query=regional_query(date(2026,12,1),0)
    assert context=={"executed_query":query,"query_region":region,"query_topic":topic}


def test_specialized_ecosystem_registry():
    sources={s.id:s for s in load_sources() if s.enabled}
    for key in ("openharmony","openatom","ascend","horizon","robotics","bigtech","intel-nvidia","saig","community","enterprise-call"):
        s=sources["v3-eco-"+key]
        assert s.kind=="search" and s.region=="China"
        assert "深圳" not in s.search_query


def test_real_attempt_metadata_persists_even_if_no_results_or_failure(tmp_path):
    class Fetcher:
        def __init__(self):
            self.queries=[]
        def fetch(self,source):
            self.queries.append((source.id,source.search_query))
            if source.id=="v3-region-1":
                raise ValueError("test blocked")
            return []
    f=Fetcher()
    s=RadarService(db_path=tmp_path/"test.sqlite3",fetcher=f)
    try:
        s.scan_now(["v3-region-0","v3-region-1","v3-eco-openharmony"])
        attempts=s.store.list_coverage_attempts("2000-01-01")
        assert len(attempts)==3
        by_id={x["source_id"]:x for x in attempts}
        assert by_id["v3-region-0"]["status"]=="no_results"
        assert by_id["v3-region-1"]["status"]=="failed"
        for sid,q in f.queries:
            assert by_id[sid]["executed_query"]==q and "{coverage_region:" not in q
        report=actual_coverage(attempts)
        assert len(report["attempted_regions"])==2
        assert len(report["unattempted_regions"])==32
        assert report["successful_regions"]==[]
        assert report["regional_failed_or_blocked"]==1
        assert report["regional_no_results"]==1
        assert report["ecosystem_attempts"][0]["source_id"]=="v3-eco-openharmony"
    finally:
        s.close()
