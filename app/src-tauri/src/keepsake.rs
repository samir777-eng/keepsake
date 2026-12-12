//! Finding keepsake and running `python -I mind.py app <command>` (the `mind app` JSON contract, mapp.py).
//!
//! Discovery never trusts the shell: a GUI app started at login has no Homebrew on PATH, and on Windows `python3`
//! may be the Microsoft Store alias. Each candidate (python, mind.py) is tried in order and kept only when its
//! `mind app version` answers `contract == 1`. Running a command spawns one child per call with UTF-8 forced, no
//! console window on Windows, a hard timeout, and stdout read as exactly one JSON object whatever the exit code.

use serde::ser::{Serialize, SerializeStruct, Serializer};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Arc;
use std::time::{Duration, Instant};

/// Windows `CREATE_NO_WINDOW`: the child gets no console window (no flash on every poll).
#[cfg(windows)]
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// Reads and in-app changes (R5).
pub const DEFAULT_TIMEOUT: Duration = Duration::from_secs(20);
/// `fix` may rebuild an index.
pub const FIX_TIMEOUT: Duration = Duration::from_secs(120);
/// A change sent with `keepsake_dialog`: a person is answering keepsake's own dialog inside the child (R5).
pub const DIALOG_TIMEOUT: Duration = Duration::from_secs(600);

/// More stdout than this is not a keepsake answer; reading stops and the call fails (BadOutput).
const MAX_OUTPUT: u64 = 64 << 20;
/// How often a running child is checked for exit.
const POLL: Duration = Duration::from_millis(25);
/// The cached choice from the last good run, inside the app's data folder (path strings only).
const CACHE_FILE: &str = "keepsake.json";

/// A keepsake that answered `contract == 1`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Keepsake {
    pub python: PathBuf,
    pub mind: PathBuf,
    pub version: String,
}

/// Why no usable keepsake was found.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FindError {
    /// Nothing answered; the places looked at (mind.py files and pythons), for Settings.
    NotFound(Vec<String>),
    /// A keepsake answered, but speaks another contract.
    Contract { found: u32 },
    /// A keepsake was there but could not be run (the first such reason).
    Broken(String),
}

/// Why one `mind app` call failed. Serialised to the web view as `{code, message}`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RunError {
    /// The command is not in READ/CHANGE: nothing was spawned.
    NotAllowed,
    Spawn(String),
    Timeout,
    BadOutput(String),
    /// keepsake answered `ok: false` with this error.
    Refused { code: String, message: String },
}

impl RunError {
    pub fn code(&self) -> &str {
        match self {
            RunError::NotAllowed => "not_allowed",
            RunError::Spawn(_) => "spawn",
            RunError::Timeout => "timeout",
            RunError::BadOutput(_) => "bad_output",
            RunError::Refused { code, .. } => code,
        }
    }

    pub fn message(&self) -> String {
        match self {
            RunError::NotAllowed => "the app may not send this command to keepsake".into(),
            RunError::Spawn(e) => format!("could not start Python: {e}"),
            RunError::Timeout => "keepsake did not answer in time".into(),
            RunError::BadOutput(e) => e.clone(),
            RunError::Refused { message, .. } => message.clone(),
        }
    }
}

impl FindError {
    pub fn code(&self) -> &str {
        match self {
            FindError::Contract { .. } => "contract",
            FindError::NotFound(_) | FindError::Broken(_) => "not_found_keepsake",
        }
    }

    pub fn message(&self) -> String {
        match self {
            FindError::NotFound(looked) => format!("keepsake was not found; looked in: {}", looked.join("; ")),
            FindError::Contract { found } => {
                format!("this keepsake speaks contract {found}; the app needs contract {}", crate::CONTRACT)
            }
            FindError::Broken(e) => format!("keepsake was found but did not answer: {e}"),
        }
    }
}

fn serialize_error<S: Serializer>(s: S, code: &str, message: String) -> Result<S::Ok, S::Error> {
    let mut st = s.serialize_struct("Error", 2)?;
    st.serialize_field("code", code)?;
    st.serialize_field("message", &message)?;
    st.end()
}

impl Serialize for RunError {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        serialize_error(s, self.code(), self.message())
    }
}

impl Serialize for FindError {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        serialize_error(s, self.code(), self.message())
    }
}

impl std::fmt::Display for RunError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.code(), self.message())
    }
}

impl std::fmt::Display for FindError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.code(), self.message())
    }
}

// ---------------------------------------------------------------------------------------------------------------
// The world discovery looks at: real (std::env, std::fs, xcode-select) or, in tests, maps.

trait Sys: Send + Sync {
    fn var(&self, key: &str) -> Option<String>;
    fn read(&self, path: &Path) -> Option<String>;
    fn write(&self, path: &Path, text: &str) -> std::io::Result<()>;
    fn is_file(&self, path: &Path) -> bool;
    /// macOS: `xcode-select -p` succeeds (otherwise /usr/bin/python3 is a stub that opens the tools installer).
    #[cfg_attr(not(target_os = "macos"), allow(dead_code))] // asked only on macOS
    fn xcode_tools(&self) -> bool;
    #[cfg(test)]
    fn fake(&self) -> Option<&tests_support::FakeSys> {
        None
    }
}

struct RealSys;

