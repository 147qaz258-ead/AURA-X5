use std::{io::Cursor, path::PathBuf, time::Duration};

use chrono::{Duration as ChronoDuration, Utc};
use image::{DynamicImage, ImageFormat, RgbaImage, imageops::FilterType};
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Emitter, Manager};
use uuid::Uuid;

use crate::{
    domain::{AppSettings, CaptureRecord},
    error::{AppError, AppResult},
    state::AppState,
};

#[derive(Clone)]
pub(crate) struct CapturedFrame {
    pub(crate) image: RgbaImage,
    pub(crate) monitor_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ForegroundWindow {
    pub process_name: String,
    pub title: String,
}
pub(crate) trait CaptureAdapter {
    fn foreground_window(&self) -> AppResult<ForegroundWindow>;
    fn capture_foreground_image(&self) -> AppResult<CapturedFrame>;
}

struct WindowsCaptureAdapter;

impl CaptureAdapter for WindowsCaptureAdapter {
    fn foreground_window(&self) -> AppResult<ForegroundWindow> {
        foreground_window()
    }

    fn capture_foreground_image(&self) -> AppResult<CapturedFrame> {
        capture_foreground_image()
    }
}

pub(crate) fn acquire_frame(
    adapter: &dyn CaptureAdapter,
    settings: &AppSettings,
) -> AppResult<(ForegroundWindow, CapturedFrame)> {
    let foreground = adapter.foreground_window()?;
    if system_window_excluded(&foreground.process_name, &foreground.title) {
        return Err(AppError::Validation(
            "当前窗口属于系统安全界面或应用自身，已跳过记录".into(),
        ));
    }
    if should_exclude(&foreground, settings) {
        return Err(AppError::Validation("当前窗口符合隐私排除规则".into()));
    }
    let frame = adapter.capture_foreground_image()?;
    if adapter.foreground_window()? != foreground {
        return Err(AppError::Validation("截图期间活动窗口已切换".into()));
    }
    Ok((foreground, frame))
}

pub(crate) fn normalize_capture_image(image: RgbaImage) -> AppResult<DynamicImage> {
    if image.width() < 32 || image.height() < 32 {
        return Err(AppError::Validation("活动窗口没有可用画面".into()));
    }
    let image = DynamicImage::ImageRgba8(image);
    if image.width() > 1280 {
        let height = (image.height() as f32 * 1280.0 / image.width() as f32).round() as u32;
        Ok(image.resize(1280, height, FilterType::Triangle))
    } else {
        Ok(image)
    }
}

/// Capture a lightweight <=960px JPEG preview of the ENTIRE active monitor (dual-monitor safe)
/// for RDK X5 7-inch screen projection (`projection.js` expects `data:image/jpeg;base64,...`).
pub(crate) fn capture_preview_jpeg(
    settings: &AppSettings,
) -> AppResult<(ForegroundWindow, Vec<u8>, bool)> {
    let foreground = match foreground_window_for_mirror() {
        Ok(fg) => fg,
        Err(AppError::Validation(msg)) => return Err(AppError::Validation(msg)),
        Err(_) => {
            #[cfg(windows)]
            ensure_interactive_desktop()?;
            ForegroundWindow {
                process_name: "desktop".into(),
                title: "Windows 桌面".into(),
            }
        }
    };
    let excluded = should_exclude(&foreground, settings);
    if excluded {
        return Ok((foreground, Vec::new(), true));
    }
    let image = capture_active_monitor_image()?;
    if image.width() < 32 || image.height() < 32 {
        return Err(AppError::Validation("活动显示器没有可用画面".into()));
    }
    let img = DynamicImage::ImageRgba8(image);
    let resized = if img.width() > 960 {
        let h = (img.height() as f32 * 960.0 / img.width() as f32).round() as u32;
        img.resize(960, h.max(32), FilterType::Triangle)
    } else {
        img
    };
    let rgb = resized.to_rgb8();
    let mut bytes = Vec::new();
    let mut encoder = image::codecs::jpeg::JpegEncoder::new_with_quality(&mut bytes, 72);
    encoder
        .encode_image(&rgb)
        .map_err(|error| AppError::Io(std::io::Error::other(error)))?;
    Ok((foreground, bytes, false))
}

pub fn spawn_capture_loop(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        loop {
            let settings = app
                .state::<AppState>()
                .database
                .settings()
                .unwrap_or_default();
            if settings.onboarding_complete && !settings.recording_paused {
                match capture_once(&app, &settings) {
                    Ok(_) if !settings.provider.has_api_key => {
                        if let Err(error) = crate::analysis::run_once(&app).await {
                            log::debug!("local analysis deferred: {error}");
                        }
                    }
                    Ok(_) => {}
                    Err(AppError::Validation(message)) => {
                        log::debug!("capture intentionally skipped: {message}");
                    }
                    Err(error) => {
                        log::warn!("capture skipped: {error}");
                        let _ = app.emit(
                            "capture-status",
                            serde_json::json!({"status":"unavailable"}),
                        );
                    }
                }
            }
            cleanup_expired(&app);
            tokio_sleep(Duration::from_secs(
                settings.capture_interval_seconds.max(30),
            ))
            .await;
        }
    });
}

