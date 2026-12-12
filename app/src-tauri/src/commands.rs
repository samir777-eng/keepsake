//! The app's own Tauri commands: the only way the web view reaches keepsake. `read` sends a READ command (never a
//! CHANGE: those go through Task 4's `act`, which owns confirmation) as `{"v":1,"args":..,"lang":..}` to
//! `mind app` on a blocking thread; `where_is_keepsake` tells Settings which keepsake answered, or where the app
//! looked. Errors reach the web view as `UiError {code, message, source}`: `source` is "keepsake" when keepsake
//! refused (its code and message, drawn by keepsake) and "app" when the app could not ask (so keepsake's
//! `bad_request` and the app's own stay apart).

use crate::gate::{self, Method};
use crate::keepsake::{self, Env, FindError, Keepsake, RunError};
use serde::Serialize;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

/// What the web view sees when a call fails.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct UiError {
    pub code: String,
    pub message: String,
    /// "keepsake" (keepsake answered ok:false) or "app" (the app could not ask or understand the answer).
    pub source: String,
}

impl UiError {
    pub fn app(code: &str, message: String) -> UiError {
        UiError { code: code.into(), message, source: "app".into() }
    }
}

impl From<RunError> for UiError {
    fn from(e: RunError) -> UiError {
        match e {
            RunError::Refused { code, message } => UiError { code, message, source: "keepsake".into() },
            e => UiError::app(e.code(), e.message()),
        }
    }
}

impl From<FindError> for UiError {
    fn from(e: FindError) -> UiError {
        UiError::app(e.code(), e.message())
    }
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|p| p.into_inner()) // a panic elsewhere must not wedge every later read
}

/// How long a failed search is remembered before the next call searches again: longer than the 20 s poll, so a
/// missing keepsake costs one search every other poll, short enough that installing keepsake shows up by itself.
pub const RETRY_AFTER: Duration = Duration::from_secs(30);

type FindFn = dyn Fn(&Env) -> Result<Keepsake, FindError> + Send + Sync;

#[derive(Default)]
struct Slot {
    found: Option<Keepsake>,
    failed: Option<(FindError, Instant)>,
}

/// Finds keepsake and keeps a keepsake that answered. A failed search is kept only for RETRY_AFTER, then searched
/// again; `reset` forgets everything (a run whose python or mind.py vanished, Settings' "Look again"). Cloned into
/// blocking threads; the slot's lock is held during a search so concurrent first reads wait for one search.
#[derive(Clone)]
pub struct Finder {
    env: Env,
    find: Arc<FindFn>,
    retry_after: Duration,
    slot: Arc<Mutex<Slot>>,
}

impl Finder {
    pub fn new(env: Env) -> Finder {
        Finder::with_find(env, RETRY_AFTER, keepsake::find)
    }

    fn with_find(
        env: Env,
        retry_after: Duration,
        find: impl Fn(&Env) -> Result<Keepsake, FindError> + Send + Sync + 'static,
    ) -> Finder {
        Finder { env, find: Arc::new(find), retry_after, slot: Arc::new(Mutex::new(Slot::default())) }
    }

    /// A finder that already holds `k` (tests; it would search again only after a reset, and then find `k`).
    #[cfg(test)]
    pub fn known(k: Keepsake) -> Finder {
        let again = k.clone();
        let f = Finder::with_find(Env::real(None), RETRY_AFTER, move |_| Ok(again.clone()));
        lock(&f.slot).found = Some(k);
        f
    }

    /// The keepsake: the one kept, else the remembered failure while it is fresh, else a new search. Blocking:
    /// call it off the main thread.
    pub fn get(&self) -> Result<Keepsake, FindError> {
        let mut slot = lock(&self.slot);
        if let Some(k) = &slot.found {
            return Ok(k.clone());
        }
        if let Some((e, at)) = &slot.failed {
            if at.elapsed() < self.retry_after {
                return Err(e.clone());
            }
        }
        match (self.find)(&self.env) {
            Ok(k) => {
                *slot = Slot { found: Some(k.clone()), failed: None };
                Ok(k)
            }
            Err(e) => {
                *slot = Slot { found: None, failed: Some((e.clone(), Instant::now())) };
                Err(e)
            }
        }
    }

    /// Forget the kept keepsake and any remembered failure: the next call searches.
    pub fn reset(&self) {
        *lock(&self.slot) = Slot::default();
    }
}

/// After a failed run: the keepsake the finder holds is gone (python could not start, or its python or mind.py
/// file is no longer there, e.g. the plugin moved to a new versioned folder after an update), so search again.
fn vanished(k: &Keepsake, e: &RunError) -> bool {
    matches!(e, RunError::Spawn(_)) || !k.python.is_file() || !k.mind.is_file()
}

/// Managed Tauri state. `lang` is the request language: "en" until the poll thread reads keepsake's settings at
/// start (R9, `load_lang`), then updated from every `settings-set` answer.
/// `changing` lets one change run at a time: a second change while one runs is refused with the app's `busy`
/// (`one_change`), never queued, so no Touch ID sheet or click runs minutes later.
pub struct AppState {
    pub finder: Finder,
    pub lang: Mutex<String>,
    pub changing: Arc<Mutex<()>>,
}

