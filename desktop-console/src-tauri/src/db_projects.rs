use std::collections::HashSet;

use rusqlite::{Connection, OptionalExtension, params};
use uuid::Uuid;

use crate::{
    db::{Database, map_memory_summary, query_events, query_memory_record, rebuild_memory_fts},
    domain::{
        MemoryConflictDetail, MemoryConflictResolveInput, MemoryConflictSide, MemorySource,
        MemorySummary, ProjectCreateInput, ProjectEntity, ProjectEntityInput, ProjectGraphDetail,
        ProjectLinkInput, ProjectRecord, ProjectSummary, ProjectTimelineEntry, ProjectUpdateInput,
        SourceRecordSummary, TimelineEvent,
    },
    error::{AppError, AppResult},
    project_graph::{ConflictCandidateMemory, detect_conflicts},
};

fn valid_project_status(status: &str) -> bool {
    matches!(status, "active" | "paused" | "completed" | "archived")
}

fn valid_entity_type(value: &str) -> bool {
    matches!(
        value,
        "person" | "organization" | "device" | "product" | "location"
    )
}

fn valid_target_type(value: &str) -> bool {
    matches!(value, "memory" | "source_record" | "event" | "entity")
}

fn normalize_aliases(input: Option<&[String]>) -> Vec<String> {
    let mut out = Vec::new();
    let mut seen = HashSet::new();
    if let Some(items) = input {
        for raw in items {
            let trimmed = raw.trim();
            if trimmed.is_empty() || trimmed.len() > 128 {
                continue;
            }
            let key = trimmed.to_lowercase();
            if seen.insert(key) {
                out.push(trimmed.to_owned());
            }
        }
    }
    out
}

fn parse_aliases_json(raw: &str) -> Vec<String> {
    serde_json::from_str::<Vec<String>>(raw).unwrap_or_default()
}

fn query_project_record(connection: &Connection, id: &str) -> AppResult<ProjectRecord> {
    connection
        .query_row(
            "SELECT id,name,aliases_json,status,description,goal,created_at,updated_at
             FROM projects WHERE id=?1",
            params![id],
            |row| {
                let aliases_raw: String = row.get(2)?;
                Ok(ProjectRecord {
                    id: row.get(0)?,
                    name: row.get(1)?,
                    aliases: parse_aliases_json(&aliases_raw),
                    status: row.get(3)?,
                    description: row.get(4)?,
                    goal: row.get(5)?,
                    created_at: row.get(6)?,
                    updated_at: row.get(7)?,
                })
            },
        )
        .optional()?
        .ok_or_else(|| AppError::NotFound(id.into()))
}

fn project_name_matches(project: &ProjectRecord, candidate: Option<&str>) -> bool {
    let Some(name) = candidate.map(str::trim).filter(|s| !s.is_empty()) else {
        return false;
    };
    if project.name.eq_ignore_ascii_case(name) {
        return true;
    }
    project
        .aliases
        .iter()
        .any(|alias| alias.eq_ignore_ascii_case(name))
}

fn query_memory_sources(connection: &Connection, memory_id: &str) -> AppResult<Vec<MemorySource>> {
    let mut stmt = connection.prepare(
        "SELECT id,source_record_id,source_item_id,source_provider,source_title,source_url,
                source_status,source_content_hash,locator,snippet,created_at
         FROM memory_sources WHERE memory_id=?1 ORDER BY created_at,id",
    )?;
    let rows = stmt.query_map(params![memory_id], |row| {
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
    })?;
    Ok(rows.collect::<Result<Vec<_>, _>>()?)
}

