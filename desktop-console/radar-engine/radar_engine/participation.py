"""Evidence-based participation and lifecycle classification for radar opportunities."""
from __future__ import annotations

import re
from datetime import date


_NEGATIVE_HARDWARE = (
    re.compile(r"(?:不(?:可|允许|支持|接受)|禁止|不得).{0,12}(?:携带|硬件|实物|设备|机器人|样机|展位|展台|现场展示)", re.I),
    re.compile(r"(?:仅线上|纯线上|线上参与|线上展示)", re.I),
)
_POSITIVE_HARDWARE = (
    re.compile(r"(?:可|允许|支持).{0,10}(?:携带|携).{0,10}(?:硬件|实物|设备|机器人|样机)", re.I),
    re.compile(r"(?:硬件|实物|设备|机器人|样机).{0,5}(?:现场展示|现场演示|展出|展示)", re.I),
    re.compile(r"(?:现场展示|现场演示|展出|展示).{0,5}(?:硬件|实物|设备|机器人|样机)", re.I),
    re.compile(r"(?:参赛团队|项目团队|参展团队|创业团队|入围团队|参赛项目|参展商).{0,12}(?:展位|展台|展区|展示位)", re.I),
    re.compile(r"(?:提供|设有|设置|安排|开放|申请|预留).{0,8}(?:机器人|硬件|实物|设备).{0,6}(?:展位|展台|展区|展示位)", re.I),
)
_LIFECYCLE_STAGE_PATTERNS = (
    ("submission", "作品提交阶段", re.compile(r"作品提交|提交作品|作品截止|项目提交|材料提交|submission", re.I)),
    ("preliminary", "初赛阶段", re.compile(r"初赛|预赛|资格赛|preliminary", re.I)),
    ("semifinal", "复赛阶段", re.compile(r"复赛|半决赛|semifinal", re.I)),
    ("final", "决赛阶段", re.compile(r"决赛|总决赛|全国总决赛|finals?", re.I)),
    ("showcase", "展示/路演阶段", re.compile(r"demo\s*day|demo-day|路演|成果展示|项目展演|showcase", re.I)),
)


def classify_hardware_exhibition(value: dict) -> tuple[str, str]:
    """Return yes/no/unknown/not_applicable plus the exact matching evidence."""
    delivery = str(value.get("delivery_format") or "unknown").lower()
    if delivery == "online":
        return "not_applicable", ""
    text = " ".join(str(value.get(key) or "") for key in (
        "title", "source_title", "summary", "evidence_snippet", "benefits", "eligibility",
    ))
    for pattern in _NEGATIVE_HARDWARE:
        match = pattern.search(text)
        if match:
            return "no", match.group(0)[:180]
    for pattern in _POSITIVE_HARDWARE:
        match = pattern.search(text)
        if match:
            return "yes", match.group(0)[:180]
    return "unknown", ""


def classify_lifecycle(value: dict, today: date | None = None) -> tuple[str, str]:
    """Classify the currently evidenced phase without inventing event dates."""
    current = today or date.today()
    title = " ".join(str(value.get(key) or "") for key in ("title", "source_title"))
    for status, label, pattern in _LIFECYCLE_STAGE_PATTERNS:
        if pattern.search(title):
            return status, label

    def parsed(field: str) -> date | None:
        raw = value.get(field)
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            return date.fromisoformat(raw.strip()[:10])
        except ValueError:
            return None

    registration_start = parsed("registration_start")
    deadline = parsed("deadline")
    result_date = parsed("result_date")

    if deadline and deadline < current:
        if result_date and result_date >= current:
            return "awaiting_result", "等待结果公布"
        if result_date and result_date < current:
            return "ended", "已结束"
        return "registration_closed", "报名已截止"
    if registration_start and registration_start > current:
        return "registration_not_started", "报名未开始"
    if registration_start and deadline and registration_start <= current <= deadline:
        return "registration_open", "报名进行中"
    if registration_start and not deadline and registration_start <= current:
        return "registration_deadline_unknown", "报名已开始 · 截止待核实"
    if deadline and not registration_start and deadline >= current:
        return "registration_start_unknown", "截止时间未到 · 开始待核实"
    if result_date and result_date >= current:
        return "result_date_pending", "结果公布日期待到"
    if result_date and result_date < current:
        return "result_date_passed", "结果日期已过 · 状态待核实"
    return "unknown", "阶段待核实"