async fn tokio_sleep(duration: Duration) {
    tauri::async_runtime::spawn_blocking(move || std::thread::sleep(duration))
        .await
        .ok();
}

pub fn capture_once(app: &AppHandle, settings: &AppSettings) -> AppResult<CaptureRecord> {
    let state = app.state::<AppState>();
    if state
        .recording_paused
        .load(std::sync::atomic::Ordering::SeqCst)
    {
        return Err(AppError::Validation("记录已暂停".into()));
    }
    let _data_guard = state.data_mutation.lock();
    if state
        .recording_paused
        .load(std::sync::atomic::Ordering::SeqCst)
    {
        return Err(AppError::Validation("记录已暂停".into()));
    }
    let (foreground, captured) = acquire_frame(&WindowsCaptureAdapter, settings)?;
    if state
        .recording_paused
        .load(std::sync::atomic::Ordering::SeqCst)
    {
        return Err(AppError::Validation("记录已暂停".into()));
    }
    let image = normalize_capture_image(captured.image)?;
    let mut bytes = Vec::new();
    image
        .write_to(&mut Cursor::new(&mut bytes), ImageFormat::WebP)
        .map_err(|error| AppError::Io(std::io::Error::other(error)))?;
    let content_hash = hex::encode(Sha256::digest(&bytes));
    let perceptual_hash = average_hash(&image);
    let encrypted_path = state.captures_dir.join(format!("{content_hash}.ptm"));
    let created_file = !encrypted_path.exists();
    if created_file {
        state.crypto.encrypt_to_file(&bytes, &encrypted_path)?;
    }
    if state
        .recording_paused
        .load(std::sync::atomic::Ordering::SeqCst)
    {
        if created_file {
            let _ = std::fs::remove_file(&encrypted_path);
        }
        return Err(AppError::Validation("记录已暂停".into()));
    }
    let now = Utc::now();
    let capture = CaptureRecord {
        id: Uuid::new_v4().to_string(),
        captured_at: now.to_rfc3339(),
        process_name: foreground.process_name,
        window_title: foreground.title,
        monitor_id: captured.monitor_id,
        encrypted_path: encrypted_path.to_string_lossy().into_owned(),
        content_hash,
        perceptual_hash,
        expires_at: (now + ChronoDuration::days(settings.screenshot_retention_days as i64))
            .to_rfc3339(),
    };
    state.database.insert_capture(&capture)?;
    let _ = app.emit(
        "capture-status",
        serde_json::json!({"status":"active","capturedAt":capture.captured_at}),
    );
    Ok(capture)
}

fn cleanup_expired(app: &AppHandle) {
    let state = app.state::<AppState>();
    match state.database.expire_screenshots(&Utc::now().to_rfc3339()) {
        Ok(paths) => {
            for path in &paths {
                let _ = std::fs::remove_file(PathBuf::from(path));
            }
            if !paths.is_empty() {
                let _ = app.emit("evidence-expired", serde_json::json!({"count":paths.len()}));
            }
        }
        Err(error) => log::warn!("retention cleanup failed: {error}"),
    }
    if let Err(error) = state.database.purge_deleted_events() {
        log::warn!("deleted-event cleanup failed: {error}");
    }
}

pub(crate) fn should_exclude(window: &ForegroundWindow, settings: &AppSettings) -> bool {
    let process = window.process_name.to_lowercase();
    let title = window.title.to_lowercase();
    settings
        .privacy_rules
        .iter()
        .filter(|rule| rule.enabled)
        .any(|rule| {
            let haystack = if rule.kind == "process" {
                &process
            } else {
                &title
            };
            rule.pattern
                .split('|')
                .map(str::trim)
                .filter(|part| !part.is_empty())
                .any(|part| haystack.contains(&part.to_lowercase()))
        })
}

