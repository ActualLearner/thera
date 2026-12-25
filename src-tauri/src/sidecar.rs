//! Agent Backend sidecar supervision.
//!
//! Responsibilities (ticket 02):
//!   - start the Python Agent Backend as a bundled sidecar
//!   - restart it if it dies (with backoff, so a broken backend cannot spin)
//!   - stop it cleanly when Thera exits
//!   - forward its stdout frames (JSON HudEvents / queue snapshots / chat
//!     records) to the HUD channels; stderr and non-frame stdout go to the
//!     shell log only
//!
//! The sidecar is declared in `tauri.conf.json` under `bundle.externalBin` as
//! `binaries/thera-backend`. Tauri resolves the platform-specific file
//! (`binaries/thera-backend-<target-triple>`) at bundle time.

use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::Serialize;
use tauri::{AppHandle, Manager};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

use crate::hud;
use crate::ipc::{
    parse_backend_frame, BackendCommand, BackendFrame, HudEvent, HudState, LineFramer, SecretKey,
    CHAT_EVENT_CHANNEL, KEYS_EVENT_CHANNEL, MEMORY_EVENT_CHANNEL, QUEUE_EVENT_CHANNEL,
    SETTINGS_EVENT_CHANNEL,
};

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
                // Anchor uptime at construction so a first-spawn failure can
                // never inherit a huge fake uptime; spawn() re-anchors per
                // attempt.
                started_at_ms: AtomicU64::new(now_ms()),
                last_error: Mutex::new(None),
                intent: Mutex::new(Intent::Run),
                generation: AtomicU64::new(0),
            }),
        };
        sup.inner.clone().spawn();
        sup
    }

    /// Kill the child, mark a fresh spawn epoch, and start a new one
    /// (tray "Restart backend").
    ///
    /// The epoch is bumped BEFORE the kill so the old child's asynchronously
    /// delivered Termination is already stale when it arrives: it becomes
    /// bookkeeping-only and can neither clobber the new child's slot nor
    /// count a spurious crash nor schedule a second respawn.
    pub fn restart(&self, app: &AppHandle) {
        let inner = &self.inner;
        *inner.intent.lock().unwrap() = Intent::Run;
        inner.generation.fetch_add(1, Ordering::SeqCst);
        inner.kill_child();
        inner.consecutive_failures.store(0, Ordering::SeqCst);
        inner.restarts.fetch_add(1, Ordering::SeqCst);
        hud::emit(
            app,
            &HudEvent {
                detail: Some("Restarting Agent Backend…".into()),
                ..HudEvent::state_only(HudState::Listening)
            },
        );
        inner.clone().spawn();
    }

    /// Send a [`BackendCommand`] to the sidecar's stdin (one JSON line).
    ///
    /// Best-effort and failure-blind by design: a missing or dying sidecar
    /// makes the command silently lost, never crashes the shell. The caller
    /// can check [`Supervisor::status`] for health if it cares.
    pub fn send_command(&self, command: &BackendCommand) {
        let mut child = self.inner.child.lock().unwrap();
        match child.as_mut() {
            Some(c) => {
                let mut json = serde_json::to_string(command).unwrap_or_else(|e| {
                    eprintln!("[thera-shell] command serialization failed: {e}");
                    String::new()
                });
                json.push('\n');
                if let Err(err) = c.write(json.as_bytes()) {
                    eprintln!("[thera-shell] backend command {command:?} not delivered: {err}");
                }
            }
            None => {
                eprintln!("[thera-shell] backend command {command:?} ignored: no sidecar running");
            }
        }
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
    /// Epoch of the current spawn attempt; bumped on every spawn/restart.
    /// 0 means nothing has ever been spawned. See [`termination_action`].
    generation: AtomicU64,
}

impl Inner {
    /// Log and route one complete stdout line from the Agent Backend.
    fn handle_backend_line(self: &Arc<Self>, line: &str) {
        let line = line.trim();
        if line.is_empty() {
            return;
        }
        eprintln!("[thera-backend] {line}");
        // The backend speaks JSON lines on stdout: HudEvents (frozen
        // contract), (provisional) queue snapshots, chat/audit records, the
        // ticket-25 memory frame, the ticket-27 keys frame, and the
        // ticket-26 settings frame. Plain log lines go to the shell log only.
        match parse_backend_frame(line) {
            Some(BackendFrame::Event(ev)) => hud::emit(&self.app, &ev),
            Some(BackendFrame::Queue(q)) => hud::emit_on(&self.app, QUEUE_EVENT_CHANNEL, &q),
            Some(BackendFrame::Chat(c)) => hud::emit_on(&self.app, CHAT_EVENT_CHANNEL, &c),
            Some(BackendFrame::Memory(m)) => hud::emit_on(&self.app, MEMORY_EVENT_CHANNEL, &m),
            Some(BackendFrame::Keys(k)) => hud::emit_on(&self.app, KEYS_EVENT_CHANNEL, &k),
            Some(BackendFrame::Settings(s)) => hud::emit_on(&self.app, SETTINGS_EVENT_CHANNEL, &s),
            None => {}
        }
    }

