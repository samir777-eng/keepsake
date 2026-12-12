//! The tray / menu-bar item, its count, the 20 s poll, rule notifications and `--self-test`. Owned by Rust: the web
//! view gets no tray, menu or notification permission. The count is `rules + inbox` (what needs the person); facts
//! (`changed`) never add to it. Notifications say how many new rules wait, never a note's text (the OS notification
//! centre can be shown to other apps and on a locked screen).

use crate::commands::UiError;
use crate::gate::Runner;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::time::Duration;

/// How often `counts` is read while the app runs (window focus and every change also read it at once).
pub const INTERVAL: Duration = Duration::from_secs(20);

/// mapp `counts`: numbers only, no note text. `changed` and `policy` are B26 (ignored until `version.b26`, R10).
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Counts {
    #[serde(default)]
    pub rules: u64,
    #[serde(default)]
    pub changed: u64,
    #[serde(default)]
    pub inbox: u64,
    #[serde(default)]
    pub notes: u64,
    #[serde(default)]
    pub ledger: Value,
    #[serde(default)]
    pub policy: Value,
}

/// The part of a mapp `rules` item the poller needs: its id (the title is never put in a notification).
#[derive(Debug, Clone, Deserialize)]
pub struct RuleItem {
    pub id: String,
}

/// The tray count: rules waiting plus inbox suggestions; None at 0, "9+" above 9.
pub fn badge_text(c: &Counts) -> Option<String> {
    match c.rules.saturating_add(c.inbox) {
        0 => None,
        n @ 1..=9 => Some(n.to_string()),
        _ => Some("9+".into()),
    }
}

/// The tray tooltip, e.g. "2 rules wait for you · 1 suggestion". Arabic uses the "label: n" form, which needs no
/// plural agreement.
pub fn tooltip(c: &Counts, lang: &str) -> String {
    let ar = lang == "ar";
    let mut parts = vec![];
    if c.rules > 0 {
        parts.push(match (ar, c.rules) {
            (true, n) => format!("قواعد تنتظرك: {n}"),
            (false, 1) => "1 rule waits for you".into(),
            (false, n) => format!("{n} rules wait for you"),
        });
    }
    if c.inbox > 0 {
        parts.push(match (ar, c.inbox) {
            (true, n) => format!("اقتراحات: {n}"),
            (false, 1) => "1 suggestion".into(),
            (false, n) => format!("{n} suggestions"),
        });
    }
    if parts.is_empty() {
        return if ar { "لا شيء ينتظرك".into() } else { "Nothing waits for you".into() };
    }
    parts.join(" · ")
}

/// The tooltip while keepsake cannot be asked (not found, or it refused `counts`).
pub fn tooltip_unavailable(lang: &str) -> String {
    if lang == "ar" { "keepsake لا يستجيب".into() } else { "keepsake is not answering".into() }
}

/// The ids in `now` that are not in `prev`, in `now`'s order.
pub fn new_rule_ids(prev: &BTreeSet<String>, now: &[RuleItem]) -> Vec<String> {
    now.iter().filter(|r| !prev.contains(&r.id)).map(|r| r.id.clone()).collect()
}

/// The notice for `n` (≥ 1) new rules: fixed words and the count only.
fn notice(n: usize, lang: &str) -> Notice {
    let (title, body) = match (lang == "ar", n) {
        (true, 1) => ("قاعدة جديدة تنتظرك".to_string(), "افتح keepsake لمراجعتها."),
        (true, n) => (format!("قواعد جديدة تنتظرك: {n}"), "افتح keepsake لمراجعتها."),
        (false, 1) => ("A rule waits for you".to_string(), "Open keepsake to review it."),
        (false, n) => (format!("{n} new rules wait for you"), "Open keepsake to review them."),
    };
    Notice { title, body: body.into() }
}

/// The tray menu's words: (open, rules with count, quit).
pub fn menu_text(rules: Option<u64>, lang: &str) -> (String, String, String) {
    let n = rules.map(|n| format!(" ({n})")).unwrap_or_default();
    if lang == "ar" {
        ("افتح keepsake".into(), format!("القواعد{n}"), "إنهاء".into())
    } else {
        ("Open keepsake".into(), format!("Rules{n}"), "Quit".into())
    }
}

