// A backend and a shell for tests: say what they send, and read what the window asked for.

import { act } from "@testing-library/preact";
import type { Bridge, BridgeEvent } from "../src/bridge";
import type { Command, Settings, Status, Turn } from "../src/protocol";
import { START } from "../src/state";

export class Pretend implements Bridge {
  sent: Command[] = [];
  shown: { height: number; polite: boolean }[] = [];
  isShown = false;
  private listeners = new Set<(event: BridgeEvent) => void>();
  private summoned = new Set<() => void>();

  send = (command: Command) => {
    this.sent.push(command);
  };
  listen = (listener: (event: BridgeEvent) => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  onSummon = (listener: () => void) => {
    this.summoned.add(listener);
    return () => this.summoned.delete(listener);
  };
  showChip = (height: number, polite: boolean) => {
    this.isShown = true;
    this.shown.push({ height, polite });
  };
  hideChip = () => {
    this.isShown = false;
  };
  openWindow = () => {};
  quit = () => {};

  /** What the backend or the shell sends. */
  async says(...events: BridgeEvent[]): Promise<void> {
    await act(() => {
      for (const event of events) for (const listener of this.listeners) listener(event);
    });
  }

  /** The user presses the shortcut. */
  async summon(): Promise<void> {
    await act(() => {
      for (const listener of this.summoned) listener();
    });
  }

  /** The latest command of a kind. */
  last(type: Command["type"]): Command | undefined {
    return this.sent.findLast((command) => command.type === type);
  }
}

export const running: BridgeEvent = { ...START.shell, backend: "running" };

export function status(more: Partial<Status> = {}, settings: Partial<Settings> = {}): Status {
  return {
    type: "status",
    settings: {
      theme: "dark",
      shortcut: "Ctrl+Space",
      voice: true,
      share_titles: true,
      planner_url: "https://api.groq.com/openai/v1",
      planner_model: "openai/gpt-oss-20b",
      deepgram_model: "nova-3",
      whisper_model: "whisper-large-v3-turbo",
      ...settings,
    },
    providers: {
      planner: { source: "file", hint: "x7Qa", state: "working", detail: "" },
      speech: { source: "none", hint: "", state: "untested", detail: "" },
    },
    models: ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
    starts_on_login: false,
    no_control: "",
    no_voice: "",
    folder: "/home/you/.thera",
    version: "1.0.0",
    ...more,
  };
}

export const noKey = status({
  providers: {
    planner: { source: "none", hint: "", state: "untested", detail: "" },
    speech: { source: "none", hint: "", state: "untested", detail: "" },
  },
  no_voice: "Voice needs a Groq or Deepgram key.",
});

export function turn(id: string, goal: string, more: Partial<Turn> = {}): Turn {
  return {
    type: "turn",
    id,
    goal,
    started_at: Date.now() / 1000,
    spoken: false,
    state: "done",
    reply: "",
    error: "",
    steps: [],
    questions: [],
    first_action_ms: null,
    took_ms: 1240,
    ...more,
  };
}

export const history = (turns: Turn[], query = ""): BridgeEvent => ({
  type: "history",
  query,
  turns,
  total: turns.length,
});
