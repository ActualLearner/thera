//! Showing the two windows: the main one, and the chip above everything else.

use gdkx11::X11Window;
use gtk::glib::object::Cast;
use gtk::prelude::{GtkWindowExt, WidgetExt};
use tauri::{AppHandle, Emitter, LogicalSize, Manager, PhysicalPosition, WebviewWindow};

const MAIN: &str = "main";
const CHIP: &str = "chip";
const CHIP_WIDTH: f64 = 500.0;
/// The gap between the chip and the lower edge of the screen.
const CHIP_MARGIN: f64 = 48.0;

/// A window that cannot be shown or moved is worth a line in the terminal, not a crash.
pub fn log_failure(what: &str, result: tauri::Result<()>) {
    if let Err(error) = result {
        eprintln!("thera: could not {what}: {error}");
    }
}

fn window(app: &AppHandle, label: &str) -> WebviewWindow {
    app.get_webview_window(label)
        .expect("both windows live as long as the app")
}

fn has_focus(window: &WebviewWindow) -> bool {
    window.is_visible().unwrap_or(false) && window.is_focused().unwrap_or(false)
}

pub fn open_main(app: &AppHandle) {
    let main = window(app, MAIN);
    let opened = main
        .show()
        .and_then(|()| main.unminimize())
        .and_then(|()| focus(&main));
    log_failure("open the window", opened);
}

/// The user called: the main window answers when it has the focus, else the chip.
pub fn summon(app: &AppHandle) {
    let label = if has_focus(&window(app, MAIN)) {
        MAIN
    } else {
        CHIP
    };
    log_failure("call a window", app.emit_to(label, "summon", ()));
}

#[tauri::command]
pub fn open_window(app: AppHandle) {
    open_main(&app);
}

#[tauri::command]
pub fn hide_chip(app: AppHandle) {
    log_failure("hide the chip", window(&app, CHIP).hide());
}

/// Shows the chip at the height of its content. A polite one stays away while the main window
/// has the focus, and never takes the focus itself.
#[tauri::command]
pub fn show_chip(app: AppHandle, height: f64, polite: bool) {
    let chip = window(&app, CHIP);
    if polite && has_focus(&window(&app, MAIN)) {
        return;
    }
    let was_shown = chip.is_visible().unwrap_or(false);
    let shown = chip
        .gtk_window()
        .map(|window| window.set_focus_on_map(!polite))
        .and_then(|()| place(&chip, height))
        .and_then(|()| chip.show());
    log_failure("show the chip", shown);
    if !polite && !was_shown {
        log_failure("focus the chip", focus(&chip));
    }
}

/// Gives a window the focus. Window managers refuse a request without a time, as one that may
/// be stale, and Tauri sends none. The user has just called, so the time is now.
fn focus(window: &WebviewWindow) -> tauri::Result<()> {
    let target = window.clone();
    window.run_on_main_thread(move || {
        // Showing and moving are queued. Idle work comes after them.
        gtk::glib::idle_add_local_once(move || {
            let Ok(window) = target.gtk_window() else {
                return;
            };
            let now = window
                .window()
                .and_then(|surface| surface.downcast::<X11Window>().ok())
                .map_or(gtk::gdk::ffi::GDK_CURRENT_TIME as u32, |surface| {
                    gdkx11::x11_get_server_time(&surface)
                });
            window.present_with_time(now);
        });
    })
}

/// Puts the chip at the lower edge of the screen the pointer is on.
fn place(chip: &WebviewWindow, height: f64) -> tauri::Result<()> {
    chip.set_size(LogicalSize::new(CHIP_WIDTH, height))?;
    let pointer = chip.cursor_position()?;
    let monitor = chip
        .monitor_from_point(pointer.x, pointer.y)?
        .or(chip.primary_monitor()?);
    let Some(monitor) = monitor else {
        return Ok(());
    };
    let area = monitor.work_area();
    let (x, y) = lower_middle(
        (area.position.x, area.position.y),
        (area.size.width, area.size.height),
        height,
        monitor.scale_factor(),
    );
    chip.set_position(PhysicalPosition::new(x, y))
}

/// Where the chip's top left corner goes, in physical pixels.
#[allow(clippy::cast_possible_truncation)] // screens are smaller than that
fn lower_middle(corner: (i32, i32), size: (u32, u32), height: f64, scale: f64) -> (i32, i32) {
    let x = f64::from(corner.0) + (f64::from(size.0) - CHIP_WIDTH * scale) / 2.0;
    let y = f64::from(corner.1) + f64::from(size.1) - (height + CHIP_MARGIN) * scale;
    (x.round() as i32, y.round() as i32)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_chip_sits_in_the_lower_middle_of_its_screen() {
        assert_eq!(lower_middle((0, 0), (1920, 1040), 60.0, 1.0), (710, 932));
        // The screen to the right of it, at twice the density.
        assert_eq!(
            lower_middle((1920, 0), (3840, 2160), 60.0, 2.0),
            (3340, 1944)
        );
    }
}
