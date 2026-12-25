// A pretend backend for looking at the window in a browser: npm run dev, then
// http://localhost:5173/?scene=asking&theme=dark&page=memory. Never part of a build.

import type { Bridge, BridgeEvent } from "./bridge";
import type { Queue, StepView, Turn } from "./protocol";
import { START } from "./state";

const now = Date.now() / 1000;

function turn(id: string, goal: string, more: Partial<Turn> = {}): Turn {
  return {
    type: "turn",
    id,
    goal,
    started_at: now - 60,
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

const step = (label: string, state: StepView["state"] = "done", detail = ""): StepView => ({
  label,
  state,
  detail,
});

const DISK = `Filesystem      Size  Used Avail Use% Mounted on
/dev/sda2       100G   40G   55G  43% /
/dev/sda1       512M  128M  384M  25% /boot/efi`;

const PAST = [
  turn("a", "Open YouTube and look for lofi music", {
    started_at: now - 900,
    spoken: true,
    reply: "Searching YouTube for lofi music.",
    steps: [step("Open www.youtube.com/results?search_query=lofi+music")],
    first_action_ms: 610,
    took_ms: 890,
  }),
  turn("b", "How full is my disk?", {
    started_at: now - 600,
    reply: "Here is how your disks are filled.",
    steps: [step("Run df -h", "done", DISK)],
    first_action_ms: 540,
    took_ms: 620,
  }),
  turn("c", "Open Photoshop", {
    started_at: now - 300,
    state: "failed",
    reply: "Opening Photoshop.",
    steps: [step("Open app: Photoshop", "failed", "No app called “Photoshop” is installed.")],
    error: "No app called “Photoshop” is installed.",
    took_ms: 1430,
  }),
];

const RUNNING = turn("d", "Put the browser on the left and my notes on the right", {
  started_at: now,
  state: "running",
  reply: "Arranging both windows side by side.",
  steps: [
    step("Move Weekly offers to the left half"),
    step("Move Shopping list to the right half", "running"),
    step("Switch to Shopping list", "pending"),
  ],
  took_ms: null,
});

const STOPPED: Turn = {
  ...RUNNING,
  state: "stopped",
  steps: RUNNING.steps.map((one) => (one.state === "done" ? one : { ...one, state: "skipped" })),
  took_ms: 2100,
};

const ASKING = turn("d", "List my files in the terminal", {
  started_at: now,
  state: "asking",
  reply: "Listing your files in Konsole.",
  steps: [step("Open Konsole", "pending"), step("Type “ls -la”, then press Enter", "pending")],
  questions: [
    {
      label: "Type “ls -la”, then press Enter",
      reason: "Text in a terminal can run as a command.",
    },
  ],
  took_ms: null,
});

const QUEUE: Queue = {
  type: "queue",
  goals: [
    { id: "q1", goal: "Then turn the volume down", spoken: true },
    { id: "q2", goal: "Open my downloads folder", spoken: false },
  ],
  waiting: false,
};

function scenes(name: string): BridgeEvent[] {
  switch (name) {
    case "running":
      return [RUNNING, QUEUE];
    case "asking":
      return [ASKING];
    case "stopped":
      return [STOPPED, { ...QUEUE, waiting: true }];
    case "listening":
      return [{ type: "microphone", state: "listening", level: 0.8, problem: "" }];
    case "transcribing":
      return [{ type: "microphone", state: "transcribing", level: 0, problem: "" }];
    case "failed":
      return [{ type: "shell", backend: "failed", shortcut_problem: "" }];
    case "notice":
      return [{ type: "notice", text: "The queue is full (10 goals)." }];
    default:
      return [];
  }
}

export function demo(query: URLSearchParams): Bridge {
  const scene = query.get("scene") ?? "";
  const isNew = scene === "setup" || scene === "welcome";
  const hasKey = scene !== "setup";
  const theme = query.get("theme") === "light" ? "light" : "dark";
  const past = isNew ? [] : [...PAST].reverse();
  const events: BridgeEvent[] = [
    { ...START.shell, backend: "running" },
    {
      type: "status",
      settings: {
        theme,
        shortcut: "Ctrl+Space",
        voice: true,
        share_titles: true,
        planner_url: "https://api.groq.com/openai/v1",
        planner_model: "openai/gpt-oss-20b",
        deepgram_model: "nova-3",
        whisper_model: "whisper-large-v3-turbo",
      },
      providers: {
        planner: hasKey
          ? { source: "file", hint: "x7Qa", state: "working", detail: "" }
          : { source: "none", hint: "", state: "untested", detail: "" },
        speech: { source: "none", hint: "", state: "untested", detail: "" },
      },
      models: hasKey ? ["openai/gpt-oss-120b", "openai/gpt-oss-20b"] : [],
      starts_on_login: false,
      no_control: "",
      no_voice: hasKey ? "" : "Voice needs a Groq or Deepgram key.",
      folder: "/home/you/.thera",
      version: "1.0.0",
    },
    { type: "history", query: "", turns: past, total: past.length },
    ...scenes(scene),
  ];
  return {
    send: () => {},
    listen(listener) {
      events.forEach(listener);
      return () => {};
    },
    onSummon(listener) {
      if (query.has("summon")) setTimeout(listener);
      return () => {};
    },
    showChip: () => {},
    hideChip: () => {},
    openWindow: () => {},
    quit: () => {},
  };
}
