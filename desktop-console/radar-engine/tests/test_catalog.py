from dataclasses import replace
import httpx
from radar_engine.catalog import detail_links, official_links
from radar_engine.config import Source, load_sources
from radar_engine.fetchers import SourceFetcher, canonicalize_url
from radar_engine.extractor import extract_opportunity

def source(aggregator=True):
    return Source(id="test-cat",name="赛事目录",url="https://example.test/list",kind="catalog",
                  detail_pattern=r"^/h/[^/]+$",max_follow_links=10,aggregator=aggregator,
                  region="Shenzhen",trust_level="platform" if aggregator else "official")

def test_detail_paths_and_official_link_scope():
    html='<a href="/h/a">机器人比赛</a><a href="/h/a?utm_source=x">重复</a><a href="/about">其他比赛</a><a href="https://outside.test/h/b">外站</a>'
    assert detail_links(source(),source().url,html,canonicalize_url)==[("https://example.test/h/a","机器人比赛")]
    html='<a href="https://ads.test/">广告</a><a href="/h/b">官方赛事</a><a href="https://host.test/apply">主办方官方报名页</a>'
    assert official_links("https://example.test/h/a",html,canonicalize_url)==["https://host.test/apply"]

def test_catalog_is_not_an_event_and_official_page_is_extracted(monkeypatch):
    import radar_engine.fetchers as module
    s=source()
    f=SourceFetcher()
    root='<title>机器人比赛目录</title><a href="/h/a">机器人比赛报名</a><a href="/h/b">硬件比赛报名</a>'
    monkeypatch.setattr(f,"_get",lambda url:httpx.Response(200,request=httpx.Request("GET",url),text=root))
    def public(client,url,max_bytes,**kwargs):
        if url.endswith("/h/a"):
            return url,'<title>机器人比赛 2027</title><main>报名截止：2027年3月1日。<a href="https://host.test/apply">官方报名</a></main>'
        if url.endswith("/h/b"):
            return url,'<title>硬件比赛 2027</title><main>报名截止：2027年3月2日。</main>'
        return url,'<title>机器人比赛 2027</title><main>报名截止：2027年2月1日。</main>'
    monkeypatch.setattr(module,"public_page",public)
    try:
        docs=f.fetch(s)
        candidates=[c for d in docs if (c:=extract_opportunity(d,s))]
        assert len(candidates)==1
        assert candidates[0]["deadline"]=="2027-02-01"
        assert candidates[0]["evidence_url"]=="https://host.test/apply"
        assert candidates[0]["event_location"]!="深圳"
        assert len([d for d in docs if d.metadata.get("document_kind")=="search_lead"])==2
    finally:
        f.close()

def test_mismatched_publisher_is_not_promoted(monkeypatch):
    import radar_engine.fetchers as module
    s=source()
    f=SourceFetcher()
    monkeypatch.setattr(f,"_get",lambda url:httpx.Response(200,request=httpx.Request("GET",url),text='<title>活动目录</title><a href="/h/a">机器人比赛</a>'))
    def public(client,url,max_bytes,**kwargs):
        if url.endswith("/h/a"):
            return url,'<title>机器人比赛 2027</title><main><a href="https://host.test/apply">官方报名</a></main>'
        return url,'<title>机器人比赛 2026</title><main>报名截止：2026年2月1日。</main>'
    monkeypatch.setattr(module,"public_page",public)
    try:
        docs=f.fetch(s)
        assert not any(extract_opportunity(d,s) for d in docs)
        assert any(d.metadata.get("quality_reason")=="publisher_identity_unconfirmed" for d in docs)
    finally:
        f.close()

def test_catalog_detail_failure_keeps_other_details(monkeypatch):
    import radar_engine.fetchers as module
    s=source(False)
    f=SourceFetcher()
    monkeypatch.setattr(f,"_get",lambda url:httpx.Response(200,request=httpx.Request("GET",url),text='<title>活动目录</title><a href="/h/a">机器人比赛</a><a href="/h/b">机器人挑战赛</a>'))
    def public(client,url,max_bytes,**kwargs):
        if url.endswith("/h/a"):
            raise ValueError("blocked")
        return url,'<title>机器人挑战赛 2027</title><main>报名截止：2027年2月1日。</main>'
    monkeypatch.setattr(module,"public_page",public)
    try:
        docs=f.fetch(s)
        assert any(d.metadata.get("scan_error") for d in docs)
        assert len([c for d in docs if (c:=extract_opportunity(d,s))])==1
    finally:
        f.close()

