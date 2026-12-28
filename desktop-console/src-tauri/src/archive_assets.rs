//! Archive files are immutable encrypted chunks. No caller supplies a filesystem path.
use crate::{
    crypto::CryptoStore,
    db::Database,
    error::{ApiError, AppError, AppResult},
    state::AppState,
};
use base64::{Engine, engine::general_purpose::STANDARD};
use rusqlite::{Connection, params};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{fs, io::Read, path::Path};
use uuid::Uuid;

const CHUNK: usize = 384 * 1024;
fn invalid() -> AppError {
    AppError::Validation("附件分块或文件校验失败".into())
}
fn check_space(dir: &Path) -> AppResult<()> {
    if fs2::available_space(dir)? < 5 * 1024 * 1024 * 1024 + CHUNK as u64 {
        return Err(AppError::Validation(
            "磁盘剩余不足 5 GB，附件任务已暂停".into(),
        ));
    }
    Ok(())
}
impl Database {
    pub(crate) fn asset_link(&self, record: &str, msg: &str, key: &str) -> AppResult<String> {
        Ok(self.connection.lock().query_row("SELECT a.id FROM source_message_assets a JOIN source_record_items i ON i.id=a.item_id WHERE i.source_record_id=?1 AND i.external_item_id=?2 AND a.asset_key=?3",params![record,msg,key],|r|r.get(0))?)
    }
    pub fn asset_request(&self, crypto: &CryptoStore, v: &Value, local: bool) -> AppResult<Value> {
        let id = if local {
            v["id"].as_str().ok_or_else(invalid)?.to_owned()
        } else {
            self.asset_link(
                v["record"].as_str().ok_or_else(invalid)?,
                v["message"].as_str().ok_or_else(invalid)?,
                v["key"].as_str().ok_or_else(invalid)?,
            )?
        };
        let uuid = Uuid::parse_str(&id).map_err(|_| invalid())?;
        let index = v["index"].as_u64().unwrap_or(0);
        let pending = self.asset_dir.join(format!("pending-{uuid}"));
        let c = self.connection.lock();
        let hash: Option<String> = c.query_row(
            "SELECT hash FROM source_message_assets WHERE id=?1",
            [&id],
            |r| r.get(0),
        )?;
        if local && v["op"] == "read" {
            let hash = hash.ok_or_else(invalid)?;
            let chunks: u64 = c.query_row(
                "SELECT chunks FROM source_assets WHERE hash=?1",
                [&hash],
                |r| r.get(0),
            )?;
            if index >= chunks {
                return Err(invalid());
            }
            let bytes = crypto.decrypt_file(&self.asset_dir.join(&hash).join(index.to_string()))?;
            return Ok(json!({"data":STANDARD.encode(bytes),"last":index+1==chunks,"hash":hash}));
        }
        if hash.is_some() {
            return Ok(json!({"saved":true,"hash":hash}));
        }
        if v["op"] == "failed" {
            c.execute(
                "UPDATE source_message_assets SET reason=?2 WHERE id=?1",
                params![id, v["reason"].as_str().unwrap_or("原件不可用")],
            )?;
            if pending.exists() {
                fs::remove_dir_all(&pending)?
            }
            return Ok(json!({"saved":false}));
        }
        if v["op"] == "status" {
            return Ok(json!({"saved":false}));
        }
        if v["op"] != "write" || index > 1_000_000 {
            return Err(invalid());
        }
        if let Some(transfer) = v["transfer"].as_str() {
            let token = Uuid::parse_str(transfer).map_err(|_| invalid())?;
            if index > 0 && fs::read_to_string(pending.join("transfer"))? != token.to_string() {
                return Err(invalid());
            }
        }
        let bytes = STANDARD
            .decode(v["data"].as_str().ok_or_else(invalid)?)
            .map_err(|_| invalid())?;
        if bytes.len() > CHUNK {
            return Err(invalid());
        }
        fs::create_dir_all(&self.asset_dir)?;
        check_space(&self.asset_dir)?;
        if index == 0 && pending.exists() {
            fs::remove_dir_all(&pending)?
        }
        if index > 0 && !pending.join((index - 1).to_string()).exists() {
            return Err(invalid());
        }
        if index == 0
            && let Some(transfer) = v["transfer"].as_str()
        {
            fs::create_dir_all(&pending)?;
            fs::write(pending.join("transfer"), transfer)?;
        }
        crypto.encrypt_to_file(&bytes, &pending.join(index.to_string()))?;
        if v["last"] == true {
            let size = v["size"].as_u64().ok_or_else(invalid)?;
            if let Some(mime) = v["mime"].as_str().filter(|s| s.len() <= 150) {
                c.execute(
                    "UPDATE source_message_assets SET mime=?2 WHERE id=?1",
                    params![id, mime],
                )?;
            }
            let digest = self.commit_asset(
                &c,
                crypto,
                &pending,
                &id,
                index + 1,
                size,
                v["hash"].as_str(),
            )?;
            return Ok(json!({"saved":true,"hash":digest}));
        }
        Ok(json!({"saved":false}))
    }

