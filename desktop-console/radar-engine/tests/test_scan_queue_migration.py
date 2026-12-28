import sqlite3

from radar_engine.storage import RadarStore


def test_v5_scan_document_queue_migration_backs_up_existing_v4_database(tmp_path):
    database = tmp_path / "radar.sqlite3"
    store = RadarStore(database)
    with store.connect() as connection:
        connection.execute("DROP TABLE scan_document_queue")
        connection.execute("PRAGMA user_version=4")

    migrated = RadarStore(database)
    with migrated.connect() as connection:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        assert "scan_document_queue" in tables
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 6
        assert connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

    backups = list(tmp_path.glob("radar.sqlite3.before-v3-*.bak"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        old_tables = {row[0] for row in backup.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        assert "scan_document_queue" not in old_tables
        assert backup.execute("PRAGMA user_version").fetchone()[0] == 4
