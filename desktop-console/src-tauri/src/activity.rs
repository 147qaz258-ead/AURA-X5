use std::{
    sync::{OnceLock, mpsc},
    time::Duration,
};

use chrono::Utc;
use tauri::{AppHandle, Manager};

use crate::{
    capture::{ForegroundWindow, foreground_window},
    state::AppState,
};

#[cfg(windows)]
static FOREGROUND_EVENTS: OnceLock<mpsc::Sender<()>> = OnceLock::new();

pub fn spawn_activity_tracker(app: AppHandle) {
    std::thread::spawn(move || activity_thread(app));
}

fn activity_thread(app: AppHandle) {
    #[cfg(windows)]
    let receiver = install_foreground_hook();
    let mut current: Option<(ForegroundWindow, String)> = None;
    loop {
        #[cfg(windows)]
        if let Some(receiver) = &receiver {
            let _ = receiver.recv_timeout(Duration::from_secs(2));
        }
        #[cfg(not(windows))]
        std::thread::sleep(Duration::from_secs(2));
        let settings = app
            .state::<AppState>()
            .database
            .settings()
            .unwrap_or_default();
        if !settings.onboarding_complete || settings.recording_paused {
            if let Some((previous, started_at)) = current.take() {
                let now = Utc::now().to_rfc3339();
                let _ = app.state::<AppState>().database.record_activity_session(
                    &previous.process_name,
                    &previous.title,
                    &started_at,
                    &now,
                );
            }
            continue;
        }
        let Ok(window) = foreground_window() else {
            if let Some((previous, started_at)) = current.take() {
                let now = Utc::now().to_rfc3339();
                if let Err(error) = app.state::<AppState>().database.record_activity_session(
                    &previous.process_name,
                    &previous.title,
                    &started_at,
                    &now,
                ) {
                    log::warn!("activity session close failed: {error}");
                }
            }
            continue;
        };
        if current.as_ref().is_some_and(|(value, _)| value == &window) {
            continue;
        }
        let now = Utc::now().to_rfc3339();
        if let Some((previous, started_at)) = current.take()
            && let Err(error) = app.state::<AppState>().database.record_activity_session(
                &previous.process_name,
                &previous.title,
                &started_at,
                &now,
            )
        {
            log::warn!("activity session write failed: {error}");
        }
        current = Some((window, now));
    }
}

#[cfg(windows)]
fn install_foreground_hook() -> Option<mpsc::Receiver<()>> {
    use windows::Win32::UI::{
        Accessibility::SetWinEventHook,
        WindowsAndMessaging::{EVENT_SYSTEM_FOREGROUND, WINEVENT_OUTOFCONTEXT},
    };
    let (sender, receiver) = mpsc::channel();
    let _ = FOREGROUND_EVENTS.set(sender);
    unsafe {
        let hook = SetWinEventHook(
            EVENT_SYSTEM_FOREGROUND,
            EVENT_SYSTEM_FOREGROUND,
            None,
            Some(foreground_callback),
            0,
            0,
            WINEVENT_OUTOFCONTEXT,
        );
        if hook.0.is_null() {
            None
        } else {
            Some(receiver)
        }
    }
}

#[cfg(windows)]
unsafe extern "system" fn foreground_callback(
    _hook: windows::Win32::UI::Accessibility::HWINEVENTHOOK,
    _event: u32,
    _window: windows::Win32::Foundation::HWND,
    _object_id: i32,
    _child_id: i32,
    _thread_id: u32,
    _time: u32,
) {
    if let Some(sender) = FOREGROUND_EVENTS.get() {
        let _ = sender.send(());
    }
}
