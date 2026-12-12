//! Confirmations owned by Rust. The web view sends a change's name and arguments; Rust alone decides how the person
//! confirms it and which `confirmed.method` keepsake sees (mapp.py's gate table):
//! - approve and inbox-keep (ALWAYS_STRONG): keepsake's `preview` of the same arguments, then the strong gate (Touch ID,
//!   Windows Hello, the polkit password) with keepsake's own `preview.reason`; if the gate is unavailable, keepsake's
//!   own dialog (`keepsake_dialog`); a cancel calls nothing else.
//!   inbox-keep sends back `preview.digest` unchanged (keepsake's digest of the suggestions as they will be saved;
//!   Rust never computes or alters it, and the web view may not send one: commands.rs check_act).
//! - settings-set that changes what waits (`approval_wait_for`, alone with `expect_wait_for` = the policy the window
//!   showed): when a type the person saw waiting would stop waiting (a loosening, a swap too) it goes straight to the
//!   strong gate, with Rust's reason naming those types; otherwise `in_app`. keepsake compares `expect_wait_for` under
//!   its lock (`policy_changed`) and re-checks the gate (`gate_required`, retried once as below).
//! - edit: `preview {action: "edit"}` says whether this edit is a rule edit (`strong`); a rule edit goes through the
//!   strong gate like approve, any other edit is sent `in_app` (R8).
//! - everything else: `in_app` at once. The card-styled "Are you sure?" is drawn by the web view before it calls `act`
//!   (owner decision Q2); Rust shows no native confirm (R7).
//! - an `in_app` edit or settings-set that keepsake answers `gate_required` (it tightened to STRONG at run time) is
//!   retried once through the strong gate.
//!
//! `keepsake_dialog` is only ever sent for a change keepsake gates as STRONG (R12): reject with keepsake's dialog
//! takes one note, so ANY-gate commands always go `in_app`.

use crate::commands::UiError;
use serde::{Serialize, Serializer};
use serde_json::{Map, Value};

#[cfg_attr(not(target_os = "linux"), allow(dead_code))] // parsing and exit codes are tested on every system
mod linux;
#[cfg(target_os = "macos")]
mod macos;
#[cfg(windows)]
mod windows;
#[cfg(any(test, feature = "e2e"))]
mod fake;
#[cfg(any(test, feature = "e2e"))]
pub use fake::FakeGate;

/// The polkit action the Linux gate asks about (app/src-tauri/polkit/io.github.keepsake.app.policy).
pub const POLKIT_ACTION: &str = "io.github.keepsake.app.approve";

/// How a change was confirmed: keepsake's `confirmed.method` (mapp.STRONG plus `in_app`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Method {
    Biometric,
    Password,
    KeepsakeDialog,
    InApp,
}

impl Method {
    pub fn as_str(self) -> &'static str {
        match self {
            Method::Biometric => "biometric",
            Method::Password => "password",
            Method::KeepsakeDialog => "keepsake_dialog",
            Method::InApp => "in_app",
        }
    }
}

/// What the strong gate answered.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    /// The person confirmed with this method (Biometric or Password).
    Passed(Method),
    /// The person said no, or failed the check: nothing is called.
    Cancelled,
    /// This computer has no strong gate: keepsake's own dialog asks instead.
    Unavailable,
}

/// The operating system's strong confirmation. Blocking: call it off the main thread. The real one holds the
/// window it asks in front of; tests use a fake that records the reasons.
pub trait StrongGate: Send + Sync {
    fn verify(&self, reason: &str) -> Outcome;
}

/// One `mind app` call: `method` None sends no `confirmed` (preview), Some sends `confirmed.method`.
pub trait Runner {
    fn call(&self, cmd: &str, args: &Value, method: Option<Method>) -> Result<Value, UiError>;
}

/// What `act` answers: keepsake's data, or that the person cancelled at the gate (nothing changed).
#[derive(Debug, Clone, PartialEq)]
pub enum ActResult {
    Done(Value),
    Cancelled,
}

impl Serialize for ActResult {
    /// `{"done": data}` or `{"cancelled": true}` (api.ts `act`).
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        let mut m = Map::new();
        match self {
            ActResult::Done(v) => m.insert("done".into(), v.clone()),
            ActResult::Cancelled => m.insert("cancelled".into(), Value::Bool(true)),
        };
        m.serialize(s)
    }
}

/// Changes keepsake may tighten to STRONG at run time: an `in_app` call answered `gate_required` is retried once
/// through the strong gate (edit: a rule edit preview did not report; settings-set: loosening the policy, B26).
pub const RUN_TIME_STRONG: [&str; 2] = ["edit", "settings-set"];

/// Note types keepsake knows (mapproved.TYPES); what-waits lists may name only these (commands.rs check_act).
pub const NOTE_TYPES: [&str; 4] = ["user", "feedback", "project", "reference"];