impl Sys for RealSys {
    fn var(&self, key: &str) -> Option<String> {
        std::env::var(key).ok().filter(|v| !v.is_empty())
    }
    fn read(&self, path: &Path) -> Option<String> {
        std::fs::read_to_string(path).ok()
    }
    fn write(&self, path: &Path, text: &str) -> std::io::Result<()> {
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir)?;
        }
        std::fs::write(path, text)
    }
    fn is_file(&self, path: &Path) -> bool {
        path.is_file()
    }
    fn xcode_tools(&self) -> bool {
        Command::new("/usr/bin/xcode-select")
            .arg("-p")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .map(|s| s.success())
            .unwrap_or(false)
    }
}

/// Where discovery looks, and where the last good choice is cached.
#[derive(Clone)]
pub struct Env {
    sys: Arc<dyn Sys>,
    app_data: Option<PathBuf>,
}

impl Env {
    /// The real environment. `app_data_dir` is Tauri's app data folder (None: no cache is read or written).
    pub fn real(app_data_dir: Option<PathBuf>) -> Env {
        Env { sys: Arc::new(RealSys), app_data: app_data_dir }
    }

    fn var(&self, key: &str) -> Option<String> {
        self.sys.var(key)
    }

    fn read(&self, path: &Path) -> Option<String> {
        self.sys.read(path)
    }

    fn home(&self) -> Option<PathBuf> {
        let key = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
        self.var(key).or_else(|| self.var("HOME")).map(PathBuf::from)
    }

    /// `<claude dir>`: CLAUDE_CONFIG_DIR, else ~/.claude.
    fn claude_dir(&self) -> Option<PathBuf> {
        self.var("CLAUDE_CONFIG_DIR").map(PathBuf::from).or_else(|| self.home().map(|h| h.join(".claude")))
    }

    /// The first `name` on PATH (a file).
    #[allow(dead_code)] // used on Windows only
    fn which(&self, name: &str) -> Option<PathBuf> {
        let path = self.var("PATH")?;
        std::env::split_paths(&path).map(|d| d.join(name)).find(|p| self.sys.is_file(p))
    }

    fn cache_path(&self) -> Option<PathBuf> {
        self.app_data.as_ref().map(|d| d.join(CACHE_FILE))
    }
}

/// A Windows Store alias (`...\WindowsApps\python3.exe`): it opens the Store instead of running Python.
#[allow(dead_code)] // used on Windows (and by the tests)
fn is_store_alias(p: &Path) -> bool {
    p.to_string_lossy().replace('/', "\\").to_ascii_lowercase().contains("\\windowsapps\\")
}

/// The pythons to try, best first, without looking at the shell's PATH except where the plan says so (Windows).
fn pythons(env: &Env) -> Vec<PathBuf> {
    let mut out = Vec::new();
    #[cfg(windows)]
    {
        if let Some(local) = env.var("LOCALAPPDATA") {
            out.push(PathBuf::from(local).join(r"Programs\keepsake\python\python3.exe"));
        }
        for name in ["py.exe", "python3.exe"] {
            if let Some(p) = env.which(name).filter(|p| !is_store_alias(p)) {
                out.push(p);
            }
        }
    }
    #[cfg(target_os = "macos")]
    {
        // the order of installer/macos/postinstall
        for p in [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
        ] {
            out.push(PathBuf::from(p));
        }
        if env.sys.xcode_tools() {
            out.push(PathBuf::from("/usr/bin/python3"));
        }
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let _ = env;
        out.push(PathBuf::from("/usr/bin/python3"));
        out.push(PathBuf::from("/usr/local/bin/python3"));
    }
    out
}

/// mind.py from `<claude dir>/plugins/installed_plugins.json`: every `keepsake@<marketplace>` entry's first
/// installPath.
fn plugin_minds(env: &Env) -> Vec<PathBuf> {
    let Some(dir) = env.claude_dir() else { return Vec::new() };
    let Some(text) = env.read(&dir.join("plugins").join("installed_plugins.json")) else { return Vec::new() };
    let Ok(v) = serde_json::from_str::<Value>(&text) else { return Vec::new() };
    let Some(plugins) = v.get("plugins").and_then(Value::as_object) else { return Vec::new() };
    plugins
        .iter()
        .filter(|(k, _)| k.starts_with("keepsake@"))
        .filter_map(|(_, list)| list.get(0)?.get("installPath")?.as_str().map(|p| PathBuf::from(p).join("mind.py")))
        .collect()
}

