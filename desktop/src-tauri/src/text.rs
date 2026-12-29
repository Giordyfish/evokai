//! What the window's own parts say, in English and Italian (the pages have their own dictionaries).

use std::sync::OnceLock;

static ITALIAN: OnceLock<bool> = OnceLock::new();

fn italian() -> bool {
    *ITALIAN.get_or_init(|| {
        sys_locale::get_locale().is_some_and(|l| l.to_lowercase().starts_with("it"))
    })
}

pub fn language() -> &'static str {
    if italian() { "it" } else { "en" }
}

/// One of the two texts, by the computer's language.
pub fn t(en: &'static str, it: &'static str) -> &'static str {
    if italian() { it } else { en }
}
