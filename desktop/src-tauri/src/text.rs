//! What the window's own parts say and how they look, in English and Italian (the pages have their own dictionaries).

use std::sync::{OnceLock, PoisonError, RwLock};

use tauri::Theme;

/// What the person chose in the console: `auto` and `system` follow the computer.
static CHOSEN: RwLock<(String, String)> = RwLock::new((String::new(), String::new()));

/// Take what the person chose. True when it is not what was there.
pub fn choose(language: &str, theme: &str) -> bool {
    let mut chosen = CHOSEN.write().unwrap_or_else(PoisonError::into_inner);
    let new = (language.to_owned(), theme.to_owned());
    let changed = *chosen != new;
    *chosen = new;
    changed
}

fn italian() -> bool {
    static COMPUTERS: OnceLock<bool> = OnceLock::new();
    match CHOSEN.read().unwrap_or_else(PoisonError::into_inner).0.as_str() {
        "it" => true,
        "en" => false,
        _ => *COMPUTERS.get_or_init(|| sys_locale::get_locale().is_some_and(|l| l.to_lowercase().starts_with("it"))),
    }
}

fn language() -> &'static str {
    if italian() { "it" } else { "en" }
}

/// The theme of a window; None follows the computer's.
pub fn theme() -> Option<Theme> {
    match CHOSEN.read().unwrap_or_else(PoisonError::into_inner).1.as_str() {
        "light" => Some(Theme::Light),
        "dark" => Some(Theme::Dark),
        _ => None,
    }
}

/// The two for a page of the program, after the `#` of its address (`look.js` reads them).
pub fn look() -> String {
    let theme = match theme() {
        Some(Theme::Dark) => "dark",
        Some(_) => "light",
        None => "system",
    };
    format!("{}.{theme}", language())
}

/// One of the two texts, by the language chosen in the console or the computer's.
pub fn t(en: &'static str, it: &'static str) -> &'static str {
    if italian() { it } else { en }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_is_chosen_in_the_console_wins_over_the_computer() {
        assert!(theme().is_none() && look().ends_with(".system"));
        assert!(choose("it", "light") && !choose("it", "light"));
        assert_eq!((look().as_str(), t("a", "b"), theme()), ("it.light", "b", Some(Theme::Light)));
        choose("en", "dark");
        assert_eq!((look().as_str(), t("a", "b"), theme()), ("en.dark", "a", Some(Theme::Dark)));
        choose("auto", "system");
        assert!(theme().is_none() && look().ends_with(".system"));
    }
}
