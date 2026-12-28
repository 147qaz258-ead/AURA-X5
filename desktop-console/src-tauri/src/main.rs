#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    if std::env::args_os()
        .nth(1)
        .is_some_and(|arg| arg == "--import-timeline")
    {
        if let Err(error) = personal_timeline_wallpaper_lib::import_timeline() {
            eprintln!("Timeline import failed: {error}");
            std::process::exit(1);
        }
        return;
    }
    personal_timeline_wallpaper_lib::run();
}
