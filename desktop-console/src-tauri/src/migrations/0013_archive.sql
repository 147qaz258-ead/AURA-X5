CREATE TABLE source_accounts (
  id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO source_accounts(id) VALUES('legacy');

-- Rebuild the composite uniqueness constraint without changing evidence IDs.
CREATE TABLE scoped_records (
  id TEXT PRIMARY KEY, source_type TEXT NOT NULL, provider TEXT NOT NULL,
  external_id TEXT NOT NULL, source_url TEXT NOT NULL, title TEXT NOT NULL,
  parser_version TEXT NOT NULL, first_captured_at TEXT NOT NULL, last_captured_at TEXT NOT NULL,
  capture_generation TEXT NOT NULL, capture_status TEXT NOT NULL CHECK(capture_status IN ('partial','complete')),
  content_hash TEXT NOT NULL DEFAULT '', item_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  account_id TEXT NOT NULL DEFAULT 'legacy' REFERENCES source_accounts(id),
  UNIQUE(provider,account_id,external_id)
);
INSERT INTO scoped_records SELECT *, 'legacy' FROM source_records;
UPDATE scoped_records SET capture_status='partial';
DROP TABLE source_records;
ALTER TABLE scoped_records RENAME TO source_records;
CREATE INDEX idx_source_records_recent ON source_records(last_captured_at DESC);
CREATE INDEX idx_source_records_provider ON source_records(provider,capture_status,last_captured_at DESC);

ALTER TABLE source_record_staging_items ADD COLUMN metadata TEXT NOT NULL DEFAULT '{}';
CREATE TABLE source_message_edges (
  item_id TEXT PRIMARY KEY REFERENCES source_record_items(id) ON DELETE CASCADE,
  parent_external TEXT, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE source_message_versions (
  item_id TEXT REFERENCES source_record_items(id) ON DELETE CASCADE,
  content_hash TEXT NOT NULL, content TEXT NOT NULL, captured_at TEXT NOT NULL,
  PRIMARY KEY(item_id,content_hash)
);
CREATE TABLE source_coverage (
  record_id TEXT PRIMARY KEY REFERENCES source_records(id) ON DELETE CASCADE,
  body TEXT NOT NULL, branches TEXT NOT NULL, images TEXT NOT NULL, files TEXT NOT NULL
);
CREATE TABLE source_assets (
  hash TEXT PRIMARY KEY, bytes INTEGER NOT NULL, chunks INTEGER NOT NULL
);
CREATE TABLE source_message_assets (
  id TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES source_record_items(id) ON DELETE CASCADE,
  asset_key TEXT NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL, kind TEXT NOT NULL,
  hash TEXT REFERENCES source_assets(hash), reason TEXT, UNIQUE(item_id,asset_key)
);
CREATE INDEX idx_asset_hash ON source_message_assets(hash);
CREATE TABLE source_sync_jobs (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, account_id TEXT NOT NULL REFERENCES source_accounts(id),
  state TEXT NOT NULL, directory TEXT NOT NULL DEFAULT 'unknown', reason TEXT,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE source_conversation_index (
  job_id TEXT NOT NULL REFERENCES source_sync_jobs(id) ON DELETE CASCADE,
  external_id TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, state TEXT NOT NULL,
  reason TEXT, PRIMARY KEY(job_id,external_id)
);