/// mind.py where the keepsake installers put it.
fn installer_minds(env: &Env) -> Vec<PathBuf> {
    let mut out = Vec::new();
    #[cfg(target_os = "macos")]
    {
        let _ = env;
        out.push(PathBuf::from("/Library/Application Support/keepsake/plugin/mind.py"));
    }
    #[cfg(windows)]
    {
        if let Some(local) = env.var("LOCALAPPDATA") {
            out.push(PathBuf::from(local).join(r"Programs\keepsake\plugin\mind.py"));
        }
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    let _ = env;
    out
}

/// The (python, mind.py) pair cached after the last good run.
fn cached(env: &Env) -> Option<(PathBuf, PathBuf)> {
    let v: Value = serde_json::from_str(&env.read(&env.cache_path()?)?).ok()?;
    Some((PathBuf::from(v.get("python")?.as_str()?), PathBuf::from(v.get("mind")?.as_str()?)))
}

/// `KEEPSAKE_MIND` (+ `KEEPSAKE_PYTHON`, else the usual pythons): only in debug and `e2e` builds; release ignores it.
#[cfg(any(feature = "e2e", debug_assertions))]
fn env_override(env: &Env) -> Vec<(PathBuf, PathBuf)> {
    let Some(mind) = env.var("KEEPSAKE_MIND").map(PathBuf::from) else { return Vec::new() };
    match env.var("KEEPSAKE_PYTHON") {
        Some(py) => vec![(PathBuf::from(py), mind)],
        None => pythons(env).into_iter().map(|p| (p, mind.clone())).collect(),
    }
}

/// Every (python, mind.py) pair to try, in order: (1) KEEPSAKE_MIND (debug/e2e builds only; an `e2e` build uses
/// nothing else, R15), (2) installed_plugins.json, (3) installer locations, (4) the cached last good choice. Each
/// mind.py is paired with each python; nothing here runs Python (find does).
pub fn candidates(env: &Env) -> Vec<(PathBuf, PathBuf)> {
    let mut out: Vec<(PathBuf, PathBuf)> = Vec::new();
    #[cfg(any(feature = "e2e", debug_assertions))]
    out.extend(env_override(env));
    if cfg!(feature = "e2e") {
        return out; // a test build with a fake gate must never reach the real keepsake
    }
    let minds: Vec<PathBuf> = plugin_minds(env).into_iter().chain(installer_minds(env)).collect();
    if !minds.is_empty() {
        let pys = pythons(env);
        for m in &minds {
            for p in &pys {
                out.push((p.clone(), m.clone()));
            }
        }
    }
    out.extend(cached(env));
    let mut seen = std::collections::HashSet::new();
    out.retain(|pair| seen.insert(pair.clone()));
    out
}

/// The places discovery searches, whether or not anything is there (for Settings when nothing is found).
pub fn places(env: &Env) -> Vec<String> {
    let mut out = Vec::new();
    if cfg!(feature = "e2e") {
        out.push(match env.var("KEEPSAKE_MIND") {
            Some(m) => format!("KEEPSAKE_MIND={m}"),
            None => "KEEPSAKE_MIND (not set)".to_string(),
        });
        return out;
    }
    if let Some(dir) = env.claude_dir() {
        out.push(dir.join("plugins").join("installed_plugins.json").to_string_lossy().into_owned());
    }
    out.extend(installer_minds(env).iter().map(|p| p.to_string_lossy().into_owned()));
    out.extend(env.cache_path().map(|p| p.to_string_lossy().into_owned()));
    out
}

/// The first candidate whose `mind app version` answers contract 1. A discovered choice is cached for the next
/// start; one taken from KEEPSAKE_MIND never is, and an `e2e` build caches nothing (R15: a release build reading
/// the same app data folder must never pick up a fake).
pub fn find(env: &Env) -> Result<Keepsake, FindError> {
    let mut looked: Vec<String> = places(env);
    #[cfg(any(feature = "e2e", debug_assertions))]
    let from_env = env_override(env);
    #[cfg(not(any(feature = "e2e", debug_assertions)))]
    let from_env: Vec<(PathBuf, PathBuf)> = Vec::new();
    let mut contract: Option<u32> = None;
    let mut broken: Option<String> = None;
    for (python, mind) in candidates(env) {
        for p in [&mind, &python] {
            let s = p.to_string_lossy().into_owned();
            if !looked.contains(&s) {
                looked.push(s);
            }
        }
        if !env.sys.is_file(&python) || !env.sys.is_file(&mind) {
            continue;
        }
        let cache_ok = !cfg!(feature = "e2e") && !from_env.contains(&(python.clone(), mind.clone()));
        let mut k = Keepsake { python, mind, version: String::new() };
        match run(&k, "version", &json!({"v": crate::CONTRACT}), DEFAULT_TIMEOUT) {
            Ok(data) => match data.get("contract").and_then(Value::as_u64) {
                Some(c) if c == u64::from(crate::CONTRACT) => {
                    k.version = data.get("keepsake").and_then(Value::as_str).unwrap_or_default().to_string();
                    if cache_ok {
                        remember(env, &k);
                    }
                    return Ok(k);
                }
                c => {
                    contract.get_or_insert(c.map_or(0, |c| u32::try_from(c).unwrap_or(u32::MAX)));
                }
            },
            // mapp refuses a request in another contract with code "contract" and "... speaks contract N"
            Err(RunError::Refused { code, message }) if code == "contract" => {
                let n = message.rsplit(' ').next().and_then(|w| w.trim_end_matches('.').parse().ok());
                contract.get_or_insert(n.unwrap_or(0));
            }
            Err(e) => {
                broken.get_or_insert_with(|| format!("{}: {}", k.mind.display(), e.message()));
            }
        }
    }
    if let Some(found) = contract {
        return Err(FindError::Contract { found });
    }
    if let Some(e) = broken {
        return Err(FindError::Broken(e));
    }
    Err(FindError::NotFound(looked))
}

/// Cache the good choice (path strings only). A failure to write only costs a slower next start.
fn remember(env: &Env, k: &Keepsake) {
    if let Some(path) = env.cache_path() {
        let text = json!({"python": k.python.to_string_lossy(), "mind": k.mind.to_string_lossy()}).to_string();
        let _ = env.sys.write(&path, &text);
    }
}

/// The timeout for one call (R5): 20 s, 120 s for `fix`, 600 s when keepsake's own dialog waits for the person.
pub fn timeout_for(cmd: &str, req: &Value) -> Duration {
    if req.pointer("/confirmed/method").and_then(Value::as_str) == Some("keepsake_dialog") {
        DIALOG_TIMEOUT
    } else if cmd == "fix" {
        FIX_TIMEOUT
    } else {
        DEFAULT_TIMEOUT
    }
}

/// `python [-3] -X utf8 -I mind.py app <cmd>`, pipes on all three streams. `-I` makes Python ignore PYTHON*
/// variables, so `-X utf8` is what puts UTF-8 mode in effect; the two variables are still set for anything keepsake
/// starts without `-I`.
fn command(k: &Keepsake, cmd: &str) -> Command {
    let mut c = Command::new(&k.python);
    if k.python.file_name().is_some_and(|n| n.eq_ignore_ascii_case("py.exe")) {
        c.arg("-3"); // the Windows launcher: pick a Python 3
    }
    c.args(["-X", "utf8", "-I"])
        .arg(&k.mind)
        .arg("app")
        .arg(cmd)
        .env("PYTHONUTF8", "1")
        .env("PYTHONIOENCODING", "utf-8")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(CREATE_NO_WINDOW);
    }
    c
}

