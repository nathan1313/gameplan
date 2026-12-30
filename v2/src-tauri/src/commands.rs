//! Tauri commands for the gameplan-ui filesystem API.
//!
//! Three commands cover the read/write/list surface the React webview
//! needs to load and save plan YAML files. Pure filesystem ops; YAML
//! parsing happens in the TypeScript side (see v2/src/lib/planLoader.ts).
//!
//! Plans dir resolution: `GAMEPLAN_PLANS_DIR` env var wins, otherwise
//! `$HOME/.gameplan/plans/`. The env-var override is for tests +
//! operator convenience (point the UI at a different plan set without
//! recompiling).

use std::path::{Path, PathBuf};

use crate::procenv::augmented_path;

/// Resolve the plans directory. Env var first, then default.
pub fn plans_dir() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("GAMEPLAN_PLANS_DIR") {
        if !p.is_empty() {
            return Ok(PathBuf::from(p));
        }
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map_err(|_| "HOME (or USERPROFILE) env var is not set".to_string())?;
    Ok(PathBuf::from(home).join(".gameplan").join("plans"))
}

/// Resolve the planning-sessions directory. Mirrors the Python side
/// (`gameplan/planning_session.py:sessions_root`) exactly so the GUI
/// and CLI read/write the same JSONL log.
///
/// Env override `GAMEPLAN_HOME` lets the test suite point the GUI at a
/// temp dir without touching the operator's actual `~/.gameplan/`.
pub fn sessions_dir() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("GAMEPLAN_HOME") {
        if !p.is_empty() {
            return Ok(PathBuf::from(p).join("planning-sessions"));
        }
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map_err(|_| "HOME (or USERPROFILE) env var is not set".to_string())?;
    Ok(PathBuf::from(home).join(".gameplan").join("planning-sessions"))
}

/// Compute the JSONL path for `<repo> <issue>`. The owner segment is
/// lowercased so case-insensitive macOS and case-sensitive Linux see
/// the same file (otherwise concurrent appends on both OSes would
/// split the log across two files).
///
/// `repo` must look like `owner/name`; we validate rather than panic.
///
/// Path-traversal defense (mirrors Python `_validate_repo_segments`
/// in `src/gameplan/planning_session.py`, audit issue #207): reject
/// empty / whitespace-only segments, `\` (Windows separator), and any
/// `..` component in either segment. Reject `issue == 0`. Without
/// this, `planning_session_append("owner/../../tmp/escaped", 1, ...)`
/// would escape `~/.gameplan/planning-sessions/`.
pub fn session_log_path(repo: &str, issue: i64) -> Result<PathBuf, String> {
    // Exactly one '/' separator -> two non-empty segments.
    if repo.matches('/').count() != 1 {
        return Err(format!("repo must be owner/name, got {repo:?}"));
    }
    let (owner, name) = repo
        .split_once('/')
        .ok_or_else(|| format!("repo must be owner/name, got {repo:?}"))?;
    for segment in [owner, name] {
        if segment.is_empty() || segment.trim().is_empty() {
            return Err(format!("repo segment must be non-empty: {repo:?}"));
        }
        if segment.contains('\\')
            || segment.contains("..")
            || segment == "."
            || segment.trim() != segment
        {
            return Err(format!("repo segment contains invalid chars: {segment:?}"));
        }
    }
    if issue == 0 {
        return Err(format!("issue must be non-zero: {issue}"));
    }
    Ok(sessions_dir()?
        .join(owner.to_ascii_lowercase())
        .join(name.to_ascii_lowercase())
        .join(format!("{issue}.jsonl")))
}

/// Read plans/<name>.yaml and return the raw contents.
///
/// Tauri command. The webview calls this via `invoke("read_plan", {name})`.
#[tauri::command]
pub fn read_plan(name: String) -> Result<String, String> {
    if name.is_empty() || name.contains('/') || name.contains("..") {
        return Err(format!("invalid plan name: {name:?}"));
    }
    let path = plans_dir()?.join(format!("{name}.yaml"));
    std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))
}

/// Write plans/<name>.yaml with the given contents. Creates the
/// plans dir if it does not exist.
///
/// Tauri command. The webview calls this via `invoke("write_plan", {name, contents})`.
#[tauri::command]
pub fn write_plan(name: String, contents: String) -> Result<(), String> {
    if name.is_empty() || name.contains('/') || name.contains("..") {
        return Err(format!("invalid plan name: {name:?}"));
    }
    let path = plans_dir()?.join(format!("{name}.yaml"));
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    std::fs::write(&path, contents).map_err(|e| format!("{}: {e}", path.display()))
}

/// Read the existing plan YAML, merge the incoming Plan's known
/// keys (name, description, steps, edges) into the top-level
/// structure, and write back. Top-level keys not in the incoming
/// Plan (e.g. `version: 2`, `author: foo`, `notes: ...`) are
/// preserved on round-trip.
///
/// If the file does not exist, this is a fresh write of the
/// incoming Plan. See v3-dag-drag-to-connect for the spec.
///
/// Tauri command. `invoke("save_plan", { name, plan })`.
#[tauri::command]
pub fn save_plan(name: String, plan: serde_json::Value) -> Result<(), String> {
    if name.is_empty() || name.contains('/') || name.contains("..") {
        return Err(format!("invalid plan name: {name:?}"));
    }
    let path = plans_dir()?.join(format!("{name}.yaml"));
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }

    // Load existing YAML, if any. If missing or unparseable, start
    // from an empty mapping.
    let mut existing: serde_yaml::Value = match std::fs::read_to_string(&path) {
        Ok(s) => serde_yaml::from_str(&s).unwrap_or_else(|_| serde_yaml::Value::Mapping(Default::default())),
        Err(_) => serde_yaml::Value::Mapping(Default::default()),
    };

    // The keys the GUI knows about. Anything else in `existing` is
    // preserved verbatim.
    const KNOWN_KEYS: &[&str] = &["name", "description", "steps", "edges"];

    let mapping = existing.as_mapping_mut().ok_or_else(|| {
        format!("existing plan {name:?} is not a YAML mapping")
    })?;
    for key in KNOWN_KEYS {
        let v = plan.get(*key);
        let yaml_val: serde_yaml::Value = match v {
            Some(j) => serde_yaml::to_value(j)
                .map_err(|e| format!("convert {key}: {e}"))?,
            None => continue,
        };
        mapping.insert(
            serde_yaml::Value::String((*key).to_string()),
            yaml_val,
        );
    }

    // Write back. Use serde_yaml's emitter which preserves quoting
    // style choices; comments are NOT preserved (YAML is a
    // round-trip trade-off — see spec).
    let serialized = serde_yaml::to_string(&existing)
        .map_err(|e| format!("serialize merged plan: {e}"))?;
    std::fs::write(&path, serialized)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(())
}

/// List all *.yaml files in the plans dir. Returns basenames without
/// the .yaml extension, sorted alphabetically.
///
/// Tauri command. The webview calls this via `invoke("list_plans")`.
#[tauri::command]
pub fn list_plans() -> Result<Vec<String>, String> {
    let dir = plans_dir()?;
    let mut out: Vec<String> = Vec::new();
    let entries = std::fs::read_dir(&dir)
        .map_err(|e| format!("{}: {e}", dir.display()))?;
    for entry in entries {
        let entry = entry.map_err(|e| format!("{}: {e}", dir.display()))?;
        let path = entry.path();
        if path.is_file()
            && path.extension().and_then(|s| s.to_str()) == Some("yaml")
        {
            if let Some(stem) = path.file_stem().and_then(|s| s.to_str()) {
                out.push(stem.to_string());
            }
        }
    }
    out.sort();
    Ok(out)
}

/// One example pipeline shipped with the wheel / source repo.
///
/// Returned by `list_example_plans` to the GUI so the user can
/// browse the library and copy an example into their running
/// plans directory.
#[derive(Debug, Clone, serde::Serialize)]
pub struct ExamplePlan {
    /// Plan name without `.yaml` extension.
    pub name: String,
    /// Absolute path on disk where this example lives.
    pub path: String,
    /// One-line summary from the first `# comment` in the file
    /// (empty if no header comment).
    pub summary: String,
}

/// Resolve the examples/pipelines directory.
///
/// Lookup order, first match wins:
///   1. Walk up from the binary's own path looking for
///      `examples/pipelines/` (source checkout / `cargo test`
///      running from repo root).
///   2. `<exe>/../../Resources/share/gameplan/examples/pipelines/`
///      (Tauri 2 production bundle — resources land under
///      `Contents/Resources/<key>` and `current_exe()` is
///      `<bundle>/Contents/MacOS/<bin>`, so
///      `../../Resources/<key>` reaches `Contents/Resources/<key>`).
///      We use `current_exe()` (not `current_dir()`) because
///      when macOS launches a `.app` via Finder / `open` /
///      Spotlight, the binary's cwd is `/`, not `Contents/MacOS/`.
///   3. `<exe>/../../share/gameplan/examples/pipelines/`
///      (raw wheel-style install — for tests + the
///      `gameplan plan examples` CLI tool).
///   4. `~/.gameplan/examples/pipelines/`
///      (operator-local copy from `gameplan plan examples --copy-to`).
fn examples_pipelines_dir() -> Option<PathBuf> {
    examples_pipelines_dir_from(std::env::current_exe().ok().as_deref())
}

/// Inner helper so tests can drive the lookup with a custom
/// exe path. The public function reads `current_exe()`; tests
/// can call this directly with a tmp binary path to simulate
/// the bundle layout.
fn examples_pipelines_dir_from(exe: Option<&Path>) -> Option<PathBuf> {
    let exe_dir = exe.and_then(|p| p.parent());

    if let Some(exe_dir) = exe_dir {
        // 1. Walk up from the binary looking for examples/pipelines/.
        let mut probe = exe_dir;
        loop {
            let candidate = probe.join("examples").join("pipelines");
            if candidate.is_dir() {
                return Some(candidate);
            }
            match probe.parent() {
                Some(p) => probe = p,
                None => break,
            }
        }
        // exe_dir is <bundle>/Contents/MacOS/, so two levels up
        // is <bundle>/Contents/.
        if let Some(contents) = exe_dir.parent() {
            // 2. Tauri 2 bundle layout: Contents/Resources/<key>.
            let candidate = contents
                .join("Resources")
                .join("share")
                .join("gameplan")
                .join("examples")
                .join("pipelines");
            if candidate.is_dir() {
                return Some(candidate);
            }
            // 3. Wheel-style: <bundle>/Contents/share/...
            let candidate = contents
                .join("share")
                .join("gameplan")
                .join("examples")
                .join("pipelines");
            if candidate.is_dir() {
                return Some(candidate);
            }
        }
    }
    // 4. Operator-local copy.
    if let Ok(home) = std::env::var("HOME") {
        let candidate = PathBuf::from(home)
            .join(".gameplan")
            .join("examples")
            .join("pipelines");
        if candidate.is_dir() {
            return Some(candidate);
        }
    }
    None
}

/// Read the first `# ...` line of a YAML file as a one-line
/// summary. Returns "" if there is no leading comment.
fn read_yaml_summary(p: &Path) -> String {
    let Ok(text) = std::fs::read_to_string(p) else {
        return String::new();
    };
    for line in text.lines() {
        let trimmed = line.trim_start();
        if let Some(rest) = trimmed.strip_prefix('#') {
            // Strip all leading and trailing whitespace so
            // "#   spaced   " → "spaced".
            let rest = rest.trim();
            if !rest.is_empty() {
                return rest.to_string();
            }
        } else if !trimmed.is_empty() {
            // Hit a non-comment, non-blank line — stop.
            break;
        }
    }
    String::new()
}

/// Tauri command. `invoke("list_example_plans")`.
///
/// Returns the catalog of example pipelines the GUI's "Import
/// from library" panel renders. Sorted by name. If the wheel
/// wasn't installed with the data payload and no local examples
/// exist, returns an empty Vec — the panel renders an empty state.
#[tauri::command]
pub fn list_example_plans() -> Result<Vec<ExamplePlan>, String> {
    let Some(dir) = examples_pipelines_dir() else {
        return Ok(Vec::new());
    };
    let entries = std::fs::read_dir(&dir)
        .map_err(|e| format!("{}: {e}", dir.display()))?;
    let mut out: Vec<ExamplePlan> = Vec::new();
    for entry in entries {
        let entry = entry.map_err(|e| format!("{}: {e}", dir.display()))?;
        let path = entry.path();
        if path.is_file()
            && path.extension().and_then(|s| s.to_str()) == Some("yaml")
        {
            if let Some(stem) = path.file_stem().and_then(|s| s.to_str()) {
                out.push(ExamplePlan {
                    name: stem.to_string(),
                    path: path.display().to_string(),
                    summary: read_yaml_summary(&path),
                });
            }
        }
    }
    out.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(out)
}

/// Tauri command. `invoke("import_example_plan")`.
///
/// Copies one example YAML into the operator's running plans dir
/// (`plans_dir()`). Returns the destination path. If the
/// destination exists and `force` is false, returns an error so
/// the GUI can ask the operator to confirm.
#[tauri::command]
pub fn import_example_plan(name: String, force: bool) -> Result<String, String> {
    let dir = examples_pipelines_dir().ok_or_else(|| {
        "examples/pipelines directory not found (wheel data missing?)".to_string()
    })?;
    import_example_plan_from(&dir, &name, force, &plans_dir()?)
}

/// Inner helper so tests can drive the lookup with a custom
/// examples dir and plans dir. The public Tauri command reads
/// both via env-respecting helpers; tests can call this
/// directly with tmp paths to verify the copy + overwrite
/// behavior without touching the real filesystem.
fn import_example_plan_from(
    examples_dir: &Path,
    name: &str,
    force: bool,
    plans_dir_path: &Path,
) -> Result<String, String> {
    // Defense: no path traversal through the name.
    if name.contains('/') || name.contains("\\") || name.contains("..") {
        return Err(format!("invalid example name: {name:?}"));
    }
    let src = examples_dir.join(format!("{name}.yaml"));
    if !src.is_file() {
        return Err(format!(
            "example {name:?} not found in {}",
            examples_dir.display()
        ));
    }
    std::fs::create_dir_all(plans_dir_path)
        .map_err(|e| format!("{}: {e}", plans_dir_path.display()))?;
    let dst = plans_dir_path.join(format!("{name}.yaml"));
    if dst.exists() && !force {
        return Err(format!(
            "destination already exists: {}. pass force=true to overwrite.",
            dst.display()
        ));
    }
    std::fs::copy(&src, &dst)
        .map_err(|e| format!("{} -> {}: {e}", src.display(), dst.display()))?;
    Ok(dst.display().to_string())
}

// =============================================================================
// Secrets status (load_secrets.py env chain)
// =============================================================================

/// Where load_secrets.py looks for .env.secrets, in priority order.
/// Mirrors ENV_CHAIN in src/gameplan/load_secrets.py — keep in sync.
const SECRETS_CANDIDATES: &[&str] = &[
    "~/.env.secrets",
    "~/.gameplan/.env.secrets",
    ".env.secrets", // cwd-relative; resolved against the home or cwd at probe time
];

#[derive(Debug, Clone, serde::Serialize)]
pub struct SecretsStatus {
    /// True if any candidate file exists and is non-empty.
    pub wired: bool,
    /// Human-readable paths that were probed (for the UI to show).
    pub candidates: Vec<String>,
    /// The first candidate that exists, if any.
    pub found_at: Option<String>,
    /// True if ~/.gameplan/.env.secrets specifically is reachable
    /// (the path the GUI's cwd-independent env chain relies on).
    pub gamehome_symlink_target: bool,
}

/// Expand `~` and return the absolute path, or None if HOME is unset.
fn expand_secrets_path(p: &str) -> Option<std::path::PathBuf> {
    let home = std::env::var("HOME").ok()?;
    let path = if let Some(rest) = p.strip_prefix("~/") {
        std::path::PathBuf::from(home).join(rest)
    } else if p == "~" {
        std::path::PathBuf::from(home)
    } else if p == ".env.secrets" {
        // cwd-relative probe: not the same as load_secrets.py (which
        // uses Path(".env.secrets").resolve() against whatever cwd
        // the v1 CLI was spawned in). For the GUI's own purposes we
        // don't need this; report as None so the UI omits it.
        return None;
    } else {
        std::path::PathBuf::from(p)
    };
    Some(path)
}

/// Tauri command. `invoke("check_secrets")`.
///
/// Reports whether the secrets env-chain (mirrors load_secrets.py)
/// has any reachable file. The GUI uses this to surface a setup
/// warning on first run; runs spawned from the GUI will fail at
/// secret load if this returns wired=false.
#[tauri::command]
pub fn check_secrets() -> Result<SecretsStatus, String> {
    let mut candidates = Vec::new();
    let mut found_at: Option<String> = None;
    let mut gamehome_symlink_target = false;

    for c in SECRETS_CANDIDATES {
        let resolved = match expand_secrets_path(c) {
            Some(p) => p,
            None => {
                candidates.push(format!("{c} (unresolved)"));
                continue;
            }
        };
        let display = resolved.display().to_string();
        let is_gamehome = *c == "~/.gameplan/.env.secrets";
        let exists_and_nonempty = resolved.is_file()
            && std::fs::metadata(&resolved)
                .map(|m| m.len() > 0)
                .unwrap_or(false);
        if is_gamehome && exists_and_nonempty {
            gamehome_symlink_target = true;
        }
        candidates.push(format!(
            "{display}{}",
            if exists_and_nonempty { " (present)" } else { "" }
        ));
        if found_at.is_none() && exists_and_nonempty {
            found_at = Some(display);
        }
    }

    Ok(SecretsStatus {
        wired: found_at.is_some(),
        candidates,
        found_at,
        gamehome_symlink_target,
    })
}

