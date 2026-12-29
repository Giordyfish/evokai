//! What the program remembers between starts, beside the service's data (`program.json`).

use std::fs;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Remembered {
    /// `auto`: a new version installs itself in a quiet moment; `ask`: the person says when.
    pub updates: String,
    /// The version whose service last worked here.
    pub works: Option<String>,
    /// Versions that did not start: not installed again.
    pub failed: Vec<String>,
    /// The first start already turned on starting with the computer.
    pub welcomed: bool,
}

impl Default for Remembered {
    fn default() -> Self {
        Self { updates: "auto".into(), works: None, failed: vec![], welcomed: false }
    }
}

impl Remembered {
    pub fn read(home: &Path) -> Self {
        fs::read(home.join("program.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default()
    }

    pub fn write(&self, home: &Path) {
        let part = home.join("program.json.tmp");
        if let Ok(bytes) = serde_json::to_vec_pretty(self)
            && fs::write(&part, bytes).is_ok()
        {
            let _ = fs::rename(&part, home.join("program.json"));
        }
    }
}

/// The person's data folder: the same as `evokai.desktop.profile.folder`.
pub fn folder() -> PathBuf {
    let var = |name: &str| std::env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from);
    if let Some(own) = var("EVOKAI_DESKTOP_DIR") {
        return own;
    }
    #[cfg(target_os = "windows")]
    return var("LOCALAPPDATA")
        .unwrap_or_else(|| var("USERPROFILE").unwrap_or_default().join("AppData").join("Local"))
        .join("Evokai")
        .join("Desktop");
    #[cfg(target_os = "macos")]
    return var("HOME").unwrap_or_default().join("Library/Application Support/Evokai Desktop");
    #[cfg(not(any(target_os = "windows", target_os = "macos")))]
    return var("XDG_DATA_HOME")
        .unwrap_or_else(|| var("HOME").unwrap_or_default().join(".local/share"))
        .join("evokai-desktop");
}
