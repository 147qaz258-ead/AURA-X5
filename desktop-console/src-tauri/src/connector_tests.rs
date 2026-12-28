use std::fs;

use serde_json::json;
use tempfile::tempdir;
use uuid::Uuid;

use crate::{
    domain::{
        ObsidianAppendInput, ObsidianVaultConfigInput, OfficialExportImportInput,
        SourceRecordCaptureInput, SourceRecordItemInput,
    },
    test_support::TestDatabase,
};

#[test]
fn chatgpt_official_export_upgrades_partial_dom_capture_and_is_idempotent() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    // Seed an earlier partial DOM capture for the same conversation ID.
    let partial = db
        .capture_source_record(&SourceRecordCaptureInput {
            provider: "chatgpt".into(),
            external_id: "conv-export-001".into(),
            url: "https://chatgpt.com/c/conv-export-001".into(),
            title: "AURA 离线架构讨论".into(),
            parser_version: "chatgpt-dom-v1".into(),
            generation: Uuid::new_v4().to_string(),
            expected_message_count: 1,
            captured_at: "2026-12-13T08:00:00Z".into(),
            complete: false,
            complete_source_verified: false,
            commit_partial: true,
            messages: vec![SourceRecordItemInput {
                external_id: "node-2".into(),
                role: "assistant".into(),
                ordinal: 0,
                content: "旧的可见窗口部分内容".into(),
                source_timestamp: None,
            }],
        })
        .unwrap();
    assert_eq!(partial.status, "partial");

    // Prepare a real ChatGPT official conversations.json export file.
    let dir = tempdir().unwrap();
    let export_path = dir.path().join("conversations.json");
    let payload = json!([
        {
            "id": "conv-export-001",
            "title": "AURA 离线架构讨论",
            "current_node": "node-3",
            "mapping": {
                "root": { "id": "root", "parent": null, "children": ["node-1"] },
                "node-1": {
                    "id": "node-1",
                    "parent": "root",
                    "children": ["node-2"],
                    "message": {
                        "id": "m-user-1",
                        "author": { "role": "user" },
                        "create_time": 1765612800.0,
                        "content": { "content_type": "text", "parts": ["PC 关机后 RDK X5 如何继续提醒？"] }
                    }
                },
                "node-2": {
                    "id": "node-2",
                    "parent": "node-1",
                    "children": ["node-3"],
                    "message": {
                        "id": "m-asst-1",
                        "author": { "role": "assistant" },
                        "create_time": 1765612820.0,
                        "content": { "content_type": "text", "parts": ["RDK 维护独立 SQLite 日历缓存与 Outbox，上线后再增量同步。"] }
                    }
                },
                "node-3": {
                    "id": "node-3",
                    "parent": "node-2",
                    "children": [],
                    "message": {
                        "id": "m-user-2",
                        "author": { "role": "user" },
                        "create_time": 1765612840.0,
                        "content": { "content_type": "text", "parts": ["明白了，请加入幂等去重。"] }
                    }
                }
            }
        }
    ]);
    fs::write(&export_path, serde_json::to_string(&payload).unwrap()).unwrap();

    let report = db
        .import_official_ai_export(&OfficialExportImportInput {
            file_path: export_path.to_string_lossy().to_string(),
            provider_hint: None,
        })
        .unwrap();
    assert_eq!(report.provider, "chatgpt");
    assert_eq!(report.parser_version, "chatgpt-export-v1");
    assert_eq!(report.imported_conversations, 1);
    assert_eq!(report.imported_messages, 3);
    assert_eq!(report.records[0].id, partial.id);
    assert_eq!(report.records[0].status, "complete");

    // Re-importing the exact same export is strictly idempotent.
    let second = db
        .import_official_ai_export(&OfficialExportImportInput {
            file_path: export_path.to_string_lossy().to_string(),
            provider_hint: Some("chatgpt".into()),
        })
        .unwrap();
    assert_eq!(second.records[0].id, partial.id);
    assert_eq!(second.records[0].item_count, 3);
    assert_eq!(
        db.search_source_records("Outbox", Some("chatgpt"), 50)
            .unwrap()
            .len(),
        1
    );
}

#[test]
fn deepseek_and_claude_official_exports_import_as_verified_complete_records() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let dir = tempdir().unwrap();

    let ds_path = dir.path().join("deepseek_conversations.json");
    let ds_json = json!([
        {
            "id": "ds-session-888",
            "title": "DeepSeek RDK 视觉方案",
            "mapping": {
                "root": { "id": "root", "children": ["n1"] },
                "n1": {
                    "id": "n1",
                    "children": ["n2"],
                    "message": {
                        "inserted_at": "2026-12-13T09:00:00Z",
                        "fragments": [{ "type": "REQUEST", "content": "YuNet 在 RDK X5 上表现如何？" }]
                    }
                },
                "n2": {
                    "id": "n2",
                    "children": [],
                    "message": {
                        "inserted_at": "2026-12-13T09:00:05Z",
                        "fragments": [
                            { "type": "THINK", "content": "内部思考忽略" },
                            { "type": "RESPONSE", "content": "OpenCV 4.11 FaceDetectorYN 可直接读取 UVC 帧并稳定运行。" }
                        ]
                    }
                }
            }
        }
    ]);
    fs::write(&ds_path, serde_json::to_string(&ds_json).unwrap()).unwrap();

    let ds_report = db
        .import_official_ai_export(&OfficialExportImportInput {
            file_path: ds_path.to_string_lossy().to_string(),
            provider_hint: None,
        })
        .unwrap();
    assert_eq!(ds_report.provider, "deepseek");
    assert_eq!(ds_report.imported_conversations, 1);
    assert_eq!(ds_report.imported_messages, 2);
    assert_eq!(ds_report.records[0].status, "complete");

    let claude_path = dir.path().join("claude_conversations.json");
    let claude_json = json!([
        {
            "uuid": "claude-export-999",
            "name": "Claude 记忆库治理讨论",
            "chat_messages": [
                {
                    "uuid": "cm-1",
                    "sender": "human",
                    "text": "记忆冲突如何保留双方证据？",
                    "created_at": "2026-12-13T10:00:00Z"
                },
                {
                    "uuid": "cm-2",
                    "sender": "assistant",
                    "text": "使用独立 memory_conflicts 表保存双方记忆 ID 与来源快照，由人工裁决。",
                    "created_at": "2026-12-13T10:00:10Z"
                }
            ]
        }
    ]);
    fs::write(&claude_path, serde_json::to_string(&claude_json).unwrap()).unwrap();

    let claude_report = db
        .import_official_ai_export(&OfficialExportImportInput {
            file_path: claude_path.to_string_lossy().to_string(),
            provider_hint: None,
        })
        .unwrap();
    assert_eq!(claude_report.provider, "claude");
    assert_eq!(claude_report.imported_conversations, 1);
    assert_eq!(claude_report.imported_messages, 2);
    assert_eq!(claude_report.records[0].status, "complete");
}