/// One OS notification: fixed words and a count, never note text.
#[derive(Debug, Clone, PartialEq)]
pub struct Notice {
    pub title: String,
    pub body: String,
}

/// What one poll found.
#[derive(Debug, Clone, PartialEq)]
pub struct Tick {
    pub counts: Counts,
    /// The counts differ from the last poll's (or this is the first poll).
    pub changed: bool,
    pub notify: Vec<Notice>,
}

pub struct Poller {
    pub interval: Duration,
    last: Option<Counts>,
    seen_rules: BTreeSet<String>,
    seeded: bool,
}

impl Default for Poller {
    fn default() -> Self {
        Poller::new()
    }
}

impl Poller {
    pub fn new() -> Poller {
        Poller { interval: INTERVAL, last: None, seen_rules: BTreeSet::new(), seeded: false }
    }

    /// Read `counts`; list `rules` only when the rules count moved (R20: a swap inside one poll is not seen); read
    /// `settings` only when a rule is new. The first list after start only learns what already waits.
    pub fn tick(&mut self, k: &dyn Runner, lang: &str) -> Result<Tick, UiError> {
        let counts: Counts = parse(k.call("counts", &json!({}), None)?)?;
        let changed = self.last.as_ref() != Some(&counts);
        let rules_moved = self.last.as_ref().map(|l| l.rules) != Some(counts.rules);
        let mut notify = vec![];
        if rules_moved {
            if counts.rules == 0 {
                self.seen_rules.clear();
                self.seeded = true;
            } else {
                match list_rules(k) {
                    Ok(items) => {
                        let new = new_rule_ids(&self.seen_rules, &items);
                        let announce = self.seeded && !new.is_empty() && notifications_on(k);
                        self.seen_rules = items.into_iter().map(|r| r.id).collect();
                        self.seeded = true;
                        if announce {
                            notify.push(notice(new.len(), lang));
                        }
                    }
                    // Inside Claude Code keepsake answers counts but not rules: the next count change tries again.
                    Err(e) => eprintln!("keepsake app: rules could not be listed ({})", e.code),
                }
            }
        }
        self.last = Some(counts.clone());
        Ok(Tick { counts, changed, notify })
    }
}

/// The app's language (R9): keepsake's `settings.ui_language` when it is "en" or "ar", else the OS locale ("ar…" →
/// "ar"), else "en". `settings` is mapp `settings` data (or `settings-set`'s answer), or Null when it could not be read.
pub fn lang_of(settings: &Value, os_locale: Option<&str>) -> String {
    match settings.get("ui_language").and_then(Value::as_str) {
        Some(l @ ("en" | "ar")) => return l.into(),
        Some(_) => return "en".into(),
        None => {}
    }
    let os = os_locale.unwrap_or("");
    let primary = os.split(['-', '_', '.', '@']).next().unwrap_or("");
    if primary.eq_ignore_ascii_case("ar") { "ar".into() } else { "en".into() }
}

fn parse<T: serde::de::DeserializeOwned>(v: Value) -> Result<T, UiError> {
    serde_json::from_value(v).map_err(|_| UiError::app("bad_output", "keepsake's answer has an unexpected shape".into()))
}

fn list_rules(k: &dyn Runner) -> Result<Vec<RuleItem>, UiError> {
    #[derive(Deserialize)]
    struct Rules {
        items: Vec<RuleItem>,
    }
    Ok(parse::<Rules>(k.call("rules", &json!({}), None)?)?.items)
}

/// keepsake's `app_notifications` (on unless it says false); off when the settings cannot be read.
fn notifications_on(k: &dyn Runner) -> bool {
    match k.call("settings", &json!({}), None) {
        Ok(s) => s.get("app_notifications").and_then(Value::as_bool).unwrap_or(true),
        Err(_) => false,
    }
}

