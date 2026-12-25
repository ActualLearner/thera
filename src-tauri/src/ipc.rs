//! Rust mirror of the frozen IPC contracts in `backend/thera/contracts.py`.
//!
//! These are serialized straight onto the `hud-event` channel and consumed by
//! `src/hud/reduce.js`. The string values MUST match the Python `HudState` enum
//! exactly — they are the wire format, not an internal detail.
//!
//! `backend/thera/contracts.py` is the source of truth. If it changes, change
//! this file in the same commit.

use serde::{Deserialize, Serialize};

/// Name of the Tauri event channel carrying [`HudEvent`]s to the HUD.
pub const HUD_EVENT_CHANNEL: &str = "hud-event";

/// A BYOK key value on its way to the Agent Backend (ticket 27).
///
/// A transparent newtype over the raw key string. Its only purpose is log
/// safety: `send_command` logs commands with `{:?}` on failure, so the key
/// must never render there. It serializes (transparently, as the inner
/// string) onto the sidecar's stdin exactly as the backend's
/// `parse_sidecar_command` `keys_set` case expects — the redaction lives
/// only in `Debug`, never on the wire.
#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct SecretKey(String);

impl SecretKey {
    pub fn new(value: impl Into<String>) -> Self {
        Self(value.into())
    }

    /// Raw key material for the stdin write; never for logs.
    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl std::fmt::Debug for SecretKey {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("SecretKey(<redacted>)")
    }
}

/// Mirrors `class HudState(str, Enum)` in contracts.py.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HudState {
    Listening,
    Executing,
    TryingAgain,
    Stopped,
    Done,
}

/// Mirrors `@dataclass(frozen=True) class HudEvent`.
///
/// Optional fields are omitted from the JSON when `None` so the frontend's
/// "sticky field" reduction (see `src/hud/reduce.js`) behaves as designed.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HudEvent {
    pub state: HudState,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub transcript: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub step_index: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub step_total: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

/// PROVISIONAL wire format: one command from the Desktop Shell to the Agent
/// Backend, one JSON line per write, on the sidecar's stdin. The frozen
/// contracts only cover the backend → HUD direction; this stdin shape is
/// owned by ticket 02 and ticket 11 (Deferred Queue cancel) until the
/// sidecar protocol is pinned. Keep single-line JSON always.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case", tag = "type")]
pub enum BackendCommand {
    /// Cancel one queued goal (HUD "cancel" button on the Deferred Queue).
    CancelGoal { goal_id: String },
    /// One typed goal from the HUD input row (ticket 21). Dispatched by the
    /// backend like a spoken goal (composition.py `invoke`, ticket 19). The
    /// HUD trims and refuses blank goals; a blank that slips through
    /// degrades honestly in `parse_sidecar_command`, never here.
    Invoke { goal: String },
    /// Interrupt the running turn (the console's Alt+M / Stop control).
    /// The backend's AbortToken stops the in-flight step and the turn ends
    /// `stopped`; its deferred-queue drain then runs the first queued goal.
    Interrupt,
    /// Ask the backend for the Memory page's read-only episode page
    /// (ticket 25). The backend owns `episodes.db`; the HUD never opens
    /// SQLite itself. The answer comes back as a [`MemoryFrame`] on the
    /// `memory-event` channel, not as this command's return value.
    Episodes { limit: u32 },
    /// Ask the backend for the Settings page's keys status (ticket 27): the
    /// key-store path, per-leg source + masked rendering, and last probe —
    /// never key material. The answer comes back as a [`KeysFrame`] on the
    /// `keys-event` channel, not as this command's return value.
    KeysStatus,
    /// Store one leg's key (ticket 27). `leg` is validated by the backend's
    /// parse boundary (stt / classifier / planner); the key is redacted in
    /// logs via [`SecretKey`]'s `Debug` and never echoed back in any frame.
    KeysSet { leg: String, key: SecretKey },
    /// Remove one leg's stored key (ticket 27); the leg's environment
    /// fallback (if any) stays authoritative after removal.
    KeysRemove { leg: String },
    /// Probe one leg's resolved key (ticket 27). The backend runs the real
    /// request off the stdin loop and reports the labelled result in a
    /// [`KeysFrame`].
    KeysProbe { leg: String },
    /// Ask the backend for the Settings page's typed settings (ticket 26):
    /// values, the boot snapshot, the store status, `last_save`, and real
    /// paths. The answer comes back as a [`SettingsFrame`] on the
    /// `settings-event` channel, not as this command's return value.
    SettingsStatus,
    /// Write one typed setting (ticket 26). `field` is validated by the
    /// backend's settings store (an unknown name or wrong value is refused
    /// with a reason); the refreshed frame arrives on `settings-event`.
    SettingsSet {
        field: String,
        value: serde_json::Value,
    },
}

