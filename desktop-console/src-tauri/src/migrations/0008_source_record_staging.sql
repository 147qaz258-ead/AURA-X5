CREATE TABLE IF NOT EXISTS source_record_staging_items (
  id TEXT PRIMARY KEY,
  source_record_id TEXT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
  generation TEXT NOT NULL,
  external_item_id TEXT NOT NULL,
  item_type TEXT NOT NULL,
  role TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  content TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  source_timestamp TEXT,
  captured_at TEXT NOT NULL,
  UNIQUE(source_record_id, generation, external_item_id)
);

CREATE INDEX IF NOT EXISTS idx_source_record_staging_generation
  ON source_record_staging_items(source_record_id, generation, ordinal);
