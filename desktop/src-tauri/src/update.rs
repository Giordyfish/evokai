//! New versions: found on the project's releases, checked against the key in this program, installed when it suits.
//!
//! The check sends nothing about the person or the computer: it reads one public file. `auto` installs in a quiet
//! moment (no tool served for ten minutes, the window out of sight), `ask` waits for the person. In a company the
//! server names the version and this program goes to that one, never past it.

use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tauri::{AppHandle, Manager};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

use crate::program::{Program, engine_say, notify, stop_engine, tell};
use crate::text::t;

const EVERY: Duration = Duration::from_secs(6 * 3600);
const QUIET: u64 = 600;
const RELEASES: &str = "https://github.com/Giordyfish/evokai/releases/download";

fn set(app: &AppHandle, state: Value) {
    app.state::<Program>().lock().update = state;
    tell(app);
}

#[derive(Debug, PartialEq)]
enum Wanted {
    Nothing,
    Newest,
    This(String),
}

/// What a company's choice means: `latest`, `hold` (stay as they are), or a version.
fn wanted(version: Option<&str>) -> Result<Wanted, String> {
    match version {
        None | Some("hold") => Ok(Wanted::Nothing),
        Some("latest") => Ok(Wanted::Newest),
        Some(v) if v.starts_with(|c: char| c.is_ascii_digit()) && v.chars().all(|c| c.is_ascii_digit() || c == '.') => {
            Ok(Wanted::This(format!("{RELEASES}/v{v}/evokai-desktop.json")))
        }
        Some(_) => Err("the server named a version that is not one".into()),
    }
}

async fn find(app: &AppHandle) -> Result<Option<Update>, String> {
    let policy = app.state::<Program>().lock().policy.clone();
    let mut builder = app.updater_builder().timeout(Duration::from_secs(30));
    if let Some(policy) = policy {
        // The company's version, by its own address; without one the company does not manage versions yet.
        match wanted(policy.version.as_deref())? {
            Wanted::Nothing => return Ok(None),
            Wanted::Newest => {}
            Wanted::This(address) => {
                let address = address.parse().map_err(|_| "bad address")?;
                builder = builder.endpoints(vec![address]).map_err(|e| e.to_string())?;
            }
        }
    }
    let found = match builder.build().map_err(|e| e.to_string())?.check().await {
        Ok(found) => found,
        // A version that is out for the other systems and not for this one yet: the Mac's file may come later.
        Err(Error::TargetNotFound(_) | Error::TargetsNotFound(_)) => None,
        Err(e) => return Err(e.to_string()),
    };
    let failed = app.state::<Program>().lock().remembered.failed.clone();
    Ok(found.filter(|u| !failed.contains(&u.version)))
}

/// Look now. The page and the menu show what was found.
pub async fn check(app: &AppHandle) -> Option<Update> {
    set(app, json!({"state": "checking"}));
    match find(app).await {
        Ok(Some(update)) => {
            set(app, json!({"state": "available", "version": update.version}));
            Some(update)
        }
        Ok(None) => {
            set(app, json!({"state": "none"}));
            None
        }
        Err(error) => {
            set(app, json!({"state": "unknown", "error": error}));
            None
        }
    }
}

/// Download, check the signature, stop the service (it puts the tools back), install and start again.
pub async fn install(app: &AppHandle, update: Update) {
    let version = update.version.clone();
    let mut done: u64 = 0;
    let mut told = Instant::now();
    let progress = {
        let (app, version) = (app.clone(), version.clone());
        move |chunk: usize, size: Option<u64>| {
            done += chunk as u64;
            if told.elapsed() > Duration::from_millis(400) {
                told = Instant::now();
                set(&app, json!({"state": "downloading", "version": version, "done": done, "size": size}));
            }
        }
    };
    set(app, json!({"state": "downloading", "version": version, "done": 0, "size": null}));
    let bytes = match update.download(progress, || {}).await {
        Ok(bytes) => bytes,
        Err(e) => {
            set(app, json!({"state": "available", "version": version, "error": e.to_string()}));
            return;
        }
    };
    set(app, json!({"state": "installing", "version": version}));
    app.state::<Program>().lock().leaving = true;
    let handle = app.clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        stop_engine(&handle);
        update.install(bytes)
    })
    .await;
    match result {
        Ok(Ok(())) => crate::program::restart(app),
        other => {
            let error = match other {
                Ok(Err(e)) => e.to_string(),
                _ => "the installer stopped".into(),
            };
            let program = app.state::<Program>();
            let again = {
                let mut inner = program.lock();
                inner.leaving = false;
                std::mem::take(&mut inner.again)
            };
            if again {
                crate::window::show(app); // opened while it was installing
            }
            crate::program::supervise(app.clone());
            set(app, json!({"state": "available", "version": version, "error": error}));
        }
    }
}

async fn wait(seconds: u64) {
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(Duration::from_secs(seconds))).await;
}

async fn quiet(app: &AppHandle) -> bool {
    if let Some(window) = app.get_webview_window("main")
        && window.is_visible().unwrap_or(false)
        && window.is_focused().unwrap_or(false)
    {
        return false;
    }
    app.state::<Program>().lock().used = None;
    engine_say(app, &json!({"do": "used"}));
    wait(2).await;
    // No answer: the service is not at work, and an update cannot interrupt it.
    app.state::<Program>().lock().used.is_none_or(|ago| ago >= QUIET)
}

/// The background check: soon after the start, then every six hours.
pub async fn watch(app: AppHandle) {
    wait(20).await;
    let mut asked_about = String::new();
    loop {
        let update = check(&app).await;
        let next = Instant::now() + EVERY;
        if let Some(update) = update {
            let version = update.version.clone();
            while Instant::now() < next {
                let auto = {
                    let program = app.state::<Program>();
                    let inner = program.lock();
                    if inner.update["version"] != version.as_str() || inner.update["state"] != "available" {
                        break; // installed by hand, or another check said something else
                    }
                    inner.policy.is_some() || inner.remembered.updates == "auto"
                };
                if auto && quiet(&app).await {
                    install(&app, update.clone()).await;
                    break;
                }
                if !auto && asked_about != version {
                    asked_about.clone_from(&version);
                    let body = t("Version {v} is out. Open Evokai to decide.", "È uscita la versione {v}. Apri Evokai per decidere.");
                    notify(&app, &body.replace("{v}", &version));
                }
                wait(60).await;
            }
        }
        while Instant::now() < next {
            wait(60).await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_companys_choice_of_version() {
        assert_eq!(wanted(None), Ok(Wanted::Nothing));
        assert_eq!(wanted(Some("hold")), Ok(Wanted::Nothing));
        assert_eq!(wanted(Some("latest")), Ok(Wanted::Newest));
        let this = format!("{RELEASES}/v0.21.0/evokai-desktop.json");
        assert_eq!(wanted(Some("0.21.0")), Ok(Wanted::This(this)));
        assert!(wanted(Some("../x")).is_err() && wanted(Some("")).is_err());
    }
}