/// The other side of [`HudEvent`]: goals currently sitting in the Deferred
/// Queue, as a FIFO list; the first entry runs next. Each goal carries a
/// backend-assigned Stable `id` that the HUD echoes back on
/// [`BackendCommand::CancelGoal`] — the shell never invents ids.
/// Sent as `{"queue":[{id, goal}, …]}` on the sidecar's stdout.
/// PROVISIONAL: specified by tickets 02/11, not part of frozen contracts.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct QueueGoal {
    pub id: String,
    pub goal: String,
}

/// Wire frame: `{"queue": [...]}`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct QueueSnapshot {
    #[serde(rename = "queue")]
    pub goals: Vec<QueueGoal>,
}

/// A chat/audit record frame: `{"chat": {...}}` (ticket 15).
///
/// The record schema — a tagged union discriminated by `kind` — is owned by
/// `backend/thera/chatlog.py` and validated by `src/hud/chat.js`. The shell is
/// deliberately a relay here: mirroring the union in Rust would be a second
/// hand-transcribed schema that could silently drop a record kind the backend
/// adds later (A8). The payload stays opaque so every well-formed record
/// reaches the HUD.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChatFrame {
    pub chat: serde_json::Value,
}

/// A memory frame: `{"memory": {...}}` (ticket 25).
///
/// Like [`ChatFrame`], the payload schema is owned by the backend
/// (`backend/thera/composition.py` `memory_frame`) and validated by
/// `src/hud/memory-view.js`. The shell relays it opaquely: mirroring the
/// row/store/machine shape in Rust would be a second hand-transcribed schema
/// that could silently drop a field the backend adds later (A8).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MemoryFrame {
    pub memory: serde_json::Value,
}

/// A keys frame: `{"keys": {...}}` (ticket 27).
///
/// Like [`ChatFrame`]/[`MemoryFrame`], the payload schema is owned by the
/// backend (`backend/thera/composition.py` `keys_frame`) — path, store
/// status, per-leg source and *masked* rendering, last probe. The shell
/// relays it opaquely; the masked form is the only key rendering anywhere
/// on this wire, and key material never reaches the HUD.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct KeysFrame {
    pub keys: serde_json::Value,
}

/// A settings frame: `{"settings": {...}}` (ticket 26).
///
/// Like [`ChatFrame`]/[`MemoryFrame`]/[`KeysFrame`], the payload schema is
/// owned by the backend (`backend/thera/composition.py` `settings_frame`) —
/// typed values, the boot snapshot, store status, last write and real paths.
/// The shell relays it opaquely; no settings value is a secret (keys live in
/// their own 0600 file, never here).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SettingsFrame {
    pub settings: serde_json::Value,
}

/// Any single JSON line the Agent Backend may put on stdout.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum BackendFrame {
    Event(HudEvent),
    Queue(QueueSnapshot),
    Chat(ChatFrame),
    Memory(MemoryFrame),
    Keys(KeysFrame),
    Settings(SettingsFrame),
}

/// Name of the Tauri event channel carrying [`QueueSnapshot`]s to the HUD
/// Deferred Queue panel.
pub const QUEUE_EVENT_CHANNEL: &str = "queue-event";

/// Name of the Tauri event channel carrying [`ChatFrame`]s to the HUD chat.
pub const CHAT_EVENT_CHANNEL: &str = "chat-event";

/// Name of the Tauri event channel carrying [`MemoryFrame`]s to the HUD
/// Memory page.
pub const MEMORY_EVENT_CHANNEL: &str = "memory-event";

/// Name of the Tauri event channel carrying [`KeysFrame`]s to the HUD
/// Settings page.
pub const KEYS_EVENT_CHANNEL: &str = "keys-event";

