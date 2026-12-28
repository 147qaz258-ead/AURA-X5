use std::time::Duration;

use aes_gcm::{
    Aes256Gcm, Nonce,
    aead::{Aead, Payload},
};
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use rand::{RngCore, rngs::OsRng};

use crate::{
    domain::{AnalyzeCapture, AnalyzeResult, CandidateEvent, Confidence},
    error::{AppError, AppResult},
};

pub const PROVIDER_KIND: &str = "rdk_board_ocr";
const REQUEST_AAD: &[u8] = b"aura-screen-ocr-request/1";
const REPLY_AAD: &[u8] = b"aura-screen-ocr-reply/1";
const MAX_IMAGE_BYTES: usize = 20 * 1024 * 1024;

pub async fn analyze(
    endpoint: &reqwest::Url,
    cipher: &Aes256Gcm,
    captures: Vec<AnalyzeCapture>,
) -> AppResult<AnalyzeResult> {
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(3))
        .timeout(Duration::from_secs(30))
        .build()
        .map_err(|_| AppError::Provider("无法启动 RDK OCR 连接".into()))?;
    let url = endpoint
        .join("api/screen-ocr")
        .map_err(|_| AppError::Validation("RDK OCR 配对地址有误".into()))?;
    let mut events = Vec::new();
    for capture in captures {
        if capture.image_bytes.is_empty() || capture.image_bytes.len() > MAX_IMAGE_BYTES {
            return Err(AppError::Validation("截图大小超出 RDK OCR 限制".into()));
        }
        let mut nonce = [0_u8; 12];
        OsRng.fill_bytes(&mut nonce);
        let mut payload = Utc::now().timestamp_millis().to_be_bytes().to_vec();
        payload.extend(&capture.image_bytes);
        let encrypted = cipher
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &payload,
                    aad: REQUEST_AAD,
                },
            )
            .map_err(|_| AppError::Crypto("屏幕截图加密失败".into()))?;
        let mut request = nonce.to_vec();
        request.extend(encrypted);
        let response = client
            .post(url.clone())
            .header(reqwest::header::CONTENT_TYPE, "application/octet-stream")
            .body(request)
            .send()
            .await
            .map_err(|_| AppError::ProviderNetwork("RDK X5 暂不可达".into()))?;
        match response.status() {
            reqwest::StatusCode::OK => {}
            reqwest::StatusCode::NOT_FOUND => {
                return Err(AppError::Provider(
                    "RDK 需要更新到支持屏幕 OCR 的固件".into(),
                ));
            }
            reqwest::StatusCode::SERVICE_UNAVAILABLE => {
                return Err(AppError::Provider(
                    "RDK OCR 暂未就绪或正在处理其他截图".into(),
                ));
            }
            _ => {
                return Err(AppError::Provider(
                    "RDK 未接受屏幕截图，请检查配对或设备时间".into(),
                ));
            }
        }
        let reply = response
            .bytes()
            .await
            .map_err(|_| AppError::ProviderNetwork("读取 RDK OCR 回执失败".into()))?;
        if !(40..=512 * 1024).contains(&reply.len()) {
            return Err(AppError::Provider("RDK OCR 回执大小异常".into()));
        }
        let decrypted = cipher
            .decrypt(
                Nonce::from_slice(&reply[..12]),
                Payload {
                    msg: &reply[12..],
                    aad: REPLY_AAD,
                },
            )
            .map_err(|_| AppError::Crypto("RDK OCR 回执校验失败".into()))?;
        let Some(lines) = decrypted.strip_prefix(&nonce) else {
            return Err(AppError::Crypto("RDK OCR 回执与截图不匹配".into()));
        };
        let lines: Vec<String> = serde_json::from_slice(lines)?;
        if let Some(event) = memory_event(&capture, lines.join("\n"))? {
            events.push(event);
        }
    }
    Ok(AnalyzeResult {
        schema_version: "1.0".into(),
        observations: Vec::new(),
        events,
        day_summary: None,
        input_tokens: None,
        output_tokens: None,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn capture() -> AnalyzeCapture {
        AnalyzeCapture {
            id: "capture-1".into(),
            captured_at: "2026-12-12T09:30:00+08:00".into(),
            process_name: "browser.exe".into(),
            window_title: "项目评审窗口".into(),
            image_bytes: Vec::new(),
        }
    }

    #[test]
    fn converts_rdk_text_into_searchable_memory_with_screenshot_source() {
        let event = memory_event(&capture(), "紫杉计划将在周二复盘".into())
            .unwrap()
            .unwrap();
        assert_eq!(event.title, "项目评审窗口");
        assert_eq!(event.summary, "紫杉计划将在周二复盘");
        assert_eq!(event.evidence_ids, vec!["capture-1".to_string()]);
        assert!(matches!(event.confidence, Confidence::Medium));
    }

    #[test]
    fn ignores_empty_rdk_text() {
        assert!(memory_event(&capture(), "  \n ".into()).unwrap().is_none());
    }
}

fn memory_event(capture: &AnalyzeCapture, text: String) -> AppResult<Option<CandidateEvent>> {
    if text.trim().is_empty() {
        return Ok(None);
    }
    let start = DateTime::parse_from_rfc3339(&capture.captured_at)
        .map_err(|_| AppError::Validation("截图时间无效".into()))?;
    let window = capture.window_title.trim();
    let title = if window.is_empty() {
        &capture.process_name
    } else {
        window
    };
    Ok(Some(CandidateEvent {
        title: title.chars().take(100).collect(),
        summary: text,
        start_at: start.to_rfc3339(),
        end_at: (start + ChronoDuration::seconds(1)).to_rfc3339(),
        confidence: Confidence::Medium,
        importance: 10,
        project: None,
        anchor: None,
        evidence_ids: vec![capture.id.clone()],
    }))
}
