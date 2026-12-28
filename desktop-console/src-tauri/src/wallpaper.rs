use std::sync::atomic::Ordering;

use tauri::{AppHandle, Manager};

use crate::{
    error::{AppError, AppResult},
    state::AppState,
};

#[cfg(windows)]
type MonitorLayout = Vec<(bool, i32, i32, u32, u32, u64)>;

pub fn initialize(app: &AppHandle) -> AppResult<()> {
    #[cfg(windows)]
    {
        sync_monitor_windows(app, true)
    }
    #[cfg(not(windows))]
    Err(AppError::Windows("交互壁纸仅支持 Windows".into()))
}

pub fn attach(app: &AppHandle) -> AppResult<()> {
    #[cfg(windows)]
    {
        sync_monitor_windows(app, false)
    }
    #[cfg(not(windows))]
    Err(AppError::Windows("交互壁纸仅支持 Windows".into()))
}

pub fn enter_interaction(app: &AppHandle, require_desktop: bool) -> AppResult<()> {
    #[cfg(windows)]
    {
        if require_desktop && !is_desktop_foreground() {
            return Err(AppError::Validation("仅能在桌面处于前台时激活".into()));
        }
        use windows::Win32::UI::WindowsAndMessaging::{
            GWL_EXSTYLE, GWL_STYLE, GetWindowLongW, HWND_TOPMOST, SW_SHOW, SWP_FRAMECHANGED,
            SetForegroundWindow, SetWindowLongW, SetWindowPos, ShowWindow, WS_CAPTION, WS_CHILD,
            WS_CLIPCHILDREN, WS_CLIPSIBLINGS, WS_EX_APPWINDOW, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
            WS_EX_TOPMOST, WS_MAXIMIZEBOX, WS_MINIMIZEBOX, WS_POPUP, WS_SYSMENU, WS_THICKFRAME,
        };
        let window = app
            .get_webview_window("main")
            .ok_or_else(|| AppError::Windows("主壁纸窗口不存在".into()))?;
        let hwnd = window
            .hwnd()
            .map_err(|error| AppError::Windows(error.to_string()))?;
        unsafe {
            set_parent_checked(hwnd, None, "将交互层从 WorkerW 分离")?;
            let style = GetWindowLongW(hwnd, GWL_STYLE) as u32;
            let frame_styles =
                WS_CAPTION.0 | WS_THICKFRAME.0 | WS_MINIMIZEBOX.0 | WS_MAXIMIZEBOX.0 | WS_SYSMENU.0;
            SetWindowLongW(
                hwnd,
                GWL_STYLE,
                ((style & !(WS_CHILD.0 | frame_styles))
                    | WS_POPUP.0
                    | WS_CLIPCHILDREN.0
                    | WS_CLIPSIBLINGS.0) as i32,
            );
            let extended_style = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
            SetWindowLongW(
                hwnd,
                GWL_EXSTYLE,
                ((extended_style & !(WS_EX_NOACTIVATE.0 | WS_EX_APPWINDOW.0))
                    | WS_EX_TOPMOST.0
                    | WS_EX_TOOLWINDOW.0) as i32,
            );
            // Keep the interaction overlay on the primary monitor only. The virtual
            // desktop rectangle covers every display and blocks unrelated apps.
            let monitor = app
                .primary_monitor()
                .map_err(|error| AppError::Windows(format!("读取主显示器失败: {error}")))?
                .ok_or_else(|| AppError::Windows("未找到主显示器".into()))?;
            let x = monitor.position().x;
            let y = monitor.position().y;
            let width = monitor.size().width as i32;
            let height = monitor.size().height as i32;
            SetWindowPos(
                hwnd,
                Some(HWND_TOPMOST),
                x,
                y,
                width,
                height,
                SWP_FRAMECHANGED,
            )
            .map_err(|error| AppError::Windows(error.to_string()))?;
            let _ = ShowWindow(hwnd, SW_SHOW);
            let _ = SetForegroundWindow(hwnd);
        }
        app.state::<AppState>()
            .interaction_active
            .store(true, Ordering::SeqCst);
        Ok(())
    }
    #[cfg(not(windows))]
    Err(AppError::Windows("交互壁纸仅支持 Windows".into()))
}

pub fn exit_interaction(app: &AppHandle) -> AppResult<()> {
    attach(app)?;
    #[cfg(windows)]
    unsafe {
        use windows::Win32::UI::WindowsAndMessaging::{GetShellWindow, SetForegroundWindow};
        let shell = GetShellWindow();
        if !shell.0.is_null() {
            let _ = SetForegroundWindow(shell);
        }
    }
    Ok(())
}

