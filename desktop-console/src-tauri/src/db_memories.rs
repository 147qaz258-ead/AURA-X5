//! Personal memory library, candidate extraction, review workflow, and FTS indexing.
use rusqlite::{Connection, OptionalExtension, Row, params};
use uuid::Uuid;

use crate::{
    db::Database,
    domain::{
        MemoryCounts, MemoryCreateInput, MemoryDetail, MemoryDuplicateMatch,
        MemoryExtractionReport, MemoryRecord, MemoryReviewInput, MemoryRevision, MemorySource,
        MemorySourceLinkInput, MemorySummary, MemoryUpdateInput,
    },
    error::{AppError, AppResult},
    memory_extractor::{
        EXTRACTION_METHOD_RULES, EXTRACTION_MODEL_RULES, EXTRACTION_PROMPT_VERSION,
        compute_candidate_fingerprint, extract_candidates_from_source, text_similarity_percent,
    },
};

impl Database {
    pub fn list_memories(
        &self,
        query: &str,
        memory_type: Option<&str>,
        status: Option<&str>,
        limit: usize,
    ) -> AppResult<Vec<MemorySummary>> {
        let query = query.trim();
        let memory_type = memory_type.unwrap_or("").trim();
        let status = status.unwrap_or("active").trim();
        if !matches!(
            status,
            "active" | "pending_review" | "archived" | "rejected" | "all"
        ) {
            return Err(AppError::Validation("记忆状态筛选无效".into()));
        }
        if !memory_type.is_empty() && !valid_memory_type(memory_type) {
            return Err(AppError::Validation("记忆类型筛选无效".into()));
        }
        let like_query = format!("%{query}%");
        let fts_query = query
            .split_whitespace()
            .map(|token| format!("\"{}\"*", token.replace('"', "\"\"")))
            .collect::<Vec<_>>()
            .join(" AND ");
        let connection = self.connection.lock();
        let mut statement = connection.prepare(
            "SELECT m.id,m.title,m.memory_type,m.status,m.review_status,m.confidence,m.project_name,
                    m.extraction_method,m.extraction_model,m.prompt_version,m.revision,
                    m.created_at,m.updated_at,
                    (SELECT count(*) FROM memory_sources ms WHERE ms.memory_id=m.id),
                    substr(m.content,1,240)
             FROM memories m
             WHERE (
                    ?1='all'
                    OR (?1='active' AND m.status='active' AND m.review_status IN ('user_authored','confirmed'))
                    OR (?1='pending_review' AND m.status='pending_review' AND m.review_status='pending_review')
                    OR (?1='archived' AND m.status='archived' AND m.review_status!='rejected')
                    OR (?1='rejected' AND m.review_status='rejected')
                   )
               AND (?2='' OR m.memory_type=?2)
               AND (?3='' OR m.title LIKE ?4 OR m.content LIKE ?4
                    OR COALESCE(m.project_name,'') LIKE ?4
                    OR m.id IN (SELECT memory_id FROM memories_fts WHERE memories_fts MATCH ?5)
                    OR EXISTS(SELECT 1 FROM memory_sources ms WHERE ms.memory_id=m.id
                              AND (ms.snippet LIKE ?4 OR ms.source_title LIKE ?4)))
             ORDER BY m.updated_at DESC LIMIT ?6",
        )?;
        let rows = statement.query_map(
            params![
                status,
                memory_type,
                query,
                like_query,
                fts_query,
                limit.clamp(1, 200) as i64
            ],
            map_memory_summary,
        )?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    /// Strictly returns only user-authored or user-confirmed active memories.
    /// Unreviewed (`pending_review`) and rejected candidates are never exposed to Agents.
    pub fn list_effective_memories(
        &self,
        query: &str,
        memory_type: Option<&str>,
        limit: usize,
    ) -> AppResult<Vec<MemorySummary>> {
        self.list_memories(query, memory_type, Some("active"), limit)
    }

    pub fn memory_counts(&self) -> AppResult<MemoryCounts> {
        let connection = self.connection.lock();
        let pending_review: i64 = connection.query_row(
            "SELECT COUNT(*) FROM memories WHERE status='pending_review' AND review_status='pending_review'",
            [],
            |row| row.get(0),
        )?;
        let active: i64 = connection.query_row(
            "SELECT COUNT(*) FROM memories WHERE status='active' AND review_status IN ('user_authored','confirmed')",
            [],
            |row| row.get(0),
        )?;
        let archived: i64 = connection.query_row(
            "SELECT COUNT(*) FROM memories WHERE status='archived' AND review_status!='rejected'",
            [],
            |row| row.get(0),
        )?;
        let rejected: i64 = connection.query_row(
            "SELECT COUNT(*) FROM memories WHERE review_status='rejected'",
            [],
            |row| row.get(0),
        )?;
        Ok(MemoryCounts {
            pending_review,
            active,
            archived,
            rejected,
        })
    }

    pub fn get_memory(&self, id: &str) -> AppResult<MemoryDetail> {
        let connection = self.connection.lock();
        let memory = query_memory_record(&connection, id)?;
        let mut source_statement = connection.prepare(
            "SELECT id,source_record_id,source_item_id,source_provider,source_title,source_url,
                    source_status,source_content_hash,locator,snippet,created_at
             FROM memory_sources WHERE memory_id=?1 ORDER BY created_at,id",
        )?;
        let sources = source_statement
            .query_map(params![id], |row| {
                Ok(MemorySource {
                    id: row.get(0)?,
                    source_record_id: row.get(1)?,
                    source_item_id: row.get(2)?,
                    provider: row.get(3)?,
                    title: row.get(4)?,
                    url: row.get(5)?,
                    status: row.get(6)?,
                    content_hash: row.get(7)?,
                    locator: row.get(8)?,
                    snippet: row.get(9)?,
                    created_at: row.get(10)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;
        let mut revision_statement = connection.prepare(
            "SELECT revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
             FROM memory_revisions WHERE memory_id=?1 ORDER BY revision DESC LIMIT 30",
        )?;
        let revisions = revision_statement
            .query_map(params![id], |row| {
                Ok(MemoryRevision {
                    revision: row.get(0)?,
                    title: row.get(1)?,
                    content: row.get(2)?,
                    memory_type: row.get(3)?,
                    status: row.get(4)?,
                    review_status: row.get(5)?,
                    confidence: row.get(6)?,
                    project_name: row.get(7)?,
                    changed_at: row.get(8)?,
                    change_reason: row.get(9)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;
        let possible_duplicates = find_possible_duplicates(&connection, &memory)?;
        Ok(MemoryDetail {
            memory,
            sources,
            revisions,
            possible_duplicates,
        })
    }

    pub fn create_memory(&self, input: &MemoryCreateInput) -> AppResult<MemoryDetail> {
        validate_memory_fields(
            &input.title,
            &input.content,
            &input.memory_type,
            "active",
            &input.confidence,
            input.project_name.as_deref(),
        )?;
        if input.source_item_id.is_some() && input.source_record_id.is_none() {
            return Err(AppError::Validation(
                "消息级来源必须同时指定对话归档 ID".into(),
            ));
        }
        let id = Uuid::new_v4().to_string();
        let now = self.clock.now_utc().to_rfc3339();
        let fingerprint = compute_candidate_fingerprint(input.content.trim());
        let project_name = input
            .project_name
            .as_deref()
            .filter(|value| !value.trim().is_empty());
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        transaction.execute(
            "INSERT INTO memories(
                id,title,content,memory_type,status,confidence,review_status,project_name,
                extraction_method,extraction_model,prompt_version,candidate_fingerprint,
                revision,created_at,updated_at
             ) VALUES(?1,?2,?3,?4,'active',?5,'user_authored',?6,'manual',NULL,NULL,?7,1,?8,?8)",
            params![
                id,
                input.title.trim(),
                input.content.trim(),
                input.memory_type,
                input.confidence,
                project_name,
                fingerprint,
                now
            ],
        )?;
        transaction.execute(
            "INSERT INTO memory_revisions(
                id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
             ) VALUES(?1,?2,1,?3,?4,?5,'active','user_authored',?6,?7,?8,'创建记忆')",
            params![
                Uuid::new_v4().to_string(),
                id,
                input.title.trim(),
                input.content.trim(),
                input.memory_type,
                input.confidence,
                project_name,
                now
            ],
        )?;
        if let Some(source_record_id) = input.source_record_id.as_deref() {
            insert_memory_source(
                &transaction,
                &id,
                source_record_id,
                input.source_item_id.as_deref(),
                &now,
            )?;
        }
        rebuild_memory_fts(&transaction, &id)?;
        transaction.commit()?;
        drop(connection);
        self.get_memory(&id)
    }

    pub fn update_memory(&self, input: &MemoryUpdateInput) -> AppResult<MemoryDetail> {
        validate_memory_fields(
            &input.title,
            &input.content,
            &input.memory_type,
            &input.status,
            &input.confidence,
            input.project_name.as_deref(),
        )?;
        if input.expected_revision < 1 {
            return Err(AppError::Validation("记忆版本号无效".into()));
        }
        let now = self.clock.now_utc().to_rfc3339();
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let current: Option<(i64, String)> = transaction
            .query_row(
                "SELECT revision,review_status FROM memories WHERE id=?1",
                params![input.id],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()?;
        let (current_revision, current_review_status) =
            current.ok_or_else(|| AppError::NotFound(input.id.clone()))?;
        if current_revision != input.expected_revision {
            return Err(AppError::Validation(format!(
                "记忆已在其他位置更新（当前版本 {}，提交版本 {}），请刷新后再编辑。",
                current_revision, input.expected_revision
            )));
        }
        if current_review_status == "pending_review" && input.status == "active" {
            return Err(AppError::Validation(
                "待审核候选必须通过审核确认流程进入有效记忆。".into(),
            ));
        }
        let next_revision = current_revision + 1;
        let project_name = input
            .project_name
            .as_deref()
            .filter(|value| !value.trim().is_empty());
        let fingerprint = compute_candidate_fingerprint(input.content.trim());
        transaction.execute(
            "UPDATE memories SET title=?2,content=?3,memory_type=?4,status=?5,confidence=?6,project_name=?7,candidate_fingerprint=?8,revision=?9,updated_at=?10
             WHERE id=?1 AND revision=?11",
            params![
                input.id,
                input.title.trim(),
                input.content.trim(),
                input.memory_type,
                input.status,
                input.confidence,
                project_name,
                fingerprint,
                next_revision,
                now,
                current_revision
            ],
        )?;
        transaction.execute(
            "INSERT INTO memory_revisions(
                id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
             ) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12)",
            params![
                Uuid::new_v4().to_string(),
                input.id,
                next_revision,
                input.title.trim(),
                input.content.trim(),
                input.memory_type,
                input.status,
                current_review_status,
                input.confidence,
                project_name,
                now,
                input.change_reason.as_deref().unwrap_or("编辑记忆")
            ],
        )?;
        rebuild_memory_fts(&transaction, &input.id)?;
        transaction.commit()?;
        drop(connection);
        self.get_memory(&input.id)
    }

    pub fn extract_memory_candidates(
        &self,
        source_record_id: &str,
    ) -> AppResult<MemoryExtractionReport> {
        let mut source_detail = self.get_source_record(source_record_id)?;
        let edges = &source_detail.archive["edges"];
        source_detail
            .items
            .retain(|item| edges[&item.external_id]["active"] != false);
        let extracted = extract_candidates_from_source(&source_detail);
        let now = self.clock.now_utc().to_rfc3339();

        let mut created_ids = Vec::new();
        let mut skipped_existing_count = 0usize;

        {
            let connection = self.connection.lock();
            let transaction = connection.unchecked_transaction()?;

            for candidate in extracted {
                let already_extracted_from_source: bool = transaction.query_row(
                    "SELECT EXISTS(
                        SELECT 1 FROM memories m
                        JOIN memory_sources ms ON ms.memory_id = m.id
                        WHERE ms.source_record_id = ?1
                          AND m.candidate_fingerprint = ?2
                    )",
                    params![source_record_id, candidate.fingerprint],
                    |row| row.get(0),
                )?;
                if already_extracted_from_source {
                    skipped_existing_count += 1;
                    continue;
                }

                let id = Uuid::new_v4().to_string();
                transaction.execute(
                    "INSERT INTO memories(
                        id,title,content,memory_type,status,confidence,review_status,project_name,
                        extraction_method,extraction_model,prompt_version,candidate_fingerprint,
                        revision,created_at,updated_at
                     ) VALUES(?1,?2,?3,?4,'pending_review',?5,'pending_review',?6,?7,?8,?9,?10,1,?11,?11)",
                    params![
                        id,
                        candidate.title.trim(),
                        candidate.content.trim(),
                        candidate.memory_type,
                        candidate.confidence,
                        candidate.project_name.as_deref(),
                        EXTRACTION_METHOD_RULES,
                        EXTRACTION_MODEL_RULES,
                        EXTRACTION_PROMPT_VERSION,
                        candidate.fingerprint,
                        now
                    ],
                )?;
                transaction.execute(
                    "INSERT INTO memory_revisions(
                        id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
                     ) VALUES(?1,?2,1,?3,?4,?5,'pending_review','pending_review',?6,?7,?8,?9)",
                    params![
                        Uuid::new_v4().to_string(),
                        id,
                        candidate.title.trim(),
                        candidate.content.trim(),
                        candidate.memory_type,
                        candidate.confidence,
                        candidate.project_name.as_deref(),
                        now,
                        format!("自动提炼记忆候选（{} / {}）", EXTRACTION_MODEL_RULES, EXTRACTION_PROMPT_VERSION)
                    ],
                )?;
                insert_memory_source(
                    &transaction,
                    &id,
                    source_record_id,
                    candidate.source_item_id.as_deref(),
                    &now,
                )?;
                rebuild_memory_fts(&transaction, &id)?;
                created_ids.push(id);
            }

            transaction.commit()?;
        }

        let mut candidates = Vec::with_capacity(created_ids.len());
        let mut duplicate_warning_count = 0usize;
        for id in &created_ids {
            let detail = self.get_memory(id)?;
            if !detail.possible_duplicates.is_empty() {
                duplicate_warning_count += 1;
            }
            candidates.push(MemorySummary {
                id: detail.memory.id,
                title: detail.memory.title,
                memory_type: detail.memory.memory_type,
                status: detail.memory.status,
                review_status: detail.memory.review_status,
                confidence: detail.memory.confidence,
                project_name: detail.memory.project_name,
                extraction_method: detail.memory.extraction_method,
                extraction_model: detail.memory.extraction_model,
                prompt_version: detail.memory.prompt_version,
                revision: detail.memory.revision,
                created_at: detail.memory.created_at,
                updated_at: detail.memory.updated_at,
                source_count: detail.memory.source_count,
                preview: detail.memory.content.chars().take(240).collect(),
            });
        }

        Ok(MemoryExtractionReport {
            source_record_id: source_detail.record.id,
            source_title: source_detail.record.title,
            source_provider: source_detail.record.provider,
            source_status: source_detail.record.status,
            extraction_method: EXTRACTION_METHOD_RULES.into(),
            extraction_model: EXTRACTION_MODEL_RULES.into(),
            prompt_version: EXTRACTION_PROMPT_VERSION.into(),
            created_count: candidates.len(),
            skipped_existing_count,
            duplicate_warning_count,
            candidates,
        })
    }

    pub fn review_memory_candidate(&self, input: &MemoryReviewInput) -> AppResult<MemoryDetail> {
        if input.expected_revision < 1 {
            return Err(AppError::Validation("记忆版本号无效".into()));
        }
        if !matches!(
            input.action.as_str(),
            "confirm" | "edit_and_confirm" | "reject" | "merge_into"
        ) {
            return Err(AppError::Validation("不支持的审核操作".into()));
        }

        let now = self.clock.now_utc().to_rfc3339();
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let current = query_memory_record(&transaction, &input.id)?;
        if current.revision != input.expected_revision {
            return Err(AppError::Validation(format!(
                "记忆候选已在其他位置更新（当前版本 {}，提交版本 {}），请刷新后重试。",
                current.revision, input.expected_revision
            )));
        }
        if current.review_status != "pending_review" {
            return Err(AppError::Validation(
                "仅待审核候选可执行审核队列操作。".into(),
            ));
        }

        let result_id = match input.action.as_str() {
            "confirm" => {
                let next_rev = current.revision + 1;
                let reason = input
                    .review_note
                    .as_deref()
                    .filter(|s| !s.trim().is_empty())
                    .unwrap_or("审核确认入库");
                transaction.execute(
                    "UPDATE memories SET status='active', review_status='confirmed', revision=?2, updated_at=?3
                     WHERE id=?1 AND revision=?4",
                    params![current.id, next_rev, now, current.revision],
                )?;
                transaction.execute(
                    "INSERT INTO memory_revisions(
                        id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
                     ) VALUES(?1,?2,?3,?4,?5,?6,'active','confirmed',?7,?8,?9,?10)",
                    params![
                        Uuid::new_v4().to_string(),
                        current.id,
                        next_rev,
                        current.title,
                        current.content,
                        current.memory_type,
                        current.confidence,
                        current.project_name,
                        now,
                        reason
                    ],
                )?;
                rebuild_memory_fts(&transaction, &current.id)?;
                current.id.clone()
            }
            "edit_and_confirm" => {
                let title = input
                    .title
                    .as_deref()
                    .unwrap_or(&current.title)
                    .trim()
                    .to_owned();
                let content = input
                    .content
                    .as_deref()
                    .unwrap_or(&current.content)
                    .trim()
                    .to_owned();
                let memory_type = input
                    .memory_type
                    .as_deref()
                    .unwrap_or(&current.memory_type)
                    .trim()
                    .to_owned();
                let confidence = input
                    .confidence
                    .as_deref()
                    .unwrap_or(&current.confidence)
                    .trim()
                    .to_owned();
                let project_name = match &input.project_name {
                    Some(value) => {
                        let trimmed = value.trim();
                        if trimmed.is_empty() {
                            None
                        } else {
                            Some(trimmed.to_owned())
                        }
                    }
                    None => current.project_name.clone(),
                };
                validate_memory_fields(
                    &title,
                    &content,
                    &memory_type,
                    "active",
                    &confidence,
                    project_name.as_deref(),
                )?;
                let next_rev = current.revision + 1;
                let fingerprint = compute_candidate_fingerprint(&content);
                let reason = input
                    .review_note
                    .as_deref()
                    .filter(|s| !s.trim().is_empty())
                    .unwrap_or("编辑后审核确认");
                transaction.execute(
                    "UPDATE memories SET title=?2,content=?3,memory_type=?4,status='active',review_status='confirmed',
                                         confidence=?5,project_name=?6,candidate_fingerprint=?7,revision=?8,updated_at=?9
                     WHERE id=?1 AND revision=?10",
                    params![
                        current.id,
                        title,
                        content,
                        memory_type,
                        confidence,
                        project_name,
                        fingerprint,
                        next_rev,
                        now,
                        current.revision
                    ],
                )?;
                transaction.execute(
                    "INSERT INTO memory_revisions(
                        id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
                     ) VALUES(?1,?2,?3,?4,?5,?6,'active','confirmed',?7,?8,?9,?10)",
                    params![
                        Uuid::new_v4().to_string(),
                        current.id,
                        next_rev,
                        title,
                        content,
                        memory_type,
                        confidence,
                        project_name,
                        now,
                        reason
                    ],
                )?;
                rebuild_memory_fts(&transaction, &current.id)?;
                current.id.clone()
            }
            "reject" => {
                let next_rev = current.revision + 1;
                let reason = input
                    .review_note
                    .as_deref()
                    .filter(|s| !s.trim().is_empty())
                    .unwrap_or("审核拒绝");
                transaction.execute(
                    "UPDATE memories SET status='archived', review_status='rejected', revision=?2, updated_at=?3
                     WHERE id=?1 AND revision=?4",
                    params![current.id, next_rev, now, current.revision],
                )?;
                transaction.execute(
                    "INSERT INTO memory_revisions(
                        id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
                     ) VALUES(?1,?2,?3,?4,?5,?6,'archived','rejected',?7,?8,?9,?10)",
                    params![
                        Uuid::new_v4().to_string(),
                        current.id,
                        next_rev,
                        current.title,
                        current.content,
                        current.memory_type,
                        current.confidence,
                        current.project_name,
                        now,
                        reason
                    ],
                )?;
                rebuild_memory_fts(&transaction, &current.id)?;
                current.id.clone()
            }
            "merge_into" => {
                let target_id = input
                    .target_memory_id
                    .as_deref()
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .ok_or_else(|| {
                        AppError::Validation("合并候选时必须指定目标有效记忆 ID".into())
                    })?;
                if target_id == current.id {
                    return Err(AppError::Validation("不能将记忆合并到自身".into()));
                }
                let target = query_memory_record(&transaction, target_id)?;
                if target.status != "active"
                    || !matches!(target.review_status.as_str(), "user_authored" | "confirmed")
                {
                    return Err(AppError::Validation(
                        "只能合并到已确认或人工创建的有效记忆中。".into(),
                    ));
                }

                // Preserve both original content and candidate content unless user explicitly supplied merged text.
                let merged_content = match input.merged_content.as_deref().map(str::trim) {
                    Some(explicit) if !explicit.is_empty() => explicit.to_owned(),
                    _ => {
                        if target.content.contains(current.content.trim()) {
                            target.content.clone()
                        } else {
                            format!(
                                "{}\n\n[合并来源补充]\n{}",
                                target.content.trim(),
                                current.content.trim()
                            )
                        }
                    }
                };
                let target_next_rev = target.revision + 1;
                let target_fingerprint = compute_candidate_fingerprint(&merged_content);
                let merge_reason = input
                    .review_note
                    .as_deref()
                    .filter(|s| !s.trim().is_empty())
                    .map(str::to_owned)
                    .unwrap_or_else(|| format!("合并记忆候选：{}", current.title));

                // Copy source snapshots from candidate to target without losing any provenance.
                let mut src_stmt = transaction.prepare(
                    "SELECT source_record_id,source_item_id,source_provider,source_title,source_url,
                            source_status,source_content_hash,locator,snippet,created_at
                     FROM memory_sources WHERE memory_id=?1",
                )?;
                let candidate_sources = src_stmt
                    .query_map(params![current.id], |row| {
                        Ok((
                            row.get::<_, Option<String>>(0)?,
                            row.get::<_, Option<String>>(1)?,
                            row.get::<_, String>(2)?,
                            row.get::<_, String>(3)?,
                            row.get::<_, String>(4)?,
                            row.get::<_, String>(5)?,
                            row.get::<_, String>(6)?,
                            row.get::<_, String>(7)?,
                            row.get::<_, String>(8)?,
                            row.get::<_, String>(9)?,
                        ))
                    })?
                    .collect::<Result<Vec<_>, _>>()?;
                drop(src_stmt);

                for src in candidate_sources {
                    transaction.execute(
                        "INSERT OR IGNORE INTO memory_sources(
                            id,memory_id,source_record_id,source_item_id,source_provider,source_title,source_url,
                            source_status,source_content_hash,locator,snippet,created_at
                         ) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12)",
                        params![
                            Uuid::new_v4().to_string(),
                            target.id,
                            src.0,
                            src.1,
                            src.2,
                            src.3,
                            src.4,
                            src.5,
                            src.6,
                            src.7,
                            src.8,
                            src.9
                        ],
                    )?;
                }

                transaction.execute(
                    "UPDATE memories SET content=?2,candidate_fingerprint=?3,revision=?4,updated_at=?5
                     WHERE id=?1 AND revision=?6",
                    params![
                        target.id,
                        merged_content,
                        target_fingerprint,
                        target_next_rev,
                        now,
                        target.revision
                    ],
                )?;
                transaction.execute(
                    "INSERT INTO memory_revisions(
                        id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
                     ) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12)",
                    params![
                        Uuid::new_v4().to_string(),
                        target.id,
                        target_next_rev,
                        target.title,
                        merged_content,
                        target.memory_type,
                        target.status,
                        target.review_status,
                        target.confidence,
                        target.project_name,
                        now,
                        merge_reason
                    ],
                )?;
                rebuild_memory_fts(&transaction, &target.id)?;

                let cand_next_rev = current.revision + 1;
                transaction.execute(
                    "UPDATE memories SET status='archived', review_status='rejected', revision=?2, updated_at=?3
                     WHERE id=?1 AND revision=?4",
                    params![current.id, cand_next_rev, now, current.revision],
                )?;
                transaction.execute(
                    "INSERT INTO memory_revisions(
                        id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
                     ) VALUES(?1,?2,?3,?4,?5,?6,'archived','rejected',?7,?8,?9,?10)",
                    params![
                        Uuid::new_v4().to_string(),
                        current.id,
                        cand_next_rev,
                        current.title,
                        current.content,
                        current.memory_type,
                        current.confidence,
                        current.project_name,
                        now,
                        format!("已合并至记忆：{} ({})", target.title, target.id)
                    ],
                )?;
                rebuild_memory_fts(&transaction, &current.id)?;
                target.id
            }
            _ => unreachable!(),
        };

        transaction.commit()?;
        drop(connection);
        self.get_memory(&result_id)
    }

    pub fn delete_memory(&self, id: &str) -> AppResult<()> {
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        transaction.execute("DELETE FROM memories_fts WHERE memory_id=?1", params![id])?;
        let deleted = transaction.execute("DELETE FROM memories WHERE id=?1", params![id])?;
        if deleted == 0 {
            return Err(AppError::NotFound(id.into()));
        }
        transaction.commit()?;
        Ok(())
    }

    pub fn link_memory_source(&self, input: &MemorySourceLinkInput) -> AppResult<MemoryDetail> {
        let now = self.clock.now_utc().to_rfc3339();
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let exists: bool = transaction.query_row(
            "SELECT EXISTS(SELECT 1 FROM memories WHERE id=?1)",
            params![input.memory_id],
            |row| row.get(0),
        )?;
        if !exists {
            return Err(AppError::NotFound(input.memory_id.clone()));
        }
        insert_memory_source(
            &transaction,
            &input.memory_id,
            &input.source_record_id,
            input.source_item_id.as_deref(),
            &now,
        )?;
        rebuild_memory_fts(&transaction, &input.memory_id)?;
        transaction.commit()?;
        drop(connection);
        self.get_memory(&input.memory_id)
    }

    pub fn unlink_memory_source(
        &self,
        memory_id: &str,
        source_id: &str,
    ) -> AppResult<MemoryDetail> {
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let deleted = transaction.execute(
            "DELETE FROM memory_sources WHERE id=?1 AND memory_id=?2",
            params![source_id, memory_id],
        )?;
        if deleted == 0 {
            return Err(AppError::NotFound(source_id.into()));
        }
        rebuild_memory_fts(&transaction, memory_id)?;
        transaction.commit()?;
        drop(connection);
        self.get_memory(memory_id)
    }
}