impl AppState {
    pub fn new(env: Env) -> AppState {
        AppState { finder: Finder::new(env), lang: Mutex::new("en".into()), changing: Arc::new(Mutex::new(())) }
    }
}

/// Only READ names pass; anything else is the app's `not_allowed` and nothing is spawned.
pub fn check_read(cmd: &str) -> Result<(), UiError> {
    if crate::READ.contains(&cmd) {
        Ok(())
    } else {
        Err(UiError::app("not_allowed", "the app may only read through this command".into()))
    }
}

/// `{"v":1,"args":args,"lang":lang}`; missing args are `{}`, any other non-object is the app's bad_request.
fn request(args: Value, lang: &str) -> Result<Value, UiError> {
    let args = match args {
        Value::Null => json!({}),
        Value::Object(_) => args,
        _ => return Err(UiError::app("bad_request", "args must be an object".into())),
    };
    Ok(json!({"v": crate::CONTRACT, "args": args, "lang": lang}))
}

/// The whole read path, blocking: check the name, build the request, find keepsake, run it.
pub fn read_blocking(finder: &Finder, cmd: &str, args: Value, lang: &str) -> Result<Value, UiError> {
    check_read(cmd)?;
    let req = request(args, lang)?;
    run_request(finder, cmd, &req)
}

/// Settings' "where is keepsake": the one that answered, or the places looked and why none did.
#[derive(Debug, Serialize)]
#[serde(untagged)]
pub enum WhereIs {
    Found { python: String, mind: String, version: String },
    Missing { looked: Vec<String>, code: String, message: String },
}

pub fn where_is(finder: &Finder) -> WhereIs {
    match finder.get() {
        Ok(k) => WhereIs::Found {
            python: k.python.to_string_lossy().into_owned(),
            mind: k.mind.to_string_lossy().into_owned(),
            version: k.version,
        },
        Err(e) => {
            let looked = match &e { FindError::NotFound(l) => l.clone(), _ => keepsake::places(&finder.env) };
            WhereIs::Missing { looked, code: e.code().into(), message: e.message() }
        }
    }
}

/// Settings' "Look again": forget the kept keepsake and any remembered failure, then search now.
pub fn look_again_blocking(finder: &Finder) -> WhereIs {
    finder.reset();
    where_is(finder)
}

/// The one-change-at-a-time lock, without waiting: a change already running makes this one the app's `busy`.
pub fn one_change(m: &Mutex<()>) -> Result<MutexGuard<'_, ()>, UiError> {
    match m.try_lock() {
        Ok(g) => Ok(g),
        Err(std::sync::TryLockError::Poisoned(p)) => Ok(p.into_inner()),
        Err(std::sync::TryLockError::WouldBlock) => {
            Err(UiError::app("busy", "another change is still running; nothing changed".into()))
        }
    }
}

/// Only CHANGE names pass (`not_allowed`); args must be an object or missing (`bad_request`) and may not carry a key
/// named `confirmed` anywhere (`bad_request`): the web view never chooses how a change is confirmed.
pub fn check_act(cmd: &str, args: &Value) -> Result<(), UiError> {
    if !crate::CHANGE.contains(&cmd) {
        return Err(UiError::app("not_allowed", "the app may only change through this command".into()));
    }
    if !matches!(args, Value::Null | Value::Object(_)) {
        return Err(UiError::app("bad_request", "args must be an object".into()));
    }
    if has_key(args, "confirmed") {
        return Err(UiError::app("bad_request", "the app decides how a change is confirmed".into()));
    }
    if cmd == "inbox-keep" && args.get("digest").is_some() {
        return Err(UiError::app("bad_request", "the digest comes from keepsake's preview, not the window".into()));
    }
    if cmd == "settings-set" {
        check_what_waits(args)?;
    }
    Ok(())
}

/// What waits goes alone in its call, with the policy the window showed (Plan 1 Task 10-11): `approval_wait_for` and
/// `expect_wait_for` together and nothing else, each a non-empty list of keepsake's note types.
fn check_what_waits(args: &Value) -> Result<(), UiError> {
    let Value::Object(m) = args else { return Ok(()) };
    let (a, e) = (m.get("approval_wait_for"), m.get("expect_wait_for"));
    if a.is_none() && e.is_none() {
        return Ok(());
    }
    let types = |v: Option<&Value>| {
        v.and_then(Value::as_array).is_some_and(|l| {
            !l.is_empty() && l.iter().all(|t| t.as_str().is_some_and(|t| gate::NOTE_TYPES.contains(&t)))
        })
    };
    if m.len() != 2 || !types(a) || !types(e) {
        return Err(UiError::app(
            "bad_request",
            "what waits goes alone, with the setting the window showed (lists of note types)".into(),
        ));
    }
    Ok(())
}

fn has_key(v: &Value, key: &str) -> bool {
    match v {
        Value::Object(m) => m.iter().any(|(k, v)| k == key || has_key(v, key)),
        Value::Array(a) => a.iter().any(|v| has_key(v, key)),
        _ => false,
    }
}

