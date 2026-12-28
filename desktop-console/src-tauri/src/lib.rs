mod activity;
mod analysis;
mod archive;
mod archive_assets;
mod browser;
mod calendar;
mod calendar_sync;
mod capability_registry;
mod capture;
mod clock;
mod commands;
mod commands_agent;
mod commands_memories;
mod commands_radar;
#[cfg(test)]
mod connector_tests;
mod crypto;
mod db;
mod db_memories;
mod db_projects;
mod db_radar;
mod db_sources;
#[cfg(test)]
mod db_tests;
mod device_discovery;
mod domain;
mod error;
mod execution_gate;
mod export_importer;
mod hotkey;
mod import_data;
mod memory_extractor;
#[cfg(test)]
mod memory_tests;
mod migrations;
mod native_host;
mod native_picker;
mod obsidian_connector;
mod proactive_daemon;
mod project_graph;
#[cfg(test)]
mod project_graph_tests;
mod proposal_rpc;
mod provider;
mod radar;
mod rdk_ocr;
#[cfg(test)]
mod source_record_tests;
mod state;
#[cfg(test)]
mod test_support;
mod update;
mod wallpaper;

use tauri::{
    AppHandle, Emitter, Manager, WindowEvent,
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::TrayIconBuilder,
};
use tauri_plugin_autostart::ManagerExt;

use crate::{crypto::CryptoStore, db::Database, state::AppState};
pub use import_data::import_timeline;

pub fn run_native_host() -> Result<(), String> {
    native_host::run()
}

pub(crate) fn show_main_window(app: &AppHandle) {
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.unminimize();
        let _ = main.show();
        let _ = main.set_focus();
    }
}

// Only read dedicated date-keyed study plan files; never expose arbitrary paths.
#[tauri::command]
fn read_daily_study_plans() -> Result<serde_json::Value, String> {
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .ok_or("学习计划目录不可用")?
        .join("study-plans");
    let mut plans = serde_json::Map::new();
    let entries = match std::fs::read_dir(root) {
        Ok(entries) => entries,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Ok(serde_json::Value::Object(plans));
        }
        Err(error) => return Err(error.to_string()),
    };
    for entry in entries.flatten().take(500) {
        let path = entry.path();
        if path.extension().and_then(|s| s.to_str()) != Some("json") {
            continue;
        }
        let Some(date) = path.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        if chrono::NaiveDate::parse_from_str(date, "%Y-%m-%d").is_err() {
            continue;
        }
        if !entry.file_type().is_ok_and(|t| t.is_file()) {
            continue;
        }
        if !entry.metadata().is_ok_and(|m| m.len() <= 32768) {
            continue;
        }
        if let Ok(text) = std::fs::read_to_string(&path) {
            if let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) {
                if value.is_array() {
                    plans.insert(date.to_owned(), value);
                }
            }
        }
    }
    Ok(serde_json::Value::Object(plans))
}

#[tauri::command]
fn aura_get_foreground_context(
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let settings = state.database.settings().map_err(|e| e.to_string())?;
    if !settings.onboarding_complete
        || state
            .recording_paused
            .load(std::sync::atomic::Ordering::SeqCst)
    {
        return Err("尚未开启记录或记录已暂停".into());
    }
    let fg = capture::foreground_window().map_err(|e| e.to_string())?;
    if capture::should_exclude(&fg, &settings) {
        return Err("当前窗口符合隐私排除规则".into());
    }
    Ok(serde_json::json!({
        "ok": true,
        "window_title": fg.title,
        "process_name": fg.process_name,
    }))
}

