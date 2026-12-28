from datetime import date, datetime, timedelta, timezone

from .storage import utc_now

BEIJING = timezone(timedelta(hours=8))
THRESHOLDS = (1, 3, 7, 14)


def follow_opportunities(store, ids: list[str]) -> int:
    stamp = utc_now()
    with store.connect() as connection:
        added = 0
        for item in set(ids):
            cursor = connection.execute(
                'INSERT OR IGNORE INTO radar_follows(opportunity_id, followed_at) SELECT id, ? FROM opportunities WHERE id=?',
                (stamp, item),
            )
            added += max(0, cursor.rowcount)
            connection.execute(
                'INSERT OR IGNORE INTO edition_watch_state(opportunity_id,next_check_at) SELECT id, ? FROM opportunities WHERE id=?',
                (stamp, item),
            )
        return added


def pending_notifications(store, today: date | None = None) -> list[dict]:
    reminders = active_reminders(store, today)
    with store.connect() as connection:
        seen = {row[0] for row in connection.execute("SELECT notification_key FROM radar_notification_history")}
    return [item for item in reminders if item["notification_key"] not in seen]


def acknowledge_notifications(store, keys: list[str]) -> int:
    stamp = utc_now()
    with store.connect() as connection:
        before = connection.total_changes
        for key in set(keys):
            parts = key.split("|")
            if len(parts) != 3:
                continue
            opportunity_id, deadline, threshold = parts
            if not threshold.isdigit() or int(threshold) not in THRESHOLDS:
                continue
            connection.execute("""INSERT OR IGNORE INTO radar_notification_history
                (notification_key,opportunity_id,deadline,threshold,notified_at)
                SELECT ?,id,?,?,? FROM opportunities WHERE id=?""",
                (key,deadline,int(threshold),stamp,opportunity_id))
        return connection.total_changes - before


def edition_watch_snapshot(store, limit: int = 20) -> dict:
    with store.connect() as connection:
        states = connection.execute("""SELECT w.*,o.title AS followed_title,o.organizer
            FROM edition_watch_state w JOIN radar_follows f ON f.opportunity_id=w.opportunity_id
            JOIN opportunities o ON o.id=w.opportunity_id
            ORDER BY COALESCE(w.last_checked_at,'') DESC,w.next_check_at LIMIT ?""",
            (max(1,min(limit,100)),)).fetchall()
        hits = connection.execute("""SELECT h.*,o.title AS followed_title
            FROM edition_watch_hits h JOIN radar_follows f ON f.opportunity_id=h.opportunity_id
            JOIN opportunities o ON o.id=h.opportunity_id
            ORDER BY h.detected_at DESC LIMIT ?""",(max(1,min(limit,100)),)).fetchall()
    return {"watches":[dict(row) for row in states],"hits":[dict(row) for row in hits]}


def active_reminders(store, today: date | None = None) -> list[dict]:
    today = today or datetime.now(BEIJING).date()
    with store.connect() as connection:
        ids = [row[0] for row in connection.execute('SELECT opportunity_id FROM radar_follows')]
    result = {}
    for item in ids:
        opportunity = store.get_opportunity(item)
        if not opportunity or opportunity.get('application_status') != 'not_applied' or opportunity.get('review_status') == 'rejected':
            continue
        deadline = (opportunity.get('calendar_dates') or {}).get('deadline')
        if not deadline:
            continue
        try:
            remaining = (date.fromisoformat(deadline) - today).days
        except ValueError:
            continue
        threshold = next((n for n in THRESHOLDS if 0 <= remaining <= n), None)
        if threshold is None:
            continue
        key = opportunity.get('identity_key') or opportunity['id']
        result[key] = {'opportunity_id': opportunity['id'], 'title': opportunity['title'], 'deadline': deadline, 'days_remaining': remaining, 'threshold': threshold,
                       'notification_key': f"{opportunity['id']}|{deadline}|{threshold}"}
    return sorted(result.values(), key=lambda item: (item['days_remaining'], item['title']))
