"""Evaluate stored opportunities against an independently sourced, frozen event manifest."""
from __future__ import annotations
import argparse
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from .identity import normalize_identity_text
from .config import ROOT

def normalize_url(value):
    try:
        p=urlsplit(value or "")
        return ((p.hostname or "").removeprefix("www."),p.path.rstrip("/"),p.query)
    except ValueError:
        return ("","","")

def evaluate(database, manifest=None, now=None):
    now=now or datetime.now(timezone(timedelta(hours=8))).date()
    payload=json.loads(Path(manifest or ROOT/"config"/"benchmark_v3.json").read_text(encoding="utf-8"))
    conn=sqlite3.connect(Path(database).resolve().as_uri()+"?mode=ro",uri=True)
    conn.row_factory=sqlite3.Row
    try:
        rows=[dict(r) for r in conn.execute("""SELECT o.*,s.trust_level FROM opportunities o JOIN sources s ON s.id=o.source_id""")]
        links={}
        for r in conn.execute("SELECT opportunity_id,canonical_url,first_seen_at FROM opportunity_sources"):
            links.setdefault(r["opportunity_id"],[]).append(dict(r))
        evidence={}
        for r in conn.execute("SELECT opportunity_id,field,value FROM opportunity_field_evidence"):
            evidence.setdefault(r["opportunity_id"],set()).add((r["field"],r["value"]))
    finally:
        conn.close()
    results=[]
    for event in payload["events"]:
        names={normalize_identity_text(x) for x in [event["title"],*event.get("aliases",[])]}
        matches=[]
        for row in rows:
            if row["review_status"]=="rejected":
                continue
            candidate_names={normalize_identity_text(row["title"]),normalize_identity_text(row.get("source_title",""))}
            exact_name=bool(names & candidate_names)
            candidate_urls={normalize_url(row["canonical_url"]),normalize_url(row.get("evidence_url"))}
            candidate_urls.update(normalize_url(link["canonical_url"]) for link in links.get(row["id"],[]))
            # Never match a generic directory solely by URL: require a title as well.
            url_match=normalize_url(event["url"]) in candidate_urls
            if exact_name or (url_match and any(len(n)>=8 and (n in c or c in n) for n in names for c in candidate_names if len(c)>=8)):
                matches.append(row)
        first=min((r["created_at"] for r in matches if r.get("created_at")),default=None)
        if first:
            try:
                stamp=datetime.fromisoformat(first.replace("Z","+00:00"))
                if stamp.tzinfo is None:
                    stamp=stamp.replace(tzinfo=timezone.utc)
                first_day=stamp.astimezone(timezone(timedelta(hours=8))).date().isoformat()
            except ValueError:
                first_day=None
        else:
            first_day=None
        deadline=event.get("registration_deadline")
        found=bool(matches)
        dates=sorted({r["deadline"] for r in matches if r.get("deadline")})
        sub_dates=sorted({r.get("submission_deadline") for r in matches if r.get("submission_deadline")})
        timely=(first_day<=deadline) if first_day and deadline else None
        # Date-precision only: same day is counted, but time-of-day punctuality remains unknown.
        checked=bool(deadline and any(r.get("deadline")==deadline and (("deadline",deadline) in evidence.get(r["id"],set()) or r.get("deadline_overridden")) for r in matches))
        results.append({**event,"found":found,"first_seen":first_day,"timely_by_day":timely,
                        "stored_registration_dates":dates,"stored_submission_dates":sub_dates,
                        "registration_evidence_matches":checked if deadline else None,
                        "matched_ids":[r["id"] for r in matches],"raw_duplicate_count":max(0,len(matches)-1)})
    def ratio(num,den):
        return round(100*num/den,1) if den else None
    due=[r for r in results if r.get("registration_deadline") and r["registration_deadline"]<=now.isoformat()]
    found=sum(r["found"] for r in results)
    eligible=[r for r in results if r.get("registration_deadline")]
    matched_registration=[r for r in eligible if r["found"]]
    return {"verified_at":payload.get("verified_at"),"sample_size":len(results),"found":found,
            "missed":len(results)-found,"recall_percent":ratio(found,len(results)),
            "closed_registration_sample":len(due),"timely_by_day":sum(r["timely_by_day"] is True for r in due),
            "timely_percent":ratio(sum(r["timely_by_day"] is True for r in due),len(due)),
            "registration_evidence_match_percent":ratio(sum(r["registration_evidence_matches"] is True for r in matched_registration),len(matched_registration)),
            "matched_raw_duplicates":sum(r["raw_duplicate_count"] for r in results),
            "false_positive_rate":None,"note":"独立小样本，不代表全国真实覆盖；误报率需要单独人工抽样，不能用缺失基准匹配代替。",
            "events":results}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("database")
    p.add_argument("--manifest")
    args=p.parse_args()
    print(json.dumps(evaluate(args.database,args.manifest),ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
