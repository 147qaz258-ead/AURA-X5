from radar_engine.config import load_sources


def test_verified_wechat_rss_sources_are_enabled_and_preserve_original_publisher_hosts():
    sources = {source.id: source for source in load_sources()}
    expected = {
        "wechat-machine-heart",
        "wechat-qbit",
        "wechat-xinzhiyuan",
        "wechat-geekpark",
        "wechat-datawhale",
        "wechat-ji-zhi",
    }
    assert expected <= sources.keys()
    for source_id in expected:
        source = sources[source_id]
        assert source.kind == "rss"
        assert source.enabled is True
        assert source.region == "China"
        assert source.max_follow_links == 0
        assert "mp.weixin.qq.com" in source.publisher_hosts
        assert "必须回到" in source.description or "原文链接" in source.description


def test_wechat_sources_are_classified_as_media_or_community_not_official_event_publishers():
    sources = {source.id: source for source in load_sources()}
    for source_id in ("wechat-machine-heart", "wechat-qbit", "wechat-xinzhiyuan", "wechat-geekpark"):
        assert sources[source_id].trust_level == "platform"
    for source_id in ("wechat-datawhale", "wechat-ji-zhi"):
        assert sources[source_id].trust_level == "community"
