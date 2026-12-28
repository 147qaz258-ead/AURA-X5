"""Transparent, deterministic completeness scoring for radar opportunities.

The score measures how much useful evidence is present. It is not an AI
truthfulness score, an endorsement, or a prediction of whether an event is real.
"""
from __future__ import annotations

from datetime import date
from urllib.parse import urlparse


_TRUST_POINTS = {
    "official": 25,
    "association": 22,
    "platform": 18,
    "trusted": 16,
    "community": 14,
}


def _has_text(value: object, minimum: int = 1) -> bool:
    return isinstance(value, str) and len(value.strip()) >= minimum


def _valid_date(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        date.fromisoformat(value.strip()[:10])
        return True
    except ValueError:
        return False


def _source_domain(url: object) -> str:
    if not isinstance(url, str) or not url.strip():
        return ""
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in {
        "com.cn", "net.cn", "org.cn", "gov.cn", "com.hk", "co.uk", "org.uk",
        "com.au", "co.jp", "co.kr",
    }:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def calculate_opportunity_quality(value: dict) -> dict:
    """Return a human-readable completeness score and its auditable reasons."""
    sources = value.get("sources") if isinstance(value.get("sources"), list) else []
    trust_levels = [
        str(item.get("trust_level") or "").strip().lower()
        for item in sources if isinstance(item, dict)
    ]
    if not trust_levels:
        trust_levels = [str(value.get("source_trust_level") or "").strip().lower()]

    authority = max((_TRUST_POINTS.get(level, 8) for level in trust_levels), default=8)
    score = authority
    reasons: list[str] = []
    source_label = {
        "official": "官方来源",
        "association": "行业协会来源",
        "platform": "活动/赛事平台来源",
        "trusted": "可信平台来源",
        "community": "社区来源",
    }
    best_level = max(trust_levels, key=lambda level: _TRUST_POINTS.get(level, 8), default="unknown")
    reasons.append(f"来源类型：{source_label.get(best_level, '来源等级未明确')}（{authority}分）")

    domains = {
        domain for domain in (_source_domain(item.get("url")) for item in sources if isinstance(item, dict))
        if domain
    }
    cross_source_points = min(10, max(0, len(domains) - 1) * 5)
    score += cross_source_points
    if len(domains) >= 2:
        reasons.append(f"{len(domains)} 个独立域名提供来源（+{cross_source_points}分）")
    else:
        reasons.append("尚无独立域名的交叉来源印证")

    date_fields = (
        ("registration_start", "报名开始日期", 8),
        ("deadline", "报名截止日期", 10),
        ("result_date", "结果公布日期", 4),
    )
    for field, label, points in date_fields:
        if _valid_date(value.get(field)):
            score += points
            reasons.append(f"{label}已提取（+{points}分）")
        else:
            reasons.append(f"缺少{label}")

    delivery = str(value.get("delivery_format") or "unknown").lower()
    if delivery in {"offline", "hybrid", "online"}:
        score += 10
        reasons.append("参与形式已明确（+10分）")
    else:
        reasons.append("参与形式待核实")

    location = str(value.get("event_location") or "").strip()
    if delivery == "online":
        score += 10
        reasons.append("纯线上活动，无实体举办地要求（+10分）")
    elif location and not any(token in location for token in ("待核实", "全球", "中国大陆")):
        score += 10
        reasons.append("实体举办地点已明确（+10分）")
    else:
        reasons.append("实体举办地点待核实")

    if _has_text(value.get("participation_scope"), 2):
        score += 5
        reasons.append("参与范围已提取（+5分）")
    else:
        reasons.append("参与范围未明确")

    if str(value.get("category") or "other") != "other":
        score += 4
        reasons.append("活动类型已分类（+4分）")
    else:
        reasons.append("活动类型待分类")

    if _has_text(value.get("eligibility"), 5):
        score += 4
        reasons.append("参赛/申请条件已提取（+4分）")
    else:
        reasons.append("参赛/申请条件未提取")

    if _has_text(value.get("benefits"), 5):
        score += 4
        reasons.append("奖励、曝光或孵化信息已提取（+4分）")
    else:
        reasons.append("奖励、曝光或孵化信息未提取")

    if _has_text(value.get("evidence_snippet"), 30):
        score += 3
        reasons.append("保留了可核对的原文证据片段（+3分）")
    else:
        reasons.append("原文证据片段不足")

    confidence = str(value.get("confidence") or "low").lower()
    confidence_points = 3 if confidence == "high" else 2 if confidence == "medium" else 0
    score += confidence_points
    reasons.append(f"规则提取置信度：{ {'high': '高', 'medium': '中', 'low': '低'}.get(confidence, '未知') }（+{confidence_points}分）")

    score = max(0, min(100, int(score)))
    if score >= 80:
        level, label = "complete", "资料完整"
    elif score >= 65:
        level, label = "good", "较完整"
    elif score >= 45:
        level, label = "partial", "待补充"
    else:
        level, label = "weak", "信息不足"

    return {
        "quality_score": score,
        "quality_level": level,
        "quality_label": label,
        "quality_reasons": reasons,
    }