    /// Spawn the sidecar once and wire its event stream into the HUD log.
    ///
    /// Claims a fresh epoch FIRST, so any Termination still in flight from
    /// an older child is stale by construction from this moment on.
    fn spawn(self: Arc<Self>) {
        let epoch = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        // Record the uptime anchor at SPAWN ATTEMPT time — success OR failure
        // (review round 2). If it were only recorded on success, an
        // attempted spawn that failed would inherit a stale anchor (epoch-0
        // sentinel = ~1.8×10¹² "uptime"), the healthy-uptime reset would
        // zero the allowance on every failure, and the supervisor would
        // respawn every INITIAL_BACKOFF forever.
        self.started_at_ms.store(now_ms(), Ordering::SeqCst);
        match self.app.shell().sidecar(SIDECAR_NAME) {
            Ok(cmd) => match cmd.spawn() {
                Ok((mut rx, child)) => {
                    *self.child.lock().unwrap() = Some(child);
                    *self.last_error.lock().unwrap() = None;
                    eprintln!("[thera-shell] Agent Backend sidecar started (epoch {epoch})");

                    let me = Arc::clone(&self);
                    tauri::async_runtime::spawn(async move {
                        // Stdout/stderr chunks are not line-aligned; frame
                        // both streams so JSON frames never split mid-token.
                        let mut stdout = LineFramer::new();
                        let mut stderr = LineFramer::new();
                        loop {
                            match rx.recv().await {
                                Some(CommandEvent::Stdout(bytes)) => {
                                    let chunk = String::from_utf8_lossy(&bytes);
                                    for line in stdout.push(&chunk) {
                                        me.handle_backend_line(&line);
                                    }
                                }
                                Some(CommandEvent::Stderr(bytes)) => {
                                    let chunk = String::from_utf8_lossy(&bytes);
                                    for line in stderr.push(&chunk) {
                                        if !line.is_empty() {
                                            eprintln!("[thera-backend:err] {line}");
                                        }
                                    }
                                }
                                Some(CommandEvent::Error(err)) => {
                                    eprintln!("[thera-shell] sidecar error: {err}");
                                }
                                Some(CommandEvent::Terminated(payload)) => {
                                    me.on_terminated(epoch, payload.code, payload.signal);
                                    break;
                                }
                                None => {
                                    // The event stream closed without a
                                    // Terminated event: treat it as a death
                                    // so supervision still restarts the
                                    // Agent Backend.
                                    eprintln!("[thera-shell] sidecar event stream closed");
                                    me.on_terminated(epoch, None, None);
                                    break;
                                }
                                _ => {}
                            }
                        }
                    });
                }
                Err(err) => self.on_spawn_failed(epoch, &err.to_string()),
            },
            Err(err) => self.on_spawn_failed(epoch, &err.to_string()),
        }
    }

    /// Called when THIS epoch's sidecar event stream ends (the process died)
    /// — or when a stale report arrives from a previous epoch, which is
    /// bookkeeping-only.
    fn on_terminated(self: &Arc<Self>, epoch: u64, code: Option<i32>, signal: Option<i32>) {
        match termination_action(epoch, self.generation.load(Ordering::SeqCst)) {
            TerminationAction::StaleIgnore => {
                eprintln!(
                    "[thera-shell] stale Termination for epoch {epoch} (current {}) — ignored",
                    self.generation.load(Ordering::SeqCst)
                );
                return;
            }
            TerminationAction::HandleDeath => {}
        }

        // Drop the handle so an exit-time kill does not act on a dead pid.
        let _ = self.child.lock().unwrap().take();

        if *self.intent.lock().unwrap() == Intent::Stop {
            eprintln!("[thera-shell] Agent Backend stopped (requested)");
            return;
        }

        Self::after_death(
            Arc::clone(self),
            format!("Agent Backend exited (code {code:?}, signal {signal:?})"),
        );
    }