/// The few words Rust itself says to the person: the strong-gate reason when keepsake gave none (a settings-set
/// keepsake tightened at run time). Fixed wording, never note text. Arabic listed for the owner in docs/app-arabic-review.html.
pub struct UiText {
    lang: String,
}

impl UiText {
    pub fn new(lang: &str) -> UiText {
        UiText { lang: if lang == "ar" { "ar".into() } else { "en".into() } }
    }

    pub fn strong_reason(&self, cmd: &str) -> &'static str {
        let ar = self.lang == "ar";
        match (cmd, ar) {
            ("settings-set", false) => "Change what waits for your approval",
            ("settings-set", true) => "تغيير ما ينتظر موافقتك",
            ("edit", false) => "Edit a memory rule",
            ("edit", true) => "تعديل قاعدة في الذاكرة",
            (_, false) => "Confirm a change to Claude's memory",
            (_, true) => "تأكيد تغيير في ذاكرة Claude",
        }
    }

    /// The strong-gate reason for a loosening of what waits: the note types that stop waiting (keepsake's type names,
    /// checked against NOTE_TYPES; never note text). In Arabic each type is named in the app's words (i18n type_*).
    pub fn stop_waiting(&self, types: &[&str]) -> String {
        if self.lang == "ar" {
            let list: Vec<&str> = types.iter().map(|t| type_ar(t)).collect();
            format!("إيقاف طلب موافقتك على ملاحظات من نوع: {}", list.join("، "))
        } else {
            format!("Stop asking your approval for: {}", types.join(", "))
        }
    }
}

/// A note type in Arabic, as the window names it (app/src/i18n/ar.json type_*); an unknown one as keepsake sent it.
fn type_ar(t: &str) -> &str {
    match t {
        "user" => "عنك",
        "feedback" => "توجيه",
        "project" => "مشروع",
        "reference" => "مرجع",
        other => other,
    }
}

/// The operating system's gate, asking in front of `window`.
pub struct OsGate {
    #[cfg_attr(not(any(target_os = "macos", windows)), allow(dead_code))]
    window: tauri::WebviewWindow,
}

impl StrongGate for OsGate {
    fn verify(&self, reason: &str) -> Outcome {
        #[cfg(target_os = "macos")]
        {
            macos::verify(&self.window, reason)
        }
        #[cfg(windows)]
        {
            windows::verify(&self.window, reason)
        }
        #[cfg(target_os = "linux")]
        {
            linux::verify(reason)
        }
        #[cfg(not(any(target_os = "macos", windows, target_os = "linux")))]
        {
            let _ = reason;
            Outcome::Unavailable
        }
    }
}

/// The gate `act` uses: the operating system's, or in an e2e build only the fake gate (never the OS one there, so a
/// WebDriver-driven build cannot be pointed at a real Touch ID; R15).
pub fn for_app(window: tauri::WebviewWindow, finder: &crate::commands::Finder) -> Box<dyn StrongGate> {
    #[cfg(feature = "e2e")]
    {
        let _ = window;
        let version = finder.get().ok().map(|k| k.version);
        Box::new(FakeGate::for_version(version.as_deref()))
    }
    #[cfg(not(feature = "e2e"))]
    {
        let _ = finder;
        Box::new(OsGate { window })
    }
}

/// Run one change with the confirmation Rust owns (module docs). `args` were checked by `commands::check_act`.
pub fn run_change(k: &dyn Runner, g: &dyn StrongGate, cmd: &str, args: Value, ui: &UiText) -> Result<ActResult, UiError> {
    match cmd {
        "approve" => {
            let p = preview(k, &args, "approve")?;
            strong(k, g, cmd, &args, reason_of(&p)?)
        }
        "inbox-keep" => {
            let p = preview(k, &args, "keep")?;
            let reason = reason_of(&p)?;
            let mut sent = args.clone();
            sent["digest"] = Value::String(digest_of(&p)?.to_string());
            strong(k, g, cmd, &sent, reason)
        }
        "settings-set" if args.get("approval_wait_for").is_some() => {
            let freed = freed_types(&args);
            if freed.is_empty() {
                in_app(k, g, cmd, &args, ui.strong_reason(cmd))
            } else {
                strong(k, g, cmd, &args, &ui.stop_waiting(&freed))
            }
        }
        "edit" => {
            let p = preview(k, &args, "edit")?;
            let reason = reason_of(&p)?;
            if p.get("strong") == Some(&Value::Bool(false)) {
                in_app(k, g, cmd, &args, reason)
            } else {
                strong(k, g, cmd, &args, reason) // a rule edit, or a preview that did not say: fail closed
            }
        }
        _ => in_app(k, g, cmd, &args, ui.strong_reason(cmd)),
    }
}