pub(crate) fn run_safe_mouse_demo() -> Result<serde_json::Value, String> {
    #[cfg(windows)]
    {
        use windows::Win32::Foundation::POINT;
        use windows::Win32::UI::WindowsAndMessaging::{GetCursorPos, SetCursorPos};

        let mut pt = POINT::default();
        unsafe {
            GetCursorPos(&mut pt).map_err(|e| format!("GetCursorPos failed: {e}"))?;
        }
        let orig_x = pt.x;
        let orig_y = pt.y;
        // Smooth visible square-arc excursion without clicking anything, then restore exact position
        for step in 1..=12 {
            let nx = orig_x + (120 * step) / 12;
            let ny = orig_y + (36 * step) / 12;
            unsafe {
                let _ = SetCursorPos(nx, ny);
            }
            std::thread::sleep(std::time::Duration::from_millis(16));
        }
        std::thread::sleep(std::time::Duration::from_millis(180));
        for step in (0..12).rev() {
            let nx = orig_x + (120 * step) / 12;
            let ny = orig_y + (36 * step) / 12;
            unsafe {
                let _ = SetCursorPos(nx, ny);
            }
            std::thread::sleep(std::time::Duration::from_millis(14));
        }
        return Ok(serde_json::json!({
            "ok": true,
            "origin": [orig_x, orig_y],
            "peak": [orig_x + 120, orig_y + 36],
            "message": "原生 Win32 鼠标平滑移动并复位成功"
        }));
    }
    #[cfg(not(windows))]
    {
        Err("仅支持 Windows 原生桌面端".into())
    }
}

#[tauri::command]
fn aura_safe_mouse_demo() -> Result<serde_json::Value, String> {
    run_safe_mouse_demo()
}

pub(crate) fn run_mouse_click_at(x: i32, y: i32) -> Result<serde_json::Value, String> {
    #[cfg(windows)]
    {
        use windows::Win32::UI::Input::KeyboardAndMouse::{
            INPUT, INPUT_0, INPUT_MOUSE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEINPUT,
            SendInput,
        };
        use windows::Win32::UI::WindowsAndMessaging::{
            GetSystemMetrics, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN,
            SM_YVIRTUALSCREEN, SetCursorPos,
        };

        let (vx, vy, vw, vh) = unsafe {
            (
                GetSystemMetrics(SM_XVIRTUALSCREEN),
                GetSystemMetrics(SM_YVIRTUALSCREEN),
                GetSystemMetrics(SM_CXVIRTUALSCREEN),
                GetSystemMetrics(SM_CYVIRTUALSCREEN),
            )
        };
        if x < vx || x >= vx + vw || y < vy || y >= vy + vh {
            return Err(format!("目标坐标 ({x}, {y}) 超出虚拟屏幕边界"));
        }
        unsafe {
            SetCursorPos(x, y).map_err(|e| format!("SetCursorPos failed: {e}"))?;
        }
        std::thread::sleep(std::time::Duration::from_millis(25));
        let inputs = [
            INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dwFlags: MOUSEEVENTF_LEFTDOWN,
                        ..Default::default()
                    },
                },
            },
            INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dwFlags: MOUSEEVENTF_LEFTUP,
                        ..Default::default()
                    },
                },
            },
        ];
        let sent = unsafe { SendInput(&inputs, std::mem::size_of::<INPUT>() as i32) };
        if sent != 2 {
            return Err(format!("SendInput 仅发送 {sent}/2 事件"));
        }
        return Ok(serde_json::json!({ "ok": true, "clicked": [x, y] }));
    }
    #[cfg(not(windows))]
    {
        let _ = (x, y);
        Err("仅支持 Windows 原生桌面端".into())
    }
}

#[tauri::command]
fn aura_execute_safe_mouse_demo(
    gate: tauri::State<'_, execution_gate::ExecutionGate>,
    proposal_id: String,
    grant_token: String,
    reason: Option<String>,
) -> Result<serde_json::Value, String> {
    let payload = serde_json::json!({ "reason": reason.unwrap_or_default() });
    gate.consume_grant(&grant_token, &proposal_id, "pc_safe_mouse_demo", &payload)
        .map_err(str::to_owned)?;
    run_safe_mouse_demo()
}

#[tauri::command]
fn consume_proposal_grant(
    gate: tauri::State<'_, execution_gate::ExecutionGate>,
    proposal_id: String,
    action_type: String,
    payload: serde_json::Value,
    grant_token: String,
) -> Result<serde_json::Value, String> {
    gate.consume_grant(&grant_token, &proposal_id, &action_type, &payload)
        .map_err(str::to_owned)?;
    Ok(serde_json::json!({ "ok": true }))
}

