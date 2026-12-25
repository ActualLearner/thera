//! Runs the backend process: a line of JSON in for every command, a line out for every event.
//!
//! The backend ends when its stdin closes, so it never outlives the shell, not even after a
//! crash. If it ends on its own it is started again, up to a point.

use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;
use tauri::{AppHandle, Manager};

/// How often it may end in a row before it counts as broken.
const MOST_FAILURES: u32 = 4;
/// A run this long was a good one, whatever ended it.
const GOOD_RUN: Duration = Duration::from_secs(30);
const FIRST_WAIT: Duration = Duration::from_millis(250);
/// How long it gets to finish by itself when Thera quits.
const LAST_WORDS: Duration = Duration::from_secs(2);

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Life {
    Starting,
    Running,
    Failed,
}

/// The process as it is now.
#[derive(Default)]
struct Running {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    is_stopping: bool,
}

#[derive(Clone, Default)]
pub struct Backend(Arc<Mutex<Running>>);

impl Backend {
    /// Starts the program and keeps it going on a thread of its own. `on_event` gets every
    /// event, `on_life` every change in how the process is doing.
    pub fn start(
        program: impl Fn() -> Command + Send + 'static,
        on_event: impl Fn(Value) + Send + 'static,
        on_life: impl Fn(Life) + Send + 'static,
    ) -> Self {
        let backend = Self::default();
        let keeper = backend.clone();
        thread::spawn(move || keeper.keep_running(program, on_event, on_life));
        backend
    }

    /// Passes a command on. While the backend is down there is nobody to take it, which the
    /// windows know and show.
    pub fn send(&self, command: &Value) {
        if let Some(stdin) = &mut self.lock().stdin {
            if let Err(error) = writeln!(stdin, "{command}") {
                eprintln!("thera: the backend did not take a command: {error}");
            }
        }
    }

    /// Ends the backend for good.
    pub fn stop(&self) {
        let child = {
            let mut running = self.lock();
            running.is_stopping = true;
            running.stdin = None; // its sign to finish
            running.child.take()
        };
        let Some(mut child) = child else { return };
        let deadline = Instant::now() + LAST_WORDS;
        while Instant::now() < deadline {
            if !matches!(child.try_wait(), Ok(None)) {
                return;
            }
            thread::sleep(Duration::from_millis(20));
        }
        // Either call fails only for a process that is gone already.
        let _ = child.kill();
        let _ = child.wait();
    }

    fn keep_running(
        &self,
        program: impl Fn() -> Command,
        on_event: impl Fn(Value),
        on_life: impl Fn(Life),
    ) {
        let mut failures = 0;
        loop {
            let started = Instant::now();
            self.run_once(program(), &on_event, || on_life(Life::Running));
            if self.lock().is_stopping {
                return;
            }
            failures = if started.elapsed() > GOOD_RUN {
                1
            } else {
                failures + 1
            };
            if failures == MOST_FAILURES {
                on_life(Life::Failed);
                return;
            }
            on_life(Life::Starting);
            thread::sleep(FIRST_WAIT * 2_u32.pow(failures));
        }
    }

    /// Runs the program once and returns when it has ended.
    fn run_once(&self, mut command: Command, on_event: impl Fn(Value), on_start: impl Fn()) {
        command.stdin(Stdio::piped()).stdout(Stdio::piped());
        let stdout = {
            let mut running = self.lock();
            if running.is_stopping {
                return;
            }
            let mut child = match command.spawn() {
                Ok(child) => child,
                Err(error) => {
                    eprintln!("thera: the backend did not start: {error}");
                    return;
                }
            };
            running.stdin = child.stdin.take();
            let stdout = child.stdout.take();
            running.child = Some(child);
            stdout
        };
        on_start();
        for line in BufReader::new(stdout.expect("stdout is piped")).lines() {
            let Ok(line) = line else { break };
            match serde_json::from_str(&line) {
                Ok(event) => on_event(event),
                Err(_) => eprintln!("thera: the backend sent a line that is not an event"),
            }
        }
        let ended = {
            let mut running = self.lock();
            running.stdin = None;
            running.child.take()
        };
        if let Some(mut child) = ended {
            // It closed its output, so it is about to end or already has.
            let _ = child.wait();
        }
    }

