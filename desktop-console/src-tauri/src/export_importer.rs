use std::path::Path;

use chrono::{DateTime, Utc};
use rusqlite::params;
use serde_json::{Value, json};
use uuid::Uuid;

use crate::{
    db::Database,
    domain::{
        OfficialExportImportInput, OfficialExportImportReport, SourceRecordCaptureInput,
        SourceRecordItemInput,
    },
    error::{AppError, AppResult},
};

const BATCH_SIZE: usize = 50;

#[derive(Debug, Clone)]
struct ParsedConversation {
    meta: Value,
    provider: String,
    parser_version: String,
    external_id: String,
    url: String,
    title: String,
    messages: Vec<SourceRecordItemInput>,
}

fn unix_to_rfc3339(value: &Value) -> Option<String> {
    if let Some(s) = value.as_str() {
        return DateTime::parse_from_rfc3339(s)
            .ok()
            .map(|dt| dt.with_timezone(&Utc).to_rfc3339());
    }
    let ts = value.as_f64()?;
    if !ts.is_finite() || ts <= 0.0 {
        return None;
    }
    let secs = if ts > 10_000_000_000.0 {
        (ts / 1000.0) as i64
    } else {
        ts as i64
    };
    DateTime::<Utc>::from_timestamp(secs, 0).map(|dt| dt.to_rfc3339())
}

fn sanitize_id(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 200 {
        return None;
    }
    if trimmed
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_'))
    {
        Some(trimmed.to_owned())
    } else {
        let cleaned: String = trimmed
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_'))
            .take(128)
            .collect();
        if cleaned.is_empty() {
            None
        } else {
            Some(cleaned)
        }
    }
}

fn canonical_url(provider: &str, external_id: &str) -> String {
    match provider {
        "chatgpt" => format!("https://chatgpt.com/c/{external_id}"),
        "deepseek" => format!("https://chat.deepseek.com/a/chat/s/{external_id}"),
        "claude" => format!("https://claude.ai/chat/{external_id}"),
        _ => format!("https://chatgpt.com/c/{external_id}"),
    }
}

fn detect_provider(root: &Value, hint: Option<&str>) -> AppResult<&'static str> {
    if let Some(h) = hint.map(str::trim).filter(|s| !s.is_empty()) {
        return match h.to_lowercase().as_str() {
            "chatgpt" | "openai" => Ok("chatgpt"),
            "deepseek" => Ok("deepseek"),
            "claude" | "anthropic" => Ok("claude"),
            other => Err(AppError::Validation(format!(
                "暂不支持官方导出平台：{other}（当前支持 chatgpt / deepseek / claude）"
            ))),
        };
    }

    let first = root
        .as_array()
        .and_then(|arr| arr.first())
        .or_else(|| {
            root.get("conversations")
                .and_then(|v| v.as_array())
                .and_then(|arr| arr.first())
        })
        .unwrap_or(root);

    if first.get("chat_messages").is_some() && first.get("uuid").is_some() {
        return Ok("claude");
    }
    if let Some(mapping) = first.get("mapping").and_then(|v| v.as_object()) {
        // Distinguish DeepSeek (fragments/REQUEST/RESPONSE) from ChatGPT (author.role / content.parts)
        let has_deepseek_fragments = mapping.values().any(|node| {
            node.get("message")
                .and_then(|m| m.get("fragments"))
                .is_some()
        });
        if has_deepseek_fragments {
            return Ok("deepseek");
        }
        return Ok("chatgpt");
    }
    if first.get("messages").is_some() {
        return Ok("deepseek");
    }
    Err(AppError::Validation(
        "无法识别导出文件格式：请提供 ChatGPT、DeepSeek 或 Claude 官方 conversations.json".into(),
    ))
}

