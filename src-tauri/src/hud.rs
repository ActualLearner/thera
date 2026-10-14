//! HUD window control and backend → frontend event emission.

use tauri::{AppHandle, Emitter, Manager, Runtime};

use crate::ipc::{HudEvent, HUD_EVENT_CHANNEL};

/// Label of the HUD window, matching `app.windows[].label` in tauri.conf.json.
pub const HUD_LABEL: &str = "hud";

/// Show and focus the HUD, unminimising it if needed.
pub fn show<R: Runtime>(app: &AppHandle<R>) {
    if let Some(win) = app.get_webview_window(HUD_LABEL) {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

/// Hide the HUD window if it exists.
pub fn hide<R: Runtime>(app: &AppHandle<R>) {
    if let Some(win) = app.get_webview_window(HUD_LABEL) {
        let _ = win.hide();
    }
}

/// Show the HUD if hidden, hide it if visible. This is what a tray click does.
pub fn toggle<R: Runtime>(app: &AppHandle<R>) {
    let Some(win) = app.get_webview_window(HUD_LABEL) else {
        return;
    };
    match win.is_visible() {
        Ok(true) => {
            let _ = win.hide();
        }
        // Treat an error as "not visible" so a broken query still opens the HUD
        // rather than leaving the user with a tray icon that does nothing.
        Ok(false) | Err(_) => {
            let _ = win.unminimize();
            let _ = win.show();
            let _ = win.set_focus();
        }
    }
}

/// Push one [`HudEvent`] to the HUD over `HUD_EVENT_CHANNEL`.
///
/// Emission failures are logged, never propagated: a missing webview must not
/// take down the shell or the sidecar supervisor.
pub fn emit<R: Runtime>(app: &AppHandle<R>, event: &HudEvent) {
    if let Err(err) = app.emit(HUD_EVENT_CHANNEL, event) {
        eprintln!("[thera-shell] failed to emit {event:?}: {err}");
    }
}

/// Tauri command: toggle the HUD from the frontend (e.g. a keyboard shortcut).
#[tauri::command]
pub fn toggle_hud<R: Runtime>(app: AppHandle<R>) {
    toggle(&app);
}
