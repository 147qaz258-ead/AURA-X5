from dataclasses import replace
import pytest
from radar_engine.config import Source, load_sources
from radar_engine.extractor import extract_opportunity
from radar_engine.fetchers import SourceFetcher
from radar_engine.social_discovery import post_url, parse_social_post
from radar_engine.storage import RadarStore

WX="https://mp.weixin.qq.com/s/article123"
XHS="https://www.xiaohongshu.com/explore/0123456789abcdef01234567"
TITLE="深圳机器人黑客松报名"
def source(kind="wechat"):
    url="https://weixin.sogou.com/weixin" if kind=="wechat" else "https://www.xiaohongshu.com/search_result"
    return Source(id="social-test",name="社交平台公开线索",url=url,kind="social",search_query="深圳 机器人 黑客松",max_follow_links=3)

def test_public_note_identity():
    assert post_url(XHS+"?xsec_token=example&source=share","xiaohongshu")==XHS
    assert post_url(XHS.replace("/explore/","/discovery/item/"),"xiaohongshu")==XHS
    assert not post_url("https://www.xiaohongshu.com/search_result?keyword=机器人","xiaohongshu")
    assert not post_url("https://www.xiaohongshu.com.evil.test/explore/0123456789abcdef01234567","xiaohongshu")
    assert post_url(WX+"?utm_source=abc","wechat")==WX
    assert not post_url("https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha","wechat")

def test_wechat_body_and_xhs_note_are_leads_only():
    wx=parse_social_post("social-test",WX,'<nav>北京 上海</nav><h1 id="activity-name">'+TITLE+'</h1><div id="js_content">报名截止：2027年2月1日。<p>深圳硬件机器人挑战赛</p></div>',"wechat")
    assert wx and wx.metadata["method"]=="wechat_article"
    assert "北京" not in wx.text
    assert extract_opportunity(wx,source()) is None
    xhs=parse_social_post("social-test",XHS,'<h1 id="detail-title">'+TITLE+'</h1><div id="detail-desc">深圳机器人挑战赛报名。<p>可以携带硬件。</p></div>',"xiaohongshu")
    assert xhs and xhs.metadata["catalog_candidate"]
    assert extract_opportunity(xhs,source("xiaohongshu")) is None

def test_blocked_and_unrelated_pages_rejected():
    assert parse_social_post("social-test",WX,'<h1>环境异常</h1><div>完成验证后即可继续访问</div>',"wechat") is None
    assert parse_social_post("social-test",XHS,'<meta property="og:title" content="小红书"><meta property="og:description" content="请先登录">',"xiaohongshu") is None
    assert parse_social_post("social-test",WX,'<h1 id="activity-name">今日机器人融资新闻</h1><div id="js_content">机器人企业估值上涨。</div>',"wechat") is None

def test_social_search_keeps_public_index_lead_without_fake_calendar_event(monkeypatch,tmp_path):
    from radar_engine import social_discovery as m
    monkeypatch.setattr(m,"_native_results",lambda *a:[])
    monkeypatch.setattr(m,"search_results",lambda *a:("mock",[(XHS,TITLE,"机器人比赛报名"),("https://example.com/","深圳机器人比赛","报名")]))
    def denied(*args,**kwargs):
        raise ValueError("login required")
    monkeypatch.setattr(m,"public_page",denied)
    fetcher=SourceFetcher()
    s=source("xiaohongshu")
    try:
        docs=fetcher.fetch(s)
        assert len(docs)==1
        assert docs[0].metadata["scan_error"]
        assert docs[0].url==XHS
        store=RadarStore(tmp_path/"radar.sqlite3")
        store.upsert_source(s)
        store.upsert_discovery(docs[0])
        assert len(store.list_catalog_leads())==1
        assert not store.list_opportunities()
    finally:
        fetcher.close()

def test_social_sources_in_registry():
    topics=[s for s in load_sources() if s.kind=="social" and s.enabled]
    assert len(topics)>=6
    assert any("小红书" in s.name for s in topics)
    assert any("微信公众号" in s.name for s in topics)

def test_nationwide_search_topics_are_not_city_restricted():
    sources = {s.id:s for s in load_sources() if s.enabled}
    for prefix in ("wechat", "xhs"):
        for topic in ("robot", "expo", "incubation", "career", "ai"):
            s = sources[f"{prefix}-cn-{topic}"]
            assert s.region == "China"
            assert "深圳" not in s.search_query and "全国" not in s.search_query
    for topic in ("robot", "ai", "expo", "incubation", "industry", "career"):
        s = sources[f"discover-cn-{topic}"]
        assert s.region == "China"
        assert "深圳" not in s.search_query and "全国" not in s.search_query

def test_other_city_social_posts_are_not_filtered():
    for city in ("上海", "北京", "成都", "杭州", "武汉", "南京", "广州"):
        title = city + "机器人黑客松报名"
        doc = parse_social_post("social-test", WX, '<h1 id="activity-name">' + title + '</h1><div id="js_content">机器人挑战赛报名，欢迎携带硬件。</div>', "wechat")
        assert doc and doc.metadata["catalog_candidate"]
        doc = parse_social_post("social-test", XHS, '<h1 id="detail-title">' + title + '</h1><div id="detail-desc">机器人挑战赛报名，欢迎携带硬件。</div>', "xiaohongshu")
        assert doc and doc.metadata["catalog_candidate"]

