use std::collections::HashSet;

use crate::memory_extractor::text_similarity_percent;

#[derive(Debug, Clone)]
pub(crate) struct ConflictCandidateMemory {
    pub id: String,
    pub title: String,
    pub content: String,
    pub memory_type: String,
    pub project_id: Option<String>,
    pub project_name: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct DetectedMemoryConflict {
    pub memory_a_id: String,
    pub memory_b_id: String,
    pub project_id: Option<String>,
    pub reason: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Polarity {
    Affirmative,
    Prohibitive,
    Neutral,
}

pub(crate) fn detect_conflicts(
    memories: &[ConflictCandidateMemory],
) -> Vec<DetectedMemoryConflict> {
    let mut conflicts = Vec::new();
    let mut seen_pairs = HashSet::new();

    for i in 0..memories.len() {
        for j in (i + 1)..memories.len() {
            let left = &memories[i];
            let right = &memories[j];

            if !same_scope(left, right) {
                continue;
            }
            if let Some(reason) = compare_pair_for_conflict(left, right) {
                let (a, b) = if left.id < right.id {
                    (left.id.clone(), right.id.clone())
                } else {
                    (right.id.clone(), left.id.clone())
                };
                if seen_pairs.insert((a.clone(), b.clone())) {
                    conflicts.push(DetectedMemoryConflict {
                        memory_a_id: a,
                        memory_b_id: b,
                        project_id: left.project_id.clone().or_else(|| right.project_id.clone()),
                        reason,
                    });
                }
            }
        }
    }

    conflicts
}

fn same_scope(left: &ConflictCandidateMemory, right: &ConflictCandidateMemory) -> bool {
    match (&left.project_id, &right.project_id) {
        (Some(a), Some(b)) => a == b,
        _ => match (&left.project_name, &right.project_name) {
            (Some(a), Some(b)) => a.eq_ignore_ascii_case(b),
            (None, None) => true,
            _ => false,
        },
    }
}

fn compare_pair_for_conflict(
    left: &ConflictCandidateMemory,
    right: &ConflictCandidateMemory,
) -> Option<String> {
    let left_text = format!("{} {}", left.title, left.content);
    let right_text = format!("{} {}", right.title, right.content);
    let similarity = text_similarity_percent(&left_text, &right_text);

    // 1. Opposing directive polarity on overlapping topic (e.g., "采用/必须" vs "禁止/不采用").
    let left_polarity = detect_polarity(&left_text);
    let right_polarity = detect_polarity(&right_text);
    if similarity >= 25
        && matches!(
            (left_polarity, right_polarity),
            (Polarity::Affirmative, Polarity::Prohibitive)
                | (Polarity::Prohibitive, Polarity::Affirmative)
        )
    {
        return Some(format!(
            "同一主题存在相反决策/约束表述（主题重合度 {similarity}%，一侧为启用/必须，另一侧为禁止/不采用）"
        ));
    }

    // 2. Same topic with conflicting explicit numeric/endpoint/port/version/date values.
    if similarity >= 35 {
        let left_vals = extract_structured_values(&left_text);
        let right_vals = extract_structured_values(&right_text);
        if !left_vals.is_empty() && !right_vals.is_empty() && left_vals != right_vals {
            let only_left: Vec<_> = left_vals.difference(&right_vals).take(2).cloned().collect();
            let only_right: Vec<_> = right_vals.difference(&left_vals).take(2).cloned().collect();
            if !only_left.is_empty() && !only_right.is_empty() {
                return Some(format!(
                    "同一主题（重合度 {similarity}%）的关键数值/标识不一致：{} vs {}",
                    only_left.join("、"),
                    only_right.join("、")
                ));
            }
        }
    }

    let _ = (&left.memory_type, &right.memory_type);
    None
}

fn detect_polarity(text: &str) -> Polarity {
    let lower = text.to_lowercase();
    let prohibitive_markers = [
        "禁止",
        "不得",
        "不采用",
        "不要使用",
        "不使用",
        "禁用",
        "弃用",
        "移除",
        "关闭",
        "取消",
        "拒绝",
        "must not",
        "do not use",
        "disable",
        "forbid",
        "never use",
    ];
    let affirmative_markers = [
        "必须",
        "采用",
        "启用",
        "优先使用",
        "默认开启",
        "始终保持",
        "使用",
        "保留",
        "开启",
        "must use",
        "always enable",
        "prefer",
        "adopt",
    ];

    let has_prohibitive = prohibitive_markers
        .iter()
        .any(|m| text.contains(m) || lower.contains(m));
    let has_affirmative = affirmative_markers
        .iter()
        .any(|m| text.contains(m) || lower.contains(m));

    match (has_prohibitive, has_affirmative) {
        (true, false) => Polarity::Prohibitive,
        (false, true) => Polarity::Affirmative,
        (true, true) => {
            // If prohibitive appears first or explicitly negates an action, treat as prohibitive.
            if text.contains("禁止")
                || text.contains("不得")
                || text.contains("不采用")
                || text.contains("禁用")
            {
                Polarity::Prohibitive
            } else {
                Polarity::Neutral
            }
        }
        (false, false) => Polarity::Neutral,
    }
}

fn extract_structured_values(text: &str) -> HashSet<String> {
    let mut values = HashSet::new();
    for raw in text.split(|c: char| {
        c.is_whitespace()
            || matches!(
                c,
                '，' | '。' | '；' | ',' | ';' | '(' | ')' | '（' | '）' | '【' | '】'
            )
    }) {
        let token = raw.trim_matches(|c: char| matches!(c, ':' | '：' | '"' | '\'' | '`'));
        if token.is_empty() {
            continue;
        }
        // Capture IPv4 addresses, ISO dates, port/pin/frequency values, semantic versions
        let has_digit = token.chars().any(|c| c.is_ascii_digit());
        if !has_digit {
            continue;
        }
        let is_ipv4 = token.split('.').count() == 4
            && token
                .split('.')
                .all(|part| !part.is_empty() && part.chars().all(|c| c.is_ascii_digit()));
        let is_iso_date =
            token.len() == 10 && token.as_bytes()[4] == b'-' && token.as_bytes()[7] == b'-';
        let is_unit_value = token.ends_with("Hz")
            || token.ends_with("kHz")
            || token.ends_with("MHz")
            || token.ends_with("ms")
            || token.ends_with("FPS")
            || token.ends_with("号")
            || token.starts_with("GPIO")
            || token.starts_with("v0.")
            || token.starts_with("v1.")
            || token.starts_with("v2.")
            || (token.len() >= 4 && token.len() <= 5 && token.chars().all(|c| c.is_ascii_digit()));
        if is_ipv4 || is_iso_date || is_unit_value {
            values.insert(token.to_owned());
        }
    }
    values
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn detects_opposing_polarity_conflict_on_same_project_topic() {
        let list = vec![
            ConflictCandidateMemory {
                id: "m1".into(),
                title: "RDK 32 号引脚 PWM 分配".into(),
                content: "决定：物理 32 号引脚必须专用于舵机 50Hz PWM 控制。".into(),
                memory_type: "decision".into(),
                project_id: Some("p1".into()),
                project_name: Some("AURA-X5".into()),
            },
            ConflictCandidateMemory {
                id: "m2".into(),
                title: "RDK 32 号引脚风扇配置".into(),
                content: "禁止物理 32 号引脚用于舵机 PWM，应改为风扇控制。".into(),
                memory_type: "decision".into(),
                project_id: Some("p1".into()),
                project_name: Some("AURA-X5".into()),
            },
        ];
        let found = detect_conflicts(&list);
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].memory_a_id, "m1");
        assert_eq!(found[0].memory_b_id, "m2");
        assert!(found[0].reason.contains("相反决策"));
    }

