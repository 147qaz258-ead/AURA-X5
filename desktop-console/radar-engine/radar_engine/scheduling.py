"""Persistent per-source scan cadence, based on actual attempts rather than whole scan runs."""
from datetime import datetime, timedelta, timezone

PRIORITY_PREFIXES = ("wechat-", "xhs-", "v3-official-", "v3-eco-", "drobotics-", "sz-chaihuo", "sz-innox")
PRIORITY_IDS = {"huawei-cloud-competitions", "aliyun-tianchi", "modelscope-events", "openlet",
                "meituan-embodied-challenge", "nvidia-gtc", "bilibili-ai-creation-s2"}

def parse_timestamp(value):
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None

def interval_minutes(source, normal_minutes=360, deadline_days=None):
    if deadline_days is not None:
        if deadline_days <= 3:
            return min(30, normal_minutes)
        if deadline_days <= 7:
            return min(60, normal_minutes)
        if deadline_days <= 14:
            return min(120, normal_minutes)
    if source.id.startswith(PRIORITY_PREFIXES) or source.id in PRIORITY_IDS or source.kind == "social":
        return min(180, normal_minutes)
    return normal_minutes


def deadline_priority_sources(store, now=None, horizon_days=14):
    """Only followed, not-yet-applied opportunities with verified calendar dates raise crawl priority."""
    from datetime import date
    now = now or datetime.now(timezone(timedelta(hours=8)))
    today = now.astimezone(timezone(timedelta(hours=8))).date()
    priorities = {}
    with store.connect() as conn:
        followed = conn.execute("""SELECT o.id,o.source_id FROM radar_follows f
            JOIN opportunities o ON o.id=f.opportunity_id
            WHERE o.application_status='not_applied' AND o.review_status!='rejected'""").fetchall()
        for row in followed:
            opportunity = store.get_opportunity(row["id"])
            deadline = (opportunity or {}).get("calendar_dates", {}).get("deadline")
            if not deadline:
                continue
            try:
                remaining = (date.fromisoformat(deadline) - today).days
            except ValueError:
                continue
            if not 0 <= remaining <= horizon_days:
                continue
            source_rows = conn.execute("SELECT source_id FROM opportunity_sources WHERE opportunity_id=?", (row["id"],)).fetchall()
            source_ids = {item["source_id"] for item in source_rows} or {row["source_id"]}
            for source_id in source_ids:
                priorities[source_id] = min(remaining, priorities.get(source_id, remaining))
    return priorities


def source_schedule(sources, attempts, now=None, normal_minutes=360, deadline_priorities=None):
    now = now or datetime.now(timezone.utc)
    deadline_priorities = deadline_priorities or {}
    history = {}
    for row in attempts:
        history.setdefault(row["source_id"], []).append(row)
    result = []
    for source in sources:
        if not source.enabled:
            continue
        recent = sorted(history.get(source.id, []), key=lambda row: (row["finished_at"], row.get("id", 0)), reverse=True)
        deadline_days = deadline_priorities.get(source.id)
        period = interval_minutes(source, normal_minutes, deadline_days)
        streak = 0
        for row in recent:
            if row["status"] not in {"failed", "blocked_or_failed"}:
                break
            streak += 1
        latest = recent[0] if recent else {}
        anchor = parse_timestamp(latest.get("finished_at"))
        # Back off independently. Never hammer social platforms after a block.
        wait = min(1440, max(period, 180) * 2 ** min(streak, 3)) if streak else period
        due = anchor + timedelta(minutes=wait) if anchor else now
        overdue = max(0, int((now - due).total_seconds() // 60))
        result.append({"source_id": source.id, "interval_minutes": period,
                       "consecutive_failures": streak, "next_run_at": due.isoformat(),
                       "due": due <= now, "overdue_minutes": overdue,
                       "reason": "deadline_urgent" if deadline_days is not None else "priority" if period < normal_minutes else "regular",
                       "deadline_days_remaining": deadline_days,
                       "status": latest.get("status", "never")})
    return sorted(result, key=lambda item: (item["next_run_at"], item["source_id"]))

def load_schedule(store, sources, now=None, normal_minutes=360):
    priorities = deadline_priority_sources(store, now)
    with store.connect() as conn:
        rows = conn.execute("""SELECT id,source_id,status,finished_at FROM (
            SELECT id,source_id,status,finished_at,
            ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY finished_at DESC,id DESC) AS seq
            FROM source_scan_attempts) WHERE seq<=8""").fetchall()
    return source_schedule(sources, [dict(row) for row in rows], now, normal_minutes, priorities)
