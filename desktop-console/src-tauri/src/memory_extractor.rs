use std::collections::HashSet;

use sha2::{Digest, Sha256};

use crate::domain::{SourceRecordDetail, SourceRecordItem};

pub(crate) const EXTRACTION_METHOD_RULES: &str = "deterministic_rules";
pub(crate) const EXTRACTION_MODEL_RULES: &str = "aura-memory-rules";
pub(crate) const EXTRACTION_PROMPT_VERSION: &str = "m2-rules-v1";

#[derive(Debug, Clone)]
pub(crate) struct ExtractedMemoryCandidate {
    pub title: String,
    pub content: String,
    pub memory_type: String,
    pub confidence: String,
    pub project_name: Option<String>,
    pub source_item_id: Option<String>,
    pub fingerprint: String,
}

pub(crate) fn normalize_fingerprint_text(text: &str) -> String {
    text.chars()
        .filter(|ch| ch.is_alphanumeric() || is_cjk(*ch))
        .flat_map(|ch| ch.to_lowercase())
        .collect()
}

pub(crate) fn compute_candidate_fingerprint(content: &str) -> String {
    let normalized = normalize_fingerprint_text(content);
    let mut hasher = Sha256::new();
    hasher.update(normalized.as_bytes());
    hex::encode(hasher.finalize())
}

pub(crate) fn text_similarity_percent(left: &str, right: &str) -> i64 {
    let left_tokens = similarity_tokens(left);
    let right_tokens = similarity_tokens(right);
    if left_tokens.is_empty() || right_tokens.is_empty() {
        return 0;
    }
    let intersection = left_tokens.intersection(&right_tokens).count() as f64;
    let union = left_tokens.union(&right_tokens).count() as f64;
    if union <= 0.0 {
        return 0;
    }
    ((intersection / union) * 100.0).round() as i64
}

pub(crate) fn extract_candidates_from_source(
    detail: &SourceRecordDetail,
) -> Vec<ExtractedMemoryCandidate> {
    let mut candidates = Vec::new();
    let mut seen_fingerprints = HashSet::new();
    let title_project = infer_project_name(&detail.record.title);

    for item in &detail.items {
        let segments = extract_meaningful_segments(&item.content);
        for segment in segments {
            let Some((memory_type, confidence)) = classify_segment(&segment, &item.role) else {
                continue;
            };
            let fingerprint = compute_candidate_fingerprint(&segment);
            if !seen_fingerprints.insert(fingerprint.clone()) {
                continue;
            }
            let project_name = infer_project_name(&segment).or_else(|| title_project.clone());
            let title = derive_candidate_title(&segment, &detail.record.title, &memory_type);
            candidates.push(ExtractedMemoryCandidate {
                title,
                content: segment,
                memory_type: memory_type.into(),
                confidence: confidence.into(),
                project_name,
                source_item_id: Some(item.id.clone()),
                fingerprint,
            });
            if candidates.len() >= 8 {
                return candidates;
            }
        }
    }

    // Deterministic fallback: if no explicit rule marker matched, take the most substantive
    // assistant conclusion as a low-confidence conversation candidate for human review.
    if candidates.is_empty()
        && let Some((item, summary)) = fallback_assistant_conclusion(&detail.items)
    {
        let fingerprint = compute_candidate_fingerprint(&summary);
        let project_name = infer_project_name(&summary).or(title_project);
        let title = derive_candidate_title(&summary, &detail.record.title, "conversation");
        candidates.push(ExtractedMemoryCandidate {
            title,
            content: summary,
            memory_type: "conversation".into(),
            confidence: "low".into(),
            project_name,
            source_item_id: Some(item.id.clone()),
            fingerprint,
        });
    }

    candidates
}

fn extract_meaningful_segments(content: &str) -> Vec<String> {
    let mut segments = Vec::new();
    let mut in_code_block = false;
    let mut current = String::new();

    for raw_line in content.lines() {
        let trimmed = raw_line.trim();
        if trimmed.starts_with("```") {
            in_code_block = !in_code_block;
            flush_segment(&mut current, &mut segments);
            continue;
        }
        if in_code_block {
            continue;
        }
        if trimmed.is_empty() {
            flush_segment(&mut current, &mut segments);
            continue;
        }
        let cleaned = strip_leading_list_marker(trimmed);
        if is_bullet_line(trimmed) {
            flush_segment(&mut current, &mut segments);
            if !cleaned.is_empty() {
                current.push_str(cleaned);
                flush_segment(&mut current, &mut segments);
            }
        } else {
            if !current.is_empty() {
                current.push(' ');
            }
            current.push_str(cleaned);
        }
    }
    flush_segment(&mut current, &mut segments);

    // Split overly long paragraphs into sentence-level statements when needed.
    let mut refined = Vec::new();
    for segment in segments {
        if segment.chars().count() <= 260 {
            refined.push(segment);
            continue;
        }
        for sentence in split_sentences(&segment) {
            let s = sentence.trim();
            if s.chars().count() >= 14 {
                refined.push(s.chars().take(400).collect());
            }
        }
    }
    refined
}

