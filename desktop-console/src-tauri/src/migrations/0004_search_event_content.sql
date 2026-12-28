DROP TRIGGER IF EXISTS events_fts_insert;
DROP TRIGGER IF EXISTS events_fts_update;
DROP TRIGGER IF EXISTS events_fts_delete;
DROP TABLE IF EXISTS events_fts;

CREATE VIRTUAL TABLE events_fts USING fts5(
  event_id UNINDEXED,
  title,
  summary,
  content_markdown,
  project_name,
  event_date,
  tokenize='unicode61'
);

INSERT INTO events_fts(event_id, title, summary, content_markdown, project_name, event_date)
SELECT id, title, summary, coalesce(content_markdown, ''), coalesce(project_name, ''), event_date
FROM events
WHERE deleted_at IS NULL;

CREATE TRIGGER events_fts_insert AFTER INSERT ON events BEGIN
  INSERT INTO events_fts(event_id, title, summary, content_markdown, project_name, event_date)
  VALUES (new.id, new.title, new.summary, coalesce(new.content_markdown, ''), coalesce(new.project_name, ''), new.event_date);
END;

CREATE TRIGGER events_fts_update AFTER UPDATE ON events BEGIN
  DELETE FROM events_fts WHERE event_id = old.id;
  INSERT INTO events_fts(event_id, title, summary, content_markdown, project_name, event_date)
  SELECT new.id, new.title, new.summary, coalesce(new.content_markdown, ''), coalesce(new.project_name, ''), new.event_date
  WHERE new.deleted_at IS NULL;
END;

CREATE TRIGGER events_fts_delete AFTER DELETE ON events BEGIN
  DELETE FROM events_fts WHERE event_id = old.id;
END;
