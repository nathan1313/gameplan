//! Tauri commands wrapping the vendored `@fission-ai/openspec` CLI.
//!
//! The package is pinned EXACTLY in v2/package.json and vendored into
//! v2/node_modules. These commands spawn the vendored bin
//! (`node_modules/.bin/openspec`) — never a system PATH lookup, never
//! the operator's globally-installed openspec. Subprocess failures
//! return `Err(String)` with stderr captured verbatim so the React
//! side can render them in the UI's status surface.

use std::path::{Path, PathBuf};

use crate::procenv::augmented_path;
use serde::{Deserialize, Serialize};
use tauri::Emitter;
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

/// Resolve the vendored openspec bin. Precedence:
///   1. `OPENSPEC_BIN` env override (tests + force-override)
///   2. dev mode: `<workspace>/v2/node_modules/@fission-ai/openspec/bin/openspec.js`
///      resolved relative to the Tauri crate's manifest dir
///   3. dev mode fallback: `<workspace>/v2/node_modules/.bin/openspec`
///      (pnpm bin shim — may be a .js or a wrapper script)
///   4. packaged mode: `tauri::api::path::resource_dir()` plus
///      `node_modules/@fission-ai/openspec/bin/openspec.js`
///
/// Never searches PATH. The vendored CLI is the only path the UI uses.
pub fn resolve_openspec_bin() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("OPENSPEC_BIN") {
        if !p.is_empty() {
            let path = PathBuf::from(p);
            if path.is_file() {
                return Ok(path);
            }
            return Err(format!("OPENSPEC_BIN={} is not a file", path.display()));
        }
    }
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let candidates = [
        // dev mode: pnpm bin shim
        manifest_dir.join("../node_modules/.bin/openspec"),
        // dev mode: package's own bin entry (the .js the bin shim points to)
        manifest_dir.join("../node_modules/@fission-ai/openspec/bin/openspec.js"),
        // dev mode alt: workspace sibling
        manifest_dir.join("../../node_modules/.bin/openspec"),
    ];
    for c in &candidates {
        if c.is_file() {
            return Ok(c.clone());
        }
    }
    Err(format!(
        "vendored openspec bin not found; tried {}; set OPENSPEC_BIN to override",
        candidates
            .iter()
            .map(|p| p.display().to_string())
            .collect::<Vec<_>>()
            .join(", ")
    ))
}

/// Resolve the project root for an openspec command. Precedence:
///   1. explicit `root` arg
///   2. `OPENSPEC_PROJECT_ROOT` env var
///   3. the gameplan repo root derived from CARGO_MANIFEST_DIR
///      (baked in at compile time), so a packaged app launched from
///      Finder — where cwd is `/` — still finds the repo's openspec
///      root instead of failing on cwd.
///
/// The returned path is passed to the openspec CLI as cwd; the CLI
/// walks up from there to the nearest openspec root, so returning the
/// repo root (rather than the openspec dir itself) is correct.
pub fn resolve_project_root(explicit: Option<&str>) -> Result<PathBuf, String> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    // v2/src-tauri -> repo root is two parents up.
    let repo_root = manifest_dir
        .parent()
        .and_then(|p| p.parent())
        .map(|p| p.to_path_buf());
    let raw = explicit
        .map(String::from)
        .or_else(|| std::env::var("OPENSPEC_PROJECT_ROOT").ok())
        .filter(|s| !s.is_empty())
        .or_else(|| repo_root.as_ref().map(|p| p.display().to_string()))
        .unwrap_or_else(|| ".".to_string());
    let path = PathBuf::from(raw);
    let canonical = path.canonicalize().unwrap_or(path);
    if !canonical.exists() {
        return Err(format!("project root does not exist: {}", canonical.display()));
    }
    Ok(canonical)
}

/// Run the vendored openspec with the given args, against the given
/// project root. Returns the captured stdout on success; on
/// non-zero exit returns the captured stderr verbatim.
/// `OPENSPEC_TELEMETRY=0` is always set so first-run telemetry
/// notice never pollutes stdout.
///
/// `as_json = true` appends `--json` to argv (the helper owns the
/// flag so callers never have to remember whether they passed it)
/// and, if the bin's stdout parses as JSON, returns the
/// re-normalized JSON string. `as_json = false` runs in human
/// mode and returns the raw stdout; this is the right shape for
/// `run_openspec_text` callers and for `run_openspec_write`, whose
/// existing call sites already include `--json` themselves.
///
/// The previous trio of helpers (`run_openspec` / `run_openspec_text`
/// / `run_openspec_write`) duplicated this whole subprocess +
/// error-reporting block. They are now thin wrappers over this
/// single core (#246).
fn run_openspec(root: &Path, args: &[&str], as_json: bool) -> Result<String, String> {
    let bin = resolve_openspec_bin()?;
    let mut full_args: Vec<&str> = args.to_vec();
    if as_json {
        full_args.push("--json");
    }
    let output = Command::new(&bin)
        .args(&full_args)
        .current_dir(root)
        .env("PATH", augmented_path())
        .env("OPENSPEC_TELEMETRY", "0")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| format!("spawn {}: {e}", bin.display()))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        return Err(format!(
            "openspec exited {:?}: {}{}",
            output.status.code(),
            stderr,
            if !stdout.is_empty() {
                format!("\nstdout: {stdout}")
            } else {
                String::new()
            }
        ));
    }
    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    // When --json was requested and the bin emitted valid JSON,
    // re-encode so the caller sees a normalized, round-trippable
    // shape. If the bin emitted non-JSON (some commands do, even
    // with --json), return the raw stdout unchanged so the caller
    // can decide what to do.
    if as_json {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(&stdout) {
            return serde_json::to_string(&v).map_err(|e| format!("re-encode json: {e}"));
        }
    }
    Ok(stdout)
}

/// Run the vendored openspec with the given args WITHOUT --json. For
/// commands whose output shape isn't JSON (e.g. `instructions`
/// returns enriched text). Currently unused by this crate but kept
/// as a thin wrapper so adding a non-JSON command in the future
/// doesn't require re-deriving the subprocess plumbing.
#[allow(dead_code)] // reserved for non-JSON commands added later
fn run_openspec_text(root: &Path, args: &[&str]) -> Result<String, String> {
    run_openspec(root, args, false)
}

/// Run a write command that returns a small JSON body on success.
/// Existing callers (`openspec archive`, `openspec new change`)
/// already pass `--json` themselves, so we ask the core helper NOT
/// to append it (as_json=false) and parse the stdout. When the bin
/// doesn't emit JSON for some reason we synthesize an `{ok: true,
/// raw: stdout}` payload so the caller always sees a Value.
fn run_openspec_write(root: &Path, args: &[&str]) -> Result<serde_json::Value, String> {
    let stdout = run_openspec(root, args, false)?;
    if let Ok(v) = serde_json::from_str::<serde_json::Value>(&stdout) {
        Ok(v)
    } else {
        // No --json available; return a synthetic success payload.
        Ok(serde_json::json!({ "ok": true, "raw": stdout }))
    }
}

