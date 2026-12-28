ALTER TABLE projects ADD COLUMN description TEXT NOT NULL DEFAULT '';
ALTER TABLE projects ADD COLUMN goal TEXT NOT NULL DEFAULT '';

ALTER TABLE memories ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_memories_project_id ON memories(project_id, status);

CREATE TABLE IF NOT EXISTS entities (
  id TEXT PRIMARY KEY,
  entity_type TEXT NOT NULL CHECK (entity_type IN ('person','organization','device','product','location')),
  canonical_name TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(entity_type, canonical_name)
);
CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(entity_type, canonical_name);

CREATE TABLE IF NOT EXISTS project_links (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  target_type TEXT NOT NULL CHECK (target_type IN ('memory','source_record','event','entity')),
  target_id TEXT NOT NULL,
  relation_type TEXT NOT NULL DEFAULT 'belongs_to',
  source_kind TEXT NOT NULL DEFAULT 'manual' CHECK (source_kind IN ('manual','rule','user_override')),
  locked INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(project_id, target_type, target_id)
);
CREATE INDEX IF NOT EXISTS idx_project_links_project ON project_links(project_id, target_type, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_project_links_target ON project_links(target_type, target_id);

CREATE TABLE IF NOT EXISTS memory_conflicts (
  id TEXT PRIMARY KEY,
  project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
  memory_a_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
  memory_b_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
  conflict_reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved_keep_both','resolved_keep_a','resolved_keep_b','dismissed')),
  resolution_note TEXT,
  detected_at TEXT NOT NULL,
  resolved_at TEXT,
  UNIQUE(memory_a_id, memory_b_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_conflicts_project ON memory_conflicts(project_id, status, detected_at DESC);