fn flush_segment(current: &mut String, out: &mut Vec<String>) {
    let trimmed = current.trim();
    if trimmed.chars().count() >= 14 {
        out.push(trimmed.chars().take(600).collect());
    }
    current.clear();
}

fn is_bullet_line(line: &str) -> bool {
    line.starts_with("- ")
        || line.starts_with("* ")
        || line.starts_with("• ")
        || line.split_once(". ").is_some_and(|(prefix, _)| {
            !prefix.is_empty() && prefix.chars().all(|c| c.is_ascii_digit())
        })
        || line.split_once("、").is_some_and(|(prefix, _)| {
            !prefix.is_empty() && prefix.chars().all(|c| c.is_ascii_digit())
        })
}

fn strip_leading_list_marker(line: &str) -> &str {
    let line = line
        .trim_start_matches("#")
        .trim()
        .trim_start_matches("- ")
        .trim_start_matches("* ")
        .trim_start_matches("• ");
    if let Some((prefix, rest)) = line.split_once(". ")
        && !prefix.is_empty()
        && prefix.chars().all(|c| c.is_ascii_digit())
    {
        return rest.trim();
    }
    if let Some((prefix, rest)) = line.split_once("、")
        && !prefix.is_empty()
        && prefix.chars().all(|c| c.is_ascii_digit())
    {
        return rest.trim();
    }
    line.trim()
}

fn split_sentences(text: &str) -> Vec<String> {
    let mut parts = Vec::new();
    let mut buf = String::new();
    for ch in text.chars() {
        buf.push(ch);
        if matches!(ch, '。' | '！' | '；' | '\n') {
            if !buf.trim().is_empty() {
                parts.push(buf.trim().to_owned());
            }
            buf.clear();
        }
    }
    if !buf.trim().is_empty() {
        parts.push(buf.trim().to_owned());
    }
    parts
}

fn classify_segment(segment: &str, role: &str) -> Option<(&'static str, &'static str)> {
    let trimmed = segment.trim();
    if trimmed.chars().count() < 14 {
        return None;
    }
    let is_question = trimmed.ends_with('?') || trimmed.ends_with('？');
    let lower = trimmed.to_lowercase();

    let decision_markers = [
        "决定",
        "确定",
        "采用",
        "选定",
        "最终方案",
        "核心原则",
        "原则：",
        "优先",
        "不采用",
        "禁止",
        "不得",
        "必须",
        "decided",
        "decision:",
        "must not",
        "should use",
    ];
    if contains_any(trimmed, &lower, &decision_markers) && (!is_question || role == "assistant") {
        let confidence =
            if role == "assistant" || trimmed.contains("决定") || trimmed.contains("确定") {
                "high"
            } else {
                "medium"
            };
        return Some(("decision", confidence));
    }

    let schedule_markers = [
        "截止",
        "会议",
        "评审",
        "日程",
        "安排在",
        "deadline",
        "meeting",
        "schedule",
    ];
    if contains_any(trimmed, &lower, &schedule_markers) && !is_question {
        let has_date_hint = trimmed.contains("月")
            || trimmed.contains("周")
            || trimmed.contains(':')
            || has_iso_date(trimmed);
        return Some(("schedule", if has_date_hint { "medium" } else { "low" }));
    }

    let task_markers = [
        "下一步",
        "待办",
        "需要实现",
        "需要完成",
        "需要修复",
        "计划开发",
        "后续开发",
        "todo",
        "action item",
        "next step",
    ];
    if contains_any(trimmed, &lower, &task_markers) && !is_question {
        return Some(("task", "medium"));
    }

    let project_markers = [
        "项目目标",
        "阶段",
        "里程碑",
        "架构",
        "当前进度",
        "路线图",
        "milestone",
        "roadmap",
        "architecture",
    ];
    if contains_any(trimmed, &lower, &project_markers) && !is_question {
        return Some(("project", "medium"));
    }

    let fact_markers = [
        "配置为",
        "硬件型号",
        "文件路径",
        "路径：",
        "偏好",
        "约束",
        "基线",
        "版本号",
        "端口",
        "ip ",
        "baseline",
        "hardware",
        "endpoint",
    ];
    if contains_any(trimmed, &lower, &fact_markers) && !is_question {
        return Some(("fact", "medium"));
    }

    None
}