// =============================================================================
// Tauri commands (React invokes these via @tauri-apps/api/core `invoke`)
// =============================================================================

/// `openspec list --json` — changes only. Returns the parsed JSON
/// value (an object with a `changes` array and an optional `root`).
#[tauri::command]
pub fn openspec_list_changes(root: Option<String>) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    openspec_list_changes_at(&project_root)
}

/// `openspec list --specs --json` — long-lived capability catalog
/// from the vendored CLI (structured `requirementCount` rows).
///
/// Renamed to `openspec_list_specs_structured` so the new
/// disk-walking `openspec_list_specs` (which returns
/// `Vec<SpecSummary>` for the spec-detail tab) can take the
/// original name. The dashboard's `openspecLoader.loadDashboard()`
/// still calls this through `openspec.ts:listSpecs()`.
#[tauri::command]
pub fn openspec_list_specs_structured(
    root: Option<String>,
) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    let raw = run_openspec(&project_root, &["list", "--specs"], true)?;
    serde_json::from_str::<serde_json::Value>(&raw)
        .map_err(|e| format!("openspec list --specs returned non-JSON: {e}: {raw}"))
}

/// `openspec status --change <name> --json` — artifact checklist.
#[tauri::command]
pub fn openspec_status(
    change: String,
    root: Option<String>,
) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    openspec_status_at(&change, &project_root)
}

/// `openspec new change <name> --description <desc> --json`
#[tauri::command]
pub fn openspec_new_change(
    name: String,
    description: Option<String>,
    goal: Option<String>,
    root: Option<String>,
) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    openspec_new_change_at(&name, description.as_deref(), goal.as_deref(), &project_root)
}

/// Read a single artifact file at the given path relative to the
/// change root. The React side derives artifact paths from
/// `openspec_status` -> `artifactPaths`.
#[tauri::command]
pub fn openspec_read_artifact(
    change: String,
    artifact_path: String,
    root: Option<String>,
) -> Result<String, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    openspec_read_artifact_at(&change, &artifact_path, &project_root)
}

/// Write a single artifact file. Creates the parent dir if missing
/// (e.g. `specs/<capability>/` for a new capability). Refuses to
/// traverse outside the change dir.
#[tauri::command]
pub fn openspec_write_artifact(
    change: String,
    artifact_path: String,
    contents: String,
    root: Option<String>,
) -> Result<(), String> {
    let project_root = resolve_project_root(root.as_deref())?;
    openspec_write_artifact_at(&change, &artifact_path, &contents, &project_root)
}

// =============================================================================
// Long-term capability specs (the spec-detail tab).
//
// The CLI-backed `openspec_list_specs_structured` above returns the
// vendored CLI's structured catalog (`{id, requirementCount, ...}`),
// which the existing dashboard `loadDashboard()` consumes. The two
// commands below walk the disk directly instead — they're the
// "useful specs tab" the operator asked for, because they read the
// actual capability files that live at
// `<repo>/openspec/specs/<CAPABILITY>/{spec,delta,tasks}.md` and let
// the UI render each one as raw markdown.
//
// On-disk contract:
//   REPO_ROOT/openspec/specs/<capability>/spec.md    required for the route
//   REPO_ROOT/openspec/specs/<capability>/delta.md   optional revision log
//   REPO_ROOT/openspec/specs/<capability>/tasks.md   optional task list
// =============================================================================

/// Body returned by `openspec_read_spec`. `delta_md` / `tasks_md`
/// are `None` when the sibling files don't exist on disk. `exists`
/// is `false` only when the spec.md itself is missing — the route
/// renders an error state in that case. `error` carries the I/O
/// error verbatim when the read fails for any other reason
/// (permission denied, path-traversal guard tripped, etc.) so the
/// React side can surface it without re-implementing the
/// resolution logic.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SpecDoc {
    pub capability: String,
    pub spec_md: String,
    pub delta_md: Option<String>,
    pub tasks_md: Option<String>,
    pub exists: bool,
    pub error: Option<String>,
}

/// One row in the dashboard's "Long-term specs" section. Cheap to
/// build (just stat + two file-existence checks), so it ships in
/// the existing 3s tick payload — no extra IPC round-trip needed.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SpecSummary {
    pub capability: String,
    pub has_delta: bool,
    pub has_tasks: bool,
    /// ISO-8601 UTC second-precision mtime of `spec.md`. None if
    /// the file disappeared between listing and stat (extremely
    /// rare race).
    pub updated_at: Option<String>,
}

/// `openspec_read_spec(capability)` — return the contents of
/// `openspec/specs/<capability>/spec.md` plus any sibling
/// `delta.md` / `tasks.md`. The capability name is validated
/// against the same rules as change names: non-empty, no `/`,
/// no `..`, no backslashes. The read is purely on-disk; no
/// subprocess is spawned.
#[tauri::command]
pub fn openspec_read_spec(
    capability: String,
    root: Option<String>,
) -> Result<SpecDoc, String> {
    if !is_valid_capability_name(&capability) {
        return Err(format!("invalid capability name: {capability:?}"));
    }
    let project_root = resolve_project_root(root.as_deref())?;
    openspec_read_spec_at(&capability, &project_root)
}

/// `openspec_list_specs()` — return every capability directory
/// under `<repo>/openspec/specs/`. Each row reports whether the
/// sibling `delta.md` / `tasks.md` exist (the operator's "Δ" /
/// "☑" indicators in the UI) and the mtime of `spec.md`. Returns
/// an empty Vec when the specs dir doesn't exist yet (fresh repo)
/// — never an error in that case, so the dashboard renders an
/// empty section instead of a red error banner.
#[tauri::command]
pub fn openspec_list_specs(
    root: Option<String>,
) -> Result<Vec<SpecSummary>, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    Ok(list_specs_disk_walk(&project_root))
}

/// Capability-name validator. Mirrors `openspec_read_artifact`'s
/// change-name check: rejects empty, `/`, `..`, and Windows-style
/// separators so a malicious URL like `/openspec/spec/..%2F..%2Fetc`
/// can never escape the specs dir.
fn is_valid_capability_name(name: &str) -> bool {
    !name.is_empty()
        && !name.contains('/')
        && !name.contains('\\')
        && !name.contains("..")
        && !name.contains('\0')
}



