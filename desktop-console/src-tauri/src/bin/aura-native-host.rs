fn main() {
    if let Err(error) = personal_timeline_wallpaper_lib::run_native_host() {
        eprintln!("AURA Native Messaging Host: {error}");
        std::process::exit(1);
    }
}
