use crate::{
    domain::{
        MemoryCreateInput, MemoryReviewInput, MemoryUpdateInput, SourceRecordCaptureInput,
        SourceRecordItemInput,
    },
    test_support::TestDatabase,
};
use uuid::Uuid;

fn source_capture() -> SourceRecordCaptureInput {
    SourceRecordCaptureInput {
        provider: "chatgpt".into(),
        external_id: "memory-test-conversation".into(),
        url: "https://chatgpt.com/c/memory-test-conversation".into(),
        title: "PhysicalLink 设备发现讨论".into(),
        parser_version: "chatgpt-export-v1".into(),
        generation: Uuid::new_v4().to_string(),
        captured_at: "2026-11-18T10:00:00Z".into(),
        expected_message_count: 2,
        complete: true,
        complete_source_verified: true,
        commit_partial: false,
        messages: vec![
            SourceRecordItemInput {
                external_id: "message-user".into(),
                role: "user".into(),
                ordinal: 0,
                content: "PhysicalLink 如何自动发现串口设备？".into(),
                source_timestamp: None,
            },
            SourceRecordItemInput {
                external_id: "message-assistant".into(),
                role: "assistant".into(),
                ordinal: 1,
                content: "通过枚举操作系统端口，再读取设备能力并向 Agent 提供证据。".into(),
                source_timestamp: None,
            },
        ],
    }
}

fn new_memory(
    source_record_id: Option<String>,
    source_item_id: Option<String>,
) -> MemoryCreateInput {
    MemoryCreateInput {
        title: "PhysicalLink 设备发现原则".into(),
        content: "优先自动枚举操作系统端口；无法确认设备时，向 Agent 提供可核验的候选信息，不把设备型号硬编码为支持清单。".into(),
        memory_type: "decision".into(),
        confidence: "high".into(),
        project_name: Some("PhysicalLink".into()),
        source_record_id,
        source_item_id,
    }
}

#[test]
fn memory_create_search_edit_archive_and_delete_preserves_revision_history() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    let created = db.create_memory(&new_memory(None, None)).unwrap();
    assert_eq!(created.memory.revision, 1);
    assert_eq!(created.memory.status, "active");
    assert_eq!(created.sources.len(), 0);
    assert_eq!(created.revisions.len(), 1);

    let search = db
        .list_memories("操作系统端口", None, Some("active"), 100)
        .unwrap();
    assert_eq!(search.len(), 1);
    assert_eq!(search[0].id, created.memory.id);

    let updated = db
        .update_memory(&MemoryUpdateInput {
            id: created.memory.id.clone(),
            expected_revision: 1,
            title: "PhysicalLink 自动设备发现原则".into(),
            content: "自动枚举串口与 USB 设备，并将端口特征、权限和探测结果作为证据交给 Agent。"
                .into(),
            memory_type: "decision".into(),
            status: "archived".into(),
            confidence: "high".into(),
            project_name: Some("PhysicalLink".into()),
            change_reason: Some("补充自动发现能力边界".into()),
        })
        .unwrap();

    assert_eq!(updated.memory.revision, 2);
    assert_eq!(updated.memory.status, "archived");
    assert_eq!(updated.revisions.len(), 2);
    assert!(
        db.list_memories("", None, Some("active"), 100)
            .unwrap()
            .is_empty()
    );
    assert_eq!(
        db.list_memories("", None, Some("archived"), 100)
            .unwrap()
            .len(),
        1
    );
    assert!(
        db.list_memories("旧内容", None, Some("all"), 100)
            .unwrap()
            .is_empty()
    );
    assert_eq!(
        db.list_memories("端口特征", None, Some("all"), 100)
            .unwrap()
            .len(),
        1
    );

    let stale = db.update_memory(&MemoryUpdateInput {
        id: created.memory.id.clone(),
        expected_revision: 1,
        title: "不应覆盖新版本".into(),
        content: "旧版本写入".into(),
        memory_type: "decision".into(),
        status: "active".into(),
        confidence: "low".into(),
        project_name: None,
        change_reason: None,
    });
    assert!(stale.is_err());

    db.delete_memory(&created.memory.id).unwrap();
    assert!(
        db.list_memories("", None, Some("all"), 100)
            .unwrap()
            .is_empty()
    );
    assert!(db.get_memory(&created.memory.id).is_err());
}

