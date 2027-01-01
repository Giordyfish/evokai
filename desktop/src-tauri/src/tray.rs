//! The icon beside the clock: how things are, and what to do without opening the window.

use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::json;
use tauri::image::Image;
use tauri::menu::{CheckMenuItem, Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, Wry};
use tauri_plugin_autostart::ManagerExt;

use crate::program::{self, NAME, Program, asked, engine_say, quit};
use crate::text::t;

const ID: &str = "evokai";

fn icon(paused: bool) -> Option<Image<'static>> {
    let image = Image::from_bytes(include_bytes!("../icons/tray.png")).ok()?;
    if !paused {
        return Some(image.to_owned());
    }
    let mut rgba = image.rgba().to_vec();
    for p in rgba.as_chunks_mut::<4>().0 {
        let grey = (u32::from(p[0]) * 30 + u32::from(p[1]) * 59 + u32::from(p[2]) * 11) / 100;
        p[..3].fill(grey as u8);
        p[3] = p[3] / 5 * 3;
    }
    Some(Image::new_owned(rgba, image.width(), image.height()))
}

fn status(app: &AppHandle) -> (String, bool, bool, bool) {
    let program = app.state::<Program>();
    let inner = program.lock();
    let line = if !inner.ready {
        t("Starting", "In avvio").to_owned()
    } else if inner.paused {
        match inner.until {
            Some(until) => {
                let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64());
                let minutes = ((until - now) / 60.0).ceil().max(1.0);
                t("Paused, {m} min left", "In pausa, ancora {m} min").replace("{m}", &format!("{minutes}"))
            }
            None => t("Paused", "In pausa").to_owned(),
        }
    } else if inner.protected == 0 {
        t("No tool is protected", "Nessuno strumento è protetto").to_owned()
    } else {
        t("Your data is protected", "I tuoi dati sono protetti").to_owned()
    };
    (line, inner.ready, inner.paused, inner.locked)
}

fn menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let (line, ready, paused, locked) = status(app);
    let item = |id: &str, text: &str, on: bool| MenuItem::with_id(app, id, text, on, None::<&str>);
    let rule = || PredefinedMenuItem::separator(app);
    if app.state::<Program>().lock().leaving {
        // Installing a version says so in the window, and ends with a restart.
        return Menu::with_items(app, &[&item("status", t("Closing…", "Sto uscendo…"), false)?]);
    }
    let menu = Menu::with_items(
        app,
        &[
            &item("status", &line, false)?,
            &rule()?,
            &item("open", t("Open Evokai Desktop", "Apri Evokai Desktop"), true)?,
            &item("browser", t("Open in the browser", "Apri nel browser"), ready)?,
        ],
    )?;
    if paused {
        menu.append(&item("resume", t("Resume protection", "Riprendi la protezione"), ready)?)?;
    } else {
        menu.append(&Submenu::with_items(
            app,
            t("Pause protection", "Metti in pausa la protezione"),
            ready && !locked,
            &[
                &item("pause-15", t("For 15 minutes", "Per 15 minuti"), true)?,
                &item("pause-60", t("For one hour", "Per un'ora"), true)?,
                &item("pause-0", t("Until I resume", "Finché non riprendo"), true)?,
            ],
        )?)?;
    }
    menu.append(&rule()?)?;
    let on = app.autolaunch().is_enabled().unwrap_or(false);
    let start = t("Start with the computer", "Avvia con il computer");
    menu.append(&CheckMenuItem::with_id(app, "autostart", start, true, on, None::<&str>)?)?;
    let new = {
        let program = app.state::<Program>();
        let inner = program.lock();
        (inner.update["state"] == "available").then(|| inner.update["version"].as_str().unwrap_or("").to_owned())
    };
    if let Some(version) = new {
        let text = t("Update to {v}", "Aggiorna alla {v}").replace("{v}", &version);
        menu.append(&item("update", &text, true)?)?;
    }
    menu.append(&rule()?)?;
    menu.append(&item("quit", t("Quit", "Esci"), true)?)?;
    Ok(menu)
}

fn chosen(app: &AppHandle, event: &MenuEvent) {
    match event.id().as_ref() {
        "open" => program::open(app),
        "browser" => engine_say(app, &json!({"do": "link", "to": "browser"})),
        "resume" => engine_say(app, &json!({"do": "resume"})),
        "pause-15" => engine_say(app, &json!({"do": "pause", "minutes": 15})),
        "pause-60" => engine_say(app, &json!({"do": "pause", "minutes": 60})),
        "pause-0" => engine_say(app, &json!({"do": "pause"})),
        "autostart" => {
            let on = app.autolaunch().is_enabled().unwrap_or(false);
            asked(app, &json!({"set": {"autostart": !on}}));
        }
        "update" => asked(app, &json!({"do": "update"})),
        "quit" => quit(app),
        _ => {}
    }
}

/// Add the icon. A desktop without a place for it (GNOME alone) still has the window, which has everything.
pub fn create(app: &AppHandle) -> tauri::Result<()> {
    let mut builder = TrayIconBuilder::with_id(ID)
        .tooltip(NAME)
        .menu(&menu(app)?)
        .show_menu_on_left_click(cfg!(target_os = "macos"))
        .on_menu_event(|app, event| chosen(app, &event))
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event
                && !cfg!(target_os = "macos")
            {
                program::open(tray.app_handle());
            }
        });
    if let Some(icon) = icon(false) {
        builder = builder.icon(icon);
    }
    builder.build(app).map(|_| ())
}

pub fn refresh(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        let Some(tray) = handle.tray_by_id(ID) else { return };
        if let Ok(menu) = menu(&handle) {
            let _ = tray.set_menu(Some(menu));
        }
        let (line, _, paused, _) = status(&handle);
        let _ = tray.set_icon(icon(paused));
        let _ = tray.set_tooltip(Some(format!("{NAME}: {line}")));
    });
}
