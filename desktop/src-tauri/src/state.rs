//! What the program remembers between starts, beside the service's data (`program.json`).

use std::fs;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Remembered {
    /// `ask`: the person says when; `auto`: a new version installs itself in a quiet moment.
    pub updates: String,
    /// The person chose `updates`. Up to 0.22 `auto` was written without asking: it does not count.
    pub chose: bool,
    /// The version whose service last worked here.
    pub works: Option<String>,
    /// Versions that did not start: not installed again.
    pub failed: Vec<String>,
    /// The first start already turned on starting with the computer.
    pub welcomed: bool,
    /// The language and the theme chosen in the console, for the page shown before the service answers.
    pub language: String,
    pub theme: String,
}

impl Default for Remembered {
    fn default() -> Self {
        Self {
            updates: "ask".into(),
            chose: false,
            works: None,
            failed: vec![],
            welcomed: false,
            language: "auto".into(),
            theme: "system".into(),
        }
    }
}

impl Remembered {
    pub fn read(home: &Path) -> Self {
        let mut read: Self =
            fs::read(home.join("program.json")).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default();
        if !read.chose {
            read.updates = "ask".into();
        }
        read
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn new_versions_install_themselves_only_when_the_person_said_so() {
        let home = std::env::temp_dir().join(format!("evokai-state-{}", std::process::id()));
        fs::create_dir_all(&home).unwrap();
        assert_eq!(Remembered::read(&home).updates, "ask");
        // As written up to 0.22, where nobody was asked; the rest stays.
        fs::write(home.join("program.json"), r#"{"updates":"auto","works":"0.22.0","welcomed":true}"#).unwrap();
        let mut old = Remembered::read(&home);
        assert_eq!((old.updates.as_str(), old.works.as_deref(), old.welcomed), ("ask", Some("0.22.0"), true));
        old.updates = "auto".into();
        old.chose = true;
        old.write(&home);
        assert_eq!(Remembered::read(&home).updates, "auto");
        fs::remove_dir_all(&home).unwrap();
    }
}