fn valid_memory_type(value: &str) -> bool {
    matches!(
        value,
        "fact"
            | "project"
            | "conversation"
            | "decision"
            | "task"
            | "schedule"
            | "activity"
            | "device_observation"
            | "manual"
    )
}

fn validate_memory_fields(
    title: &str,
    content: &str,
    memory_type: &str,
    status: &str,
    confidence: &str,
    project_name: Option<&str>,
) -> AppResult<()> {
    if title.trim().is_empty() || title.len() > 512 {
        return Err(AppError::Validation(
            "记忆标题不能为空且不能超过 512 字节".into(),
        ));
    }
    if content.trim().is_empty() || content.len() > 1_000_000 {
        return Err(AppError::Validation(
            "记忆内容不能为空且不能超过 1 MB".into(),
        ));
    }
    if !valid_memory_type(memory_type) {
        return Err(AppError::Validation("不支持的记忆类型".into()));
    }
    if !matches!(status, "pending_review" | "active" | "archived") {
        return Err(AppError::Validation("不支持的记忆状态".into()));
    }
    if !matches!(confidence, "high" | "medium" | "low") {
        return Err(AppError::Validation("记忆置信度无效".into()));
    }
    if project_name.is_some_and(|value| value.len() > 256) {
        return Err(AppError::Validation("项目名称不能超过 256 字节".into()));
    }
    Ok(())
}

