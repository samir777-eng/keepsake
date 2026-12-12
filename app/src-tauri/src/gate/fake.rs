//! Test-only gate, compiled only into `cargo test` and `--features e2e` builds (gate/mod.rs: `mod fake` is behind
//! `cfg(any(test, feature = "e2e"))`), so nothing here is reachable from a release build.

use super::{Method, Outcome, StrongGate};

/// The end-to-end build's gate (R15): it passes only when the keepsake answering is the test fake (its version is
/// the fake's marker); against any real keepsake it is Unavailable, so keepsake's own dialog still asks a person.
pub struct FakeGate {
    passes: bool,
}

impl FakeGate {
    pub const MARKER: &'static str = "0.0.0-fake";

    pub fn for_version(version: Option<&str>) -> FakeGate {
        FakeGate { passes: version == Some(FakeGate::MARKER) }
    }
}

impl StrongGate for FakeGate {
    fn verify(&self, _reason: &str) -> Outcome {
        if self.passes {
            Outcome::Passed(Method::Biometric)
        } else {
            Outcome::Unavailable
        }
    }
}