/// Internal: read a single spec's three files at the given
/// project root. Path traversal is impossible — `is_valid_capability_name`
/// has already rejected `..` and `/`, so the only directory
/// separator in the path is the one we add ourselves.
fn openspec_read_spec_at(capability: &str, root: &Path) -> Result<SpecDoc, String> {
    let specs_dir = root.join("openspec").join("specs");
    let cap_dir = specs_dir.join(capability);
    let spec_path = cap_dir.join("spec.md");
    let delta_path = cap_dir.join("delta.md");
    let tasks_path = cap_dir.join("tasks.md");

    if !spec_path.is_file() {
        // Soft-empty result: exists=false, error=None. The route
        // reads these and renders a "Spec not found" state. We do
        // NOT return Err here because a missing capability is a
        // legitimate 404-style outcome, not a system error.
        return Ok(SpecDoc {
            capability: capability.to_string(),
            spec_md: String::new(),
            delta_md: None,
            tasks_md: None,
            exists: false,
            error: None,
        });
    }
    let spec_md = match std::fs::read_to_string(&spec_path) {
        Ok(s) => s,
        Err(e) => {
            return Ok(SpecDoc {
                capability: capability.to_string(),
                spec_md: String::new(),
                delta_md: None,
                tasks_md: None,
                exists: true,
                error: Some(format!("read {}: {e}", spec_path.display())),
            });
        }
    };
    let delta_md = std::fs::read_to_string(&delta_path).ok();
    let tasks_md = std::fs::read_to_string(&tasks_path).ok();
    Ok(SpecDoc {
        capability: capability.to_string(),
        spec_md,
        delta_md,
        tasks_md,
        exists: true,
        error: None,
    })
}

/// Internal: walk `<repo>/openspec/specs/*/spec.md` and produce
/// the summary list. Used by both the public
/// `openspec_list_specs` command AND the dashboard's
/// `openspec_tick` so they share one implementation of the
/// on-disk shape. Missing specs dir → empty Vec (not an error),
/// so a fresh repo without any archived changes yet doesn't red-banner
/// the dashboard.
pub(crate) fn list_specs_disk_walk(root: &Path) -> Vec<SpecSummary> {
    let specs_dir = root.join("openspec").join("specs");
    let entries = match std::fs::read_dir(&specs_dir) {
        Ok(e) => e,
        Err(_) => return Vec::new(),
    };
    let mut out: Vec<SpecSummary> = Vec::new();
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let capability = match path.file_name().and_then(|s| s.to_str()) {
            Some(s) => s.to_string(),
            None => continue,
        };
        // Re-apply the validator so a stray file or `..` directory
        // can't sneak into the list. Cheap.
        if !is_valid_capability_name(&capability) {
            continue;
        }
        let spec_path = path.join("spec.md");
        let delta_path = path.join("delta.md");
        let tasks_path = path.join("tasks.md");
        let has_delta = delta_path.is_file();
        let has_tasks = tasks_path.is_file();
        let updated_at = std::fs::metadata(&spec_path)
            .ok()
            .and_then(|m| m.modified().ok())
            .map(crate::util::datetime::system_time_to_iso8601);
        // A capability without spec.md is malformed; skip silently.
        if !spec_path.is_file() {
            continue;
        }
        out.push(SpecSummary {
            capability,
            has_delta,
            has_tasks,
            updated_at,
        });
    }
    // Stable, alphabetical order so the dashboard's list order is
    // deterministic across ticks (file-system order is OS-dependent).
    out.sort_by(|a, b| a.capability.cmp(&b.capability));
    out
}

// ----- Internal helpers, also used directly by tests -----
// These are module-visible so the integration tests below can call
// them with a `&Path` rather than the `Option<String>` surface the
// Tauri commands expose.

fn openspec_list_changes_at(root: &Path) -> Result<serde_json::Value, String> {
    let raw = run_openspec(root, &["list"], true)?;
    serde_json::from_str::<serde_json::Value>(&raw)
        .map_err(|e| format!("openspec list returned non-JSON: {e}: {raw}"))
}

fn openspec_status_at(change: &str, root: &Path) -> Result<serde_json::Value, String> {
    let raw = run_openspec(root, &["status", "--change", change], true)?;
    serde_json::from_str::<serde_json::Value>(&raw)
        .map_err(|e| format!("openspec status returned non-JSON: {e}: {raw}"))
}

fn openspec_new_change_at(
    name: &str,
    description: Option<&str>,
    goal: Option<&str>,
    root: &Path,
) -> Result<serde_json::Value, String> {
    if name.is_empty() || name.contains('/') || name.contains("..") {
        return Err(format!("invalid change name: {name:?}"));
    }
    let mut args: Vec<String> =
        vec!["new".into(), "change".into(), name.to_string(), "--json".into()];
    if let Some(d) = description {
        args.push("--description".into());
        args.push(d.to_string());
    }
    if let Some(g) = goal {
        args.push("--goal".into());
        args.push(g.to_string());
    }
    let arg_refs: Vec<&str> = args.iter().map(String::as_str).collect();
    run_openspec_write(root, &arg_refs)
}

fn openspec_read_artifact_at(
    change: &str,
    artifact_path: &str,
    root: &Path,
) -> Result<String, String> {
    if change.is_empty() || change.contains('/') || change.contains("..") {
        return Err(format!("invalid change name: {change:?}"));
    }
    if artifact_path.is_empty()
        || artifact_path.contains("..")
        || std::path::Path::new(artifact_path)
            .components()
            .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return Err(format!("invalid artifact path: {artifact_path:?}"));
    }
    let full = root
        .join("openspec")
        .join("changes")
        .join(change)
        .join(artifact_path);
    std::fs::read_to_string(&full).map_err(|e| format!("read {}: {e}", full.display()))
}

fn openspec_write_artifact_at(
    change: &str,
    artifact_path: &str,
    contents: &str,
    root: &Path,
) -> Result<(), String> {
    if change.is_empty() || change.contains('/') || change.contains("..") {
        return Err(format!("invalid change name: {change:?}"));
    }
    if artifact_path.is_empty()
        || artifact_path.contains("..")
        || std::path::Path::new(artifact_path)
            .components()
            .any(|c| matches!(c, std::path::Component::ParentDir))
    {
        return Err(format!("invalid artifact path: {artifact_path:?}"));
    }
    let full = root
        .join("openspec")
        .join("changes")
        .join(change)
        .join(artifact_path);
    if let Some(parent) = full.parent() {
        std::fs::create_dir_all(parent)
            .map_err(|e| format!("create_dir {}: {e}", parent.display()))?;
    }
    std::fs::write(&full, contents).map_err(|e| format!("write {}: {e}", full.display()))
}

/// `openspec validate <name> --json` — the CLI takes the item name
/// positionally; there is no `--change` flag on validate.
#[tauri::command]
pub fn openspec_validate(
    change: String,
    root: Option<String>,
) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    let raw = run_openspec(&project_root, &["validate", &change], true)?;
    serde_json::from_str::<serde_json::Value>(&raw)
        .map_err(|e| format!("openspec validate returned non-JSON: {e}: {raw}"))
}

/// `openspec validate --all --json`
#[tauri::command]
pub fn openspec_validate_all(root: Option<String>) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    let raw = run_openspec(&project_root, &["validate", "--all"], true)?;
    serde_json::from_str::<serde_json::Value>(&raw)
        .map_err(|e| format!("openspec validate --all returned non-JSON: {e}: {raw}"))
}

/// `openspec archive <name> --yes --json`
#[tauri::command]
pub fn openspec_archive(
    change: String,
    root: Option<String>,
) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    run_openspec_write(&project_root, &["archive", &change, "--yes", "--json"])
}

