//! Thera Desktop Shell — first-run marker (ticket 28).
//!
//! The "has the first run completed?" fact is owned by the shell, not by the
//! settings store: the settings schema stays the seven fields of ticket 26,
//! and setup never writes a settings field to remember itself. The marker is
//! file presence at `~/.thera/first-run.json` (overridable with
//! `THERA_FIRST_RUN_PATH`, mostly for tests and review harnesses):
//!
//! - no marker          → `completed:false`, no reason (the honest first boot)
//! - a regular file     → `completed:true` — presence-based; the content is
//!   not parsed, so a truncated write still counts once
//!   the file exists
//! - a directory or an unreadable entry → `completed:false` with the real
//!   shape/read problem named
//!
//! `first_run_complete` creates the parent directory and writes
//! `{"completed":true,"at":<epoch seconds>}` atomically (temp file + rename,
//! mode 0600 on POSIX). It never claims `saved` on failure.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;
use tauri::AppHandle;

/// Shell env override for the marker path.
pub const FIRST_RUN_PATH_ENV: &str = "THERA_FIRST_RUN_PATH";

/// The `first_run_status` Tauri command answer.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct FirstRunStatus {
    pub completed: bool,
    pub path: String,
    pub reason: Option<String>,
}

/// The `first_run_complete` Tauri command answer. `saved:false` always names
/// the reason: the page must never navigate away on an unverified write.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct FirstRunWritten {
    pub saved: bool,
    pub path: String,
    pub reason: Option<String>,
}

/// Pure marker-path resolution: `THERA_FIRST_RUN_PATH` wins (a blank value
/// counts as unset), falling back to `<home>/.thera/first-run.json`. No home
/// and no override means the marker cannot be located at all.
fn marker_path(env_raw: Option<&str>, home_raw: Option<&str>) -> Option<PathBuf> {
    if let Some(raw) = env_raw.map(str::trim).filter(|raw| !raw.is_empty()) {
        return Some(PathBuf::from(raw));
    }
    if let Some(home) = home_raw.map(str::trim).filter(|home| !home.is_empty()) {
        return Some(Path::new(home).join(".thera").join("first-run.json"));
    }
    None
}

#[cfg(unix)]
fn home_dir() -> Option<String> {
    std::env::var_os("HOME")
        .filter(|home| !home.is_empty())
        .map(|home| home.to_string_lossy().into_owned())
}

#[cfg(not(unix))]
fn home_dir() -> Option<String> {
    std::env::var_os("USERPROFILE")
        .filter(|home| !home.is_empty())
        .map(|home| home.to_string_lossy().into_owned())
}

/// The marker path on this machine: the env override or the default under the
/// user's home. `None` means the path cannot be located and every command
/// reports that honestly instead of inventing one.
pub fn first_run_path() -> Option<PathBuf> {
    marker_path(
        std::env::var_os(FIRST_RUN_PATH_ENV)
            .as_deref()
            .and_then(|raw| raw.to_str()),
        home_dir().as_deref(),
    )
}

/// Status for one concrete marker path. Presence decides: content is never
/// parsed, because a marker only has to exist.
pub fn status_at(path: &Path) -> FirstRunStatus {
    let path_text = path.display().to_string();
    match fs::metadata(path) {
        Ok(meta) if meta.is_file() => FirstRunStatus {
            completed: true,
            path: path_text,
            reason: None,
        },
        Ok(_) => FirstRunStatus {
            completed: false,
            path: path_text,
            reason: Some("the first-run marker path is not a regular file".into()),
        },
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => FirstRunStatus {
            completed: false,
            path: path_text,
            reason: None,
        },
        Err(err) => FirstRunStatus {
            completed: false,
            path: path_text,
            reason: Some(format!("could not read the first-run marker: {err}")),
        },
    }
}

/// Status for the resolved marker path; `None` is the no-home case.
pub fn status_marker(path: Option<&Path>) -> FirstRunStatus {
    match path {
        Some(path) => status_at(path),
        None => FirstRunStatus {
            completed: false,
            path: String::new(),
            reason: Some("no home directory: the first-run marker cannot be located".into()),
        },
    }
}

/// Whether the first run has completed on this machine. Used by the chip to
/// stay out of setup's way until the marker exists.
pub fn is_complete() -> bool {
    status_marker(first_run_path().as_deref()).completed
}