fn average_hash(image: &DynamicImage) -> String {
    let gray = image.resize_exact(8, 8, FilterType::Triangle).to_luma8();
    let mean = gray.pixels().map(|pixel| pixel[0] as u64).sum::<u64>() / 64;
    let bits = gray
        .pixels()
        .enumerate()
        .fold(0_u64, |acc, (index, pixel)| {
            acc | (((pixel[0] as u64 >= mean) as u64) << index)
        });
    format!("{bits:016x}")
}

#[cfg(windows)]
pub fn foreground_window() -> AppResult<ForegroundWindow> {
    foreground_window_inner(true)
}

#[cfg(windows)]
pub(crate) fn foreground_window_for_mirror() -> AppResult<ForegroundWindow> {
    foreground_window_inner(false)
}

#[cfg(windows)]
fn foreground_window_inner(exclude_self_app: bool) -> AppResult<ForegroundWindow> {
    use windows::{
        Win32::{
            Foundation::CloseHandle,
            System::Threading::{
                OpenProcess, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
                QueryFullProcessImageNameW,
            },
            UI::WindowsAndMessaging::{
                GetForegroundWindow, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId,
            },
        },
        core::PWSTR,
    };
    unsafe {
        ensure_interactive_desktop()?;
        let hwnd = GetForegroundWindow();
        if hwnd.0.is_null() {
            return Err(AppError::Windows("没有活动窗口".into()));
        }
        let length = GetWindowTextLengthW(hwnd);
        let mut title_buffer = vec![0_u16; (length.max(0) + 1) as usize];
        let copied = GetWindowTextW(hwnd, &mut title_buffer);
        let title = String::from_utf16_lossy(&title_buffer[..copied.max(0) as usize]);
        if title.trim().is_empty() {
            return Err(AppError::Windows("活动窗口没有标题".into()));
        }
        let mut process_id = 0_u32;
        GetWindowThreadProcessId(hwnd, Some(&mut process_id));
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, process_id)
            .map_err(|error| AppError::Windows(error.to_string()))?;
        let mut path_buffer = vec![0_u16; 32_768];
        let mut path_length = path_buffer.len() as u32;
        let path_result = QueryFullProcessImageNameW(
            process,
            PROCESS_NAME_WIN32,
            PWSTR(path_buffer.as_mut_ptr()),
            &mut path_length,
        );
        let _ = CloseHandle(process);
        path_result.map_err(|error| AppError::Windows(error.to_string()))?;
        let path = String::from_utf16_lossy(&path_buffer[..path_length as usize]);
        let process_name = std::path::Path::new(&path)
            .file_name()
            .and_then(|name| name.to_str())
            .unwrap_or(&path)
            .to_string();
        if is_os_security_window(&process_name)
            || (exclude_self_app && system_window_excluded(&process_name, &title))
        {
            return Err(AppError::Validation(
                "当前窗口属于系统安全界面或应用自身，已跳过记录".into(),
            ));
        }
        Ok(ForegroundWindow {
            process_name,
            title,
        })
    }
}

#[cfg(windows)]
fn ensure_interactive_desktop() -> AppResult<()> {
    use windows::Win32::System::StationsAndDesktops::{
        CloseDesktop, DESKTOP_CONTROL_FLAGS, DESKTOP_SWITCHDESKTOP, OpenInputDesktop, SwitchDesktop,
    };

    unsafe {
        let desktop = OpenInputDesktop(
            DESKTOP_CONTROL_FLAGS::default(),
            false,
            DESKTOP_SWITCHDESKTOP,
        )
        .map_err(|_| AppError::Validation("会话已锁定，已跳过记录".into()))?;
        let available = SwitchDesktop(desktop).is_ok();
        let _ = CloseDesktop(desktop);
        if !available {
            return Err(AppError::Validation("会话已锁定，已跳过记录".into()));
        }
    }
    Ok(())
}

fn is_os_security_window(process_name: &str) -> bool {
    matches!(
        process_name.to_ascii_lowercase().as_str(),
        "lockapp.exe" | "logonui.exe" | "credentialuibroker.exe" | "consent.exe"
    )
}

fn system_window_excluded(process_name: &str, _title: &str) -> bool {
    is_os_security_window(process_name)
        || matches!(
            process_name.to_ascii_lowercase().as_str(),
            "personal-timeline-wallpaper.exe" | "aura-desktop-console.exe"
        )
}

#[cfg(not(windows))]
pub fn foreground_window() -> AppResult<ForegroundWindow> {
    Err(AppError::Windows("截图只支持 Windows".into()))
}

