//! The shell: two windows, a tray icon, a shortcut, and the backend process they talk to.
//!
//! It decides nothing. Commands and events pass through it as they are; only `status` events
//! are read on the way, for the shortcut the user chose.

mod backend;
mod shortcut;
mod tray;
mod windows;

use std::sync::Mutex;

use serde::Serialize;
use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager, RunEvent, State, WindowEvent};

use backend::{Backend, Life};

/// What the windows should know about the shell. The same shape as `ShellState` in `bridge.ts`.
#[derive(Clone, Serialize)]
#[serde(tag = "type", rename = "shell")]
struct ShellState {
    backend: Life,
    shortcut_problem: String,
}

struct Shell(Mutex<ShellState>);

impl Shell {
    fn get(&self) -> ShellState {
        self.0
            .lock()
            .expect("no panic while the lock is held")
            .clone()
    }
}

/// Changes the state and tells the windows.
fn update_shell(app: &AppHandle, change: impl FnOnce(&mut ShellState)) {
    let shell = app.state::<Shell>();
    change(&mut shell.0.lock().expect("no panic while the lock is held"));
    emit(app, "shell", shell.get());
}

fn emit(app: &AppHandle, name: &str, payload: impl Serialize + Clone) {
    if let Err(error) = app.emit(name, payload) {
        eprintln!("thera: could not send a {name} event: {error}");
    }
}

#[tauri::command]
fn send(backend: State<Backend>, command: Value) {
    backend.send(&command);
}

#[tauri::command]
fn shell_state(shell: State<Shell>) -> ShellState {
    shell.get()
}

#[tauri::command]
fn quit(app: AppHandle) {
    app.exit(0);
}

fn main() {
    let app = tauri::Builder::default()
        // First, so that a second start ends before it does anything else.
        .plugin(tauri_plugin_single_instance::init(|app, arguments, _| {
            if arguments.iter().any(|argument| argument == "--listen") {
                windows::summon(app);
            } else {
                windows::open_main(app);
            }
        }))
        .plugin(shortcut::plugin())
        .manage(Shell(Mutex::new(ShellState {
            backend: Life::Starting,
            shortcut_problem: String::new(),
        })))
        .invoke_handler(tauri::generate_handler![
            send,
            shell_state,
            quit,
            windows::show_chip,
            windows::hide_chip,
            windows::open_window,
        ])
        .on_window_event(|window, event| {
            // Closing the window leaves Thera in the tray, ready for the shortcut.
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                windows::log_failure("hide a window", window.hide());
            }
        })
        .setup(|app| {
            let handle = app.handle();
            tray::create(handle)?;
            app.manage(start_backend(handle));
            if !std::env::args().any(|argument| argument == "--hidden") {
                windows::open_main(handle);
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("a display to show the window on");

    app.run(|app, event| {
        if let RunEvent::Exit = event {
            app.state::<Backend>().stop();
        }
    });
}

fn start_backend(app: &AppHandle) -> Backend {
    let program = backend::program(app);
    let events = app.clone();
    let life = app.clone();
    Backend::start(
        program,
        move |event| {
            if event["type"] == "status" {
                shortcut::apply(&events, &event["settings"]["shortcut"]);
            }
            emit(&events, "backend", event);
        },
        move |state| update_shell(&life, |shell| shell.backend = state),
    )
}
