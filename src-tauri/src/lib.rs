//! Thera Desktop Shell — library entry point.
//!
//! Owns the tray icon, the HUD window, and the Agent Backend sidecar lifecycle.
//! See `docs/ARCHITECTURE.md` and CONTEXT.md ("Desktop Shell").
//!
//! Module map:
//!   - [`tray`]      tray icon + context menu (open HUD / quit)
//!   - [`hud`]       HUD window show/hide/toggle and event emission
//!   - [`chip`]      the ambient chip window and its global summon accelerator
//!   - [`sidecar`]   Agent Backend supervision (start / restart on death / stop)
//!   - [`first_run`] the first-run marker the HUD routes on (ticket 28)
//!   - [`ipc`]       the frozen Rust mirror of `backend/thera/contracts.py`

pub mod chip;
pub mod first_run;
pub mod hud;
pub mod ipc;
pub mod sidecar;
pub mod tray;

use tauri::Manager;
use tauri_plugin_global_shortcut::{Builder as GlobalShortcutBuilder, ShortcutState};

/// Build and run the Desktop Shell.
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(
            GlobalShortcutBuilder::new()
                .with_handler(|app, _shortcut, event| {
                    // One press, one toggle. The release event must not hide
                    // the chip the press just showed.
                    if event.state == ShortcutState::Pressed {
                        chip::toggle(app);
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![
            chip::chip_status,
            chip::chip_set_composer,
            chip::hud_to_chip,
            chip::show_console,
            first_run::first_run_status,
            first_run::first_run_complete,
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

            // Place the chip bottom-centre and claim the global accelerator.
            // A refused accelerator is stored as data for `chip_status`, not
            // swallowed; the page names the platform's reason.
            chip::install(app.handle());

            // Supervise the Python Agent Backend for the whole app lifetime.
            let sidecar = sidecar::Supervisor::start(app.handle().clone());
            app.manage(sidecar);

            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the HUD or the chip must not quit Thera: hide instead.
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == hud::HUD_LABEL || window.label() == chip::CHIP_LABEL {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Thera desktop shell");
}
