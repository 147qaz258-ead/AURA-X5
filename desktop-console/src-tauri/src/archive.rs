//! Scoped, additive archive metadata shared by Native Messaging and imports.
use crate::{
    db::Database,
    error::{ApiError, AppError, AppResult},
    state::AppState,
};
use rusqlite::{Connection, OptionalExtension, params};
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};
use uuid::Uuid;

pub fn check_account(s: &str) -> AppResult<()> {
    if s.trim().is_empty() || s.len() > 128 || s.chars().any(char::is_control) {
        return Err(AppError::Validation("请选择有效的本地账号标识".into()));
    }
    Ok(())
}

// Insert unseen runs before their next known anchor. Re-number only after the last batch.
pub fn merge_order(
    c: &Connection,
    id: &str,
    new: Vec<String>,
    full: bool,
) -> AppResult<HashMap<String, i64>> {
    let old=c.prepare("SELECT external_item_id,ordinal FROM source_record_items WHERE source_record_id=?1 ORDER BY ordinal,id")?.query_map([id],|r|Ok((r.get::<_,String>(0)?,r.get::<_,i64>(1)?)))?.collect::<Result<Vec<_>,_>>()?;
    let existing: HashSet<_> = old.iter().map(|v| v.0.as_str()).collect();
    let mut order = Vec::new();
    if full {
        let incoming: HashSet<_> = new.iter().cloned().collect();
        order = new;
        order.extend(
            old.iter()
                .filter(|v| !incoming.contains(&v.0))
                .map(|v| v.0.clone()),
        );
    } else {
        let mut before = HashMap::new();
        let mut pending = vec![];
        for key in new {
            if existing.contains(key.as_str()) {
                before.insert(key, std::mem::take(&mut pending));
            } else {
                pending.push(key)
            }
        }
        for (key, _) in &old {
            if let Some(mut run) = before.remove(key) {
                order.append(&mut run)
            }
            order.push(key.clone());
        }
        order.extend(pending);
    }
    let result: HashMap<_, _> = order
        .into_iter()
        .enumerate()
        .map(|(i, k)| (k, i as i64))
        .collect();
    let mut stmt=c.prepare("UPDATE source_record_items SET ordinal=?3 WHERE source_record_id=?1 AND external_item_id=?2")?;
    for (key, pos) in old {
        if pos != result[&key] {
            stmt.execute(params![id, key, result[&key]])?;
        }
    }
    Ok(result)
}

