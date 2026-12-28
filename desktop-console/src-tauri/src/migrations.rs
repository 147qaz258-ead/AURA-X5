use rusqlite::{Connection, TransactionBehavior};

use crate::error::{AppError, AppResult};

pub(crate) const CURRENT_SCHEMA_VERSION: i64 = 13;
const INITIAL_SCHEMA: &str = include_str!("migrations/0001_initial.sql");

struct Migration {
    version: i64,
    name: &'static str,
    sql: &'static str,
    suspend_foreign_keys: bool,
}

const EVENT_UTC_TIMESTAMPS: &str = include_str!("migrations/0002_event_utc_timestamps.sql");
const EVENT_CONTENT_DOCUMENT: &str = include_str!("migrations/0003_event_content_document.sql");
const SEARCH_EVENT_CONTENT: &str = include_str!("migrations/0004_search_event_content.sql");
const RADAR_CALENDAR_LINKS: &str = include_str!("migrations/0005_radar_calendar_links.sql");
const SINGLE_RADAR_EVENT: &str = include_str!("migrations/0006_single_radar_event.sql");
const SOURCE_RECORDS: &str = include_str!("migrations/0007_source_records.sql");
const SOURCE_RECORD_STAGING: &str = include_str!("migrations/0008_source_record_staging.sql");
const MEMORY_LIBRARY: &str = include_str!("migrations/0009_memory_library.sql");
const MEMORY_M2_REVIEW: &str = include_str!("migrations/0010_memory_m2_review_and_extraction.sql");
const PROJECT_GRAPH_CONFLICTS: &str =
    include_str!("migrations/0011_project_graph_and_conflicts.sql");
const CONNECTORS_AND_OBSIDIAN: &str = include_str!("migrations/0012_connectors_and_obsidian.sql");

const MIGRATIONS: &[Migration] = &[
    Migration {
        version: 1,
        name: "initial_schema",
        sql: INITIAL_SCHEMA,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 2,
        name: "event_utc_timestamps",
        sql: EVENT_UTC_TIMESTAMPS,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 3,
        name: "event_content_document",
        sql: EVENT_CONTENT_DOCUMENT,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 4,
        name: "search_event_content",
        sql: SEARCH_EVENT_CONTENT,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 5,
        name: "radar_calendar_links",
        sql: RADAR_CALENDAR_LINKS,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 6,
        name: "single_radar_event",
        sql: SINGLE_RADAR_EVENT,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 7,
        name: "source_records",
        sql: SOURCE_RECORDS,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 8,
        name: "source_record_staging",
        sql: SOURCE_RECORD_STAGING,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 9,
        name: "memory_library",
        sql: MEMORY_LIBRARY,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 10,
        name: "memory_m2_review_and_extraction",
        sql: MEMORY_M2_REVIEW,
        suspend_foreign_keys: true,
    },
    Migration {
        version: 11,
        name: "project_graph_and_conflicts",
        sql: PROJECT_GRAPH_CONFLICTS,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 12,
        name: "connectors_and_obsidian",
        sql: CONNECTORS_AND_OBSIDIAN,
        suspend_foreign_keys: false,
    },
    Migration {
        version: 13,
        name: "archive",
        sql: include_str!("migrations/0013_archive.sql"),
        suspend_foreign_keys: true,
    },
];

