//! Core SQLCipher connection, settings, official calendar/timeline writes, and screen capture jobs.
use std::{collections::HashSet, path::Path, sync::Arc};

use chrono::{
    DateTime, Local, LocalResult, NaiveDate, NaiveDateTime, NaiveTime, TimeZone, Timelike, Utc,
};
use parking_lot::Mutex;
use rusqlite::{Connection, OptionalExtension, Row, params};
use sha2::{Digest, Sha256};
use uuid::Uuid;

pub(crate) use crate::db_memories::{map_memory_summary, query_memory_record, rebuild_memory_fts};
use crate::{
    clock::{Clock, SystemClock},
    domain::{
        AnalyzeResult, AppSettings, CaptureRecord, Confidence, DayRecord, EventDetail, Evidence,
        ManualNoteInput, MonthRecord, ScheduleInput, ScreenMemoryProgress, SearchResult,
        TimelineEvent,
    },
    error::{AppError, AppResult},
};

pub struct Database {
    pub(crate) asset_dir: std::path::PathBuf,
    pub(crate) connection: Mutex<Connection>,
    pub(crate) clock: Arc<dyn Clock>,
}

impl Database {
    pub fn open(path: &Path, key_hex: &str) -> AppResult<Self> {
        Self::open_with_clock(path, key_hex, Arc::new(SystemClock))
    }

