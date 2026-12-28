use crate::{
    domain::{SourceRecordCaptureInput, SourceRecordItemInput},
    test_support::TestDatabase,
};
use uuid::Uuid;

fn message(external_id: &str, role: &str, ordinal: i64, content: &str) -> SourceRecordItemInput {
    SourceRecordItemInput {
        external_id: external_id.into(),
        role: role.into(),
        ordinal,
        content: content.into(),
        source_timestamp: None,
    }
}

fn capture(
    generation: String,
    complete: bool,
    expected_message_count: i64,
    messages: Vec<SourceRecordItemInput>,
) -> SourceRecordCaptureInput {
    capture_provider(
        "chatgpt",
        "conversation-123",
        "https://chatgpt.com/c/conversation-123",
        generation,
        complete,
        false,
        expected_message_count,
        messages,
    )
}

fn capture_provider(
    provider: &str,
    external_id: &str,
    url: &str,
    generation: String,
    complete: bool,
    commit_partial: bool,
    expected_message_count: i64,
    messages: Vec<SourceRecordItemInput>,
) -> SourceRecordCaptureInput {
    SourceRecordCaptureInput {
        provider: provider.into(),
        external_id: external_id.into(),
        url: url.into(),
        title: format!("{provider} conversation"),
        parser_version: if complete {
            format!("{provider}-export-v1")
        } else {
            format!("{provider}-dom-v1")
        },
        generation,
        captured_at: "2026-11-18T10:00:00Z".into(),
        expected_message_count,
        complete,
        complete_source_verified: complete,
        commit_partial,
        messages,
    }
}

#[test]
fn browser_conversation_capture_is_searchable_and_idempotent() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;

    let first = db
        .capture_source_record(&capture(
            Uuid::new_v4().to_string(),
            true,
            2,
            vec![
                message(
                    "message-1",
                    "user",
                    0,
                    "请解释 PhysicalLink 的设备发现流程。",
                ),
                message("message-2", "assistant", 1, "先发现设备，再读取能力清单。"),
            ],
        ))
        .unwrap();

    assert_eq!(first.status, "complete");
    assert_eq!(first.item_count, 2);
    assert_eq!(
        db.search_source_records("", Some("chatgpt"), 100)
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        db.search_source_records("PhysicalLink", Some("chatgpt"), 100)
            .unwrap()
            .len(),
        1
    );

    let second = db
        .capture_source_record(&capture(
            Uuid::new_v4().to_string(),
            true,
            2,
            vec![
                message(
                    "message-1",
                    "user",
                    0,
                    "请解释 PhysicalLink 的设备发现流程。",
                ),
                message(
                    "message-2",
                    "assistant",
                    1,
                    "更新后的回答：读取能力清单并验证权限。",
                ),
            ],
        ))
        .unwrap();

    assert_eq!(second.id, first.id);
    assert_eq!(second.item_count, 2);
    assert_eq!(
        db.search_source_records("更新后的回答", Some("chatgpt"), 100)
            .unwrap()
            .len(),
        1
    );
    assert!(
        db.search_source_records("先发现设备", Some("chatgpt"), 100)
            .unwrap()
            .is_empty()
    );

    let detail = db.get_source_record(&first.id).unwrap();
    assert_eq!(detail.items.len(), 2);
    assert_eq!(detail.evidence.len(), 2);
    assert_eq!(detail.items[1].role, "assistant");
    assert!(detail.items[1].content.contains("验证权限"));
}

#[test]
fn partial_batches_are_hidden_until_a_generation_is_complete() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let generation = Uuid::new_v4().to_string();

    let partial = db
        .capture_source_record(&capture(
            generation.clone(),
            false,
            2,
            vec![message("message-1", "user", 0, "下周安排一次接口评审。")],
        ))
        .unwrap();

    assert_eq!(partial.status, "partial");
    assert!(
        db.search_source_records("接口评审", Some("chatgpt"), 100)
            .unwrap()
            .is_empty()
    );

    let complete = db
        .capture_source_record(&capture(
            generation,
            true,
            2,
            vec![message(
                "message-2",
                "assistant",
                1,
                "收到，评审前准备测试清单。",
            )],
        ))
        .unwrap();

    assert_eq!(complete.status, "complete");
    assert_eq!(complete.item_count, 2);
    assert_eq!(
        db.search_source_records("测试清单", Some("chatgpt"), 100)
            .unwrap()
            .len(),
        1
    );
}

