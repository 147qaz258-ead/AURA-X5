//! Captured multi-source records (AI chats, Obsidian notes, browser imports).
use std::collections::HashSet;

use rusqlite::{Connection, OptionalExtension, params};
use sha2::{Digest, Sha256};
use url::Url;
use uuid::Uuid;

use crate::{
    db::Database,
    domain::{
        SourceEvidence, SourceRecordCaptureInput, SourceRecordDetail, SourceRecordItem,
        SourceRecordSummary,
    },
    error::{AppError, AppResult},
};

impl Database {
    pub fn capture_source_record(
        &self,
        input: &SourceRecordCaptureInput,
    ) -> AppResult<SourceRecordSummary> {
        self.capture_scoped(input, "legacy", &serde_json::Value::Null)
    }

    pub(crate) fn capture_scoped(
        &self,
        input: &SourceRecordCaptureInput,
        account: &str,
        meta: &serde_json::Value,
    ) -> AppResult<SourceRecordSummary> {
        crate::archive::check_account(account)?;
        if !matches!(
            input.provider.as_str(),
            "chatgpt" | "claude" | "deepseek" | "gemini"
        ) {
            return Err(AppError::Validation(
                "对话来源平台不在 AURA 连接器允许列表中".into(),
            ));
        }
        if input.complete && input.commit_partial {
            return Err(AppError::Validation(
                "完整归档与部分归档标记不能同时启用".into(),
            ));
        }
        if input.complete
            && (!input.complete_source_verified || input.parser_version.contains("-dom-"))
        {
            return Err(AppError::Validation(
                "完整归档必须来自已验证的完整数据源；网页 DOM 快照只能作为部分归档".into(),
            ));
        }
        if input.commit_partial && input.complete_source_verified {
            return Err(AppError::Validation(
                "部分归档不能声明完整数据源已验证".into(),
            ));
        }
        if input.external_id.trim().is_empty() || input.external_id.len() > 256 {
            return Err(AppError::Validation("对话来源 ID 无效".into()));
        }
        if input.title.trim().is_empty() || input.title.len() > 512 {
            return Err(AppError::Validation(
                "对话标题不能为空且不能超过 512 字节".into(),
            ));
        }
        if input.parser_version.trim().is_empty() || input.parser_version.len() > 64 {
            return Err(AppError::Validation("网页解析器版本无效".into()));
        }
        if Uuid::parse_str(&input.generation).is_err() {
            return Err(AppError::Validation("采集批次 ID 必须是 UUID".into()));
        }
        let captured_at = chrono::DateTime::parse_from_rfc3339(&input.captured_at)
            .map_err(|_| AppError::Validation("采集时间必须是 RFC 3339 时间".into()))?
            .to_rfc3339();
        let url =
            Url::parse(&input.url).map_err(|_| AppError::Validation("来源 URL 无效".into()))?;
        let host = url.host_str().unwrap_or_default();
        let segments = url
            .path_segments()
            .map(|parts| parts.collect::<Vec<_>>())
            .unwrap_or_default();
        let (host_matches, route_matches) = match input.provider.as_str() {
            "chatgpt" => (
                matches!(host, "chatgpt.com" | "chat.openai.com"),
                segments.iter().any(|segment| *segment == input.external_id),
            ),
            "claude" => (
                host == "claude.ai",
                segments
                    .windows(2)
                    .any(|pair| pair[0] == "chat" && pair[1] == input.external_id),
            ),
            "deepseek" => (
                host == "chat.deepseek.com",
                segments
                    .windows(4)
                    .any(|parts| parts == ["a", "chat", "s", input.external_id.as_str()]),
            ),
            "gemini" => (
                host == "gemini.google.com",
                segments
                    .windows(2)
                    .any(|pair| pair[0] == "app" && pair[1] == input.external_id),
            ),
            _ => (false, false),
        };
        if url.scheme() != "https" || !host_matches || !route_matches {
            return Err(AppError::Validation(
                "来源 URL 域名、平台和对话 ID 不匹配".into(),
            ));
        }
        if input.messages.is_empty() || input.messages.len() > 64 {
            return Err(AppError::Validation(
                "每个采集批次必须包含 1 到 64 条消息".into(),
            ));
        }
        if input.expected_message_count < input.messages.len() as i64
            || input.expected_message_count > 1_000_000
        {
            return Err(AppError::Validation("对话总消息数量声明无效".into()));
        }

        let mut item_ids = HashSet::new();
        let mut total_bytes = 0_usize;
        for item in &input.messages {
            if item.external_id.trim().is_empty() || item.external_id.len() > 256 {
                return Err(AppError::Validation("消息来源 ID 无效".into()));
            }
            if !matches!(item.role.as_str(), "user" | "assistant") {
                return Err(AppError::Validation(
                    "消息角色只允许 user 或 assistant".into(),
                ));
            }
            if item.ordinal < 0 {
                return Err(AppError::Validation("消息顺序不能为负数".into()));
            }
            if item.content.trim().is_empty() || item.content.len() > 32_000_000 {
                return Err(AppError::Validation(
                    "消息内容不能为空且不能超过 32 MB".into(),
                ));
            }
            if !item_ids.insert(item.external_id.as_str()) {
                return Err(AppError::Validation("同一采集批次包含重复消息 ID".into()));
            }
            total_bytes = total_bytes.saturating_add(item.content.len());
            if total_bytes > 700_000 && !input.parser_version.contains("-export-") {
                return Err(AppError::Validation("单个采集批次内容超过 700 KB".into()));
            }
        }

        let now = self.clock.now_utc().to_rfc3339();
        let record_id;
        {
            let connection = self.connection.lock();
            let transaction = connection.unchecked_transaction()?;
            let existing_record: Option<(String, String, String)> = transaction
                .query_row(
                    "SELECT id,capture_status,parser_version FROM source_records WHERE provider=?1 AND external_id=?2 AND account_id=?3",
                    params![input.provider, input.external_id,account],
                    |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
                )
                .optional()?;
            let verified = existing_record
                .as_ref()
                .is_some_and(|(_, s, p)| s == "complete" && !p.contains("-dom-"));
            transaction.execute(
                "INSERT OR IGNORE INTO source_accounts(id) VALUES(?1)",
                [account],
            )?;
            record_id = existing_record
                .map(|(id, _, _)| id)
                .unwrap_or_else(|| Uuid::new_v4().to_string());

            transaction.execute(
                "INSERT INTO source_records (
                    id, source_type, provider, external_id, source_url, title,
                    parser_version, first_captured_at, last_captured_at,
                    capture_generation, capture_status, content_hash, item_count,
                    created_at, updated_at, account_id
                 ) VALUES (?1,'conversation',?2,?3,?4,?5,?6,?7,?7,?8,'partial','',0,?9,?9,?10)
                 ON CONFLICT(provider,account_id,external_id) DO UPDATE SET
                    capture_generation=excluded.capture_generation,
                    updated_at=excluded.updated_at",
                params![
                    record_id,
                    input.provider,
                    input.external_id,
                    input.url,
                    input.title.trim(),
                    input.parser_version,
                    captured_at,
                    input.generation,
                    now,
                    account
                ],
            )?;

            let actual_id: String = transaction.query_row(
                "SELECT id FROM source_records WHERE provider=?1 AND external_id=?2 AND account_id=?3",
                params![input.provider, input.external_id,account],
                |row| row.get(0),
            )?;

            transaction.execute("DELETE FROM source_record_staging_items WHERE source_record_id=?1 AND generation<>?2 AND julianday(captured_at)<julianday(?3)-1",params![actual_id,input.generation,captured_at])?;
            for item in &input.messages {
                let content_hash = hex::encode(Sha256::digest(item.content.as_bytes()));
                let staging_id: Option<String> = transaction
                    .query_row(
                        "SELECT id FROM source_record_staging_items
                         WHERE source_record_id=?1 AND generation=?2 AND external_item_id=?3",
                        params![actual_id, input.generation, item.external_id],
                        |row| row.get(0),
                    )
                    .optional()?;
                let staging_id = staging_id.unwrap_or_else(|| Uuid::new_v4().to_string());
                let source_timestamp = item.source_timestamp.as_deref().and_then(|value| {
                    chrono::DateTime::parse_from_rfc3339(value)
                        .ok()
                        .map(|parsed| parsed.to_rfc3339())
                });

                transaction.execute(
                    "INSERT INTO source_record_staging_items (
                        id, source_record_id, generation, external_item_id, item_type,
                        role, ordinal, content, content_hash, source_timestamp, captured_at,metadata
                     ) VALUES (?1,?2,?3,?4,'message',?5,?6,?7,?8,?9,?10,?11)
                     ON CONFLICT(source_record_id,generation,external_item_id) DO UPDATE SET
                        role=excluded.role,
                        ordinal=excluded.ordinal,
                        content=excluded.content,
                        content_hash=excluded.content_hash,
                        source_timestamp=excluded.source_timestamp,
                        captured_at=excluded.captured_at,metadata=excluded.metadata",
                    params![
                        staging_id,
                        actual_id,
                        input.generation,
                        item.external_id,
                        item.role,
                        item.ordinal,
                        item.content,
                        content_hash,
                        source_timestamp,
                        captured_at,
                        meta["nodes"][&item.external_id].to_string()
                    ],
                )?;
            }

