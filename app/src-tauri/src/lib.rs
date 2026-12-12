//! keepsake desktop app: a window and tray over keepsake's `mind app` JSON contract (mapp.py). The app never reads
//! or writes notes itself; every read and change goes through `mind app`.

// R15 tripwire: the `e2e` feature carries a fake confirmation and reads KEEPSAKE_MIND; it exists only in debug builds.
#[cfg(all(feature = "e2e", not(debug_assertions)))]
compile_error!("the e2e feature must never be in a release build: it carries a fake confirmation (R15)");

pub mod commands;
pub mod gate;
pub mod keepsake;
pub mod tray;

/// The `mind app` contract version this app speaks (mapp.CONTRACT).
pub const CONTRACT: u32 = 1;

/// Commands the web view may read through Rust (mapp.READ; checked against mapp.py in tests).
pub const READ: [&str; 11] = [
    "version", "counts", "rules", "changed", "inbox", "notes", "search", "note", "preview", "settings", "health",
];

/// Commands that change something (mapp.CHANGE; checked against mapp.py in tests).
pub const CHANGE: [&str; 9] = [
    "approve", "reject", "inbox-keep", "inbox-drop", "undo", "edit", "delete", "settings-set", "fix",
];

/// Changes keepsake always gates with a strong method (mapp.GATES entries equal to STRONG). `edit` and
/// `settings-set` tighten to strong at run time inside keepsake and are not listed here.
pub const ALWAYS_STRONG: [&str; 2] = ["approve", "inbox-keep"];

/// What this launch is for, from its arguments.
#[derive(Debug, PartialEq, Eq)]
pub enum Launch {
    /// `--self-test`: print keepsake's version and counts, exit (installer CI). No window, no tray.
    SelfTest,
    /// `--disable-autostart`: stop starting at login, exit (the uninstallers call it).
    DisableAutostart,
    /// The app; `hidden` when started at login (`--hidden`): tray only until the person opens the window.
    App { hidden: bool },
}

pub fn launch(args: &[String]) -> Launch {
    let flags = args.get(1..).unwrap_or_default();
    let has = |f: &str| flags.iter().any(|a| a == f);
    if has("--self-test") {
        Launch::SelfTest
    } else if has("--disable-autostart") {
        Launch::DisableAutostart
    } else {
        Launch::App { hidden: has("--hidden") }
    }
}