/// One `mind app` call for a checked request: find keepsake, run it, search again when keepsake vanished.
fn run_request(finder: &Finder, cmd: &str, req: &Value) -> Result<Value, UiError> {
    let k = finder.get()?;
    keepsake::run(&k, cmd, req, keepsake::timeout_for(cmd, req)).map_err(|e| {
        if vanished(&k, &e) {
            finder.reset();
        }
        UiError::from(e)
    })
}

/// The real `gate::Runner`: one `mind app` call through the finder, in the app's language.
pub struct KeepsakeRunner<'a> {
    pub finder: &'a Finder,
    pub lang: &'a str,
}

impl gate::Runner for KeepsakeRunner<'_> {
    fn call(&self, cmd: &str, args: &Value, method: Option<Method>) -> Result<Value, UiError> {
        let mut req = request(args.clone(), self.lang)?;
        if let Some(m) = method {
            req["confirmed"] = json!({"method": m.as_str()});
        }
        run_request(self.finder, cmd, &req)
    }
}

/// The whole change path, blocking: check the request, then `gate::run_change` with the real runner.
pub fn act_blocking(finder: &Finder, g: &dyn gate::StrongGate, cmd: &str, args: Value, lang: &str) -> Result<gate::ActResult, UiError> {
    check_act(cmd, &args)?;
    let args = if args.is_null() { json!({}) } else { args };
    gate::run_change(&KeepsakeRunner { finder, lang }, g, cmd, args, &gate::UiText::new(lang))
}

/// A blocking task that panicked or was cancelled: the detail (panic text, paths) goes to the local log only.
fn blocking_failed(e: impl std::fmt::Display) -> UiError {
    eprintln!("keepsake app: a request did not finish: {e}");
    UiError::app("spawn", "the app could not finish the request".into())
}

/// The app's language now ("en" or "ar").
pub fn lang(app: &tauri::AppHandle) -> String {
    use tauri::Manager;
    lock(&app.state::<AppState>().lang).clone()
}

/// At start (R9): keepsake's `settings.ui_language`, else the OS language. Blocking (one `mind app` call). Inside
/// Claude Code `settings` is refused, so the OS language is used.
pub fn load_lang(app: &tauri::AppHandle) {
    use tauri::Manager;
    let state = app.state::<AppState>();
    let settings = read_blocking(&state.finder, "settings", json!({}), "en").unwrap_or(Value::Null);
    *lock(&state.lang) = crate::tray::lang_of(&settings, sys_locale::get_locale().as_deref());
}

/// After a change: a `settings-set` answer is keepsake's settings, so the language follows it (R9).
pub fn lang_after(cmd: &str, result: &gate::ActResult) -> Option<String> {
    match (cmd, result) {
        ("settings-set", gate::ActResult::Done(settings)) => {
            Some(crate::tray::lang_of(settings, sys_locale::get_locale().as_deref()))
        }
        _ => None,
    }
}

/// Web view → keepsake, read only. Runs on a blocking thread: discovery and `mind app` both wait on a child.
#[tauri::command]
pub async fn read(state: tauri::State<'_, AppState>, cmd: String, args: Value) -> Result<Value, UiError> {
    let finder = state.finder.clone();
    let lang = lock(&state.lang).clone();
    tauri::async_runtime::spawn_blocking(move || read_blocking(&finder, &cmd, args, &lang))
        .await
        .map_err(blocking_failed)?
}

/// Web view → keepsake, one change. The web view names the change and its args; Rust alone decides how the person
/// confirms it (gate.rs) and which `confirmed.method` keepsake sees. Runs on a blocking thread: the gate and
/// `mind app` both wait.
#[tauri::command]
pub async fn act(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, AppState>,
    cmd: String,
    args: Value,
) -> Result<gate::ActResult, UiError> {
    use tauri::Manager;
    let finder = state.finder.clone();
    let lang = lock(&state.lang).clone();
    let changing = state.changing.clone();
    let name = cmd.clone();
    let poke_from = window.app_handle().clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        let _one = one_change(&changing)?;
        check_act(&cmd, &args)?; // before any gate is built (the e2e gate looks keepsake up)
        let g = gate::for_app(window, &finder);
        act_blocking(&finder, &*g, &cmd, args, &lang)
    })
    .await
    .map_err(blocking_failed)
    .and_then(|r| r);
    if let Ok(r) = &result {
        if let Some(l) = lang_after(&name, r) {
            *lock(&state.lang) = l;
        }
    }
    // Counts, badge and tooltip (its language too) follow every change at once, also one that failed part way.
    if let Some(p) = poke_from.try_state::<crate::tray::Poke>() {
        p.poke();
    }
    result
}

/// Whether the app starts at login (Settings). Kept by the OS (LaunchAgent / registry / autostart entry).
#[tauri::command]
pub fn start_at_login(app: tauri::AppHandle) -> Result<bool, UiError> {
    use tauri_plugin_autostart::ManagerExt;
    app.autolaunch().is_enabled().map_err(autostart_failed)
}