    fn commit_asset(
        &self,
        c: &Connection,
        crypto: &CryptoStore,
        dir: &Path,
        id: &str,
        chunks: u64,
        size: u64,
        expected: Option<&str>,
    ) -> AppResult<String> {
        let mut digest = Sha256::new();
        let mut total = 0;
        for i in 0..chunks {
            let bytes = crypto.decrypt_file(&dir.join(i.to_string()))?;
            total += bytes.len() as u64;
            digest.update(bytes);
        }
        let hash = hex::encode(digest.finalize());
        if total != size || expected.is_some_and(|e| e != hash) {
            return Err(invalid());
        }
        let dest = self.asset_dir.join(&hash);
        let tx = c.unchecked_transaction()?;
        tx.execute(
            "INSERT OR IGNORE INTO source_assets VALUES(?1,?2,?3)",
            params![hash, total, chunks],
        )?;
        if tx.execute(
            "UPDATE source_message_assets SET hash=?2,reason=NULL WHERE id=?1 AND hash IS NULL",
            params![id, hash],
        )? != 1
        {
            return Err(invalid());
        }
        if !dest.exists() {
            fs::rename(dir, &dest)?;
        } else {
            fs::remove_dir_all(dir)?;
        }
        tx.commit()?;
        Ok(hash)
    }

    pub fn store_reader(
        &self,
        crypto: &CryptoStore,
        id: &str,
        mut reader: impl Read,
        size: u64,
    ) -> AppResult<()> {
        if self.connection.lock().query_row(
            "SELECT hash IS NOT NULL FROM source_message_assets WHERE id=?1",
            [id],
            |r| r.get::<_, bool>(0),
        )? {
            return Ok(());
        }
        fs::create_dir_all(&self.asset_dir)?;
        let dir = tempfile::tempdir_in(&self.asset_dir)?;
        let mut buf = vec![0; CHUNK];
        let mut n = 0;
        let mut total = 0;
        loop {
            check_space(dir.path())?;
            let len = reader.read(&mut buf)?;
            if len == 0 && n > 0 {
                break;
            }
            total += len as u64;
            if total > size {
                return Err(invalid());
            }
            crypto.encrypt_to_file(&buf[..len], &dir.path().join(n.to_string()))?;
            n += 1;
            if len == 0 {
                break;
            }
        }
        self.commit_asset(
            &self.connection.lock(),
            crypto,
            dir.path(),
            id,
            n,
            size,
            None,
        )?;
        Ok(())
    }
    pub fn remove_orphan_assets(&self, c: &Connection) -> AppResult<Vec<String>> {
        let hashes=c.prepare("SELECT hash FROM source_assets WHERE NOT EXISTS(SELECT 1 FROM source_message_assets WHERE source_message_assets.hash=source_assets.hash)")?.query_map([],|r|r.get::<_,String>(0))?.collect::<Result<Vec<_>,_>>()?;
        for h in &hashes {
            c.execute("DELETE FROM source_assets WHERE hash=?1", [h])?;
        }
        Ok(hashes)
    }
    pub fn cleanup_assets(&self, c: &Connection, hashes: Vec<String>) -> AppResult<()> {
        let tx = rusqlite::Transaction::new_unchecked(c, rusqlite::TransactionBehavior::Immediate)?;
        for hash in hashes {
            if hash.len() != 64 || !hash.bytes().all(|b| b.is_ascii_hexdigit()) {
                continue;
            }
            // A concurrent importer may have restored a reference after the deletion committed.
            if !tx.query_row(
                "SELECT EXISTS(SELECT 1 FROM source_assets WHERE hash=?1)",
                [&hash],
                |r| r.get::<_, bool>(0),
            )? {
                let dir = self.asset_dir.join(hash);
                if dir.exists() {
                    fs::remove_dir_all(dir)?;
                }
            }
        }
        tx.commit()?;
        Ok(())
    }
}

#[tauri::command]
pub fn archive_asset(state: tauri::State<'_, AppState>, request: Value) -> Result<Value, ApiError> {
    state
        .database
        .asset_request(&state.crypto, &request, true)
        .map_err(ApiError::from)
}