/// Name of the Tauri event channel carrying [`SettingsFrame`]s to the HUD
/// Settings page.
pub const SETTINGS_EVENT_CHANNEL: &str = "settings-event";

/// Best-effort parse of one backend stdout line into a [`BackendFrame`].
///
/// Lines that are not JSON, or are JSON that is neither a HudEvent, a queue
/// snapshot, a chat frame, a memory frame, a keys frame, nor a settings frame,
/// are ignored (logged upstream, never fatal).
pub fn parse_backend_frame(line: &str) -> Option<BackendFrame> {
    if !line.starts_with('{') {
        return None;
    }
    match serde_json::from_str::<BackendFrame>(line) {
        Ok(frame @ BackendFrame::Event(_)) => Some(frame),
        Ok(frame @ BackendFrame::Queue(_)) => Some(frame),
        Ok(frame @ BackendFrame::Chat(_)) => Some(frame),
        Ok(frame @ BackendFrame::Memory(_)) => Some(frame),
        Ok(frame @ BackendFrame::Keys(_)) => Some(frame),
        Ok(frame @ BackendFrame::Settings(_)) => Some(frame),
        Err(_) => None,
    }
}

/// Reassembles the byte stream from the sidecar into whole lines.
///
/// `CommandEvent::Stdout` chunks are NOT line-aligned (they arrive whenever
/// the reader pipeline drains), so naive `chunk.lines()` would split a JSON
/// frame mid-token on busy output. Push every chunk through here; it yields
/// only complete lines and keeps the partial tail. `finish()` flushes the
/// tail as a final line (the backend always flushes newline-terminated
/// frames, but never losing data beats a perfectly aligned frame).
pub struct LineFramer {
    buf: String,
}

impl Default for LineFramer {
    fn default() -> Self {
        Self::new()
    }
}

impl LineFramer {
    pub fn new() -> Self {
        Self { buf: String::new() }
    }

    /// Feed one decoded chunk; returns every complete line it completed.
    /// Invalid UTF-8 inside a chunk is turned into U+FFFD and, if it is mid
    /// line, is kept in the buffer (a replacement char makes the frame fail
    /// to parse, which is the correct best-effort outcome).
    pub fn push(&mut self, chunk: &str) -> Vec<String> {
        self.buf.push_str(chunk);
        let mut lines = Vec::new();
        while let Some(pos) = self.buf.find('\n') {
            let line: String = self.buf.drain(..=pos).collect();
            let line = line.trim_end_matches(['\n', '\r']);
            lines.push(line.to_string());
        }
        lines
    }

    /// End of stream: drain anything left as a final (possibly unterminated)
    /// line. Idempotent once drained.
    pub fn finish(&mut self) -> Vec<String> {
        if self.buf.is_empty() {
            return Vec::new();
        }
        let rest = std::mem::take(&mut self.buf);
        vec![rest.trim_end_matches(['\n', '\r']).to_string()]
    }
}

impl HudEvent {
    /// A state-only event, e.g. `Listening` or `Done`.
    pub fn state_only(state: HudState) -> Self {
        Self {
            state,
            transcript: None,
            step_index: None,
            step_total: None,
            detail: None,
        }
    }

    /// An `Executing` event carrying step progress and a short detail line.
    pub fn executing(step_index: u32, step_total: u32, detail: impl Into<String>) -> Self {
        Self {
            state: HudState::Executing,
            transcript: None,
            step_index: Some(step_index),
            step_total: Some(step_total),
            detail: Some(detail.into()),
        }
    }

