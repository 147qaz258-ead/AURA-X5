//! Radar opportunity synchronization and competition seed import.
use chrono::{Local, NaiveTime};
use rusqlite::{OptionalExtension, params};
use uuid::Uuid;

use crate::{
    db::{Database, local_wall_time_to_utc, query_events, validate_date},
    domain::TimelineEvent,
    error::{AppError, AppResult},
};

#[derive(serde::Deserialize)]
struct CompetitionSeedEvent {
    date: String,
    start_time: String,
    title: String,
    summary: String,
    confidence: String,
    importance: i64,
    anchor_type: Option<String>,
    content_markdown: String,
}

const COMPETITION_SEED_JSON: &str = include_str!("../resources/competition_seed.json");

fn legacy_competition_aliases(date: &str, title: &str) -> &'static [&'static str] {
    match (date, title) {
        ("2026-11-19", "具亮计划 2.0 报名核对") => &["具亮计划2.0报名核对"],
        ("2026-11-20", "Tanhow 杯智慧城市与具身智能大赛预报名截止") => {
            &["Tanhow杯预报名截止（待核实）"]
        }
        ("2026-11-23", "Agentware AI Agent Hackathon 组队截止") => {
            &["Agentware组队截止（待核实）"]
        }
        ("2026-11-24", "华为开发者大赛·智能体创新赛（南部赛区）截止核对") => {
            &["华为智能体创新赛报名截止（待核实）"]
        }
        ("2026-11-30", "Qoder 高校创造力大赛报名与作品发布截止") => {
            &["Qoder活动报名截止（待核实）"]
        }
        ("2026-12-01", "支付宝 AI付 PAYATHON 报名截止") => &["支付宝 PAYATHON 报名截止"],
        ("2026-12-04", "知乎黑客松 S3 湾区共创季报名组队截止") => {
            &["知乎黑客松 S3 报名截止"]
        }
        ("2026-12-09", "支付宝 AI付 PAYATHON 作品提交截止") => {
            &["支付宝 PAYATHON 作品提交截止"]
        }
        _ => &[],
    }
}

impl Database {
    pub fn has_radar_opportunity(&self, opportunity_id: &str) -> AppResult<bool> {
        Ok(self.connection.lock().query_row(
            "SELECT EXISTS(SELECT 1 FROM radar_opportunities WHERE id=?1)",
            params![opportunity_id],
            |row| row.get(0),
        )?)
    }

    pub fn archive_radar_opportunity_events(&self, opportunity_ids: &[String]) -> AppResult<usize> {
        if opportunity_ids.is_empty() {
            return Ok(0);
        }
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let now = self.clock.now_utc().to_rfc3339();
        let mut statement = transaction.prepare_cached(
            "UPDATE events SET deleted_at=COALESCE(deleted_at,?2),updated_at=?2 WHERE radar_opportunity_id=?1 AND deleted_at IS NULL",
        )?;
        let mut archived = 0;
        for opportunity_id in opportunity_ids {
            archived += statement.execute(params![opportunity_id, now])?;
        }
        drop(statement);
        transaction.commit()?;
        Ok(archived)
    }