fn query_project_memories(
    connection: &Connection,
    project: &ProjectRecord,
) -> AppResult<Vec<MemorySummary>> {
    // Include memories explicitly linked by project_id/project_links, OR unlinked memories whose
    // project_name exactly matches this project's name/alias (never overriding a locked link to another project).
    let mut stmt = connection.prepare(
        "SELECT m.id,m.title,m.memory_type,m.status,m.review_status,m.confidence,m.project_name,
                m.extraction_method,m.extraction_model,m.prompt_version,m.revision,
                m.created_at,m.updated_at,
                (SELECT count(*) FROM memory_sources ms WHERE ms.memory_id=m.id),
                substr(m.content,1,240),
                m.project_id
         FROM memories m
         WHERE m.review_status!='rejected'
         ORDER BY m.updated_at DESC LIMIT 300",
    )?;

    let mut linked_ids = HashSet::new();
    let mut link_stmt = connection.prepare(
        "SELECT target_id FROM project_links WHERE project_id=?1 AND target_type='memory'",
    )?;
    for id in link_stmt.query_map(params![project.id], |row| row.get::<_, String>(0))? {
        linked_ids.insert(id?);
    }

    let mut locked_other_ids = HashSet::new();
    let mut other_stmt = connection.prepare(
        "SELECT target_id FROM project_links WHERE project_id!=?1 AND target_type='memory' AND locked=1",
    )?;
    for id in other_stmt.query_map(params![project.id], |row| row.get::<_, String>(0))? {
        locked_other_ids.insert(id?);
    }

    let mut results = Vec::new();
    let rows = stmt.query_map([], |row| {
        let summary = map_memory_summary(row)?;
        let project_id: Option<String> = row.get(15)?;
        Ok((summary, project_id))
    })?;
    for row in rows {
        let (summary, mem_project_id) = row?;
        let explicit = mem_project_id.as_deref() == Some(project.id.as_str())
            || linked_ids.contains(&summary.id);
        let exact_name_fallback = mem_project_id.is_none()
            && !locked_other_ids.contains(&summary.id)
            && project_name_matches(project, summary.project_name.as_deref());
        if explicit || exact_name_fallback {
            results.push(summary);
        }
    }
    Ok(results)
}

fn query_project_sources(
    connection: &Connection,
    project: &ProjectRecord,
    memory_ids: &[String],
) -> AppResult<Vec<SourceRecordSummary>> {
    let mut source_ids = HashSet::new();
    let mut link_stmt = connection.prepare(
        "SELECT target_id FROM project_links WHERE project_id=?1 AND target_type='source_record'",
    )?;
    for id in link_stmt.query_map(params![project.id], |row| row.get::<_, String>(0))? {
        source_ids.insert(id?);
    }
    for memory_id in memory_ids {
        let mut ms_stmt = connection.prepare(
            "SELECT source_record_id FROM memory_sources WHERE memory_id=?1 AND source_record_id IS NOT NULL",
        )?;
        for sid in ms_stmt.query_map(params![memory_id], |row| row.get::<_, String>(0))? {
            source_ids.insert(sid?);
        }
    }
    if source_ids.is_empty() {
        return Ok(Vec::new());
    }

    let mut results = Vec::new();
    let mut stmt = connection.prepare(
        "SELECT sr.id,sr.source_type,sr.provider,sr.external_id,sr.source_url,sr.title,
                sr.parser_version,sr.last_captured_at,sr.capture_status,sr.item_count,
                COALESCE((SELECT substr(sri.content,1,200) FROM source_record_items sri
                          WHERE sri.source_record_id=sr.id ORDER BY sri.ordinal LIMIT 1),''),
                sr.content_hash,sr.account_id
         FROM source_records sr
         WHERE sr.id=?1",
    )?;
    for sid in source_ids {
        if let Some(summary) = stmt
            .query_row(params![sid], |row| {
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
            })
            .optional()?
        {
            results.push(summary);
        }
    }
    results.sort_by(|a, b| b.captured_at.cmp(&a.captured_at));
    Ok(results)
}

fn query_project_events(
    connection: &Connection,
    project: &ProjectRecord,
) -> AppResult<Vec<TimelineEvent>> {
    let mut linked_ids = HashSet::new();
    let mut link_stmt = connection.prepare(
        "SELECT target_id FROM project_links WHERE project_id=?1 AND target_type='event'",
    )?;
    for id in link_stmt.query_map(params![project.id], |row| row.get::<_, String>(0))? {
        linked_ids.insert(id?);
    }

    let mut locked_other = HashSet::new();
    let mut other_stmt = connection.prepare(
        "SELECT target_id FROM project_links WHERE project_id!=?1 AND target_type='event' AND locked=1",
    )?;
    for id in other_stmt.query_map(params![project.id], |row| row.get::<_, String>(0))? {
        locked_other.insert(id?);
    }

    let all_events = query_events(connection, "e.deleted_at IS NULL", [])?;
    let mut matched: Vec<TimelineEvent> = all_events
        .into_iter()
        .filter(|ev| {
            linked_ids.contains(&ev.id)
                || (!locked_other.contains(&ev.id)
                    && project_name_matches(project, ev.project.as_deref()))
        })
        .collect();
    matched.sort_by(|a, b| b.date.cmp(&a.date).then_with(|| b.start.cmp(&a.start)));
    Ok(matched)
}