    /// Shared handling for "the backend is not running": count the failure
    /// through [`death_plan`], surface it on the HUD, and schedule a bounded
    /// respawn if the plan says so. Used by unrequested deaths AND by spawn
    /// failures (a broken sidecar binary retries with backoff, then gives
    /// up instead of spinning). Uptime is anchored at spawn-ATTEMPT time
    /// (see [`Inner::spawn`]), so a sidecar that never started successfully
    /// accumulates failures like any short-lived one — the supervisor
    /// never respawns forever.
    ///
    /// The respawn task re-checks both the intent AND the spawn epoch: if a
    /// `restart()` (or a newer failure handler) superseded this decision
    /// meanwhile, only ONE lifecycle owner may spawn — never two.
    fn after_death(self: Arc<Self>, reason: String) {
        let uptime = now_ms().saturating_sub(self.started_at_ms.load(Ordering::SeqCst));
        let plan = death_plan(
            Duration::from_millis(uptime),
            self.consecutive_failures.load(Ordering::SeqCst),
        );
        let failures = match plan {
            DeathPlan::Restart { failures, .. } => {
                self.consecutive_failures.store(failures, Ordering::SeqCst);
                failures
            }
            DeathPlan::GiveUp => MAX_CONSECUTIVE_FAILURES + 1,
        };
        let detail = format!("{reason} — restart {failures}/{MAX_CONSECUTIVE_FAILURES}");
        eprintln!("[thera-shell] {detail}");
        *self.last_error.lock().unwrap() = Some(detail.clone());

        // Surface the crash to the HUD even when giving up, so the user sees
        // why the shell stopped working rather than silently going dead.
        match plan {
            DeathPlan::Restart { backoff, .. } => {
                hud::emit(
                    &self.app,
                    &HudEvent {
                        detail: Some(detail),
                        ..HudEvent::state_only(HudState::Stopped)
                    },
                );
                let me = Arc::clone(&self);
                let decision_epoch = self.generation.load(Ordering::SeqCst);
                tauri::async_runtime::spawn(async move {
                    sleep(backoff).await;
                    if *me.intent.lock().unwrap() != Intent::Stop
                        && me.generation.load(Ordering::SeqCst) == decision_epoch
                    {
                        me.restarts.fetch_add(1, Ordering::SeqCst);
                        me.clone().spawn();
                    }
                });
            }
            DeathPlan::GiveUp => {
                hud::emit(
                    &self.app,
                    &HudEvent {
                        detail: Some(
                            "Agent Backend keeps crashing — giving up. Check logs.".into(),
                        ),
                        ..HudEvent::state_only(HudState::Stopped)
                    },
                );
            }
        }
    }

    fn on_spawn_failed(self: &Arc<Self>, epoch: u64, err: &str) {
        // Stale spawn-failure report (from a superseded epoch): bookkeeping
        // only, the live lifecycle must not be disturbed.
        if termination_action(epoch, self.generation.load(Ordering::SeqCst))
            == TerminationAction::StaleIgnore
        {
            eprintln!("[thera-shell] stale spawn failure for epoch {epoch} — ignored");
            return;
        }
        Self::after_death(
            Arc::clone(self),
            format!("failed to start Agent Backend sidecar: {err}"),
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

/// What the supervisor should do after the sidecar died unexpectedly.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum DeathPlan {
    /// The consecutive-failure allowance is exhausted; stop respawning.
    GiveUp,
    /// Respawn after `backoff`; `failures` is the post-death consecutive
    /// count (reset to 1 if the previous run was healthy) so the caller
    /// persists exactly what the decision implies.
    Restart { failures: u32, backoff: Duration },
}

/// What to do with one Termination/style report from the sidecar.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum TerminationAction {
    /// The report matches the live spawn: run full death handling.
    HandleDeath,
    /// The report is from an older spawn (e.g. the child a restart() just
    /// killed, whose Termination is still in flight). Bookkeeping only:
    /// never touch the CURRENT child slot, never count a crash failure,
    /// never schedule a respawn — that would duplicate the sidecar.
    StaleIgnore,
}

/// Pure seam classifying one Termination report by spawn epoch.
///
/// Epochs are handed out by [`Inner::spawn`], one per attempt, before the
/// first byte flows. A report is actionable only from the epoch that is
/// still current; anything else is stale by construction.
pub(crate) fn termination_action(reported_epoch: u64, current_epoch: u64) -> TerminationAction {
    if reported_epoch == current_epoch {
        TerminationAction::HandleDeath
    } else {
        TerminationAction::StaleIgnore
    }
}

/// Decide what to do after an unrequested sidecar death.
///
/// Pure and injectable-time-of-death (the caller supplies the observed
/// uptime), so it can be tested headlessly. `consecutive_failures` is the
/// count from *before* this death.
pub(crate) fn death_plan(uptime: Duration, consecutive_failures: u32) -> DeathPlan {
    // A backend that stayed up for HEALTHY_UPTIME starts a fresh failure
    // allowance: slow-but-working backends must not tip over the cap.
    let failures = if uptime >= HEALTHY_UPTIME {
        0
    } else {
        consecutive_failures
    } + 1;
    if failures > MAX_CONSECUTIVE_FAILURES {
        DeathPlan::GiveUp
    } else {
        DeathPlan::Restart {
            failures,
            backoff: backoff_for(failures),
        }
    }
}

/// Whether one typed goal may leave the HUD's input row (ticket 21).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum InvokeDecision {
    /// A live sidecar owns stdin: forward the goal.
    Send,
    /// No [`Supervisor`] is installed: reject; the goal was NOT sent.
    RejectNoSupervisor,
    /// A [`Supervisor`] is installed but its sidecar is not live: reject;
    /// the goal was NOT sent.
    RejectNotRunning,
}