#[test]
fn memory_source_links_are_deduplicated_and_keep_snapshot_after_archive_deletion() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let source = db.capture_source_record(&source_capture()).unwrap();
    let source_item_id = db.get_source_record(&source.id).unwrap().items[1]
        .id
        .clone();

    let created = db
        .create_memory(&new_memory(
            Some(source.id.clone()),
            Some(source_item_id.clone()),
        ))
        .unwrap();
    assert_eq!(created.sources.len(), 1);
    assert_eq!(created.sources[0].provider, "chatgpt");
    assert!(created.sources[0].snippet.contains("枚举操作系统端口"));
    assert_eq!(
        created.sources[0].source_item_id.as_deref(),
        Some(source_item_id.as_str())
    );

    let linked_again = db
        .link_memory_source(&crate::domain::MemorySourceLinkInput {
            memory_id: created.memory.id.clone(),
            source_record_id: source.id.clone(),
            source_item_id: Some(source_item_id),
        })
        .unwrap();
    assert_eq!(linked_again.sources.len(), 1);

    db.delete_source_record(&source.id).unwrap();
    let after_source_delete = db.get_memory(&created.memory.id).unwrap();
    assert_eq!(after_source_delete.sources.len(), 1);
    assert!(after_source_delete.sources[0].source_record_id.is_none());
    assert!(after_source_delete.sources[0].source_item_id.is_none());
    assert_eq!(
        after_source_delete.sources[0].title,
        "PhysicalLink 设备发现讨论"
    );
    assert!(
        after_source_delete.sources[0]
            .snippet
            .contains("枚举操作系统端口")
    );
    assert_eq!(
        db.list_memories("枚举操作系统端口", None, Some("active"), 100)
            .unwrap()
            .len(),
        1
    );
}

#[test]
fn delete_all_data_also_removes_memory_entries_and_search_index() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    db.create_memory(&new_memory(None, None)).unwrap();

    db.delete_all_data().unwrap();

    assert!(
        db.list_memories("", None, Some("all"), 100)
            .unwrap()
            .is_empty()
    );
}

