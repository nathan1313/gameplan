//! Batch planning + batch running over the Issues-page selection.
//!
//! Batch planning: for each selected issue, autonomously drive an
//! openspec change to completeness — create `issue-<N>`, run the
//! planning chat with a no-questions batch prompt, write every
//! tagged artifact block the model emits, re-ask for missing
//! artifacts (bounded at 3 turns), then validate. The interactive
//! planner (/issues/plan) stays the human-in-the-loop path; this
//! is the same machinery without the human.
//!
//! Batch running: once the selection is planned, spawn one
//! gameplan run per issue SEQUENTIALLY (subscription rate limits
//! and same-repo worktrees argue against parallel), polling the
//! runs DB for terminal status before starting the next.
//!
//! Both run on detached threads with state in Mutex statics;
//! progress is a full-state snapshot event (idempotent — the UI
//! replaces, never merges), so a remounting panel can also query
//! `batch_plan_status` / `batch_run_status` and catch up.

use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::Emitter;

use crate::commands::{
    db_path, ensure_repo_checkout, fetch_issue_gh, find_repo_checkout,
    run_chat_turn, spawn_run,
};
use crate::openspec::{
    openspec_new_change, openspec_validate, openspec_write_artifact,
};

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Deserialize)]
pub struct BatchIssue {
    pub repo: String,
    pub number: i64,
    /// Execution wave from the issue's `phase:N` label (parsed by
    /// the frontend). 0 = unphased: runs first, gates nothing.
    #[serde(default)]
    pub phase: i64,
}

