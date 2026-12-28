use tauri::AppHandle;

#[cfg(windows)]
use std::time::{Duration, Instant};
#[cfg(windows)]
use tauri::Emitter;

pub fn spawn(app: AppHandle) {
    #[cfg(windows)]
    spawn_global_shortcut(app);
    #[cfg(not(windows))]
    let _ = app;
}

#[cfg(windows)]
fn spawn_global_shortcut(app: AppHandle) {
    std::thread::spawn(move || {
        use crate::state::AppState;
        use tauri::Manager;
        use windows::Win32::UI::{
            Input::KeyboardAndMouse::{
                HOT_KEY_MODIFIERS, MOD_ALT, MOD_CONTROL, MOD_SHIFT, RegisterHotKey,
                UnregisterHotKey,
            },
            WindowsAndMessaging::{MSG, PM_REMOVE, PeekMessageW, WM_HOTKEY},
        };

        const HOTKEY_ID: i32 = 0x5054;
        let mut registered: Option<String> = None;
        let mut reported_conflict: Option<String> = None;
        let mut retry_after = Instant::now();
        loop {
            let desired = app
                .state::<AppState>()
                .database
                .settings()
                .map(|settings| settings.activation_shortcut)
                .unwrap_or_else(|_| "Ctrl+Shift+T".into());
            if registered.as_deref() != Some(desired.as_str()) && Instant::now() >= retry_after {
                if registered.take().is_some() {
                    let _ = unsafe { UnregisterHotKey(None, HOTKEY_ID) };
                }
                let (modifiers, key) =
                    shortcut_registration(&desired, MOD_CONTROL, MOD_ALT, MOD_SHIFT);
                match unsafe { RegisterHotKey(None, HOTKEY_ID, modifiers, key) } {
                    Ok(()) => {
                        registered = Some(desired.clone());
                        reported_conflict = None;
                    }
                    Err(_) => {
                        if reported_conflict.as_deref() != Some(desired.as_str()) {
                            let _ = app.emit(
                                "shortcut-conflict",
                                serde_json::json!({"shortcut": desired}),
                            );
                            reported_conflict = Some(desired.clone());
                        }
                        retry_after = Instant::now() + Duration::from_secs(10);
                    }
                }
            }
            let mut message = MSG::default();
            while unsafe { PeekMessageW(&mut message, None, 0, 0, PM_REMOVE) }.as_bool() {
                if message.message == WM_HOTKEY && message.wParam.0 == HOTKEY_ID as usize {
                    crate::show_main_window(&app);
                }
            }
            std::thread::sleep(Duration::from_millis(100));
        }

        fn shortcut_registration(
            shortcut: &str,
            control: HOT_KEY_MODIFIERS,
            alt: HOT_KEY_MODIFIERS,
            shift: HOT_KEY_MODIFIERS,
        ) -> (HOT_KEY_MODIFIERS, u32) {
            match shortcut {
                "Ctrl+Shift+T" => (control | shift, 'T' as u32),
                "Ctrl+Alt+T" => (control | alt, 'T' as u32),
                _ => (control | alt, 'M' as u32),
            }
        }
    });
}