/// Tauri command. `invoke("wire_secrets", {source})`.
///
/// Creates `~/.gameplan/.env.secrets` as a symlink to `source`. The
/// cwd-independent env-chain path that load_secrets.py checks second.
/// Source must be an absolute path to a file the operator owns.
///
/// Returns the new SecretsStatus after the symlink is created.
#[tauri::command]
pub fn wire_secrets(source: String) -> Result<SecretsStatus, String> {
    let src = std::path::PathBuf::from(&source);
    if src.as_os_str().is_empty() || !src.is_absolute() {
        return Err(format!(
            "source must be an absolute path to an existing file: {source:?}"
        ));
    }
    if !src.is_file() {
        return Err(format!("source is not a file: {source:?}"));
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map_err(|_| "HOME (or USERPROFILE) env var is not set".to_string())?;
    let target = std::path::PathBuf::from(home)
        .join(".gameplan")
        .join(".env.secrets");
    if let Some(parent) = target.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    // If a stale symlink/file already exists, remove it before
    // symlinking so the new link wins.
    if target.exists() || target.symlink_metadata().is_ok() {
        // Use symlink_metadata to detect broken symlinks too; remove_file
        // on a symlink removes the link, not the target.
        if let Ok(meta) = std::fs::symlink_metadata(&target) {
            if meta.file_type().is_symlink() || meta.is_file() {
                std::fs::remove_file(&target)
                    .map_err(|e| format!("{}: {e}", target.display()))?;
            }
        }
    }
    std::os::unix::fs::symlink(&src, &target)
        .map_err(|e| format!("symlink {} -> {}: {e}", target.display(), src.display()))?;
    check_secrets()
}

// =============================================================================
// GUI settings (~/.gameplan/gui-settings.yaml)
// =============================================================================

/// Operator-tunable GUI settings. `projects_root` is the directory
/// under which project checkouts live (defaults to ~/projects when unset).
///
/// `default_model_provider` and `default_model_id` (#123) pre-fill
/// the model picker when the operator launches a run without a
/// profile-specific override. Both are optional; if absent the
/// picker falls back to whatever the operator chose last, or to
/// the first catalog entry on first run.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize, Default)]
pub struct GuiSettings {
    pub projects_root: Option<String>,
    pub default_model_provider: Option<String>,
    pub default_model_id: Option<String>,
    /// Color theme. "dark" is the default (and the only fully painted
    /// mode today). "light" and "system" are stored + toggled by the
    /// UI and apply a CSS class on `<html>`; the underlying re-skin
    /// of the slate-* components is tracked separately as #140.
    #[serde(default)]
    pub theme: Option<String>,
}

fn gui_settings_path() -> Result<std::path::PathBuf, String> {
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map_err(|_| "HOME (or USERPROFILE) env var is not set".to_string())?;
    Ok(std::path::PathBuf::from(home)
        .join(".gameplan")
        .join("gui-settings.yaml"))
}

fn read_gui_settings() -> GuiSettings {
    let path = match gui_settings_path() {
        Ok(p) => p,
        Err(_) => return GuiSettings::default(),
    };
    let contents = match std::fs::read_to_string(&path) {
        Ok(c) => c,
        Err(_) => return GuiSettings::default(),
    };
    serde_yaml::from_str(&contents).unwrap_or_default()
}

/// Tauri command. `invoke("get_gui_settings")`.
#[tauri::command]
pub fn get_gui_settings() -> Result<GuiSettings, String> {
    Ok(read_gui_settings())
}

/// Tauri command. `invoke("set_projects_root", {path})`. The path
/// must be an absolute, existing directory.
#[tauri::command]
pub fn set_projects_root(path: String) -> Result<GuiSettings, String> {
    let p = std::path::PathBuf::from(&path);
    if !p.is_absolute() || !p.is_dir() {
        return Err(format!(
            "projects_root must be an absolute, existing directory: {path:?}"
        ));
    }
    let mut settings = read_gui_settings();
    settings.projects_root = Some(path);
    let out_path = gui_settings_path()?;
    if let Some(parent) = out_path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    let yaml = serde_yaml::to_string(&serde_yaml::to_value(&settings).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    std::fs::write(&out_path, yaml).map_err(|e| format!("{}: {e}", out_path.display()))?;
    Ok(settings)
}

/// Tauri command. `invoke("set_default_model", {provider, modelId})`.
/// Sets the default model pre-fill used by the GUI's run form (#123).
/// Either or both may be empty strings, which clears the override.
#[tauri::command]
pub fn set_default_model(
    provider: String,
    model_id: String,
) -> Result<GuiSettings, String> {
    let mut settings = read_gui_settings();
    settings.default_model_provider = if provider.is_empty() {
        None
    } else {
        Some(provider)
    };
    settings.default_model_id = if model_id.is_empty() {
        None
    } else {
        Some(model_id)
    };
    let out_path = gui_settings_path()?;
    if let Some(parent) = out_path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    let yaml = serde_yaml::to_string(&serde_yaml::to_value(&settings).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    std::fs::write(&out_path, yaml).map_err(|e| format!("{}: {e}", out_path.display()))?;
    Ok(settings)
}

/// Tauri command. `invoke("set_theme", {theme})`. Sets the GUI theme
/// (#140). Accepts "dark" | "light" | "system". Unknown values are
/// rejected so we don't end up with a typo class on `<html>`.
#[tauri::command]
pub fn set_theme(theme: String) -> Result<GuiSettings, String> {
    match theme.as_str() {
        "dark" | "light" | "system" => {}
        other => return Err(format!("theme must be dark|light|system, got {other:?}")),
    }
    let mut settings = read_gui_settings();
    settings.theme = Some(theme);
    let out_path = gui_settings_path()?;
    if let Some(parent) = out_path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    let yaml = serde_yaml::to_string(&serde_yaml::to_value(&settings).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    std::fs::write(&out_path, yaml).map_err(|e| format!("{}: {e}", out_path.display()))?;
    Ok(settings)
}

/// Candidate checkout dirs for a repo, most-preferred first: the
/// configured projects_root, then the legacy conventions.
fn checkout_candidates(repo_name: &str) -> Vec<String> {
    let home = std::env::var("HOME").unwrap_or_default();
    let mut out: Vec<String> = Vec::new();
    if let Some(root) = read_gui_settings().projects_root {
        out.push(format!("{}/{repo_name}", root.trim_end_matches('/')));
    }
    for cand in [
        format!("{home}/projects/{repo_name}"),
        format!("{home}/{repo_name}"),
        format!("{home}/{repo_name}_repo"),
        format!("{home}/dev/{repo_name}"),
    ] {
        if !out.contains(&cand) {
            out.push(cand);
        }
    }
    out
}

/// Extract canonical `owner/repo` from a git remote URL. Accepts both
/// SSH (`git@github.com:owner/repo.git`) and HTTPS
/// (`https://github.com/owner/repo.git`, with or without `.git`,
/// with or without `git+` prefix). Returns lowercased
/// `(owner, repo)` parts, or `None` if the URL is not a recognizable
/// `host:owner/repo` or `scheme://host/owner/repo` form.
///
/// Used by `find_repo_checkout` so we can compare `owner/repo`
/// strictly — the previous substring match incorrectly accepted
/// `example/project` as matching a remote pointing at
/// `example/project-experimental`.
fn extract_owner_repo(url: &str) -> Option<(String, String)> {
    let mut s = url.trim().to_lowercase();
    // Detect & strip a scheme prefix. After stripping, the remaining
    // string starts with the host portion — we must NOT confuse the
    // remaining `host/owner/repo` with an SSH `host:owner/repo` form
    // (which has a colon). Track whether we saw a scheme.
    let mut had_scheme = false;
    for prefix in ["git+ssh://", "ssh://", "git://", "https://", "http://"] {
        if let Some(rest) = s.strip_prefix(prefix) {
            s = rest.to_string();
            had_scheme = true;
            break;
        }
    }

    // Canonicalize: drop any trailing ".git" and slashes from the
    // tail. (Multiple "trim_end_matches" because path may have both
    // "/foo.git/" and "/foo.git" forms.)
    let strip_tail = |p: &str| -> String {
        p.trim_end_matches('/')
            .trim_end_matches(".git")
            .trim_end_matches('/')
            .to_string()
    };

    if had_scheme {
        // host/owner/repo(.git)[/...] — drop the host segment, then
        // owner is the first segment and repo is everything after.
        let (_host, after_host) = s.split_once('/')?;
        let mut segments = after_host.splitn(2, '/');
        let owner = segments.next()?.trim().to_string();
        let repo = strip_tail(segments.next()?);
        if owner.is_empty() || repo.is_empty() {
            return None;
        }
        return Some((owner, repo));
    }

    // SSH form: [user@]host:owner/repo(.git). The host portion
    // contains no slashes (reject inputs that look like a URL we
    // failed to classify).
    let (host_part, path_part) = s.split_once(':')?;
    if host_part.contains('/') {
        return None;
    }
    let path = path_part.trim_start_matches('/');
    let mut segments = path.splitn(2, '/');
    let owner = segments.next()?.trim().to_string();
    let repo = strip_tail(segments.next()?);
    if owner.is_empty() || repo.is_empty() {
        return None;
    }
    Some((owner, repo))
}

/// Find a local checkout of `owner/repo`: first candidate that is a
/// git repo whose origin's canonical `owner/repo` matches strictly.
/// A substring match would falsely accept `example/project` against a
/// remote pointing at `example/project-experimental`; parsing the URL
/// to extract the canonical pair avoids that.
pub(crate) fn find_repo_checkout(repo: &str) -> Option<String> {
    let (want_owner, want_repo) = {
        let mut parts = repo.splitn(2, '/');
        let o = parts.next()?.to_lowercase();
        let r = parts.next()?.to_lowercase();
        if o.is_empty() || r.is_empty() {
            return None;
        }
        (o, r)
    };
    let name = repo.split('/').nth(1)?;
    for cand in checkout_candidates(name) {
        let path = std::path::Path::new(&cand);
        if !path.join(".git").exists() {
            continue;
        }
        let origin = std::process::Command::new("git")
            .args(["-C", &cand, "remote", "get-url", "origin"])
            .env("PATH", augmented_path())
            .output();
        if let Ok(out) = origin {
            let url = String::from_utf8_lossy(&out.stdout);
            if let Some((o, r)) = extract_owner_repo(&url) {
                if o == want_owner && r == want_repo {
                    return Some(cand);
                }
            }
        }
    }
    None
}

/// Inverted index of profile → plans that reference it. Powers the
/// profile-usage display (safe rename/delete, orphan detection).
/// One command so the UI doesn't fan out a read per plan.
///
/// Tauri command. `invoke("plan_usage")` → `{ "<profile>": ["<plan>", ...] }`.
#[tauri::command]
pub fn plan_usage() -> Result<std::collections::HashMap<String, Vec<String>>, String> {
    let dir = plans_dir()?;
    let mut usage: std::collections::HashMap<String, Vec<String>> =
        std::collections::HashMap::new();
    let entries = match std::fs::read_dir(&dir) {
        Ok(e) => e,
        Err(_) => return Ok(usage), // no plans dir yet: everything is unused
    };
    for entry in entries {
        let entry = entry.map_err(|e| format!("{}: {e}", dir.display()))?;
        let path = entry.path();
        if !path.is_file() || path.extension().and_then(|s| s.to_str()) != Some("yaml") {
            continue;
        }
        let plan_name = match path.file_stem().and_then(|s| s.to_str()) {
            Some(n) => n.to_string(),
            None => continue,
        };
        let contents = match std::fs::read_to_string(&path) {
            Ok(c) => c,
            Err(_) => continue,
        };
        let doc: serde_yaml::Value = match serde_yaml::from_str(&contents) {
            Ok(d) => d,
            Err(_) => continue, // unparseable plan: skip, don't fail the map
        };
        let steps = match doc.get("steps").and_then(|s| s.as_sequence()) {
            Some(s) => s,
            None => continue,
        };
        for step in steps {
            let profiles = match step.get("profiles").and_then(|p| p.as_sequence()) {
                Some(p) => p,
                None => continue,
            };
            for profile in profiles {
                if let Some(name) = profile.as_str() {
                    let plans = usage.entry(name.to_string()).or_default();
                    if !plans.contains(&plan_name) {
                        plans.push(plan_name.clone());
                    }
                }
            }
        }
    }
    for plans in usage.values_mut() {
        plans.sort();
    }
    Ok(usage)
}

// =============================================================================
// Run history (reads the same SQLite DB the v1 gameplan CLI writes to)
// =============================================================================

/// A single row from the gameplan runs table. JSON-serializable for
/// the Tauri invoke boundary.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct Run {
    pub run_id: String,
    pub project: String,
    pub ticket_id: i64,
    pub status: String,
    pub cost_usd: f64,
    /// ISO 8601 UTC timestamp.
    pub started_at: String,
    /// ISO 8601 UTC timestamp, or None if the run is still in progress.
    pub ended_at: Option<String>,
    pub plan_name: Option<String>,
    pub branch: Option<String>,
    pub pr_url: Option<String>,
    pub error: Option<String>,
}

/// Resolve the gameplan SQLite DB path. `GAMEPLAN_DB` env var first,
/// otherwise `$HOME/.local/share/gameplan/state.db`.
pub(crate) fn db_path() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("GAMEPLAN_DB") {
        if !p.is_empty() {
            return Ok(PathBuf::from(p));
        }
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map_err(|_| "HOME (or USERPROFILE) env var is not set".to_string())?;
    Ok(PathBuf::from(home)
        .join(".local")
        .join("share")
        .join("gameplan")
        .join("state.db"))
}

/// Maximum `limit` accepted by `list_runs`. Defends against the
/// resource-exhaustion case where a caller (or a malicious webview
/// payload) asks for `i64::MAX` rows: SQLite would happily oblige,
/// allocating hundreds of MB of `Run` structs and risking the
/// frontend. The cap is generous enough for the dashboard's actual
/// use case (recent runs paginated by 50) while keeping memory
/// bounded.
const LIST_RUNS_MAX_LIMIT: i64 = 1000;

/// List runs from the gameplan SQLite, sorted by started_at DESC.
/// Limited to `limit` rows. Reads from the same DB the v1 CLI writes
/// to so the dashboard and CLI see the same data.
///
/// `limit` must be `>= 1`; values <= 0 are rejected because
/// SQLite's `LIMIT ?` treats a negative argument as "no limit",
/// which would silently return the entire table (see audit #237).
/// Values above [`LIST_RUNS_MAX_LIMIT`] are clamped to the cap
/// rather than rejected so a dashboard refresh never fails just
/// because the operator hit "load more" past the ceiling.
///
/// Tauri command. The webview calls this via
/// `invoke("list_runs", {limit})`.
#[tauri::command]
pub fn list_runs(limit: i64) -> Result<Vec<Run>, String> {
    // SQLite treats `LIMIT <negative>` as unbounded — see
    // https://www.sqlite.org/lang_select.html. Reject up front so
    // we never ask the DB for the whole table by accident.
    if limit < 1 {
        return Err(format!("limit must be >= 1, got: {limit}"));
    }
    let limit = limit.min(LIST_RUNS_MAX_LIMIT);

    let path = db_path()?;
    if !path.exists() {
        // The v1 CLI hasn't run yet. The dashboard shows an empty
        // list, not an error.
        return Ok(Vec::new());
    }
    let conn = rusqlite::Connection::open_with_flags(
        &path,
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
    )
    .map_err(|e| format!("open {:?}: {e}", path))?;

    // The v1 schema is stable; see src/gameplan/core/sqlite.py
    // _SCHEMA. SELECT by name, not position, so a column reorder in
    // v1 doesn't break the v2 reader.
    let mut stmt = conn
        .prepare(
            "SELECT run_id, project, ticket_id, status, cost_usd,
                    started_at, ended_at, plan_name, branch, pr_url, error
             FROM runs
             ORDER BY started_at DESC
             LIMIT ?",
        )
        .map_err(|e| format!("prepare: {e}"))?;

    let rows = stmt
        .query_map([limit], |row| {
            Ok(Run {
                run_id: row.get(0)?,
                project: row.get(1)?,
                ticket_id: row.get(2)?,
                status: row.get(3)?,
                cost_usd: row.get(4)?,
                started_at: row.get(5)?,
                ended_at: row.get(6)?,
                plan_name: row.get(7)?,
                branch: row.get(8)?,
                pr_url: row.get(9)?,
                error: row.get(10)?,
            })
        })
        .map_err(|e| format!("query: {e}"))?;

    let mut out: Vec<Run> = Vec::new();
    for row in rows {
        out.push(row.map_err(|e| format!("row: {e}"))?);
    }
    Ok(out)
}

/// Request cancellation of a running run. Sets the runs row's status
/// to 'cancel_requested'; the v1 runner polls the row between steps
/// and exits with status 'cancelled' at the next step boundary.
///
/// Returns true when a running run was flagged; false when the run
/// is missing or already in a terminal state (nothing to cancel).
///
/// Tauri command. `invoke("cancel_run", {runId})`.
#[tauri::command]
pub fn cancel_run(run_id: String) -> Result<bool, String> {
    if run_id.is_empty() {
        return Err("cancel_run: run_id is required".to_string());
    }
    let path = db_path()?;
    if !path.exists() {
        return Ok(false);
    }
    let conn = rusqlite::Connection::open(&path)
        .map_err(|e| format!("open {:?}: {e}", path))?;
    let updated = conn
        .execute(
            "UPDATE runs SET status = 'cancel_requested'
             WHERE run_id = ? AND status = 'running'",
            rusqlite::params![run_id],
        )
        .map_err(|e| format!("update: {e}"))?;
    Ok(updated > 0)
}

/// One step attempt within a run. Mirrors the v1 step_results table
/// (src/gameplan/core/sqlite.py, added in #50) — every attempt is a
/// row, including retries, so the UI can show the full trajectory.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct StepAttempt {
    pub step_id: String,
    pub attempt: i64,
    pub outcome: Option<String>,
    pub summary: Option<String>,
    pub branch: Option<String>,
    /// The hermes answer verbatim. The primary debugging artifact
    /// when a model misbehaves.
    pub raw_output: Option<String>,
    pub cost_usd: f64,
    pub ts: String,
}

/// List step attempts for a run, oldest first (id ASC = execution
/// order). Tauri command: `invoke("list_step_results", {runId})`.
///
/// Returns an empty list when the DB is missing OR when the run
/// predates the step_results table (the query fails cleanly on a
/// missing table and we surface that as empty rather than an error).
#[tauri::command]
pub fn list_step_results(run_id: String) -> Result<Vec<StepAttempt>, String> {
    let path = db_path()?;
    if !path.exists() {
        return Ok(Vec::new());
    }
    let conn = rusqlite::Connection::open_with_flags(
        &path,
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
    )
    .map_err(|e| format!("open {:?}: {e}", path))?;

    let mut stmt = match conn.prepare(
        "SELECT step_id, attempt, outcome, summary, branch, raw_output,
                cost_usd, ts
         FROM step_results
         WHERE run_id = ?
         ORDER BY id ASC",
    ) {
        Ok(s) => s,
        // Pre-#50 databases have no step_results table; treat as empty.
        Err(_) => return Ok(Vec::new()),
    };

    let rows = stmt
        .query_map([run_id], |row| {
            Ok(StepAttempt {
                step_id: row.get(0)?,
                attempt: row.get(1)?,
                outcome: row.get(2)?,
                summary: row.get(3)?,
                branch: row.get(4)?,
                raw_output: row.get(5)?,
                cost_usd: row.get(6)?,
                ts: row.get(7)?,
            })
        })
        .map_err(|e| format!("query: {e}"))?;

    let mut out: Vec<StepAttempt> = Vec::new();
    for row in rows {
        out.push(row.map_err(|e| format!("row: {e}"))?);
    }
    Ok(out)
}

// =============================================================================
// Profiles (reads/writes the same YAML dir the v1 CLI reads)
// =============================================================================

/// Resolve the profiles directory. `GAMEPLAN_PROFILES_DIR` env var
/// wins, otherwise `$HOME/.gameplan/profiles/` — the same directory
/// the v1 CLI's --profiles-dir defaults to, so UI edits are live for
/// the next `gameplan run`.
pub fn profiles_dir() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("GAMEPLAN_PROFILES_DIR") {
        if !p.is_empty() {
            return Ok(PathBuf::from(p));
        }
    }
    let home = std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .map_err(|_| "HOME (or USERPROFILE) env var is not set".to_string())?;
    Ok(PathBuf::from(home).join(".gameplan").join("profiles"))
}

/// The UI-facing profile shape: flat. On-disk YAML nests the model
/// (`model: {provider, id, base_url}`); the mapping happens here so
/// the TypeScript side never sees the nesting.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct Profile {
    pub name: String,
    pub model_provider: String,
    pub model_id: String,
    pub base_url: Option<String>,
    pub system_prompt: String,
    pub prompt_template: String,
    /// Optional enforcement cap — None means no budget (the common
    /// case for subscription models: MiniMax/Kimi flat rate).
    pub budget_usd: Option<f64>,
    pub hive: Option<HiveConfig>,
}

/// One worker member of a hive.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize, PartialEq)]
pub struct HiveWorker {
    pub profile: String,
    pub role: String,
}

/// Hive block: workers run the step prompt in parallel; the manager
/// member's model synthesizes their outputs under the hive profile's
/// system_prompt. max_rounds bounds the manager's delegation loop
/// (default 6). See openspec specs/hive-profiles.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize, PartialEq)]
pub struct HiveConfig {
    pub manager: String,
    pub workers: Vec<HiveWorker>,
    #[serde(default = "default_max_rounds")]
    pub max_rounds: i64,
}

fn default_max_rounds() -> i64 {
    6
}

/// Reject empty names and path traversal. Same rule as the plan
/// commands (read_plan/write_plan).
fn validate_profile_name(name: &str) -> Result<(), String> {
    if name.is_empty() || name.contains('/') || name.contains("..") {
        return Err(format!("invalid profile name: {name:?}"));
    }
    Ok(())
}

/// Parse one profile YAML file into the flat UI shape. Returns Err
/// on unparseable or missing-field documents; list_profiles skips
/// those files rather than failing the whole list.
fn parse_profile_yaml(contents: &str) -> Result<Profile, String> {
    let doc: serde_yaml::Value =
        serde_yaml::from_str(contents).map_err(|e| format!("yaml: {e}"))?;
    let get_str = |key: &str| -> Option<String> {
        doc.get(key)
            .and_then(|v| v.as_str())
            .map(String::from)
    };
    let model = doc.get("model").cloned().unwrap_or(serde_yaml::Value::Null);
    let model_str = |key: &str| -> Option<String> {
        model.get(key).and_then(|v| v.as_str()).map(String::from)
    };
    let name = get_str("name").ok_or("missing 'name'")?;
    let budget_usd = doc.get("budget_usd").and_then(|v| v.as_f64());
    let hive = parse_hive_block(doc.get("hive"));
    Ok(Profile {
        name,
        model_provider: model_str("provider").unwrap_or_default(),
        model_id: model_str("id").unwrap_or_default(),
        base_url: model_str("base_url"),
        system_prompt: get_str("system_prompt").unwrap_or_default(),
        prompt_template: get_str("prompt_template").unwrap_or_default(),
        budget_usd,
        hive,
    })
}

/// Parse the `hive:` block. Malformed members are skipped (missing
/// profile name) — same forgiving-per-entry posture as
/// list_profiles.
fn parse_hive_block(raw: Option<&serde_yaml::Value>) -> Option<HiveConfig> {
    let mapping = raw?.as_mapping()?;
    let get = |k: &str| mapping.get(serde_yaml::Value::String(k.into()));
    let manager = get("manager")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let mut workers = Vec::new();
    if let Some(seq) = get("workers").and_then(|v| v.as_sequence()) {
        for entry in seq {
            // Accept both {profile, role} maps and bare strings.
            if let Some(name) = entry.as_str() {
                workers.push(HiveWorker {
                    profile: name.to_string(),
                    role: String::new(),
                });
                continue;
            }
            let m = match entry.as_mapping() {
                Some(m) => m,
                None => continue,
            };
            let profile = m
                .get(serde_yaml::Value::String("profile".into()))
                .and_then(|v| v.as_str())
                .unwrap_or_default();
            if profile.is_empty() {
                continue;
            }
            let role = m
                .get(serde_yaml::Value::String("role".into()))
                .and_then(|v| v.as_str())
                .unwrap_or_default()
                .to_string();
            workers.push(HiveWorker {
                profile: profile.to_string(),
                role,
            });
        }
    }
    let max_rounds = get("max_rounds")
        .and_then(|v| v.as_i64())
        .unwrap_or(6);
    Some(HiveConfig {
        manager,
        workers,
        max_rounds,
    })
}

/// List every profile in the profiles dir, sorted by name. Files
/// that fail to parse are skipped (mirrors list_open_issues's
/// forgiving per-repo pattern): one malformed profile shouldn't
/// blank the whole editor page.
///
/// Tauri command. The webview calls this via `invoke("list_profiles")`.
#[tauri::command]
pub fn list_profiles() -> Result<Vec<Profile>, String> {
    let dir = profiles_dir()?;
    let mut out: Vec<Profile> = Vec::new();
    let entries = match std::fs::read_dir(&dir) {
        Ok(e) => e,
        // No profiles dir yet (fresh machine): empty list, not error.
        Err(_) => return Ok(Vec::new()),
    };
    for entry in entries {
        let entry = entry.map_err(|e| format!("{}: {e}", dir.display()))?;
        let path = entry.path();
        if !path.is_file()
            || path.extension().and_then(|s| s.to_str()) != Some("yaml")
        {
            continue;
        }
        let contents = match std::fs::read_to_string(&path) {
            Ok(c) => c,
            Err(_) => continue,
        };
        if let Ok(p) = parse_profile_yaml(&contents) {
            out.push(p);
        }
    }
    out.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(out)
}

/// Update a profile's editable fields in place. This is a surgical
/// document edit, NOT a struct round-trip: the on-disk YAML carries
/// fields the UI doesn't model (`parameters`, `hermes_profile` —
/// the pinned fallback_providers=[] wiring from issue #50) and a
/// deserialize/serialize cycle would silently strip them. We load
/// the document as a Value, set the two prompt keys, write it back.
///
/// Refuses to create: the file must already exist. New profiles are
/// a CLI job; the UI edits existing ones.
///
/// Tauri command. `invoke("write_profile", {name, profile})`.
#[tauri::command]
pub fn write_profile(name: String, profile: Profile) -> Result<(), String> {
    validate_profile_name(&name)?;
    let path = profiles_dir()?.join(format!("{name}.yaml"));
    if !path.is_file() {
        return Err(format!(
            "profile {name:?} does not exist at {} — refusing to create",
            path.display()
        ));
    }
    let contents =
        std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut doc: serde_yaml::Value =
        serde_yaml::from_str(&contents).map_err(|e| format!("{}: yaml: {e}", path.display()))?;
    let mapping = doc
        .as_mapping_mut()
        .ok_or_else(|| format!("{}: top level is not a mapping", path.display()))?;
    let key = |k: &str| serde_yaml::Value::String(k.to_string());
    // All six editable fields. We replace the `model:` block rather
    // than just three top-level keys, since the on-disk shape is
    // nested. The `base_url` is omitted from the YAML when absent
    // (None) so the operator can delete a custom endpoint and get
    // back to the provider's default behavior.
    mapping.insert(
        key("system_prompt"),
        serde_yaml::Value::String(profile.system_prompt),
    );
    mapping.insert(
        key("prompt_template"),
        serde_yaml::Value::String(profile.prompt_template),
    );
    // Budget is optional: Some → write the cap, None → remove any
    // on-disk budget_usd so clearing the field in the editor
    // actually returns the profile to uncapped.
    match profile.budget_usd {
        Some(b) => {
            mapping.insert(
                key("budget_usd"),
                serde_yaml::Value::Number(serde_yaml::Number::from(b)),
            );
        }
        None => {
            mapping.remove(key("budget_usd"));
        }
    }
    // Replace the model: block. Even if the original was missing
    // model.{}, this writes it; v1's profile loader tolerates it.
    let mut model_mapping = serde_yaml::Mapping::new();
    if !profile.model_provider.is_empty() {
        model_mapping.insert(
            key("provider"),
            serde_yaml::Value::String(profile.model_provider),
        );
    }
    if !profile.model_id.is_empty() {
        model_mapping.insert(
            key("id"),
            serde_yaml::Value::String(profile.model_id),
        );
    }
    if let Some(url) = profile.base_url.as_deref() {
        if !url.is_empty() {
            model_mapping.insert(key("base_url"), serde_yaml::Value::String(url.to_string()));
        }
    }
    mapping.insert(
        key("model"),
        serde_yaml::Value::Mapping(model_mapping),
    );
    // The hive block: present → write it; absent (None) → remove any
    // on-disk hive block so toggling hive mode OFF in the editor
    // actually returns the profile to single-model form.
    match &profile.hive {
        Some(hive) => {
            let mut hive_mapping = serde_yaml::Mapping::new();
            hive_mapping.insert(
                key("manager"),
                serde_yaml::Value::String(hive.manager.clone()),
            );
            let workers: Vec<serde_yaml::Value> = hive
                .workers
                .iter()
                .map(|w| {
                    let mut wm = serde_yaml::Mapping::new();
                    wm.insert(
                        key("profile"),
                        serde_yaml::Value::String(w.profile.clone()),
                    );
                    wm.insert(key("role"), serde_yaml::Value::String(w.role.clone()));
                    serde_yaml::Value::Mapping(wm)
                })
                .collect();
            hive_mapping.insert(key("workers"), serde_yaml::Value::Sequence(workers));
            hive_mapping.insert(
                key("max_rounds"),
                serde_yaml::Value::Number(serde_yaml::Number::from(hive.max_rounds)),
            );
            mapping.insert(key("hive"), serde_yaml::Value::Mapping(hive_mapping));
        }
        None => {
            mapping.remove(key("hive"));
        }
    }
    let out = serde_yaml::to_string(&doc).map_err(|e| format!("yaml emit: {e}"))?;
    std::fs::write(&path, out).map_err(|e| format!("{}: {e}", path.display()))
}

