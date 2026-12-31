//! The window: a start page while the service gets ready, then the console, served by that service.

use serde_json::json;
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tauri_plugin_opener::OpenerExt;

use crate::program::{NAME, Program, engine_say, supervise};
use crate::text::{look, theme};

fn ours(url: &Url) -> bool {
    matches!(url.scheme(), "tauri" | "about" | "blob" | "data")
        || matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "tauri.localhost"))
}

fn outside(app: &AppHandle, url: &Url) {
    if matches!(url.scheme(), "https" | "http" | "mailto") {
        let _ = app.opener().open_url(url.as_str(), None::<&str>);
    }
}

/// Create the window (hidden when the computer started the program).
pub fn create(app: &AppHandle, visible: bool) -> tauri::Result<WebviewWindow> {
    let (going, opening) = (app.clone(), app.clone());
    let start = format!("index.html#{}", look());
    let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App(start.into()))
        .title(NAME)
        .theme(theme())
        .inner_size(1180.0, 800.0)
        .min_inner_size(380.0, 480.0)
        .center()
        .visible(visible)
        .on_navigation(move |url| {
            if url.scheme() == "evokai-do" {
                let app = going.clone();
                if url.path() == "logs" {
                    let logs = app.state::<Program>().lock().home.join("logs");
                    let _ = app.opener().open_path(logs.to_string_lossy(), None::<&str>);
                } else {
                    supervise(app);
                }
                return false;
            }
            if ours(url) {
                return true;
            }
            outside(&going, url);
            false
        })
        .on_new_window(move |url, _| {
            outside(&opening, &url);
            NewWindowResponse::Deny
        })
        .build()?;
    #[cfg(target_os = "linux")]
    crate::page::watch(&window);
    Ok(window)
}

/// The service answered: the window goes in.
pub fn ready(app: &AppHandle, url: &str) {
    go(app, url);
}

pub fn go(app: &AppHandle, url: &str) {
    if let (Some(window), Ok(url)) = (app.get_webview_window("main"), url.parse::<Url>()) {
        let _ = window.navigate(url);
    }
}

/// Bring the window to the front; a login that ran out is renewed on the way.
pub fn show(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    let _ = app.set_activation_policy(tauri::ActivationPolicy::Regular);
    let Some(window) = app.get_webview_window("main") else { return };
    let signed_out = window.url().is_ok_and(|u| u.fragment().is_some_and(|f| f.starts_with("/login")));
    if signed_out {
        engine_say(app, &json!({"do": "link"}));
    }
    #[cfg(target_os = "linux")]
    crate::page::retry(app);
    let _ = window.unminimize();
    let _ = window.show();
    let _ = window.set_focus();
}

/// Closing the window only puts it away: Evokai stays at work.
pub fn hide(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.hide();
    }
    #[cfg(target_os = "macos")]
    let _ = app.set_activation_policy(tauri::ActivationPolicy::Accessory);
}

/// The service cannot start: say so, with what to do.
pub fn failed(app: &AppHandle, why: &str) {
    if let Some(window) = app.get_webview_window("main") {
        let start = if cfg!(windows) { "http://tauri.localhost/" } else { "tauri://localhost/" };
        let page = Url::parse_with_params(&format!("{start}index.html"), [("failed", why)]);
        if let Ok(mut page) = page {
            page.set_fragment(Some(&look()));
            let _ = window.navigate(page);
        }
        show(app);
    }
}