#[test]
fn m2_extracts_pending_candidates_with_message_evidence_and_blocks_agent_visibility_until_confirmed()
 {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    let partial_capture = SourceRecordCaptureInput {
        provider: "deepseek".into(),
        external_id: "m2-conv-001".into(),
        url: "https://chat.deepseek.com/a/chat/s/m2-conv-001".into(),
        title: "AURA-X5 记忆库 M2 架构评审".into(),
        parser_version: "deepseek-dom-v1".into(),
        generation: Uuid::new_v4().to_string(),
        captured_at: "2026-12-13T10:00:00Z".into(),
        expected_message_count: 2,
        complete: false,
        complete_source_verified: false,
        commit_partial: true,
        messages: vec![
            SourceRecordItemInput {
                external_id: "m1".into(),
                role: "user".into(),
                ordinal: 0,
                content: "AURA-X5 的记忆库自动提炼结果应该如何治理？".into(),
                source_timestamp: None,
            },
            SourceRecordItemInput {
                external_id: "m2".into(),
                role: "assistant".into(),
                ordinal: 1,
                content: "- 核心原则：自动提炼的记忆候选必须先进入 pending_review 队列，不得因高置信度直接对 Agent 生效。\n- 下一步需要实现重复候选检测与合并审核功能，并保留每条候选的消息级证据。".into(),
                source_timestamp: None,
            },
        ],
    };

    let source = db.capture_source_record(&partial_capture).unwrap();
    let report = db.extract_memory_candidates(&source.id).unwrap();

    assert_eq!(report.source_provider, "deepseek");
    assert_eq!(report.source_status, "partial");
    assert_eq!(report.extraction_method, "deterministic_rules");
    assert_eq!(report.prompt_version, "m2-rules-v1");
    assert!(report.created_count >= 2);
    assert_eq!(report.skipped_existing_count, 0);

    // Every extracted candidate must stay pending_review even when confidence is high.
    for cand in &report.candidates {
        assert_eq!(cand.status, "pending_review");
        assert_eq!(cand.review_status, "pending_review");
        assert_eq!(cand.source_count, 1);
    }

    // Strict Agent isolation: pending candidates must NOT appear in active/effective queries.
    assert!(
        db.list_effective_memories("", None, 100)
            .unwrap()
            .is_empty()
    );
    let counts = db.memory_counts().unwrap();
    assert_eq!(counts.active, 0);
    assert_eq!(counts.pending_review as usize, report.created_count);

    // Re-running extraction on the same source must be idempotent.
    let second_run = db.extract_memory_candidates(&source.id).unwrap();
    assert_eq!(second_run.created_count, 0);
    assert_eq!(second_run.skipped_existing_count, report.created_count);

    // Attempting to bypass review queue via update_memory -> status='active' must fail.
    let first_id = report.candidates[0].id.clone();
    let bypass_attempt = db.update_memory(&MemoryUpdateInput {
        id: first_id.clone(),
        expected_revision: 1,
        title: "试图绕过审核".into(),
        content: "不应绕过审核直接变为有效记忆".into(),
        memory_type: "decision".into(),
        status: "active".into(),
        confidence: "high".into(),
        project_name: Some("AURA-X5".into()),
        change_reason: None,
    });
    assert!(bypass_attempt.is_err());

    // Confirm first candidate -> now visible to effective Agent memory API.
    let confirmed = db
        .review_memory_candidate(&MemoryReviewInput {
            id: first_id.clone(),
            expected_revision: 1,
            action: "confirm".into(),
            title: None,
            content: None,
            memory_type: None,
            confidence: None,
            project_name: None,
            target_memory_id: None,
            merged_content: None,
            review_note: Some("核对原始对话后确认".into()),
        })
        .unwrap();
    assert_eq!(confirmed.memory.status, "active");
    assert_eq!(confirmed.memory.review_status, "confirmed");
    assert_eq!(confirmed.memory.revision, 2);
    assert_eq!(confirmed.sources.len(), 1);
    assert_eq!(confirmed.sources[0].status, "partial");

    let effective = db.list_effective_memories("", None, 100).unwrap();
    assert_eq!(effective.len(), 1);
    assert_eq!(effective[0].id, first_id);

    // Reject second candidate -> moves to rejected/archived and stays invisible to Agents.
    let second_id = report.candidates[1].id.clone();
    let rejected = db
        .review_memory_candidate(&MemoryReviewInput {
            id: second_id.clone(),
            expected_revision: 1,
            action: "reject".into(),
            title: None,
            content: None,
            memory_type: None,
            confidence: None,
            project_name: None,
            target_memory_id: None,
            merged_content: None,
            review_note: Some("已在其他任务追踪".into()),
        })
        .unwrap();
    assert_eq!(rejected.memory.status, "archived");
    assert_eq!(rejected.memory.review_status, "rejected");
    assert_eq!(db.list_effective_memories("", None, 100).unwrap().len(), 1);
}