    pub fn sync_radar_opportunity(
        &self,
        opportunity: &serde_json::Value,
    ) -> AppResult<Vec<TimelineEvent>> {
        let field = |key: &str| opportunity.get(key).and_then(serde_json::Value::as_str);
        let id = field("id")
            .filter(|value| !value.trim().is_empty())
            .ok_or_else(|| AppError::Validation("雷达机会缺少 ID".into()))?;
        let title = field("title")
            .filter(|value| !value.trim().is_empty())
            .ok_or_else(|| AppError::Validation("雷达机会缺少标题".into()))?;
        let summary = field("summary").unwrap_or("");
        let organizer = field("organizer").unwrap_or("");
        let geography = field("geography").unwrap_or("地点待核实");
        let delivery_format = field("delivery_format").unwrap_or("unknown");
        let registration_start = field("registration_start").filter(|value| !value.is_empty());
        let deadline = field("deadline").filter(|value| !value.is_empty());
        let result_date = field("result_date").filter(|value| !value.is_empty());
        let eligibility = field("eligibility").unwrap_or("");
        let benefits = field("benefits").unwrap_or("");
        let confidence = field("confidence").unwrap_or("medium");
        let review_status = field("review_status").unwrap_or("pending");
        let application_status = field("application_status").unwrap_or("not_applied");
        let evidence_url = field("evidence_url").unwrap_or("");
        let evidence_snippet = field("evidence_snippet").unwrap_or(summary);
        let source_name = field("source_name").unwrap_or("机会雷达公开来源");
        let source_trust_level = field("source_trust_level").unwrap_or("");

        if !matches!(
            application_status,
            "not_applied" | "applied_pending" | "accepted" | "rejected"
        ) {
            return Err(AppError::Validation("不支持的报名状态".into()));
        }
        if let Some(value) = registration_start {
            validate_date(value)?;
        }
        if let Some(value) = deadline {
            validate_date(value)?;
        }
        if let Some(value) = result_date {
            validate_date(value)?;
        }

        let now = self.clock.now_utc().to_rfc3339();
        let today = Local::now().date_naive().format("%Y-%m-%d").to_string();
        // One activity owns one calendar event. Before applying, its next actionable
        // milestone is the deadline (or registration opening if no deadline exists).
        // After applying, the same event moves to the result announcement date.
        let primary_date = match (review_status, application_status) {
            ("rejected", _) => None,
            (_, "not_applied") => deadline
                .filter(|value| *value >= today.as_str())
                .map(|value| ("deadline", value, "报名截止", 88_i64))
                .or_else(|| {
                    registration_start
                        .filter(|value| *value >= today.as_str())
                        .map(|value| ("registration_start", value, "报名开始", 82_i64))
                }),
            (_, "applied_pending" | "accepted") => {
                result_date.map(|value| ("result_date", value, "结果公布", 72_i64))
            }
            _ => None,
        };

        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        transaction.execute(
            r#"INSERT INTO radar_opportunities(
                id,title,summary,organizer,geography,delivery_format,start_date,registration_start,deadline,result_date,
                eligibility,benefits,confidence,review_status,application_status,evidence_url,
                source_name,source_trust_level,created_at,updated_at
            ) VALUES(?1,?2,?3,?4,?5,?6,NULL,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16,?17,?18,?18)
            ON CONFLICT(id) DO UPDATE SET title=excluded.title,summary=excluded.summary,
                organizer=excluded.organizer,geography=excluded.geography,
                delivery_format=excluded.delivery_format,start_date=NULL,
                registration_start=excluded.registration_start,deadline=excluded.deadline,result_date=excluded.result_date,
                eligibility=excluded.eligibility,benefits=excluded.benefits,
                confidence=excluded.confidence,review_status=excluded.review_status,
                application_status=excluded.application_status,evidence_url=excluded.evidence_url,
                source_name=excluded.source_name,source_trust_level=excluded.source_trust_level,
                updated_at=excluded.updated_at"#,
            params![
                id,title,summary,organizer,geography,delivery_format,registration_start,deadline,result_date,
                eligibility,benefits,confidence,review_status,application_status,evidence_url,
                source_name,source_trust_level,now
            ],
        )?;

        let existing_event_id: Option<String> = transaction.query_row(
            "SELECT id FROM events WHERE radar_opportunity_id=?1 ORDER BY CASE WHEN deleted_at IS NULL THEN 0 ELSE 1 END,created_at,id LIMIT 1",
            params![id],
            |row| row.get(0),
        ).optional()?;
        let event_id = existing_event_id.unwrap_or_else(|| format!("radar-{id}"));

