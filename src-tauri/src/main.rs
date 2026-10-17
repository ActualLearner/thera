// Prevent a second console window on Windows in release builds. Linux is the
// only supported target for the hackathon, but the attribute is harmless.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    thera_lib::run()
}
