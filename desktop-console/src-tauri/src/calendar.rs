//! Read-only projection of the official calendar. No HTTP, keys or Tauri state.
use crate::{
    db::{Database, local_event_times},
    error::AppResult,
};
use rusqlite::Connection;

#[derive(serde::Serialize, PartialEq, Eq, Debug)]
pub(crate) struct CalendarEntry {
    pub id: String,
    pub date: String,
    pub start_time: String,
    pub end_time: Option<String>,
    pub title: String,
    pub project: Option<String>,
}

// SQLite total_changes covers this connection, data_version covers other writers.
// Only use this cache with the lifetime of one Database connection.
#[derive(Default)]
pub(crate) struct CalendarProjection {
    revision: Option<(u64, i64, i32)>,
    pub entries: Vec<CalendarEntry>,
}

impl CalendarProjection {
    pub fn refresh(&mut self, db: &Database, force: bool) -> AppResult<bool> {
        let conn = db.connection.lock();
        let version: i64 = conn.pragma_query_value(None, "data_version", |row| row.get(0))?;
        let revision = (
            conn.total_changes(),
            version,
            chrono::Local::now().offset().local_minus_utc(),
        );
        if !force && self.revision == Some(revision) {
            return Ok(false);
        }
        let next = read_entries(&conn)?;
        let changed = self.revision.is_none() || self.entries != next;
        self.revision = Some(revision);
        if changed {
            self.entries = next;
        }
        Ok(changed)
    }
}

pub(crate) fn read_entries(connection: &Connection) -> AppResult<Vec<CalendarEntry>> {
    let mut stmt = connection.prepare_cached(
        "SELECT e.id, e.event_date, e.start_time, e.end_time, e.title, e.project_name,
                e.start_at_utc, e.end_at_utc
         FROM events e
         WHERE e.deleted_at IS NULL AND COALESCE(e.application_status,'') <> 'rejected' AND
             (e.anchor_type = '日程' OR e.radar_opportunity_id IS NOT NULL OR EXISTS (
               SELECT 1 FROM evidence s WHERE s.event_id=e.id
                 AND s.source IN ('赛事资料库整理','历史赛事计划整理')
             ))",
    )?;
    let mut entries = stmt
        .query_map([], |row| {
            let (date, start_time, end_time) = local_event_times(
                row.get(1)?,
                row.get(2)?,
                row.get(3)?,
                row.get::<_, Option<String>>(6)?.as_deref(),
                row.get::<_, Option<String>>(7)?.as_deref(),
            );
            Ok(CalendarEntry {
                id: row.get(0)?,
                date,
                start_time,
                end_time,
                title: row.get(4)?,
                project: row.get(5)?,
            })
        })?
        .collect::<Result<Vec<_>, _>>()?;
    entries.sort_unstable_by(|a, b| {
        (&a.date, &a.start_time, &a.id).cmp(&(&b.date, &b.start_time, &b.id))
    });
    Ok(entries)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{domain::ScheduleInput, test_support::TestDatabase};

    #[test]
    fn proposal_retry_does_not_duplicate_or_restore_a_calendar_entry() {
        let fixture = TestDatabase::new();
        let db = &fixture.database;
        let mut input = ScheduleInput {
            date: "2026-12-14".into(),
            title: "联调".into(),
            start: "16:00".into(),
        };
        let event = db.create_proposed_schedule(&input, "proposal-1").unwrap();
        assert_eq!(
            db.create_proposed_schedule(&input, "proposal-1")
                .unwrap()
                .id,
            event.id
        );
        assert_eq!(read_entries(&db.connection.lock()).unwrap().len(), 1);
        assert_eq!(db.get_event(&event.id).unwrap().evidence.len(), 1);
        input.title = "替换".into();
        assert!(db.create_proposed_schedule(&input, "proposal-1").is_err());
        db.delete_event(&event.id, false).unwrap();
        input.title = "联调".into();
        assert!(db.create_proposed_schedule(&input, "proposal-1").is_err());
        assert!(read_entries(&db.connection.lock()).unwrap().is_empty());
    }

    #[test]
    fn projection_tracks_changes_across_connections_without_exporting_notes() {
        let fixture = TestDatabase::new();
        let db = &fixture.database;
        let mut view = CalendarProjection::default();
        assert!(view.refresh(db, false).unwrap());
        assert!(!view.refresh(db, false).unwrap());
        db.save_settings(&db.settings().unwrap()).unwrap();
        assert!(!view.refresh(db, false).unwrap());
        let mut event = db
            .create_schedule(&ScheduleInput {
                date: "2026-12-14".into(),
                title: "评审".into(),
                start: "15:00".into(),
            })
            .unwrap();
        assert!(view.refresh(db, false).unwrap());
        assert_eq!(view.entries[0].id, event.id);
        assert_eq!(view.entries[0].start_time, "15:00");
        event.start = "16:00".into();
        db.update_event(&event).unwrap();
        assert!(view.refresh(db, false).unwrap());
        assert_eq!(view.entries[0].start_time, "16:00");
        let other = Database::open(
            &fixture.directory.path().join("timeline-test.db"),
            &"11".repeat(32),
        )
        .unwrap();
        other.delete_event(&event.id, false).unwrap();
        assert!(view.refresh(db, false).unwrap());
        assert!(view.entries.is_empty());
        db.restore_event(&event.id).unwrap();
        assert!(view.refresh(db, false).unwrap());
        assert_eq!(view.entries[0].id, event.id);
    }
}