/// Pure seam deciding whether `hud_invoke` may forward one typed goal.
///
/// Inputs: whether a supervisor is installed at all (the shell's readiness
/// to even own a backend) and whether its sidecar is currently running (the
/// stdin pipe the goal must travel through). Decision: send only when both
/// hold; anything less is an honest, distinct rejection at the shell
/// boundary. Why: the invoke is fire-and-forget toward the backend, so a
/// missing or dead stdin pipe must surface as "goal not sent" to the
/// caller — never a silent drop, never an invented frame (A3).
pub(crate) fn invoke_guard(has_supervisor: bool, sidecar_running: bool) -> InvokeDecision {
    if !has_supervisor {
        InvokeDecision::RejectNoSupervisor
    } else if !sidecar_running {
        InvokeDecision::RejectNotRunning
    } else {
        InvokeDecision::Send
    }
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
pub fn sidecar_status(app: AppHandle) -> Option<SidecarStatus> {
    app.try_state::<Supervisor>().map(|s| s.status())
}

/// Tauri command: forward one Deferred Queue cancel from the HUD to the
/// Agent Backend's stdin. Best-effort; see [`Supervisor::send_command`].
#[tauri::command]
pub fn cancel_goal(app: AppHandle, goal_id: String) {
    if let Some(sup) = app.try_state::<Supervisor>() {
        sup.send_command(&BackendCommand::CancelGoal { goal_id });
    } else {
        eprintln!("[thera-shell] cancel_goal ignored: no supervisor running");
    }
}

/// Tauri command: forward one typed goal from the HUD input row (ticket 21)
/// to the Agent Backend's stdin as `{"type":"invoke","goal":"…"}`. Fire-
/// and-forget toward the backend like [`cancel_goal`], but the guard is
/// checked first ([`invoke_guard`], the pure seam under this command): a
/// missing supervisor or a dead sidecar is an *honest error back to the
/// caller* — the goal was NOT sent, and no frame is invented here (A3).
/// The next backend frame remains the source of truth for what actually
/// happened.
#[tauri::command]
pub fn hud_invoke(app: AppHandle, goal: String) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::Invoke { goal });
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: goal not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: goal not sent".into())
        }
    }
}

/// Tauri command: ask the Agent Backend to interrupt the running turn
/// (console Alt+M / Stop). Same guard as [`hud_invoke`]: with no supervisor
/// or a dead sidecar the request is an honest error, never a silent success.
/// The backend's AbortToken owns the actual stop; the next frame is the
/// source of truth for what happened.
#[tauri::command]
pub fn hud_interrupt(app: AppHandle) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::Interrupt);
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: interrupt not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: interrupt not sent".into())
        }
    }
}

/// Tauri command: ask the Agent Backend for the Memory page's read-only
/// episode page (ticket 25). Same guard as [`hud_invoke`]: with no supervisor
/// or a dead sidecar the request is an honest error, never a silent success.
/// The answer arrives as a `memory` frame on the `memory-event` channel; the
/// HUD renders only what the backend actually stored.
#[tauri::command]
pub fn memory_episodes(app: AppHandle, limit: u32) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::Episodes { limit });
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: memory query not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: memory query not sent".into())
        }
    }
}

