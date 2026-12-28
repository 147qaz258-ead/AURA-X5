import json
import socket
from datetime import date
import httpx
import pytest
from radar_engine.config import Source, load_sources
from radar_engine.discovery_search import search_results, assert_public_url
from radar_engine.extractor import extract_opportunity
from radar_engine.fetchers import SourceFetcher
from radar_engine.service import RadarService

def source():
    return Source(id="search-test", name="搜索线索", url="https://www.bing.com/search", kind="search", search_query="机器人 {year}", max_follow_links=3, region="Shenzhen", trust_level="platform")

def test_rss_results(monkeypatch):
    monkeypatch.setenv("RADAR_SEARCH_PROVIDER", "bing_rss")
    def handler(request):
        assert request.url.params["format"] == "rss"
        return httpx.Response(200, text='<rss><channel><item><title>Robotics Challenge</title><link>https://example.test/event</link><description>Deadline: 2027-02-01</description></item></channel></rss>')
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider, results = search_results(client, source(), 3)
    assert provider == "bing_rss"
    assert results[0][0] == "https://example.test/event"

def test_brave_results(monkeypatch):
    monkeypatch.setenv("RADAR_SEARCH_PROVIDER", "brave")
    monkeypatch.setenv("RADAR_BRAVE_API_KEY", "test-only")
    def handler(request):
        assert request.headers["X-Subscription-Token"] == "test-only"
        return httpx.Response(200, json={"web":{"results":[{"title":"Robotics Challenge","url":"https://example.test/event","description":"<b>Robotics</b> event"}]}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider, results = search_results(client, source(), 3)
    assert provider == "brave"
    assert results[0][2] == "Robotics event"

@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "http://169.254.169.254/", "http://[::1]/", "http://localhost/", "file:///etc/passwd", "https://example.com:8080/", "https://user:pass@example.com/"])
def test_reject_local_targets(url):
    with pytest.raises(ValueError):
        assert_public_url(url)


def test_synthetic_proxy_dns_only_allowed_for_exact_trusted_https_hosts(monkeypatch):
    def fake_dns(host, port, type=None):
        return [(socket.AF_INET,socket.SOCK_STREAM,6,"",( "198.18.0.42",port))]
    monkeypatch.setattr(socket,"getaddrinfo",fake_dns)
    with pytest.raises(ValueError):
        assert_public_url("https://publisher.example.test/events")
    assert_public_url("https://publisher.example.test/events",trusted_hosts=("publisher.example.test",))
    def private_dns(host, port, type=None):
        return [(socket.AF_INET,socket.SOCK_STREAM,6,"",( "10.0.0.8",port))]
    monkeypatch.setattr(socket,"getaddrinfo",private_dns)
    with pytest.raises(ValueError):
        assert_public_url("https://publisher.example.test/events",trusted_hosts=("publisher.example.test",))




def test_search_leads_and_verified_pages(monkeypatch, tmp_path):
    import radar_engine.fetchers as module
    s = source()
    def results(client, configured, limit):
        assert str(date.today().year) in configured.search_query
        return "bing_rss", [("https://example.test/good","Robotics Challenge","Registration deadline: 2027-02-01"),("https://example.test/blocked","Robotics Challenge","Registration deadline: 2027-03-01")]
    def page(client, url, max_bytes):
        if url.endswith("blocked"):
            raise ValueError("blocked")
        return url, "<html><title>Robotics Challenge 2027</title><main>Robotics Challenge. Registration deadline: 2027-02-01.</main></html>"
    monkeypatch.setattr(module, "search_results", results)
    monkeypatch.setattr(module, "public_page", page)
    path = tmp_path/"sources.json"
    path.write_text(json.dumps([s.__dict__]), encoding="utf-8")
    service = RadarService(path,tmp_path/"radar.sqlite3")
    try:
        run = service.scan_now()
        assert run["status"] == "partial"
        assert run["opportunity_count"] == 1
        assert len(service.store.list_opportunities()) == 1
        row = service.store.list_opportunities()[0]
        assert row["shenzhen_status"] == "unknown"
        assert row["deadline"] == "2027-02-01"
        service.scan_now()
        assert len(service.store.list_opportunities()) == 1
        with service.store.connect() as con:
            assert con.execute("select count(*) from discoveries").fetchone()[0] == 3
    finally:
        service.close()