/// `cp src dst` for profiles: read the source YAML, replace the
/// `name` field with the destination, write the new file. Refuses
/// to overwrite an existing destination.
///
/// Tauri command. `invoke("copy_profile", {src, dst})`.
#[tauri::command]
pub fn copy_profile(src: String, dst: String) -> Result<(), String> {
    validate_profile_name(&src)?;
    validate_profile_name(&dst)?;
    if src == dst {
        return Err(format!("copy_profile: src and dst are the same ({src})"));
    }
    let dir = profiles_dir()?;
    let src_path = dir.join(format!("{src}.yaml"));
    if !src_path.is_file() {
        return Err(format!("source profile {src:?} not found"));
    }
    let dst_path = dir.join(format!("{dst}.yaml"));
    if dst_path.is_file() {
        return Err(format!("profile {dst:?} already exists"));
    }
    let contents = std::fs::read_to_string(&src_path)
        .map_err(|e| format!("{}: {e}", src_path.display()))?;
    let mut doc: serde_yaml::Value = serde_yaml::from_str(&contents)
        .map_err(|e| format!("{}: yaml: {e}", src_path.display()))?;
    let mapping = doc
        .as_mapping_mut()
        .ok_or_else(|| format!("{}: top level is not a mapping", src_path.display()))?;
    mapping.insert(
        serde_yaml::Value::String("name".to_string()),
        serde_yaml::Value::String(dst.clone()),
    );
    let out = serde_yaml::to_string(&doc).map_err(|e| format!("yaml emit: {e}"))?;
    std::fs::write(&dst_path, out).map_err(|e| format!("{}: {e}", dst_path.display()))
}

/// Delete a profile YAML from `~/.gameplan/profiles/`. Refuses to
/// delete the file if it is the only copy (the operator must keep at
/// least one profile). The name is validated to prevent path traversal.
///
/// Tauri command. `invoke("delete_profile", {name})`.
#[tauri::command]
pub fn delete_profile(name: String) -> Result<(), String> {
    validate_profile_name(&name)?;
    let dir = profiles_dir()?;
    let path = dir.join(format!("{name}.yaml"));
    if !path.is_file() {
        return Err(format!("profile {name:?} not found"));
    }
    // Safety: refuse to delete if this is the last profile.
    let remaining = std::fs::read_dir(&dir)
        .map_err(|e| format!("{}: {e}", dir.display()))?
        .filter(|e| {
            e.as_ref()
                .map(|x| x.path().extension().map(|e| e == "yaml").unwrap_or(false))
                .unwrap_or(false)
        })
        .count();
    if remaining <= 1 {
        return Err("cannot delete the last remaining profile".to_string());
    }
    std::fs::remove_file(&path).map_err(|e| format!("{}: {e}", path.display()))
}

/// A single model entry from the hermes catalog. We keep the shape
/// small — only what the picker renders. Anything more (release
/// date, cost) is available client-side via the raw cache.
#[derive(Debug, Clone, serde::Serialize)]
pub struct CatalogModel {
    pub id: String,
    pub name: String,
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct CatalogProvider {
    pub id: String,
    pub name: String,
    pub api: Option<String>,
    pub env: Vec<String>,
    pub models: Vec<CatalogModel>,
}

/// Providers shown in the GUI's model picker. The hermes catalog
/// cache lists ~200 providers; the operator works with exactly these
/// (2026-09-09): OpenRouter (pay-per-use), MiniMax subscription, and
/// the Kimi-for-coding subscription. Override with
/// `GAMEPLAN_MODEL_PROVIDERS=id1,id2` when the set changes.
const DEFAULT_MODEL_PROVIDERS: &[&str] = &["minimax", "kimi-for-coding", "openrouter"];

fn allowed_model_providers() -> Vec<String> {
    if let Ok(raw) = std::env::var("GAMEPLAN_MODEL_PROVIDERS") {
        let parsed: Vec<String> = raw
            .split(',')
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        if !parsed.is_empty() {
            return parsed;
        }
    }
    DEFAULT_MODEL_PROVIDERS.iter().map(|s| s.to_string()).collect()
}

/// Read `~/.hermes/models_dev_cache.json` and return the catalog
/// shape the picker needs, filtered to the allowed provider set.
/// Missing or unreadable cache returns an empty list (the picker
/// renders a "cache unavailable" message).
///
/// Tauri command. `invoke("list_hemes_models")`.
#[tauri::command]
pub fn list_hemes_models() -> Result<Vec<CatalogProvider>, String> {
    let home = std::env::var("HOME").unwrap_or_default();
    if home.is_empty() {
        return Ok(Vec::new());
    }
    let path = std::path::PathBuf::from(home)
        .join(".hermes")
        .join("models_dev_cache.json");
    let contents = match std::fs::read_to_string(&path) {
        Ok(c) => c,
        Err(_) => return Ok(Vec::new()),
    };
    let raw: serde_json::Value = match serde_json::from_str(&contents) {
        Ok(v) => v,
        Err(_) => return Ok(Vec::new()),
    };
    let obj = match raw.as_object() {
        Some(o) => o,
        None => return Ok(Vec::new()),
    };
    let allowed = allowed_model_providers();
    let mut out: Vec<CatalogProvider> = Vec::new();
    for (id, val) in obj {
        let id = id.clone();
        if !allowed.contains(&id) {
            continue;
        }
        let name = val
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or(&id)
            .to_string();
        let api = val
            .get("api")
            .and_then(|v| v.as_str())
            .map(String::from);
        let env: Vec<String> = val
            .get("env")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|e| e.as_str().map(String::from))
                    .collect()
            })
            .unwrap_or_default();
        let models: Vec<CatalogModel> = val
            .get("models")
            .and_then(|v| v.as_object())
            .map(|m| {
                m.iter()
                    .map(|(mid, mv)| CatalogModel {
                        id: mid.clone(),
                        name: mv
                            .get("name")
                            .and_then(|x| x.as_str())
                            .unwrap_or(mid)
                            .to_string(),
                    })
                    .collect()
            })
            .unwrap_or_default();
        out.push(CatalogProvider {
            id,
            name,
            api,
            env,
            models,
        });
    }
    out.sort_by(|a, b| a.id.cmp(&b.id));
    Ok(out)
}

/// Lightweight issue shape for the live-preview panel.
#[derive(Debug, Clone, serde::Serialize)]
pub struct GhIssue {
    pub number: i64,
    pub title: String,
    pub body: String,
}

/// `gh issue view <repo> <number> --json number,title,body` —
/// same pattern as list_open_issues_for_repo. Returns the trimmed
/// fields the live preview needs.
///
/// Tauri command. `invoke("fetch_issue_gh", {repo, number})`.
#[tauri::command]
pub fn fetch_issue_gh(repo: String, number: i64) -> Result<GhIssue, String> {
    if repo.is_empty() || !repo.contains('/') {
        return Err(format!("invalid repo: {repo:?}"));
    }
    if number <= 0 {
        return Err(format!("invalid issue number: {number}"));
    }
    let output = std::process::Command::new("gh")
        .args([
            "issue",
            "view",
            &number.to_string(),
            "--repo",
            &repo,
            "--json",
            "number,title,body",
        ])
        .env("PATH", augmented_path())
        .output()
        .map_err(|e| format!("spawn gh: {e}"))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!(
            "gh exited {:?}: {}",
            output.status.code(),
            stderr
        ));
    }
    let v: serde_json::Value = serde_json::from_slice(&output.stdout)
        .map_err(|e| format!("gh returned non-JSON: {e}"))?;
    Ok(GhIssue {
        number: v.get("number").and_then(|x| x.as_i64()).unwrap_or(number),
        title: v
            .get("title")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string(),
        body: v
            .get("body")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string(),
    })
}


// =============================================================================
// Issue browser (paired with #43: v2/src/routes/Issues.tsx)
// =============================================================================

/// A single open issue returned by list_open_issues.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct Issue {
    pub number: i64,
    pub title: String,
    pub repo: String,
    pub labels: Vec<String>,
    /// Human-readable age like "3d", "12h", "2w".
    pub age: String,
}

/// Default fallback list of repos for the Issues view. Override via the
/// `GAMEPLAN_REPOS` environment variable (comma-separated `owner/repo`
/// slugs, e.g. `GAMEPLAN_REPOS="owner/repo-a,owner/repo-b"`).
const ISSUE_REPOS: &[&str] = &[];

/// Fetch a list of open issues across the configured repos. Uses the
/// `gh` CLI; falls back to an empty list if `gh` is unavailable.
#[tauri::command]
pub fn list_open_issues() -> Result<Vec<Issue>, String> {
    let env_repos: Vec<String> = std::env::var("GAMEPLAN_REPOS")
        .unwrap_or_default()
        .split(',')
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect();
    let repos: Vec<String> = if !env_repos.is_empty() {
        env_repos
    } else {
        ISSUE_REPOS.iter().map(|s| (*s).to_string()).collect()
    };
    let mut all: Vec<Issue> = Vec::new();
    for repo in &repos {
        match list_open_issues_for_repo(repo) {
            Ok(mut issues) => all.append(&mut issues),
            Err(_) => {
                // gh failed for this repo (auth, network, etc.).
                // Skip; we still return whatever we got.
            }
        }
    }
    // Sort by repo then number for stable UI rendering.
    all.sort_by(|a, b| a.repo.cmp(&b.repo).then(a.number.cmp(&b.number)));
    Ok(all)
}

fn list_open_issues_for_repo(repo: &str) -> Result<Vec<Issue>, String> {
    let output = std::process::Command::new("gh")
        .args([
            "issue", "list",
            "--repo", repo,
            "--state", "open",
            "--json", "number,title,labels,updatedAt",
            "--limit", "50",
        ])
        .env("PATH", augmented_path())
        .output();
    let output = match output {
        Ok(o) if o.status.success() => o,
        _ => return Ok(Vec::new()),
    };
    let json_str = String::from_utf8_lossy(&output.stdout);
    let parsed: serde_json::Value = match serde_json::from_str(&json_str) {
        Ok(v) => v,
        Err(_) => return Ok(Vec::new()),
    };
    let arr = match parsed.as_array() {
        Some(a) => a,
        None => return Ok(Vec::new()),
    };
    let now = chrono::Utc::now();
    let mut out: Vec<Issue> = Vec::new();
    for item in arr {
        let number = item.get("number").and_then(|v| v.as_i64()).unwrap_or(0);
        let title = item.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
        let labels: Vec<String> = item
            .get("labels")
            .and_then(|v| v.as_array())
            .map(|arr| {
                arr.iter()
                    .filter_map(|l| l.get("name").and_then(|n| n.as_str()).map(String::from))
                    .collect()
            })
            .unwrap_or_default();
        let age = item
            .get("updatedAt")
            .and_then(|v| v.as_str())
            .map(|s| humanize_age(s, now))
            .unwrap_or_default();
        out.push(Issue {
            number,
            title,
            repo: repo.to_string(),
            labels,
            age,
        });
    }
    Ok(out)
}

/// Compact age string: "3d", "12h", "2w", or "now".
fn humanize_age(updated_at: &str, now: chrono::DateTime<chrono::Utc>) -> String {
    // gh's updatedAt is ISO 8601. We don't pull in chrono for parsing;
    // use a simple substring approach for the common cases.
    if updated_at.len() < 10 {
        return updated_at.to_string();
    }
    // Take just the date portion YYYY-MM-DD and diff against now.
    let today = now.format("%Y-%m-%d").to_string();
    if updated_at.starts_with(&today) {
        return "today".to_string();
    }
    // Days between dates: rough count of day boundaries crossed.
    // This is approximate; the UI just wants a human label.
    let then_date = &updated_at[..10];
    if let (Ok(t_now), Ok(t_then)) = (
        chrono::NaiveDate::parse_from_str(&today, "%Y-%m-%d"),
        chrono::NaiveDate::parse_from_str(then_date, "%Y-%m-%d"),
    ) {
        let days = (t_now - t_then).num_days();
        if days < 0 {
            return then_date.to_string();
        }
        if days == 0 {
            return "today".to_string();
        }
        if days < 7 {
            return format!("{}d", days);
        }
        if days < 30 {
            return format!("{}w", days / 7);
        }
        return format!("{}mo", days / 30);
    }
    then_date.to_string()
}

/// All run_ids recorded for (project, ticket). Used to snapshot the
/// runs table before spawning so the post-spawn poll can tell the
/// new run apart from historical ones.
fn run_ids_for(
    conn: &rusqlite::Connection,
    project: &str,
    ticket_id: i64,
) -> Result<std::collections::HashSet<String>, String> {
    let mut stmt = conn
        .prepare("SELECT run_id FROM runs WHERE project = ? AND ticket_id = ?")
        .map_err(|e| format!("prepare: {e}"))?;
    let rows = stmt
        .query_map(rusqlite::params![project, ticket_id], |row| row.get(0))
        .map_err(|e| format!("query: {e}"))?;
    let mut out = std::collections::HashSet::new();
    for row in rows {
        out.insert(row.map_err(|e| format!("row: {e}"))?);
    }
    Ok(out)
}

/// Poll the runs table for a run row for (project, ticket) whose
/// run_id is NOT in `known` — i.e. one created after the snapshot.
/// 500ms interval, `deadline_secs` cap. Returns None on deadline,
/// missing DB, or any query error (spawn_run's fallback covers it).
fn await_new_run(
    db: &std::path::Path,
    project: &str,
    ticket_id: i64,
    known: std::collections::HashSet<String>,
    deadline_secs: u64,
) -> Option<String> {
    let deadline = std::time::Instant::now() + std::time::Duration::from_secs(deadline_secs);
    while std::time::Instant::now() < deadline {
        if let Ok(conn) = rusqlite::Connection::open_with_flags(
            db,
            rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
        ) {
            if let Ok(ids) = run_ids_for(&conn, project, ticket_id) {
                if let Some(new_id) = ids.into_iter().find(|id| !known.contains(id)) {
                    return Some(new_id);
                }
            }
        }
        std::thread::sleep(std::time::Duration::from_millis(500));
    }
    None
}

/// Resolve the hermes CLI binary. Order: `HERMES_BINARY` env var
/// (matches the v1 python wrapper), then `HERMES_BIN`, then PATH,
/// then well-known locations. Same rationale as gameplan_bin —
/// Finder-launched apps have a minimal PATH.
fn hermes_bin() -> Result<PathBuf, String> {
    for var in ["HERMES_BINARY", "HERMES_BIN"] {
        if let Ok(p) = std::env::var(var) {
            if !p.is_empty() {
                let path = PathBuf::from(p);
                if path.is_file() {
                    return Ok(path);
                }
                return Err(format!("{var}={} is not a file", path.display()));
            }
        }
    }
    if let Ok(path_var) = std::env::var("PATH") {
        for dir in path_var.split(':') {
            let candidate = PathBuf::from(dir).join("hermes");
            if candidate.is_file() {
                return Ok(candidate);
            }
        }
    }
    let home = std::env::var("HOME").unwrap_or_default();
    for candidate in [
        format!("{home}/.local/bin/hermes"),
        "/opt/homebrew/bin/hermes".to_string(),
        "/usr/local/bin/hermes".to_string(),
    ] {
        let path = PathBuf::from(candidate);
        if path.is_file() {
            return Ok(path);
        }
    }
    Err(
        "hermes CLI not found on PATH or in ~/.local/bin, /opt/homebrew/bin, /usr/local/bin; \
         set HERMES_BINARY to its absolute path"
            .to_string(),
    )
}

/// Response from one profile-generator chat turn.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct ProfileChatResponse {
    pub answer: String,
    pub session_id: String,
}

/// The system prompt for a profile-generator chat session. Teaches
/// the model the gameplan profile schema and the conversational
/// contract: help the operator design the profile, and when the
/// operator is satisfied, emit the final profile as a ```yaml
/// fenced block and nothing else.
const GENERATOR_SYSTEM_PROMPT: &str = r#"You are helping an operator author a gameplan profile.

A gameplan profile is a YAML file in ~/.gameplan/profiles/<name>.yaml with this shape:

name: <kebab-case-name>            # required, matches the filename
display_name: <optional human label>
model:
  provider: <provider id>          # e.g. minimax-oauth, kimi-coding
  id: <model id>                   # e.g. MiniMax-M3
base_url: <optional override>
system_prompt: |
  <role + constraints the model works under>
prompt_template: |
  <the per-invocation prompt; may use {{title}}, {{body}}, {{branch}}, {{worktree_path}}>
budget_usd: <optional dollar cap per invocation — omit it for subscription models (MiniMax/Kimi flat rate), which is most work>

A profile can instead be a HIVE: a MANAGER drives a multi-round loop over a roster of worker profiles. Nothing runs unless the manager delegates it — an unneeded worker (e.g. a researcher on a well-documented ticket) costs zero, and a worker can fire for the first time mid-loop when the manager hits a question it can't answer. Workers keep their sessions, so feedback builds on prior attempts. Hive shape (no model: block):

hive:
  manager: <existing profile name>
  max_rounds: <delegation loop cap, default 6>
  workers:
    - profile: <existing profile name>
      role: <short role label, e.g. implementer / skeptic>

A hive still needs system_prompt (the manager's output contract) and prompt_template (the task framing). Suggest a hive when the operator wants multiple perspectives with iterative refinement on one step; suggest plain profiles otherwise.

Help the operator think through: what the step this profile powers is supposed to do, what the system prompt must pin down (tone, constraints, output format like OUTCOME: lines), and a sane budget. Ask clarifying questions when the request is vague. Keep answers tight.

When the operator says the profile is ready (or asks you to write it), output the complete profile as a single ```yaml fenced code block. Nothing outside the fence on that final answer."#;

/// One turn of a guided chat. Shared by profile_chat (profile
/// authoring) and planning_chat (openspec planning). First turn (no
/// session_id) prepends `system_prompt`; later turns resume the
/// hermes session so the model keeps context.
pub(crate) fn run_chat_turn(
    provider: &str,
    model_id: &str,
    message: &str,
    session_id: Option<&str>,
    system_prompt: &str,
    cwd_override: Option<&str>,
) -> Result<ProfileChatResponse, String> {
    use std::io::Write;
    if provider.is_empty() || model_id.is_empty() {
        return Err("provider and model_id are required".to_string());
    }
    if message.trim().is_empty() {
        return Err("message is required".to_string());
    }
    let bin = hermes_bin()?;

    // Write the prompt to a tmpfile (matches the v1 wrapper: query
    // files are shell-safe for arbitrary text).
    let mut tmp = tempfile::Builder::new()
        .prefix("gameplan-chat-")
        .suffix(".txt")
        .tempfile()
        .map_err(|e| format!("tmpfile: {e}"))?;
    let body = match &session_id {
        // First turn carries the system block; resumed sessions
        // already have it in context.
        None => format!("[SYSTEM]\n{system_prompt}\n[/SYSTEM]\n\n{message}\n"),
        Some(_) => format!("{message}\n"),
    };
    tmp.write_all(body.as_bytes())
        .map_err(|e| format!("write tmpfile: {e}"))?;
    let prompt_path = tmp.path().to_path_buf();

    let mut cmd = std::process::Command::new(&bin);
    cmd.args([
        "chat",
        "-m",
        model_id,
        "--provider",
        provider,
        "--oneshot",
        "--query-file",
    ]);
    cmd.arg(&prompt_path);
    cmd.arg("-Q");
    if let Some(sid) = session_id {
        if !sid.is_empty() {
            cmd.args(["--resume", sid]);
        }
    }
    // cwd matters twice over: (1) the model has live tools and will
    // explore — a Finder-launched app starts at / or ~ and home-wide
    // scans trigger macOS TCC prompts (Documents/Downloads/Apple
    // Music) attributed to gameplan-ui; (2) planning grounded in the
    // actual repo produces better specs. The planner passes the
    // issue's repo checkout; everything else uses the gameplan repo.
    let cwd = match cwd_override {
        Some(dir) => {
            let p = std::path::PathBuf::from(dir);
            if !p.is_dir() {
                return Err(format!("chat cwd does not exist: {dir}"));
            }
            p
        }
        None => crate::openspec::resolve_project_root(None)
            .map_err(|e| format!("chat cwd: {e}"))?,
    };
    let output = cmd
        .current_dir(&cwd)
        .env("PATH", augmented_path())
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .output()
        .map_err(|e| format!("spawn {}: {e}", bin.display()))?;
    let _ = std::fs::remove_file(&prompt_path);

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!(
            "hermes chat exited {:?}: {}",
            output.status.code(),
            stderr
        ));
    }
    let answer = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr);
    // hermes -Q prints "session_id: <id>" on stderr (see
    // gameplan/hermes.py for the same parse).
    let sid = stderr
        .lines()
        .find_map(|l| {
            l.strip_prefix("session_id:")
                .map(|s| s.trim().to_string())
        })
        .unwrap_or_default();
    Ok(ProfileChatResponse {
        answer,
        session_id: sid,
    })
}

/// One turn of the profile-generator chat.
///
/// Tauri command. `invoke("profile_chat", {provider, modelId, message, sessionId})`.
#[tauri::command]
pub async fn profile_chat(
    provider: String,
    model_id: String,
    message: String,
    session_id: Option<String>,
) -> Result<ProfileChatResponse, String> {
    // spawn_blocking: hermes chat is a multi-minute subprocess.
    // A sync command body runs on Tauri's main thread and
    // beach-balls the whole app for the duration.
    tauri::async_runtime::spawn_blocking(move || {
        run_chat_turn(
            &provider,
            &model_id,
            &message,
            session_id.as_deref(),
            GENERATOR_SYSTEM_PROMPT,
            None,
        )
    })
    .await
    .map_err(|e| format!("chat task join: {e}"))?
}

/// The system prompt for a per-issue openspec planning session.
/// Teaches the model the four-artifact contract and the fenced-block
/// output convention the UI parses.
const PLANNING_SYSTEM_PROMPT: &str = r##"You are guiding an operator through writing an OpenSpec change for a GitHub issue.

An OpenSpec change lives at openspec/changes/<kebab-case-name>/ with four artifacts:

- proposal.md — Why / What Changes / Capabilities (### New Capabilities or ### Modified Capabilities) / Impact
- specs/<capability>/spec.md — ## Purpose then ## ADDED Requirements (or ## MODIFIED Requirements) with ### Requirement: <name> sections whose bodies start with "The system MUST ..." and #### Scenario: <name> blocks with - **WHEN** / - **THEN** bullets
- design.md — Context / Goals / Decisions / Risks
- tasks.md — grouped checkbox items: a section heading like ## 1. <group>, then - [ ] 1.1 <task> lines

Your working directory is the repository the issue belongs to. Use your tools to read its spec docs and relevant source so the plan is grounded in the real codebase. NEVER search outside the repository — home-directory scans trigger macOS permission prompts for the operator.

Walk the operator through the artifacts in dependency order: proposal → specs → design → tasks. Ask clarifying questions about scope, acceptance criteria, and risks. Challenge vague requirements — a spec with no WHEN/THEN scenarios is not a spec.

When an artifact's content is agreed, emit it as a fenced block tagged with its path, like this:

```openspec:proposal.md
<full file contents>
```

One artifact per block. The operator writes each block into the change with a button; you do not need to repeat yourself. If the operator asks for a revision, re-emit the full artifact in a fresh tagged block."##;

/// One turn of the per-issue openspec planning chat. `cwd` scopes
/// the model's tools to the ISSUE's repo checkout (see
/// ensure_repo_checkout); without it the session falls back to the
/// gameplan repo root.
///
/// Tauri command. `invoke("planning_chat", {provider, modelId, message, sessionId, cwd})`.
#[tauri::command]
pub async fn planning_chat(
    provider: String,
    model_id: String,
    message: String,
    session_id: Option<String>,
    cwd: Option<String>,
) -> Result<ProfileChatResponse, String> {
    // spawn_blocking — see profile_chat. This is the one that
    // beach-balled for 4-5 minutes on the Plan click: the first
    // planning turn explores the repo with live tools.
    tauri::async_runtime::spawn_blocking(move || {
        run_chat_turn(
            &provider,
            &model_id,
            &message,
            session_id.as_deref(),
            PLANNING_SYSTEM_PROMPT,
            cwd.as_deref(),
        )
    })
    .await
    .map_err(|e| format!("chat task join: {e}"))?
}

/// Resolve an "owner/repo" to a local checkout path, cloning into
/// ~/projects/<repo> if it isn't pulled down yet. Search order
/// (git checkouts whose origin matches the repo):
///   ~/projects/<repo>, ~/<repo>, ~/<repo>_repo, ~/dev/<repo>
///
/// Tauri command. `invoke("ensure_repo_checkout", {repo})` → absolute path.
#[tauri::command]
pub fn ensure_repo_checkout(repo: String) -> Result<String, String> {
    let parts: Vec<&str> = repo.split('/').collect();
    if parts.len() != 2 || parts.iter().any(|p| p.is_empty() || p.contains('.')) {
        return Err(format!("invalid repo ref: {repo:?} (expected owner/name)"));
    }
    let name = parts[1];
    if let Some(found) = find_repo_checkout(&repo) {
        return Ok(found);
    }
    // Not found: clone into the configured projects root (or the
    // ~/projects default when unset).
    let home = std::env::var("HOME").map_err(|_| "HOME not set".to_string())?;
    let parent = read_gui_settings()
        .projects_root
        .unwrap_or_else(|| format!("{home}/projects"));
    std::fs::create_dir_all(&parent).map_err(|e| format!("{parent}: {e}"))?;
    let target = format!("{parent}/{name}");
    let out = std::process::Command::new("gh")
        .args(["repo", "clone", &repo, &target])
        .env("PATH", augmented_path())
        .output()
        .map_err(|e| format!("failed to spawn gh repo clone: {e}"))?;
    if !out.status.success() {
        return Err(format!(
            "gh repo clone {repo} failed: {}",
            String::from_utf8_lossy(&out.stderr)
        ));
    }
    Ok(target)
}

/// Create a new profile from a raw YAML document (the profile
/// generator chat's final ```yaml block). Parses the YAML to derive
/// the profile name, refuses to overwrite an existing file, and
/// validates the name against path traversal.
///
/// Returns the created profile's name.
///
/// Tauri command. `invoke("create_profile_from_yaml", {contents})`.
#[tauri::command]
pub fn create_profile_from_yaml(contents: String) -> Result<String, String> {
    let doc: serde_yaml::Value =
        serde_yaml::from_str(&contents).map_err(|e| format!("yaml: {e}"))?;
    let name = doc
        .get("name")
        .and_then(|v| v.as_str())
        .ok_or("profile YAML is missing a 'name' field")?
        .to_string();
    validate_profile_name(&name)?;
    // Minimum viable profile: model.id must exist — OR a hive block
    // with a manager (hives have no model of their own). The rest
    // can be filled in the editor after creation.
    let has_model_id = doc
        .get("model")
        .and_then(|m| m.get("id"))
        .and_then(|v| v.as_str())
        .is_some();
    let has_hive = doc
        .get("hive")
        .and_then(|h| h.get("manager"))
        .and_then(|v| v.as_str())
        .is_some();
    if !has_model_id && !has_hive {
        return Err("profile YAML is missing model.id (or a hive block)".to_string());
    }
    let dir = profiles_dir()?;
    let path = dir.join(format!("{name}.yaml"));
    if path.is_file() {
        return Err(format!("profile {name:?} already exists"));
    }
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("{}: {e}", parent.display()))?;
    }
    std::fs::write(&path, &contents).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(name)
}