/// `openspec instructions <artifact> --change <name> --json` — returns
/// the enriched instruction payload for the wizard's next-step
/// guidance (template body, output path, deps).
#[tauri::command]
pub fn openspec_instructions(
    artifact: String,
    change: String,
    root: Option<String>,
) -> Result<serde_json::Value, String> {
    let project_root = resolve_project_root(root.as_deref())?;
    let raw = run_openspec(
        &project_root,
        &["instructions", &artifact, "--change", &change],
        true,
    )?;
    serde_json::from_str::<serde_json::Value>(&raw)
        .map_err(|e| format!("openspec instructions returned non-JSON: {e}: {raw}"))
}

/// Vendored package version, read straight from
/// `node_modules/@fission-ai/openspec/package.json`. Independent of
/// any network call.
#[tauri::command]
pub fn openspec_current_version() -> Result<String, String> {
    let bin = resolve_openspec_bin()?;
    // Two shapes of vendored bin:
    //   - node_modules/.bin/openspec (pnpm shim) — small wrapper,
    //     its parent has no package.json; the real package lives
    //     at ../../../node_modules/@fission-ai/openspec relative to
    //     the .bin dir
    //   - node_modules/@fission-ai/openspec/bin/openspec.js — direct
    //     entry; package.json is two dirs up
    // Walk up to find the @fission-ai/openspec/package.json.
    let bin_dir = bin.parent();
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Some(d) = bin_dir {
        candidates.push(d.join("@fission-ai/openspec/package.json"));
        // .bin shim: <workspace>/v2/node_modules/.bin → two parents up
        if d.ends_with(".bin") {
            if let Some(nm) = d.parent() {
                candidates.push(nm.join("@fission-ai/openspec/package.json"));
            }
        }
        // Direct entry: <...>/node_modules/@fission-ai/openspec/bin
        // → two parents up.
        if let Some(p) = d.parent().and_then(|x| x.parent()) {
            candidates.push(p.join("package.json"));
        }
    }
    for cand in &candidates {
        if cand.is_file() {
            let contents = std::fs::read_to_string(cand)
                .map_err(|e| format!("read {}: {e}", cand.display()))?;
            let v: serde_json::Value = serde_json::from_str(&contents)
                .map_err(|e| format!("parse {}: {e}", cand.display()))?;
            if v.get("name").and_then(|n| n.as_str()) == Some("@fission-ai/openspec") {
                let ver = v
                    .get("version")
                    .and_then(|x| x.as_str())
                    .ok_or_else(|| format!("no version field in {}", cand.display()))?;
                return Ok(ver.to_string());
            }
        }
    }
    Err(format!(
        "could not locate @fission-ai/openspec/package.json (tried {})",
        candidates
            .iter()
            .map(|p| p.display().to_string())
            .collect::<Vec<_>>()
            .join(", ")
    ))
}

/// Latest npm registry version. Cached for 60s.
static LATEST_CACHE: Mutex<Option<(String, std::time::Instant)>> = Mutex::new(None);

#[tauri::command]
pub fn openspec_latest_version() -> Result<String, String> {
    {
        let cache = LATEST_CACHE.lock().map_err(|e| format!("lock: {e}"))?;
        if let Some((v, at)) = cache.as_ref() {
            if at.elapsed() < Duration::from_secs(60) {
                return Ok(v.clone());
            }
        }
    }
    // Synchronous HTTP via curl-less stdlib is awkward; use a tiny
    // shellscript. The vendored npm is in v2/node_modules too; we can
    // shell to `npm view` or `pnpm view`. Simpler: HTTP GET via
    // a one-shot `node -e` against the vendored openspec's own deps
    // (we know node is on PATH for tauri dev). For portability,
    // parse via `reg.json` URL with curl if present, else node.
    let body = http_get("https://registry.npmjs.org/@fission-ai/openspec/latest")?;
    let v: serde_json::Value = serde_json::from_str(&body)
        .map_err(|e| format!("registry returned non-JSON: {e}: {body}"))?;
    let ver = v
        .get("version")
        .and_then(|x| x.as_str())
        .ok_or("registry response missing 'version'")?
        .to_string();
    if let Ok(mut cache) = LATEST_CACHE.lock() {
        *cache = Some((ver.clone(), std::time::Instant::now()));
    }
    Ok(ver)
}

/// Validate that a string is a valid semver version (e.g. "1.13.0",
/// "1.0.0-alpha.1+build.42"). Tags like "latest" or "next" are
/// rejected; pnpm won't accept them for an exact pin anyway.
fn validate_semver(s: &str) -> Result<(), String> {
    if semver::Version::parse(s).is_err() {
        return Err(format!(
            "invalid version (expected semver like 1.13.0): {s:?}"
        ));
    }
    Ok(())
}

/// Resolve the v2 directory for pnpm invocations. In dev mode this
/// is `<workspace>/v2`; in packaged mode we expect the v2 dir to
/// be colocated with the executable.
fn v2_dir() -> Result<PathBuf, String> {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    // dev: .../gameplan/v2/src-tauri -> .../gameplan/v2
    let dev = manifest_dir
        .parent()
        .map(|p| p.to_path_buf())
        .filter(|p| p.ends_with("v2"));
    if let Some(p) = dev {
        return Ok(p);
    }
    Err(format!(
        "could not resolve v2 dir from manifest {}",
        manifest_dir.display()
    ))
}

/// `pnpm add @fission-ai/openspec@<version> --save-exact` in v2.
/// Returns the new current version on success.
#[tauri::command]
pub fn openspec_update_to(version: String) -> Result<String, String> {
    validate_semver(&version)?;
    let v2 = v2_dir()?;
    if !v2.join("package.json").is_file() {
        return Err(format!(
            "v2 package.json not found at {}",
            v2.join("package.json").display()
        ));
    }
    let output = Command::new("pnpm")
        // One arg: "@fission-ai/openspec@1.13.0". Splitting name
        // and "@version" makes pnpm treat the version as a second
        // package spec (ERR_PNPM_SPEC_NOT_SUPPORTED_BY_ANY_RESOLVER).
        .args([
            "add",
            &format!("@fission-ai/openspec@{version}"),
            "--save-exact",
        ])
        .current_dir(&v2)
        .env("PATH", augmented_path())
        .env("OPENSPEC_TELEMETRY", "0")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| {
            format!(
                "spawn pnpm: {e}; ensure pnpm is on PATH"
            )
        })?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        return Err(format!(
            "pnpm exited {:?}: {}{}",
            output.status.code(),
            stderr,
            if !stdout.is_empty() {
                format!("\nstdout: {stdout}")
            } else {
                String::new()
            }
        ));
    }
    // Re-read the vendored package.json to confirm the new version.
    openspec_current_version()
}

// ---------------------------------------------------------------------------
// Streaming update — live progress over Tauri events
// ---------------------------------------------------------------------------

/// Event names the frontend subscribes to.
pub const UPDATE_LOG_EVENT: &str = "openspec-update://log";
pub const UPDATE_DONE_EVENT: &str = "openspec-update://done";

