//! The small window that asks what to do with a message: a control would stop it, something in it would be hidden,
//! or its tool is blocked. The message waits for it.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::Duration;

use serde_json::{Value, json};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder, WindowEvent};

use crate::program::{NAME, engine_say};
use crate::text::{look, theme};

fn label(id: &str) -> String {
    format!("decide-{id}")
}

/// The windows whose wizard still plays the answer: each closes when it says so, or after a while.
static PLAYING: Mutex<Vec<String>> = Mutex::new(Vec::new());
/// Longer than any of its animations (decide.js).
const PLAYS: Duration = Duration::from_secs(3);

fn say(app: &AppHandle, id: &str, answer: &str) {
    engine_say(app, &json!({"do": "decide", "id": id, "answer": answer}));
}

/// What the person chose.
#[derive(Debug, PartialEq)]
struct Chosen {
    answer: String,
    always: bool,
    /// With `hide`, the rows that go as they are all the same.
    clear: Vec<u32>,
    plays: bool,
}

/// What the page's address says of it (`evokai-do:decide?answer=hide&always=1&clear=0,2&plays=1`).
fn chosen(url: &Url) -> Chosen {
    let mut it = Chosen { answer: "stop".to_owned(), always: false, clear: Vec::new(), plays: false };
    for (key, value) in url.query_pairs() {
        match key.as_ref() {
            "answer" if matches!(value.as_ref(), "send" | "hide" | "stop") => it.answer = value.into_owned(),
            "always" => it.always = value == "1",
            "clear" => it.clear = value.split(',').filter_map(|x| x.parse().ok()).collect(),
            "plays" => it.plays = value == "1",
            _ => {}
        }
    }
    it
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
/// They clicked or scrolled in it: the time stops for a while.
const TOUCHED: &str = "touched";

/// Ask. The question goes to the page as it is made, and is in no address and no file.
pub fn open(app: &AppHandle, m: &Value) {
    let Some(id) = m["id"].as_str().filter(|x| x.bytes().all(|b| b.is_ascii_alphanumeric())) else { return };
    let rows = m["items"].as_array().map_or(0, Vec::len) + usize::from(m["more"].as_u64() > Some(0));
    // A line parts what the person wrote from what their tool added (decide.js).
    let added = |it: &Value| it["added"] == true;
    let rows = rows + usize::from(m["items"].as_array().is_some_and(|x| x.iter().any(added) && !x.iter().all(added)));
    // The title names the topics: it takes more lines, three at most (decide.css).
    let long = |key: &str| m[key].as_str().map_or(0, |x| x.chars().count());
    let title = 30 + long("detail") + long("file");
    // A file has a note below: what of it nobody can read.
    let parts = m["unread"].as_object().map_or(0, serde_json::Map::len);
    let note = if long("file") > 0 && parts > 0 { 32.0 + 20.0 * parts.min(3) as f64 } else { 0.0 };
    // Five of them and a piece of the next one: the others scroll (decide.css).
    let swap = if rows > 0 { 30.0 + (41.0 * rows as f64).min(228.0) } else { 0.0 };
    let height = 290.0
        + 25.0 * title.div_ceil(34).min(3) as f64
        + swap
        + note
        + if m["lasting"] == true { 36.0 } else { 0.0 }
        - if m["mascot"] == "hidden" { 58.0 } else { 0.0 }
        - if m["seconds"] == 0 { 19.0 } else { 0.0 };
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
            if url.scheme() == "evokai-do" {
                let window = going.get_webview_window(&label(&asked));
                match url.path() {
                    "drag" => {
                        say(&going, &asked, TOUCHED);
                        if let Some(window) = window {
                            let _ = window.start_dragging();
                        }
                    }
                    "touched" => say(&going, &asked, TOUCHED),
                    "bye" => end(&going, &asked, Duration::ZERO),
                    _ => {
                        let it = chosen(url);
                        if let (true, Some(window)) = (it.plays, window) {
                            playing().push(asked.clone());
                            // Nothing in it can be clicked any more: what is behind it can.
                            let _ = window.set_ignore_cursor_events(true);
                        }
                        engine_say(
                            &going,
                            &json!({"do": "decide", "id": asked, "answer": it.answer, "always": it.always, "clear": it.clear}),
                        );
                    }
                }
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
                    say(&app, &id, CLOSED);
                }
            });
        }
        Err(_) => say(app, id, CLOSED),
    }
}

fn playing() -> MutexGuard<'static, Vec<String>> {
    PLAYING.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Close it from a thread of its own: a window cannot go while it says something.
fn end(app: &AppHandle, id: &str, after: Duration) {
    let (app, id) = (app.clone(), id.to_owned());
    std::thread::spawn(move || {
        std::thread::sleep(after);
        playing().retain(|x| *x != id);
        if let Some(window) = app.get_webview_window(&label(&id)) {
            let _ = window.destroy();
        }
    });
}

/// The message does not wait any more: it was answered, or nobody did. The wizard may still be playing the answer.
pub fn close(app: &AppHandle, id: &str) {
    let plays = playing().iter().any(|x| x == id);
    end(app, id, if plays { PLAYS } else { Duration::ZERO });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(x: &str) -> (String, bool, Vec<u32>, bool) {
        let it = chosen(&x.parse().unwrap());
        (it.answer, it.always, it.clear, it.plays)
    }

    #[test]
    fn only_a_clear_yes_sends() {
        let none = Vec::new;
        assert_eq!(read("evokai-do:decide?answer=send&always=1"), ("send".into(), true, none(), false));
        assert_eq!(read("evokai-do:decide?answer=hide&plays=1"), ("hide".into(), false, none(), true));
        assert_eq!(read("evokai-do:decide?answer=anything"), ("stop".into(), false, none(), false));
        assert_eq!(read("evokai-do:decide"), ("stop".into(), false, none(), false));
    }

    #[test]
    fn a_row_goes_as_it_is_only_when_named() {
        assert_eq!(read("evokai-do:decide?answer=hide&clear=0,2").2, [0, 2]);
        assert_eq!(read("evokai-do:decide?answer=hide&clear=").2, [0; 0]);
        assert_eq!(read("evokai-do:decide?answer=hide&clear=x,-1,3").2, [3]);
    }

    #[test]
    fn closing_it_is_not_an_answer() {
        assert!(!["send", "hide", "stop"].contains(&CLOSED));
        // Only the window says it: the page cannot.
        assert_eq!(read("evokai-do:decide?answer=closed").0, "stop");
    }
}