#[cfg(not(windows))]
pub(crate) fn foreground_window_for_mirror() -> AppResult<ForegroundWindow> {
    Err(AppError::Windows("截图只支持 Windows".into()))
}

#[cfg(windows)]
fn capture_foreground_image() -> AppResult<CapturedFrame> {
    use windows::{
        Win32::{
            Foundation::HMODULE,
            Graphics::{
                Direct3D::D3D_DRIVER_TYPE_UNKNOWN,
                Direct3D11::{
                    D3D11_CPU_ACCESS_READ, D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAP_READ,
                    D3D11_MAPPED_SUBRESOURCE, D3D11_SDK_VERSION, D3D11_TEXTURE2D_DESC,
                    D3D11_USAGE_STAGING, D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext,
                    ID3D11Texture2D,
                },
                Dxgi::{
                    Common::{
                        DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_MODE_ROTATION_IDENTITY,
                        DXGI_MODE_ROTATION_ROTATE90, DXGI_MODE_ROTATION_ROTATE180,
                        DXGI_MODE_ROTATION_ROTATE270, DXGI_MODE_ROTATION_UNSPECIFIED,
                    },
                    CreateDXGIFactory1, DXGI_ERROR_WAIT_TIMEOUT, DXGI_OUTDUPL_FRAME_INFO,
                    IDXGIAdapter, IDXGIFactory1, IDXGIOutput1, IDXGIResource,
                },
                Gdi::{MONITOR_DEFAULTTONEAREST, MonitorFromWindow},
            },
            UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowDisplayAffinity},
        },
        core::Interface,
    };

    unsafe {
        let hwnd = GetForegroundWindow();
        if hwnd.0.is_null() {
            return Err(AppError::Windows("没有活动窗口".into()));
        }
        let mut affinity = 0;
        if GetWindowDisplayAffinity(hwnd, &mut affinity).is_ok() && affinity != 0 {
            return Err(AppError::Validation("活动窗口禁止截图".into()));
        }

        let target_monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
        if target_monitor.0.is_null() {
            return Err(AppError::Windows("无法确定活动窗口所在显示器".into()));
        }

        let factory: IDXGIFactory1 =
            CreateDXGIFactory1().map_err(|error| AppError::Windows(error.to_string()))?;
        let (adapter, output, output_desc) = find_output(&factory, target_monitor)?;

        let adapter_base: IDXGIAdapter = adapter
            .cast()
            .map_err(|error| AppError::Windows(error.to_string()))?;
        let mut device: Option<ID3D11Device> = None;
        let mut context: Option<ID3D11DeviceContext> = None;
        D3D11CreateDevice(
            &adapter_base,
            D3D_DRIVER_TYPE_UNKNOWN,
            HMODULE::default(),
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            D3D11_SDK_VERSION,
            Some(&mut device),
            None,
            Some(&mut context),
        )
        .map_err(|error| AppError::Windows(format!("Direct3D 设备创建失败: {error}")))?;
        let device = device.ok_or_else(|| AppError::Windows("Direct3D 设备为空".into()))?;
        let context = context.ok_or_else(|| AppError::Windows("Direct3D 上下文为空".into()))?;

        let device_name_length = output_desc
            .DeviceName
            .iter()
            .position(|character| *character == 0)
            .unwrap_or(output_desc.DeviceName.len());
        let monitor_id = String::from_utf16_lossy(&output_desc.DeviceName[..device_name_length]);

        let output1: IDXGIOutput1 = output
            .cast()
            .map_err(|error| AppError::Windows(format!("显示输出不支持 DXGI 1.2: {error}")))?;
        let duplication = match output1.DuplicateOutput(&device) {
            Ok(dupl) => dupl,
            Err(error) => {
                // Hybrid GPU laptops / HDR / display scaling commonly return DXGI_ERROR_UNSUPPORTED (0x887A0004).
                // Fall back to affinity-checked GDI capture of the entire active monitor (dual-monitor safe).
                log::debug!(
                    "DXGI DuplicateOutput unavailable ({error}); using GDI full-monitor capture"
                );
                let image = capture_active_monitor_image()?;
                return Ok(CapturedFrame { image, monitor_id });
            }
        };

        let mut frame_info = DXGI_OUTDUPL_FRAME_INFO::default();
        let mut resource: Option<IDXGIResource> = None;
        if let Err(error) = duplication.AcquireNextFrame(1_000, &mut frame_info, &mut resource) {
            if error.code() == DXGI_ERROR_WAIT_TIMEOUT {
                let image = capture_active_monitor_image()?;
                return Ok(CapturedFrame { image, monitor_id });
            }
            return Err(AppError::Windows(format!("获取桌面帧失败: {error}")));
        }

        let frame_result = (|| -> AppResult<RgbaImage> {
            if frame_info.ProtectedContentMaskedOut.as_bool() {
                return Err(AppError::Windows(
                    "当前画面包含受保护内容，已跳过截图".into(),
                ));
            }
            let resource = resource
                .as_ref()
                .ok_or_else(|| AppError::Windows("DXGI 未返回桌面资源".into()))?;
            let texture: ID3D11Texture2D = resource
                .cast()
                .map_err(|error| AppError::Windows(format!("桌面资源格式无效: {error}")))?;
            let mut source_desc = D3D11_TEXTURE2D_DESC::default();
            texture.GetDesc(&mut source_desc);
            if source_desc.Format != DXGI_FORMAT_B8G8R8A8_UNORM {
                return Err(AppError::Windows(format!(
                    "DXGI 返回了不支持的像素格式: {}",
                    source_desc.Format.0
                )));
            }

            let staging_desc = D3D11_TEXTURE2D_DESC {
                Width: source_desc.Width,
                Height: source_desc.Height,
                MipLevels: 1,
                ArraySize: 1,
                Format: source_desc.Format,
                SampleDesc: source_desc.SampleDesc,
                Usage: D3D11_USAGE_STAGING,
                BindFlags: 0,
                CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
                MiscFlags: 0,
            };
            let mut staging: Option<ID3D11Texture2D> = None;
            device
                .CreateTexture2D(&staging_desc, None, Some(&mut staging))
                .map_err(|error| AppError::Windows(format!("创建 DXGI 回读缓冲区失败: {error}")))?;
            let staging = staging.ok_or_else(|| AppError::Windows("DXGI 回读缓冲区为空".into()))?;
            context.CopyResource(&staging, &texture);

            let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
            context
                .Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                .map_err(|error| AppError::Windows(format!("映射 DXGI 像素失败: {error}")))?;
            let pixels_result = copy_bgra_rows(&mapped, source_desc.Width, source_desc.Height);
            context.Unmap(&staging, 0);
            let raw_image = pixels_result?;

            let oriented = match output_desc.Rotation {
                DXGI_MODE_ROTATION_UNSPECIFIED | DXGI_MODE_ROTATION_IDENTITY => raw_image,
                DXGI_MODE_ROTATION_ROTATE90 => image::imageops::rotate270(&raw_image),
                DXGI_MODE_ROTATION_ROTATE180 => image::imageops::rotate180(&raw_image),
                DXGI_MODE_ROTATION_ROTATE270 => image::imageops::rotate90(&raw_image),
                rotation => {
                    return Err(AppError::Windows(format!(
                        "不支持的显示器旋转值: {}",
                        rotation.0
                    )));
                }
            };
            // Return the entire active monitor (dual-monitor safe) rather than cropping to one narrow window.
            Ok(oriented)
        })();

        let release_result = duplication.ReleaseFrame();
        if let Err(error) = release_result {
            return Err(AppError::Windows(format!("释放 DXGI 桌面帧失败: {error}")));
        }
        let image = frame_result?;
        let image = if has_visible_pixels(&image) {
            image
        } else {
            capture_active_monitor_image()?
        };
        Ok(CapturedFrame { image, monitor_id })
    }
}

