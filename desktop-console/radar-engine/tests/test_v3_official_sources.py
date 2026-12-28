from radar_engine.config import load_sources
from radar_engine.catalog import detail_links
from radar_engine.fetchers import canonicalize_url
from radar_engine.identity import canonical_event_title


def test_new_sources_and_nationwide_scope():
    sources = {s.id:s for s in load_sources()}
    for name in ("horizon-events", "xuanwu", "openatom-events", "atomgit-competition", "huawei-events", "saig", "zhihu-s3", "openatom-robotics", "harmony-c4", "openatom-os"):
        s = sources["v3-official-"+name]
        assert s.enabled and s.region == "China" and s.trust_level == "official"
    assert sources["v3-lianpu-hackathon"].aggregator


def test_catalog_generic_cta_inherits_card_context():
    s = next(s for s in load_sources() if s.id == "v3-official-horizon-events")
    html = '<article><h2>机器人挑战赛</h2><p>报名中</p><a href="/events/1">立即参与</a></article><article><h2>旧机器人挑战赛</h2><p>已结束</p><a href="/events/2">活动回顾</a></article>'
    links = detail_links(s,s.url,html,canonicalize_url)
    assert len(links) == 2 and "报名中" in links[0][1] and "已结束" in links[1][1]


def test_preserve_official_competition_identity():
    assert canonical_event_title("第四届开放原子大赛操作系统专项赛暨中国研究生操作系统开源创新大赛-开放原子大赛") == "第四届开放原子大赛操作系统专项赛暨中国研究生操作系统开源创新大赛"
    assert canonical_event_title("知乎黑客松 S3 · 湾区共创季") != canonical_event_title("知乎黑客松 S2 · 湾区共创季")