#[test]
fn incomplete_refresh_keeps_the_last_committed_snapshot_visible() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let original = db
        .capture_source_record(&capture(
            Uuid::new_v4().to_string(),
            true,
            2,
            vec![
                message("message-1", "user", 0, "原始问题：设备发现。"),
                message("message-2", "assistant", 1, "原始回答：读取设备清单。"),
            ],
        ))
        .unwrap();

    let generation = Uuid::new_v4().to_string();
    let refreshing = db
        .capture_source_record(&capture(
            generation.clone(),
            false,
            2,
            vec![message(
                "message-1",
                "user",
                0,
                "更新后的问题：设备发现与授权。",
            )],
        ))
        .unwrap();

    assert_eq!(refreshing.status, "complete");
    assert_eq!(refreshing.item_count, 2);
    let visible_during_refresh = db.get_source_record(&original.id).unwrap();
    assert_eq!(
        visible_during_refresh.items[0].content,
        "原始问题：设备发现。"
    );
    assert_eq!(
        visible_during_refresh.items[1].content,
        "原始回答：读取设备清单。"
    );
    assert_eq!(
        db.search_source_records("原始回答", Some("chatgpt"), 100)
            .unwrap()
            .len(),
        1
    );

    let committed = db
        .capture_source_record(&capture(
            generation,
            true,
            2,
            vec![message(
                "message-2",
                "assistant",
                1,
                "更新后的回答：先读取设备，再验证授权。",
            )],
        ))
        .unwrap();

    assert_eq!(committed.status, "complete");
    assert_eq!(committed.item_count, 2);
    let after_refresh = db.get_source_record(&original.id).unwrap();
    assert_eq!(
        after_refresh.items[0].content,
        "更新后的问题：设备发现与授权。"
    );
    assert_eq!(
        after_refresh.items[1].content,
        "更新后的回答：先读取设备，再验证授权。"
    );
    assert!(
        db.search_source_records("原始回答", Some("chatgpt"), 100)
            .unwrap()
            .is_empty()
    );
}

#[test]
fn capture_rejects_unsupported_sources_and_untrusted_urls() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let mut input = capture(
        Uuid::new_v4().to_string(),
        true,
        1,
        vec![message("message-1", "user", 0, "测试内容")],
    );
    input.url = "https://example.com/c/conversation-123".into();
    assert!(db.capture_source_record(&input).is_err());

    input.url = "https://chatgpt.com/c/conversation-123".into();
    input.provider = "unknown-site".into();
    assert!(db.capture_source_record(&input).is_err());
}

#[test]
fn deleting_a_source_record_removes_its_messages_and_search_index() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let record = db
        .capture_source_record(&capture(
            Uuid::new_v4().to_string(),
            true,
            1,
            vec![message("message-1", "user", 0, "准备删除的归档记录")],
        ))
        .unwrap();

    db.delete_source_record(&record.id).unwrap();
    assert!(
        db.search_source_records("删除的归档", Some("chatgpt"), 100)
            .unwrap()
            .is_empty()
    );
    assert!(db.get_source_record(&record.id).is_err());
}