pub fn node_meta(c: &Connection, item: &str, node: &Value) -> AppResult<()> {
    if node["active"].is_boolean() {
        c.execute("INSERT INTO source_message_edges VALUES(?1,?2,?3) ON CONFLICT(item_id) DO UPDATE SET parent_external=coalesce(excluded.parent_external,parent_external),active=excluded.active",params![item,node["parent"].as_str(),node["active"].as_bool()])?;
    }
    for a in node["assets"].as_array().into_iter().flatten() {
        let key = a["key"].as_str().unwrap_or_default();
        if key.is_empty() || key.len() > 512 || key.contains("://") {
            return Err(AppError::Validation("无效的附件标识".into()));
        }
        let name = a["name"]
            .as_str()
            .unwrap_or("附件")
            .rsplit(['/', '\\'])
            .next()
            .unwrap_or("附件")
            .chars()
            .take(255)
            .collect::<String>();
        if a["kind"] == "image" && key != "v3-unresolved-image" {
            c.execute(
                "UPDATE OR IGNORE source_message_assets SET asset_key=?2,name=?3,mime=?4,reason=?5
                WHERE item_id=?1 AND asset_key='v3-unresolved-image' AND hash IS NULL",
                params![
                    item,
                    key,
                    name,
                    a["mime"].as_str().unwrap_or(""),
                    a["reason"].as_str().unwrap_or("等待获取原文件")
                ],
            )?;
        }
        c.execute("INSERT OR IGNORE INTO source_message_assets(id,item_id,asset_key,name,mime,kind,reason) VALUES(?1,?2,?3,?4,?5,?6,?7)",params![Uuid::new_v4().to_string(),item,key,name,a["mime"].as_str().unwrap_or(""),if a["kind"]=="image"{"image"}else{"file"},a["reason"].as_str().unwrap_or("等待获取原文件")])?;
    }
    Ok(())
}
pub fn coverage(c: &Connection, id: &str, meta: &Value, full: bool) -> AppResult<()> {
    let flag = |name: &str| {
        if full && meta[name] == true {
            "complete"
        } else if meta[name] == false {
            "partial"
        } else {
            "unknown"
        }
    };
    c.execute(
        "INSERT OR REPLACE INTO source_coverage VALUES(?1,?2,?3,?4,?4)",
        params![
            id,
            if full {
                "complete"
            } else if meta["continuous"] == true {
                "observed"
            } else {
                "partial"
            },
            flag("branches"),
            flag("assetInventory")
        ],
    )?;
    Ok(())
}
pub fn detail(c: &Connection, id: &str) -> AppResult<Value> {
    let mut out = json!({"edges":{},"versions":{},"assets":{},"coverage":{}});
    let mut st=c.prepare("SELECT external_item_id,parent_external,active FROM source_message_edges e JOIN source_record_items i ON e.item_id=i.id WHERE source_record_id=?1")?;
    let mut rows = st.query([id])?;
    while let Some(r) = rows.next()? {
        out["edges"][r.get::<_, String>(0)?] =
            json!({"parent":r.get::<_,Option<String>>(1)?,"active":r.get::<_,bool>(2)?});
    }
    let mut st=c.prepare("SELECT external_item_id,v.content,v.captured_at FROM source_message_versions v JOIN source_record_items i ON v.item_id=i.id WHERE source_record_id=?1 AND v.content_hash<>i.content_hash ORDER BY v.captured_at")?;
    let mut rows = st.query([id])?;
    while let Some(r) = rows.next()? {
        push(
            &mut out["versions"][r.get::<_, String>(0)?],
            json!({"content":r.get::<_,String>(1)?,"at":r.get::<_,String>(2)?}),
        );
    }
    let mut cov=c.query_row("SELECT body,branches,images,files FROM source_coverage WHERE record_id=?1",[id],|r|Ok(json!({"body":r.get::<_,String>(0)?,"branches":r.get::<_,String>(1)?,"images":r.get::<_,String>(2)?,"files":r.get::<_,String>(3)?}))).optional()?.unwrap_or(json!({}));
    let mut st=c.prepare("SELECT external_item_id,a.id,a.name,a.mime,a.kind,a.hash,a.reason,s.bytes FROM source_message_assets a JOIN source_record_items i ON a.item_id=i.id LEFT JOIN source_assets s ON a.hash=s.hash WHERE source_record_id=?1 ORDER BY a.rowid")?;
    let mut rows = st.query([id])?;
    let mut found = [false; 2];
    while let Some(r) = rows.next()? {
        let kind: String = r.get(4)?;
        let image = kind == "image";
        found[image as usize] = true;
        let hash: Option<String> = r.get(5)?;
        if hash.is_none() {
            cov[if image { "images" } else { "files" }] = json!("partial");
        }
        push(
            &mut out["assets"][r.get::<_, String>(0)?],
            json!({"id":r.get::<_,String>(1)?,"name":r.get::<_,String>(2)?,"mime":r.get::<_,String>(3)?,"kind":kind,"hash":hash,"reason":r.get::<_,Option<String>>(6)?,"bytes":r.get::<_,Option<i64>>(7)?}),
        );
    }
    for (i, key) in ["files", "images"].iter().enumerate() {
        if found[i] && cov[*key] == "unknown" {
            cov[*key] = json!("observed");
        }
        if !found[i] && cov[*key] == "complete" {
            cov[*key] = json!("na")
        }
    }
    out["coverage"] = cov;
    Ok(out)
}
fn push(v: &mut Value, value: Value) {
    if let Some(a) = v.as_array_mut() {
        a.push(value)
    } else {
        *v = json!([value])
    }
}

impl Database {
    pub fn sync_job(&self, job: &Value) -> AppResult<Value> {
        let id = job["id"].as_str().unwrap_or("");
        let account = job["account"].as_str().unwrap_or("");
        check_account(account)?;
        let provider = job["provider"].as_str().unwrap_or("");
        if Uuid::parse_str(id).is_err()
            || !["chatgpt", "claude", "deepseek", "gemini"].contains(&provider)
        {
            return Err(AppError::Validation("无效同步任务".into()));
        }
        let c = self.connection.lock();
        let tx = c.unchecked_transaction()?;
        tx.execute(
            "INSERT OR IGNORE INTO source_accounts(id) VALUES(?1)",
            [account],
        )?;
        tx.execute("INSERT INTO source_sync_jobs(id,provider,account_id,state,directory,reason) VALUES(?1,?2,?3,?4,?5,?6)
 ON CONFLICT(id) DO UPDATE SET state=CASE WHEN source_sync_jobs.state IN ('paused','cancelled') AND ?7=0 THEN source_sync_jobs.state ELSE excluded.state END,directory=excluded.directory,reason=excluded.reason,updated_at=CURRENT_TIMESTAMP WHERE provider=?2 AND account_id=?3",
 params![id,provider,account,job["state"].as_str().unwrap_or("running"),job["directory"].as_str().unwrap_or("unknown"),job["reason"].as_str(),job["resume"]==true])?;
        let state: String = tx.query_row(
            "SELECT state FROM source_sync_jobs WHERE id=?1 AND provider=?2 AND account_id=?3",
            params![id, provider, account],
            |r| r.get(0),
        )?;
        for entry in job["entries"].as_array().into_iter().flatten() {
            tx.execute("INSERT INTO source_conversation_index VALUES(?1,?2,?3,?4,?5,?6) ON CONFLICT(job_id,external_id) DO UPDATE SET state=excluded.state,reason=excluded.reason",
 params![id,entry["id"].as_str(),entry["url"].as_str().unwrap_or("").split(['?','#']).next(),entry["title"].as_str().unwrap_or(""),entry["state"].as_str().unwrap_or("pending"),entry["reason"].as_str()])?;
        }
        tx.commit()?;
        Ok(json!({"state":state}))
    }
}