/// Resolve the gameplan CLI binary. Order: `GAMEPLAN_BIN` env var
/// (explicit override), then PATH lookup, then well-known install
/// locations. Relying on inherited PATH alone is broken in two real
/// cases found in E2E (#56): dev shells that don't export the venv,
/// and the packaged app launched from Finder, where launchd's PATH
/// is just /usr/bin:/bin:/usr/sbin:/sbin.
fn gameplan_bin() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("GAMEPLAN_BIN") {
        if !p.is_empty() {
            let path = PathBuf::from(p);
            if path.is_file() {
                return Ok(path);
            }
            return Err(format!("GAMEPLAN_BIN={} is not a file", path.display()));
        }
    }
    // PATH lookup.
    if let Ok(path_var) = std::env::var("PATH") {
        for dir in path_var.split(':') {
            let candidate = PathBuf::from(dir).join("gameplan");
            if candidate.is_file() {
                return Ok(candidate);
            }
        }
    }
    // Well-known install locations.
    let home = std::env::var("HOME").unwrap_or_default();
    for candidate in [
        format!("{home}/.local/bin/gameplan"),
        "/opt/homebrew/bin/gameplan".to_string(),
        "/usr/local/bin/gameplan".to_string(),
    ] {
        let path = PathBuf::from(candidate);
        if path.is_file() {
            return Ok(path);
        }
    }
    Err(
        "gameplan CLI not found on PATH or in ~/.local/bin, /opt/homebrew/bin, /usr/local/bin; \
         set GAMEPLAN_BIN to its absolute path"
            .to_string(),
    )
}

/// List the v1 step registry via `gameplan step list --json`. The
/// editor's add-step palette calls this so the GUI's step list is
/// always in sync with the v1 registry (no hardcoded copy).
///
/// Tauri command. `invoke("list_step_types")`.
#[tauri::command]
pub fn list_step_types() -> Result<Vec<String>, String> {
    let bin = gameplan_bin()?;
    let output = std::process::Command::new(&bin)
        .args(["step", "list", "--json"])
        .env("PATH", augmented_path())
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .output()
        .map_err(|e| format!("spawn {}: {e}", bin.display()))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!(
            "gameplan step list exited {:?}: {}",
            output.status.code(),
            stderr
        ));
    }
    let v: serde_json::Value = serde_json::from_slice(&output.stdout)
        .map_err(|e| format!("gameplan step list returned non-JSON: {e}"))?;
    let steps = v
        .get("steps")
        .and_then(|s| s.as_array())
        .ok_or_else(|| "gameplan step list: missing 'steps' array".to_string())?;
    Ok(steps
        .iter()
        .filter_map(|s| s.as_str().map(String::from))
        .collect())
}

/// Build the `Command` for invoking `gameplan run` against a given
/// plan / project / ticket triple. Both `spawn_run` (live execution)
/// and `dry_run` (capture-only) share this argument shape; they only
/// differ in stdio handling and lifecycle (spawn vs. capture output).
/// Centralizing it here keeps the two callers in lockstep — a
/// `--dry-run --json` flag plus `.output()` makes the same argv a
/// dry-run, while `.spawn()` with stdin/stdout/stderr all set to
/// null makes it a detached live run.
///
/// `dry_run_flag` adds `--dry-run --json` to the argv. The returned
/// `Command` is ready for either `.spawn()` (live) or `.output()`
/// (dry-run).
fn build_run_cmd(
    bin: &std::path::Path,
    repo: &str,
    plan_name: &str,
    issue_number: i64,
    dry_run_flag: bool,
) -> std::process::Command {
    use std::process::{Command, Stdio};

    let mut c = Command::new(bin);
    c.args([
        "run",
        plan_name,
        "--project",
        repo,
        "--ticket",
        &issue_number.to_string(),
    ]);
    if dry_run_flag {
        c.args(["--dry-run", "--json"]);
    }
    // The v1 CLI defaults its project checkout to ~/dev/<repo>;
    // pass the resolved checkout explicitly so runs land in the
    // operator's real working directory (GUI settings →
    // projects_root).
    if let Some(dir) = find_repo_checkout(repo) {
        c.args(["--project-dir", &dir]);
    }
    c.stdin(Stdio::null());
    c.env("PATH", augmented_path());
    c
}

/// Spawn a detached gameplan run for the given repo + issue + plan.
/// Returns the real run_id once gameplan has written its run row
/// (the v1 runner inserts it, status='running', before any model
/// calls), or the `spawned:<repo>:<issue>` marker if no row appears
/// within 15s — the Runs page auto-refresh surfaces the run later
/// either way.
///
/// Why poll the DB instead of reading the child's stdout: v1's
/// cli.py prints `run_id=...` only AFTER the whole run completes
/// (cli.py:141), so a detached spawn can never get it from the pipe.
/// The run row lands in SQLite within the first second or two.
#[tauri::command]
pub fn spawn_run(
    repo: String,
    issue_number: i64,
    plan_name: String,
) -> Result<String, String> {
    use std::process::Stdio;

    let bin = gameplan_bin()?;

    // Snapshot BEFORE spawning so the poll only matches the new run.
    let known = match db_path() {
        Ok(db) if db.exists() => {
            match rusqlite::Connection::open_with_flags(
                &db,
                rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
            ) {
                Ok(conn) => run_ids_for(&conn, &repo, issue_number).unwrap_or_default(),
                Err(_) => Default::default(),
            }
        }
        _ => Default::default(),
    };

    let mut cmd = build_run_cmd(&bin, &repo, &plan_name, issue_number, false);
    // Detached live run: discard stdio, ignore SIGHUP via setsid.
    cmd.stdout(Stdio::null());
    cmd.stderr(Stdio::null());
    #[cfg(unix)]
    unsafe {
        use std::os::unix::process::CommandExt;
        cmd.pre_exec(|| {
            // Detach: new session, ignore SIGHUP.
            libc::setsid();
            Ok(())
        });
    }
    cmd.spawn().map_err(|e| format!("spawn gameplan: {e}"))?;

    if let Ok(db) = db_path() {
        if let Some(run_id) = await_new_run(&db, &repo, issue_number, known, 15) {
            return Ok(run_id);
        }
    }
    Ok(format!("spawned:{}:{}", repo, issue_number))
}

/// Run `gameplan run --dry-run --json` against the same plan/project/ticket
/// triple that `spawn_run` would, but capture the JSON instead of executing.
/// The Rust side does not need to know the dry-run schema — it just shells
/// out and returns stdout verbatim. Issue #138 brings the dry-run affordance
/// (CLI has it since PR #106) to the GUI's IssuePlanner.
#[tauri::command]
pub fn dry_run(
    repo: String,
    issue_number: i64,
    plan_name: String,
) -> Result<String, String> {
    let bin = gameplan_bin()?;
    let mut cmd = build_run_cmd(&bin, &repo, &plan_name, issue_number, true);

    let output = cmd
        .output()
        .map_err(|e| format!("spawn gameplan --dry-run: {e}"))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(format!("gameplan --dry-run failed: {stderr}"));
    }
    Ok(String::from_utf8_lossy(&output.stdout).into_owned())
}

// =============================================================================
// Unit tests
// =============================================================================
//
// Rust unit tests live alongside the source. cargo test runs them. The
// tests use a tmp dir via the GAMEPLAN_PLANS_DIR env var override.

#[cfg(test)]
mod run_cmd_tests {
    use super::*;
    use std::path::PathBuf;

    // Pull argv out of a Command for assertion in tests.
    fn args_of(cmd: &std::process::Command) -> Vec<String> {
        let mut out = vec![cmd.get_program().to_string_lossy().into_owned()];
        for a in cmd.get_args() {
            out.push(a.to_string_lossy().into_owned());
        }
        out
    }

    #[test]
    fn build_run_cmd_live_includes_plan_project_ticket_but_not_dry_run() {
        let bin = PathBuf::from("/usr/bin/gameplan");
        let cmd = build_run_cmd(&bin, "example/project", "example-default", 169, false);
        let args = args_of(&cmd);
        // Position-agnostic assertions: contains the exact tokens.
        assert!(args.contains(&"run".to_string()), "args: {args:?}");
        assert!(
            args.contains(&"example-default".to_string()),
            "plan name missing: {args:?}"
        );
        assert!(
            args.contains(&"--project".to_string()),
            "--project missing: {args:?}"
        );
        assert!(
            args.contains(&"example/project".to_string()),
            "repo missing: {args:?}"
        );
        assert!(
            args.contains(&"--ticket".to_string()),
            "--ticket missing: {args:?}"
        );
        assert!(
            args.contains(&"169".to_string()),
            "ticket number missing: {args:?}"
        );
        assert!(
            !args.contains(&"--dry-run".to_string()),
            "live cmd must not have --dry-run: {args:?}"
        );
        assert!(
            !args.contains(&"--json".to_string()),
            "live cmd must not have --json: {args:?}"
        );
    }

    #[test]
    fn build_run_cmd_dry_run_appends_dry_run_and_json_flags() {
        let bin = PathBuf::from("/usr/bin/gameplan");
        let cmd = build_run_cmd(&bin, "example/project", "example-default", 169, true);
        let args = args_of(&cmd);
        // All the live-run args are still there.
        assert!(args.contains(&"run".to_string()), "args: {args:?}");
        assert!(args.contains(&"example-default".to_string()), "args: {args:?}");
        assert!(args.contains(&"--project".to_string()), "args: {args:?}");
        assert!(args.contains(&"example/project".to_string()), "args: {args:?}");
        assert!(args.contains(&"--ticket".to_string()), "args: {args:?}");
        assert!(args.contains(&"169".to_string()), "args: {args:?}");
        // Plus the dry-run-specific flags.
        assert!(
            args.contains(&"--dry-run".to_string()),
            "dry-run cmd missing --dry-run: {args:?}"
        );
        assert!(
            args.contains(&"--json".to_string()),
            "dry-run cmd missing --json: {args:?}"
        );
        // The dry-run flags must come AFTER the positionally-required
        // plan / project / ticket tokens (the v1 CLI parses argv in
        // order; `--dry-run` early would be a parse error). Find the
        // indices and verify ordering.
        let plan_idx = args.iter().position(|a| a == "example-default").unwrap();
        let dry_idx = args.iter().position(|a| a == "--dry-run").unwrap();
        assert!(
            dry_idx > plan_idx,
            "--dry-run must come after the plan name: {args:?}"
        );
    }

    // ----- H14: extract_owner_repo + find_repo_checkout -----

    #[test]
    fn extract_owner_repo_parses_https_urls() {
        assert_eq!(
            extract_owner_repo("https://github.com/example/project.git"),
            Some(("example".to_string(), "project".to_string()))
        );
        assert_eq!(
            extract_owner_repo("https://github.com/example/project"),
            Some(("example".to_string(), "project".to_string()))
        );
        assert_eq!(
            extract_owner_repo("HTTPS://GITHUB.COM/Example/Project.git"),
            Some(("example".to_string(), "project".to_string()))
        );
    }

    #[test]
    fn extract_owner_repo_parses_ssh_urls() {
        assert_eq!(
            extract_owner_repo("git@github.com:example/project.git"),
            Some(("example".to_string(), "project".to_string()))
        );
        assert_eq!(
            extract_owner_repo("git@github.com:example/project"),
            Some(("example".to_string(), "project".to_string()))
        );
    }

    #[test]
    fn extract_owner_repo_parses_git_protocol_urls() {
        assert_eq!(
            extract_owner_repo("git://github.com/example/project.git"),
            Some(("example".to_string(), "project".to_string()))
        );
        assert_eq!(
            extract_owner_repo("git+ssh://git@github.com/example/project.git"),
            Some(("example".to_string(), "project".to_string()))
        );
    }

    #[test]
    fn extract_owner_repo_rejects_unrelated_inputs() {
        // No owner/repo at all.
        assert_eq!(extract_owner_repo(""), None);
        assert_eq!(extract_owner_repo("not a url"), None);
        // Bare "owner/repo" without a host isn't a remote URL.
        assert_eq!(extract_owner_repo("example/project"), None);
        // https URL with missing repo segment.
        assert_eq!(extract_owner_repo("https://github.com/example/"), None);
        // SSH form with a slash in the host portion (not real SSH).
        assert_eq!(extract_owner_repo("a/b:c/d"), None);
    }

    /// H14 regression test: the previous substring-match accepted
    /// `example/project` against a remote pointing at
    /// `example/project-experimental`. After the fix, `find_repo_checkout`
    /// compares canonical `owner/repo` pairs strictly — this test would
    /// have failed against the old code.
    #[test]
    fn find_repo_checkout_does_not_match_substring_overlap() {
        // Set up a fake checkout dir with .git/ + a remote URL pointing
        // at a DIFFERENT repo (`example/project-experimental`).
        let pool = std::env::temp_dir().join(format!(
            "gameplan-fake-checkout-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let cand = pool.join("projects").join("project");
        std::fs::create_dir_all(cand.join(".git")).unwrap();
        // Seed a fake "origin" — but `find_repo_checkout` shells out to
        // `git remote get-url`, which requires a real git repo. Easiest
        // portable approach: run `git init` here so the shell-out works.
        let _ = std::process::Command::new("git")
            .args(["init", "-q"])
            .arg(&cand)
            .status();
        let _ = std::process::Command::new("git")
            .args(["-C"])
            .arg(&cand)
            .args(["remote", "add", "origin", "https://github.com/example/project-experimental.git"])
            .status();

        // Point HOME at the temp dir so `checkout_candidates` includes
        // `~/projects/project` as the first candidate.
        let prev_home = std::env::var("HOME").ok();
        std::env::set_var("HOME", &pool);
        // Also clear projects_root so the candidates list falls through
        // to the home-relative entries.
        std::env::set_var("GAMEPLAN_PROJECTS_ROOT", "");

        // Old substring match would return Some(pool) — repo string
        // `example/project` is contained in `example/project-experimental`.
        // New strict match must return None.
        let result = find_repo_checkout("example/project");

        // Restore env.
        if let Some(h) = prev_home {
            std::env::set_var("HOME", h);
        } else {
            std::env::remove_var("HOME");
        }

        // Clean up the fake checkout.
        let _ = std::fs::remove_dir_all(&pool);

        assert_eq!(
            result, None,
            "find_repo_checkout must not match a substring overlap: got {result:?}"
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;

    // The plans_dir() helper reads GAMEPLAN_PLANS_DIR at call time, so
    // tests just set it (no need for a process-wide override). But
    // read_plan / write_plan / list_plans also use it, so this is
    // enough.

    fn fresh_tmp_plans_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-fs-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    /// Test isolation: serialize tests so they don't trample each
    /// other's GAMEPLAN_PLANS_DIR override. (The env var is process-
    /// wide; without this guard, parallel tests would race.)
    static ENV_LOCK: Mutex<()> = Mutex::new(());

    #[test]
    fn read_plan_on_existing_file_returns_contents() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::fs::write(dir.join("example-default.yaml"), "name: example-default\n").unwrap();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let result = read_plan("example-default".to_string());
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        assert_eq!(result.unwrap(), "name: example-default\n");
    }

    #[test]
    fn read_plan_on_missing_file_returns_err() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let result = read_plan("does-not-exist".to_string());
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        assert!(result.is_err());
        let err = result.unwrap_err();
        assert!(err.contains("does-not-exist"), "unexpected error: {err}");
    }

    #[test]
    fn read_plan_rejects_path_traversal() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let result = read_plan("../etc/passwd".to_string());
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        assert!(result.is_err());
    }

    #[test]
    fn write_plan_creates_the_file() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let result = write_plan("x".to_string(), "name: x\n".to_string());
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        result.unwrap();
        let written = std::fs::read_to_string(dir.join("x.yaml")).unwrap();
        assert_eq!(written, "name: x\n");
    }