def test_catalog_api_accepts_large_but_bounded_modelscope_pages(monkeypatch):
    import radar_engine.discovery_search as discovery_search
    from radar_engine.catalog import fetch_catalog_api

    s = Source(
        id="modelscope-api-test", name="ModelScope API",
        url="https://www.modelscope.cn/events", kind="catalog",
        scope="ai,competition,robotics", region="China", trust_level="platform",
        detail_pattern=r"^/events/[0-9]+/[^/]+$",
        api_endpoint="https://www.modelscope.cn/api/v1/dolphin/races",
    )
    fetcher = SourceFetcher()
    payload = (
        '{"Code":200,"Data":{"Races":[{"Id":"race-1","Title":"2027机器人挑战赛",'
        '"Brief":"面向机器人开发者的公开赛事","Category":"competition",'
        '"RegistrationDeadline":"2027-01-10"}],"TotalCount":1}}'
    ).encode("utf-8") + b" " * 3_000_000
    request = httpx.Request("POST", s.api_endpoint)
    response = httpx.Response(
        200, request=request, headers={"content-type": "application/json"}, content=payload,
    )
    monkeypatch.setattr(discovery_search, "assert_public_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(fetcher.client, "post", lambda *args, **kwargs: response)
    try:
        documents = fetch_catalog_api(fetcher, s, canonicalize_url)
        assert len(documents) == 1
        assert documents[0].metadata["api_id"] == "race-1"
        assert documents[0].title == "2027机器人挑战赛"
    finally:
        fetcher.close()


def test_fake_dns_only_for_configured_https_hosts(monkeypatch):
    import socket
    import pytest
    from radar_engine.discovery_search import assert_public_url
    monkeypatch.setattr(socket,"getaddrinfo",lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,"",("198.18.0.32",443))])
    assert_public_url("https://example.test/h/a",("example.test",))
    for url in ("https://other.test/", "http://example.test/"):
        with pytest.raises(ValueError):
            assert_public_url(url,("example.test",))
    monkeypatch.setattr(socket,"getaddrinfo",lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,"",("127.0.0.1",443))])
    with pytest.raises(ValueError):
        assert_public_url("https://example.test/",("example.test",))

def test_catalog_registry_innox_pattern():
    import re
    sources={s.id:s for s in load_sources()}
    assert len([s for s in sources.values() if s.kind=="catalog"])>=7
    assert re.fullmatch(sources["sz-innox"].detail_pattern,"/recent-highlights/433.html")

def test_modelscope_style_cards_become_independent_offline_opportunities():
    from radar_engine.catalog import event_card_documents
    s = Source(id="modelscope-test", name="ModelScope Events",
               url="https://www.modelscope.cn/events", kind="catalog",
               scope="ai,competition,hardware,developer", region="China",
               trust_level="platform", max_follow_links=20,
               detail_pattern=r"^/events/[0-9]+/[^/]+/?$", aggregator=False)
    html = """
    <a href="/events/439/比赛介绍?from=list">
      <div class="event-card">
        <div class="event-title">2026 SPARK S全球AI硬件创新大赛正式启动</div>
        <div>大赛面向全球招募AI硬件项目，深圳线下决赛</div>
        <div>2026-12-10 15:00 报名截止</div>
      </div>
    </a>
    """
    docs = event_card_documents(s, s.url, html)
    assert len(docs) == 1
    candidate = extract_opportunity(docs[0], s)
    assert candidate is not None
    assert "SPARK S" in candidate["title"]
    assert candidate["deadline"] == "2026-12-10"
    assert candidate["delivery_format"] == "offline"
    assert candidate["event_location"] == "深圳"