/// `--self-test` (installer CI): `version` and `counts` from the keepsake found, as
/// `{"keepsake": "...", "contract": 1, "counts": {...}}`. Both commands answer inside Claude Code too.
pub fn self_test(k: &dyn Runner) -> Result<Value, UiError> {
    let v = k.call("version", &json!({}), None)?;
    let contract = v.get("contract").and_then(Value::as_u64);
    if contract != Some(u64::from(crate::CONTRACT)) {
        return Err(UiError::app("contract", format!("keepsake speaks contract {contract:?}, the app speaks {}", crate::CONTRACT)));
    }
    let counts: Counts = parse(k.call("counts", &json!({}), None)?)?;
    Ok(json!({"keepsake": v.get("keepsake").cloned().unwrap_or(Value::Null), "contract": contract, "counts": counts}))
}

// ---- the running app: tray item, poll thread, notifications (not unit-tested; checked by hand, Task 8 e2e) ----

use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager};

#[cfg(target_os = "macos")]
const TEMPLATE: &[u8] = include_bytes!("../icons/tray/tray-template.png");
#[cfg(not(target_os = "macos"))]
const PLAIN: &[u8] = include_bytes!("../icons/tray/tray@2x.png");
#[cfg(not(target_os = "macos"))]
const DOT: &[u8] = include_bytes!("../icons/tray/tray-dot@2x.png");
#[cfg(windows)]
const OVERLAY: &[u8] = include_bytes!("../icons/tray/tray-dot.png");

/// Asks the poll thread for a poll now (window focus, after every change). Managed state.
pub struct Poke(std::sync::mpsc::Sender<()>);

impl Poke {
    pub fn poke(&self) {
        let _ = self.0.send(());
    }
}

/// The tray item and the menu entries whose words change (count, language). Managed state.
struct Parts {
    tray: TrayIcon,
    open: MenuItem<tauri::Wry>,
    rules: MenuItem<tauri::Wry>,
    quit: MenuItem<tauri::Wry>,
}