/// Tauri command: ask the Agent Backend for the Settings page's keys status
/// (ticket 27). Same guard as [`memory_episodes`]: with no supervisor or a
/// dead sidecar the request is an honest error, never a silent success.
/// The answer arrives as a `keys` frame on the `keys-event` channel — key
/// material never does, only the backend's masked rendering.
#[tauri::command]
pub fn keys_status(app: AppHandle) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::KeysStatus);
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: keys command not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: keys command not sent".into())
        }
    }
}

/// Tauri command: store one leg's key (ticket 27). The key is wrapped in a
/// [`SecretKey`] at this boundary so every later log line (`{:?}` on a
/// failed send) redacts it; it is never logged or echoed here. Same guard
/// as [`memory_episodes`]; the answer arrives as a `keys` frame.
#[tauri::command]
pub fn keys_set(app: AppHandle, leg: String, key: String) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::KeysSet {
                    leg,
                    key: SecretKey::new(key),
                });
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: keys command not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: keys command not sent".into())
        }
    }
}

/// Tauri command: remove one leg's stored key (ticket 27), restoring that
/// leg's environment fallback as authoritative. Same guard as
/// [`memory_episodes`]; the refreshed status arrives as a `keys` frame.
#[tauri::command]
pub fn keys_remove(app: AppHandle, leg: String) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::KeysRemove { leg });
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: keys command not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: keys command not sent".into())
        }
    }
}

/// Tauri command: probe one leg's resolved key (ticket 27). The backend
/// runs the real request off the stdin loop and reports the labelled
/// result in a `keys` frame. Same guard as [`memory_episodes`].
#[tauri::command]
pub fn keys_probe(app: AppHandle, leg: String) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::KeysProbe { leg });
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: keys command not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: keys command not sent".into())
        }
    }
}

/// Tauri command: ask the Agent Backend for the Settings page's typed
/// settings (ticket 26). Same guard as [`memory_episodes`]: with no
/// supervisor or a dead sidecar the request is an honest error, never a
/// silent success. The answer arrives as a `settings` frame on the
/// `settings-event` channel with values, the boot snapshot, store status and
/// real paths.
#[tauri::command]
pub fn settings_status(app: AppHandle) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::SettingsStatus);
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: settings command not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: settings command not sent".into())
        }
    }
}