pub(crate) fn map_memory_summary(row: &Row<'_>) -> rusqlite::Result<MemorySummary> {
    Ok(MemorySummary {
        id: row.get(0)?,
        title: row.get(1)?,
        memory_type: row.get(2)?,
        status: row.get(3)?,
        review_status: row.get(4)?,
        confidence: row.get(5)?,
        project_name: row.get(6)?,
        extraction_method: row.get(7)?,
        extraction_model: row.get(8)?,
        prompt_version: row.get(9)?,
        revision: row.get(10)?,
        created_at: row.get(11)?,
        updated_at: row.get(12)?,
        source_count: row.get(13)?,
        preview: row.get(14)?,
    })
}

pub(crate) fn query_memory_record(connection: &Connection, id: &str) -> AppResult<MemoryRecord> {
    connection
        .query_row(
            "SELECT m.id,m.title,m.content,m.memory_type,m.status,m.review_status,m.confidence,
                    m.project_name,m.extraction_method,m.extraction_model,m.prompt_version,
                    m.revision,m.created_at,m.updated_at,
                    (SELECT count(*) FROM memory_sources ms WHERE ms.memory_id=m.id)
             FROM memories m WHERE m.id=?1",
            params![id],
            |row| {
                Ok(MemoryRecord {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    content: row.get(2)?,
                    memory_type: row.get(3)?,
                    status: row.get(4)?,
                    review_status: row.get(5)?,
                    confidence: row.get(6)?,
                    project_name: row.get(7)?,
                    extraction_method: row.get(8)?,
                    extraction_model: row.get(9)?,
                    prompt_version: row.get(10)?,
                    revision: row.get(11)?,
                    created_at: row.get(12)?,
                    updated_at: row.get(13)?,
                    source_count: row.get(14)?,
                })
            },
        )
        .optional()?
        .ok_or_else(|| AppError::NotFound(id.into()))
}