/// Show, un-minimise and focus the main window (tray click, "Open keepsake", a second launch).
pub fn show_window(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn image(bytes: &'static [u8]) -> Option<Image<'static>> {
    Image::from_bytes(bytes).ok()
}

/// Build the tray item and its menu, then start the poll thread. Called once from setup.
pub fn start(app: &AppHandle) -> tauri::Result<()> {
    let lang = crate::commands::lang(app);
    let (open_t, rules_t, quit_t) = menu_text(None, &lang);
    let open = MenuItem::with_id(app, "open", open_t, true, None::<&str>)?;
    let rules = MenuItem::with_id(app, "rules", rules_t, true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", quit_t, true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &rules, &quit])?;
    let builder = TrayIconBuilder::with_id("main")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .tooltip("keepsake")
        .on_menu_event(|app, e| match e.id().as_ref() {
            "open" => show_window(app),
            "rules" => {
                show_window(app);
                let _ = app.emit_to("main", "navigate", "rules");
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, e| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
                show_window(tray.app_handle());
            }
        });
    // macOS: a template image (the menu bar tints it) and the count as the item's title.
    #[cfg(target_os = "macos")]
    let builder = match image(TEMPLATE) {
        Some(i) => builder.icon_templated(i),
        None => builder,
    };
    #[cfg(not(target_os = "macos"))]
    let builder = match image(PLAIN) {
        Some(i) => builder.icon(i),
        None => builder,
    };
    let tray = builder.build(app)?;
    app.manage(Parts { tray, open, rules, quit });

    let (tx, rx) = std::sync::mpsc::channel();
    app.manage(Poke(tx));
    let app = app.clone();
    std::thread::spawn(move || poll_loop(app, rx));
    Ok(())
}

/// Poll until the app ends: read the language once (R9), then a tick every INTERVAL or when poked.
fn poll_loop(app: AppHandle, rx: std::sync::mpsc::Receiver<()>) {
    crate::commands::load_lang(&app);
    let mut p = Poller::new();
    loop {
        let lang = crate::commands::lang(&app);
        let state = app.state::<crate::commands::AppState>();
        let runner = crate::commands::KeepsakeRunner { finder: &state.finder, lang: &lang };
        match p.tick(&runner, &lang) {
            Ok(t) => {
                show(&app, Some(&t.counts), &lang);
                let _ = app.emit_to("main", "counts", &t.counts);
                for n in t.notify {
                    notify(&app, &n);
                }
            }
            Err(e) => {
                eprintln!("keepsake app: counts could not be read ({})", e.code);
                show(&app, None, &lang);
            }
        }
        match rx.recv_timeout(p.interval) {
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => break,
            _ => while rx.try_recv().is_ok() {}, // several pokes at once: one poll
        }
    }
}

/// Put `counts` (None: keepsake not answering) on the tray item, its menu and, on Windows, the taskbar button.
fn show(app: &AppHandle, counts: Option<&Counts>, lang: &str) {
    let Some(parts) = app.try_state::<Parts>() else { return };
    let badge = counts.and_then(badge_text);
    let tip = counts.map(|c| tooltip(c, lang)).unwrap_or_else(|| tooltip_unavailable(lang));
    let (open_t, rules_t, quit_t) = menu_text(counts.map(|c| c.rules), lang);
    let _ = parts.open.set_text(open_t);
    let _ = parts.rules.set_text(rules_t);
    let _ = parts.quit.set_text(quit_t);
    let _ = parts.tray.set_tooltip(Some(&tip));
    #[cfg(any(target_os = "macos", target_os = "linux"))]
    let _ = parts.tray.set_title(badge.as_deref());
    #[cfg(not(target_os = "macos"))]
    let _ = parts.tray.set_icon(image(if badge.is_some() { DOT } else { PLAIN }));
    // Windows: a dot on the taskbar button while the window is shown.
    #[cfg(windows)]
    {
        if let Some(w) = app.get_webview_window("main") {
            let visible = w.is_visible().unwrap_or(false);
            let _ = w.set_overlay_icon(if visible && badge.is_some() { image(OVERLAY) } else { None });
        }
    }
}

fn notify(app: &AppHandle, n: &Notice) {
    use tauri_plugin_notification::NotificationExt;
    if let Err(e) = app.notification().builder().title(&n.title).body(&n.body).show() {
        eprintln!("keepsake app: notification not shown ({e})");
    }
}

/// `--self-test`: find keepsake, print `self_test` as one JSON line; 0 when it answered, 1 otherwise (the error as
/// `{"error": {...}}`). No window, no tray.
pub fn self_test_main() -> i32 {
    let finder = crate::commands::Finder::new(crate::keepsake::Env::real(None));
    let runner = crate::commands::KeepsakeRunner { finder: &finder, lang: "en" };
    match self_test(&runner) {
        Ok(v) => {
            println!("{v}");
            0
        }
        Err(e) => {
            println!("{}", json!({"error": e}));
            1
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gate::Method;
    use std::cell::RefCell;

    /// A keepsake in memory: `rules` waiting, `inbox` suggestions, the notifications setting; records every call.
    struct FakeRunner {
        rules: RefCell<Vec<String>>,
        inbox: RefCell<u64>,
        notifications: RefCell<Value>,
        failing: RefCell<Vec<&'static str>>,
        contract: RefCell<u64>,
        calls: RefCell<Vec<String>>,
    }

    impl FakeRunner {
        fn rules(&self, ids: &[&str]) {
            *self.rules.borrow_mut() = ids.iter().map(|s| s.to_string()).collect();
        }
        fn count_of(&self, cmd: &str) -> usize {
            self.calls.borrow().iter().filter(|c| *c == cmd).count()
        }
        fn fail(&self, cmd: &'static str) {
            self.failing.borrow_mut().push(cmd);
        }
        fn heal(&self) {
            self.failing.borrow_mut().clear();
        }
    }

    impl Runner for FakeRunner {
        fn call(&self, cmd: &str, args: &Value, method: Option<Method>) -> Result<Value, UiError> {
            assert!(method.is_none(), "the poller only reads");
            assert_eq!(args, &json!({}));
            self.calls.borrow_mut().push(cmd.to_string());
            if self.failing.borrow().contains(&cmd) {
                return Err(UiError { code: "inside_claude_code".into(), message: "no".into(), source: "keepsake".into() });
            }
            let rules = self.rules.borrow();
            Ok(match cmd {
                "version" => json!({"contract": *self.contract.borrow(), "keepsake": "9.9.9", "commands": [], "b26": false}),
                "counts" => json!({"rules": rules.len(), "changed": 4, "inbox": *self.inbox.borrow(), "notes": 7,
                                   "ledger": "ok", "policy": "everything"}),
                "rules" => json!({"items": rules.iter().map(|id| json!({"id": id, "n": 1, "title": format!("SECRET {id}"),
                                   "lines": ["SECRET LINE"]})).collect::<Vec<_>>(), "ledger": "ok", "max": 20}),
                "settings" => json!({"ui_language": null, "app_notifications": *self.notifications.borrow()}),
                other => panic!("the poller never calls {other}"),
            })
        }
    }

    fn fake_runner() -> FakeRunner {
        FakeRunner {
            rules: RefCell::new(vec!["n1".into()]),
            inbox: RefCell::new(0),
            notifications: RefCell::new(json!(true)),
            failing: RefCell::new(vec![]),
            contract: RefCell::new(1),
            calls: RefCell::new(vec![]),
        }
    }

    fn counts(rules: u64, changed: u64, inbox: u64) -> Counts {
        Counts { rules, changed, inbox, ..Counts::default() }
    }

    fn item(id: &str) -> RuleItem {
        RuleItem { id: id.into() }
    }

    #[test]
    fn badge_counts_rules_and_inbox_only() {
        assert_eq!(badge_text(&counts(2, 7, 1)), Some("3".into()));
        assert_eq!(badge_text(&counts(0, 5, 0)), None);
        assert_eq!(badge_text(&counts(12, 0, 0)), Some("9+".into()));
        assert_eq!(badge_text(&counts(4, 0, 5)), Some("9".into()));
        assert_eq!(badge_text(&counts(5, 0, 5)), Some("9+".into()));
        assert_eq!(badge_text(&counts(0, 0, 1)), Some("1".into()));
    }

    #[test]
    fn tooltip_names_rules_and_suggestions() {
        assert_eq!(tooltip(&counts(2, 3, 1), "en"), "2 rules wait for you · 1 suggestion");
        assert_eq!(tooltip(&counts(1, 0, 0), "en"), "1 rule waits for you");
        assert_eq!(tooltip(&counts(0, 0, 3), "en"), "3 suggestions");
        assert_eq!(tooltip(&counts(0, 9, 0), "en"), "Nothing waits for you");
        assert_eq!(tooltip(&counts(2, 0, 1), "ar"), "قواعد تنتظرك: 2 · اقتراحات: 1");
        assert_eq!(tooltip(&counts(0, 0, 0), "ar"), "لا شيء ينتظرك");
        assert_eq!(tooltip(&counts(1, 0, 0), "fr"), "1 rule waits for you"); // unknown language: English
    }

    #[test]
    fn new_rule_ids_are_those_not_seen_in_list_order() {
        let prev = BTreeSet::from(["n1".to_string(), "n3".to_string()]);
        assert_eq!(new_rule_ids(&prev, &[item("n4"), item("n1"), item("n2")]), vec!["n4", "n2"]);
        assert!(new_rule_ids(&prev, &[item("n1")]).is_empty());
        assert!(new_rule_ids(&prev, &[]).is_empty());
    }

    #[test]
    fn notifies_once_per_new_rule() {
        let mut p = Poller::new();
        let k = fake_runner();
        k.rules(&["n1"]);
        assert!(p.tick(&k, "en").unwrap().notify.is_empty()); // startup: rules already waiting are not announced
        k.rules(&["n1", "n2"]);
        assert_eq!(p.tick(&k, "en").unwrap().notify.len(), 1);
        assert_eq!(p.tick(&k, "en").unwrap().notify.len(), 0);
    }

    #[test]
    fn two_new_rules_make_one_notice_with_the_count() {
        let mut p = Poller::new();
        let k = fake_runner();
        p.tick(&k, "en").unwrap();
        k.rules(&["n1", "n2", "n3"]);
        let t = p.tick(&k, "en").unwrap();
        assert_eq!(t.notify, vec![Notice { title: "2 new rules wait for you".into(), body: "Open keepsake to review them.".into() }]);
        k.rules(&["n1", "n2", "n3", "n4"]);
        let t = p.tick(&k, "ar").unwrap();
        assert_eq!(t.notify, vec![Notice { title: "قاعدة جديدة تنتظرك".into(), body: "افتح keepsake لمراجعتها.".into() }]);
    }

    #[test]
    fn a_notice_never_carries_note_text() {
        let mut p = Poller::new();
        let k = fake_runner();
        p.tick(&k, "en").unwrap();
        k.rules(&["n1", "n2"]);
        let t = p.tick(&k, "en").unwrap();
        assert_eq!(t.notify[0], Notice { title: "A rule waits for you".into(), body: "Open keepsake to review it.".into() });
        for n in &t.notify {
            assert!(!n.title.contains("SECRET") && !n.body.contains("SECRET") && !n.title.contains("n2"));
        }
    }

    #[test]
    fn no_notification_when_setting_off() {
        let mut p = Poller::new();
        let k = fake_runner();
        *k.notifications.borrow_mut() = json!(false);
        p.tick(&k, "en").unwrap();
        k.rules(&["n1", "n2"]);
        assert!(p.tick(&k, "en").unwrap().notify.is_empty());
        assert_eq!(k.count_of("settings"), 1, "the setting is read when a new rule appears");
        // turned back on: n2 was already seen while off, so it is not announced late; a newer one is
        *k.notifications.borrow_mut() = json!(true);
        k.rules(&["n1", "n2", "n3"]);
        assert_eq!(p.tick(&k, "en").unwrap().notify.len(), 1);
    }

    #[test]
    fn no_notification_when_settings_cannot_be_read() {
        let mut p = Poller::new();
        let k = fake_runner();
        p.tick(&k, "en").unwrap();
        k.fail("settings");
        k.rules(&["n1", "n2"]);
        assert!(p.tick(&k, "en").unwrap().notify.is_empty());
    }

    #[test]
    fn settings_are_not_read_when_nothing_is_new() {
        let mut p = Poller::new();
        let k = fake_runner();
        p.tick(&k, "en").unwrap();
        k.rules(&[]);
        p.tick(&k, "en").unwrap();
        assert_eq!(k.count_of("settings"), 0);
    }

    #[test]
    fn rules_listed_only_when_count_changes() {
        let mut p = Poller::new();
        let k = fake_runner();
        p.tick(&k, "en").unwrap();
        p.tick(&k, "en").unwrap();
        assert_eq!(k.count_of("rules"), 1);
        assert_eq!(k.count_of("counts"), 2);
        *k.inbox.borrow_mut() = 3; // another count moved: still no rules list
        p.tick(&k, "en").unwrap();
        assert_eq!(k.count_of("rules"), 1);
    }

    #[test]
    fn no_rules_waiting_needs_no_list_and_the_first_one_is_announced() {
        let mut p = Poller::new();
        let k = fake_runner();
        k.rules(&[]);
        p.tick(&k, "en").unwrap();
        assert_eq!(k.count_of("rules"), 0);
        k.rules(&["n9"]);
        assert_eq!(p.tick(&k, "en").unwrap().notify.len(), 1);
    }

    #[test]
    fn a_swap_in_one_poll_is_the_accepted_missed_notice() {
        // R20: one rule approved and another arriving between two polls leave the count unchanged; the rules list is
        // not read, so no notice (the badge and the Rules view still show it). The next count change catches up.
        let mut p = Poller::new();
        let k = fake_runner();
        p.tick(&k, "en").unwrap();
        k.rules(&["n2"]);
        assert!(p.tick(&k, "en").unwrap().notify.is_empty());
        k.rules(&["n2", "n3"]);
        assert_eq!(p.tick(&k, "en").unwrap().notify.len(), 1, "n2 and n3 are new to the poller: one notice");
    }

    #[test]
    fn a_failed_first_list_does_not_announce_old_rules_later() {
        let mut p = Poller::new();
        let k = fake_runner();
        k.rules(&["n1", "n2"]);
        k.fail("rules"); // e.g. inside Claude Code: counts answer, rules do not
        assert!(p.tick(&k, "en").unwrap().notify.is_empty());
        k.heal();
        k.rules(&["n1", "n2", "n3"]);
        assert!(p.tick(&k, "en").unwrap().notify.is_empty(), "first list after start only learns what waits");
        k.rules(&["n1", "n2", "n3", "n4"]);
        assert_eq!(p.tick(&k, "en").unwrap().notify.len(), 1);
    }

    #[test]
    fn changed_is_true_on_first_poll_and_when_any_count_moves() {
        let mut p = Poller::new();
        let k = fake_runner();
        assert!(p.tick(&k, "en").unwrap().changed);
        assert!(!p.tick(&k, "en").unwrap().changed);
        *k.inbox.borrow_mut() = 1;
        let t = p.tick(&k, "en").unwrap();
        assert!(t.changed);
        assert_eq!(t.counts, Counts { rules: 1, changed: 4, inbox: 1, notes: 7, ledger: json!("ok"), policy: json!("everything") });
    }

    #[test]
    fn a_failed_counts_read_is_an_error_and_keeps_the_last_counts() {
        let mut p = Poller::new();
        let k = fake_runner();
        p.tick(&k, "en").unwrap();
        k.fail("counts");
        assert_eq!(p.tick(&k, "en").unwrap_err().code, "inside_claude_code");
        k.heal();
        assert!(!p.tick(&k, "en").unwrap().changed);
    }

    #[test]
    fn the_poll_interval_is_20_seconds() {
        assert_eq!(Poller::new().interval, Duration::from_secs(20));
    }

    #[test]
    fn lang_comes_from_keepsake_then_the_os() {
        assert_eq!(lang_of(&json!({"ui_language": "ar"}), Some("en-US")), "ar");
        assert_eq!(lang_of(&json!({"ui_language": "en"}), Some("ar-EG")), "en");
        assert_eq!(lang_of(&json!({"ui_language": null}), Some("ar-EG")), "ar");
        assert_eq!(lang_of(&json!({"ui_language": null}), Some("ar")), "ar");
        assert_eq!(lang_of(&json!({"ui_language": null}), Some("en-GB")), "en");
        assert_eq!(lang_of(&json!({"ui_language": "fr"}), Some("fr-FR")), "en");
        assert_eq!(lang_of(&Value::Null, Some("ar_SA")), "ar");
        assert_eq!(lang_of(&Value::Null, None), "en");
        assert_eq!(lang_of(&json!({"ui_language": null}), Some("arn-CL")), "en", "Mapudungun is not Arabic");
    }

    #[test]
    fn self_test_output_shape() {
        let k = fake_runner();
        let v = self_test(&k).unwrap();
        assert_eq!(v["contract"], 1);
        assert_eq!(v["keepsake"], "9.9.9");
        assert!(v["counts"].is_object());
        assert_eq!(v["counts"]["rules"], 1);
        assert_eq!(k.calls.borrow().clone(), vec!["version", "counts"]);
    }

    #[test]
    fn self_test_fails_on_another_contract() {
        let k = fake_runner();
        *k.contract.borrow_mut() = 2;
        assert_eq!(self_test(&k).unwrap_err().code, "contract");
        assert_eq!(k.count_of("counts"), 0);
    }

    #[test]
    fn self_test_fails_when_counts_fail() {
        let k = fake_runner();
        k.fail("counts");
        assert!(self_test(&k).is_err());
    }
}
