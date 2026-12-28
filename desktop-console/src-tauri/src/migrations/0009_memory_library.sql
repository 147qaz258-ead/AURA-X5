CREATE TABLE IF NOT EXISTS memories (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  memory_type TEXT NOT NULL CHECK (memory_type IN ('fact','project','conversation','decision','task','schedule','activity','device_observation','manual')),
  status TEXT NOT NULL CHECK (status IN ('active','archived')),
  confidence TEXT NOT NULL CHECK (confidence IN ('high','medium','low')),
  project_name TEXT,
  revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_recent ON memories(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_project ON memories(project_name, status);
CREATE TABLE IF NOT EXISTS memory_revisions (
  id TEXT PRIMARY KEY,
  memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  memory_type TEXT NOT NULL,
  status TEXT NOT NULL,
  confidence TEXT NOT NULL,
  project_name TEXT,
  changed_at TEXT NOT NULL,
  change_reason TEXT NOT NULL,
  UNIQUE(memory_id, revision)
);
CREATE INDEX IF NOT EXISTS idx_memory_revisions_recent ON memory_revisions(memory_id, revision DESC);
CREATE TABLE IF NOT EXISTS memory_sources (
  id TEXT PRIMARY KEY,
  memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
  source_record_id TEXT REFERENCES source_records(id) ON DELETE SET NULL,
  source_item_id TEXT REFERENCES source_record_items(id) ON DELETE SET NULL,
  source_provider TEXT NOT NULL,
  source_title TEXT NOT NULL,
  source_url TEXT NOT NULL,
  source_status TEXT NOT NULL,
  source_content_hash TEXT NOT NULL,
  locator TEXT NOT NULL,
  snippet TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(memory_id, locator)
);
CREATE INDEX IF NOT EXISTS idx_memory_sources_memory ON memory_sources(memory_id, created_at);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
  memory_id UNINDEXED, title, content, project_name, memory_type, source_context,
  tokenize='unicode61'
);