#[cfg(windows)]
fn has_visible_pixels(image: &RgbaImage) -> bool {
    image
        .pixels()
        .any(|pixel| pixel[0] != 0 || pixel[1] != 0 || pixel[2] != 0)
}

#[cfg(windows)]
#[allow(dead_code)]
unsafe fn capture_active_region(
    hwnd: windows::Win32::Foundation::HWND,
    desktop: &windows::Win32::Foundation::RECT,
) -> AppResult<RgbaImage> {
    use windows::Win32::{
        Foundation::{POINT, RECT},
        Graphics::Gdi::{
            BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BitBlt, ClientToScreen, CreateCompatibleDC,
            CreateDIBSection, DIB_RGB_COLORS, DeleteDC, DeleteObject, GdiFlush, GetDC, ReleaseDC,
            SRCCOPY, SelectObject,
        },
        UI::WindowsAndMessaging::{GetClientRect, GetForegroundWindow, GetWindowDisplayAffinity},
    };
    unsafe {
        if GetForegroundWindow() != hwnd {
            return Err(AppError::Validation("活动窗口已切换".into()));
        }
        let mut affinity = 0;
        GetWindowDisplayAffinity(hwnd, &mut affinity)
            .map_err(|_| AppError::Windows("无法确认活动窗口允许截图".into()))?;
        if affinity != 0 {
            return Err(AppError::Validation("活动窗口禁止截图".into()));
        }
        // Window bounds can include invisible resize borders and neighboring pixels.
        let mut rect = RECT::default();
        GetClientRect(hwnd, &mut rect)
            .map_err(|error| AppError::Windows(format!("无法读取活动窗口内容区域: {error}")))?;
        let mut origin = POINT {
            x: rect.left,
            y: rect.top,
        };
        let mut end = POINT {
            x: rect.right,
            y: rect.bottom,
        };
        if !ClientToScreen(hwnd, &mut origin).as_bool() || !ClientToScreen(hwnd, &mut end).as_bool()
        {
            return Err(AppError::Windows("无法定位活动窗口内容区域".into()));
        }
        let left = origin.x.max(desktop.left);
        let top = origin.y.max(desktop.top);
        let width = end.x.min(desktop.right) - left;
        let height = end.y.min(desktop.bottom) - top;
        if width <= 0 || height <= 0 {
            return Err(AppError::Windows("活动窗口不在可截取的显示器范围内".into()));
        }
        let source = GetDC(None);
        if source.is_invalid() {
            return Err(AppError::Windows("无法读取活动窗口所在的显示器".into()));
        }
        let dc = CreateCompatibleDC(Some(source));
        if dc.is_invalid() {
            ReleaseDC(None, source);
            return Err(AppError::Windows("无法创建窗口截图缓冲区".into()));
        }
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width,
                biHeight: -height,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let result = (|| {
            let mut pixels = std::ptr::null_mut();
            let bitmap = CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut pixels, None, 0)
                .map_err(|error| AppError::Windows(format!("无法创建窗口截图位图: {error}")))?;
            let previous = SelectObject(dc, bitmap.into());
            let result = if previous.is_invalid()
                || pixels.is_null()
                || GetForegroundWindow() != hwnd
                || BitBlt(dc, 0, 0, width, height, Some(source), left, top, SRCCOPY).is_err()
            {
                Err(AppError::Windows("无法从活动窗口获取有效画面".into()))
            } else {
                let _ = GdiFlush();
                let bytes = std::slice::from_raw_parts(
                    pixels.cast::<u8>(),
                    width as usize * height as usize * 4,
                );
                let mut rgba = bytes.to_vec();
                for pixel in rgba.chunks_exact_mut(4) {
                    pixel.swap(0, 2);
                    pixel[3] = 255;
                }
                RgbaImage::from_raw(width as u32, height as u32, rgba)
                    .filter(has_visible_pixels)
                    .ok_or_else(|| AppError::Windows("活动窗口返回空白截图".into()))
            };
            if !previous.is_invalid() {
                let _ = SelectObject(dc, previous);
            }
            let _ = DeleteObject(bitmap.into());
            result
        })();
        let _ = DeleteDC(dc);
        ReleaseDC(None, source);
        result
    }
}