/// keepsake's preview of the change: the change's own args plus `action` (R6), set by Rust from the command.
fn preview(k: &dyn Runner, args: &Value, action: &str) -> Result<Value, UiError> {
    let mut p = args.clone();
    if let Value::Object(m) = &mut p {
        m.insert("action".into(), Value::String(action.into()));
    }
    k.call("preview", &p, None)
}

/// keepsake's drawn, length-capped reason, passed to the gate unchanged; none means keepsake's answer is not one.
fn reason_of(p: &Value) -> Result<&str, UiError> {
    match p.get("reason").and_then(Value::as_str) {
        Some(r) if !r.is_empty() => Ok(r),
        _ => Err(UiError::app("bad_output", "keepsake's preview gave no reason to show".into())),
    }
}

/// keepsake's keep digest, passed back unchanged; none means keepsake's preview is not one the app can use.
fn digest_of(p: &Value) -> Result<&str, UiError> {
    match p.get("digest").and_then(Value::as_str) {
        Some(d) if !d.is_empty() => Ok(d),
        _ => Err(UiError::app("bad_output", "keepsake's preview gave no digest for the suggestions".into())),
    }
}

/// The types in `expect_wait_for` (what the window showed waiting) that `approval_wait_for` leaves out, in the
/// order shown: non-empty means the change lets a type stop waiting.
fn freed_types(args: &Value) -> Vec<&str> {
    let names = |k: &str| -> Vec<&str> {
        args.get(k).and_then(Value::as_array).map(|a| a.iter().filter_map(Value::as_str).collect()).unwrap_or_default()
    };
    let want = names("approval_wait_for");
    names("expect_wait_for").into_iter().filter(|t| !want.contains(t)).collect()
}

/// The strong gate, then the change with the method it passed (keepsake's own dialog when there is no gate).
fn strong(k: &dyn Runner, g: &dyn StrongGate, cmd: &str, args: &Value, reason: &str) -> Result<ActResult, UiError> {
    let method = match g.verify(reason) {
        Outcome::Passed(Method::InApp) | Outcome::Cancelled => return Ok(ActResult::Cancelled),
        Outcome::Passed(m) => m,
        Outcome::Unavailable => Method::KeepsakeDialog,
    };
    k.call(cmd, args, Some(method)).map(ActResult::Done)
}

/// `in_app` at once; keepsake's own `gate_required` for a RUN_TIME_STRONG command is retried once through the strong
/// gate with `reason` (keepsake's preview reason for edit, Rust's fixed words for settings-set).
fn in_app(k: &dyn Runner, g: &dyn StrongGate, cmd: &str, args: &Value, reason: &str) -> Result<ActResult, UiError> {
    match k.call(cmd, args, Some(Method::InApp)) {
        Err(e) if e.code == "gate_required" && e.source == "keepsake" && RUN_TIME_STRONG.contains(&cmd) => {
            strong(k, g, cmd, args, reason)
        }
        r => r.map(ActResult::Done),
    }
}

