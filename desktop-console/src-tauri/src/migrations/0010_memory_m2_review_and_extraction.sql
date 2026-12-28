CREATE TABLE IF NOT EXISTS memories_v10 (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  content TEXT NOT NULL,
  memory_type TEXT NOT NULL CHECK (memory_type IN ('fact','project','conversation','decision','task','schedule','activity','device_observation','manual')),
  status TEXT NOT NULL CHECK (status IN ('pending_review','active','archived')),
  confidence TEXT NOT NULL CHECK (confidence IN ('high','medium','low')),
  review_status TEXT NOT NULL CHECK (review_status IN ('user_authored','pending_review','confirmed','rejected')),
  project_name TEXT,
  extraction_method TEXT NOT NULL DEFAULT 'manual' CHECK (extraction_method IN ('manual','deterministic_rules','llm')),
  extraction_model TEXT,
  prompt_version TEXT,
  candidate_fingerprint TEXT,
  revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

INSERT INTO memories_v10(
  id, title, content, memory_type, status, confidence, review_status,
  project_name, extraction_method, extraction_model, prompt_version, candidate_fingerprint,
  revision, created_at, updated_at
)
SELECT
  id, title, content, memory_type, status, confidence, 'user_authored',
  project_name, 'manual', NULL, NULL, NULL,
  revision, created_at, updated_at
FROM memories;

DROP TABLE memories;
ALTER TABLE memories_v10 RENAME TO memories;

CREATE INDEX IF NOT EXISTS idx_memories_recent ON memories(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_review ON memories(review_status, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_project ON memories(project_name, status);
CREATE INDEX IF NOT EXISTS idx_memories_fingerprint ON memories(candidate_fingerprint);

ALTER TABLE memory_revisions ADD COLUMN review_status TEXT NOT NULL DEFAULT 'user_authored';