#[test]
fn complete_capture_requires_a_verified_non_dom_source() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let url = "https://chatgpt.com/c/conversation-123";

    let mut unverified = capture_provider(
        "chatgpt",
        "conversation-123",
        url,
        Uuid::new_v4().to_string(),
        true,
        false,
        1,
        vec![message(
            "message-1",
            "user",
            0,
            "Unverified complete source.",
        )],
    );
    unverified.complete_source_verified = false;
    assert!(db.capture_source_record(&unverified).is_err());

    let mut dom_snapshot = capture_provider(
        "chatgpt",
        "conversation-123",
        url,
        Uuid::new_v4().to_string(),
        true,
        false,
        1,
        vec![message(
            "message-1",
            "user",
            0,
            "DOM is not a verified complete source.",
        )],
    );
    dom_snapshot.parser_version = "chatgpt-dom-v1".into();
    assert!(db.capture_source_record(&dom_snapshot).is_err());
}

#[test]
fn visible_window_capture_is_searchable_and_remains_explicitly_partial() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let url = "https://chat.deepseek.com/a/chat/s/session-456";
    let partial = db
        .capture_source_record(&capture_provider(
            "deepseek",
            "session-456",
            url,
            Uuid::new_v4().to_string(),
            false,
            true,
            1,
            vec![message(
                "ds-message-1",
                "user",
                0,
                "DeepSeek visible-window archive.",
            )],
        ))
        .unwrap();
    assert_eq!(partial.status, "partial");
    assert_eq!(partial.item_count, 1);
    assert_eq!(
        db.search_source_records("visible-window", Some("deepseek"), 100)
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        db.get_source_record(&partial.id).unwrap().items[0].content,
        "DeepSeek visible-window archive."
    );

    let completed = db
        .capture_source_record(&capture_provider(
            "deepseek",
            "session-456",
            url,
            Uuid::new_v4().to_string(),
            true,
            false,
            2,
            vec![
                message("ds-message-1", "user", 0, "Complete DeepSeek question."),
                message("ds-message-2", "assistant", 1, "Complete DeepSeek answer."),
            ],
        ))
        .unwrap();
    assert_eq!(completed.status, "complete");
    assert_eq!(completed.item_count, 2);

    let partial_refresh = db
        .capture_source_record(&capture_provider(
            "deepseek",
            "session-456",
            url,
            Uuid::new_v4().to_string(),
            false,
            true,
            1,
            vec![message(
                "ds-message-1",
                "user",
                0,
                "A later visible-only refresh.",
            )],
        ))
        .unwrap();
    assert_eq!(partial_refresh.status, "complete");
    assert_eq!(partial_refresh.item_count, 2);
    assert_eq!(
        db.get_source_record(&completed.id).unwrap().items[0].content,
        "Complete DeepSeek question."
    );
}

#[test]
fn claude_and_gemini_sources_require_matching_https_domains_and_routes() {
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let providers = [
        ("claude", "claude-789", "https://claude.ai/chat/claude-789"),
        (
            "gemini",
            "gemini-012",
            "https://gemini.google.com/app/gemini-012",
        ),
    ];
    for (provider, external_id, url) in providers {
        let record = db
            .capture_source_record(&capture_provider(
                provider,
                external_id,
                url,
                Uuid::new_v4().to_string(),
                true,
                false,
                1,
                vec![message(
                    "message-1",
                    "user",
                    0,
                    "Provider-specific route validation.",
                )],
            ))
            .unwrap();
        assert_eq!(record.provider, provider);
        assert_eq!(record.status, "complete");
    }

    let wrong_route = capture_provider(
        "claude",
        "wrong-id",
        "https://claude.ai/chat/actual-id",
        Uuid::new_v4().to_string(),
        true,
        false,
        1,
        vec![message("message-1", "user", 0, "must reject")],
    );
    assert!(db.capture_source_record(&wrong_route).is_err());

    let wrong_host = capture_provider(
        "gemini",
        "gemini-013",
        "https://chat.deepseek.com/a/chat/s/gemini-013",
        Uuid::new_v4().to_string(),
        true,
        false,
        1,
        vec![message("message-1", "user", 0, "must reject")],
    );
    assert!(db.capture_source_record(&wrong_host).is_err());
}

