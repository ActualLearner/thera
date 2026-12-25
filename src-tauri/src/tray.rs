//! The tray icon. A click opens the window where the desktop supports clicks on it; the menu
//! works everywhere.

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::AppHandle;

use crate::windows;

pub fn create(app: &AppHandle) -> tauri::Result<()> {
    let item = |id, label| MenuItem::with_id(app, id, label, true, None::<&str>);
    let menu = Menu::with_items(
        app,
        &[
            &item("open", "Open Thera")?,
            &item("summon", "New goal")?,
            &item("quit", "Quit")?,
        ],
    )?;
    TrayIconBuilder::with_id("thera")
        .icon(tauri::include_image!("icons/tray.png"))
        .tooltip("Thera")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => windows::open_main(app),
            "summon" => windows::summon(app),
            _ => app.exit(0),
        })
        .build(app)?;
    Ok(())
}
