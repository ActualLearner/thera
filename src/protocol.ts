// Written by scripts/protocol from backend/thera/protocol.py. Change that file instead.

export interface Answer {
  type: "answer";
  turn: string;
  allow: boolean;
}

export interface CancelListening {
  type: "cancel_listening";
}

export interface ChangeSetting {
  type: "change_setting";
  name: string;
  value: unknown;
}

export interface ClearHistory {
  type: "clear_history";
}

export interface DeleteTurn {
  type: "delete_turn";
  id: string;
}

export interface Hello {
  type: "hello";
}

export interface Listen {
  type: "listen";
}

export interface OpenLink {
  type: "open_link";
  link: "deepgram_keys" | "groq_keys";
}

export interface RunNext {
  type: "run_next";
}

export interface SearchHistory {
  type: "search_history";
  query?: string;
}

export interface SetKey {
  type: "set_key";
  provider: "planner" | "speech";
  key: string;
}

export interface StartOnLogin {
  type: "start_on_login";
  on: boolean;
}

export interface Stop {
  type: "stop";
}

export interface Submit {
  type: "submit";
  goal: string;
}

export interface TestKey {
  type: "test_key";
  provider: "planner" | "speech";
}

export interface Unqueue {
  type: "unqueue";
  id: string;
}

export type Command =
  | Answer
  | CancelListening
  | ChangeSetting
  | ClearHistory
  | DeleteTurn
  | Hello
  | Listen
  | OpenLink
  | RunNext
  | SearchHistory
  | SetKey
  | StartOnLogin
  | Stop
  | Submit
  | TestKey
  | Unqueue;

export interface History {
  type: "history";
  query: string;
  turns: Turn[];
  total: number;
}

export interface Microphone {
  type: "microphone";
  state: "listening" | "off" | "transcribing";
  level: number;
  problem: string;
}

export interface Notice {
  type: "notice";
  text: string;
}

export interface ProviderStatus {
  source: "environment" | "file" | "none";
  hint: string;
  state: "failing" | "testing" | "untested" | "working";
  detail: string;
}

export interface Question {
  label: string;
  reason: string;
}

export interface Queue {
  type: "queue";
  goals: QueuedGoal[];
  waiting: boolean;
}

export interface QueuedGoal {
  id: string;
  goal: string;
  spoken: boolean;
}

export interface Settings {
  theme: "dark" | "light" | "system";
  shortcut: "Alt+Space" | "Ctrl+Alt+Space" | "Ctrl+Space" | "F9" | "Super+Space" | "none";
  voice: boolean;
  share_titles: boolean;
  planner_url: string;
  planner_model: string;
  deepgram_model: string;
  whisper_model: string;
}

export interface Status {
  type: "status";
  settings: Settings;
  providers: Record<"planner" | "speech", ProviderStatus>;
  models: string[];
  starts_on_login: boolean;
  no_control: string;
  no_voice: string;
  folder: string;
  version: string;
}

export interface StepView {
  label: string;
  state: "done" | "failed" | "pending" | "running" | "skipped";
  detail: string;
}

export interface Turn {
  type: "turn";
  id: string;
  goal: string;
  started_at: number;
  spoken: boolean;
  state: "asking" | "done" | "failed" | "planning" | "retrying" | "running" | "stopped";
  reply: string;
  error: string;
  steps: StepView[];
  questions: Question[];
  first_action_ms: number | null;
  took_ms: number | null;
}

export type BackendEvent =
  | History
  | Microphone
  | Notice
  | Queue
  | Status
  | Turn;