    #[test]
    fn detects_conflicting_ip_or_port_values_on_same_topic() {
        let list = vec![
            ConflictCandidateMemory {
                id: "a".into(),
                title: "RDK X5 局域网地址配置".into(),
                content: "当前 RDK X5 开发板局域网 IP 地址配置为 192.168.174.219 端口 18080".into(),
                memory_type: "fact".into(),
                project_id: Some("p1".into()),
                project_name: Some("AURA-X5".into()),
            },
            ConflictCandidateMemory {
                id: "b".into(),
                title: "RDK X5 局域网地址配置".into(),
                content: "当前 RDK X5 开发板局域网 IP 地址配置为 192.168.175.219 端口 18080".into(),
                memory_type: "fact".into(),
                project_id: Some("p1".into()),
                project_name: Some("AURA-X5".into()),
            },
        ];
        let found = detect_conflicts(&list);
        assert_eq!(found.len(), 1);
        assert!(found[0].reason.contains("192.168.174.219"));
        assert!(found[0].reason.contains("192.168.175.219"));
    }

    #[test]
    fn does_not_merge_or_flag_memories_from_different_projects() {
        let list = vec![
            ConflictCandidateMemory {
                id: "m1".into(),
                title: "传输协议选择".into(),
                content: "本项目必须使用 WebSocket 推送实时状态。".into(),
                memory_type: "decision".into(),
                project_id: Some("p1".into()),
                project_name: Some("AURA-X5".into()),
            },
            ConflictCandidateMemory {
                id: "m2".into(),
                title: "传输协议选择".into(),
                content: "本项目禁止使用 WebSocket，改用纯串口协议。".into(),
                memory_type: "decision".into(),
                project_id: Some("p2".into()),
                project_name: Some("OtherProject".into()),
            },
        ];
        assert!(detect_conflicts(&list).is_empty());
    }
}