#[tauri::command]
fn aura_mouse_click_at(
    gate: tauri::State<'_, execution_gate::ExecutionGate>,
    x: i32,
    y: i32,
    proposal_id: String,
    grant_token: String,
) -> Result<serde_json::Value, String> {
    let payload = serde_json::json!({ "x": x, "y": y });
    gate.consume_grant(&grant_token, &proposal_id, "pc_mouse_click", &payload)
        .map_err(str::to_owned)?;
    run_mouse_click_at(x, y)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    wallpaper::configure_dpi_awareness();
    let startup = std::time::Instant::now();
    let main_page_loaded = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let main_page_loaded_on_event = main_page_loaded.clone();
    let main_page_loaded_watchdog = main_page_loaded.clone();
    tauri::Builder::default()
        .on_page_load(move |webview, payload| {
            if webview.label() == "main" {
                if matches!(payload.event(), tauri::webview::PageLoadEvent::Finished) {
                    main_page_loaded_on_event.store(true, std::sync::atomic::Ordering::SeqCst);
                }
                log::info!(
                    "main WebView navigation {:?} url={} after {}ms",
                    payload.event(),
                    payload.url(),
                    startup.elapsed().as_millis()
                );
            }
        })
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            show_main_window(app);
        }))
        .plugin(tauri_plugin_notification::init())
        .plugin({
            tauri_plugin_log::Builder::new()
                .level(log::LevelFilter::Info)
                .level_for("sqlcipher", log::LevelFilter::Off)
                .build()
        })
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            None,
        ))
        .setup(move |app| {
            log::info!(
                "desktop setup entered after {}ms (custom_protocol={}, debug_assertions={})",
                startup.elapsed().as_millis(),
                cfg!(feature = "custom-protocol"),
                cfg!(debug_assertions)
            );
            if let Some(main) = app.get_webview_window("main") {
                log::info!(
                    "main window initial url={:?} visible={:?}",
                    main.url().map(|u| u.to_string()),
                    main.is_visible()
                );
            } else {
                log::error!("main webview window missing during setup");
            }
            let data_dir = match std::env::var_os("PERSONAL_TIMELINE_DATA_DIR") {
                Some(path) => std::path::PathBuf::from(path),
                None => app.path().app_data_dir()?,
            };
            std::fs::create_dir_all(&data_dir)?;
            update::configure_runtime_paths(data_dir.clone());
            let captures_dir = data_dir.join("captures");
            std::fs::create_dir_all(&captures_dir)?;
            radar::configure_runtime_paths(app.handle(), data_dir.clone())?;
            let crypto = CryptoStore::load_or_create()?;
            let database =
                Database::open(&data_dir.join("timeline.db"), &crypto.database_key_hex())?;
            log::info!(
                "archive database ready after {}ms",
                startup.elapsed().as_millis()
            );
            if let Err(error) = native_host::write_runtime_config(&data_dir) {
                log::warn!("failed to write browser native-host config: {error}");
            }
            let mut initial_settings = database.settings()?;
            if matches!(
                initial_settings.activation_shortcut.as_str(),
                "Ctrl+Alt+T" | "Ctrl+Alt+M"
            ) {
                initial_settings.activation_shortcut = "Ctrl+Shift+T".into();
                database.save_settings(&initial_settings)?;
                log::info!("migrated the conflicting activation shortcut to Ctrl+Shift+T");
            }
            let onboarding_complete = initial_settings.onboarding_complete;
            if initial_settings.launch_on_startup
                && let Err(error) = app.autolaunch().enable()
            {
                log::warn!("failed to enable configured startup launch: {error}");
            }
            app.manage(AppState::new(database, crypto, captures_dir));
            radar::spawn_service_startup();
            radar::spawn_reminder_notifications(app.handle().clone());
            match app.state::<AppState>().database.seed_competition_events() {
                Ok(count) if count > 0 => {
                    log::info!("imported {count} historical competition planning events")
                }
                Ok(_) => log::info!("competition planning events already imported"),
                Err(error) => log::warn!("competition planning import failed: {error}"),
            }
            let calendar_sync = calendar_sync::start(app.handle().clone(), &data_dir);
            app.manage(calendar_sync);
            app.manage(execution_gate::ExecutionGate::open(
                data_dir.join("execution-gate-state.json"),
            ));
            app.manage(capability_registry::DesktopCapabilityRegistry::new());
            app.manage(proactive_daemon::ProactiveDaemon::open(&data_dir));

            build_tray(app)?;
            create_desktop_widget(app)?;
            show_main_window(app.handle());
            if !onboarding_complete {
                log::info!("first-run onboarding shown in the standalone desktop window");
            }
            activity::spawn_activity_tracker(app.handle().clone());
            capture::spawn_capture_loop(app.handle().clone());
            analysis::spawn_analysis_loop(app.handle().clone());
            proactive_daemon::spawn(app.handle().clone());
            hotkey::spawn(app.handle().clone());
            let watchdog_handle = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(std::time::Duration::from_secs(8));
                if !main_page_loaded_watchdog.load(std::sync::atomic::Ordering::SeqCst) {
                    let url = watchdog_handle
                        .get_webview_window("main")
                        .and_then(|w| w.url().ok())
                        .map(|u| u.to_string());
                    log::error!(
                        "main WebView failed to finish navigation within 8s (url={:?}, custom_protocol={}, debug_assertions={})",
                        url,
                        cfg!(feature = "custom-protocol"),
                        cfg!(debug_assertions)
                    );
                }
            });
            log::info!("desktop ready after {}ms", startup.elapsed().as_millis());
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main"
                && let WindowEvent::CloseRequested { api, .. } = event
            {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::bootstrap,
            commands::screen_memory_progress,
            read_daily_study_plans,
            aura_get_foreground_context,
            aura_safe_mouse_demo,
            aura_execute_safe_mouse_demo,
            aura_mouse_click_at,
            consume_proposal_grant,
            capability_registry::list_registered_capabilities,
            capability_registry::list_capability_audit_log,
            capability_registry::execute_registered_capability,
            commands::get_month,
            commands::get_day,
            commands::get_event,
            commands::get_evidence_image,
            commands::search_events,
            archive::archive_progress,
            archive::archive_directory,
            archive_assets::archive_asset,
            commands_memories::search_source_records,
            commands_memories::get_source_record,
            commands_memories::delete_source_record,
            commands_memories::list_memories,
            commands_memories::list_effective_memories,
            commands_memories::memory_counts,
            commands_memories::get_memory,
            commands_memories::create_memory,
            commands_memories::update_memory,
            commands_memories::delete_memory,
            commands_memories::link_memory_source,
            commands_memories::unlink_memory_source,
            commands_memories::extract_memory_candidates,
            commands_memories::review_memory_candidate,
            commands_memories::list_projects,
            commands_memories::create_project,
            commands_memories::update_project,
            commands_memories::delete_project,
            commands_memories::get_project_graph,
            commands_memories::link_project_item,
            commands_memories::unlink_project_item,
            commands_memories::upsert_project_entity,
            commands_memories::detect_project_conflicts,
            commands_memories::resolve_memory_conflict,
            commands_memories::list_connectors,
            commands_memories::set_connector_status,
            commands_memories::delete_connector,
            commands_memories::import_official_ai_export,
            commands_memories::configure_obsidian_vault,
            commands_memories::sync_obsidian_vault,
            commands_memories::search_obsidian_notes,
            commands_memories::get_obsidian_note,
            commands_memories::append_obsidian_note,
            commands_memories::open_obsidian_note_in_os,
            commands::semantic_search,
            commands::create_manual_note,
            commands::create_schedule,
            calendar_sync::calendar_sync_status,
            device_discovery::discover_aura_devices,
            device_discovery::get_device_pairing_status,
            device_discovery::save_device_pairing,
            device_discovery::claim_device_pairing_code,
            device_discovery::update_paired_endpoint,
            native_picker::pick_local_folder,
            native_picker::pick_local_file,
            proposal_rpc::paired_proposal,
            proactive_daemon::proactive_daemon_status,
            proactive_daemon::set_proactive_daemon_config,
            commands::update_event,
            commands::update_event_content,
            commands_radar::list_radar_opportunities,
            commands_radar::get_radar_opportunity,
            commands_radar::get_radar_diagnostics,
            commands_radar::list_radar_catalog_leads,
            commands_radar::start_radar_scan,
            commands_radar::sync_radar_opportunity,
            commands_radar::update_radar_application_status,
            commands_radar::update_radar_opportunity_date,
            commands::delete_event,
            commands::restore_event,
            commands::list_deleted_events,
            commands::delete_day,
            commands::delete_source,
            commands::merge_events,
            commands::split_event,
            commands::save_settings,
            commands::save_provider,
            commands::set_recording_paused,
            commands::enter_interaction,
            commands::exit_interaction,
            commands::activate_widget,
            commands::quit_app,
            commands::run_analysis_now,
            browser::browser_create_tab,
            browser::browser_set_bounds,
            browser::browser_set_visible,
            browser::browser_focus_tab,
            browser::browser_navigate,
            browser::browser_go_back,
            browser::browser_go_forward,
            browser::browser_reload,
            browser::browser_close_tab,
            radar::ensure_radar_service,
            commands::delete_all_data,
            commands_agent::desktop_agent_chat,
            update::get_update_status,
            update::start_update,
        ])
        .run(tauri::generate_context!())
        .expect("failed to run AURA Desktop");
}