def test_modelscope_hashed_cards_keep_event_title_before_category_labels():
    from radar_engine.catalog import event_card_documents
    s = Source(id="modelscope-hashed-test", name="ModelScope Events",
               url="https://www.modelscope.cn/events", kind="catalog",
               scope="ai,competition,hardware,developer,forum", region="China",
               trust_level="platform", max_follow_links=20,
               detail_pattern=r"^/events/[0-9]+/[^/]+/?$", aggregator=False)
    html = """
    <a href="/events/442/活动介绍?from=list">
      <div class="acss-r4fnk3">
        <div class="acss-bdgobe">
          <div class="acss-1p8y3cg">
            <div class="acss-1tdct60">天禧AI生态局×AGI Bar知识蒸馏线下局开启！</div>
            <span>进行中</span>
          </div>
          <div>如何让Agent从会思考走向能干活？这次无影线下交流活动，既聊技术，也有动手实践！</div>
        </div>
        <div>开发者线下沙龙</div><div>类型</div><div>杭州</div><div>地点</div>
        <div>2026-12-05 04:00</div><div>报名截止</div><div>立即报名</div>
      </div>
    </a>
    """
    docs = event_card_documents(s, s.url, html)
    assert len(docs) == 1
    assert docs[0].title == "天禧AI生态局×AGI Bar知识蒸馏线下局开启！"
    candidate = extract_opportunity(docs[0], s)
    assert candidate is not None
    assert "天禧AI生态局" in candidate["title"]
    assert "开发者线下沙龙" not in candidate["title"]
    assert candidate["deadline"] == "2026-12-05"
    assert candidate["event_location"] == "杭州"
    assert candidate["delivery_format"] == "offline"


def test_modelscope_generic_activity_cards_are_not_filtered_as_non_events():
    from radar_engine.catalog import event_card_documents
    s = Source(id="modelscope-generic-test", name="ModelScope Events",
               url="https://www.modelscope.cn/events", kind="catalog",
               scope="ai,competition,hardware,developer,forum", region="China",
               trust_level="platform", max_follow_links=20,
               detail_pattern=r"^/events/[0-9]+/[^/]+/?$", aggregator=False)
    html = """
    <a href="/events/447/活动介绍?from=list">
      <div class="acss-r4fnk3">
        <div class="acss-bdgobe">
          <div class="acss-1p8y3cg">
            <div>OneScience . AI应用模型开发者</div><span>进行中</span>
          </div>
          <div>本次活动面向科学智能、自动驾驶、具身智能等领域，邀请科研人员、高校师生、企业开发者和技术团队参与，携手做出高质量AI应用模型。</div>
        </div>
        <div>线上活动</div><div>类型</div>
        <div>2026-12-06 15:59</div><div>报名截止</div>
      </div>
    </a>
    """
    docs = event_card_documents(s, s.url, html)
    assert len(docs) == 1
    candidate = extract_opportunity(docs[0], s)
    assert candidate is not None
    assert "OneScience" in candidate["title"]
    assert candidate["deadline"] == "2026-12-06"


def test_openatom_month_grouped_cards_get_year_and_venue():
    from radar_engine.catalog import event_card_documents
    s = Source(id="openatom-test", name="开放原子活动目录",
               url="https://www.openatom.org/events", kind="catalog",
               scope="open_source,developer,forum", region="China",
               trust_level="official", max_follow_links=8,
               detail_pattern=r"^/events/detail/[^/]+/?$", aggregator=False)
    html = """
    <div class="month-title"><h2>2026</h2></div>
    <div class="events-card">
      <h2>心寄源法律沙龙2026第二期：AI Coding对开源带来的挑战</h2>
      <span>3月31日</span><div>北京市</div>
    </div>
    """
    docs = event_card_documents(s, s.url, html)
    assert len(docs) == 1
    candidate = extract_opportunity(docs[0], s)
    assert candidate is not None
    assert candidate["start_date"] == "2026-03-31"
    assert candidate["event_location"] == "北京"
    assert candidate["delivery_format"] == "offline"


def test_catalog_pagination_only_follows_same_directory_pages():
    from radar_engine.catalog import pagination_links
    html = """
    <a href="/events?page=2">2</a>
    <a href="/events?page=3">3</a>
    <a href="https://evil.example/events?page=4">4</a>
    <a href="/other?page=5">5</a>
    """
    assert pagination_links("https://example.test/events", html, canonicalize_url) == [
        "https://example.test/events?page=2",
        "https://example.test/events?page=3",
    ]


def test_registry_tracks_robo_competition_official_directories():
    sources = {item.id: item for item in load_sources()}
    assert sources["modelscope-events"].kind == "catalog"
    assert sources["modelscope-events"].max_follow_links >= 20
    assert sources["robocon-official-announcements"].trust_level == "official"
    assert sources["robomaster-official-announcements"].kind == "catalog"