#[derive(Debug, Clone, Serialize)]
pub struct BatchIssueStatus {
    pub repo: String,
    pub number: i64,
    /// queued | checkout | change | planning | validating |
    /// planned | failed
    pub stage: String,
    pub message: String,
    pub change_name: String,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct BatchPlanState {
    pub running: bool,
    pub issues: Vec<BatchIssueStatus>,
}

#[derive(Debug, Clone, Serialize)]
pub struct BatchRunIssueStatus {
    pub repo: String,
    pub number: i64,
    pub phase: i64,
    pub run_id: String,
    /// queued | running | completed | failed | needs-human | cancelled
    pub status: String,
    pub message: String,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct BatchRunState {
    pub running: bool,
    pub plan: String,
    pub issues: Vec<BatchRunIssueStatus>,
}

static BATCH_PLAN: Mutex<Option<BatchPlanState>> = Mutex::new(None);
static BATCH_RUN: Mutex<Option<BatchRunState>> = Mutex::new(None);

pub const BATCH_PLAN_EVENT: &str = "batch-plan://progress";
pub const BATCH_PLAN_DONE_EVENT: &str = "batch-plan://done";
pub const BATCH_RUN_EVENT: &str = "batch-run://progress";
pub const BATCH_RUN_DONE_EVENT: &str = "batch-run://done";

/// Run statuses that end a batch-run poll. Anything else (running,
/// queued) keeps waiting.
const TERMINAL_RUN_STATUSES: &[&str] =
    &["completed", "failed", "needs-human", "cancelled"];

// ---------------------------------------------------------------------------
// Batch planning
// ---------------------------------------------------------------------------

/// System prompt for autonomous batch planning: same artifact
/// contract as the interactive planner, but the model must not ask
/// questions — it produces everything in-session.
const BATCH_PLANNING_PROMPT: &str = r##"You are writing an OpenSpec change for a GitHub issue, AUTONOMOUSLY — there is no human to answer questions.

An OpenSpec change lives at openspec/changes/<kebab-case-name>/ with four artifacts:

- proposal.md — Why / What Changes / Capabilities (### New Capabilities or ### Modified Capabilities) / Impact
- specs/<capability>/spec.md — ## Purpose then ## ADDED Requirements (or ## MODIFIED Requirements) with ### Requirement: <name> sections whose bodies start with "The system MUST ..." and #### Scenario: <name> blocks with - **WHEN** / - **THEN** bullets
- design.md — Context / Goals / Decisions / Risks
- tasks.md — grouped checkbox items: a section heading like ## 1. <group>, then - [ ] 1.1 <task> lines

Your working directory is the repository the issue belongs to. Use your tools to read its spec docs and relevant source so the plan is grounded in the real codebase. NEVER search outside the repository — home-directory scans trigger macOS permission prompts for the operator.

Rules:
- Do NOT ask questions. Make reasonable scoping decisions and document them in design.md.
- Emit EVERY artifact as a fenced block tagged with its path, one artifact per block, like this:

```openspec:proposal.md
<full file contents>
```

- The specs artifact path is specs/<capability>/spec.md with a real kebab-case capability name.
- If told artifacts are still missing, emit exactly those in fresh tagged blocks."##;

/// The artifacts a complete change needs. specs/ is checked by
/// prefix (the capability name is the model's choice).
fn missing_artifacts(written: &[String]) -> Vec<String> {
    let mut missing = Vec::new();
    for req in ["proposal.md", "design.md", "tasks.md"] {
        if !written.iter().any(|p| p == req) {
            missing.push(req.to_string());
        }
    }
    if !written
        .iter()
        .any(|p| p.starts_with("specs/") && p.ends_with("/spec.md"))
    {
        missing.push("specs/<capability>/spec.md".to_string());
    }
    missing
}

/// Parse ```openspec:<path> fenced blocks. Mirrors the TS
/// extractArtifactBlocks (planningChat.ts) — the two parsers must
/// agree or blocks the UI shows differ from blocks the batch
/// writer saves. Skips empty/traversal/absolute paths.
fn extract_artifact_blocks(text: &str) -> Vec<(String, String)> {
    const TAG: &str = "```openspec:";
    let mut out = Vec::new();
    let mut rest = text;
    while let Some(start) = rest.find(TAG) {
        let after = &rest[start + TAG.len()..];
        let Some(nl) = after.find('\n') else { break };
        let path = after[..nl].trim().to_string();
        let body = &after[nl + 1..];
        let Some(end) = body.find("```") else { break };
        let contents = body[..end].trim().to_string();
        rest = &body[end + 3..];
        if path.is_empty() || path.contains("..") || path.starts_with('/') {
            continue;
        }
        out.push((path, contents));
    }
    out
}

#[tauri::command]
pub fn batch_plan_start(
    app: tauri::AppHandle,
    issues: Vec<BatchIssue>,
) -> Result<(), String> {
    if issues.is_empty() {
        return Err("no issues selected".to_string());
    }
    {
        let mut guard = BATCH_PLAN.lock().map_err(|e| e.to_string())?;
        if let Some(state) = guard.as_ref() {
            if state.running {
                return Err("a batch plan is already running".to_string());
            }
        }
        *guard = Some(BatchPlanState {
            running: true,
            issues: issues
                .iter()
                .map(|i| BatchIssueStatus {
                    repo: i.repo.clone(),
                    number: i.number,
                    stage: "queued".into(),
                    message: String::new(),
                    change_name: format!("issue-{}", i.number),
                })
                .collect(),
        });
    }
    std::thread::spawn(move || {
        run_batch_plan(&app, issues);
    });
    Ok(())
}

#[tauri::command]
pub fn batch_plan_status() -> BatchPlanState {
    BATCH_PLAN
        .lock()
        .ok()
        .and_then(|g| g.clone())
        .unwrap_or_default()
}

/// Does an openspec change exist for this issue? The interactive
/// planner and the batch planner both name changes `issue-<N>`, so
/// existence of that dir with a proposal is the planned marker.
#[tauri::command]
pub fn issue_planned(repo: String, number: i64) -> Result<bool, String> {
    // Search-only (no auto-clone): a probe must never mutate. No
    // checkout → can't be planned from this machine anyway.
    let Some(root) = find_repo_checkout(&repo) else {
        return Ok(false);
    };
    let dir = std::path::Path::new(&root)
        .join("openspec")
        .join("changes")
        .join(format!("issue-{number}"));
    Ok(dir.join("proposal.md").is_file() && dir.join("tasks.md").is_file())
}

fn plan_update(app: &tauri::AppHandle, idx: usize, stage: &str, message: &str) {
    let snapshot = {
        let mut guard = match BATCH_PLAN.lock() {
            Ok(g) => g,
            Err(_) => return,
        };
        let Some(state) = guard.as_mut() else { return };
        if let Some(issue) = state.issues.get_mut(idx) {
            issue.stage = stage.to_string();
            issue.message = message.to_string();
        }
        state.clone()
    };
    let _ = app.emit(BATCH_PLAN_EVENT, snapshot);
}

fn run_batch_plan(app: &tauri::AppHandle, issues: Vec<BatchIssue>) {
    for (idx, issue) in issues.iter().enumerate() {
        let result = plan_one_issue(app, idx, issue);
        if let Err(e) = result {
            plan_update(app, idx, "failed", &e);
        }
    }
    let snapshot = {
        let mut guard = match BATCH_PLAN.lock() {
            Ok(g) => g,
            Err(_) => return,
        };
        if let Some(state) = guard.as_mut() {
            state.running = false;
        }
        guard.clone()
    };
    if let Some(state) = snapshot {
        let _ = app.emit(BATCH_PLAN_DONE_EVENT, state);
    }
}

fn plan_one_issue(
    app: &tauri::AppHandle,
    idx: usize,
    issue: &BatchIssue,
) -> Result<(), String> {
    plan_update(app, idx, "checkout", "resolving repository checkout");
    let root = ensure_repo_checkout(issue.repo.clone())?;

    plan_update(app, idx, "change", "fetching issue + creating change");
    let gh_issue = fetch_issue_gh(issue.repo.clone(), issue.number)?;
    let change = format!("issue-{}", issue.number);
    // Tolerate "already exists" — replanning an issue reuses its
    // change and overwrites artifacts.
    if let Err(e) =
        openspec_new_change(change.clone(), None, None, Some(root.clone()))
    {
        if !e.to_lowercase().contains("exist") {
            return Err(format!("create change: {e}"));
        }
    }

    // Planning turns: kickoff, then bounded re-asks for missing
    // artifacts. Session threads via --resume.
    let mut session_id: Option<String> = None;
    let mut written: Vec<String> = Vec::new();
    for turn in 1..=3 {
        let missing = missing_artifacts(&written);
        let message = if turn == 1 {
            format!(
                "Issue #{}: {}\n\n{}\n\nWrite the complete OpenSpec change for this issue now — all four artifacts as tagged blocks.",
                issue.number, gh_issue.title, gh_issue.body
            )
        } else if missing.is_empty() {
            break;
        } else {
            format!(
                "These artifacts are still missing: {}. Emit exactly those now as tagged blocks.",
                missing.join(", ")
            )
        };
        plan_update(
            app,
            idx,
            "planning",
            &format!("turn {turn}: {} artifact(s) written", written.len()),
        );
        let resp = run_chat_turn(
            "minimax",
            "MiniMax-M3",
            &message,
            session_id.as_deref(),
            BATCH_PLANNING_PROMPT,
            Some(&root),
        )?;
        if !resp.session_id.is_empty() {
            session_id = Some(resp.session_id.clone());
        }
        for (path, contents) in extract_artifact_blocks(&resp.answer) {
            openspec_write_artifact(
                change.clone(),
                path.clone(),
                contents,
                Some(root.clone()),
            )?;
            if !written.contains(&path) {
                written.push(path);
            }
        }
    }

    let missing = missing_artifacts(&written);
    if !missing.is_empty() {
        return Err(format!(
            "model never produced: {}",
            missing.join(", ")
        ));
    }

    plan_update(app, idx, "validating", "openspec validate");
    let report = openspec_validate(change.clone(), Some(root.clone()))?;
    let valid = report
        .get("valid")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    if !valid {
        return Err(format!("validate failed: {report}"));
    }
    plan_update(app, idx, "planned", &format!("change {change} validates"));
    Ok(())
}

// ---------------------------------------------------------------------------
// Batch running
// ---------------------------------------------------------------------------

#[tauri::command]
pub fn batch_run_start(
    app: tauri::AppHandle,
    issues: Vec<BatchIssue>,
    plan: String,
) -> Result<(), String> {
    if issues.is_empty() {
        return Err("no issues selected".to_string());
    }
    if plan.trim().is_empty() {
        return Err("plan is required".to_string());
    }
    // Stable sort by phase: the frontend pre-sorts by priority
    // within a phase, and stability preserves that order. Phase 0
    // (unphased) sorts first.
    let mut issues = issues;
    issues.sort_by_key(|i| i.phase);
    {
        let mut guard = BATCH_RUN.lock().map_err(|e| e.to_string())?;
        if let Some(state) = guard.as_ref() {
            if state.running {
                return Err("a batch run is already running".to_string());
            }
        }
        *guard = Some(BatchRunState {
            running: true,
            plan: plan.clone(),
            issues: issues
                .iter()
                .map(|i| BatchRunIssueStatus {
                    repo: i.repo.clone(),
                    number: i.number,
                    phase: i.phase,
                    run_id: String::new(),
                    status: "queued".into(),
                    message: String::new(),
                })
                .collect(),
        });
    }
    std::thread::spawn(move || {
        run_batch_run(&app, issues, &plan);
    });
    Ok(())
}

#[tauri::command]
pub fn batch_run_status() -> BatchRunState {
    BATCH_RUN
        .lock()
        .ok()
        .and_then(|g| g.clone())
        .unwrap_or_default()
}

fn run_update(app: &tauri::AppHandle, idx: usize, status: &str, message: &str, run_id: Option<&str>) {
    let snapshot = {
        let mut guard = match BATCH_RUN.lock() {
            Ok(g) => g,
            Err(_) => return,
        };
        let Some(state) = guard.as_mut() else { return };
        if let Some(issue) = state.issues.get_mut(idx) {
            issue.status = status.to_string();
            issue.message = message.to_string();
            if let Some(id) = run_id {
                issue.run_id = id.to_string();
            }
        }
        state.clone()
    };
    let _ = app.emit(BATCH_RUN_EVENT, snapshot);
}

/// Terminal status for a run_id, or None while still running.
fn run_terminal_status(run_id: &str) -> Option<String> {
    let db = db_path().ok()?;
    if !db.exists() {
        return None;
    }
    let conn = rusqlite::Connection::open_with_flags(
        &db,
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY,
    )
    .ok()?;
    let status: String = conn
        .query_row(
            "SELECT status FROM runs WHERE run_id = ?1",
            [run_id],
            |r| r.get(0),
        )
        .ok()?;
    TERMINAL_RUN_STATUSES
        .contains(&status.as_str())
        .then_some(status)
}

/// Is this issue blocked by an earlier phase failure?
fn phase_blocked(issue_phase: i64, failed_phase: Option<i64>) -> bool {
    issue_phase >= 1 && failed_phase.is_some_and(|fp| issue_phase > fp)
}

fn run_batch_run(app: &tauri::AppHandle, issues: Vec<BatchIssue>, plan: &str) {
    // Phase gate: once a phase (>= 1) has a failure, later phases
    // are skipped — phases exist for dependency ordering, and
    // building on a failed foundation wastes runs. Failures within
    // a phase do NOT stop the rest of that phase, and unphased
    // (0) issues never gate anything.
    let mut failed_phase: Option<i64> = None;
    for (idx, issue) in issues.iter().enumerate() {
        if phase_blocked(issue.phase, failed_phase) {
            run_update(
                app,
                idx,
                "skipped",
                &format!(
                    "phase {} failed — later phases halted",
                    failed_phase.unwrap()
                ),
                None,
            );
            continue;
        }
        run_update(app, idx, "running", "spawning run", None);
        match spawn_run(issue.repo.clone(), issue.number, plan.to_string()) {
            Ok(run_id) => {
                run_update(app, idx, "running", "run in progress", Some(&run_id));
                // Poll to terminal: 10s cadence, 90-minute cap.
                let mut waited = 0u32;
                let final_status = loop {
                    std::thread::sleep(std::time::Duration::from_secs(10));
                    waited += 10;
                    if let Some(status) = run_terminal_status(&run_id) {
                        break status;
                    }
                    if waited >= 90 * 60 {
                        break "timeout".to_string();
                    }
                };
                if issue.phase >= 1
                    && matches!(final_status.as_str(), "failed" | "timeout" | "needs-human")
                {
                    failed_phase =
                        Some(failed_phase.map_or(issue.phase, |fp| fp.min(issue.phase)));
                }
                run_update(app, idx, &final_status, &format!("run {run_id}"), None);
            }
            Err(e) => {
                if issue.phase >= 1 {
                    failed_phase =
                        Some(failed_phase.map_or(issue.phase, |fp| fp.min(issue.phase)));
                }
                run_update(app, idx, "failed", &format!("spawn: {e}"), None);
            }
        }
    }
    let snapshot = {
        let mut guard = match BATCH_RUN.lock() {
            Ok(g) => g,
            Err(_) => return,
        };
        if let Some(state) = guard.as_mut() {
            state.running = false;
        }
        guard.clone()
    };
    if let Some(state) = snapshot {
        let _ = app.emit(BATCH_RUN_DONE_EVENT, state);
    }
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extract_blocks_parses_tagged_fences() {
        let text = "Here you go:\n```openspec:proposal.md\n# Why\nfix the thing\n```\n```openspec:specs/editor/spec.md\n## Purpose\nx\n```\ndone";
        let blocks = extract_artifact_blocks(text);
        assert_eq!(blocks.len(), 2);
        assert_eq!(blocks[0].0, "proposal.md");
        assert!(blocks[0].1.contains("fix the thing"));
        assert_eq!(blocks[1].0, "specs/editor/spec.md");
    }

    #[test]
    fn extract_blocks_skips_traversal_and_absolute_paths() {
        let text = "```openspec:../evil.md\nx\n```\n```openspec:/abs.md\ny\n```\n```openspec:tasks.md\nz\n```";
        let blocks = extract_artifact_blocks(text);
        assert_eq!(blocks.len(), 1);
        assert_eq!(blocks[0].0, "tasks.md");
    }

    #[test]
    fn missing_artifacts_requires_all_four() {
        assert_eq!(missing_artifacts(&[]).len(), 4);
        let partial = vec!["proposal.md".to_string(), "tasks.md".to_string()];
        let m = missing_artifacts(&partial);
        assert!(m.contains(&"design.md".to_string()));
        assert!(m.iter().any(|x| x.starts_with("specs/")));
        let full = vec![
            "proposal.md".to_string(),
            "design.md".to_string(),
            "tasks.md".to_string(),
            "specs/editor/spec.md".to_string(),
        ];
        assert!(missing_artifacts(&full).is_empty());
    }

    #[test]
    fn phase_gate_blocks_only_later_phases() {
        assert!(!phase_blocked(0, Some(1))); // unphased never blocked
        assert!(!phase_blocked(1, None));
        assert!(!phase_blocked(1, Some(1))); // same phase continues
        assert!(phase_blocked(2, Some(1))); // later phase halted
        assert!(!phase_blocked(1, Some(2))); // earlier phase unaffected
    }

    #[test]
    fn batch_issue_phase_defaults_to_zero() {
        let issue: BatchIssue =
            serde_json::from_str(r#"{"repo":"o/r","number":1}"#).unwrap();
        assert_eq!(issue.phase, 0);
    }

    #[test]
    fn terminal_statuses_cover_the_v1_vocabulary() {
        for s in ["completed", "failed", "needs-human", "cancelled"] {
            assert!(TERMINAL_RUN_STATUSES.contains(&s), "{s}");
        }
        assert!(!TERMINAL_RUN_STATUSES.contains(&"running"));
    }
}