fn parse_chatgpt_conversations(items: &[Value]) -> Vec<ParsedConversation> {
    use std::collections::{HashMap, HashSet};
    let mut out = vec![];
    for conv in items {
        let Some(external_id) = conv["conversation_id"]
            .as_str()
            .or_else(|| conv["id"].as_str())
            .and_then(sanitize_id)
        else {
            continue;
        };
        let Some(map) = conv["mapping"].as_object() else {
            continue;
        };
        let mut active = HashSet::new();
        // Without an explicit selection keep a single deterministic path for memory extraction.
        let mut cursor = conv["current_node"].as_str().or_else(|| {
            map.iter()
                .max_by(|a, b| {
                    a.1["message"]["create_time"]
                        .as_f64()
                        .unwrap_or_default()
                        .total_cmp(&b.1["message"]["create_time"].as_f64().unwrap_or_default())
                        .then_with(|| a.0.cmp(b.0))
                })
                .map(|(id, _)| id.as_str())
        });
        let mut intact = true;
        while let Some(id) = cursor {
            if !active.insert(id) {
                intact = false;
                break;
            }
            let Some(node) = map.get(id) else {
                intact = false;
                break;
            };
            cursor = node["parent"].as_str();
        }
        let mut children: HashMap<&str, Vec<&str>> = HashMap::new();
        let mut stack = vec![];
        for (id, node) in map {
            if let Some(parent) = node["parent"].as_str().filter(|p| map.contains_key(*p)) {
                children.entry(parent).or_default().push(id);
            } else {
                if node["parent"].is_string() {
                    intact = false
                }
                stack.push((id.as_str(), None::<String>));
            }
            if node["children"].as_array().is_some_and(|a| {
                a.iter()
                    .any(|child| !map.contains_key(child.as_str().unwrap_or("")))
            }) {
                intact = false
            }
        }
        let mut messages = vec![];
        let mut meta = json!({"nodes":{},"assetInventory":true});
        let mut seen = HashSet::new();
        while let Some((id, mut parent)) = stack.pop() {
            if !seen.insert(id) {
                continue;
            }
            let msg = &map[id]["message"];
            let role = msg["author"]["role"].as_str().unwrap_or("");
            let media_output = role == "tool"
                && msg["content"]["parts"].as_array().is_some_and(|parts| {
                    parts.iter().any(|part| part["asset_pointer"].is_string())
                });
            if (matches!(role, "user" | "assistant") || media_output)
                && msg["metadata"]["is_visually_hidden_from_conversation"] != true
            {
                let key = msg["id"]
                    .as_str()
                    .and_then(sanitize_id)
                    .unwrap_or_else(|| id.to_string());
                let role = if media_output { "assistant" } else { role };
                let mut content = if media_output {
                    String::new()
                } else {
                    extract_chatgpt_message_text(msg)
                };
                if content.contains("sandbox:/") {
                    meta["assetInventory"] = json!(false);
                }
                let mut assets = vec![];
                for part in msg["metadata"]["attachments"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .chain(msg["content"]["parts"].as_array().into_iter().flatten())
                {
                    let Some(pointer) = part["asset_pointer"]
                        .as_str()
                        .or_else(|| part["id"].as_str())
                    else {
                        continue;
                    };
                    let raw = pointer
                        .rsplit('/')
                        .next()
                        .unwrap_or("")
                        .split(['?', '#'])
                        .next()
                        .unwrap_or("");
                    if raw.is_empty() || assets.iter().any(|a: &Value| a["key"] == raw) {
                        continue;
                    }
                    let mime = part["mime_type"].as_str().unwrap_or("");
                    let name = part["name"].as_str().unwrap_or(raw);
                    let image = part["content_type"] == "image_asset_pointer"
                        || mime.starts_with("image/")
                        || [".png", ".jpg", ".jpeg", ".webp"]
                            .iter()
                            .any(|ext| name.to_lowercase().ends_with(ext));
                    assets.push(json!({"name":name,"key":raw,"mime":mime,"kind":if image{"image"}else{"file"},"reason":"导出包中未匹配到原文件"}));
                }
                if content.is_empty() && !assets.is_empty() {
                    content = "[附件]".into()
                }
                if !content.is_empty() {
                    meta["nodes"][&key] = json!({"parent":parent,"active":active.is_empty()||active.contains(id),"alias":id,"assets":assets});
                    parent = Some(key.clone());
                    messages.push(SourceRecordItemInput {
                        external_id: key,
                        role: role.into(),
                        ordinal: messages.len() as i64,
                        content,
                        source_timestamp: msg.get("create_time").and_then(unix_to_rfc3339),
                    });
                } else if !msg["content"].is_null() {
                    intact = false;
                }
            }
            if let Some(next) = children.get_mut(id) {
                next.sort_by_key(|child| active.contains(child));
                for child in next.iter() {
                    stack.push((*child, parent.clone()))
                }
            }
        }
        if !messages.is_empty() {
            meta["branches"] = json!(intact && seen.len() == map.len());
            meta["incomplete"] = json!(!intact || seen.len() != map.len());
            out.push(ParsedConversation {
                provider: "chatgpt".into(),
                parser_version: "chatgpt-export-v1".into(),
                url: canonical_url("chatgpt", &external_id),
                external_id,
                title: conv["title"]
                    .as_str()
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .unwrap_or("ChatGPT 对话")
                    .chars()
                    .take(125)
                    .collect(),
                messages,
                meta,
            });
        }
    }
    out
}
fn extract_chatgpt_message_text(msg: &Value) -> String {
    let Some(content) = msg.get("content") else {
        return String::new();
    };
    if let Some(parts) = content.get("parts").and_then(|v| v.as_array()) {
        let mut chunks = Vec::new();
        for part in parts {
            if let Some(s) = part.as_str() {
                if !s.trim().is_empty() {
                    chunks.push(s.to_owned());
                }
            } else if let Some(text) = part.get("text").and_then(|v| v.as_str()) {
                if !text.trim().is_empty() {
                    chunks.push(text.to_owned());
                }
            }
        }
        return chunks.join("\n").trim().to_owned();
    }
    content
        .get("text")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_owned()
}

fn parse_deepseek_conversations(items: &[Value]) -> Vec<ParsedConversation> {
    let mut out = Vec::new();
    for conv in items {
        let Some(raw_id) = conv.get("id").and_then(|v| v.as_str()) else {
            continue;
        };
        let Some(external_id) = sanitize_id(raw_id) else {
            continue;
        };
        let title = conv
            .get("title")
            .and_then(|v| v.as_str())
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("DeepSeek 对话")
            .chars()
            .take(125)
            .collect::<String>();

        let mut messages = Vec::new();
        let mut meta = json!({"nodes":{}});
        if let Some(mapping) = conv.get("mapping").and_then(|v| v.as_object()) {
            let mut stack = vec![("root", None::<String>, true)];
            let mut visited = std::collections::HashSet::new();
            let mut valid = true;
            while let Some((node_id, mut parent, active)) = stack.pop() {
                if !visited.insert(node_id) {
                    valid = false;
                    continue;
                }
                let Some(node) = mapping.get(node_id) else {
                    valid = false;
                    continue;
                };
                let start = messages.len();
                if let Some(msg) = node.get("message") {
                    let source_timestamp = msg.get("inserted_at").and_then(unix_to_rfc3339);
                    if let Some(fragments) = msg.get("fragments").and_then(|f| f.as_array()) {
                        for (frag_idx, frag) in fragments.iter().enumerate() {
                            let ftype = frag.get("type").and_then(|v| v.as_str()).unwrap_or("");
                            let role = match ftype {
                                "REQUEST" => "user",
                                "RESPONSE" => "assistant",
                                _ => continue,
                            };
                            let text = frag
                                .get("content")
                                .and_then(|v| v.as_str())
                                .unwrap_or("")
                                .trim();
                            if text.is_empty() {
                                continue;
                            }
                            let ordinal = messages.len() as i64;
                            messages.push(SourceRecordItemInput {
                                external_id: format!("ds-{node_id}-{frag_idx}"),
                                role: role.to_owned(),
                                ordinal,
                                content: text.to_owned(),
                                source_timestamp: source_timestamp.clone(),
                            });
                        }
                    } else if let Some(text) = msg.get("content").and_then(|v| v.as_str()) {
                        let role = msg.get("role").and_then(|v| v.as_str()).unwrap_or("");
                        if matches!(role, "user" | "assistant") && !text.trim().is_empty() {
                            let ordinal = messages.len() as i64;
                            messages.push(SourceRecordItemInput {
                                external_id: format!("ds-{node_id}"),
                                role: role.to_owned(),
                                ordinal,
                                content: text.trim().to_owned(),
                                source_timestamp,
                            });
                        }
                    }
                }
                for msg in &messages[start..] {
                    meta["nodes"][&msg.external_id] = json!({"parent":parent,"active":active});
                    parent = Some(msg.external_id.clone());
                }
                if let Some(children) = node["children"].as_array() {
                    for (i, child) in children.iter().enumerate() {
                        if let Some(next) = child.as_str() {
                            stack.push((next, parent.clone(), active && i + 1 == children.len()))
                        }
                    }
                }
            }
            meta["branches"] = json!(valid && visited.len() == mapping.len());
            meta["incomplete"] = json!(!valid || visited.len() != mapping.len());
        } else if let Some(list) = conv.get("messages").and_then(|v| v.as_array()) {
            for (idx, msg) in list.iter().enumerate() {
                let role = msg.get("role").and_then(|v| v.as_str()).unwrap_or("");
                let content = msg
                    .get("content")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .trim();
                if !matches!(role, "user" | "assistant") || content.is_empty() {
                    continue;
                }
                let msg_id = msg
                    .get("id")
                    .and_then(|v| v.as_str())
                    .and_then(sanitize_id)
                    .unwrap_or_else(|| format!("ds-msg-{idx}"));
                let source_timestamp = msg
                    .get("timestamp")
                    .or_else(|| msg.get("inserted_at"))
                    .and_then(unix_to_rfc3339);
                let ordinal = messages.len() as i64;
                messages.push(SourceRecordItemInput {
                    external_id: msg_id,
                    role: role.to_owned(),
                    ordinal,
                    content: content.to_owned(),
                    source_timestamp,
                });
            }
        }

        if !messages.is_empty() {
            out.push(ParsedConversation {
                meta,
                provider: "deepseek".into(),
                parser_version: "deepseek-export-v1".into(),
                url: canonical_url("deepseek", &external_id),
                external_id,
                title,
                messages,
            });
        }
    }
    out
}

fn parse_claude_conversations(items: &[Value]) -> Vec<ParsedConversation> {
    let mut out = Vec::new();
    for conv in items {
        let Some(raw_id) = conv.get("uuid").and_then(|v| v.as_str()) else {
            continue;
        };
        let Some(external_id) = sanitize_id(raw_id) else {
            continue;
        };
        let title = conv
            .get("name")
            .and_then(|v| v.as_str())
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("Claude 对话")
            .chars()
            .take(125)
            .collect::<String>();

        let Some(chat_messages) = conv.get("chat_messages").and_then(|v| v.as_array()) else {
            continue;
        };
        let mut meta = json!({"nodes":{}});
        let mut messages = Vec::new();
        for (idx, msg) in chat_messages.iter().enumerate() {
            let role = match msg.get("sender").and_then(|v| v.as_str()).unwrap_or("") {
                "human" | "user" => "user",
                "assistant" => "assistant",
                _ => continue,
            };
            let mut text = msg
                .get("text")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .trim()
                .to_owned();
            if text.is_empty()
                && let Some(blocks) = msg.get("content").and_then(|v| v.as_array())
            {
                text = blocks
                    .iter()
                    .filter_map(|b| b.get("text").and_then(|v| v.as_str()))
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .collect::<Vec<_>>()
                    .join("\n");
            }
            let assets:Vec<_>=["files","attachments"].iter().flat_map(|key|msg[*key].as_array().into_iter().flatten()).enumerate().map(|(n,file)|{
                let name=file["file_name"].as_str().or_else(||file["name"].as_str()).unwrap_or("附件");
                let mime=file["file_type"].as_str().or_else(||file["mime_type"].as_str()).unwrap_or("");
                json!({"key":file["uuid"].as_str().or_else(||file["file_uuid"].as_str()).map(str::to_owned).unwrap_or_else(||format!("attachment-{n}")),"name":name,"mime":mime,"kind":if mime.starts_with("image/"){"image"}else{"file"}})
            }).collect();
            if text.is_empty() && !assets.is_empty() {
                text = "[附件]".into()
            }
            if text.is_empty() {
                continue;
            }
            let msg_id = msg
                .get("uuid")
                .and_then(|v| v.as_str())
                .and_then(sanitize_id)
                .unwrap_or_else(|| format!("claude-msg-{idx}"));
            let parent = msg["parent_message_uuid"]
                .as_str()
                .filter(|p| !p.chars().all(|c| c == '0' || c == '-'));
            meta["nodes"][&msg_id] = json!({"parent":parent,"assets":assets,"active":true});
            let source_timestamp = msg.get("created_at").and_then(unix_to_rfc3339);
            let ordinal = messages.len() as i64;
            messages.push(SourceRecordItemInput {
                external_id: msg_id,
                role: role.to_owned(),
                ordinal,
                content: text.to_owned(),
                source_timestamp,
            });
        }

        if messages
            .iter()
            .any(|m| meta["nodes"][&m.external_id]["parent"].is_string())
        {
            let mut current = conv["current_leaf_message_uuid"]
                .as_str()
                .map(str::to_owned)
                .or_else(|| messages.last().map(|m| m.external_id.clone()));
            let mut chosen = std::collections::HashSet::new();
            while let Some(id) = current {
                if !chosen.insert(id.clone()) {
                    meta["incomplete"] = json!(true);
                    break;
                }
                if meta["nodes"][&id].is_null() {
                    meta["incomplete"] = json!(true);
                    break;
                }
                current = meta["nodes"][&id]["parent"].as_str().map(str::to_owned);
            }
            for item in &messages {
                meta["nodes"][&item.external_id]["active"] =
                    json!(chosen.contains(&item.external_id));
            }
        }
        if !messages.is_empty() {
            out.push(ParsedConversation {
                meta,
                provider: "claude".into(),
                parser_version: "claude-export-v1".into(),
                url: canonical_url("claude", &external_id),
                external_id,
                title,
                messages,
            });
        }
    }
    out
}

// Stream top-level arrays so multi-volume exports need only one conversation in memory.
fn stream_export(
    reader: impl std::io::Read,
    mut visit: impl FnMut(Value) -> AppResult<()>,
) -> AppResult<()> {
    use serde::de::{Deserializer, Error, MapAccess, SeqAccess, Visitor};
    struct Conversations<'a>(&'a mut dyn FnMut(Value) -> AppResult<()>);
    impl<'de> Visitor<'de> for Conversations<'_> {
        type Value = ();
        fn expecting(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
            write!(f, "会话对象或数组")
        }
        fn visit_seq<S: SeqAccess<'de>>(self, mut seq: S) -> Result<(), S::Error> {
            while let Some(v) = seq.next_element::<Value>()? {
                (self.0)(v).map_err(S::Error::custom)?
            }
            Ok(())
        }
        fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<(), M::Error> {
            let mut value = json!({});
            while let Some((k, v)) = map.next_entry::<String, Value>()? {
                value[k] = v
            }
            if let Some(list) = value["conversations"].as_array_mut() {
                for v in list.drain(..) {
                    (self.0)(v).map_err(M::Error::custom)?
                }
            } else {
                (self.0)(value).map_err(M::Error::custom)?
            }
            Ok(())
        }
    }
    let mut de = serde_json::Deserializer::from_reader(std::io::BufReader::new(reader));
    (&mut de).deserialize_any(Conversations(&mut visit))?;
    de.end()?;
    Ok(())
}
fn zip_err(e: zip::result::ZipError) -> AppError {
    AppError::Validation(format!("无法读取导出 ZIP：{e}"))
}