/// Run `python -X utf8 -I mind.py app <cmd>` with `req` on stdin; the answer's `data`, or why not. `cmd` must be in
/// READ/CHANGE (else nothing is spawned). The child inherits the app's environment (so a `CLAUDECODE` the app
/// inherited still makes keepsake refuse) plus PYTHONUTF8=1 and PYTHONIOENCODING=utf-8, and is killed after
/// `timeout`. stdout must be exactly one JSON object; its `ok` decides, whatever the exit code (R3).
pub fn run(k: &Keepsake, cmd: &str, req: &Value, timeout: Duration) -> Result<Value, RunError> {
    if !crate::READ.contains(&cmd) && !crate::CHANGE.contains(&cmd) {
        return Err(RunError::NotAllowed);
    }
    let body = serde_json::to_vec(req).map_err(|e| RunError::Spawn(format!("the request could not be encoded: {e}")))?;
    let mut child = command(k, cmd).spawn().map_err(|e| RunError::Spawn(e.to_string()))?;

    // stdin, stdout and stderr each on their own thread: no pipe can dead-lock the poll loop below.
    let mut stdin = child.stdin.take().expect("piped stdin");
    std::thread::spawn(move || {
        let _ = stdin.write_all(&body); // a child that exits early closes the pipe: its answer still decides
    });
    // The readers hand their bytes over channels, so waiting for them is bounded too: a helper keepsake started
    // can inherit stdout/stderr and keep them open after keepsake itself exits.
    let stdout = child.stdout.take().expect("piped stdout");
    let (out_tx, out_rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut buf = Vec::new();
        let r = stdout.take(MAX_OUTPUT + 1).read_to_end(&mut buf);
        let _ = out_tx.send(r.map(|_| buf).unwrap_or_default());
    });
    let stderr = child.stderr.take().expect("piped stderr");
    let (err_tx, err_rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut buf = Vec::new();
        let _ = stderr.take(MAX_OUTPUT).read_to_end(&mut buf);
        let _ = err_tx.send(buf);
    });

    let start = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if start.elapsed() >= timeout => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(RunError::Timeout); // reader threads end when the pipes close
            }
            Ok(None) => std::thread::sleep(POLL),
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(RunError::Spawn(e.to_string()));
            }
        }
    };
    let left = || timeout.saturating_sub(start.elapsed());
    let stdout: Vec<u8> = out_rx.recv_timeout(left()).map_err(|_| RunError::Timeout)?;
    // stderr is only for the local log: wait at most what is left of the timeout, then go on without it
    let stderr: Vec<u8> = err_rx.recv_timeout(left()).unwrap_or_default();
    let result = parse(&stdout, status.code());
    if matches!(result, Err(RunError::BadOutput(_))) {
        log_stderr(cmd, &stderr);
    }
    result
}

/// The last stderr line of a failed call, to the app's own stderr (a local log; never to the web view).
fn log_stderr(cmd: &str, stderr: &[u8]) {
    let text = String::from_utf8_lossy(stderr);
    if let Some(last) = text.lines().rev().find(|l| !l.trim().is_empty()) {
        let last: String = last.trim().chars().take(200).collect();
        eprintln!("keepsake app {cmd}: {last}");
    }
}

/// One `mind app` answer -> data, Refused, or BadOutput.
/// The BadOutput message names only what was wrong and the exit status: stderr may carry note text.
fn parse(stdout: &[u8], exit: Option<i32>) -> Result<Value, RunError> {
    let bad = |why: &str| {
        let exit = exit.map_or("killed".to_string(), |c| c.to_string());
        RunError::BadOutput(format!("keepsake's answer {why} (exit {exit})"))
    };
    if stdout.len() as u64 > MAX_OUTPUT {
        return Err(bad("is too long"));
    }
    // serde_json refuses trailing content, so two JSON lines are not one object
    let v: Value = serde_json::from_slice(stdout).map_err(|_| bad("is not one JSON object"))?;
    let Some(obj) = v.as_object() else { return Err(bad("is not one JSON object")) };
    match obj.get("ok").and_then(Value::as_bool) {
        Some(true) => obj.get("data").cloned().ok_or_else(|| bad("has no data")),
        Some(false) => {
            let e = obj.get("error");
            let code = e.and_then(|e| e.get("code")).and_then(Value::as_str);
            let message = e.and_then(|e| e.get("message")).and_then(Value::as_str).unwrap_or_default();
            match code {
                Some(code) if !code.is_empty() => {
                    Err(RunError::Refused { code: code.to_string(), message: message.to_string() })
                }
                _ => Err(bad("has no error code")),
            }
        }
        None => Err(bad("has no ok field")),
    }
}

