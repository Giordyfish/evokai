//! The small window that asks what to do with a message: a control would stop it, something in it would be hidden,
//! or its tool is blocked. The message waits for it.

use std::sync::atomic::{AtomicBool, Ordering};

use serde_json::{Value, json};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, Url, WebviewUrl, WebviewWindowBuilder, WindowEvent};

use crate::program::{NAME, engine_say};
use crate::text::language;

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

/// What happens to the message without an answer: closing the window gives none.
fn otherwise(m: &Value) -> &'static str {
    if m["otherwise"] == "hide" { "hide" } else { "stop" }
}

/// Ask. The question goes to the page as it is made, and is in no address and no file.
pub fn open(app: &AppHandle, m: &Value) {
    let Some(id) = m["id"].as_str().filter(|x| x.bytes().all(|b| b.is_ascii_alphanumeric())) else { return };
    let rows = m["items"].as_array().map_or(0, Vec::len) + usize::from(m["more"].as_u64() > Some(0));
    // The title names the topics: it takes more lines, three at most (decide.css).
    let title = 40 + m["detail"].as_str().map_or(0, |x| x.chars().count());
    let height = 182.0 + 24.0 * title.div_ceil(42).min(3) as f64 + 32.0 * rows as f64 + if m["lasting"] == true { 34.0 } else { 0.0 };
    let none = otherwise(m);
    let (going, asked) = (app.clone(), id.to_owned());
    let built = WebviewWindowBuilder::new(app, label(id), WebviewUrl::App(format!("decide.html#{}", language()).into()))
        .title(NAME)
        .inner_size(470.0, height)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .always_on_top(true)
        .center()
        // Whoever is writing elsewhere must not answer with the next key.
        .focused(false)
        .initialization_script(format!("window.QUESTION = {m};"))
        .on_navigation(move |url| {
            if url.scheme() == "evokai-do" {
                let (answer, always) = chosen(url);
                say(&going, &asked, &answer, always);
                return false;
            }
            matches!(url.scheme(), "tauri" | "about") || url.host_str() == Some("tauri.localhost")
        })
        .on_new_window(|_, _| NewWindowResponse::Deny)
        .build();
    match built {
        Ok(window) => {
            let (app, id) = (app.clone(), id.to_owned());
            let told = AtomicBool::new(false);
            window.on_window_event(move |event| {
                // Closed by the person. After an answer it says nothing new.
                if matches!(event, WindowEvent::CloseRequested { .. }) && !told.swap(true, Ordering::Relaxed) {
                    say(&app, &id, none, false);
                }
            });
        }
        Err(_) => say(app, id, none, false),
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
    fn closing_it_never_sends() {
        assert_eq!(otherwise(&json!({"otherwise": "hide"})), "hide");
        assert_eq!(otherwise(&json!({"otherwise": "send"})), "stop");
        assert_eq!(otherwise(&json!({})), "stop");
    }
}
