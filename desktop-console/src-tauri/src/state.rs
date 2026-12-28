use std::{
    path::PathBuf,
    sync::{Arc, atomic::AtomicBool},
};

use parking_lot::Mutex;

use crate::{crypto::CryptoStore, db::Database};

pub struct AppState {
    pub database: Arc<Database>,
    pub crypto: CryptoStore,
    pub captures_dir: PathBuf,
    pub wallpaper_attached: AtomicBool,
    pub interaction_active: AtomicBool,
    pub online: AtomicBool,
    pub recording_paused: AtomicBool,
    pub analysis_running: AtomicBool,
    pub data_mutation: Mutex<()>,
}

impl AppState {
    pub fn new(database: Database, crypto: CryptoStore, captures_dir: PathBuf) -> Self {
        let recording_paused = database
            .settings()
            .map(|settings| settings.recording_paused)
            .unwrap_or(false);
        Self {
            database: Arc::new(database),
            crypto,
            captures_dir,
            wallpaper_attached: AtomicBool::new(false),
            interaction_active: AtomicBool::new(false),
            online: AtomicBool::new(true),
            recording_paused: AtomicBool::new(recording_paused),
            analysis_running: AtomicBool::new(false),
            data_mutation: Mutex::new(()),
        }
    }
}