/// Settings' start-at-login toggle: changes at once, no confirm (R14). Answers the state after the change.
#[tauri::command]
pub fn set_start_at_login(app: tauri::AppHandle, on: bool) -> Result<bool, UiError> {
    use tauri_plugin_autostart::ManagerExt;
    let a = app.autolaunch();
    if on { a.enable() } else { a.disable() }.map_err(autostart_failed)?;
    a.is_enabled().map_err(autostart_failed)
}

fn autostart_failed(e: impl std::fmt::Display) -> UiError {
    eprintln!("keepsake app: start at login: {e}");
    UiError::app("autostart", "the app could not change starting at login".into())
}

/// Settings' "Look again": search for keepsake now, even inside the back-off after a failed search.
#[tauri::command]
pub async fn look_again(state: tauri::State<'_, AppState>) -> Result<WhereIs, UiError> {
    let finder = state.finder.clone();
    tauri::async_runtime::spawn_blocking(move || look_again_blocking(&finder)).await.map_err(blocking_failed)
}

/// Which keepsake the app uses, or where it looked (Settings and the "Install keepsake" empty state).
#[tauri::command]
pub async fn where_is_keepsake(state: tauri::State<'_, AppState>) -> Result<WhereIs, UiError> {
    let finder = state.finder.clone();
    tauri::async_runtime::spawn_blocking(move || where_is(&finder)).await.map_err(blocking_failed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::keepsake::{FindError, Keepsake};
    use serde_json::json;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering::SeqCst};

    /// python3 on PATH (CI has it), never the Windows Store alias.
    fn python() -> PathBuf {
        let path = std::env::var_os("PATH").expect("PATH");
        let name = if cfg!(windows) { "python.exe" } else { "python3" };
        std::env::split_paths(&path)
            .map(|d| d.join(name))
            .find(|p| p.is_file() && !p.to_string_lossy().contains("WindowsApps"))
            .expect("python3 on PATH")
    }

    /// A Keepsake that is app/tests/fixtures/fake_mind.py in `mode`; the folder goes away on drop.
    struct Fake {
        k: Keepsake,
        dir: PathBuf,
    }

    impl Drop for Fake {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.dir);
        }
    }

    fn fake(mode: &str) -> Fake {
        static N: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
        let n = N.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        let dir = std::env::temp_dir().join(format!("keepsake-app-cmd-{}-{n}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let target = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/fake_mind.py");
        let stub = format!(
            "import os, runpy\nos.environ['FAKE_MIND_MODE'] = {mode:?}\nrunpy.run_path({:?}, run_name='__main__')\n",
            target.to_string_lossy()
        );
        let mind = dir.join("mind.py");
        std::fs::write(&mind, stub).unwrap();
        Fake { k: Keepsake { python: python(), mind, version: "0.0.0-fake".into() }, dir }
    }

    /// The fake in its strict e2e mode: FAKE_MIND_LOG is `<dir>/log.jsonl`, fixtures from app/tests/e2e/fixtures.
    fn fake_logged() -> Fake {
        let f = fake("ok");
        let e2e = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/e2e/fixtures");
        let target = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/fake_mind.py");
        let stub = format!(
            "import os, runpy\nos.environ['FAKE_MIND_LOG'] = {:?}\nos.environ['FAKE_MIND_FIXTURES'] = {:?}\nrunpy.run_path({:?}, run_name='__main__')\n",
            f.dir.join("log.jsonl").to_string_lossy(),
            e2e.to_string_lossy(),
            target.to_string_lossy()
        );
        std::fs::write(&f.k.mind, stub).unwrap();
        f
    }

    fn not_found() -> FindError {
        FindError::NotFound(vec!["/nowhere/mind.py".into(), "/nowhere/python3".into()])
    }

    /// A finder whose search answers `answer(n)` for the n-th search (from 0), counted in the returned counter.
    fn counting(
        retry_after: Duration,
        answer: impl Fn(usize) -> Result<Keepsake, FindError> + Send + Sync + 'static,
    ) -> (Finder, Arc<AtomicUsize>) {
        let n = Arc::new(AtomicUsize::new(0));
        let seen = n.clone();
        let f = Finder::with_find(Env::real(None), retry_after, move |_| answer(seen.fetch_add(1, SeqCst)));
        (f, n)
    }

    fn missing() -> Finder {
        counting(RETRY_AFTER, |_| Err(not_found())).0
    }

    fn gone() -> Keepsake {
        Keepsake { python: "/nowhere/python3".into(), mind: "/nowhere/mind.py".into(), version: "0.0.0-fake".into() }
    }

    #[test]
    fn read_refuses_change_names() {
        assert!(check_read("approve").is_err());
        assert!(check_read("rules").is_ok());
        for c in crate::CHANGE {
            let e = check_read(c).unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("not_allowed", "app"));
        }
        for c in crate::READ {
            assert!(check_read(c).is_ok(), "{c}");
        }
        assert!(check_read("").is_err());
        assert!(check_read("RULES").is_err());
    }

    #[test]
    fn read_sends_v1_args_and_lang() {
        let f = fake("echo_req");
        let finder = Finder::known(f.k.clone());
        let data = read_blocking(&finder, "search", json!({"q": "ledger"}), "ar").unwrap();
        assert_eq!(data, json!({"cmd": "search", "req": {"v": 1, "args": {"q": "ledger"}, "lang": "ar"}}));
    }

    #[test]
    fn null_args_become_an_empty_object() {
        let f = fake("echo_req");
        let finder = Finder::known(f.k.clone());
        let data = read_blocking(&finder, "rules", Value::Null, "en").unwrap();
        assert_eq!(data["req"], json!({"v": 1, "args": {}, "lang": "en"}));
    }

    #[test]
    fn a_change_name_never_reaches_keepsake() {
        let f = fake("echo_req");
        let finder = Finder::known(f.k.clone());
        let e = read_blocking(&finder, "approve", json!({}), "en").unwrap_err();
        assert_eq!(e, UiError::app("not_allowed", e.message.clone()));
    }

    #[test]
    fn non_object_args_are_the_apps_bad_request() {
        // checked before discovery: a missing keepsake would answer not_found_keepsake
        for args in [json!([1]), json!("x"), json!(3), json!(true)] {
            let e = read_blocking(&missing(), "rules", args, "en").unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("bad_request", "app"));
        }
    }

    #[test]
    fn keepsake_refusals_keep_code_and_message_from_keepsake() {
        for code in ["bad_request", "inside_claude_code", "unknown_command"] {
            let f = fake(&format!("refuse_{code}"));
            let e = read_blocking(&Finder::known(f.k.clone()), "rules", json!({}), "en").unwrap_err();
            assert_eq!(e, UiError { code: code.into(), message: "the fake refuses on purpose".into(), source: "keepsake".into() });
        }
    }

    #[test]
    fn bad_output_is_the_apps_and_carries_no_stderr() {
        let f = fake("junk");
        let e = read_blocking(&Finder::known(f.k.clone()), "rules", json!({}), "en").unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("bad_output", "app"));
        assert!(!e.message.contains("STDERR-SECRET"));
    }

    #[test]
    fn missing_keepsake_gives_not_found_keepsake() {
        let e = read_blocking(&missing(), "rules", json!({}), "en").unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("not_found_keepsake", "app"));
        assert!(e.message.contains("/nowhere/mind.py"));
    }

    #[test]
    fn where_is_reports_the_found_keepsake() {
        let f = fake("ok");
        let w = serde_json::to_value(where_is(&Finder::known(f.k.clone()))).unwrap();
        assert_eq!(
            w,
            json!({"python": f.k.python.to_string_lossy(), "mind": f.k.mind.to_string_lossy(), "version": "0.0.0-fake"})
        );
    }

    #[test]
    fn where_is_lists_the_places_looked_when_missing() {
        let w = serde_json::to_value(where_is(&missing())).unwrap();
        assert_eq!(w["looked"], json!(["/nowhere/mind.py", "/nowhere/python3"]));
        assert_eq!(w["code"], "not_found_keepsake");
        assert!(w.get("python").is_none());
    }

    #[test]
    fn a_found_keepsake_is_kept_and_searched_once() {
        let f = fake("ok");
        let k = f.k.clone();
        let (finder, n) = counting(Duration::ZERO, move |_| Ok(k.clone()));
        assert_eq!(finder.get().unwrap(), f.k);
        assert_eq!(finder.get().unwrap(), f.k);
        assert_eq!(n.load(SeqCst), 1);
    }

    #[test]
    fn a_failed_search_is_remembered_only_for_the_back_off() {
        let (finder, n) = counting(RETRY_AFTER, |_| Err(not_found()));
        assert!(finder.get().is_err());
        assert!(finder.get().is_err());
        assert_eq!(n.load(SeqCst), 1, "a poll inside the back-off does not search again");
        let (finder, n) = counting(Duration::ZERO, |_| Err(not_found()));
        assert!(finder.get().is_err());
        assert!(finder.get().is_err());
        assert_eq!(n.load(SeqCst), 2, "after the back-off the next call searches again");
    }

    #[test]
    fn keepsake_installed_later_is_found_without_a_restart() {
        let f = fake("echo_req");
        let k = f.k.clone();
        let (finder, n) = counting(Duration::ZERO, move |i| if i == 0 { Err(not_found()) } else { Ok(k.clone()) });
        let e = read_blocking(&finder, "rules", json!({}), "en").unwrap_err();
        assert_eq!(e.code, "not_found_keepsake");
        assert!(read_blocking(&finder, "rules", json!({}), "en").is_ok());
        assert_eq!(n.load(SeqCst), 2);
    }

    #[test]
    fn look_again_forgets_a_remembered_failure_and_searches_now() {
        let (finder, n) = counting(RETRY_AFTER, |i| if i == 0 { Err(not_found()) } else { Ok(gone()) });
        assert!(matches!(where_is(&finder), WhereIs::Missing { .. }));
        // inside the back-off a plain where_is would answer the remembered failure; Look again searches at once
        assert!(matches!(where_is(&finder), WhereIs::Missing { .. }));
        assert_eq!(n.load(SeqCst), 1);
        assert!(matches!(look_again_blocking(&finder), WhereIs::Found { .. }));
        assert_eq!(n.load(SeqCst), 2);
    }

    #[test]
    fn a_second_change_while_one_runs_is_busy_not_queued() {
        let m = Mutex::new(());
        let first = one_change(&m).expect("the first change runs");
        let second = one_change(&m).expect_err("the second change is refused at once");
        assert_eq!(second, UiError::app("busy", second.message.clone()));
        assert!(!second.message.is_empty());
        drop(first);
        assert!(one_change(&m).is_ok(), "free again once the first change ends");
    }

    #[test]
    fn reset_forgets_both_answers() {
        let (finder, n) = counting(RETRY_AFTER, |_| Err(not_found()));
        assert!(finder.get().is_err());
        finder.reset();
        assert!(finder.get().is_err());
        assert_eq!(n.load(SeqCst), 2, "reset skips the back-off");
        let f = fake("ok");
        let k = f.k.clone();
        let (finder, n) = counting(RETRY_AFTER, move |_| Ok(k.clone()));
        finder.get().unwrap();
        finder.reset();
        finder.get().unwrap();
        assert_eq!(n.load(SeqCst), 2, "reset drops a kept keepsake");
    }

    #[test]
    fn a_vanished_python_makes_the_next_read_search_again() {
        let f = fake("echo_req");
        let k = f.k.clone();
        let (finder, n) = counting(RETRY_AFTER, move |i| if i == 0 { Ok(gone()) } else { Ok(k.clone()) });
        let e = read_blocking(&finder, "rules", json!({}), "en").unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("spawn", "app"));
        assert!(read_blocking(&finder, "rules", json!({}), "en").is_ok(), "the moved keepsake is found again");
        assert_eq!(n.load(SeqCst), 2);
    }

    #[test]
    fn a_vanished_mind_py_makes_the_next_read_search_again() {
        // python starts but cannot open mind.py (the plugin moved to a new versioned folder): BadOutput, then search
        let f = fake("echo_req");
        let moved = Keepsake { mind: f.dir.join("old-version").join("mind.py"), ..f.k.clone() };
        let k = f.k.clone();
        let (finder, n) = counting(RETRY_AFTER, move |i| if i == 0 { Ok(moved.clone()) } else { Ok(k.clone()) });
        let e = read_blocking(&finder, "rules", json!({}), "en").unwrap_err();
        assert_eq!(e.code, "bad_output");
        assert!(read_blocking(&finder, "rules", json!({}), "en").is_ok());
        assert_eq!(n.load(SeqCst), 2);
    }

    #[test]
    fn a_refusal_keeps_the_keepsake() {
        let f = fake("refuse_inside_claude_code");
        let k = f.k.clone();
        let (finder, n) = counting(RETRY_AFTER, move |_| Ok(k.clone()));
        assert!(read_blocking(&finder, "rules", json!({}), "en").is_err());
        assert!(read_blocking(&finder, "rules", json!({}), "en").is_err());
        assert_eq!(n.load(SeqCst), 1);
    }

    #[test]
    fn a_first_read_racing_the_warm_up_searches_once() {
        let f = fake("ok");
        let k = f.k.clone();
        let (finder, n) = counting(RETRY_AFTER, move |_| {
            std::thread::sleep(Duration::from_millis(150)); // a slow search: the second caller arrives during it
            Ok(k.clone())
        });
        let warm = finder.clone();
        let read = finder.clone();
        let a = std::thread::spawn(move || warm.get());
        let b = std::thread::spawn(move || read.get());
        assert_eq!(a.join().unwrap().unwrap(), f.k);
        assert_eq!(b.join().unwrap().unwrap(), f.k);
        assert_eq!(n.load(SeqCst), 1);
    }

    #[test]
    fn a_failed_blocking_task_shows_a_fixed_message() {
        let e = blocking_failed("panicked at /home/someone/secret/path.rs: note text");
        assert_eq!(e, UiError::app("spawn", "the app could not finish the request".into()));
    }


    #[test]
    fn web_cannot_choose_method() {
        // Review Focus 1: a `confirmed` key anywhere in the web view's args is refused before anything runs
        let e = check_act("approve", &json!({"items": [], "confirmed": {"method": "in_app"}})).unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("bad_request", "app"));
        for args in [
            json!({"confirmed": "biometric"}),
            json!({"items": [{"id": "a", "sha": "s", "confirmed": {"method": "in_app"}}]}),
            json!({"edits": {"c1": "x"}, "deep": [[{"confirmed": null}]]}),
        ] {
            assert_eq!(check_act("inbox-keep", &args).unwrap_err().code, "bad_request", "{args}");
        }
        // the word in a value is note text, not a key: allowed
        assert!(check_act("edit", &json!({"id": "a", "sha": "s", "text": "confirmed: yes"})).is_ok());
    }

    #[test]
    fn web_cannot_send_a_digest() {
        // Plan 1 Task 11: the keep digest comes from keepsake's preview, through Rust, never from the web view
        for args in [json!({"ids": ["1"], "digest": "f"}), json!({"ids": ["1"], "edits": {"1": "x"}, "digest": null})] {
            let e = check_act("inbox-keep", &args).unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("bad_request", "app"), "{args}");
        }
        assert!(check_act("inbox-keep", &json!({"ids": ["1"], "edits": {"1": "the digest is in the text"}})).is_ok());
    }

    #[test]
    fn what_waits_goes_alone_with_the_setting_shown() {
        let ok = json!({"approval_wait_for": ["feedback", "user"], "expect_wait_for": ["feedback", "user", "project"]});
        assert!(check_act("settings-set", &ok).is_ok());
        assert!(check_act("settings-set", &json!({"ui_language": "ar"})).is_ok());
        for args in [
            json!({"approval_wait_for": ["feedback", "user"]}),                                       // no expect
            json!({"expect_wait_for": ["feedback", "user"]}),                                         // expect alone
            json!({"approval_wait_for": ["feedback", "user"], "expect_wait_for": ["feedback", "user"], "ui_language": "ar"}),
            json!({"approval_wait_for": "rules", "expect_wait_for": ["feedback", "user"]}),           // not a list
            json!({"approval_wait_for": ["feedback", "user"], "expect_wait_for": null}),
            json!({"approval_wait_for": ["feedback", "user", "x"], "expect_wait_for": ["feedback", "user"]}), // unknown type
            json!({"approval_wait_for": ["feedback", "user"], "expect_wait_for": ["feedback", 3]}),
            json!({"approval_wait_for": [], "expect_wait_for": ["feedback", "user"]}),
        ] {
            let e = check_act("settings-set", &args).unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("bad_request", "app"), "{args}");
        }
    }

    #[test]
    fn a_keep_through_act_blocking_carries_the_fakes_digest_and_the_fake_accepts_it() {
        // the e2e fake speaks Task 11's contract: it refuses an inbox-keep whose digest is not its preview's
        let f = fake_logged();
        let finder = Finder::known(f.k.clone());
        let g = crate::gate::FakeGate::for_version(Some("0.0.0-fake"));
        let got = act_blocking(&finder, &g, "inbox-keep", json!({"ids": ["101"], "edits": {"101": "Short replies"}}), "en").unwrap();
        assert!(matches!(got, gate::ActResult::Done(_)));
        let log = std::fs::read_to_string(f.dir.join("log.jsonl")).unwrap();
        let reqs: Vec<Value> = log.lines().map(|l| serde_json::from_str(l).unwrap()).collect();
        let cmds: Vec<&str> = reqs.iter().map(|r| r["cmd"].as_str().unwrap()).collect();
        assert_eq!(cmds, vec!["preview", "inbox-keep"]);
        assert_eq!(reqs[0]["args"], json!({"ids": ["101"], "edits": {"101": "Short replies"}, "action": "keep"}));
        let digest = reqs[1]["args"]["digest"].as_str().unwrap();
        assert_eq!(digest.len(), 64);
        assert_eq!(reqs[1]["args"], json!({"ids": ["101"], "edits": {"101": "Short replies"}, "digest": digest}));
        assert_eq!(reqs[1]["confirmed"], json!({"method": "biometric"}));
    }

    #[test]
    fn what_waits_through_act_blocking_against_the_fake() {
        // the e2e settings show everything waiting: making only rules wait is a loosening (strong), a stale
        // expect_wait_for is keepsake's policy_changed
        let f = fake_logged();
        let finder = Finder::known(f.k.clone());
        let g = crate::gate::FakeGate::for_version(Some("0.0.0-fake"));
        let all = ["feedback", "project", "reference", "user"];
        let got = act_blocking(&finder, &g, "settings-set", json!({"approval_wait_for": ["feedback", "user"], "expect_wait_for": all}), "en");
        assert!(matches!(got.unwrap(), gate::ActResult::Done(_)));
        let e = act_blocking(&finder, &g, "settings-set", json!({"approval_wait_for": ["feedback", "user"], "expect_wait_for": ["feedback", "user"]}), "en")
            .unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("policy_changed", "keepsake"));
        let log = std::fs::read_to_string(f.dir.join("log.jsonl")).unwrap();
        let methods: Vec<Value> = log.lines().map(|l| serde_json::from_str::<Value>(l).unwrap()["confirmed"].clone()).collect();
        assert_eq!(methods, vec![json!({"method": "biometric"}), json!({"method": "in_app"})]);
    }

    #[test]
    fn reads_at_once_leave_one_whole_line_each_in_the_fakes_log() {
        // The app reads counts, rules and inbox at the same time. On Windows an append is a seek to the end and a
        // write, so two fakes appending together overwrote each other's lines (a blank line was left, and every
        // later request failed on it: the first WebDriver smoke on Windows). The fake now appends under a lock.
        let f = fake_logged();
        let finder = Finder::known(f.k.clone());
        let cmds = ["counts", "rules", "inbox", "counts", "rules", "inbox", "counts", "rules", "inbox", "counts"];
        std::thread::scope(|s| {
            for c in cmds {
                let finder = &finder;
                s.spawn(move || read_blocking(finder, c, Value::Null, "en").unwrap());
            }
        });
        let log = std::fs::read_to_string(f.dir.join("log.jsonl")).unwrap();
        assert!(!log.contains('\r'), "lines end in \\n only");
        let mut got: Vec<String> = log
            .lines()
            .map(|l| serde_json::from_str::<Value>(l).unwrap()["cmd"].as_str().unwrap().to_string())
            .collect();
        got.sort();
        let mut want: Vec<String> = cmds.iter().map(|c| c.to_string()).collect();
        want.sort();
        assert_eq!(got, want);
        assert!(!f.dir.join("log.jsonl.lock").exists());
    }

    #[test]
    fn act_takes_only_change_names_and_object_args() {
        for c in crate::CHANGE {
            assert!(check_act(c, &json!({})).is_ok(), "{c}");
            assert!(check_act(c, &Value::Null).is_ok(), "{c}");
        }
        for c in crate::READ.iter().chain(["", "APPROVE", "approve "].iter()) {
            let e = check_act(c, &json!({})).unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("not_allowed", "app"), "{c}");
        }
        for args in [json!([1]), json!("x"), json!(3), json!(true)] {
            assert_eq!(check_act("approve", &args).unwrap_err().code, "bad_request");
        }
    }

    #[test]
    fn the_runner_sends_the_method_rust_chose() {
        let f = fake("echo_req");
        let finder = Finder::known(f.k.clone());
        let r = KeepsakeRunner { finder: &finder, lang: "ar" };
        let data = gate::Runner::call(&r, "approve", &json!({"items": [1]}), Some(Method::Biometric)).unwrap();
        assert_eq!(
            data,
            json!({"cmd": "approve", "req": {"v": 1, "args": {"items": [1]}, "lang": "ar", "confirmed": {"method": "biometric"}}})
        );
        let data = gate::Runner::call(&r, "preview", &json!({"action": "approve"}), None).unwrap();
        assert_eq!(data["req"], json!({"v": 1, "args": {"action": "approve"}, "lang": "ar"}), "a preview carries no confirmed");
    }

    #[test]
    fn the_runner_reports_keepsakes_refusal_and_searches_again_when_keepsake_vanished() {
        let f = fake("refuse_gate_required");
        let r = KeepsakeRunner { finder: &Finder::known(f.k.clone()), lang: "en" };
        let e = gate::Runner::call(&r, "edit", &json!({}), Some(Method::InApp)).unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("gate_required", "keepsake"));
        let f = fake("echo_req");
        let k = f.k.clone();
        let (finder, n) = counting(RETRY_AFTER, move |i| if i == 0 { Ok(gone()) } else { Ok(k.clone()) });
        let r = KeepsakeRunner { finder: &finder, lang: "en" };
        assert_eq!(gate::Runner::call(&r, "delete", &json!({}), Some(Method::InApp)).unwrap_err().code, "spawn");
        assert!(gate::Runner::call(&r, "delete", &json!({}), Some(Method::InApp)).is_ok());
        assert_eq!(n.load(SeqCst), 2);
    }

    #[test]
    fn act_blocking_checks_before_finding_keepsake() {
        // a refused request never searches for keepsake and never reaches the gate
        let (finder, n) = counting(RETRY_AFTER, |_| Err(not_found()));
        let g = gate::tests_support::NeverGate;
        let e = act_blocking(&finder, &g, "approve", json!({"confirmed": {"method": "in_app"}}), "en").unwrap_err();
        assert_eq!(e.code, "bad_request");
        let e = act_blocking(&finder, &g, "rules", json!({}), "en").unwrap_err();
        assert_eq!(e.code, "not_allowed");
        assert_eq!(n.load(SeqCst), 0);
    }

    #[test]
    fn a_strong_change_through_act_blocking_reaches_keepsake_with_the_gates_method() {
        let f = fake("echo_req");
        let finder = Finder::known(f.k.clone());
        let g = gate::tests_support::NeverGate;
        // echo_req answers preview with {cmd, req}: no reason -> bad_output, and the gate was never asked
        let e = act_blocking(&finder, &g, "approve", json!({"items": []}), "en").unwrap_err();
        assert_eq!(e.code, "bad_output");
        let got = act_blocking(&finder, &g, "delete", json!({"id": "a", "sha": "s"}), "en").unwrap();
        let v = serde_json::to_value(got).unwrap();
        assert_eq!(v["done"]["req"]["confirmed"], json!({"method": "in_app"}));
    }

    #[test]
    fn a_settings_answer_sets_the_language_and_nothing_else_does() {
        let ar = gate::ActResult::Done(json!({"ui_language": "ar", "app_notifications": true}));
        let en = gate::ActResult::Done(json!({"ui_language": "en", "app_notifications": false}));
        assert_eq!(lang_after("settings-set", &ar), Some("ar".into()));
        assert_eq!(lang_after("settings-set", &en), Some("en".into()));
        assert_eq!(lang_after("settings-set", &gate::ActResult::Cancelled), None);
        assert_eq!(lang_after("reject", &ar), None);
    }

    #[test]
    fn ui_error_serialises_code_message_source() {
        let v = serde_json::to_value(UiError::app("timeout", "keepsake did not answer in time".into())).unwrap();
        assert_eq!(v, json!({"code": "timeout", "message": "keepsake did not answer in time", "source": "app"}));
    }
}