    fn lock(&self) -> MutexGuard<'_, Running> {
        self.0.lock().expect("no panic while the lock is held")
    }
}

/// The backend's command line: the packaged program, or the checkout's own Python in a
/// development build.
pub fn program(app: &AppHandle) -> impl Fn() -> Command + Send + 'static {
    let packaged = app
        .path()
        .resource_dir()
        .unwrap_or_default()
        .join("backend/thera-backend");
    let launcher = launcher();
    move || {
        let mut command = if cfg!(debug_assertions) {
            let checkout = Path::new(env!("CARGO_MANIFEST_DIR")).join("../backend");
            let mut python = Command::new(checkout.join(".venv/bin/python"));
            python.args(["-m", "thera"]).current_dir(checkout);
            python
        } else {
            let mut packaged = Command::new(&packaged);
            packaged.env("THERA_LAUNCHER", &launcher);
            packaged
        };
        command.env("PYTHONUNBUFFERED", "1");
        command
    }
}

/// What the user started: the `AppImage`, or the installed program.
pub fn launcher() -> PathBuf {
    std::env::var_os("APPIMAGE")
        .map(PathBuf::from)
        .or_else(|| std::env::current_exe().ok())
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use std::sync::mpsc::{channel, Receiver};

    use serde_json::json;

    use super::*;

    #[derive(Debug, PartialEq)]
    enum Seen {
        Event(Value),
        Life(Life),
    }

    fn start(script: &'static str) -> (Backend, Receiver<Seen>) {
        let (events, seen) = channel();
        let lives = events.clone();
        let backend = Backend::start(
            move || {
                let mut command = Command::new("sh");
                command.args(["-c", script]);
                command
            },
            move |event| events.send(Seen::Event(event)).expect("a listener"),
            move |life| lives.send(Seen::Life(life)).expect("a listener"),
        );
        (backend, seen)
    }

    fn next(seen: &Receiver<Seen>) -> Seen {
        seen.recv_timeout(Duration::from_secs(10))
            .expect("something to happen")
    }

    #[test]
    fn commands_go_in_and_events_come_out() {
        let (backend, seen) =
            start("echo 'not an event'; while read -r line; do printf '[%s]\\n' \"$line\"; done");
        assert_eq!(next(&seen), Seen::Life(Life::Running));
        backend.send(&json!({"type": "submit", "goal": "two\nlines"}));
        assert_eq!(
            next(&seen),
            Seen::Event(json!([{"type": "submit", "goal": "two\nlines"}]))
        );
        backend.stop();
    }

    #[test]
    fn stopping_closes_stdin_and_does_not_start_again() {
        let (backend, seen) = start("cat >/dev/null; echo '\"bye\"'");
        assert_eq!(next(&seen), Seen::Life(Life::Running));
        backend.stop();
        assert_eq!(next(&seen), Seen::Event(json!("bye")));
        assert!(seen.recv_timeout(Duration::from_secs(1)).is_err());
        backend.send(&json!({"type": "hello"})); // nobody there, no harm done
    }

    #[test]
    fn a_backend_that_ignores_the_sign_is_ended() {
        let (backend, seen) = start("trap '' TERM; exec sleep 60");
        assert_eq!(next(&seen), Seen::Life(Life::Running));
        let started = Instant::now();
        backend.stop();
        assert!(started.elapsed() < LAST_WORDS * 2);
    }

    #[test]
    fn a_crash_is_followed_by_a_new_start_until_it_is_hopeless() {
        let (_backend, seen) = start("exit 1");
        for _ in 1..MOST_FAILURES {
            assert_eq!(next(&seen), Seen::Life(Life::Running));
            assert_eq!(next(&seen), Seen::Life(Life::Starting));
        }
        assert_eq!(next(&seen), Seen::Life(Life::Running));
        assert_eq!(next(&seen), Seen::Life(Life::Failed));
    }
}