impl Database {
    #[cfg(test)]
    pub fn import_official_ai_export(
        &self,
        input: &OfficialExportImportInput,
    ) -> AppResult<OfficialExportImportReport> {
        self.import_archive(
            input,
            "legacy",
            &crate::crypto::CryptoStore::ephemeral_for_test(),
        )
    }
    pub fn import_archive(
        &self,
        input: &OfficialExportImportInput,
        account: &str,
        crypto: &crate::crypto::CryptoStore,
    ) -> AppResult<OfficialExportImportReport> {
        crate::archive::check_account(account)?;
        let trimmed_path = input.file_path.trim().trim_matches('"');
        let path = Path::new(trimmed_path);
        if !path.is_file() {
            return Err(AppError::Validation("请选择 JSON 或 ZIP 文件".into()));
        }
        let is_zip = path
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("zip"));
        let open_zip = || -> AppResult<_> {
            zip::ZipArchive::new(std::fs::File::open(path)?).map_err(zip_err)
        };
        let mut files = if is_zip { Some(open_zip()?) } else { None };
        let file_names: Vec<_> = files
            .iter()
            .flat_map(|z| z.file_names().map(str::to_owned))
            .collect();
        let mut total_raw = 0;
        let mut records = vec![];
        let mut imported_messages = 0;
        let mut provider = "";
        let now = self.clock.now_utc().to_rfc3339();
        let mut consume = |v: Value| -> AppResult<()> {
            total_raw += 1usize;
            let Ok(kind) = detect_provider(&v, input.provider_hint.as_deref()) else {
                return Ok(());
            };
            if !provider.is_empty() && provider != kind {
                return Err(AppError::Validation(
                    "导出包包含多个平台，请分别导入".into(),
                ));
            }
            let items = std::slice::from_ref(&v);
            let parsed = match kind {
                "chatgpt" => parse_chatgpt_conversations(items),
                "claude" => parse_claude_conversations(items),
                "deepseek" => parse_deepseek_conversations(items),
                _ => unreachable!(),
            };
            for conv in parsed {
                provider = kind;
                let generation = Uuid::new_v4().to_string();
                let total = conv.messages.len();
                let verified = conv.meta["incomplete"] != true;
                for (idx, chunk) in conv.messages.chunks(BATCH_SIZE).enumerate() {
                    let last = (idx + 1) * BATCH_SIZE >= total;
                    let record = self.capture_scoped(
                        &SourceRecordCaptureInput {
                            provider: conv.provider.clone(),
                            external_id: conv.external_id.clone(),
                            url: conv.url.clone(),
                            title: conv.title.clone(),
                            parser_version: conv.parser_version.clone(),
                            generation: generation.clone(),
                            expected_message_count: total as i64,
                            captured_at: now.clone(),
                            complete: last && verified,
                            complete_source_verified: last && verified,
                            commit_partial: last && !verified,
                            messages: chunk.to_vec(),
                        },
                        account,
                        &conv.meta,
                    )?;
                    if last {
                        if let Some(zip) = files.as_mut() {
                            for (mid, node) in conv.meta["nodes"].as_object().into_iter().flatten()
                            {
                                for asset in node["assets"].as_array().into_iter().flatten() {
                                    let key = asset["key"].as_str().unwrap_or("");
                                    let candidates: Vec<_> = file_names
                                        .iter()
                                        .filter(|entry| {
                                            let name = entry.rsplit('/').next().unwrap_or("");
                                            name == key
                                                || name
                                                    .strip_prefix(key)
                                                    .is_some_and(|s| s.starts_with(['-', '.', '_']))
                                        })
                                        .collect();
                                    let [entry] = candidates.as_slice() else {
                                        continue;
                                    };
                                    let link = self.asset_link(&record.id, mid, key)?;
                                    let result =
                                        zip.by_name(entry).map_err(zip_err).and_then(|file| {
                                            let size = file.size();
                                            self.store_reader(crypto, &link, file, size)
                                        });
                                    if let Err(err) = result {
                                        self.connection.lock().execute("UPDATE source_message_assets SET reason=?2 WHERE id=?1",params![link,err.to_string()])?;
                                    }
                                }
                            }
                        }
                        imported_messages += total;
                        records.push(record);
                    }
                }
            }
            Ok(())
        };
        if is_zip {
            let mut zip = open_zip()?;
            for entry in &file_names {
                let name = entry.rsplit('/').next().unwrap_or("").to_ascii_lowercase();
                if name.ends_with(".json")
                    && (name.starts_with("conversations") || name.ends_with("_conversations.json"))
                {
                    stream_export(zip.by_name(entry).map_err(zip_err)?, &mut consume)?;
                }
            }
        } else {
            stream_export(std::fs::File::open(path)?, &mut consume)?;
        }
        if records.is_empty() {
            return Err(AppError::Validation(
                "没有识别到有效会话，请检查来源平台与导出格式".into(),
            ));
        }
        let parser_version = records[0].parser_version.clone();
        // Persist connector status record for official export history.
        let connector_id = format!("ai-export-{provider}");
        let display_name = format!("{} 官方完整导出", provider.to_uppercase());
        let config_json = json!({ "lastFilePath": trimmed_path, "provider": provider }).to_string();
        let cursor_json = json!({
            "importedConversations": records.len(),
            "importedMessages": imported_messages,
            "parserVersion": parser_version
        })
        .to_string();
        {
            let connection = self.connection.lock();
            connection.execute(
                "INSERT INTO connectors(
                    id,connector_type,display_name,config_json,status,cursor_json,last_sync_at,last_error,synced_count,created_at,updated_at
                 ) VALUES(?1,'ai_official_export',?2,?3,'running',?4,?5,NULL,?6,?5,?5)
                 ON CONFLICT(id) DO UPDATE SET
                    display_name=excluded.display_name,
                    config_json=excluded.config_json,
                    status='running',
                    cursor_json=excluded.cursor_json,
                    last_sync_at=excluded.last_sync_at,
                    last_error=NULL,
                    synced_count=excluded.synced_count,
                    updated_at=excluded.updated_at",
                params![
                    connector_id,
                    display_name,
                    config_json,
                    cursor_json,
                    now,
                    records.len() as i64
                ],
            )?;
        }

        Ok(OfficialExportImportReport {
            provider: provider.into(),
            parser_version,
            file_path: trimmed_path.into(),
            imported_conversations: records.len(),
            imported_messages,
            skipped_conversations: total_raw.saturating_sub(records.len()),
            records,
        })
    }
}
