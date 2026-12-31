//! The small window that asks what to do with a message: a control would stop it, something in it would be hidden,
//! or its tool is blocked. The message waits for it.

use std::sync::atomic::{AtomicBool, Ordering};

use serde_json::{Value, json};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder, WindowEvent};

use crate::program::{NAME, engine_say};
use crate::text::{look, theme};

fn label(id: &str) -> String {
    format!("decide-{id}")
}

fn say(app: &AppHandle, id: &str, answer: &str, always: bool) {
    engine_say(app, &json!({"do": "decide", "id": id, "answer": answer, "always": always}));
}

/// What the page's address says the person chose (`evokai-do:decide?answer=send&always=1`).
fn chosen(url: &Url) -> (String, bool) {
    let mut answer = "stop".to_owned();
    let mut always = false;
    for (key, value) in url.query_pairs() {
        match key.as_ref() {
            "answer" if matches!(value.as_ref(), "send" | "hide" | "stop") => answer = value.into_owned(),
            "always" => always = value == "1",
            _ => {}
        }
    }
    (answer, always)
}

/// Whether what is around the sheet can show what is behind the window. On macOS it takes a private interface of the
/// system; on a Linux desktop that does not compose its windows the page would be drawn in pieces.
#[cfg(target_os = "linux")]
fn see_through(app: &AppHandle) -> bool {
    let (say, hear) = std::sync::mpsc::channel();
    // The questions come on the service's thread, and the screen is the main thread's.
    let asked = app.run_on_main_thread(move || {
        let _ = say.send(gtk::gdk::Screen::default().is_some_and(|s| s.is_composited()));
    });
    asked.is_ok() && hear.recv_timeout(std::time::Duration::from_secs(1)).unwrap_or(false)
}
#[cfg(not(target_os = "linux"))]
fn see_through(_app: &AppHandle) -> bool {
    !cfg!(target_os = "macos")
}

/// The person closed the window: no answer. The service knows what happens to the message then.
const CLOSED: &str = "closed";

/// Ask. The question goes to the page as it is made, and is in no address and no file.
pub fn open(app: &AppHandle, m: &Value) {
    let Some(id) = m["id"].as_str().filter(|x| x.bytes().all(|b| b.is_ascii_alphanumeric())) else { return };
    let rows = m["items"].as_array().map_or(0, Vec::len) + usize::from(m["more"].as_u64() > Some(0));
    // The title names the topics: it takes more lines, three at most (decide.css).
    let title = 30 + m["detail"].as_str().map_or(0, |x| x.chars().count());
    let swap = if rows > 0 { 30.0 + 41.0 * rows as f64 } else { 0.0 };
    let height = 290.0 + 25.0 * title.div_ceil(34).min(3) as f64 + swap + if m["lasting"] == true { 36.0 } else { 0.0 };
    let (going, asked) = (app.clone(), id.to_owned());
    let clear = see_through(app);
    let window = WebviewWindowBuilder::new(app, label(id), WebviewUrl::App(format!("decide.html#{}", look()).into()))
        .title(NAME)
        .theme(theme())
        .inner_size(510.0, height)
        // The wizard stands on the edge of a sheet: no frame around them.
        .decorations(false)
        .shadow(false)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .always_on_top(true)
        .center()
        // Whoever is writing elsewhere must not answer with the next key.
        .focused(false)
        .initialization_script(format!("window.QUESTION = {m}; window.SOLID = {};", !clear))
        .on_navigation(move |url| {
            if url.as_str() == "evokai-do:drag" {
                if let Some(window) = going.get_webview_window(&label(&asked)) {
                    let _ = window.start_dragging();
                }
                return false;
            }
            if url.scheme() == "evokai-do" {
                let (answer, always) = chosen(url);
                say(&going, &asked, &answer, always);
                return false;
            }
            matches!(url.scheme(), "tauri" | "about") || url.host_str() == Some("tauri.localhost")
        })
        .on_new_window(|_, _| NewWindowResponse::Deny);
    #[cfg(not(target_os = "macos"))]
    let window = window.transparent(clear);
    match window.build() {
        Ok(window) => {
            let (app, id) = (app.clone(), id.to_owned());
            let told = AtomicBool::new(false);
            window.on_window_event(move |event| {
                // Closed by the person. After an answer it says nothing new.
                if matches!(event, WindowEvent::CloseRequested { .. }) && !told.swap(true, Ordering::Relaxed) {
                    say(&app, &id, CLOSED, false);
                }
            });
        }
        Err(_) => say(app, id, CLOSED, false),
    }
}

/// The message does not wait any more: it was answered, or nobody did.
pub fn close(app: &AppHandle, id: &str) {
    if let Some(window) = app.get_webview_window(&label(id)) {
        let _ = window.destroy();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_clear_yes_sends() {
        let read = |x: &str| chosen(&x.parse().unwrap());
        assert_eq!(read("evokai-do:decide?answer=send&always=1"), ("send".into(), true));
        assert_eq!(read("evokai-do:decide?answer=hide"), ("hide".into(), false));
        assert_eq!(read("evokai-do:decide?answer=anything"), ("stop".into(), false));
        assert_eq!(read("evokai-do:decide"), ("stop".into(), false));
    }

    #[test]
    fn closing_it_is_not_an_answer() {
        assert!(!["send", "hide", "stop"].contains(&CLOSED));
        // Only the window says it: the page cannot.
        assert_eq!(chosen(&"evokai-do:decide?answer=closed".parse().unwrap()), ("stop".into(), false));
    }
}
