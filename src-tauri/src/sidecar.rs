//! Agent Backend sidecar supervision.
//!
//! Responsibilities (ticket 02):
//!   - start the Python Agent Backend as a bundled sidecar
//!   - restart it if it dies (with backoff, so a broken backend cannot spin)
//!   - stop it cleanly when Thera exits
//!   - forward its stdout/stderr onto the HUD log
//!
//! The sidecar is declared in `tauri.conf.json` under `bundle.externalBin` as
//! `binaries/thera-backend`. Tauri resolves the platform-specific file
//! (`binaries/thera-backend-<target-triple>`) at bundle time.

use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::Serialize;
use tauri::{AppHandle, Manager, Runtime};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

use crate::hud;
use crate::ipc::{HudEvent, HudState};

/// Sidecar program name, without the target-triple suffix.
pub const SIDECAR_NAME: &str = "thera-backend";

/// Delay before the first restart attempt; doubles up to [`MAX_BACKOFF`].
const INITIAL_BACKOFF: Duration = Duration::from_millis(500);
const MAX_BACKOFF: Duration = Duration::from_secs(30);
/// Backoff resets once the backend has stayed up this long.
const HEALTHY_UPTIME: Duration = Duration::from_secs(10);
/// Give up after this many consecutive crashes: a permanently broken backend
/// should be visible to the user, not an infinite respawn loop.
const MAX_CONSECUTIVE_FAILURES: u32 = 5;

/// Whether the user asked for the backend to stop, as opposed to it dying.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Intent {
    Run,
    Stop,
}

#[derive(Debug, Clone, Serialize)]
pub struct SidecarStatus {
    pub running: bool,
    pub pid: Option<u32>,
    pub restarts: u32,
    pub last_error: Option<String>,
}

/// Tauri managed state handle. Cheap to clone; all real state lives in [`Inner`].
#[derive(Clone)]
pub struct Supervisor {
    inner: Arc<Inner>,
}

impl Supervisor {
    /// Start supervision. Spawns the sidecar and installs the event wiring.
    pub fn start(app: AppHandle) -> Self {
        let sup = Self {
            inner: Arc::new(Inner {
                app,
                child: Mutex::new(None),
                restarts: AtomicU32::new(0),
                consecutive_failures: AtomicU32::new(0),
                started_at_ms: AtomicU64::new(0),
                last_error: Mutex::new(None),
                intent: Mutex::new(Intent::Run),
            }),
        };
        sup.inner.clone().spawn();
        sup
    }

    /// Kill the current child and start a fresh one (tray "Restart backend").
    pub fn restart(&self, app: &AppHandle) {
        self.inner.kill_child();
        *self.inner.intent.lock().unwrap() = Intent::Run;
        self.inner.consecutive_failures.store(0, Ordering::SeqCst);
        self.inner.restarts.fetch_add(1, Ordering::SeqCst);
        hud::emit(
            app,
            &HudEvent {
                detail: Some("Restarting Agent Backend…".into()),
                ..HudEvent::state_only(HudState::Listening)
            },
        );
        self.inner.clone().spawn();
    }

    /// Stop supervision permanently and kill the child. Used on Quit.
    pub fn stop(&self) {
        *self.inner.intent.lock().unwrap() = Intent::Stop;
        self.inner.kill_child();
    }

    /// Current status, for the `sidecar_status` command.
    pub fn status(&self) -> SidecarStatus {
        let child = self.inner.child.lock().unwrap();
        SidecarStatus {
            running: child.is_some(),
            pid: child.as_ref().map(CommandChild::pid),
            restarts: self.inner.restarts.load(Ordering::SeqCst),
            last_error: self.inner.last_error.lock().unwrap().clone(),
        }
    }
}

impl Drop for Supervisor {
    fn drop(&mut self) {
        // Never leave an orphaned Agent Backend behind.
        self.stop();
    }
}

struct Inner {
    app: AppHandle,
    child: Mutex<Option<CommandChild>>,
    restarts: AtomicU32,
    consecutive_failures: AtomicU32,
    started_at_ms: AtomicU64,
    last_error: Mutex<Option<String>>,
    intent: Mutex<Intent>,
}

impl Inner {
    /// Spawn the sidecar once and wire its event stream into the HUD log.
    fn spawn(self: Arc<Self>) {
        match self.app.shell().sidecar(SIDECAR_NAME) {
            Ok(cmd) => match cmd.spawn() {
                Ok((mut rx, child)) => {
                    self.started_at_ms.store(now_ms(), Ordering::SeqCst);
                    *self.child.lock().unwrap() = Some(child);
                    *self.last_error.lock().unwrap() = None;
                    eprintln!("[thera-shell] Agent Backend sidecar started");

                    let me = Arc::clone(&self);
                    tauri::async_runtime::spawn(async move {
                        while let Some(event) = rx.recv().await {
                            match event {
                                CommandEvent::Stdout(bytes) => {
                                    let line = String::from_utf8_lossy(&bytes);
                                    for line in line.lines() {
                                        let line = line.trim();
                                        if line.is_empty() {
                                            continue;
                                        }
                                        eprintln!("[thera-backend] {line}");
                                        // The backend speaks JSON HudEvents on
                                        // stdout; forward any it emits. Plain
                                        // log lines are ignored here.
                                        if let Some(ev) = parse_hud_event(line) {
                                            hud::emit(&me.app, &ev);
                                        }
                                    }
                                }
                                CommandEvent::Stderr(bytes) => {
                                    let line = String::from_utf8_lossy(&bytes);
                                    for line in line.lines() {
                                        let line = line.trim();
                                        if !line.is_empty() {
                                            eprintln!("[thera-backend:err] {line}");
                                        }
                                    }
                                }
                                CommandEvent::Error(err) => {
                                    eprintln!("[thera-shell] sidecar error: {err}");
                                }
                                CommandEvent::Terminated(payload) => {
                                    me.on_terminated(payload.code, payload.signal);
                                    break;
                                }
                                _ => {}
                            }
                        }
                    });
                }
                Err(err) => self.on_spawn_failed(&err.to_string()),
            },
            Err(err) => self.on_spawn_failed(&err.to_string()),
        }
    }