pub fn spawn_shell_monitor(app: AppHandle) {
    std::thread::spawn(move || {
        #[cfg(windows)]
        let mut previous_layout = monitor_layout_signature(&app).ok();
        loop {
            std::thread::sleep(std::time::Duration::from_secs(3));
            let interaction_active = app
                .state::<AppState>()
                .interaction_active
                .load(Ordering::SeqCst);
            if interaction_active {
                continue;
            }
            #[cfg(windows)]
            if wallpaper_host().is_err() {
                app.state::<AppState>()
                    .wallpaper_attached
                    .store(false, Ordering::SeqCst);
                continue;
            }
            #[cfg(windows)]
            {
                use windows::Win32::UI::WindowsAndMessaging::GetParent;
                let current_layout = monitor_layout_signature(&app).ok();
                let layout_changed = current_layout != previous_layout;
                let detached = app.webview_windows().iter().any(|(label, window)| {
                    if label != "main" && !label.starts_with("wallpaper-") {
                        return false;
                    }
                    window.hwnd().map_or(true, |hwnd| {
                        unsafe { GetParent(hwnd) }
                            .map(|parent| parent.0.is_null())
                            .unwrap_or(true)
                    })
                });
                if !layout_changed && !detached {
                    continue;
                }
                match sync_monitor_windows(&app, true) {
                    Ok(()) => {
                        previous_layout = monitor_layout_signature(&app).ok();
                        log::info!("wallpaper windows synchronized after shell/display change");
                    }
                    Err(error) => {
                        app.state::<AppState>()
                            .wallpaper_attached
                            .store(false, Ordering::SeqCst);
                        log::warn!("wallpaper recovery deferred: {error}");
                    }
                }
            }
        }
    });
}

#[cfg(windows)]
fn monitor_layout_signature(app: &AppHandle) -> AppResult<MonitorLayout> {
    let monitors = app
        .available_monitors()
        .map_err(|error| AppError::Windows(format!("枚举显示器失败: {error}")))?;
    let primary = app
        .primary_monitor()
        .map_err(|error| AppError::Windows(format!("读取主显示器失败: {error}")))?;
    let mut signature = monitors
        .iter()
        .map(|monitor| {
            let position = monitor.position();
            let size = monitor.size();
            let is_primary = primary
                .as_ref()
                .is_some_and(|value| same_monitor(value, monitor));
            (
                is_primary,
                position.x,
                position.y,
                size.width,
                size.height,
                monitor.scale_factor().to_bits(),
            )
        })
        .collect::<Vec<_>>();
    signature.sort_unstable();
    Ok(signature)
}

#[cfg(windows)]
fn sync_monitor_windows(app: &AppHandle, create_missing: bool) -> AppResult<()> {
    use tauri::{WebviewUrl, WebviewWindowBuilder};

    let mut monitors = app
        .available_monitors()
        .map_err(|error| AppError::Windows(format!("枚举显示器失败: {error}")))?;
    if monitors.is_empty() {
        return Err(AppError::Windows("未检测到显示器".into()));
    }
    let primary = app
        .primary_monitor()
        .map_err(|error| AppError::Windows(format!("读取主显示器失败: {error}")))?;
    monitors.sort_by_key(|monitor| {
        let is_primary = primary
            .as_ref()
            .is_some_and(|value| same_monitor(value, monitor));
        (!is_primary, monitor.position().x, monitor.position().y)
    });
    // Stable default: render the interactive calendar on the primary display only.
    // Secondary wallpaper windows caused full-screen overlays on multi-monitor desktops.
    monitors.truncate(1);

    for (index, monitor) in monitors.iter().enumerate() {
        let label = if index == 0 {
            "main".to_string()
        } else {
            format!("wallpaper-{index}")
        };
        let window = if let Some(window) = app.get_webview_window(&label) {
            window
        } else if create_missing {
            WebviewWindowBuilder::new(
                app,
                &label,
                WebviewUrl::App(format!("index.html?wallpaper={index}").into()),
            )
            .title("Personal Timeline")
            .decorations(false)
            .resizable(false)
            .skip_taskbar(true)
            .shadow(false)
            .focused(false)
            .visible(true)
            .build()
            .map_err(|error| AppError::Windows(format!("创建显示器壁纸窗口失败: {error}")))?
        } else {
            continue;
        };
        let hwnd = window
            .hwnd()
            .map_err(|error| AppError::Windows(format!("读取壁纸窗口句柄失败: {error}")))?;
        attach_hwnd_to_monitor(hwnd, monitor)?;
    }

    if create_missing {
        for (label, window) in app.webview_windows() {
            if label.starts_with("wallpaper-") {
                window
                    .close()
                    .map_err(|error| AppError::Windows(error.to_string()))?;
            }
        }
    }

    app.state::<AppState>()
        .wallpaper_attached
        .store(true, Ordering::SeqCst);
    app.state::<AppState>()
        .interaction_active
        .store(false, Ordering::SeqCst);
    Ok(())
}