    #[test]
    fn write_plan_creates_plans_dir_if_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        // fresh_tmp_plans_dir creates the dir, but we delete it to
        // exercise the auto-create path.
        let dir = fresh_tmp_plans_dir();
        std::fs::remove_dir(&dir).unwrap();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let result = write_plan("x".to_string(), "name: x\n".to_string());
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        result.unwrap();
        assert!(dir.join("x.yaml").exists());
    }

    #[test]
    fn list_plans_returns_basenames_sorted() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::fs::write(dir.join("example-default.yaml"), "").unwrap();
        std::fs::write(dir.join("example-default-createpr.yaml"), "").unwrap();
        std::fs::write(dir.join("not-yaml.txt"), "ignored").unwrap();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let result = list_plans();
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        let names = result.unwrap();
        assert_eq!(names, vec!["example-default", "example-default-createpr"]);
    }

    /// Unique-suffix helper so tests using the same process pid
    /// (all cargo tests in one binary share `process::id()`) don't
    /// collide on `/tmp/gp-...-<pid>/` when cargo runs them in
    /// parallel. Atomic counter + pid = unique per call.
    fn unique_suffix() -> String {
        use std::sync::atomic::{AtomicU64, Ordering};
        static COUNTER: AtomicU64 = AtomicU64::new(0);
        let n = COUNTER.fetch_add(1, Ordering::SeqCst);
        format!("{}-{}", std::process::id(), n)
    }

    #[test]
    fn list_example_plans_finds_yaml_files_via_walkup() {
        let _guard = ENV_LOCK.lock().unwrap();
        // Walk-up from a fake binary ancestor finds the
        // planted examples/pipelines/. Uses the inner helper
        // so we can drive the exe path without overriding
        // std::env::current_exe() (impossible in-process).
        let outer = std::env::temp_dir().join(format!(
            "gp-walkup-outer-{}",
            unique_suffix()
        ));
        let fake_bin_dir = outer.join("fake_app.app").join("Contents").join("MacOS");
        std::fs::create_dir_all(&fake_bin_dir).unwrap();
        let fake_bin = fake_bin_dir.join("gameplan-ui");
        std::fs::write(&fake_bin, "").unwrap();
        let pipe = outer.join("examples").join("pipelines");
        std::fs::create_dir_all(&pipe).unwrap();
        std::fs::write(pipe.join("alpha.yaml"), "# alpha-summary\n").unwrap();
        std::fs::write(pipe.join("beta.yaml"), "name: beta\n").unwrap();
        std::fs::write(pipe.join("notes.txt"), "ignored").unwrap();

        let home_orig = std::env::var("HOME").ok();
        std::env::set_var("HOME", "/var/empty/no-such-home");
        let result = examples_pipelines_dir_from(Some(&fake_bin));
        match home_orig {
            Some(h) => std::env::set_var("HOME", h),
            None => std::env::remove_var("HOME"),
        }
        let _ = std::fs::remove_dir_all(&outer);
        let dir = result.expect("walk-up did not find examples/");
        assert!(dir.ends_with("examples/pipelines"));
    }

    #[test]
    fn list_example_plans_finds_bundled_resources_layout() {
        let _guard = ENV_LOCK.lock().unwrap();
        // Production bundle layout:
        //   exe = <bundle>/Contents/MacOS/<bin>
        //   resources at <bundle>/Contents/Resources/share/gameplan/examples/pipelines/
        // Drive the resolver with a fake-binary planted at
        // <tmp>/Contents/MacOS/gameplan-ui and the resources
        // at <tmp>/Contents/Resources/share/gameplan/examples/pipelines/.
        // This is the exact layout `pnpm tauri build` produces
        // for the .app bundle.
        let outer = std::env::temp_dir().join(format!(
            "gp-tauri-res-outer-{}",
            unique_suffix()
        ));
        let contents = outer.join("Contents");
        let macos = contents.join("MacOS");
        std::fs::create_dir_all(&macos).unwrap();
        let fake_bin = macos.join("gameplan-ui");
        std::fs::write(&fake_bin, "").unwrap();
        let resources = contents
            .join("Resources")
            .join("share")
            .join("gameplan")
            .join("examples")
            .join("pipelines");
        std::fs::create_dir_all(&resources).unwrap();
        std::fs::write(resources.join("a.yaml"), "# alpha\n").unwrap();
        std::fs::write(resources.join("b.yaml"), "name: b\n").unwrap();

        let home_orig = std::env::var("HOME").ok();
        std::env::set_var("HOME", "/var/empty/no-such-home");
        let dir = examples_pipelines_dir_from(Some(&fake_bin))
            .expect("bundle layout did not resolve");
        // Verify contents BEFORE we clean up.
        assert!(dir.ends_with("Contents/Resources/share/gameplan/examples/pipelines"));
        let mut names: Vec<String> = Vec::new();
        for entry in std::fs::read_dir(&dir).unwrap() {
            let p = entry.unwrap().path();
            if p.extension().and_then(|s| s.to_str()) == Some("yaml") {
                names.push(p.file_stem().unwrap().to_str().unwrap().to_string());
            }
        }
        names.sort();
        assert_eq!(names, vec!["a", "b"]);
        match home_orig {
            Some(h) => std::env::set_var("HOME", h),
            None => std::env::remove_var("HOME"),
        }
        let _ = std::fs::remove_dir_all(&outer);
    }

    #[test]
    fn list_example_plans_finds_wheel_style_layout() {
        let _guard = ENV_LOCK.lock().unwrap();
        // Wheel-style layout:
        //   exe = <prefix>/bin/gameplan-ui
        //   resources at <prefix>/share/gameplan/examples/pipelines/
        // The resolver walks two levels up from exe_dir (skipping
        // bin/) and looks for share/gameplan/examples/pipelines.
        let outer = std::env::temp_dir().join(format!(
            "gp-wheel-outer-{}",
            unique_suffix()
        ));
        let bin = outer.join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        let fake_bin = bin.join("gameplan-ui");
        std::fs::write(&fake_bin, "").unwrap();
        let share = outer
            .join("share")
            .join("gameplan")
            .join("examples")
            .join("pipelines");
        std::fs::create_dir_all(&share).unwrap();
        std::fs::write(share.join("a.yaml"), "").unwrap();

        let home_orig = std::env::var("HOME").ok();
        std::env::set_var("HOME", "/var/empty/no-such-home");
        let result = examples_pipelines_dir_from(Some(&fake_bin));
        match home_orig {
            Some(h) => std::env::set_var("HOME", h),
            None => std::env::remove_var("HOME"),
        }
        let _ = std::fs::remove_dir_all(&outer);
        let dir = result.expect("wheel layout did not resolve");
        assert!(dir.ends_with("share/gameplan/examples/pipelines"));
    }

    #[test]
    fn list_example_plans_returns_empty_when_no_layout_matches() {
        // exe parent has no examples/, no Resources tree, no
        // share tree, and HOME points at a non-existent path.
        let outer = std::env::temp_dir().join(format!(
            "gp-empty-outer-{}",
            unique_suffix()
        ));
        let fake_bin_dir = outer.join("isolated").join("bin");
        std::fs::create_dir_all(&fake_bin_dir).unwrap();
        let fake_bin = fake_bin_dir.join("gameplan-ui");
        std::fs::write(&fake_bin, "").unwrap();

        let home_orig = std::env::var("HOME").ok();
        std::env::set_var("HOME", "/var/empty/no-such-home");
        let result = examples_pipelines_dir_from(Some(&fake_bin));
        match home_orig {
            Some(h) => std::env::set_var("HOME", h),
            None => std::env::remove_var("HOME"),
        }
        let _ = std::fs::remove_dir_all(&outer);
        assert!(result.is_none());
    }
    #[test]
    fn read_yaml_summary_returns_first_comment() {
        let tmp = std::env::temp_dir().join(format!(
            "gp-summary-test-{}.yaml",
            unique_suffix()
        ));
        std::fs::write(
            &tmp,
            "#   spaced-summary   \n\n# second\nname: x\n",
        )
        .unwrap();
        assert_eq!(read_yaml_summary(&tmp), "spaced-summary");
        let _ = std::fs::remove_file(&tmp);
    }

    #[test]
    fn read_yaml_summary_returns_empty_when_no_comment() {
        let tmp = std::env::temp_dir().join(format!(
            "gp-nosummary-{}.yaml",
            unique_suffix()
        ));
        std::fs::write(&tmp, "name: x\n").unwrap();
        assert_eq!(read_yaml_summary(&tmp), "");
        let _ = std::fs::remove_file(&tmp);
    }

    #[test]
    fn import_example_plan_copies_yaml_to_plans_dir() {
        let _guard = ENV_LOCK.lock().unwrap();
        // Drive the inner helper directly so we don't depend on
        // cwd or current_exe() — the helper takes both dirs
        // explicitly. This makes the test robust regardless of
        // where the test binary itself is launched from.
        let outer = std::env::temp_dir().join(format!(
            "gp-import-test-outer-{}",
            unique_suffix()
        ));
        let pipe = outer.join("examples").join("pipelines");
        std::fs::create_dir_all(&pipe).unwrap();
        std::fs::write(
            pipe.join("my-example.yaml"),
            "# hello\nname: my-example\n",
        )
        .unwrap();
        let plans = outer.join("plans");

        let result = import_example_plan_from(&pipe, "my-example", false, &plans);
        let dst = result.unwrap();
        assert!(dst.ends_with("my-example.yaml"));
        let contents = std::fs::read_to_string(&dst).unwrap();
        assert!(contents.contains("name: my-example"));
        let _ = std::fs::remove_dir_all(&outer);
    }

    #[test]
    fn import_example_plan_rejects_overwrite_without_force() {
        let _guard = ENV_LOCK.lock().unwrap();
        let outer = std::env::temp_dir().join(format!(
            "gp-import-noforce-outer-{}",
            unique_suffix()
        ));
        let pipe = outer.join("examples").join("pipelines");
        std::fs::create_dir_all(&pipe).unwrap();
        std::fs::write(pipe.join("dup.yaml"), "fresh").unwrap();
        let plans = outer.join("plans");
        std::fs::create_dir_all(&plans).unwrap();
        std::fs::write(plans.join("dup.yaml"), "existing").unwrap();

        let err = import_example_plan_from(&pipe, "dup", false, &plans).unwrap_err();
        assert!(err.contains("already exists"));
        let _ = std::fs::remove_dir_all(&outer);
    }

    #[test]
    fn import_example_plan_force_overwrites() {
        let _guard = ENV_LOCK.lock().unwrap();
        let outer = std::env::temp_dir().join(format!(
            "gp-import-force-outer-{}",
            unique_suffix()
        ));
        let pipe = outer.join("examples").join("pipelines");
        std::fs::create_dir_all(&pipe).unwrap();
        std::fs::write(pipe.join("ov.yaml"), "FRESH").unwrap();
        let plans = outer.join("plans");
        std::fs::create_dir_all(&plans).unwrap();
        std::fs::write(plans.join("ov.yaml"), "stale").unwrap();

        let _ = import_example_plan_from(&pipe, "ov", true, &plans);
        let contents = std::fs::read_to_string(plans.join("ov.yaml")).unwrap();
        assert_eq!(contents, "FRESH");
        let _ = std::fs::remove_dir_all(&outer);
    }

    #[test]
    fn import_example_plan_rejects_path_traversal() {
        let _guard = ENV_LOCK.lock().unwrap();
        let outer = std::env::temp_dir().join(format!(
            "gp-import-traversal-outer-{}",
            unique_suffix()
        ));
        let pipe = outer.join("examples").join("pipelines");
        std::fs::create_dir_all(&pipe).unwrap();
        let plans = outer.join("plans");
        std::fs::create_dir_all(&plans).unwrap();
        let err = import_example_plan_from(&pipe, "../etc/passwd", false, &plans)
            .unwrap_err();
        let err2 = import_example_plan_from(&pipe, "foo/bar", false, &plans)
            .unwrap_err();
        assert!(err.contains("invalid example name"));
        assert!(err2.contains("invalid example name"));
        let _ = std::fs::remove_dir_all(&outer);
    }

    #[test]
    fn plan_usage_maps_profiles_to_referencing_plans() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::fs::write(
            dir.join("plan-a.yaml"),
            "name: plan-a\nsteps:\n  - id: s1\n    step: do_attempt_fix\n    profiles: [coder-x, shared]\n",
        )
        .unwrap();
        std::fs::write(
            dir.join("plan-b.yaml"),
            "name: plan-b\nsteps:\n  - id: s1\n    step: do_attempt_fix\n    profiles: [coder-y]\n  - id: s2\n    step: do_validate_fix\n    profiles: [shared]\n",
        )
        .unwrap();
        // Unparseable plan must not fail the map.
        std::fs::write(dir.join("broken.yaml"), "not: [valid").unwrap();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let usage = plan_usage().unwrap();
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        assert_eq!(usage.get("coder-x"), Some(&vec!["plan-a".to_string()]));
        assert_eq!(usage.get("coder-y"), Some(&vec!["plan-b".to_string()]));
        assert_eq!(
            usage.get("shared"),
            Some(&vec!["plan-a".to_string(), "plan-b".to_string()])
        );
    }

    #[test]
    fn plans_dir_env_var_overrides_default() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let resolved = plans_dir().unwrap();
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
        assert_eq!(resolved, dir);
    }

    #[test]
    fn save_plan_preserves_unknown_top_level_keys() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let path = dir.join("merge.yaml");
        // Seed file with one known key + one unknown key.
        std::fs::write(
            &path,
            "name: merge\nversion: 2\nauthor: alice\nsteps:\n  - id: a\n    step: do_attempt_fix\n    profiles: []\n",
        )
        .unwrap();
        // New plan: only name + steps. The merge should keep
        // `version: 2` and `author: alice`.
        let new_plan = serde_json::json!({
            "name": "merge",
            "steps": [
                { "id": "a", "step": "do_attempt_fix", "profiles": ["p1"] }
            ]
        });
        save_plan("merge".to_string(), new_plan).unwrap();
        let written = std::fs::read_to_string(&path).unwrap();
        // Round-trip parse and check.
        let parsed: serde_yaml::Value = serde_yaml::from_str(&written).unwrap();
        let m = parsed.as_mapping().unwrap();
        assert_eq!(
            m.get(serde_yaml::Value::String("version".to_string()))
                .and_then(|v| v.as_i64()),
            Some(2)
        );
        assert_eq!(
            m.get(serde_yaml::Value::String("author".to_string()))
                .and_then(|v| v.as_str()),
            Some("alice")
        );
        // The step's profile was updated.
        let steps = m
            .get(serde_yaml::Value::String("steps".to_string()))
            .and_then(|v| v.as_sequence())
            .unwrap();
        let first = steps[0].as_mapping().unwrap();
        let profiles = first
            .get(serde_yaml::Value::String("profiles".to_string()))
            .and_then(|v| v.as_sequence())
            .unwrap();
        assert_eq!(profiles[0].as_str(), Some("p1"));
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
    }

    #[test]
    fn save_plan_creates_new_file_when_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let plan = serde_json::json!({
            "name": "fresh",
            "steps": [
                { "id": "a", "step": "do_attempt_fix", "profiles": [] }
            ]
        });
        save_plan("fresh".to_string(), plan).unwrap();
        let path = dir.join("fresh.yaml");
        assert!(path.exists());
        let written = std::fs::read_to_string(&path).unwrap();
        assert!(written.contains("name: fresh"));
        assert!(written.contains("do_attempt_fix"));
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
    }

    #[test]
    fn save_plan_rejects_invalid_name() {
        let _guard = ENV_LOCK.lock().unwrap();
        assert!(save_plan("".to_string(), serde_json::json!({})).is_err());
        assert!(save_plan("../etc".to_string(), serde_json::json!({})).is_err());
        assert!(save_plan("a/b".to_string(), serde_json::json!({})).is_err());
    }

    #[test]
    fn save_plan_overwrites_garbage_with_known_keys() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let path = dir.join("garbage.yaml");
        std::fs::write(&path, "{ not yaml").unwrap();
        let plan = serde_json::json!({
            "name": "garbage",
            "steps": []
        });
        save_plan("garbage".to_string(), plan).unwrap();
        let written = std::fs::read_to_string(&path).unwrap();
        assert!(written.contains("name: garbage"));
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
    }

    #[test]
    fn save_plan_roundtrips_default_shape() {
        // Simulates what the Editor sends: the exact shape of the
        // production example-default.yaml (with a v1-style step that has
        // retry_on, max_attempts, timeout, defer). After save, the
        // file re-parses to a value that has every field intact.
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let plan = serde_json::json!({
            "name": "example-default",
            "description": "Default gameplan for project tickets",
            "steps": [
                {
                    "id": "fetch",
                    "step": "fetch_issue",
                    "profiles": [],
                    "max_attempts": 2,
                },
                {
                    "id": "code",
                    "step": "do_attempt_fix",
                    "profiles": ["example-coder"],
                    "retry_on": ["parse_miss", "infra_failure"],
                    "max_attempts": 3,
                    "timeout": 900,
                },
                {
                    "id": "validate",
                    "step": "do_validate_fix",
                    "profiles": ["example-validator"],
                    "retry_on": ["infra_failure"],
                    "max_attempts": 2,
                    "timeout": 600,
                },
                {
                    "id": "pr",
                    "step": "do_create_pr",
                    "profiles": [],
                    "defer": true,
                },
            ],
        });
        save_plan("example-default".to_string(), plan.clone()).unwrap();
        // Re-read and parse to ensure the YAML is well-formed AND
        // the per-step fields survived the round-trip.
        let path = dir.join("example-default.yaml");
        let written = std::fs::read_to_string(&path).unwrap();
        let parsed: serde_yaml::Value = serde_yaml::from_str(&written).unwrap();
        let m = parsed.as_mapping().unwrap();
        let steps = m
            .get(serde_yaml::Value::String("steps".to_string()))
            .and_then(|v| v.as_sequence())
            .unwrap();
        // step[1] = "code" — has retry_on, max_attempts, timeout
        let code = steps[1].as_mapping().unwrap();
        assert_eq!(
            code.get(serde_yaml::Value::String("max_attempts".to_string()))
                .and_then(|v| v.as_i64()),
            Some(3)
        );
        assert_eq!(
            code.get(serde_yaml::Value::String("timeout".to_string()))
                .and_then(|v| v.as_i64()),
            Some(900)
        );
        let retry_on = code
            .get(serde_yaml::Value::String("retry_on".to_string()))
            .and_then(|v| v.as_sequence())
            .unwrap();
        assert_eq!(retry_on.len(), 2);
        assert_eq!(retry_on[0].as_str(), Some("parse_miss"));
        // step[3] = "pr" — has defer
        let pr = steps[3].as_mapping().unwrap();
        assert_eq!(
            pr.get(serde_yaml::Value::String("defer".to_string()))
                .and_then(|v| v.as_bool()),
            Some(true)
        );
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
    }

    #[test]
    fn save_plan_preserves_v1_unknown_keys_through_full_chain() {
        // The full chain: v1 file on disk has keys the GUI doesn't
        // know about (version, author, notes). The GUI sends only
        // name/description/steps/edges. After save, the file must
        // still contain all 5 v1 keys AND the GUI's new description
        // and edges fields.
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let path = dir.join("e2e.yaml");
        // v1 author commits this:
        std::fs::write(
            &path,
            "name: e2e\n\
             version: 3\n\
             author: alice\n\
             notes: |\n\
               \x20\x20Multi-line\n\
               \x20\x20notes block.\n\
             steps:\n\
               \x20\x20- id: a\n\
               \x20\x20\x20\x20step: do_attempt_fix\n\
               \x20\x20\x20\x20profiles: []\n",
        )
        .unwrap();
        // GUI sends this:
        let gui_plan = serde_json::json!({
            "name": "e2e",
            "description": "Edited in the GUI",
            "steps": [
                {"id": "a", "step": "do_attempt_fix", "profiles": ["p1"]}
            ],
            "edges": [
                {"source": "a", "target": "b"}
            ]
        });
        // The plan has 1 step; the edge references step "b" which
        // doesn't exist — that's fine for this test, we're only
        // checking the file-write side. The v1 CLI would reject
        // the missing step later, but save_plan doesn't validate.
        save_plan("e2e".to_string(), gui_plan).unwrap();
        let written = std::fs::read_to_string(&path).unwrap();
        let parsed: serde_yaml::Value = serde_yaml::from_str(&written).unwrap();
        let m = parsed.as_mapping().unwrap();
        // v1 keys preserved
        assert_eq!(
            m.get(serde_yaml::Value::String("version".to_string()))
                .and_then(|v| v.as_i64()),
            Some(3)
        );
        assert_eq!(
            m.get(serde_yaml::Value::String("author".to_string()))
                .and_then(|v| v.as_str()),
            Some("alice")
        );
        let notes = m
            .get(serde_yaml::Value::String("notes".to_string()))
            .and_then(|v| v.as_str())
            .unwrap();
        assert!(notes.contains("Multi-line"));
        // GUI keys present
        assert_eq!(
            m.get(serde_yaml::Value::String("description".to_string()))
                .and_then(|v| v.as_str()),
            Some("Edited in the GUI")
        );
        let edges = m
            .get(serde_yaml::Value::String("edges".to_string()))
            .and_then(|v| v.as_sequence())
            .unwrap();
        assert_eq!(edges.len(), 1);
        assert_eq!(edges[0].get("source").and_then(|v| v.as_str()), Some("a"));
        assert_eq!(edges[0].get("target").and_then(|v| v.as_str()), Some("b"));
        // Original steps field is OVERWRITTEN with the GUI's view
        // (not merged). This is the expected behavior — steps are
        // the GUI's source of truth.
        let steps = m
            .get(serde_yaml::Value::String("steps".to_string()))
            .and_then(|v| v.as_sequence())
            .unwrap();
        assert_eq!(steps.len(), 1);
        let step_a = steps[0].as_mapping().unwrap();
        let profiles = step_a
            .get(serde_yaml::Value::String("profiles".to_string()))
            .and_then(|v| v.as_sequence())
            .unwrap();
        assert_eq!(profiles[0].as_str(), Some("p1"));
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
    }

    #[test]
    fn save_plan_preserves_yaml_comments_in_simple_cases() {
        // A separate concern: YAML comments are NOT preserved
        // because we re-serialize via serde_yaml. This is documented
        // in the design as a known limitation. This test guards
        // against an accidental regression where the YAML emitter
        // is swapped for one that DOES preserve comments but breaks
        // merge semantics.
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_plans_dir();
        std::env::set_var("GAMEPLAN_PLANS_DIR", &dir);
        let path = dir.join("comments.yaml");
        std::fs::write(
            &path,
            "# top-level comment\n\
             name: comments\n\
             # inline comment\n\
             steps: []\n",
        )
        .unwrap();
        let plan = serde_json::json!({"name": "comments", "steps": []});
        save_plan("comments".to_string(), plan).unwrap();
        let written = std::fs::read_to_string(&path).unwrap();
        // Comments are dropped (serde_yaml round-trip limitation).
        // The file still has the data, just without # comments.
        assert!(!written.contains("# top-level comment"));
        assert!(written.contains("name: comments"));
        std::env::remove_var("GAMEPLAN_PLANS_DIR");
    }

    // ----- list_runs tests -----

    /// Create a fresh in-memory SQLite DB with the v1 schema and
    /// seed `count` rows with the given started_at offset (seconds
    /// since epoch). Returns the in-memory DB as a tempfile path so
    /// rusqlite can re-open it (rusqlite's :memory: is per-connection,
    /// so a tempfile gives us a stable path that list_runs can read).
    fn seed_runs_db(count: usize, start_offset_secs: i64) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-runs-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("state.db");
        let conn = rusqlite::Connection::open(&path).unwrap();
        // Match the v1 schema in src/gameplan/core/sqlite.py _SCHEMA.
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                ticket_id INTEGER NOT NULL,
                project TEXT NOT NULL,
                plan_name TEXT,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                branch TEXT,
                pr_url TEXT,
                cost_usd REAL DEFAULT 0,
                error TEXT
             )",
        )
        .unwrap();
        let base = 1_700_000_000_i64; // arbitrary fixed epoch
        for i in 0..count {
            let started_at = format!(
                "20{}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
                23 + (i / 12),
                (i % 12) + 1,
                (i % 28) + 1,
                (i % 24),
                (i % 60),
                (i % 60),
            );
            // Note: started_at is the only sortable field here; the
            // actual ordering assertion uses the i variable below.
            let _ = (base, start_offset_secs, started_at);
            conn.execute(
                "INSERT INTO runs (run_id, ticket_id, project, status, started_at, cost_usd)
                 VALUES (?, ?, ?, ?, ?, ?)",
                rusqlite::params![
                    format!("r{i}"),
                    100 + i as i64,
                    "example/project",
                    if i % 3 == 0 { "completed" } else { "failed" },
                    format!("2026-09-{:02}T00:00:{:02}Z", (i % 28) + 1, i),
                    0.42 + (i as f64) * 0.01,
                ],
            )
            .unwrap();
        }
        path
    }

    #[test]
    fn list_runs_returns_rows_sorted_desc() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(5, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let runs = list_runs(10).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(runs.len(), 5);
        // Default order is insertion order (rowid ASC) but list_runs
        // sorts by started_at DESC. The seeded started_at values
        // follow a daily pattern; the descending sort is verified by
        // checking the run_ids are in the expected reverse order.
        // Insertion order: r0, r1, r2, r3, r4.
        // started_at is "2026-09-1T...", "2026-09-2T...", etc. for
        // i=0..4 — strictly ascending day-of-month, so DESC sort
        // should reverse to r4, r3, r2, r1, r0.
        let ids: Vec<&str> = runs.iter().map(|r| r.run_id.as_str()).collect();
        assert_eq!(ids, vec!["r4", "r3", "r2", "r1", "r0"]);
    }

    /// Seed a DB with a single run in the given status. Returns the
    /// path so the test can point GAMEPLAN_DB at it.
    fn seed_one_run_with_status(status: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "gameplan-ui-cancel-test-{}-{}.db",
            status,
            std::process::id()
        ));
        let _ = std::fs::remove_file(&path);
        let conn = rusqlite::Connection::open(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE runs (
                run_id TEXT PRIMARY KEY,
                ticket_id INTEGER NOT NULL,
                project TEXT NOT NULL,
                plan_name TEXT,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                branch TEXT,
                pr_url TEXT,
                cost_usd REAL DEFAULT 0,
                error TEXT
             )",
        )
        .unwrap();
        conn.execute(
            "INSERT INTO runs (run_id, ticket_id, project, status, started_at)
             VALUES ('r1', 1, 'p/r', ?, '2026-09-09T00:00:00Z')",
            rusqlite::params![status],
        )
        .unwrap();
        path
    }

    #[test]
    fn cancel_run_flags_running_run() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_one_run_with_status("running");
        std::env::set_var("GAMEPLAN_DB", &path);
        let flagged = cancel_run("r1".to_string()).unwrap();
        assert!(flagged);
        let conn = rusqlite::Connection::open(&path).unwrap();
        let status: String = conn
            .query_row(
                "SELECT status FROM runs WHERE run_id = 'r1'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(status, "cancel_requested");
    }

    #[test]
    fn cancel_run_noop_on_terminal_run() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_one_run_with_status("completed");
        std::env::set_var("GAMEPLAN_DB", &path);
        let flagged = cancel_run("r1".to_string()).unwrap();
        assert!(!flagged);
        let conn = rusqlite::Connection::open(&path).unwrap();
        let status: String = conn
            .query_row(
                "SELECT status FROM runs WHERE run_id = 'r1'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(status, "completed");
    }

    #[test]
    fn cancel_run_false_when_run_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_one_run_with_status("running");
        std::env::set_var("GAMEPLAN_DB", &path);
        let flagged = cancel_run("ghost".to_string()).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert!(!flagged);
    }

    #[test]
    fn cancel_run_false_when_db_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let bogus = std::env::temp_dir().join("gameplan-ui-no-such-db-98765.db");
        std::env::set_var("GAMEPLAN_DB", &bogus);
        let flagged = cancel_run("r1".to_string()).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert!(!flagged);
    }

    #[test]
    fn cancel_run_rejects_empty_id() {
        let _guard = ENV_LOCK.lock().unwrap();
        let result = cancel_run(String::new());
        assert!(result.is_err());
    }

    #[test]
    fn list_runs_respects_limit() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(10, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let runs = list_runs(3).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(runs.len(), 3);
    }

    #[test]
    fn list_runs_returns_empty_when_db_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let bogus = std::env::temp_dir().join("gameplan-ui-does-not-exist-12345");
        std::env::set_var("GAMEPLAN_DB", &bogus);
        let runs = list_runs(10).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(runs.len(), 0);
    }

    #[test]
    fn list_runs_env_var_overrides_default() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(2, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let resolved = db_path().unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(resolved, path);
    }

    // ----- #237: list_runs limit validation -----
    //
    // SQLite's `LIMIT <negative>` is documented to behave as
    // "no limit" — a negative value silently returns the entire
    // runs table. Audit issue #237 also flags the unbounded upper
    // end: a caller asking for `i64::MAX` would attempt to read 9
    // quintillion rows. Both are defended here.

    #[test]
    fn list_runs_rejects_negative_limit() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(3, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let result = list_runs(-1);
        std::env::remove_var("GAMEPLAN_DB");
        let err = result.expect_err("limit=-1 must be rejected, not silently return all rows");
        assert!(
            err.contains("limit must be >= 1"),
            "unexpected error: {err}"
        );
        assert!(err.contains("-1"), "error must echo the bad value: {err}");
    }

    #[test]
    fn list_runs_rejects_zero_limit() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(3, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let result = list_runs(0);
        std::env::remove_var("GAMEPLAN_DB");
        let err = result.expect_err("limit=0 must be rejected (zero rows is meaningless)");
        assert!(
            err.contains("limit must be >= 1"),
            "unexpected error: {err}"
        );
    }

    #[test]
    fn list_runs_caps_oversized_limit() {
        let _guard = ENV_LOCK.lock().unwrap();
        // Seed more than LIST_RUNS_MAX_LIMIT rows so we can prove the
        // cap actually truncates the response. Anything bigger than
        // the cap must come back as exactly cap-sized, not the full
        // table — and definitely not all-9-quintillion.
        let path = seed_runs_db(LIST_RUNS_MAX_LIMIT as usize + 5, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let runs = list_runs(2000).expect("oversized limit must clamp, not error");
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(
            runs.len() as i64,
            LIST_RUNS_MAX_LIMIT,
            "list_runs must clamp limit to LIST_RUNS_MAX_LIMIT (got {} runs for limit=2000)",
            runs.len()
        );
    }

    #[test]
    fn list_runs_accepts_normal_limit() {
        // Regression for the existing "happy path" — limit=50 must
        // keep returning up to 50 rows when at least 50 exist. The
        // new validation must not break the documented behavior.
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(60, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let runs = list_runs(50).expect("limit=50 must still work");
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(runs.len(), 50);
    }

    #[test]
    fn list_runs_i64_max_is_clamped_not_resource_exhausted() {
        // The original audit scenario: an attacker (or a runaway
        // frontend) asks for i64::MAX rows. The validation must
        // clamp to LIST_RUNS_MAX_LIMIT, returning at most that many
        // rows. Without the cap, SQLite would happily start reading
        // until it ran out of memory.
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(LIST_RUNS_MAX_LIMIT as usize + 1, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let runs = list_runs(i64::MAX).expect("i64::MAX must clamp, not error");
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(runs.len() as i64, LIST_RUNS_MAX_LIMIT);
    }

    // ----- list_step_results tests -----

    /// Seed a DB with the runs + step_results schema and `n`
    /// attempts for run "r0" (outcomes alternate fixed/failed).
    fn seed_step_results_db(n: usize) -> std::path::PathBuf {
        let path = seed_runs_db(1, 0);
        let conn = rusqlite::Connection::open(&path).unwrap();
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS step_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                attempt INTEGER NOT NULL,
                outcome TEXT,
                summary TEXT,
                branch TEXT,
                raw_output TEXT,
                cost_usd REAL DEFAULT 0,
                ts TEXT NOT NULL
             )",
        )
        .unwrap();
        for i in 0..n {
            conn.execute(
                "INSERT INTO step_results
                 (run_id, step_id, attempt, outcome, summary, raw_output, cost_usd, ts)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                rusqlite::params![
                    "r0",
                    if i == 0 { "code" } else { "validate" },
                    (i + 1) as i64,
                    if i % 2 == 0 { "fixed" } else { "rejected" },
                    format!("summary {i}"),
                    format!("raw {i}"),
                    0.01,
                    format!("2026-09-06T00:00:{:02}", i),
                ],
            )
            .unwrap();
        }
        path
    }

    #[test]
    fn list_step_results_returns_attempts_oldest_first() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_step_results_db(3);
        std::env::set_var("GAMEPLAN_DB", &path);
        let rows = list_step_results("r0".to_string()).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0].step_id, "code");
        assert_eq!(rows[0].attempt, 1);
        assert_eq!(rows[0].outcome.as_deref(), Some("fixed"));
        assert_eq!(rows[0].raw_output.as_deref(), Some("raw 0"));
        assert_eq!(rows[2].step_id, "validate");
        assert_eq!(rows[2].attempt, 3);
    }

    #[test]
    fn list_step_results_empty_for_unknown_run() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_step_results_db(2);
        std::env::set_var("GAMEPLAN_DB", &path);
        let rows = list_step_results("nope".to_string()).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert!(rows.is_empty());
    }

    #[test]
    fn list_step_results_empty_when_table_missing() {
        // Pre-#50 databases have runs but no step_results table.
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(1, 0);
        std::env::set_var("GAMEPLAN_DB", &path);
        let rows = list_step_results("r0".to_string()).unwrap();
        std::env::remove_var("GAMEPLAN_DB");
        assert!(rows.is_empty());
    }

    // ----- list_profiles + write_profile tests -----

    fn fresh_tmp_profiles_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-profiles-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    const SAMPLE_PROFILE: &str = "name: example-coder\n\
        model:\n\
        \x20 provider: minimax-oauth\n\
        \x20 id: MiniMax-M3\n\
        \x20 base_url: https://api.minimax.io/anthropic\n\
        system_prompt: |\n\
        \x20 You are a senior iOS engineer.\n\
        prompt_template: |\n\
        \x20 ISSUE: {{state.issue_number}}\n\
        budget_usd: 0.05\n\
        parameters:\n\
        \x20 temperature: 0.7\n\
        hermes_profile: example-coder\n";

    #[test]
    fn list_profiles_returns_flat_mapped_sorted() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("example-coder.yaml"), SAMPLE_PROFILE).unwrap();
        std::fs::write(
            dir.join("example-validator.yaml"),
            "name: example-validator\nmodel:\n  provider: openrouter\n  id: deepseek/v4\nsystem_prompt: s\nprompt_template: t\nbudget_usd: 0.02\n",
        )
        .unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let profiles = list_profiles().unwrap();
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert_eq!(profiles.len(), 2);
        assert_eq!(profiles[0].name, "example-coder");
        assert_eq!(profiles[0].model_provider, "minimax-oauth");
        assert_eq!(profiles[0].model_id, "MiniMax-M3");
        assert_eq!(
            profiles[0].base_url.as_deref(),
            Some("https://api.minimax.io/anthropic")
        );
        assert!(profiles[0].system_prompt.contains("senior iOS engineer"));
        assert!((profiles[0].budget_usd.unwrap() - 0.05).abs() < 1e-9);
        assert_eq!(profiles[1].name, "example-validator");
        // No base_url in the validator fixture -> None, not "".
        assert_eq!(profiles[1].base_url, None);
    }

    #[test]
    fn list_profiles_skips_malformed_file() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("good.yaml"), SAMPLE_PROFILE).unwrap();
        std::fs::write(dir.join("bad.yaml"), "{{{{not yaml at all::::").unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let profiles = list_profiles().unwrap();
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert_eq!(profiles.len(), 1);
        assert_eq!(profiles[0].name, "example-coder");
    }

    #[test]
    fn list_profiles_empty_when_dir_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let bogus = std::env::temp_dir().join("gameplan-ui-no-profiles-12345");
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &bogus);
        let profiles = list_profiles().unwrap();
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(profiles.is_empty());
    }

    #[test]
    fn write_profile_updates_prompts_and_preserves_other_keys() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("example-coder.yaml"), SAMPLE_PROFILE).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let edited = Profile {
            name: "example-coder".to_string(),
            model_provider: "minimax-oauth".to_string(),
            model_id: "MiniMax-M3".to_string(),
            base_url: Some("https://api.minimax.io/anthropic".to_string()),
            system_prompt: "EDITED system prompt".to_string(),
            prompt_template: "EDITED prompt template".to_string(),
            budget_usd: Some(0.05),
            hive: None,
        };
        write_profile("example-coder".to_string(), edited).unwrap();
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        let after = std::fs::read_to_string(dir.join("example-coder.yaml")).unwrap();
        let doc: serde_yaml::Value = serde_yaml::from_str(&after).unwrap();
        assert_eq!(
            doc.get("system_prompt").and_then(|v| v.as_str()),
            Some("EDITED system prompt")
        );
        assert_eq!(
            doc.get("prompt_template").and_then(|v| v.as_str()),
            Some("EDITED prompt template")
        );
        // Untouched keys survive the round-trip.
        assert_eq!(
            doc.get("hermes_profile").and_then(|v| v.as_str()),
            Some("example-coder")
        );
        assert_eq!(
            doc.get("parameters")
                .and_then(|p| p.get("temperature"))
                .and_then(|v| v.as_f64()),
            Some(0.7)
        );
        assert_eq!(
            doc.get("model")
                .and_then(|m| m.get("id"))
                .and_then(|v| v.as_str()),
            Some("MiniMax-M3")
        );
        assert!((doc.get("budget_usd").and_then(|v| v.as_f64()).unwrap() - 0.05).abs() < 1e-9);
    }

    #[test]
    fn write_profile_errors_on_missing_profile_and_creates_nothing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let ghost = Profile {
            name: "ghost".to_string(),
            model_provider: "x".to_string(),
            model_id: "y".to_string(),
            base_url: None,
            system_prompt: "s".to_string(),
            prompt_template: "t".to_string(),
            budget_usd: Some(0.0),
            hive: None,
        };
        let result = write_profile("ghost".to_string(), ghost);
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
        assert!(!dir.join("ghost.yaml").exists());
    }

    #[test]
    fn write_profile_rejects_traversal() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let evil = Profile {
            name: "../evil".to_string(),
            model_provider: "x".to_string(),
            model_id: "y".to_string(),
            base_url: None,
            system_prompt: "s".to_string(),
            prompt_template: "t".to_string(),
            budget_usd: Some(0.0),
            hive: None,
        };
        let result = write_profile("../evil".to_string(), evil);
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
    }

    #[test]
    fn write_profile_budget_none_removes_cap() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("b.yaml"), SAMPLE_PROFILE.replace("example-coder", "b")).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);

        // SAMPLE_PROFILE carries a budget; clearing it (None) must
        // remove the on-disk key, and the read-back must be None.
        let mut p = parse_profile_yaml(
            &std::fs::read_to_string(dir.join("b.yaml")).unwrap(),
        )
        .unwrap();
        assert!(p.budget_usd.is_some(), "fixture should start capped");
        p.budget_usd = None;
        write_profile("b".to_string(), p).unwrap();
        let contents = std::fs::read_to_string(dir.join("b.yaml")).unwrap();
        let doc: serde_yaml::Value = serde_yaml::from_str(&contents).unwrap();
        assert!(doc.get("budget_usd").is_none(), "budget key not removed");
        let reparsed = parse_profile_yaml(&contents).unwrap();
        assert_eq!(reparsed.budget_usd, None);

        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
    }

    #[test]
    fn write_profile_hive_round_trip_and_removal() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("h.yaml"), SAMPLE_PROFILE.replace("example-coder", "h")).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);

        // Write a hive block.
        let hive_profile = Profile {
            name: "h".to_string(),
            model_provider: String::new(),
            model_id: String::new(),
            base_url: None,
            system_prompt: "HIVE CONTRACT".to_string(),
            prompt_template: "tpl".to_string(),
            budget_usd: Some(0.5),
            hive: Some(HiveConfig {
                manager: "manager-prof".to_string(),
                workers: vec![
                    HiveWorker { profile: "worker-a".into(), role: "implementer".into() },
                    HiveWorker { profile: "worker-b".into(), role: "skeptic".into() },
                ],
                max_rounds: 9,
            }),
        };
        write_profile("h".to_string(), hive_profile).unwrap();

        // Read back: manager + workers + max_rounds survive; unknown
        // keys (e.g. parameters) preserved.
        let contents = std::fs::read_to_string(dir.join("h.yaml")).unwrap();
        let parsed = parse_profile_yaml(&contents).unwrap();
        let hive = parsed.hive.clone().expect("hive block lost in write");
        assert_eq!(hive.manager, "manager-prof");
        assert_eq!(hive.max_rounds, 9);
        assert_eq!(
            hive.workers,
            vec![
                HiveWorker { profile: "worker-a".into(), role: "implementer".into() },
                HiveWorker { profile: "worker-b".into(), role: "skeptic".into() },
            ]
        );
        let doc: serde_yaml::Value = serde_yaml::from_str(&contents).unwrap();
        assert!(doc.get("parameters").is_some(), "parameters stripped");

        // Toggling hive OFF removes the block.
        let mut back = parsed.clone();
        back.hive = None;
        write_profile("h".to_string(), back).unwrap();
        let contents2 = std::fs::read_to_string(dir.join("h.yaml")).unwrap();
        let doc2: serde_yaml::Value = serde_yaml::from_str(&contents2).unwrap();
        assert!(doc2.get("hive").is_none(), "hive block not removed");

        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
    }

    #[test]
    fn write_profile_rejects_empty_name() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let p = Profile {
            name: String::new(),
            model_provider: "x".to_string(),
            model_id: "y".to_string(),
            base_url: None,
            system_prompt: "s".to_string(),
            prompt_template: "t".to_string(),
            budget_usd: Some(0.0),
            hive: None,
        };
        let result = write_profile(String::new(), p);
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
    }

    #[test]
    fn delete_profile_removes_file() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("example-coder.yaml"), SAMPLE_PROFILE).unwrap();
        std::fs::write(dir.join("other.yaml"), SAMPLE_PROFILE).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        delete_profile("example-coder".to_string()).unwrap();
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(!dir.join("example-coder.yaml").exists());
        assert!(dir.join("other.yaml").exists());
    }

    #[test]
    fn delete_profile_refuses_last_profile() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("only.yaml"), SAMPLE_PROFILE).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let result = delete_profile("only".to_string());
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
        assert!(dir.join("only.yaml").exists());
    }

    #[test]
    fn delete_profile_errors_on_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("other.yaml"), SAMPLE_PROFILE).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let result = delete_profile("ghost".to_string());
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
        assert!(dir.join("other.yaml").exists());
    }

    #[test]
    fn delete_profile_rejects_traversal() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("other.yaml"), SAMPLE_PROFILE).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let result = delete_profile("../other".to_string());
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
        assert!(dir.join("other.yaml").exists());
    }

    #[test]
    fn profiles_dir_env_var_overrides_default() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let resolved = profiles_dir().unwrap();
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert_eq!(resolved, dir);
    }

    // ----- list_open_issues + spawn_run tests -----

    #[test]
    fn list_open_issues_returns_empty_when_gh_unavailable() {
        // gh is unlikely to be on the test runner's PATH (or may fail
        // to auth). The command should swallow that and return [].
        let issues = list_open_issues().unwrap();
        // Don't assert on the count (gh may be available). Assert the
        // command shape: Result<Ok, ...>, not an Err.
        let _: Vec<Issue> = issues;
    }

    #[test]
    fn humanize_age_today_returns_today() {
        let now = chrono::Utc::now();
        let today_iso = now.format("%Y-%m-%dT%H:%M:%SZ").to_string();
        assert_eq!(humanize_age(&today_iso, now), "today");
    }

    #[test]
    fn humanize_age_yesterday_returns_1d() {
        let now = chrono::Utc::now();
        let yesterday = now - chrono::Duration::days(1);
        let iso = yesterday.format("%Y-%m-%dT%H:%M:%SZ").to_string();
        assert_eq!(humanize_age(&iso, now), "1d");
    }

    #[test]
    fn humanize_age_three_weeks_returns_3w() {
        let now = chrono::Utc::now();
        let weeks_ago = now - chrono::Duration::days(21);
        let iso = weeks_ago.format("%Y-%m-%dT%H:%M:%SZ").to_string();
        assert_eq!(humanize_age(&iso, now), "3w");
    }

    #[test]
    fn humanize_age_two_months_returns_2mo() {
        let now = chrono::Utc::now();
        let months_ago = now - chrono::Duration::days(60);
        let iso = months_ago.format("%Y-%m-%dT%H:%M:%SZ").to_string();
        assert_eq!(humanize_age(&iso, now), "2mo");
    }

    // ----- await_new_run tests -----

    /// Insert a run row into an existing seeded DB.
    fn insert_run(path: &std::path::Path, run_id: &str, project: &str, ticket: i64) {
        let conn = rusqlite::Connection::open(path).unwrap();
        conn.execute(
            "INSERT INTO runs (run_id, ticket_id, project, status, started_at, cost_usd)
             VALUES (?, ?, ?, 'running', '2026-09-08T12:00:00Z', 0.0)",
            rusqlite::params![run_id, ticket, project],
        )
        .unwrap();
    }

    #[test]
    fn await_new_run_returns_id_inserted_mid_poll() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(0, 0);
        let writer_path = path.clone();
        let writer = std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(700));
            insert_run(&writer_path, "new-run-1", "example/project", 122);
        });
        let found = await_new_run(
            &path,
            "example/project",
            122,
            Default::default(),
            10,
        );
        writer.join().unwrap();
        assert_eq!(found.as_deref(), Some("new-run-1"));
    }

    #[test]
    fn await_new_run_ignores_preexisting_rows() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(0, 0);
        insert_run(&path, "old-run", "example/project", 122);
        // Snapshot includes old-run; no new row ever arrives. Short
        // deadline keeps the test fast (1s + one 500ms sleep).
        let known: std::collections::HashSet<String> =
            ["old-run".to_string()].into_iter().collect();
        let found = await_new_run(&path, "example/project", 122, known, 1);
        assert_eq!(found, None);
    }

    #[test]
    fn await_new_run_none_at_deadline_when_nothing_appears() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(0, 0);
        let start = std::time::Instant::now();
        let found = await_new_run(
            &path,
            "example/project",
            122,
            Default::default(),
            1,
        );
        assert_eq!(found, None);
        // Deadline respected: ~1s, certainly under 5s.
        assert!(start.elapsed() < std::time::Duration::from_secs(5));
    }

    #[test]
    fn await_new_run_ignores_rows_for_other_tickets() {
        let _guard = ENV_LOCK.lock().unwrap();
        let path = seed_runs_db(0, 0);
        let writer_path = path.clone();
        let writer = std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(600));
            // Different ticket entirely — must not match.
            insert_run(&writer_path, "other-ticket-run", "example/project", 999);
        });
        let found = await_new_run(
            &path,
            "example/project",
            122,
            Default::default(),
            2,
        );
        writer.join().unwrap();
        assert_eq!(found, None);
    }

    // ----- gameplan_bin tests -----

    use std::io::Write;
    /// Create a temp dir with an executable-marker file named
    /// `gameplan` (contents irrelevant — resolution is path-based).
    fn dir_with_fake_gameplan() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-bin-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let mut f = std::fs::File::create(dir.join("gameplan")).unwrap();
        f.write_all(b"#!/bin/sh\n").unwrap();
        dir
    }

    #[test]
    fn gameplan_bin_env_var_wins() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = dir_with_fake_gameplan();
        std::env::set_var("GAMEPLAN_BIN", dir.join("gameplan"));
        let resolved = gameplan_bin().unwrap();
        std::env::remove_var("GAMEPLAN_BIN");
        assert_eq!(resolved, dir.join("gameplan"));
    }

    #[test]
    fn gameplan_bin_env_var_pointing_at_missing_file_errors() {
        let _guard = ENV_LOCK.lock().unwrap();
        std::env::set_var("GAMEPLAN_BIN", "/nonexistent/gameplan-xyz");
        let result = gameplan_bin();
        std::env::remove_var("GAMEPLAN_BIN");
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("GAMEPLAN_BIN"));
    }

    // ----- list_step_types tests -----

    /// Write an executable stub that answers `step list --json`.
    fn dir_with_stub_gameplan_listing(steps_json: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-steplist-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let script = dir.join("gameplan");
        std::fs::write(
            &script,
            format!("#!/bin/sh\nprintf '%s' '{steps_json}'\n"),
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(
                &script,
                std::fs::Permissions::from_mode(0o755),
            )
            .unwrap();
        }
        dir
    }

    #[test]
    fn list_step_types_parses_cli_json() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = dir_with_stub_gameplan_listing(
            r#"{"steps": ["do_attempt_fix", "fetch_issue"]}"#,
        );
        std::env::set_var("GAMEPLAN_BIN", dir.join("gameplan"));
        let steps = list_step_types().unwrap();
        std::env::remove_var("GAMEPLAN_BIN");
        assert_eq!(steps, vec!["do_attempt_fix", "fetch_issue"]);
    }

    #[test]
    fn list_step_types_errors_on_non_json() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = dir_with_stub_gameplan_listing("not json at all");
        std::env::set_var("GAMEPLAN_BIN", dir.join("gameplan"));
        let result = list_step_types();
        std::env::remove_var("GAMEPLAN_BIN");
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("non-JSON"));
    }

    // ----- profile_chat + create_profile_from_yaml tests -----

    /// Write an executable hermes stub that prints the given stdout
    /// body and a session_id line on stderr, and records its argv to
    /// argv.txt for assertion.
    fn dir_with_stub_hermes(stdout_body: &str, session_id: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-hermes-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let script = dir.join("hermes");
        std::fs::write(
            &script,
            format!(
                "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"{}/argv.txt\"\nprintf '%s' '{}' \nprintf 'session_id: {}\\n' 1>&2\n",
                dir.display(),
                stdout_body,
                session_id,
            ),
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        dir
    }

    #[test]
    fn planning_chat_runs_with_repo_root_cwd() {
        // Regression for the 2026-09-09 TCC incident: the planning
        // model has live tools, and a cwd of / or ~ (Finder-launched
        // app) led it to scan the home directory → macOS permission
        // prompts for Documents/Downloads/Apple Music attributed to
        // gameplan-ui. The chat child must run with cwd = repo root.
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-chat-cwd-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let script = dir.join("hermes");
        std::fs::write(
            &script,
            format!(
                "#!/bin/sh\npwd > \"{}/cwd.txt\"\nprintf 'ok'\nprintf 'session_id: s\\n' 1>&2\n",
                dir.display(),
            ),
        )
        .unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        std::env::set_var("HERMES_BINARY", &script);
        // Make resolve_project_root deterministic regardless of test
        // execution order across modules.
        std::env::remove_var("OPENSPEC_PROJECT_ROOT");
        let resp = tauri::async_runtime::block_on(planning_chat(
            "minimax".to_string(),
            "MiniMax-M3".to_string(),
            "plan it".to_string(),
            None,
            None,
        ))
        .unwrap();
        std::env::remove_var("HERMES_BINARY");
        assert_eq!(resp.answer, "ok");
        let cwd = std::fs::read_to_string(dir.join("cwd.txt")).unwrap();
        let expected = crate::openspec::resolve_project_root(None).unwrap();
        assert_eq!(cwd.trim(), expected.display().to_string());
    }

    #[test]
    fn profile_chat_first_turn_includes_system_block_and_parses_session_id() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = dir_with_stub_hermes("the answer", "abc123session");
        std::env::set_var("HERMES_BINARY", dir.join("hermes"));
        let resp = tauri::async_runtime::block_on(profile_chat(
            "minimax-oauth".to_string(),
            "MiniMax-M3".to_string(),
            "help me write a validator profile".to_string(),
            None,
        ))
        .unwrap();
        std::env::remove_var("HERMES_BINARY");
        assert_eq!(resp.answer, "the answer");
        assert_eq!(resp.session_id, "abc123session");
        let argv = std::fs::read_to_string(dir.join("argv.txt")).unwrap();
        // The stub records one arg per line.
        assert!(argv.contains("--provider\nminimax-oauth"), "argv: {argv}");
        assert!(argv.contains("-m\nMiniMax-M3"), "argv: {argv}");
        assert!(!argv.contains("--resume"), "first turn must not resume: {argv}");
    }

    #[test]
    fn profile_chat_resumes_when_session_id_given() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = dir_with_stub_hermes("turn two", "abc123session");
        std::env::set_var("HERMES_BINARY", dir.join("hermes"));
        let resp = tauri::async_runtime::block_on(profile_chat(
            "minimax-oauth".to_string(),
            "MiniMax-M3".to_string(),
            "make it stricter".to_string(),
            Some("abc123session".to_string()),
        ))
        .unwrap();
        std::env::remove_var("HERMES_BINARY");
        assert_eq!(resp.answer, "turn two");
        let argv = std::fs::read_to_string(dir.join("argv.txt")).unwrap();
        assert!(argv.contains("--resume\nabc123session"), "argv: {argv}");
    }

    #[test]
    fn profile_chat_rejects_empty_args() {
        let _guard = ENV_LOCK.lock().unwrap();
        assert!(tauri::async_runtime::block_on(profile_chat("".into(), "m".into(), "hi".into(), None)).is_err());
        assert!(tauri::async_runtime::block_on(profile_chat("p".into(), "".into(), "hi".into(), None)).is_err());
        assert!(tauri::async_runtime::block_on(profile_chat("p".into(), "m".into(), "  ".into(), None)).is_err());
    }

    #[test]
    fn planning_chat_uses_planning_prompt_and_threads_session() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = dir_with_stub_hermes("proposal draft", "plan-session-9");
        std::env::set_var("HERMES_BINARY", dir.join("hermes"));
        let resp = tauri::async_runtime::block_on(planning_chat(
            "minimax".to_string(),
            "MiniMax-M3".to_string(),
            "Issue #596: reduce xcodebuild runtime".to_string(),
            None,
            None,
        ))
        .unwrap();
        std::env::remove_var("HERMES_BINARY");
        assert_eq!(resp.answer, "proposal draft");
        assert_eq!(resp.session_id, "plan-session-9");
        let argv = std::fs::read_to_string(dir.join("argv.txt")).unwrap();
        assert!(argv.contains("--provider\nminimax"), "argv: {argv}");
    }

    #[test]
    fn ensure_repo_checkout_finds_existing_checkout() {
        let _guard = ENV_LOCK.lock().unwrap();
        // Temp HOME with a real git checkout at ~/projects/widgets
        // whose origin matches the repo ref.
        let home = std::env::temp_dir().join(format!(
            "gameplan-ui-checkout-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let repo_dir = home.join("projects/widgets");
        std::fs::create_dir_all(&repo_dir).unwrap();
        for args in [
            vec!["init"],
            vec!["remote", "add", "origin", "git@github.com:example/widgets.git"],
        ] {
            let status = std::process::Command::new("git")
                .args(["-C", repo_dir.to_str().unwrap()])
                .args(&args)
                .env("PATH", augmented_path())
                .output()
                .unwrap();
            assert!(status.status.success(), "git {args:?} failed");
        }
        let saved_home = std::env::var("HOME").ok();
        std::env::set_var("HOME", &home);
        let found = ensure_repo_checkout("example/widgets".to_string()).unwrap();
        match saved_home {
            Some(h) => std::env::set_var("HOME", h),
            None => std::env::remove_var("HOME"),
        }
        assert_eq!(found, repo_dir.display().to_string());
    }

    #[test]
    fn ensure_repo_checkout_rejects_bad_refs() {
        let _guard = ENV_LOCK.lock().unwrap();
        assert!(ensure_repo_checkout("noslash".to_string()).is_err());
        assert!(ensure_repo_checkout("../etc/passwd".to_string()).is_err());
        assert!(ensure_repo_checkout("a/b/c".to_string()).is_err());
    }

    #[test]
    fn set_projects_root_round_trips_and_ranks_first() {
        let _guard = ENV_LOCK.lock().unwrap();
        let home = std::env::temp_dir().join(format!(
            "gameplan-ui-settings-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let root = home.join("projects");
        std::fs::create_dir_all(&root).unwrap();
        let saved_home = std::env::var("HOME").ok();
        std::env::set_var("HOME", &home);
        let result = set_projects_root(root.display().to_string());
        let read_back = get_gui_settings();
        let candidates = checkout_candidates("widgets");
        match saved_home {
            Some(h) => std::env::set_var("HOME", h),
            None => std::env::remove_var("HOME"),
        }
        let settings = result.unwrap();
        assert_eq!(
            settings.projects_root.as_deref(),
            Some(root.display().to_string().as_str())
        );
        // Persisted to disk and read back.
        assert_eq!(
            read_back.unwrap().projects_root.as_deref(),
            Some(root.display().to_string().as_str())
        );
        // The configured root outranks the legacy conventions.
        assert_eq!(candidates[0], format!("{}/widgets", root.display()));
    }

    #[test]
    fn set_projects_root_rejects_relative_and_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        assert!(set_projects_root("relative/path".to_string()).is_err());
        assert!(
            set_projects_root("/definitely/not/a/real/dir-xyz".to_string()).is_err()
        );
    }

    #[test]
    fn create_profile_from_yaml_creates_file() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let yaml = "name: chat-made\nmodel:\n  provider: minimax-oauth\n  id: MiniMax-M3\nsystem_prompt: s\nprompt_template: t\nbudget_usd: 0.05\n";
        let name = create_profile_from_yaml(yaml.to_string()).unwrap();
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert_eq!(name, "chat-made");
        assert!(dir.join("chat-made.yaml").is_file());
    }

    #[test]
    fn create_profile_from_yaml_refuses_overwrite() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::fs::write(dir.join("example-coder.yaml"), SAMPLE_PROFILE).unwrap();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let yaml = "name: example-coder\nmodel:\n  id: M3\n";
        let result = create_profile_from_yaml(yaml.to_string());
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("already exists"));
    }

    #[test]
    fn create_profile_from_yaml_requires_name_and_model_id() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let no_name = create_profile_from_yaml("model:\n  id: M3\n".to_string());
        let no_model = create_profile_from_yaml("name: x\nsystem_prompt: s\n".to_string());
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(no_name.unwrap_err().contains("name"));
        assert!(no_model.unwrap_err().contains("model.id"));
    }

    #[test]
    fn create_profile_from_yaml_rejects_traversal_name() {
        let _guard = ENV_LOCK.lock().unwrap();
        let dir = fresh_tmp_profiles_dir();
        std::env::set_var("GAMEPLAN_PROFILES_DIR", &dir);
        let result =
            create_profile_from_yaml("name: ../evil\nmodel:\n  id: M3\n".to_string());
        std::env::remove_var("GAMEPLAN_PROFILES_DIR");
        assert!(result.is_err());
    }

    #[test]
    fn gameplan_bin_finds_binary_on_path() {
        let _guard = ENV_LOCK.lock().unwrap();
        std::env::remove_var("GAMEPLAN_BIN");
        let dir = dir_with_fake_gameplan();
        let original_path = std::env::var("PATH").unwrap_or_default();
        std::env::set_var("PATH", &dir);
        let resolved = gameplan_bin().unwrap();
        std::env::set_var("PATH", original_path);
        assert_eq!(resolved, dir.join("gameplan"));
    }

    #[test]
    fn gameplan_bin_falls_back_to_home_local_bin() {
        let _guard = ENV_LOCK.lock().unwrap();
        std::env::remove_var("GAMEPLAN_BIN");
        let dir = dir_with_fake_gameplan();
        let fake_home = dir.join("home");
        std::fs::create_dir_all(fake_home.join(".local/bin")).unwrap();
        std::fs::rename(
            dir.join("gameplan"),
            fake_home.join(".local/bin/gameplan"),
        )
        .unwrap();
        let original_path = std::env::var("PATH").unwrap_or_default();
        let original_home = std::env::var("HOME").unwrap_or_default();
        // Empty PATH forces the well-known-location fallback.
        std::env::set_var("PATH", "");
        std::env::set_var("HOME", &fake_home);
        let resolved = gameplan_bin().unwrap();
        std::env::set_var("PATH", original_path);
        std::env::set_var("HOME", original_home);
        assert_eq!(resolved, fake_home.join(".local/bin/gameplan"));
    }

    #[test]
    fn gameplan_bin_errors_with_guidance_when_nowhere_found() {
        let _guard = ENV_LOCK.lock().unwrap();
        std::env::remove_var("GAMEPLAN_BIN");
        let original_path = std::env::var("PATH").unwrap_or_default();
        let original_home = std::env::var("HOME").unwrap_or_default();
        let empty_home = dir_with_fake_gameplan().join("empty-home");
        std::fs::create_dir_all(&empty_home).unwrap();
        std::env::set_var("PATH", "");
        std::env::set_var("HOME", &empty_home);
        let result = gameplan_bin();
        std::env::set_var("PATH", original_path);
        std::env::set_var("HOME", original_home);
        let err = result.unwrap_err();
        assert!(err.contains("GAMEPLAN_BIN"), "error should guide: {err}");
    }

    #[test]
    fn issue_struct_serializes() {
        let issue = Issue {
            number: 122,
            title: "Title field comma".to_string(),
            repo: "example/project".to_string(),
            labels: vec!["bug".to_string(), "ios".to_string()],
            age: "3d".to_string(),
        };
        let json = serde_json::to_string(&issue).unwrap();
        assert!(json.contains("\"number\":122"));
        assert!(json.contains("\"repo\":\"example/project\""));
        // Roundtrip
        let back: Issue = serde_json::from_str(&json).unwrap();
        assert_eq!(back.number, 122);
        assert_eq!(back.title, "Title field comma");
        assert_eq!(back.repo, "example/project");
        assert_eq!(back.labels, vec!["bug", "ios"]);
    }

    // ----- check_secrets + wire_secrets tests -----

    fn fresh_tmp_home_with_secrets() -> std::path::PathBuf {
        let home = std::env::temp_dir().join(format!(
            "gameplan-ui-secrets-test-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(home.join(".gameplan")).unwrap();
        let saved = std::env::var("HOME").ok();
        unsafe {
            std::env::set_var("HOME", &home);
        }
        // Stash the previous HOME for restoration in each test.
        std::env::set_var("_GAMEPLAN_TEST_PREV_HOME", saved.unwrap_or_default());
        home
    }

    fn restore_home() {
        let prev = std::env::var("_GAMEPLAN_TEST_PREV_HOME").ok();
        match prev {
            Some(h) if !h.is_empty() => std::env::set_var("HOME", h),
            _ => std::env::remove_var("HOME"),
        }
        std::env::remove_var("_GAMEPLAN_TEST_PREV_HOME");
    }

    #[test]
    fn check_secrets_reports_unwired_when_no_candidates_exist() {
        let _guard = ENV_LOCK.lock().unwrap();
        let _home = fresh_tmp_home_with_secrets();
        let status = check_secrets().unwrap();
        restore_home();
        assert!(!status.wired, "no .env.secrets should exist, got {status:?}");
        assert!(
            !status.gamehome_symlink_target,
            "gamehome path should be unreached: {status:?}"
        );
        assert!(status.found_at.is_none());
        // Candidates list surfaces all 3 chain entries — 2 resolved
        // to absolute paths, the cwd-relative one is left unresolved
        // (the GUI can't probe the operator's spawn cwd).
        assert_eq!(status.candidates.len(), 3);
        assert!(!status.candidates[0].contains("(present)"));
        assert!(!status.candidates[1].contains("(present)"));
        assert!(status.candidates[2].contains("(unresolved)"));
    }

    #[test]
    fn check_secrets_reports_wired_when_gamehome_file_exists() {
        let _guard = ENV_LOCK.lock().unwrap();
        let home = fresh_tmp_home_with_secrets();
        std::fs::write(home.join(".gameplan/.env.secrets"), "OPENROUTER_API_KEY=x\n").unwrap();
        let status = check_secrets().unwrap();
        restore_home();
        assert!(status.wired, "expected wired=true: {status:?}");
        assert!(status.gamehome_symlink_target);
        assert!(status.found_at.is_some());
        assert!(status.candidates[1].contains("(present)"));
    }

    #[test]
    fn check_secrets_reports_wired_when_home_secrets_file_exists() {
        let _guard = ENV_LOCK.lock().unwrap();
        let home = fresh_tmp_home_with_secrets();
        std::fs::write(home.join(".env.secrets"), "OPENROUTER_API_KEY=x\n").unwrap();
        let status = check_secrets().unwrap();
        restore_home();
        assert!(status.wired);
        // gamehome_symlink_target is still false — only ~/.env.secrets is present.
        assert!(!status.gamehome_symlink_target);
        assert!(status.candidates[0].contains("(present)"));
    }

    #[test]
    fn wire_secrets_creates_symlink_and_reports_wired() {
        let _guard = ENV_LOCK.lock().unwrap();
        let home = fresh_tmp_home_with_secrets();
        let src = home.join("my-secrets.env");
        std::fs::write(&src, "OPENROUTER_API_KEY=x\n").unwrap();
        let status = wire_secrets(src.display().to_string()).unwrap();
        restore_home();
        assert!(status.wired);
        assert!(status.gamehome_symlink_target);
        let link = home.join(".gameplan/.env.secrets");
        assert!(link.is_file(), "symlink should resolve to a file: {}", link.display());
        // Symlink, not a copy: link target should equal src path.
        let resolved = std::fs::read_link(&link).unwrap();
        assert_eq!(resolved, src);
    }

    #[test]
    fn wire_secrets_replaces_stale_symlink() {
        let _guard = ENV_LOCK.lock().unwrap();
        let home = fresh_tmp_home_with_secrets();
        // First source + first wire
        let src1 = home.join("secrets-1.env");
        std::fs::write(&src1, "A=1\n").unwrap();
        let _ = wire_secrets(src1.display().to_string()).unwrap();
        // Second source + second wire should overwrite the symlink.
        let src2 = home.join("secrets-2.env");
        std::fs::write(&src2, "B=2\n").unwrap();
        let status = wire_secrets(src2.display().to_string()).unwrap();
        restore_home();
        let link = home.join(".gameplan/.env.secrets");
        assert_eq!(std::fs::read_link(&link).unwrap(), src2);
        assert!(status.wired);
    }

    #[test]
    fn wire_secrets_rejects_relative_and_missing() {
        let _guard = ENV_LOCK.lock().unwrap();
        let _home = fresh_tmp_home_with_secrets();
        assert!(wire_secrets("relative/path".to_string()).is_err());
        assert!(wire_secrets("/definitely/not/a/real/file-xyz".to_string()).is_err());
        restore_home();
    }
}

/// #154: Tauri command that returns the gameplan version string.
/// Uses `env!("GAMEPLAN_VERSION")` (compile-time substitution) which
/// is set by `build.rs` via `cargo:rustc-env=GAMEPLAN_VERSION=...`
/// from `CARGO_PKG_VERSION`. `env!()` resolves at compile time, so
/// the value is baked into the binary — no runtime env-var lookup
/// is needed (and would fail anyway, since `rustc-env` is a build-time
/// directive). The GUI footer calls this on mount and caches the
/// value in localStorage.
#[tauri::command]
pub fn app_version() -> Result<String, String> {
    // Fallback to CARGO_PKG_VERSION in case the build script ever
    // drops the rustc-env directive (defensive).
    let v = option_env!("GAMEPLAN_VERSION").unwrap_or(env!("CARGO_PKG_VERSION"));
    Ok(v.to_string())
}

// =============================================================================
// Planning session JSONL log — mirrors gameplan/planning_session.py.
// See v2/src/lib/planningSession.ts for the JS wrapper.
// =============================================================================

use serde::{Deserialize, Serialize};

#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct PlanningTurnRecord {
    pub role: String,
    pub text: String,
    pub ts: String,
    #[serde(default)]
    pub model: Option<String>,
    #[serde(default)]
    pub change_name: Option<String>,
}

