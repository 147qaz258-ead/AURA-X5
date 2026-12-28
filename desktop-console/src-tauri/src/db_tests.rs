use chrono::Local;
use rusqlite::params;
use uuid::Uuid;

use crate::{
    db::{Database, local_wall_time_to_utc},
    domain::{
        AnalyzeResult, CandidateEvent, CaptureRecord, Confidence, ManualNoteInput,
        MemoryCreateInput, MemoryUpdateInput, VisionObservation,
    },
};

fn database() -> (tempfile::TempDir, Database) {
    let fixture = crate::test_support::TestDatabase::new();
    (fixture.directory, fixture.database)
}

#[test]
fn memory_library_creates_searches_revises_archives_and_deletes_without_touching_source_archive() {
    let (_directory, database) = database();
    let created = database
        .create_memory(&MemoryCreateInput {
            title: "PhysicalLink 自动发现策略".into(),
            content: "PhysicalLink 应优先自动发现串口与 IO 能力，并向 Agent 提供可验证的设备信息。"
                .into(),
            memory_type: "decision".into(),
            confidence: "high".into(),
            project_name: Some("PhysicalLink".into()),
            source_record_id: None,
            source_item_id: None,
        })
        .unwrap();

    assert_eq!(created.memory.revision, 1);
    assert_eq!(created.memory.source_count, 0);
    assert_eq!(
        database
            .list_memories("自动发现", None, Some("active"), 20)
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        database
            .list_memories("PhysicalLink", Some("decision"), Some("active"), 20)
            .unwrap()
            .len(),
        1
    );

    let updated = database
        .update_memory(&MemoryUpdateInput {
            id: created.memory.id.clone(),
            expected_revision: 1,
            title: "PhysicalLink 设备发现决策".into(),
            content: "优先自动检测 COM 与 IO，再把能力清单提供给 Agent。".into(),
            memory_type: "decision".into(),
            status: "archived".into(),
            confidence: "high".into(),
            project_name: Some("PhysicalLink".into()),
            change_reason: Some("补充实现范围".into()),
        })
        .unwrap();

    assert_eq!(updated.memory.revision, 2);
    assert_eq!(updated.revisions.len(), 2);
    assert!(
        database
            .list_memories("自动发现", None, Some("active"), 20)
            .unwrap()
            .is_empty()
    );
    assert_eq!(
        database
            .list_memories("COM", None, Some("archived"), 20)
            .unwrap()
            .len(),
        1
    );

    assert!(
        database
            .update_memory(&MemoryUpdateInput {
                id: created.memory.id.clone(),
                expected_revision: 1,
                title: "旧版本覆盖".into(),
                content: "不应覆盖新版本".into(),
                memory_type: "decision".into(),
                status: "active".into(),
                confidence: "high".into(),
                project_name: None,
                change_reason: None,
            })
            .is_err()
    );

    database.delete_memory(&created.memory.id).unwrap();
    assert!(database.get_memory(&created.memory.id).is_err());
}
#[test]
fn archiving_inactive_radar_opportunity_hides_only_its_calendar_events() {
    let (_directory, database) = database();
    let now = database.clock.now_utc().to_rfc3339();
    {
        let connection = database.connection.lock();
        connection.execute(
                "INSERT INTO events(id,event_date,title,summary,start_time,confidence,created_at,updated_at,radar_opportunity_id) VALUES('radar-old','2026-11-01','往届活动','旧机会','09:00','high',?1,?1,'old-opportunity')",
                params![now],
            ).unwrap();
        connection.execute(
                "INSERT INTO events(id,event_date,title,summary,start_time,confidence,created_at,updated_at,radar_opportunity_id) VALUES('radar-old-2','2026-11-02','重复来源活动','旧机会副本','09:00','high',?1,?1,'old-opportunity-2')",
                params![now],
            ).unwrap();
        connection.execute(
                "INSERT INTO events(id,event_date,title,summary,start_time,confidence,created_at,updated_at) VALUES('manual-event','2026-11-01','个人事项','保留','10:00','high',?1,?1)",
                params![now],
            ).unwrap();
    }

    let inactive_ids = vec![
        "old-opportunity".to_string(),
        "old-opportunity-2".to_string(),
    ];
    assert_eq!(
        database
            .archive_radar_opportunity_events(&inactive_ids)
            .unwrap(),
        2
    );
    assert_eq!(
        database
            .archive_radar_opportunity_events(&inactive_ids)
            .unwrap(),
        0
    );
    let connection = database.connection.lock();
    let archived: Option<String> = connection
        .query_row(
            "SELECT deleted_at FROM events WHERE id='radar-old'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    let archived_duplicate: Option<String> = connection
        .query_row(
            "SELECT deleted_at FROM events WHERE id='radar-old-2'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    let manual: Option<String> = connection
        .query_row(
            "SELECT deleted_at FROM events WHERE id='manual-event'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert!(archived.is_some());
    assert!(archived_duplicate.is_some());
    assert!(manual.is_none());
}

#[test]
fn applied_and_accepted_opportunities_move_to_result_date_without_losing_tracking() {
    let (_directory, database) = database();
    let id = Uuid::new_v4().to_string();
    let today = Local::now().date_naive();
    let deadline = (today + chrono::Duration::days(3))
        .format("%Y-%m-%d")
        .to_string();
    let past_deadline = (today - chrono::Duration::days(1))
        .format("%Y-%m-%d")
        .to_string();
    let result_date = (today + chrono::Duration::days(14))
        .format("%Y-%m-%d")
        .to_string();
    let opportunity = serde_json::json!({
        "id": id,
        "title": "机器人创新挑战赛",
        "summary": "报名与结果跟踪测试",
        "organizer": "测试主办方",
        "geography": "深圳",
        "delivery_format": "offline",
        "registration_start": null,
        "deadline": deadline,
        "result_date": result_date,
        "eligibility": "开放报名",
        "benefits": "奖金",
        "confidence": "high",
        "review_status": "pending",
        "application_status": "not_applied",
        "evidence_url": "https://example.test/event",
        "evidence_snippet": "官方测试记录",
        "source_name": "测试来源",
        "source_trust_level": "official"
    });

    let initial_events = database.sync_radar_opportunity(&opportunity).unwrap();
    assert_eq!(initial_events.len(), 1);

    let mut applied = opportunity.clone();
    applied["deadline"] = serde_json::Value::String(past_deadline);
    applied["application_status"] = serde_json::Value::String("applied_pending".into());
    let applied_events = database.sync_radar_opportunity(&applied).unwrap();
    assert_eq!(applied_events.len(), 1);

    let mut accepted = applied.clone();
    accepted["application_status"] = serde_json::Value::String("accepted".into());
    let accepted_events = database.sync_radar_opportunity(&accepted).unwrap();
    assert_eq!(accepted_events.len(), 1);

    let connection = database.connection.lock();
    let active_event: (String, String, Option<String>) = connection.query_row(
            "SELECT event_date,application_status,deleted_at FROM events WHERE radar_opportunity_id=?1 AND deleted_at IS NULL",
            params![id],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        ).unwrap();
    assert_eq!(active_event.0, result_date);
    assert_eq!(active_event.1, "accepted");
    assert!(active_event.2.is_none());
    let active_count: i64 = connection
        .query_row(
            "SELECT COUNT(*) FROM events WHERE radar_opportunity_id=?1 AND deleted_at IS NULL",
            params![id],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(active_count, 1);
    drop(connection);

    let mut rejected = accepted;
    rejected["application_status"] = serde_json::Value::String("rejected".into());
    assert!(
        database
            .sync_radar_opportunity(&rejected)
            .unwrap()
            .is_empty()
    );
    assert!(database.has_radar_opportunity(&id).unwrap());
    let archived_count: i64 = database
        .connection
        .lock()
        .query_row(
            "SELECT COUNT(*) FROM events WHERE radar_opportunity_id=?1 AND deleted_at IS NOT NULL",
            params![id],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(archived_count, 1);
}

#[test]
fn open_applies_versioned_migrations_and_reopening_preserves_data() {
    let directory = tempfile::tempdir().unwrap();
    let path = directory.path().join("versioned.db");
    let database = Database::open(&path, &"11".repeat(32)).unwrap();
    let version: i64 = database
        .connection
        .lock()
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .unwrap();
    let foreign_keys: i64 = database
        .connection
        .lock()
        .pragma_query_value(None, "foreign_keys", |row| row.get(0))
        .unwrap();
    assert_eq!(version, crate::migrations::CURRENT_SCHEMA_VERSION);
    assert_eq!(foreign_keys, 1);
    database
        .create_manual_note(&ManualNoteInput {
            date: "2026-11-18".into(),
            content: "migration must preserve this record".into(),
            is_anchor: false,
        })
        .unwrap();
    drop(database);
    let reopened = Database::open(&path, &"11".repeat(32)).unwrap();
    assert_eq!(reopened.get_day("2026-11-18").unwrap().events.len(), 1);
    let reopened_version: i64 = reopened
        .connection
        .lock()
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .unwrap();
    assert_eq!(reopened_version, crate::migrations::CURRENT_SCHEMA_VERSION);
}

#[test]
fn utc_event_spanning_midnight_is_returned_for_both_local_days() {
    let (_directory, database) = database();
    let date = "2026-10-05";
    let next_date = "2026-10-06";
    let start = local_wall_time_to_utc(date, "23:30").unwrap();
    let end = local_wall_time_to_utc(next_date, "00:30").unwrap();
    database.connection.lock().execute(
            "INSERT INTO events(id,event_date,title,summary,start_time,end_time,confidence,created_at,updated_at,start_at_utc,end_at_utc) VALUES('overnight',?1,'Overnight','Crosses midnight','23:30','00:30','high',?2,?2,?3,?4)",
            params![date, database.clock.now_utc().to_rfc3339(), start, end],
        ).unwrap();

    let first_day = database.get_day(date).unwrap();
    let second_day = database.get_day(next_date).unwrap();
    assert_eq!(first_day.events.len(), 1);
    assert_eq!(second_day.events.len(), 1);
    assert_eq!(
        second_day.events[0].start_at_utc.as_deref(),
        Some(start.as_str())
    );
    assert_eq!(
        second_day.events[0].end_at_utc.as_deref(),
        Some(end.as_str())
    );
}

#[test]
fn split_event_across_midnight_uses_absolute_utc_instants() {
    let (_directory, database) = database();
    let start = local_wall_time_to_utc("2026-10-05", "23:30").unwrap();
    let end = local_wall_time_to_utc("2026-10-06", "00:30").unwrap();
    database.connection.lock().execute(
            "INSERT INTO events(id,event_date,title,summary,start_time,end_time,confidence,created_at,updated_at,start_at_utc,end_at_utc) VALUES('split-overnight','2026-10-05','Overnight','Crosses midnight','23:30','00:30','high',?1,?1,?2,?3)",
            params![database.clock.now_utc().to_rfc3339(), start, end],
        ).unwrap();

    let parts = database.split_event("split-overnight", "00:00").unwrap();
    assert_eq!(parts.len(), 2);
    assert_eq!(parts[0].end.as_deref(), Some("00:00"));
    assert_eq!(parts[1].date, "2026-10-06");
    assert_eq!(parts[1].start, "00:00");
    assert_eq!(parts[0].end_at_utc, parts[1].start_at_utc);
}

#[test]
fn creates_and_finds_manual_note() {
    let (_directory, database) = database();
    let event = database
        .create_manual_note(&crate::test_support::manual_note_input(
            "2026-10-05",
            "完成数据库验证",
            true,
        ))
        .unwrap();
    assert_eq!(event.evidence_count, 1);
    assert_eq!(database.search("数据库").unwrap().len(), 1);
    assert_eq!(database.get_day("2026-10-05").unwrap().events.len(), 1);
}

#[test]
fn event_content_document_is_saved_and_returned_without_changing_event_metadata() {
    let (_directory, database) = database();
    let event = database
        .create_manual_note(&ManualNoteInput {
            date: "2026-10-05".into(),
            content: "通用内容测试".into(),
            is_anchor: false,
        })
        .unwrap();
    let document = "# 项目背景\n\n- 研究方向\n- 下一步计划\n\n[官方资料](https://example.com)";
    let detail = database.update_event_content(&event.id, document).unwrap();
    assert_eq!(detail.content, document);
    assert_eq!(detail.event.title, event.title);
    assert_eq!(database.get_event(&event.id).unwrap().content, document);
}

#[test]
fn competition_seed_imports_all_detailed_events_once_and_enriches_legacy_records() {
    let (_directory, database) = database();
    let now = database.clock.now_utc().to_rfc3339();
    {
        let connection = database.connection.lock();
        connection
            .execute(
                r#"INSERT INTO events(
                        id,event_date,title,summary,start_time,confidence,importance,
                        project_name,anchor_type,manual,created_at,updated_at
                    ) VALUES('legacy-competition','2026-11-19','具亮计划2.0报名核对',
                        '旧版赛事摘要','09:00','medium',72,'赛事计划','报名/赛程节点',1,?1,?1)"#,
                params![now],
            )
            .unwrap();
        connection
            .execute(
                r#"INSERT INTO evidence(
                        id,event_id,evidence_type,source,timestamp,snippet,available,created_at
                    ) VALUES('legacy-competition-evidence','legacy-competition','manual',
                        '历史赛事计划整理',?1,'旧版赛事摘要',1,?1)"#,
                params![now],
            )
            .unwrap();
    }

    assert_eq!(database.seed_competition_events().unwrap(), 19);
    let (total, detailed): (i64, i64) = database
            .connection
            .lock()
            .query_row(
                "SELECT COUNT(*),SUM(CASE WHEN content_markdown<>'' THEN 1 ELSE 0 END) FROM events WHERE project_name='赛事计划' AND deleted_at IS NULL",
                [],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .unwrap();
    assert_eq!(total, 19);
    assert_eq!(detailed, 19);

    let legacy = database.get_event("legacy-competition").unwrap();
    assert!(legacy.content.contains("ModelScope"));
    assert!(!database.search("ModelScope").unwrap().is_empty());

    let qoder_id: String = database
        .connection
        .lock()
        .query_row(
            "SELECT id FROM events WHERE title='Qoder 高校创造力大赛报名与作品发布截止'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    database
        .connection
        .lock()
        .execute(
            "UPDATE events SET content_markdown='stale seed content' WHERE id=?1",
            params![qoder_id],
        )
        .unwrap();
    assert_eq!(database.seed_competition_events().unwrap(), 1);
    let refreshed_qoder = database.get_event(&qoder_id).unwrap();
    assert!(refreshed_qoder.content.contains("专科"));
    assert_eq!(database.seed_competition_events().unwrap(), 0);
    database
        .connection
        .lock()
        .execute(
            "UPDATE events SET application_status='rejected',deleted_at=?2 WHERE id=?1",
            params![qoder_id, now],
        )
        .unwrap();
    assert_eq!(database.seed_competition_events().unwrap(), 0);
    let rejected_stays_archived: bool = database.connection.lock().query_row(
            "SELECT EXISTS(SELECT 1 FROM events WHERE id=?1 AND deleted_at IS NOT NULL AND application_status='rejected')",
            params![qoder_id],
            |row| row.get(0),
        ).unwrap();
    assert!(rejected_stays_archived);
}

#[test]
fn radar_opportunity_uses_one_calendar_event_and_moves_it_between_action_dates() {
    let (_directory, database) = database();
    let opportunity = serde_json::json!({
        "id": "radar-test-001",
        "title": "机器人挑战赛",
        "summary": "测试机会",
        "organizer": "主办方",
        "geography": "深圳",
        "delivery_format": "offline",
        "start_date": "2099-01-20",
        "registration_start": "2099-01-05",
        "deadline": "2099-01-10",
        "result_date": "2099-01-15",
        "eligibility": "开放报名",
        "benefits": "产业对接",
        "confidence": "high",
        "review_status": "pending",
        "application_status": "not_applied",
        "evidence_url": "https://example.test/robotics",
        "evidence_snippet": "官方通知",
        "source_name": "测试来源",
        "source_trust_level": "official"
    });

    let deadline_events = database.sync_radar_opportunity(&opportunity).unwrap();
    assert_eq!(deadline_events.len(), 1);
    assert_eq!(
        deadline_events[0].radar_event_kind.as_deref(),
        Some("deadline")
    );
    assert_eq!(deadline_events[0].date, "2099-01-10");
    assert_eq!(deadline_events[0].title, "机器人挑战赛");
    let stable_event_id = deadline_events[0].id.clone();
    assert!(database.get_day("2099-01-20").unwrap().events.is_empty());

    let result_events = database
        .update_radar_application_status("radar-test-001", "applied_pending")
        .unwrap();
    assert_eq!(result_events.len(), 1);
    assert_eq!(result_events[0].id, stable_event_id);
    assert_eq!(
        result_events[0].radar_event_kind.as_deref(),
        Some("result_date")
    );
    assert_eq!(result_events[0].date, "2099-01-15");
    assert_eq!(
        result_events[0].application_status.as_deref(),
        Some("applied_pending")
    );
    assert!(database.get_day("2099-01-10").unwrap().events.is_empty());
    let active_count: i64 = database.connection.lock().query_row(
            "SELECT COUNT(*) FROM events WHERE radar_opportunity_id='radar-test-001' AND deleted_at IS NULL",
            [],
            |row| row.get(0),
        ).unwrap();
    assert_eq!(active_count, 1);

    let mut edited = result_events[0].clone();
    edited.date = "2099-01-16".into();
    database.update_event(&edited).unwrap();
    let stored_result_date: String = database
        .connection
        .lock()
        .query_row(
            "SELECT result_date FROM radar_opportunities WHERE id='radar-test-001'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(stored_result_date, "2099-01-16");

    let archived = database
        .update_radar_application_status("radar-test-001", "rejected")
        .unwrap();
    assert!(archived.is_empty());
    assert!(database.get_day("2099-01-16").unwrap().events.is_empty());
}

#[test]
fn radar_opportunity_uses_registration_start_when_no_deadline_is_published() {
    let (_directory, database) = database();
    let opportunity = serde_json::json!({
        "id": "radar-test-002",
        "title": "创客活动",
        "summary": "测试机会",
        "organizer": "主办方",
        "geography": "深圳",
        "delivery_format": "offline",
        "registration_start": "2099-02-01",
        "deadline": null,
        "result_date": "2099-02-20",
        "eligibility": "",
        "benefits": "",
        "confidence": "medium",
        "review_status": "pending",
        "application_status": "not_applied",
        "evidence_url": "",
        "evidence_snippet": "",
        "source_name": "测试来源",
        "source_trust_level": "official"
    });
    let events = database.sync_radar_opportunity(&opportunity).unwrap();
    assert_eq!(events.len(), 1);
    assert_eq!(
        events[0].radar_event_kind.as_deref(),
        Some("registration_start")
    );
    assert_eq!(events[0].date, "2099-02-01");
}

#[test]
fn full_text_search_finds_terms_inside_event_content_and_returns_a_matching_excerpt() {
    let (_directory, database) = database();
    let event = database
        .create_manual_note(&ManualNoteInput {
            date: "2026-10-05".into(),
            content: "项目资料".into(),
            is_anchor: false,
        })
        .unwrap();
    database
            .update_event_content(
                &event.id,
                "# 技术方案\n\nThe photonic sensor architecture uses a quartz oscillator and a low-noise amplifier.",
            )
            .unwrap();

    let indexed: i64 = database
        .connection
        .lock()
        .query_row(
            "SELECT COUNT(*) FROM events_fts WHERE events_fts MATCH 'photonic' AND event_id=?1",
            params![event.id],
            |row| row.get(0),
        )
        .unwrap();
    let results = database.search("photonic").unwrap();

    assert_eq!(indexed, 1);
    assert_eq!(results.len(), 1);
    assert_eq!(results[0].event_id, event.id);
    assert!(results[0].snippet.contains("[photonic]"));
}

#[test]
fn source_deletion_is_immediate_and_removes_source_only_events() {
    let (_directory, database) = database();
    database
        .create_manual_note(&ManualNoteInput {
            date: "2026-10-05".into(),
            content: "需要立即删除的补记".into(),
            is_anchor: false,
        })
        .unwrap();

    database.delete_source("快速补记").unwrap();

    assert!(database.get_day("2026-10-05").unwrap().events.is_empty());
    assert!(database.deleted_events().unwrap().is_empty());
    assert!(database.search("立即删除").unwrap().is_empty());
}

#[test]
fn rdk_ocr_memory_is_searchable_with_evidence_and_deduplicated() {
    let fixture = crate::test_support::TestDatabase::new();
    let db = &fixture.database;
    for (index, id) in ["first", "repeat"].into_iter().enumerate() {
        let captured_at = format!("2026-11-18T09:0{index}:00Z");
        db.insert_capture(&CaptureRecord {
            id: id.into(),
            captured_at: captured_at.clone(),
            process_name: "test.exe".into(),
            window_title: "测试窗口".into(),
            monitor_id: "DISPLAY1".into(),
            encrypted_path: "test.ptm".into(),
            content_hash: "same-picture".into(),
            perceptual_hash: "same-picture".into(),
            expires_at: "2026-11-25T09:00:00Z".into(),
        })
        .unwrap();
        assert_eq!(db.screen_memory_progress().unwrap().pending_count, 1);
        let job_id = db
            .begin_analysis_job(&[id.into()], crate::rdk_ocr::PROVIDER_KIND)
            .unwrap()
            .unwrap();
        let mut event = crate::test_support::candidate_event(
            "测试窗口",
            captured_at,
            format!("2026-11-18T09:0{index}:01Z"),
        );
        event.summary = "紫杉计划将在周二复盘".into();
        event.evidence_ids = vec![id.into()];
        let result = AnalyzeResult {
            schema_version: "1.0".into(),
            observations: vec![],
            events: vec![event],
            day_summary: None,
            input_tokens: None,
            output_tokens: None,
        };
        assert_eq!(
            db.complete_analysis_job(&job_id, &result).unwrap(),
            1 - index
        );
    }
    let matches = db.search("紫杉计划").unwrap();
    assert_eq!(matches.len(), 1);
    let detail = db.get_event(&matches[0].event_id).unwrap();
    assert_eq!(detail.evidence[0].locator.as_deref(), Some("test.ptm"));
    assert!(detail.evidence[0].available);
    assert!(
        crate::calendar::read_entries(&db.connection.lock())
            .unwrap()
            .is_empty()
    );
    let progress = db.screen_memory_progress().unwrap();
    assert_eq!(progress.pending_count, 0);
    assert_eq!(
        progress.last_capture_at.as_deref(),
        Some("2026-11-18T09:01:00Z")
    );
    assert!(progress.last_write_at.is_some());
}

#[test]
fn retry_backoff_blocks_failed_captures_and_reclaims_the_exact_batch() {
    let (_directory, database) = database();
    for (id, minute) in [("capture-a", "00"), ("capture-b", "01")] {
        database
            .insert_capture(&CaptureRecord {
                id: id.into(),
                captured_at: format!("2026-10-05T10:{minute}:00+08:00"),
                process_name: "app.exe".into(),
                window_title: id.into(),
                monitor_id: "DISPLAY1".into(),
                encrypted_path: format!("C:\\captures\\{id}.ptm"),
                content_hash: id.into(),
                perceptual_hash: id.into(),
                expires_at: "2099-10-12T10:00:00+08:00".into(),
            })
            .unwrap();
    }
    let failed_ids = vec!["capture-a".to_string()];
    let job_id = database
        .begin_analysis_job(&failed_ids, "test")
        .unwrap()
        .unwrap();
    database.fail_analysis_job(&job_id, "offline").unwrap();

    let eligible = database.pending_captures(6, false).unwrap();
    assert_eq!(eligible.len(), 1);
    assert_eq!(eligible[0].id, "capture-b");

    database
        .connection
        .lock()
        .execute(
            "UPDATE analysis_jobs SET next_attempt_at=datetime('now','-1 minute') WHERE id=?1",
            params![job_id],
        )
        .unwrap();
    let retry = database.pending_captures(6, false).unwrap();
    assert_eq!(retry.len(), 1);
    assert_eq!(retry[0].id, "capture-a");
    assert_eq!(
        database
            .begin_analysis_job(&failed_ids, "test")
            .unwrap()
            .as_deref(),
        Some(job_id.as_str())
    );
}

#[test]
fn keeps_shared_capture_file_until_last_reference_expires() {
    let (_directory, database) = database();
    let shared_path = "C:\\captures\\shared.ptm";
    let captures = [
        CaptureRecord {
            id: "old".into(),
            captured_at: "2026-10-05T00:00:00Z".into(),
            process_name: "app.exe".into(),
            window_title: "old".into(),
            monitor_id: "DISPLAY1".into(),
            encrypted_path: shared_path.into(),
            content_hash: "same".into(),
            perceptual_hash: "same".into(),
            expires_at: "2026-10-05T01:00:00Z".into(),
        },
        CaptureRecord {
            id: "new".into(),
            captured_at: "2026-10-05T02:00:00Z".into(),
            process_name: "app.exe".into(),
            window_title: "new".into(),
            monitor_id: "DISPLAY1".into(),
            encrypted_path: shared_path.into(),
            content_hash: "same".into(),
            perceptual_hash: "same".into(),
            expires_at: "2026-10-05T03:00:00Z".into(),
        },
    ];
    for capture in &captures {
        database.insert_capture(capture).unwrap();
    }

    assert!(
        database
            .expire_screenshots("2026-10-05T02:00:00Z")
            .unwrap()
            .is_empty()
    );
    assert_eq!(
        database.expire_screenshots("2026-10-05T04:00:00Z").unwrap(),
        vec![shared_path.to_string()]
    );
    assert!(database.pending_captures(6, false).unwrap().is_empty());
}

#[test]
fn sensitive_model_evidence_does_not_create_an_event() {
    let (_directory, database) = database();
    let capture = CaptureRecord {
        id: "sensitive-capture".into(),
        captured_at: "2026-10-05T10:00:00+08:00".into(),
        process_name: "app.exe".into(),
        window_title: "private".into(),
        monitor_id: "DISPLAY1".into(),
        encrypted_path: "C:\\captures\\private.ptm".into(),
        content_hash: "private".into(),
        perceptual_hash: "private".into(),
        expires_at: "2026-10-12T10:00:00+08:00".into(),
    };
    database.insert_capture(&capture).unwrap();
    let job_id = database
        .begin_analysis_job(std::slice::from_ref(&capture.id), "test")
        .unwrap()
        .unwrap();
    let result = AnalyzeResult {
        schema_version: "1.0".into(),
        observations: vec![VisionObservation {
            screenshot_id: capture.id.clone(),
            activity_label: "private".into(),
            visible_text: vec!["secret".into()],
            entities: vec![],
            project: None,
            confidence: Confidence::High,
            sensitive: true,
        }],
        events: vec![CandidateEvent {
            title: "must not persist".into(),
            summary: "secret".into(),
            start_at: capture.captured_at.clone(),
            end_at: "2026-10-05T10:01:00+08:00".into(),
            confidence: Confidence::High,
            importance: 50,
            project: None,
            anchor: None,
            evidence_ids: vec![capture.id],
        }],
        day_summary: Some("private summary".into()),
        input_tokens: None,
        output_tokens: None,
    };

    database.complete_analysis_job(&job_id, &result).unwrap();
    database.complete_analysis_job(&job_id, &result).unwrap();
    assert!(database.get_day("2026-10-05").unwrap().events.is_empty());
}
