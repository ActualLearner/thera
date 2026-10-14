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
#[derive(Debug, Clone, Serialize, Deserialize)]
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
}
