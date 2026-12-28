"""Calendar date verification: unknown and conflicting fields remain visible, not actionable."""
FIELDS=("registration_start","deadline","result_date","submission_deadline")

def attach_date_verification(value, field_rows):
    rows=[dict(row) for row in field_rows]
    states={}
    safe={}
    for field in FIELDS:
        current=value.get(field)
        candidates=[r for r in rows if r.get("field")==field and r.get("quote") and r.get("url")]
        values={r.get("value") for r in candidates}
        authority={r.get("value") for r in candidates if r.get("trust_level") in {"official","association"}}
        if not current:
            state="unknown"
        elif value.get(field+"_overridden"):
            state="manual"
        elif len(values)>1:
            state="conflict"
        elif current in authority:
            state="confirmed"
        else:
            state="unverified"
        states[field]=state
        if field!="submission_deadline":
            safe[field]=current if state in {"manual","confirmed"} else None
    value["date_verification"]=states
    value["calendar_dates"]=safe
    return value