#[test]
fn overlap_prepend_append_edits_and_account_isolation() {
    use serde_json::json;
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let submit = |account: &str, ids: &[(&str, &str)], full: bool| {
        let mut batch = capture(
            Uuid::new_v4().to_string(),
            full,
            ids.len() as i64,
            ids.iter()
                .enumerate()
                .map(|(i, (id, text))| message(id, "user", i as i64, text))
                .collect(),
        );
        batch.commit_partial = !full;
        db.capture_scoped(&batch, account, &json!({})).unwrap()
    };
    let first = submit("personal", &[("b", "2"), ("c", "3")], false);
    submit("personal", &[("a", "1"), ("b", "2")], false);
    submit("personal", &[("c", "3"), ("d", "4")], false);
    submit("personal", &[("c", "edited")], false);
    let detail = db.get_source_record(&first.id).unwrap();
    assert_eq!(
        detail
            .items
            .iter()
            .map(|i| i.content.as_str())
            .collect::<Vec<_>>(),
        ["1", "2", "edited", "4"]
    );
    assert_eq!(detail.archive["versions"]["c"][0]["content"], "3");
    let other = submit("work", &[("a", "private")], true);
    assert_ne!(first.id, other.id);
    let newer = submit("work", &[("b", "later")], false);
    assert_eq!(newer.item_count, 2);
    assert_eq!(newer.status, "partial");
    assert_eq!(db.get_source_record(&first.id).unwrap().items.len(), 4);
}

#[test]
fn archive_zip_preserves_branches_and_offline_encrypted_files() {
    use crate::{crypto::CryptoStore, domain::OfficialExportImportInput};
    use base64::{Engine, engine::general_purpose::STANDARD};
    use serde_json::json;
    use std::io::Write;
    use zip::write::SimpleFileOptions;
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let crypto = CryptoStore::ephemeral_for_test();
    let path = fixture.directory.path().join("export.zip");
    let mut zip = zip::ZipWriter::new(std::fs::File::create(&path).unwrap());
    let bytes = b"original test attachment";
    for part in [1, 2] {
        let data = json!([{"id":format!("chat-{part}"),"current_node":"b","mapping":{
        "root":{"parent":null,"children":["q"]},
        "q":{"parent":"root","message":{"id":"question","author":{"role":"user"},"metadata":{"attachments":[{"name":"test.pdf","id":"file-xyz","mime_type":"application/pdf"}]}}},
        "a":{"parent":"q","message":{"id":"first","author":{"role":"assistant"},"content":{"parts":["alternate answer"]}}},
        "b":{"parent":"q","message":{"id":"second","author":{"role":"assistant"},"content":{"parts":["selected answer"]}}}
        }}]);
        zip.start_file(
            format!("conversations-{part}.json"),
            SimpleFileOptions::default(),
        )
        .unwrap();
        zip.write_all(data.to_string().as_bytes()).unwrap();
    }
    zip.start_file("files/file-xyz-test.pdf", SimpleFileOptions::default())
        .unwrap();
    zip.write_all(bytes).unwrap();
    zip.finish().unwrap();
    let input = OfficialExportImportInput {
        file_path: path.to_string_lossy().into_owned(),
        provider_hint: None,
    };
    let report = db.import_archive(&input, "user", &crypto).unwrap();
    assert_eq!(report.imported_messages, 6);
    assert_eq!(
        db.import_archive(&input, "user", &crypto).unwrap().records[0].item_count,
        3
    );
    let detail = db.get_source_record(&report.records[0].id).unwrap();
    assert_eq!(detail.archive["edges"]["first"]["active"], false);
    assert_eq!(detail.archive["edges"]["second"]["active"], true);
    assert_eq!(detail.archive["edges"]["first"]["parent"], "question");
    let asset = &detail.archive["assets"]["question"][0];
    let stored = db.asset_dir.join(asset["hash"].as_str().unwrap()).join("0");
    assert_ne!(std::fs::read(&stored).unwrap(), bytes);
    let read = db
        .asset_request(
            &crypto,
            &json!({"op":"read","id":asset["id"],"index":0}),
            true,
        )
        .unwrap();
    assert_eq!(read["data"], STANDARD.encode(bytes));
    db.delete_source_record(&report.records[0].id).unwrap();
    assert!(stored.exists());
    db.delete_source_record(&report.records[1].id).unwrap();
    assert!(!stored.exists());
}

