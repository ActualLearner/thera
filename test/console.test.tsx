import { cleanup, render, screen, within } from "@testing-library/preact";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test } from "vitest";
import { App } from "../src/app";
import { history, noKey, Pretend, running, status, turn } from "./pretend";

let backend: Pretend;
const user = userEvent.setup();

beforeEach(async () => {
  backend = new Pretend();
  render(<App bridge={backend} start="console" />);
  await backend.says(running, status());
});
afterEach(cleanup);

const button = (name: string | RegExp) => screen.getByRole("button", { name });

test("a goal is sent with Enter and shows up with its steps and outcome", async () => {
  await user.type(screen.getByLabelText("Goal"), "how full is my disk{Enter}");
  expect(backend.sent).toEqual([{ type: "submit", goal: "how full is my disk" }]);
  expect(screen.getByLabelText<HTMLTextAreaElement>("Goal").value).toBe("");

  await backend.says(turn("1", "how full is my disk", { state: "planning", took_ms: null }));
  expect(screen.getByRole("img", { name: "Planning" })).toBeTruthy();
  await backend.says(
    turn("1", "how full is my disk", {
      reply: "Here it is.",
      steps: [{ label: "Run df", state: "done", detail: "91% /" }],
      first_action_ms: 540,
      took_ms: 12_400,
    }),
  );
  expect(screen.getByText("Here it is.")).toBeTruthy();
  expect(screen.getByText("91% /").tagName).toBe("PRE");
  expect(screen.getByText("Done in 12 s, first action after 0.5 s")).toBeTruthy();
});

test("Shift+Enter starts a new line, and an empty goal is not sent", async () => {
  await user.type(screen.getByLabelText("Goal"), "  {Enter}");
  expect(backend.sent).toEqual([]);
  await user.type(screen.getByLabelText("Goal"), "one{Shift>}{Enter}{/Shift}two{Enter}");
  expect(backend.sent).toEqual([{ type: "submit", goal: "  one\ntwo" }]);
});

test("a question names each risk, and only a click answers it", async () => {
  await backend.says(
    turn("7", "tidy up", {
      state: "asking",
      took_ms: null,
      questions: [{ label: "Press Delete", reason: "This may delete something." }],
    }),
  );
  const question = within(screen.getByRole("alertdialog"));
  expect(question.getByText("This may delete something.")).toBeTruthy();
  expect(document.activeElement).toBe(screen.getByLabelText("Goal"));
  await user.click(button("Don’t"));
  await user.click(button("Allow"));
  expect(backend.sent).toEqual([
    { type: "answer", turn: "7", allow: false },
    { type: "answer", turn: "7", allow: true },
  ]);
});

test("while a goal runs, it can be stopped and others queued", async () => {
  await backend.says(turn("1", "first", { state: "running", took_ms: null }), {
    type: "queue",
    goals: [{ id: "q", goal: "second", spoken: false }],
    waiting: false,
  });
  expect(button("Queue")).toBeTruthy();
  await user.click(button("Stop"));
  await user.keyboard("{Escape}");
  await user.click(button("Remove"));
  await user.click(button("Run now instead"));
  expect(backend.sent).toEqual([
    { type: "stop" },
    { type: "stop" },
    { type: "unqueue", id: "q" },
    { type: "run_next" },
  ]);
});

test("a failure is explained once", async () => {
  await backend.says(
    turn("1", "open it", {
      state: "failed",
      error: "No app called “Gimp” is installed.",
      steps: [
        { label: "Open app: Gimp", state: "failed", detail: "No app called “Gimp” is installed." },
      ],
    }),
    turn("2", "again", { state: "failed", error: "Groq's limit is reached." }),
  );
  expect(screen.getAllByText("No app called “Gimp” is installed.")).toHaveLength(1);
  expect(screen.getByText("Groq's limit is reached.")).toBeTruthy();
});

test("the first start asks for a key and nothing else", async () => {
  await backend.says(noKey);
  await user.type(screen.getByLabelText("Groq key"), "gsk_made_up{Enter}");
  await user.click(button("Get a free key"));
  expect(backend.sent).toEqual([
    { type: "set_key", provider: "planner", key: "gsk_made_up" },
    { type: "open_link", link: "groq_keys" },
  ]);
  expect(screen.getByText("Planner needs a key")).toBeTruthy();
  await backend.says(status());
  expect(screen.getByText("What should Thera do?")).toBeTruthy();
});

test("listening replaces the text field until it is done or cancelled", async () => {
  await user.click(button("Say it"));
  await backend.says({ type: "microphone", state: "listening", level: 0.5, problem: "" });
  expect(screen.queryByLabelText("Goal")).toBeNull();
  await user.click(button("Done"));
  await user.keyboard("{Escape}");
  expect(backend.sent).toEqual([
    { type: "listen" },
    { type: "listen" },
    { type: "cancel_listening" },
  ]);
  await backend.says({
    type: "microphone",
    state: "off",
    level: 0,
    problem: "Thera heard nothing.",
  });
  expect(screen.getByText("Thera heard nothing.")).toBeTruthy();
});

test("the shortcut listens, or moves to the text field when voice is off", async () => {
  await user.click(button("Settings"));
  await backend.summon();
  expect(screen.getByLabelText("Goal")).toBeTruthy();
  await backend.summon();
  expect(backend.last("listen")).toBeTruthy();
  backend.sent = [];
  await backend.says(status({}, { voice: false }));
  await backend.summon();
  expect(backend.sent).toEqual([]);
  expect(document.activeElement).toBe(screen.getByLabelText("Goal"));
});

test("problems with the session and the backend are in plain sight", async () => {
  await backend.says(status({ no_control: "This is a Wayland session." }));
  expect(screen.getByText("This is a Wayland session.")).toBeTruthy();
  await backend.says({ type: "notice", text: "The queue is full." });
  expect(screen.getByText("The queue is full.")).toBeTruthy();
  await user.click(button("Dismiss"));
  expect(screen.queryByText("The queue is full.")).toBeNull();
  await backend.says(turn("1", "first", { state: "running", took_ms: null }));
  await backend.says({ type: "shell", backend: "failed", shortcut_problem: "" });
  expect(screen.getByRole("alert").textContent).toContain("/home/you/.thera/log.txt");
  expect(screen.queryByText("first")).toBeNull();
});

test("the console opens with today's goals, the newest last", async () => {
  const yesterday = Date.now() / 1000 - 86_400;
  await backend.says(
    history([turn("3", "third"), turn("2", "second"), turn("1", "old", { started_at: yesterday })]),
  );
  expect(screen.getAllByRole("article").map((one) => one.getAttribute("aria-label"))).toEqual([
    "second",
    "third",
  ]);
});
