from radar_engine.config import Source
from radar_engine.extractor import extract_opportunity
from radar_engine.models import FetchedDocument


def media_source(source_id="wechat-machine-heart"):
    return Source(
        id=source_id,
        name="微信公众号·机器之心",
        url="https://wechat2rss.xlab.app/feed/example.xml",
        kind="rss",
        scope="competition,hackathon,expo,forum,demo_day,incubation,media_call,open_source,internship",
        region="China",
        trust_level="platform",
    )


def test_wechat_funding_news_without_event_or_call_to_action_is_not_a_formal_opportunity():
    document = FetchedDocument(
        source_id="wechat-machine-heart",
        url="https://mp.weixin.qq.com/s/news",
        title="具身寒冬里，投资人还在给什么样的公司打钱？",
        snippet="具身智能融资潮退，投资人为何看中白泽通境？",
        text="00后中科大团队白泽通境四个月融资近亿，投资人正在寻找新的具身智能公司。",
    )
    assert extract_opportunity(document, media_source()) is None


def test_wechat_daily_news_digest_is_not_a_formal_event_opportunity():
    document = FetchedDocument(
        source_id="wechat-geekpark",
        url="https://mp.weixin.qq.com/s/digest",
        title="极客早知道：黄仁勋复职后首次主持全员大会",
        snippet="小米 Q3 ASP 同比大增；小鹏机器人计划量产；苹果内部测试新系统。",
        text="每日科技新闻摘要，没有可参与的活动、报名、征集或申请信息。",
    )
    source = media_source("wechat-geekpark")
    assert extract_opportunity(document, source) is None


def test_wechat_event_with_explicit_registration_signal_remains_a_discovery():
    document = FetchedDocument(
        source_id="wechat-datawhale",
        url="https://mp.weixin.qq.com/s/fde",
        title="FDE生态论坛专场：企业真实业务课题AI实战",
        snippet="12月10日，Datawhale 携手蚂蚁数科举办生态论坛活动，现场探索企业 AI 落地，速戳报名。",
        text="12月10日，Datawhale 携手蚂蚁数科举办第二届生态伙伴大会 FDE 生态论坛专场。欢迎报名参加企业级 AGI 探索工坊。",
    )
    source = media_source("wechat-datawhale")
    result = extract_opportunity(document, source)
    assert result is not None
    assert result["category"] == "forum"
