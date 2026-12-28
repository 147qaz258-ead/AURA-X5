use std::{
    collections::{HashMap, HashSet},
    fs,
    path::{Path, PathBuf},
    time::UNIX_EPOCH,
};

use rusqlite::{OptionalExtension, params};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use uuid::Uuid;

use crate::{
    db::Database,
    domain::{
        ConnectorRecord, ObsidianAppendInput, ObsidianNoteDetail, ObsidianNoteSummary,
        ObsidianSyncReport, ObsidianVaultConfigInput,
    },
    error::{AppError, AppResult},
};

const MAX_NOTE_BYTES: u64 = 2 * 1024 * 1024;
const SKIP_DIRS: &[&str] = &[".obsidian", ".trash", ".git", "node_modules", ".smart-env"];
/// Vault 同步进度回调内部触发间隔（每 N 个文件触发一次，由命令层再节流）。
const PROGRESS_INTERVAL: u64 = 25;

fn sha256_hex(content: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(content.as_bytes());
    hex::encode(hasher.finalize())
}

fn parse_markdown_metadata(
    content: &str,
    fallback_title: &str,
) -> (String, Value, Vec<String>, Vec<String>, String) {
    let mut fm_map = Map::new();
    let mut tags_set = HashSet::new();
    let mut body = content;

    // Parse simple YAML frontmatter block if present at start of file.
    let trimmed_bom = content.trim_start_matches('\u{feff}');
    if let Some(rest) = trimmed_bom
        .strip_prefix("---\n")
        .or_else(|| trimmed_bom.strip_prefix("---\r\n"))
        && let Some(end_idx) = rest.find("\n---").or_else(|| rest.find("\r\n---"))
    {
        let fm_block = &rest[..end_idx];
        let after = &rest[end_idx..];
        if let Some(newline_pos) = after.trim_start_matches(['\r', '\n']).find('\n') {
            body = &after.trim_start_matches(['\r', '\n'])[newline_pos + 1..];
        } else {
            body = "";
        }

        let mut current_list_key: Option<String> = None;
        let mut current_list: Vec<Value> = Vec::new();
        for raw_line in fm_block.lines() {
            let line = raw_line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            if let Some(item) = line.strip_prefix("- ")
                && current_list_key.is_some()
            {
                let cleaned = item.trim().trim_matches(['"', '\'']);
                if !cleaned.is_empty() {
                    current_list.push(Value::String(cleaned.to_owned()));
                }
                continue;
            }
            if let Some(key) = current_list_key.take() {
                fm_map.insert(key, Value::Array(std::mem::take(&mut current_list)));
            }
            if let Some((k, v)) = line.split_once(':') {
                let key = k.trim().to_owned();
                let val = v.trim();
                if val.is_empty() {
                    current_list_key = Some(key);
                } else if val.starts_with('[') && val.ends_with(']') {
                    let arr: Vec<Value> = val[1..val.len() - 1]
                        .split(',')
                        .map(|s| s.trim().trim_matches(['"', '\'']))
                        .filter(|s| !s.is_empty())
                        .map(|s| Value::String(s.to_owned()))
                        .collect();
                    fm_map.insert(key, Value::Array(arr));
                } else {
                    fm_map.insert(key, Value::String(val.trim_matches(['"', '\'']).to_owned()));
                }
            }
        }
        if let Some(key) = current_list_key {
            fm_map.insert(key, Value::Array(current_list));
        }
    }

    // Collect frontmatter tags.
    if let Some(val) = fm_map.get("tags").or_else(|| fm_map.get("tag")) {
        match val {
            Value::Array(arr) => {
                for item in arr {
                    if let Some(s) = item.as_str() {
                        let t = s.trim().trim_start_matches('#');
                        if !t.is_empty() {
                            tags_set.insert(t.to_owned());
                        }
                    }
                }
            }
            Value::String(s) => {
                for part in s.split(|c: char| c == ',' || c.is_whitespace()) {
                    let t = part.trim().trim_start_matches('#');
                    if !t.is_empty() {
                        tags_set.insert(t.to_owned());
                    }
                }
            }
            _ => {}
        }
    }

    // Extract inline #tags and [[wikilinks]] outside code fences.
    let mut wikilinks_set = HashSet::new();
    let mut in_code = false;
    let mut heading_title: Option<String> = None;
    let mut preview_lines = Vec::new();

    for line in body.lines() {
        let trimmed = line.trim();
        if trimmed.starts_with("```") {
            in_code = !in_code;
            continue;
        }
        if in_code {
            continue;
        }
        if heading_title.is_none()
            && let Some(h1) = trimmed.strip_prefix("# ")
            && !h1.trim().is_empty()
        {
            heading_title = Some(h1.trim().to_owned());
        }
        if !trimmed.is_empty() && preview_lines.len() < 4 {
            preview_lines.push(trimmed);
        }

        // Parse [[target]] and [[target|alias]] and [[target#section]]
        let mut rest = trimmed;
        while let Some(start) = rest.find("[[") {
            let after_start = &rest[start + 2..];
            if let Some(end) = after_start.find("]]") {
                let raw_link = &after_start[..end];
                let target = raw_link
                    .split('|')
                    .next()
                    .unwrap_or(raw_link)
                    .split('#')
                    .next()
                    .unwrap_or(raw_link)
                    .trim();
                if !target.is_empty() && target.len() <= 200 {
                    wikilinks_set.insert(target.to_owned());
                }
                rest = &after_start[end + 2..];
            } else {
                break;
            }
        }

        // Parse inline #tags (preceded by start-of-line, whitespace, or CJK/ASCII punctuation;
        // excludes markdown headings like "# Title" and URL/wikilink anchors).
        let chars: Vec<char> = trimmed.chars().collect();
        let mut idx = 0usize;
        let mut in_wikilink = false;
        while idx < chars.len() {
            if idx + 1 < chars.len() && chars[idx] == '[' && chars[idx + 1] == '[' {
                in_wikilink = true;
                idx += 2;
                continue;
            }
            if idx + 1 < chars.len() && chars[idx] == ']' && chars[idx + 1] == ']' {
                in_wikilink = false;
                idx += 2;
                continue;
            }
            if !in_wikilink && chars[idx] == '#' {
                let prev_ok = idx == 0
                    || chars[idx - 1].is_whitespace()
                    || matches!(
                        chars[idx - 1],
                        '。' | '，' | '；' | '、' | '！' | '？' | '（' | '【' | '(' | ',' | ';'
                    );
                let next_ok = idx + 1 < chars.len()
                    && !chars[idx + 1].is_whitespace()
                    && chars[idx + 1] != '#';
                if prev_ok && next_ok {
                    let mut end = idx + 1;
                    while end < chars.len()
                        && (chars[end].is_alphanumeric()
                            || matches!(chars[end], '_' | '-' | '/')
                            || (chars[end] as u32 >= 0x4E00 && chars[end] as u32 <= 0x9FFF))
                    {
                        end += 1;
                    }
                    let cleaned: String = chars[idx + 1..end].iter().collect();
                    if !cleaned.is_empty() && cleaned.len() <= 64 {
                        tags_set.insert(cleaned);
                    }
                    idx = end;
                    continue;
                }
            }
            idx += 1;
        }
    }

    let title = fm_map
        .get("title")
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
        .or(heading_title)
        .unwrap_or_else(|| fallback_title.to_owned());

    let mut tags: Vec<String> = tags_set.into_iter().collect();
    tags.sort();
    let mut wikilinks: Vec<String> = wikilinks_set.into_iter().collect();
    wikilinks.sort();

    let preview: String = preview_lines.join(" ").chars().take(300).collect();
    (title, Value::Object(fm_map), tags, wikilinks, preview)
}

