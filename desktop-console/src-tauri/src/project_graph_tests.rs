use uuid::Uuid;

use crate::{
    domain::{
        MemoryConflictResolveInput, MemoryCreateInput, ProjectCreateInput, ProjectEntityInput,
        ProjectLinkInput, ScheduleInput, SourceRecordCaptureInput, SourceRecordItemInput,
    },
    test_support::TestDatabase,
};

fn sample_chat(external_id: &str, title: &str) -> SourceRecordCaptureInput {
    SourceRecordCaptureInput {
        provider: "deepseek".into(),
        external_id: external_id.into(),
        url: format!("https://chat.deepseek.com/a/chat/s/{external_id}"),
        title: title.into(),
        parser_version: "deepseek-dom-v1".into(),
        generation: Uuid::new_v4().to_string(),
        captured_at: "2026-12-13T12:00:00Z".into(),
        expected_message_count: 2,
        complete: false,
        complete_source_verified: false,
        commit_partial: true,
        messages: vec![
            SourceRecordItemInput {
                external_id: "u1".into(),
                role: "user".into(),
                ordinal: 0,
                content: "AURA-X5 舵机 32 号引脚如何处理冲突？".into(),
                source_timestamp: None,
            },
            SourceRecordItemInput {
                external_id: "a1".into(),
                role: "assistant".into(),
                ordinal: 1,
                content: "决定：物理 32 号引脚必须专用于舵机 50Hz PWM 控制，禁止风扇模块占用。"
                    .into(),
                source_timestamp: None,
            },
        ],
    }
}

#[test]
fn project_graph_aggregates_three_sources_and_preserves_user_override_relations() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    let project_a = db
        .create_project(&ProjectCreateInput {
            name: "AURA-X5".into(),
            aliases: Some(vec!["AURA".into(), "地瓜派桌宠".into()]),
            description: Some("具身桌面主动智能体平台".into()),
            goal: Some("打通多源记忆与项目图谱闭环".into()),
        })
        .unwrap();
    let project_b = db
        .create_project(&ProjectCreateInput {
            name: "PhysicalLink".into(),
            aliases: None,
            description: Some("标准化硬件协议".into()),
            goal: None,
        })
        .unwrap();

    // 1. SourceRecord (AI conversation)
    let chat = db
        .capture_source_record(&sample_chat("proj-conv-1", "AURA-X5 舵机引脚评审"))
        .unwrap();
    db.link_project_item(&ProjectLinkInput {
        project_id: project_a.project.id.clone(),
        target_type: "source_record".into(),
        target_id: chat.id.clone(),
        relation_type: Some("discussed_in".into()),
    })
    .unwrap();

    // 2. Memory linked to Project A
    let mem = db
        .create_memory(&MemoryCreateInput {
            title: "32 号引脚所有权决策".into(),
            content: "物理 32 号引脚必须专用于舵机 50Hz PWM 控制。".into(),
            memory_type: "decision".into(),
            confidence: "high".into(),
            project_name: Some("AURA-X5".into()),
            source_record_id: Some(chat.id.clone()),
            source_item_id: None,
        })
        .unwrap();

    // 3. Calendar Event linked to Project A
    let event = db
        .create_schedule(&ScheduleInput {
            date: "2026-12-14".into(),
            start: "15:00".into(),
            title: "AURA-X5 视觉跟随阶段 0 联调".into(),
        })
        .unwrap();
    db.link_project_item(&ProjectLinkInput {
        project_id: project_a.project.id.clone(),
        target_type: "event".into(),
        target_id: event.id.clone(),
        relation_type: Some("scheduled_for".into()),
    })
    .unwrap();

    // 4. Entity (hardware device) linked to Project A
    db.upsert_project_entity(&ProjectEntityInput {
        project_id: project_a.project.id.clone(),
        entity_type: "device".into(),
        canonical_name: "RDK X5 8GB".into(),
        notes: Some("192.168.175.219 主控板".into()),
        relation_type: Some("runs_on".into()),
    })
    .unwrap();

    let graph = db.get_project_graph(&project_a.project.id).unwrap();
    assert_eq!(graph.memories.len(), 1);
    assert_eq!(graph.sources.len(), 1);
    assert_eq!(graph.events.len(), 1);
    assert_eq!(graph.entities.len(), 1);
    assert_eq!(graph.timeline.len(), 3);
    assert_eq!(graph.sources[0].id, chat.id);

    // User manually reassigns the memory from Project A to Project B -> locked user_override persists!
    db.link_project_item(&ProjectLinkInput {
        project_id: project_b.project.id.clone(),
        target_type: "memory".into(),
        target_id: mem.memory.id.clone(),
        relation_type: Some("belongs_to".into()),
    })
    .unwrap();

    let graph_a_after = db.get_project_graph(&project_a.project.id).unwrap();
    let graph_b_after = db.get_project_graph(&project_b.project.id).unwrap();
    assert!(graph_a_after.memories.is_empty());
    assert_eq!(graph_b_after.memories.len(), 1);
    assert_eq!(graph_b_after.memories[0].id, mem.memory.id);
}

