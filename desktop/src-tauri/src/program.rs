//! The program: one service, one window, one icon. This module holds what they share and keeps the service alive.

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use tauri::{AppHandle, Manager};
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;

use crate::engine::{self, Engine};
use crate::state::Remembered;
use crate::text::{self, t};
use crate::{decide, tray, update, window};

#[derive(Clone, Default, PartialEq)]
pub struct Policy {
    pub company: String,
    pub version: Option<String>,
}

pub struct Inner {
    pub home: PathBuf,
    pub archive: PathBuf,
    pub version: String,
    pub remembered: Remembered,
    pub engine: Option<Engine>,
    pub ready: bool,
    pub paused: bool,
    pub until: Option<f64>,
    pub protected: usize,
    pub update: Value,
    pub used: Option<u64>,
    pub policy: Option<Policy>,
    /// The company does not let the person pause.
    pub locked: bool,
    /// Quitting or installing: the service's end is not a crash.
    pub leaving: bool,
    /// Opened again while it was quitting: it starts anew once it is out.
    pub again: bool,
}

pub struct Program(Mutex<Inner>);

impl Program {
    pub fn new(home: PathBuf, archive: PathBuf, version: String) -> Self {
        let remembered = Remembered::read(&home);
        text::choose(&remembered.language, &remembered.theme);
        Self(Mutex::new(Inner {
            home,
            archive,
            version,
            remembered,
            engine: None,
            ready: false,
            paused: false,
            until: None,
            protected: 0,
            update: json!({"state": "none"}),
            used: None,
            policy: None,
            locked: false,
            leaving: false,
            again: false,
        }))
    }

    pub fn lock(&self) -> MutexGuard<'_, Inner> {
        self.0.lock().unwrap_or_else(|broken| broken.into_inner())
    }
}

/// What the program is called wherever the system shows it.
pub const NAME: &str = "Evokai Desktop";

pub fn notify(app: &AppHandle, body: &str) {
    let _ = app.notification().builder().title(NAME).body(body).show();
}

pub fn engine_say(app: &AppHandle, message: &Value) {
    if let Some(engine) = &mut app.state::<Program>().lock().engine {
        engine.say(message);
    }
}

/// Tell the service (its Program page) and the menu how things are.
pub fn tell(app: &AppHandle) {
    let autostart = app.autolaunch().is_enabled().unwrap_or(false);
    let message = {
        let program = app.state::<Program>();
        let inner = program.lock();
        json!({"program": {
            "version": inner.version,
            "autostart": autostart,
            "updates": inner.remembered.updates,
            "update": inner.update,
            "managed": inner.policy.as_ref().map(|p| &p.company),
        }})
    };
    engine_say(app, &message);
    tray::refresh(app);
}

pub fn stop_engine(app: &AppHandle) {
    let engine = app.state::<Program>().lock().engine.take();
    if let Some(mut engine) = engine {
        engine.stop();
    }
}

pub fn quit(app: &AppHandle) {
    {
        let program = app.state::<Program>();
        let mut inner = program.lock();
        if inner.leaving {
            return;
        }
        inner.leaving = true;
    }
    window::hide(app);
    tray::refresh(app);
    let app = app.clone();
    std::thread::spawn(move || {
        stop_engine(&app);
        let (again, home) = {
            let program = app.state::<Program>();
            let inner = program.lock();
            (inner.again, inner.home.clone())
        };
        if again {
            let _ = std::fs::write(home.join(SHOW), "");
            restart(&app);
        }
        app.exit(0);
    });
}

/// In Evokai's folder: the person opened it, so the next start has its window whatever started this one.
const SHOW: &str = "show-window";

/// Whether the person is waiting for the window of this start.
pub fn awaited(home: &Path) -> bool {
    std::fs::remove_file(home.join(SHOW)).is_ok()
}

/// The person opens Evokai, and it runs already. While it quits, the window it still has is not for them.
pub fn open(app: &AppHandle) {
    {
        let program = app.state::<Program>();
        let mut inner = program.lock();
        if inner.leaving {
            inner.again = true;
            return;
        }
    }
    window::show(app);
}

/// Which service to run now: this version's, or the one before when this one does not start.
fn choose(app: &AppHandle, tries: u32) -> Result<(PathBuf, String), String> {
    let (home, archive, version, works) = {
        let program = app.state::<Program>();
        let inner = program.lock();
        (inner.home.clone(), inner.archive.clone(), inner.version.clone(), inner.remembered.works.clone())
    };
    let known_bad = app.state::<Program>().lock().remembered.failed.contains(&version);
    if (tries >= 2 || known_bad)
        && let Some(folder) = engine::previous(&home, &version, works.as_deref())
    {
        return Ok((folder, works.unwrap_or_default()));
    }
    engine::unpack(&home, &archive, &version).map(|folder| (folder, version))
}