fn walk_markdown_files(root: &Path, current: &Path, out: &mut Vec<PathBuf>) -> AppResult<()> {
    let entries = fs::read_dir(current).map_err(|err| {
        AppError::Validation(format!("无法读取目录「{}」：{err}", current.display()))
    })?;
    for entry in entries.flatten() {
        let path = entry.path();
        let Ok(ft) = entry.file_type() else {
            continue;
        };
        if ft.is_symlink() {
            continue;
        }
        if ft.is_dir() {
            let name = entry.file_name();
            let name_str = name.to_string_lossy();
            if name_str.starts_with('.') || SKIP_DIRS.contains(&name_str.as_ref()) {
                continue;
            }
            let _ = walk_markdown_files(root, &path, out);
        } else if ft.is_file()
            && path
                .extension()
                .and_then(|e| e.to_str())
                .is_some_and(|ext| ext.eq_ignore_ascii_case("md"))
        {
            out.push(path);
        }
    }
    Ok(())
}

fn note_summary_from_row(row: &rusqlite::Row<'_>) -> rusqlite::Result<ObsidianNoteSummary> {
    let tags_raw: String = row.get(5)?;
    let links_raw: String = row.get(6)?;
    Ok(ObsidianNoteSummary {
        id: row.get(0)?,
        connector_id: row.get(1)?,
        relative_path: row.get(2)?,
        absolute_path: row.get(3)?,
        title: row.get(4)?,
        tags: serde_json::from_str(&tags_raw).unwrap_or_default(),
        wikilinks: serde_json::from_str(&links_raw).unwrap_or_default(),
        preview: row.get(7)?,
        content_hash: row.get(8)?,
        updated_at: row.get(9)?,
    })
}