fn find_possible_duplicates(
    connection: &Connection,
    memory: &MemoryRecord,
) -> AppResult<Vec<MemoryDuplicateMatch>> {
    let target_fp = compute_candidate_fingerprint(&memory.content);
    let target_text = format!("{} {}", memory.title, memory.content);
    let mut statement = connection.prepare(
        "SELECT id,title,content,status,review_status,project_name,candidate_fingerprint
         FROM memories
         WHERE id!=?1 AND review_status!='rejected' AND status!='archived'
         ORDER BY updated_at DESC LIMIT 150",
    )?;
    let rows = statement
        .query_map(params![memory.id], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
                row.get::<_, Option<String>>(5)?,
                row.get::<_, Option<String>>(6)?,
            ))
        })?
        .collect::<Result<Vec<_>, _>>()?;

    let mut matches = Vec::new();
    for (id, title, content, status, review_status, project_name, fp) in rows {
        let same_fp = fp.as_deref() == Some(target_fp.as_str())
            || compute_candidate_fingerprint(&content) == target_fp;
        if same_fp {
            matches.push(MemoryDuplicateMatch {
                memory_id: id,
                title,
                status,
                review_status,
                project_name,
                reason: "正文内容指纹完全一致".into(),
                similarity_percent: 100,
            });
            continue;
        }
        let other_text = format!("{title} {content}");
        let sim = text_similarity_percent(&target_text, &other_text);
        if sim >= 40 {
            matches.push(MemoryDuplicateMatch {
                memory_id: id,
                title,
                status,
                review_status,
                project_name,
                reason: format!("标题与正文高度重合（相似度 {sim}%）"),
                similarity_percent: sim,
            });
        }
    }
    matches.sort_by(|a, b| b.similarity_percent.cmp(&a.similarity_percent));
    matches.truncate(5);
    Ok(matches)
}