/// Write the marker atomically for one concrete path.
pub fn complete_at(path: &Path) -> FirstRunWritten {
    let path_text = path.display().to_string();
    let failure = |reason: String| FirstRunWritten {
        saved: false,
        path: path_text.clone(),
        reason: Some(reason),
    };
    let Some(parent) = path.parent() else {
        return failure("the first-run marker has no parent directory".into());
    };
    if let Err(err) = fs::create_dir_all(parent) {
        return failure(format!("could not create {}: {err}", parent.display()));
    }
    let at = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|since| since.as_secs())
        .unwrap_or(0);
    let payload = format!("{{\"completed\":true,\"at\":{at}}}");
    match write_atomically(path, payload.as_bytes()) {
        Ok(()) => FirstRunWritten {
            saved: true,
            path: path_text,
            reason: None,
        },
        Err(err) => failure(format!("could not write the first-run marker: {err}")),
    }
}

/// Write for the resolved marker path; `None` is the no-home case.
pub fn complete_marker(path: Option<&Path>) -> FirstRunWritten {
    match path {
        Some(path) => complete_at(path),
        None => FirstRunWritten {
            saved: false,
            path: String::new(),
            reason: Some("no home directory: the first-run marker cannot be located".into()),
        },
    }
}

/// Temp-file + rename write so a crash can never leave a half marker. The
/// temp file carries the restrictive mode before the rename on POSIX.
fn write_atomically(path: &Path, payload: &[u8]) -> std::io::Result<()> {
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let name = path
        .file_name()
        .ok_or_else(|| {
            std::io::Error::new(
                std::io::ErrorKind::InvalidInput,
                "marker path has no file name",
            )
        })?
        .to_string_lossy()
        .into_owned();
    // A fixed `.tmp` sibling would let two writers (or a stale crash) collide;
    // the temp name is unique per process and attempt.
    let tmp = path.with_file_name(format!(
        ".{name}.{}.{}.tmp",
        std::process::id(),
        COUNTER.fetch_add(1, Ordering::Relaxed)
    ));
    fs::write(&tmp, payload)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600))?;
    }
    fs::rename(&tmp, path)?;
    Ok(())
}

/// Tauri command: is the first run completed?
#[tauri::command]
pub fn first_run_status() -> FirstRunStatus {
    status_marker(first_run_path().as_deref())
}