/// Capture the ENTIRE monitor containing the current foreground window (dual-monitor safe),
/// falling back to the primary monitor when no foreground window is focused (e.g. desktop/taskbar).
#[cfg(windows)]
fn capture_active_monitor_image() -> AppResult<RgbaImage> {
    use windows::Win32::{
        Foundation::POINT,
        Graphics::Gdi::{
            BI_RGB, BITMAPINFO, BITMAPINFOHEADER, BitBlt, CreateCompatibleDC, CreateDIBSection,
            DIB_RGB_COLORS, DeleteDC, DeleteObject, GdiFlush, GetDC, GetMonitorInfoW,
            MONITOR_DEFAULTTONEAREST, MONITOR_DEFAULTTOPRIMARY, MONITORINFO, MonitorFromPoint,
            MonitorFromWindow, ReleaseDC, SRCCOPY, SelectObject,
        },
        UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowDisplayAffinity},
    };
    unsafe {
        let hwnd = GetForegroundWindow();
        let monitor = if !hwnd.0.is_null() {
            let mut affinity = 0;
            if GetWindowDisplayAffinity(hwnd, &mut affinity).is_ok() && affinity != 0 {
                return Err(AppError::Validation("活动窗口禁止截图".into()));
            }
            MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        } else {
            MonitorFromPoint(POINT { x: 0, y: 0 }, MONITOR_DEFAULTTOPRIMARY)
        };
        if monitor.0.is_null() {
            return Err(AppError::Windows("无法确定活动显示器".into()));
        }
        let mut mi = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if !GetMonitorInfoW(monitor, &mut mi).as_bool() {
            return Err(AppError::Windows("无法读取活动显示器区域".into()));
        }
        let left = mi.rcMonitor.left;
        let top = mi.rcMonitor.top;
        let width = mi.rcMonitor.right - left;
        let height = mi.rcMonitor.bottom - top;
        if width <= 0 || height <= 0 {
            return Err(AppError::Windows("活动显示器尺寸无效".into()));
        }
        let source = GetDC(None);
        if source.is_invalid() {
            return Err(AppError::Windows("无法获取虚拟桌面 DC".into()));
        }
        let dc = CreateCompatibleDC(Some(source));
        if dc.is_invalid() {
            ReleaseDC(None, source);
            return Err(AppError::Windows("无法创建屏幕截图缓冲区".into()));
        }
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width,
                biHeight: -height,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let result = (|| {
            let mut pixels = std::ptr::null_mut();
            let bitmap = CreateDIBSection(Some(dc), &info, DIB_RGB_COLORS, &mut pixels, None, 0)
                .map_err(|error| AppError::Windows(format!("无法创建显示器截图位图: {error}")))?;
            let previous = SelectObject(dc, bitmap.into());
            let res = if previous.is_invalid()
                || pixels.is_null()
                || BitBlt(dc, 0, 0, width, height, Some(source), left, top, SRCCOPY).is_err()
            {
                Err(AppError::Windows("无法从活动显示器获取有效画面".into()))
            } else {
                let _ = GdiFlush();
                let bytes = std::slice::from_raw_parts(
                    pixels.cast::<u8>(),
                    width as usize * height as usize * 4,
                );
                let mut rgba = bytes.to_vec();
                for pixel in rgba.chunks_exact_mut(4) {
                    pixel.swap(0, 2);
                    pixel[3] = 255;
                }
                RgbaImage::from_raw(width as u32, height as u32, rgba)
                    .filter(has_visible_pixels)
                    .ok_or_else(|| AppError::Windows("活动显示器返回空白截图".into()))
            };
            if !previous.is_invalid() {
                let _ = SelectObject(dc, previous);
            }
            let _ = DeleteObject(bitmap.into());
            res
        })();
        let _ = DeleteDC(dc);
        ReleaseDC(None, source);
        result
    }
}

