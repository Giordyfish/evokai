//! Linux: the page is drawn by a process of its own, and nobody starts it again when it ends: the window would stay an
//! empty rectangle until the program quits. (On a Mac Tauri loads it again; on Windows the system shows its own page.)

use std::cell::RefCell;
use std::collections::VecDeque;
use std::time::{Duration, Instant};

use gtk::prelude::*;
use serde_json::json;
use tauri::{AppHandle, Manager, WebviewWindow};
use webkit2gtk::{WebView, WebViewExt};

use crate::program::engine_say;
use crate::text::t;

/// Ends within `CLOSE` of each other before the window says so instead of trying again.
const ENDS: usize = 3;
const CLOSE: Duration = Duration::from_secs(60);

thread_local! {
    /// What the window says in place of a page that keeps ending (GTK lives on one thread).
    static SAID: RefCell<Option<(gtk::Box, WebView)>> = const { RefCell::new(None) };
}

/// Whether to load the page again after it ended, by how often that happened lately.
fn once_more(ends: &mut VecDeque<Instant>, now: Instant) -> bool {
    ends.push_back(now);
    while ends.front().is_some_and(|x| now.duration_since(*x) > CLOSE) {
        ends.pop_front();
    }
    if ends.len() < ENDS {
        return true;
    }
    ends.clear();
    false
}

/// Load the page again whenever its process ends.
pub fn watch(window: &WebviewWindow) {
    let app = window.app_handle().clone();
    let watching = window.with_webview(move |view| {
        let ends = RefCell::new(VecDeque::new());
        view.inner().connect_web_process_terminated(move |view, reason| {
            let again = once_more(&mut ends.borrow_mut(), Instant::now());
            eprintln!("the window's page ended ({reason:?}): {}", if again { "loading it again" } else { "giving up" });
            if again { view.reload() } else { explain(&app, view) }
        });
    });
    if let Err(e) = watching {
        eprintln!("the window's page is not watched: {e}");
    }
}

/// The window is opened again: so is a page that was given up.
pub fn retry(app: &AppHandle) {
    let _ = app.run_on_main_thread(back);
}

fn back() {
    let Some((said, view)) = SAID.take() else { return };
    if let Some(parent) = said.parent().and_downcast::<gtk::Container>() {
        parent.remove(&said);
    }
    view.set_no_show_all(false);
    view.show();
    view.reload();
}

fn explain(app: &AppHandle, view: &WebView) {
    let Some(parent) = view.parent().and_downcast::<gtk::Box>() else { return };
    let said = gtk::Box::new(gtk::Orientation::Vertical, 12);
    said.set_valign(gtk::Align::Center);
    said.set_halign(gtk::Align::Center);
    said.set_margin(24);
    let title = gtk::Label::new(None);
    let words = t("This window cannot show its page", "Questa finestra non riesce a mostrare la pagina");
    title.set_markup(&format!("<span size=\"x-large\" weight=\"bold\">{words}</span>"));
    let line = gtk::Label::new(Some(t(
        "Evokai Desktop is still running. Try again, or use it in your browser.",
        "Evokai Desktop è ancora in funzione. Riprova, oppure usalo nel browser.",
    )));
    for label in [&title, &line] {
        label.set_line_wrap(true);
        label.set_justify(gtk::Justification::Center);
        said.add(label);
    }
    let actions = gtk::Box::new(gtk::Orientation::Horizontal, 8);
    actions.set_halign(gtk::Align::Center);
    let again = gtk::Button::with_label(t("Try again", "Riprova"));
    again.connect_clicked(|_| back());
    let browser = gtk::Button::with_label(t("Open in the browser", "Apri nel browser"));
    let app = app.clone();
    browser.connect_clicked(move |_| engine_say(&app, &json!({"do": "link", "to": "browser"})));
    actions.add(&again);
    actions.add(&browser);
    said.add(&actions);
    view.hide();
    view.set_no_show_all(true); // showing the window shows everything in it
    parent.pack_start(&said, true, true, 0);
    said.show_all();
    SAID.set(Some((said, view.clone())));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_page_comes_back_unless_it_keeps_ending() {
        let start = Instant::now();
        let mut ends = VecDeque::new();
        // Hours apart: always again.
        for hour in 0..10 {
            assert!(once_more(&mut ends, start + Duration::from_secs(hour * 3600)));
        }
        let late = start + Duration::from_secs(100_000);
        assert!(once_more(&mut ends, late));
        assert!(once_more(&mut ends, late + Duration::from_secs(1)));
        assert!(!once_more(&mut ends, late + Duration::from_secs(2)));
        // The person tries again: from the start.
        assert!(once_more(&mut ends, late + Duration::from_secs(3)));
    }
}