/// Tauri command: write the marker. Never called by the demo harness.
///
/// A verified write also reveals the chip: setup is done, so the ambient
/// surface becomes available without requiring a restart.
#[tauri::command]
pub fn first_run_complete(app: AppHandle) -> FirstRunWritten {
    let written = complete_marker(first_run_path().as_deref());
    if written.saved {
        crate::chip::show(&app);
    }
    written
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    /// A scratch directory removed on drop, so failed assertions clean up too.
    struct TempDir(PathBuf);
    impl TempDir {
        fn new(label: &str) -> Self {
            use std::sync::atomic::{AtomicU64, Ordering};
            static COUNTER: AtomicU64 = AtomicU64::new(0);
            let nanos = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|t| t.subsec_nanos())
                .unwrap_or(0);
            let candidate = std::env::temp_dir().join(format!(
                "thera-first-run-{label}-{}-{nanos}-{}",
                std::process::id(),
                COUNTER.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&candidate).expect("create scratch directory");
            Self(candidate)
        }
        fn path(&self) -> &Path {
            &self.0
        }
    }
    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn missing_marker_is_an_honest_not_completed() {
        let tmp = TempDir::new("missing");
        let path = tmp.path().join("first-run.json");
        let status = status_at(&path);
        assert!(!status.completed, "no file: no completed claim");
        assert_eq!(
            status.reason, None,
            "a missing file is the normal first boot"
        );
        assert_eq!(status.path, path.display().to_string());
    }

    #[test]
    fn a_file_marker_counts_as_completed() {
        let tmp = TempDir::new("present");
        // Presence-based: even a truncated or foreign payload counts, because
        // the marker only has to exist as a file.
        let path = tmp.path().join("first-run.json");
        fs::write(&path, "half-written").unwrap();
        let status = status_at(&path);
        assert!(status.completed);
        assert_eq!(status.reason, None);
    }

    #[test]
    fn a_directory_at_the_marker_path_is_not_a_completed_run() {
        let tmp = TempDir::new("directory");
        let dir_path = tmp.path().join("as-directory");
        fs::create_dir(&dir_path).unwrap();
        let status = status_at(&dir_path);
        assert!(!status.completed);
        assert!(status
            .reason
            .as_deref()
            .unwrap_or("")
            .contains("not a regular file"));
    }

    #[test]
    fn an_unreadable_marker_names_the_real_reason() {
        // ENOTDIR: the parent of the marker path exists but is a regular
        // file, so the read fails with something other than NotFound.
        let tmp = TempDir::new("enotdir");
        let file = tmp.path().join("not-a-directory");
        fs::write(&file, b"regular file").unwrap();
        let path = file.join("first-run.json");
        let status = status_at(&path);
        assert!(
            !status.completed,
            "an unreadable marker is not completed either"
        );
        assert!(status.reason.is_some(), "the error is named");
    }

    #[test]
    fn complete_writes_atomically_with_mode_0600() {
        let tmp = TempDir::new("write");
        let path = tmp.path().join("nested").join("first-run.json");
        let written = complete_at(&path);
        assert!(written.saved, "{:?}", written.reason);
        assert_eq!(written.reason, None);
        assert_eq!(written.path, path.display().to_string());

        // The parent directory was created by the write itself.
        let content = fs::read_to_string(&path).unwrap();
        assert!(
            content.starts_with("{\"completed\":true,\"at\":"),
            "marker content: {content}"
        );

        // No temp sibling survives; the final mode is restrictive.
        let leftovers: Vec<_> = fs::read_dir(path.parent().unwrap())
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| entry.file_name().to_string_lossy().ends_with(".tmp"))
            .collect();
        assert!(leftovers.is_empty(), "temp files must not be left behind");
        let mode = fs::metadata(&path).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600, "POSIX mode is 0600");

        // And the presence-based status now reads it as completed.
        assert!(status_at(&path).completed);
    }

    #[test]
    fn complete_overwrites_an_existing_marker() {
        let tmp = TempDir::new("overwrite");
        let path = tmp.path().join("first-run.json");
        fs::write(&path, "stale content").unwrap();
        let written = complete_at(&path);
        assert!(
            written.saved,
            "re-completing is allowed: {:?}",
            written.reason
        );
        let content = fs::read_to_string(&path).unwrap();
        assert!(content.starts_with("{\"completed\":true,\"at\":"));
        assert!(!content.contains("stale content"));
    }

    #[test]
    fn write_never_claims_saved_on_failure() {
        let tmp = TempDir::new("blocked");
        let parent = tmp.path().join("not-a-directory");
        fs::write(&parent, b"regular file").unwrap();
        let path = parent.join("first-run.json");
        let written = complete_at(&path);
        assert!(!written.saved, "a write must never claim saved on failure");
        assert!(
            written
                .reason
                .as_deref()
                .unwrap_or("")
                .contains("not-a-directory"),
            "the failure names the real cause: {:?}",
            written.reason
        );
    }

    #[test]
    fn the_env_override_wins_and_a_blank_one_falls_back() {
        assert_eq!(
            marker_path(Some("/custom/first-run.json"), Some("/home/you")),
            Some(PathBuf::from("/custom/first-run.json")),
            "THERA_FIRST_RUN_PATH is honoured over the default"
        );
        assert_eq!(
            marker_path(Some("   "), Some("/home/you")),
            Some(PathBuf::from("/home/you/.thera/first-run.json")),
            "a blank override falls back to the default path"
        );
        assert_eq!(
            marker_path(None, Some("/home/you")),
            Some(PathBuf::from("/home/you/.thera/first-run.json")),
            "no override: the default path"
        );
        assert_eq!(marker_path(None, None), None, "no home: nothing to resolve");
        assert_eq!(marker_path(Some(""), None), None);
    }

    #[test]
    fn the_no_home_case_reports_without_inventing_a_path() {
        let status = status_marker(None);
        assert!(!status.completed);
        assert!(status.path.is_empty(), "no home means no path to name");
        assert!(status
            .reason
            .as_deref()
            .unwrap_or("")
            .contains("no home directory"));

        let written = complete_marker(None);
        assert!(
            !written.saved,
            "cannot save a marker with no resolvable path"
        );
        assert!(written.reason.is_some());
    }
}