#[cfg(not(windows))]
fn capture_active_monitor_image() -> AppResult<RgbaImage> {
    Err(AppError::Windows("截图只支持 Windows".into()))
}

#[cfg(windows)]
unsafe fn find_output(
    factory: &windows::Win32::Graphics::Dxgi::IDXGIFactory1,
    target_monitor: windows::Win32::Graphics::Gdi::HMONITOR,
) -> AppResult<(
    windows::Win32::Graphics::Dxgi::IDXGIAdapter1,
    windows::Win32::Graphics::Dxgi::IDXGIOutput,
    windows::Win32::Graphics::Dxgi::DXGI_OUTPUT_DESC,
)> {
    use windows::Win32::Graphics::Dxgi::{DXGI_ERROR_NOT_FOUND, DXGI_OUTPUT_DESC};

    let mut adapter_index = 0;
    loop {
        let adapter = match unsafe { factory.EnumAdapters1(adapter_index) } {
            Ok(adapter) => adapter,
            Err(error) if error.code() == DXGI_ERROR_NOT_FOUND => break,
            Err(error) => return Err(AppError::Windows(error.to_string())),
        };
        let mut output_index = 0;
        loop {
            let output = match unsafe { adapter.EnumOutputs(output_index) } {
                Ok(output) => output,
                Err(error) if error.code() == DXGI_ERROR_NOT_FOUND => break,
                Err(error) => return Err(AppError::Windows(error.to_string())),
            };
            let desc: DXGI_OUTPUT_DESC = unsafe { output.GetDesc() }
                .map_err(|error| AppError::Windows(error.to_string()))?;
            if desc.AttachedToDesktop.as_bool() && desc.Monitor == target_monitor {
                return Ok((adapter, output, desc));
            }
            output_index += 1;
        }
        adapter_index += 1;
    }
    Err(AppError::Windows(
        "未找到活动窗口所在的 DXGI 显示输出".into(),
    ))
}