fn contains_any(raw: &str, lower: &str, markers: &[&str]) -> bool {
    markers
        .iter()
        .any(|marker| raw.contains(marker) || lower.contains(marker))
}

fn has_iso_date(text: &str) -> bool {
    let bytes = text.as_bytes();
    if bytes.len() < 10 {
        return false;
    }
    for window in bytes.windows(10) {
        if window[0..4].iter().all(|b| b.is_ascii_digit())
            && window[4] == b'-'
            && window[5..7].iter().all(|b| b.is_ascii_digit())
            && window[7] == b'-'
            && window[8..10].iter().all(|b| b.is_ascii_digit())
        {
            return true;
        }
    }
    false
}

fn infer_project_name(text: &str) -> Option<String> {
    let lower = text.to_lowercase();
    let known_projects = [
        ("aura-x5", "AURA-X5"),
        ("aura memory", "AURA Memory"),
        ("physicallink", "PhysicalLink"),
        ("personal timeline", "Personal Timeline"),
        ("rdk x5", "RDK X5"),
        ("obsidian", "Obsidian"),
    ];
    for (needle, canonical) in known_projects {
        if lower.contains(needle) {
            return Some(canonical.into());
        }
    }
    None
}

fn derive_candidate_title(segment: &str, source_title: &str, memory_type: &str) -> String {
    let first_clause = segment
        .split(['。', '！', '；', '\n'])
        .next()
        .unwrap_or(segment)
        .trim();
    let candidate: String = first_clause.chars().take(48).collect();
    if candidate.chars().count() >= 8 {
        if first_clause.chars().count() > 48 {
            format!("{candidate}…")
        } else {
            candidate
        }
    } else {
        let prefix = match memory_type {
            "decision" => "决策候选",
            "task" => "任务候选",
            "schedule" => "日程候选",
            "project" => "项目进展",
            "fact" => "事实记录",
            _ => "对话要点",
        };
        format!(
            "{prefix} · {}",
            source_title.chars().take(36).collect::<String>()
        )
    }
}

fn fallback_assistant_conclusion(
    items: &[SourceRecordItem],
) -> Option<(&SourceRecordItem, String)> {
    items
        .iter()
        .rev()
        .find(|item| item.role == "assistant" && item.content.trim().chars().count() >= 18)
        .map(|item| {
            let clean = item
                .content
                .lines()
                .map(str::trim)
                .filter(|line| !line.is_empty() && !line.starts_with("```"))
                .collect::<Vec<_>>()
                .join(" ");
            let summary: String = clean.chars().take(360).collect();
            (item, summary)
        })
        .filter(|(_, summary)| summary.chars().count() >= 18)
}

fn is_cjk(ch: char) -> bool {
    matches!(ch as u32, 0x4E00..=0x9FFF | 0x3400..=0x4DBF)
}

fn similarity_tokens(text: &str) -> HashSet<String> {
    let mut tokens = HashSet::new();
    let mut ascii_word = String::new();
    let mut cjk_chars = Vec::new();

    for ch in text.chars() {
        if ch.is_ascii_alphanumeric() {
            ascii_word.push(ch.to_ascii_lowercase());
            if cjk_chars.len() >= 2 {
                push_cjk_bigrams(&cjk_chars, &mut tokens);
            }
            cjk_chars.clear();
        } else if is_cjk(ch) {
            if ascii_word.len() >= 2 {
                tokens.insert(std::mem::take(&mut ascii_word));
            } else {
                ascii_word.clear();
            }
            cjk_chars.push(ch);
        } else {
            if ascii_word.len() >= 2 {
                tokens.insert(std::mem::take(&mut ascii_word));
            } else {
                ascii_word.clear();
            }
            if cjk_chars.len() >= 2 {
                push_cjk_bigrams(&cjk_chars, &mut tokens);
            }
            cjk_chars.clear();
        }
    }
    if ascii_word.len() >= 2 {
        tokens.insert(ascii_word);
    }
    if cjk_chars.len() >= 2 {
        push_cjk_bigrams(&cjk_chars, &mut tokens);
    }
    tokens
}

fn push_cjk_bigrams(chars: &[char], out: &mut HashSet<String>) {
    for pair in chars.windows(2) {
        let mut bigram = String::with_capacity(6);
        bigram.push(pair[0]);
        bigram.push(pair[1]);
        out.insert(bigram);
    }
}