/// Tauri command: write one typed setting (ticket 26). The backend validates
/// the field and value; a refusal keeps its reason in the refreshed frame.
/// Same guard as [`memory_episodes`].
#[tauri::command]
pub fn settings_set(app: AppHandle, field: String, value: serde_json::Value) -> Result<(), String> {
    let sup = app.try_state::<Supervisor>();
    let decision = invoke_guard(
        sup.is_some(),
        sup.as_ref().is_some_and(|s| s.status().running),
    );
    match decision {
        InvokeDecision::Send => {
            sup.expect("Send implies a supervisor")
                .send_command(&BackendCommand::SettingsSet { field, value });
            Ok(())
        }
        InvokeDecision::RejectNoSupervisor => {
            Err("no Agent Backend supervisor: settings command not sent".into())
        }
        InvokeDecision::RejectNotRunning => {
            Err("Agent Backend is not running: settings command not sent".into())
        }
    }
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
    fn a_termination_from_the_live_spawn_is_handled() {
        assert_eq!(termination_action(3, 3), TerminationAction::HandleDeath);
    }

    #[test]
    fn a_stale_termination_is_bookkeeping_only() {
        // Regression (review HIGH): restart() bumps the epoch, then the OLD
        // child's Termination arrives asynchronously. It must be ignored —
        // never take the current child's slot, never count a crash failure,
        // never schedule a second respawn (two sidecar processes).
        assert_eq!(termination_action(2, 3), TerminationAction::StaleIgnore);
        assert_eq!(termination_action(0, 1), TerminationAction::StaleIgnore);
        // Defensive: a report from the future is not actionable either.
        assert_eq!(termination_action(4, 3), TerminationAction::StaleIgnore);
    }

    #[test]
    fn the_invoke_guard_sends_only_with_a_live_sidecar() {
        // Ticket 21: the typed goal may leave the HUD only through a live
        // stdin pipe. Without a supervisor at all the shell cannot even try
        // (RejectNoSupervisor); with one whose sidecar is down the pipe does
        // not exist (RejectNotRunning); only both holding sends.
        assert_eq!(
            invoke_guard(false, true),
            InvokeDecision::RejectNoSupervisor,
            "no supervisor: the goal cannot be sent, whatever the sidecar says"
        );
        assert_eq!(
            invoke_guard(true, false),
            InvokeDecision::RejectNotRunning,
            "supervisor present but the sidecar is dead: no stdin pipe"
        );
        assert_eq!(
            invoke_guard(true, true),
            InvokeDecision::Send,
            "live sidecar: proceed to send"
        );
    }

    #[test]
    fn healthy_uptime_resets_the_failure_count_before_deciding() {
        // Five consecutive crashes put the supervisor one death from giving up;
        // a backend that then stays up long enough gets a fresh allowance and
        // starts over at the initial backoff.
        let plan = death_plan(HEALTHY_UPTIME, MAX_CONSECUTIVE_FAILURES);
        assert_eq!(
            plan,
            DeathPlan::Restart {
                failures: 1,
                backoff: INITIAL_BACKOFF
            }
        );
    }

    #[test]
    fn a_crash_storm_gives_up_once_the_allowance_is_exhausted() {
        // Uptime shorter than HEALTHY_UPTIME: the failures keep counting.
        assert_eq!(
            death_plan(Duration::from_secs(1), MAX_CONSECUTIVE_FAILURES),
            DeathPlan::GiveUp
        );
        // One death below the cap still restarts: backoff 500ms × 2⁴ = 8s.
        assert_eq!(
            death_plan(Duration::from_secs(1), MAX_CONSECUTIVE_FAILURES - 1),
            DeathPlan::Restart {
                failures: MAX_CONSECUTIVE_FAILURES,
                backoff: Duration::from_secs(8)
            }
        );
    }

    #[test]
    fn five_consecutive_instant_spawn_failures_give_up() {
        // Regression (review round 2): started_at_ms is recorded at SPAWN
        // ATTEMPT time, so an attempted spawn that fails has a ~0 uptime and
        // counts toward the allowance. With the old success-only recording,
        // started_at_ms stayed at the epoch-0 sentinel (0 ms before the Unix
        // epoch), uptime came out ~1.8×10¹² ms, the healthy-uptime reset
        // zeroed the allowance on EVERY failure, and the supervisor span
        // forever at the initial 500ms backoff. Chain: failures 1..5 each at
        // ~0 uptime, with NO successful start in between (no reset):
        let mut failures = 0u32;
        let mut prev_backoff = Duration::ZERO;
        let mut plan;
        loop {
            plan = death_plan(Duration::ZERO, failures);
            match plan {
                DeathPlan::Restart {
                    failures: f,
                    backoff,
                } => {
                    failures = f;
                    // Backoff strictly grows attempt over attempt until the
                    // give-up (documented doubling, starting at INITIAL).
                    assert!(backoff > prev_backoff);
                    prev_backoff = backoff;
                }
                DeathPlan::GiveUp => break,
            }
        }
        // The loop gave up at the first attempt past the cap, not never.
        assert_eq!(plan, DeathPlan::GiveUp);
        assert_eq!(failures, MAX_CONSECUTIVE_FAILURES);
        // And once given up, ONE more instant failure still says GiveUp —
        // the decision never regresses from GiveUp back to respawning.
        assert_eq!(
            death_plan(Duration::ZERO, MAX_CONSECUTIVE_FAILURES),
            DeathPlan::GiveUp
        );
    }

    #[test]
    fn a_healthy_run_between_failures_is_the_only_reset() {
        // The allowance resets ONLY after a run that lasted HEALTHY_UPTIME.
        // Two short-lived runs spaced by successful-looking short uptimes do
        // not reset: each counts (1, 2 → on track for GiveUp).
        let first = death_plan(Duration::from_secs(1), 0);
        assert_eq!(
            first,
            DeathPlan::Restart {
                failures: 1,
                backoff: INITIAL_BACKOFF
            }
        );
        let second = death_plan(Duration::from_secs(1), 1);
        assert_eq!(
            second,
            DeathPlan::Restart {
                failures: 2,
                backoff: INITIAL_BACKOFF * 2
            }
        );
        // Health threshold itself is inclusive: exactly HEALTHY_UPTIME buys
        // a fresh allowance.
        assert_eq!(
            death_plan(HEALTHY_UPTIME, MAX_CONSECUTIVE_FAILURES),
            DeathPlan::Restart {
                failures: 1,
                backoff: INITIAL_BACKOFF
            }
        );
    }
}
