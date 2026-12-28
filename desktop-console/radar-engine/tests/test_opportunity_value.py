from datetime import date

from radar_engine.opportunity_value import calculate_opportunity_value, compact_opportunity_summary, infer_event_country


def test_domestic_embodied_hardware_event_scores_as_a_high_value_opportunity():
    value = calculate_opportunity_value(
        {
            "title": "深圳具身智能机器人挑战赛",
            "summary": "面向机器人和智能硬件团队，提供奖金、企业命题和线下展示展位。",
            "category": "industry_challenge",
            "organizer": "深圳机器人产业协会",
            "event_location": "深圳",
            "delivery_format": "offline",
            "registration_url": "https://example.com/apply",
            "deadline": "2026-12-20",
            "eligibility": "个人开发者和企业团队均可报名",
            "benefits": "奖金、产业对接、现场展示展位",
            "source_trust_level": "association",
            "hardware_exhibition_status": "yes",
        },
        date(2026, 12, 6),
    )
    assert value["value_score"] >= 80
    assert value["value_label"] == "高价值"
    assert "机器人与具身智能" in value["domain_matches"]
    assert "企业命题或产业场景" in value["commercial_signals"]
    assert any("粤港澳大湾区" in reason for reason in value["value_reasons"])


def test_overseas_local_coding_event_is_low_priority():
    value = calculate_opportunity_value(
        {
            "title": "Campus Frontend Coding Hackathon",
            "summary": "A short frontend coding contest for local college teams.",
            "category": "hackathon",
            "organizer": "Unstop",
            "event_location": "Pune",
            "event_country": "overseas",
            "delivery_format": "offline",
            "source_trust_level": "platform",
        },
        date(2026, 12, 6),
    )
    assert value["value_score"] < 30
    assert value["value_label"] == "低相关"
    assert any("海外线下活动" in reason for reason in value["value_reasons"])


def test_global_online_ai_event_is_not_penalized_as_a_local_overseas_event():
    value = calculate_opportunity_value(
        {
            "title": "Global AI Agents Challenge",
            "summary": "Worldwide AI agent builders can apply for grants and mentorship.",
            "category": "competition",
            "event_country": "overseas",
            "delivery_format": "online",
            "participation_scope": "全球开放",
            "registration_url": "https://example.com/apply",
            "deadline": "2027-01-10",
            "benefits": "Grant funding and mentorship",
            "source_trust_level": "platform",
        },
        date(2026, 12, 6),
    )
    assert value["value_score"] >= 45
    assert not any("未证明对全球参与者开放" in reason for reason in value["value_reasons"])


def test_infers_foreign_physical_cities_and_chinese_cities():
    assert infer_event_country("San Jose") == "overseas"
    assert infer_event_country("Pune, India") == "overseas"
    assert infer_event_country("NVIDIA GTC 2027 is coming to San Jose") == "overseas"
    assert infer_event_country("活动将在新加坡举行") == "overseas"
    assert infer_event_country("佛山") == "cn"
    assert infer_event_country("广东省") == "cn"
    assert infer_event_country("", {"overseas"}) == "overseas"


def test_global_online_without_physical_location_is_not_misclassified_as_overseas():
    assert infer_event_country("", set()) == ""
    assert infer_event_country("线上活动") == ""


def test_repository_is_never_scored_as_an_opportunity():
    value = calculate_opportunity_value(
        {
            "title": "robotics simulator",
            "summary": "Open-source robot simulator repository",
            "category": "open_source",
            "canonical_url": "https://github.com/example/robotics-simulator",
            "source_trust_level": "platform",
        },
        date(2026, 12, 6),
    )
    assert value["value_score"] == 0
    assert value["value_label"] == "低相关"


def test_summary_removes_title_when_aggregator_adds_event_city_suffix():
    value = compact_opportunity_summary(
        {
            "title": "BayHack 大湾区黑客松 2026",
            "summary": "BayHack 大湾区黑客松（2026 佛山站） · 截止 2026-11-18，佛山 · 来源：某平台",
        }
    )
    assert value == "截止 2026-11-18，佛山"


def test_summary_removes_aggregator_noise_and_duplicate_title():
    value = compact_opportunity_summary(
        {
            "title": "深圳 AI 创新挑战赛",
            "summary": "深圳 AI 创新挑战赛 · 面向机器人团队，奖金 10 万元 · 赛道：AI、硬件 · 来源：某聚合平台",
        }
    )
    assert value == "面向机器人团队，奖金 10 万元"