/// A gate for tests that must never be asked (commands.rs tests).
#[cfg(test)]
pub mod tests_support {
    pub struct NeverGate;
    impl super::StrongGate for NeverGate {
        fn verify(&self, _reason: &str) -> super::Outcome {
            panic!("the strong gate must not be asked here")
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::sync::Mutex;

    /// Records every call as "preview" or "<cmd>:<method>"; answers `{}` unless told otherwise.
    #[derive(Default)]
    struct FakeRunner {
        calls: RefCell<Vec<String>>,
        args: RefCell<HashMap<String, Value>>,
        preview: RefCell<Value>,
        first: RefCell<HashMap<String, UiError>>,
        always: RefCell<HashMap<String, UiError>>,
    }

    impl FakeRunner {
        fn new() -> FakeRunner {
            let r = FakeRunner::default();
            *r.preview.borrow_mut() = json!({"count": 1, "reason": "Approve 1 rule: A rule", "digest": DIGEST});
            r
        }
        fn calls(&self) -> Vec<String> {
            self.calls.borrow().clone()
        }
        fn args_of(&self, cmd: &str) -> Value {
            self.args.borrow().get(cmd).cloned().unwrap_or(Value::Null)
        }
        fn preview_reason(&self, reason: &str) {
            self.preview.borrow_mut()["reason"] = json!(reason);
        }
        fn preview_answer(&self, v: Value) {
            *self.preview.borrow_mut() = v;
        }
        /// The first call of `cmd` is refused by keepsake with `code`.
        fn first_answer(&self, cmd: &str, code: &str) {
            self.first.borrow_mut().insert(cmd.into(), keepsake_err(code));
        }
        /// Every call of `cmd` is refused by keepsake with `code`.
        fn always_answer(&self, cmd: &str, code: &str) {
            self.always.borrow_mut().insert(cmd.into(), keepsake_err(code));
        }
    }

    fn keepsake_err(code: &str) -> UiError {
        UiError { code: code.into(), message: "the fake refuses".into(), source: "keepsake".into() }
    }

    impl Runner for FakeRunner {
        fn call(&self, cmd: &str, args: &Value, method: Option<Method>) -> Result<Value, UiError> {
            self.calls.borrow_mut().push(match method {
                None => cmd.to_string(),
                Some(m) => format!("{cmd}:{}", m.as_str()),
            });
            self.args.borrow_mut().insert(cmd.into(), args.clone());
            if let Some(e) = self.always.borrow().get(cmd) {
                return Err(e.clone());
            }
            if let Some(e) = self.first.borrow_mut().remove(cmd) {
                return Err(e);
            }
            if cmd == "preview" {
                return Ok(self.preview.borrow().clone());
            }
            Ok(json!({"cmd": cmd}))
        }
    }

    struct FakeGate {
        outcome: Outcome,
        reasons: Mutex<Vec<String>>,
    }

    impl FakeGate {
        fn reasons(&self) -> Vec<String> {
            self.reasons.lock().unwrap().clone()
        }
    }

    impl StrongGate for FakeGate {
        fn verify(&self, reason: &str) -> Outcome {
            self.reasons.lock().unwrap().push(reason.into());
            self.outcome
        }
    }

    fn fakes(outcome: Outcome) -> (FakeRunner, FakeGate) {
        (FakeRunner::new(), FakeGate { outcome, reasons: Mutex::new(vec![]) })
    }

    fn ui() -> UiText {
        UiText::new("en")
    }

    /// keepsake's keep digest in the fake preview: 64 hex the app must pass back as it came.
    const DIGEST: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    /// `args` plus keepsake's digest: what inbox-keep is sent after a keep preview.
    fn with_digest(args: &Value, digest: &str) -> Value {
        let mut v = args.clone();
        v["digest"] = json!(digest);
        v
    }

    fn policy(want: &[&str], expect: &[&str]) -> Value {
        json!({"approval_wait_for": want, "expect_wait_for": expect})
    }

    fn items(n: usize) -> Value {
        json!({"items": (0..n).map(|i| json!({"id": format!("n{i}"), "sha": format!("s{i}")})).collect::<Vec<_>>()})
    }

    fn ids(n: usize) -> Value {
        json!({"ids": (0..n).map(|i| format!("c{i}")).collect::<Vec<_>>(), "edits": {"c0": "a better claim"}})
    }

    fn edit_args() -> Value {
        json!({"id": "feedback/x", "sha": "abc", "text": "---\nname: x\n---\nnote text here\n"})
    }

    /// `args` plus `"action": action`: what keepsake's preview takes (R6).
    fn with_action(args: &Value, action: &str) -> Value {
        let mut v = args.clone();
        v["action"] = json!(action);
        v
    }

    #[test]
    fn strong_commands_never_send_in_app() {
        // Review Focus 1/4
        for cmd in crate::ALWAYS_STRONG {
            for (outcome, want) in [
                (Outcome::Passed(Method::Biometric), "biometric"),
                (Outcome::Passed(Method::Password), "password"),
                (Outcome::Unavailable, "keepsake_dialog"),
            ] {
                let (r, g) = fakes(outcome);
                let args = if cmd == "approve" { items(2) } else { ids(2) };
                let got = run_change(&r, &g, cmd, args, &ui()).unwrap();
                assert_eq!(got, ActResult::Done(json!({"cmd": cmd})));
                assert_eq!(r.calls(), vec!["preview".to_string(), format!("{cmd}:{want}")]);
                assert_eq!(g.reasons().len(), 1);
            }
        }
    }

    #[test]
    fn gate_unavailable_falls_back_to_keepsake_dialog() {
        let (r, g) = fakes(Outcome::Unavailable);
        run_change(&r, &g, "approve", items(1), &ui()).unwrap();
        assert_eq!(r.calls(), vec!["preview", "approve:keepsake_dialog"]);
        assert!(!r.calls().iter().any(|c| c.ends_with(":in_app")));
    }

    #[test]
    fn reason_is_preview_reason_for_same_items() {
        // Review Focus 4
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.preview_reason("Approve 2 rules: A rule, B rule");
        run_change(&r, &g, "approve", items(2), &ui()).unwrap();
        assert_eq!(g.reasons(), vec!["Approve 2 rules: A rule, B rule"]);
        assert_eq!(r.args_of("preview"), with_action(&items(2), "approve"));
        assert_eq!(r.args_of("approve"), items(2));
    }

    #[test]
    fn keep_previews_ids_and_edits() {
        // F4 / R6: preview takes the same ids and edits inbox-keep will save
        let (r, g) = fakes(Outcome::Passed(Method::Password));
        r.preview_reason("Keep 2 suggestions: a better claim, c1");
        run_change(&r, &g, "inbox-keep", ids(2), &ui()).unwrap();
        assert_eq!(r.args_of("preview"), with_action(&ids(2), "keep"));
        assert_eq!(r.args_of("inbox-keep"), with_digest(&ids(2), DIGEST));
        assert_eq!(g.reasons(), vec!["Keep 2 suggestions: a better claim, c1"]);
    }

    #[test]
    fn the_web_views_action_never_reaches_the_preview() {
        // Rust sets the preview action from the command, whatever the args carried
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        let mut args = items(1);
        args["action"] = json!("edit");
        run_change(&r, &g, "approve", args, &ui()).unwrap();
        assert_eq!(r.args_of("preview")["action"], "approve");
    }

    #[test]
    fn cancel_calls_nothing() {
        let (r, g) = fakes(Outcome::Cancelled);
        assert_eq!(run_change(&r, &g, "inbox-keep", ids(1), &ui()).unwrap(), ActResult::Cancelled);
        assert_eq!(r.calls(), vec!["preview"]);
        let (r, g) = fakes(Outcome::Cancelled);
        assert_eq!(run_change(&r, &g, "approve", items(3), &ui()).unwrap(), ActResult::Cancelled);
        assert_eq!(r.calls(), vec!["preview"]);
    }

    #[test]
    fn a_gate_that_says_in_app_is_treated_as_cancel() {
        // fail closed: a strong gate can never turn a strong command into in_app
        let (r, g) = fakes(Outcome::Passed(Method::InApp));
        assert_eq!(run_change(&r, &g, "approve", items(1), &ui()).unwrap(), ActResult::Cancelled);
        assert_eq!(r.calls(), vec!["preview"]);
        let (r, g) = fakes(Outcome::Passed(Method::KeepsakeDialog));
        run_change(&r, &g, "approve", items(1), &ui()).unwrap();
        assert_eq!(r.calls(), vec!["preview", "approve:keepsake_dialog"]);
    }

    #[test]
    fn a_preview_refusal_stops_before_the_gate() {
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.first_answer("preview", "note_changed");
        let e = run_change(&r, &g, "approve", items(1), &ui()).unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("note_changed", "keepsake"));
        assert!(g.reasons().is_empty(), "never ask the person about a change keepsake will refuse");
        assert_eq!(r.calls(), vec!["preview"]);
    }

