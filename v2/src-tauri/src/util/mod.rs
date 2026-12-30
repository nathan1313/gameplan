//! Cross-module utilities: small, dependency-free helpers shared
//! between `commands.rs` and `openspec.rs`.
//!
//! Kept tiny on purpose \u2014 anything heavier than a few helpers
//! belongs in its own module. The whole point of this crate-level
//! `util` namespace is to break the duplication that previously
//! caused drift between commands.rs and openspec.rs (see #246).

pub mod datetime;
