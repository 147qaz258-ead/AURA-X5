ALTER TABLE radar_opportunities ADD COLUMN registration_start TEXT;

-- Keep one calendar row per opportunity. Preserve evidence and notes by moving
-- references to the row that best matches the current application state.
UPDATE evidence
SET event_id = (
    SELECT keep.id
    FROM events duplicate
    JOIN events keep ON keep.radar_opportunity_id = duplicate.radar_opportunity_id
    WHERE duplicate.id = evidence.event_id
    ORDER BY
      CASE
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id)='not_applied'
             AND keep.radar_event_kind='deadline' THEN 0
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id) IN ('applied_pending','accepted')
             AND keep.radar_event_kind='result_date' THEN 0
        ELSE 1
      END,
      CASE WHEN keep.deleted_at IS NULL THEN 0 ELSE 1 END,
      keep.created_at, keep.id
    LIMIT 1
)
WHERE event_id IN (
    SELECT duplicate.id
    FROM events duplicate
    WHERE duplicate.radar_opportunity_id IS NOT NULL
      AND duplicate.id <> (
        SELECT keep.id FROM events keep
        WHERE keep.radar_opportunity_id=duplicate.radar_opportunity_id
        ORDER BY
          CASE
            WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id)='not_applied'
                 AND keep.radar_event_kind='deadline' THEN 0
            WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id) IN ('applied_pending','accepted')
                 AND keep.radar_event_kind='result_date' THEN 0
            ELSE 1
          END,
          CASE WHEN keep.deleted_at IS NULL THEN 0 ELSE 1 END,
          keep.created_at, keep.id
        LIMIT 1
      )
);

UPDATE manual_notes
SET event_id = (
    SELECT keep.id
    FROM events duplicate
    JOIN events keep ON keep.radar_opportunity_id=duplicate.radar_opportunity_id
    WHERE duplicate.id=manual_notes.event_id
    ORDER BY
      CASE
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id)='not_applied'
             AND keep.radar_event_kind='deadline' THEN 0
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id) IN ('applied_pending','accepted')
             AND keep.radar_event_kind='result_date' THEN 0
        ELSE 1
      END,
      CASE WHEN keep.deleted_at IS NULL THEN 0 ELSE 1 END,
      keep.created_at, keep.id
    LIMIT 1
)
WHERE event_id IN (
    SELECT duplicate.id FROM events duplicate
    WHERE duplicate.radar_opportunity_id IS NOT NULL
      AND duplicate.id <> (
        SELECT keep.id FROM events keep
        WHERE keep.radar_opportunity_id=duplicate.radar_opportunity_id
        ORDER BY
          CASE
            WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id)='not_applied'
                 AND keep.radar_event_kind='deadline' THEN 0
            WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id) IN ('applied_pending','accepted')
                 AND keep.radar_event_kind='result_date' THEN 0
            ELSE 1
          END,
          CASE WHEN keep.deleted_at IS NULL THEN 0 ELSE 1 END,
          keep.created_at, keep.id
        LIMIT 1
      )
);

UPDATE events
SET deleted_at=COALESCE(deleted_at,'1970-01-01T00:00:00Z'),
    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
WHERE radar_opportunity_id IS NOT NULL
  AND id <> (
    SELECT keep.id FROM events keep
    WHERE keep.radar_opportunity_id=events.radar_opportunity_id
    ORDER BY
      CASE
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id)='not_applied'
             AND keep.radar_event_kind='deadline' THEN 0
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id) IN ('applied_pending','accepted')
             AND keep.radar_event_kind='result_date' THEN 0
        ELSE 1
      END,
      CASE WHEN keep.deleted_at IS NULL THEN 0 ELSE 1 END,
      keep.created_at, keep.id
    LIMIT 1
  );

UPDATE events
SET title=(SELECT r.title FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id),
    event_date=CASE
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='not_applied'
           AND (SELECT deadline FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now')
        THEN (SELECT deadline FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='not_applied'
           AND (SELECT registration_start FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now')
        THEN (SELECT registration_start FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id) IN ('applied_pending','accepted')
           AND (SELECT result_date FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id) IS NOT NULL
        THEN (SELECT result_date FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)
      ELSE event_date
    END,
    radar_event_kind=CASE
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='not_applied'
           AND (SELECT deadline FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now')
        THEN 'deadline'
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='not_applied'
           AND (SELECT registration_start FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now')
        THEN 'registration_start'
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id) IN ('applied_pending','accepted')
        THEN 'result_date'
      ELSE radar_event_kind
    END,
    summary=(SELECT COALESCE(r.organizer,'') || ' · ' || COALESCE(r.geography,'地点待核实') || ' · ' ||
      CASE r.delivery_format WHEN 'offline' THEN '线下' WHEN 'hybrid' THEN '线上 + 线下' WHEN 'online' THEN '线上' ELSE '形式待核实' END
      FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id),
    importance=CASE
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='not_applied'
           AND (SELECT deadline FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now') THEN 88
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='not_applied'
           AND (SELECT registration_start FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now') THEN 82
      ELSE 72 END,
    start_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ', event_date || ' 09:00:00', 'utc'),
    deleted_at=CASE
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='rejected' THEN COALESCE(deleted_at,'1970-01-01T00:00:00Z')
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)='not_applied'
           AND NOT (
             ((SELECT deadline FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id) IS NOT NULL
               AND (SELECT deadline FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now'))
             OR ((SELECT registration_start FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id) IS NOT NULL
               AND (SELECT registration_start FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id)>=date('now'))
           )
        THEN COALESCE(deleted_at,'1970-01-01T00:00:00Z')
      WHEN (SELECT application_status FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id) IN ('applied_pending','accepted')
           AND (SELECT result_date FROM radar_opportunities r WHERE r.id=events.radar_opportunity_id) IS NULL
        THEN COALESCE(deleted_at,'1970-01-01T00:00:00Z')
      ELSE NULL
    END,
    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
WHERE radar_opportunity_id IS NOT NULL
  AND id = (
    SELECT keep.id FROM events keep
    WHERE keep.radar_opportunity_id=events.radar_opportunity_id
    ORDER BY
      CASE
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id)='not_applied'
             AND keep.radar_event_kind='deadline' THEN 0
        WHEN (SELECT application_status FROM radar_opportunities WHERE id=keep.radar_opportunity_id) IN ('applied_pending','accepted')
             AND keep.radar_event_kind='result_date' THEN 0
        ELSE 1
      END,
      CASE WHEN keep.deleted_at IS NULL THEN 0 ELSE 1 END,
      keep.created_at, keep.id
    LIMIT 1
  );

UPDATE events
SET start_at_utc=strftime('%Y-%m-%dT%H:%M:%fZ', event_date || ' 09:00:00', 'utc')
WHERE radar_opportunity_id IS NOT NULL AND deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_events_one_active_radar_opportunity
ON events(radar_opportunity_id)
WHERE radar_opportunity_id IS NOT NULL AND deleted_at IS NULL;
