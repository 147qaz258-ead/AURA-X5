CREATE TABLE IF NOT EXISTS connectors (
  id TEXT PRIMARY KEY,
  connector_type TEXT NOT NULL CHECK (connector_type IN ('obsidian_vault','ai_official_export','browser_extension')),
  display_name TEXT NOT NULL,
  config_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'disconnected' CHECK (status IN ('disconnected','initializing','running','paused','partial_failed','unavailable','revoked')),
  cursor_json TEXT NOT NULL DEFAULT '{}',
  last_sync_at TEXT,
  last_error TEXT,
  synced_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_connectors_type ON connectors(connector_type, updated_at DESC);

CREATE TABLE IF NOT EXISTS obsidian_notes (
  id TEXT PRIMARY KEY,
  connector_id TEXT NOT NULL REFERENCES connectors(id) ON DELETE CASCADE,
  relative_path TEXT NOT NULL,
  absolute_path TEXT NOT NULL,
  title TEXT NOT NULL,
  frontmatter_json TEXT NOT NULL DEFAULT '{}',
  tags_json TEXT NOT NULL DEFAULT '[]',
  wikilinks_json TEXT NOT NULL DEFAULT '[]',
  content_preview TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL,
  file_mtime_ms INTEGER NOT NULL DEFAULT 0,
  file_size INTEGER NOT NULL DEFAULT 0,
  deleted INTEGER NOT NULL DEFAULT 0,
  indexed_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(connector_id, relative_path)
);
CREATE INDEX IF NOT EXISTS idx_obsidian_notes_connector ON obsidian_notes(connector_id, deleted, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_obsidian_notes_title ON obsidian_notes(title);

CREATE VIRTUAL TABLE IF NOT EXISTS obsidian_notes_fts USING fts5(
  note_id UNINDEXED,
  title,
  relative_path,
  tags,
  wikilinks,
  content,
  tokenize='unicode61'
);
