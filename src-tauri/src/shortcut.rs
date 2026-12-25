//! The one global shortcut, as the user chose it in the settings.

use serde_json::Value;
use tauri::plugin::TauriPlugin;
use tauri::{AppHandle, Wry};
use tauri_plugin_global_shortcut::{Builder, GlobalShortcutExt, ShortcutState};

use crate::{backend, update_shell, windows};

pub fn plugin() -> TauriPlugin<Wry> {
    Builder::new()
        .with_handler(|app, _, event| {
            if event.state() == ShortcutState::Pressed {
                windows::summon(app);
            }
        })
        .build()
}

/// Makes `setting` the only shortcut, or explains why it does not work. Does nothing when it
/// is in place already.
pub fn apply(app: &AppHandle, setting: &Value) {
    let Some(name) = setting.as_str() else { return };
    let shortcuts = app.global_shortcut();
    if shortcuts.is_registered(name) {
        return;
    }
    // Fails only when there is none.
    let _ = shortcuts.unregister_all();
    let problem = if name == "none" {
        String::new()
    } else if is_wayland() {
        format!(
            "Wayland keeps shortcuts to itself. In your system settings, add one that runs: {} --listen",
            backend::launcher().display()
        )
    } else if shortcuts.register(name).is_err() {
        format!("Another program already uses {name}.")
    } else {
        String::new()
    };
    update_shell(app, |shell| shell.shortcut_problem = problem);
}

fn is_wayland() -> bool {
    std::env::var_os("WAYLAND_DISPLAY").is_some()
}