#[test]
fn obsidian_vault_incremental_sync_backlinks_and_conflict_safe_append() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    // Must reject empty or nonexistent path rather than guessing a default vault.
    assert!(
        db.configure_obsidian_vault(&ObsidianVaultConfigInput {
            vault_path: "".into(),
            display_name: None,
        })
        .is_err()
    );

    let vault = tempdir().unwrap();
    let note_a_path = vault.path().join("AURA 架构设计.md");
    let note_b_path = vault.path().join("项目复盘.md");
    fs::write(
        &note_a_path,
        "---\ntitle: AURA 架构设计\ntags:\n  - AURA-X5\n  - architecture\n---\n\n# AURA 架构设计\n\n采用 Local-first 与 SQLCipher 主库，参见 [[PhysicalLink 评估]]。#具身智能\n",
    )
    .unwrap();
    fs::write(
        &note_b_path,
        "# 项目复盘\n\n今天推进了 [[AURA 架构设计|架构基线]] 的 M3 冲突治理。#复盘\n",
    )
    .unwrap();

    let connector = db
        .configure_obsidian_vault(&ObsidianVaultConfigInput {
            vault_path: vault.path().to_string_lossy().to_string(),
            display_name: Some("测试知识库".into()),
        })
        .unwrap();
    assert_eq!(connector.connector_type, "obsidian_vault");
    assert_eq!(connector.status, "running");

    // 1. Initial sync indexes both notes.
    let first_sync = db.sync_obsidian_vault(&connector.id, false).unwrap();
    assert_eq!(first_sync.indexed_count, 2);
    assert_eq!(first_sync.updated_count, 2);
    assert_eq!(first_sync.unchanged_count, 0);

    // 2. Immediate second sync skips unchanged files incrementally.
    let second_sync = db.sync_obsidian_vault(&connector.id, false).unwrap();
    assert_eq!(second_sync.updated_count, 0);
    assert_eq!(second_sync.unchanged_count, 2);

    // 3. Search by tag and verify backlink from note_b -> note_a.
    let hits = db
        .search_obsidian_notes("SQLCipher", Some(&connector.id), Some("AURA-X5"), 20)
        .unwrap();
    assert_eq!(hits.len(), 1);
    let note_a = db.get_obsidian_note(&hits[0].id).unwrap();
    assert!(note_a.note.tags.contains(&"AURA-X5".to_owned()));
    assert!(note_a.note.tags.contains(&"具身智能".to_owned()));
    assert!(
        note_a
            .note
            .wikilinks
            .contains(&"PhysicalLink 评估".to_owned())
    );
    assert_eq!(note_a.backlinks.len(), 1);
    assert_eq!(note_a.backlinks[0].title, "项目复盘");

    // 4. Safe append succeeds when expected_content_hash matches, preserving original body.
    let original_hash = note_a.live_content_hash.clone();
    let appended = db
        .append_obsidian_note(&ObsidianAppendInput {
            note_id: note_a.note.id.clone(),
            expected_content_hash: original_hash.clone(),
            heading: "M3 里程碑记录".into(),
            body: "已完成 Project Graph 与记忆冲突裁决。".into(),
        })
        .unwrap();
    assert!(
        appended
            .content
            .contains("采用 Local-first 与 SQLCipher 主库")
    );
    assert!(
        appended
            .content
            .contains("已完成 Project Graph 与记忆冲突裁决。")
    );
    assert_ne!(appended.live_content_hash, original_hash);

    // 5. Stale expected_content_hash is rejected to prevent overwriting concurrent user edits!
    let conflict_err = db.append_obsidian_note(&ObsidianAppendInput {
        note_id: note_a.note.id.clone(),
        expected_content_hash: original_hash,
        heading: "不应覆盖".into(),
        body: "过期哈希写入必须被拦截".into(),
    });
    assert!(conflict_err.is_err());

    // 6. Removing connector deletes index only; original markdown files remain untouched on disk.
    db.delete_connector(&connector.id).unwrap();
    assert!(note_a_path.exists());
    assert!(note_b_path.exists());
    assert!(
        db.search_obsidian_notes("", Some(&connector.id), None, 20)
            .unwrap()
            .is_empty()
    );
}
