fn main() {
    let native_host_resource = std::path::Path::new("resources/aura-native-host.exe");
    if !native_host_resource.exists() {
        std::fs::create_dir_all("resources")
            .expect("create Tauri resource directory for AURA native host");
        std::fs::write(native_host_resource, b"")
            .expect("create temporary AURA native host resource placeholder");
    }
    tauri_build::build()
}