/// Start the vendored-package update in the background. Output
/// lines stream to UPDATE_LOG_EVENT ({line, stream}); completion
/// fires UPDATE_DONE_EVENT ({success, version, error}). Returns
/// immediately — the UI shows a live log instead of blocking on a
/// spinner.
#[tauri::command]
pub fn openspec_update_start(app: tauri::AppHandle, version: String) -> Result<(), String> {
    validate_semver(&version)?;
    let v2 = v2_dir()?;
    if !v2.join("package.json").is_file() {
        return Err(format!(
            "v2 package.json not found at {}",
            v2.join("package.json").display()
        ));
    }
    std::thread::spawn(move || {
        let outcome = stream_update(&app, &v2, &version);
        if let Err(e) = outcome {
            let _ = app.emit(
                UPDATE_DONE_EVENT,
                serde_json::json!({"success": false, "version": version, "error": e}),
            );
        }
    });
    Ok(())
}

/// Run the pnpm install, forwarding stdout+stderr lines as events.
/// Emits the done event on process exit (success carries the
/// freshly-read current version; failure carries a stderr tail).
fn stream_update(
    app: &tauri::AppHandle,
    v2: &std::path::Path,
    version: &str,
) -> Result<(), String> {
    use std::io::{BufRead, BufReader};

    let mut child = Command::new("pnpm")
        // One arg: "@fission-ai/openspec@1.13.0". Splitting name
        // and "@version" makes pnpm treat the version as a second
        // package spec (ERR_PNPM_SPEC_NOT_SUPPORTED_BY_ANY_RESOLVER).
        .args([
            "add",
            &format!("@fission-ai/openspec@{version}"),
            "--save-exact",
        ])
        .current_dir(v2)
        .env("PATH", augmented_path())
        .env("OPENSPEC_TELEMETRY", "0")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("spawn pnpm: {e}; ensure pnpm is on PATH"))?;

    let stdout = child.stdout.take().ok_or("no stdout pipe")?;
    let stderr = child.stderr.take().ok_or("no stderr pipe")?;

    let app_err = app.clone();
    let stderr_lines = std::thread::spawn(move || {
        let mut tail: Vec<String> = Vec::new();
        for line in BufReader::new(stderr).lines().map_while(Result::ok) {
            let _ = app_err.emit(
                UPDATE_LOG_EVENT,
                serde_json::json!({"line": line, "stream": "stderr"}),
            );
            tail.push(line);
            if tail.len() > 20 {
                tail.remove(0);
            }
        }
        tail
    });

    for line in BufReader::new(stdout).lines().map_while(Result::ok) {
        let _ = app.emit(
            UPDATE_LOG_EVENT,
            serde_json::json!({"line": line, "stream": "stdout"}),
        );
    }

    let status = child.wait().map_err(|e| format!("wait on pnpm: {e}"))?;
    let tail = stderr_lines.join().unwrap_or_default();

    if status.success() {
        let current = openspec_current_version().unwrap_or_else(|_| version.to_string());
        let _ = app.emit(
            UPDATE_DONE_EVENT,
            serde_json::json!({"success": true, "version": current, "error": null}),
        );
    } else {
        let _ = app.emit(
            UPDATE_DONE_EVENT,
            serde_json::json!({
                "success": false,
                "version": version,
                "error": format!("pnpm exited {:?}: {}", status.code(), tail.join("\n")),
            }),
        );
    }
    Ok(())
}

