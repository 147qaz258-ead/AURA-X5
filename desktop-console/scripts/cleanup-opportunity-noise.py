from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "radar-engine"))

from radar_engine.storage import RadarStore  # noqa: E402


TARGET_DOMAINS = {"机器人与具身智能", "AI与智能体", "硬件与智能制造"}
COMMERCIAL_CATEGORIES = {"industry_challenge", "incubation", "demo_day", "expo", "forum", "media_call", "internship"}


def _keep_for_recurrence(item: dict[str, Any]) -> bool:
    score = int(item.get("value_score") or 0)
    country = str(item.get("event_country") or "")
    domains = set(item.get("domain_matches") or [])
    trust = str(item.get("source_trust_level") or "")
    category = str(item.get("category") or "")
    if score >= 45:
        return True
    if country == "cn" and score >= 35 and domains.intersection(TARGET_DOMAINS):
        return True
    if country in {"cn", ""} and score >= 35 and domains.intersection(TARGET_DOMAINS) and trust in {"official", "association"}:
        return True
    if country in {"cn", ""} and score >= 35 and category in COMMERCIAL_CATEGORIES and trust in {"official", "association"}:
        return True
    if int(item.get("source_count") or 1) > 1:
        return True
    if item.get("is_followed") is True:
        return True
    if item.get("application_status") != "not_applied":
        return True
    if item.get("review_status") == "accepted":
        return True
    return False


def _ids_for_group(item: dict[str, Any]) -> list[str]:
    ids = [str(item["id"])]
    related = item.get("related_opportunity_ids")
    if isinstance(related, list):
        ids.extend(str(value) for value in related if value)
    return list(dict.fromkeys(ids))


def _tracked_or_shared(connection: sqlite3.Connection, ids: list[str]) -> bool:
    if not ids:
        return True
    marks = ",".join("?" for _ in ids)
    rows = connection.execute(
        f"""SELECT id,application_status,review_status,registration_start_overridden,
                   deadline_overridden,result_date_overridden
            FROM opportunities WHERE id IN ({marks})""",
        ids,
    ).fetchall()
    if len(rows) != len(ids):
        return True
    if connection.execute(f"SELECT 1 FROM radar_follows WHERE opportunity_id IN ({marks}) LIMIT 1", ids).fetchone():
        return True
    if connection.execute(f"SELECT 1 FROM edition_watch_state WHERE opportunity_id IN ({marks}) LIMIT 1", ids).fetchone():
        return True
    for row in rows:
        if row["application_status"] != "not_applied" or row["review_status"] == "accepted":
            return True
        if row["registration_start_overridden"] or row["deadline_overridden"] or row["result_date_overridden"]:
            return True
    shared = connection.execute(
        f"""SELECT opportunity_id FROM opportunity_sources WHERE opportunity_id IN ({marks})
            GROUP BY opportunity_id HAVING COUNT(DISTINCT source_id)>1 LIMIT 1""",
        ids,
    ).fetchone()
    return shared is not None


def build_plan(database: Path) -> dict[str, Any]:
    store = RadarStore(database)
    rows = store.list_opportunities(limit=5000, include_history=True)
    historical = [item for item in rows if item.get("visibility_status") == "historical"]
    delete_groups: list[list[str]] = []
    kept = 0
    with store.connect() as connection:
        for item in historical:
            if _keep_for_recurrence(item):
                kept += 1
                continue
            ids = _ids_for_group(item)
            if _tracked_or_shared(connection, ids):
                kept += 1
                continue
            delete_groups.append(ids)
    delete_ids = list(dict.fromkeys(value for group in delete_groups for value in group))
    return {
        "historical_groups": len(historical),
        "kept_groups": kept,
        "delete_groups": len(delete_groups),
        "delete_opportunity_rows": len(delete_ids),
        "delete_ids": delete_ids,
        "groups": delete_groups,
    }