    #[test]
    fn a_preview_without_a_reason_is_bad_output() {
        for answer in [json!({"count": 1}), json!({"count": 1, "reason": ""}), json!({"reason": 7}), json!([])] {
            let (r, g) = fakes(Outcome::Passed(Method::Biometric));
            r.preview_answer(answer);
            let e = run_change(&r, &g, "inbox-keep", ids(1), &ui()).unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("bad_output", "app"));
            assert!(g.reasons().is_empty());
            assert_eq!(r.calls(), vec!["preview"]);
        }
    }

    #[test]
    fn a_refusal_after_the_gate_comes_back_from_keepsake() {
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.first_answer("approve", "ledger");
        let e = run_change(&r, &g, "approve", items(1), &ui()).unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("ledger", "keepsake"));
        assert_eq!(r.calls(), vec!["preview", "approve:biometric"], "no retry for an always-strong command");
    }

    #[test]
    fn in_app_commands_run_without_native_confirm() {
        // Q2 / R7: the card confirm is the web view's; Rust sends in_app at once and never asks the strong gate
        for cmd in ["reject", "inbox-drop", "undo", "delete", "settings-set", "fix"] {
            let (r, g) = fakes(Outcome::Passed(Method::Biometric));
            let got = run_change(&r, &g, cmd, json!({"x": 1}), &ui()).unwrap();
            assert_eq!(got, ActResult::Done(json!({"cmd": cmd})));
            assert_eq!(r.calls(), vec![format!("{cmd}:in_app")]);
            assert_eq!(r.args_of(cmd), json!({"x": 1}));
            assert!(g.reasons().is_empty(), "{cmd}");
        }
    }

    #[test]
    fn any_gate_commands_never_go_strong_or_to_keepsakes_dialog() {
        // R12: a gate_required for reject & co. is returned, not retried (keepsake_dialog reject takes one note)
        for cmd in ["reject", "inbox-drop", "undo", "delete", "fix"] {
            let (r, g) = fakes(Outcome::Unavailable);
            r.first_answer(cmd, "gate_required");
            let e = run_change(&r, &g, cmd, items(2), &ui()).unwrap_err();
            assert_eq!(e.code, "gate_required");
            assert_eq!(r.calls(), vec![format!("{cmd}:in_app")]);
            assert!(g.reasons().is_empty());
        }
    }

    #[test]
    fn a_fact_edit_runs_in_app_after_its_preview() {
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.preview_answer(json!({"count": 1, "reason": "Edit: x", "strong": false, "diff": []}));
        run_change(&r, &g, "edit", edit_args(), &ui()).unwrap();
        assert_eq!(r.calls(), vec!["preview", "edit:in_app"]);
        assert_eq!(r.args_of("preview"), with_action(&edit_args(), "edit"));
        assert_eq!(r.args_of("edit"), edit_args());
        assert!(g.reasons().is_empty());
    }

    #[test]
    fn a_rule_edit_goes_through_the_strong_gate_with_keepsakes_reason() {
        // R8: no card confirm and no in_app attempt first; the reason is keepsake's (names the note)
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.preview_answer(json!({"count": 1, "reason": "Edit 1 rule: x", "strong": true, "diff": []}));
        run_change(&r, &g, "edit", edit_args(), &ui()).unwrap();
        assert_eq!(r.calls(), vec!["preview", "edit:biometric"]);
        assert_eq!(g.reasons(), vec!["Edit 1 rule: x"]);
        let (r, g) = fakes(Outcome::Cancelled);
        r.preview_answer(json!({"count": 1, "reason": "Edit 1 rule: x", "strong": true}));
        assert_eq!(run_change(&r, &g, "edit", edit_args(), &ui()).unwrap(), ActResult::Cancelled);
        assert_eq!(r.calls(), vec!["preview"]);
        let (r, g) = fakes(Outcome::Unavailable);
        r.preview_answer(json!({"count": 1, "reason": "Edit 1 rule: x", "strong": true}));
        run_change(&r, &g, "edit", edit_args(), &ui()).unwrap();
        assert_eq!(r.calls(), vec!["preview", "edit:keepsake_dialog"]);
    }

    #[test]
    fn an_edit_preview_without_a_clear_false_is_strong() {
        // fail closed: only `"strong": false` lets an edit go in_app
        for answer in [json!({"reason": "Edit: x"}), json!({"reason": "Edit: x", "strong": "no"}), json!({"reason": "Edit: x", "strong": null})] {
            let (r, g) = fakes(Outcome::Passed(Method::Password));
            r.preview_answer(answer);
            run_change(&r, &g, "edit", edit_args(), &ui()).unwrap();
            assert_eq!(r.calls(), vec!["preview", "edit:password"]);
            assert_eq!(g.reasons(), vec!["Edit: x"]);
        }
    }

    #[test]
    fn gate_required_retries_once_with_strong_method() {
        // R8 backstop: preview said "not a rule", keepsake's edit says gate_required -> one strong retry, with
        // keepsake's preview reason (never Rust-made text from the note)
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.preview_answer(json!({"count": 1, "reason": "Edit: x", "strong": false}));
        r.first_answer("edit", "gate_required");
        run_change(&r, &g, "edit", edit_args(), &ui()).unwrap();
        assert_eq!(r.calls(), vec!["preview", "edit:in_app", "edit:biometric"]);
        assert_eq!(g.reasons(), vec!["Edit: x"]);
        assert!(!g.reasons()[0].contains("note text"));
    }

    #[test]
    fn gate_required_is_retried_only_once() {
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.preview_answer(json!({"count": 1, "reason": "Edit: x", "strong": false}));
        r.always_answer("edit", "gate_required");
        let e = run_change(&r, &g, "edit", edit_args(), &ui()).unwrap_err();
        assert_eq!(e.code, "gate_required");
        assert_eq!(r.calls(), vec!["preview", "edit:in_app", "edit:biometric"]);
    }

    #[test]
    fn a_gate_required_from_the_app_is_not_retried() {
        // only keepsake's own gate_required tightens; an app-side error with that code is returned as is
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.preview_answer(json!({"count": 1, "reason": "Edit: x", "strong": false}));
        r.first.borrow_mut().insert("edit".into(), UiError::app("gate_required", "x".into()));
        assert!(run_change(&r, &g, "edit", edit_args(), &ui()).is_err());
        assert_eq!(r.calls(), vec!["preview", "edit:in_app"]);
    }

    #[test]
    fn keep_sends_back_the_previews_digest_unchanged() {
        // Plan 1 Task 11: inbox-keep carries preview keep's digest, for every strong method, keepsake's dialog too
        for (outcome, want) in [
            (Outcome::Passed(Method::Biometric), "biometric"),
            (Outcome::Passed(Method::Password), "password"),
            (Outcome::Unavailable, "keepsake_dialog"),
        ] {
            let (r, g) = fakes(outcome);
            let digest = "f".repeat(64);
            r.preview_answer(json!({"count": 2, "reason": "Keep 2 suggestions: a better claim, c1", "digest": digest}));
            run_change(&r, &g, "inbox-keep", ids(2), &ui()).unwrap();
            assert_eq!(r.calls(), vec!["preview".to_string(), format!("inbox-keep:{want}")]);
            assert_eq!(r.args_of("preview"), with_action(&ids(2), "keep"), "preview gets exactly the ids and edits");
            assert_eq!(r.args_of("inbox-keep"), with_digest(&ids(2), &digest), "same ids, same edits, same digest");
            assert_eq!(g.reasons(), vec!["Keep 2 suggestions: a better claim, c1"]);
        }
    }

    #[test]
    fn a_keep_preview_without_a_digest_asks_nobody() {
        for answer in [
            json!({"count": 1, "reason": "Keep 1 suggestion: x"}),
            json!({"count": 1, "reason": "Keep 1 suggestion: x", "digest": ""}),
            json!({"count": 1, "reason": "Keep 1 suggestion: x", "digest": 7}),
            json!({"count": 1, "reason": "Keep 1 suggestion: x", "digest": null}),
        ] {
            let (r, g) = fakes(Outcome::Passed(Method::Biometric));
            r.preview_answer(answer);
            let e = run_change(&r, &g, "inbox-keep", ids(1), &ui()).unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("bad_output", "app"));
            assert!(g.reasons().is_empty());
            assert_eq!(r.calls(), vec!["preview"]);
        }
    }

    #[test]
    fn approve_sends_no_digest() {
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        run_change(&r, &g, "approve", items(1), &ui()).unwrap();
        assert_eq!(r.args_of("approve"), items(1));
    }

    #[test]
    fn a_suggestion_that_changed_after_the_gate_is_keepsakes_note_changed_never_retried() {
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        r.always_answer("inbox-keep", "note_changed");
        let e = run_change(&r, &g, "inbox-keep", ids(1), &ui()).unwrap_err();
        assert_eq!((e.code.as_str(), e.source.as_str()), ("note_changed", "keepsake"));
        assert_eq!(r.calls(), vec!["preview", "inbox-keep:biometric"], "never a fresh preview and digest");
    }

    #[test]
    fn touch_id_names_each_type_as_the_window_does() {
        // the reason the person consents to uses the window's own words (app/src/i18n/ar.json type_*), for every type
        let ar: serde_json::Value = serde_json::from_str(include_str!("../../../src/i18n/ar.json")).unwrap();
        for t in NOTE_TYPES {
            assert_eq!(Some(type_ar(t)), ar[format!("type_{t}")].as_str(), "type {t}");
        }
        assert_eq!(type_ar("odd"), "odd", "an unknown type is shown as sent");
        assert_eq!(UiText::new("ar").stop_waiting(&NOTE_TYPES), "إيقاف طلب موافقتك على ملاحظات من نوع: عنك، توجيه، مشروع، مرجع");
        assert_eq!(UiText::new("en").stop_waiting(&NOTE_TYPES), "Stop asking your approval for: user, feedback, project, reference");
    }

    #[test]
    fn a_policy_loosening_goes_straight_to_the_strong_gate_naming_the_types() {
        // a type the person saw waiting stops waiting: Touch ID first, never an in_app attempt
        for (lang, want) in [
            ("en", "Stop asking your approval for: project, reference"),
            ("ar", "إيقاف طلب موافقتك على ملاحظات من نوع: مشروع، مرجع"),
        ] {
            let (r, g) = fakes(Outcome::Passed(Method::Password));
            let args = policy(&["feedback", "user"], &["user", "feedback", "project", "reference"]);
            run_change(&r, &g, "settings-set", args.clone(), &UiText::new(lang)).unwrap();
            assert_eq!(r.calls(), vec!["settings-set:password"]);
            assert_eq!(r.args_of("settings-set"), args, "approval_wait_for and expect_wait_for unchanged");
            assert_eq!(g.reasons(), vec![want]);
        }
        // a swap frees a type too
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        run_change(&r, &g, "settings-set", policy(&["feedback", "user", "project"], &["feedback", "user", "reference"]), &ui())
            .unwrap();
        assert_eq!(r.calls(), vec!["settings-set:biometric"]);
        assert_eq!(g.reasons(), vec!["Stop asking your approval for: reference"]);
        // cancelled: nothing sent
        let (r, g) = fakes(Outcome::Cancelled);
        let got = run_change(&r, &g, "settings-set", policy(&["feedback", "user"], &["feedback", "user", "project"]), &ui());
        assert_eq!(got.unwrap(), ActResult::Cancelled);
        assert!(r.calls().is_empty());
    }

    #[test]
    fn a_policy_tightening_goes_in_app() {
        let (r, g) = fakes(Outcome::Passed(Method::Biometric));
        let args = policy(&["user", "feedback", "project", "reference"], &["feedback", "user"]);
        run_change(&r, &g, "settings-set", args.clone(), &ui()).unwrap();
        assert_eq!(r.calls(), vec!["settings-set:in_app"]);
        assert_eq!(r.args_of("settings-set"), args);
        assert!(g.reasons().is_empty());
    }

    #[test]
    fn policy_changed_comes_back_from_keepsake_and_is_never_retried() {
        for args in [policy(&["feedback", "user"], &["feedback", "user", "project"]), policy(&["feedback", "user", "project"], &["feedback", "user"])] {
            let (r, g) = fakes(Outcome::Passed(Method::Biometric));
            r.always_answer("settings-set", "policy_changed");
            let e = run_change(&r, &g, "settings-set", args, &ui()).unwrap_err();
            assert_eq!((e.code.as_str(), e.source.as_str()), ("policy_changed", "keepsake"));
            assert_eq!(r.calls().len(), 1, "one call, no retry: {:?}", r.calls());
        }
    }

    #[test]
    fn settings_gate_required_backstop_uses_the_fixed_reason() {
        // keepsake found a loosening the app did not see (in_app was wrong): one strong retry with Rust's fixed words
        for (lang, want) in [("en", "Change what waits for your approval"), ("ar", "تغيير ما ينتظر موافقتك")] {
            let (r, g) = fakes(Outcome::Passed(Method::Password));
            r.first_answer("settings-set", "gate_required");
            let args = policy(&["user", "feedback", "project"], &["feedback", "user"]);
            run_change(&r, &g, "settings-set", args, &UiText::new(lang)).unwrap();
            assert_eq!(r.calls(), vec!["settings-set:in_app", "settings-set:password"]);
            assert_eq!(g.reasons(), vec![want]);
        }
        let (r, g) = fakes(Outcome::Cancelled);
        r.first_answer("settings-set", "gate_required");
        assert_eq!(run_change(&r, &g, "settings-set", json!({"a": 1}), &ui()).unwrap(), ActResult::Cancelled);
        assert_eq!(r.calls(), vec!["settings-set:in_app"]);
    }

    #[test]
    fn ui_text_has_both_languages() {
        for cmd in ["settings-set", "edit", "approve"] {
            let (en, ar) = (UiText::new("en").strong_reason(cmd), UiText::new("ar").strong_reason(cmd));
            assert!(!en.is_empty() && !ar.is_empty() && en != ar, "{cmd}");
            assert!(en.chars().count() <= 100 && ar.chars().count() <= 100);
            assert!(ar.chars().any(|c| ('\u{0600}'..='\u{06FF}').contains(&c)), "{cmd}: Arabic text");
        }
        assert_eq!(UiText::new("fr").strong_reason("edit"), UiText::new("en").strong_reason("edit"));
    }

    #[test]
    fn act_result_serialises_done_or_cancelled() {
        assert_eq!(serde_json::to_value(ActResult::Done(json!({"a": 1}))).unwrap(), json!({"done": {"a": 1}}));
        assert_eq!(serde_json::to_value(ActResult::Cancelled).unwrap(), json!({"cancelled": true}));
    }

    #[test]
    fn method_names_are_keepsakes() {
        for (m, s) in [
            (Method::Biometric, "biometric"),
            (Method::Password, "password"),
            (Method::KeepsakeDialog, "keepsake_dialog"),
            (Method::InApp, "in_app"),
        ] {
            assert_eq!(m.as_str(), s);
            assert_eq!(serde_json::to_value(m).unwrap(), json!(s));
        }
        // mapp.STRONG and ANY: our strong methods are exactly keepsake's
        let mapp = include_str!("../../../../mapp.py");
        assert!(mapp.contains(r#"STRONG = frozenset({"biometric", "password", "keepsake_dialog"})"#));
        assert!(mapp.contains(r#"ANY = STRONG | {"in_app"}"#));
    }

    #[test]
    fn note_types_are_keepsakes() {
        let mapproved = include_str!("../../../../mapproved.py");
        let line = format!("TYPES = ({})", NOTE_TYPES.iter().map(|t| format!("\"{t}\"")).collect::<Vec<_>>().join(", "));
        assert!(mapproved.contains(&line), "{line}");
    }

    #[test]
    fn the_fake_gate_passes_only_for_the_fake_keepsake() {
        assert_eq!(super::FakeGate::for_version(Some("0.0.0-fake")).verify("x"), Outcome::Passed(Method::Biometric));
        for v in [Some("2.4.0"), Some("0.0.0-fake "), Some(""), None] {
            assert_eq!(super::FakeGate::for_version(v).verify("x"), Outcome::Unavailable, "{v:?}");
        }
    }

    #[test]
    fn polkit_policy_is_auth_self_active_only() {
        let x = include_str!("../../polkit/io.github.keepsake.app.policy");
        assert!(x.contains("<allow_active>auth_self</allow_active>"));
        assert!(x.contains("<allow_any>no</allow_any>"));
        assert!(x.contains("<allow_inactive>no</allow_inactive>"));
        assert!(x.contains(&format!(r#"<action id="{POLKIT_ACTION}">"#)));
        assert!(x.contains("<message>Approve memory rules for Claude</message>"));
        assert!(!x.contains("auth_admin") && !x.contains(">yes<"), "never an admin or a free pass");
    }
}