    pub(crate) fn open_with_clock(
        path: &Path,
        key_hex: &str,
        clock: Arc<dyn Clock>,
    ) -> AppResult<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        #[cfg(all(windows, feature = "sqlcipher"))]
        {
            let db_bytes = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
            configure_sqlcipher_working_set(db_bytes);
        }
        let mut connection = Connection::open(path)?;
        connection.pragma_update(None, "key", format!("x'{key_hex}'"))?;
        connection.pragma_update(None, "cipher_memory_security", "ON")?;
        connection.pragma_update(None, "foreign_keys", "ON")?;
        connection.pragma_update(None, "journal_mode", "WAL")?;
        connection.pragma_update(None, "synchronous", "NORMAL")?;
        connection.busy_timeout(std::time::Duration::from_secs(8))?;
        let version: i64 = connection.pragma_query_value(None, "user_version", |r| r.get(0))?;
        if (1..13).contains(&version) {
            let final_backup = path.with_extension(format!("before-v13-{}.db", Uuid::new_v4()));
            let temp_backup = final_backup.with_extension("db.tmp");
            let backup_result = (|| -> AppResult<()> {
                let mut backup = Connection::open(&temp_backup)?;
                backup.pragma_update(None, "key", format!("x'{key_hex}'"))?;
                rusqlite::backup::Backup::new(&connection, &mut backup)?.run_to_completion(
                    128,
                    std::time::Duration::from_millis(5),
                    None,
                )?;
                drop(backup);
                std::fs::rename(&temp_backup, &final_backup)?;
                Ok(())
            })();
            if let Err(err) = backup_result {
                for suffix in ["", "-journal", "-wal", "-shm"] {
                    let mut candidate = temp_backup.as_os_str().to_os_string();
                    candidate.push(suffix);
                    let _ = std::fs::remove_file(candidate);
                }
                return Err(err);
            }
        }
        crate::migrations::migrate(&mut connection)?;
        if version == 13 {
            crate::db_sources::repair_v3(&connection)?;
        }
        let database = Self {
            asset_dir: path.with_file_name("archive-assets"),
            connection: Mutex::new(connection),
            clock,
        };
        if database.load_settings()?.is_none() {
            database.save_settings(&AppSettings::default())?;
        }
        Ok(database)
    }

    pub fn load_settings(&self) -> AppResult<Option<AppSettings>> {
        let connection = self.connection.lock();
        let json: Option<String> = connection
            .query_row("SELECT json FROM app_settings WHERE id = 1", [], |row| {
                row.get(0)
            })
            .optional()?;
        json.map(|value| serde_json::from_str(&value).map_err(AppError::from))
            .transpose()
    }

    pub fn settings(&self) -> AppResult<AppSettings> {
        Ok(self.load_settings()?.unwrap_or_default())
    }

    pub fn save_settings(&self, settings: &AppSettings) -> AppResult<()> {
        validate_settings(settings)?;
        let json = serde_json::to_string(settings)?;
        self.connection.lock().execute(
            "INSERT INTO app_settings(id, json, updated_at) VALUES(1, ?1, ?2)\
             ON CONFLICT(id) DO UPDATE SET json=excluded.json, updated_at=excluded.updated_at",
            params![json, self.clock.now_utc().to_rfc3339()],
        )?;
        Ok(())
    }

    pub fn get_month(&self, year: i32, month: u32) -> AppResult<MonthRecord> {
        if !(1..=12).contains(&month) {
            return Err(AppError::Validation("月份必须在 1 到 12 之间".into()));
        }
        let first = NaiveDate::from_ymd_opt(year, month, 1)
            .ok_or_else(|| AppError::Validation("日期无效".into()))?;
        let next = if month == 12 {
            NaiveDate::from_ymd_opt(year + 1, 1, 1)
        } else {
            NaiveDate::from_ymd_opt(year, month + 1, 1)
        }
        .ok_or_else(|| AppError::Validation("日期无效".into()))?;
        let mut days = Vec::new();
        let mut date = first;
        while date < next {
            days.push(self.get_day(&date.format("%Y-%m-%d").to_string())?);
            date = date
                .succ_opt()
                .ok_or_else(|| AppError::Validation("日期溢出".into()))?;
        }
        Ok(MonthRecord { year, month, days })
    }

    pub fn get_day(&self, date: &str) -> AppResult<DayRecord> {
        let day = validate_date(date)?;
        let next_day = day
            .succ_opt()
            .ok_or_else(|| AppError::Validation("日期溢出".into()))?;
        let start_utc = local_midnight(day)?.with_timezone(&Utc).to_rfc3339();
        let end_utc = local_midnight(next_day)?.with_timezone(&Utc).to_rfc3339();
        let connection = self.connection.lock();
        let events = query_events(
            &connection,
            "deleted_at IS NULL AND ((e.start_at_utc IS NOT NULL AND e.start_at_utc < ?2 AND (e.start_at_utc >= ?1 OR e.end_at_utc > ?1)) OR (e.start_at_utc IS NULL AND e.event_date = ?3))",
            params![start_utc, end_utc, date],
        )?;
        let pending_count = events
            .iter()
            .filter(|event| event.confidence != Confidence::High)
            .count() as i64;
        let highlights = events
            .iter()
            .take(3)
            .map(|event| event.title.clone())
            .collect();
        let stored_summary: Option<String> = connection
            .query_row(
                "SELECT summary FROM day_summaries WHERE summary_date=?1",
                params![date],
                |row| row.get(0),
            )
            .optional()?;
        let summary = stored_summary.unwrap_or_else(|| {
            if events.is_empty() {
                String::new()
            } else {
                let project = events
                    .iter()
                    .find_map(|event| event.project.as_deref())
                    .unwrap_or("个人记录");
                let titles = events
                    .iter()
                    .take(2)
                    .map(|event| event.title.as_str())
                    .collect::<Vec<_>>()
                    .join("、");
                format!("今天主要围绕 {project} 展开，记录了 {titles}。")
            }
        });
        Ok(DayRecord {
            date: date.into(),
            summary,
            density: (events.len() as i64).min(3),
            highlights,
            events,
            pending_count,
        })
    }

    pub fn get_event(&self, id: &str) -> AppResult<EventDetail> {
        let connection = self.connection.lock();
        let event = query_events(&connection, "e.id = ?1", params![id])?
            .into_iter()
            .next()
            .ok_or_else(|| AppError::NotFound(id.into()))?;
        let content: String = connection.query_row(
            "SELECT content_markdown FROM events WHERE id=?1",
            params![id],
            |row| row.get(0),
        )?;
        let mut statement = connection.prepare(
            "SELECT id,event_id,evidence_type,source,timestamp,locator,snippet,available,expires_at \
             FROM evidence WHERE event_id=?1 ORDER BY timestamp",
        )?;
        let evidence = statement
            .query_map(params![id], |row| {
                Ok(Evidence {
                    id: row.get(0)?,
                    event_id: row.get(1)?,
                    evidence_type: row.get(2)?,
                    source: row.get(3)?,
                    timestamp: row.get(4)?,
                    locator: row.get(5)?,
                    snippet: row.get(6)?,
                    available: row.get::<_, i64>(7)? != 0,
                    expires_at: row.get(8)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(EventDetail {
            event,
            evidence,
            content,
        })
    }

    pub fn update_event_content(&self, id: &str, content: &str) -> AppResult<EventDetail> {
        if content.len() > 1_000_000 {
            return Err(AppError::Validation("事件详细内容不能超过 1 MB".into()));
        }
        let connection = self.connection.lock();
        let affected = connection.execute(
            "UPDATE events SET content_markdown=?2,updated_at=?3 WHERE id=?1 AND deleted_at IS NULL",
            params![id, content, self.clock.now_utc().to_rfc3339()],
        )?;
        if affected == 0 {
            return Err(AppError::NotFound(id.into()));
        }
        drop(connection);
        self.get_event(id)
    }

    pub fn get_evidence(&self, id: &str) -> AppResult<Evidence> {
        self.connection
            .lock()
            .query_row(
                "SELECT id,event_id,evidence_type,source,timestamp,locator,snippet,available,expires_at FROM evidence WHERE id=?1",
                params![id],
                |row| {
                    Ok(Evidence {
                        id: row.get(0)?,
                        event_id: row.get(1)?,
                        evidence_type: row.get(2)?,
                        source: row.get(3)?,
                        timestamp: row.get(4)?,
                        locator: row.get(5)?,
                        snippet: row.get(6)?,
                        available: row.get::<_, i64>(7)? != 0,
                        expires_at: row.get(8)?,
                    })
                },
            )
            .optional()?
            .ok_or_else(|| AppError::NotFound(id.into()))
    }

    pub fn create_schedule(&self, input: &ScheduleInput) -> AppResult<TimelineEvent> {
        self.insert_schedule(input, Uuid::new_v4().to_string(), "手动日程")
    }

    pub fn create_proposed_schedule(
        &self,
        input: &ScheduleInput,
        proposal_id: &str,
    ) -> AppResult<TimelineEvent> {
        if proposal_id.trim().is_empty() || proposal_id.len() > 256 {
            return Err(AppError::Validation("提案编号无效".into()));
        }
        let id = format!("aura-schedule-{:x}", Sha256::digest(proposal_id.as_bytes()));
        self.insert_schedule(input, id, &format!("AURA 提案 {proposal_id}"))
    }

    fn insert_schedule(
        &self,
        input: &ScheduleInput,
        id: String,
        source: &str,
    ) -> AppResult<TimelineEvent> {
        let title = input.title.trim();
        if title.is_empty() || title.chars().count() > 120 {
            return Err(AppError::Validation("日程标题须为 1 至 120 个字符".into()));
        }
        let start = local_wall_time_to_utc(&input.date, &input.start)?;
        let now = self.clock.now_utc().to_rfc3339();
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let inserted = transaction.execute(
            "INSERT INTO events(id,event_date,title,summary,start_time,confidence,importance,anchor_type,manual,created_at,updated_at,start_at_utc)
             VALUES(?1,?2,?3,'',?4,'high',70,'日程',1,?5,?5,?6) ON CONFLICT(id) DO NOTHING",
            params![id, input.date, title, input.start, now, start],
        )?;
        if inserted == 0 {
            let matches: bool = transaction.query_row(
                "SELECT EXISTS(SELECT 1 FROM events WHERE id=?1 AND title=?2 AND start_at_utc=?3
                    AND deleted_at IS NULL AND anchor_type='日程')",
                params![id, title, start],
                |row| row.get(0),
            )?;
            if !matches {
                return Err(AppError::Validation(
                    "该提案已处理，日程已修改或删除".into(),
                ));
            }
        } else {
            transaction.execute(
            "INSERT INTO evidence(id,event_id,evidence_type,source,timestamp,available,created_at)
             VALUES(?1,?2,'manual',?4,?3,1,?3)",
            params![Uuid::new_v4().to_string(), id, now, source],
        )?;
        }
        transaction.commit()?;
        drop(connection);
        Ok(self.get_event(&id)?.event)
    }

    pub fn create_manual_note(&self, input: &ManualNoteInput) -> AppResult<TimelineEvent> {
        validate_date(&input.date)?;
        let content = input.content.trim();
        if content.is_empty() {
            return Err(AppError::Validation("补记内容不能为空".into()));
        }
        let now = self.clock.now_utc().with_timezone(&Local);
        let start_at_utc = (input.date == now.format("%Y-%m-%d").to_string())
            .then(|| now.with_timezone(&Utc).to_rfc3339());
        let id = Uuid::new_v4().to_string();
        let evidence_id = Uuid::new_v4().to_string();
        let title = content.chars().take(28).collect::<String>();
        let start = format!("{:02}:{:02}", now.hour(), now.minute());
        let timestamp = now.to_rfc3339();
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        transaction.execute(
            "INSERT INTO events(id,event_date,title,summary,start_time,confidence,importance,anchor_type,manual,created_at,updated_at,start_at_utc) VALUES(?1,?2,?3,?4,?5,'high',?6,?7,1,?8,?8,?9)",
            params![id, input.date, title, content, start, if input.is_anchor { 90 } else { 55 }, if input.is_anchor { Some("关键节点") } else { None }, timestamp, start_at_utc],
        )?;
        transaction.execute(
            "INSERT INTO manual_notes(id,event_id,content,created_at) VALUES(?1,?2,?3,?4)",
            params![evidence_id, id, content, timestamp],
        )?;
        transaction.execute(
            "INSERT INTO evidence(id,event_id,evidence_type,source,timestamp,snippet,available,created_at)\
             VALUES(?1,?2,'manual','快速补记',?3,?4,1,?3)",
            params![Uuid::new_v4().to_string(), id, timestamp, content],
        )?;
        transaction.commit()?;
        drop(connection);
        Ok(self.get_event(&id)?.event)
    }

    pub fn update_event(&self, event: &TimelineEvent) -> AppResult<TimelineEvent> {
        validate_date(&event.date)?;
        if event.title.trim().is_empty() {
            return Err(AppError::Validation("事件标题不能为空".into()));
        }
        let start_at_utc = local_wall_time_to_utc(&event.date, &event.start)?;
        let end_at_utc = event
            .end
            .as_deref()
            .map(|time| {
                let end_date = if time < event.start.as_str() {
                    validate_date(&event.date)?
                        .succ_opt()
                        .ok_or_else(|| AppError::Validation("日期溢出".into()))?
                } else {
                    validate_date(&event.date)?
                };
                local_wall_time_to_utc(&end_date.format("%Y-%m-%d").to_string(), time)
            })
            .transpose()?;
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let now = self.clock.now_utc().to_rfc3339();
        let affected = transaction.execute(
            "UPDATE events SET event_date=?2,title=?3,summary=?4,start_time=?5,end_time=?6,confidence=?7,importance=?8,project_name=?9,anchor_type=?10,updated_at=?11,start_at_utc=?12,end_at_utc=?13 WHERE id=?1",
            params![event.id,event.date,event.title.trim(),event.summary,event.start,event.end,event.confidence.as_str(),event.importance.clamp(0,100),event.project,event.anchor,now,start_at_utc,end_at_utc],
        )?;
        if affected == 0 {
            return Err(AppError::NotFound(event.id.clone()));
        }
        if let (Some(opportunity_id), Some(kind)) = (
            event.radar_opportunity_id.as_deref(),
            event.radar_event_kind.as_deref(),
        ) {
            let column = match kind {
                "registration_start" => "registration_start",
                "deadline" => "deadline",
                "result_date" => "result_date",
                _ => return Err(AppError::Validation("未知的雷达日历节点类型".into())),
            };
            transaction.execute(
                &format!("UPDATE radar_opportunities SET {column}=?2,updated_at=?3 WHERE id=?1"),
                params![opportunity_id, event.date, now],
            )?;
        }
        transaction.commit()?;
        drop(connection);
        Ok(self.get_event(&event.id)?.event)
    }

    pub fn delete_event(&self, id: &str, permanent: bool) -> AppResult<()> {
        let connection = self.connection.lock();
        if permanent {
            connection.execute("DELETE FROM events WHERE id=?1", params![id])?;
        } else {
            connection.execute(
                "UPDATE events SET deleted_at=?2,updated_at=?2 WHERE id=?1",
                params![id, self.clock.now_utc().to_rfc3339()],
            )?;
        }
        Ok(())
    }

    pub fn restore_event(&self, id: &str) -> AppResult<()> {
        self.connection.lock().execute(
            "UPDATE events SET deleted_at=NULL,updated_at=?2 WHERE id=?1",
            params![id, self.clock.now_utc().to_rfc3339()],
        )?;
        Ok(())
    }

    pub fn deleted_events(&self) -> AppResult<Vec<TimelineEvent>> {
        let connection = self.connection.lock();
        query_events(
            &connection,
            "deleted_at IS NOT NULL AND deleted_at >= datetime('now','-30 days')",
            [],
        )
    }

    pub fn purge_deleted_events(&self) -> AppResult<usize> {
        Ok(self.connection.lock().execute(
            "DELETE FROM events WHERE deleted_at < datetime('now','-30 days')",
            [],
        )?)
    }

    pub fn delete_day(&self, date: &str, permanent: bool) -> AppResult<()> {
        validate_date(date)?;
        let connection = self.connection.lock();
        if permanent {
            connection.execute("DELETE FROM events WHERE event_date=?1", params![date])?;
        } else {
            connection.execute("UPDATE events SET deleted_at=?2,updated_at=?2 WHERE event_date=?1 AND deleted_at IS NULL", params![date,self.clock.now_utc().to_rfc3339()])?;
        }
        Ok(())
    }

    pub fn capture_paths_for_source(&self, source: &str) -> AppResult<Vec<String>> {
        if source != "屏幕截图" {
            return Ok(Vec::new());
        }
        let connection = self.connection.lock();
        let mut statement = connection.prepare("SELECT DISTINCT encrypted_path FROM captures")?;
        Ok(statement
            .query_map([], |row| row.get(0))?
            .collect::<Result<Vec<_>, _>>()?)
    }

    pub fn delete_source(&self, source: &str) -> AppResult<()> {
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        transaction.execute(
            "DELETE FROM events WHERE id IN (
               SELECT event_id FROM evidence GROUP BY event_id
               HAVING sum(CASE WHEN source=?1 THEN 1 ELSE 0 END)>0
                  AND sum(CASE WHEN source<>?1 THEN 1 ELSE 0 END)=0
             )",
            params![source],
        )?;
        transaction.execute("DELETE FROM evidence WHERE source=?1", params![source])?;
        if source == "屏幕截图" {
            transaction.execute("DELETE FROM captures", [])?;
            transaction.execute("DELETE FROM analysis_jobs", [])?;
            transaction.execute("DELETE FROM day_summaries WHERE source='vision'", [])?;
        }
        transaction.commit()?;
        Ok(())
    }

    pub fn search(&self, query: &str) -> AppResult<Vec<SearchResult>> {
        let raw_query = query.trim();
        if raw_query.is_empty() {
            return Ok(Vec::new());
        }
        let first_query = raw_query.starts_with("第一次") || raw_query.starts_with("首次");
        let recent_query = raw_query.starts_with("最近一次");
        let query = raw_query
            .trim_start_matches("第一次")
            .trim_start_matches("首次")
            .trim_start_matches("最近一次")
            .trim();
        let query = if query.is_empty() { raw_query } else { query };
        let fts_query = query
            .split_whitespace()
            .map(|token| format!("\"{}\"*", token.replace('"', "\"\"")))
            .collect::<Vec<_>>()
            .join(" AND ");
        let like_query = format!("%{query}%");
        let order = if first_query { "ASC" } else { "DESC" };
        let connection = self.connection.lock();
        let sql = format!(
            "SELECT DISTINCT e.id,e.event_date,e.title,\
             COALESCE(\
               NULLIF((SELECT snippet(events_fts,3,'[',']','…',18) FROM events_fts WHERE events_fts.event_id=e.id AND events_fts MATCH ?2 LIMIT 1),''),\
               CASE WHEN e.content_markdown LIKE ?1 THEN substr(e.content_markdown,1,180) ELSE e.summary END\
             ),e.anchor_type,e.manual \
             FROM events e WHERE e.deleted_at IS NULL AND (e.title LIKE ?1 OR e.summary LIKE ?1 OR e.content_markdown LIKE ?1 OR e.project_name LIKE ?1 OR e.event_date LIKE ?1 \
             OR e.id IN (SELECT event_id FROM events_fts WHERE events_fts MATCH ?2)) \
             ORDER BY COALESCE(e.start_at_utc,e.event_date || 'T' || e.start_time) {order} LIMIT 100"
        );
        let mut statement = connection.prepare(&sql)?;
        let mut index = 0_usize;
        let rows = statement.query_map(params![like_query, fts_query], |row| {
            let anchor: Option<String> = row.get(4)?;
            let manual: i64 = row.get(5)?;
            let badge = if first_query && index == 0 {
                Some("FIRST".into())
            } else if anchor.is_some() {
                Some("ANCHOR".into())
            } else if manual != 0 {
                Some("MANUAL".into())
            } else {
                None
            };
            index += 1;
            Ok(SearchResult {
                id: format!("result-{}", row.get::<_, String>(0)?),
                event_id: row.get(0)?,
                date: row.get(1)?,
                title: row.get(2)?,
                snippet: row.get(3)?,
                badge,
            })
        })?;
        let _ = recent_query;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn semantic_search_candidates(&self, limit: usize) -> AppResult<Vec<SearchResult>> {
        let connection = self.connection.lock();
        let mut statement = connection.prepare(
            "SELECT id,event_date,title,summary,anchor_type,manual FROM events \
             WHERE deleted_at IS NULL ORDER BY COALESCE(start_at_utc,event_date || 'T' || start_time) DESC LIMIT ?1",
        )?;
        Ok(statement
            .query_map(params![limit as i64], |row| {
                let event_id: String = row.get(0)?;
                let anchor: Option<String> = row.get(4)?;
                let manual = row.get::<_, i64>(5)? != 0;
                Ok(SearchResult {
                    id: format!("semantic-{event_id}"),
                    event_id,
                    date: row.get(1)?,
                    title: row.get(2)?,
                    snippet: row.get(3)?,
                    badge: anchor
                        .map(|_| "ANCHOR".into())
                        .or_else(|| manual.then(|| "MANUAL".into())),
                })
            })?
            .collect::<Result<Vec<_>, _>>()?)
    }

    pub fn merge_events(&self, ids: &[String]) -> AppResult<TimelineEvent> {
        if ids.len() < 2 {
            return Err(AppError::Validation("至少选择两个事件进行合并".into()));
        }
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let mut events = Vec::new();
        for id in ids {
            let event = query_events(
                &transaction,
                "e.id=?1 AND e.deleted_at IS NULL",
                params![id],
            )?
            .into_iter()
            .next()
            .ok_or_else(|| AppError::NotFound(id.clone()))?;
            events.push(event);
        }
        events.sort_by_key(|event| {
            event
                .start_at_utc
                .clone()
                .unwrap_or_else(|| format!("{}T{}:00", event.date, event.start))
        });
        let first = events.first().expect("checked").clone();
        let merged_id = Uuid::new_v4().to_string();
        let title = events
            .iter()
            .map(|event| event.title.as_str())
            .collect::<Vec<_>>()
            .join(" / ");
        let summary = events
            .iter()
            .map(|event| event.summary.as_str())
            .filter(|value| !value.is_empty())
            .collect::<Vec<_>>()
            .join("\n");
        let now = self.clock.now_utc().to_rfc3339();
        transaction.execute(
            "INSERT INTO events(id,event_date,title,summary,start_time,end_time,confidence,importance,project_name,anchor_type,manual,created_at,updated_at,start_at_utc,end_at_utc) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?12,?13,?14)",
            params![merged_id,first.date,title,summary,first.start,events.last().and_then(|e| e.end.clone()),first.confidence.as_str(),events.iter().map(|e| e.importance).max().unwrap_or(50),first.project,first.anchor,events.iter().any(|e|e.manual) as i64,now,first.start_at_utc,events.last().and_then(|event| event.end_at_utc.clone())],
        )?;
        for id in ids {
            transaction.execute(
                "INSERT INTO evidence(id,event_id,evidence_type,source,timestamp,locator,snippet,available,expires_at,created_at) \
                 SELECT lower(hex(randomblob(16))),?1,evidence_type,source,timestamp,locator,snippet,available,expires_at,?3 FROM evidence WHERE event_id=?2",
                params![merged_id,id,now],
            )?;
            transaction.execute(
                "UPDATE events SET deleted_at=?2,updated_at=?2 WHERE id=?1",
                params![id, now],
            )?;
        }
        transaction.commit()?;
        drop(connection);
        Ok(self.get_event(&merged_id)?.event)
    }

    pub fn split_event(&self, id: &str, at_time: &str) -> AppResult<Vec<TimelineEvent>> {
        let original = self.get_event(id)?.event;
        let original_end = original
            .end
            .clone()
            .ok_or_else(|| AppError::Validation("没有结束时间的事件不能拆分".into()))?;
        let split_date = if at_time < original.start.as_str() {
            validate_date(&original.date)?
                .succ_opt()
                .ok_or_else(|| AppError::Validation("日期溢出".into()))?
        } else {
            validate_date(&original.date)?
        };
        let split_date_text = split_date.format("%Y-%m-%d").to_string();
        let split_at_utc = local_wall_time_to_utc(&split_date_text, at_time)?;
        if let (Some(start), Some(end)) = (&original.start_at_utc, &original.end_at_utc) {
            if split_at_utc.as_str() <= start.as_str() || split_at_utc.as_str() >= end.as_str() {
                return Err(AppError::Validation(
                    "拆分时间必须位于事件的真实起止时间之间".into(),
                ));
            }
        } else if at_time <= original.start.as_str() || at_time >= original_end.as_str() {
            return Err(AppError::Validation(
                "旧事件只能在同一天的起止时间之间拆分".into(),
            ));
        }
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let second_id = Uuid::new_v4().to_string();
        let now = self.clock.now_utc().to_rfc3339();
        transaction.execute(
            "UPDATE events SET end_time=?2,end_at_utc=?3,updated_at=?4 WHERE id=?1",
            params![id, at_time, split_at_utc, now],
        )?;
        transaction.execute(
            "INSERT INTO events(id,event_date,title,summary,start_time,end_time,confidence,importance,project_name,anchor_type,manual,created_at,updated_at,start_at_utc,end_at_utc) SELECT ?2,?3,title || '（续）',summary,?4,end_time,confidence,importance,project_name,anchor_type,manual,?5,?5,?6,end_at_utc FROM events WHERE id=?1",
            params![id,second_id,split_date_text,at_time,now,split_at_utc],
        )?;
        transaction.execute(
            "INSERT INTO evidence(id,event_id,evidence_type,source,timestamp,locator,snippet,available,expires_at,created_at) SELECT lower(hex(randomblob(16))),?2,evidence_type,source,timestamp,locator,snippet,available,expires_at,?3 FROM evidence WHERE event_id=?1",
            params![id,second_id,now],
        )?;
        transaction.commit()?;
        drop(connection);
        Ok(vec![
            self.get_event(id)?.event,
            self.get_event(&second_id)?.event,
        ])
    }

    pub fn insert_capture(&self, capture: &CaptureRecord) -> AppResult<bool> {
        let affected = self.connection.lock().execute(
            "INSERT OR IGNORE INTO captures(id,captured_at,process_name,window_title,monitor_id,encrypted_path,content_hash,perceptual_hash,expires_at,created_at)\
             VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10)",
            params![capture.id,capture.captured_at,capture.process_name,capture.window_title,capture.monitor_id,capture.encrypted_path,capture.content_hash,capture.perceptual_hash,capture.expires_at,self.clock.now_utc().to_rfc3339()],
        )?;
        Ok(affected > 0)
    }

    pub fn record_activity_session(
        &self,
        process_name: &str,
        window_title: &str,
        started_at: &str,
        ended_at: &str,
    ) -> AppResult<()> {
        self.connection.lock().execute(
            "INSERT INTO activity_sessions(id,process_name,window_title,started_at,ended_at,created_at)\
             VALUES(?1,?2,?3,?4,?5,?6)",
            params![Uuid::new_v4().to_string(),process_name,window_title,started_at,ended_at,self.clock.now_utc().to_rfc3339()],
        )?;
        Ok(())
    }

    pub fn screen_memory_progress(&self) -> AppResult<ScreenMemoryProgress> {
        let connection = self.connection.lock();
        Ok(connection.query_row(
            "SELECT (SELECT max(captured_at) FROM captures),\
             (SELECT count(*) FROM captures WHERE analysis_status='pending' AND encrypted_path<>'' AND julianday(expires_at)>julianday(?1)),\
             (SELECT max(created_at) FROM evidence WHERE evidence_type='screenshot')",
            params![self.clock.now_utc().to_rfc3339()],
            |row| Ok(ScreenMemoryProgress {
                last_capture_at: row.get(0)?,
                pending_count: row.get(1)?,
                last_write_at: row.get(2)?,
            }),
        )?)
    }

    pub fn pending_captures(
        &self,
        limit: usize,
        newest_first: bool,
    ) -> AppResult<Vec<CaptureRecord>> {
        let connection = self.connection.lock();
        let now = self.clock.now_utc().to_rfc3339();
        connection.execute(
            "UPDATE analysis_jobs SET status='retry',next_attempt_at=NULL,error_code='stale-running-job',updated_at=?1 \
             WHERE status='running' AND datetime(updated_at)<=datetime('now','-10 minutes')",
            params![now],
        )?;

        let due_retry: Option<(String, String)> = connection
            .query_row(
                "SELECT id,capture_ids_json FROM analysis_jobs \
                 WHERE status='retry' AND (next_attempt_at IS NULL OR next_attempt_at<=datetime('now')) \
                 ORDER BY updated_at LIMIT 1",
                [],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()?;
        if let Some((job_id, payload)) = due_retry {
            let ids: Vec<String> = serde_json::from_str(&payload)?;
            let mut statement = connection.prepare(
                "SELECT id,captured_at,process_name,window_title,monitor_id,encrypted_path,content_hash,perceptual_hash,expires_at \
                 FROM captures WHERE id=?1 AND analysis_status='pending' AND encrypted_path<>''",
            )?;
            let mut captures = Vec::with_capacity(ids.len());
            for id in &ids {
                if let Some(capture) = statement
                    .query_row(params![id], capture_from_row)
                    .optional()?
                {
                    captures.push(capture);
                }
            }
            drop(statement);
            if captures.len() == ids.len() {
                return Ok(captures);
            }
            connection.execute(
                "UPDATE analysis_jobs SET status='cancelled',error_code='capture-no-longer-available',updated_at=?2 WHERE id=?1",
                params![job_id, now],
            )?;
        }

        let mut blocked = HashSet::new();
        let mut job_statement = connection.prepare(
            "SELECT capture_ids_json FROM analysis_jobs WHERE status='running' OR (status='retry' AND next_attempt_at>datetime('now'))",
        )?;
        for payload in job_statement.query_map([], |row| row.get::<_, String>(0))? {
            for id in serde_json::from_str::<Vec<String>>(&payload?)? {
                blocked.insert(id);
            }
        }
        drop(job_statement);

        let mut statement = connection.prepare(
            "SELECT id,captured_at,process_name,window_title,monitor_id,encrypted_path,content_hash,perceptual_hash,expires_at \
             FROM captures WHERE analysis_status='pending' AND encrypted_path<>'' \
             ORDER BY CASE WHEN ?1 THEN captured_at END DESC, captured_at",
        )?;
        let mut captures = Vec::with_capacity(limit);
        for capture in statement.query_map(params![newest_first], capture_from_row)? {
            let capture = capture?;
            if !blocked.contains(&capture.id) {
                captures.push(capture);
                if captures.len() == limit {
                    break;
                }
            }
        }
        Ok(captures)
    }

    pub fn begin_analysis_job(&self, ids: &[String], provider: &str) -> AppResult<Option<String>> {
        let mut normalized = ids.to_vec();
        normalized.sort();
        let payload = serde_json::to_string(&normalized)?;
        let id = Uuid::new_v4().to_string();
        let now = self.clock.now_utc().to_rfc3339();
        let connection = self.connection.lock();
        connection.execute(
            "UPDATE analysis_jobs SET status='retry',next_attempt_at=NULL,error_code='stale-running-job',updated_at=?1 \
             WHERE status='running' AND datetime(updated_at)<=datetime('now','-10 minutes')",
            params![now],
        )?;
        let retry_id: Option<String> = connection.query_row(
            "SELECT id FROM analysis_jobs WHERE capture_ids_json=?1 AND status='retry' AND (next_attempt_at IS NULL OR next_attempt_at<=datetime('now'))",
            params![payload],
            |row| row.get(0),
        ).optional()?;
        if let Some(retry_id) = retry_id {
            connection.execute(
                "UPDATE analysis_jobs SET status='running',updated_at=?2,provider_kind=?3 WHERE id=?1",
                params![retry_id, now, provider],
            )?;
            return Ok(Some(retry_id));
        }
        let affected = connection.execute(
            "INSERT OR IGNORE INTO analysis_jobs(id,provider_kind,capture_ids_json,status,created_at,updated_at) VALUES(?1,?2,?3,'running',?4,?4)",
            params![id,provider,payload,now],
        )?;
        Ok((affected > 0).then_some(id))
    }

    pub fn complete_analysis_job(&self, job_id: &str, result: &AnalyzeResult) -> AppResult<usize> {
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        let (capture_ids_json, job_status, provider): (String, String, String) = transaction
            .query_row(
                "SELECT capture_ids_json,status,provider_kind FROM analysis_jobs WHERE id=?1",
                params![job_id],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .optional()?
            .ok_or_else(|| AppError::NotFound(job_id.into()))?;
        if job_status == "complete" {
            return Ok(0);
        }
        if job_status != "running" {
            return Err(AppError::Validation(format!(
                "分析任务状态不可完成: {job_status}"
            )));
        }
        let batch_capture_ids: Vec<String> = serde_json::from_str(&capture_ids_json)?;
        let sensitive_ids = result
            .observations
            .iter()
            .filter(|item| item.sensitive)
            .map(|item| item.screenshot_id.clone())
            .collect::<HashSet<_>>();
        for observation in result.observations.iter().filter(|item| !item.sensitive) {
            transaction.execute(
                "INSERT OR REPLACE INTO vision_observations(id,capture_id,payload_json,confidence,sensitive,created_at) VALUES(?1,?2,?3,?4,?5,?6)",
                params![Uuid::new_v4().to_string(),observation.screenshot_id,serde_json::to_string(observation)?,observation.confidence.as_str(),observation.sensitive as i64,self.clock.now_utc().to_rfc3339()],
            )?;
        }
        let rdk_ocr = provider == crate::rdk_ocr::PROVIDER_KIND;
        let mut written = 0;
        let mut summary_date = None;
        for candidate in result.events.iter().filter(|candidate| {
            !candidate
                .evidence_ids
                .iter()
                .any(|id| sensitive_ids.contains(id))
        }) {
            let event_id = Uuid::new_v4().to_string();
            let start = chrono::DateTime::parse_from_rfc3339(&candidate.start_at)
                .map_err(|_| AppError::Validation("模型返回了无效的开始时间".into()))?;
            let end = chrono::DateTime::parse_from_rfc3339(&candidate.end_at)
                .map_err(|_| AppError::Validation("模型返回了无效的结束时间".into()))?;
            if end <= start {
                return Err(AppError::Validation(
                    "模型返回的事件结束时间必须晚于开始时间".into(),
                ));
            }
            let local_start = start.with_timezone(&Local);
            let local_end = end.with_timezone(&Local);
            let date = local_start.format("%Y-%m-%d").to_string();
            if rdk_ocr
                && transaction.query_row(
                    "SELECT EXISTS(SELECT 1 FROM events e JOIN evidence ev ON ev.event_id=e.id \
                 WHERE e.event_date=?1 AND e.title=?2 AND e.summary=?3 AND e.deleted_at IS NULL \
                 AND ev.evidence_type='screenshot')",
                    params![date, candidate.title, candidate.summary],
                    |row| row.get::<_, bool>(0),
                )?
            {
                continue;
            }
            summary_date.get_or_insert_with(|| date.clone());
            transaction.execute(
                "INSERT INTO events(id,event_date,title,summary,start_time,end_time,confidence,importance,project_name,anchor_type,manual,created_at,updated_at,start_at_utc,end_at_utc) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,0,?11,?11,?12,?13)",
                params![event_id,date,candidate.title,candidate.summary,local_start.format("%H:%M").to_string(),local_end.format("%H:%M").to_string(),candidate.confidence.as_str(),candidate.importance.clamp(0,100),candidate.project,candidate.anchor,self.clock.now_utc().to_rfc3339(),start.with_timezone(&Utc).to_rfc3339(),end.with_timezone(&Utc).to_rfc3339()],
            )?;
            for capture_id in &candidate.evidence_ids {
                transaction.execute(
                    "INSERT INTO evidence(id,event_id,evidence_type,source,timestamp,locator,snippet,available,expires_at,created_at)\
                     SELECT ?1,?2,'screenshot','屏幕截图',captured_at,encrypted_path,window_title,1,expires_at,?3 FROM captures WHERE id=?4",
                    params![Uuid::new_v4().to_string(),event_id,self.clock.now_utc().to_rfc3339(),capture_id],
                )?;
            }
            written += 1;
        }
        if let (Some(date), Some(summary)) = (summary_date, result.day_summary.as_deref())
            && !summary.trim().is_empty()
        {
            transaction.execute(
                "INSERT INTO day_summaries(summary_date,summary,source,updated_at) VALUES(?1,?2,'vision',?3) \
                 ON CONFLICT(summary_date) DO UPDATE SET summary=excluded.summary,source=excluded.source,updated_at=excluded.updated_at",
                params![date, summary.trim(), self.clock.now_utc().to_rfc3339()],
            )?;
        }
        for id in batch_capture_ids {
            transaction.execute(
                "UPDATE captures SET analysis_status='complete' WHERE id=?1",
                params![id],
            )?;
        }
        transaction.execute(
            "UPDATE analysis_jobs SET status='complete',usage_json=?2,updated_at=?3 WHERE id=?1",
            params![job_id,serde_json::json!({"inputTokens":result.input_tokens,"outputTokens":result.output_tokens}).to_string(),self.clock.now_utc().to_rfc3339()],
        )?;
        transaction.commit()?;
        Ok(written)
    }

    pub fn fail_analysis_job(&self, job_id: &str, error: &str) -> AppResult<()> {
        self.connection.lock().execute(
            "UPDATE analysis_jobs SET status='retry',attempt_count=attempt_count+1,error_code=?2,\
             next_attempt_at=datetime('now','+' || min(3600,60*(1 << min(attempt_count,6))) || ' seconds'),updated_at=?3 WHERE id=?1",
            params![job_id,error.chars().take(200).collect::<String>(),self.clock.now_utc().to_rfc3339()],
        )?;
        Ok(())
    }

    pub fn expire_screenshots(&self, now: &str) -> AppResult<Vec<String>> {
        let connection = self.connection.lock();
        let mut statement = connection.prepare(
            "SELECT DISTINCT expired.encrypted_path FROM captures expired \
             WHERE expired.expires_at<=?1 AND expired.encrypted_path<>'' \
             AND NOT EXISTS (SELECT 1 FROM captures retained \
               WHERE retained.encrypted_path=expired.encrypted_path AND retained.expires_at>?1)",
        )?;
        let paths = statement
            .query_map(params![now], |row| row.get(0))?
            .collect::<Result<Vec<String>, _>>()?;
        drop(statement);
        connection.execute(
            "UPDATE captures SET encrypted_path='',analysis_status=CASE WHEN analysis_status='pending' THEN 'expired' ELSE analysis_status END WHERE expires_at<=?1",
            params![now],
        )?;
        connection.execute("UPDATE evidence SET available=0,locator=NULL,snippet='原图已按保留策略删除' WHERE evidence_type='screenshot' AND expires_at<=?1", params![now])?;
        Ok(paths)
    }

    pub fn delete_all_data(&self) -> AppResult<()> {
        let connection = self.connection.lock();
        connection.execute_batch("DELETE FROM obsidian_notes_fts; DELETE FROM obsidian_notes; DELETE FROM connectors; DELETE FROM memory_conflicts; DELETE FROM project_links; DELETE FROM entities; DELETE FROM projects; DELETE FROM memories_fts; DELETE FROM memories; DELETE FROM manual_notes; DELETE FROM evidence; DELETE FROM vision_observations; DELETE FROM analysis_jobs; DELETE FROM captures; DELETE FROM activity_sessions; DELETE FROM day_summaries; DELETE FROM events;")?;
        Ok(())
    }
}

fn capture_from_row(row: &Row<'_>) -> rusqlite::Result<CaptureRecord> {
    Ok(CaptureRecord {
        id: row.get(0)?,
        captured_at: row.get(1)?,
        process_name: row.get(2)?,
        window_title: row.get(3)?,
        monitor_id: row.get(4)?,
        encrypted_path: row.get(5)?,
        content_hash: row.get(6)?,
        perceptual_hash: row.get(7)?,
        expires_at: row.get(8)?,
    })
}

pub(crate) fn query_events<P: rusqlite::Params>(
    connection: &Connection,
    predicate: &str,
    params: P,
) -> AppResult<Vec<TimelineEvent>> {
    let sql = format!(
        "SELECT e.id,e.event_date,e.title,e.summary,e.start_time,e.end_time,e.confidence,e.importance,e.project_name,e.anchor_type,e.manual,e.deleted_at,count(ev.id),coalesce(group_concat(DISTINCT ev.evidence_type),''),e.start_at_utc,e.end_at_utc,e.radar_opportunity_id,e.radar_event_kind,e.delivery_format,e.application_status FROM events e LEFT JOIN evidence ev ON ev.event_id=e.id WHERE {predicate} GROUP BY e.id ORDER BY COALESCE(e.start_at_utc,e.event_date || 'T' || e.start_time)"
    );
    let mut statement = connection.prepare(&sql)?;
    let mut events = statement
        .query_map(params, event_from_row)?
        .collect::<Result<Vec<_>, _>>()?;
    events.sort_by(|a, b| {
        a.date
            .cmp(&b.date)
            .then_with(|| a.start.cmp(&b.start))
            .then_with(|| a.id.cmp(&b.id))
    });
    Ok(events)
}

pub(crate) fn local_event_times(
    legacy_date: String,
    legacy_start: String,
    legacy_end: Option<String>,
    start_at_utc: Option<&str>,
    end_at_utc: Option<&str>,
) -> (String, String, Option<String>) {
    let start_instant = start_at_utc.and_then(|value| DateTime::parse_from_rfc3339(value).ok());
    let end_instant = end_at_utc.and_then(|value| DateTime::parse_from_rfc3339(value).ok());
    let date = start_instant
        .as_ref()
        .map(|value| value.with_timezone(&Local).format("%Y-%m-%d").to_string())
        .unwrap_or(legacy_date);
    let start = start_instant
        .as_ref()
        .map(|value| value.with_timezone(&Local).format("%H:%M").to_string())
        .unwrap_or(legacy_start);
    let end = match end_instant {
        Some(value) => Some(value.with_timezone(&Local).format("%H:%M").to_string()),
        None => legacy_end,
    };
    (date, start, end)
}

fn event_from_row(row: &Row<'_>) -> rusqlite::Result<TimelineEvent> {
    let confidence: String = row.get(6)?;
    let evidence_types: String = row.get(13)?;
    let start_at_utc: Option<String> = row.get(14)?;
    let end_at_utc: Option<String> = row.get(15)?;
    let (date, start, end) = local_event_times(
        row.get(1)?,
        row.get(4)?,
        row.get(5)?,
        start_at_utc.as_deref(),
        end_at_utc.as_deref(),
    );
    Ok(TimelineEvent {
        id: row.get(0)?,
        date,
        title: row.get(2)?,
        summary: row.get(3)?,
        start,
        end,
        confidence: Confidence::from(confidence.as_str()),
        start_at_utc,
        end_at_utc,

        importance: row.get(7)?,
        project: row.get(8)?,
        anchor: row.get(9)?,
        manual: row.get::<_, i64>(10)? != 0,
        deleted_at: row.get(11)?,
        evidence_count: row.get(12)?,
        evidence_types: evidence_types
            .split(',')
            .filter(|value| !value.is_empty())
            .map(str::to_string)
            .collect(),
        radar_opportunity_id: row.get(16)?,
        radar_event_kind: row.get(17)?,
        delivery_format: row.get(18)?,
        application_status: row.get(19)?,
    })
}

fn local_midnight(date: NaiveDate) -> AppResult<DateTime<Local>> {
    let local = date.and_hms_opt(0, 0, 0).expect("midnight is valid");
    match Local.from_local_datetime(&local) {
        LocalResult::Single(value) => Ok(value),
        LocalResult::Ambiguous(earliest, _) => Ok(earliest),
        LocalResult::None => Err(AppError::Validation(
            "本地时区在该日期不存在午夜，无法计算日历边界".into(),
        )),
    }
}

pub(crate) fn local_wall_time_to_utc(date: &str, time: &str) -> AppResult<String> {
    let date = validate_date(date)?;
    let time = NaiveTime::parse_from_str(time, "%H:%M")
        .map_err(|_| AppError::Validation("时间格式必须为 HH:mm".into()))?;
    let local = NaiveDateTime::new(date, time);
    let instant = match Local.from_local_datetime(&local) {
        LocalResult::Single(value) => value,
        LocalResult::Ambiguous(earliest, _) => earliest,
        LocalResult::None => {
            return Err(AppError::Validation(
                "该本地时间因夏令时切换而不存在".into(),
            ));
        }
    };
    Ok(instant.with_timezone(&Utc).to_rfc3339())
}

pub(crate) fn validate_date(date: &str) -> AppResult<NaiveDate> {
    NaiveDate::parse_from_str(date, "%Y-%m-%d")
        .map_err(|_| AppError::Validation("日期格式必须为 YYYY-MM-DD".into()))
}

pub(crate) fn validate_settings(settings: &AppSettings) -> AppResult<()> {
    if !(30..=300).contains(&settings.capture_interval_seconds) {
        return Err(AppError::Validation(
            "截图间隔必须在 30 到 300 秒之间".into(),
        ));
    }
    if settings.screenshot_retention_days != 7 {
        return Err(AppError::Validation("MVP 原图保留期固定为 7 天".into()));
    }
    if settings.capture_all_monitors {
        return Err(AppError::Validation(
            "MVP 仅允许采集活动窗口，全部显示器采集尚未开放".into(),
        ));
    }
    if !matches!(
        settings.activation_shortcut.as_str(),
        "Ctrl+Alt+T" | "Ctrl+Shift+T" | "Ctrl+Alt+M"
    ) {
        return Err(AppError::Validation("不支持的激活快捷键".into()));
    }
    Ok(())
}

// VirtualLock is constrained by the process working set, independent of free disk space.
// Reserve room proportional to the encrypted database size without weakening SQLCipher memory protection.
#[cfg(all(windows, feature = "sqlcipher"))]
fn configure_sqlcipher_working_set(db_bytes: u64) {
    use std::sync::atomic::{AtomicUsize, Ordering};
    static RESERVED_MIN: AtomicUsize = AtomicUsize::new(0);
    let target_min = (db_bytes as usize)
        .saturating_add(32 * 1024 * 1024)
        .clamp(64 * 1024 * 1024, 256 * 1024 * 1024);
    if RESERVED_MIN.load(Ordering::Relaxed) >= target_min {
        return;
    }
    use windows::Win32::System::Threading::{
        GetCurrentProcess, GetProcessWorkingSetSize, SetProcessWorkingSetSize,
    };
    let (mut min, mut max) = (0, 0);
    // SAFETY: the pseudo-handle is valid for this process and both outputs are writable.
    unsafe {
        let process = GetCurrentProcess();
        if GetProcessWorkingSetSize(process, &mut min, &mut max).is_ok() {
            if min >= target_min {
                RESERVED_MIN.store(min, Ordering::Relaxed);
                return;
            }
            let target_max = max.max(target_min.saturating_add(64 * 1024 * 1024));
            if let Err(err) = SetProcessWorkingSetSize(process, target_min, target_max) {
                log::warn!("Could not raise AURA working set for encrypted pages: {err}");
            } else {
                RESERVED_MIN.store(target_min, Ordering::Relaxed);
            }
        }
    }
}