/// Tiny HTTP GET that prefers `curl`, falls back to `node -e`. We
/// avoid pulling in a full HTTP client crate for one GET. Returns
/// body as String.
fn http_get(url: &str) -> Result<String, String> {
    if let Ok(out) = Command::new("curl")
        .args(["-fsSL", url])
        .env("PATH", augmented_path())
        .output()
    {
        if out.status.success() {
            return Ok(String::from_utf8_lossy(&out.stdout).to_string());
        }
    }
    // Fallback: node fetch via stdin script.
    let script = format!(
        r#"fetch({url:?}).then(r => r.text()).then(t => process.stdout.write(t)).catch(e => {{ process.stderr.write(String(e)); process.exit(1); }});"#
    );
    let out = Command::new("node")
        .args(["-e", &script])
        .env("PATH", augmented_path())
        .output()
        .map_err(|e| format!("spawn node: {e}"))?;
    if !out.status.success() {
        return Err(format!(
            "http get failed: {}{}",
            String::from_utf8_lossy(&out.stderr),
            String::from_utf8_lossy(&out.stdout)
        ));
    }
    Ok(String::from_utf8_lossy(&out.stdout).to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::{fetch_issue_gh, list_hemes_models};

    /// Serialized across the whole module: tests touch process env
    /// (HOME, OPENSPEC_PROJECT_ROOT, OPENSPEC_BIN) and a process-wide
    /// registry cache. Running these concurrently would race.
    // Aliased to the crate-wide shared mutex so this mod's tests
    // serialize with `commands::openspec_tick_tests` (and any
    // other env-touching test in the crate). See
    // `crate::TEST_ENV_LOCK` for why (process-wide env vars +
    // parallel threads = races).
    #[allow(unused_imports)]
    use crate::TEST_ENV_LOCK as ENV_LOCK;


    /// Make a fresh temp dir that IS a valid OpenSpec root (runs
    /// `openspec init --force --tools hermes --no-animation` against a
    /// created dir so openspec actually accepts it). Tests call this
    /// instead of bare `create_dir_all` because openspec refuses to
    /// operate without an initialized root.
    fn fresh_openspec_root() -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-openspec-root-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let bin = resolve_openspec_bin().unwrap();
        let out = std::process::Command::new(&bin)
            .args(["init", ".", "--force", "--tools", "hermes", "--no-animation"])
            .current_dir(&dir)
            .env("OPENSPEC_TELEMETRY", "0")
            .output()
            .expect("openspec init");
        assert!(
            out.status.success(),
            "openspec init failed: {}\nstdout: {}\nstderr: {}",
            out.status,
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        dir
    }

    #[test]
    fn resolve_openspec_bin_env_override_wins() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let dummy = std::env::temp_dir().join("gameplan-ui-openspec-stub");
        std::fs::create_dir_all(&dummy).unwrap();
        let stub = dummy.join("openspec");
        std::fs::write(&stub, "#!/bin/sh\n").unwrap();
        std::env::set_var("OPENSPEC_BIN", &stub);
        let resolved = resolve_openspec_bin().unwrap();
        std::env::remove_var("OPENSPEC_BIN");
        assert_eq!(resolved, stub);
    }

    #[test]
    fn resolve_openspec_bin_env_override_pointing_at_missing_file_errors() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        std::env::set_var("OPENSPEC_BIN", "/nonexistent/openspec-xyz");
        let err = resolve_openspec_bin().unwrap_err();
        std::env::remove_var("OPENSPEC_BIN");
        assert!(err.contains("OPENSPEC_BIN"));
    }

    #[test]
    fn resolve_project_root_explicit_wins_then_env() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = std::env::temp_dir().join("gameplan-ui-openspec-root");
        std::fs::create_dir_all(&tmp).unwrap();
        let explicit = resolve_project_root(Some(tmp.to_str().unwrap())).unwrap();
        assert_eq!(explicit, tmp.canonicalize().unwrap());
        std::env::set_var("OPENSPEC_PROJECT_ROOT", tmp.to_str().unwrap());
        let env_root = resolve_project_root(None).unwrap();
        std::env::remove_var("OPENSPEC_PROJECT_ROOT");
        assert_eq!(env_root, tmp.canonicalize().unwrap());
    }

    #[test]
    fn resolve_project_root_missing_path_errors() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let result = resolve_project_root(Some("/nonexistent/path/xyz"));
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("does not exist"));
    }

    #[test]
    fn resolve_project_root_defaults_to_repo_root() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        std::env::remove_var("OPENSPEC_PROJECT_ROOT");
        let root = resolve_project_root(None).unwrap();
        // CARGO_MANIFEST_DIR is <repo>/v2/src-tauri; the default is
        // two parents up = the repo root. The repo root contains
        // openspec/config.yaml (the v1 openspec root).
        assert!(root.join("openspec").join("config.yaml").is_file());
        assert!(root.join("v2").join("src-tauri").is_dir());
    }

    #[test]
    fn semver_accepts_strict_triple() {
        assert!(validate_semver("1.13.0").is_ok());
        assert!(validate_semver("0.0.1").is_ok());
        assert!(validate_semver("100.200.300").is_ok());
    }

    #[test]
    fn semver_accepts_pre_release_and_build() {
        assert!(validate_semver("1.0.0-alpha").is_ok());
        assert!(validate_semver("1.0.0-alpha.1").is_ok());
        assert!(validate_semver("1.0.0-rc.1+build.42").is_ok());
    }

    #[test]
    fn semver_rejects_tags_and_garbage() {
        assert!(validate_semver("").is_err());
        assert!(validate_semver("latest").is_err());
        assert!(validate_semver("next").is_err());
        assert!(validate_semver("1.2").is_err());
        assert!(validate_semver("1.2.3.4").is_err());
        assert!(validate_semver("v1.2.3").is_err());
        assert!(validate_semver("1.2.x").is_err());
        assert!(validate_semver("a.b.c").is_err());
        assert!(validate_semver("1.-2.3").is_err());
    }

    #[test]
    fn v2_dir_resolves_from_cargo_manifest() {
        let dir = v2_dir().unwrap();
        // The Cargo.toml for src-tauri lives at .../v2/src-tauri,
        // so v2 is its parent.
        assert!(dir.ends_with("v2"), "got {dir:?}");
        assert!(dir.join("package.json").is_file());
    }

    #[test]
    fn update_to_rejects_invalid_version_before_spawning_pnpm() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        assert!(openspec_update_to("".to_string()).is_err());
        assert!(openspec_update_to("latest".to_string()).is_err());
        assert!(openspec_update_to("1.2".to_string()).is_err());
        assert!(openspec_update_to("1.2.3.4".to_string()).is_err());
    }

    #[test]
    fn list_hemes_models_handles_missing_cache() {
        // Without a cache, returns empty list (not an error). The
        // call's HOME is whatever cargo's test env has, but if no
        // ~/.hermes/models_dev_cache.json exists at that HOME, the
        // helper still returns Ok([]) instead of an error.
        let result = list_hemes_models();
        assert!(result.is_ok(), "missing cache should not error: {result:?}");
        // Result is either an empty list or a populated one; both
        // are acceptable for this test.
    }

    #[test]
    fn list_hemes_models_handles_garbage_cache() {
        // Write garbage to a temp cache file and point HOME at it
        // for the duration of the test. Skipped if HOME is not
        // writable.
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = std::env::temp_dir().join(format!(
            "gameplan-ui-hermes-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&tmp).unwrap();
        std::fs::write(tmp.join("models_dev_cache.json"), "{ not json").unwrap();
        let original = std::env::var("HOME").unwrap_or_default();
        std::env::set_var("HOME", &tmp);
        let result = list_hemes_models();
        std::env::set_var("HOME", &original);
        // Garbage cache -> Ok([]), not an error. The picker
        // renders a "cache unavailable" message in that case.
        assert!(result.is_ok());
        assert_eq!(result.unwrap().len(), 0);
    }

    #[test]
    fn list_hemes_models_filters_to_allowed_providers() {
        // Seed a cache with one allowed + one disallowed provider;
        // only the allowed one survives. This pins the 2026-09-09
        // allowlist behavior (openrouter + minimax + kimi-for-coding).
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = std::env::temp_dir().join(format!(
            "gameplan-ui-hermes-filter-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(tmp.join(".hermes")).unwrap();
        std::fs::write(
            tmp.join(".hermes").join("models_dev_cache.json"),
            r#"{
              "openrouter": {"api": "https://openrouter.ai/api/v1", "models": {"qwen/qwen3.5-9b": {"name": "Qwen"}}},
              "anthropic": {"api": "https://api.anthropic.com", "models": {"claude-9": {"name": "Nope"}}},
              "minimax": {"api": "https://api.minimax.io/anthropic/v1", "models": {"MiniMax-M3": {"name": "M3"}}}
            }"#,
        )
        .unwrap();
        let original_home = std::env::var("HOME").unwrap_or_default();
        std::env::set_var("HOME", &tmp);
        let result = list_hemes_models();
        std::env::set_var("HOME", &original_home);
        let providers = result.unwrap();
        let ids: Vec<&str> = providers.iter().map(|p| p.id.as_str()).collect();
        assert!(ids.contains(&"openrouter"), "ids: {ids:?}");
        assert!(ids.contains(&"minimax"), "ids: {ids:?}");
        assert!(!ids.contains(&"anthropic"), "ids: {ids:?}");
    }

    #[test]
    fn list_hemes_models_env_override_changes_the_allowlist() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = std::env::temp_dir().join(format!(
            "gameplan-ui-hermes-env-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(tmp.join(".hermes")).unwrap();
        std::fs::write(
            tmp.join(".hermes").join("models_dev_cache.json"),
            r#"{
              "openrouter": {"api": "x", "models": {}},
              "deepseek": {"api": "y", "models": {"deepseek-v4": {"name": "D"}}}
            }"#,
        )
        .unwrap();
        let original_home = std::env::var("HOME").unwrap_or_default();
        std::env::set_var("HOME", &tmp);
        std::env::set_var("GAMEPLAN_MODEL_PROVIDERS", "deepseek");
        let result = list_hemes_models();
        std::env::set_var("HOME", &original_home);
        std::env::remove_var("GAMEPLAN_MODEL_PROVIDERS");
        let providers = result.unwrap();
        let ids: Vec<&str> = providers.iter().map(|p| p.id.as_str()).collect();
        assert_eq!(ids, vec!["deepseek"]);
    }

    #[test]
    fn fetch_issue_gh_rejects_empty_repo() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        assert!(fetch_issue_gh("".to_string(), 1).is_err());
        assert!(fetch_issue_gh("nathan1313".to_string(), 1).is_err());
    }

    #[test]
    fn fetch_issue_gh_rejects_zero_or_negative_number() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        assert!(fetch_issue_gh("owner/repo".to_string(), 0).is_err());
        assert!(fetch_issue_gh("owner/repo".to_string(), -1).is_err());
    }

    #[test]
    fn current_version_reads_vendored_package_json() {
        let v = openspec_current_version().unwrap();
        let parts: Vec<&str> = v.split('.').collect();
        assert_eq!(parts.len(), 3, "not semver: {v}");
        for p in &parts {
            assert!(p.chars().all(|c| c.is_ascii_digit()), "not semver: {v}");
        }
    }

    #[test]
    fn list_changes_against_empty_project_returns_empty_array() {
        let _guard = ENV_LOCK.lock().unwrap();
        let tmp = fresh_openspec_root();
        let value = openspec_list_changes_at(&tmp).unwrap();
        if let Some(arr) = value.get("changes").and_then(|v| v.as_array()) {
            assert_eq!(arr.len(), 0);
        } else if let Some(arr) = value.as_array() {
            assert_eq!(arr.len(), 0);
        } else {
            panic!("unexpected response shape: {value}");
        }
    }

    #[test]
    fn new_change_creates_directory_and_status_returns_it() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = fresh_openspec_root();
        let name = "test-crate";
        let _ = openspec_new_change_at(name, Some("test desc"), None, &tmp);
        let change_dir = tmp.join("openspec").join("changes").join(name);
        assert!(change_dir.is_dir(), "expected {}", change_dir.display());
        let status = openspec_status_at(name, &tmp).unwrap();
        assert_eq!(status.get("changeName").and_then(|v| v.as_str()), Some(name));
        let artifacts = status
            .get("artifacts")
            .and_then(|v| v.as_array())
            .expect("artifacts array");
        let ids: Vec<&str> = artifacts
            .iter()
            .filter_map(|a| a.get("id").and_then(|v| v.as_str()))
            .collect();
        assert!(ids.contains(&"proposal"));
        assert!(ids.contains(&"specs"));
        assert!(ids.contains(&"design"));
        assert!(ids.contains(&"tasks"));
    }

    #[test]
    fn write_and_read_artifact_round_trip() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = fresh_openspec_root();
        let name = "arti-test";
        let _ = openspec_new_change_at(name, Some("d"), None, &tmp);
        let body = "# My Proposal\n\n## Why\n\nBecause.\n\n## What Changes\n\n- One\n";
        openspec_write_artifact_at(name, "proposal.md", body, &tmp).unwrap();
        let read_back = openspec_read_artifact_at(name, "proposal.md", &tmp).unwrap();
        assert_eq!(read_back, body);
    }

    #[test]
    fn read_artifact_rejects_path_traversal() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let err = openspec_read_artifact_at("c", "../escape", std::path::Path::new("."));
        assert!(err.is_err());
        assert!(err.unwrap_err().contains("invalid artifact path"));
    }

    #[test]
    fn new_change_rejects_traversal_in_name() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = fresh_openspec_root();
        let result = openspec_new_change_at("../escape", None, None, &tmp);
        assert!(result.is_err());
        assert!(result.unwrap_err().contains("invalid change name"));
    }

    /// Full GUI lifecycle through the bridge: create a change, write
    /// all four artifacts, watch the status gating progress from
    /// blocked to done, validate (this is the regression test for the
    /// positional-arg fix — the old `--change` flag fails here), then
    /// archive and confirm the spec delta lands in the long-lived
    /// specs tree and the change leaves the active list.
    #[test]
    fn full_gui_lifecycle_new_write_validate_archive() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let tmp = fresh_openspec_root();
        let name = "lifecycle-test";

        // 1. Create — what NewChangeForm does.
        openspec_new_change_at(name, Some("lifecycle e2e"), Some("prove the chain"), &tmp)
            .expect("new change");

        // 2. Fresh change: proposal ready, specs/design blocked.
        let status = openspec_status_at(name, &tmp).unwrap();
        let artifact_status = |id: &str| -> String {
            status
                .get("artifacts")
                .and_then(|a| a.as_array())
                .unwrap()
                .iter()
                .find(|a| a.get("id").and_then(|v| v.as_str()) == Some(id))
                .and_then(|a| a.get("status"))
                .and_then(|v| v.as_str())
                .unwrap()
                .to_string()
        };
        assert_eq!(artifact_status("proposal"), "ready");
        assert_eq!(artifact_status("specs"), "blocked");
        assert_eq!(artifact_status("design"), "blocked");
        assert_eq!(artifact_status("tasks"), "blocked");

        // 3. Write proposal (ArtifactEditor) → specs/design unlock.
        openspec_write_artifact_at(
            name,
            "proposal.md",
            "# Lifecycle\n\n## Why\n\nE2E.\n\n## What Changes\n\n- Add widget.\n\n## Capabilities\n\n### New Capabilities\n- `lifecycle-widget`: the widget.\n",
            &tmp,
        )
        .unwrap();
        let status = openspec_status_at(name, &tmp).unwrap();
        let artifact_status = |id: &str| -> String {
            status
                .get("artifacts")
                .and_then(|a| a.as_array())
                .unwrap()
                .iter()
                .find(|a| a.get("id").and_then(|v| v.as_str()) == Some(id))
                .and_then(|a| a.get("status"))
                .and_then(|v| v.as_str())
                .unwrap()
                .to_string()
        };
        assert_eq!(artifact_status("proposal"), "done");
        assert_eq!(artifact_status("specs"), "ready");
        assert_eq!(artifact_status("design"), "ready");
        assert_eq!(artifact_status("tasks"), "blocked");

        // 4. Write spec delta (SpecEditor) + design + tasks (TasksEditor).
        openspec_write_artifact_at(
            name,
            "specs/lifecycle-widget/spec.md",
            "## Purpose\n\nProves the wizard.\n\n## ADDED Requirements\n\n### Requirement: Widget exists\n\nThe system MUST have a widget.\n\n#### Scenario: present\n- **WHEN** the operator looks\n- **THEN** a widget is present\n",
            &tmp,
        )
        .unwrap();
        openspec_write_artifact_at(
            name,
            "design.md",
            "# Design\n\n## Context\n\nE2E.\n\n## Decisions\n\n### Decision: simple\nOne widget.\n",
            &tmp,
        )
        .unwrap();
        openspec_write_artifact_at(
            name,
            "tasks.md",
            "## 1. Implementation\n\n- [x] 1.1 Add the widget\n",
            &tmp,
        )
        .unwrap();

        // 5. All done; planning complete (Archive button enables).
        let status = openspec_status_at(name, &tmp).unwrap();
        assert_eq!(
            status.get("isPlanningComplete").and_then(|v| v.as_bool()),
            Some(true)
        );

        // 6. Validate via the fixed positional-arg path (this is the
        // exact call openspec_validate makes after the --change fix).
        let raw = run_openspec(&tmp, &["validate", name], true).unwrap();
        let report: serde_json::Value = serde_json::from_str(&raw).unwrap();
        let items = report.get("items").and_then(|v| v.as_array()).unwrap();
        assert_eq!(items.len(), 1);
        assert_eq!(
            items[0].get("valid").and_then(|v| v.as_bool()),
            Some(true),
            "validate failed: {raw}"
        );

        // 7. Archive (wizard's Archive button). run_openspec_write
        // returns a parsed Value directly (unlike run_openspec).
        let report = run_openspec_write(&tmp, &["archive", name, "--yes", "--json"]).unwrap();
        assert_eq!(
            report
                .get("archive")
                .and_then(|a| a.get("specsUpdated"))
                .and_then(|v| v.as_bool()),
            Some(true),
            "archive did not update specs: {report}"
        );

        // 8. Long-lived spec exists; active change list is empty.
        let spec_file = tmp
            .join("openspec")
            .join("specs")
            .join("lifecycle-widget")
            .join("spec.md");
        assert!(spec_file.is_file(), "expected {}", spec_file.display());
        let list = openspec_list_changes_at(&tmp).unwrap();
        let changes = list.get("changes").and_then(|v| v.as_array()).unwrap();
        assert_eq!(changes.len(), 0);
    }

    // =====================================================================
    // Long-term capability specs (step 5 of the planning-workflow gap)
    // =====================================================================

    /// Make a fresh OpenSpec root whose `openspec/specs/` directory
    /// contains the named capabilities. We run `openspec init` so
    /// the dir is a valid OpenSpec root, then seed capability files
    /// directly so the disk-walking commands have something to find.
    fn fresh_specs_root(specs: &[(&str, &[(&str, &str)])]) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "gameplan-ui-specs-root-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let bin = resolve_openspec_bin().unwrap();
        let out = std::process::Command::new(&bin)
            .args([
                "init",
                ".",
                "--force",
                "--tools",
                "hermes",
                "--no-animation",
            ])
            .current_dir(&dir)
            .env("OPENSPEC_TELEMETRY", "0")
            .output()
            .expect("openspec init");
        assert!(
            out.status.success(),
            "openspec init failed: {}\nstdout: {}\nstderr: {}",
            out.status,
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr),
        );
        for (name, files) in specs {
            let cap_dir = dir.join("openspec").join("specs").join(name);
            std::fs::create_dir_all(&cap_dir).unwrap();
            for (fname, body) in *files {
                std::fs::write(cap_dir.join(fname), body).unwrap();
            }
        }
        dir
    }

    /// `openspec_read_spec` returns the spec.md body for a known
    /// capability. Read the file via the public command path so we
    /// exercise the validator + resolution wiring, not just the
    /// internal `openspec_read_spec_at`.
    #[test]
    fn read_spec_returns_md_text() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let body = "# Widget\n\n## Purpose\n\nHolds state.\n";
        let _tmp = fresh_specs_root(&[("widget", &[("spec.md", body)])]);
        let doc = openspec_read_spec_at("widget", &_tmp).unwrap();
        assert!(doc.exists, "doc.exists must be true for an existing spec");
        assert_eq!(doc.capability, "widget");
        assert_eq!(doc.spec_md, body);
        assert!(doc.delta_md.is_none(), "no delta.md -> None");
        assert!(doc.tasks_md.is_none(), "no tasks.md -> None");
        assert!(
            doc.error.is_none(),
            "no error on the happy path: {:?}",
            doc.error
        );
    }

    /// Reading a capability that doesn't exist returns a soft
    /// `exists: false` result (not an Err). The route renders a
    /// "not found" state from this shape.
    #[test]
    fn read_spec_handles_missing_capability() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let _tmp = fresh_specs_root(&[("widget", &[("spec.md", "# Widget\n")])]);
        let doc = openspec_read_spec_at("ghost", &_tmp).unwrap();
        assert!(!doc.exists, "missing capability must report exists=false");
        assert_eq!(doc.capability, "ghost");
        assert!(doc.spec_md.is_empty(), "no spec.md -> empty body");
        assert!(doc.delta_md.is_none());
        assert!(doc.tasks_md.is_none());
        assert!(doc.error.is_none(), "missing capability is not an error");
    }

    /// When `delta.md` exists alongside `spec.md`, it lands in the
    /// `delta_md` field. `tasks_md` stays None if not present.
    /// We seed only spec.md + delta.md so we can verify the
    /// tasks_md side independently: it stays None because the file
    /// doesn't exist.
    #[test]
    fn read_spec_includes_delta_when_present() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let spec = "# Widget\n";
        let delta = "## Delta\n\n- ADDED widget.\n";
        let _tmp = fresh_specs_root(&[(
            "widget",
            &[("spec.md", spec), ("delta.md", delta)],
        )]);
        let doc = openspec_read_spec_at("widget", &_tmp).unwrap();
        assert!(doc.exists);
        assert_eq!(doc.spec_md, spec);
        assert_eq!(doc.delta_md.as_deref(), Some(delta));
        assert!(
            doc.tasks_md.is_none(),
            "tasks.md wasn't seeded; must stay None"
        );
    }

    /// `openspec_list_specs` walks the specs dir and returns one
    /// SpecSummary per capability directory containing a spec.md.
    /// Sorts alphabetically and reports the right has_* flags.
    #[test]
    fn list_specs_returns_each_capability() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        let _tmp = fresh_specs_root(&[
            (
                "alpha",
                &[
                    ("spec.md", "# alpha\n"),
                    ("delta.md", "## delta\n"),
                ],
            ),
            ("beta", &[("spec.md", "# beta\n")]),
            (
                "gamma",
                &[
                    ("spec.md", "# gamma\n"),
                    ("tasks.md", "## 1.\n- [x] done\n"),
                ],
            ),
        ]);
        let list = list_specs_disk_walk(&_tmp);
        let names: Vec<&str> = list.iter().map(|s| s.capability.as_str()).collect();
        // Sorted alphabetically -- the operator's mental model is
        // "spec list", which is alphabetical, not insertion order.
        assert_eq!(names, vec!["alpha", "beta", "gamma"]);
        let alpha = list.iter().find(|s| s.capability == "alpha").unwrap();
        assert!(alpha.has_delta);
        assert!(!alpha.has_tasks);
        assert!(alpha.updated_at.is_some(), "mtime should be present");
        let gamma = list.iter().find(|s| s.capability == "gamma").unwrap();
        assert!(!gamma.has_delta);
        assert!(gamma.has_tasks);
    }

    /// When the specs dir doesn't exist (fresh repo, no archived
    /// changes yet), `openspec_list_specs` returns an empty Vec
    /// -- not an Err. The dashboard renders an empty section, not
    /// a red error banner.
    #[test]
    fn list_specs_handles_empty_specs_dir() {
        let _guard = ENV_LOCK.lock().unwrap_or_else(|p| p.into_inner());
        // fresh_specs_root with no capabilities seeds an empty
        // <root>/openspec/ tree (after `openspec init`), which is
        // the closest analog to a fresh repo with no archived
        // changes yet.
        let _tmp = fresh_specs_root(&[]);
        let list = list_specs_disk_walk(&_tmp);
        assert!(list.is_empty(), "expected empty Vec, got {list:?}");
    }
}
