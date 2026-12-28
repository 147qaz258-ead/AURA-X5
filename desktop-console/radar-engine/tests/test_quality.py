from radar_engine.quality import calculate_opportunity_quality


def complete_event():
    return {
        "source_trust_level": "official",
        "sources": [
            {"trust_level": "official", "url": "https://organizer.example.com/event"},
            {"trust_level": "platform", "url": "https://events.example.org/event"},
            {"trust_level": "association", "url": "https://robotics.example.cn/event"},
        ],
        "registration_start": "2027-01-01",
        "deadline": "2027-01-31",
        "result_date": "2027-02-15",
        "delivery_format": "offline",
        "event_location": "深圳",
        "participation_scope": "中国大陆 / 全国",
        "category": "competition",
        "eligibility": "面向高校学生及企业团队",
        "benefits": "奖金、项目曝光与产业孵化支持",
        "evidence_snippet": "官方公告：报名开始时间为2027年1月1日，报名截止时间为2027年1月31日。",
        "confidence": "high",
    }


def test_complete_official_event_reaches_full_score_with_independent_sources():
    result = calculate_opportunity_quality(complete_event())
    assert result["quality_score"] == 100
    assert result["quality_level"] == "complete"
    assert result["quality_label"] == "资料完整"
    assert any("3 个独立域名" in reason for reason in result["quality_reasons"])


def test_same_publisher_domain_does_not_count_as_independent_cross_source_evidence():
    event = complete_event()
    event["sources"] = [
        {"trust_level": "official", "url": "https://www.example.com/event"},
        {"trust_level": "platform", "url": "https://events.example.com/copy"},
    ]
    result = calculate_opportunity_quality(event)
    assert not any("独立域名提供来源" in reason for reason in result["quality_reasons"])
    assert any("尚无独立域名" in reason for reason in result["quality_reasons"])


def test_online_event_does_not_get_penalized_for_having_no_physical_venue():
    online = complete_event()
    online["delivery_format"] = "online"
    online["event_location"] = ""
    offline_missing_venue = complete_event()
    offline_missing_venue["event_location"] = ""
    online_score = calculate_opportunity_quality(online)["quality_score"]
    offline_score = calculate_opportunity_quality(offline_missing_venue)["quality_score"]
    assert online_score == offline_score + 10


def test_official_source_scores_above_platform_source_when_other_fields_match():
    official = complete_event()
    platform = complete_event()
    official["sources"] = [{"trust_level": "official", "url": "https://example.com/event"}]
    platform["sources"] = [{"trust_level": "platform", "url": "https://example.com/event"}]
    official["source_trust_level"] = "official"
    platform["source_trust_level"] = "platform"
    assert calculate_opportunity_quality(official)["quality_score"] > calculate_opportunity_quality(platform)["quality_score"]


def test_missing_dates_and_location_are_exposed_as_gaps_not_guessed():
    event = {
        "source_trust_level": "platform",
        "sources": [{"trust_level": "platform", "url": "https://example.com/event"}],
        "delivery_format": "unknown",
        "event_location": "",
        "category": "other",
        "confidence": "medium",
    }
    result = calculate_opportunity_quality(event)
    assert result["quality_score"] < 45
    assert result["quality_level"] == "weak"
    assert "缺少报名开始日期" in result["quality_reasons"]
    assert "缺少报名截止日期" in result["quality_reasons"]
    assert "参与形式待核实" in result["quality_reasons"]
    assert "实体举办地点待核实" in result["quality_reasons"]