def execute_cleanup(database: Path, plan: dict[str, Any]) -> dict[str, int]:
    ids = plan["delete_ids"]
    if not ids:
        return {"opportunities_deleted": 0, "discoveries_deleted": 0, "snapshots_deleted": 0}
    marks = ",".join("?" for _ in ids)
    with RadarStore(database).connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        discovery_ids = [
            row["discovery_id"]
            for row in connection.execute(
                f"SELECT discovery_id FROM opportunities WHERE id IN ({marks}) AND discovery_id IS NOT NULL",
                ids,
            ).fetchall()
        ]
        discovery_ids = list(dict.fromkeys(discovery_ids))
        discovery_marks = ",".join("?" for _ in discovery_ids) if discovery_ids else ""
        connection.execute(f"DELETE FROM opportunity_field_evidence WHERE opportunity_id IN ({marks})", ids)
        connection.execute(f"DELETE FROM edition_watch_hits WHERE opportunity_id IN ({marks})", ids)
        connection.execute(f"DELETE FROM opportunity_sources WHERE opportunity_id IN ({marks})", ids)
        connection.execute(f"DELETE FROM opportunities WHERE id IN ({marks})", ids)

        snapshots_deleted = 0
        discoveries_deleted = 0
        if discovery_ids:
            orphaned = []
            for row in connection.execute(
                f"SELECT id,metadata_json FROM discoveries WHERE id IN ({discovery_marks})",
                discovery_ids,
            ).fetchall():
                try:
                    metadata = json.loads(row["metadata_json"] or "{}")
                except (TypeError, json.JSONDecodeError):
                    metadata = {}
                if metadata.get("catalog_candidate") is True:
                    continue
                if connection.execute("SELECT 1 FROM opportunities WHERE discovery_id=? LIMIT 1", (row["id"],)).fetchone():
                    continue
                if connection.execute("SELECT 1 FROM opportunity_sources WHERE discovery_id=? LIMIT 1", (row["id"],)).fetchone():
                    continue
                if connection.execute("SELECT 1 FROM source_candidate_evidence WHERE discovery_id=? LIMIT 1", (row["id"],)).fetchone():
                    continue
                if connection.execute("SELECT 1 FROM edition_watch_hits WHERE discovery_id=? LIMIT 1", (row["id"],)).fetchone():
                    continue
                orphaned.append(row["id"])
            if orphaned:
                orphan_marks = ",".join("?" for _ in orphaned)
                snapshots_deleted = connection.execute(
                    f"DELETE FROM discovery_snapshots WHERE discovery_id IN ({orphan_marks})",
                    orphaned,
                ).rowcount
                discoveries_deleted = connection.execute(
                    f"DELETE FROM discoveries WHERE id IN ({orphan_marks})",
                    orphaned,
                ).rowcount
        connection.commit()
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
        fk_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok" or fk_errors:
            raise RuntimeError(f"Database integrity check failed: {integrity}; foreign key errors={len(fk_errors)}")
    return {
        "opportunities_deleted": len(ids),
        "discoveries_deleted": discoveries_deleted,
        "snapshots_deleted": snapshots_deleted,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Remove expired low-value opportunity noise while preserving followed and recurring high-value events.")
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    database = args.database.resolve()
    if not database.is_file():
        raise FileNotFoundError(database)

    backup_path = args.backup.resolve() if args.backup else None
    if args.execute:
        if backup_path is None:
            raise ValueError("--backup is required with --execute")
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        if backup_path.exists():
            raise FileExistsError(backup_path)
        with sqlite3.connect(database) as source, sqlite3.connect(backup_path) as backup:
            source.backup(backup)
        with sqlite3.connect(backup_path) as backup:
            if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise RuntimeError("Pre-cleanup backup failed integrity check")

    plan = build_plan(database)
    report = {
        "database": str(database),
        "mode": "execute" if args.execute else "dry-run",
        "backup": str(backup_path) if backup_path else None,
        "historical_groups": plan["historical_groups"],
        "kept_groups": plan["kept_groups"],
        "delete_groups": plan["delete_groups"],
        "delete_opportunity_rows": plan["delete_opportunity_rows"],
    }
    if args.execute:
        report.update(execute_cleanup(database, plan))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
