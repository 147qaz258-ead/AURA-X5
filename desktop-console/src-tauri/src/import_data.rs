use std::{
    collections::BTreeSet,
    fs,
    path::{Path, PathBuf},
    time::Duration,
};

use rusqlite::{Connection, OpenFlags, backup::Backup, params};
use zeroize::Zeroizing;

use crate::{crypto::CryptoStore, db::local_wall_time_to_utc};

pub fn import_timeline() -> anyhow::Result<()> {
    let source = std::env::var_os("AURA_IMPORT_TIMELINE_DIR")
        .map(PathBuf::from)
        .ok_or_else(|| anyhow::anyhow!("missing source data directory"))?
        .canonicalize()?;
    let destination = std::env::var_os("PERSONAL_TIMELINE_DATA_DIR")
        .map(PathBuf::from)
        .ok_or_else(|| anyhow::anyhow!("missing destination data directory"))?;
    let parent = destination
        .parent()
        .ok_or_else(|| anyhow::anyhow!("missing destination parent"))?;
    fs::create_dir_all(parent)?;
    let destination = parent.canonicalize()?.join(
        destination
            .file_name()
            .ok_or_else(|| anyhow::anyhow!("missing destination name"))?,
    );
    anyhow::ensure!(
        !destination.exists() && !destination.starts_with(&source),
        "destination must be a new directory outside the source"
    );

    let crypto = CryptoStore::load_or_create()?;
    let key = Zeroizing::new(crypto.database_key_hex());
    let source_connection =
        Connection::open_with_flags(source.join("timeline.db"), OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    set_key(&source_connection, &key)?;

    let staged = tempfile::tempdir_in(parent)?;
    let mut copy = Connection::open(staged.path().join("timeline.db"))?;
    set_key(&copy, &key)?;
    let backup = Backup::new(&source_connection, &mut copy)?;
    backup.run_to_completion(128, Duration::from_millis(10), None)?;
    drop(backup);
    rewrite_paths(
        &mut copy,
        &source.join("captures"),
        &staged.path().join("captures"),
        &destination.join("captures"),
    )?;
    if let Some(bridge) = std::env::var_os("AURA_IMPORT_BRIDGE_DB") {
        import_bridge(&mut copy, Path::new(&bridge))?;
    }
    let integrity: String = copy.query_row("PRAGMA quick_check", [], |row| row.get(0))?;
    anyhow::ensure!(
        integrity == "ok",
        "migrated database did not pass integrity check"
    );
    drop(copy);
    fs::rename(staged.path(), &destination)?;
    Ok(())
}

fn set_key(database: &Connection, key: &str) -> rusqlite::Result<()> {
    database.pragma_update(None, "key", format!("x'{key}'"))?;
    database.busy_timeout(Duration::from_secs(3))
}

fn import_bridge(destination: &mut Connection, source: &Path) -> anyhow::Result<()> {
    let bridge = Connection::open_with_flags(source, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    let mut statement = bridge.prepare(
        "SELECT id,date,start_time,title,summary,project,created_at FROM calendar_events
         WHERE source='dsh_worker' AND review_state='confirmed' AND start_time<>''",
    )?;
    let transaction = destination.transaction()?;
    let mut rows = statement.query([])?;
    while let Some(row) = rows.next()? {
        let legacy_id: i64 = row.get(0)?;
        let date: String = row.get(1)?;
        let time: String = row.get(2)?;
        let title: String = row.get(3)?;
        let summary: String = row.get(4)?;
        let project: String = row.get(5)?;
        let created_at: f64 = row.get(6)?;
        let start = local_wall_time_to_utc(&date, &time)?;
        let timestamp = chrono::DateTime::from_timestamp(created_at as i64, 0)
            .ok_or_else(|| anyhow::anyhow!("invalid legacy event timestamp"))?
            .to_rfc3339();
        let id = format!("aura-dsh-{legacy_id}");
        let inserted = transaction.execute(
            "INSERT INTO events(id,event_date,title,summary,start_time,confidence,importance,project_name,anchor_type,manual,created_at,updated_at,start_at_utc)
             SELECT ?1,?2,?3,?4,?5,'high',70,?6,'日程',0,?7,?7,?8
             WHERE NOT EXISTS (SELECT 1 FROM events WHERE id=?1 OR (event_date=?2 AND title=?3 AND start_time=?5))",
            params![id, date, title, summary, time, project, timestamp, start],
        )?;
        if inserted != 0 {
            transaction.execute(
                "INSERT INTO evidence(id,event_id,evidence_type,source,timestamp,snippet,available,created_at)
                 VALUES(?1,?2,'manual','DSH 历史日程',?3,?4,1,?3)",
                params![format!("{id}-source"), id, timestamp, summary],
            )?;
        }
    }
    transaction.commit()?;
    Ok(())
}

fn rewrite_paths(
    connection: &mut Connection,
    source: &Path,
    staging: &Path,
    destination: &Path,
) -> anyhow::Result<()> {
    fs::create_dir(staging)?;
    let source = source.canonicalize().ok();
    let transaction = connection.transaction()?;
    let paths = {
        let mut statement = transaction.prepare(
            "SELECT encrypted_path FROM captures WHERE encrypted_path <> ''
             UNION SELECT locator FROM evidence WHERE evidence_type='screenshot' AND locator <> ''",
        )?;
        let rows = statement.query_map([], |row| row.get::<_, String>(0))?;
        rows.collect::<Result<BTreeSet<_>, _>>()?
    };
    for path in paths {
        let file = Path::new(&path).canonicalize().ok().filter(|file| {
            source
                .as_deref()
                .is_some_and(|directory| file.parent() == Some(directory))
                && file.is_file()
        });
        if let Some(file) = file {
            let name = file.file_name().expect("capture has a file name");
            fs::copy(&file, staging.join(name))?;
            let new_path = destination.join(name);
            transaction.execute(
                "UPDATE captures SET encrypted_path=?1 WHERE encrypted_path=?2",
                params![new_path.to_string_lossy(), path],
            )?;
            transaction.execute(
                "UPDATE evidence SET locator=?1 WHERE evidence_type='screenshot' AND locator=?2",
                params![new_path.to_string_lossy(), path],
            )?;
        } else {
            transaction.execute(
                "UPDATE captures SET encrypted_path='', analysis_status=CASE WHEN analysis_status='pending' THEN 'expired' ELSE analysis_status END WHERE encrypted_path=?1",
                [&path],
            )?;
            transaction.execute(
                "UPDATE evidence SET locator=NULL, available=0 WHERE evidence_type='screenshot' AND locator=?1",
                [&path],
            )?;
        }
    }
    transaction.execute(
        "UPDATE app_settings SET json=json_set(json,'$.recordingPaused',json('true'),'$.provider.hasApiKey',json('false'),'$.launchOnStartup',json('false')) WHERE id=1",
        [],
    )?;
    transaction.commit()?;
    Ok(())
}
