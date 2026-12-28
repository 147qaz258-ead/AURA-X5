"""One-time recovery of the split radar databases, using consistent SQLite snapshots."""
import sqlite3
import sys
from pathlib import Path

source, target, backup = map(Path, sys.argv[1:])
backup.mkdir(parents=True, exist_ok=True)

def snapshot(src: Path, dst: Path) -> None:
    with sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True) as inp:
        with sqlite3.connect(dst) as out:
            inp.backup(out)

def check(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise RuntimeError("Database integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Database foreign key check failed")

snapshot(source, backup / "project-radar.sqlite3")
snapshot(target, backup / "user-radar.sqlite3")
merged = backup / "merged-radar.sqlite3"
snapshot(backup / "project-radar.sqlite3", merged)
with sqlite3.connect(merged) as db:
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("ATTACH DATABASE ? AS old", (str(backup / "user-radar.sqlite3"),))
    tables = [row[0] for row in db.execute("SELECT name FROM old.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        keys = [row[1] for row in sorted(db.execute(f'PRAGMA old.table_info("{table}")'), key=lambda x: x[5]) if row[5]]
        if not keys:
            raise RuntimeError(f"No primary key: {table}")
        condition = " AND ".join(f'a."{key}"=b."{key}"' for key in keys)
        missing = db.execute(f'SELECT count(*) FROM old."{table}" b WHERE NOT EXISTS(SELECT 1 FROM main."{table}" a WHERE {condition})').fetchone()[0]
        if missing and table != "opportunity_field_evidence":
            raise RuntimeError(f"Unreconciled {table}: {missing}")
    fields = ("review_status", "review_note", "application_status", "deadline_overridden", "result_date_overridden", "registration_start_overridden")
    differences = " OR ".join(f"a.{field} IS NOT b.{field}" for field in fields)
    differences += " OR " + " OR ".join(f"(b.{field}_overridden=1 AND a.{field} IS NOT b.{field})" for field in ("deadline", "result_date", "registration_start"))
    if db.execute(f"SELECT 1 FROM main.opportunities a JOIN old.opportunities b ON a.id=b.id WHERE {differences} LIMIT 1").fetchone():
        raise RuntimeError("Manual opportunity state differs; refusing automatic merge")
    for table in ("radar_follows", "edition_watch_state", "edition_watch_hits", "radar_notification_history"):
        columns = ",".join(f'"{row[1]}"' for row in db.execute(f'PRAGMA old.table_info("{table}")'))
        if db.execute(f'SELECT 1 FROM (SELECT {columns} FROM old."{table}" EXCEPT SELECT {columns} FROM main."{table}") LIMIT 1').fetchone():
            raise RuntimeError(f"User state differs in {table}")
    columns = ",".join(f'"{row[1]}"' for row in db.execute("PRAGMA old.table_info(opportunity_field_evidence)"))
    inserted = db.execute(f"INSERT OR IGNORE INTO main.opportunity_field_evidence ({columns}) SELECT {columns} FROM old.opportunity_field_evidence").rowcount
    check(db)
    print("Recovered field evidence:", inserted)
    print("Merged opportunities:", db.execute("SELECT count(*) FROM opportunities").fetchone()[0])
    print("Merged discoveries:", db.execute("SELECT count(*) FROM discoveries").fetchone()[0])
print("Both originals preserved in", backup)
