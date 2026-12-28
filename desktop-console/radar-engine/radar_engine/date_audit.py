"""Read-only date audit before any historical data migration."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from .extractor import parse_explicit_deadline, parse_submission_deadline


def audit_date_types(path: str | Path) -> dict:
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("""SELECT id,title,deadline,deadline_overridden,
            application_status FROM opportunities""").fetchall()
        evidence = connection.execute("""SELECT o.id AS opportunity_id,
            d.title,d.snippet,d.body_text,d.canonical_url
            FROM opportunities o JOIN discoveries d ON d.id=o.discovery_id
            UNION
            SELECT os.opportunity_id,d.title,d.snippet,d.body_text,d.canonical_url
            FROM opportunity_sources os JOIN discoveries d ON d.id=os.discovery_id""").fetchall()
    sources = {}
    for row in evidence:
        sources.setdefault(row["opportunity_id"], []).append(row)
    items = []
    for row in rows:
        registration, submission = set(), set()
        urls = []
        for document in sources.get(row["id"], []):
            body = " ".join(document[key] or "" for key in ("title", "snippet", "body_text"))
            reg, sub = parse_explicit_deadline(body), parse_submission_deadline(body)
            if reg:
                registration.add(reg)
            if sub:
                submission.add(sub)
                urls.append(document["canonical_url"])
        old = row["deadline"]
        if not old or row["deadline_overridden"]:
            continue
        if old in registration:
            continue
        reason = "possible_submission_misclassification" if old in submission else "registration_evidence_not_found"
        items.append({"id": row["id"], "title": row["title"], "stored_registration_deadline": old,
                      "registration_candidates": sorted(registration), "submission_candidates": sorted(submission),
                      "application_status": row["application_status"], "reason": reason,
                      "submission_source_urls": sorted(set(urls))})
    return {"opportunities_checked": len(rows),
            "manual_deadlines_protected": sum(bool(row["deadline_overridden"]) for row in rows),
            "possible_submission_misclassification": sum(item["reason"] == "possible_submission_misclassification" for item in items),
            "registration_evidence_not_found": sum(item["reason"] == "registration_evidence_not_found" for item in items),
            "items": items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    report = audit_date_types(args.database)
    if args.summary:
        report.pop("items")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
