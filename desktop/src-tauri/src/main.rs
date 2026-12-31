//! Evokai Desktop: a window, an icon beside the clock and updates, around the same service that runs on a server.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod decide;
mod engine;
#[cfg(target_os = "linux")]
mod page;
mod program;
mod state;
mod text;
mod tray;
mod update;
mod window;

use std::fs;

use tauri::path::BaseDirectory;
use tauri::{AppHandle, Manager, RunEvent, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};

use program::Program;

fn setup(app: &AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    let home = state::folder();
    fs::create_dir_all(&home)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&home, fs::Permissions::from_mode(0o700))?;
    }
    let archive = app.path().resolve("engine.tar.zst", BaseDirectory::Resource)?;
    let version = fs::read_to_string(app.path().resolve("engine.version", BaseDirectory::Resource)?)?;
    let version = version.trim().to_owned();
    if std::env::args().any(|a| a == "--quit") {
        std::process::exit(0); // nothing was running
    }
    if std::env::args().any(|a| a == "--restore") {
        engine::restore(&engine::unpacked(&home, &version), &home);
        std::process::exit(0);
    }
    app.manage(Program::new(home.clone(), archive, version));
    {
        // The protection is worth having only while it is on: it starts with the computer until told otherwise.
        let program = app.state::<Program>();
        let mut inner = program.lock();
        if !inner.remembered.welcomed {
            inner.remembered.welcomed = true;
            inner.remembered.write(&home);
            drop(inner);
            if !cfg!(debug_assertions) {
                let _ = app.autolaunch().enable();
            }
        }
    }
    let awaited = program::awaited(&home);
    window::create(app, awaited || !std::env::args().any(|a| a == "--hidden"))?;
    if let Err(e) = tray::create(app) {
        eprintln!("no tray icon: {e}");
    }
    program::supervise(app.clone());
    if !cfg!(debug_assertions) {
        tauri::async_runtime::spawn(update::watch(app.clone()));
    }
    Ok(())
}

fn main() {
    if std::env::args().any(|a| a == "--check") {
        std::process::exit(engine::check(&state::folder())); // beside the program at work, before it is asked for its window
    }
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, args, _| {
            // A second start: `--quit` ends the running program, anything else brings its window up.
            if args.iter().any(|a| a == "--quit") { program::quit(app) } else { program::open(app) }
        }))
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec!["--hidden"])))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(|app| setup(app.handle()))
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event
                && window.label() == "main"
            {
                api.prevent_close();
                window::hide(window.app_handle());
            }
        })
        .build(tauri::generate_context!());
    match app {
        Ok(app) => app.run(|app, event| match event {
            RunEvent::Exit => {
                app.state::<Program>().lock().leaving = true;
                program::stop_engine(app);
            }
            #[cfg(target_os = "macos")]
            RunEvent::Reopen { .. } => program::open(app),
            _ => {}
        }),
        Err(e) => {
            eprintln!("Evokai Desktop did not start: {e}");
            std::process::exit(1);
        }
    }
}