fn fell_back(app: &AppHandle, running: &str) {
    let program = app.state::<Program>();
    let mut inner = program.lock();
    let version = inner.version.clone();
    if running == version {
        return;
    }
    let first = !inner.remembered.failed.contains(&version);
    if first {
        inner.remembered.failed.push(version.clone());
        let home = inner.home.clone();
        inner.remembered.write(&home);
    }
    inner.update = json!({"state": "back", "version": version});
    drop(inner);
    if first {
        let body = t(
            "Version {v} did not start. Evokai went back to the one before, with your data as it was.",
            "La versione {v} non è partita. Evokai è tornato a quella di prima, con i tuoi dati com'erano.",
        );
        notify(app, &body.replace("{v}", &version));
    }
}

fn worked(app: &AppHandle, running: &str) {
    let program = app.state::<Program>();
    let mut inner = program.lock();
    let before = inner.remembered.works.clone();
    if before.as_deref() != Some(running) {
        // The one before stays until the next start proves this one.
        inner.remembered.works = Some(running.to_owned());
        let home = inner.home.clone();
        inner.remembered.write(&home);
    }
    let home = inner.home.clone();
    let version = inner.version.clone();
    drop(inner);
    let mut keep = vec![running, version.as_str()];
    if let Some(before) = before.as_deref() {
        keep.push(before);
    }
    engine::tidy(&home, &keep);
}

/// Start the service and keep it alive on a thread, until the program leaves.
pub fn supervise(app: AppHandle) {
    std::thread::spawn(move || {
        let mut tries = 0;
        let mut ends: VecDeque<Instant> = VecDeque::new();
        loop {
            if app.state::<Program>().lock().leaving {
                return;
            }
            let mut error = String::new();
            match choose(&app, tries).and_then(|(folder, version)| run(&app, &folder, &version).map(|()| folder)) {
                Ok(folder) => {
                    // It answered, then ended: a crash, unless the program is leaving.
                    tries = 0;
                    if app.state::<Program>().lock().leaving {
                        return;
                    }
                    let home = app.state::<Program>().lock().home.clone();
                    engine::restore(&folder, &home);
                }
                Err(why) => {
                    tries += 1;
                    error = why;
                }
            }
            if app.state::<Program>().lock().leaving {
                return;
            }
            ends.push_back(Instant::now());
            while ends.front().is_some_and(|x| x.elapsed() > Duration::from_secs(600)) {
                ends.pop_front();
            }
            if error == "running" || ends.len() >= 5 {
                if error != "running" {
                    let (home, version) = {
                        let program = app.state::<Program>();
                        let inner = program.lock();
                        (inner.home.clone(), inner.version.clone())
                    };
                    engine::straight(&engine::unpacked(&home, &version), &home);
                }
                window::failed(&app, if error.is_empty() { "the service keeps stopping" } else { &error });
                tray::refresh(&app);
                return;
            }
            std::thread::sleep(Duration::from_millis(400 * ends.len() as u64));
        }
    });
}

/// One life of the service.
fn run(app: &AppHandle, folder: &Path, version: &str) -> Result<(), String> {
    let home = app.state::<Program>().lock().home.clone();
    let (engine, messages) = engine::start(folder, &home)?;
    app.state::<Program>().lock().engine = Some(engine);
    let mut early = vec![];
    let ready = engine::answer(&messages, |m| early.push(m));
    let ready = match ready {
        Ok(ready) => ready,
        Err(why) => {
            stop_engine(app);
            if why != "running" {
                engine::restore(folder, &home); // not of another program that is at work
            }
            return Err(why);
        }
    };
    app.state::<Program>().lock().ready = true;
    fell_back(app, version);
    worked(app, version);
    for m in early {
        hear(app, &m);
    }
    tell(app);
    if let Some(url) = ready["url"].as_str() {
        window::ready(app, url);
    }
    while let Ok(m) = messages.recv() {
        hear(app, &m);
    }
    let mut ended = app.state::<Program>().lock().engine.take();
    if let Some(engine) = &mut ended {
        engine.stop();
    }
    app.state::<Program>().lock().ready = false;
    Ok(())
}

