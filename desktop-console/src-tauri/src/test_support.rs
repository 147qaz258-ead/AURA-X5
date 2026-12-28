use std::sync::Arc;

use chrono::{DateTime, Duration, Utc};
use image::GenericImageView;
use parking_lot::RwLock;
use tempfile::TempDir;

use crate::{
    capture::{CaptureAdapter, CapturedFrame, ForegroundWindow},
    clock::Clock,
    db::Database,
    domain::{
        AppSettings, CandidateEvent, CaptureRecord, Confidence, ManualNoteInput, VisionObservation,
    },
    error::{AppError, AppResult},
};

pub(crate) struct FixedClock {
    now: RwLock<DateTime<Utc>>,
}

impl FixedClock {
    pub(crate) fn new(now: DateTime<Utc>) -> Self {
        Self {
            now: RwLock::new(now),
        }
    }

    pub(crate) fn from_rfc3339(value: &str) -> Self {
        let now = DateTime::parse_from_rfc3339(value)
            .expect("test clock timestamp must be valid RFC 3339")
            .with_timezone(&Utc);
        Self::new(now)
    }

    pub(crate) fn set(&self, now: DateTime<Utc>) {
        *self.now.write() = now;
    }

    pub(crate) fn advance(&self, duration: Duration) {
        *self.now.write() += duration;
    }
}

impl Clock for FixedClock {
    fn now_utc(&self) -> DateTime<Utc> {
        *self.now.read()
    }
}

pub(crate) struct TestDatabase {
    pub(crate) directory: TempDir,
    pub(crate) database: Database,
    pub(crate) clock: Arc<FixedClock>,
}

impl TestDatabase {
    pub(crate) fn new() -> Self {
        let directory = tempfile::tempdir().expect("temporary test database directory");
        let clock = Arc::new(FixedClock::from_rfc3339("2026-11-18T10:00:00Z"));
        let database = Database::open_with_clock(
            &directory.path().join("timeline-test.db"),
            &"11".repeat(32),
            clock.clone(),
        )
        .expect("temporary test database opens");
        Self {
            directory,
            database,
            clock,
        }
    }
}

pub(crate) fn manual_note_input(
    date: impl Into<String>,
    content: impl Into<String>,
    is_anchor: bool,
) -> ManualNoteInput {
    ManualNoteInput {
        date: date.into(),
        content: content.into(),
        is_anchor,
    }
}

pub(crate) fn candidate_event(
    title: impl Into<String>,
    start_at: impl Into<String>,
    end_at: impl Into<String>,
) -> CandidateEvent {
    CandidateEvent {
        title: title.into(),
        summary: "测试事件摘要".into(),
        start_at: start_at.into(),
        end_at: end_at.into(),
        confidence: Confidence::High,
        importance: 70,
        project: Some("测试项目".into()),
        anchor: None,
        evidence_ids: Vec::new(),
    }
}

pub(crate) fn vision_observation(
    screenshot_id: impl Into<String>,
    activity_label: impl Into<String>,
) -> VisionObservation {
    VisionObservation {
        screenshot_id: screenshot_id.into(),
        activity_label: activity_label.into(),
        visible_text: vec!["测试可见文本".into()],
        entities: vec!["测试实体".into()],
        project: Some("测试项目".into()),
        confidence: Confidence::High,
        sensitive: false,
    }
}

pub(crate) fn capture_record(
    id: impl Into<String>,
    captured_at: impl Into<String>,
) -> CaptureRecord {
    CaptureRecord {
        id: id.into(),
        captured_at: captured_at.into(),
        process_name: "code.exe".into(),
        window_title: "测试窗口".into(),
        monitor_id: "DISPLAY1".into(),
        encrypted_path: "test-captures/sample.ptm".into(),
        content_hash: "a".repeat(64),
        perceptual_hash: "0123456789abcdef".into(),
        expires_at: "2026-11-25T10:00:00Z".into(),
    }
}

pub(crate) fn foreground_window(
    process_name: impl Into<String>,
    title: impl Into<String>,
) -> ForegroundWindow {
    ForegroundWindow {
        process_name: process_name.into(),
        title: title.into(),
    }
}

pub(crate) fn captured_frame(width: u32, height: u32) -> CapturedFrame {
    CapturedFrame {
        image: image::RgbaImage::new(width, height),
        monitor_id: "DISPLAY1".into(),
    }
}

