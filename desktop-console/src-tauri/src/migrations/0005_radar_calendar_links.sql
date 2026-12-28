ALTER TABLE events ADD COLUMN radar_opportunity_id TEXT;
ALTER TABLE events ADD COLUMN radar_event_kind TEXT;
ALTER TABLE events ADD COLUMN delivery_format TEXT NOT NULL DEFAULT 'unknown';
ALTER TABLE events ADD COLUMN application_status TEXT NOT NULL DEFAULT 'not_applied';

CREATE TABLE IF NOT EXISTS radar_opportunities (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  organizer TEXT NOT NULL DEFAULT '',
  geography TEXT NOT NULL DEFAULT '',
  delivery_format TEXT NOT NULL DEFAULT 'unknown',
  start_date TEXT,
  deadline TEXT,
  result_date TEXT,
  eligibility TEXT NOT NULL DEFAULT '',
  benefits TEXT NOT NULL DEFAULT '',
  confidence TEXT NOT NULL DEFAULT 'medium',
  review_status TEXT NOT NULL DEFAULT 'pending',
  application_status TEXT NOT NULL DEFAULT 'not_applied',
  evidence_url TEXT NOT NULL DEFAULT '',
  source_name TEXT NOT NULL DEFAULT '',
  source_trust_level TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_radar_opportunities_status
  ON radar_opportunities(application_status, deadline, result_date);
CREATE INDEX IF NOT EXISTS idx_events_radar_opportunity
  ON events(radar_opportunity_id, radar_event_kind);

-- Old competition seeds contained full event schedules. Keep only application deadlines
-- in the active calendar; the detailed schedule remains in the event content/history.
UPDATE events
SET deleted_at=COALESCE(deleted_at,strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
WHERE project_name='赛事计划'
  AND NOT (
    anchor_type LIKE '报名%'
    OR anchor_type LIKE '预报名%'
    OR anchor_type LIKE '参会报名%'
    OR anchor_type LIKE '组队截止%'
  );

-- The user explicitly confirmed these applications were unsuccessful.
UPDATE events
SET application_status='rejected',
    deleted_at=COALESCE(deleted_at,strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
WHERE project_name='赛事计划'
  AND (title LIKE '%深圳科创学院极客营%' OR title LIKE '%BCC%');