const REQUIRED_TABLE_COLUMNS: &[(&str, &[&str])] = &[
    ("source_message_assets", &["item_id", "hash", "asset_key"]),
    ("source_sync_jobs", &["account_id", "state"]),
    ("app_settings", &["id", "json", "updated_at"]),
    (
        "projects",
        &[
            "id",
            "name",
            "aliases_json",
            "status",
            "description",
            "goal",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "events",
        &[
            "id",
            "event_date",
            "title",
            "summary",
            "start_time",
            "end_time",
            "confidence",
            "importance",
            "project_name",
            "anchor_type",
            "manual",
            "created_at",
            "updated_at",
            "deleted_at",
            "start_at_utc",
            "end_at_utc",
            "content_markdown",
            "radar_opportunity_id",
            "radar_event_kind",
            "delivery_format",
            "application_status",
        ],
    ),
    (
        "radar_opportunities",
        &[
            "id",
            "title",
            "summary",
            "organizer",
            "geography",
            "delivery_format",
            "start_date",
            "registration_start",
            "deadline",
            "result_date",
            "eligibility",
            "benefits",
            "confidence",
            "review_status",
            "application_status",
            "evidence_url",
            "source_name",
            "source_trust_level",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "evidence",
        &[
            "id",
            "event_id",
            "evidence_type",
            "source",
            "timestamp",
            "locator",
            "snippet",
            "available",
            "expires_at",
            "created_at",
        ],
    ),
    ("manual_notes", &["id", "event_id", "content", "created_at"]),
    (
        "captures",
        &[
            "id",
            "captured_at",
            "process_name",
            "window_title",
            "monitor_id",
            "encrypted_path",
            "content_hash",
            "perceptual_hash",
            "expires_at",
            "analysis_status",
            "created_at",
        ],
    ),
    (
        "activity_sessions",
        &[
            "id",
            "process_name",
            "window_title",
            "started_at",
            "ended_at",
            "created_at",
        ],
    ),
    (
        "day_summaries",
        &["summary_date", "summary", "source", "updated_at"],
    ),
    (
        "vision_observations",
        &[
            "id",
            "capture_id",
            "payload_json",
            "confidence",
            "sensitive",
            "created_at",
        ],
    ),
    (
        "analysis_jobs",
        &[
            "id",
            "provider_kind",
            "capture_ids_json",
            "status",
            "attempt_count",
            "next_attempt_at",
            "error_code",
            "usage_json",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "source_records",
        &[
            "id",
            "source_type",
            "provider",
            "external_id",
            "source_url",
            "title",
            "parser_version",
            "first_captured_at",
            "last_captured_at",
            "capture_generation",
            "capture_status",
            "content_hash",
            "item_count",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "source_record_items",
        &[
            "id",
            "source_record_id",
            "external_item_id",
            "item_type",
            "role",
            "ordinal",
            "content",
            "content_hash",
            "source_timestamp",
            "captured_at",
            "generation",
        ],
    ),
    (
        "source_record_staging_items",
        &[
            "id",
            "source_record_id",
            "generation",
            "external_item_id",
            "item_type",
            "role",
            "ordinal",
            "content",
            "content_hash",
            "source_timestamp",
            "captured_at",
        ],
    ),
    (
        "source_evidence",
        &[
            "id",
            "source_record_id",
            "source_item_id",
            "evidence_type",
            "locator",
            "snippet",
            "content_hash",
            "created_at",
        ],
    ),
    (
        "memories",
        &[
            "id",
            "title",
            "content",
            "memory_type",
            "status",
            "confidence",
            "review_status",
            "project_id",
            "project_name",
            "extraction_method",
            "extraction_model",
            "prompt_version",
            "candidate_fingerprint",
            "revision",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "entities",
        &[
            "id",
            "entity_type",
            "canonical_name",
            "notes",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "project_links",
        &[
            "id",
            "project_id",
            "target_type",
            "target_id",
            "relation_type",
            "source_kind",
            "locked",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "memory_conflicts",
        &[
            "id",
            "project_id",
            "memory_a_id",
            "memory_b_id",
            "conflict_reason",
            "status",
            "resolution_note",
            "detected_at",
            "resolved_at",
        ],
    ),
    (
        "connectors",
        &[
            "id",
            "connector_type",
            "display_name",
            "config_json",
            "status",
            "cursor_json",
            "last_sync_at",
            "last_error",
            "synced_count",
            "created_at",
            "updated_at",
        ],
    ),
    (
        "obsidian_notes",
        &[
            "id",
            "connector_id",
            "relative_path",
            "absolute_path",
            "title",
            "frontmatter_json",
            "tags_json",
            "wikilinks_json",
            "content_preview",
            "content_hash",
            "file_mtime_ms",
            "file_size",
            "deleted",
            "indexed_at",
            "updated_at",
        ],
    ),
    (
        "memory_revisions",
        &[
            "id",
            "memory_id",
            "revision",
            "title",
            "content",
            "memory_type",
            "status",
            "review_status",
            "confidence",
            "project_name",
            "changed_at",
            "change_reason",
        ],
    ),
    (
        "memory_sources",
        &[
            "id",
            "memory_id",
            "source_record_id",
            "source_item_id",
            "source_provider",
            "source_title",
            "source_url",
            "source_status",
            "source_content_hash",
            "locator",
            "snippet",
            "created_at",
        ],
    ),
];

pub(crate) fn migrate(connection: &mut Connection) -> AppResult<()> {
    let mut current_version: i64 =
        connection.pragma_query_value(None, "user_version", |row| row.get(0))?;

    if current_version < 0 {
        return Err(AppError::Validation(format!(
            "数据库 schema 版本无效：{current_version}"
        )));
    }
    if current_version > CURRENT_SCHEMA_VERSION {
        return Err(AppError::Validation(format!(
            "数据库 schema 版本为 {current_version}，高于当前程序支持的版本 {CURRENT_SCHEMA_VERSION}。为保护现有数据，已停止启动。"
        )));
    }

    for migration in MIGRATIONS {
        if migration.version <= current_version {
            continue;
        }
        if migration.version != current_version + 1 {
            return Err(AppError::Validation(format!(
                "数据库迁移版本不连续：当前为 {current_version}，下一项为 {}。",
                migration.version
            )));
        }
        apply_migration(
            connection,
            migration.version,
            migration.name,
            migration.sql,
            migration.suspend_foreign_keys,
        )?;
        current_version = migration.version;
    }

    if current_version != CURRENT_SCHEMA_VERSION {
        return Err(AppError::Validation(format!(
            "缺少数据库迁移：当前为 {current_version}，程序要求版本 {CURRENT_SCHEMA_VERSION}。"
        )));
    }
    Ok(())
}

fn apply_migration(
    connection: &mut Connection,
    version: i64,
    name: &str,
    sql: &str,
    suspend_foreign_keys: bool,
) -> AppResult<()> {
    log::info!("applying database migration {version}: {name}");
    let previous_fk: i64 = connection.pragma_query_value(None, "foreign_keys", |row| row.get(0))?;
    if suspend_foreign_keys && previous_fk != 0 {
        connection.pragma_update(None, "foreign_keys", "OFF")?;
    }

    let result = (|| -> AppResult<()> {
        let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
        transaction.execute_batch(sql)?;
        if version == CURRENT_SCHEMA_VERSION {
            validate_schema(&transaction)?;
        }
        if suspend_foreign_keys {
            let mut fk_stmt = transaction.prepare("PRAGMA foreign_key_check")?;
            let violations = fk_stmt
                .query_map([], |row| row.get::<_, String>(0))?
                .collect::<Result<Vec<_>, _>>()?;
            if !violations.is_empty() {
                return Err(AppError::Validation(format!(
                    "数据库迁移 {version} 外键一致性校验失败：{}",
                    violations.join(", ")
                )));
            }
        }
        transaction.pragma_update(None, "user_version", version)?;
        transaction.commit()?;
        Ok(())
    })();

    if suspend_foreign_keys && previous_fk != 0 {
        let _ = connection.pragma_update(None, "foreign_keys", "ON");
    }
    result?;
    log::info!("database migration {version} completed");
    Ok(())
}

fn validate_schema(connection: &Connection) -> AppResult<()> {
    for (table, required_columns) in REQUIRED_TABLE_COLUMNS {
        let mut statement = connection.prepare(&format!("PRAGMA table_info('{table}')"))?;
        let columns = statement
            .query_map([], |row| row.get::<_, String>(1))?
            .collect::<Result<Vec<_>, _>>()?;
        if columns.is_empty() {
            return Err(AppError::Validation(format!(
                "数据库迁移后缺少必要的数据表：{table}"
            )));
        }
        for required_column in *required_columns {
            if !columns.iter().any(|column| column == required_column) {
                return Err(AppError::Validation(format!(
                    "数据库表 {table} 缺少必要字段 {required_column}，无法安全登记迁移版本。"
                )));
            }
        }
    }

    let has_fts: bool = connection.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='events_fts')",
        [],
        |row| row.get(0),
    )?;
    if !has_fts {
        return Err(AppError::Validation(
            "数据库迁移后缺少全文检索表 events_fts。".into(),
        ));
    }
    let has_source_fts: bool = connection.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_records_fts')",
        [],
        |row| row.get(0),
    )?;
    if !has_source_fts {
        return Err(AppError::Validation(
            "数据库迁移后缺少全文检索表 source_records_fts。".into(),
        ));
    }
    let has_memory_fts: bool = connection.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories_fts')",
        [],
        |row| row.get(0),
    )?;
    if !has_memory_fts {
        return Err(AppError::Validation(
            "数据库迁移后缺少全文检索表 memories_fts。".into(),
        ));
    }
    let has_obsidian_fts: bool = connection.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='obsidian_notes_fts')",
        [],
        |row| row.get(0),
    )?;
    if !has_obsidian_fts {
        return Err(AppError::Validation(
            "数据库迁移后缺少全文检索表 obsidian_notes_fts。".into(),
        ));
    }

    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn version(connection: &Connection) -> i64 {
        connection
            .pragma_query_value(None, "user_version", |row| row.get(0))
            .unwrap()
    }

    #[test]
    fn scoped_records_keep_v12_messages_and_evidence() {
        let mut c = Connection::open_in_memory().unwrap();
        c.pragma_update(None, "foreign_keys", "ON").unwrap();
        for m in MIGRATIONS.iter().take(12) {
            apply_migration(&mut c, m.version, m.name, m.sql, m.suspend_foreign_keys).unwrap();
        }
        c.execute_batch("INSERT INTO source_records VALUES('s','conversation','chatgpt','chat','https://chatgpt.com/c/chat','title','chatgpt-export-v1','now','now','old','complete','hash',1,'now','now');
        INSERT INTO source_record_items VALUES('i','s','m','message','user',0,'hello','hash',NULL,'now','old');
        INSERT INTO source_evidence VALUES('e','s','i','chat_message','message:m','hello','hash','now');").unwrap();
        migrate(&mut c).unwrap();
        let count:i64=c.query_row("SELECT count(*) FROM source_records s JOIN source_record_items i ON s.id=i.source_record_id JOIN source_evidence e ON i.id=e.source_item_id WHERE s.account_id='legacy' AND s.capture_status='partial'",[],|r|r.get(0)).unwrap();
        assert_eq!(count, 1);
    }
    #[test]
    fn fresh_database_migrates_once_and_repeat_is_noop() {
        let mut connection = Connection::open_in_memory().unwrap();
        assert_eq!(version(&connection), 0);
        migrate(&mut connection).unwrap();
        assert_eq!(version(&connection), CURRENT_SCHEMA_VERSION);
        let count: i64 = connection.query_row(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'events_fts_%' AND name NOT LIKE 'source_records_fts_%' AND name NOT LIKE 'memories_fts_%' AND name NOT LIKE 'obsidian_notes_fts_%'",
            [], |row| row.get(0),
        ).unwrap();
        assert_eq!(count, 35);
        migrate(&mut connection).unwrap();
        let repeated: i64 = connection.query_row(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'events_fts_%' AND name NOT LIKE 'source_records_fts_%' AND name NOT LIKE 'memories_fts_%' AND name NOT LIKE 'obsidian_notes_fts_%'",
            [], |row| row.get(0),
        ).unwrap();
        assert_eq!(repeated, count);
    }

    #[test]
    fn adopts_legacy_schema_and_preserves_existing_records() {
        let mut connection = Connection::open_in_memory().unwrap();
        connection.execute_batch(INITIAL_SCHEMA).unwrap();
        connection.execute_batch(
            "INSERT INTO projects(id,name,created_at,updated_at) VALUES('p','Legacy','now','now');
             INSERT INTO events(id,event_date,title,start_time,confidence,project_name,created_at,updated_at)
             VALUES('e','2026-11-18','Legacy event','09:00','high','Legacy','now','now');
             INSERT INTO evidence(id,event_id,evidence_type,source,timestamp,created_at)
             VALUES('v','e','manual','legacy','now','now');
             INSERT INTO manual_notes(id,event_id,content,created_at) VALUES('n','e','preserve me','now');"
        ).unwrap();
        assert_eq!(version(&connection), 0);
        migrate(&mut connection).unwrap();
        assert_eq!(version(&connection), CURRENT_SCHEMA_VERSION);
        let title: String = connection
            .query_row("SELECT title FROM events WHERE id='e'", [], |r| r.get(0))
            .unwrap();
        let note: String = connection
            .query_row("SELECT content FROM manual_notes WHERE id='n'", [], |r| {
                r.get(0)
            })
            .unwrap();
        let evidence: i64 = connection
            .query_row(
                "SELECT COUNT(*) FROM evidence WHERE event_id='e'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        let fts: i64 = connection
            .query_row(
                "SELECT COUNT(*) FROM events_fts WHERE event_id='e'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        let content: String = connection
            .query_row(
                "SELECT content_markdown FROM events WHERE id='e'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(title, "Legacy event");
        assert_eq!(content, "");
        assert_eq!(note, "preserve me");
        assert_eq!(evidence, 1);
        assert_eq!(fts, 1);
    }

    #[test]
    fn migration_from_schema_three_rebuilds_full_text_index_with_saved_event_content() {
        let mut connection = Connection::open_in_memory().unwrap();
        apply_migration(&mut connection, 1, "initial_schema", INITIAL_SCHEMA, false).unwrap();
        apply_migration(
            &mut connection,
            2,
            "event_utc_timestamps",
            EVENT_UTC_TIMESTAMPS,
            false,
        )
        .unwrap();
        apply_migration(
            &mut connection,
            3,
            "event_content_document",
            EVENT_CONTENT_DOCUMENT,
            false,
        )
        .unwrap();
        connection
            .execute_batch(
                "INSERT INTO events(id,event_date,title,start_time,confidence,created_at,updated_at)
                 VALUES('e','2026-11-18','Legacy event','09:00','high','now','now');
                 UPDATE events SET content_markdown='# Technical plan' || char(10) || char(10) || 'Photonic sensor architecture' WHERE id='e';",
            )
            .unwrap();
        assert_eq!(version(&connection), 3);

        apply_migration(
            &mut connection,
            4,
            "search_event_content",
            SEARCH_EVENT_CONTENT,
            false,
        )
        .unwrap();

        let indexed: i64 = connection
            .query_row(
                "SELECT COUNT(*) FROM events_fts WHERE events_fts MATCH 'photonic' AND event_id='e'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(version(&connection), 4);
        assert_eq!(indexed, 1);
    }

    #[test]
    fn migration_from_schema_nine_preserves_memories_revisions_and_sources() {
        let mut connection = Connection::open_in_memory().unwrap();
        connection
            .pragma_update(None, "foreign_keys", "ON")
            .unwrap();
        for migration in MIGRATIONS.iter().filter(|m| m.version <= 9) {
            apply_migration(
                &mut connection,
                migration.version,
                migration.name,
                migration.sql,
                migration.suspend_foreign_keys,
            )
            .unwrap();
        }
        connection
            .execute_batch(
                "INSERT INTO memories(id,title,content,memory_type,status,confidence,project_name,revision,created_at,updated_at)
                 VALUES('m1','Existing M1 memory','Keep this memory intact','decision','active','high','AURA-X5',1,'now','now');
                 INSERT INTO memory_revisions(id,memory_id,revision,title,content,memory_type,status,confidence,project_name,changed_at,change_reason)
                 VALUES('r1','m1',1,'Existing M1 memory','Keep this memory intact','decision','active','high','AURA-X5','now','创建记忆');
                 INSERT INTO memory_sources(id,memory_id,source_record_id,source_item_id,source_provider,source_title,source_url,source_status,source_content_hash,locator,snippet,created_at)
                 VALUES('s1','m1',NULL,NULL,'chatgpt','Legacy chat','https://chatgpt.com/c/1','complete','hash1','record:1','snippet','now');",
            )
            .unwrap();
        assert_eq!(version(&connection), 9);

        migrate(&mut connection).unwrap();
        assert_eq!(version(&connection), CURRENT_SCHEMA_VERSION);
        let fk_on: i64 = connection
            .pragma_query_value(None, "foreign_keys", |row| row.get(0))
            .unwrap();
        assert_eq!(fk_on, 1);

        let (review_status, method): (String, String) = connection
            .query_row(
                "SELECT review_status, extraction_method FROM memories WHERE id='m1'",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .unwrap();
        assert_eq!(review_status, "user_authored");
        assert_eq!(method, "manual");

        let rev_count: i64 = connection
            .query_row(
                "SELECT COUNT(*) FROM memory_revisions WHERE memory_id='m1'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        let src_count: i64 = connection
            .query_row(
                "SELECT COUNT(*) FROM memory_sources WHERE memory_id='m1'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(rev_count, 1);
        assert_eq!(src_count, 1);
    }

    #[test]
    fn failed_migration_rolls_back_schema_and_version() {
        let mut connection = Connection::open_in_memory().unwrap();
        let broken = format!(
            "{INITIAL_SCHEMA}
            CREATE TABLE migration_probe(id INTEGER PRIMARY KEY);
            INSERT INTO missing_migration_table(value) VALUES(1);"
        );
        assert!(apply_migration(&mut connection, 1, "broken_test", &broken, false).is_err());
        assert_eq!(version(&connection), 0);
        let probe: bool = connection.query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_probe')",
            [], |r| r.get(0),
        ).unwrap();
        let settings: bool = connection.query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_settings')",
            [], |r| r.get(0),
        ).unwrap();
        assert!(!probe);
        assert!(!settings);
    }

    #[test]
    fn rejects_database_with_newer_schema_version() {
        let mut connection = Connection::open_in_memory().unwrap();
        let future = CURRENT_SCHEMA_VERSION + 1;
        connection
            .pragma_update(None, "user_version", future)
            .unwrap();
        assert!(matches!(
            migrate(&mut connection),
            Err(AppError::Validation(_))
        ));
        assert_eq!(version(&connection), future);
    }
}