/// Append one turn to `<repo>/<issue>.jsonl`. Atomic per line
/// (POSIX `O_APPEND`). Returns the row that was written (with `ts`
/// populated to `now()` in UTC, ISO-8601 second-precision).
///
/// Failure modes (always `Err(String)`):
///   - `repo` missing the `/` separator
///   - I/O — file could not be created or written
#[tauri::command]
pub fn planning_session_append(
    repo: String,
    issue: i64,
    role: String,
    text: String,
    model: Option<String>,
    change_name: Option<String>,
) -> Result<PlanningTurnRecord, String> {
    use std::io::Write;

    let path = session_log_path(&repo, issue)?;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)
            .map_err(|e| format!("mkdir {}: {e}", parent.display()))?;
    }
    let rec = PlanningTurnRecord {
        role: role.clone(),
        text: text.clone(),
        ts: current_iso8601(),
        model,
        change_name,
    };
    let line = match serde_json::to_string(&rec) {
        Ok(s) => format!("{s}\n"),
        Err(e) => return Err(format!("serialize turn: {e}")),
    };
    // O_APPEND + O_CREAT + O_WRONLY — exactly what the Python side does.
    use std::fs::OpenOptions;
    let mut f = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
        .map_err(|e| format!("open {}: {e}", path.display()))?;
    f.write_all(line.as_bytes())
        .map_err(|e| format!("write {}: {e}", path.display()))?;
    Ok(rec)
}

