//! Windows strong gate: Windows Hello (face, fingerprint or PIN) in front of the app's window, through
//! IUserConsentVerifierInterop::RequestVerificationForWindowAsync (windows 0.62). Blocking (`.join()`): off the UI
//! thread. This file is compiled only on Windows (CI).

use super::{Method, Outcome};
use ::windows::core::{factory, HSTRING};
use ::windows::Security::Credentials::UI::{
    UserConsentVerificationResult, UserConsentVerifier, UserConsentVerifierAvailability,
};
use ::windows::Win32::System::WinRT::IUserConsentVerifierInterop;
use windows_future::IAsyncOperation;

pub fn verify(window: &tauri::WebviewWindow, reason: &str) -> Outcome {
    ask(window, reason).unwrap_or(Outcome::Unavailable)
}

fn ask(window: &tauri::WebviewWindow, reason: &str) -> ::windows::core::Result<Outcome> {
    if UserConsentVerifier::CheckAvailabilityAsync()?.join()? != UserConsentVerifierAvailability::Available {
        return Ok(Outcome::Unavailable);
    }
    let Ok(hwnd) = window.hwnd() else {
        return Ok(Outcome::Unavailable);
    };
    let interop = factory::<UserConsentVerifier, IUserConsentVerifierInterop>()?;
    let op: IAsyncOperation<UserConsentVerificationResult> =
        unsafe { interop.RequestVerificationForWindowAsync(hwnd, &HSTRING::from(reason))? };
    Ok(outcome_of(op.join()?))
}

/// Verified passes; cancelled or failed attempts cancel (never fall back to keepsake's weaker dialog); a device
/// that cannot ask is Unavailable.
fn outcome_of(r: UserConsentVerificationResult) -> Outcome {
    if r == UserConsentVerificationResult::Verified {
        Outcome::Passed(Method::Biometric)
    } else if r == UserConsentVerificationResult::Canceled || r == UserConsentVerificationResult::RetriesExhausted {
        Outcome::Cancelled
    } else {
        Outcome::Unavailable
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hello_results_map_fail_closed() {
        assert_eq!(outcome_of(UserConsentVerificationResult::Verified), Outcome::Passed(Method::Biometric));
        assert_eq!(outcome_of(UserConsentVerificationResult::Canceled), Outcome::Cancelled);
        assert_eq!(outcome_of(UserConsentVerificationResult::RetriesExhausted), Outcome::Cancelled);
        for r in [
            UserConsentVerificationResult::DeviceNotPresent,
            UserConsentVerificationResult::NotConfiguredForUser,
            UserConsentVerificationResult::DisabledByPolicy,
            UserConsentVerificationResult::DeviceBusy,
        ] {
            assert_eq!(outcome_of(r), Outcome::Unavailable);
        }
    }
}