        if let Some((kind, date_value, label, importance)) = primary_date {
            // The partial unique index enforces one active calendar row per opportunity.
            transaction.execute(
                "UPDATE events SET deleted_at=COALESCE(deleted_at,?2),updated_at=?2 WHERE radar_opportunity_id=?1 AND id<>?3",
                params![id,now,event_id],
            )?;
            let start_at_utc = local_wall_time_to_utc(date_value, "09:00")?;
            let event_summary = format!(
                "{} · {} · {}",
                organizer,
                geography,
                match delivery_format {
                    "offline" => "线下",
                    "hybrid" => "线上 + 线下",
                    "online" => "线上",
                    _ => "形式待核实",
                }
            );
            let content = format!(
                "# {title}\n\n- 主办方：{organizer}\n- 地点：{geography}\n- 形式：{delivery_format}\n- 报名开始：{}\n- 报名截止：{}\n- 结果公布：{}\n- 资格：{eligibility}\n- 权益：{benefits}\n- 当前日历节点：{label}\n- 来源：{evidence_url}\n\n{summary}",
                registration_start.unwrap_or("待确认"),
                deadline.unwrap_or("待确认"),
                result_date.unwrap_or("待确认"),
            );
            transaction.execute(
                r#"INSERT INTO events(
                    id,event_date,title,summary,start_time,end_time,confidence,importance,
                    project_name,anchor_type,manual,created_at,updated_at,start_at_utc,
                    content_markdown,radar_opportunity_id,radar_event_kind,delivery_format,application_status
                ) VALUES(?1,?2,?3,?4,'09:00',NULL,?5,?6,'机会雷达',?7,1,?8,?8,?9,?10,?11,?12,?13,?14)
                ON CONFLICT(id) DO UPDATE SET event_date=excluded.event_date,title=excluded.title,
                    summary=excluded.summary,confidence=excluded.confidence,importance=excluded.importance,
                    updated_at=excluded.updated_at,start_at_utc=excluded.start_at_utc,
                    content_markdown=excluded.content_markdown,deleted_at=NULL,
                    radar_opportunity_id=excluded.radar_opportunity_id,
                    radar_event_kind=excluded.radar_event_kind,delivery_format=excluded.delivery_format,
                    application_status=excluded.application_status"#,
                params![
                    event_id,date_value,title,event_summary,confidence,importance,label,
                    now,start_at_utc,content,id,kind,delivery_format,application_status
                ],
            )?;
            transaction.execute(
                r#"INSERT INTO evidence(
                    id,event_id,evidence_type,source,timestamp,locator,snippet,available,created_at
                ) VALUES(?1,?2,'web',?3,?4,?5,?6,1,?4)
                ON CONFLICT(id) DO UPDATE SET event_id=excluded.event_id,source=excluded.source,
                    timestamp=excluded.timestamp,locator=excluded.locator,snippet=excluded.snippet,available=1"#,
                params![
                    format!("radar-evidence-{id}"),
                    event_id,
                    source_name,
                    now,
                    (!evidence_url.is_empty()).then_some(evidence_url),
                    evidence_snippet
                ],
            )?;
        } else {
            transaction.execute(
                "UPDATE events SET deleted_at=COALESCE(deleted_at,?2),updated_at=?2 WHERE radar_opportunity_id=?1",
                params![id,now],
            )?;
        }

        transaction.commit()?;
        drop(connection);
        query_events(
            &self.connection.lock(),
            "e.radar_opportunity_id=?1 AND e.deleted_at IS NULL",
            params![id],
        )
    }

    pub fn update_radar_application_status(
        &self,
        opportunity_id: &str,
        status: &str,
    ) -> AppResult<Vec<TimelineEvent>> {
        if !matches!(
            status,
            "not_applied" | "applied_pending" | "accepted" | "rejected"
        ) {
            return Err(AppError::Validation("不支持的报名状态".into()));
        }
        let now = self.clock.now_utc().to_rfc3339();
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let changed = transaction.execute(
            "UPDATE radar_opportunities SET application_status=?2,updated_at=?3 WHERE id=?1",
            params![opportunity_id, status, now],
        )?;
        if changed == 0 {
            return Err(AppError::NotFound(opportunity_id.into()));
        }
        let opportunity = transaction.query_row(
            r#"SELECT id,title,summary,organizer,geography,delivery_format,registration_start,deadline,result_date,
                      eligibility,benefits,confidence,review_status,application_status,evidence_url,source_name,source_trust_level
               FROM radar_opportunities WHERE id=?1"#,
            params![opportunity_id],
            |row| Ok(serde_json::json!({
                "id": row.get::<_,String>(0)?,
                "title": row.get::<_,String>(1)?,
                "summary": row.get::<_,String>(2)?,
                "organizer": row.get::<_,String>(3)?,
                "geography": row.get::<_,String>(4)?,
                "delivery_format": row.get::<_,String>(5)?,
                "registration_start": row.get::<_,Option<String>>(6)?,
                "deadline": row.get::<_,Option<String>>(7)?,
                "result_date": row.get::<_,Option<String>>(8)?,
                "eligibility": row.get::<_,String>(9)?,
                "benefits": row.get::<_,String>(10)?,
                "confidence": row.get::<_,String>(11)?,
                "review_status": row.get::<_,String>(12)?,
                "application_status": row.get::<_,String>(13)?,
                "evidence_url": row.get::<_,String>(14)?,
                "source_name": row.get::<_,String>(15)?,
                "source_trust_level": row.get::<_,String>(16)?,
            })),
        )?;
        transaction.commit()?;
        drop(connection);
        self.sync_radar_opportunity(&opportunity)
    }

    pub fn seed_competition_events(&self) -> AppResult<usize> {
        const SOURCE: &str = "赛事资料库整理";
        const LEGACY_SOURCE: &str = "历史赛事计划整理";
        let entries: Vec<CompetitionSeedEvent> = serde_json::from_str(COMPETITION_SEED_JSON)?;
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let now = self.clock.now_utc().to_rfc3339();
        let mut applied = 0;

        for entry in entries {
            validate_date(&entry.date)?;
            NaiveTime::parse_from_str(&entry.start_time, "%H:%M").map_err(|_| {
                AppError::Validation(format!("赛事“{}”的开始时间格式无效", entry.title))
            })?;
            if entry.title.trim().is_empty()
                || entry.summary.trim().is_empty()
                || entry.content_markdown.trim().is_empty()
                || entry.content_markdown.len() > 1_000_000
                || !(0..=100).contains(&entry.importance)
                || !matches!(entry.confidence.as_str(), "high" | "medium" | "low")
            {
                return Err(AppError::Validation(format!(
                    "赛事“{}”的资料字段不完整或超出允许范围",
                    entry.title
                )));
            }

            let existing: Option<(String, String, String, String, String, i64, Option<String>, bool, bool)> = transaction
                .query_row(
                    r#"SELECT e.id,e.content_markdown,e.summary,e.start_time,e.confidence,e.importance,e.anchor_type,
                       EXISTS(SELECT 1 FROM evidence v WHERE v.event_id=e.id AND v.source=?3),
                       EXISTS(SELECT 1 FROM evidence v WHERE v.event_id=e.id AND v.source=?4)
                       FROM events e WHERE e.event_date=?1 AND e.title=?2
                       AND e.project_name='赛事计划' AND e.deleted_at IS NULL
                       ORDER BY e.created_at LIMIT 1"#,
                    params![entry.date, entry.title, SOURCE, LEGACY_SOURCE],
                    |row| Ok((
                        row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?,
                        row.get(4)?, row.get(5)?, row.get(6)?, row.get(7)?, row.get(8)?,
                    )),
                )
                .optional()?;
            if let Some((
                id,
                content,
                summary,
                start_time,
                confidence,
                importance,
                anchor_type,
                is_seeded,
                is_legacy,
            )) = existing
            {
                if is_seeded || (is_legacy && content.trim().is_empty()) {
                    let changed = content != entry.content_markdown
                        || summary != entry.summary
                        || start_time != entry.start_time
                        || confidence != entry.confidence
                        || importance != entry.importance
                        || anchor_type != entry.anchor_type;
                    if changed {
                        applied += transaction.execute(
                            r#"UPDATE events SET summary=?2,start_time=?3,confidence=?4,importance=?5,
                               anchor_type=?6,content_markdown=?7,updated_at=?8
                               WHERE id=?1 AND deleted_at IS NULL"#,
                            params![
                                id, entry.summary, entry.start_time, entry.confidence,
                                entry.importance, entry.anchor_type, entry.content_markdown, now
                            ],
                        )?;
                        transaction.execute(
                            "UPDATE manual_notes SET content=?2 WHERE event_id=?1 AND content=?3",
                            params![id, entry.summary, summary],
                        )?;
                        transaction.execute(
                            "UPDATE evidence SET snippet=?2 WHERE event_id=?1 AND source=?3",
                            params![
                                id,
                                entry.summary,
                                if is_seeded { SOURCE } else { LEGACY_SOURCE }
                            ],
                        )?;
                    }
                }
                continue;
            }

            let mut legacy_match: Option<(String, String)> = None;
            for alias in legacy_competition_aliases(&entry.date, &entry.title) {
                let found = transaction
                    .query_row(
                        r#"SELECT e.id,e.content_markdown FROM events e
                           WHERE e.event_date=?1 AND e.title=?2
                           AND e.project_name='赛事计划' AND e.deleted_at IS NULL
                           AND EXISTS(SELECT 1 FROM evidence v WHERE v.event_id=e.id AND v.source=?3)
                           ORDER BY e.created_at LIMIT 1"#,
                        params![entry.date, alias, LEGACY_SOURCE],
                        |row| Ok((row.get(0)?, row.get(1)?)),
                    )
                    .optional()?;
                if found.is_some() {
                    legacy_match = found;
                    break;
                }
            }
            if let Some((id, content)) = legacy_match {
                if content.trim().is_empty() {
                    applied += transaction.execute(
                        "UPDATE events SET content_markdown=?2,updated_at=?3 WHERE id=?1 AND content_markdown=''",
                        params![id, entry.content_markdown, now],
                    )?;
                }
                continue;
            }

            let rejected_exists: bool = transaction.query_row(
                "SELECT EXISTS(SELECT 1 FROM events WHERE event_date=?1 AND title=?2 AND project_name='赛事计划' AND application_status='rejected')",
                params![entry.date, entry.title],
                |row| row.get(0),
            )?;
            if rejected_exists {
                continue;
            }

            let is_application_deadline = entry.anchor_type.as_deref().is_some_and(|anchor| {
                anchor.starts_with("报名")
                    || anchor.starts_with("预报名")
                    || anchor.starts_with("参会报名")
                    || anchor.starts_with("组队截止")
            });
            if !is_application_deadline {
                continue;
            }

            let duplicate_exists: bool = transaction.query_row(
                "SELECT EXISTS(SELECT 1 FROM events WHERE event_date=?1 AND title=?2 AND deleted_at IS NULL)",
                params![entry.date, entry.title],
                |row| row.get(0),
            )?;
            if duplicate_exists {
                continue;
            }

            let id = Uuid::new_v4().to_string();
            transaction.execute(
                r#"INSERT INTO events(
                    id,event_date,title,summary,start_time,confidence,importance,
                    project_name,anchor_type,manual,created_at,updated_at,content_markdown
                ) VALUES(?1,?2,?3,?4,?5,?6,?7,'赛事计划',?8,1,?9,?9,?10)"#,
                params![
                    id,
                    entry.date,
                    entry.title,
                    entry.summary,
                    entry.start_time,
                    entry.confidence,
                    entry.importance,
                    entry.anchor_type,
                    now,
                    entry.content_markdown
                ],
            )?;
            transaction.execute(
                "INSERT INTO manual_notes(id,event_id,content,created_at) VALUES(?1,?2,?3,?4)",
                params![Uuid::new_v4().to_string(), id, entry.summary, now],
            )?;
            transaction.execute(
                r#"INSERT INTO evidence(
                    id,event_id,evidence_type,source,timestamp,snippet,available,created_at
                ) VALUES(?1,?2,'manual',?3,?4,?5,1,?4)"#,
                params![Uuid::new_v4().to_string(), id, SOURCE, now, entry.summary],
            )?;
            applied += 1;
        }

        transaction.commit()?;
        Ok(applied)
    }
}