#[test]
fn interrupted_attachment_is_never_committed_as_saved() {
    use serde_json::json;
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let crypto = crate::crypto::CryptoStore::ephemeral_for_test();
    let mut batch = capture(
        Uuid::new_v4().to_string(),
        false,
        1,
        vec![message("pic", "user", 0, "[image]")],
    );
    batch.commit_partial = true;
    let record = db
        .capture_scoped(
            &batch,
            "test",
            &json!({"nodes":{"pic":{"assets":[{"name":"a.png","key":"1","kind":"image"}]}}}),
        )
        .unwrap();
    let mut req = json!({"op":"write","record":record.id,"message":"pic","key":"1","data":"YWJj","index":0,"last":false});
    db.asset_request(&crypto, &req, false).unwrap();
    req["index"] = json!(1);
    req["last"] = json!(true);
    req["size"] = json!(7);
    assert!(db.asset_request(&crypto, &req, false).is_err());
    assert!(
        db.get_source_record(&record.id).unwrap().archive["assets"]["pic"][0]["hash"].is_null()
    );
    req["size"] = json!(6);
    assert_eq!(
        db.asset_request(&crypto, &req, false).unwrap()["saved"],
        true
    );
    assert_eq!(
        db.asset_request(&crypto, &req, false).unwrap()["saved"],
        true
    );
    assert!(
        db.asset_request(
            &crypto,
            &json!({"op":"read","record":record.id,"message":"pic","key":"1"}),
            false
        )
        .unwrap()["data"]
            .is_null()
    );
}

#[test]
fn desktop_pause_is_sticky_until_explicit_resume() {
    use serde_json::json;
    let fixture = TestDatabase::new();
    let db = &fixture.database;
    let mut job = json!({"id":Uuid::new_v4().to_string(),"provider":"chatgpt","account":"test","state":"running","entries":[{"id":"1","url":"https://chatgpt.com/c/1?private=secret","title":"sample"}]});
    assert_eq!(db.sync_job(&job).unwrap()["state"], "running");
    job["state"] = json!("paused");
    db.sync_job(&job).unwrap();
    job["state"] = json!("running");
    assert_eq!(db.sync_job(&job).unwrap()["state"], "paused");
    job["resume"] = json!(true);
    assert_eq!(db.sync_job(&job).unwrap()["state"], "running");
    let url: String = db
        .connection
        .lock()
        .query_row("SELECT url FROM source_conversation_index", [], |r| {
            r.get(0)
        })
        .unwrap();
    assert_eq!(url, "https://chatgpt.com/c/1");
    let id = job["id"].as_str().unwrap().to_string();
    assert_eq!(
        db.archive_directory(&id, 0, false).unwrap()[0]["title"],
        "sample"
    );
    assert!(db.archive_directory(&id, 0, true).unwrap().is_empty());
    job["entries"] = json!([{"id":"1","state":"failed","reason":"timeout"}]);
    db.sync_job(&job).unwrap();
    let row = &db.archive_directory(&id, 0, true).unwrap()[0];
    assert_eq!(row["title"], "sample");
    assert_eq!(row["reason"], "timeout");
}

