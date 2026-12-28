from __future__ import annotations

import httpx

from radar_engine.activityxing import _event_links, _parse_event, fetch_activityxing
from radar_engine.config import Source
from radar_engine.extractor import extract_opportunity
from radar_engine.fetchers import SourceFetcher, canonicalize_url


def activityxing_source(max_follow_links=8):
    return Source(
        id="test-activityxing",
        name="活动行深圳站",
        url="https://www.sz.huodongxing.com/",
        kind="activityxing",
        scope="robotics,ai,hardware,competition,expo,forum,incubation,internship",
        region="Shenzhen",
        trust_level="platform",
        max_follow_links=max_follow_links,
    )


def event_html(event_id="6878643192911"):
    return f"""
    <html><head>
      <meta property="og:title" content="2026深圳机器人与AI创新挑战赛 - 活动行">
      <meta name="description" content="面向机器人和人工智能开发者的创新挑战赛。">
      <title>活动详情 - 活动行</title>
    </head><body>
      <h1>2026深圳机器人与AI创新挑战赛</h1>
      <script>
        var ativityJson = {{
          "Id": {event_id},
          "Type": 4,
          "Title": "2026深圳机器人与AI创新挑战赛",
          "Start": "\\/Date(1796103000000)\\/",
          "End": "\\/Date(1796130000000)\\/",
          "City": "深圳",
          "Address": "广东省深圳市南山区科技园",
          "Organizers": [111433397005]
        }};
        var OrganizerList = [{{"Id":111433397005,"Name":"深圳机器人协会"}}];
        var eventTicketsJson = [{{"SN":1,"Title":"开发者参赛票","Price":0}},{{"SN":2,"Title":"观众票","Price":50}}];
      </script>
      <main><p>活动介绍：机器人、具身智能、人工智能创新项目展示。</p>
      <p>报名截止：2026年12月31日。</p></main>
    </body></html>
    """


def test_activityxing_event_links_are_deduplicated_and_host_scoped():
    html = """
    <a href="/event/1001">机器人赛事</a>
    <a href="https://www.huodongxing.com/event/1001?qd=123">同一活动追踪链接</a>
    <a href="/event/1002">AI挑战赛</a>
    <a href="https://outside.test/event/1003">外站链接</a>
    <a href="/account/login">登录</a>
    """
    links = _event_links("https://www.sz.huodongxing.com/", html, 8)
    assert links == [
        ("https://www.sz.huodongxing.com/event/1001", "机器人赛事"),
        ("https://www.sz.huodongxing.com/event/1002", "AI挑战赛"),
    ]


def test_activityxing_structured_fields_and_ticket_types_are_extracted():
    fetcher = SourceFetcher()
    try:
        doc = _parse_event(fetcher, activityxing_source(), "https://www.huodongxing.com/event/6878643192911", "6878643192911", event_html())
        structured = doc.metadata["structured_event"]
        assert doc.title == "2026深圳机器人与AI创新挑战赛"
        assert structured["identifier"] == "activityxing:6878643192911"
        assert structured["organizer"] == "深圳机器人协会"
        assert structured["event_location"] == "深圳"
        assert structured["event_start"] == "2026-12-01 13:30"
        assert structured["delivery_format"] == "offline"
        assert doc.metadata["ticket_type_count"] == 2
        assert doc.metadata["ticket_types"][0]["name"] == "开发者参赛票"

        candidate = extract_opportunity(doc, activityxing_source())
        assert candidate is not None
        assert candidate["organizer"] == "深圳机器人协会"
        assert candidate["event_location"] == "深圳"
        assert candidate["deadline"] == "2026-12-31"
        assert candidate["identity_base_key"]
    finally:
        fetcher.close()


def test_activityxing_fetch_is_sequential_and_stops_after_soft_limit(monkeypatch):
    import radar_engine.activityxing as module

    source = activityxing_source(max_follow_links=8)
    fetcher = SourceFetcher()
    calls = []
    sleeps = []
    root_html = '<html><body><a href="/event/1001">机器人挑战赛</a><a href="/event/1002">AI赛事</a></body></html>'
    soft_html = '<html><head><title>哎呀，访问太快了</title></head><body>请稍后重试</body></html>'

    def fake_get(url):
        calls.append(url)
        if url.endswith("/event/1001"):
            return httpx.Response(200, request=httpx.Request("GET", url), text=event_html("1001"))
        if url.endswith("/event/1002"):
            return httpx.Response(200, request=httpx.Request("GET", url), text=soft_html)
        return httpx.Response(200, request=httpx.Request("GET", url), text=root_html)

    monkeypatch.setattr(fetcher, "_get", fake_get)
    monkeypatch.setattr(module.time, "sleep", lambda seconds: sleeps.append(seconds))
    try:
        docs = fetch_activityxing(fetcher, source, canonicalize_url)
        assert len(calls) == 3
        assert len(sleeps) == 1 and sleeps[0] >= 6.5
        assert any(doc.metadata.get("activityxing_event_id") == "1001" for doc in docs)
        assert any("soft limit" in doc.metadata.get("scan_error", "") for doc in docs)
    finally:
        fetcher.close()


def test_activityxing_source_config_enforces_eight_detail_page_cap():
    import pytest

    with pytest.raises(ValueError, match="cannot exceed 8"):
        Source.from_dict({
            "id": "too-many", "name": "too many", "url": "https://www.huodongxing.com/",
            "kind": "activityxing", "max_follow_links": 9,
        })