            if input.complete || input.commit_partial {
                let staged_items = {
                    let mut statement = transaction.prepare(
                        "SELECT id,external_item_id,item_type,role,ordinal,content,content_hash,
                                source_timestamp,captured_at,metadata
                         FROM source_record_staging_items
                         WHERE source_record_id=?1 AND generation=?2
                         ORDER BY ordinal,id",
                    )?;
                    let rows =
                        statement.query_map(params![actual_id, input.generation], |row| {
                            Ok((
                                row.get::<_, String>(0)?,
                                row.get::<_, String>(1)?,
                                row.get::<_, String>(2)?,
                                row.get::<_, String>(3)?,
                                row.get::<_, i64>(4)?,
                                row.get::<_, String>(5)?,
                                row.get::<_, String>(6)?,
                                row.get::<_, Option<String>>(7)?,
                                row.get::<_, String>(8)?,
                                row.get::<_, String>(9)?,
                            ))
                        })?;
                    rows.collect::<Result<Vec<_>, _>>()?
                };

                if staged_items.len() as i64 != input.expected_message_count {
                    return Err(AppError::Validation(format!(
                        "对话采集不完整：预期 {} 条消息，实际收到 {} 条",
                        input.expected_message_count,
                        staged_items.len()
                    )));
                }

                // Older DOM captures used mapping node IDs instead of message IDs.
                if input.complete {
                    for row in &staged_items {
                        let metadata: serde_json::Value = serde_json::from_str(&row.9)?;
                        if let Some(alias) = metadata["alias"].as_str().filter(|a| *a != row.1) {
                            transaction.execute("UPDATE OR IGNORE source_record_items SET external_item_id=?3 WHERE source_record_id=?1 AND external_item_id=?2",params![actual_id,alias,row.1])?;
                            transaction.execute("UPDATE OR IGNORE source_evidence SET locator=?3 WHERE source_record_id=?1 AND locator=?2",params![actual_id,format!("message:{alias}"),format!("message:{}",row.1)])?;
                            transaction.execute("UPDATE source_message_edges SET parent_external=?3 WHERE parent_external=?2 AND item_id IN (SELECT id FROM source_record_items WHERE source_record_id=?1)",params![actual_id,alias,row.1])?;
                        }
                    }
                }
                let order = crate::archive::merge_order(
                    &transaction,
                    &actual_id,
                    staged_items.iter().map(|r| r.1.clone()).collect(),
                    input.complete,
                )?;
                let mut added = false;
                for (
                    staging_id,
                    external_item_id,
                    item_type,
                    role,
                    _ordinal,
                    content,
                    content_hash,
                    source_timestamp,
                    item_captured_at,
                    metadata,
                ) in staged_items
                {
                    let node: serde_json::Value = serde_json::from_str(&metadata)?;
                    let ordinal = order[&external_item_id];
                    let old:Option<(String,String)>=transaction.query_row(
                        "SELECT id,content_hash FROM source_record_items WHERE source_record_id=?1 AND external_item_id=?2",
                        params![actual_id,external_item_id],|r|Ok((r.get(0)?,r.get(1)?))).optional()?;
                    added |= old.is_none();
                    let item_id = old.as_ref().map(|v| v.0.clone()).unwrap_or(staging_id);
                    if let Some((_, hash)) = &old
                        && hash != &content_hash
                    {
                        if verified && input.commit_partial {
                            transaction.execute(
                                "INSERT OR IGNORE INTO source_message_versions VALUES(?1,?2,?3,?4)",
                                params![item_id, content_hash, content, item_captured_at],
                            )?;
                            crate::archive::node_meta(&transaction, &item_id, &node)?;
                            continue;
                        }
                        transaction.execute("INSERT OR IGNORE INTO source_message_versions SELECT id,content_hash,content,captured_at FROM source_record_items WHERE id=?1",[&item_id])?;
                    }
                    transaction.execute(
                        "INSERT INTO source_record_items (
                            id,source_record_id,external_item_id,item_type,role,ordinal,
                            content,content_hash,source_timestamp,captured_at,generation
                         ) VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11)
                         ON CONFLICT(source_record_id,external_item_id) DO UPDATE SET
                            item_type=excluded.item_type,
                            role=excluded.role,
                            ordinal=excluded.ordinal,
                            content=excluded.content,
                            content_hash=excluded.content_hash,
                            source_timestamp=COALESCE(excluded.source_timestamp,source_record_items.source_timestamp),
                            captured_at=excluded.captured_at,
                            generation=excluded.generation",
                        params![
                            item_id,
                            actual_id,
                            external_item_id,
                            item_type,
                            role,
                            ordinal,
                            content,
                            content_hash,
                            source_timestamp,
                            item_captured_at,
                            input.generation
                        ],
                    )?;

