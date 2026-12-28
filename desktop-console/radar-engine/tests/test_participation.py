from datetime import date

from radar_engine.participation import classify_hardware_exhibition, classify_lifecycle


def test_hardware_exhibition_requires_explicit_positive_or_negative_evidence():
    assert classify_hardware_exhibition({
        "delivery_format": "offline",
        "summary": "允许参赛团队携带机器人设备，现场进行实物展示。",
    })[0] == "yes"
    assert classify_hardware_exhibition({
        "delivery_format": "offline",
        "summary": "本活动不允许携带设备或搭建展位。",
    })[0] == "no"
    assert classify_hardware_exhibition({
        "delivery_format": "offline",
        "summary": "欢迎机器人开发者报名参加。",
    }) == ("unknown", "")
    assert classify_hardware_exhibition({
        "delivery_format": "offline",
        "summary": "机器人科技企业，全方位展示。",
    }) == ("unknown", "")
    assert classify_hardware_exhibition({
        "delivery_format": "offline",
        "summary": "为入围项目团队安排机器人展示展位。",
    })[0] == "yes"


def test_online_event_has_no_physical_hardware_booth():
    assert classify_hardware_exhibition({
        "delivery_format": "online",
        "summary": "支持现场硬件演示",
    }) == ("not_applicable", "")


def test_lifecycle_uses_registration_and_result_dates_without_showing_event_start_dates():
    today = date(2026, 11, 30)
    assert classify_lifecycle({
        "registration_start": "2026-12-10", "deadline": "2026-12-31",
    }, today) == ("registration_not_started", "报名未开始")
    assert classify_lifecycle({
        "registration_start": "2026-11-01", "deadline": "2026-12-31",
    }, today) == ("registration_open", "报名进行中")
    assert classify_lifecycle({
        "deadline": "2026-11-20", "result_date": "2026-12-15",
    }, today) == ("awaiting_result", "等待结果公布")
    assert classify_lifecycle({
        "deadline": "2026-11-20", "result_date": "2026-11-25",
    }, today) == ("ended", "已结束")


def test_explicit_project_stage_in_title_overrides_registration_calendar_stage():
    assert classify_lifecycle({
        "title": "2027机器人创新赛全国总决赛",
        "registration_start": "2026-11-01",
        "deadline": "2026-12-31",
    }, date(2026, 11, 30)) == ("final", "决赛阶段")