/// What the service says.
fn hear(app: &AppHandle, m: &Value) {
    match m["event"].as_str() {
        Some("state") => {
            {
                let program = app.state::<Program>();
                let mut inner = program.lock();
                inner.paused = m["paused"] == true;
                inner.locked = m["locked"] == true;
                inner.until = m["until"].as_f64();
                inner.protected = m["protected"].as_array().map_or(0, Vec::len);
            }
            tray::refresh(app);
        }
        Some("link") => {
            if let Some(url) = m["url"].as_str() {
                if m["to"] == "browser" {
                    let _ = app.opener().open_url(url, None::<&str>);
                } else {
                    window::go(app, url);
                }
            }
        }
        Some("used") => app.state::<Program>().lock().used = m["secondsAgo"].as_u64(),
        Some("policy") => {
            let policy = m["company"].as_str().map(|company| Policy {
                company: company.to_owned(),
                version: m["version"].as_str().map(str::to_owned),
            });
            let changed = {
                let program = app.state::<Program>();
                let mut inner = program.lock();
                let changed = inner.policy != policy;
                inner.policy = policy;
                changed
            };
            if changed {
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    update::check(&app).await;
                });
            }
        }
        Some("look") => {
            let (language, chosen) =
                (m["language"].as_str().unwrap_or("auto"), m["theme"].as_str().unwrap_or("system"));
            if text::choose(language, chosen) {
                {
                    let program = app.state::<Program>();
                    let mut inner = program.lock();
                    inner.remembered.language = language.to_owned();
                    inner.remembered.theme = chosen.to_owned();
                    let home = inner.home.clone();
                    inner.remembered.write(&home);
                }
                app.set_theme(text::theme());
                tray::refresh(app);
            }
        }
        Some("ask") => asked(app, m),
        Some("decide") => decide::open(app, m),
        Some("decided") => decide::close(app, m["id"].as_str().unwrap_or_default()),
        Some("skills") => notify(
            app,
            t(
                "Your company installed skills in your coding tools. Open Evokai to read them.",
                "La tua azienda ha installato skill nei tuoi strumenti. Apri Evokai per leggerle.",
            ),
        ),
        Some("company") => notify(
            app,
            t(
                "Your company's rules do something new on this computer. Open Evokai, page Program, to read it.",
                "Le regole della tua azienda fanno qualcosa di nuovo su questo computer. Apri Evokai, pagina Programma, per leggerlo.",
            ),
        ),
        Some("reload") => notify(
            app,
            t(
                "The ChatGPT page was open before Evokai: its answers do not come through here. Load it again.",
                "La pagina di ChatGPT era aperta da prima di Evokai: le sue risposte non passano da qui. Ricaricala.",
            ),
        ),
        Some("confirm") => notify(
            app,
            t(
                "An AI program asks to change something. Open Evokai, page Data, to decide.",
                "Un programma di IA chiede di modificare qualcosa. Apri Evokai, pagina Dati, per decidere.",
            ),
        ),
        _ => {}
    }
}

/// What the person chose on the Program page, or in the menu.
pub fn asked(app: &AppHandle, m: &Value) {
    if let Some(on) = m["set"]["autostart"].as_bool() {
        let _ = if on { app.autolaunch().enable() } else { app.autolaunch().disable() };
    }
    if let Some(updates @ ("auto" | "ask")) = m["set"]["updates"].as_str() {
        let program = app.state::<Program>();
        let mut inner = program.lock();
        inner.remembered.updates = updates.to_owned();
        inner.remembered.chose = true;
        let home = inner.home.clone();
        inner.remembered.write(&home);
    }
    match m["do"].as_str() {
        Some("quit") => return quit(app),
        Some("check") => {
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                update::check(&app).await;
            });
        }
        Some("update") => {
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                if let Some(found) = update::check(&app).await {
                    update::install(&app, found).await;
                }
            });
        }
        _ => {}
    }
    tell(app);
}

/// Start again, as the version that is on the disk now.
///
/// An AppImage puts its own folders in the environment, and the program it starts would get them:
/// the new version would also look for libraries in the old one, and keep it open.
pub fn restart(app: &AppHandle) -> ! {
    if let Some(mount) = std::env::var_os("APPDIR").filter(|_| std::env::var_os("APPIMAGE").is_some()) {
        let mount = mount.to_string_lossy().into_owned();
        for (name, value) in std::env::vars_os() {
            let Some(value) = value.to_str().filter(|v| v.contains(&mount)) else { continue };
            // SAFETY: the program is ending; nothing of ours reads the environment from here on.
            match outside(&mount, value) {
                Some(kept) => unsafe { std::env::set_var(&name, kept) },
                None => unsafe { std::env::remove_var(&name) },
            }
        }
    }
    app.restart()
}

/// What is left of a variable without the paths in a folder; None when nothing is.
fn outside(folder: &str, value: &str) -> Option<String> {
    let kept: Vec<&str> = value.split(':').filter(|p| !p.is_empty() && !p.starts_with(folder)).collect();
    (!kept.is_empty()).then(|| kept.join(":"))
}

#[cfg(test)]
mod tests {
    use super::outside;

    #[test]
    fn a_version_that_ends_leaves_no_path_of_its_own() {
        let mount = "/tmp/.mount_evokaiAb12";
        let path = "/tmp/.mount_evokaiAb12/usr/bin/:/tmp/.mount_evokaiAb12/bin:/home/ada/.local/bin:/usr/bin";
        assert_eq!(outside(mount, path).as_deref(), Some("/home/ada/.local/bin:/usr/bin"));
        assert_eq!(outside(mount, "/tmp/.mount_evokaiAb12/usr/share/perl5/:"), None);
        assert_eq!(outside(mount, "/tmp/.mount_evokaiAb12"), None);
    }
}