#[cfg(windows)]
fn create_desktop_widget(app: &tauri::App) -> tauri::Result<()> {
    use tauri::{WebviewUrl, WebviewWindowBuilder};
    WebviewWindowBuilder::new(app, "widget", WebviewUrl::App("index.html?widget=1".into()))
        .title("AURA 桌面快捷控件")
        .inner_size(330.0, 184.0)
        .min_inner_size(330.0, 184.0)
        .max_inner_size(330.0, 184.0)
        .position(24.0, 90.0)
        .decorations(false)
        .resizable(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .shadow(true)
        .focused(false)
        .visible(false)
        .build()?;
    Ok(())
}

#[cfg(not(windows))]
fn create_desktop_widget(_app: &tauri::App) -> tauri::Result<()> {
    Ok(())
}

fn build_tray(app: &tauri::App) -> tauri::Result<()> {
    let activate = MenuItem::with_id(app, "activate", "打开主界面", true, None::<&str>)?;
    let show_widget = MenuItem::with_id(app, "show-widget", "显示桌面控件", true, None::<&str>)?;
    let pause = MenuItem::with_id(
        app,
        "toggle-recording",
        "暂停 / 继续记录",
        true,
        None::<&str>,
    )?;
    let settings = MenuItem::with_id(app, "settings", "打开设置", true, None::<&str>)?;
    let separator = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
    let menu = Menu::with_items(
        app,
        &[
            &activate,
            &show_widget,
            &pause,
            &settings,
            &separator,
            &quit,
        ],
    )?;
    TrayIconBuilder::new()
        .tooltip("AURA 桌面控制台")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "activate" => show_main_window(app),
            "show-widget" => {
                if let Some(widget) = app.get_webview_window("widget") {
                    let _ = widget.show();
                    let _ = widget.set_focus();
                }
            }
            "toggle-recording" => {
                let state = app.state::<AppState>();
                if let Ok(mut settings) = state.database.settings() {
                    settings.recording_paused = !settings.recording_paused;
                    state.recording_paused.store(
                        settings.recording_paused,
                        std::sync::atomic::Ordering::SeqCst,
                    );
                    if state.database.save_settings(&settings).is_err() {
                        state.recording_paused.store(
                            !settings.recording_paused,
                            std::sync::atomic::Ordering::SeqCst,
                        );
                    } else {
                        let _ = app.emit("recording-state", settings.recording_paused);
                    }
                }
            }
            "settings" => {
                show_main_window(app);
                let _ = app.emit("open-settings", ());
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .build(app)?;
    Ok(())
}
