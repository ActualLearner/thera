//! System tray icon and context menu.
//!
//! The tray is the only entry point to Thera: the HUD window starts hidden and
//! closing it hides rather than quits. Left-clicking the tray toggles the HUD;
//! the menu offers the same plus Quit.

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

use crate::{hud, sidecar};

pub const TRAY_ID: &str = "main";
const MENU_OPEN_HUD: &str = "open-hud";
const MENU_RESTART_BACKEND: &str = "restart-backend";
const MENU_QUIT: &str = "quit";

/// Install the tray icon. Called once from `Builder::setup`.
pub fn install(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, MENU_OPEN_HUD, "Open HUD", true, None::<&str>)?;
    let restart = MenuItem::with_id(
        app,
        MENU_RESTART_BACKEND,
        "Restart backend",
        true,
        None::<&str>,
    )?;
    let quit = MenuItem::with_id(app, MENU_QUIT, "Quit Thera", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &restart, &quit])?;

    let mut builder = TrayIconBuilder::with_id(TRAY_ID)
        .menu(&menu)
        .tooltip("Thera — ambient voice companion")
        // Left click is ours (toggle HUD); the menu is on right click only.
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            MENU_OPEN_HUD => hud::show(app),
            MENU_RESTART_BACKEND => {
                if let Some(sup) = app.try_state::<sidecar::Supervisor>() {
                    sup.restart(app);
                }
                hud::show(app);
            }
            MENU_QUIT => {
                // The Supervisor's Drop stops the child on the way out; this is
                // the explicit, orderly path.
                if let Some(sup) = app.try_state::<sidecar::Supervisor>() {
                    sup.stop();
                }
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                hud::toggle(tray.app_handle());
            }
        });

    // Use the bundled app icon; fall back silently if none is embedded so a
    // missing icon does not break startup.
    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }

    builder.build(app)?;
    Ok(())
}