#[cfg(windows)]
unsafe fn copy_bgra_rows(
    mapped: &windows::Win32::Graphics::Direct3D11::D3D11_MAPPED_SUBRESOURCE,
    width: u32,
    height: u32,
) -> AppResult<RgbaImage> {
    if mapped.pData.is_null() || mapped.RowPitch < width.saturating_mul(4) {
        return Err(AppError::Windows("DXGI 映射返回了无效的像素缓冲区".into()));
    }
    let row_bytes = width as usize * 4;
    let mut pixels = vec![0_u8; row_bytes * height as usize];
    for row in 0..height as usize {
        let source = unsafe {
            std::slice::from_raw_parts(
                mapped
                    .pData
                    .cast::<u8>()
                    .add(row * mapped.RowPitch as usize),
                row_bytes,
            )
        };
        let destination = &mut pixels[row * row_bytes..(row + 1) * row_bytes];
        let source_pixels = source.as_chunks::<4>().0;
        let destination_pixels = destination.as_chunks_mut::<4>().0;
        for (source_pixel, destination_pixel) in
            source_pixels.iter().zip(destination_pixels.iter_mut())
        {
            destination_pixel.copy_from_slice(&[
                source_pixel[2],
                source_pixel[1],
                source_pixel[0],
                255,
            ]);
        }
    }
    RgbaImage::from_raw(width, height, pixels)
        .ok_or_else(|| AppError::Windows("DXGI 像素格式无效".into()))
}

#[cfg(windows)]
#[allow(dead_code)]
fn crop_to_window(
    image: &RgbaImage,
    window: &windows::Win32::Foundation::RECT,
    desktop: &windows::Win32::Foundation::RECT,
) -> AppResult<RgbaImage> {
    let left = window.left.max(desktop.left);
    let top = window.top.max(desktop.top);
    let right = window.right.min(desktop.right);
    let bottom = window.bottom.min(desktop.bottom);
    if right <= left || bottom <= top {
        return Err(AppError::Windows("活动窗口不在可截取的显示器范围内".into()));
    }

    let x = (left - desktop.left) as u32;
    let y = (top - desktop.top) as u32;
    let width = (right - left) as u32;
    let height = (bottom - top) as u32;
    if x.saturating_add(width) > image.width() || y.saturating_add(height) > image.height() {
        return Err(AppError::Windows(format!(
            "DXGI 桌面帧尺寸 {}x{} 与显示器坐标不匹配",
            image.width(),
            image.height()
        )));
    }
    Ok(image::imageops::crop_imm(image, x, y, width, height).to_image())
}

#[cfg(not(windows))]
fn capture_foreground_image() -> AppResult<CapturedFrame> {
    Err(AppError::Windows("截图只支持 Windows".into()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn privacy_rules_match_case_insensitively() {
        let settings = AppSettings::default();
        assert!(should_exclude(
            &ForegroundWindow {
                process_name: "BITWARDEN.exe".into(),
                title: "Vault".into()
            },
            &settings
        ));
        assert!(should_exclude(
            &ForegroundWindow {
                process_name: "browser.exe".into(),
                title: "InPrivate 浏览".into()
            },
            &settings
        ));
    }

    #[test]
    fn secure_and_self_windows_are_always_excluded() {
        assert!(system_window_excluded(
            "personal-timeline-wallpaper.EXE",
            "Personal Timeline"
        ));
        assert!(system_window_excluded("LockApp.exe", "锁定屏幕"));
        assert!(!system_window_excluded("Code.exe", "Visual Studio Code"));
    }

    #[cfg(windows)]
    #[test]
    fn bgra_rows_are_converted_to_opaque_rgba() {
        use windows::Win32::Graphics::Direct3D11::D3D11_MAPPED_SUBRESOURCE;

        let mut source = vec![10_u8, 20, 30, 0, 40, 50, 60, 128, 0, 0, 0, 0];
        let mapped = D3D11_MAPPED_SUBRESOURCE {
            pData: source.as_mut_ptr().cast(),
            RowPitch: 12,
            DepthPitch: 12,
        };
        let image = unsafe { copy_bgra_rows(&mapped, 2, 1) }.expect("pixel conversion succeeds");
        assert_eq!(image.as_raw(), &[30, 20, 10, 255, 60, 50, 40, 255]);
    }

    #[cfg(windows)]
    #[test]
    fn crop_uses_monitor_relative_coordinates() {
        use windows::Win32::Foundation::RECT;

        let image = RgbaImage::new(100, 80);
        let desktop = RECT {
            left: -100,
            top: 20,
            right: 0,
            bottom: 100,
        };
        let window = RECT {
            left: -75,
            top: 30,
            right: -25,
            bottom: 70,
        };
        let cropped = crop_to_window(&image, &window, &desktop).expect("crop succeeds");
        assert_eq!(cropped.dimensions(), (50, 40));
    }
}