/// `app_data_dir/first-run` absent: the first launch turns start at login on (spec: on by default), then Settings
/// owns it. Debug and e2e builds never register themselves at login.
fn first_run(app: &tauri::AppHandle) {
    use tauri::Manager;
    use tauri_plugin_autostart::ManagerExt;
    if cfg!(any(debug_assertions, feature = "e2e")) {
        return;
    }
    let Ok(dir) = app.path().app_data_dir() else { return };
    let marker = dir.join("first-run");
    if marker.exists() {
        return;
    }
    match app.autolaunch().enable() {
        // Written only after it worked, so a failed first try is tried again at the next launch.
        Ok(()) => {
            let _ = std::fs::create_dir_all(&dir).and_then(|_| std::fs::write(&marker, b""));
        }
        Err(e) => eprintln!("keepsake app: could not start at login ({e})"),
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let args: Vec<String> = std::env::args().collect();
    let mode = launch(&args);
    if mode == Launch::SelfTest {
        std::process::exit(tray::self_test_main());
    }
    let mut builder = tauri::Builder::default();
    // First, so a second launch hands over to the running app (shows its window) and exits. Skipped for
    // --disable-autostart, which must act even while the app runs (the uninstaller calls it).
    if mode != Launch::DisableAutostart {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            if launch(&argv) == (Launch::App { hidden: false }) {
                tray::show_window(app);
            }
        }));
    }
    // Notifications and start at login are called from Rust only: no web view permission is granted for them.
    builder = builder
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_autostart::init(tauri_plugin_autostart::MacosLauncher::LaunchAgent, Some(vec!["--hidden"])));
    // Touch ID / login password, called from Rust only (gate/macos.rs): no web view permission is granted for it.
    #[cfg(target_os = "macos")]
    let builder = builder.plugin(tauri_plugin_biometric::init());
    builder
        .invoke_handler(tauri::generate_handler![
            commands::read,
            commands::act,
            commands::where_is_keepsake,
            commands::look_again,
            commands::start_at_login,
            commands::set_start_at_login
        ])
        .on_window_event(|window, event| {
            use tauri::Manager;
            match event {
            // Closing hides to the tray; Quit is only in the tray menu.
            tauri::WindowEvent::CloseRequested { api, .. } => {
                api.prevent_close();
                let _ = window.hide();
                poke(window.app_handle()); // Windows: the taskbar overlay goes with the window
            }
            tauri::WindowEvent::Focused(true) => poke(window.app_handle()),
            _ => {}
            }
        })
        .setup(move |app| {
            use tauri::Manager;
            if mode == Launch::DisableAutostart {
                use tauri_plugin_autostart::ManagerExt;
                let code = match app.autolaunch().disable() {
                    Ok(()) => 0,
                    Err(e) => {
                        eprintln!("keepsake app: could not stop starting at login ({e})");
                        1
                    }
                };
                std::process::exit(code);
            }
            // A menu-bar app: no Dock icon; the window still opens from the menu-bar item.
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);
            // Look for keepsake now, off the main thread; a read that comes first waits for this one search.
            let state = commands::AppState::new(keepsake::Env::real(app.path().app_data_dir().ok()));
            let finder = state.finder.clone();
            std::thread::spawn(move || {
                let _ = finder.get();
            });
            app.manage(state);
            first_run(app.handle());
            tray::start(app.handle())?;
            // The window is created hidden (tauri.conf.json); started at login (--hidden) it stays in the tray.
            if mode == (Launch::App { hidden: false }) {
                if let Some(w) = app.get_webview_window("main") {
                    w.show()?;
                }
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running the keepsake app");
}

fn poke(app: &tauri::AppHandle) {
    use tauri::Manager;
    if let Some(p) = app.try_state::<tray::Poke>() {
        p.poke();
    }
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeSet;

    const MAPP: &str = include_str!("../../../mapp.py");

    /// The quoted names of mapp.py's one-line tuple `NAME = ("a", "b", ...)`.
    fn py_tuple(name: &str) -> Vec<String> {
        let start = format!("{name} = (");
        let line = MAPP.lines().find(|l| l.starts_with(&start)).unwrap_or_else(|| panic!("mapp.py has no {name}"));
        let body = &line[start.len()..line.find(')').expect("one-line tuple")];
        body.split(',').map(|s| s.trim().trim_matches('"').to_string()).filter(|s| !s.is_empty()).collect()
    }

    /// The commands whose mapp.GATES value is exactly STRONG.
    fn py_always_strong() -> BTreeSet<String> {
        let start = MAPP.find("\nGATES = {").expect("mapp.py has GATES") + 1;
        let body = &MAPP[start..start + MAPP[start..].find('}').expect("GATES closes")];
        body.split(',')
            .filter_map(|kv| kv.split_once(':'))
            .filter(|(_, v)| v.trim() == "STRONG")
            .map(|(k, _)| k.trim().trim_start_matches("GATES = {").trim().trim_matches('"').to_string())
            .collect()
    }

    fn args(a: &[&str]) -> Vec<String> {
        a.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn launch_reads_the_flags() {
        use super::{launch, Launch};
        assert_eq!(launch(&args(&["keepsake"])), Launch::App { hidden: false });
        assert_eq!(launch(&args(&["keepsake", "--hidden"])), Launch::App { hidden: true });
        assert_eq!(launch(&args(&["keepsake", "--self-test"])), Launch::SelfTest);
        assert_eq!(launch(&args(&["keepsake", "--disable-autostart"])), Launch::DisableAutostart);
        assert_eq!(launch(&args(&["keepsake", "--hidden", "--disable-autostart"])), Launch::DisableAutostart);
        // the program name itself is never a flag
        assert_eq!(launch(&args(&["--self-test"])), Launch::App { hidden: false });
        assert_eq!(launch(&[]), Launch::App { hidden: false });
    }

    #[test]
    fn contract_version_constant() {
        assert_eq!(super::CONTRACT, 1);
        assert!(MAPP.lines().any(|l| l == format!("CONTRACT = {}", super::CONTRACT)));
    }

    #[test]
    fn allow_lists_match_mapp() {
        assert_eq!(super::READ.to_vec(), py_tuple("READ"));
        assert_eq!(super::CHANGE.to_vec(), py_tuple("CHANGE"));
    }

    #[test]
    fn always_strong_matches_mapp_gates() {
        let ours: BTreeSet<String> = super::ALWAYS_STRONG.iter().map(|s| s.to_string()).collect();
        assert_eq!(ours, py_always_strong());
        assert_eq!(ours, BTreeSet::from(["approve".to_string(), "inbox-keep".to_string()]));
    }
}