#[test]
fn detects_and_resolves_memory_conflicts_preserving_both_sides_evidence() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    let project = db
        .create_project(&ProjectCreateInput {
            name: "AURA-X5".into(),
            aliases: None,
            description: None,
            goal: None,
        })
        .unwrap();
    let chat = db
        .capture_source_record(&sample_chat("conflict-chat-1", "引脚冲突讨论"))
        .unwrap();

    let mem_a = db
        .create_memory(&MemoryCreateInput {
            title: "RDK 32 号引脚 PWM 策略".into(),
            content: "物理 32 号引脚必须专用于舵机 50Hz PWM 控制。".into(),
            memory_type: "decision".into(),
            confidence: "high".into(),
            project_name: Some("AURA-X5".into()),
            source_record_id: Some(chat.id.clone()),
            source_item_id: None,
        })
        .unwrap();
    let mem_b = db
        .create_memory(&MemoryCreateInput {
            title: "RDK 32 号引脚 PWM 风扇策略".into(),
            content: "禁止物理 32 号引脚用于舵机 PWM 控制，仅留给风扇。".into(),
            memory_type: "decision".into(),
            confidence: "medium".into(),
            project_name: Some("AURA-X5".into()),
            source_record_id: Some(chat.id.clone()),
            source_item_id: None,
        })
        .unwrap();

    let detected = db
        .detect_project_conflicts(Some(&project.project.id))
        .unwrap();
    assert_eq!(detected.len(), 1);
    assert_eq!(detected[0].status, "open");
    assert!(!detected[0].memory_a.sources.is_empty());
    assert!(!detected[0].memory_b.sources.is_empty());

    // Resolve by keeping memory_a -> memory_b is archived with audit history, sources still intact!
    let conflict_id = detected[0].id.clone();
    let archived_target_id = detected[0].memory_b.id.clone();
    let resolved = db
        .resolve_memory_conflict(&MemoryConflictResolveInput {
            conflict_id: conflict_id.clone(),
            resolution: "resolved_keep_a".into(),
            resolution_note: Some("以最新引脚核查结论为准".into()),
        })
        .unwrap();
    assert_eq!(resolved.status, "resolved_keep_a");
    assert!(resolved.resolved_at.is_some());

    let archived_mem = db.get_memory(&archived_target_id).unwrap();
    assert_eq!(archived_mem.memory.status, "archived");
    assert_eq!(archived_mem.memory.revision, 2);
    assert_eq!(archived_mem.sources.len(), 1);

    // Ensure delete_all_data cleans up projects and conflicts too.
    db.delete_all_data().unwrap();
    assert!(db.list_projects(Some("all")).unwrap().is_empty());
    let _ = (mem_a, mem_b);
}
