//! Thera Desktop Shell — library entry point.
//!
//! Owns the tray icon, the HUD window, and the Agent Backend sidecar lifecycle.
//! See `docs/ARCHITECTURE.md` and CONTEXT.md ("Desktop Shell").
//!
//! Module map:
//!   - [`tray`]    tray icon + context menu (open HUD / quit)
//!   - [`hud`]     HUD window show/hide/toggle and event emission
//!   - [`sidecar`] Agent Backend supervision (start / restart on death / stop)
//!   - [`ipc`]     the frozen Rust mirror of `backend/thera/contracts.py`

pub mod hud;
pub mod ipc;
pub mod sidecar;
pub mod tray;

use tauri::Manager;

/// Build and run the Desktop Shell.
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .invoke_handler(tauri::generate_handler![
            hud::toggle_hud,
            sidecar::sidecar_status,
            sidecar::cancel_goal,
            sidecar::hud_invoke,
            sidecar::hud_interrupt,
            sidecar::memory_episodes,
            sidecar::keys_status,
            sidecar::keys_set,
            sidecar::keys_remove,
            sidecar::keys_probe,
            sidecar::settings_status,
            sidecar::settings_set,
        ])
        .setup(|app| {
            // The HUD starts hidden; the tray is the sole entry point.
            tray::install(app.handle())?;

            // Supervise the Python Agent Backend for the whole app lifetime.
            let sidecar = sidecar::Supervisor::start(app.handle().clone());
            app.manage(sidecar);

            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the HUD must not quit Thera: hide to tray instead.
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == hud::HUD_LABEL {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Thera desktop shell");
}