#[cfg(windows)]
fn same_monitor(left: &tauri::window::Monitor, right: &tauri::window::Monitor) -> bool {
    left.position() == right.position() && left.size() == right.size()
}

#[cfg(windows)]
fn attach_hwnd_to_monitor(
    hwnd: windows::Win32::Foundation::HWND,
    monitor: &tauri::window::Monitor,
) -> AppResult<()> {
    use windows::Win32::UI::WindowsAndMessaging::{
        GWL_EXSTYLE, GWL_STYLE, GetWindowLongW, GetWindowRect, HWND_BOTTOM, HWND_NOTOPMOST,
        SW_SHOWNOACTIVATE, SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
        SetWindowLongW, SetWindowPos, ShowWindow, WS_CAPTION, WS_CHILD, WS_CLIPCHILDREN,
        WS_CLIPSIBLINGS, WS_EX_APPWINDOW, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST,
        WS_MAXIMIZEBOX, WS_MINIMIZEBOX, WS_POPUP, WS_SYSMENU, WS_THICKFRAME,
    };
    let worker = wallpaper_host()?;
    unsafe {
        // Demote a detached interaction window while it is still top-level. Merely
        // clearing WS_EX_TOPMOST after SetParent can leave the topmost band latched.
        SetWindowPos(
            hwnd,
            Some(HWND_NOTOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
        .map_err(|error| AppError::Windows(format!("取消交互层置顶失败: {error}")))?;
        let style = GetWindowLongW(hwnd, GWL_STYLE) as u32;
        let frame_styles =
            WS_CAPTION.0 | WS_THICKFRAME.0 | WS_MINIMIZEBOX.0 | WS_MAXIMIZEBOX.0 | WS_SYSMENU.0;
        SetWindowLongW(
            hwnd,
            GWL_STYLE,
            ((style & !(WS_POPUP.0 | frame_styles))
                | WS_CHILD.0
                | WS_CLIPCHILDREN.0
                | WS_CLIPSIBLINGS.0) as i32,
        );
        set_parent_checked(hwnd, Some(worker), "将壁纸窗口挂载到 WorkerW")?;
        let extended_style = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
        SetWindowLongW(
            hwnd,
            GWL_EXSTYLE,
            ((extended_style & !(WS_EX_TOPMOST.0 | WS_EX_APPWINDOW.0))
                | WS_EX_NOACTIVATE.0
                | WS_EX_TOOLWINDOW.0) as i32,
        );
        let position = monitor.position();
        let size = monitor.size();
        let mut host_bounds = windows::Win32::Foundation::RECT::default();
        GetWindowRect(worker, &mut host_bounds)
            .map_err(|error| AppError::Windows(format!("读取壁纸宿主位置失败: {error}")))?;
        SetWindowPos(
            hwnd,
            Some(HWND_BOTTOM),
            position.x - host_bounds.left,
            position.y - host_bounds.top,
            size.width as i32,
            size.height as i32,
            SWP_FRAMECHANGED | SWP_NOACTIVATE,
        )
        .map_err(|error| AppError::Windows(format!("定位显示器壁纸窗口失败: {error}")))?;
        let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
    }
    Ok(())
}

#[cfg(windows)]
fn set_parent_checked(
    child: windows::Win32::Foundation::HWND,
    parent: Option<windows::Win32::Foundation::HWND>,
    operation: &str,
) -> AppResult<()> {
    use windows::Win32::UI::WindowsAndMessaging::{
        GA_PARENT, GetAncestor, GetDesktopWindow, SetParent,
    };

    unsafe {
        // SetParent returns the previous parent. A null previous parent is a valid success result
        // for a top-level window, but the generated Rust binding represents null as Err.
        let result = SetParent(child, parent);
        let actual_parent = GetAncestor(child, GA_PARENT);
        let reached_target = parent.map_or_else(
            || actual_parent.0.is_null() || actual_parent == GetDesktopWindow(),
            |value| actual_parent == value,
        );
        if reached_target {
            Ok(())
        } else {
            let detail = result
                .err()
                .map(|error| error.to_string())
                .unwrap_or_else(|| "系统未应用新的父窗口".into());
            Err(AppError::Windows(format!("{operation}失败: {detail}")))
        }
    }
}

#[cfg(windows)]
fn wallpaper_host() -> AppResult<windows::Win32::Foundation::HWND> {
    use std::sync::Mutex;
    use windows::{
        Win32::{
            Foundation::{HWND, LPARAM, WPARAM},
            UI::WindowsAndMessaging::{
                EnumWindows, FindWindowExW, FindWindowW, SMTO_NORMAL, SendMessageTimeoutW,
            },
        },
        core::{BOOL, w},
    };
    static HOST: Mutex<Option<isize>> = Mutex::new(None);
    if let Some(value) = *HOST.lock().expect("wallpaper host lock") {
        let hwnd = HWND(value as *mut _);
        if !hwnd.0.is_null()
            && unsafe { windows::Win32::UI::WindowsAndMessaging::IsWindow(Some(hwnd)).as_bool() }
        {
            return Ok(hwnd);
        }
    }
    unsafe {
        let progman = FindWindowW(w!("Progman"), None)
            .map_err(|error| AppError::Windows(format!("查找 Progman 失败: {error}")))?;
        // Explorer has used two wallpaper-host layouts. Older builds create a
        // top-level WorkerW behind SHELLDLL_DefView; Windows 11 24H2 can expose a
        // WorkerW directly beneath Progman after the 0xD message sequence.
        for (wparam, lparam) in [(0, 0), (0xD, 0), (0xD, 1)] {
            let mut result = 0_usize;
            let _ = SendMessageTimeoutW(
                progman,
                0x052C,
                WPARAM(wparam),
                LPARAM(lparam),
                SMTO_NORMAL,
                1000,
                Some(&mut result),
            );
        }

        if let Ok(worker) = FindWindowExW(Some(progman), None, w!("WorkerW"), None)
            && !worker.0.is_null()
        {
            *HOST.lock().expect("wallpaper host lock") = Some(worker.0 as isize);
            return Ok(worker);
        }

        let mut worker = HWND::default();
        unsafe extern "system" fn callback(top: HWND, parameter: LPARAM) -> BOOL {
            use windows::{Win32::UI::WindowsAndMessaging::FindWindowExW, core::w};
            if let Ok(defview) =
                unsafe { FindWindowExW(Some(top), None, w!("SHELLDLL_DefView"), None) }
                && !defview.0.is_null()
                && let Ok(candidate) =
                    unsafe { FindWindowExW(None, Some(top), w!("WorkerW"), None) }
            {
                unsafe { *(parameter.0 as *mut HWND) = candidate };
                return BOOL(0);
            }
            BOOL(1)
        }
        let _ = EnumWindows(Some(callback), LPARAM((&mut worker as *mut HWND) as isize));
        if worker.0.is_null() {
            // On current Windows 11 builds Progman can be the only Explorer-owned
            // host. Parenting to it at HWND_BOTTOM keeps the webview below DefView
            // without accidentally selecting an unrelated process' WorkerW.
            worker = progman;
        }
        *HOST.lock().expect("wallpaper host lock") = Some(worker.0 as isize);
        Ok(worker)
    }
}

#[cfg(windows)]
pub fn configure_dpi_awareness() {
    use windows::Win32::UI::HiDpi::{
        DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext,
    };
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    }
}

#[cfg(not(windows))]
pub fn configure_dpi_awareness() {}

#[cfg(windows)]
pub fn is_desktop_foreground() -> bool {
    use windows::Win32::UI::WindowsAndMessaging::{GetClassNameW, GetForegroundWindow};
    unsafe {
        let foreground = GetForegroundWindow();
        if foreground.0.is_null() {
            return false;
        }
        let mut buffer = [0_u16; 128];
        let length = GetClassNameW(foreground, &mut buffer);
        let class = String::from_utf16_lossy(&buffer[..length.max(0) as usize]);
        matches!(class.as_str(), "Progman" | "WorkerW" | "SHELLDLL_DefView")
    }
}

#[cfg(not(windows))]
pub fn is_desktop_foreground() -> bool {
    false
}