#[test]
fn v3_repair_relinks_delayed_replies_and_restores_time_bounds() {
    let f = TestDatabase::new();
    let db = &f.database;
    let mut input = capture(
        Uuid::new_v4().to_string(),
        false,
        5,
        vec![
            message("x:user", "user", 0, "first"),
            message("y:user", "user", 1, "second"),
            message("z:user", "user", 2, "third"),
            message("y:2:assistant", "assistant", 3, "reply2"),
            message("x:1:assistant", "assistant", 4, "reply1"),
        ],
    );
    input.parser_version = "fixture-v1".into();
    input.commit_partial = true;
    let row = db.capture_source_record(&input).unwrap();
    {
        let c = db.connection.lock();
        c.execute("UPDATE source_records SET first_captured_at='2026-11-18T11:00:00Z',parser_version='chatgpt-dom-v3' WHERE id=?1",[&row.id]).unwrap();
        c.execute("UPDATE source_record_items SET content='[图片附件]' WHERE source_record_id=?1 AND external_item_id='z:user'",[&row.id]).unwrap();
        let icon = "4a540797d4d5e543f6934102b69d063ee2aa7568c575763ad921281ba3ee1ccc";
        c.execute("INSERT INTO source_assets VALUES(?1,528,1)", [icon])
            .unwrap();
        c.execute(
            "INSERT INTO source_message_assets(id,item_id,asset_key,name,mime,kind,hash)
            SELECT 'icon',id,'old','svg+xml','image/svg+xml','image',?2 FROM source_record_items
            WHERE source_record_id=?1 AND external_item_id='z:user'",
            rusqlite::params![row.id, icon],
        )
        .unwrap();
        assert_eq!(crate::db_sources::repair_v3(&c).unwrap(), 1);
        assert_eq!(crate::db_sources::repair_v3(&c).unwrap(), 0);
    }
    let detail = db.get_source_record(&row.id).unwrap();
    assert_eq!(detail.record.captured_at, "2026-11-18T11:00:00Z");
    assert_eq!(
        detail
            .items
            .iter()
            .map(|v| v.content.as_str())
            .collect::<Vec<_>>(),
        ["first", "reply1", "second", "reply2", "[图片附件]"]
    );
    assert_eq!(detail.archive["edges"]["y:user"]["parent"], "x:1:assistant");
    assert_eq!(detail.archive["coverage"]["images"], "partial");
    assert!(detail.archive["assets"]["z:user"][0]["hash"].is_null());
    crate::archive::node_meta(
        &db.connection.lock(),
        &detail.items[4].id,
        &serde_json::json!({"assets":[{"key":"new","name":"original.png","kind":"image"}]}),
    )
    .unwrap();
    let refreshed = db.get_source_record(&row.id).unwrap();
    assert_eq!(
        refreshed.archive["assets"]["z:user"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        refreshed.archive["assets"]["z:user"][0]["name"],
        "original.png"
    );
    assert!(detail.items.iter().all(|v| v.source_timestamp.is_none()));
    assert_ne!(row.content_hash, detail.record.content_hash);
    input.captured_at = "2026-11-18T09:00:00Z".into();
    input.parser_version = "chatgpt-dom-v4".into();
    assert_eq!(
        db.capture_source_record(&input).unwrap().captured_at,
        "2026-11-18T11:00:00Z"
    );
}

#[test]
fn chatgpt_turn_alignment_handles_orphan_leading_answer_and_preserves_branches() {
    let f = TestDatabase::new();
    let db = &f.database;
    let mut input = capture(
        Uuid::new_v4().to_string(),
        false,
        5,
        vec![
            message("old:1:assistant", "assistant", 0, "orphan-top"),
            message("t1:user", "user", 1, "q1"),
            message("t2:user", "user", 2, "q2"),
            message("t2:1:assistant", "assistant", 3, "a2"),
            message("t1:1:assistant", "assistant", 4, "a1"),
        ],
    );
    input.parser_version = "chatgpt-dom-v4".into();
    input.commit_partial = true;
    let record = db.capture_source_record(&input).unwrap();
    let detail = db.get_source_record(&record.id).unwrap();
    assert_eq!(
        detail
            .items
            .iter()
            .map(|i| i.external_id.as_str())
            .collect::<Vec<_>>(),
        [
            "old:1:assistant",
            "t1:user",
            "t1:1:assistant",
            "t2:user",
            "t2:1:assistant"
        ]
    );
}
