//! The ambient chip window: a frameless, transparent, always-on-top pill.
//!
//! The chip is a second view of the same `hud-event` stream the console
//! consumes. It owns no state of its own in Rust; this module only places,
//! resizes and toggles the window, and records whether the global summon
//! accelerator could actually be registered. A refusal is reported to the page
//! (and then shown to the user) instead of being swallowed.

use serde::Serialize;
use tauri::{AppHandle, LogicalSize, Manager, PhysicalPosition, PhysicalSize, Position};
use tauri_plugin_global_shortcut::GlobalShortcutExt;

use crate::{first_run, hud};

/// Label of the chip window, matching `app.windows[].label` in tauri.conf.json.
pub const CHIP_LABEL: &str = "chip";

/// The one accelerator the chip advertises. `Ctrl+Space` is what the approved
/// design shows and what the tray menu names.
pub const ACCELERATOR: &str = "Ctrl+Space";

/// Logical window sizes. The closed window is just the pill plus breathing
/// room; the open window fits the quick composer above it.
pub const WIDTH: u32 = 380;
pub const HEIGHT_CLOSED: u32 = 84;
pub const HEIGHT_OPEN: u32 = 210;

/// Gap between the window's bottom edge and the monitor's bottom edge.
pub const BOTTOM_MARGIN: u32 = 22;

/// Whether the global accelerator is live. Serialised to the chip page.
#[derive(Debug, Clone, Serialize)]
pub struct ChipStatus {
    pub registered: bool,
    pub accelerator: String,
    /// The platform's refusal, verbatim. `None` when registered.
    pub reason: Option<String>,
}

/// Managed state written once at setup.
pub struct ShortcutStatus {
    pub registered: bool,
    pub reason: Option<String>,
}

impl ShortcutStatus {
    pub fn to_status(&self) -> ChipStatus {
        ChipStatus {
            registered: self.registered,
            accelerator: ACCELERATOR.to_string(),
            reason: self.reason.clone(),
        }
    }
}

/// Bottom-centre physical position for a window of `height` logical pixels.
///
/// Pure so the arithmetic is testable without a monitor. `scale` converts the
/// logical window size to physical pixels (the monitor bounds are physical).
pub fn bottom_center(
    monitor: PhysicalPosition<i32>,
    monitor_size: PhysicalSize<u32>,
    scale: f64,
    height: u32,
) -> PhysicalPosition<i32> {
    let width_px = (WIDTH as f64 * scale).round() as i32;
    let height_px = (height as f64 * scale).round() as i32;
    let margin_px = (BOTTOM_MARGIN as f64 * scale).round() as i32;
    let x = monitor.x + (monitor_size.width as i32 - width_px) / 2;
    let y = monitor.y + monitor_size.height as i32 - height_px - margin_px;
    PhysicalPosition::new(x, y)
}

fn place(window: &tauri::WebviewWindow, height: u32) -> Result<(), String> {
    let monitor = window
        .current_monitor()
        .map_err(|err| format!("could not read the current monitor: {err}"))?
        .or_else(|| window.primary_monitor().ok().flatten())
        .ok_or_else(|| "no monitor is available".to_string())?;
    let scale = monitor.scale_factor();
    let position = bottom_center(*monitor.position(), *monitor.size(), scale, height);
    window
        .set_size(LogicalSize::new(WIDTH, height))
        .map_err(|err| format!("could not resize the chip: {err}"))?;
    window
        .set_position(Position::Physical(position))
        .map_err(|err| format!("could not position the chip: {err}"))?;
    Ok(())
}

/// Place and show the chip, then try to register the global accelerator.
///
/// Registration failure is data, not a crash: it is stored for `chip_status`
/// and the page renders the reason. The chip still works by click and tray.
pub fn install(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(CHIP_LABEL) {
        let _ = window.set_always_on_top(true);
        if let Err(err) = place(&window, HEIGHT_CLOSED) {
            eprintln!("[thera-shell] chip placement failed: {err}");
        }
        // Setup owns the first launch: an ambient surface that can send goals
        // before the first-run choices would let setup be skipped entirely.
        if first_run::is_complete() {
            let _ = window.show();
        } else {
            let _ = window.hide();
        }
    }

    let status = match app.global_shortcut().register(ACCELERATOR) {
        Ok(()) => ShortcutStatus {
            registered: true,
            reason: None,
        },
        Err(err) => {
            eprintln!("[thera-shell] could not register {ACCELERATOR}: {err}");
            ShortcutStatus {
                registered: false,
                reason: Some(err.to_string()),
            }
        }
    };
    app.manage(status);
}