                    crate::archive::node_meta(&transaction, &item_id, &node)?;
                    let locator = format!("message:{external_item_id}");
                    let evidence_id: Option<String> = transaction
                        .query_row(
                            "SELECT id FROM source_evidence
                             WHERE source_record_id=?1 AND locator=?2",
                            params![actual_id, locator],
                            |row| row.get(0),
                        )
                        .optional()?;
                    let evidence_id = evidence_id.unwrap_or_else(|| Uuid::new_v4().to_string());
                    let snippet = content.chars().take(400).collect::<String>();
                    transaction.execute(
                        "INSERT INTO source_evidence (
                            id,source_record_id,source_item_id,evidence_type,locator,
                            snippet,content_hash,created_at
                         ) VALUES (?1,?2,?3,'chat_message',?4,?5,?6,?7)
                         ON CONFLICT(source_record_id,locator) DO UPDATE SET
                            source_item_id=excluded.source_item_id,
                            snippet=excluded.snippet,
                            content_hash=excluded.content_hash,
                            created_at=excluded.created_at",
                        params![
                            evidence_id,
                            actual_id,
                            item_id,
                            locator,
                            snippet,
                            content_hash,
                            now
                        ],
                    )?;
                }

                transaction.execute(
                    "DELETE FROM source_record_staging_items
                     WHERE source_record_id=?1 AND generation=?2",
                    params![actual_id, input.generation],
                )?;

                if input.provider == "chatgpt" && input.parser_version.starts_with("chatgpt-dom-") {
                    align_chatgpt_turns(&transaction, &actual_id)?;
                }
                let (content, content_hash, item_count) = transcript(&transaction, &actual_id)?;

                // An older export cannot establish coverage for newer, retained messages.
                let exact_export = input.complete && item_count == input.expected_message_count;
                let preserve = verified && input.commit_partial && !added;
                if !preserve {
                    crate::archive::coverage(&transaction, &actual_id, meta, exact_export)?;
                }
                let capture_status = if exact_export || preserve {
                    "complete"
                } else {
                    "partial"
                };
                transaction.execute(
                    "UPDATE source_records SET source_url=?2,title=?3,parser_version=CASE WHEN ?10 THEN parser_version ELSE ?4 END,
                        first_captured_at=CASE WHEN julianday(?5)<julianday(first_captured_at) THEN ?5 ELSE first_captured_at END,
                        last_captured_at=CASE WHEN julianday(?5)>julianday(last_captured_at) THEN ?5 ELSE last_captured_at END,capture_status=?9,content_hash=?6,
                        item_count=?7,updated_at=?8 WHERE id=?1",
                    params![
                        actual_id,
                        input.url,
                        input.title.trim(),
                        input.parser_version,
                        captured_at,
                        content_hash,
                        item_count,
                        now,
                        capture_status,preserve
                    ],
                )?;
                index_transcript(&transaction, &actual_id, &content)?;
            } else {
                transaction.execute(
                    "UPDATE source_records SET updated_at=?2 WHERE id=?1",
                    params![actual_id, now],
                )?;
            }

            transaction.commit()?;
        }

        self.get_source_record_summary(&record_id)
    }

    fn get_source_record_summary(&self, id: &str) -> AppResult<SourceRecordSummary> {
        let connection = self.connection.lock();
        query_source_record_summary(&connection, id)
    }

    pub fn search_source_records(
        &self,
        query: &str,
        provider: Option<&str>,
        limit: usize,
    ) -> AppResult<Vec<SourceRecordSummary>> {
        self.search_source_page(query, provider, limit, 0)
    }

    pub fn search_source_page(
        &self,
        query: &str,
        provider: Option<&str>,
        limit: usize,
        offset: usize,
    ) -> AppResult<Vec<SourceRecordSummary>> {
        let query = query.trim();
        let provider = provider.unwrap_or("").trim();
        let limit = limit.clamp(1, 100) as i64;
        let connection = self.connection.lock();
        let select = "SELECT sr.id,sr.source_type,sr.provider,sr.external_id,sr.source_url,sr.title,
                             sr.parser_version,sr.last_captured_at,sr.capture_status,sr.item_count,
                             COALESCE((SELECT substr(i.content,1,240) FROM source_record_items i
                                       WHERE i.source_record_id=sr.id ORDER BY i.ordinal,i.id LIMIT 1),''),
                             sr.content_hash,sr.account_id
                      FROM source_records sr";

        if query.is_empty() {
            let mut statement = connection.prepare(&format!(
                "{select}
                 WHERE sr.source_type='conversation' AND sr.capture_status IN ('complete','partial') AND sr.item_count>0
                   AND (?1='' OR sr.provider=?1)
                 ORDER BY sr.last_captured_at DESC,sr.id LIMIT ?2 OFFSET ?3"
            ))?;
            let rows =
                statement.query_map(params![provider, limit, offset], map_source_record_summary)?;
            return Ok(rows.collect::<Result<Vec<_>, _>>()?);
        }

        let like_query = format!("%{query}%");
        let fts_query = query
            .split_whitespace()
            .map(|token| format!("\"{}\"*", token.replace('"', "\"\"")))
            .collect::<Vec<_>>()
            .join(" AND ");
        let mut statement = connection.prepare(&format!(
            "{select}
             WHERE sr.source_type='conversation' AND sr.capture_status IN ('complete','partial') AND sr.item_count>0
               AND (?1='' OR sr.provider=?1)
               AND (sr.title LIKE ?2 OR sr.provider LIKE ?2
                    OR EXISTS (
                      SELECT 1 FROM source_record_items i
                      WHERE i.source_record_id=sr.id AND i.content LIKE ?2
                    )
                    OR sr.id IN (
                      SELECT record_id FROM source_records_fts
                      WHERE source_records_fts MATCH ?3
                    ))
             ORDER BY sr.last_captured_at DESC,sr.id LIMIT ?4 OFFSET ?5"
        ))?;
        let rows = statement.query_map(
            params![provider, like_query, fts_query, limit, offset],
            map_source_record_summary,
        )?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn get_source_record(&self, id: &str) -> AppResult<SourceRecordDetail> {
        let connection = self.connection.lock();
        let record = query_source_record_summary(&connection, id)?;
        let mut item_statement = connection.prepare(
            "SELECT id,external_item_id,item_type,role,ordinal,content,source_timestamp,captured_at
             FROM source_record_items WHERE source_record_id=?1 ORDER BY ordinal,id",
        )?;
        let items = item_statement
            .query_map(params![id], |row| {
                Ok(SourceRecordItem {
                    id: row.get(0)?,
                    external_id: row.get(1)?,
                    item_type: row.get(2)?,
                    role: row.get(3)?,
                    ordinal: row.get(4)?,
                    content: row.get(5)?,
                    source_timestamp: row.get(6)?,
                    captured_at: row.get(7)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;

        let mut evidence_statement = connection.prepare(
            "SELECT id,source_item_id,evidence_type,locator,snippet,content_hash,created_at
             FROM source_evidence WHERE source_record_id=?1 ORDER BY created_at,locator",
        )?;
        let evidence = evidence_statement
            .query_map(params![id], |row| {
                Ok(SourceEvidence {
                    id: row.get(0)?,
                    item_id: row.get(1)?,
                    evidence_type: row.get(2)?,
                    locator: row.get(3)?,
                    snippet: row.get(4)?,
                    content_hash: row.get(5)?,
                    created_at: row.get(6)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;

        Ok(SourceRecordDetail {
            archive: crate::archive::detail(&connection, id)?,
            record,
            items,
            evidence,
        })
    }

    pub fn delete_source_record(&self, id: &str) -> AppResult<()> {
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        transaction.execute(
            "DELETE FROM source_records_fts WHERE record_id=?1",
            params![id],
        )?;
        let pending=transaction.prepare(
            "SELECT a.id FROM source_message_assets a JOIN source_record_items i ON a.item_id=i.id
             WHERE i.source_record_id=?1 AND a.hash IS NULL")?.query_map([id],|r|r.get::<_,String>(0))?.collect::<Result<Vec<_>,_>>()?;
        transaction.execute(
            "DELETE FROM source_conversation_index WHERE (external_id,job_id) IN
            (SELECT s.external_id,j.id FROM source_records s JOIN source_sync_jobs j ON
            j.provider=s.provider AND j.account_id=s.account_id WHERE s.id=?1)",
            [id],
        )?;
        let deleted = transaction.execute("DELETE FROM source_records WHERE id=?1", params![id])?;
        if deleted == 0 {
            return Err(AppError::NotFound(id.into()));
        }
        let hashes = self.remove_orphan_assets(&transaction)?;
        transaction.commit()?;
        self.cleanup_assets(&connection, hashes)?;
        for link in pending {
            if let Ok(uuid) = Uuid::parse_str(&link) {
                let path = self.asset_dir.join(format!("pending-{uuid}"));
                if path.exists() {
                    std::fs::remove_dir_all(path)?
                }
            }
        }
        Ok(())
    }
}

fn map_source_record_summary(row: &rusqlite::Row<'_>) -> rusqlite::Result<SourceRecordSummary> {
    Ok(SourceRecordSummary {
        id: row.get(0)?,
        source_type: row.get(1)?,
        provider: row.get(2)?,
        external_id: row.get(3)?,
        url: row.get(4)?,
        title: row.get(5)?,
        parser_version: row.get(6)?,
        captured_at: row.get(7)?,
        status: row.get(8)?,
        item_count: row.get(9)?,
        preview: row.get(10)?,
        content_hash: row.get(11)?,
        account_id: row.get(12)?,
    })
}

fn query_source_record_summary(
    connection: &Connection,
    id: &str,
) -> AppResult<SourceRecordSummary> {
    connection
        .query_row(
            "SELECT sr.id,sr.source_type,sr.provider,sr.external_id,sr.source_url,sr.title,
                    sr.parser_version,sr.last_captured_at,sr.capture_status,sr.item_count,
                    COALESCE((SELECT substr(i.content,1,240) FROM source_record_items i
                              WHERE i.source_record_id=sr.id ORDER BY i.ordinal,i.id LIMIT 1),''),
                    sr.content_hash,sr.account_id
             FROM source_records sr WHERE sr.id=?1",
            params![id],
            |row| {
                Ok(SourceRecordSummary {
                    id: row.get(0)?,
                    source_type: row.get(1)?,
                    provider: row.get(2)?,
                    external_id: row.get(3)?,
                    url: row.get(4)?,
                    title: row.get(5)?,
                    parser_version: row.get(6)?,
                    captured_at: row.get(7)?,
                    status: row.get(8)?,
                    item_count: row.get(9)?,
                    preview: row.get(10)?,
                    content_hash: row.get(11)?,
                    account_id: row.get(12)?,
                })
            },
        )
        .optional()?
        .ok_or_else(|| AppError::NotFound(id.into()))
}

fn transcript(transaction: &Connection, actual_id: &str) -> AppResult<(String, String, i64)> {
    let mut statement = transaction.prepare(
        "SELECT role,ordinal,content FROM source_record_items
                         WHERE source_record_id=?1 ORDER BY ordinal,id",
    )?;
    let rows = statement.query_map(params![actual_id], |row| {
        Ok((
            row.get::<_, String>(0)?,
            row.get::<_, i64>(1)?,
            row.get::<_, String>(2)?,
        ))
    })?;
    let mut content = String::new();
    let mut hasher = Sha256::new();
    let mut count = 0_i64;
    for row in rows {
        let (role, ordinal, text) = row?;
        hasher.update(role.as_bytes());
        hasher.update(ordinal.to_le_bytes());
        hasher.update(text.as_bytes());
        content.push_str(&role);
        content.push_str(": ");
        content.push_str(&text);
        content.push_str("\n\n");
        count += 1;
    }
    Ok((content, hex::encode(hasher.finalize()), count))
}
fn index_transcript(transaction: &Connection, actual_id: &str, content: &str) -> AppResult<()> {
    transaction.execute(
        "DELETE FROM source_records_fts WHERE record_id=?1",
        params![actual_id],
    )?;
    transaction.execute(
        "INSERT INTO source_records_fts(record_id,title,provider,content)
                     SELECT id,title,provider,?2 FROM source_records WHERE id=?1",
        params![actual_id, content],
    )?;
    Ok(())
}

// A virtualized ChatGPT page can mount an answer many windows after its question.
// Only regroup unbranched transcripts with unambiguous turn keys. User order is
// authoritative. Unpaired/non-turn items remain in their relative positions instead
// of aborting regrouping for the entire transcript.
fn align_chatgpt_turns(c: &Connection, id: &str) -> AppResult<bool> {
    let mut stmt = c.prepare(
        "SELECT i.id,i.external_item_id,i.role,coalesce(e.active,1),e.parent_external
         FROM source_record_items i LEFT JOIN source_message_edges e ON e.item_id=i.id
         WHERE i.source_record_id=?1 ORDER BY i.ordinal,i.id",
    )?;
    let nodes = stmt
        .query_map([id], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, bool>(3)?,
                r.get::<_, Option<String>>(4)?,
            ))
        })?
        .collect::<Result<Vec<_>, _>>()?;
    let mut question_turns = HashSet::new();
    let mut answers = std::collections::HashMap::new();
    let mut parents = HashSet::new();
    for (index, (_, key, role, active, parent)) in nodes.iter().enumerate() {
        if !active || parent.as_ref().is_some_and(|p| !parents.insert(p)) {
            return Ok(false);
        }
        let Some((turn, suffix)) = key.split_once(':') else {
            continue;
        };
        if turn.is_empty() {
            continue;
        }
        match role.as_str() {
            "user" if suffix == "user" => {
                if !question_turns.insert(turn) {
                    return Ok(false);
                }
            }
            "assistant"
                if suffix == "assistant"
                    || suffix
                        .strip_suffix(":assistant")
                        .is_some_and(|n| n.parse::<u32>().is_ok()) =>
            {
                // Multiple assistant keys on the same turn indicate alternate versions; keep branch order untouched.
                if answers.insert(turn, index).is_some() {
                    return Ok(false);
                }
            }
            _ => {}
        }
    }
    let mut paired_answers = HashSet::new();
    for (&turn, &answer_index) in &answers {
        if question_turns.contains(turn) {
            paired_answers.insert(answer_index);
        }
    }
    if paired_answers.is_empty() {
        return Ok(false);
    }
    let mut sorted = Vec::with_capacity(nodes.len());
    for (index, (_, key, role, _, _)) in nodes.iter().enumerate() {
        if paired_answers.contains(&index) {
            continue;
        }
        sorted.push(index);
        if role == "user"
            && let Some((turn, "user")) = key.split_once(':')
            && let Some(&answer_index) = answers.get(turn)
        {
            sorted.push(answer_index);
        }
    }
    if sorted.len() != nodes.len() || sorted.iter().copied().eq(0..nodes.len()) {
        return Ok(false);
    }
    let mut prev = None;
    for (ordinal, index) in sorted.into_iter().enumerate() {
        let (item, key, _, _, _) = &nodes[index];
        c.execute(
            "UPDATE source_record_items SET ordinal=?2 WHERE id=?1",
            params![item, ordinal],
        )?;
        c.execute(
            "INSERT INTO source_message_edges(item_id,parent_external,active) VALUES(?1,?2,1)
            ON CONFLICT(item_id) DO UPDATE SET parent_external=excluded.parent_external",
            params![item, prev],
        )?;
        prev = Some(key);
    }
    Ok(true)
}

pub(crate) fn repair_v3(c: &Connection) -> AppResult<usize> {
    let tx = c.unchecked_transaction()?;
    let ids=tx.prepare("SELECT id FROM source_records WHERE provider='chatgpt' AND parser_version='chatgpt-dom-v3' AND item_count>0")?
        .query_map([],|r|r.get::<_,String>(0))?.collect::<Result<Vec<_>,_>>()?;
    // v3 represented a specific inline ChatGPT UI icon as a downloaded picture.
    // Match its exact digest, never arbitrary small SVGs. Keep the encrypted blob
    // and reuse this link for manual recovery until an actual image is observed.
    tx.execute(
        "UPDATE source_message_assets
         SET hash=NULL, asset_key='v3-unresolved-image', name='图片附件', mime='',
             reason='旧版仅捕获了界面图标，请重新收录或手动补齐原图'
         WHERE kind='image' AND mime LIKE 'image/svg+xml%' AND hash=?1
           AND item_id IN (
             SELECT i.id FROM source_record_items i JOIN source_records r ON r.id=i.source_record_id
             WHERE r.provider='chatgpt' AND r.parser_version='chatgpt-dom-v3'
               AND instr(i.content,'[图片附件]')>0
           ) AND NOT EXISTS (
             SELECT 1 FROM source_message_assets other
             WHERE other.item_id=source_message_assets.item_id
               AND other.kind='image' AND other.id<>source_message_assets.id
           )",
        ["4a540797d4d5e543f6934102b69d063ee2aa7568c575763ad921281ba3ee1ccc"],
    )?;
    let mut changed = 0;
    for id in ids {
        if align_chatgpt_turns(&tx, &id)? {
            let (text, hash, _) = transcript(&tx, &id)?;
            tx.execute(
                "UPDATE source_records SET content_hash=?2 WHERE id=?1",
                params![id, hash],
            )?;
            index_transcript(&tx, &id, &text)?;
            changed += 1;
        }
    }
    tx.execute("UPDATE source_records SET first_captured_at=last_captured_at,last_captured_at=first_captured_at
        WHERE julianday(last_captured_at)<julianday(first_captured_at)",[])?;
    tx.commit()?;
    Ok(changed)
}
