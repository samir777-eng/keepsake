//! macOS strong gate: Touch ID, or the login password when there is no Touch ID (tauri-plugin-biometric 2.5 with
//! `allow_device_credential`, i.e. LAPolicy::DeviceOwnerAuthentication). Called from Rust only: the web view has no
//! biometric permission. Blocking (the plugin waits for LocalAuthentication's reply): off the main thread.

use super::{Method, Outcome};
use tauri_plugin_biometric::{AuthOptions, BiometricExt, Error};

pub fn verify(window: &tauri::WebviewWindow, reason: &str) -> Outcome {
    let b = window.biometric();
    // R21: the plugin does not say which factor was used; biometry available -> "biometric", else "password"
    let biometry = b.status().map(|s| s.is_available).unwrap_or(false);
    let options = AuthOptions { allow_device_credential: true, ..Default::default() };
    match b.authenticate(reason.to_string(), options) {
        Ok(()) => Outcome::Passed(if biometry { Method::Biometric } else { Method::Password }),
        Err(Error::AuthenticationFailed { code, .. }) => outcome_of_code(code.as_deref()),
        Err(_) => Outcome::Unavailable,
    }
}

/// A failed or cancelled check never falls back to keepsake's (weaker) dialog; only "this Mac cannot ask" does.
pub fn outcome_of_code(code: Option<&str>) -> Outcome {
    match code {
        Some("passcodeNotSet" | "biometryNotAvailable" | "notInteractive" | "invalidContext") => Outcome::Unavailable,
        _ => Outcome::Cancelled,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn failures_cancel_and_only_a_missing_gate_falls_back() {
        for code in [None, Some("userCancel"), Some("systemCancel"), Some("appCancel"), Some("authenticationFailed"),
            Some("userFallback"), Some("biometryLockout"), Some("somethingNew")] {
            assert_eq!(outcome_of_code(code), Outcome::Cancelled, "{code:?}");
        }
        for code in ["passcodeNotSet", "biometryNotAvailable", "notInteractive", "invalidContext"] {
            assert_eq!(outcome_of_code(Some(code)), Outcome::Unavailable, "{code}");
        }
    }
}