#[cfg(test)]
mod tests_support {
    //! The fake world for discovery tests: variables and files in maps; `~` is the fake home.
    use super::*;
    use std::collections::HashMap;
    use std::sync::Mutex;

    pub const FAKE_HOME: &str = if cfg!(windows) { r"C:\Users\someone" } else { "/home/someone" };

    #[derive(Default)]
    pub struct FakeSys {
        pub vars: Mutex<HashMap<String, String>>,
        pub files: Mutex<HashMap<PathBuf, String>>,
        pub xcode: Mutex<bool>,
    }

    impl Sys for FakeSys {
        fn var(&self, key: &str) -> Option<String> {
            self.vars.lock().unwrap().get(key).cloned()
        }
        fn read(&self, path: &Path) -> Option<String> {
            self.files.lock().unwrap().get(path).cloned()
        }
        fn write(&self, path: &Path, text: &str) -> std::io::Result<()> {
            self.files.lock().unwrap().insert(path.to_path_buf(), text.to_string());
            Ok(())
        }
        fn is_file(&self, path: &Path) -> bool {
            self.files.lock().unwrap().contains_key(path)
        }
        fn xcode_tools(&self) -> bool {
            *self.xcode.lock().unwrap()
        }
        fn fake(&self) -> Option<&FakeSys> {
            Some(self)
        }
    }

    fn expand(path: &str) -> PathBuf {
        match path.strip_prefix("~/") {
            Some(rest) => PathBuf::from(FAKE_HOME).join(rest),
            None => PathBuf::from(path),
        }
    }

    impl Env {
        pub fn fake() -> Env {
            let sys = FakeSys::default();
            sys.vars.lock().unwrap().insert(if cfg!(windows) { "USERPROFILE" } else { "HOME" }.into(), FAKE_HOME.into());
            if cfg!(windows) {
                sys.vars.lock().unwrap().insert("LOCALAPPDATA".into(), format!(r"{FAKE_HOME}\AppData\Local"));
            }
            Env { sys: Arc::new(sys), app_data: None }
        }
        fn f(&self) -> &FakeSys {
            self.sys.fake().expect("a fake Env")
        }
        pub fn with_file(self, path: &str, text: &str) -> Env {
            self.f().files.lock().unwrap().insert(expand(path), text.to_string());
            self
        }
        pub fn with_var(self, key: &str, value: &str) -> Env {
            self.f().vars.lock().unwrap().insert(key.to_string(), value.to_string());
            self
        }
        pub fn without_path(self) -> Env {
            self.f().vars.lock().unwrap().remove("PATH");
            self
        }
        #[allow(dead_code)]
        pub fn with_path_python(self, python: &str) -> Env {
            let dir = Path::new(python).parent().expect("a folder").to_string_lossy().into_owned();
            self.with_var("PATH", &dir).with_file(python, "")
        }
        #[allow(dead_code)]
        pub fn with_xcode_tools(self) -> Env {
            *self.f().xcode.lock().unwrap() = true;
            self
        }
        pub fn with_app_data(mut self, dir: &str) -> Env {
            self.app_data = Some(PathBuf::from(dir));
            self
        }
        pub fn clone_with_app_data(&self, dir: &str) -> Env {
            self.clone().with_app_data(dir)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::time::Instant;

    fn secs(n: u64) -> Duration {
        Duration::from_secs(n)
    }

    /// A real `python3` for the tests that spawn the fixture (none: those tests print why and return).
    fn system_python() -> Option<PathBuf> {
        let path = std::env::var_os("PATH")?;
        let names: &[&str] = if cfg!(windows) { &["python3.exe", "python.exe"] } else { &["python3"] };
        for name in names {
            for dir in std::env::split_paths(&path) {
                let p = dir.join(name);
                if p.is_file() && !is_store_alias(&p) {
                    return Some(p);
                }
            }
        }
        None
    }

    /// A keepsake that is app/tests/fixtures/fake_mind.py in mode `mode`, plus a fake Env whose KEEPSAKE_MIND
    /// points at it. Derefs to the Keepsake, so `run(&fake(..), ..)` works.
    struct Fake {
        #[allow(dead_code)] // read only by the find() tests, which a release build skips
        env: Env,
        k: Keepsake,
        dir: PathBuf,
    }

    impl std::ops::Deref for Fake {
        type Target = Keepsake;
        fn deref(&self) -> &Keepsake {
            &self.k
        }
    }

    impl Drop for Fake {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.dir);
        }
    }

    fn fake(mode: &str) -> Fake {
        fake_with(mode, true)
    }