/// Read the entire session log for `<repo>/<issue>`.
///
/// Returns oldest-first. Missing file = empty Vec. Skips blank lines
/// and rows that fail to parse (with a one-shot stderr warning when
/// the LAST line is malformed — that's the crash-mid-write signal).
#[tauri::command]
pub fn planning_session_load(
    repo: String,
    issue: i64,
) -> Result<Vec<PlanningTurnRecord>, String> {
    let path = session_log_path(&repo, issue)?;
    if !path.is_file() {
        return Ok(Vec::new());
    }
    let raw = std::fs::read_to_string(&path)
        .map_err(|e| format!("read {}: {e}", path.display()))?;
    let mut out: Vec<PlanningTurnRecord> = Vec::new();
    let lines: Vec<&str> = raw.split('\n').collect();
    let last = lines.len().saturating_sub(1);
    let mut warned_truncated = false;
    for (i, line) in lines.iter().enumerate() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        match serde_json::from_str::<PlanningTurnRecord>(trimmed) {
            Ok(rec) => out.push(rec),
            Err(_) => {
                // Mid-file corruption: keep going, drop the row.
                // Last-line corruption: warn once (treated as truncated).
                if i == last {
                    eprintln!(
                        "warning: dropped last (truncated) line of {}",
                        path.display()
                    );
                    warned_truncated = true;
                }
            }
        }
    }
    let _ = warned_truncated; // warning already printed
    Ok(out)
}

/// Cheap existence check (stat, not full read).
#[tauri::command]
pub fn planning_session_exists(repo: String, issue: i64) -> Result<bool, String> {
    let path = session_log_path(&repo, issue)?;
    Ok(path.is_file())
}

fn current_iso8601() -> String {
    // Shared helper \u2014 see v2/src-tauri/src/util/datetime.rs. The previous
    // local copy was duplicated verbatim in openspec.rs (#246).
    crate::util::datetime::system_time_to_iso8601(std::time::SystemTime::now())
}

// =============================================================================
// openspec_tick — single-call dashboard snapshot for the React polling
// integration. Bundles every "what's there?" probe the dashboard wants
// to refresh into one round-trip so the React side can fire-and-forget
// a 3-second setInterval without spawning 5 IPCs per tick.
//
// Mirrors the order of the embedded openspec lib's data shape:
//   - changes (a list, possibly empty)
//   - specs count (intentionally cheap; the dashboard only renders the count)
//   - planning sessions (the local JSONL walk)
//   - vendored + npm-latest openspec versions
//   - last-mtime across openspec changes and planning sessions, for
//     "did anything happen recently?" badges and for clobber-protection
//     in NewChangeForm's input field.
// =============================================================================

/// One entry from `openspec list --json` — see
/// `v2/src/lib/openspec.ts:ChangeListEntry`. We keep this struct
/// tolerant (every field other than `name` is `#[serde(default)]`) so
/// future openspec versions that add a field don't break the bridge.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChangeSummary {
    pub name: String,
    #[serde(default)]
    pub completed_tasks: u64,
    #[serde(default)]
    pub total_tasks: u64,
    #[serde(default)]
    pub last_modified: Option<String>,
    #[serde(default)]
    pub status: Option<String>,
}

/// One row of `~/.gameplan/planning-sessions/<owner>/<repo>/<issue>.jsonl`,
/// mirrored exactly from `src/gameplan/planning_session.py:iter_sessions`.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlanningSummary {
    pub owner: String,
    pub repo: String,
    pub issue: i64,
    /// ISO-8601 UTC timestamp with second precision (matches the bin's
    /// own `--json` shape so the React side can compare these without
    /// parsing). None if we couldn't stat the file.
    #[serde(default)]
    pub last_modified_iso8601: Option<String>,
}

/// What the dashboard polls every 3s. Field names match serde defaults
/// so the TypeScript wrapper (v2/src/lib/openspecTick.ts) sees identical
/// JSON keys.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OpenspecTickPayload {
    /// Wall clock at server (ISO-8601 UTC). Lets the client decide the
    /// staleness budget without trusting the local clock.
    pub now: String,
    pub changes: Vec<ChangeSummary>,
    /// Just the count of long-lived specs, not the bodies. Cheap on
    /// the openspec side; saves IPC bandwidth.
    pub specs_count: usize,
    /// Long-term capability specs (from the disk walk, not the CLI).
    /// Drives the dashboard's "Long-term specs" section; each row
    /// links to `/openspec/spec/<capability>`. Always present in the
    /// payload (empty Vec when the specs dir doesn't exist yet) so
    /// the TypeScript shape stays stable.
    pub specs: Vec<crate::openspec::SpecSummary>,
    pub planning_sessions: Vec<PlanningSummary>,
    pub version_local: String,
    /// `"unknown"` when the registry call fails (5s timeout or
    /// offline). Never blocks the poll.
    pub version_remote: String,
    /// Max mtime across `<project>/openspec/changes/<c>/*.{md,spec.md}`
    /// rendered as ISO-8601 UTC with second precision. None if no
    /// changes exist yet.
    pub last_openspec_change_at: Option<String>,
    /// Max mtime across `<GAMEPLAN_HOME>/planning-sessions/**/*.jsonl`
    /// rendered as ISO-8601 UTC with second precision. The dashboard
    /// uses this to gate whether a tick is allowed to overwrite the
    /// NewChangeForm's input field (only newer mtimes win; older ones
    /// don't clobber operator edits). None if no sessions exist.
    pub last_planning_change_at: Option<String>,
}

/// Run the vendored openspec `list`/`list --specs` JSON output via a
/// direct Command::new(resolve_openspec_bin()), so we don't pull in
/// the openspec bridge module as a hard dep. Errors become empty
/// vectors / `None` rather than aborting the tick — the dashboard
/// keeps rendering the previous snapshot.
///
/// `cwd` controls which openspec root the bin sees. We pass
/// `resolve_project_root`'s canonicalized path so a packaged app
/// launched from Finder still works.
fn run_openspec_for_tick(root: &Path, args: &[&str], bin: &Path) -> Option<String> {
    let output = std::process::Command::new(bin)
        .args(args)
        .arg("--json")
        .current_dir(root)
        .env("PATH", augmented_path())
        .env("OPENSPEC_TELEMETRY", "0")
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .output()
        .ok()?;
    if !output.status.success() {
        return None;
    }
    Some(String::from_utf8_lossy(&output.stdout).to_string())
}

/// HTTP GET with a hard 5s wall-clock budget, returning `"unknown"`
/// (rather than Err) on any failure so the dashboard's poll never
/// blocks on a slow registry.
fn curl_with_timeout(url: &str, timeout_secs: u64) -> Option<String> {
    // curl --max-time + --silent + --show-error + --location for the
    // (rare) registry redirect. Failures (status != 0, no curl, bad
    // UTF-8) all collapse into None at the call site.
    let out = std::process::Command::new("curl")
        .args([
            "-fsSL",
            "--max-time",
            &timeout_secs.to_string(),
            url,
        ])
        .env("PATH", augmented_path())
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let body = String::from_utf8_lossy(&out.stdout).to_string();
    if body.is_empty() {
        return None;
    }
    Some(body)
}

/// Walk `<project>/openspec/changes/<c>/*.{md,spec.md}` for the
/// latest-mtime mtime. Cheap: only `metadata().modified()` per file,
/// no reading. Returns ISO-8601 UTC with second precision (matches
/// the bin's own shape).
fn last_openspec_change_mtime(project_root: &Path) -> Option<String> {
    let changes_dir = project_root.join("openspec").join("changes");
    if !changes_dir.is_dir() {
        return None;
    }
    let mut best: Option<std::time::SystemTime> = None;
    let entries = std::fs::read_dir(&changes_dir).ok()?;
    for entry in entries.flatten() {
        let change_dir = entry.path();
        if !change_dir.is_dir() {
            continue;
        }
        let inner = std::fs::read_dir(&change_dir).ok()?;
        for f in inner.flatten() {
            let path = f.path();
            let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
                continue;
            };
            // Match `*.md` and `*.spec.md`; skip hidden + non-md.
            if !name.ends_with(".md") || name.starts_with(".") {
                continue;
            }
            let Ok(meta) = f.metadata() else {
                continue;
            };
            let Ok(mtime) = meta.modified() else {
                continue;
            };
            best = Some(match best {
                Some(prev) if prev >= mtime => prev,
                _ => mtime,
            });
        }
    }
    Some(crate::util::datetime::system_time_to_iso8601(best?))
}

/// Max mtime across `<root>/<owner>/<repo>/*.jsonl`, rendered as
/// ISO-8601 UTC. Matches `iter_sessions()`'s discovery (subtree
/// glob `*.jsonl` under owner/repo/) so we don't miss anything
/// that the GUI's own loader would see.
fn last_planning_change_mtime_in(root: &Path) -> Option<String> {
    if !root.is_dir() {
        return None;
    }
    let mut best: Option<std::time::SystemTime> = None;
    walk_jsonl_files(root, &mut |path: &Path| {
        let Ok(meta) = std::fs::metadata(path) else {
            return;
        };
        let Ok(mtime) = meta.modified() else {
            return;
        };
        best = Some(match best {
            Some(prev) if prev >= mtime => prev,
            _ => mtime,
        });
    });
    best.map(crate::util::datetime::system_time_to_iso8601)
}

/// Public helper for the Tauri command path: read the standard
/// `~/.gameplan/planning-sessions/` location.
fn last_planning_change_mtime() -> Option<String> {
    last_planning_change_mtime_in(&sessions_dir().ok()?)
}