pub(crate) struct FakeCaptureAdapter {
    foreground: Result<ForegroundWindow, String>,
    frame: Result<CapturedFrame, String>,
}

impl FakeCaptureAdapter {
    pub(crate) fn new(foreground: ForegroundWindow, frame: CapturedFrame) -> Self {
        Self {
            foreground: Ok(foreground),
            frame: Ok(frame),
        }
    }

    pub(crate) fn foreground_error(message: impl Into<String>) -> Self {
        Self {
            foreground: Err(message.into()),
            frame: Err("foreground acquisition failed".into()),
        }
    }

    pub(crate) fn capture_error(foreground: ForegroundWindow, message: impl Into<String>) -> Self {
        Self {
            foreground: Ok(foreground),
            frame: Err(message.into()),
        }
    }
}

impl CaptureAdapter for FakeCaptureAdapter {
    fn foreground_window(&self) -> AppResult<ForegroundWindow> {
        self.foreground.clone().map_err(AppError::Windows)
    }

    fn capture_foreground_image(&self) -> AppResult<CapturedFrame> {
        self.frame.clone().map_err(AppError::Windows)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::capture::{acquire_frame, normalize_capture_image};

    #[test]
    fn fixed_clock_can_be_set_and_advanced_without_sleeping() {
        let clock = FixedClock::from_rfc3339("2026-11-18T10:00:00Z");
        assert_eq!(clock.now_utc().to_rfc3339(), "2026-11-18T10:00:00+00:00");
        clock.advance(Duration::minutes(5));
        assert_eq!(clock.now_utc().to_rfc3339(), "2026-11-18T10:05:00+00:00");
        clock.set(
            DateTime::parse_from_rfc3339("2026-11-19T08:30:00Z")
                .unwrap()
                .with_timezone(&Utc),
        );
        assert_eq!(clock.now_utc().to_rfc3339(), "2026-11-19T08:30:00+00:00");
    }

    #[test]
    fn fake_capture_adapter_returns_deterministic_frame() {
        let adapter = FakeCaptureAdapter::new(
            foreground_window("code.exe", "Project"),
            captured_frame(640, 480),
        );
        let (window, frame) = acquire_frame(&adapter, &AppSettings::default()).unwrap();
        assert_eq!(window.process_name, "code.exe");
        assert_eq!(frame.image.dimensions(), (640, 480));
        let normalized = normalize_capture_image(frame.image).unwrap();
        assert_eq!(normalized.dimensions(), (640, 480));
    }

    #[test]
    fn fake_capture_adapter_surfaces_foreground_and_capture_failures() {
        let settings = AppSettings::default();
        assert!(
            acquire_frame(
                &FakeCaptureAdapter::foreground_error("no foreground window"),
                &settings
            )
            .is_err()
        );
        assert!(
            acquire_frame(
                &FakeCaptureAdapter::capture_error(
                    foreground_window("code.exe", "Project"),
                    "DXGI unavailable"
                ),
                &settings,
            )
            .is_err()
        );
    }

    #[test]
    fn fake_capture_adapter_obeys_privacy_exclusions_before_capture() {
        let adapter = FakeCaptureAdapter::new(
            foreground_window("BITWARDEN.exe", "Vault"),
            captured_frame(640, 480),
        );
        assert!(matches!(
            acquire_frame(&adapter, &AppSettings::default()),
            Err(AppError::Validation(_))
        ));
    }

    #[test]
    fn image_normalization_rejects_tiny_frames_and_caps_large_width() {
        assert!(normalize_capture_image(image::RgbaImage::new(31, 100)).is_err());
        let image = normalize_capture_image(image::RgbaImage::new(2560, 720)).unwrap();
        assert_eq!(image.dimensions(), (1280, 360));
    }

    #[test]
    fn test_database_uses_a_temporary_file_and_injected_clock() {
        let _candidate =
            candidate_event("测试事件", "2026-11-18T10:00:00Z", "2026-11-18T10:01:00Z");
        let _observation = vision_observation("capture-1", "编辑代码");
        let _capture = capture_record("capture-1", "2026-11-18T10:00:00Z");

        let fixture = TestDatabase::new();
        fixture
            .database
            .save_settings(&AppSettings::default())
            .unwrap();
        assert!(fixture.directory.path().join("timeline-test.db").exists());
        assert_eq!(
            fixture.clock.now_utc().to_rfc3339(),
            "2026-11-18T10:00:00+00:00"
        );
    }
}