    /// The fake reached through KEEPSAKE_MIND (`via_env`) or only through a cached choice in app data "/data"
    /// (with a stale extra key, so a rewrite of the cache shows).
    fn fake_with(mode: &str, via_env: bool) -> Fake {
        let python = system_python().expect("these tests need python3 on PATH (CI has it)");
        static N: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
        let n = N.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        let dir = std::env::temp_dir().join(format!("keepsake-app-test-{}-{n}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let target = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/fake_mind.py");
        // `python -I` ignores PYTHON* variables but not os.environ: the stub picks the mode, then runs the fixture.
        let stub = format!(
            "import os, runpy\nos.environ['FAKE_MIND_MODE'] = {mode:?}\nrunpy.run_path({:?}, run_name='__main__')\n",
            target.to_string_lossy()
        );
        let mind = dir.join("mind.py");
        std::fs::write(&mind, stub).unwrap();
        let env = Env::fake().with_file(&mind.to_string_lossy(), "").with_file(&python.to_string_lossy(), "");
        let env = if via_env {
            env.with_var("KEEPSAKE_MIND", &mind.to_string_lossy()).with_var("KEEPSAKE_PYTHON", &python.to_string_lossy())
        } else {
            let cache = json!({"python": python.to_string_lossy(), "mind": mind.to_string_lossy(), "stale": 1});
            env.with_app_data("/data").with_file("/data/keepsake.json", &cache.to_string())
        };
        Fake { env, k: Keepsake { python, mind, version: String::new() }, dir }
    }

    /// Skip a spawning test (with a message) on a machine with no python3.
    macro_rules! need_python {
        () => {
            if system_python().is_none() {
                eprintln!("skipped: no python3 on PATH");
                return;
            }
        };
    }

    // ---- discovery (Review Focus 2) ----

    #[cfg(not(feature = "e2e"))] // an e2e build discovers nothing (R15)
    #[test]
    fn prefers_installed_plugins_json() {
        let e = Env::fake()
            .with_file(
                "~/.claude/plugins/installed_plugins.json",
                r#"{"version":2,"plugins":{"keepsake@market":[{"installPath":"/x/keepsake/1.0"}]}}"#,
            )
            .with_file("/Library/Application Support/keepsake/plugin/mind.py", "");
        assert_eq!(candidates(&e)[0].1, PathBuf::from("/x/keepsake/1.0/mind.py"));
    }

    #[cfg(not(feature = "e2e"))] // an e2e build discovers nothing (R15)
    #[test]
    fn honours_claude_config_dir() {
        let e = Env::fake()
            .with_var("CLAUDE_CONFIG_DIR", "/c")
            .with_file(
                "/c/plugins/installed_plugins.json",
                r#"{"version":2,"plugins":{"keepsake@m":[{"installPath":"/from-config-dir"}]}}"#,
            )
            .with_file(
                "~/.claude/plugins/installed_plugins.json",
                r#"{"version":2,"plugins":{"keepsake@m":[{"installPath":"/from-home"}]}}"#,
            );
        let c = candidates(&e);
        assert_eq!(c[0].1, PathBuf::from("/from-config-dir/mind.py"));
        assert!(c.iter().all(|(_, m)| !m.starts_with("/from-home")), "~/.claude is not read when CLAUDE_CONFIG_DIR is set");
    }

    #[cfg(not(feature = "e2e"))] // an e2e build discovers nothing (R15)
    #[test]
    fn other_plugins_are_ignored() {
        let e = Env::fake().with_file(
            "~/.claude/plugins/installed_plugins.json",
            r#"{"version":2,"plugins":{"keepsakes@m":[{"installPath":"/no"}],"other@m":[{"installPath":"/no2"}]}}"#,
        );
        assert!(candidates(&e).iter().all(|(_, m)| !m.starts_with("/no")));
    }

    #[cfg(not(feature = "e2e"))] // an e2e build discovers nothing (R15)
    #[test]
    fn installer_then_cache_order() {
        let e = Env::fake()
            .with_app_data("/data")
            .with_file("/data/keepsake.json", r#"{"python":"/cached/python3","mind":"/cached/mind.py"}"#);
        let c = candidates(&e);
        let last = c.last().unwrap();
        assert_eq!(last, &(PathBuf::from("/cached/python3"), PathBuf::from("/cached/mind.py")));
        if cfg!(any(target_os = "macos", windows)) {
            let installer = c.iter().position(|(_, m)| m.ends_with("keepsake/plugin/mind.py")).expect("installer place");
            assert!(installer < c.len() - 1);
        }
    }

    #[cfg(all(windows, not(feature = "e2e")))]
    #[test]
    fn skips_windows_store_alias() {
        let e = Env::fake()
            .with_path_python(r"C:\Users\u\AppData\Local\Microsoft\WindowsApps\python3.exe")
            .with_file(r"C:\Users\someone\AppData\Local\Programs\keepsake\plugin\mind.py", "");
        assert!(!candidates(&e).is_empty(), "pairs are formed, so the check below is not vacuous");
        assert!(candidates(&e).iter().all(|(p, _)| !p.to_string_lossy().contains("WindowsApps")));
    }

    #[cfg(all(target_os = "macos", not(feature = "e2e")))]
    #[test]
    fn finds_python_without_shell_path() {
        // a login-started GUI app has no Homebrew on PATH
        let e = Env::fake()
            .without_path()
            .with_file("/opt/homebrew/bin/python3", "")
            .with_file("/Library/Application Support/keepsake/plugin/mind.py", "");
        assert_eq!(candidates(&e)[0].0, PathBuf::from("/opt/homebrew/bin/python3"));
    }

    #[cfg(all(target_os = "macos", not(feature = "e2e")))]
    #[test]
    fn apple_python_only_with_command_line_tools() {
        let without = Env::fake().with_file("/usr/bin/python3", "");
        assert!(candidates(&without).iter().all(|(p, _)| p != Path::new("/usr/bin/python3")));
        let with = Env::fake().with_file("/usr/bin/python3", "").with_xcode_tools();
        assert!(candidates(&with).iter().any(|(p, _)| p == Path::new("/usr/bin/python3")));
    }

    #[cfg(any(feature = "e2e", debug_assertions))] // find() reaches the fake only through KEEPSAKE_MIND
    #[test]
    fn rejects_contract_mismatch() {
        need_python!();
        let k = fake("contract2");
        assert!(matches!(find(&k.env), Err(FindError::Contract { found: 2 })));
    }

    #[cfg(any(feature = "e2e", debug_assertions))] // find() reaches the fake only through KEEPSAKE_MIND
    #[test]
    fn keepsake_mind_choice_is_never_cached() {
        // R15: a debug/e2e build that used the fake must not leave it in app data for a release build to read
        need_python!();
        let f = fake("ok");
        let env = f.env.clone_with_app_data("/data");
        let k = find(&env).expect("the fake answers contract 1");
        assert_eq!(k.version, "0.0.0-fake");
        assert_eq!(k.mind, f.mind);
        assert_eq!(env.read(Path::new("/data/keepsake.json")), None);
    }

    #[cfg(not(feature = "e2e"))] // an e2e build reads no cache (R15)
    #[test]
    fn found_choice_is_cached() {
        need_python!();
        let f = fake_with("ok", false);
        let k = find(&f.env).expect("the cached fake answers contract 1");
        assert_eq!(k.mind, f.mind);
        let cached: serde_json::Value = serde_json::from_str(&f.env.read(Path::new("/data/keepsake.json")).unwrap()).unwrap();
        assert_eq!(cached["mind"], f.mind.to_string_lossy().as_ref());
        assert_eq!(cached.as_object().unwrap().len(), 2, "rewritten, path strings only");
    }

    #[test]
    fn nothing_found_lists_where_it_looked() {
        let e = Env::fake();
        match find(&e) {
            Err(FindError::NotFound(looked)) => {
                // Settings shows these even when none of them exists (Linux has no installer place)
                assert!(!looked.is_empty());
                if cfg!(feature = "e2e") {
                    assert!(looked.iter().any(|s| s.contains("KEEPSAKE_MIND")));
                } else {
                    assert!(looked.iter().any(|s| s.ends_with("installed_plugins.json")), "{looked:?}");
                }
            }
            other => panic!("expected NotFound, got {other:?}"),
        }
    }

    #[cfg(feature = "e2e")]
    #[test]
    fn e2e_build_uses_only_keepsake_mind() {
        // R15: a test build with a fake gate must never find the real keepsake
        let e = Env::fake()
            .with_file(
                "~/.claude/plugins/installed_plugins.json",
                r#"{"version":2,"plugins":{"keepsake@m":[{"installPath":"/real"}]}}"#,
            )
            .with_file("/Library/Application Support/keepsake/plugin/mind.py", "");
        assert!(candidates(&e).is_empty());
        assert!(matches!(find(&e), Err(FindError::NotFound(_))));
        let e = e.with_var("KEEPSAKE_MIND", "/fake/mind.py");
        assert!(candidates(&e).iter().all(|(_, m)| m == Path::new("/fake/mind.py")));
    }

    #[cfg(all(debug_assertions, not(feature = "e2e")))]
    #[test]
    fn debug_build_tries_keepsake_mind_first() {
        let e = Env::fake()
            .with_var("KEEPSAKE_MIND", "/fake/mind.py")
            .with_var("KEEPSAKE_PYTHON", "/fake/python3")
            .with_file(
                "~/.claude/plugins/installed_plugins.json",
                r#"{"version":2,"plugins":{"keepsake@m":[{"installPath":"/real"}]}}"#,
            );
        assert_eq!(candidates(&e)[0], (PathBuf::from("/fake/python3"), PathBuf::from("/fake/mind.py")));
    }

    #[cfg(not(any(feature = "e2e", debug_assertions)))]
    #[test]
    fn release_build_ignores_keepsake_mind() {
        // R15: a release build never takes keepsake from the environment (CI: cargo test --release)
        let e = Env::fake().with_var("KEEPSAKE_MIND", "/fake/mind.py").with_var("KEEPSAKE_PYTHON", "/fake/python3");
        assert!(candidates(&e).iter().all(|(p, m)| m != Path::new("/fake/mind.py") && p != Path::new("/fake/python3")));
    }

    // ---- running (Review Focus 3) ----

    #[test]
    fn answers_data() {
        need_python!();
        let out = run(&fake("ok"), "counts", &json!({"v":1}), secs(5)).unwrap();
        assert_eq!(out["rules"], 2);
    }

    #[test]
    fn sets_utf8_env() {
        need_python!();
        let out = run(&fake("echo_env"), "version", &json!({"v":1}), secs(5)).unwrap();
        assert_eq!(out["PYTHONUTF8"], "1");
        assert_eq!(out["PYTHONIOENCODING"], "utf-8");
        assert_eq!(out["_utf8_mode"], 1, "-X utf8: UTF-8 is in effect although -I ignores PYTHONUTF8");
        assert_eq!(out["_isolated"], 1);
    }

    #[test]
    fn command_line_is_utf8_isolated_mind_app_cmd() {
        let k = Keepsake { python: PathBuf::from("python3"), mind: PathBuf::from("/m/mind.py"), version: String::new() };
        let c = command(&k, "counts");
        let args: Vec<String> = c.get_args().map(|a| a.to_string_lossy().into_owned()).collect();
        assert_eq!(args, ["-X", "utf8", "-I", "/m/mind.py", "app", "counts"]);
        let k = Keepsake { python: PathBuf::from("py.exe"), ..k };
        assert_eq!(command(&k, "counts").get_args().next().unwrap(), "-3");
    }

    #[test]
    fn bad_output_keeps_stderr_out_of_the_message() {
        // stderr may carry anything (a traceback with note text): the web view gets code + exit status only
        need_python!();
        match run(&fake("junk"), "counts", &json!({"v":1}), secs(5)) {
            Err(e @ RunError::BadOutput(_)) => {
                let shown = serde_json::to_value(&e).unwrap().to_string();
                assert!(!shown.contains("STDERR-SECRET"), "{shown}");
                assert!(shown.contains("exit 1"), "{shown}");
            }
            other => panic!("expected BadOutput, got {other:?}"),
        }
    }

    #[test]
    fn helper_holding_stdout_cannot_hang_the_call() {
        // keepsake exits but a helper it started keeps stdout open: the call still ends by the timeout
        need_python!();
        let t = Instant::now();
        let r = run(&fake("helper"), "counts", &json!({"v":1}), secs(1));
        assert!(t.elapsed() < secs(3), "took {:?}", t.elapsed());
        if cfg!(unix) {
            assert!(matches!(r, Err(RunError::Timeout)), "{r:?}");
        }
    }

    #[test]
    fn keeps_the_inherited_env() {
        // a CLAUDECODE the app inherited must still reach keepsake (so it keeps refusing); PATH stands in for it
        need_python!();
        let out = run(&fake("echo_env"), "version", &json!({"v":1}), secs(5)).unwrap();
        assert_eq!(out["PATH"], std::env::var("PATH").unwrap().as_str());
    }

    #[test]
    fn timeout_kills_child() {
        need_python!();
        let t = Instant::now();
        assert!(matches!(run(&fake("sleep"), "counts", &json!({"v":1}), secs(1)), Err(RunError::Timeout)));
        assert!(t.elapsed() < secs(3));
    }

    #[test]
    fn non_json_stdout_is_an_error() {
        need_python!();
        assert!(matches!(run(&fake("junk"), "counts", &json!({"v":1}), secs(5)), Err(RunError::BadOutput(_))));
    }

    #[test]
    fn two_json_lines_are_an_error() {
        need_python!();
        assert!(matches!(run(&fake("two_lines"), "counts", &json!({"v":1}), secs(5)), Err(RunError::BadOutput(_))));
    }

    #[test]
    fn refusal_carries_code() {
        // R3: the fake exits 1 with a valid envelope; the envelope wins over the exit code
        need_python!();
        assert!(matches!(
            run(&fake("refuse_note_changed"), "approve", &json!({"v":1}), secs(5)),
            Err(RunError::Refused { ref code, .. }) if code == "note_changed"
        ));
    }

    #[test]
    fn unknown_command_never_spawns() {
        let k = Keepsake { python: PathBuf::from("/no/such/python"), mind: PathBuf::from("/no/mind.py"), version: String::new() };
        assert!(matches!(run(&k, "rm", &json!({}), secs(5)), Err(RunError::NotAllowed)));
        assert!(matches!(run(&k, "app", &json!({}), secs(5)), Err(RunError::NotAllowed)));
        // an allowed command with a missing python fails at spawn, proving the check above ran first
        assert!(matches!(run(&k, "counts", &json!({"v":1}), secs(5)), Err(RunError::Spawn(_))));
    }

    #[test]
    fn errors_serialise_as_code_and_message() {
        let v = serde_json::to_value(RunError::Timeout).unwrap();
        assert_eq!(v["code"], "timeout");
        assert!(v["message"].is_string());
        let v = serde_json::to_value(RunError::Refused { code: "note_changed".into(), message: "m".into() }).unwrap();
        assert_eq!(v, json!({"code": "note_changed", "message": "m"}));
        for (e, code) in [
            (RunError::NotAllowed, "not_allowed"),
            (RunError::Spawn("x".into()), "spawn"),
            (RunError::BadOutput("x".into()), "bad_output"),
        ] {
            assert_eq!(serde_json::to_value(e).unwrap()["code"], code);
        }
        let v = serde_json::to_value(FindError::NotFound(vec!["/a".into()])).unwrap();
        assert_eq!(v["code"], "not_found_keepsake");
    }

    #[test]
    fn timeouts_per_call() {
        // R5: 20 s reads and in-app changes, 120 s fix, 600 s while keepsake's own dialog waits for the person
        assert_eq!(timeout_for("counts", &json!({"v":1})), secs(20));
        assert_eq!(timeout_for("reject", &json!({"v":1,"confirmed":{"method":"in_app"}})), secs(20));
        assert_eq!(timeout_for("fix", &json!({"v":1})), secs(120));
        assert_eq!(timeout_for("approve", &json!({"v":1,"confirmed":{"method":"keepsake_dialog"}})), secs(600));
    }

    #[cfg(windows)]
    #[test]
    fn no_window_flag_on_windows() {
        assert_eq!(super::CREATE_NO_WINDOW, 0x0800_0000);
    }
}
