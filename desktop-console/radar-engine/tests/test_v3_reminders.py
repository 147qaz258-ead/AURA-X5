from datetime import date
from contextlib import contextmanager
import sqlite3

from radar_engine.reminders import (
    active_reminders, follow_opportunities, pending_notifications, acknowledge_notifications,
)
from radar_engine.storage import RadarStore


def test_reminders_verified_dates_and_thresholds(tmp_path):
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE opportunities(id TEXT PRIMARY KEY);
        CREATE TABLE radar_follows(opportunity_id TEXT PRIMARY KEY, followed_at TEXT);
        CREATE TABLE edition_watch_state(opportunity_id TEXT PRIMARY KEY,next_check_at TEXT);
        CREATE TABLE radar_notification_history(notification_key TEXT PRIMARY KEY);
        INSERT INTO opportunities VALUES ("one"),("two");
    """)
    class Store:
        @contextmanager
        def connect(self):
            yield connection
        def get_opportunity(self, item):
            return {
                "id": item, "title": item, "identity_key": item,
                "application_status": "not_applied",
                "calendar_dates": {"deadline": "2026-12-15"} if item == "one" else {},
            }
    store = Store()
    assert follow_opportunities(store, ["one", "two", "one", "missing"]) == 2
    assert follow_opportunities(store, ["one"]) == 0
    assert active_reminders(store, date(2026, 11, 30)) == []
    for day, threshold in [(1,14),(8,7),(12,3),(14,1),(15,1)]:
        rows = active_reminders(store, date(2026,12,day))
        assert len(rows) == 1 and rows[0]["threshold"] == threshold
    assert active_reminders(store, date(2026,12,16)) == []
    rows = active_reminders(store, date(2026,12,1))
    assert rows[0]["notification_key"] == "one|2026-12-15|14"
    assert pending_notifications(store, date(2026,12,1))


def test_notification_ack_is_idempotent_and_deadline_scoped(tmp_path):
    store = RadarStore(tmp_path / "notify.sqlite")
    with store.connect() as conn:
        conn.execute("INSERT INTO sources(id,name,url,kind,scope,region,trust_level,collection_method) VALUES('s','s','https://example.test','html','all','China','official','test')")
        conn.execute("INSERT INTO discoveries(id,source_id,canonical_url,title,snippet,body_text,fetched_at,content_hash) VALUES('d','s','https://example.test/e','e','','','','h')")
        conn.execute("""INSERT INTO opportunities(id,discovery_id,source_id,canonical_url,title,summary,category,organizer,geography,delivery_format,deadline,deadline_status,eligibility,benefits,confidence,tags_json,evidence_url,evidence_snippet,fingerprint,created_at,updated_at)
            VALUES('o','d','s','https://example.test/e','e','','competition','org','China','offline','2026-12-15','open','','','high','[]','https://example.test/e','','f','2026-01-01','2026-01-01')""")
    key = "o|2026-12-15|14"
    assert acknowledge_notifications(store, [key]) == 1
    assert acknowledge_notifications(store, [key]) == 0


def test_backup_before_schema_change(tmp_path):
    path = tmp_path / "radar.sqlite3"
    RadarStore(path)
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE radar_follows")
    RadarStore(path)
    backups = list(tmp_path.glob("*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='radar_follows'").fetchone()
    RadarStore(path)
    assert len(list(tmp_path.glob("*.bak"))) == 1


def test_backup_before_new_v3_entity_column_migration(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    RadarStore(path)
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE opportunities DROP COLUMN event_timezone")
    RadarStore(path)
    backups = list(tmp_path.glob("*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(path) as conn:
        assert "event_timezone" in {row[1] for row in conn.execute("PRAGMA table_info(opportunities)")}
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    with sqlite3.connect(backups[0]) as conn:
        assert "event_timezone" not in {row[1] for row in conn.execute("PRAGMA table_info(opportunities)")}
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