def test_irrelevant_results_are_not_fetched(monkeypatch):
    import radar_engine.fetchers as module
    monkeypatch.setattr(module, "search_results", lambda *args: ("bing_rss", [("https://example.test/ramen", "拉面市场研究报告", "市场竞争分析")]))
    def must_not_fetch(*args):
        raise AssertionError("irrelevant page must not be fetched")
    monkeypatch.setattr(module, "public_page", must_not_fetch)
    fetcher = SourceFetcher()
    try:
        docs = fetcher.fetch(source())
        assert len(docs) == 1
        assert docs[0].metadata["quality_reason"] == "irrelevant_search_result"
        assert docs[0].metadata["scan_error"]
        assert extract_opportunity(docs[0], source()) is None
    finally:
        fetcher.close()

def test_official_directory_root_is_not_an_event(monkeypatch):
    from dataclasses import replace
    s = replace(source(), kind="html", url="https://example.test/notice", directory_only=True, follow_links=True)
    def fetch(url):
        if url.endswith("/notice"):
            return httpx.Response(200, request=httpx.Request("GET", url), text='<html><title>机器人赛事通知公告</title><a href="/news">深圳机器人创新大赛报名</a><a href="/unrelated">预算申报</a></html>')
        return httpx.Response(200, request=httpx.Request("GET", url), text='<html><title>深圳机器人创新大赛</title><main>报名截止：2027年2月1日。</main></html>')
    f = SourceFetcher()
    monkeypatch.setattr(f, "_get", fetch)
    try:
        docs = f.fetch(s)
        assert len(docs) == 2
        assert extract_opportunity(docs[0], s) is None
        assert extract_opportunity(docs[1], s)["deadline"] == "2027-02-01"
    finally:
        f.close()

def test_default_search_topics_are_enabled():
    sources = load_sources()
    search = [s for s in sources if s.enabled and s.kind == "search"]
    assert len(search) >= 8
    assert any("深圳" in s.search_query for s in search)

def test_duckduckgo_lite_results(monkeypatch):
    monkeypatch.delenv("RADAR_SEARCH_PROVIDER", raising=False)
    configured = Source(
        id="ddg-test", name="DDG", url="https://www.bing.com/search",
        kind="search", search_query="深圳机器人黑客松",
        search_providers=["duckduckgo_lite"],
    )
    html = """<table>
      <tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Fevent&amp;rut=x">Robotics Challenge</a></td></tr>
      <tr><td class="result-snippet">Robotics challenge registration deadline 2027-02-01</td></tr>
    </table>"""
    def handler(request):
        assert request.url.host == "lite.duckduckgo.com"
        assert request.url.params["q"] == "深圳机器人黑客松"
        return httpx.Response(200, text=html)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider, results = search_results(client, configured, 5)
    assert provider == "duckduckgo_lite"
    assert results == [("https://example.test/event", "Robotics Challenge", "Robotics challenge registration deadline 2027-02-01")]


def test_multiple_search_providers_merge_and_deduplicate():
    configured = Source(
        id="multi-test", name="Multi", url="https://www.bing.com/search",
        kind="search", search_query="robotics challenge",
        search_providers=["bing_rss", "duckduckgo_lite"],
    )
    ddg = """<table>
      <tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Fa&amp;rut=x">A</a></td></tr>
      <tr><td class="result-snippet">A snippet</td></tr>
      <tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.test%2Fc&amp;rut=y">C</a></td></tr>
      <tr><td class="result-snippet">C snippet</td></tr>
    </table>"""
    rss = """<rss><channel>
      <item><title>A</title><link>https://example.test/a</link><description>A from Bing</description></item>
      <item><title>B</title><link>https://example.test/b</link><description>B from Bing</description></item>
    </channel></rss>"""
    def handler(request):
        if request.url.host == "www.bing.com":
            return httpx.Response(200, text=rss)
        if request.url.host == "lite.duckduckgo.com":
            return httpx.Response(200, text=ddg)
        raise AssertionError(request.url)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        provider, results = search_results(client, configured, 5)
    assert provider == "bing_rss+duckduckgo_lite"
    assert [row[0] for row in results] == [
        "https://example.test/a", "https://example.test/b", "https://example.test/c"
    ]


def test_search_sources_use_two_independent_public_providers():
    sources = [source for source in load_sources() if source.enabled and source.kind == "search"]
    assert len(sources) >= 8
    assert all(source.search_providers == ["bing_rss", "duckduckgo_lite"] for source in sources)