_FUTURE_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")
_ACTIVE_PARTICIPATION = re.compile(
    r"长期(?:报名|开放|招募|申请)|常年(?:报名|开放|招募)|持续(?:开放|招募|报名|申请|贡献)|"
    r"报名(?:中|进行中|已开始)|申请(?:中|开放)|招募中|正在招募|开放申请|开放报名|"
    r"热招职位|职位热招|招聘中|open for contributions|applications open|apply now|now hiring|ongoing",
    re.I,
)
_ENDED_PARTICIPATION = re.compile(r"已结束|已截止|报名已截止|报名结束|已完赛|赛事结束|活动结束|\bclosed\b|\bended\b|past event", re.I)
_TEST_ONLY = re.compile(r"测试专用|测试数据|仅供测试|内部测试|测试账号|test[-_ ]only|sample[-_ ](?:event|data)|demo[-_ ]event", re.I)


def classify_opportunity_visibility(value: dict, today: date | None = None) -> tuple[str, str]:
    """Separate currently actionable opportunities from historical and undated records."""
    current = today or date.today()
    from .identity import is_generic_page_title
    if is_generic_page_title(str(value.get("title") or "")):
        return "needs_verification", "来源是活动目录页，不是独立机会"

    def parsed(*fields: str) -> date | None:
        for field in fields:
            raw = value.get(field)
            if not isinstance(raw, str) or len(raw.strip()) < 10:
                continue
            try:
                return date.fromisoformat(raw.strip()[:10])
            except ValueError:
                continue
        return None

    deadline = parsed("deadline")
    submission_deadline = parsed("submission_deadline")
    result_date = parsed("result_date")
    registration_start = parsed("registration_start")
    start_dates = [parsed("event_start_at"), parsed("start_date")]
    end_dates = [parsed("event_end_at"), parsed("event_end_date")]
    event_start = min((item for item in start_dates if item), default=None)
    event_end = max((item for item in end_dates if item), default=None)
    application_status = str(value.get("application_status") or "not_applied")
    text = " ".join(str(value.get(key) or "") for key in (
        "title", "source_title", "summary", "evidence_snippet", "eligibility", "benefits",
    ))

    if _TEST_ONLY.search(text):
        return "needs_verification", "来源标记为测试或示例数据"
    if application_status == "applied_pending":
        return "active", "已报名，仍需跟踪结果"
    if application_status == "accepted":
        if event_end and event_end < current:
            return "historical", "入选活动已经结束"
        return "active", "已入选，活动尚待完成"

    if _ENDED_PARTICIPATION.search(text) and not (submission_deadline and submission_deadline >= current):
        return "historical", "来源明确标记活动已结束"
    if submission_deadline and submission_deadline >= current:
        return "active", "作品提交期限尚未截止"
    if result_date and result_date >= current:
        return "active", "活动已结束，仍在等待结果公布"
    if event_end and event_end < current:
        return "historical", "活动已经结束"
    if event_start and event_start > current:
        if deadline and deadline < current:
            return "historical", "活动尚未开始，但报名期限已经结束"
        if deadline and deadline >= current:
            return "active", "活动尚未开始且报名仍开放"
        return "upcoming", "活动尚未开始"
    if event_start and event_end and event_start <= current <= event_end:
        return "active", "活动正在进行"
    if event_end and event_end >= current:
        return "active", "活动尚未结束"
    if deadline and deadline >= current:
        return "active", "报名期限尚未截止"
    if deadline and deadline < current:
        return "historical", "报名期限已经结束"
    if submission_deadline and submission_deadline < current:
        return "historical", "作品提交期限已经结束"
    if event_start and event_start < current and not event_end:
        return "historical", "活动开始日期已过且没有后续参与期限"
    if registration_start and registration_start > current:
        return "upcoming", "报名尚未开始"

    if _ACTIVE_PARTICIPATION.search(text):
        return "active", "来源明确标记仍在开放报名或招募"

    trust_level = str(value.get("source_trust_level") or "")
    if trust_level in {"official", "association"}:
        edition_evidence = " ".join(str(value.get(key) or "") for key in ("title", "source_title", "edition"))
        years = [int(match) for match in _FUTURE_YEAR.findall(edition_evidence)]
        if years and max(years) > current.year:
            return "upcoming", "官方来源已明确公布未来届次"

    return "needs_verification", "缺少可确认的未来日期或持续开放证据"

