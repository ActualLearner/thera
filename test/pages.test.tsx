import { cleanup, render, screen, within } from "@testing-library/preact";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test } from "vitest";
import { App } from "../src/app";
import type { BridgeEvent } from "../src/bridge";
import { history, noKey, Pretend, running, status, turn } from "./pretend";

let backend: Pretend;
const user = userEvent.setup();

async function open(page: "memory" | "settings", ...events: BridgeEvent[]): Promise<void> {
  render(<App bridge={backend} start={page} />);
  await backend.says(running, ...events);
}

beforeEach(() => {
  backend = new Pretend();
});
afterEach(cleanup);

const button = (name: string) => screen.getByRole("button", { name });

test("memory searches, repeats and forgets", async () => {
  const goals = [turn("2", "play jazz"), turn("1", "open notes", { reply: "Opened." })];
  await open("memory", status(), history(goals));
  expect(screen.getByText(/^2 goals, kept only on this computer/)).toBeTruthy();

  await user.type(screen.getByLabelText("Search memory"), "jaz");
  expect(backend.last("search_history")).toEqual({ type: "search_history", query: "jaz" });
  await backend.says(history([], "jaz"));
  expect(screen.getByText("Nothing matches “jaz”.")).toBeTruthy();

  await backend.says(history(goals, "o"));
  const entry = screen.getByText("open notes").closest("li");
  if (!entry) throw new Error("the goal is not in a list");
  await user.click(screen.getByText("open notes"));
  await user.click(within(entry).getByRole("button", { name: "Do it again" }));
  await user.click(within(entry).getByRole("button", { name: "Forget" }));
  expect(backend.sent.slice(-2)).toEqual([
    { type: "submit", goal: "open notes" },
    { type: "delete_turn", id: "1" },
  ]);
  await user.click(button("Console"));
  expect(backend.sent.at(-1)).toEqual({ type: "search_history" });
  expect(screen.queryByText("open notes")).toBeNull();
  expect(screen.getByText("play jazz")).toBeTruthy();
});

test("forgetting everything has to be confirmed", async () => {
  await open("memory", status(), history([turn("1", "open notes")]));
  await user.click(button("Forget all"));
  const dialog = within(screen.getByRole("dialog"));
  await user.click(dialog.getByRole("button", { name: "Keep them" }));
  expect(backend.last("clear_history")).toBeUndefined();
  await user.click(button("Forget all"));
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Forget all" }));
  expect(backend.last("clear_history")).toBeTruthy();
});

test("an empty memory says how it fills", async () => {
  await open("memory", status(), history([]));
  expect(screen.getByText(/Goals show up here/)).toBeTruthy();
  expect(screen.queryByLabelText("Search memory")).toBeNull();
});

test("every setting sends its change", async () => {
  await open("settings", status());
  expect(backend.sent).toEqual([{ type: "test_key", provider: "planner" }]);
  backend.sent = [];

  await user.selectOptions(screen.getByLabelText("Model"), "openai/gpt-oss-120b");
  await user.clear(screen.getByLabelText("Server"));
  await user.type(screen.getByLabelText("Server"), "http://localhost:11434/v1{Enter}");
  await user.click(screen.getByLabelText("Listen when the shortcut is pressed"));
  await user.selectOptions(screen.getByLabelText("Shortcut"), "F9");
  await user.click(screen.getByLabelText("Start when you log in"));
  await user.click(screen.getByLabelText("Share window titles with the planner"));
  await user.click(screen.getByLabelText("Light"));
  const change = (name: string, value: unknown) => ({ type: "change_setting", name, value });
  expect(backend.sent).toEqual([
    change("planner_model", "openai/gpt-oss-120b"),
    change("planner_url", "http://localhost:11434/v1"),
    change("voice", false),
    change("shortcut", "F9"),
    { type: "start_on_login", on: true },
    change("share_titles", false),
    change("theme", "light"),
  ]);
});

test("a key can be saved and removed, and its state is spelled out", async () => {
  await open("settings", status());
  expect(screen.getByText("Working, ends in x7Qa")).toBeTruthy();
  await user.type(screen.getByLabelText("Deepgram key"), "made-up{Enter}");
  expect(backend.last("set_key")).toEqual({ type: "set_key", provider: "speech", key: "made-up" });
  await user.click(button("Remove"));
  expect(backend.last("set_key")).toEqual({ type: "set_key", provider: "planner", key: "" });

  const planner = { source: "file", hint: "x7Qa", state: "failing" } as const;
  const speech = { source: "environment", hint: "abcd", state: "working", detail: "" } as const;
  const detail = "Groq did not accept the key.";
  await backend.says(status({ providers: { planner: { ...planner, detail }, speech } }));
  expect(screen.getByText(detail)).toBeTruthy();
  expect(screen.getByText("Working, ends in abcd, from DEEPGRAM_API_KEY")).toBeTruthy();
  expect(screen.queryByLabelText("Deepgram key")).toBeNull();
});

test("the speech model belongs to whoever writes down the speech", async () => {
  await open("settings", status());
  const field = () => screen.getByLabelText("Speech model");
  await user.clear(field());
  await user.type(field(), "whisper-next{Enter}");
  const change = { type: "change_setting", name: "whisper_model", value: "whisper-next" };
  expect(backend.last("change_setting")).toEqual(change);

  const speech = { source: "file", hint: "abcd", state: "working", detail: "" } as const;
  await backend.says(status({ providers: { planner: speech, speech } }));
  await user.clear(field());
  await user.type(field(), "nova-9{Enter}");
  const other = { type: "change_setting", name: "deepgram_model", value: "nova-9" };
  expect(backend.last("change_setting")).toEqual(other);
});

test("without a key nothing is tried", async () => {
  await open("settings", noKey);
  expect(backend.sent).toEqual([]);
});

test("a shortcut that another program holds is reported", async () => {
  await open("settings", status());
  const shortcut_problem = "Another program already uses Ctrl+Space.";
  await backend.says({ type: "shell", backend: "running", shortcut_problem });
  expect(screen.getByText(shortcut_problem)).toBeTruthy();
});

test("the theme is applied and remembered", async () => {
  await open("settings", status({}, { theme: "light" }));
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(localStorage.getItem("theme")).toBe("light");
});