#[test]
fn m2_detects_duplicates_and_supports_edit_confirm_and_merge_preserving_sources_and_revisions() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    // Existing user-authored memory.
    let existing = db.create_memory(&new_memory(None, None)).unwrap();
    assert_eq!(existing.memory.review_status, "user_authored");

    let source = db.capture_source_record(&source_capture()).unwrap();
    let duplicate_conv = SourceRecordCaptureInput {
        provider: "claude".into(),
        external_id: "m2-dup-conv".into(),
        url: "https://claude.ai/chat/m2-dup-conv".into(),
        title: "PhysicalLink 串口发现细化".into(),
        parser_version: "claude-dom-v1".into(),
        generation: Uuid::new_v4().to_string(),
        captured_at: "2026-12-13T11:00:00Z".into(),
        expected_message_count: 2,
        complete: false,
        complete_source_verified: false,
        commit_partial: true,
        messages: vec![
            SourceRecordItemInput {
                external_id: "c1".into(),
                role: "user".into(),
                ordinal: 0,
                content: "请再确认一下 PhysicalLink 串口自动发现的策略。".into(),
                source_timestamp: None,
            },
            SourceRecordItemInput {
                external_id: "c2".into(),
                role: "assistant".into(),
                ordinal: 1,
                content: "- 核心原则：优先自动枚举操作系统端口；无法确认设备时，向 Agent 提供可核验的候选信息，不把设备型号硬编码为支持清单。\n- 决定：增加 mDNS 与串口热插拔监听，提升真实硬件接入效率。".into(),
                source_timestamp: None,
            },
        ],
    };
    let dup_source = db.capture_source_record(&duplicate_conv).unwrap();
    let report = db.extract_memory_candidates(&dup_source.id).unwrap();
    assert!(report.created_count >= 2);
    assert!(report.duplicate_warning_count >= 1);

    // First candidate closely matches existing memory content (high similarity duplicate warning).
    let dup_candidate = db.get_memory(&report.candidates[0].id).unwrap();
    assert!(!dup_candidate.possible_duplicates.is_empty());
    assert_eq!(
        dup_candidate.possible_duplicates[0].memory_id,
        existing.memory.id
    );
    assert!(dup_candidate.possible_duplicates[0].similarity_percent >= 80);

    // Merge duplicate candidate into existing memory -> target keeps history + gains source snapshot.
    let merged_target = db
        .review_memory_candidate(&MemoryReviewInput {
            id: dup_candidate.memory.id.clone(),
            expected_revision: 1,
            action: "merge_into".into(),
            title: None,
            content: None,
            memory_type: None,
            confidence: None,
            project_name: None,
            target_memory_id: Some(existing.memory.id.clone()),
            merged_content: Some(
                "优先自动枚举操作系统端口；无法确认设备时，向 Agent 提供可核验的候选信息（已整合 Claude 讨论证据）。".into(),
            ),
            review_note: Some("合并重复候选并补充来源".into()),
        })
        .unwrap();
    assert_eq!(merged_target.memory.id, existing.memory.id);
    assert_eq!(merged_target.memory.revision, 2);
    assert_eq!(merged_target.revisions.len(), 2);
    assert_eq!(merged_target.sources.len(), 1);
    assert_eq!(merged_target.sources[0].provider, "claude");

    // Merged candidate is marked rejected/archived with merge reason.
    let after_merge_candidate = db.get_memory(&dup_candidate.memory.id).unwrap();
    assert_eq!(after_merge_candidate.memory.review_status, "rejected");
    assert_eq!(after_merge_candidate.memory.status, "archived");

    // Second candidate uses edit_and_confirm -> preserves original extracted revision v1.
    let second_candidate_id = report.candidates[1].id.clone();
    let edited = db
        .review_memory_candidate(&MemoryReviewInput {
            id: second_candidate_id.clone(),
            expected_revision: 1,
            action: "edit_and_confirm".into(),
            title: Some("PhysicalLink 补充 mDNS 与热插拔监听".into()),
            content: Some("后续版本增加 mDNS 与 USB 串口热插拔事件监听，减少人工配置。".into()),
            memory_type: Some("decision".into()),
            confidence: Some("high".into()),
            project_name: Some("PhysicalLink".into()),
            target_memory_id: None,
            merged_content: None,
            review_note: Some("精简表述后确认".into()),
        })
        .unwrap();
    assert_eq!(edited.memory.status, "active");
    assert_eq!(edited.memory.review_status, "confirmed");
    assert_eq!(edited.memory.revision, 2);
    assert_eq!(edited.revisions.len(), 2);
    assert_eq!(edited.revisions[1].review_status, "pending_review");
    let _ = source;
}