pub(crate) fn rebuild_memory_fts(connection: &Connection, memory_id: &str) -> AppResult<()> {
    connection.execute(
        "DELETE FROM memories_fts WHERE memory_id=?1",
        params![memory_id],
    )?;
    connection.execute(
        "INSERT INTO memories_fts(memory_id,title,content,project_name,memory_type,source_context)
         SELECT m.id,m.title,m.content,COALESCE(m.project_name,''),m.memory_type,
                COALESCE((SELECT group_concat(ms.snippet || ' ' || ms.source_title,' ')
                          FROM memory_sources ms WHERE ms.memory_id=m.id),'')
         FROM memories m WHERE m.id=?1",
        params![memory_id],
    )?;
    Ok(())
}

fn insert_memory_source(
    connection: &Connection,
    memory_id: &str,
    source_record_id: &str,
    source_item_id: Option<&str>,
    now: &str,
) -> AppResult<bool> {
    let (provider, title, url, status, content_hash): (String, String, String, String, String) = connection
        .query_row(
            "SELECT provider,title,source_url,capture_status,content_hash FROM source_records WHERE id=?1",
            params![source_record_id],
            |row| Ok((row.get(0)?,row.get(1)?,row.get(2)?,row.get(3)?,row.get(4)?)),
        )
        .optional()?
        .ok_or_else(|| AppError::NotFound(source_record_id.into()))?;

    let (resolved_item_id, locator, snippet) = if let Some(item_id) = source_item_id {
        let snippet: String = connection
            .query_row(
                "SELECT content FROM source_record_items WHERE id=?1 AND source_record_id=?2",
                params![item_id, source_record_id],
                |row| row.get(0),
            )
            .optional()?
            .ok_or_else(|| AppError::NotFound(item_id.into()))?;
        (
            Some(item_id.to_owned()),
            format!("item:{source_record_id}:{item_id}"),
            snippet.chars().take(1200).collect::<String>(),
        )
    } else {
        let snippet: String = connection
            .query_row(
                "SELECT content FROM source_record_items WHERE source_record_id=?1 ORDER BY ordinal,id LIMIT 1",
                params![source_record_id],
                |row| row.get(0),
            )
            .optional()?
            .unwrap_or_default();
        (
            None,
            format!("record:{source_record_id}"),
            snippet.chars().take(1200).collect::<String>(),
        )
    };
    let affected = connection.execute(
        "INSERT OR IGNORE INTO memory_sources(
            id,memory_id,source_record_id,source_item_id,source_provider,source_title,source_url,
            source_status,source_content_hash,locator,snippet,created_at
         ) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12)",
        params![
            Uuid::new_v4().to_string(),
            memory_id,
            source_record_id,
            resolved_item_id,
            provider,
            title,
            url,
            status,
            content_hash,
            locator,
            snippet,
            now
        ],
    )?;
    Ok(affected > 0)
}
