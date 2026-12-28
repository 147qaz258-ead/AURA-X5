-- Store event instants independently from their local calendar presentation.
-- Legacy rows intentionally remain NULL: their original timezone/offset was not persisted.
ALTER TABLE events ADD COLUMN start_at_utc TEXT;
ALTER TABLE events ADD COLUMN end_at_utc TEXT;
CREATE INDEX idx_events_utc_range ON events(start_at_utc, end_at_utc) WHERE start_at_utc IS NOT NULL;