#[tauri::command]
pub fn archive_progress(
    state: tauri::State<'_, AppState>,
    pause: Option<String>,
) -> Result<Value, ApiError> {
    let c = state.database.connection.lock();
    let load = || -> AppResult<Value> {
        if let Some(id) = pause {
            c.execute(
                "UPDATE source_sync_jobs SET state='paused' WHERE id=?1 AND state='running'",
                [id],
            )?;
        }
        let mut s=c.prepare("SELECT j.id,j.provider,j.account_id,j.state,j.directory,j.reason,count(i.external_id),coalesce(sum(i.state='done'),0),coalesce(sum(i.state='failed'),0) FROM source_sync_jobs j LEFT JOIN source_conversation_index i ON j.id=i.job_id GROUP BY j.id ORDER BY j.updated_at DESC,j.rowid DESC LIMIT 8")?;
        let jobs=s.query_map([],|r|Ok(json!({"id":r.get::<_,String>(0)?,"provider":r.get::<_,String>(1)?,"account":r.get::<_,String>(2)?,"state":r.get::<_,String>(3)?,"directory":r.get::<_,String>(4)?,"reason":r.get::<_,Option<String>>(5)?,"total":r.get::<_,i64>(6)?,"done":r.get::<_,i64>(7)?,"failed":r.get::<_,i64>(8)?})))?.collect::<Result<Vec<_>,_>>()?;
        let mut s=c.prepare("SELECT DISTINCT i.source_record_id FROM source_message_assets a JOIN source_record_items i ON a.item_id=i.id WHERE a.hash IS NULL")?;
        let missing = s
            .query_map([], |r| r.get::<_, String>(0))?
            .collect::<Result<Vec<_>, _>>()?;
        let bytes: i64 = c.query_row(
            "SELECT coalesce(sum(bytes),0) FROM source_assets",
            [],
            |r| r.get(0),
        )?;
        Ok(json!({"jobs":jobs,"missing":missing,"bytes":bytes}))
    };
    load().map_err(ApiError::from)
}

impl Database {
    pub(crate) fn archive_directory(
        &self,
        job: &str,
        offset: usize,
        failed_only: bool,
    ) -> AppResult<Vec<Value>> {
        let c = self.connection.lock();
        let mut stmt=c.prepare(
            "SELECT i.external_id,COALESCE(NULLIF(i.title,''),s.title,i.external_id),i.state,i.reason,s.id
             FROM source_conversation_index i JOIN source_sync_jobs j ON j.id=i.job_id
             LEFT JOIN source_records s ON s.provider=j.provider AND s.account_id=j.account_id
               AND s.external_id=i.external_id AND s.item_count>0
             WHERE j.id=?1 AND (?2=0 OR i.state='failed')
             ORDER BY i.rowid LIMIT 50 OFFSET ?3")?;
        Ok(stmt
            .query_map(params![job, failed_only, offset], |r| {
                Ok(json!({
                    "id":r.get::<_,String>(0)?,
                    "title":r.get::<_,String>(1)?,
                    "state":r.get::<_,String>(2)?,
                    "reason":r.get::<_,Option<String>>(3)?,
                    "record":r.get::<_,Option<String>>(4)?
                }))
            })?
            .collect::<Result<Vec<_>, _>>()?)
    }
}

#[tauri::command]
pub fn archive_directory(
    state: tauri::State<'_, AppState>,
    job: String,
    offset: usize,
    failed_only: bool,
) -> Result<Vec<Value>, ApiError> {
    state
        .database
        .archive_directory(&job, offset, failed_only)
        .map_err(ApiError::from)
}