    /// Called when the sidecar's event stream ends (the process died).
    fn on_terminated(self: &Arc<Self>, code: Option<i32>, signal: Option<i32>) {
        // Drop the handle so an exit-time kill does not act on a dead pid.
        let _ = self.child.lock().unwrap().take();

        if *self.intent.lock().unwrap() == Intent::Stop {
            eprintln!("[thera-shell] Agent Backend stopped (requested)");
            return;
        }

        let uptime = now_ms().saturating_sub(self.started_at_ms.load(Ordering::SeqCst));
        if uptime >= HEALTHY_UPTIME.as_millis() as u64 {
            self.consecutive_failures.store(0, Ordering::SeqCst);
        }
        let failures = self.consecutive_failures.fetch_add(1, Ordering::SeqCst) + 1;
        let detail = format!(
            "Agent Backend exited (code {code:?}, signal {signal:?}) — restart {failures}/{MAX_CONSECUTIVE_FAILURES}"
        );
        eprintln!("[thera-shell] {detail}");
        *self.last_error.lock().unwrap() = Some(detail.clone());

        if failures > MAX_CONSECUTIVE_FAILURES {
            hud::emit(
                &self.app,
                &HudEvent {
                    detail: Some("Agent Backend keeps crashing — giving up. Check logs.".into()),
                    ..HudEvent::state_only(HudState::Stopped)
                },
            );
            return;
        }

        // Surface the crash to the HUD, then respawn after a backoff.
        hud::emit(
            &self.app,
            &HudEvent {
                detail: Some(detail),
                ..HudEvent::state_only(HudState::Stopped)
            },
        );

        let backoff = backoff_for(failures);
        let me = Arc::clone(self);
        tauri::async_runtime::spawn(async move {
            sleep(backoff).await;
            if *me.intent.lock().unwrap() != Intent::Stop {
                me.restarts.fetch_add(1, Ordering::SeqCst);
                me.clone().spawn();
            }
        });
    }

    fn on_spawn_failed(self: &Arc<Self>, err: &str) {
        let msg = format!("failed to start Agent Backend sidecar: {err}");
        eprintln!("[thera-shell] {msg}");
        *self.last_error.lock().unwrap() = Some(msg.clone());
        hud::emit(
            &self.app,
            &HudEvent {
                detail: Some(msg),
                ..HudEvent::state_only(HudState::Stopped)
            },
        );
    }

    fn kill_child(&self) {
        if let Some(child) = self.child.lock().unwrap().take() {
            if let Err(err) = child.kill() {
                eprintln!("[thera-shell] failed to kill sidecar: {err}");
            }
        }
    }
}

/// Exponential backoff capped at [`MAX_BACKOFF`].
fn backoff_for(failures: u32) -> Duration {
    let shifted = INITIAL_BACKOFF.saturating_mul(1u32 << failures.saturating_sub(1).min(6));
    shifted.min(MAX_BACKOFF)
}

/// Best-effort parse of one backend stdout line into a [`HudEvent`].
/// Lines that are not JSON, or not a valid event, are ignored.
fn parse_hud_event(line: &str) -> Option<HudEvent> {
    if !line.starts_with('{') {
        return None;
    }
    serde_json::from_str::<HudEvent>(line).ok()
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

/// Async sleep on the Tauri runtime. The restart path is cold, so parking a
/// blocking thread is an acceptable, dependency-free sleep.
async fn sleep(d: Duration) {
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(d)).await;
}

/// Tauri command: report sidecar health to the HUD.
#[tauri::command]
pub fn sidecar_status<R: Runtime>(app: AppHandle<R>) -> Option<SidecarStatus> {
    app.try_state::<Supervisor>().map(|s| s.status())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backoff_grows_then_caps() {
        assert_eq!(backoff_for(1), INITIAL_BACKOFF);
        assert_eq!(backoff_for(2), INITIAL_BACKOFF * 2);
        assert_eq!(backoff_for(3), INITIAL_BACKOFF * 4);
        assert!(backoff_for(50) <= MAX_BACKOFF);
    }

    #[test]
    fn parse_hud_event_accepts_contract_json_and_rejects_noise() {
        let ev =
            parse_hud_event("{\"state\":\"executing\",\"step_index\":1,\"step_total\":3}").unwrap();
        assert_eq!(ev.state, HudState::Executing);
        assert_eq!(ev.step_index, Some(1));
        assert!(parse_hud_event("plain log line").is_none());
        assert!(parse_hud_event("{\"not\":\"an event\"}").is_none());
    }

    #[test]
    fn parse_hud_event_reads_trying_again() {
        let ev = parse_hud_event("{\"state\":\"trying_again\",\"detail\":\"replanning\"}").unwrap();
        assert_eq!(ev.state, HudState::TryingAgain);
        assert_eq!(ev.detail.as_deref(), Some("replanning"));
    }
}