fn query_project_entities(
    connection: &Connection,
    project_id: &str,
) -> AppResult<Vec<ProjectEntity>> {
    let mut stmt = connection.prepare(
        "SELECT e.id,e.entity_type,e.canonical_name,e.notes,pl.relation_type,e.created_at
         FROM project_links pl
         JOIN entities e ON e.id = pl.target_id
         WHERE pl.project_id=?1 AND pl.target_type='entity'
         ORDER BY e.entity_type, e.canonical_name",
    )?;
    let rows = stmt.query_map(params![project_id], |row| {
        Ok(ProjectEntity {
            id: row.get(0)?,
            entity_type: row.get(1)?,
            canonical_name: row.get(2)?,
            notes: row.get(3)?,
            relation_type: row.get(4)?,
            created_at: row.get(5)?,
        })
    })?;
    Ok(rows.collect::<Result<Vec<_>, _>>()?)
}

fn build_conflict_detail(
    connection: &Connection,
    row: &(
        String,
        Option<String>,
        String,
        String,
        String,
        String,
        Option<String>,
        String,
        Option<String>,
    ),
) -> AppResult<Option<MemoryConflictDetail>> {
    let Ok(mem_a) = query_memory_record(connection, &row.2) else {
        return Ok(None);
    };
    let Ok(mem_b) = query_memory_record(connection, &row.3) else {
        return Ok(None);
    };
    let sources_a = query_memory_sources(connection, &mem_a.id)?;
    let sources_b = query_memory_sources(connection, &mem_b.id)?;
    Ok(Some(MemoryConflictDetail {
        id: row.0.clone(),
        project_id: row.1.clone(),
        conflict_reason: row.4.clone(),
        status: row.5.clone(),
        resolution_note: row.6.clone(),
        detected_at: row.7.clone(),
        resolved_at: row.8.clone(),
        memory_a: MemoryConflictSide {
            id: mem_a.id,
            title: mem_a.title,
            content: mem_a.content,
            memory_type: mem_a.memory_type,
            status: mem_a.status,
            review_status: mem_a.review_status,
            confidence: mem_a.confidence,
            updated_at: mem_a.updated_at,
            sources: sources_a,
        },
        memory_b: MemoryConflictSide {
            id: mem_b.id,
            title: mem_b.title,
            content: mem_b.content,
            memory_type: mem_b.memory_type,
            status: mem_b.status,
            review_status: mem_b.review_status,
            confidence: mem_b.confidence,
            updated_at: mem_b.updated_at,
            sources: sources_b,
        },
    }))
}

fn query_project_conflicts(
    connection: &Connection,
    project_id: Option<&str>,
) -> AppResult<Vec<MemoryConflictDetail>> {
    let mut raw_rows = Vec::new();
    if let Some(pid) = project_id {
        let mut stmt = connection.prepare(
            "SELECT id,project_id,memory_a_id,memory_b_id,conflict_reason,status,resolution_note,detected_at,resolved_at
             FROM memory_conflicts
             WHERE project_id=?1
             ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, detected_at DESC",
        )?;
        for item in stmt.query_map(params![pid], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, Option<String>>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
                row.get::<_, String>(5)?,
                row.get::<_, Option<String>>(6)?,
                row.get::<_, String>(7)?,
                row.get::<_, Option<String>>(8)?,
            ))
        })? {
            raw_rows.push(item?);
        }
    } else {
        let mut stmt = connection.prepare(
            "SELECT id,project_id,memory_a_id,memory_b_id,conflict_reason,status,resolution_note,detected_at,resolved_at
             FROM memory_conflicts
             ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, detected_at DESC LIMIT 100",
        )?;
        for item in stmt.query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, Option<String>>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
                row.get::<_, String>(5)?,
                row.get::<_, Option<String>>(6)?,
                row.get::<_, String>(7)?,
                row.get::<_, Option<String>>(8)?,
            ))
        })? {
            raw_rows.push(item?);
        }
    }

    let mut details = Vec::new();
    for row in &raw_rows {
        if let Some(detail) = build_conflict_detail(connection, row)? {
            details.push(detail);
        }
    }
    Ok(details)
}