    /// A `TryingAgain` event (Tier 2 escalation).
    pub fn trying_again(detail: impl Into<String>) -> Self {
        Self {
            state: HudState::TryingAgain,
            transcript: None,
            step_index: None,
            step_total: None,
            detail: Some(detail.into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_keys_set_command_serializes_to_the_backend_stdin_shape() {
        // Mirrors parse_sidecar_command's `keys_set` case (ticket 27):
        // backend/thera/queue/deferred.py accepts
        // `{"type":"keys_set","leg":…,"key":…}`. The wire field is "key",
        // exactly what the backend expects.
        let cmd = BackendCommand::KeysSet {
            leg: "stt".into(),
            key: SecretKey("sample-key-value".into()),
        };
        let json = serde_json::to_string(&cmd).unwrap();
        assert_eq!(
            json,
            "{\"type\":\"keys_set\",\"leg\":\"stt\",\"key\":\"sample-key-value\"}"
        );
        assert!(json.contains("\"key\""));
        let back: BackendCommand = serde_json::from_str(&json).unwrap();
        assert_eq!(back, cmd);
    }

    #[test]
    fn the_keys_set_command_debug_output_never_carries_the_key() {
        // The log-safety boundary: send_command logs `{command:?}` on
        // failure, so the SecretKey newtype MUST redact, at any nesting.
        let cmd = BackendCommand::KeysSet {
            leg: "stt".into(),
            key: SecretKey("sample-never-in-logs-value".into()),
        };
        let dbg = format!("{cmd:?}");
        assert!(!dbg.contains("sample-never-in-logs-value"));
        assert!(dbg.contains("SecretKey(<redacted>)"));

        let bare = format!("{:?}", SecretKey("sample-never-in-logs-value".into()));
        assert!(!bare.contains("sample-never-in-logs-value"));
        assert_eq!(bare, "SecretKey(<redacted>)");
    }

    #[test]
    fn the_keys_unit_commands_serialize_to_the_backend_stdin_shapes() {
        let status = serde_json::to_string(&BackendCommand::KeysStatus).unwrap();
        assert_eq!(status, "{\"type\":\"keys_status\"}");

        let remove = serde_json::to_string(&BackendCommand::KeysRemove {
            leg: "classifier".into(),
        })
        .unwrap();
        assert_eq!(remove, "{\"type\":\"keys_remove\",\"leg\":\"classifier\"}");

        let probe = serde_json::to_string(&BackendCommand::KeysProbe {
            leg: "planner".into(),
        })
        .unwrap();
        assert_eq!(probe, "{\"type\":\"keys_probe\",\"leg\":\"planner\"}");

        for (json, cmd) in [
            ("{\"type\":\"keys_status\"}", BackendCommand::KeysStatus),
            (
                "{\"type\":\"keys_remove\",\"leg\":\"classifier\"}",
                BackendCommand::KeysRemove {
                    leg: "classifier".into(),
                },
            ),
            (
                "{\"type\":\"keys_probe\",\"leg\":\"planner\"}",
                BackendCommand::KeysProbe {
                    leg: "planner".into(),
                },
            ),
        ] {
            let back: BackendCommand = serde_json::from_str(json).unwrap();
            assert_eq!(back, cmd, "{}", json);
        }
        // Unknown command types are rejected at the wire (the backend's
        // parse boundary then degrades them, never the shell).
        assert!(serde_json::from_str::<BackendCommand>("{\"type\":\"keys_reset\"}").is_err());
    }

    #[test]
    fn states_serialize_to_the_python_wire_values() {
        let cases = [
            (HudState::Listening, "\"listening\""),
            (HudState::Executing, "\"executing\""),
            (HudState::TryingAgain, "\"trying_again\""),
            (HudState::Stopped, "\"stopped\""),
            (HudState::Done, "\"done\""),
        ];
        for (state, expected) in cases {
            assert_eq!(serde_json::to_string(&state).unwrap(), expected);
        }
    }

    #[test]
    fn none_fields_are_omitted_from_the_wire() {
        let json = serde_json::to_string(&HudEvent::state_only(HudState::Done)).unwrap();
        assert_eq!(json, "{\"state\":\"done\"}");
    }

    #[test]
    fn executing_serializes_step_fields() {
        let json = serde_json::to_string(&HudEvent::executing(2, 3, "bash spotify")).unwrap();
        assert_eq!(
            json,
            "{\"state\":\"executing\",\"step_index\":2,\"step_total\":3,\"detail\":\"bash spotify\"}"
        );
    }

    #[test]
    fn an_hud_event_line_parses_as_an_event_frame() {
        let frame =
            parse_backend_frame("{\"state\":\"executing\",\"step_index\":1,\"step_total\":3}")
                .unwrap();
        match frame {
            BackendFrame::Event(ev) => {
                assert_eq!(ev.state, HudState::Executing);
                assert_eq!(ev.step_index, Some(1));
            }
            _ => panic!("expected event frame"),
        }
        assert!(parse_backend_frame("plain log line").is_none());
        // An object that is none of the known frames is noise.
        assert!(parse_backend_frame("{\"not\":\"a frame\"}").is_none());
    }

    #[test]
    fn a_queue_snapshot_line_parses_as_a_queue_frame() {
        let frame = parse_backend_frame(
            "{\"queue\":[{\"id\":\"q1\",\"goal\":\"open Spotify after this\"},{\"id\":\"q2\",\"goal\":\"resize the window\"}]}",
        )
        .unwrap();
        match frame {
            BackendFrame::Queue(q) => assert_eq!(
                q.goals,
                vec![
                    QueueGoal {
                        id: "q1".into(),
                        goal: "open Spotify after this".into(),
                    },
                    QueueGoal {
                        id: "q2".into(),
                        goal: "resize the window".into(),
                    }
                ]
            ),
            _ => panic!("expected queue frame"),
        }
        // An empty queue is still a queue.
        match parse_backend_frame("{\"queue\":[]}") {
            Some(BackendFrame::Queue(q)) => assert!(q.goals.is_empty()),
            _ => panic!("expected empty queue frame"),
        }
    }

    #[test]
    fn a_chat_frame_line_parses_and_keeps_the_record_payload() {
        let frame = parse_backend_frame(
            "{\"chat\":{\"id\":\"r1\",\"timestamp\":10.5,\"kind\":\"verdict\",\"succeeded\":true,\"detail\":null}}",
        )
        .unwrap();
        match frame {
            BackendFrame::Chat(chat) => {
                assert_eq!(chat.chat["id"], "r1");
                assert_eq!(chat.chat["kind"], "verdict");
                assert_eq!(chat.chat["succeeded"], true);
            }
            _ => panic!("expected chat frame"),
        }
        // A chat frame is not a HudEvent or a queue snapshot (nothing dropped
        // or misclassified by the untagged union).
        assert!(matches!(
            parse_backend_frame("{\"chat\":{\"id\":\"r2\",\"kind\":\"transcript\"}}"),
            Some(BackendFrame::Chat(_))
        ));
    }

    #[test]
    fn a_cancel_command_round_trips_and_rejects_unknowns() {
        let cmd = BackendCommand::CancelGoal {
            goal_id: "g1".into(),
        };
        let json = serde_json::to_string(&cmd).unwrap();
        assert_eq!(json, "{\"type\":\"cancel_goal\",\"goal_id\":\"g1\"}");
        let back: BackendCommand = serde_json::from_str(&json).unwrap();
        assert_eq!(back, cmd);
        assert!(
            serde_json::from_str::<BackendCommand>("{\"type\":\"delete_everything\"}").is_err()
        );
    }

    #[test]
    fn an_invoke_command_serializes_to_the_backend_stdin_shape() {
        // Mirrors parse_sidecar_command's `invoke` case (ticket 19):
        // backend/thera/queue/deferred.py dispatches the runtime typed goal
        // from exactly `{"type":"invoke","goal":"…"}`.
        let cmd = BackendCommand::Invoke {
            goal: "open Spotify after this".into(),
        };
        let json = serde_json::to_string(&cmd).unwrap();
        assert_eq!(
            json,
            "{\"type\":\"invoke\",\"goal\":\"open Spotify after this\"}"
        );
        let back: BackendCommand = serde_json::from_str(&json).unwrap();
        assert_eq!(back, cmd);
    }

    #[test]
    fn an_interrupt_command_is_a_unit_frame() {
        // Mirrors parse_sidecar_command's `interrupt` case (ticket 24).
        let cmd = BackendCommand::Interrupt;
        let json = serde_json::to_string(&cmd).unwrap();
        assert_eq!(json, "{\"type\":\"interrupt\"}");
        let back: BackendCommand = serde_json::from_str(&json).unwrap();
        assert_eq!(back, cmd);
    }

    #[test]
    fn an_episodes_command_serializes_to_the_backend_stdin_shape() {
        // Mirrors parse_sidecar_command's `episodes` case (ticket 25):
        // backend/thera/queue/deferred.py accepts `{"type":"episodes",
        // "limit":N}` with a positive integer limit.
        let cmd = BackendCommand::Episodes { limit: 50 };
        let json = serde_json::to_string(&cmd).unwrap();
        assert_eq!(json, "{\"type\":\"episodes\",\"limit\":50}");
        let back: BackendCommand = serde_json::from_str(&json).unwrap();
        assert_eq!(back, cmd);
    }

    #[test]
    fn a_memory_frame_line_parses_and_keeps_the_payload() {
        let frame = parse_backend_frame(
            "{\"memory\":{\"episodes\":[{\"timestamp\":1.5,\"transcript\":\"open Firefox\"}],\"total\":1,\"store\":{\"readable\":true,\"count\":1},\"machine\":null}}",
        )
        .unwrap();
        match frame {
            BackendFrame::Memory(memory) => {
                assert_eq!(memory.memory["total"], 1);
                assert_eq!(memory.memory["episodes"][0]["transcript"], "open Firefox");
                assert_eq!(memory.memory["store"]["readable"], true);
            }
            _ => panic!("expected memory frame"),
        }
        // An empty-store memory frame is still a memory frame (never a
        // HudEvent or a queue snapshot).
        assert!(matches!(
            parse_backend_frame("{\"memory\":{\"episodes\":[],\"total\":0}}"),
            Some(BackendFrame::Memory(_))
        ));
    }

    #[test]
    fn a_keys_frame_line_parses_and_keeps_the_payload() {
        // The payload schema is owned by composition.py `keys_frame`; the
        // shell relays it opaquely. The masked form is the only key
        // rendering anywhere on this wire.
        let frame = parse_backend_frame(
            "{\"keys\":{\"path\":\"/home/you/.thera/keys.json\",\"store\":{\"status\":\"ok\",\"reason\":null,\"mode\":\"0600\"},\"legs\":[{\"leg\":\"stt\",\"provider\":\"Deepgram\",\"env\":\"DEEPGRAM_API_KEY\",\"present\":true,\"masked\":\"••••••••7f2a\",\"source\":\"environment\",\"last_probe\":null}],\"count\":1}}",
        )
        .unwrap();
        match frame {
            BackendFrame::Keys(keys) => {
                assert_eq!(keys.keys["count"], 1);
                assert_eq!(keys.keys["store"]["status"], "ok");
                assert_eq!(keys.keys["legs"][0]["leg"], "stt");
                assert_eq!(keys.keys["legs"][0]["masked"], "••••••••7f2a");
            }
            _ => panic!("expected keys frame"),
        }
        // An all-absent keys frame is still a keys frame.
        assert!(matches!(
            parse_backend_frame("{\"keys\":{\"count\":0,\"legs\":[]}}"),
            Some(BackendFrame::Keys(_))
        ));
    }

    #[test]
    fn a_settings_status_command_serializes_to_the_backend_stdin_shape() {
        // Mirrors parse_sidecar_command's `settings_status` case (ticket 26).
        let json = serde_json::to_string(&BackendCommand::SettingsStatus).unwrap();
        assert_eq!(json, "{\"type\":\"settings_status\"}");
        let back: BackendCommand = serde_json::from_str(&json).unwrap();
        assert_eq!(back, BackendCommand::SettingsStatus);
    }

    #[test]
    fn a_settings_set_command_serializes_one_typed_value() {
        // Mirrors parse_sidecar_command's `settings_set` case: the value is a
        // JSON scalar (the store rejects a wrong type with a reason).
        let cmd = BackendCommand::SettingsSet {
            field: "voice_capture".into(),
            value: serde_json::Value::Bool(true),
        };
        let json = serde_json::to_string(&cmd).unwrap();
        assert_eq!(
            json,
            "{\"type\":\"settings_set\",\"field\":\"voice_capture\",\"value\":true}"
        );
        let back: BackendCommand = serde_json::from_str(&json).unwrap();
        assert_eq!(back, cmd);

        let enum_cmd = BackendCommand::SettingsSet {
            field: "input_modes".into(),
            value: serde_json::Value::String("wake-word".into()),
        };
        assert_eq!(
            serde_json::to_string(&enum_cmd).unwrap(),
            "{\"type\":\"settings_set\",\"field\":\"input_modes\",\"value\":\"wake-word\"}"
        );
    }

    #[test]
    fn a_settings_frame_line_parses_and_keeps_the_payload() {
        let frame = parse_backend_frame(
            "{\"settings\":{\"path\":\"/home/you/.thera/settings.json\",\"home\":\"/home/you\",\"values\":{\"voice_capture\":false,\"input_modes\":\"hold-to-talk\"},\"boot_values\":{\"voice_capture\":false},\"store\":{\"status\":\"ok\",\"reason\":null,\"warnings\":[]},\"last_save\":null,\"paths\":{\"keys\":\"/home/you/.thera/keys.json\"}}}",
        )
        .unwrap();
        match frame {
            BackendFrame::Settings(settings) => {
                assert_eq!(settings.settings["values"]["input_modes"], "hold-to-talk");
                assert_eq!(settings.settings["store"]["status"], "ok");
                assert_eq!(
                    settings.settings["paths"]["keys"],
                    "/home/you/.thera/keys.json"
                );
            }
            _ => panic!("expected settings frame"),
        }
        // A corrupt-store settings frame is still a settings frame.
        assert!(matches!(
            parse_backend_frame("{\"settings\":{\"store\":{\"status\":\"corrupt\"}}}"),
            Some(BackendFrame::Settings(_))
        ));
    }

    #[test]
    fn keys_frames_relay_on_their_own_channel() {
        // The Settings page listens on `keys-event`; the name must never
        // collide with (or alias) a sibling frame's channel — a mixed-up
        // constant would route masked key status into the wrong panel.
        assert_eq!(KEYS_EVENT_CHANNEL, "keys-event");
        assert_ne!(KEYS_EVENT_CHANNEL, HUD_EVENT_CHANNEL);
        assert_ne!(KEYS_EVENT_CHANNEL, QUEUE_EVENT_CHANNEL);
        assert_ne!(KEYS_EVENT_CHANNEL, CHAT_EVENT_CHANNEL);
        assert_ne!(KEYS_EVENT_CHANNEL, MEMORY_EVENT_CHANNEL);
    }

    #[test]
    fn a_secret_key_round_trips_as_its_inner_string_on_the_wire() {
        // The newtype is transparent for serde only: the sidecar's stdin
        // write must see the exact key string the backend's `keys_set`
        // parser expects, while Debug still redacts (log-safety boundary).
        let key = SecretKey::new("wrapped-by-value");
        assert_eq!(key.expose(), "wrapped-by-value");
        assert!(format!("{key:?}").contains("<redacted>"));
        let wire = serde_json::to_string(&BackendCommand::KeysSet {
            leg: "planner".into(),
            key,
        })
        .unwrap();
        assert_eq!(
            wire,
            "{\"type\":\"keys_set\",\"leg\":\"planner\",\"key\":\"wrapped-by-value\"}"
        );
    }

    #[test]
    fn a_line_split_across_two_chunks_assembles_intact() {
        let mut framer = LineFramer::new();
        assert!(framer.push("{\"state\":\"exec").is_empty()); // no complete line yet
        assert_eq!(framer.push("uting\"}\n"), vec!["{\"state\":\"executing\"}"]);
        // A bare newline is a complete (empty) line; the caller filters it.
        assert_eq!(framer.push("\n"), vec![""]);
    }

    #[test]
    fn several_lines_in_one_chunk_yield_several_frames() {
        let mut framer = LineFramer::new();
        assert_eq!(
            framer.push("{\"state\":\"listening\"}\n{\"state\":\"done\"}\n"),
            vec!["{\"state\":\"listening\"}", "{\"state\":\"done\"}"]
        );
    }

    #[test]
    fn crlf_line_endings_and_a_final_unterminated_line_are_handled() {
        let mut framer = LineFramer::new();
        assert_eq!(
            framer.push("{\"state\":\"listening\"}\r\n{\"stat"),
            vec!["{\"state\":\"listening\"}"]
        );
        // Stream end: whatever is left is still one frame's worth of bytes.
        assert_eq!(framer.finish(), vec!["{\"stat"]);
        assert!(framer.finish().is_empty()); // finish is idempotent after drain
    }

    #[test]
    fn invalid_utf8_in_a_chunk_does_not_kill_the_framer() {
        let mut framer = LineFramer::new();
        let bad = [0x7b, 0x22, 0xff, 0x0a]; // '{"', 0xFF, '\n'
        assert_eq!(
            framer.push(&String::from_utf8_lossy(&bad)),
            vec!["{\"\u{fffd}"]
        );
    }
}
