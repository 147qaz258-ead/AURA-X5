CREATE TABLE IF NOT EXISTS source_records (
  id TEXT PRIMARY KEY,
  source_type TEXT NOT NULL,
  provider TEXT NOT NULL,
  external_id TEXT NOT NULL,
  source_url TEXT NOT NULL,
  title TEXT NOT NULL,
  parser_version TEXT NOT NULL,
  first_captured_at TEXT NOT NULL,
  last_captured_at TEXT NOT NULL,
  capture_generation TEXT NOT NULL,
  capture_status TEXT NOT NULL CHECK (capture_status IN ('partial','complete')),
  content_hash TEXT NOT NULL DEFAULT '',
  item_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(provider, external_id)
);

CREATE INDEX IF NOT EXISTS idx_source_records_recent
  ON source_records(last_captured_at DESC);

CREATE INDEX IF NOT EXISTS idx_source_records_provider
  ON source_records(provider, capture_status, last_captured_at DESC);

CREATE TABLE IF NOT EXISTS source_record_items (
  id TEXT PRIMARY KEY,
  source_record_id TEXT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
  external_item_id TEXT NOT NULL,
  item_type TEXT NOT NULL,
  role TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  content TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  source_timestamp TEXT,
  captured_at TEXT NOT NULL,
  generation TEXT NOT NULL,
  UNIQUE(source_record_id, external_item_id)
);

CREATE INDEX IF NOT EXISTS idx_source_record_items_order
  ON source_record_items(source_record_id, ordinal);

CREATE TABLE IF NOT EXISTS source_evidence (
  id TEXT PRIMARY KEY,
  source_record_id TEXT NOT NULL REFERENCES source_records(id) ON DELETE CASCADE,
  source_item_id TEXT NOT NULL REFERENCES source_record_items(id) ON DELETE CASCADE,
  evidence_type TEXT NOT NULL,
  locator TEXT NOT NULL,
  snippet TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(source_record_id, locator)
);

CREATE INDEX IF NOT EXISTS idx_source_evidence_record
  ON source_evidence(source_record_id);

CREATE VIRTUAL TABLE IF NOT EXISTS source_records_fts USING fts5(
  record_id UNINDEXED,
  title,
  provider,
  content,
  tokenize='unicode61'
);
