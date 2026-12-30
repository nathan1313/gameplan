//! gameplan-ui Tauri shell.
//!
//! Runs the React webview, exposes a minimal HTTP backend with a
//! /health endpoint, and registers the filesystem API commands the
//! React/TypeScript side calls to load and save plan YAML files
//! (see `commands` module).

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod batch;
mod commands;
mod openspec;
mod procenv;
mod util;

/// Process-wide mutex shared by every `#[cfg(test)] mod tests`
/// that mutates `HOME`, `OPENSPEC_BIN`, `OPENSPEC_PROJECT_ROOT`,
/// or any other `std::env::var` we read. Without this, parallel
/// cargo tests race on env writes (e.g. one suite overrides
/// `OPENSPEC_BIN` to a stub while another spawns the vendored
/// bin → "node: not found" because the stub doesn't shell out
/// to node).
///
/// Tests get it via `crate::TEST_ENV_LOCK` and hold it for the
/// duration of the env mutation. Single shared static across
/// all test mods in the crate.
#[cfg(test)]
pub(crate) static TEST_ENV_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

use axum::{routing::get, Json, Router};
use serde_json::json;
use tauri::Manager;

async fn health() -> Json<serde_json::Value> {
    Json(json!({ "status": "ok" }))
}

#[tokio::main]
async fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            commands::read_plan,
            commands::write_plan,
            commands::save_plan,
            commands::list_plans,
            commands::list_example_plans,
            commands::import_example_plan,
            commands::plan_usage,
            commands::list_runs,
            commands::cancel_run,
            commands::list_step_results,
            commands::list_open_issues,
            commands::spawn_run,
            commands::dry_run,
            commands::list_step_types,
            commands::profile_chat,
            commands::planning_chat,
            commands::ensure_repo_checkout,
            commands::get_gui_settings,
            commands::set_projects_root,
            commands::set_default_model,
            commands::set_theme,
            commands::app_version,
            commands::planning_session_append,
            commands::planning_session_load,
            commands::planning_session_exists,
            commands::check_secrets,
            commands::wire_secrets,
            commands::create_profile_from_yaml,
            commands::list_profiles,
            commands::write_profile,
            commands::copy_profile,
            commands::delete_profile,
            commands::list_hemes_models,
            commands::fetch_issue_gh,
            openspec::openspec_list_changes,
            openspec::openspec_list_specs_structured,
            openspec::openspec_list_specs,
            openspec::openspec_read_spec,
            openspec::openspec_status,
            openspec::openspec_new_change,
            openspec::openspec_read_artifact,
            openspec::openspec_write_artifact,
            openspec::openspec_validate,
            openspec::openspec_validate_all,
            openspec::openspec_archive,
            openspec::openspec_instructions,
            openspec::openspec_current_version,
            openspec::openspec_latest_version,
            openspec::openspec_update_to,
            openspec::openspec_update_start,
            commands::openspec_tick,
            batch::batch_plan_start,
            batch::batch_plan_status,
            batch::issue_planned,
            batch::batch_run_start,
            batch::batch_run_status,
        ])
        .setup(|app| {
            // Enable WebView DevTools in debug builds so the inner
            // webview is inspectable (the Tauri webview is otherwise
            // opaque to OS-level synthetic input — see the
            // computer-use skill's Tauri row). No-op in release.
            #[cfg(debug_assertions)]
            {
                if let Some(win) = app.get_webview_window("main") {
                    win.open_devtools();
                }
            }
            // Spawn the axum health endpoint on a Tauri-managed thread.
            // block_on the serve future DIRECTLY: it runs for the
            // app's lifetime, keeping the thread and runtime alive.
            // (The previous version spawned serve onto the runtime
            // and returned from block_on, which dropped the runtime
            // and killed /health within milliseconds of setup.)
            let _handle = app.handle().clone();
            std::thread::spawn(move || {
                let rt = tokio::runtime::Runtime::new().expect("tokio runtime");
                rt.block_on(async move {
                    let app = Router::new().route("/health", get(health));
                    let listener = tokio::net::TcpListener::bind("127.0.0.1:14210")
                        .await
                        .expect("bind /health");
                    axum::serve(listener, app).await.ok();
                });
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}