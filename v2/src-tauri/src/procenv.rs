//! procenv — child-process environment for a macOS GUI app.
//!
//! Apps launched from Finder/Spotlight get a minimal PATH
//! (/usr/bin:/bin:/usr/sbin:/sbin). Every tool this app shells out
//! to — node (openspec bin shim), pnpm (openspec_update_to), gh
//! (issue browser), gameplan (spawn_run) — lives outside that set,
//! typically in /opt/homebrew/bin or ~/.local/bin. Without an
//! augmented PATH every spawn fails with "exec: node: not found"
//! (observed 2026-09-09 on the packaged app).
//!
//! augmented_path() prepends well-known tool directories to the
//! inherited PATH. Applied at every Command spawn site.

/// Return the inherited PATH with well-known tool directories
/// prepended. Missing directories are skipped. Order matters:
/// homebrew and user-local bins take precedence over system bins.
pub fn augmented_path() -> String {
    let home = std::env::var("HOME").unwrap_or_default();
    let mut candidates: Vec<String> = vec![
        "/opt/homebrew/bin".to_string(), // Apple Silicon homebrew
        "/opt/homebrew/sbin".to_string(),
        "/usr/local/bin".to_string(), // Intel homebrew
        format!("{home}/.local/bin"), // pipx, gameplan symlink
        format!("{home}/.volta/bin"),
        format!("{home}/.fnm"),
        format!("{home}/Library/pnpm"),
        format!("{home}/.cargo/bin"),
    ];
    // nvm installs each node version under ~/.nvm/versions/node/<v>/bin.
    // Pick the lexicographically-last (usually newest) version dir.
    let nvm_dir = format!("{home}/.nvm/versions/node");
    if let Ok(entries) = std::fs::read_dir(&nvm_dir) {
        let mut versions: Vec<_> = entries.flatten().map(|e| e.path()).collect();
        versions.sort();
        if let Some(latest) = versions.pop() {
            candidates.push(latest.join("bin").display().to_string());
        }
    }

    let mut dirs: Vec<String> = Vec::new();
    for c in candidates {
        if std::path::Path::new(&c).is_dir() && !dirs.contains(&c) {
            dirs.push(c);
        }
    }
    // Keep everything already on PATH (dev shells, CI, custom setups).
    if let Ok(existing) = std::env::var("PATH") {
        for p in existing.split(':') {
            if !p.is_empty() && !dirs.contains(&p.to_string()) {
                dirs.push(p.to_string());
            }
        }
    }
    dirs.join(":")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn augmented_path_includes_homebrew_and_preserves_existing() {
        let original = std::env::var("PATH").unwrap_or_default();
        let augmented = augmented_path();
        // /opt/homebrew/bin exists on this machine (node lives there).
        assert!(
            augmented.contains("/opt/homebrew/bin"),
            "expected homebrew in {augmented}"
        );
        // Inherited entries survive.
        for part in original.split(':').filter(|p| !p.is_empty()) {
            assert!(
                augmented.split(':').any(|d| d == part),
                "lost inherited PATH entry {part}"
            );
        }
        // No duplicates.
        let parts: Vec<&str> = augmented.split(':').collect();
        let mut dedup = parts.clone();
        dedup.sort();
        dedup.dedup();
        assert_eq!(parts.len(), dedup.len(), "duplicate PATH entries");
    }

    #[test]
    fn augmented_path_works_with_empty_inherited_path() {
        // The Finder-launch case: PATH is absent entirely.
        let saved = std::env::var("PATH").ok();
        std::env::remove_var("PATH");
        let augmented = augmented_path();
        if let Some(p) = saved {
            std::env::set_var("PATH", p);
        }
        assert!(augmented.contains("/opt/homebrew/bin"));
    }
}