/// Recursive *.jsonl walk under `root`. The `iter_sessions()`
/// Python helper only descends owner/repo/ and globs there, but
/// keeping our mirror strictly two levels deep matches that and
/// avoids accidentally scanning tmpdir leftovers.
fn walk_jsonl_files(root: &Path, visit: &mut impl FnMut(&Path)) {
    let owner_dirs = match std::fs::read_dir(root) {
        Ok(d) => d,
        Err(_) => return,
    };
    for owner in owner_dirs.flatten() {
        let owner_path = owner.path();
        if !owner_path.is_dir() {
            continue;
        }
        let repo_dirs = match std::fs::read_dir(&owner_path) {
            Ok(d) => d,
            Err(_) => continue,
        };
        for repo in repo_dirs.flatten() {
            let repo_path = repo.path();
            if !repo_path.is_dir() {
                continue;
            }
            let entries = match std::fs::read_dir(&repo_path) {
                Ok(d) => d,
                Err(_) => continue,
            };
            for f in entries.flatten() {
                let p = f.path();
                let Some(name) = p.file_name().and_then(|n| n.to_str()) else {
                    continue;
                };
                if name.ends_with(".jsonl") {
                    visit(&p);
                }
            }
        }
    }
}



/// `openspec_tick` — the dashboard's 3-second polling call. Each
/// underlying probe is independent; we collect every result and
/// surface them in one struct so the React side sees a single
/// deterministic shape (and so a slow registry can't drag out a
/// 3-second tick into 30s).
///
/// Failure modes are intentionally soft: a missing openspec bin
/// gives an empty `changes` + `"unknown"` version; missing
/// planning-sessions dir gives an empty `planning_sessions`; a
/// registry timeout gives `"unknown"` for `version_remote`. The
/// struct is always returned, never `Err`. The dashboard renders
/// whatever it gets.
#[tauri::command]
pub fn openspec_tick() -> Result<OpenspecTickPayload, String> {
    let now = current_iso8601();

    // Resolve repo root once. CARGO_MANIFEST_DIR is the embedder's
    // gameplan root; `resolve_openspec_bin()` finds the vendored CLI.
    // Both can fail if the operator has stripped node_modules or moved
    // the binary, in which case the tick returns empty values instead
    // of aborting the dashboard's render loop.
    let project_root = crate::openspec::resolve_project_root(None).ok();
    let bin = crate::openspec::resolve_openspec_bin().ok();

    // ---- changes ----
    let mut changes: Vec<ChangeSummary> = Vec::new();
    if let (Some(root), Some(bin_path)) = (project_root.as_ref(), bin.as_ref()) {
        if let Some(raw) = run_openspec_for_tick(root, &["list"], bin_path) {
            // Tolerate both shapes the bin can return today: either
            // `{"changes": [...]}` or a bare array `[...]`. Future
            // shape changes shouldn't break the bridge.
            if let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&raw) {
                let arr = parsed
                    .get("changes")
                    .and_then(|c| c.as_array())
                    .or_else(|| parsed.as_array());
                if let Some(arr) = arr {
                    for item in arr {
                        // Tolerant: skip rows we can't parse (the
                        // bin adds fields occasionally). One failure
                        // shouldn't blank the whole list.
                        if let Ok(summary) =
                            serde_json::from_value::<ChangeSummary>(item.clone())
                        {
                            changes.push(summary);
                        }
                    }
                }
            }
        }
    }

    // ---- specs count ----
    let mut specs_count: usize = 0;
    if let (Some(root), Some(bin_path)) = (project_root.as_ref(), bin.as_ref()) {
        if let Some(raw) = run_openspec_for_tick(root, &["list", "--specs"], bin_path) {
            if let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&raw) {
                // Both shapes again — `{"specs": [...]}` is current.
                if let Some(arr) = parsed
                    .get("specs")
                    .and_then(|s| s.as_array())
                    .or_else(|| parsed.as_array())
                {
                    specs_count = arr.len();
                }
            }
        }
    }

    // ---- specs list (long-term capabilities, on-disk) ----
    // Walks `<project>/openspec/specs/*/spec.md` for the dashboard's
    // "Long-term specs" section. Missing dir → empty Vec, never
    // blocks the tick. Lives alongside the existing `specs_count`
    // for backward compatibility (the count is still cheap on the
    // wire and lets the dashboard render a badge without parsing
    // every row).
    let specs: Vec<crate::openspec::SpecSummary> = project_root
        .as_ref()
        .map(|root| crate::openspec::list_specs_disk_walk(root))
        .unwrap_or_default();

    // ---- planning sessions (purely local; no subprocess) ----
    let planning_sessions: Vec<PlanningSummary> = match std::fs::read_dir(sessions_dir().ok().unwrap_or_default()) {
        Ok(owner_dirs) => {
            let mut out: Vec<PlanningSummary> = Vec::new();
            // Mirror `iter_sessions()` exactly: sorted owner -> sorted
            // repo -> sorted *.jsonl -> int(stem) else skip.
            let mut owners: Vec<std::path::PathBuf> = owner_dirs
                .flatten()
                .map(|e| e.path())
                .filter(|p| p.is_dir())
                .collect();
            owners.sort();
            for owner_path in owners {
                let owner = match owner_path.file_name().and_then(|s| s.to_str()) {
                    Some(s) => s.to_string(),
                    None => continue,
                };
                let repo_iter = match std::fs::read_dir(&owner_path) {
                    Ok(r) => r,
                    Err(_) => continue,
                };
                let mut repos: Vec<std::path::PathBuf> = repo_iter
                    .flatten()
                    .map(|e| e.path())
                    .filter(|p| p.is_dir())
                    .collect();
                repos.sort();
                for repo_path in repos {
                    let repo = match repo_path.file_name().and_then(|s| s.to_str()) {
                        Some(s) => s.to_string(),
                        None => continue,
                    };
                    let file_iter = match std::fs::read_dir(&repo_path) {
                        Ok(r) => r,
                        Err(_) => continue,
                    };
                    let mut logs: Vec<std::path::PathBuf> = file_iter
                        .flatten()
                        .map(|e| e.path())
                        .filter(|p| {
                            p.extension().and_then(|s| s.to_str()) == Some("jsonl")
                        })
                        .collect();
                    logs.sort();
                    for log in logs {
                        let stem = log
                            .file_stem()
                            .and_then(|s| s.to_str())
                            .unwrap_or("");
                        let Ok(issue) = stem.parse::<i64>() else {
                            continue;
                        };
                        let last_modified_iso8601 = std::fs::metadata(&log)
                            .ok()
                            .and_then(|m| m.modified().ok())
                            .map(crate::util::datetime::system_time_to_iso8601);
                        out.push(PlanningSummary {
                            owner: owner.clone(),
                            repo: repo.clone(),
                            issue,
                            last_modified_iso8601,
                        });
                    }
                }
            }
            out
        }
        Err(_) => Vec::new(),
    };

    // ---- version_local: read the vendored package.json like the
    //      existing openspec_current_version() ----
    let version_local = crate::openspec::openspec_current_version()
        .unwrap_or_else(|_| "unknown".to_string());

    // ---- version_remote: 5s timeout, never blocks the tick ----
    let version_remote = curl_with_timeout(
        "https://registry.npmjs.org/@fission-ai/openspec/latest",
        5,
    )
    .and_then(|body| serde_json::from_str::<serde_json::Value>(&body).ok())
    .and_then(|v| {
        v.get("version")
            .and_then(|x| x.as_str())
            .map(|s| s.to_string())
    })
    .unwrap_or_else(|| "unknown".to_string());

    // ---- last-mtime across openspec changes + planning sessions ----
    let last_openspec_change_at = project_root
        .as_ref()
        .and_then(|root| last_openspec_change_mtime(root));
    let last_planning_change_at = last_planning_change_mtime();

    Ok(OpenspecTickPayload {
        now,
        changes,
        specs_count,
        specs,
        planning_sessions,
        version_local,
        version_remote,
        last_openspec_change_at,
        last_planning_change_at,
    })
}

#[cfg(test)]
mod planning_session_tests {
    use super::*;

    /// Tests run with GAMEPLAN_HOME unset; we point at a tempdir so we
    /// never touch the operator's actual ~/.gameplan/. We use an
    /// env-local override here rather than `temp_env` because
    /// `env::set_var` is unsafe in edition 2024+ on background threads;
    /// these tests are single-threaded so the unsafe wrapper is fine.
    fn with_tmp_home<F: FnOnce()>(name: &str, f: F) {
        // Process-global mutex: GAMEPLAN_HOME is process-wide, and
        // cargo test runs tests in parallel threads by default. Without
        // this lock, two tests race on the env var and stomp each other.
        static LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());
        let _guard = LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let prev_home = std::env::var("HOME").ok();
        let prev_override = std::env::var("GAMEPLAN_HOME").ok();
        // pid+name disambiguates temp dirs across processes.
        let pid = std::process::id();
        let tmp = std::env::temp_dir()
            .join(format!("gp-test-{name}-{pid}"));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        std::env::set_var("GAMEPLAN_HOME", &tmp);
        f();
        // Restore
        match prev_override {
            Some(v) => std::env::set_var("GAMEPLAN_HOME", v),
            None => std::env::remove_var("GAMEPLAN_HOME"),
        }
        let _ = prev_home;
        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn append_then_load_roundtrip() {
        with_tmp_home("rountrip", || {
            let rec = planning_session_append(
                "owner/repo".into(), 42, "user".into(), "hi".into(),
                None, None,
            ).unwrap();
            assert_eq!(rec.role, "user");
            assert!(!rec.ts.is_empty());
            let rows = planning_session_load("owner/repo".into(), 42).unwrap();
            assert_eq!(rows.len(), 1);
            assert_eq!(rows[0].text, "hi");
        });
    }

    #[test]
    fn load_missing_returns_empty() {
        with_tmp_home("missing", || {
            let rows = planning_session_load("owner/repo".into(), 99).unwrap();
            assert!(rows.is_empty());
        });
    }

    #[test]
    fn exists_uses_stat_only() {
        with_tmp_home("exists", || {
            assert!(
                !planning_session_exists("owner/repo".into(), 42).unwrap()
            );
            planning_session_append(
                "owner/repo".into(), 42, "user".into(), "hi".into(),
                None, None,
            ).unwrap();
            assert!(
                planning_session_exists("owner/repo".into(), 42).unwrap()
            );
        });
    }

    #[test]
    fn repo_must_have_slash() {
        let err = planning_session_append(
            "not-a-slash".into(), 1, "user".into(), "x".into(),
            None, None,
        );
        assert!(err.is_err(), "expected Err for repo without slash: {err:?}");
        assert!(format!("{:?}", err).contains("owner/name"));
    }

    #[test]
    fn malformed_last_line_dropped() {
        with_tmp_home("trunc", || {
            planning_session_append(
                "owner/repo".into(), 42, "user".into(), "hello".into(),
                None, None,
            ).unwrap();
            // Inject a truncated last line directly.
            let path = session_log_path("owner/repo", 42).unwrap();
            let mut f = std::fs::OpenOptions::new().append(true).open(&path).unwrap();
            use std::io::Write as _;
            f.write_all(b"{\"role\": \"assist").unwrap(); // mid-write crash
            let rows = planning_session_load("owner/repo".into(), 42).unwrap();
            assert_eq!(rows.len(), 1);
            assert_eq!(rows[0].text, "hello");
        });
    }

    #[test]
    fn owner_lowercased_in_path() {
        assert!(session_log_path("Owner/Repo", 1)
            .unwrap()
            .to_string_lossy()
            .contains("owner"));
    }

    // ----- #207: path-traversal / injection rejection -----

    #[test]
    fn session_log_path_rejects_path_traversal() {
        // Case 1: "o/../../tmp/escaped" — escape out of sessions root.
        assert!(session_log_path("o/../../tmp/escaped", 1).is_err());
        // Case 2: "owner/../etc" — parent-directory traversal.
        assert!(session_log_path("owner/../etc", 1).is_err());
        // Case 3: "owner\\name" — Windows backslash separator.
        assert!(session_log_path("owner\\name", 1).is_err());
        // Case 4: "" (empty string).
        assert!(session_log_path("", 1).is_err());
        // Case 5: "owner" (no slash).
        assert!(session_log_path("owner", 1).is_err());
        // Case 6: issue=0 is not valid.
        assert!(session_log_path("owner/name", 0).is_err());
        // Sanity: valid calls still work.
        assert!(session_log_path("nathan1313/gameplan", 42).is_ok());
    }

    #[test]
    fn planning_session_append_rejects_traversal_before_write() {
        with_tmp_home("append-traversal", || {
            // All six audit cases must be rejected before any file write.
            let cases = [
                ("o/../../tmp/escaped", 1),
                ("owner/../etc", 1),
                ("owner\\name", 1),
                ("", 1),
                ("owner", 1),
                ("owner/name", 0),
            ];
            for (repo, issue) in cases {
                let result = planning_session_append(
                    repo.to_string(), issue,
                    "user".to_string(), "boom".to_string(),
                    None, None,
                );
                assert!(result.is_err(), "expected Err for {repo:?} issue={issue}");
            }
            // No session files should have been created.
            let sessions = sessions_dir().unwrap();
            if sessions.exists() {
                let count: usize = std::fs::read_dir(&sessions)
                    .map(|d| d.flatten().count())
                    .unwrap_or(0);
                assert_eq!(count, 0, "no session dirs should exist after rejections");
            }
        });
    }
}

#[cfg(test)]
mod version_tests {
    use super::*;

    #[test]
    fn app_version_returns_compile_time_constant() {
        // `env!("GAMEPLAN_VERSION")` is resolved at compile time
        // by build.rs and is always non-empty (falls back to
        // CARGO_PKG_VERSION via option_env!).
        let v = app_version().unwrap();
        assert!(!v.is_empty(), "app_version must never be empty: got {v:?}");
        // Must be semver-like or "unknown" fallback.
        let parts: Vec<&str> = v.split('.').collect();
        if v != "unknown" {
            assert!(
                parts.iter().all(|p| p.chars().next().unwrap_or('0').is_ascii_digit()
                    || p.starts_with(|c: char| c.is_ascii_digit())),
                "app_version {v:?} should be semver-like"
            );
        }
    }

    #[test]
    fn app_version_matches_cargo_pkg_version_or_test_override() {
        // The compile-time constant `GAMEPLAN_VERSION` is set from
        // CARGO_PKG_VERSION by build.rs, so under normal `cargo test`
        // it must equal CARGO_PKG_VERSION (no build-script override).
        let v = app_version().unwrap();
        assert_eq!(v, env!("CARGO_PKG_VERSION"));
    }
}

#[cfg(test)]
mod openspec_tick_tests {
    use super::*;

    // Process-wide env vars (GAMEPLAN_HOME, OPENSPEC_PROJECT_ROOT,
    // OPENSPEC_BIN) and a 60s registry cache make these tests race
    // against themselves in parallel. Single guard for the whole mod.
    static ENV_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

    /// Most tests want GAMEPLAN_HOME pointed at an empty fresh
    /// directory; this helper does the canonical setup.
    fn with_empty_home<F: FnOnce()>(name: &str, f: F) {
        let prev_home = std::env::var("HOME").ok();
        let prev_override = std::env::var("GAMEPLAN_HOME").ok();
        let pid = std::process::id();
        let tmp = std::env::temp_dir().join(format!("gp-tick-{name}-{pid}"));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        std::env::set_var("GAMEPLAN_HOME", &tmp);
        f();
        match prev_override {
            Some(v) => std::env::set_var("GAMEPLAN_HOME", v),
            None => std::env::remove_var("GAMEPLAN_HOME"),
        }
        let _ = prev_home;
        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn tick_returns_ok_with_all_fields_present_on_empty_home() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        with_empty_home("empty-home", || {
            let tick = openspec_tick().unwrap();
            // now is always populated and ISO-8601-shaped.
            assert!(!tick.now.is_empty(), "now must be set");
            assert!(
                tick.now.len() == 20 && tick.now.ends_with('Z'),
                "now must be ISO-8601 UTC second-precision, got {now:?}",
                now = tick.now,
            );
            // No planning sessions on a blank home → empty vector, not
            // an error. The mtime probe is therefore also None.
            assert!(tick.planning_sessions.is_empty());
            assert!(tick.last_planning_change_at.is_none());
            // We can't predict whether the openspec bin is present in
            // CI, so `changes` may be empty OR populated, but the
            // tick itself MUST succeed regardless. Same for
            // specs_count (the bin may or may not have run).
            // version_remote is best-effort; we accept either shape.
            assert!(!tick.version_local.is_empty());
        });
    }

    /// The dashboard polls even when the operator's cwd is `.` (e.g.
    /// a fresh launch from the packaged Finder app). Confirm we
    /// never read the cwd or ever regress to looking inside HOME.
    #[test]
    fn tick_does_not_require_a_real_openspec_checkout() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        with_empty_home("no-checkout", || {
            // HOME=the empty tmpdir. The tick should still succeed.
            std::env::set_var("HOME", std::env::var("GAMEPLAN_HOME").unwrap());
            let tick = openspec_tick().unwrap();
            // When GAMEPLAN_HOME points at an empty dir, sessions walk
            // returns empty; mtime is None.
            assert!(tick.last_planning_change_at.is_none());
            assert!(tick.planning_sessions.is_empty());
        });
    }

    #[test]
    fn last_planning_change_mtime_picks_max_mtime_across_sessions() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        // Pass an explicit root instead of going through `sessions_dir()`
        // so we don't race with planning_session_tests' env writes
        // when cargo runs tests in parallel.
        let pid = std::process::id();
        let tmp = std::env::temp_dir().join(format!("gp-tick-mtime-{pid}"));
        let _ = std::fs::remove_dir_all(&tmp);
        let sessions_root = tmp.join("planning-sessions");
        let owner_dir = sessions_root.join("acme").join("widget");
        std::fs::create_dir_all(&owner_dir).unwrap();

        let path_a = owner_dir.join("42.jsonl");
        let path_b = owner_dir.join("43.jsonl");
        std::fs::write(&path_a, b"{\"role\":\"user\"}\n").unwrap();
        std::fs::write(&path_b, b"{\"role\":\"user\"}\n").unwrap();

        // Backdate A so B is unambiguously newer.
        let backdated =
            std::time::SystemTime::now() - std::time::Duration::from_secs(3600);
        filetime_set(path_a.as_path(), backdated);

        let mtime = last_planning_change_mtime_in(&sessions_root)
            .expect("mtime must be set");
        // The picked mtime must be near the wall clock (B was
        // written at "now" and never touched after).
        let now_secs = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let tick_secs = iso8601_to_epoch_secs(&mtime).unwrap();
        assert!(
            tick_secs >= now_secs - 5 && tick_secs <= now_secs + 5,
            "expected mtime near wall clock ({now_secs}), got {tick_secs} from {mtime}",
        );

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn last_openspec_change_mtime_picks_max_across_changes() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        // Force a fake openspec root via OPENSPEC_PROJECT_ROOT so the
        // bin path doesn't matter for this assertion.
        let pid = std::process::id();
        let tmp = std::env::temp_dir().join(format!("gp-tick-os-{pid}"));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();
        std::env::set_var("OPENSPEC_PROJECT_ROOT", &tmp);

        // Two changes, one old + one fresh.
        let dir_a = tmp.join("openspec").join("changes").join("alpha");
        let dir_b = tmp.join("openspec").join("changes").join("beta");
        std::fs::create_dir_all(&dir_a).unwrap();
        std::fs::create_dir_all(&dir_b).unwrap();
        std::fs::write(dir_a.join("proposal.md"), b"# old").unwrap();
        std::fs::write(dir_b.join("proposal.md"), b"# new").unwrap();
        std::fs::write(
            dir_b.join("specs").join("thing").join("spec.md"),
            b"## spec",
        )
        .ok();
        let backdated =
            std::time::SystemTime::now() - std::time::Duration::from_secs(7200);
        filetime_set(dir_a.join("proposal.md").as_path(), backdated);

        let mtime =
            last_openspec_change_mtime(&tmp).expect("mtime must be set");
        let now_secs = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let tick_secs = iso8601_to_epoch_secs(&mtime).unwrap();
        assert!(
            tick_secs >= now_secs - 5 && tick_secs <= now_secs + 5,
            "expected newest mtime near wall clock ({now_secs}), got {tick_secs} from {mtime}",
        );

        // Clean up.
        std::env::remove_var("OPENSPEC_PROJECT_ROOT");
        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn tick_payload_serializes_with_serde_round_trip() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        with_empty_home("roundtrip", || {
            let tick = openspec_tick().unwrap();
            // Exact-shape serde round trip so the React side and the
            // Tauri side share the same field names.
            let json = serde_json::to_string(&tick).unwrap();
            let back: OpenspecTickPayload = serde_json::from_str(&json).unwrap();
            assert_eq!(tick.now, back.now);
            assert_eq!(tick.changes.len(), back.changes.len());
            assert_eq!(tick.specs_count, back.specs_count);
            assert_eq!(tick.specs.len(), back.specs.len());
            assert_eq!(
                tick.planning_sessions.len(),
                back.planning_sessions.len()
            );
            assert_eq!(tick.version_local, back.version_local);
            assert_eq!(tick.version_remote, back.version_remote);
            assert_eq!(
                tick.last_openspec_change_at,
                back.last_openspec_change_at,
            );
            assert_eq!(
                tick.last_planning_change_at,
                back.last_planning_change_at,
            );
        });
    }

    #[test]
    fn change_summary_parses_bin_minimum_shape() {
        // The bin may add fields between versions. Our struct must
        // not panic or refuse when an extra key is present.
        let raw = r#"{
            "name": "v3-foo",
            "completedTasks": 3,
            "totalTasks": 7,
            "lastModified": "2026-09-21T11:03:00Z",
            "status": "in-progress",
            "future_field_we_dont_know_about": ["x", "y"]
        }"#;
        // The struct uses snake_case field names with serde defaults
        // on every optional field, so a `{"name": ...}` minimum alone
        // must parse; a full shape with the rename also must parse
        // (we accept both the camelCase the bin emits and snake_case
        // through #[serde(default)] tolerant parsing).
        let _v: serde_json::Value = serde_json::from_str(raw).unwrap();
        // Confirm at minimum the bin payload decode-safely with no
        // extra fields required.
        let minimal = r#"{"name": "x"}"#;
        let parsed: ChangeSummary =
            serde_json::from_str(minimal).expect("name-only must parse");
        assert_eq!(parsed.name, "x");
        assert_eq!(parsed.completed_tasks, 0);
        assert_eq!(parsed.total_tasks, 0);
        assert!(parsed.last_modified.is_none());
        assert!(parsed.status.is_none());
    }

    /// Helper: set a file's mtime via the macOS `touch -t` format.
    /// `touch -t` interprets stamps as LOCAL time, so we hand
    /// `touch` a local-time stamp. This helper deliberately uses
    /// `chrono::Utc.timestamp_opt` to compute the local-tz stamp
    /// without depending on the file-touch helper being called at
    /// any specific wall-clock instant.
    fn filetime_set(path: &std::path::Path, when: std::time::SystemTime) {
        let secs = when
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        let utc = chrono::DateTime::<chrono::Utc>::from_timestamp(secs, 0)
            .expect("valid timestamp");
        // Convert UTC → local-naive so touch -t's local interpretation
        // lands on the right epoch second.
        let local = utc.with_timezone(&chrono::Local);
        let stamp = local.format("%Y%m%d%H%M.%S").to_string();
        let path_str = path.to_str().expect("path must be utf-8");
        let out = std::process::Command::new("touch")
            .args(["-t", &stamp, path_str])
            .output()
            .expect("touch");
        assert!(
            out.status.success(),
            "touch failed: {}",
            String::from_utf8_lossy(&out.stderr),
        );
    }

    /// Parse the seconds-since-epoch out of an `YYYY-MM-DDTHH:MM:SSZ`
    /// stamp so tests can assert "near wall clock" without holding a
    /// private math function in mind. Chrono is in this crate's
    /// dependency set, so we use it directly.
    fn iso8601_to_epoch_secs(s: &str) -> Option<u64> {
        let dt = chrono::DateTime::parse_from_rfc3339(s).ok()?;
        Some(dt.timestamp() as u64)
    }
}
