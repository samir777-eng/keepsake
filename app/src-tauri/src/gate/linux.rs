//! Linux strong gate: polkit asks for the person's own password (`pkcheck`, action io.github.keepsake.app.approve,
//! `auth_self`, installed by the .deb). polkit shows the action's fixed message, not keepsake's reason. Blocking:
//! off the main thread. The parsing and exit-code table are compiled everywhere so the Mac runs their tests.

use super::{Method, Outcome};

/// Where the .deb installs the policy; without it polkit does not know the action.
pub const POLICY_FILE: &str = "/usr/share/polkit-1/actions/io.github.keepsake.app.policy";
/// pkcheck by absolute path (a GUI-started app's PATH is not trusted to find it).
pub const PKCHECK: &str = "/usr/bin/pkcheck";

/// pkcheck's exit code (man pkcheck): 0 authorized; 1 not authorized; 2 no authentication agent (or no
/// interaction allowed); 3 dismissed by the person; 126 malformed options; 127 error. A failed or dismissed check
/// cancels (never a fall-back to keepsake's weaker dialog); "cannot ask" is Unavailable.
pub fn outcome_of(code: Option<i32>) -> Outcome {
    match code {
        Some(0) => Outcome::Passed(Method::Password),
        Some(1) | Some(3) => Outcome::Cancelled,
        _ => Outcome::Unavailable,
    }
}

/// `pid,pid-start-time,uid` for `--process`: the man page's race-free form ("new code should always use" it).
/// start-time is field 22 of /proc/self/stat (the fields after the `)` closing the command name start at field 3);
/// uid is the real uid, the first number of the `Uid:` line of /proc/self/status.
pub fn process_arg(pid: u32, stat: &str, status: &str) -> Option<String> {
    let rest = &stat[stat.rfind(')')? + 1..];
    let start: u64 = rest.split_whitespace().nth(19)?.parse().ok()?;
    let uid: u32 = status.lines().find_map(|l| l.strip_prefix("Uid:"))?.split_whitespace().next()?.parse().ok()?;
    Some(format!("{pid},{start},{uid}"))
}

#[cfg(target_os = "linux")]
pub fn verify(_reason: &str) -> Outcome {
    use std::process::{Command, Stdio};
    if !std::path::Path::new(POLICY_FILE).is_file() || !std::path::Path::new(PKCHECK).is_file() {
        return Outcome::Unavailable;
    }
    let (Ok(stat), Ok(status)) = (std::fs::read_to_string("/proc/self/stat"), std::fs::read_to_string("/proc/self/status"))
    else {
        return Outcome::Unavailable;
    };
    let Some(process) = process_arg(std::process::id(), &stat, &status) else {
        return Outcome::Unavailable;
    };
    let run = Command::new(PKCHECK)
        .args(["--action-id", super::POLKIT_ACTION, "--process", &process, "--allow-user-interaction"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
    match run {
        Ok(s) => outcome_of(s.code()),
        Err(_) => Outcome::Unavailable,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pkcheck_exit_codes() {
        assert_eq!(outcome_of(Some(0)), Outcome::Passed(Method::Password));
        assert_eq!(outcome_of(Some(1)), Outcome::Cancelled);
        assert_eq!(outcome_of(Some(3)), Outcome::Cancelled);
        for c in [Some(2), Some(126), Some(127), Some(42), None] {
            assert_eq!(outcome_of(c), Outcome::Unavailable, "{c:?}");
        }
    }

    #[test]
    fn process_arg_reads_start_time_and_real_uid() {
        // a command name with spaces and a ")" inside: split after the LAST ")"
        let stat = "4242 (keepsake (app) x) S 1 4242 4242 0 -1 4194560 100 0 0 0 5 3 0 0 20 0 9 0 777123 1000 50";
        let status = "Name:\tkeepsake-app\nUid:\t1000\t1000\t1000\t1000\nGid:\t1000\n";
        assert_eq!(process_arg(4242, stat, status).as_deref(), Some("4242,777123,1000"));
        assert_eq!(process_arg(1, "no paren here", status), None);
        assert_eq!(process_arg(1, "1 (x) S 1", status), None, "too few fields");
        assert_eq!(process_arg(4242, stat, "Name:\tx\n"), None, "no Uid line");
    }
}