impl Database {
    pub fn list_connectors(&self) -> AppResult<Vec<ConnectorRecord>> {
        let connection = self.connection.lock();
        let mut stmt = connection.prepare(
            "SELECT id,connector_type,display_name,config_json,status,last_sync_at,last_error,synced_count,created_at,updated_at
             FROM connectors ORDER BY updated_at DESC",
        )?;
        let rows = stmt.query_map([], |row| {
            let config_raw: String = row.get(3)?;
            Ok(ConnectorRecord {
                id: row.get(0)?,
                connector_type: row.get(1)?,
                display_name: row.get(2)?,
                config: serde_json::from_str(&config_raw).unwrap_or_else(|_| json!({})),
                status: row.get(4)?,
                last_sync_at: row.get(5)?,
                last_error: row.get(6)?,
                synced_count: row.get(7)?,
                created_at: row.get(8)?,
                updated_at: row.get(9)?,
            })
        })?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn set_connector_status(
        &self,
        connector_id: &str,
        status: &str,
    ) -> AppResult<ConnectorRecord> {
        if !matches!(status, "running" | "paused" | "revoked") {
            return Err(AppError::Validation("不支持的连接器状态切换".into()));
        }
        let now = self.clock.now_utc().to_rfc3339();
        {
            let connection = self.connection.lock();
            let updated = connection.execute(
                "UPDATE connectors SET status=?2, updated_at=?3 WHERE id=?1",
                params![connector_id, status, now],
            )?;
            if updated == 0 {
                return Err(AppError::NotFound(connector_id.into()));
            }
        }
        self.list_connectors()?
            .into_iter()
            .find(|c| c.id == connector_id)
            .ok_or_else(|| AppError::NotFound(connector_id.into()))
    }

    pub fn delete_connector(&self, connector_id: &str) -> AppResult<()> {
        let connection = self.connection.lock();
        let transaction = connection.unchecked_transaction()?;
        transaction.execute(
            "DELETE FROM obsidian_notes_fts WHERE note_id IN (SELECT id FROM obsidian_notes WHERE connector_id=?1)",
            params![connector_id],
        )?;
        let deleted =
            transaction.execute("DELETE FROM connectors WHERE id=?1", params![connector_id])?;
        if deleted == 0 {
            return Err(AppError::NotFound(connector_id.into()));
        }
        transaction.commit()?;
        Ok(())
    }

    pub fn configure_obsidian_vault(
        &self,
        input: &ObsidianVaultConfigInput,
    ) -> AppResult<ConnectorRecord> {
        let trimmed = input.vault_path.trim().trim_matches('"');
        if trimmed.is_empty() {
            return Err(AppError::Validation(
                "请手动指定本地 Obsidian Vault 目录路径（AURA 不会猜测默认 Vault）".into(),
            ));
        }
        let path = Path::new(trimmed);
        let canonical = fs::canonicalize(path).map_err(|err| {
            AppError::Validation(format!("Obsidian Vault 路径不可访问「{trimmed}」：{err}"))
        })?;
        if !canonical.is_dir() {
            return Err(AppError::Validation(
                "指定的 Obsidian Vault 路径不是文件夹".into(),
            ));
        }
        // Strip Windows \\?\ extended prefix for clean display while keeping exact path.
        let clean_path = canonical
            .to_string_lossy()
            .trim_start_matches(r"\\?\")
            .to_owned();
        let default_name = canonical
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "Obsidian Vault".into());
        let display_name = input
            .display_name
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or(&default_name)
            .to_owned();
        let now = self.clock.now_utc().to_rfc3339();
        let config_json = json!({ "vaultPath": clean_path }).to_string();

        let connector_id = {
            let connection = self.connection.lock();
            let existing: Option<String> = connection
                .query_row(
                    "SELECT id FROM connectors WHERE connector_type='obsidian_vault' AND json_extract(config_json,'$.vaultPath')=?1",
                    params![clean_path],
                    |row| row.get(0),
                )
                .optional()?;
            if let Some(id) = existing {
                connection.execute(
                    "UPDATE connectors SET display_name=?2, status='running', last_error=NULL, updated_at=?3 WHERE id=?1",
                    params![id, display_name, now],
                )?;
                id
            } else {
                let id = Uuid::new_v4().to_string();
                connection.execute(
                    "INSERT INTO connectors(id,connector_type,display_name,config_json,status,cursor_json,synced_count,created_at,updated_at)
                     VALUES(?1,'obsidian_vault',?2,?3,'running','{}',0,?4,?4)",
                    params![id, display_name, config_json, now],
                )?;
                id
            }
        };

        self.list_connectors()?
            .into_iter()
            .find(|c| c.id == connector_id)
            .ok_or_else(|| AppError::NotFound(connector_id))
    }

    pub fn sync_obsidian_vault(
        &self,
        connector_id: &str,
        force_rebuild: bool,
    ) -> AppResult<ObsidianSyncReport> {
        self.sync_obsidian_vault_with_progress(connector_id, force_rebuild, |_, _, _| {})
    }

    /// Vault 同步主流程：通过 `progress(phase, processed, total)` 上报进度，
    /// `phase` 依次为 "scan"（扫描文件）、"index"（逐文件索引）、"finalize"（提交收尾）。
    /// 回调每个文件都会触发一次，节流（约每 25 个文件或阶段切换）由调用方负责。
    pub fn sync_obsidian_vault_with_progress(
        &self,
        connector_id: &str,
        force_rebuild: bool,
        mut progress: impl FnMut(&'static str, u64, Option<u64>) + Send,
    ) -> AppResult<ObsidianSyncReport> {
        let (vault_path_str, status): (String, String) = {
            let connection = self.connection.lock();
            let row: Option<(String, String)> = connection
                .query_row(
                    "SELECT config_json, status FROM connectors WHERE id=?1 AND connector_type='obsidian_vault'",
                    params![connector_id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?;
            let (cfg_raw, st) = row.ok_or_else(|| AppError::NotFound(connector_id.into()))?;
            let cfg: Value = serde_json::from_str(&cfg_raw).unwrap_or_else(|_| json!({}));
            let vp = cfg
                .get("vaultPath")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_owned();
            (vp, st)
        };

        if status == "paused" && !force_rebuild {
            return Err(AppError::Validation(
                "该 Obsidian 连接器当前处于暂停状态，请先恢复后再同步。".into(),
            ));
        }

        let vault_root = PathBuf::from(&vault_path_str);
        if !vault_root.is_dir() {
            let now = self.clock.now_utc().to_rfc3339();
            let _ = self.connection.lock().execute(
                "UPDATE connectors SET status='unavailable', last_error=?2, updated_at=?3 WHERE id=?1",
                params![connector_id, format!("Vault 目录不可访问：{vault_path_str}"), now],
            );
            return Err(AppError::Validation(format!(
                "Obsidian Vault 目录不可访问：{vault_path_str}"
            )));
        }

        let mut md_files = Vec::new();
        walk_markdown_files(&vault_root, &vault_root, &mut md_files)?;
        md_files.sort();
        let total_files = md_files.len() as u64;
        progress("scan", total_files, Some(total_files));

        let now = self.clock.now_utc().to_rfc3339();
        let mut updated_count = 0usize;
        let mut unchanged_count = 0usize;
        let mut removed_count = 0usize;
        let mut processed: u64 = 0;

        {
            let connection = self.connection.lock();
            let transaction = connection.unchecked_transaction()?;

            let mut existing_map: HashMap<String, (String, i64, i64, String)> = HashMap::new();
            {
                let mut stmt = transaction.prepare(
                    "SELECT relative_path, id, file_mtime_ms, file_size, content_hash
                     FROM obsidian_notes WHERE connector_id=?1 AND deleted=0",
                )?;
                let rows = stmt.query_map(params![connector_id], |row| {
                    Ok((
                        row.get::<_, String>(0)?,
                        row.get::<_, String>(1)?,
                        row.get::<_, i64>(2)?,
                        row.get::<_, i64>(3)?,
                        row.get::<_, String>(4)?,
                    ))
                })?;
                for row in rows {
                    let (rel, id, mtime, size, hash) = row?;
                    existing_map.insert(rel, (id, mtime, size, hash));
                }
            }

            let mut seen_paths = HashSet::new();
            for file_path in md_files {
                let Ok(meta) = fs::metadata(&file_path) else {
                    continue;
                };
                if meta.len() > MAX_NOTE_BYTES {
                    continue;
                }
                let rel_path = file_path
                    .strip_prefix(&vault_root)
                    .unwrap_or(&file_path)
                    .to_string_lossy()
                    .replace('\\', "/");
                seen_paths.insert(rel_path.clone());

                let mtime_ms = meta
                    .modified()
                    .ok()
                    .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                    .map(|d| d.as_millis() as i64)
                    .unwrap_or(0);
                let file_size = meta.len() as i64;

                if !force_rebuild
                    && let Some((_, prev_mtime, prev_size, _)) = existing_map.get(&rel_path)
                    && *prev_mtime == mtime_ms
                    && *prev_size == file_size
                {
                    unchanged_count += 1;
                    processed += 1;
                    if processed % PROGRESS_INTERVAL == 0 {
                        progress("index", processed, Some(total_files));
                    }
                    continue;
                }

                let Ok(content) = fs::read_to_string(&file_path) else {
                    continue;
                };
                let content_hash = sha256_hex(&content);
                let fallback_title = file_path
                    .file_stem()
                    .map(|s| s.to_string_lossy().to_string())
                    .unwrap_or_else(|| rel_path.clone());
                let (title, frontmatter, tags, wikilinks, preview) =
                    parse_markdown_metadata(&content, &fallback_title);
                let abs_path = file_path.to_string_lossy().to_string();

                let note_id = existing_map
                    .get(&rel_path)
                    .map(|(id, _, _, _)| id.clone())
                    .unwrap_or_else(|| Uuid::new_v4().to_string());

                let fm_json = serde_json::to_string(&frontmatter)?;
                let tags_json = serde_json::to_string(&tags)?;
                let links_json = serde_json::to_string(&wikilinks)?;

                transaction.execute(
                    "INSERT INTO obsidian_notes(
                        id,connector_id,relative_path,absolute_path,title,frontmatter_json,tags_json,wikilinks_json,
                        content_preview,content_hash,file_mtime_ms,file_size,deleted,indexed_at,updated_at
                     ) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,0,?13,?13)
                     ON CONFLICT(connector_id,relative_path) DO UPDATE SET
                        absolute_path=excluded.absolute_path,
                        title=excluded.title,
                        frontmatter_json=excluded.frontmatter_json,
                        tags_json=excluded.tags_json,
                        wikilinks_json=excluded.wikilinks_json,
                        content_preview=excluded.content_preview,
                        content_hash=excluded.content_hash,
                        file_mtime_ms=excluded.file_mtime_ms,
                        file_size=excluded.file_size,
                        deleted=0,
                        updated_at=excluded.updated_at",
                    params![
                        note_id,
                        connector_id,
                        rel_path,
                        abs_path,
                        title,
                        fm_json,
                        tags_json,
                        links_json,
                        preview,
                        content_hash,
                        mtime_ms,
                        file_size,
                        now
                    ],
                )?;

                // Keep FTS index exact for this note.
                transaction.execute(
                    "DELETE FROM obsidian_notes_fts WHERE note_id=?1",
                    params![note_id],
                )?;
                transaction.execute(
                    "INSERT INTO obsidian_notes_fts(note_id,title,relative_path,tags,wikilinks,content)
                     VALUES(?1,?2,?3,?4,?5,?6)",
                    params![
                        note_id,
                        title,
                        rel_path,
                        tags.join(" "),
                        wikilinks.join(" "),
                        content.chars().take(64_000).collect::<String>()
                    ],
                )?;
                updated_count += 1;
                processed += 1;
                if processed % PROGRESS_INTERVAL == 0 {
                    progress("index", processed, Some(total_files));
                }
            }

            // Mark disappeared files as deleted and remove from FTS.
            for (old_rel, (old_id, _, _, _)) in &existing_map {
                if !seen_paths.contains(old_rel) {
                    transaction.execute(
                        "UPDATE obsidian_notes SET deleted=1, updated_at=?2 WHERE id=?1",
                        params![old_id, now],
                    )?;
                    transaction.execute(
                        "DELETE FROM obsidian_notes_fts WHERE note_id=?1",
                        params![old_id],
                    )?;
                    removed_count += 1;
                }
            }

            let indexed_count = seen_paths.len() as i64;
            transaction.execute(
                "UPDATE connectors SET status='running', last_sync_at=?2, last_error=NULL, synced_count=?3, updated_at=?2 WHERE id=?1",
                params![connector_id, now, indexed_count],
            )?;
            transaction.commit()?;
            progress("finalize", total_files, Some(total_files));

            Ok(ObsidianSyncReport {
                connector_id: connector_id.into(),
                vault_path: vault_path_str,
                indexed_count: seen_paths.len(),
                updated_count,
                unchanged_count,
                removed_count,
                synced_at: now,
            })
        }
    }

    pub fn search_obsidian_notes(
        &self,
        query: &str,
        connector_id: Option<&str>,
        tag: Option<&str>,
        limit: usize,
    ) -> AppResult<Vec<ObsidianNoteSummary>> {
        let query = query.trim();
        let connector_id = connector_id.unwrap_or("").trim();
        let tag = tag.unwrap_or("").trim().trim_start_matches('#');
        let like_query = format!("%{query}%");
        let like_tag = format!("%\"{tag}\"%");
        let fts_query = query
            .split_whitespace()
            .map(|token| format!("\"{}\"*", token.replace('"', "\"\"")))
            .collect::<Vec<_>>()
            .join(" AND ");

        let connection = self.connection.lock();
        let mut stmt = connection.prepare(
            "SELECT id,connector_id,relative_path,absolute_path,title,tags_json,wikilinks_json,
                    content_preview,content_hash,updated_at
             FROM obsidian_notes
             WHERE deleted=0
               AND (?1='' OR connector_id=?1)
               AND (?2='' OR tags_json LIKE ?3)
               AND (?4='' OR title LIKE ?5 OR relative_path LIKE ?5 OR tags_json LIKE ?5 OR wikilinks_json LIKE ?5
                    OR id IN (SELECT note_id FROM obsidian_notes_fts WHERE obsidian_notes_fts MATCH ?6))
             ORDER BY updated_at DESC LIMIT ?7",
        )?;
        let rows = stmt.query_map(
            params![
                connector_id,
                tag,
                like_tag,
                query,
                like_query,
                fts_query,
                limit.clamp(1, 200) as i64
            ],
            note_summary_from_row,
        )?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn get_obsidian_note(&self, note_id: &str) -> AppResult<ObsidianNoteDetail> {
        let (note, frontmatter): (ObsidianNoteSummary, Value) = {
            let connection = self.connection.lock();
            connection
                .query_row(
                    "SELECT id,connector_id,relative_path,absolute_path,title,tags_json,wikilinks_json,
                            content_preview,content_hash,updated_at,frontmatter_json
                     FROM obsidian_notes WHERE id=?1 AND deleted=0",
                    params![note_id],
                    |row| {
                        let summary = note_summary_from_row(row)?;
                        let fm_raw: String = row.get(10)?;
                        Ok((summary, serde_json::from_str(&fm_raw).unwrap_or_else(|_| json!({}))))
                    },
                )
                .optional()?
                .ok_or_else(|| AppError::NotFound(note_id.into()))?
        };

        let (content, live_content_hash, file_available) =
            match fs::read_to_string(&note.absolute_path) {
                Ok(text) => {
                    let hash = sha256_hex(&text);
                    (text, hash, true)
                }
                Err(_) => (note.preview.clone(), note.content_hash.clone(), false),
            };

        // Compute backlinks from other indexed notes in the same vault.
        let stem = Path::new(&note.relative_path)
            .file_stem()
            .map(|s| s.to_string_lossy().to_lowercase())
            .unwrap_or_default();
        let title_lower = note.title.to_lowercase();
        let rel_no_ext = note
            .relative_path
            .strip_suffix(".md")
            .unwrap_or(&note.relative_path)
            .to_lowercase();

        let backlinks = {
            let connection = self.connection.lock();
            let mut stmt = connection.prepare(
                "SELECT id,connector_id,relative_path,absolute_path,title,tags_json,wikilinks_json,
                        content_preview,content_hash,updated_at
                 FROM obsidian_notes WHERE connector_id=?1 AND id!=?2 AND deleted=0",
            )?;
            let candidates = stmt
                .query_map(params![note.connector_id, note.id], note_summary_from_row)?
                .collect::<Result<Vec<_>, _>>()?;
            candidates
                .into_iter()
                .filter(|other| {
                    other.wikilinks.iter().any(|link| {
                        let l = link.to_lowercase();
                        l == stem || l == title_lower || l == rel_no_ext
                    })
                })
                .collect()
        };

        Ok(ObsidianNoteDetail {
            note,
            frontmatter,
            content,
            live_content_hash,
            file_available,
            backlinks,
        })
    }

    pub fn append_obsidian_note(
        &self,
        input: &ObsidianAppendInput,
    ) -> AppResult<ObsidianNoteDetail> {
        let heading = input.heading.trim();
        let body = input.body.trim();
        if heading.is_empty() || body.is_empty() {
            return Err(AppError::Validation("追加标题与正文均不能为空".into()));
        }
        let detail = self.get_obsidian_note(&input.note_id)?;
        if !detail.file_available {
            return Err(AppError::Validation(
                "原始 Obsidian 笔记文件不存在或不可读".into(),
            ));
        }
        // Strict version/hash check before write to prevent overwriting concurrent user edits (PRD 5.6).
        if detail.live_content_hash != input.expected_content_hash.trim() {
            return Err(AppError::Validation(
                "检测到该 Obsidian 笔记在磁盘上已被外部修改（内容哈希已变化），已阻止写入以避免覆盖你的修改；请刷新后再试。".into(),
            ));
        }

        let now = self.clock.now_utc().to_rfc3339();
        let separator = if detail.content.ends_with('\n') {
            ""
        } else {
            "\n"
        };
        let updated_content = format!(
            "{}{separator}\n---\n\n## {heading}\n> 由 AURA 追加于 {now}\n\n{body}\n",
            detail.content
        );
        fs::write(&detail.note.absolute_path, updated_content.as_bytes())
            .map_err(|err| AppError::Validation(format!("写入 Obsidian 笔记失败：{err}")))?;

        let _ = self.sync_obsidian_vault(&detail.note.connector_id, true)?;
        self.get_obsidian_note(&input.note_id)
    }

    pub fn open_obsidian_note_in_os(&self, note_id: &str) -> AppResult<()> {
        let detail = self.get_obsidian_note(note_id)?;
        if !detail.file_available {
            return Err(AppError::Validation("原始笔记文件已不存在".into()));
        }
        #[cfg(windows)]
        {
            use std::process::Command;
            Command::new("cmd")
                .args(["/C", "start", "", &detail.note.absolute_path])
                .spawn()
                .map_err(|err| AppError::Validation(format!("无法调用系统打开笔记：{err}")))?;
        }
        Ok(())
    }
}