/// Show and focus the chip (the console's `Esc` target).
pub fn show(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(CHIP_LABEL) {
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// Hide the chip. The next frame still reaches it; visibility is presentation,
/// not state.
pub fn hide(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(CHIP_LABEL) {
        let _ = window.hide();
    }
}

/// Show the chip if hidden, hide it if visible. This is the global shortcut.
pub fn toggle(app: &AppHandle) {
    // Before setup completes the accelerator opens the console (which routes
    // to first-run) instead of a chip that could start a goal behind setup.
    if !first_run::is_complete() {
        hud::show(app);
        return;
    }
    let Some(window) = app.get_webview_window(CHIP_LABEL) else {
        return;
    };
    match window.is_visible() {
        Ok(true) => {
            let _ = window.hide();
        }
        Ok(false) | Err(_) => {
            let _ = window.show();
            let _ = window.set_focus();
        }
    }
}

/// Hide the HUD and bring the chip forward (console `Esc`).
pub fn from_hud(app: &AppHandle) {
    hud::hide(app);
    show(app);
}

/// Tauri command: the chip page asks whether the accelerator really exists.
#[tauri::command]
pub fn chip_status(app: AppHandle) -> ChipStatus {
    app.try_state::<ShortcutStatus>()
        .map(|state| state.to_status())
        .unwrap_or(ChipStatus {
            registered: false,
            accelerator: ACCELERATOR.to_string(),
            reason: Some("the shortcut state was not installed".to_string()),
        })
}

/// Tauri command: grow/shrink the window around the quick composer.
#[tauri::command]
pub fn chip_set_composer(app: AppHandle, open: bool) -> Result<(), String> {
    let window = app
        .get_webview_window(CHIP_LABEL)
        .ok_or_else(|| "the chip window is not open".to_string())?;
    place(&window, if open { HEIGHT_OPEN } else { HEIGHT_CLOSED })
}

/// Tauri command: console `Esc` collapses to the chip.
#[tauri::command]
pub fn hud_to_chip(app: AppHandle) {
    from_hud(&app);
}

/// Tauri command: the chip's real "open the console" action.
#[tauri::command]
pub fn show_console(app: AppHandle) {
    hud::show(&app);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn centres_and_lifts_a_closed_chip_off_the_bottom() {
        let position = bottom_center(
            PhysicalPosition::new(0, 0),
            PhysicalSize::new(1920, 1080),
            1.0,
            HEIGHT_CLOSED,
        );
        assert_eq!(position.x, (1920 - WIDTH as i32) / 2);
        assert_eq!(
            position.y,
            1080 - HEIGHT_CLOSED as i32 - BOTTOM_MARGIN as i32
        );
    }

    #[test]
    fn scales_the_window_and_margin_together() {
        let position = bottom_center(
            PhysicalPosition::new(100, 50),
            PhysicalSize::new(2560, 1440),
            2.0,
            HEIGHT_OPEN,
        );
        assert_eq!(position.x, 100 + (2560 - (WIDTH as i32 * 2)) / 2);
        assert_eq!(
            position.y,
            50 + 1440 - HEIGHT_OPEN as i32 * 2 - BOTTOM_MARGIN as i32 * 2
        );
    }

    #[test]
    fn keeps_the_bottom_margin_on_a_negative_origin_monitor() {
        let position = bottom_center(
            PhysicalPosition::new(-1920, -200),
            PhysicalSize::new(1920, 1080),
            1.0,
            HEIGHT_CLOSED,
        );
        assert_eq!(position.x, -1920 + (1920 - WIDTH as i32) / 2);
        assert_eq!(
            position.y,
            -200 + 1080 - HEIGHT_CLOSED as i32 - BOTTOM_MARGIN as i32
        );
    }
}