impl Database {
    pub fn list_projects(&self, status: Option<&str>) -> AppResult<Vec<ProjectSummary>> {
        let status = status.unwrap_or("all").trim();
        if status != "all" && !valid_project_status(status) {
            return Err(AppError::Validation("项目状态筛选无效".into()));
        }
        let connection = self.connection.lock();
        let mut stmt = connection.prepare(
            "SELECT id,name,aliases_json,status,description,goal,created_at,updated_at
             FROM projects
             WHERE (?1='all' OR status=?1)
             ORDER BY updated_at DESC",
        )?;
        let records = stmt
            .query_map(params![status], |row| {
                let aliases_raw: String = row.get(2)?;
                Ok(ProjectRecord {
                    id: row.get(0)?,
                    name: row.get(1)?,
                    aliases: parse_aliases_json(&aliases_raw),
                    status: row.get(3)?,
                    description: row.get(4)?,
                    goal: row.get(5)?,
                    created_at: row.get(6)?,
                    updated_at: row.get(7)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;

        let mut summaries = Vec::with_capacity(records.len());
        for project in records {
            let memories = query_project_memories(&connection, &project)?;
            let memory_ids: Vec<String> = memories.iter().map(|m| m.id.clone()).collect();
            let sources = query_project_sources(&connection, &project, &memory_ids)?;
            let events = query_project_events(&connection, &project)?;
            let entities = query_project_entities(&connection, &project.id)?;
            let open_conflict_count: i64 = connection.query_row(
                "SELECT COUNT(*) FROM memory_conflicts WHERE project_id=?1 AND status='open'",
                params![project.id],
                |row| row.get(0),
            )?;
            summaries.push(ProjectSummary {
                id: project.id,
                name: project.name,
                aliases: project.aliases,
                status: project.status,
                description: project.description,
                goal: project.goal,
                created_at: project.created_at,
                updated_at: project.updated_at,
                memory_count: memories.len() as i64,
                source_record_count: sources.len() as i64,
                event_count: events.len() as i64,
                entity_count: entities.len() as i64,
                open_conflict_count,
            });
        }
        Ok(summaries)
    }

    pub fn create_project(&self, input: &ProjectCreateInput) -> AppResult<ProjectGraphDetail> {
        let name = input.name.trim();
        if name.is_empty() || name.len() > 128 {
            return Err(AppError::Validation(
                "项目名称不能为空且不能超过 128 字节".into(),
            ));
        }
        let aliases = normalize_aliases(input.aliases.as_deref());
        let aliases_json = serde_json::to_string(&aliases)?;
        let description = input.description.as_deref().unwrap_or("").trim();
        let goal = input.goal.as_deref().unwrap_or("").trim();
        if description.len() > 4000 || goal.len() > 2000 {
            return Err(AppError::Validation("项目简介或目标长度超出限制".into()));
        }

        let id = Uuid::new_v4().to_string();
        let now = self.clock.now_utc().to_rfc3339();
        {
            let connection = self.connection.lock();
            let exists: bool = connection.query_row(
                "SELECT EXISTS(SELECT 1 FROM projects WHERE lower(name)=lower(?1))",
                params![name],
                |row| row.get(0),
            )?;
            if exists {
                return Err(AppError::Validation(format!("项目「{name}」已存在")));
            }
            let transaction = connection.unchecked_transaction()?;
            transaction.execute(
                "INSERT INTO projects(id,name,aliases_json,status,description,goal,created_at,updated_at)
                 VALUES(?1,?2,?3,'active',?4,?5,?6,?6)",
                params![id, name, aliases_json, description, goal, now],
            )?;
            // Attach unlinked memories whose project_name matches exact project name (never overwriting locked overrides).
            transaction.execute(
                "UPDATE memories SET project_id=?1
                 WHERE project_id IS NULL
                   AND lower(COALESCE(project_name,'')) = lower(?2)
                   AND NOT EXISTS(SELECT 1 FROM project_links pl WHERE pl.target_type='memory' AND pl.target_id=memories.id AND pl.locked=1)",
                params![id, name],
            )?;
            transaction.commit()?;
        }
        self.get_project_graph(&id)
    }

    pub fn update_project(&self, input: &ProjectUpdateInput) -> AppResult<ProjectGraphDetail> {
        let name = input.name.trim();
        if name.is_empty() || name.len() > 128 {
            return Err(AppError::Validation(
                "项目名称不能为空且不能超过 128 字节".into(),
            ));
        }
        if !valid_project_status(&input.status) {
            return Err(AppError::Validation("项目状态无效".into()));
        }
        let aliases = normalize_aliases(input.aliases.as_deref());
        let aliases_json = serde_json::to_string(&aliases)?;
        let description = input.description.as_deref().unwrap_or("").trim();
        let goal = input.goal.as_deref().unwrap_or("").trim();
        let now = self.clock.now_utc().to_rfc3339();
        {
            let connection = self.connection.lock();
            let _ = query_project_record(&connection, &input.id)?;
            let duplicate: bool = connection.query_row(
                "SELECT EXISTS(SELECT 1 FROM projects WHERE lower(name)=lower(?1) AND id!=?2)",
                params![name, input.id],
                |row| row.get(0),
            )?;
            if duplicate {
                return Err(AppError::Validation(format!("已有同名项目「{name}」")));
            }
            let transaction = connection.unchecked_transaction()?;
            transaction.execute(
                "UPDATE projects SET name=?2,aliases_json=?3,status=?4,description=?5,goal=?6,updated_at=?7 WHERE id=?1",
                params![input.id, name, aliases_json, input.status, description, goal, now],
            )?;
            transaction.execute(
                "UPDATE memories SET project_name=?2 WHERE project_id=?1",
                params![input.id, name],
            )?;
            transaction.commit()?;
        }
        self.get_project_graph(&input.id)
    }

    pub fn delete_project(&self, id: &str) -> AppResult<()> {
        let connection = self.connection.lock();
        let deleted = connection.execute("DELETE FROM projects WHERE id=?1", params![id])?;
        if deleted == 0 {
            return Err(AppError::NotFound(id.into()));
        }
        Ok(())
    }

    pub fn get_project_graph(&self, project_id: &str) -> AppResult<ProjectGraphDetail> {
        let connection = self.connection.lock();
        let project = query_project_record(&connection, project_id)?;
        let memories = query_project_memories(&connection, &project)?;
        let memory_ids: Vec<String> = memories.iter().map(|m| m.id.clone()).collect();
        let sources = query_project_sources(&connection, &project, &memory_ids)?;
        let events = query_project_events(&connection, &project)?;
        let entities = query_project_entities(&connection, &project.id)?;
        let conflicts = query_project_conflicts(&connection, Some(&project.id))?;

        let mut locked_links = HashSet::new();
        let mut lock_stmt = connection.prepare(
            "SELECT target_type, target_id FROM project_links WHERE project_id=?1 AND locked=1",
        )?;
        for pair in lock_stmt.query_map(params![project.id], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })? {
            locked_links.insert(pair?);
        }

        let mut timeline = Vec::new();
        for memory in &memories {
            timeline.push(ProjectTimelineEntry {
                id: format!("mem:{}", memory.id),
                target_type: "memory".into(),
                target_id: memory.id.clone(),
                title: memory.title.clone(),
                summary: memory.preview.clone(),
                timestamp: memory.updated_at.clone(),
                date: memory.updated_at.get(0..10).map(str::to_owned),
                badge: format!("记忆 · {}", memory.memory_type),
                source_url: None,
                locked: locked_links.contains(&("memory".into(), memory.id.clone())),
            });
        }
        for source in &sources {
            timeline.push(ProjectTimelineEntry {
                id: format!("src:{}", source.id),
                target_type: "source_record".into(),
                target_id: source.id.clone(),
                title: source.title.clone(),
                summary: source.preview.clone(),
                timestamp: source.captured_at.clone(),
                date: source.captured_at.get(0..10).map(str::to_owned),
                badge: format!("对话 · {}", source.provider),
                source_url: Some(source.url.clone()),
                locked: locked_links.contains(&("source_record".into(), source.id.clone())),
            });
        }
        for event in &events {
            timeline.push(ProjectTimelineEntry {
                id: format!("evt:{}", event.id),
                target_type: "event".into(),
                target_id: event.id.clone(),
                title: event.title.clone(),
                summary: event.summary.clone(),
                timestamp: event
                    .start_at_utc
                    .clone()
                    .unwrap_or_else(|| format!("{}T{}:00Z", event.date, event.start)),
                date: Some(event.date.clone()),
                badge: event
                    .anchor
                    .clone()
                    .unwrap_or_else(|| format!("日程 · {}", event.start)),
                source_url: None,
                locked: locked_links.contains(&("event".into(), event.id.clone())),
            });
        }
        timeline.sort_by(|a, b| b.timestamp.cmp(&a.timestamp));

        Ok(ProjectGraphDetail {
            project,
            memories,
            sources,
            events,
            entities,
            conflicts,
            timeline,
        })
    }

    pub fn link_project_item(&self, input: &ProjectLinkInput) -> AppResult<ProjectGraphDetail> {
        if !valid_target_type(&input.target_type) {
            return Err(AppError::Validation("不支持的关联目标类型".into()));
        }
        let relation = input
            .relation_type
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("belongs_to");
        let now = self.clock.now_utc().to_rfc3339();
        {
            let connection = self.connection.lock();
            let project = query_project_record(&connection, &input.project_id)?;
            // Verify target exists in its primary table.
            let target_exists: bool = match input.target_type.as_str() {
                "memory" => connection.query_row(
                    "SELECT EXISTS(SELECT 1 FROM memories WHERE id=?1)",
                    params![input.target_id],
                    |row| row.get(0),
                )?,
                "source_record" => connection.query_row(
                    "SELECT EXISTS(SELECT 1 FROM source_records WHERE id=?1)",
                    params![input.target_id],
                    |row| row.get(0),
                )?,
                "event" => connection.query_row(
                    "SELECT EXISTS(SELECT 1 FROM events WHERE id=?1 AND deleted_at IS NULL)",
                    params![input.target_id],
                    |row| row.get(0),
                )?,
                "entity" => connection.query_row(
                    "SELECT EXISTS(SELECT 1 FROM entities WHERE id=?1)",
                    params![input.target_id],
                    |row| row.get(0),
                )?,
                _ => false,
            };
            if !target_exists {
                return Err(AppError::NotFound(input.target_id.clone()));
            }

            let transaction = connection.unchecked_transaction()?;
            // User override for memory/event moves ownership cleanly so re-sync won't revert it.
            if matches!(input.target_type.as_str(), "memory" | "event") {
                transaction.execute(
                    "DELETE FROM project_links WHERE target_type=?1 AND target_id=?2 AND project_id!=?3",
                    params![input.target_type, input.target_id, project.id],
                )?;
            }
            transaction.execute(
                "INSERT INTO project_links(id,project_id,target_type,target_id,relation_type,source_kind,locked,created_at,updated_at)
                 VALUES(?1,?2,?3,?4,?5,'user_override',1,?6,?6)
                 ON CONFLICT(project_id,target_type,target_id)
                 DO UPDATE SET relation_type=excluded.relation_type,source_kind='user_override',locked=1,updated_at=excluded.updated_at",
                params![
                    Uuid::new_v4().to_string(),
                    project.id,
                    input.target_type,
                    input.target_id,
                    relation,
                    now
                ],
            )?;
            if input.target_type == "memory" {
                transaction.execute(
                    "UPDATE memories SET project_id=?1, project_name=?2, updated_at=?3 WHERE id=?4",
                    params![project.id, project.name, now, input.target_id],
                )?;
                rebuild_memory_fts(&transaction, &input.target_id)?;
            } else if input.target_type == "event" {
                transaction.execute(
                    "UPDATE events SET project_name=?1, updated_at=?2 WHERE id=?3",
                    params![project.name, now, input.target_id],
                )?;
            }
            transaction.execute(
                "UPDATE projects SET updated_at=?2 WHERE id=?1",
                params![project.id, now],
            )?;
            transaction.commit()?;
        }
        self.get_project_graph(&input.project_id)
    }

    pub fn unlink_project_item(
        &self,
        project_id: &str,
        target_type: &str,
        target_id: &str,
    ) -> AppResult<ProjectGraphDetail> {
        if !valid_target_type(target_type) {
            return Err(AppError::Validation("不支持的关联目标类型".into()));
        }
        let now = self.clock.now_utc().to_rfc3339();
        {
            let connection = self.connection.lock();
            let _ = query_project_record(&connection, project_id)?;
            let transaction = connection.unchecked_transaction()?;
            transaction.execute(
                "DELETE FROM project_links WHERE project_id=?1 AND target_type=?2 AND target_id=?3",
                params![project_id, target_type, target_id],
            )?;
            if target_type == "memory" {
                transaction.execute(
                    "UPDATE memories SET project_id=NULL, project_name=NULL, updated_at=?2 WHERE id=?1 AND project_id=?3",
                    params![target_id, now, project_id],
                )?;
                rebuild_memory_fts(&transaction, target_id)?;
            }
            transaction.execute(
                "UPDATE projects SET updated_at=?2 WHERE id=?1",
                params![project_id, now],
            )?;
            transaction.commit()?;
        }
        self.get_project_graph(project_id)
    }

    pub fn upsert_project_entity(
        &self,
        input: &ProjectEntityInput,
    ) -> AppResult<ProjectGraphDetail> {
        if !valid_entity_type(&input.entity_type) {
            return Err(AppError::Validation("不支持的实体类型".into()));
        }
        let canonical = input.canonical_name.trim();
        if canonical.is_empty() || canonical.len() > 128 {
            return Err(AppError::Validation(
                "实体名称不能为空且不能超过 128 字节".into(),
            ));
        }
        let notes = input.notes.as_deref().unwrap_or("").trim();
        let relation = input
            .relation_type
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("related_to");
        let now = self.clock.now_utc().to_rfc3339();
        {
            let connection = self.connection.lock();
            let _ = query_project_record(&connection, &input.project_id)?;
            let transaction = connection.unchecked_transaction()?;
            let existing_id: Option<String> = transaction
                .query_row(
                    "SELECT id FROM entities WHERE entity_type=?1 AND lower(canonical_name)=lower(?2)",
                    params![input.entity_type, canonical],
                    |row| row.get(0),
                )
                .optional()?;
            let entity_id = if let Some(id) = existing_id {
                if !notes.is_empty() {
                    transaction.execute(
                        "UPDATE entities SET notes=?2, updated_at=?3 WHERE id=?1",
                        params![id, notes, now],
                    )?;
                }
                id
            } else {
                let id = Uuid::new_v4().to_string();
                transaction.execute(
                    "INSERT INTO entities(id,entity_type,canonical_name,notes,created_at,updated_at)
                     VALUES(?1,?2,?3,?4,?5,?5)",
                    params![id, input.entity_type, canonical, notes, now],
                )?;
                id
            };
            transaction.execute(
                "INSERT INTO project_links(id,project_id,target_type,target_id,relation_type,source_kind,locked,created_at,updated_at)
                 VALUES(?1,?2,'entity',?3,?4,'user_override',1,?5,?5)
                 ON CONFLICT(project_id,target_type,target_id)
                 DO UPDATE SET relation_type=excluded.relation_type,updated_at=excluded.updated_at",
                params![
                    Uuid::new_v4().to_string(),
                    input.project_id,
                    entity_id,
                    relation,
                    now
                ],
            )?;
            transaction.execute(
                "UPDATE projects SET updated_at=?2 WHERE id=?1",
                params![input.project_id, now],
            )?;
            transaction.commit()?;
        }
        self.get_project_graph(&input.project_id)
    }

    pub fn detect_project_conflicts(
        &self,
        project_id: Option<&str>,
    ) -> AppResult<Vec<MemoryConflictDetail>> {
        let now = self.clock.now_utc().to_rfc3339();
        let connection = self.connection.lock();

        let candidates: Vec<ConflictCandidateMemory> = if let Some(pid) = project_id {
            let project = query_project_record(&connection, pid)?;
            let summaries = query_project_memories(&connection, &project)?;
            let mut list = Vec::new();
            for summary in summaries {
                if summary.status != "active"
                    || !matches!(
                        summary.review_status.as_str(),
                        "user_authored" | "confirmed"
                    )
                {
                    continue;
                }
                let rec = query_memory_record(&connection, &summary.id)?;
                list.push(ConflictCandidateMemory {
                    id: rec.id,
                    title: rec.title,
                    content: rec.content,
                    memory_type: rec.memory_type,
                    project_id: Some(project.id.clone()),
                    project_name: Some(project.name.clone()),
                });
            }
            list
        } else {
            let mut stmt = connection.prepare(
                "SELECT id,title,content,memory_type,project_id,project_name
                 FROM memories
                 WHERE status='active' AND review_status IN ('user_authored','confirmed')
                 ORDER BY updated_at DESC LIMIT 200",
            )?;
            stmt.query_map([], |row| {
                Ok(ConflictCandidateMemory {
                    id: row.get(0)?,
                    title: row.get(1)?,
                    content: row.get(2)?,
                    memory_type: row.get(3)?,
                    project_id: row.get(4)?,
                    project_name: row.get(5)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?
        };

        let detected = detect_conflicts(&candidates);
        if !detected.is_empty() {
            let transaction = connection.unchecked_transaction()?;
            for conflict in detected {
                let resolved_project_id = project_id
                    .map(str::to_owned)
                    .or(conflict.project_id.clone());
                transaction.execute(
                    "INSERT INTO memory_conflicts(
                        id,project_id,memory_a_id,memory_b_id,conflict_reason,status,detected_at
                     ) VALUES(?1,?2,?3,?4,?5,'open',?6)
                     ON CONFLICT(memory_a_id,memory_b_id) DO UPDATE SET
                        project_id=COALESCE(excluded.project_id, memory_conflicts.project_id),
                        conflict_reason=excluded.conflict_reason
                     WHERE memory_conflicts.status='open'",
                    params![
                        Uuid::new_v4().to_string(),
                        resolved_project_id,
                        conflict.memory_a_id,
                        conflict.memory_b_id,
                        conflict.reason,
                        now
                    ],
                )?;
            }
            transaction.commit()?;
        }

        query_project_conflicts(&connection, project_id)
    }

    pub fn resolve_memory_conflict(
        &self,
        input: &MemoryConflictResolveInput,
    ) -> AppResult<MemoryConflictDetail> {
        if !matches!(
            input.resolution.as_str(),
            "resolved_keep_both" | "resolved_keep_a" | "resolved_keep_b" | "dismissed"
        ) {
            return Err(AppError::Validation("不支持的冲突解决方式".into()));
        }
        let now = self.clock.now_utc().to_rfc3339();
        let note = input
            .resolution_note
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(str::to_owned);

        let connection = self.connection.lock();
        let row = connection
            .query_row(
                "SELECT id,project_id,memory_a_id,memory_b_id,conflict_reason,status,resolution_note,detected_at,resolved_at
                 FROM memory_conflicts WHERE id=?1",
                params![input.conflict_id],
                |row| {
                    Ok((
                        row.get::<_, String>(0)?,
                        row.get::<_, Option<String>>(1)?,
                        row.get::<_, String>(2)?,
                        row.get::<_, String>(3)?,
                        row.get::<_, String>(4)?,
                        row.get::<_, String>(5)?,
                        row.get::<_, Option<String>>(6)?,
                        row.get::<_, String>(7)?,
                        row.get::<_, Option<String>>(8)?,
                    ))
                },
            )
            .optional()?
            .ok_or_else(|| AppError::NotFound(input.conflict_id.clone()))?;

        let transaction = connection.unchecked_transaction()?;
        transaction.execute(
            "UPDATE memory_conflicts SET status=?2, resolution_note=?3, resolved_at=?4 WHERE id=?1",
            params![input.conflict_id, input.resolution, note, now],
        )?;

        let archive_id = match input.resolution.as_str() {
            "resolved_keep_a" => Some((&row.3, &row.2)),
            "resolved_keep_b" => Some((&row.2, &row.3)),
            _ => None,
        };
        if let Some((to_archive_id, kept_id)) = archive_id {
            let mem = query_memory_record(&transaction, to_archive_id)?;
            if mem.status != "archived" {
                let next_rev = mem.revision + 1;
                let reason = note
                    .clone()
                    .unwrap_or_else(|| format!("冲突治理：保留记忆 {kept_id}，将本条归档保留历史"));
                transaction.execute(
                    "UPDATE memories SET status='archived', revision=?2, updated_at=?3 WHERE id=?1",
                    params![mem.id, next_rev, now],
                )?;
                transaction.execute(
                    "INSERT INTO memory_revisions(
                        id,memory_id,revision,title,content,memory_type,status,review_status,confidence,project_name,changed_at,change_reason
                     ) VALUES(?1,?2,?3,?4,?5,?6,'archived',?7,?8,?9,?10,?11)",
                    params![
                        Uuid::new_v4().to_string(),
                        mem.id,
                        next_rev,
                        mem.title,
                        mem.content,
                        mem.memory_type,
                        mem.review_status,
                        mem.confidence,
                        mem.project_name,
                        now,
                        reason
                    ],
                )?;
                rebuild_memory_fts(&transaction, &mem.id)?;
            }
        }
        transaction.commit()?;

        let updated_row = (
            row.0,
            row.1,
            row.2,
            row.3,
            row.4,
            input.resolution.clone(),
            note,
            row.7,
            Some(now),
        );
        build_conflict_detail(&connection, &updated_row)?
            .ok_or_else(|| AppError::NotFound(input.conflict_id.clone()))
    }
}
