// Everything the windows show, folded from the events of the backend and the shell.

import { useEffect, useReducer } from "preact/hooks";
import type { Bridge, BridgeEvent, ShellState } from "./bridge";
import type { History, Microphone, Queue, Status, Turn } from "./protocol";

export interface State {
  shell: ShellState;
  status: Status | null;
  /** Today's goals, oldest first, the running one last. */
  turns: Turn[];
  queue: Queue;
  microphone: Microphone;
  /** The latest answer to a search in the memory page. */
  history: History | null;
  notice: string;
}

/** What the user did in this window that no event will report. */
type LocalEvent = { type: "dismiss_notice" } | { type: "forget"; id: string | "all" };

export const START: State = {
  shell: { type: "shell", backend: "starting", shortcut_problem: "" },
  status: null,
  turns: [],
  queue: { type: "queue", goals: [], waiting: false },
  microphone: { type: "microphone", state: "off", level: 0, problem: "" },
  history: null,
  notice: "",
};

const ENDED: ReadonlySet<Turn["state"]> = new Set(["done", "failed", "stopped"]);

export const isRunning = (turn: Turn): boolean => !ENDED.has(turn.state);

export function isToday(seconds: number, now = new Date()): boolean {
  return new Date(seconds * 1000).toDateString() === now.toDateString();
}

function reduce(state: State, event: BridgeEvent | LocalEvent): State {
  switch (event.type) {
    case "shell":
      // Whatever ran in a backend that is gone will not send another event.
      return event.backend === "running"
        ? { ...state, shell: event }
        : { ...START, status: state.status, history: state.history, shell: event };
    case "status":
      return { ...state, status: event };
    case "turn": {
      const others = state.turns.filter((turn) => turn.id !== event.id);
      return { ...state, turns: [...others, event], notice: "" };
    }
    case "queue":
      return { ...state, queue: event };
    case "microphone":
      return { ...state, microphone: event };
    case "history":
      return { ...state, history: event, turns: today(state, event) };
    case "notice":
      return { ...state, notice: event.text };
    case "dismiss_notice":
      return { ...state, notice: "" };
    case "forget":
      return {
        ...state,
        turns: state.turns.filter(
          (turn) => isRunning(turn) || (event.id !== "all" && event.id !== turn.id),
        ),
      };
  }
}

/** A search for nothing brings back everything, so it also restores today's goals. */
function today(state: State, history: History): Turn[] {
  if (history.query !== "") return state.turns;
  const saved = history.turns.filter((turn) => isToday(turn.started_at)).reverse();
  return [...saved, ...state.turns.filter(isRunning)];
}

export function useBackend(bridge: Bridge) {
  const [state, dispatch] = useReducer(reduce, START);
  useEffect(() => bridge.listen(dispatch), [bridge]);
  const theme = state.status?.settings.theme;
  useEffect(() => {
    if (theme) applyTheme(theme);
  }, [theme]);
  return { state, dispatch };
}

const THEME = "theme";

/** Uses the theme, and remembers it so that the next start does not flash the other one. */
function applyTheme(theme: string): void {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem(THEME, theme);
}

export function restoreTheme(): void {
  applyTheme(localStorage.getItem(THEME) ?? "system");
}

/** Why goals cannot be planned yet: no key for the server that needs one. */
export function needsKey(status: Status): boolean {
  return status.providers.planner.source === "none" && isGroq(status.settings.planner_url);
}

export const isGroq = (url: string) =>
  URL.canParse(url) && new URL(url).hostname === "api.groq.com";
